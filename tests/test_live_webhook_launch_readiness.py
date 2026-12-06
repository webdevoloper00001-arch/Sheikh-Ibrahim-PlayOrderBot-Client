"""
Live Webhook & Cloud Firestore Launch Readiness Tests for PlayOrderBot.

Covers:
1. Strict Cloud Firestore fail-fast behavior (never silently degrades to in-memory when USE_FIRESTORE=true)
2. External credential resolution (FIREBASE_SERVICE_ACCOUNT_JSON inline & base64, FIREBASE_PROJECT_ID)
3. FirestoreBotPersistence JSON serialization of user_data and ConversationHandler states across cold restarts
4. HTTP webhook entrypoint (`app.webhook.WebhookHTTPRequestHandler`), secret validation,
   idempotent update_id deduplication, health probes, and persistent asyncio loop safety
5. Container deployment readiness (`requirements.txt`, `Dockerfile`, `.dockerignore`) and Python 3.12 typing safety
"""

import base64
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.database.bot_persistence import FirestoreBotPersistence
from app.database.firestore_repo import FirestoreRepository, _parse_service_account_json_env
from app.webhook import (
    WebhookHTTPRequestHandler,
    handle_webhook_request,
    reset_webhook_runtime,
)
from bot import create_application


def _run_async_direct(coro):
    """Drives coroutine without creating loopback socketpairs inside sandbox."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class _MockSocket:
    def __init__(self, raw_request: bytes) -> None:
        self._in = io.BytesIO(raw_request)
        self.out = io.BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        return self.out if "w" in mode else self._in

    def sendall(self, data: bytes) -> None:
        self.out.write(data)


def _simulate_handler(raw_request: bytes, handler_cls=WebhookHTTPRequestHandler):
    sock = _MockSocket(raw_request)
    handler_cls(sock, ("127.0.0.1", 9000), None)
    raw = sock.out.getvalue().decode("utf-8", errors="replace")
    head, body = raw.split("\r\n\r\n", 1) if "\r\n\r\n" in raw else (raw, "")
    status_line = head.splitlines()[0] if head else ""
    parts = status_line.split(" ")
    code = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 500
    return code, head, body


class TestLiveWebhookLaunchReadiness(unittest.TestCase):
    def setUp(self) -> None:
        reset_webhook_runtime()
        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)

    def tearDown(self) -> None:
        reset_webhook_runtime()

    def test_01_project_id_env_and_service_account_parsing(self):
        """Respects FIREBASE_PROJECT_ID and parses both raw JSON and base64 SA strings."""
        sample_sa = {
            "type": "service_account",
            "project_id": "playorderbot-a371b",
            "private_key_id": "key123",
            "private_key": "-----BEGIN PRIVATE KEY-----\\nFAKE\\n-----END PRIVATE KEY-----\\n",
            "client_email": "firebase-adminsdk@playorderbot-a371b.iam.gserviceaccount.com",
        }
        raw_str = json.dumps(sample_sa)
        b64_str = base64.b64encode(raw_str.encode("utf-8")).decode("ascii")

        parsed_raw, _ = _parse_service_account_json_env(raw_str)
        parsed_b64, _ = _parse_service_account_json_env(b64_str)
        self.assertIsNotNone(parsed_raw)
        self.assertIsNotNone(parsed_b64)
        self.assertIn("\nFAKE\n", parsed_raw["private_key"])
        self.assertIn("\nFAKE\n", parsed_b64["private_key"])

        with patch.dict(os.environ, {"FIREBASE_PROJECT_ID": "custom-proj-123"}):
            r = FirestoreRepository(use_mock=True)
            self.assertEqual(r.project_id, "custom-proj-123")

    def test_02_strict_firestore_fails_loudly_instead_of_mock_fallback(self):
        """When USE_FIRESTORE=true fails to connect, startup must raise instead of falling back to mock."""
        with patch.dict(
            os.environ,
            {
                "TELEGRAM_BOT_TOKEN": "123456:TEST_TOKEN",
                "USE_FIRESTORE": "true",
                "FIRESTORE_ALLOW_MOCK": "false",
                "FIREBASE_SERVICE_ACCOUNT_JSON": "not_valid_json",
            },
            clear=False,
        ):
            os.environ.pop("FIRESTORE_EMULATOR_HOST", None)
            with self.assertRaises(RuntimeError):
                FirestoreRepository()
            with self.assertRaises(RuntimeError):
                create_application()

    def test_03_mock_verify_connection_reports_not_live(self):
        """verify_connection never misreports in-memory mock mode as a live Firestore connection."""
        # Mock ADC unavailable -> fallback / error still fail-fast; when ADC is available, ADC is preferred over local file
        from app.database.firestore_repo import _resolve_firestore_credentials

        fake_adc_cred = MagicMock()
        with patch("google.auth.default", return_value=(fake_adc_cred, "playorderbot-a371b")):
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FIREBASE_SERVICE_ACCOUNT_JSON", None)
                os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS_JSON", None)
                os.environ.pop("FIREBASE_SERVICE_ACCOUNT_FILE", None)
                creds, proj, src = _resolve_firestore_credentials()
                self.assertIs(creds, fake_adc_cred)
                self.assertEqual(proj, "playorderbot-a371b")
                self.assertEqual(src, "adc_default")

        # Expired order cannot receive reward even on direct atomic_credit_order call
        self.repo.create_order({"order_code": "ORD-EXP-DIRECT", "user_id": 777, "is_expired": True, "verification_status": "ORDER_EXPIRED"})
        self.assertFalse(self.repo.atomic_credit_order(777, "ORD-EXP-DIRECT", 6000, "GPC"))
        self.assertFalse(self.repo.atomic_credit_order(777, "ORD-EXP-DIRECT-2", 6000, "GPC", order_updates={"is_expired": True}))

        # Verify Firebase Admin SDK initializes cleanly for emulator host without ADC/key files
        with patch.dict(os.environ, {}, clear=False):
            emu_repo = FirestoreRepository(project_id="playorderbot-a371b", emulator_host="127.0.0.1:8080")
            self.assertFalse(emu_repo.use_mock)
            self.assertEqual(emu_repo.auth_source, "emulator")
            self.assertIsNotNone(emu_repo.firebase_app)
            self.assertIsNotNone(emu_repo.client)

        # Verify verify_connection reports mock mode cleanly
        ok, msg = self.repo.verify_connection()
        self.assertFalse(ok)
        self.assertIn("mock mode", msg.lower())

    def test_04_firestore_bot_persistence_survives_cold_restart(self):
        """FirestoreBotPersistence persists user_data & ConversationHandler states across fresh instances."""

        async def _exercise():
            p1 = FirestoreBotPersistence(self.repo)
            await p1.update_user_data(10101, {"lang": "bn", "awaiting_order_id": True})
            await p1.update_conversation("order_conv", (10101, 10101), 2)
            await p1.flush()

            # Fresh persistence instance simulates new cold-started serverless worker
            p2 = FirestoreBotPersistence(self.repo)
            reloaded_user = {}
            await p2.refresh_user_data(10101, reloaded_user)
            self.assertEqual(reloaded_user, {"lang": "bn", "awaiting_order_id": True})

            convs = await p2.get_conversations("order_conv")
            self.assertEqual(convs.get((10101, 10101)), 2)

            # Completing conversation cleans state
            await p2.update_conversation("order_conv", (10101, 10101), None)
            p3 = FirestoreBotPersistence(self.repo)
            convs3 = await p3.get_conversations("order_conv")
            self.assertEqual(convs3, {})

        _run_async_direct(_exercise())

    def test_05_create_application_attaches_firestore_persistence(self):
        """create_application attaches FirestoreBotPersistence when firestore_repo is supplied."""
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123456:TEST_TOKEN"}):
            app = create_application(firestore_repo=self.repo, is_webhook=True)
            self.assertIsInstance(app.persistence, FirestoreBotPersistence)
            self.assertIsNone(app.updater)

    def test_06_webhook_health_and_method_validation(self):
        """Webhook handler serves /health without secrets and rejects invalid methods/paths."""
        for route in ("/", "/health", "/api/webhook"):
            status, _, body = handle_webhook_request("GET", route, {}, b"")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body.decode("utf-8")), {"status": "ok", "service": "PlayOrderBot"})

        status_head, _, body_head = handle_webhook_request("HEAD", "/api/webhook", {}, b"")
        self.assertEqual(status_head, 200)
        self.assertEqual(body_head, b"")

        status_404, _, _ = handle_webhook_request("GET", "/secret-dump", {}, b"")
        self.assertEqual(status_404, 404)

        status_405, _, _ = handle_webhook_request("PUT", "/api/webhook", {}, b"{}")
        self.assertEqual(status_405, 405)

    def test_07_webhook_secret_dedup_and_warm_loop_reuse(self):
        """Validates secret token, invalid JSON, duplicate update_id protection, and warm event loop."""
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "top_secret_321"}):
            # Missing / wrong secret -> 403
            st_no, _, _ = handle_webhook_request("POST", "/api/webhook", {}, b'{"update_id": 1}')
            st_bad, _, _ = handle_webhook_request(
                "POST",
                "/api/webhook",
                {"X-Telegram-Bot-Api-Secret-Token": "wrong"},
                b'{"update_id": 1}',
            )
            self.assertEqual(st_no, 403)
            self.assertEqual(st_bad, 403)

            # Malformed JSON -> 400
            st_json, _, _ = handle_webhook_request(
                "POST",
                "/api/webhook",
                {"X-Telegram-Bot-Api-Secret-Token": "top_secret_321"},
                b"{bad json",
            )
            self.assertEqual(st_json, 400)

            mock_app = MagicMock()
            mock_app.bot = None
            mock_app.handlers = {}
            mock_app.persistence = None
            mock_app.process_update = AsyncMock()

            with (
                patch("app.webhook.get_webhook_repository", return_value=self.repo),
                patch("app.webhook.get_webhook_application", return_value=mock_app),
                patch("app.webhook._run_coro", side_effect=_run_async_direct),
            ):
                # Run 3 distinct updates sequentially to ensure persistent bg loop never closes
                for uid in (9001, 9002, 9003):
                    payload = json.dumps({"update_id": uid}).encode("utf-8")
                    st_ok, _, body_ok = handle_webhook_request(
                        "POST",
                        "/api/webhook",
                        {"x-telegram-bot-api-secret-token": "top_secret_321"},
                        payload,
                    )
                    self.assertEqual(st_ok, 200)
                    parsed = json.loads(body_ok.decode("utf-8"))
                    self.assertEqual(parsed, {"ok": True, "update_id": uid})

                self.assertEqual(mock_app.process_update.await_count, 3)

                # Duplicate delivery of update_id=9001 -> 200 duplicate=True without re-processing
                st_dup, _, body_dup = handle_webhook_request(
                    "POST",
                    "/api/webhook",
                    {"X-Telegram-Bot-Api-Secret-Token": "top_secret_321"},
                    json.dumps({"update_id": 9001}).encode("utf-8"),
                )
                self.assertEqual(st_dup, 200)
                self.assertEqual(
                    json.loads(body_dup.decode("utf-8")),
                    {"ok": True, "duplicate": True, "status": "COMPLETED", "update_id": 9001},
                )
                self.assertEqual(mock_app.process_update.await_count, 3)

    def test_08_webhook_http_socket_interface(self):
        """Verifies WebhookHTTPRequestHandler responds cleanly over raw HTTP wire on health & webhook paths."""
        for req_bytes in (
            b"GET /health HTTP/1.1\r\nHost: playorderbot.local\r\n\r\n",
            b"GET /webhook HTTP/1.1\r\nHost: playorderbot.local\r\n\r\n",
        ):
            code, head, body = _simulate_handler(
                req_bytes,
                handler_cls=WebhookHTTPRequestHandler,
            )
            self.assertEqual(code, 200)
            self.assertIn("application/json", head)
            self.assertEqual(json.loads(body), {"status": "ok", "service": "PlayOrderBot"})

    def test_09_container_deployment_files_and_annotation_safety(self):
        """Checks requirements.txt, Dockerfile, .dockerignore secret exclusions, and Python 3.12 annotation resolution."""
        import importlib
        import inspect
        import pkgutil
        import app

        req_text = Path("requirements.txt").read_text(encoding="utf-8")
        self.assertNotIn("firebase-admin", req_text)
        self.assertNotIn("google-cloud-firestore", req_text)
        self.assertIn("python-telegram-bot", req_text)

        dockerfile_text = Path("Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM python:3.12-slim", dockerfile_text)
        self.assertIn("EXPOSE 7860", dockerfile_text)
        self.assertIn("useradd -m -u 1000 user", dockerfile_text)
        self.assertIn("USER user", dockerfile_text)
        self.assertIn('CMD ["python", "bot.py"]', dockerfile_text)

        dockerignore_lines = {
            line.strip()
            for line in Path(".dockerignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        self.assertIn("secrets/", dockerignore_lines)
        self.assertIn(".env", dockerignore_lines)
        self.assertIn("tests/", dockerignore_lines)

        # Ensure every module, function, and class evaluates annotations cleanly (catches Python 3.12 NameErrors)
        mod_names = ["bot", "config"] + [
            name for _, name, _ in pkgutil.walk_packages(app.__path__, prefix="app.")
        ]
        for modname in mod_names:
            mod = importlib.import_module(modname)
            for _, obj in vars(mod).items():
                if getattr(obj, "__module__", None) != mod.__name__:
                    continue
                if inspect.isfunction(obj):
                    inspect.get_annotations(obj)
                elif inspect.isclass(obj):
                    inspect.get_annotations(obj)
                    for _, m_obj in vars(obj).items():
                        if inspect.isfunction(m_obj):
                            inspect.get_annotations(m_obj)

    def test_10_render_webhook_strict_firestore_and_startup_secret_enforcement(self):
        """Render webhook rejects DISABLE_DATABASE/USE_FIRESTORE=false and missing secret on startup."""
        from app.webhook import get_webhook_repository, run_webhook_server

        for bad_env in (
            {"DISABLE_DATABASE": "true", "USE_FIRESTORE": "true", "FIRESTORE_ALLOW_MOCK": "false"},
            {"DISABLE_DATABASE": "false", "USE_FIRESTORE": "false", "FIRESTORE_ALLOW_MOCK": "false"},
        ):
            with patch.dict(os.environ, bad_env, clear=False):
                reset_webhook_runtime()
                with self.assertRaises(RuntimeError):
                    get_webhook_repository()

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("TELEGRAM_WEBHOOK_SECRET", "WEBHOOK_SECRET_TOKEN", "ALLOW_INSECURE_WEBHOOK_IN_TESTS")
        }
        with patch.dict(os.environ, clean_env, clear=True):
            with self.assertRaises(RuntimeError):
                run_webhook_server(host="127.0.0.1", port=0)

    def test_11_render_secret_file_fallback_and_port_and_shutdown(self):
        """Supports Render /etc/secrets mount, $PORT webhook entry, and graceful _shutdown_webhook_runtime."""
        import tempfile
        import app.webhook as wh_mod
        from app.database.firestore_repo import _resolve_firestore_credentials
        from app.webhook import _shutdown_webhook_runtime

        sample_sa = {
            "type": "service_account",
            "project_id": "playorderbot-a371b",
            "private_key_id": "render_key_1",
            "private_key": "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQCtestonly0000\n-----END PRIVATE KEY-----\n",
            "client_email": "render-bot@playorderbot-a371b.iam.gserviceaccount.com",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_render_secret = Path(tmpdir) / "firebase-service-account.json"
            fake_render_secret.write_text(json.dumps(sample_sa), encoding="utf-8")

            orig_path_cls = Path

            def _patched_path(raw):
                if raw == "/etc/secrets/firebase-service-account.json":
                    return fake_render_secret
                return orig_path_cls(raw)

            clean_env = {
                k: v
                for k, v in os.environ.items()
                if k
                not in (
                    "FIREBASE_SERVICE_ACCOUNT_JSON",
                    "GOOGLE_APPLICATION_CREDENTIALS_JSON",
                    "FIREBASE_SERVICE_ACCOUNT_FILE",
                    "GOOGLE_APPLICATION_CREDENTIALS",
                )
            }
            with (
                patch.dict(os.environ, {**clean_env, "FIRESTORE_PREFER_ADC": "false"}, clear=True),
                patch("app.database.firestore_repo.Path", side_effect=_patched_path),
                patch(
                    "google.oauth2.service_account.Credentials.from_service_account_info",
                    return_value=MagicMock(),
                ),
            ):
                creds, proj, src = _resolve_firestore_credentials()
                self.assertIsNotNone(creds)
                self.assertEqual(proj, "playorderbot-a371b")
                self.assertEqual(src, "render:/etc/secrets/firebase-service-account.json")

        # Exercise Render $PORT parsing in bot.main() when WEBHOOK_MODE=true
        import bot as bot_mod

        with (
            patch.dict(os.environ, {"WEBHOOK_MODE": "true", "PORT": "10000"}),
            patch("app.webhook.run_webhook_server") as mock_run_srv,
        ):
            bot_mod.main()
            mock_run_srv.assert_called_once_with(host="0.0.0.0", port=10000)

        # Exercise raw HTTP health + root probes and graceful shutdown cleanup
        code_root, _, body_root = _simulate_handler(
            b"GET / HTTP/1.1\r\nHost: playorderbot.onrender.com\r\n\r\n",
            handler_cls=WebhookHTTPRequestHandler,
        )
        self.assertEqual(code_root, 200)
        self.assertEqual(json.loads(body_root), {"status": "ok", "service": "PlayOrderBot"})

        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.shutdown = AsyncMock()
        wh_mod._bot_app = mock_app
        wh_mod._firestore_repo = self.repo
        with patch("app.webhook._run_coro", side_effect=lambda coro, timeout=5.0: _run_async_direct(coro)):
            _shutdown_webhook_runtime()
        mock_app.shutdown.assert_awaited_once()
        self.assertIsNone(wh_mod._bot_app)
        self.assertIsNone(wh_mod._firestore_repo)


if __name__ == "__main__":
    unittest.main()
