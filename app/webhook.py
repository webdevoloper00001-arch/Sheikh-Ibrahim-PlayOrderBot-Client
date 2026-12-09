"""
Shared HTTP Webhook Runtime for PlayOrderBot.

Designed for HTTPS webhook runners and containerized execution using Cloud Firestore
as the persistent state store:
- Dedicated persistent background asyncio loop thread to avoid EventLoopClosed errors
- Strict Cloud Firestore initialization (never silently degrades to in-memory unless opted in)
- Constant-time X-Telegram-Bot-Api-Secret-Token verification
- Atomic Firestore update_id deduplication for idempotent webhook delivery
- Immediate persistence synchronization before returning HTTP 200 OK
"""

import asyncio
import gzip
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import json
import logging
import mimetypes
import os
import signal
import threading
from typing import Any, Dict, Mapping, Optional, Tuple
import urllib.parse

try:
    import httpx
    _HTTPX_EXCEPTIONS: Tuple[type, ...] = (httpx.TimeoutException, httpx.NetworkError)
except ImportError:
    httpx = None
    _HTTPX_EXCEPTIONS = ()
try:
    import telegram.error
    from telegram import Update
except ImportError:
    class _MockTelegramError:
        TimedOut = type("TimedOut", (Exception,), {})
        NetworkError = type("NetworkError", (Exception,), {})
        BadRequest = type("BadRequest", (Exception,), {})
    telegram = type("telegram", (), {"error": _MockTelegramError()})()
    Update = type("Update", (), {"ALL_TYPES": []})

logger = logging.getLogger("PlayOrderBot.Webhook")

MAX_WEBHOOK_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap
MAX_VIDEO_UPLOAD_BODY_BYTES = 52 * 1024 * 1024  # 52 MiB cap for /api/admin/video-tutorials/upload (50 MB video + multipart headers)
MAX_DB_RESTORE_BODY_BYTES = 200 * 1024 * 1024  # 200 MiB cap for /api/admin/database/restore

ADMIN_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' https://telegram.org; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https://telegram.org https://t.me; "
    "connect-src 'self'; "
    "frame-ancestors https://web.telegram.org https://*.telegram.org; "
    "object-src 'none'; "
    "base-uri 'self';"
)

STATIC_MIME_TYPES: Dict[str, str] = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".txt": "text/plain; charset=utf-8",
}


def get_frontend_dist_dir() -> str:
    """
    Returns absolute path to frontend dist directory, resolving automatically across
    ADMIN_WEB_DIST_DIR, <repo>/web/dist, <cwd>/web/dist, and parent directories
    so deployments (including functions/ runs) never fail with missing-asset 404s.
    """
    override = os.getenv("ADMIN_WEB_DIST_DIR", "").strip()
    if override and os.path.isdir(override):
        return os.path.abspath(override)
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = [
        os.path.join(base_dir, "web", "dist"),
        os.path.join(os.path.dirname(base_dir), "web", "dist"),
        os.path.join(os.getcwd(), "web", "dist"),
    ]
    for cand in candidates:
        if os.path.isfile(os.path.join(cand, "index.html")):
            return os.path.abspath(cand)
    return os.path.abspath(candidates[0])


def _safe_resolve_asset_path(assets_dir: str, rel_path: str) -> Optional[str]:
    """
    Safely resolves a relative asset path within assets_dir, preventing path traversal attacks.
    Returns the absolute path if valid and strictly within assets_dir, or None if traversal detected.
    """
    unquoted = urllib.parse.unquote(rel_path.lstrip("/"))
    if "\x00" in unquoted or not unquoted:
        return None
    # Block drive letters on Windows (e.g., C:...)
    drive, _ = os.path.splitdrive(unquoted)
    if drive:
        return None

    target_path = os.path.abspath(os.path.join(assets_dir, unquoted))
    try:
        common = os.path.commonpath([assets_dir, target_path])
    except (ValueError, Exception):
        return None

    if common != assets_dir or target_path == assets_dir:
        return None
    return target_path


def _serve_admin_static_asset(
    rel_path: str,
    method: str,
    base_headers: Dict[str, str],
) -> Tuple[int, Dict[str, str], bytes]:
    """
    Serves static frontend assets under /admin/assets/* with immutable caching and traversal protection.
    """
    assets_dir = os.path.abspath(os.path.join(get_frontend_dist_dir(), "assets"))
    target_path = _safe_resolve_asset_path(assets_dir, rel_path)
    if target_path is None:
        logger.warning("Blocked invalid or traversal static asset path: %s", rel_path)
        return (
            403,
            base_headers,
            b"" if method == "HEAD" else json.dumps({"error": "forbidden", "message": "Access denied"}).encode("utf-8"),
        )

    if not os.path.isfile(target_path):
        return (
            404,
            base_headers,
            b"" if method == "HEAD" else json.dumps({"error": "not_found"}).encode("utf-8"),
        )

    ext = os.path.splitext(target_path)[1].lower()
    content_type = STATIC_MIME_TYPES.get(ext)
    if not content_type:
        guessed, _ = mimetypes.guess_type(target_path)
        content_type = guessed or "application/octet-stream"

    asset_headers = {
        "Content-Type": content_type,
        "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
    }

    if method == "HEAD":
        return 200, asset_headers, b""

    try:
        with open(target_path, "rb") as f:
            content = f.read()
        return 200, asset_headers, content
    except OSError as exc:
        logger.error("Failed to read static asset %s: %s", target_path, exc)
        return (
            500,
            base_headers,
            json.dumps({"error": "read_error"}).encode("utf-8"),
        )


def _serve_admin_spa_fallback(
    method: str,
    base_headers: Dict[str, str],
) -> Tuple[int, Dict[str, str], bytes]:
    """
    Serves web/dist/index.html for any SPA admin route with strict security headers.
    """
    spa_headers = {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Content-Security-Policy": ADMIN_CSP_HEADER,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
    }
    index_path = os.path.join(get_frontend_dist_dir(), "index.html")
    if not os.path.isfile(index_path):
        return (
            404,
            base_headers,
            b"" if method == "HEAD" else json.dumps({
                "error": "frontend_not_built",
                "message": "Admin frontend build not found.",
            }).encode("utf-8"),
        )

    if method == "HEAD":
        return 200, spa_headers, b""

    try:
        with open(index_path, "rb") as f:
            content = f.read()
        return 200, spa_headers, content
    except OSError as exc:
        logger.error("Failed to read index.html at %s: %s", index_path, exc)
        return (
            500,
            base_headers,
            json.dumps({"error": "read_error"}).encode("utf-8"),
        )


def _is_allowed_cors_origin(origin: str) -> bool:
    if not origin:
        return False
    norm = origin.strip().rstrip("/")
    lower = norm.lower()
    configured = ",".join(
        part for part in (
            os.getenv("ALLOWED_CORS_ORIGINS", ""),
            os.getenv("ADMIN_PANEL_ORIGIN", ""),
        ) if part
    )
    if configured:
        for item in configured.split(","):
            cand = item.strip().rstrip("/").lower()
            if cand and (cand == "*" or cand == lower):
                return True
    try:
        parsed = urllib.parse.urlparse(lower)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    host = (parsed.hostname or "").lower()
    if host in ("localhost", "127.0.0.1"):
        return True
    if parsed.scheme == "https" and (
        host.endswith(".hf.space")
        or host == "huggingface.co"
        or host.endswith(".huggingface.co")
        or host.endswith(".vercel.app")
        or host.endswith(".trycloudflare.com")
        or host.endswith(".share.zrok.io")
        or host.endswith(".ngrok-free.app")
        or host.endswith(".ngrok.io")
        or host.endswith(".loca.lt")
        or host.endswith(".lhr.life")
    ):
        return True
    return False


def _build_cors_headers(request_headers: Optional[Mapping[str, str]]) -> Dict[str, str]:
    origin = ""
    req_headers = ""
    if request_headers:
        for k, v in request_headers.items():
            kl = str(k).lower()
            if kl == "origin":
                origin = str(v or "").strip()
            elif kl == "access-control-request-headers":
                req_headers = str(v or "").strip()
    allow_headers = (
        req_headers
        if req_headers
        else "*, Content-Type, Authorization, X-Admin-Token, X-CSRF-Token, X-Requested-With, Accept, Origin"
    )
    cors: Dict[str, str] = {
        "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS, HEAD",
        "Access-Control-Allow-Headers": allow_headers,
        "Access-Control-Expose-Headers": "Content-Disposition, Content-Encoding, Content-Length",
        "Access-Control-Max-Age": "86400",
    }
    if origin and _is_allowed_cors_origin(origin):
        cors["Access-Control-Allow-Origin"] = origin
        cors["Access-Control-Allow-Credentials"] = "true"
        cors["Vary"] = "Origin"
    else:
        cors["Access-Control-Allow-Origin"] = "*"
    return cors


def _maybe_gzip_response(
    method: str,
    path: str,
    request_headers: Optional[Mapping[str, str]],
    resp_headers: Dict[str, str],
    resp_body: bytes,
) -> Tuple[Dict[str, str], bytes]:
    """Compress eligible /api/* and text/JSON responses > 256 bytes when client accepts gzip."""
    if (method or "").upper() == "HEAD" or not resp_body or len(resp_body) <= 256:
        return resp_headers, resp_body

    for hk in resp_headers:
        if str(hk).lower() == "content-encoding":
            return resp_headers, resp_body

    accept_enc = ""
    if request_headers:
        for k, v in request_headers.items():
            if str(k).lower() == "accept-encoding":
                accept_enc = str(v or "").lower()
                break
    if "gzip" not in accept_enc:
        return resp_headers, resp_body

    norm_path = (path or "/").split("?", 1)[0]
    ctype = ""
    for hk, hv in resp_headers.items():
        if str(hk).lower() == "content-type":
            ctype = str(hv or "").lower()
            break

    is_eligible = norm_path.startswith("/api/") or any(
        ctype.startswith(prefix)
        for prefix in ("application/json", "text/", "application/javascript", "image/svg+xml")
    )
    if not is_eligible:
        return resp_headers, resp_body

    compressed = gzip.compress(resp_body, compresslevel=9)
    if len(compressed) >= len(resp_body):
        return resp_headers, resp_body

    updated = dict(resp_headers)
    updated["Content-Encoding"] = "gzip"
    existing_vary = ""
    vary_key = "Vary"
    for hk, hv in updated.items():
        if str(hk).lower() == "vary":
            vary_key = hk
            existing_vary = str(hv or "")
            break
    if existing_vary:
        if "accept-encoding" not in existing_vary.lower():
            updated[vary_key] = f"{existing_vary}, Accept-Encoding"
    else:
        updated[vary_key] = "Accept-Encoding"
    return updated, compressed


def dispatch_admin_api_request(
    method: str,
    path: str,
    headers: Mapping[str, str],
    body_bytes: bytes,
) -> Tuple[int, Dict[str, str], bytes]:
    """
    Ingress boundary routing /api/admin/* requests to the Admin API dispatcher.
    Prepares a clean boundary for TMA authentication and dashboard APIs.
    """
    cors_headers = _build_cors_headers(headers)
    base_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "X-Content-Type-Options": "nosniff",
        **cors_headers,
    }
    if (method or "").upper() == "OPTIONS":
        return 204, base_headers, b""

    try:
        from app.handlers.admin_api import handle_admin_api_request, _build_safe_admin_get_fallback

        norm_m = (method or "GET").upper()
        norm_p = (path or "/").split("?", 1)[0].rstrip("/") or "/"
        is_admin_get = norm_m == "GET" and norm_p.startswith("/api/admin/") and not norm_p.startswith("/api/admin/auth/")
        max_attempts = 3 if is_admin_get else 1
        status, resp_headers, body = 200, base_headers, b"{}"
        for attempt in range(max_attempts):
            try:
                status, resp_headers, body = handle_admin_api_request(method, path, headers, body_bytes)
                if is_admin_get and status == 503:
                    if attempt < max_attempts - 1:
                        time.sleep(0.05 * (attempt + 1))
                        continue
                    status, resp_headers, body = _build_safe_admin_get_fallback(norm_p, base_headers)
                break
            except Exception as inner_exc:
                err_s = str(inner_exc).lower()
                if is_admin_get and ("locked" in err_s or "busy" in err_s or "operationalerror" in type(inner_exc).__name__.lower()):
                    if attempt < max_attempts - 1:
                        time.sleep(0.05 * (attempt + 1))
                        continue
                    status, resp_headers, body = _build_safe_admin_get_fallback(norm_p, base_headers)
                    break
                raise
        if isinstance(body, str):
            body = body.encode("utf-8")
        out_headers = dict(resp_headers)
        for k, v in base_headers.items():
            if k not in out_headers:
                out_headers[k] = v
        out_headers.update(cors_headers)
        return status, out_headers, body
    except (ImportError, AttributeError):
        logger.warning(
            "Admin API request to '%s' received, but app.handlers.admin_api is not implemented yet.",
            path,
        )
        return (
            501,
            base_headers,
            json.dumps({
                "error": "not_implemented",
                "message": "Admin API module is not yet implemented (Phase 2+).",
            }).encode("utf-8"),
        )
    except ValueError as val_exc:
        logger.warning("Validation error processing Admin API request to '%s': %s", path, val_exc)
        return (
            400,
            base_headers,
            json.dumps({
                "ok": False,
                "success": False,
                "error": str(val_exc),
                "message": str(val_exc),
            }).encode("utf-8"),
        )
    except Exception as exc:
        from app.database.base_repository import is_quota_exceeded_error
        err_msg = str(exc).lower()
        err_type = type(exc).__name__.lower()
        if is_quota_exceeded_error(exc) or "resourceexhausted" in err_type or "429" in err_msg:
            logger.warning("Firestore/API quota or rate limit exceeded (429) on '%s': %s", path, exc)
            retry_headers = dict(base_headers)
            retry_headers["Retry-After"] = "1"
            return (
                429,
                retry_headers,
                json.dumps({
                    "success": False,
                    "error": "rate_limited",
                    "message": "Temporary rate limit exceeded. Please retry in a moment.",
                }).encode("utf-8"),
            )
        logger.exception("Unhandled error processing Admin API request to '%s': %s", path, exc)
        return (
            500,
            base_headers,
            json.dumps({
                "success": False,
                "error": "internal_server_error",
                "message": f"Internal server error: {type(exc).__name__}",
            }).encode("utf-8"),
        )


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
_firestore_repo: Optional[Any] = None
_bot_app: Optional[Any] = None

_HEALTH_JSON_CACHE: Optional[Tuple[str, bytes]] = None


def _get_health_json() -> bytes:
    global _HEALTH_JSON_CACHE
    env_bname = (os.getenv("BOT_DISPLAY_NAME") or "").strip()
    if _HEALTH_JSON_CACHE is not None and _HEALTH_JSON_CACHE[0] == env_bname:
        return _HEALTH_JSON_CACHE[1]
    try:
        from config import get_bot_display_name
        bname = get_bot_display_name()
    except Exception:
        bname = "PlayOrderBot"
    payload = json.dumps({"status": "ok", "service": bname}).encode("utf-8")
    _HEALTH_JSON_CACHE = (env_bname, payload)
    return payload


HEALTH_JSON = _get_health_json()


def _stop_and_close_loop(
    loop: Optional[asyncio.AbstractEventLoop],
    thread: Optional[threading.Thread],
) -> None:
    """Safely stops and closes an event loop and joins its thread on failure or reset."""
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
    """Returns a long-lived background asyncio event loop running on a daemon thread."""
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

            def _loop_exception_handler(_loop: Any, context: Dict[str, Any]) -> None:
                exc = context.get("exception")
                msg = context.get("message", "Unhandled asyncio loop exception")
                if exc is not None:
                    logger.error("Asyncio loop exception (%s): %s", msg, exc, exc_info=exc)
                else:
                    logger.error("Asyncio loop error: %s", msg)

            def _runner() -> None:
                try:
                    asyncio.set_event_loop(loop)
                    loop.set_exception_handler(_loop_exception_handler)
                    loop.call_soon(ready.set)
                    loop.run_forever()
                except BaseException as exc:
                    startup_errors.append(exc)
                    ready.set()

            thread = threading.Thread(target=_runner, name="playorderbot-webhook-loop", daemon=True)
            thread.start()
            started = ready.wait(timeout=5.0)
            if not started or startup_errors or not loop.is_running():
                detail = (
                    startup_errors[0]
                    if startup_errors
                    else TimeoutError("Background event loop failed to start within 5.0s")
                )
                raise RuntimeError(f"Failed to start background webhook loop: {detail}")

            _bg_loop = loop
            _bg_thread = thread
            return loop
        except Exception:
            _stop_and_close_loop(loop, thread)
            _bg_loop = None
            _bg_thread = None
            raise


def _run_coro(coro: Any, timeout: float = 55.0) -> Any:
    """Executes an async coroutine safely on the persistent webhook event loop."""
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
    """Resets cached webhook application/repository instances (primarily for tests)."""
    global _firestore_repo, _bot_app, _bg_loop, _bg_thread
    with _state_lock:
        _bot_app = None
        _firestore_repo = None
    with _loop_lock:
        _stop_and_close_loop(_bg_loop, _bg_thread)
        _bg_loop = None
        _bg_thread = None


def _shutdown_webhook_runtime() -> None:
    """Gracefully shuts down initialized Application instance and checkpoints persistent storage."""
    global _bot_app, _firestore_repo
    with _state_lock:
        app = _bot_app
        if app is not None and getattr(app, "_initialized", False) and hasattr(app, "shutdown"):
            try:
                shut_res = app.shutdown()
                if inspect.isawaitable(shut_res):
                    _run_coro(shut_res, timeout=5.0)
            except Exception as exc:
                logger.warning("Graceful bot application shutdown error: %s", type(exc).__name__)
        if _firestore_repo is not None:
            hf_enabled = False
            try:
                from app.services.db_backup_sync import flush_backup_now, is_hf_backup_enabled
                hf_enabled = is_hf_backup_enabled()
                if hf_enabled:
                    flush_backup_now(getattr(_firestore_repo, "db_path", None), reason="shutdown")
            except Exception as exc:
                logger.warning("HF backup flush on shutdown error: %s", exc)
            if not hf_enabled or os.getenv("TELEGRAM_AUTO_BACKUP_WITH_HF", "false").strip().lower() in ("1", "true", "yes"):
                try:
                    from app.services.backup_service import BackupService
                    BackupService.flush_pending_auto_backup(_firestore_repo)
                except Exception as exc:
                    logger.warning("Auto-backup flush on shutdown error: %s", exc)
            if hasattr(_firestore_repo, "checkpoint_wal"):
                try:
                    _firestore_repo.checkpoint_wal("TRUNCATE")
                except Exception as exc:
                    logger.warning("WAL checkpoint on shutdown error: %s", exc)
    reset_webhook_runtime()


def get_webhook_repository() -> Optional[Any]:
    """Returns the authoritative SQLiteRepository for webhook handling (100% self-contained)."""
    global _firestore_repo
    with _state_lock:
        if _firestore_repo is not None:
            return _firestore_repo

        disable_db = os.getenv("DISABLE_DATABASE", "").lower() in ("true", "1", "yes")
        allow_mock = os.getenv("FIRESTORE_ALLOW_MOCK", "").lower() in ("true", "1", "yes")
        use_firestore = os.getenv("USE_FIRESTORE", "").lower() in ("true", "1", "yes")
        if disable_db and not allow_mock:
            raise RuntimeError("Webhook runtime requires persistent storage (DISABLE_DATABASE=false).")
        if os.getenv("USE_FIRESTORE") is not None and not use_firestore and not allow_mock:
            raise RuntimeError("Webhook runtime requires persistent storage (USE_FIRESTORE=true).")

        from pathlib import Path
        from app.database.sqlite_repo import SQLiteRepository
        try:
            from config import resolve_database_path
            resolved_db_path = resolve_database_path(Path.cwd())
        except Exception:
            resolved_db_path = None

        hf_restored = False
        try:
            from app.services.db_backup_sync import restore_db_from_hf_if_needed
            hf_res = restore_db_from_hf_if_needed(resolved_db_path)
            hf_restored = bool(isinstance(hf_res, dict) and hf_res.get("restored"))
        except Exception as hf_restore_exc:
            logger.warning("Startup HF SQLite restore check note: %s", hf_restore_exc)

        repo = SQLiteRepository(db_path=resolved_db_path, use_mock=False)
        try:
            from app.services.backup_service import BackupService
            BackupService.auto_restore_from_telegram_if_empty(
                repo,
                db=getattr(repo, "db", None),
                allow_richer_restore=hf_restored,
            )
        except Exception as restore_exc:
            logger.warning("Startup auto-restore check note: %s", restore_exc)
        try:
            from app.services.db_backup_sync import start_periodic_backup_worker
            start_periodic_backup_worker(getattr(repo, "db_path", resolved_db_path))
        except Exception as hf_worker_exc:
            logger.warning("HF periodic backup worker note: %s", hf_worker_exc)
        try:
            from app.services.settings_service import SettingsService
            from app.services.pricing_service import PricingService
            from app.services.gpc_coupon_service import GpcCouponService
            from app.services.ledger_service import LedgerService
            from app.services.order_service import OrderService

            _rec_settings = SettingsService(getattr(repo, "db", None), firestore_repo=repo)
            _rec_pricing = PricingService(firestore_repo=repo, db=getattr(repo, "db", None), settings_service=_rec_settings)
            _rec_gpc = GpcCouponService(_rec_settings, pricing_service=_rec_pricing)
            _rec_ledger = LedgerService(getattr(repo, "db", None), firestore_repo=repo)
            _rec_orders = OrderService(
                getattr(repo, "db", None),
                _rec_ledger,
                gpc_coupon_service=_rec_gpc,
                firestore_repo=repo,
                settings_service=_rec_settings,
            )
            _rec_orders.reconcile_misclassified_gpc_coupon_orders()
            _rec_orders.reconcile_historical_currency_conversions()
        except Exception as rec_exc:
            logger.warning("Startup order reconciliation check note: %s", rec_exc)
        _firestore_repo = repo
        return _firestore_repo


async def _initialize_application_with_retry(
    app: Any,
    max_attempts: int = 3,
    initial_delay: float = 2.0,
) -> None:
    """
    Initializes Application with bounded retries for transient network/timeout errors.
    Does NOT catch InvalidToken or other authentication/configuration errors.
    Retries on the exact same Application instance without recreating pools.
    """
    transient_errors = (
        telegram.error.TimedOut,
        telegram.error.NetworkError,
    ) + _HTTPX_EXCEPTIONS
    for attempt in range(1, max_attempts + 1):
        try:
            await app.initialize()
            if attempt > 1:
                logger.info(
                    "Telegram Application initialized successfully on attempt %d/%d.",
                    attempt,
                    max_attempts,
                )
            return
        except transient_errors as exc:
            if attempt >= max_attempts:
                logger.error(
                    "Telegram Application initialization failed after %d attempts: %s (%s)",
                    max_attempts,
                    type(exc).__name__,
                    exc,
                )
                raise
            delay = initial_delay * attempt
            logger.warning(
                "Telegram Application initialization attempt %d/%d encountered transient %s (%s); retrying in %.1fs...",
                attempt,
                max_attempts,
                type(exc).__name__,
                exc,
                delay,
            )
            await asyncio.sleep(delay)


async def _configure_startup_menu_buttons(app: Any) -> None:
    """
    Configures Telegram menu buttons at server startup:
    1. Safely clears registered bot commands (deleteMyCommands) across all scopes and languages
       to prevent Telegram from rendering the blue 'Menu' text pill on the message composer.
    2. Sets global default menu button to MenuButtonDefault() (restores compact four-square grid icon).
    3. Configures MenuButtonWebApp(text="Admin Panel", web_app=WebAppInfo(url=...))
       per-chat for every admin in config.admin_ids.
    """
    try:
        from app.handlers.keyboards import (
            configure_global_menu_button,
            configure_chat_menu_button,
            clear_bot_commands,
        )
        cfg = app.bot_data.get("config") if hasattr(app, "bot_data") else None

        # 1. Safely clear registered bot commands to eliminate blue 'Menu' text pill
        await clear_bot_commands(app.bot, cfg)

        # 2. Global default: MenuButtonDefault
        await configure_global_menu_button(app.bot)

        # 3. Per-chat admin menu button
        if cfg and getattr(cfg, "admin_ids", None):
            for admin_id in cfg.admin_ids:
                try:
                    await configure_chat_menu_button(
                        bot=app.bot,
                        chat_id=admin_id,
                        user_id=admin_id,
                        config=cfg,
                    )
                    logger.info("Startup admin menu button configured for admin %s", admin_id)
                except Exception as ex:
                    logger.warning("Could not set startup menu button for admin %s: %s", admin_id, ex)
    except Exception as exc:
        logger.warning("Error running _configure_startup_menu_buttons: %s", exc)


def resolve_webhook_url(raw_url: Optional[str] = None) -> Optional[str]:
    """
    Resolves and normalizes the public Telegram webhook endpoint URL:
    1. Checks explicit parameter, os.getenv("WEBHOOK_URL"), or os.getenv("WEBHOOK_BASE_URL").
    2. Falls back to os.getenv("SPACE_HOST") (Hugging Face Spaces) or os.getenv("RENDER_EXTERNAL_URL").
    3. Normalizes base URL and ensures the endpoint path is a supported route ('/webhook' or '/api/webhook').
    4. Validates that scheme is HTTPS (or HTTP for localhost testing).
    5. Rejects credentials/userinfo (@) and invalid formats.
    """
    candidate = raw_url
    if not candidate:
        candidate = os.getenv("WEBHOOK_URL")
    if not candidate:
        candidate = os.getenv("WEBHOOK_BASE_URL")
    if not candidate:
        candidate = os.getenv("SPACE_HOST")
    if not candidate:
        candidate = os.getenv("RENDER_EXTERNAL_URL")
    if not candidate and (os.getenv("RENDER") == "true" or os.getenv("RENDER_SERVICE_ID")):
        candidate = "https://sheikh-ibrahim-playorderbot-client.onrender.com"
    if not candidate or not isinstance(candidate, str):
        return None

    cleaned = candidate.strip().strip("'\"").strip()
    if not cleaned:
        return None

    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        cleaned = f"https://{cleaned}"

    try:
        parsed = urllib.parse.urlparse(cleaned)
        if not parsed.scheme or not parsed.netloc:
            return None
        if "@" in parsed.netloc:
            logger.warning("Rejecting webhook URL containing credentials/userinfo.")
            return None
        is_localhost = parsed.hostname in ("localhost", "127.0.0.1")
        if parsed.scheme.lower() != "https" and not is_localhost:
            logger.warning("Rejecting insecure non-HTTPS webhook URL scheme: %s", parsed.scheme)
            return None

        path = parsed.path.rstrip("/")
        if not path or path == "":
            path = "/webhook"
        elif path not in ("/webhook", "/api/webhook"):
            path = f"{path}/webhook"

        return urllib.parse.urlunparse((
            parsed.scheme.lower(),
            parsed.netloc,
            path,
            "",
            "",
            "",
        ))
    except Exception as exc:
        logger.warning("Error resolving webhook URL: %s", exc)
        return None


async def register_webhook_async(
    bot: Any,
    webhook_url: str,
    secret_token: Optional[str] = None,
    max_attempts: int = 3,
    initial_delay: float = 1.0,
    allowed_updates: Optional[Any] = None,
) -> bool:
    """
    Registers the Telegram webhook endpoint with Telegram Bot API via bot.set_webhook().
    Never logs or exposes secret_token or bot tokens.
    Handles transient network/timeout errors with bounded exponential backoff retries.
    Fails fast immediately on non-transient API rejections (e.g. invalid token, bad request).
    """
    if not webhook_url:
        logger.warning("register_webhook_async called without valid webhook_url.")
        return False

    non_transient_errors = (
        telegram.error.BadRequest,
        telegram.error.Forbidden,
        telegram.error.InvalidToken,
    )
    transient_errors = (
        telegram.error.TimedOut,
        telegram.error.NetworkError,
    ) + _HTTPX_EXCEPTIONS

    if allowed_updates is None:
        allowed_updates = list(Update.ALL_TYPES)

    secret_set = bool(secret_token and str(secret_token).strip())
    delay = max(0.1, float(initial_delay))

    for attempt in range(1, max_attempts + 1):
        try:
            res = bot.set_webhook(
                url=webhook_url,
                secret_token=secret_token or None,
                allowed_updates=allowed_updates,
            )
            if inspect.isawaitable(res):
                res = await res

            logger.info(
                "Successfully registered Telegram webhook with Telegram API: %s (secret_configured=%s)",
                webhook_url,
                secret_set,
            )
            return True
        except non_transient_errors as exc:
            logger.error(
                "Telegram API rejected setWebhook for URL %s (%s): %s",
                webhook_url,
                type(exc).__name__,
                exc,
            )
            return False
        except transient_errors as exc:
            if attempt < max_attempts:
                logger.warning(
                    "Telegram setWebhook attempt %d/%d encountered transient %s (%s); retrying in %.1fs...",
                    attempt,
                    max_attempts,
                    type(exc).__name__,
                    exc,
                    delay,
                )
                await asyncio.sleep(delay)
                delay *= 2.0
            else:
                logger.error(
                    "Telegram setWebhook failed after %d attempts due to transient %s: %s",
                    max_attempts,
                    type(exc).__name__,
                    exc,
                )
                return False
        except Exception as exc:
            logger.error(
                "Telegram API rejected setWebhook for URL %s: %s: %s",
                webhook_url,
                type(exc).__name__,
                exc,
            )
            return False

    return False


def register_webhook_sync(
    app: Any,
    raw_url: Optional[str] = None,
    secret_token: Optional[str] = None,
    max_attempts: int = 3,
) -> bool:
    """
    Synchronously resolves webhook URL and registers with Telegram via the persistent background loop.
    Returns True if registration succeeded, False otherwise.
    Safe: Never throws uncaught exceptions; logs errors clearly.
    """
    webhook_url = resolve_webhook_url(raw_url)
    if not webhook_url:
        logger.info(
            "Automatic Telegram setWebhook skipped: neither WEBHOOK_URL nor RENDER_EXTERNAL_URL is configured."
        )
        return False

    secret = (secret_token or os.getenv("TELEGRAM_WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET_TOKEN") or "").strip().strip("'\"").strip()
    allow_insecure = os.getenv("ALLOW_INSECURE_WEBHOOK_IN_TESTS", "").strip().lower() in ("true", "1", "yes")
    if not secret and not allow_insecure:
        logger.warning(
            "Automatic Telegram setWebhook skipped: TELEGRAM_WEBHOOK_SECRET is not configured."
        )
        return False

    bot = getattr(app, "bot", app)
    try:
        success = _run_coro(
            register_webhook_async(
                bot=bot,
                webhook_url=webhook_url,
                secret_token=secret,
                max_attempts=max_attempts,
            ),
            timeout=45.0,
        )
        return bool(success)
    except Exception as exc:
        logger.error("Error during Telegram webhook registration: %s", exc)
        return False


def _trigger_pending_orders_conversion_on_startup(repo: Any) -> None:
    """Asynchronously auto-approves any outstanding pending orders in Firestore on server boot."""
    if repo is None or getattr(repo, "use_mock", False):
        return
    def _worker():
        try:
            from app.services.order_service import OrderService
            from app.services.gpc_coupon_service import GpcCouponService
            from app.services.pricing_service import PricingService
            from app.services.settings_service import SettingsService
            _st_settings = SettingsService(getattr(repo, "db", None), firestore_repo=repo)
            _st_pricing = PricingService(firestore_repo=repo, db=getattr(repo, "db", None), settings_service=_st_settings)
            gpc_svc = GpcCouponService(_st_settings, pricing_service=_st_pricing)
            ord_svc = OrderService(firestore_repo=repo, gpc_coupon_service=gpc_svc)
            res = ord_svc.auto_approve_all_pending_orders()
            logger.info("Startup pending orders conversion completed: %s", res)
        except Exception as exc:
            logger.warning("Startup pending orders conversion failed: %s", exc)

    t = threading.Thread(target=_worker, name="bg-auto-approve-pending-orders", daemon=True)
    t.start()


def get_webhook_application() -> Any:
    """Builds and initializes the shared webhook-mode Telegram Application."""
    global _bot_app
    with _state_lock:
        if _bot_app is None:
            from bot import create_application

            repo = get_webhook_repository()
            app = create_application(firestore_repo=repo, is_webhook=True)
            _run_coro(_initialize_application_with_retry(app), timeout=90.0)
            try:
                _run_coro(_configure_startup_menu_buttons(app), timeout=30.0)
            except Exception as menu_exc:
                logger.warning("Startup menu button configuration note: %s", menu_exc)
            try:
                _trigger_pending_orders_conversion_on_startup(repo)
            except Exception as pend_exc:
                logger.warning("Startup pending orders conversion note: %s", pend_exc)
            _bot_app = app
            logger.info("Initialized PlayOrderBot webhook Application (firestore=%s).", repo is not None)
        elif not getattr(_bot_app, "_initialized", False):
            _run_coro(_initialize_application_with_retry(_bot_app), timeout=90.0)
            _run_coro(_configure_startup_menu_buttons(_bot_app), timeout=30.0)
        return _bot_app


def _lookup_header(headers: Mapping[str, str], target: str) -> str:
    target_lower = target.lower()
    for k, v in headers.items():
        if str(k).lower() == target_lower:
            return str(v)
    return ""


async def _sync_conversations_from_persistence(app: Any) -> None:
    """Reloads active persistent ConversationHandler maps without triggering TrackingDict false writes."""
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


async def _process_update_with_persistence(app: Any, update: Update) -> None:
    await _sync_conversations_from_persistence(app)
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


def _is_feature_enabled(feature_name: str, default: bool = True) -> bool:
    """Safely checks feature flag using bot_data config if available, or env var."""
    global _bot_app
    if _bot_app is not None and getattr(_bot_app, "bot_data", None):
        cfg = _bot_app.bot_data.get("config")
        if cfg and hasattr(cfg, "is_feature_enabled"):
            return cfg.is_feature_enabled(feature_name)
    raw = os.getenv(feature_name)
    if raw is None:
        raw = os.getenv(f"ENABLE_{feature_name}")
    if raw is None:
        raw = os.getenv(feature_name.upper())
    if raw is None:
        raw = os.getenv(f"ENABLE_{feature_name.upper()}")
    if raw is None:
        return default
    return raw.strip().lower() in ("true", "1", "yes", "on", "enable", "enabled")


def _handle_google_play_rtdn_request(
    body_bytes: bytes,
    headers: Mapping[str, str],
    base_headers: Dict[str, str],
) -> Tuple[int, Dict[str, str], bytes]:
    """
    Handles Cloud Pub/Sub push requests for Google Play Real-Time Developer Notifications (RTDN).
    Always returns HTTP 200 OK on parsed messages to prevent Pub/Sub delivery retry loops,
    while processing refund and voided purchases in the background/transactionally.
    """
    try:
        from app.services.google_play_service import GooglePlayService
        parsed = GooglePlayService.parse_rtdn_payload(body_bytes)
        if not parsed:
            logger.warning("Received invalid or unparseable Google Play RTDN payload.")
            return 400, base_headers, json.dumps({"error": "invalid_payload"}).encode("utf-8")

        event_type = parsed.get("event_type")
        is_refund = parsed.get("is_refund", False)
        is_test = parsed.get("is_test", False)

        logger.info("Received Google Play RTDN event: %s (is_refund=%s, is_test=%s)", event_type, is_refund, is_test)

        if is_test:
            return 200, base_headers, json.dumps({"status": "ok", "message": "test_notification_received"}).encode("utf-8")

        if is_refund:
            order_svc = None
            if _bot_app is not None and getattr(_bot_app, "bot_data", None):
                order_svc = _bot_app.bot_data.get("order_service")
            if order_svc is None:
                repo = get_webhook_repository()
                from app.services.order_service import OrderService
                order_svc = OrderService(firestore_repo=repo)

            ok, status_msg, order_data = order_svc.handle_google_play_refund_event(parsed)
            return 200, base_headers, json.dumps({
                "status": "ok",
                "processed": ok,
                "result": status_msg,
                "order_code": (order_data or {}).get("order_code"),
            }).encode("utf-8")

        return 200, base_headers, json.dumps({"status": "ok", "ignored": True, "event_type": event_type}).encode("utf-8")
    except Exception as exc:
        logger.exception("Error processing Google Play RTDN request: %s", exc)
        return 500, base_headers, json.dumps({"error": "internal_error", "message": str(exc)}).encode("utf-8")


def _handle_webhook_status_request(
    method: str,
    path: str,
    headers: Mapping[str, str],
    body_bytes: bytes,
    base_headers: Dict[str, str],
) -> Tuple[int, Dict[str, str], bytes]:
    """
    Live Telegram Webhook status, diagnostic verification, and self-healing registration endpoint.
    Accessible via GET or POST at /api/webhook/status or /webhook/status.

    Supports:
    - ?register=1 or ?force=1 (or POST): forces re-registration with Telegram Bot API
    - ?simulate=1: dispatches a synthetic harmless /start update to verify update processing end-to-end
    """
    query_str = path.split("?", 1)[1] if "?" in path else ""
    query_params = urllib.parse.parse_qs(query_str)
    force_register = (
        query_params.get("register", [""])[0].lower() in ("1", "true", "yes")
        or query_params.get("force", [""])[0].lower() in ("1", "true", "yes")
        or method == "POST"
    )

    clean_secret = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET_TOKEN") or "").strip().strip("'\"").strip()
    raw_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    token_prefix = (raw_token[:6] + "...") if len(raw_token) > 6 else ""

    expected_url = resolve_webhook_url() or "https://sheikh-ibrahim-playorderbot-client.onrender.com/webhook"

    app = None
    bot = None
    try:
        app = get_webhook_application()
        bot = getattr(app, "bot", app)
    except Exception as app_exc:
        logger.error("Failed to initialize webhook application: %s", app_exc)
        return 500, base_headers, json.dumps({
            "ok": False,
            "error": f"application_init_failed: {type(app_exc).__name__}: {str(app_exc)}",
            "bot_token_present": bool(raw_token),
            "expected_url": expected_url,
        }).encode("utf-8")

    bot_info = None
    bot_error = None
    if bot and hasattr(bot, "get_me"):
        try:
            me = _run_coro(bot.get_me(), timeout=15.0)
            bot_info = {
                "id": me.id,
                "username": me.username,
                "first_name": me.first_name,
                "can_join_groups": getattr(me, "can_join_groups", None),
                "can_read_all_group_messages": getattr(me, "can_read_all_group_messages", None),
            }
        except Exception as me_exc:
            bot_error = f"{type(me_exc).__name__}: {str(me_exc)}"

    wh_info = None
    wh_error = None
    if bot and hasattr(bot, "get_webhook_info"):
        try:
            wh = _run_coro(bot.get_webhook_info(), timeout=15.0)
            wh_info = {
                "url": wh.url,
                "has_custom_certificate": wh.has_custom_certificate,
                "pending_update_count": wh.pending_update_count,
                "ip_address": getattr(wh, "ip_address", None),
                "last_error_date": wh.last_error_date.isoformat() if getattr(wh, "last_error_date", None) else None,
                "last_error_message": getattr(wh, "last_error_message", None),
                "last_synchronization_error_date": (
                    wh.last_synchronization_error_date.isoformat()
                    if getattr(wh, "last_synchronization_error_date", None)
                    else None
                ),
                "max_connections": getattr(wh, "max_connections", None),
                "allowed_updates": list(wh.allowed_updates) if getattr(wh, "allowed_updates", None) else None,
            }
        except Exception as wh_exc:
            wh_error = f"{type(wh_exc).__name__}: {str(wh_exc)}"

    current_wh_url = (wh_info or {}).get("url", "")
    url_mismatch = bool(expected_url and current_wh_url != expected_url)
    needs_re_reg = force_register or (wh_info is not None and (url_mismatch or not current_wh_url))

    re_reg_result = None
    if needs_re_reg and bot is not None:
        try:
            logger.info("Executing self-healing Telegram webhook registration (force=%s, mismatch=%s)...", force_register, url_mismatch)
            re_reg_result = register_webhook_sync(app, raw_url=expected_url, secret_token=clean_secret)
            # Re-fetch updated info
            try:
                wh2 = _run_coro(bot.get_webhook_info(), timeout=15.0)
                wh_info = {
                    "url": wh2.url,
                    "has_custom_certificate": wh2.has_custom_certificate,
                    "pending_update_count": wh2.pending_update_count,
                    "ip_address": getattr(wh2, "ip_address", None),
                    "last_error_date": wh2.last_error_date.isoformat() if getattr(wh2, "last_error_date", None) else None,
                    "last_error_message": getattr(wh2, "last_error_message", None),
                    "last_synchronization_error_date": (
                        wh2.last_synchronization_error_date.isoformat()
                        if getattr(wh2, "last_synchronization_error_date", None)
                        else None
                    ),
                    "max_connections": getattr(wh2, "max_connections", None),
                    "allowed_updates": list(wh2.allowed_updates) if getattr(wh2, "allowed_updates", None) else None,
                }
            except Exception:
                pass
        except Exception as reg_exc:
            re_reg_result = False
            wh_error = f"Registration error: {type(reg_exc).__name__}: {str(reg_exc)}"

    channel_info = {}
    if bot and hasattr(bot, "get_chat") and not hasattr(bot, "_mock_name"):
        try:
            from config import DEFAULT_OFFICIAL_CHANNEL_USERNAME
            target_chan = (
                getattr(getattr(app, "bot_data", {}).get("config", None), "official_channel_username", None)
                if app and hasattr(app, "bot_data")
                else None
            ) or DEFAULT_OFFICIAL_CHANNEL_USERNAME
            chat_obj = _run_coro(bot.get_chat(chat_id=target_chan), timeout=10.0)
            channel_info["channel_title"] = getattr(chat_obj, "title", None)
            channel_info["channel_username"] = getattr(chat_obj, "username", None)
            bot_id = getattr(bot, "id", None) or (bot_info or {}).get("id")
            if bot_id:
                m = _run_coro(bot.get_chat_member(chat_id=target_chan, user_id=bot_id), timeout=10.0)
                channel_info["bot_status_in_channel"] = getattr(m, "status", None)
        except Exception as c_exc:
            channel_info["channel_error"] = f"{type(c_exc).__name__}: {str(c_exc)}"

    sim_result = None
    if query_params.get("simulate", [""])[0].lower() in ("1", "true", "yes") and app is not None:
        try:
            from telegram import Chat, Message, User
            from datetime import datetime, timezone
            s_uid = 999999001
            u = User(id=s_uid, first_name="DiagTester", is_bot=False, username="diag_tester")
            c = Chat(id=s_uid, type="private")
            m = Message(message_id=1, date=datetime.now(timezone.utc), chat=c, from_user=u, text="/start")
            upd = Update(update_id=s_uid, message=m)
            _run_coro(_process_update_with_persistence(app, upd), timeout=15.0)
            sim_result = {"status": "ok", "processed": True}
        except Exception as sim_exc:
            sim_result = {"status": "error", "error": f"{type(sim_exc).__name__}: {str(sim_exc)}"}

    response_payload = {
        "ok": bool(wh_info and wh_info.get("url") == expected_url and not wh_info.get("last_error_message")),
        "bot": bot_info,
        "bot_error": bot_error,
        "webhook": wh_info,
        "webhook_error": wh_error,
        "config": {
            "expected_url": expected_url,
            "secret_token_configured": bool(clean_secret),
            "secret_token_length": len(clean_secret),
            "bot_token_present": bool(raw_token),
            "bot_token_prefix": token_prefix,
            "webhook_url_env": os.getenv("WEBHOOK_URL"),
            "render_url_env": os.getenv("RENDER_EXTERNAL_URL"),
        },
        "channel_guard": channel_info,
        "self_healing": {
            "triggered": bool(needs_re_reg),
            "url_mismatch": url_mismatch,
            "registration_success": re_reg_result,
        },
        "simulated_update": sim_result,
    }
    return 200, base_headers, json.dumps(response_payload, indent=2, default=str).encode("utf-8")


def handle_webhook_request(
    method: str,
    path: str,
    headers: Mapping[str, str],
    body_bytes: bytes,
) -> Tuple[int, Dict[str, str], bytes]:
    """
    Processes an incoming HTTP request cleanly without tying business logic
    to a specific serverless or ASGI web framework.
    Returns `(status_code, response_headers, response_body_bytes)`.
    """
    norm_method = (method or "GET").upper()
    norm_path = (path or "/").split("?", 1)[0].rstrip("/") or "/"
    base_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        **_build_cors_headers(headers),
    }

    # 1. Health check & status probes (< 5ms, zero DB reads)
    if norm_method in ("GET", "HEAD"):
        if norm_path in ("/", "/health", "/healthz", "/webhook", "/api/webhook"):
            return 200, base_headers, b"" if norm_method == "HEAD" else _get_health_json()

    # 1b. Diagnostic Webhook Status & Self-Healing Endpoint
    if norm_path in ("/api/webhook/status", "/webhook/status", "/api/diag/webhook"):
        if norm_method not in ("GET", "POST", "HEAD"):
            return 405, base_headers, json.dumps({"error": "method_not_allowed"}).encode("utf-8")
        if norm_method == "HEAD":
            return 200, base_headers, b""
        return _handle_webhook_status_request(
            method=norm_method,
            path=path,
            headers=headers,
            body_bytes=body_bytes,
            base_headers=base_headers,
        )

    # 1c. Google Play Real-Time Developer Notifications (RTDN) webhook routes
    if norm_path in ("/api/rtdn", "/api/google-play/rtdn", "/api/google-play/notifications"):
        if norm_method == "GET":
            return 200, base_headers, json.dumps({"status": "ok", "service": "google_play_rtdn"}).encode("utf-8")
        if norm_method != "POST":
            return 405, base_headers, json.dumps({"error": "method_not_allowed"}).encode("utf-8")
        return _handle_google_play_rtdn_request(body_bytes=body_bytes, headers=headers, base_headers=base_headers)

    # 2. Admin API routes (/api/admin or /api/admin/*)
    if norm_path == "/api/admin" or norm_path.startswith("/api/admin/"):
        if not _is_feature_enabled("admin_api", default=True):
            return 404, base_headers, json.dumps({"error": "not_found", "message": "Admin API is disabled."}).encode("utf-8")
        if norm_method not in ("GET", "POST", "OPTIONS", "HEAD", "PUT", "DELETE", "PATCH"):
            return 405, base_headers, json.dumps({"error": "method_not_allowed"}).encode("utf-8")
        return dispatch_admin_api_request(
            method=norm_method,
            path=path,
            headers=headers,
            body_bytes=body_bytes,
        )

    # 3. Static frontend assets (/admin/assets/* and /assets/* for relative ./assets/ base)
    if norm_path in ("/admin/assets", "/admin/assets/", "/assets", "/assets/"):
        return (
            404,
            base_headers,
            b"" if norm_method == "HEAD" else json.dumps({"error": "not_found"}).encode("utf-8"),
        )

    if norm_path.startswith("/admin/assets/") or norm_path.startswith("/assets/"):
        if not _is_feature_enabled("admin_panel", default=True):
            return 404, base_headers, json.dumps({"error": "not_found", "message": "Admin panel is disabled."}).encode("utf-8")
        if norm_method not in ("GET", "HEAD"):
            return 405, base_headers, json.dumps({"error": "method_not_allowed"}).encode("utf-8")
        prefix = "/admin/assets/" if norm_path.startswith("/admin/assets/") else "/assets/"
        return _serve_admin_static_asset(
            rel_path=norm_path[len(prefix):],
            method=norm_method,
            base_headers=base_headers,
        )

    # 4. Admin SPA fallback (/admin or /admin/*)
    if norm_path == "/admin" or norm_path.startswith("/admin/"):
        if not _is_feature_enabled("admin_panel", default=True):
            return 404, base_headers, json.dumps({"error": "not_found", "message": "Admin panel is disabled."}).encode("utf-8")
        if norm_method not in ("GET", "HEAD"):
            return 405, base_headers, json.dumps({"error": "method_not_allowed"}).encode("utf-8")
        return _serve_admin_spa_fallback(
            method=norm_method,
            base_headers=base_headers,
        )

    # 5. Non-GET/HEAD request on /health returns 405
    if norm_path == "/health":
        return 405, base_headers, json.dumps({"error": "method_not_allowed"}).encode("utf-8")

    # 6. Telegram Webhook routes
    if norm_path not in ("/", "/webhook", "/api/webhook"):
        return (
            404,
            base_headers,
            b"" if norm_method == "HEAD" else json.dumps({"error": "not_found"}).encode("utf-8"),
        )

    if norm_method != "POST":
        return 405, base_headers, json.dumps({"error": "method_not_allowed"}).encode("utf-8")

    expected_secret = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET_TOKEN") or "").strip().strip("'\"").strip()
    allow_insecure = os.getenv("ALLOW_INSECURE_WEBHOOK_IN_TESTS", "").strip().lower() in ("true", "1", "yes")
    if not expected_secret:
        if not allow_insecure:
            logger.error("Rejected webhook POST: TELEGRAM_WEBHOOK_SECRET is not configured.")
            return (
                500,
                base_headers,
                json.dumps({"ok": False, "error": "webhook_secret_unconfigured"}).encode("utf-8"),
            )
    else:
        provided_secret = _lookup_header(headers, "X-Telegram-Bot-Api-Secret-Token").strip()
        if not provided_secret or not hmac.compare_digest(provided_secret, expected_secret):
            logger.warning("Rejected webhook POST due to invalid or missing secret token.")
            return 403, base_headers, json.dumps({"error": "forbidden"}).encode("utf-8")

    if len(body_bytes) > MAX_WEBHOOK_BODY_BYTES:
        return 413, base_headers, json.dumps({"error": "payload_too_large"}).encode("utf-8")

    try:
        update_data = json.loads(body_bytes.decode("utf-8"))
    except Exception:
        return 400, base_headers, json.dumps({"error": "invalid_json"}).encode("utf-8")

    if not isinstance(update_data, dict):
        return 400, base_headers, json.dumps({"error": "invalid_payload"}).encode("utf-8")

    raw_uid = update_data.get("update_id")
    if raw_uid is None or isinstance(raw_uid, bool) or not isinstance(raw_uid, int) or raw_uid < 0:
        return 400, base_headers, json.dumps({"error": "missing_or_invalid_update_id"}).encode("utf-8")
    update_id = raw_uid

    repo = None
    claim_token: Optional[str] = None
    processing_succeeded = False
    try:
        repo = get_webhook_repository()
        if repo is not None:
            if hasattr(repo, "claim_webhook_update"):
                claimed, current_status, claim_token = repo.claim_webhook_update(
                    update_id, lease_seconds=get_webhook_lease_seconds()
                )
            else:
                claimed = repo.mark_webhook_update_processed(update_id)
                current_status = "COMPLETED" if not claimed else "PROCESSING"
            if not claimed:
                if str(current_status).upper() == "COMPLETED":
                    logger.info(
                        "Ignored duplicate Telegram webhook update_id=%s (status=COMPLETED)",
                        update_id,
                    )
                    return (
                        200,
                        base_headers,
                        json.dumps(
                            {"ok": True, "duplicate": True, "status": "COMPLETED", "update_id": update_id}
                        ).encode("utf-8"),
                    )
                logger.info(
                    "Webhook update_id=%s currently PROCESSING; returning retryable 409.",
                    update_id,
                )
                return (
                    409,
                    base_headers,
                    json.dumps(
                        {"ok": False, "in_progress": True, "status": current_status, "update_id": update_id}
                    ).encode("utf-8"),
                )

        with _request_lock:
            app = get_webhook_application()
        update = Update.de_json(update_data, getattr(app, "bot", None))
        import concurrent.futures as _cf
        loop = _get_or_start_loop()
        future = asyncio.run_coroutine_threadsafe(_process_update_with_persistence(app, update), loop)
        try:
            inline_wait = max(0.02, float(os.getenv("WEBHOOK_INLINE_WAIT_SECONDS", "0.25")))
        except ValueError:
            inline_wait = 0.25
        try:
            future.result(timeout=inline_wait)
            processing_succeeded = True
            if repo is not None and claim_token is not None and hasattr(repo, "complete_webhook_update"):
                if not repo.complete_webhook_update(update_id, claim_token):
                    logger.warning("Lost ownership of webhook update_id=%s before completion.", update_id)
                    return 500, base_headers, json.dumps({"error": "claim_lost"}).encode("utf-8")
            return 200, base_headers, json.dumps({"ok": True, "update_id": update_id}).encode("utf-8")
        except _cf.TimeoutError:
            # Update is still executing asynchronously on the persistent event loop;
            # return 200 OK immediately so Telegram does not retry and cause a retry storm.
            def _on_bg_update_done(fut: Any) -> None:
                try:
                    fut.result()
                    if repo is not None and claim_token is not None and hasattr(repo, "complete_webhook_update"):
                        repo.complete_webhook_update(update_id, claim_token)
                except Exception as bg_exc:
                    logger.exception("Async webhook update_id=%s failed: %s", update_id, type(bg_exc).__name__)
                    if repo is not None and claim_token is not None and hasattr(repo, "fail_webhook_update"):
                        try:
                            repo.fail_webhook_update(update_id, claim_token, error_type=type(bg_exc).__name__)
                        except Exception:
                            pass

            future.add_done_callback(_on_bg_update_done)
            processing_succeeded = True
            return 200, base_headers, json.dumps({"ok": True, "update_id": update_id, "queued": True}).encode("utf-8")
    except Exception as exc:
        logger.exception("Error processing webhook update_id=%s: %s", update_id, type(exc).__name__)
        if repo is not None and not processing_succeeded and claim_token is not None and hasattr(repo, "fail_webhook_update"):
            try:
                repo.fail_webhook_update(update_id, claim_token, error_type=type(exc).__name__)
            except Exception as fail_exc:
                logger.warning("Could not mark webhook update_id=%s FAILED: %s", update_id, type(fail_exc).__name__)
        return 500, base_headers, json.dumps({"error": "internal_error"}).encode("utf-8")


class WebhookHTTPRequestHandler(BaseHTTPRequestHandler):
    """Reusable BaseHTTPRequestHandler for containerized and standalone HTTP webhook servers."""

    server_version = "PlayOrderBot-Webhook/1.0"

    def _dispatch(self, method: str) -> None:
        raw_len = self.headers.get("Content-Length") or "0"
        try:
            content_len = max(0, int(raw_len))
        except ValueError:
            content_len = 0

        raw_req_path = (getattr(self, "path", "/") or "/").split("?", 1)[0].rstrip("/")
        if raw_req_path == "/api/admin/database/restore":
            max_allowed_bytes = MAX_DB_RESTORE_BODY_BYTES
        elif raw_req_path == "/api/admin/video-tutorials/upload":
            max_allowed_bytes = MAX_VIDEO_UPLOAD_BODY_BYTES
        else:
            max_allowed_bytes = MAX_WEBHOOK_BODY_BYTES

        if content_len > max_allowed_bytes:
            body = b""
            status = 413
            resp_headers = {
                "Content-Type": "application/json; charset=utf-8",
                **_build_cors_headers(getattr(self, "headers", None)),
            }
            resp_body = json.dumps({
                "ok": False,
                "success": False,
                "error": "payload_too_large",
                "message": "Uploaded file exceeds the maximum allowed upload size limit.",
            }).encode("utf-8")
        else:
            try:
                body = self.rfile.read(content_len) if content_len > 0 else b""
            except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                return
            headers_dict = {k: v for k, v in self.headers.items()} if self.headers else {}
            try:
                status, resp_headers, resp_body = handle_webhook_request(
                    method=method,
                    path=getattr(self, "path", "/"),
                    headers=headers_dict,
                    body_bytes=body,
                )
            except Exception as exc:
                logger.exception("Unhandled error in webhook HTTP handler for %s %s: %s", method, getattr(self, "path", "/"), exc)
                status = 500
                resp_headers = {
                    "Content-Type": "application/json; charset=utf-8",
                    "X-Content-Type-Options": "nosniff",
                    **_build_cors_headers(headers_dict),
                }
                resp_body = json.dumps({"error": "internal_error", "message": f"{type(exc).__name__}: {str(exc)}"}).encode("utf-8")

        try:
            resp_headers, resp_body = _maybe_gzip_response(
                method=method,
                path=getattr(self, "path", "/"),
                request_headers=getattr(self, "headers", None),
                resp_headers=resp_headers,
                resp_body=resp_body,
            )
            self.send_response(status)
            for hk, hv in resp_headers.items():
                self.send_header(hk, hv)
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            if resp_body and method != "HEAD":
                self.wfile.write(resp_body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            # Client disconnected mid-response; absorb silently to keep worker threads clean
            return

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_OPTIONS(self) -> None:
        self._dispatch("OPTIONS")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("%s - %s", self.address_string(), format % args)


def run_webhook_server(host: str = "0.0.0.0", port: Optional[int] = None) -> None:
    """Starts a standalone threaded HTTP webhook server (for HF Spaces / Docker containers or VPS)."""
    if port is None:
        raw_port = (os.getenv("PORT") or "7860").strip()
        try:
            port = int(raw_port)
            if not (1 <= port <= 65535):
                port = 7860
        except ValueError:
            port = 7860
    expected_secret = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET_TOKEN") or "").strip().strip("'\"").strip()
    allow_insecure = os.getenv("ALLOW_INSECURE_WEBHOOK_IN_TESTS", "").strip().lower() in ("true", "1", "yes")
    if not expected_secret and not allow_insecure:
        raise RuntimeError(
            "TELEGRAM_WEBHOOK_SECRET must be configured before starting the webhook server."
        )

    # Bind 0.0.0.0:$PORT immediately so Render health checks (/health, /healthz, /) respond 200 OK right away
    # without waiting on Telegram API / backup restore / order reconciliation.
    WebhookHTTPRequestHandler.timeout = 30.0
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((host, port), WebhookHTTPRequestHandler)
    server.daemon_threads = True

    if threading.current_thread() is threading.main_thread():
        def _handle_stop_signal(signum: int, _frame: Any) -> None:
            logger.info("Received signal %s; initiating graceful webhook shutdown...", signum)
            threading.Thread(target=server.shutdown, daemon=True).start()

        signal.signal(signal.SIGINT, _handle_stop_signal)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _handle_stop_signal)

    logger.info("PlayOrderBot HTTP webhook server listening on %s:%s", host, port)
    stop_event = threading.Event()

    def _bg_startup_init() -> None:
        if stop_event.is_set():
            return
        app = None
        try:
            app = get_webhook_application()
        except Exception as init_exc:
            logger.exception("Background webhook application initialization failed: %s", init_exc)

        if stop_event.is_set():
            return
        if app is not None:
            try:
                bd = getattr(app, "bot_data", None) or {}
                l_svc = bd.get("ledger_service")
                if l_svc is not None and hasattr(l_svc, "reconcile_all_user_balances"):
                    l_svc.reconcile_all_user_balances()
            except Exception as rec_exc:
                logger.warning("Startup balance reconciliation note: %s", rec_exc)
            try:
                register_webhook_sync(app, secret_token=expected_secret)
            except Exception as reg_exc:
                logger.warning("Initial register_webhook_sync note: %s", reg_exc)

        # Background retry worker after server starts to ensure registration succeeded
        def _bg_registration_verifier() -> None:
            if os.getenv("DISABLE_BACKGROUND_STARTUP_VERIFIER", "").strip().lower() in ("1", "true", "yes"):
                return
            if stop_event.wait(timeout=4.0):
                return
            try:
                active_app = app or get_webhook_application()
                bot = getattr(active_app, "bot", active_app)
                target_url = resolve_webhook_url() or "https://sheikh-ibrahim-playorderbot-client.onrender.com/webhook"
                clean_sec = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET_TOKEN") or "").strip().strip("'\"").strip()
                wh = _run_coro(bot.get_webhook_info(), timeout=15.0)
                if not getattr(wh, "url", None) or wh.url != target_url:
                    logger.info("Background verifier detected unregistered/mismatched webhook; registering now...")
                    register_webhook_sync(active_app, raw_url=target_url, secret_token=clean_sec)
            except Exception as v_exc:
                logger.warning("Background webhook verifier error: %s", v_exc)

        threading.Thread(target=_bg_registration_verifier, name="bg-webhook-verifier", daemon=True).start()

        # Background live refund watcher: polls Google Play Voided Purchases API + live orders.get sequentially
        def _bg_refund_watcher() -> None:
            try:
                if os.getenv("DISABLE_BACKGROUND_REFUND_SYNC", "").strip().lower() in ("1", "true", "yes"):
                    return
                try:
                    interval = max(60.0, float(os.getenv("REFUND_POLL_INTERVAL_SECONDS", "86400")))
                except ValueError:
                    interval = 86400.0
                try:
                    max_live_verify = max(1, int(os.getenv("REFUND_WATCHER_MAX_LIVE_VERIFY", "200")))
                except ValueError:
                    max_live_verify = 200
                try:
                    startup_delay = max(0.0, float(os.getenv("REFUND_WATCHER_STARTUP_DELAY_SECONDS", "300")))
                except ValueError:
                    startup_delay = 300.0
                if stop_event.wait(timeout=startup_delay):
                    return
                logger.info("Background immediate refund watcher started (interval=%ss, startup_delay=%ss).", interval, startup_delay)
                while not stop_event.is_set():
                    try:
                        active_app = app or get_webhook_application()
                        bd = getattr(active_app, "bot_data", None) or {}
                        ord_svc = bd.get("order_service")
                        if ord_svc is not None and hasattr(ord_svc, "reconcile_voided_purchases"):
                            gp_svc = getattr(ord_svc, "google_play_service", None)
                            if gp_svc is not None and gp_svc.has_credentials():
                                stats = ord_svc.reconcile_voided_purchases(also_verify_recent_orders=True, max_live_verify=max_live_verify)
                                if stats.get("refunded", 0) > 0:
                                    logger.info("Background refund watcher detected & processed %s refund(s).", stats.get("refunded"))
                    except Exception as r_exc:
                        logger.warning("Background refund watcher iteration error: %s", r_exc)
                    if stop_event.wait(timeout=interval):
                        break
            except Exception as outer_exc:
                logger.warning("Background refund watcher exited safely: %s", outer_exc)

        threading.Thread(target=_bg_refund_watcher, name="bg-refund-watcher", daemon=True).start()

    threading.Thread(target=_bg_startup_init, name="bg-webhook-startup", daemon=True).start()

    try:
        server.serve_forever()
    finally:
        stop_event.set()
        server.server_close()
        _shutdown_webhook_runtime()


def start_local_admin_http_server(
    application: Any,
    firestore_repo: Optional[Any] = None,
    host: str = "0.0.0.0",
    port: int = 8080,
) -> Optional[ThreadingHTTPServer]:
    """
    Starts the full PlayOrderBot HTTP API + static Admin Control Center server in a
    background thread for polling mode (`WEBHOOK_MODE=false`) without registering a
    Telegram webhook. Serves `/api/admin/*`, `/health`, and `web/dist` at `/`.
    """
    global _bot_app, _firestore_repo
    with _state_lock:
        _bot_app = application
        if firestore_repo is not None:
            _firestore_repo = firestore_repo

    WebhookHTTPRequestHandler.timeout = 30.0
    ThreadingHTTPServer.allow_reuse_address = True
    try:
        server = ThreadingHTTPServer((host, int(port)), WebhookHTTPRequestHandler)
        server.daemon_threads = True
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.5},
            name="local-admin-http-server",
            daemon=True,
        )
        thread.start()
        logger.info("Local Admin & Health HTTP server listening on %s:%s (API + UI enabled)", host, port)
        return server
    except Exception as exc:
        logger.warning("Failed to start local admin HTTP server on %s:%s: %s", host, port, exc)
        return None


def stop_local_admin_http_server(server: Optional[ThreadingHTTPServer]) -> None:
    """Stops the background local Admin HTTP server cleanly."""
    if server is None:
        return
    try:
        server.shutdown()
        server.server_close()
    except Exception as exc:
        logger.warning("Error stopping local admin HTTP server: %s", exc)

