"""
PlayOrderBot Firebase Cloud Functions (Python 3.10+)
Project ID: playorderbot-a371b

Provides Telegram Webhook HTTPS entrypoint for serverless execution.
- Configured with Firebase Functions Gen 2 options (512MB, timeout 60s, region asia-south1, public invoker, secrets)
- Validates Telegram Secret Token (X-Telegram-Bot-Api-Secret-Token) via constant-time comparison
- Processes Telegram Updates via python-telegram-bot (v22+)
- Uses persistent background asyncio event loop thread to prevent closed loop errors on warm instances
- Integrates with Cloud Firestore persistence layer with strict fail-fast connection guarantees
- Synchronizes ConversationHandler states and flushes persistence on every request
- Deduplicates incoming update_id values authoritatively in Firestore
"""

import asyncio
import hmac
import inspect
import json
import logging
import os
from pathlib import Path
import sys
import threading
from typing import Any, Dict, Optional

# Ensure project root is on sys.path so app modules can be imported
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    import firebase_admin
    from firebase_admin import initialize_app
    from firebase_functions import https_fn, options
    if not firebase_admin._apps:
        initialize_app()
except ImportError:
    firebase_admin = None
    initialize_app = None
    https_fn = None
    options = None

from telegram import Update
from telegram.ext import Application

from app.database.sqlite_repo import SQLiteRepository, FirestoreRepository
from bot import create_application

logger = logging.getLogger("PlayOrderBot.CloudFunctions")
logger.setLevel(logging.INFO)

# Align claim lease closely with Cloud Function timeout_sec=60 (+5s teardown grace)
def get_webhook_lease_seconds(default: int = 65) -> int:
    """Reads validated WEBHOOK_LEASE_SECONDS (15..600s) with safe fallback to 65s."""
    raw = os.getenv("WEBHOOK_LEASE_SECONDS", "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        if 15 <= val <= 600:
            return val
        logger.warning("WEBHOOK_LEASE_SECONDS '%s' outside safe bounds (15..600); using %ss.", raw, default)
    except ValueError:
        logger.warning("Invalid WEBHOOK_LEASE_SECONDS '%s'; using %ss.", raw, default)
    return default


WEBHOOK_LEASE_SECONDS = get_webhook_lease_seconds()
_state_lock = threading.RLock()
_request_lock = threading.RLock()
_loop_lock = threading.Lock()
_bg_loop: Optional[asyncio.AbstractEventLoop] = None
_bg_thread: Optional[threading.Thread] = None

_bot_app: Optional[Application] = None
_firestore_repo: Optional[FirestoreRepository] = None


def _stop_and_close_loop(
    loop: Optional[asyncio.AbstractEventLoop],
    thread: Optional[threading.Thread],
) -> None:
    """Safely stops and closes an event loop and joins its thread on startup failure or reset."""
    if loop is None:
        return
    try:
        if not loop.is_closed():
            if loop.is_running():
                loop.call_soon_threadsafe(loop.stop)
            if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=1.0)
            if not loop.is_running():
                loop.close()
    except Exception:
        pass


def _get_or_start_loop() -> asyncio.AbstractEventLoop:
    """
    Returns a long-lived background asyncio event loop running on a daemon thread.
    Waits until run_forever() is actively processing callbacks and cleans up on failure.
    """
    global _bg_loop, _bg_thread
    with _loop_lock:
        if (
            _bg_loop is not None
            and not _bg_loop.is_closed()
            and _bg_loop.is_running()
            and _bg_thread is not None
            and _bg_thread.is_alive()
        ):
            return _bg_loop

        loop: Optional[asyncio.AbstractEventLoop] = None
        thread: Optional[threading.Thread] = None
        try:
            loop = asyncio.new_event_loop()
            ready = threading.Event()
            startup_errors: list[BaseException] = []

            def _runner() -> None:
                try:
                    asyncio.set_event_loop(loop)
                    loop.call_soon(ready.set)
                    loop.run_forever()
                except BaseException as exc:
                    startup_errors.append(exc)
                    ready.set()

            thread = threading.Thread(target=_runner, name="playorderbot-cf-loop", daemon=True)
            thread.start()
            started = ready.wait(timeout=5.0)
            if not started or startup_errors or not loop.is_running():
                detail = (
                    startup_errors[0]
                    if startup_errors
                    else TimeoutError("Background event loop failed to start within 5.0s")
                )
                raise RuntimeError(f"Failed to start background event loop: {detail}")

            _bg_loop = loop
            _bg_thread = thread
            return loop
        except Exception:
            _stop_and_close_loop(loop, thread)
            _bg_loop = None
            _bg_thread = None
            raise


def _run_coroutine(coro: Any, timeout: float = 55.0) -> Any:
    """
    Executes a coroutine safely on the persistent background event loop.
    Never swallows exceptions or re-drives an already submitted coroutine.
    """
    try:
        loop = _get_or_start_loop()
    except Exception:
        if hasattr(coro, "close"):
            coro.close()
        raise

    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        return future.result(timeout=timeout)
    except Exception:
        if not future.done():
            future.cancel()
        raise


def reset_webhook_runtime() -> None:
    """Resets cached bot application, Firestore repository, and background event loop."""
    global _bot_app, _firestore_repo, _bg_loop, _bg_thread
    with _state_lock:
        _bot_app = None
        _firestore_repo = None
    with _loop_lock:
        _stop_and_close_loop(_bg_loop, _bg_thread)
        _bg_loop = None
        _bg_thread = None


def get_firestore_repository() -> FirestoreRepository:
    """Returns cached Firestore repository instance using strict persistence (unless mock opted-in for tests)."""
    global _firestore_repo
    with _state_lock:
        if _firestore_repo is not None:
            return _firestore_repo

        project_id = os.getenv("FIREBASE_PROJECT_ID", "playorderbot-a371b")
        emulator_host = os.getenv("FIRESTORE_EMULATOR_HOST")
        allow_mock = os.getenv("FIRESTORE_ALLOW_MOCK", "").lower() in ("true", "1", "yes")
        strict = not allow_mock
        repo = FirestoreRepository(
            project_id=project_id,
            emulator_host=emulator_host,
            use_mock=allow_mock,
            strict=strict,
        )
        if not allow_mock and getattr(repo, "use_mock", True):
            raise RuntimeError("Cloud Functions webhook requires Cloud Firestore persistence.")
        _firestore_repo = repo
        return _firestore_repo


def get_application() -> Application:
    """Builds, initializes, and caches the webhook-mode Telegram Application under lock."""
    global _bot_app
    with _state_lock:
        if _bot_app is None:
            repo = get_firestore_repository()
            app = create_application(firestore_repo=repo, is_webhook=True)
            if not getattr(app, "_initialized", False) and hasattr(app, "initialize"):
                _run_coroutine(app.initialize())
            _bot_app = app
        elif not getattr(_bot_app, "_initialized", False) and hasattr(_bot_app, "initialize"):
            _run_coroutine(_bot_app.initialize())
        return _bot_app


async def _sync_conversations_from_persistence(app: Any) -> None:
    """Reloads active persistent ConversationHandler states without triggering TrackingDict false writes."""
    persistence = getattr(app, "persistence", None)
    if persistence is None or not hasattr(persistence, "get_conversations"):
        return
    from telegram.ext import ConversationHandler
    from telegram.ext._utils.trackingdict import TrackingDict

    handlers_dict = getattr(app, "handlers", None)
    if not isinstance(handlers_dict, dict):
        return

    for group_handlers in handlers_dict.values():
        if not isinstance(group_handlers, (list, tuple)):
            continue
        for handler in group_handlers:
            if (
                isinstance(handler, ConversationHandler)
                and getattr(handler, "persistent", False)
                and getattr(handler, "name", None)
            ):
                res = persistence.get_conversations(handler.name)
                loaded = await res if inspect.isawaitable(res) else res
                if not isinstance(loaded, dict) or not hasattr(handler, "_conversations"):
                    continue
                conv_dict = handler._conversations
                if isinstance(conv_dict, TrackingDict):
                    for stale_key in [k for k in list(conv_dict.data.keys()) if k not in loaded]:
                        conv_dict.data.pop(stale_key, None)
                    conv_dict.update_no_track(loaded)
                else:
                    conv_dict.clear()
                    conv_dict.update(loaded)


async def _process_update_async(app: Application, update_data: Dict[str, Any]) -> None:
    """Dispatches update to PTB with per-request conversation sync and persistence flush."""
    if not getattr(app, "_initialized", False):
        if hasattr(app, "initialize"):
            init_res = app.initialize()
            if inspect.isawaitable(init_res):
                await init_res
        app._initialized = True
    bot_inst = getattr(app, "bot", None)
    update = Update.de_json(update_data, bot_inst)
    await _sync_conversations_from_persistence(app)
    if hasattr(app, "process_update"):
        proc_res = app.process_update(update)
        if inspect.isawaitable(proc_res):
            await proc_res
    persistence = getattr(app, "persistence", None)
    if persistence is not None:
        if hasattr(app, "update_persistence"):
            up_res = app.update_persistence()
            if inspect.isawaitable(up_res):
                await up_res
        if hasattr(persistence, "flush"):
            fl_res = persistence.flush()
            if inspect.isawaitable(fl_res):
                await fl_res


@https_fn.on_request(
    memory=options.MemoryOption.MB_512,
    timeout_sec=60,
    min_instances=0,
    max_instances=10,
    concurrency=1,
    region=options.SupportedRegion.ASIA_SOUTH1,
    invoker="public",
    secrets=[
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_WEBHOOK_SECRET",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "TELEGRAM_ADMIN_IDS",
    ],
)
def telegram_webhook(req: https_fn.Request) -> https_fn.Response:
    """
    HTTP Cloud Function handling incoming Telegram Webhook updates.
    Verifies X-Telegram-Bot-Api-Secret-Token, parses Update, and returns 200 OK.
    """
    if req.method != "POST":
        return https_fn.Response(
            "Method Not Allowed. Only POST is accepted.",
            status=405,
            content_type="text/plain",
        )

    # Validate Telegram secret token (fail closed unless explicitly opted out for local tests)
    expected_secret = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET_TOKEN") or "").strip()
    allow_insecure = os.getenv("ALLOW_INSECURE_WEBHOOK_IN_TESTS", "").strip().lower() in ("true", "1", "yes")
    if not expected_secret:
        if not allow_insecure:
            logger.error("Rejected webhook request: TELEGRAM_WEBHOOK_SECRET is not configured.")
            return https_fn.Response(
                json.dumps({"ok": False, "error": "webhook_secret_unconfigured"}),
                status=500,
                content_type="application/json",
            )
    else:
        incoming_secret = (req.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
        if not incoming_secret or not hmac.compare_digest(incoming_secret, expected_secret):
            logger.warning("Rejected webhook request with invalid or missing secret.")
            return https_fn.Response(
                "Forbidden: Invalid secret token",
                status=403,
                content_type="text/plain",
            )

    # Parse update body
    update_data = None
    try:
        if hasattr(req, "get_json"):
            update_data = req.get_json(silent=False)
        elif hasattr(req, "get_data"):
            raw_bytes = req.get_data() or b""
            update_data = json.loads(raw_bytes.decode("utf-8")) if raw_bytes else None
        elif hasattr(req, "data"):
            raw_bytes = req.data or b""
            update_data = json.loads(raw_bytes.decode("utf-8")) if raw_bytes else None
    except Exception as exc:
        logger.error("Failed to parse request JSON: %s", type(exc).__name__)
        return https_fn.Response(
            "Bad Request: Malformed JSON",
            status=400,
            content_type="text/plain",
        )

    if not update_data or not isinstance(update_data, dict):
        return https_fn.Response(
            "Bad Request: Empty or invalid JSON update",
            status=400,
            content_type="text/plain",
        )

    raw_update_id = update_data.get("update_id")
    if (
        raw_update_id is None
        or isinstance(raw_update_id, bool)
        or not isinstance(raw_update_id, int)
        or raw_update_id < 0
    ):
        return https_fn.Response(
            "Bad Request: Invalid or missing update_id",
            status=400,
            content_type="text/plain",
        )
    update_id = raw_update_id

    logger.info("Received Telegram webhook update (update_id=%s)", update_id)

    # Strict atomic claim via Firestore webhook_updates lifecycle (PROCESSING -> COMPLETED / FAILED)
    claim_token: Optional[str] = None
    try:
        repo = get_firestore_repository()
        if repo is None:
            raise RuntimeError("Firestore repository unavailable for deduplication.")
        if hasattr(repo, "claim_webhook_update"):
            claimed, current_status, claim_token = repo.claim_webhook_update(
                update_id, lease_seconds=get_webhook_lease_seconds()
            )
        else:
            claimed = repo.mark_webhook_update_processed(update_id)
            current_status = "COMPLETED" if not claimed else "PROCESSING"
    except Exception as exc:
        logger.error("Webhook claim error for update_id=%s: %s", update_id, type(exc).__name__)
        return https_fn.Response(
            json.dumps({"ok": False, "error": "internal_error"}),
            status=500,
            content_type="application/json",
        )

    if not claimed:
        if str(current_status).upper() == "COMPLETED":
            logger.info(
                "Ignored duplicate Telegram webhook update_id=%s (status=COMPLETED)",
                update_id,
            )
            return https_fn.Response(
                json.dumps({"ok": True, "duplicate": True, "status": "COMPLETED", "update_id": update_id}),
                status=200,
                content_type="application/json",
            )
        logger.info(
            "Update_id=%s currently PROCESSING by another worker; returning retryable 409.",
            update_id,
        )
        return https_fn.Response(
            json.dumps({"ok": False, "in_progress": True, "status": current_status, "update_id": update_id}),
            status=409,
            content_type="application/json",
        )

    processing_succeeded = False
    try:
        with _request_lock:
            app = get_application()
            _run_coroutine(_process_update_async(app, update_data))
        processing_succeeded = True
        if claim_token is not None and hasattr(repo, "complete_webhook_update"):
            completed = repo.complete_webhook_update(update_id, claim_token)
            if not completed:
                logger.warning(
                    "Lost ownership of update_id=%s before COMPLETED commit (lease superseded).",
                    update_id,
                )
                return https_fn.Response(
                    json.dumps({"ok": False, "error": "claim_lost"}),
                    status=500,
                    content_type="application/json",
                )
        return https_fn.Response(
            json.dumps({"ok": True, "update_id": update_id}),
            status=200,
            content_type="application/json",
        )
    except Exception as exc:
        logger.exception("Error processing Telegram update_id=%s: %s", update_id, type(exc).__name__)
        if not processing_succeeded and claim_token is not None and hasattr(repo, "fail_webhook_update"):
            try:
                repo.fail_webhook_update(update_id, claim_token, error_type=type(exc).__name__)
            except Exception as fail_exc:
                logger.warning(
                    "Could not mark update_id=%s as FAILED: %s",
                    update_id,
                    type(fail_exc).__name__,
                )
        return https_fn.Response(
            json.dumps({"ok": False, "error": "internal_error"}),
            status=500,
            content_type="application/json",
        )
