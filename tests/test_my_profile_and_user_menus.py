"""
Unit tests for `👤 My Profile` (`ref_handle_my_profile` / `show_profile`) and adjacent
user menu handlers (`ref_handle_search_order_input`, `ref_handle_payment_history`).

Verifies:
1. Fresh user with underscores in Telegram name/username renders My Profile without error.
2. User with orders, balances, payouts, and saved payment methods (including special Markdown
   characters like underscores) renders My Profile cleanly—and falls back to plain text if
   Telegram rejects Markdown entities with BadRequest.
3. Search Order ID and Payment History handlers render cleanly without raising exceptions.
4. web/src/api/client.js remains completely untouched.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock


class _MockModule(types.ModuleType):
    def __getattr__(self, name):
        m = MagicMock()
        setattr(self, name, m)
        return m


class _FakeBadRequest(Exception):
    pass


for pkg_name in [
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "telegram.request",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if pkg_name not in sys.modules:
        mod = _MockModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

sys.modules["telegram.error"].BadRequest = _FakeBadRequest

from app.database.sqlite_repo import SQLiteRepository
from app.handlers.user_handlers import (
    ref_handle_my_profile,
    ref_handle_payment_history,
    ref_handle_search_order_input,
)
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "D22F7EDFFB8716E4BAF45830B1F005A40A9505BDD8463F9FC04BD1B47E0DC337"


class TestMyProfileAndUserMenus(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="pob_profile_test_"))
        self.db_file = self.tmp_dir / "data" / "profile_test.sqlite"
        self.repo = SQLiteRepository(db_path=self.db_file, use_mock=False)
        self.user_svc = UserService(firestore_repo=self.repo)
        self.ledger_svc = LedgerService(firestore_repo=self.repo)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.order_svc = OrderService(
            ledger_service=self.ledger_svc,
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
        )
        self.payout_svc = PayoutService(
            ledger_service=self.ledger_svc,
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
        )

    def tearDown(self) -> None:
        SQLiteRepository.invalidate_all_caches()
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _make_context(self) -> MagicMock:
        ctx = MagicMock()
        ctx.user_data = {"lang": "en"}
        ctx.bot_data = {
            "firestore_repo": self.repo,
            "user_service": self.user_svc,
            "ledger_service": self.ledger_svc,
            "settings_service": self.settings_svc,
            "order_service": self.order_svc,
            "payout_service": self.payout_svc,
        }
        return ctx

    def _make_update(self, uid: int, username: str, full_name: str, text: str = "👤 My Profile") -> MagicMock:
        upd = MagicMock()
        upd.callback_query = None
        upd.effective_user = MagicMock()
        upd.effective_user.id = uid
        upd.effective_user.username = username
        upd.effective_user.first_name = full_name
        upd.effective_user.last_name = ""
        upd.effective_user.full_name = full_name
        upd.effective_message = MagicMock()
        upd.effective_message.text = text
        upd.effective_message.reply_text = AsyncMock()
        return upd

    def test_01_my_profile_fresh_user_succeeds(self):
        ctx = self._make_context()
        upd = self._make_update(940001, "fresh_user_one", "Fresh_User_One")

        asyncio.run(ref_handle_my_profile(upd, ctx))

        upd.effective_message.reply_text.assert_awaited_once()
        sent_text = upd.effective_message.reply_text.call_args.args[0]
        self.assertIn("940001", sent_text)
        self.assertIn("Fresh_User_One", sent_text)

    def test_02_my_profile_with_orders_payouts_and_markdown_fallback(self):
        uid = 940002
        self.repo.get_or_create_user(uid, username="restored_user_2", first_name="Restored_User")
        self.repo._mock_data["balances"][str(uid)] = {"available_paisa": 15000, "pending_paisa": 5000}
        self.repo.create_order({
            "order_code": "ORD-PROF-1",
            "user_id": uid,
            "order_id_normalized": "GPA.4444-5555-6666-77777",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "item_type": "GPC",
            "reward_amount_minor": 15000,
        })
        self.user_svc.set_user_payment_method(uid, "bkash", "01712345678")

        ctx = self._make_context()
        upd = self._make_update(uid, "restored_user_2", "Restored_User_[VIP]")

        # Simulate Telegram rejecting Markdown entities on first attempt, then succeeding on plain-text fallback
        call_count = 0

        async def _flaky_markdown(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1 and kwargs.get("parse_mode") == "Markdown":
                raise _FakeBadRequest("Can't parse entities: can't find end of the entity")
            return MagicMock()

        upd.effective_message.reply_text = AsyncMock(side_effect=_flaky_markdown)
        asyncio.run(ref_handle_my_profile(upd, ctx))

        self.assertEqual(call_count, 2)
        fallback_kwargs = upd.effective_message.reply_text.call_args.kwargs
        self.assertIsNone(fallback_kwargs.get("parse_mode"))
        sent_text = upd.effective_message.reply_text.call_args.args[0]
        self.assertIn("01712345678", sent_text)

    def test_03_search_order_and_payment_history_succeed(self):
        uid = 940003
        self.repo.get_or_create_user(uid, username="search_user_3", first_name="SearchUser")
        self.repo.create_order({
            "order_code": "ORD-SRCH-1",
            "user_id": uid,
            "order_id_normalized": "GPA.5555-6666-7777-88888",
            "submission_status": "APPROVED",
            "item_type": "COUPON",
            "list_price": 1.99,
            "created_at": "2026-12-02 10:00:00",
        })

        ctx = self._make_context()
        upd_search = self._make_update(uid, "search_user_3", "SearchUser", text="GPA.5555-6666-7777-88888")
        asyncio.run(ref_handle_search_order_input(upd_search, ctx))
        upd_search.effective_message.reply_text.assert_awaited_once()

        upd_hist = self._make_update(uid, "search_user_3", "SearchUser", text="💸 Payment History")
        asyncio.run(ref_handle_payment_history(upd_hist, ctx))
        upd_hist.effective_message.reply_text.assert_awaited_once()

    def test_04_client_js_untouched(self):
        with open(os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js"), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_CLIENT_JS_SHA256)

    def test_05_admin_users_list_and_inspect_resolve_legacy_na_users(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        # Legacy User A: key/id is "user_950001", missing created_at, has updated_at
        self.repo._mock_data["users"]["user_950001"] = {
            "id": "user_950001",
            "telegram_id": 950001,
            "username": "legacy_a",
            "first_name": "LegacyA",
            "updated_at": "2026-11-25 10:00:00",
        }
        # Legacy User B: no timestamps on user doc, earliest order has created_at
        self.repo._mock_data["users"]["950002"] = {
            "id": 950002,
            "telegram_id": 950002,
            "username": "legacy_b",
            "first_name": "LegacyB",
        }
        self.repo.create_order({
            "order_code": "ORD-LEG-B1",
            "user_id": 950002,
            "order_id_normalized": "GPA.9500-0002-0001-00001",
            "submission_status": "APPROVED",
            "created_at": "2026-11-28 09:00:00",
        })
        # Legacy User C: no timestamps anywhere
        self.repo._mock_data["users"]["950003"] = {
            "id": 950003,
            "telegram_id": 950003,
            "username": "legacy_c",
            "first_name": "LegacyC",
        }

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889933
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "users_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 1. GET /api/admin/users returns canonical numeric IDs and non-empty created_at
        st_list, _, body_list = handle_admin_api_request(
            method="GET",
            path="/api/admin/users?limit=50&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_list, 200)
        users_map = {u["telegram_id"]: u for u in json.loads(body_list.decode("utf-8"))["users"]}
        self.assertEqual(users_map[950001]["created_at"], "2026-11-25 10:00:00")
        self.assertEqual(users_map[950002]["created_at"], "2026-11-28 09:00:00")
        self.assertTrue(bool(users_map[950003]["created_at"]))
        self.assertNotEqual(users_map[950003]["created_at"], "N/A")

        # 2. Inspect endpoints resolve both numeric ID and user_<id> cleanly
        for path in (
            "/api/admin/users/950001",
            "/api/admin/users/user_950001",
            "/api/admin/users/950001/full-profile",
            "/api/admin/users/user_950001/full-profile",
            "/api/admin/users/950002/full-profile",
            "/api/admin/users/950003/full-profile",
        ):
            st_p, _, body_p = handle_admin_api_request(
                method="GET",
                path=path,
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_p, 200, f"{path} failed: {body_p.decode('utf-8', errors='ignore')}")
            parsed_p = json.loads(body_p.decode("utf-8"))
            self.assertTrue(parsed_p.get("success"))
            obj = parsed_p.get("profile") or parsed_p.get("user")
            self.assertTrue(bool(obj.get("created_at")))

    def test_06_admin_users_missing_telegram_id_and_username_inspect(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        # 1. Username-only record (e.g. @popshotadmin) with no numeric ID anywhere
        self.repo._mock_data["users"]["admin_popshot"] = {
            "id": "",
            "telegram_id": None,
            "user_id": None,
            "username": "popshotadmin",
            "first_name": "Popshot Admin",
        }
        # 2. Record missing telegram_id on user doc, but present on order (@webdevoloper00001)
        self.repo._mock_data["users"]["webdev_doc"] = {
            "id": "",
            "telegram_id": None,
            "username": "@webdevoloper00001",
            "first_name": "WebDev",
        }
        self.repo.create_order({
            "order_code": "ORD-WEBDEV-1",
            "user_id": 777888999,
            "telegram_id": 777888999,
            "username": "webdevoloper00001",
            "order_id_normalized": "GPA.7778-8899-9000-00001",
            "submission_status": "APPROVED",
            "created_at": "2026-12-02 10:00:00",
        })
        # 3. Document-key-only user (@taseenus1)
        self.repo._mock_data["users"]["legacy_taseenus1"] = {
            "username": "taseenus1",
            "first_name": "Taseen",
        }

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889944
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "uid_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        st_list, _, body_list = handle_admin_api_request(
            method="GET",
            path="/api/admin/users?limit=50&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_list, 200)
        users_list = json.loads(body_list.decode("utf-8"))["users"]
        by_uname = {str(u.get("username") or "").lstrip("@").lower(): u for u in users_list}

        self.assertEqual(by_uname["webdevoloper00001"]["telegram_id"], 777888999)
        self.assertNotEqual(by_uname["popshotadmin"]["telegram_id"], "N/A")
        self.assertTrue(bool(by_uname["popshotadmin"]["telegram_id"]))
        self.assertNotEqual(by_uname["taseenus1"]["telegram_id"], "N/A")
        self.assertTrue(bool(by_uname["taseenus1"]["telegram_id"]))

        # Inspect works by username, recovered numeric ID, and document key
        for target in ("@popshotadmin", "popshotadmin", "777888999", "legacy_taseenus1", "taseenus1"):
            st_i, _, body_i = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users/{target}/full-profile",
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_i, 200, f"Inspect failed for {target}: {body_i.decode('utf-8', errors='ignore')}")
            self.assertTrue(json.loads(body_i.decode("utf-8")).get("success"))

    def test_07_my_profile_responds_immediately_without_blocking_on_refund_sync(self):
        import time as _time
        from app.handlers.user_handlers import show_profile

        def _slow_refund_sync(*args, **kwargs):
            _time.sleep(2.5)
            return {"checked": 10, "refunded": 0, "status": "COMPLETED"}

        self.order_svc.check_user_orders_for_refunds = _slow_refund_sync
        update = self._make_update(999123, "fast_user", "Fast User")
        ctx = self._make_context()
        ctx.bot_data["order_service"] = self.order_svc

        loop = asyncio.new_event_loop()
        try:
            t0 = _time.perf_counter()
            loop.run_until_complete(show_profile(update, ctx))
            elapsed = _time.perf_counter() - t0
        finally:
            pending = asyncio.all_tasks(loop)
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

        self.assertLess(elapsed, 1.0, f"My Profile blocked for {elapsed:.2f}s waiting on refund sync")
        update.effective_message.reply_text.assert_awaited()

    def test_08_all_menu_buttons_execute_fast_non_blocking(self):
        import time as _time
        from app.handlers.user_handlers import (
            ref_handle_contact_admin,
            ref_handle_help,
            ref_handle_menu_text_message,
            ref_handle_payment_method,
            ref_handle_search_order_input,
            ref_handle_withdraw,
        )

        # Ensure user exists and has a payment method so Withdraw & Payment Method exercise DB paths
        self.user_svc.get_or_create_user(999124, username="menu_fast_user", first_name="Menu")
        self.repo.update_user(999124, payment_methods=[{"id": "pm1", "type": "bkash", "number": "01700000000"}])

        # Slow down check_user_orders_for_refunds slightly (0.4s) to verify ref_handle_withdraw
        # runs it off the event loop via asyncio.to_thread and finishes well under 1.0s
        def _slow_refund(*args, **kwargs):
            _time.sleep(0.4)
            return {"checked": 1, "refunded": 0, "status": "COMPLETED"}

        self.order_svc.check_user_orders_for_refunds = _slow_refund

        ctx = self._make_context()
        ctx.bot_data["tutorial_service"] = MagicMock(list_tutorials=MagicMock(return_value=[]))

        async def _run_all():
            for fn, label in (
                (ref_handle_withdraw, "💸 Withdraw Balance"),
                (ref_handle_payment_method, "💳 Payment Method"),
                (ref_handle_contact_admin, "👨‍💼 Contact Admin"),
                (ref_handle_help, "❓ Help"),
                (ref_handle_menu_text_message, "🏠 Main Menu"),
            ):
                upd = self._make_update(999124, "menu_fast_user", "Menu Fast", text=label)
                t0 = _time.perf_counter()
                await fn(upd, ctx)
                elapsed = _time.perf_counter() - t0
                self.assertLess(elapsed, 1.0, f"{fn.__name__} took {elapsed:.2f}s (>=1.0s)")
                upd.effective_message.reply_text.assert_awaited()

            # Search Order ID input
            upd_search = self._make_update(999124, "menu_fast_user", "Menu Fast", text="GPA.0000-0000-0000-00000")
            t0 = _time.perf_counter()
            await ref_handle_search_order_input(upd_search, ctx)
            elapsed = _time.perf_counter() - t0
            self.assertLess(elapsed, 1.0, f"ref_handle_search_order_input took {elapsed:.2f}s (>=1.0s)")
            upd_search.effective_message.reply_text.assert_awaited()

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_run_all())
        finally:
            pending = asyncio.all_tasks(loop)
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def test_09_admin_users_directory_sorting(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        # Create 3 users with distinct balances, statuses, IDs, and joined timestamps
        for uid, uname, bal, status, created in (
            (100001, "user_zero", 0, "ACTIVE", "2026-11-20 10:00:00"),
            (100002, "user_high", 97080, "BLOCKED", "2026-11-22 10:00:00"),
            (100003, "user_mid", 25000, "SUSPENDED", "2026-11-21 10:00:00"),
        ):
            self.user_svc.get_or_create_user(uid, username=uname)
            self.repo.update_user(uid, account_status=status, status=status, created_at=created)
            self.repo.update_balances(uid, available_paisa=bal, balance_minor=bal)

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889955
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "sort_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        def _fetch(sort_by, sort_dir):
            st, _, body = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users?sort_by={sort_by}&sort_dir={sort_dir}&limit=20&offset=0",
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st, 200)
            return json.loads(body.decode("utf-8"))["users"]

        # Available Balance desc -> highest (970.80) first, 0.00 last
        by_bal_desc = _fetch("balance_minor", "desc")
        self.assertEqual([u["telegram_id"] for u in by_bal_desc], [100002, 100003, 100001])

        # Available Balance asc -> 0.00 first, 970.80 last
        by_bal_asc = _fetch("balance_minor", "asc")
        self.assertEqual([u["telegram_id"] for u in by_bal_asc], [100001, 100003, 100002])

        # Telegram ID asc / desc
        self.assertEqual([u["telegram_id"] for u in _fetch("user_id", "asc")], [100001, 100002, 100003])
        self.assertEqual([u["telegram_id"] for u in _fetch("user_id", "desc")], [100003, 100002, 100001])

        # Status asc -> ACTIVE, BLOCKED, SUSPENDED
        self.assertEqual([u["status"] for u in _fetch("status", "asc")], ["ACTIVE", "BLOCKED", "SUSPENDED"])

        # Joined desc -> newest first
        self.assertEqual([u["telegram_id"] for u in _fetch("created_at", "desc")], [100002, 100003, 100001])

    def test_10_webhook_server_binds_port_and_serves_health_immediately(self):
        import json
        import socket
        import threading
        import time as _time
        import urllib.request
        import app.webhook as wh_mod

        # Pick an ephemeral localhost port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        orig_get_app = wh_mod.get_webhook_application
        orig_reg = wh_mod.register_webhook_sync
        orig_secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET")
        orig_disable_refund = os.environ.get("DISABLE_BACKGROUND_REFUND_SYNC")
        orig_disable_verifier = os.environ.get("DISABLE_BACKGROUND_STARTUP_VERIFIER")
        started_servers = []
        orig_server_cls = wh_mod.ThreadingHTTPServer

        def _capturing_server(*args, **kwargs):
            srv = orig_server_cls(*args, **kwargs)
            started_servers.append(srv)
            return srv

        def _slow_get_app():
            _time.sleep(2.5)
            raise RuntimeError("Simulated slow/failing startup init")

        os.environ["TELEGRAM_WEBHOOK_SECRET"] = "test_secret_smoke_123"
        os.environ["DISABLE_BACKGROUND_REFUND_SYNC"] = "1"
        os.environ["DISABLE_BACKGROUND_STARTUP_VERIFIER"] = "1"
        wh_mod.get_webhook_application = _slow_get_app
        wh_mod.register_webhook_sync = lambda *a, **kw: True
        wh_mod.ThreadingHTTPServer = _capturing_server

        try:
            t = threading.Thread(
                target=wh_mod.run_webhook_server,
                kwargs={"host": "127.0.0.1", "port": port},
                daemon=True,
            )
            t0 = _time.perf_counter()
            t.start()

            # Wait up to 1.0s for /health to respond 200 OK even while get_webhook_application is blocked/failing
            resp_data = None
            last_err = None
            while _time.perf_counter() - t0 < 1.0:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.5) as resp:
                        self.assertEqual(resp.status, 200)
                        resp_data = json.loads(resp.read().decode("utf-8"))
                        break
                except Exception as exc:
                    last_err = exc
                    _time.sleep(0.05)

            elapsed = _time.perf_counter() - t0
            self.assertIsNotNone(resp_data, f"/health did not respond 200 OK within 1.0s: {last_err}")
            self.assertEqual(resp_data.get("status"), "ok")
            self.assertLess(elapsed, 1.0)
        finally:
            for srv in started_servers:
                try:
                    srv.shutdown()
                    srv.server_close()
                except Exception:
                    pass
            wh_mod.get_webhook_application = orig_get_app
            wh_mod.register_webhook_sync = orig_reg
            wh_mod.ThreadingHTTPServer = orig_server_cls
            if orig_secret is None:
                os.environ.pop("TELEGRAM_WEBHOOK_SECRET", None)
            else:
                os.environ["TELEGRAM_WEBHOOK_SECRET"] = orig_secret
            if orig_disable_refund is None:
                os.environ.pop("DISABLE_BACKGROUND_REFUND_SYNC", None)
            else:
                os.environ["DISABLE_BACKGROUND_REFUND_SYNC"] = orig_disable_refund
            if orig_disable_verifier is None:
                os.environ.pop("DISABLE_BACKGROUND_STARTUP_VERIFIER", None)
            else:
                os.environ["DISABLE_BACKGROUND_STARTUP_VERIFIER"] = orig_disable_verifier

    def test_11_admin_balance_adjustment_numeric_and_username(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        # User with username @webdevoloper0001 and canonical numeric telegram_id 777888999
        uid = 777888999
        self.user_svc.get_or_create_user(uid, username="webdevoloper0001", first_name="WebDev")
        # Legacy username-only user without numeric telegram_id
        self.repo._mock_data["users"]["orphan_stub"] = {
            "id": "",
            "telegram_id": None,
            "user_id": None,
            "username": "orphan_user",
            "first_name": "Orphan",
        }

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889966
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "super_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 1. Numeric telegram_id adjustment (+1000.00 BDT = 100000 paisa)
        st1, _, body1 = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{uid}/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({
                "amount_paisa": 100000,
                "direction": "CREDIT",
                "reason": "jhf",
                "reference_id": "",
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st1, 200, body1.decode("utf-8", errors="ignore"))
        p1 = json.loads(body1.decode("utf-8"))
        self.assertTrue(p1["success"])
        self.assertEqual(p1["new_balance_paisa"], 100000)

        # 2. @username adjustment (@webdevoloper0001, +1000.00 BDT)
        st2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@webdevoloper0001/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({
                "amount_paisa": 100000,
                "direction": "CREDIT",
                "reason": "jhf",
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st2, 200, body2.decode("utf-8", errors="ignore"))
        p2 = json.loads(body2.decode("utf-8"))
        self.assertTrue(p2["success"])
        self.assertEqual(p2["new_balance_paisa"], 200000)
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 200000)

        # 3. Existing handle-keyed user with no numeric telegram_id succeeds seamlessly via handle key (HTTP 200)
        st3, _, body3 = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@orphan_user/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({
                "amount_paisa": 100000,
                "direction": "CREDIT",
                "reason": "jhf",
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st3, 200, body3.decode("utf-8", errors="ignore"))
        self.assertEqual(json.loads(body3.decode("utf-8"))["new_balance_paisa"], 100000)

        # 4. Completely non-existent user returns 404 (never 500 ValueError)
        st4, _, body4 = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@nonexistent_nobody_999/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({
                "amount_paisa": 100000,
                "direction": "CREDIT",
                "reason": "jhf",
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st4, 404, body4.decode("utf-8", errors="ignore"))

    def test_12_reconcile_voided_purchases_parallel_and_skips_overlapping(self):
        import threading
        import time as _time
        from unittest.mock import MagicMock

        # 1. Verify ref_handle_withdraw returns in <0.5s even when check_user_orders_for_refunds sleeps 2.5s
        self.user_svc.get_or_create_user(999125, username="fast_withdraw_u", first_name="Fast")
        self.repo.update_user(999125, payment_methods=[{"id": "pm1", "type": "bkash", "number": "01700000001"}])

        def _very_slow_refund(*args, **kwargs):
            _time.sleep(2.5)
            return {"checked": 1, "refunded": 0, "status": "COMPLETED"}

        self.order_svc.check_user_orders_for_refunds = _very_slow_refund
        from app.handlers.user_handlers import ref_handle_withdraw
        upd = self._make_update(999125, "fast_withdraw_u", "Fast", text="💸 Withdraw Balance")
        ctx = self._make_context()

        loop = asyncio.new_event_loop()
        try:
            t0 = _time.perf_counter()
            loop.run_until_complete(ref_handle_withdraw(upd, ctx))
            elapsed = _time.perf_counter() - t0
        finally:
            pending = asyncio.all_tasks(loop)
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

        self.assertLess(elapsed, 0.5, f"ref_handle_withdraw blocked for {elapsed:.2f}s")
        upd.effective_message.reply_text.assert_awaited()

        # 2. Verify reconcile_voided_purchases runs in parallel AND skips overlapping runs
        gp_mock = MagicMock()
        gp_mock.has_credentials.return_value = True
        gp_mock.list_voided_purchases.return_value = {"voidedPurchases": []}
        self.order_svc.google_play_service = gp_mock

        for idx in range(6):
            self.repo.create_order({
                "order_code": f"ORD-PAR-{idx}",
                "user_id": 999125,
                "telegram_id": 999125,
                "order_id_normalized": f"GPA.9999-0000-0000-0000{idx}",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 7000,
                "created_at": f"2026-12-03 10:00:0{idx}",
            })

        entered = threading.Event()
        release = threading.Event()

        def _slow_sync(code, order_obj=None):
            entered.set()
            release.wait(timeout=2.0)
            return False, "OK", order_obj

        self.order_svc.sync_order_refund_status = _slow_sync
        results = []

        def _run_rec():
            results.append(self.order_svc.reconcile_voided_purchases(also_verify_recent_orders=True, max_live_verify=6))

        t1 = threading.Thread(target=_run_rec, daemon=True)
        t1.start()
        self.assertTrue(entered.wait(timeout=2.0))

        # Overlapping call must immediately return ALREADY_RUNNING without waiting
        overlap_res = self.order_svc.reconcile_voided_purchases(also_verify_recent_orders=True, max_live_verify=6)
        self.assertEqual(overlap_res.get("status"), "ALREADY_RUNNING")

        release.set()
        t1.join(timeout=3.0)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].get("status"), "COMPLETED")
        self.assertEqual(results[0].get("live_checked"), 6)

    def test_13_refund_reconcile_12h_cooldown_and_admin_force_bypass(self):
        from unittest.mock import MagicMock
        from app.services.order_service import OrderService

        gp_mock = MagicMock()
        gp_mock.has_credentials.return_value = True
        gp_mock.list_voided_purchases.return_value = {"voidedPurchases": []}
        self.order_svc.google_play_service = gp_mock

        # 1. First automatic run executes and persists last_refund_reconcile_at
        r1 = self.order_svc.reconcile_voided_purchases(also_verify_recent_orders=False)
        self.assertEqual(r1.get("status"), "COMPLETED")
        self.assertIsNotNone(self.repo.get_setting("last_refund_reconcile_at"))

        # 2. Immediate second automatic run (even from a fresh OrderService instance simulating restart)
        # must skip due to 12-hour (43200s) cooldown
        fresh_order_svc = OrderService(
            ledger_service=self.ledger_svc,
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
            google_play_service=gp_mock,
        )
        r2 = fresh_order_svc.reconcile_voided_purchases(also_verify_recent_orders=False)
        self.assertEqual(r2.get("status"), "COOLDOWN_SKIPPED")
        self.assertGreater(r2.get("next_run_in_seconds", 0), 3500)

        # 3. Manual Admin Panel sync (force=True) bypasses the 12-hour cooldown
        r3 = fresh_order_svc.reconcile_voided_purchases(also_verify_recent_orders=False, force=True)
        self.assertEqual(r3.get("status"), "COMPLETED")

    def test_14_confirm_withdrawal_callback_fast_non_blocking(self):
        import time as _time
        from app.handlers.user_handlers import ref_withdraw_callback

        uid = 999126
        self.user_svc.get_or_create_user(uid, username="wd_confirm_user", first_name="WD")
        self.repo.update_balances(uid, available_paisa=20000, balance_minor=20000)

        # Even if check_user_orders_for_refunds is slow, Confirm Withdrawal must NOT call/wait on it
        called_refund = []
        def _slow_refund(*args, **kwargs):
            called_refund.append(True)
            _time.sleep(5.0)
            return {"checked": 1, "refunded": 0}
        self.order_svc.check_user_orders_for_refunds = _slow_refund

        upd = MagicMock()
        upd.effective_user = MagicMock(id=uid, username="wd_confirm_user", first_name="WD", last_name="", full_name="WD")
        query = MagicMock()
        query.id = "cbq_wd_confirm_1"
        query.data = "withdraw_confirm"
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        upd.callback_query = query
        upd.effective_message = MagicMock()

        ctx = self._make_context()
        ctx.user_data = {
            "lang": "en",
            "withdraw_amount_paisa": 20000,
            "withdraw_method": "bKash",
            "withdraw_wallet": "01700000099",
            "withdraw_min_paisa": 5000,
        }

        loop = asyncio.new_event_loop()
        try:
            t0 = _time.perf_counter()
            loop.run_until_complete(ref_withdraw_callback(upd, ctx))
            elapsed = _time.perf_counter() - t0
        finally:
            pending = asyncio.all_tasks(loop)
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

        self.assertLess(elapsed, 1.0, f"Confirm Withdrawal took {elapsed:.2f}s (>=1.0s)")
        self.assertEqual(called_refund, [], "Confirm Withdrawal must not run live refund check")
        query.answer.assert_awaited()
        query.edit_message_text.assert_awaited()
        bal = self.repo.get_user_balance(uid)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["reserved_paisa"], 20000)

    def test_15_admin_custom_rates_username_and_partial_fields(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        uid = 666888999
        self.user_svc.get_or_create_user(uid, username="istehak2", first_name="Istehak")

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889977
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "rate_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 1. Save only GPC rate via @istehak2 (with coupon_rate blank)
        st1, _, b1 = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@istehak2/custom-rate",
            headers=headers,
            body_bytes=json.dumps({
                "custom_gpc_rate_bdt": "85",
                "custom_coupon_rate_bdt": "",
                "enabled": True,
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st1, 200, b1.decode("utf-8", errors="ignore"))
        p1 = json.loads(b1.decode("utf-8"))
        self.assertTrue(p1["success"])
        self.assertEqual(p1["custom_gpc_rate_bdt"], 85.0)
        self.assertTrue(p1["custom_rate_enabled"])

        # 2. Save only Coupon rate via numeric telegram_id (with gpc_rate null) -> preserves 85.0 GPC rate
        st2, _, b2 = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{uid}/custom-rate",
            headers=headers,
            body_bytes=json.dumps({
                "custom_gpc_rate_bdt": None,
                "custom_coupon_rate_bdt": 75,
                "enabled": True,
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st2, 200, b2.decode("utf-8", errors="ignore"))
        p2 = json.loads(b2.decode("utf-8"))
        self.assertEqual(p2["custom_gpc_rate_bdt"], 85.0)
        self.assertEqual(p2["custom_coupon_rate_bdt"], 75.0)

        # 3. Invalid non-numeric rate returns 400 (never 500 ValueError)
        st3, _, b3 = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@istehak2/custom-rate",
            headers=headers,
            body_bytes=json.dumps({"custom_gpc_rate_bdt": "abc"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st3, 400)
        self.assertNotIn("Internal server error", b3.decode("utf-8", errors="ignore"))

    def test_16_all_user_inspection_mutations_by_username_end_to_end(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        uid = 666889000
        self.user_svc.get_or_create_user(uid, username="istehak_e2e", first_name="Istehak E2E")
        self.assertEqual(self.user_svc.resolve_canonical_telegram_id("@istehak_e2e"), uid)
        self.assertEqual(self.user_svc.resolve_canonical_telegram_id(str(uid)), uid)

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889988
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "e2e_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 1. Custom Rate (toggle + reset) via @username
        st_cr, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@istehak_e2e/custom-rate",
            headers=headers,
            body_bytes=json.dumps({"custom_gpc_rate_bdt": 88, "custom_coupon_rate_bdt": 78, "enabled": True}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_cr, 200)
        st_rst, _, b_rst = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@istehak_e2e/custom-rate",
            headers=headers,
            body_bytes=json.dumps({"reset": True}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_rst, 200)
        self.assertFalse(json.loads(b_rst.decode("utf-8"))["custom_rate_enabled"])

        # 2. Adjust Reward / Balance via @username
        st_bal, _, b_bal = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@istehak_e2e/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({"amount_paisa": 50000, "direction": "CREDIT", "reason": "E2E test credit"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_bal, 200)
        self.assertEqual(json.loads(b_bal.decode("utf-8"))["new_balance_paisa"], 50000)

        # 3. Change Standing Status via @username
        st_st, _, b_st = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@istehak_e2e/status",
            headers=headers,
            body_bytes=json.dumps({"status": "SUSPENDED", "reason": "E2E standing test"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_st, 200)
        self.assertEqual(json.loads(b_st.decode("utf-8"))["status"], "SUSPENDED")

        # 4. Add Internal Note via @username
        st_n, _, b_n = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@istehak_e2e/notes",
            headers=headers,
            body_bytes=json.dumps({"note": "E2E internal admin note", "category": "GENERAL"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertIn(st_n, (200, 201))
        self.assertTrue(json.loads(b_n.decode("utf-8"))["success"])

    def test_17_popshotadmin_backfill_and_handle_keyed_mutations(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        # Scenario A: @popshotadmin stored with id="@popshotadmin" and matching ORD-0B2EC8D5 with user_id=856055334
        self.repo.client.collection("users").document("@popshotadmin").set({
            "id": "@popshotadmin",
            "telegram_id": None,
            "username": "popshotadmin",
            "first_name": "Popshot Admin",
        })
        self.repo.create_order({
            "order_code": "ORD-0B2EC8D5",
            "user_id": 856055334,
            "telegram_id": 856055334,
            "username": "popshotadmin",
            "order_id_normalized": "GPA.3352-7981-1668-56870",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "reward_amount_minor": 7070,
        })
        self.repo.invalidate_users_cache()

        # Scenario B: @popshotadmin_no_num stored with id="@popshotadmin_no_num" and NO numeric ID anywhere
        self.repo.client.collection("users").document("@popshotadmin_no_num").set({
            "id": "@popshotadmin_no_num",
            "telegram_id": None,
            "username": "popshotadmin_no_num",
            "first_name": "Handle Only User",
        })
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889999
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "pop_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # --- Verify Scenario A (@popshotadmin -> backfills 856055334) ---
        st_a_rate, _, b_a_rate = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@popshotadmin/custom-rate",
            headers=headers,
            body_bytes=json.dumps({"custom_gpc_rate_bdt": 90, "custom_coupon_rate_bdt": 90, "enabled": True}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_a_rate, 200, b_a_rate.decode("utf-8", errors="ignore"))
        p_a_rate = json.loads(b_a_rate.decode("utf-8"))
        self.assertEqual(p_a_rate["custom_gpc_rate_bdt"], 90.0)
        self.assertEqual(p_a_rate["custom_coupon_rate_bdt"], 90.0)

        # Confirm numeric telegram_id 856055334 was backfilled on user record
        backfilled = self.repo.get_user_by_telegram_id(856055334)
        self.assertIsNotNone(backfilled)
        self.assertEqual(backfilled["telegram_id"], 856055334)
        self.assertEqual(backfilled["custom_gpc_rate_bdt"], 90.0)

        st_a_bal, _, b_a_bal = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@popshotadmin/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({"amount_paisa": 50000, "direction": "CREDIT", "reason": "Popshot credit +500 BDT"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_a_bal, 200, b_a_bal.decode("utf-8", errors="ignore"))
        self.assertEqual(json.loads(b_a_bal.decode("utf-8"))["new_balance_paisa"], 57070)
        self.assertEqual(self.repo.get_user_balance(856055334)["available_paisa"], 57070)

        # --- Verify Scenario B (@popshotadmin_no_num -> no numeric ID anywhere, succeeds via handle key) ---
        st_b_rate, _, b_b_rate = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@popshotadmin_no_num/custom-rate",
            headers=headers,
            body_bytes=json.dumps({"custom_gpc_rate_bdt": 90, "custom_coupon_rate_bdt": 90, "enabled": True}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_b_rate, 200, b_b_rate.decode("utf-8", errors="ignore"))
        p_b_rate = json.loads(b_b_rate.decode("utf-8"))
        self.assertEqual(p_b_rate["custom_gpc_rate_bdt"], 90.0)
        self.assertEqual(p_b_rate["custom_coupon_rate_bdt"], 90.0)

        st_b_bal, _, b_b_bal = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@popshotadmin_no_num/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({"amount_paisa": 50000, "direction": "CREDIT", "reason": "Handle-only credit +500 BDT"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_b_bal, 200, b_b_bal.decode("utf-8", errors="ignore"))
        self.assertEqual(json.loads(b_b_bal.decode("utf-8"))["new_balance_paisa"], 50000)

        # Verify Change Standing Status & Add Internal Note also succeed for handle-only user
        st_b_st, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@popshotadmin_no_num/status",
            headers=headers,
            body_bytes=json.dumps({"status": "SUSPENDED", "reason": "Handle standing check"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_b_st, 200)
        st_b_note, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@popshotadmin_no_num/notes",
            headers=headers,
            body_bytes=json.dumps({"note": "Handle-only note", "category": "GENERAL"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertIn(st_b_note, (200, 201))

        # Verify immediate reload on GET /full-profile and GET /users reflects persisted rates + +500.00 BDT balance
        st_b_prof, _, b_b_prof = handle_admin_api_request(
            method="GET",
            path="/api/admin/users/@popshotadmin_no_num/full-profile",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_b_prof, 200, b_b_prof.decode("utf-8", errors="ignore"))
        prof_b = json.loads(b_b_prof.decode("utf-8"))["profile"]
        self.assertEqual(prof_b["custom_gpc_rate_bdt"], 90.0)
        self.assertEqual(prof_b["custom_coupon_rate_bdt"], 90.0)
        self.assertTrue(prof_b["custom_rate_enabled"])
        fin_b = prof_b.get("financial_summary") or prof_b
        self.assertEqual(fin_b["available_paisa"], 50000)
        self.assertEqual(fin_b["available_bdt"], 500.0)

        st_dir, _, b_dir = handle_admin_api_request(
            method="GET",
            path="/api/admin/users?limit=50&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_dir, 200)
        dir_users = {str(u.get("username") or "").lstrip("@").lower(): u for u in json.loads(b_dir.decode("utf-8"))["users"]}
        self.assertEqual(dir_users["popshotadmin_no_num"]["balance_minor"], 50000)
        self.assertEqual(dir_users["popshotadmin_no_num"]["available_bdt"], 500.0)

    def test_18_handle_keyed_user_balance_adjustment_and_orphan_ledger_backfill(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        # 1. Handle-keyed user @webdevoloper00001
        self.repo.client.collection("users").document("@webdevoloper00001").set({
            "id": "@webdevoloper00001",
            "telegram_id": None,
            "username": "webdevoloper00001",
            "first_name": "Web Developer",
        })
        # 2. Handle-keyed user with an already-posted orphaned ledger entry (+500.00 BDT = 50000 paisa)
        self.repo.client.collection("users").document("@orphan_ledger_u").set({
            "id": "@orphan_ledger_u",
            "telegram_id": None,
            "username": "orphan_ledger_u",
            "first_name": "Orphan Ledger",
            "balance_paisa": 0,
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-ORPHAN-500",
            "user_id": "@orphan_ledger_u",
            "account_id": "@orphan_ledger_u",
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 50000,
            "lines": [
                {"account_id": "Expense:AdminDiscretionary", "direction": "DEBIT", "amount_minor": 50000},
                {"account_id": "Liability:UserBalance:@orphan_ledger_u", "direction": "CREDIT", "amount_minor": 50000},
            ],
            "reason": "Pre-existing +500 BDT adjustment",
        })
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "bal_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # Post +500.00 BDT Confirm Ledger Mutation for @webdevoloper00001
        st_adj, _, b_adj = handle_admin_api_request(
            method="POST",
            path="/api/admin/users/@webdevoloper00001/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({
                "amount_paisa": 50000,
                "direction": "CREDIT",
                "reason": "Credit +500.00 BDT",
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_adj, 200, b_adj.decode("utf-8", errors="ignore"))
        self.assertEqual(json.loads(b_adj.decode("utf-8"))["new_balance_paisa"], 50000)

        # Verify GET /api/admin/users/@webdevoloper00001 immediately shows 500.00 BDT (50000 paisa)
        st_get, _, b_get = handle_admin_api_request(
            method="GET",
            path="/api/admin/users/@webdevoloper00001",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_get, 200)
        u_get = json.loads(b_get.decode("utf-8"))["user"]
        self.assertEqual(u_get["balance_minor"], 50000)
        self.assertEqual(u_get["available_bdt"], 500.0)

        # Verify GET /api/admin/users shows 500.00 BDT for BOTH @webdevoloper00001 AND @orphan_ledger_u
        st_dir, _, b_dir = handle_admin_api_request(
            method="GET",
            path="/api/admin/users?limit=50&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_dir, 200)
        by_uname = {str(u.get("username") or "").lstrip("@").lower(): u for u in json.loads(b_dir.decode("utf-8"))["users"]}
        self.assertEqual(by_uname["webdevoloper00001"]["balance_minor"], 50000)
        self.assertEqual(by_uname["webdevoloper00001"]["available_bdt"], 500.0)
        self.assertEqual(by_uname["orphan_ledger_u"]["balance_minor"], 50000)
        self.assertEqual(by_uname["orphan_ledger_u"]["available_bdt"], 500.0)

    def test_19_admin_balance_credit_shows_in_my_profile_withdraw_and_available_vault(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
        from app.handlers.user_handlers import show_profile, ref_handle_withdraw

        admin_id = 77777777
        uid = 99887766
        uname = "credited_profile_user"
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": uname,
            "first_name": "Credited",
            "language": "en",
        })
        self.user_svc.set_user_payment_method(uid, "bkash", "01711111111")

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "bal_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # Admin credits +500.00 BDT via Authoritative Balance Adjustment
        st_adj, _, b_adj = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{uid}/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({
                "amount_paisa": 50000,
                "direction": "CREDIT",
                "reason": "Manual reward credit",
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_adj, 200, b_adj.decode("utf-8", errors="ignore"))
        self.assertEqual(json.loads(b_adj.decode("utf-8"))["new_balance_paisa"], 50000)

        # 1. Admin Panel Available Vault (GET /api/admin/users/<id>) shows 500.00 BDT
        st_get, _, b_get = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_get, 200)
        u_get = json.loads(b_get.decode("utf-8"))["user"]
        self.assertEqual(u_get["balance_minor"], 50000)
        self.assertEqual(u_get["available_bdt"], 500.0)

        # 2. Bot My Profile (show_profile) shows 500 BDT
        update_prof = self._make_update(uid, uname, "Credited")
        ctx = self._make_context()
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(show_profile(update_prof, ctx))
        finally:
            loop.close()
        update_prof.effective_message.reply_text.assert_awaited()
        prof_text = update_prof.effective_message.reply_text.call_args.args[0]
        self.assertIn("Total: 500 BDT", prof_text)

        # 3. Bot Withdraw Balance (ref_handle_withdraw) sees 500.00 BDT (50000 paisa)
        update_wd = self._make_update(uid, uname, "Credited")
        loop2 = asyncio.new_event_loop()
        try:
            loop2.run_until_complete(ref_handle_withdraw(update_wd, ctx))
        finally:
            loop2.close()
        update_wd.effective_message.reply_text.assert_awaited()
        wd_text = update_wd.effective_message.reply_text.call_args.args[0]
        self.assertIn("`500.00` BDT", wd_text)

    def test_20_full_profile_activity_strictly_scoped_to_single_user(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        # User A: handle-keyed user @jibon20244 with ZERO activity
        self.repo.client.collection("users").document("@jibon20244").set({
            "id": "@jibon20244",
            "telegram_id": None,
            "username": "jibon20244",
            "first_name": "Jibon Bike Lover",
        })
        # User B: numeric user 856055334 with an order, a withdrawal, and a ledger transaction
        uid_b = 856055334
        self.repo.client.collection("users").document(str(uid_b)).set({
            "id": uid_b,
            "telegram_id": uid_b,
            "username": "popshotadmin",
            "first_name": "Popshot",
        })
        self.repo.client.collection("orders").document("ORD-USERB-01").set({
            "id": "ORD-USERB-01",
            "order_code": "ORD-USERB-01",
            "user_id": uid_b,
            "telegram_id": uid_b,
            "status": "APPROVED",
            "reward_minor": 10000,
            "created_at": "2026-12-03 10:00:00",
        })
        self.repo.client.collection("withdrawals").document("PAY-USERB-01").set({
            "id": "PAY-USERB-01",
            "payout_code": "PAY-USERB-01",
            "user_id": uid_b,
            "status": "PAID",
            "amount_minor": 5000,
            "method": "bkash",
            "created_at": "2026-12-03 11:00:00",
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-USERB-01",
            "user_id": uid_b,
            "account_id": f"Liability:UserBalance:{uid_b}",
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 10000,
            "reason": "User B credit",
            "created_at": "2026-12-03 12:00:00",
        })

        # User C: numeric user 44556677 with username @user_c_handle and its own ledger entry under handle
        uid_c = 44556677
        self.repo.client.collection("users").document(str(uid_c)).set({
            "id": uid_c,
            "telegram_id": uid_c,
            "username": "user_c_handle",
            "first_name": "User C",
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-USERC-01",
            "user_id": "@user_c_handle",
            "account_id": "Liability:UserBalance:@user_c_handle",
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 25000,
            "reason": "Bonus for User C",
            "reference_id": "REF-USERC-99",
            "created_at": "2026-12-03 13:00:00",
        })
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "act_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # (a) @jibon20244 must have 0 orders, 0 withdrawals, 0 transactions, 0 refunds (no leak from User B or C)
        st_a, _, b_a = handle_admin_api_request(
            method="GET",
            path="/api/admin/users/@jibon20244/full-profile",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_a, 200, b_a.decode("utf-8", errors="ignore"))
        prof_a = json.loads(b_a.decode("utf-8"))["profile"]
        self.assertEqual(prof_a["orders"], [])
        self.assertEqual(prof_a["withdrawals"], [])
        self.assertEqual(prof_a["transactions"], [])
        self.assertEqual(prof_a["refunds"], [])

        # (b) User C queried by numeric ID OR @username returns User C's enriched entry only
        for qpath in (f"/api/admin/users/{uid_c}/full-profile", "/api/admin/users/@user_c_handle/full-profile"):
            st_c, _, b_c = handle_admin_api_request(
                method="GET",
                path=qpath,
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_c, 200, b_c.decode("utf-8", errors="ignore"))
            prof_c = json.loads(b_c.decode("utf-8"))["profile"]
            self.assertEqual(len(prof_c["transactions"]), 1)
            tx_c = prof_c["transactions"][0]
            self.assertEqual(tx_c["entry_id"], "ADJ-USERC-01")
            self.assertEqual(tx_c["description"], "Bonus for User C")
            self.assertEqual(tx_c["reference_id"], "REF-USERC-99")
            self.assertEqual(tx_c["category"], "ledger")

    def test_21_users_list_defaults_to_highest_balance_first(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        for uid, uname, bal in [
            (101001, "low_bal", 5000),
            (101002, "top_bal", 97080),
            (101003, "zero_bal", 0),
            (101004, "mid_bal", 25000),
        ]:
            self.repo.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": uname,
                "first_name": uname,
                "created_at": "2026-12-01 10:00:00",
            })
            if bal > 0:
                self.repo.append_ledger_entry({
                    "entry_code": f"ADJ-SORT-{uid}",
                    "user_id": uid,
                    "account_id": f"Liability:UserBalance:{uid}",
                    "entry_type": "ADMIN_ADJUSTMENT",
                    "amount_minor": bal,
                    "reason": "Seed balance",
                    "created_at": "2026-12-03 10:00:00",
                })
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "sort_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        st, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/users?limit=20&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["sort_by"], "balance_minor")
        self.assertEqual(data["sort_dir"], "desc")
        balances = [u["balance_minor"] for u in data["users"]]
        self.assertEqual(balances, sorted(balances, reverse=True))
        self.assertEqual(data["users"][0]["user_id"], 101002)
        self.assertEqual(data["users"][0]["available_bdt"], 970.80)

    def test_22_users_and_payouts_bulk_performance_under_200ms(self):
        import json
        import time as _time
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        for i in range(55):
            uid = 200000 + i
            self.repo.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": f"perf_user_{i}",
                "first_name": f"Perf {i}",
                "created_at": "2026-12-01 10:00:00",
            })
            self.repo.append_ledger_entry({
                "entry_code": f"ADJ-PERF-{i}",
                "user_id": uid,
                "account_id": f"Liability:UserBalance:{uid}",
                "entry_type": "ADMIN_ADJUSTMENT",
                "amount_minor": (i + 1) * 1000,
                "reason": "Perf seed",
                "created_at": "2026-12-03 10:00:00",
            })
            self.repo.client.collection("withdrawals").document(f"PAY-PERF-{i}").set({
                "id": f"PAY-PERF-{i}",
                "payout_code": f"PAY-PERF-{i}",
                "user_id": uid,
                "status": "REQUESTED" if i % 2 == 0 else "PAID",
                "amount_minor": 500,
                "method": "bkash",
                "created_at": f"2026-12-03 10:{i % 60:02d}:00",
            })
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "perf_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        t0 = _time.perf_counter()
        st_u, _, b_u = handle_admin_api_request(
            method="GET",
            path="/api/admin/users?limit=20&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        elapsed_u_ms = (_time.perf_counter() - t0) * 1000.0
        self.assertEqual(st_u, 200)
        self.assertLess(elapsed_u_ms, 200.0, f"GET /api/admin/users took {elapsed_u_ms:.1f}ms")
        users_res = json.loads(b_u.decode("utf-8"))
        self.assertEqual(users_res["users"][0]["user_id"], 200054)
        self.assertEqual(users_res["users"][0]["balance_minor"], 54500)

        t1 = _time.perf_counter()
        st_p, _, b_p = handle_admin_api_request(
            method="GET",
            path="/api/admin/payouts?limit=20&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        elapsed_p_ms = (_time.perf_counter() - t1) * 1000.0
        self.assertEqual(st_p, 200)
        self.assertLess(elapsed_p_ms, 200.0, f"GET /api/admin/payouts took {elapsed_p_ms:.1f}ms")
        payouts_res = json.loads(b_p.decode("utf-8"))
        self.assertEqual(len(payouts_res["withdrawals"]), 20)

    def test_23_user_inspector_end_to_end_mixed_aliases(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        uid = 77665544
        uname = "mixed_inspector"
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": uname,
            "first_name": "Mixed",
            "last_name": "Inspector",
            "created_at": "2026-12-01 09:00:00",
        })
        self.user_svc.set_user_payment_method(uid, "bkash", "01799887766")

        # 1 verified GPC order (under numeric uid), 1 verified Coupon order (under @username), 1 refunded GPC order (under uid)
        self.repo.client.collection("orders").document("ORD-MIX-GPC-1").set({
            "id": "ORD-MIX-GPC-1",
            "order_code": "ORD-MIX-GPC-1",
            "order_id": "GPA.1111-2222-3333-44441",
            "user_id": uid,
            "telegram_id": uid,
            "item_type": "GPC",
            "submission_status": "APPROVED",
            "status": "APPROVED",
            "reward_minor": 8000,
            "created_at": "2026-12-03 08:00:00",
        })
        self.repo.client.collection("orders").document("ORD-MIX-COUP-1").set({
            "id": "ORD-MIX-COUP-1",
            "order_code": "ORD-MIX-COUP-1",
            "order_id": "GPA.1111-2222-3333-44442",
            "user_id": f"@{uname}",
            "item_type": "COUPON",
            "submission_status": "APPROVED",
            "status": "APPROVED",
            "reward_minor": 7000,
            "created_at": "2026-12-03 08:05:00",
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-MIX-INIT",
            "user_id": uid,
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 15000,
            "reason": "Opening adjustment matching pre-existing withdrawals",
        })
        self.repo.client.collection("orders").document("ORD-MIX-REF-1").set({
            "id": "ORD-MIX-REF-1",
            "order_code": "ORD-MIX-REF-1",
            "order_id": "GPA.1111-2222-3333-44443",
            "user_id": uid,
            "telegram_id": uid,
            "item_type": "GPC",
            "submission_status": "REFUNDED",
            "status": "REFUNDED",
            "is_refunded": True,
            "reversed_paisa": 8000,
            "created_at": "2026-12-03 08:10:00",
        })

        # 1 pending withdrawal (100 BDT) + 1 paid withdrawal (200 BDT)
        self.repo.client.collection("withdrawals").document("PAY-MIX-PEND").set({
            "id": "PAY-MIX-PEND",
            "payout_code": "PAY-MIX-PEND",
            "user_id": uid,
            "status": "REQUESTED",
            "amount_minor": 10000,
            "method": "bkash",
            "recipient_wallet": "01799887766",
            "created_at": "2026-12-03 09:00:00",
        })
        self.repo.client.collection("withdrawals").document("PAY-MIX-PAID").set({
            "id": "PAY-MIX-PAID",
            "payout_code": "PAY-MIX-PAID",
            "user_id": f"@{uname}",
            "status": "PAID",
            "amount_minor": 20000,
            "method": "nagad",
            "recipient_wallet": "01811223344",
            "created_at": "2026-12-03 09:05:00",
        })
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "insp_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # Admin credits +500.00 BDT via Authoritative Balance Adjustment
        st_adj, _, _ = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/@{uname}/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({
                "amount_paisa": 50000,
                "direction": "CREDIT",
                "reason": "Inspector E2E credit",
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_adj, 200)

        # Admin adds an internal note
        st_note, _, _ = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{uid}/notes",
            headers=headers,
            body_bytes=json.dumps({"note": "Verified mixed-alias account"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertIn(st_note, (200, 201))

        # Verify GET /api/admin/users/<id> AND GET /api/admin/users/@<uname>/full-profile
        st_u, _, b_u = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_u, 200)
        u_obj = json.loads(b_u.decode("utf-8"))["user"]
        self.assertEqual(u_obj["available_bdt"], 500.0)
        self.assertEqual(u_obj["pending_payouts_bdt"], 100.0)
        self.assertEqual(u_obj["lifetime_disbursed_bdt"], 200.0)
        self.assertEqual(u_obj["available_gpc"], 1)
        self.assertEqual(u_obj["available_coupon"], 1)
        self.assertEqual(u_obj["refunded_gpc"], 1)
        self.assertEqual(u_obj["refunded_coupon"], 0)
        self.assertEqual(len(u_obj["orders"]), 3)
        self.assertEqual(len(u_obj["withdrawals"]), 2)
        self.assertGreaterEqual(len(u_obj["transactions"]), 1)
        self.assertGreaterEqual(len(u_obj["notes"]), 1)

        st_fp, _, b_fp = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/@{uname}/full-profile",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_fp, 200)
        fp = json.loads(b_fp.decode("utf-8"))["profile"]
        self.assertEqual(fp["available_bdt"], 500.0)
        self.assertEqual(fp["pending_bdt"], 100.0)
        self.assertEqual(fp["lifetime_paid_bdt"], 200.0)
        self.assertEqual(fp["product_balances"]["available_gpc"], 1)
        self.assertEqual(fp["product_balances"]["available_coupon"], 1)
        self.assertEqual(fp["product_balances"]["refunded_gpc"], 1)
        self.assertEqual(fp["product_balances"]["refunded_coupon"], 0)
        self.assertEqual(len(fp["orders"]), 3)
        self.assertEqual(len(fp["withdrawals"]), 2)
        self.assertEqual(len(fp["refunds"]), 1)
        self.assertTrue(fp["payment_methods"].get("bkash"))
        self.assertGreaterEqual(len(fp["historical_payout_methods"]), 2)
        self.assertGreaterEqual(len(fp["notes"]), 1)

    def test_24_consecutive_verified_orders_preserve_gpc_and_total_across_instances(self):
        from app.services.order_summary_service import generate_order_summary

        uid = 55112233
        # Seed initial balance: 1.00 GPC + 24.50 Coupon = 2978.60 BDT (297860 paisa)
        self.repo.client.collection("balances").document(str(uid)).set({
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 297860,
            "lifetime_credited_paisa": 297860,
            "available_gpc": 1,
            "available_coupon": 24.5,
        })

        # Simulate a second worker / repository instance opened BEFORE Order 1 is credited
        repo_worker_2 = SQLiteRepository(db_path=self.db_file, use_mock=False)

        # Worker 1 verifies & credits Order 1: GPA.3383-8498-0688-76593 (1.01 GPC, +101.00 BDT)
        ok1 = self.repo.atomic_credit_order(
            user_id=uid,
            order_code="ORD-SEQ-1",
            amount_minor=10100,
            item_type="GPC",
            order_updates={
                "order_id_normalized": "GPA.3383-8498-0688-76593",
                "list_price": 1.01,
                "rounded_amount": 1.01,
                "currency": "USD",
            },
        )
        self.assertTrue(ok1)
        bal1 = self.repo.get_user_balance(uid)
        msg1 = generate_order_summary(
            {
                "order_id_normalized": "GPA.3383-8498-0688-76593",
                "item_type": "GPC",
                "list_price": 1.01,
                "currency": "USD",
                "reward_amount_minor": 10100,
            },
            order_id="GPA.3383-8498-0688-76593",
            status="APPROVED",
            lang="en",
            is_credit_successful=True,
            user_balance=bal1,
            repo=self.repo,
        )
        self.assertIn("• GPC: 2.01", msg1)
        self.assertIn("• Coupon: 24.5", msg1)
        self.assertIn("• Total: 3079.60 BDT", msg1)

        # Worker 2 (which had the pre-Order-1 RAM snapshot!) verifies & credits Order 2:
        # GPA.3346-4875-1662-01526 (2.01 Coupon, +180.90 BDT)
        ok2 = repo_worker_2.atomic_credit_order(
            user_id=uid,
            order_code="ORD-SEQ-2",
            amount_minor=18090,
            item_type="COUPON",
            order_updates={
                "order_id_normalized": "GPA.3346-4875-1662-01526",
                "list_price": 2.01,
                "rounded_amount": 2.01,
                "currency": "USD",
            },
        )
        self.assertTrue(ok2)
        bal2 = repo_worker_2.get_user_balance(uid)
        msg2 = generate_order_summary(
            {
                "order_id_normalized": "GPA.3346-4875-1662-01526",
                "item_type": "Coupon",
                "list_price": 2.01,
                "currency": "USD",
                "reward_amount_minor": 18090,
            },
            order_id="GPA.3346-4875-1662-01526",
            status="APPROVED",
            lang="en",
            is_credit_successful=True,
            user_balance=bal2,
            repo=repo_worker_2,
        )
        self.assertIn("• GPC: 2.01", msg2)
        self.assertIn("• Coupon: 26.51", msg2)
        self.assertIn("• Total: 3260.50 BDT", msg2)

    def test_25_balance_adjustment_requires_note_and_sends_telegram_notification(self):
        import json
        from unittest.mock import patch
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        uid = 77441122
        uname = "notify_bal_user"
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": uname,
            "first_name": "Notify User",
        })
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "notif_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # (a) Empty / whitespace reason returns HTTP 400
        for blank_reason in ("", "   "):
            st_bad, _, b_bad = handle_admin_api_request(
                method="POST",
                path=f"/api/admin/users/{uid}/balance-adjustment",
                headers=headers,
                body_bytes=json.dumps({
                    "amount_paisa": 50000,
                    "direction": "CREDIT",
                    "reason": blank_reason,
                }).encode("utf-8"),
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_bad, 400, b_bad.decode("utf-8", errors="ignore"))
            self.assertEqual(json.loads(b_bad.decode("utf-8"))["error"], "missing_reason")

        sent_notifications = []

        def _fake_notify(chat_id, message_text, photo_base64=None, bot_token=None):
            sent_notifications.append((chat_id, message_text))
            return True

        with patch("app.handlers.admin_api._safe_send_telegram_notification", side_effect=_fake_notify):
            # (b) Credit +500.00 BDT with note -> Telegram notification sent with +500.00 BDT, note, and 500.00 BDT balance
            st_cr, _, b_cr = handle_admin_api_request(
                method="POST",
                path=f"/api/admin/users/{uid}/balance-adjustment",
                headers=headers,
                body_bytes=json.dumps({
                    "amount_paisa": 50000,
                    "direction": "CREDIT",
                    "reason": "Loyalty bonus for verified orders",
                }).encode("utf-8"),
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_cr, 200, b_cr.decode("utf-8", errors="ignore"))
            cr_data = json.loads(b_cr.decode("utf-8"))
            self.assertTrue(cr_data["telegram_notified"])
            self.assertEqual(cr_data["new_balance_paisa"], 50000)
            self.assertEqual(len(sent_notifications), 1)
            cid1, txt1 = sent_notifications[0]
            self.assertEqual(cid1, uid)
            self.assertIn("+500.00 BDT", txt1)
            self.assertIn("Note: Loyalty bonus for verified orders", txt1)
            self.assertIn("Total Available Balance: 500.00 BDT", txt1)

            # (c) Debit -200.00 BDT with note -> Telegram deduction notification sent with -200.00 BDT, note, and 300.00 BDT balance
            st_db, _, b_db = handle_admin_api_request(
                method="POST",
                path=f"/api/admin/users/{uid}/balance-adjustment",
                headers=headers,
                body_bytes=json.dumps({
                    "amount_paisa": 20000,
                    "direction": "DEBIT",
                    "reason": "Manual correction for duplicate credit",
                }).encode("utf-8"),
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_db, 200, b_db.decode("utf-8", errors="ignore"))
            db_data = json.loads(b_db.decode("utf-8"))
            self.assertTrue(db_data["telegram_notified"])
            self.assertEqual(db_data["new_balance_paisa"], 30000)
            self.assertEqual(len(sent_notifications), 2)
            cid2, txt2 = sent_notifications[1]
            self.assertEqual(cid2, uid)
            self.assertIn("-200.00 BDT", txt2)
            self.assertIn("Note: Manual correction for duplicate credit", txt2)
            self.assertIn("Total Available Balance: 300.00 BDT", txt2)

    def test_26_four_way_balance_parity_after_orders_and_admin_adjustments(self):
        import json
        from unittest.mock import patch
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
        from app.handlers.user_handlers import show_profile, ref_handle_withdraw
        from app.services.order_summary_service import generate_order_summary

        uid = 55667788
        uname = "four_way_parity_u"
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": uname,
            "first_name": "Parity",
            "language": "en",
        })
        self.user_svc.set_user_payment_method(uid, "bkash", "01733445566")

        # Initial balance 2978.60 BDT (297860 paisa)
        self.repo.client.collection("balances").document(str(uid)).set({
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 297860,
            "lifetime_credited_paisa": 297860,
            "available_gpc": 1,
            "available_coupon": 24.5,
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-PARITY-OPEN",
            "user_id": uid,
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 297860,
            "reason": "Opening parity balance",
        })
        # Verify order GPA.3346-4875-1662-01526 (+180.90 BDT = 18090 paisa)
        ok = self.repo.atomic_credit_order(
            user_id=uid,
            order_code="ORD-PARITY-1",
            amount_minor=18090,
            item_type="COUPON",
            order_updates={
                "order_id_normalized": "GPA.3346-4875-1662-01526",
                "list_price": 2.01,
                "rounded_amount": 2.01,
                "currency": "USD",
            },
        )
        self.assertTrue(ok)
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "par_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}
        ctx = self._make_context()

        def _assert_all_four(expected_bdt_str: str, expected_bdt_float: float):
            # 1. My Profile
            u_prof = self._make_update(uid, uname, "Parity")
            lp1 = asyncio.new_event_loop()
            try:
                lp1.run_until_complete(show_profile(u_prof, ctx))
            finally:
                lp1.close()
            prof_txt = u_prof.effective_message.reply_text.call_args.args[0]
            self.assertIn(f"Total: {expected_bdt_str} BDT", prof_txt)

            # 2. Withdraw Balance
            u_wd = self._make_update(uid, uname, "Parity")
            lp2 = asyncio.new_event_loop()
            try:
                lp2.run_until_complete(ref_handle_withdraw(u_wd, ctx))
            finally:
                lp2.close()
            wd_txt = u_wd.effective_message.reply_text.call_args.args[0]
            self.assertIn(f"`{expected_bdt_float:.2f}` BDT", wd_txt)

            # 3. Order Verified summary
            auth_b = self.ledger_svc.get_authoritative_user_balance(uid, username=uname)
            ord_msg = generate_order_summary(
                {
                    "order_id_normalized": "GPA.3346-4875-1662-01526",
                    "item_type": "Coupon",
                    "list_price": 2.01,
                    "currency": "USD",
                    "reward_amount_minor": 18090,
                },
                order_id="GPA.3346-4875-1662-01526",
                status="APPROVED",
                lang="en",
                is_credit_successful=True,
                user_balance=auth_b,
                repo=self.repo,
            )
            self.assertIn(f"Total: {expected_bdt_float:.2f} BDT", ord_msg)

            # 4. Admin Panel Available Vault
            st_g, _, b_g = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users/{uid}",
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_g, 200)
            self.assertEqual(json.loads(b_g.decode("utf-8"))["user"]["available_bdt"], expected_bdt_float)

        # After order verification: 2978.60 + 180.90 = 3159.50 BDT across all 4
        _assert_all_four("3159.50", 3159.50)

        with patch("app.handlers.admin_api._safe_send_telegram_notification", return_value=True):
            # Admin +500.00 BDT credit -> 3659.50 BDT across all 4
            st1, _, _ = handle_admin_api_request(
                method="POST",
                path=f"/api/admin/users/{uid}/balance-adjustment",
                headers=headers,
                body_bytes=json.dumps({
                    "amount_paisa": 50000,
                    "direction": "CREDIT",
                    "reason": "Parity credit test",
                }).encode("utf-8"),
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st1, 200)
            _assert_all_four("3659.50", 3659.50)

            # Admin -200.00 BDT debit -> 3459.50 BDT across all 4
            st2, _, _ = handle_admin_api_request(
                method="POST",
                path=f"/api/admin/users/{uid}/balance-adjustment",
                headers=headers,
                body_bytes=json.dumps({
                    "amount_paisa": 20000,
                    "direction": "DEBIT",
                    "reason": "Parity debit test",
                }).encode("utf-8"),
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st2, 200)
            _assert_all_four("3459.50", 3459.50)

    def test_27_google_play_retry_credentials_and_404_classification(self):
        import base64
        import json
        from unittest.mock import MagicMock, patch
        from app.services.google_play_service import GooglePlayService, VerificationStatus, HttpError

        # (a) Transient failures on attempts 1 & 2 succeed automatically on attempt 3
        call_count = {"n": 0}

        def _flaky_execute():
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise ConnectionResetError("Simulated TLS socket reset")
            if call_count["n"] == 2:
                raise TimeoutError("Simulated transient socket timeout")
            return {
                "orderId": "GPA.3377-3456-3211-27694",
                "state": "PROCESSED",
                "purchaseTimeMillis": "1796284800000",
                "lineItems": [{"productId": "coupon_pack_1"}],
            }

        fake_client = MagicMock()
        fake_client.orders.return_value.get.return_value.execute.side_effect = _flaky_execute

        gp_retry = GooglePlayService(
            owned_packages={"com.example.app"},
            service_client=fake_client,
            retry_delays=(0.0, 0.0),
        )
        res_ok = gp_retry.verify_order_by_id("GPA.3377-3456-3211-27694")
        self.assertEqual(call_count["n"], 3)
        self.assertEqual(res_ok.status, VerificationStatus.VERIFIED)
        self.assertEqual(res_ok.order_id, "GPA.3377-3456-3211-27694")

        # (b) Credential resolution from raw JSON env, base64 env, and Bot Settings
        sa_sample = {
            "type": "service_account",
            "client_email": "play-bot@example.iam.gserviceaccount.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\\nTEST\\n-----END PRIVATE KEY-----\\n",
        }
        raw_sa_json = json.dumps(sa_sample)
        b64_sa_json = base64.b64encode(raw_sa_json.encode("utf-8")).decode("ascii")

        with patch.dict(os.environ, {"GOOGLE_SERVICE_ACCOUNT_JSON": raw_sa_json}, clear=False):
            gp_raw = GooglePlayService(owned_packages={"com.example.app"})
            self.assertTrue(gp_raw.has_credentials())
            self.assertEqual(gp_raw.credential_source, "GOOGLE_SERVICE_ACCOUNT_JSON")
            self.assertTrue(gp_raw.get_health_status()["configured"])

        with patch.dict(os.environ, {"GOOGLE_SERVICE_ACCOUNT_JSON": b64_sa_json}, clear=False):
            gp_b64 = GooglePlayService(owned_packages={"com.example.app"})
            self.assertTrue(gp_b64.has_credentials())
            self.assertEqual(gp_b64.credential_source, "GOOGLE_SERVICE_ACCOUNT_JSON")

        # Bot Settings stored service account JSON
        self.repo.set_setting("google_service_account_json", b64_sa_json)
        with patch.dict(os.environ, {"GOOGLE_SERVICE_ACCOUNT_JSON": "", "GOOGLE_APPLICATION_CREDENTIALS": ""}, clear=False):
            gp_set = GooglePlayService(
                owned_packages={"com.example.app"},
                firestore_repo=self.repo,
                settings_service=self.settings_svc,
            )
            self.assertTrue(gp_set.has_credentials())
            self.assertEqual(gp_set.credential_source, "settings")
            self.assertTrue(gp_set.get_health_status()["configured"])

        # (c) 404 invalid order ID maps to ORDER_NOT_FOUND (INVALID_PURCHASE), NOT RETRYABLE_ERROR / API_UNAVAILABLE
        class _FakeResp:
            status = 404
            reason = "Not Found"

        fake_404_client = MagicMock()
        if HttpError is Exception:
            err_404 = Exception("404 Not Found")
            err_404.resp = _FakeResp()
        else:
            err_404 = HttpError(_FakeResp(), b'{"error": {"code": 404, "message": "Order not found"}}')
        fake_404_client.orders.return_value.get.return_value.execute.side_effect = err_404

        gp_404 = GooglePlayService(
            owned_packages={"com.example.app"},
            service_client=fake_404_client,
            retry_delays=(0.0, 0.0),
        )
        res_404 = gp_404.verify_order_by_id("GPA.0000-0000-0000-00000")
        self.assertEqual(res_404.status, VerificationStatus.INVALID_PURCHASE)
        self.assertIn("ORDER_NOT_FOUND", res_404.message)
        self.assertNotEqual(res_404.status, VerificationStatus.RETRYABLE_ERROR)

    def test_28_burst_40_admin_withdrawals_and_users_never_429(self):
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "burst_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}
        nonce_reg = NonceRegistry()

        for i in range(40):
            path = "/api/admin/withdrawals?limit=20&offset=0" if i % 2 == 0 else "/api/admin/users?limit=20&offset=0"
            st, _, _ = handle_admin_api_request(
                method="GET",
                path=path,
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=nonce_reg,
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st, 200, f"Burst request #{i + 1} to {path} returned HTTP {st}")

    def test_29_historical_verified_order_missing_ledger_row_auto_reconciles(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
        from app.handlers.user_handlers import show_profile, ref_handle_withdraw

        uid = 66778899
        uname = "hist_reconcile_u"
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": uname,
            "first_name": "Historical",
            "language": "en",
        })
        self.user_svc.set_user_payment_method(uid, "bkash", "01788990011")

        # Existing balance of 2978.60 BDT (297860 paisa)
        self.repo.client.collection("balances").document(str(uid)).set({
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 297860,
            "lifetime_credited_paisa": 297860,
            "available_gpc": 1,
            "available_coupon": 24.5,
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-HIST-OPEN",
            "user_id": uid,
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 297860,
            "reason": "Opening historical balance",
        })
        # Historical verified credited order (+180.90 BDT = 18090 paisa) missing its ORDER_CREDIT ledger row
        self.repo.client.collection("orders").document("ORD-HIST-MISSING-1").set({
            "id": "ORD-HIST-MISSING-1",
            "order_code": "ORD-HIST-MISSING-1",
            "order_id_normalized": "GPA.3346-4875-1662-01526",
            "user_id": uid,
            "telegram_id": uid,
            "item_type": "COUPON",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "reward_amount_minor": 18090,
            "created_at": "2026-12-04 12:00:00",
        })
        self.repo.invalidate_users_cache()

        ctx = self._make_context()

        # 1. My Profile auto-reconciles to 3159.50 BDT (2978.60 + 180.90)
        u_prof = self._make_update(uid, uname, "Historical")
        lp1 = asyncio.new_event_loop()
        try:
            lp1.run_until_complete(show_profile(u_prof, ctx))
        finally:
            lp1.close()
        prof_txt = u_prof.effective_message.reply_text.call_args.args[0]
        self.assertIn("Total: 3159.50 BDT", prof_txt)

        # 2. Withdraw Balance sees exact 3159.50 BDT (idempotent — does NOT double-add!)
        u_wd = self._make_update(uid, uname, "Historical")
        lp2 = asyncio.new_event_loop()
        try:
            lp2.run_until_complete(ref_handle_withdraw(u_wd, ctx))
        finally:
            lp2.close()
        wd_txt = u_wd.effective_message.reply_text.call_args.args[0]
        self.assertIn("`3159.50` BDT", wd_txt)

        # 3. Admin Panel User Inspector sees exact 3159.50 BDT
        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "rec_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}
        st_fp, _, b_fp = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}/full-profile",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_fp, 200)
        self.assertEqual(json.loads(b_fp.decode("utf-8"))["profile"]["available_bdt"], 3159.50)

    def test_30_refund_notification_sent_strictly_once_across_scans_and_workers(self):
        import os
        import tempfile
        from unittest.mock import MagicMock, patch
        from app.database.sqlite_repo import SQLiteRepository
        from app.services.google_play_service import VerificationResult, VerificationStatus
        from app.services.order_service import OrderService

        gpa_id = "GPA.3358-1447-5744-54581"
        order_code = "ORD-REFUND-ONCE-1"
        uid = 77889911

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "refund_once.db")
            repo_w1 = SQLiteRepository(db_path=db_path)
            repo_w1.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": "refund_once_user",
                "first_name": "RefundOnce",
                "language": "en",
            })
            repo_w1.client.collection("balances").document(str(uid)).set({
                "user_id": uid,
                "telegram_id": uid,
                "available_paisa": 10000,
                "lifetime_credited_paisa": 10000,
                "available_gpc": 1,
                "available_coupon": 0,
            })
            repo_w1.client.collection("orders").document(order_code).set({
                "id": order_code,
                "order_code": order_code,
                "order_id_normalized": gpa_id,
                "user_id": uid,
                "telegram_id": uid,
                "item_type": "GPC",
                "list_price": 1,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 10000,
                "is_refunded": False,
                "created_at": "2026-12-05 12:00:00",
            })

            fake_gp = MagicMock()
            fake_gp.has_credentials.return_value = True
            fake_gp.list_voided_purchases.return_value = {
                "voidedPurchases": [
                    {"orderId": gpa_id, "voidedReason": 1, "voidedSource": 0}
                ]
            }
            fake_gp.verify_order_by_id.return_value = VerificationResult(
                status=VerificationStatus.PURCHASE_CANCELED,
                order_state="REFUNDED",
                message="Order refunded by Google Play",
                sanitized_details={"is_refunded": True, "has_refund_details": True},
            )

            ord_svc_w1 = OrderService(firestore_repo=repo_w1, google_play_service=fake_gp)
            repo_w2 = SQLiteRepository(db_path=db_path)
            ord_svc_w2 = OrderService(firestore_repo=repo_w2, google_play_service=fake_gp)

            with patch("app.handlers.admin_api._safe_send_telegram_notification") as mock_send:
                # 3 consecutive refund scans on Worker 1
                res1 = ord_svc_w1.reconcile_voided_purchases(force=True, order_cooldown_seconds=0)
                res2 = ord_svc_w1.reconcile_voided_purchases(force=True, order_cooldown_seconds=0)
                res3 = ord_svc_w1.reconcile_voided_purchases(force=True, order_cooldown_seconds=0)

                # Independent second SQLiteRepository worker instance scanning & retrying
                res_w2 = ord_svc_w2.reconcile_voided_purchases(force=True, order_cooldown_seconds=0)
                ok_dup, tag_dup, _ = ord_svc_w2.process_order_refund(order_code, admin_telegram_id=0, reason="dup check")
                # Even a direct _notify_refund_to_user call on Worker 2 must be blocked by SQLite claim
                ord_svc_w2._notify_refund_to_user(
                    {"order_code": order_code, "order_id_normalized": gpa_id, "user_id": uid, "reversed_paisa": 10000},
                    {"available_paisa": 0, "refunded_gpc": 1, "refunded_coupon": 0},
                )

                self.assertEqual(res1["refunded"], 1)
                self.assertEqual(res2["refunded"], 0)
                self.assertEqual(res3["refunded"], 0)
                self.assertEqual(res_w2["refunded"], 0)
                self.assertFalse(ok_dup)
                self.assertEqual(tag_dup, "ALREADY_REFUNDED")

                # Strictly ONCE across all 3 scans + 2nd worker + direct retry!
                self.assertEqual(mock_send.call_count, 1)
                sent_chat_id, sent_msg = mock_send.call_args.args[0], mock_send.call_args.args[1]
                self.assertEqual(sent_chat_id, uid)
                self.assertIn("Order Refund Notification", sent_msg)
                self.assertIn(gpa_id, sent_msg)

            # Verify fresh SQLite state on Worker 2
            fresh_ord = repo_w2._read_fresh_doc("orders", order_code)
            self.assertIsNotNone(fresh_ord)
            self.assertEqual(fresh_ord.get("status"), "refunded")
            self.assertEqual(fresh_ord.get("submission_status"), "REFUNDED")
            self.assertTrue(fresh_ord.get("refund_notified"))
            self.assertTrue(bool(fresh_ord.get("refund_notified_at")))
            fresh_claim = repo_w2._read_fresh_doc("refund_notifications", f"refund_notif:{gpa_id}")
            self.assertIsNotNone(fresh_claim)
            # Balance deducted strictly once (10000 - 10000 = 0, not negative)
            bal_w2 = repo_w2.get_user_balance(uid)
            self.assertEqual(int(bal_w2.get("available_paisa", -999)), 0)

    def test_31_dashboard_overview_and_charts_never_503_under_contention(self):
        import json
        import sqlite3
        import threading
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        nonce_reg = NonceRegistry()
        admin_id = 889955
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "dash_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 1. Concurrent SQLite writes while querying /api/admin/overview and /api/admin/charts
        stop_ev = threading.Event()

        def _writer():
            idx = 0
            while not stop_ev.is_set() and idx < 15:
                idx += 1
                self.repo.client.collection("orders").document(f"ORD-CONC-{idx}").set({
                    "order_code": f"ORD-CONC-{idx}",
                    "user_id": 5000 + idx,
                    "submission_status": "APPROVED",
                    "financial_status": "CREDITED",
                    "reward_amount_minor": 10000,
                    "created_at": "2026-12-05 12:00:00",
                })

        wt = threading.Thread(target=_writer, daemon=True)
        wt.start()
        try:
            for path in ("/api/admin/overview?period=today", "/api/admin/charts?days=7") * 6:
                st, _, body = handle_admin_api_request(
                    method="GET",
                    path=path,
                    headers=headers,
                    body_bytes=b"",
                    session_manager=session_mgr,
                    nonce_registry=nonce_reg,
                    admin_ids={admin_id},
                    firestore_repo=self.repo,
                )
                self.assertEqual(st, 200, f"{path} returned HTTP {st} under concurrent SQLite activity")
                data = json.loads(body.decode("utf-8"))
                self.assertTrue(data.get("success"))
                self.assertFalse(data.get("degraded"))
        finally:
            stop_ev.set()
            wt.join(timeout=3.0)

        # 2. Transient SQLite lock / store failure must STILL return 200 with safe defaults (never 503)
        orig_get_orders = self.repo.get_all_orders

        def _failing_orders():
            raise sqlite3.OperationalError("database is locked")

        self.repo.get_all_orders = _failing_orders
        try:
            for path in ("/api/admin/overview?period=today&bypass_cache=true", "/api/admin/charts?days=7"):
                st, _, body = handle_admin_api_request(
                    method="GET",
                    path=path,
                    headers=headers,
                    body_bytes=b"",
                    session_manager=session_mgr,
                    nonce_registry=nonce_reg,
                    admin_ids={admin_id},
                    firestore_repo=self.repo,
                )
                self.assertEqual(st, 200, f"{path} returned HTTP {st} during transient SQLite lock")
                data = json.loads(body.decode("utf-8"))
                self.assertTrue(data.get("success"))
                self.assertFalse(data.get("degraded"))
        finally:
            self.repo.get_all_orders = orig_get_orders

    def test_32_admin_withdrawals_users_orders_never_503_under_lock_contention(self):
        import json
        import sqlite3
        import threading
        from unittest.mock import patch
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        nonce_reg = NonceRegistry()
        admin_id = 889966
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "resilience_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 1. Concurrent SQLite writes while querying withdrawals, users, and orders
        stop_ev = threading.Event()

        def _writer():
            for idx in range(1, 16):
                if stop_ev.is_set():
                    break
                self.repo.client.collection("users").document(str(7000 + idx)).set({
                    "id": 7000 + idx,
                    "telegram_id": 7000 + idx,
                    "username": f"conc_u_{idx}",
                    "first_name": f"Conc{idx}",
                })

        wt = threading.Thread(target=_writer, daemon=True)
        wt.start()
        try:
            for path in ("/api/admin/withdrawals?limit=25", "/api/admin/users?limit=25", "/api/admin/orders?limit=25") * 4:
                st, _, body = handle_admin_api_request(
                    method="GET",
                    path=path,
                    headers=headers,
                    body_bytes=b"",
                    session_manager=session_mgr,
                    nonce_registry=nonce_reg,
                    admin_ids={admin_id},
                    firestore_repo=self.repo,
                )
                self.assertEqual(st, 200, f"{path} returned HTTP {st} under concurrent SQLite writes")
        finally:
            stop_ev.set()
            wt.join(timeout=3.0)

        # 2. Simulated transient SQLite OperationalError ("database is locked") -> safe 200 (never 503)
        with patch("app.handlers.admin_api._handle_admin_api_request_inner", side_effect=sqlite3.OperationalError("database is locked")):
            for path, expected_key in (
                ("/api/admin/withdrawals?limit=25", "withdrawals"),
                ("/api/admin/users?limit=25", "users"),
                ("/api/admin/orders?limit=25", "orders"),
            ):
                st, _, body = handle_admin_api_request(
                    method="GET",
                    path=path,
                    headers=headers,
                    body_bytes=b"",
                    session_manager=session_mgr,
                    nonce_registry=nonce_reg,
                    admin_ids={admin_id},
                    firestore_repo=self.repo,
                )
                self.assertEqual(st, 200, f"{path} returned HTTP {st} during SQLite lock")
                data = json.loads(body.decode("utf-8"))
                self.assertTrue(data.get("success"))
                self.assertFalse(data.get("degraded"))
                self.assertIsInstance(data.get(expected_key), list)

    def test_33_user_inspector_large_history_bounded_payload_and_repeated_load(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        uid = 99112233
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": "heavy_history_user",
            "first_name": "Heavy",
            "language": "en",
        })
        self.repo.client.collection("balances").document(str(uid)).set({
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 1800000,
            "available_gpc": 180,
            "available_coupon": 0,
        })
        # Seed 180 orders with bulky raw_api_response payloads + 160 ledger transactions
        for i in range(180):
            code = f"ORD-HEAVY-{i:04d}"
            self.repo.client.collection("orders").document(code).set({
                "id": code,
                "order_code": code,
                "order_id_normalized": f"GPA.3300-0000-0000-{i:05d}",
                "user_id": uid,
                "telegram_id": uid,
                "item_type": "GPC",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 10000,
                "raw_api_response": "X" * 4096,
                "created_at": f"2026-12-05 12:{(i // 60) % 60:02d}:{i % 60:02d}",
            })
        for j in range(160):
            ecode = f"TX-HEAVY-{j:04d}"
            self.repo.append_ledger_entry({
                "entry_code": ecode,
                "user_id": uid,
                "entry_type": "ORDER_CREDIT",
                "amount_minor": 10000,
                "related_order_id": f"ORD-HEAVY-{j:04d}",
                "reason": f"Heavy order {j}",
            })

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        nonce_reg = NonceRegistry()
        admin_id = 889977
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "heavy_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        for _ in range(5):
            st, _, body = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users/{uid}/full-profile",
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=nonce_reg,
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st, 200)
            payload = json.loads(body.decode("utf-8"))
            prof = payload["profile"]
            self.assertEqual(prof["orders_summary"]["total_orders"], 180)
            self.assertLessEqual(len(prof["orders"]), 100)
            self.assertLessEqual(len(prof["orders_summary"]["gpc_orders"]), 100)
            self.assertLessEqual(len(prof["transactions"]), 100)
            for o_item in prof["orders"]:
                self.assertNotIn("raw_api_response", o_item)

    def test_34_stateless_7_day_admin_session_survives_restart_fresh_repo(self):
        import json
        import time
        from app.database.sqlite_repo import SQLiteRepository
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        admin_id = 889988
        now_t = time.time()
        mgr_before = AdminSessionManager(firestore_repo=self.repo)
        token, _ = mgr_before.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "restart_admin", "role": "super_admin"},
            now_ts=now_t,
            password_verified=True,
        )
        self.assertTrue(token.startswith("pob1."))

        # Simulate container restart with brand-new in-memory repo & fresh AdminSessionManager
        fresh_repo = SQLiteRepository(use_mock=True)
        mgr_after = AdminSessionManager(firestore_repo=fresh_repo)
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # Valid immediately after restart AND 6 days later (within 7-day 604800s TTL)
        for offset_sec in (0, 6 * 86400):
            st, _, body = handle_admin_api_request(
                method="GET",
                path="/api/admin/users?limit=10",
                headers=headers,
                body_bytes=b"",
                now_ts=now_t + offset_sec,
                session_manager=mgr_after,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=fresh_repo,
            )
            self.assertEqual(st, 200, f"Stateless session rejected at +{offset_sec}s: {body.decode('utf-8')}")
            self.assertNotIn("Valid administrator authentication session required", body.decode("utf-8"))

        # Explicit revocation immediately invalidates the stateless token
        mgr_after.revoke_session(token)
        self.assertIsNone(mgr_after.validate_session(token, now_ts=now_t + 10))

    def test_35_automated_refund_check_24h_once_per_day_persists_across_restarts(self):
        import os
        import tempfile
        from unittest.mock import MagicMock, patch
        from app.database.sqlite_repo import SQLiteRepository
        from app.services.order_service import OrderService

        gpa_id = "GPA.3358-9999-8888-77777"
        order_code = "ORD-24H-ONCE-1"
        uid = 66554477

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "refund_24h.db")
            repo1 = SQLiteRepository(db_path=db_path)
            repo1.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": "daily_refund_u",
                "first_name": "Daily",
            })
            repo1.client.collection("balances").document(str(uid)).set({
                "user_id": uid,
                "telegram_id": uid,
                "available_paisa": 10000,
                "available_gpc": 1,
                "available_coupon": 0,
            })
            repo1.client.collection("orders").document(order_code).set({
                "id": order_code,
                "order_code": order_code,
                "order_id_normalized": gpa_id,
                "user_id": uid,
                "telegram_id": uid,
                "item_type": "GPC",
                "list_price": 1,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 10000,
                "is_refunded": False,
                "created_at": "2026-12-05 12:00:00",
            })

            fake_gp = MagicMock()
            fake_gp.has_credentials.return_value = True
            fake_gp.list_voided_purchases.return_value = {
                "voidedPurchases": [{"orderId": gpa_id, "voidedReason": 1, "voidedSource": 0}]
            }

            svc1 = OrderService(firestore_repo=repo1, google_play_service=fake_gp)
            svc1._last_global_reconcile_at = 0.0

            with patch("app.handlers.admin_api._safe_send_telegram_notification") as mock_send:
                # 1. First automatic daily scan executes and sends notification strictly once
                r1 = svc1.reconcile_voided_purchases(also_verify_recent_orders=False)
                self.assertEqual(r1["status"], "COMPLETED")
                self.assertEqual(r1["refunded"], 1)
                self.assertEqual(mock_send.call_count, 1)
                self.assertEqual(fake_gp.list_voided_purchases.call_count, 1)

                # Verify last_refund_scan_at persisted in SQLite settings
                saved_ts = repo1.get_setting("last_refund_scan_at")
                self.assertTrue(bool(saved_ts and float(saved_ts) > 0))

                # 2. Simulated server restart with brand-new SQLiteRepository + OrderService
                repo2 = SQLiteRepository(db_path=db_path)
                svc2 = OrderService(firestore_repo=repo2, google_play_service=fake_gp)
                svc2._last_global_reconcile_at = 0.0

                r2 = svc2.reconcile_voided_purchases(also_verify_recent_orders=False)
                self.assertEqual(r2["status"], "COOLDOWN_SKIPPED")
                self.assertGreater(r2.get("next_run_in_seconds", 0), 3500)
                # Google Play API was NOT called again and notification was NOT sent again
                self.assertEqual(fake_gp.list_voided_purchases.call_count, 1)
                self.assertEqual(mock_send.call_count, 1)

    def test_36_perf_under_500ms_for_balance_withdrawals_200_and_user_inspector(self):
        import json
        import time
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request

        uid = 55443322
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": "perf_test_u",
            "first_name": "PerfUser",
            "language": "en",
        })
        self.repo.client.collection("balances").document(str(uid)).set({
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 250000,
            "available_gpc": 25,
            "available_coupon": 0,
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-PERF-OPEN",
            "user_id": uid,
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 450000,
            "reason": "Opening perf credit before 20 withdrawals",
        })
        # Seed 220 withdrawals across users
        for i in range(220):
            pcode = f"WD-PERF-{i:04d}"
            w_uid = uid if i < 20 else (60000 + i)
            self.repo.client.collection("withdrawals").document(pcode).set({
                "id": pcode,
                "payout_code": pcode,
                "user_id": w_uid,
                "telegram_id": w_uid,
                "amount_minor": 10000,
                "payment_method": "bKash",
                "account_number": "01711223344",
                "status": "PAID" if i % 2 == 0 else "REQUESTED",
                "created_at": f"2026-12-05 10:{(i // 60) % 60:02d}:{i % 60:02d}",
            })

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        nonce_reg = NonceRegistry()
        admin_id = 889999
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "perf_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 1. LedgerService.get_authoritative_user_balance < 0.5s
        t0 = time.perf_counter()
        bal = self.ledger_svc.get_authoritative_user_balance(uid, username="perf_test_u")
        t_bal = time.perf_counter() - t0
        self.assertLess(t_bal, 0.5, f"get_authoritative_user_balance took {t_bal:.3f}s")
        self.assertEqual(int(bal.get("available_paisa", 0)), 250000)

        # 2. GET /api/admin/withdrawals with 220+ rows < 0.5s
        t1 = time.perf_counter()
        st_w, _, b_w = handle_admin_api_request(
            method="GET",
            path="/api/admin/withdrawals?limit=50&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=nonce_reg,
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        t_wd = time.perf_counter() - t1
        self.assertEqual(st_w, 200)
        self.assertLess(t_wd, 0.5, f"GET /api/admin/withdrawals took {t_wd:.3f}s")
        wd_json = json.loads(b_w.decode("utf-8"))
        self.assertGreaterEqual(wd_json["total"], 220)
        self.assertEqual(len(wd_json["withdrawals"]), 50)

        # 3. GET /api/admin/users/{uid}/full-profile (User Inspector) < 0.5s
        t2 = time.perf_counter()
        st_u, _, b_u = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}/full-profile",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=nonce_reg,
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        t_ui = time.perf_counter() - t2
        self.assertEqual(st_u, 200)
        self.assertLess(t_ui, 0.5, f"User Inspector full-profile took {t_ui:.3f}s")
        ui_json = json.loads(b_u.decode("utf-8"))
        self.assertEqual(ui_json["profile"]["available_bdt"], 2500.0)

    def test_37_confirm_withdrawal_nagad_5000_bdt_succeeds_and_ignores_duplicate_taps(self):
        from unittest.mock import AsyncMock, MagicMock
        from app.handlers.user_handlers import ref_withdraw_callback

        uid = 77441122
        uname = "nagad_5000_user"
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": uname,
            "first_name": "NagadUser",
            "language": "en",
        })
        self.user_svc.set_user_payment_method(uid, "nagad", "01799887766")
        self.repo.client.collection("balances").document(str(uid)).set({
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 500000,
            "reserved_paisa": 0,
            "available_gpc": 50,
            "available_coupon": 0,
        })
        # Persist withdrawal draft in SQLite (simulating state survival across restart!)
        self.repo.client.collection("withdraw_drafts").document(str(uid)).set({
            "user_id": uid,
            "withdraw_method": "Nagad",
            "withdraw_wallet": "01799887766",
            "withdraw_amount_paisa": 500000,
            "withdraw_min_paisa": 5000,
            "active": True,
        })

        ctx = self._make_context()
        ctx.user_data = {}  # Empty user_data simulates container restart!

        def _make_cb_update(cbq_id: str):
            upd = MagicMock()
            upd.effective_user = MagicMock(id=uid, username=uname, first_name="NagadUser")
            upd.effective_message = MagicMock()
            upd.effective_message.reply_text = AsyncMock()
            q = MagicMock()
            q.id = cbq_id
            q.data = "withdraw_confirm"
            q.answer = AsyncMock()
            q.edit_message_text = AsyncMock()
            q.edit_message_reply_markup = AsyncMock()
            upd.callback_query = q
            return upd

        # 1. First tap on Confirm Withdrawal (5000.00 BDT via Nagad)
        u1 = _make_cb_update("cbq_nagad_5000_1")
        lp1 = asyncio.new_event_loop()
        try:
            lp1.run_until_complete(ref_withdraw_callback(u1, ctx))
        finally:
            lp1.close()

        u1.callback_query.answer.assert_awaited()
        u1.callback_query.edit_message_reply_markup.assert_awaited_with(reply_markup=None)
        u1.callback_query.edit_message_text.assert_awaited()
        msg1 = u1.callback_query.edit_message_text.call_args.args[0]
        self.assertIn("5000.00", msg1)
        self.assertIn("Nagad", msg1)
        self.assertIn("01799887766", msg1)
        self.assertNotIn("unexpected error", msg1.lower())

        bal_after = self.ledger_svc.get_user_balance(uid)
        self.assertEqual(int(bal_after.get("available_paisa", -1)), 0)
        self.assertEqual(int(bal_after.get("reserved_paisa", -1)), 500000)

        active_p = self.payout_svc.get_user_active_payout(uid)
        self.assertIsNotNone(active_p)
        self.assertEqual(int(active_p.get("amount_minor", 0)), 500000)

        # 2. Duplicate tap on Confirm Withdrawal must NOT error or create a second payout
        u2 = _make_cb_update("cbq_nagad_5000_2")
        lp2 = asyncio.new_event_loop()
        try:
            lp2.run_until_complete(ref_withdraw_callback(u2, ctx))
        finally:
            lp2.close()

        u2.callback_query.answer.assert_awaited()
        msg2 = u2.callback_query.edit_message_text.call_args.args[0]
        self.assertNotIn("unexpected error", msg2.lower())
        all_user_wds = self.repo.list_payouts_for_user(uid, limit=20)
        self.assertEqual(len(all_user_wds), 1)

    def test_38_verified_order_credit_persists_to_sqlite_and_matches_my_profile(self):
        import os
        import tempfile
        from app.database.sqlite_repo import SQLiteRepository
        from app.services.ledger_service import LedgerService
        from app.services.user_service import UserService

        uid = 80154399
        uname = "coupon_sync_u"
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "order_sync.db")
            repo1 = SQLiteRepository(db_path=db_path)
            repo1.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": uname,
                "first_name": "CouponSync",
                "language": "en",
            })
            repo1.client.collection("balances").document(str(uid)).set({
                "user_id": uid,
                "telegram_id": uid,
                "available_paisa": 363850,
                "lifetime_credited_paisa": 363850,
                "available_gpc": 0,
                "available_coupon": 30.71,
            })
            repo1.append_ledger_entry({
                "entry_code": "ADJ-SYNC-OPEN",
                "user_id": uid,
                "entry_type": "ADMIN_ADJUSTMENT",
                "amount_minor": 363850,
                "reason": "Opening sync balance",
            })

            ok = repo1.atomic_credit_order(
                user_id=uid,
                order_code="ORD-COUPON-SYNC-1",
                amount_minor=18090,
                item_type="COUPON",
                order_updates={
                    "order_id_normalized": "GPA.3346-4875-1662-01599",
                    "list_price": 2.01,
                    "item_type": "COUPON",
                },
            )
            self.assertTrue(ok)

            # Verify from a brand-new SQLiteRepository instance (proving SQLite kv_store persisted!)
            repo2 = SQLiteRepository(db_path=db_path)
            ls2 = LedgerService(firestore_repo=repo2)
            bal2 = ls2.get_authoritative_user_balance(uid, username=uname)
            self.assertEqual(int(bal2["available_paisa"]), 381940)
            fresh_b = repo2._read_fresh_doc("balances", str(uid))
            self.assertIsNotNone(fresh_b)
            self.assertEqual(int(fresh_b["available_paisa"]), 381940)
            self.assertAlmostEqual(float(fresh_b["available_coupon"]), 32.72, places=2)

    def test_39_full_withdrawal_and_mark_paid_zeroes_available_vault_across_aliases(self):
        import json
        import os
        import tempfile
        from app.database.sqlite_repo import SQLiteRepository
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
        from app.services.ledger_service import LedgerService

        uid = 8560553334
        uname = "popshotadmin"
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "ghost_zero.db")
            repo1 = SQLiteRepository(db_path=db_path)
            repo1.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": uname,
                "first_name": "Popshot",
                "language": "en",
                "available_paisa": 500000,
                "balance_paisa": 500000,
            })
            # Seed both numeric & handle alias balance docs (matching real-world mixed-alias state)
            bal_seed = {
                "user_id": uid,
                "telegram_id": uid,
                "available_paisa": 500000,
                "reserved_paisa": 0,
                "lifetime_paid_paisa": 0,
                "available_gpc": 0,
                "available_coupon": 0,
            }
            repo1.client.collection("balances").document(str(uid)).set(dict(bal_seed))
            repo1.client.collection("balances").document(f"@{uname}").set(dict(bal_seed))
            repo1.append_ledger_entry({
                "entry_code": "ADJ-GHOST-OPEN",
                "user_id": uid,
                "entry_type": "ADMIN_ADJUSTMENT",
                "amount_minor": 500000,
                "reason": "Opening balance before full withdrawal",
            })

            # 1. Reserve full 5000.00 BDT withdrawal
            ok_res, tag_res = repo1.atomic_reserve_payout(
                user_id=uid,
                payout_code="PAY-GHOST-5000",
                amount_minor=500000,
                payment_method="Nagad",
                recipient_wallet="01711223344",
            )
            self.assertTrue(ok_res, tag_res)

            # 2. Mark Paid
            ok_paid, tag_paid = repo1.atomic_complete_payout(
                payout_code="PAY-GHOST-5000",
                admin_telegram_id=999,
                payment_reference="TRX-5000-OK",
            )
            self.assertTrue(ok_paid, tag_paid)

            # 3. Read from a brand-new SQLiteRepository instance (fresh disk state!)
            repo2 = SQLiteRepository(db_path=db_path)
            ls2 = LedgerService(firestore_repo=repo2)
            bal2 = ls2.get_authoritative_user_balance(uid, username=uname)
            self.assertEqual(int(bal2["available_paisa"]), 0)
            self.assertEqual(int(bal2["reserved_paisa"]), 0)
            self.assertEqual(int(bal2["lifetime_paid_paisa"]), 500000)

            # 4. Verify Admin Panel User Inspector shows 0.00 BDT Available Vault & 5000.00 BDT Lifetime Disbursed
            session_mgr = AdminSessionManager(firestore_repo=repo2)
            admin_id = 889901
            token, _ = session_mgr.create_session(
                user_id=admin_id,
                user_data={"user_id": admin_id, "username": "audit_admin", "role": "super_admin"},
                password_verified=True,
            )
            st, _, body = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users/{uid}/full-profile",
                headers={"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"},
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=repo2,
            )
            self.assertEqual(st, 200)
            prof = json.loads(body.decode("utf-8"))["profile"]
            self.assertEqual(prof["available_bdt"], 0.0)
            self.assertEqual(prof["pending_bdt"], 0.0)
            self.assertEqual(prof["lifetime_paid_bdt"], 5000.0)

    def test_40_zero_bot_profile_matches_admin_users_and_inspector_zero_no_500_ghost(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
        from app.handlers.user_handlers import show_profile

        uid = 8560559988
        uname = "ghost500_u"
        # Stale user-row balance (500.00 BDT = 50000 paisa) + stale handle alias + orphaned ledger credit
        self.repo.client.collection("users").document(str(uid)).set({
            "id": uid,
            "telegram_id": uid,
            "username": uname,
            "first_name": "GhostZero",
            "language": "en",
            "available_paisa": 50000,
            "balance_paisa": 50000,
            "balance_minor": 50000,
        })
        self.repo.client.collection("balances").document(str(uid)).set({
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 0,
            "reserved_paisa": 0,
            "lifetime_credited_paisa": 50000,
            "lifetime_paid_paisa": 50000,
            "available_gpc": 0,
            "available_coupon": 0,
        })
        self.repo.client.collection("balances").document(f"@{uname}").set({
            "user_id": f"@{uname}",
            "available_paisa": 50000,
            "reserved_paisa": 0,
        })
        self.repo.append_ledger_entry({
            "entry_code": "TX-GHOST-500",
            "user_id": uid,
            "entry_type": "ORDER_CREDIT",
            "amount_minor": 50000,
            "reason": "Legacy credit before payout",
        })
        self.repo.client.collection("withdrawals").document("WD-GHOST-PAID").set({
            "id": "WD-GHOST-PAID",
            "payout_code": "WD-GHOST-PAID",
            "user_id": uid,
            "telegram_id": uid,
            "amount_minor": 50000,
            "status": "PAID",
            "payment_method": "bKash",
        })
        self.repo.invalidate_users_cache()

        # 1. Bot My Profile shows 0 BDT
        ctx = self._make_context()
        u_prof = self._make_update(uid, uname, "GhostZero")
        lp = asyncio.new_event_loop()
        try:
            lp.run_until_complete(show_profile(u_prof, ctx))
        finally:
            lp.close()
        prof_txt = u_prof.effective_message.reply_text.call_args.args[0]
        self.assertIn("Total: 0 BDT", prof_txt)

        # 2. Admin Panel Users, User Detail, User Inspector, and Reconcile-Balance ALL report 0.00 BDT
        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        nonce_reg = NonceRegistry()
        admin_id = 889902
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "zero_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        st_l, _, b_l = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users?search={uname}&limit=20",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=nonce_reg,
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_l, 200)
        users_found = json.loads(b_l.decode("utf-8"))["users"]
        self.assertTrue(users_found)
        self.assertEqual(users_found[0]["available_bdt"], 0.0)
        self.assertEqual(users_found[0]["balance_minor"], 0)

        for ep, key in ((f"/api/admin/users/{uid}", "user"), (f"/api/admin/users/{uid}/full-profile", "profile")):
            st_e, _, b_e = handle_admin_api_request(
                method="GET",
                path=ep,
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=nonce_reg,
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_e, 200)
            obj = json.loads(b_e.decode("utf-8"))[key]
            self.assertEqual(obj["available_bdt"], 0.0)
            self.assertEqual(obj["balance_minor"], 0)

        st_r, _, b_r = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{uid}/reconcile-balance",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=nonce_reg,
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_r, 200)
        rec_data = json.loads(b_r.decode("utf-8"))
        self.assertEqual(rec_data["available_paisa"], 0)
        self.assertEqual(rec_data["available_bdt"], 0.0)

    def test_41_atomic_reject_payout_persists_to_sqlite_and_syncs_aliases(self):
        import os
        import tempfile
        from app.database.sqlite_repo import SQLiteRepository
        from app.services.ledger_service import LedgerService

        uid = 8560557711
        uname = "reject_sync_u"
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "reject_sync.db")
            repo1 = SQLiteRepository(db_path=db_path)
            repo1.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": uname,
                "first_name": "RejectSync",
            })
            repo1.client.collection("balances").document(str(uid)).set({
                "user_id": uid,
                "telegram_id": uid,
                "available_paisa": 25000,
                "reserved_paisa": 0,
                "available_gpc": 2,
                "available_coupon": 1,
            })

            ok_res, _ = repo1.atomic_reserve_payout(
                user_id=uid,
                payout_code="PAY-REJECT-SYNC-1",
                amount_minor=25000,
                payment_method="bKash",
                recipient_wallet="01711002233",
            )
            self.assertTrue(ok_res)

            ok_rej, tag_rej = repo1.atomic_reject_payout(
                payout_code="PAY-REJECT-SYNC-1",
                admin_telegram_id=999,
                review_note="Invalid wallet verification",
            )
            self.assertTrue(ok_rej, tag_rej)

            # Verify from fresh SQLiteRepository instance (simulating restart)
            repo2 = SQLiteRepository(db_path=db_path)
            ls2 = LedgerService(firestore_repo=repo2)
            bal2 = ls2.get_authoritative_user_balance(uid, username=uname)
            self.assertEqual(int(bal2["available_paisa"]), 25000)
            self.assertEqual(int(bal2["reserved_paisa"]), 0)
            p_doc = repo2._read_fresh_doc("withdrawals", "PAY-REJECT-SYNC-1")
            self.assertIsNotNone(p_doc)
            self.assertEqual(p_doc.get("status"), "REJECTED")

    def test_42_ledger_balances_vs_balances_mismatch_reconciles_to_zero_everywhere(self):
        import json
        import os
        import tempfile
        from app.database.sqlite_repo import SQLiteRepository
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
        from app.services.ledger_service import LedgerService

        uid = 8560554433
        uname = "lb_mismatch_u"
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "lb_mismatch.db")
            repo1 = SQLiteRepository(db_path=db_path)
            repo1.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": uname,
                "first_name": "LBMismatch",
                "available_paisa": 50000,
                "balance_paisa": 50000,
            })
            # Settled 0 balance in `balances`, while stale 500.00 BDT (50000 paisa) remains in `ledger_balances` & `@username`
            repo1.client.collection("balances").document(str(uid)).set({
                "user_id": uid,
                "telegram_id": uid,
                "available_paisa": 0,
                "reserved_paisa": 0,
                "lifetime_credited_paisa": 50000,
                "lifetime_paid_paisa": 50000,
            })
            repo1.client.collection("ledger_balances").document(str(uid)).set({
                "user_id": uid,
                "available_paisa": 50000,
                "reserved_paisa": 0,
                "lifetime_credited_paisa": 50000,
                "lifetime_paid_paisa": 0,
            })
            repo1.client.collection("ledger_balances").document(f"@{uname}").set({
                "user_id": f"@{uname}",
                "available_paisa": 50000,
                "reserved_paisa": 0,
            })

            # 1. Startup/on-demand reconcile_all_user_balances aligns everything to 0 without deleting rows
            ls1 = LedgerService(firestore_repo=repo1, balance_dao=repo1.balance_dao)
            count = ls1.reconcile_all_user_balances()
            self.assertGreaterEqual(count, 1)

            # 2. Fresh repository instance (restart) -> Bot, Admin Users, and User Inspector ALL show 0.00 BDT
            repo2 = SQLiteRepository(db_path=db_path)
            ls2 = LedgerService(firestore_repo=repo2, balance_dao=repo2.balance_dao)
            bal2 = ls2.get_authoritative_user_balance(uid, username=uname)
            self.assertEqual(int(bal2["available_paisa"]), 0)

            session_mgr = AdminSessionManager(firestore_repo=repo2)
            admin_id = 889903
            token, _ = session_mgr.create_session(
                user_id=admin_id,
                user_data={"user_id": admin_id, "username": "lb_admin", "role": "super_admin"},
                password_verified=True,
            )
            headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}
            st_u, _, b_u = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users?search={uname}&limit=20",
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=repo2,
            )
            self.assertEqual(st_u, 200)
            u_row = json.loads(b_u.decode("utf-8"))["users"][0]
            self.assertEqual(u_row["available_bdt"], 0.0)
            self.assertEqual(u_row["balance_minor"], 0)

            st_fp, _, b_fp = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users/{uid}/full-profile",
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=repo2,
            )
            self.assertEqual(st_fp, 200)
            self.assertEqual(json.loads(b_fp.decode("utf-8"))["profile"]["available_bdt"], 0.0)

    def test_43_order_verified_2_01_coupon_matches_my_profile_non_mock_production(self):
        import os
        import tempfile
        from app.database.sqlite_repo import SQLiteRepository
        from app.handlers.user_handlers import show_profile
        from app.services.ledger_service import LedgerService
        from app.services.user_service import UserService

        uid = 8560551234
        uname = "coupon3272_u"
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "prod_coupon.db")
            repo = SQLiteRepository(db_path=db_path, use_mock=False)
            repo.client.collection("users").document(str(uid)).set({
                "id": uid,
                "telegram_id": uid,
                "username": uname,
                "first_name": "CouponProd",
                "language": "en",
            })
            seed_bal = {
                "user_id": uid,
                "telegram_id": uid,
                "available_paisa": 363850,
                "lifetime_credited_paisa": 363850,
                "available_gpc": 0,
                "available_coupon": 30.71,
            }
            repo.client.collection("balances").document(str(uid)).set(dict(seed_bal))
            repo.client.collection("ledger_balances").document(str(uid)).set(dict(seed_bal))
            repo.append_ledger_entry({
                "entry_code": "ADJ-PROD-OPEN",
                "user_id": uid,
                "entry_type": "ADMIN_ADJUSTMENT",
                "amount_minor": 363850,
                "reason": "Opening production balance",
            })

            # Verify a 2.01 Coupon (+180.90 BDT = 18090 paisa) order in production use_mock=False mode
            ok = repo.atomic_credit_order(
                user_id=uid,
                order_code="ORD-COUPON-3272",
                amount_minor=18090,
                item_type="COUPON",
                order_updates={
                    "order_id_normalized": "GPA.3395-6166-4376-12444",
                    "list_price": 2.01,
                    "item_type": "COUPON",
                },
            )
            self.assertTrue(ok)

            # Immediately call Bot My Profile (show_profile) -> must show 32.72 Coupon & 3819.40 BDT (never 30.71 / 3638.50)
            ctx = self._make_context()
            ctx.bot_data["firestore_repo"] = repo
            ctx.bot_data["user_service"] = UserService(firestore_repo=repo)
            ctx.bot_data["ledger_service"] = LedgerService(firestore_repo=repo, balance_dao=repo.balance_dao)

            u_prof = self._make_update(uid, uname, "CouponProd")
            lp = asyncio.new_event_loop()
            try:
                lp.run_until_complete(show_profile(u_prof, ctx))
            finally:
                lp.close()
            prof_txt = u_prof.effective_message.reply_text.call_args.args[0]
            self.assertIn("Coupon: 32.72", prof_txt)
            self.assertIn("Total: 3819.40 BDT", prof_txt)
            self.assertNotIn("30.71", prof_txt)
            self.assertNotIn("3638.50", prof_txt)

    def test_44_live_cache_invalidation_and_healthz_broken_pipe_safety(self):
        import io
        import json
        import time
        from unittest.mock import MagicMock
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
        from app.services.admin_dashboard_service import AdminDashboardService, clear_dashboard_cache
        from app.webhook import WebhookHTTPRequestHandler, handle_webhook_request

        # 1. /healthz returns 200 in < 50ms with no-store Cache-Control and zero DB reads
        t0 = time.perf_counter()
        st_h, hdr_h, body_h = handle_webhook_request("GET", "/healthz", {}, b"")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(st_h, 200)
        self.assertLess(elapsed_ms, 50.0)
        self.assertIn("no-store", hdr_h.get("Cache-Control", ""))
        self.assertIn(b"ok", body_h.lower())

        # 2. BrokenPipeError on client disconnect is absorbed silently in WebhookHTTPRequestHandler._dispatch
        handler = WebhookHTTPRequestHandler.__new__(WebhookHTTPRequestHandler)
        handler.path = "/healthz"
        handler.headers = {}
        handler.rfile = io.BytesIO(b"")
        handler.wfile = MagicMock()
        handler.wfile.write.side_effect = BrokenPipeError("Client disconnected")
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()
        handler._dispatch("GET")  # Must not raise!

        # 3. Cache invalidation clears AdminDashboardService cache immediately on order/user writes
        clear_dashboard_cache()
        dash_svc = AdminDashboardService(firestore_repo=self.repo)
        ov1 = dash_svc.get_overview(period="today")
        base_orders = int(ov1["kpis"].get("total_orders", 0))

        self.repo.atomic_credit_order(
            user_id=990011,
            order_code="ORD-LIVE-SYNC-1",
            amount_minor=10000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.3300-1111-2222-33333", "list_price": 1},
        )
        ov2 = dash_svc.get_overview(period="today")
        self.assertGreater(int(ov2["kpis"].get("total_orders", 0)), base_orders)

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889904
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "live_admin", "role": "super_admin"},
            password_verified=True,
        )
        st_u, hdr_u, b_u = handle_admin_api_request(
            method="GET",
            path="/api/admin/users?limit=20",
            headers={"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"},
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_u, 200)
        self.assertIn("no-store", hdr_u.get("Cache-Control", ""))
        self.assertTrue(json.loads(b_u.decode("utf-8"))["success"])

    def test_45_outbound_telegram_notification_and_error_dedup_60s(self):
        import sys
        from unittest.mock import AsyncMock, MagicMock, patch
        try:
            import dotenv  # noqa: F401
        except ImportError:
            sys.modules.setdefault("dotenv", MagicMock())
        import bot as bot_mod
        from app.handlers.admin_api import _NOTIF_DEDUP_TS, _safe_send_telegram_notification

        _NOTIF_DEDUP_TS.clear()
        bot_mod._ERROR_REPLY_DEDUP_TS.clear()

        fake_bot_app = MagicMock()
        fake_bot_app.bot.send_message = AsyncMock(return_value=True)
        fake_run_coro = MagicMock(side_effect=lambda c: c.close() if hasattr(c, "close") else None)

        with patch("app.webhook._bot_app", fake_bot_app, create=True), patch("app.webhook._run_coro", fake_run_coro, create=True):
            # Same notification twice within 60s -> only 1 outbound send
            ok1 = _safe_send_telegram_notification(88776655, "Your payout PAY-1 is paid.")
            ok2 = _safe_send_telegram_notification(88776655, "Your payout PAY-1 is paid.")
            # Different notification -> sends
            ok3 = _safe_send_telegram_notification(88776655, "Your payout PAY-2 is paid.")
            self.assertTrue(ok1 and ok2 and ok3)
            self.assertEqual(fake_run_coro.call_count, 2)

        # Error handler deduplicates identical error replies within 60s for same user
        from telegram import Update
        upd = MagicMock(spec=Update) if isinstance(Update, type) else MagicMock()
        upd.effective_user = MagicMock(id=44556677)
        upd.effective_chat = MagicMock(id=44556677)
        upd.effective_message = MagicMock()
        upd.effective_message.reply_text = AsyncMock()
        ctx = MagicMock()
        ctx.error = RuntimeError("transient error")
        ctx.user_data = {"lang": "en"}

        lp = asyncio.new_event_loop()
        try:
            lp.run_until_complete(bot_mod.error_handler(upd, ctx))
            lp.run_until_complete(bot_mod.error_handler(upd, ctx))
        finally:
            lp.close()
        self.assertEqual(upd.effective_message.reply_text.call_count, 1)

    def test_46_refund_window_skips_old_orders_and_gp_metadata_cache(self):
        from unittest.mock import MagicMock
        from app.services.google_play_service import GooglePlayService
        from app.services.order_service import OrderService

        # 1. Orders older than 30-day active refund window are skipped by reconcile_voided_purchases
        self.repo.client.collection("orders").document("ORD-OLD-WINDOW-1").set({
            "id": "ORD-OLD-WINDOW-1",
            "order_code": "ORD-OLD-WINDOW-1",
            "order_id_normalized": "GPA.3300-0000-0000-00099",
            "user_id": 991100,
            "telegram_id": 991100,
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "is_refunded": False,
            "created_at": "2020-01-01 00:00:00",
        })
        fake_gp = MagicMock()
        fake_gp.has_credentials.return_value = True
        fake_gp.list_voided_purchases.return_value = {"voidedPurchases": []}
        ord_svc = OrderService(firestore_repo=self.repo, google_play_service=fake_gp)
        res = ord_svc.reconcile_voided_purchases(force=True, also_verify_recent_orders=True)
        self.assertEqual(res["status"], "COMPLETED")
        self.assertEqual(fake_gp.verify_order_by_id.call_count, 0)

        # 2. GooglePlayService.verify_order_by_id caches repeated lookups for 300s
        mock_exec = MagicMock()
        mock_exec.execute.return_value = {
            "orderId": "GPA.3355-4444-3333-22222",
            "state": "PROCESSED",
            "lineItems": [{"productId": "sku_1"}],
        }
        mock_client = MagicMock()
        mock_client.orders.return_value.get.return_value = mock_exec
        gp_svc = GooglePlayService(
            owned_packages={"com.example.app"},
            service_account_info={"type": "service_account", "project_id": "p", "client_email": "a@b.iam.gserviceaccount.com", "private_key": "k"},
            service_client=mock_client,
        )
        gp_svc._order_lookup_cache.clear()

        r1 = gp_svc.verify_order_by_id("GPA.3355-4444-3333-22222", package_name="com.example.app")
        r2 = gp_svc.verify_order_by_id("GPA.3355-4444-3333-22222", package_name="com.example.app")
        self.assertEqual(r1.order_id, "GPA.3355-4444-3333-22222")
        self.assertEqual(r2.order_id, "GPA.3355-4444-3333-22222")
        self.assertEqual(mock_client.orders.return_value.get.call_count, 1)

    def test_47_bot_and_admin_balance_parity_across_all_mutations(self):
        import asyncio
        import json
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock
        from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
        from app.handlers.user_handlers import show_profile, start_withdrawal
        from app.services.ledger_service import LedgerService
        from app.services.order_service import OrderService
        from app.services.payout_service import PayoutService
        from app.services.settings_service import SettingsService
        from app.services.user_service import UserService

        reset_session_runtime()
        uid = 99441122
        uname = "parity_user_9944"
        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        ss = SettingsService(firestore_repo=self.repo)
        osvc = OrderService(firestore_repo=self.repo, ledger_service=ls, settings_service=ss)
        psvc = PayoutService(firestore_repo=self.repo, ledger_service=ls, settings_service=ss)
        us.get_or_create_user(uid, uname, "Parity User")

        sess = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889904
        tok, _ = sess.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "super_admin", "role": "super_admin"},
            password_verified=True,
        )

        def _assert_all_surfaces_match(expected_bdt_int_or_str, expected_paisa):
            # 1. LedgerService.compute_user_balance_summary
            summary = ls.compute_user_balance_summary(uid, username=uname)
            self.assertEqual(summary["available_paisa"], expected_paisa)

            # 2. Bot My Profile
            msg_prof = MagicMock()
            msg_prof.reply_text = AsyncMock()
            upd_prof = SimpleNamespace(
                effective_user=SimpleNamespace(id=uid, username=uname, first_name="Parity User"),
                effective_message=msg_prof,
                callback_query=None,
            )
            ctx = SimpleNamespace(
                bot_data={
                    "user_service": us,
                    "ledger_service": ls,
                    "settings_service": ss,
                    "order_service": osvc,
                    "payout_service": psvc,
                    "firestore_repo": self.repo,
                },
                user_data={},
            )
            asyncio.run(show_profile(upd_prof, ctx))
            prof_text = msg_prof.reply_text.call_args.args[0]
            self.assertIn(f"Total: {expected_bdt_int_or_str} BDT", prof_text)

            # 3. Admin Users list
            st_l, _, body_l = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users?search={uid}",
                headers={"Authorization": f"Bearer {tok}"},
                body_bytes=b"",
                firestore_repo=self.repo,
                ledger_service=ls,
                user_service=us,
                admin_ids={admin_id},
            )
            self.assertEqual(st_l, 200)
            users_list = json.loads(body_l.decode("utf-8")).get("users", [])
            self.assertTrue(users_list)
            self.assertEqual(users_list[0]["balance_minor"], expected_paisa)

            # 4. Admin User Inspector
            st_i, _, body_i = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users/{uid}",
                headers={"Authorization": f"Bearer {tok}"},
                body_bytes=b"",
                firestore_repo=self.repo,
                ledger_service=ls,
                user_service=us,
                order_service=osvc,
                payout_service=psvc,
                admin_ids={admin_id},
            )
            self.assertEqual(st_i, 200)
            insp = json.loads(body_i.decode("utf-8"))
            self.assertEqual(insp["user"]["balance_minor"], expected_paisa)

            # 5. Stored users doc matches
            u_doc = self.repo.get_user(uid)
            self.assertEqual(int(u_doc.get("balance_paisa", 0)), expected_paisa)

        # Step A: Order Verified (+10000 paisa = 100 BDT)
        self.repo.client.collection("orders").document("ORD-PARITY-1").set({
            "id": "ORD-PARITY-1",
            "order_code": "ORD-PARITY-1",
            "order_id_normalized": "GPA.9944-1111-2222-00001",
            "user_id": uid,
            "telegram_id": uid,
            "submission_status": "PENDING_REVIEW",
            "financial_status": "UNCREDITED",
            "item_type": "GPC",
            "list_price": 1.0,
            "reward_amount_minor": 10000,
        })
        self.assertTrue(self.repo.atomic_credit_order(uid, "ORD-PARITY-1", 10000, item_type="GPC", order_updates={"order_id_normalized": "GPA.9944-1111-2222-00001"}))
        _assert_all_surfaces_match("100", 10000)

        # Step B: Withdrawal Requested (-10000 paisa -> 0 paisa = 0 BDT)
        ok_wd, res_wd = self.repo.atomic_reserve_payout(uid, "WD-PARITY-1", 10000, "bKash", "01700000000")
        self.assertTrue(ok_wd, f"atomic_reserve_payout failed: {res_wd}")
        _assert_all_surfaces_match("0", 0)

        # Step C: Withdrawal Rejected (+10000 paisa back -> 10000 paisa = 100 BDT)
        self.assertTrue(self.repo.atomic_reject_payout("WD-PARITY-1", admin_id, "Test reject")[0])
        _assert_all_surfaces_match("100", 10000)

        # Step D: Admin Manual Adjustment (+5000 paisa -> 15000 paisa = 150 BDT)
        st_adj, _, _ = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{uid}/adjust-balance",
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            body_bytes=json.dumps({"direction": "CREDIT", "amount_paisa": 5000, "reason": "Parity test"}).encode("utf-8"),
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_adj, 200)
        _assert_all_surfaces_match("150", 15000)

        # Step E: Order Refund (-10000 paisa -> 5000 paisa = 50 BDT)
        ok_ref, _ = self.repo.atomic_refund_order("ORD-PARITY-1", admin_id, "Refund test")
        self.assertTrue(ok_ref)
        _assert_all_surfaces_match("50", 5000)

        # Step F: Startup reconciliation keeps drifted users.balance_paisa aligned
        self.repo.update_user(uid, balance_paisa=999999, available_paisa=999999, balance_minor=999999)
        ls.reconcile_user_balances_if_needed()
        _assert_all_surfaces_match("50", 5000)

    def test_48_health_under_5ms_wal_pragmas_and_balance_ttl_cache(self):
        import time
        from pathlib import Path
        import tempfile
        from app.database.connection import Database
        from app.services.ledger_service import LedgerService
        from app.webhook import handle_webhook_request

        # 1. GET /health responds in <5ms without DB or HF calls (warm call)
        handle_webhook_request("GET", "/health", {}, b"")
        t0 = time.perf_counter()
        st, hdrs, body = handle_webhook_request("GET", "/health", {}, b"")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(st, 200)
        self.assertIn(b'"status": "ok"', body)
        self.assertLess(elapsed_ms, 5.0)

        # 2. Database WAL PRAGMAs verified
        with tempfile.TemporaryDirectory() as td:
            db = Database(Path(td) / "pragma_test.db")
            with db.get_connection() as conn:
                jm = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
                cs = int(conn.execute("PRAGMA cache_size;").fetchone()[0])
                ts = int(conn.execute("PRAGMA temp_store;").fetchone()[0])
                self.assertEqual(jm, "wal")
                self.assertEqual(cs, -4000)
                self.assertEqual(ts, 2)  # MEMORY

        # 3. LedgerService balance TTL cache invalidates immediately on write
        ls = LedgerService(firestore_repo=self.repo)
        ls.invalidate_balance_cache()
        uid = 99887711
        self.repo.update_user(uid, username="ttl_user", balance_paisa=0)
        b1 = ls.get_authoritative_user_balance(uid)
        self.assertEqual(b1["available_paisa"], 0)
        self.repo.update_balances(uid, available_paisa=25000, balance_paisa=25000, balance_minor=25000)
        self.repo.invalidate_users_cache(uid)
        b2 = ls.get_authoritative_user_balance(uid)
        self.assertEqual(b2["available_paisa"], 25000)

    def test_49_serialized_google_play_gateway_and_90s_watcher_delay(self):
        import threading
        import time
        from pathlib import Path
        from unittest.mock import MagicMock
        from app.services.google_play_service import GooglePlayService

        # 1. GooglePlayService._execute_serialized never overlaps across concurrent threads
        active = 0
        max_active = 0
        count_lock = threading.Lock()

        def _slow_exec():
            nonlocal active, max_active
            with count_lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.03)
            with count_lock:
                active -= 1
            return {"orderId": "GPA.1111-2222-3333-44444", "state": "PROCESSED", "lineItems": [{"productId": "sku"}]}

        mock_client = MagicMock()
        mock_client.orders.return_value.get.return_value.execute.side_effect = _slow_exec
        gp_svc = GooglePlayService(
            owned_packages={"com.example.app"},
            service_account_info={"type": "service_account", "project_id": "p", "client_email": "a@b.iam.gserviceaccount.com", "private_key": "k"},
            service_client=mock_client,
        )
        gp_svc._order_lookup_cache.clear()

        threads = [
            threading.Thread(
                target=gp_svc.verify_order_by_id,
                args=(f"GPA.1111-2222-3333-4444{i}",),
                kwargs={"package_name": "com.example.app", "bypass_cache": True},
            )
            for i in range(4)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        self.assertEqual(max_active, 1)

        # 2. Startup delay of 90s configured in both webhook.py and bot.py
        wh_src = Path("app/webhook.py").read_text(encoding="utf-8")
        bot_src = Path("bot.py").read_text(encoding="utf-8")
        self.assertIn('REFUND_WATCHER_STARTUP_DELAY_SECONDS", "90"', wh_src)
        self.assertIn('REFUND_WATCHER_STARTUP_DELAY_SECONDS", "90"', bot_src)

    def test_50_once_only_refund_notification_persists_across_restore(self):
        import shutil
        import sqlite3
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.database.sqlite_repo import SQLiteRepository
        from app.services.db_backup_sync import create_online_sqlite_backup
        from app.services.order_service import OrderService

        with tempfile.TemporaryDirectory() as td:
            db1_path = Path(td) / "live.sqlite"
            bak_path = Path(td) / "backup.sqlite"
            db2_path = Path(td) / "restored.sqlite"

            repo1 = SQLiteRepository(db_path=db1_path, use_mock=False)
            ord1 = {
                "id": "ORD-ONCE-50",
                "order_code": "ORD-ONCE-50",
                "order_id_normalized": "GPA.5050-1111-2222-33333",
                "user_id": 775533,
                "telegram_id": 775533,
                "reversed_paisa": 8000,
                "reward_amount_minor": 8000,
            }
            repo1.client.collection("orders").document("ORD-ONCE-50").set(ord1)
            svc1 = OrderService(firestore_repo=repo1)

            with patch("app.handlers.admin_api._safe_send_telegram_notification") as mock_send:
                # First call sends once
                svc1._notify_refund_to_user(dict(ord1), {"available_paisa": 0, "refunded_gpc": 1, "refunded_coupon": 0})
                # Second call (retry / hourly checker) must NOT send
                svc1._notify_refund_to_user(dict(ord1), {"available_paisa": 0, "refunded_gpc": 1, "refunded_coupon": 0})
                self.assertEqual(mock_send.call_count, 1)

                # Verify dedicated SQLite refund_notifications table has 1 row
                with repo1.db.get_connection() as conn:
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM refund_notifications WHERE order_id = ?",
                        ("GPA.5050-1111-2222-33333",),
                    ).fetchone()[0]
                    self.assertEqual(cnt, 1)

                # Simulate online backup + restore to a new container/repo
                self.assertTrue(create_online_sqlite_backup(db1_path, bak_path))
                shutil.copy2(bak_path, db2_path)
                repo2 = SQLiteRepository(db_path=db2_path, use_mock=False)
                svc2 = OrderService(firestore_repo=repo2)
                svc2._notify_refund_to_user(dict(ord1), {"available_paisa": 0, "refunded_gpc": 1, "refunded_coupon": 0})
                self.assertEqual(mock_send.call_count, 1)

    def test_51_user_inspector_orders_and_activity_amounts_nonzero(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
        from app.services.ledger_service import LedgerService
        from app.services.order_service import OrderService
        from app.services.payout_service import PayoutService
        from app.services.user_service import UserService

        reset_session_runtime()
        uid = 99332211
        admin_id = 889904
        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        osvc = OrderService(firestore_repo=self.repo, ledger_service=ls)
        psvc = PayoutService(firestore_repo=self.repo, ledger_service=ls)
        us.get_or_create_user(uid, "amt_user", "Amount User")

        # Order stored only with reward_amount_minor (like SQLite orders)
        self.repo.client.collection("orders").document("ORD-AMT-1").set({
            "id": "ORD-AMT-1",
            "order_code": "ORD-AMT-1",
            "order_id_normalized": "GPA.9933-2211-0000-00001",
            "user_id": uid,
            "telegram_id": uid,
            "status": "APPROVED",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "item_type": "GPC",
            "reward_amount_minor": 8000,
        })
        # Withdrawal stored only with payout_paisa
        self.repo.client.collection("withdrawals").document("WD-AMT-1").set({
            "id": "WD-AMT-1",
            "payout_code": "WD-AMT-1",
            "user_id": uid,
            "telegram_id": uid,
            "status": "PAID",
            "payout_paisa": 8000,
            "payment_method": "bKash",
        })

        sess = AdminSessionManager(firestore_repo=self.repo)
        tok, _ = sess.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "super_admin", "role": "super_admin"},
            password_verified=True,
        )
        st, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            order_service=osvc,
            payout_service=psvc,
            admin_ids={admin_id},
        )
        self.assertEqual(st, 200)
        data = json.loads(body.decode("utf-8"))
        user_obj = data.get("user", {})
        orders = user_obj.get("orders", []) or data.get("orders", [])
        withdrawals = user_obj.get("withdrawals", []) or data.get("withdrawals", [])
        self.assertTrue(orders)
        self.assertTrue(withdrawals)
        self.assertEqual(float(orders[0]["reward_bdt"]), 80.0)
        self.assertEqual(float(orders[0]["reward_amount_bdt"]), 80.0)
        self.assertEqual(float(withdrawals[0]["amount_bdt"]), 80.0)

    def test_52_users_table_vs_inspector_parity_and_payment_history_pdf_bdt(self):
        import json
        from unittest.mock import AsyncMock, MagicMock
        from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
        from app.handlers.user_handlers import show_profile, ref_handle_withdraw
        from app.services.ledger_service import LedgerService
        from app.services.pdf_service import PdfService
        from app.services.user_service import UserService

        reset_session_runtime()
        uid = 8560553334
        admin_id = 889904
        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        us.get_or_create_user(uid, "user_8560", "PopShot: Sky Battle")
        self.repo.client.collection("payment_methods").document(str(uid)).set({"bkash": "01711000000"})

        # Real financial events summing to 88070 paisa (880.70 BDT):
        #   Credited Orders: +100000 + 20000 (refunded) = 120000
        #   Legit Admin Adjustment: +38070
        #   Paid Withdrawal: -30000
        #   Pending Withdrawal: -20000
        #   Refund Deduction: -20000
        #   Real Available Balance = (120000 + 38070) - (30000 + 20000 + 20000) = 88070
        self.repo.client.collection("orders").document("ORD-REAL-1").set({
            "order_code": "ORD-REAL-1",
            "order_id": "GPA.8560-0001-0001-00001",
            "order_id_normalized": "GPA.8560-0001-0001-00001",
            "user_id": uid,
            "telegram_id": uid,
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "reward_amount_minor": 100000,
            "item_type": "GPC",
        })
        self.repo.client.collection("orders").document("ORD-REAL-REF").set({
            "order_code": "ORD-REAL-REF",
            "order_id": "GPA.8560-0002-0002-00002",
            "order_id_normalized": "GPA.8560-0002-0002-00002",
            "user_id": uid,
            "telegram_id": uid,
            "submission_status": "REFUNDED",
            "financial_status": "REVERSED",
            "is_refunded": True,
            "reward_amount_minor": 20000,
            "reversed_paisa": 20000,
            "item_type": "COUPON",
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-LEGIT-8560",
            "user_id": uid,
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 38070,
            "lines": [
                {"account_id": "Expense:AdminDiscretionary", "direction": "DEBIT", "amount_minor": 38070},
                {"account_id": f"Liability:UserBalance:{uid}", "direction": "CREDIT", "amount_minor": 38070},
            ],
            "reason": "Legitimate bonus adjustment",
        })
        # Synthetic auto-reconciliation inflation (+1000000 paisa) + stale users.balance = 1088070 MUST be ignored
        self.repo.append_ledger_entry({
            "entry_code": "AUTO-REC-8560",
            "user_id": uid,
            "entry_type": "AUTO_RECONCILIATION",
            "amount_minor": 1000000,
            "lines": [
                {"account_id": "Equity:SystemAdjustment", "direction": "DEBIT", "amount_minor": 1000000},
                {"account_id": f"Liability:UserBalance:{uid}", "direction": "CREDIT", "amount_minor": 1000000},
            ],
            "reason": "Auto-reconciliation from users.balance",
        })
        self.repo.client.collection("withdrawals").document("WD-PAID-8560").set({
            "payout_code": "WD-PAID-8560",
            "user_id": uid,
            "telegram_id": uid,
            "amount_minor": 30000,
            "status": "PAID",
            "payment_method": "bKash",
        })
        self.repo.client.collection("withdrawals").document("WD-PEND-8560").set({
            "payout_code": "WD-PEND-8560",
            "user_id": uid,
            "telegram_id": uid,
            "amount_minor": 20000,
            "status": "REQUESTED",
            "payment_method": "Nagad",
        })
        self.repo.update_balances(uid, available_paisa=1088070, balance_paisa=1088070, balance_minor=1088070)
        self.repo._mock_data.setdefault("ledger_balances", {})[str(uid)] = {"available_paisa": 1088070}
        self.repo.update_user(uid, available_paisa=1088070, balance_paisa=1088070, balance_minor=1088070)
        self.repo.invalidate_users_cache(uid)
        ls.invalidate_balance_cache(uid)

        sess = AdminSessionManager(firestore_repo=self.repo)
        tok, _ = sess.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "super_admin", "role": "super_admin"},
            password_verified=True,
        )

        # 1. User Directory (/api/admin/users)
        st_l, _, body_l = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users?search={uid}",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_l, 200)
        d_l = json.loads(body_l.decode("utf-8"))
        self.assertEqual(d_l["users"][0]["balance_minor"], 88070)
        self.assertEqual(d_l["users"][0]["available_bdt"], 880.7)
        self.assertEqual(d_l["stats"]["total_available_bdt"], 880.7)

        # 2. User Inspector (/api/admin/users/{uid})
        st_i, _, body_i = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_i, 200)
        d_i = json.loads(body_i.decode("utf-8"))
        self.assertEqual(d_i["user"]["balance_minor"], 88070)
        self.assertEqual(d_i["user"]["available_bdt"], 880.7)
        self.assertEqual(d_i["user"]["pending_payouts_bdt"], 200.0)
        self.assertEqual(d_i["user"]["lifetime_disbursed_bdt"], 300.0)

        # 3. Dashboard Overview (/api/admin/overview)
        st_o, _, body_o = handle_admin_api_request(
            method="GET",
            path="/api/admin/overview?period=all",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_o, 200)
        d_o = json.loads(body_o.decode("utf-8"))
        self.assertEqual(d_o["kpis"]["total_available_bdt"], 880.7)

        # 4. Telegram Bot My Profile & Withdraw Balance
        import asyncio
        upd = MagicMock()
        upd.callback_query = None
        upd.effective_user = MagicMock(id=uid, username="user_8560", first_name="PopShot", last_name="", full_name="PopShot")
        upd.effective_message = MagicMock()
        upd.effective_message.reply_text = AsyncMock()
        ctx = MagicMock()
        ctx.user_data = {}
        from app.services.payout_service import PayoutService
        from app.services.settings_service import SettingsService
        ctx.bot_data = {
            "firestore_repo": self.repo,
            "user_service": us,
            "ledger_service": ls,
            "payout_service": PayoutService(firestore_repo=self.repo),
            "settings_service": SettingsService(firestore_repo=self.repo),
        }
        asyncio.run(show_profile(upd, ctx))
        prof_text = upd.effective_message.reply_text.call_args[0][0]
        self.assertIn("880.7", prof_text)
        self.assertNotIn("10,880", prof_text)
        self.assertNotIn("10880", prof_text)

        upd.effective_message.reply_text.reset_mock()
        asyncio.run(ref_handle_withdraw(upd, ctx))
        queue_text = upd.effective_message.reply_text.call_args[0][0]
        self.assertIn("payment queue", queue_text)

        # Mark pending withdrawal PAID (same total deducted = 50000 -> available remains 880.70)
        self.repo.client.collection("withdrawals").document("WD-PEND-8560").set({
            "payout_code": "WD-PEND-8560",
            "user_id": uid,
            "telegram_id": uid,
            "amount_minor": 20000,
            "status": "PAID",
            "payment_method": "Nagad",
        })
        ls.invalidate_balance_cache(uid)
        upd.effective_message.reply_text.reset_mock()
        asyncio.run(ref_handle_withdraw(upd, ctx))
        wd_text = upd.effective_message.reply_text.call_args[0][0]
        self.assertIn("880.70", wd_text)
        self.assertNotIn("10,880", wd_text)

        # Payment History PDF in Asia/Dhaka BDT
        payouts = [
            {
                "payout_code": "WD-PDF-1",
                "amount_minor": 125000,
                "payment_method": "bKash",
                "payment_reference": "TRX998877",
                "status": "PAID",
                "created_at": "2026-12-06 15:09:25",
            },
            {
                "payout_code": "WD-PDF-2",
                "amount_minor": 50000,
                "payment_method": "Nagad",
                "payment_reference": "NGD112233",
                "status": "PAID",
                "created_at": "2026-12-05 10:00:00",
            },
        ]
        pdf_bytes = PdfService.generate_all_payments_pdf("Sheikh Ibrahim", uid, payouts)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        pdf_txt = pdf_bytes.decode("latin1", errors="ignore")
        self.assertIn("OFFICIAL PAYMENT STATEMENT", pdf_txt)
        self.assertIn("TOTAL PAID AMOUNT", pdf_txt)
        self.assertIn("COMPLETED TRANSACTIONS", pdf_txt)
        self.assertIn("PRIMARY METHOD", pdf_txt)
        self.assertIn("GRAND TOTAL", pdf_txt)
        self.assertIn("1,750.00 BDT", pdf_txt)
        self.assertIn("1,250.00 BDT", pdf_txt)
        self.assertIn("06 Dec 2026, 09:09 PM BDT", pdf_txt)
        self.assertIn("Page 1 of 1", pdf_txt)

    def test_53_order_decimal_units_and_bdt_reward_serialization(self):
        import json
        from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
        from app.services.ledger_service import LedgerService
        from app.services.user_service import UserService

        reset_session_runtime()
        uid = 8560559053
        admin_id = 889904
        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        us.get_or_create_user(uid, "decimal_orders_u", "Decimal Orders")

        orders_seed = [
            ("ORD-DEC-1", "GPA.9053-0001-0001-00001", "COUPON", 0.51, 4590, "APPROVED", "CREDITED", False, 0),
            ("ORD-DEC-2", "GPA.9053-0002-0002-00002", "COUPON", 13.125, 118125, "APPROVED", "CREDITED", False, 0),
            ("ORD-DEC-3", "GPA.9053-0003-0003-00003", "GPC", 2.01, 16080, "APPROVED", "CREDITED", False, 0),
            ("ORD-DEC-4", "GPA.9053-0004-0004-00004", "GPC", 1.5, 12000, "REFUNDED", "REVERSED", True, 12000),
        ]
        for ocode, oid, itype, qty, reward_m, st, fst, is_ref, rev_p in orders_seed:
            self.repo.client.collection("orders").document(ocode).set({
                "id": ocode,
                "order_code": ocode,
                "order_id": oid,
                "order_id_normalized": oid,
                "user_id": uid,
                "telegram_id": uid,
                "item_type": itype,
                "exact_list_price": qty,
                "list_price": qty,
                "rounded_amount": qty,
                "reward_amount_minor": reward_m,
                "submission_status": st,
                "status": st,
                "financial_status": fst,
                "is_refunded": is_ref,
                "reversed_paisa": rev_p,
            })
        self.repo.invalidate_users_cache(uid)
        self.repo.invalidate_orders_cache()

        sess = AdminSessionManager(firestore_repo=self.repo)
        tok, _ = sess.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "super_admin", "role": "super_admin"},
            password_verified=True,
        )

        # 1. GET /api/admin/users/{uid}
        st_u, _, body_u = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_u, 200)
        u_obj = json.loads(body_u.decode("utf-8"))["user"]
        self.assertAlmostEqual(float(u_obj["available_coupon"]), 13.635, places=4)
        self.assertAlmostEqual(float(u_obj["available_gpc"]), 2.01, places=4)
        self.assertAlmostEqual(float(u_obj["refunded_gpc"]), 1.5, places=4)
        by_code = {o["order_code"]: o for o in u_obj["orders"]}
        self.assertAlmostEqual(float(by_code["ORD-DEC-1"]["product_amount"]), 0.51, places=4)
        self.assertAlmostEqual(float(by_code["ORD-DEC-1"]["reward_bdt"]), 45.90, places=2)
        self.assertAlmostEqual(float(by_code["ORD-DEC-2"]["product_amount"]), 13.125, places=4)
        self.assertAlmostEqual(float(by_code["ORD-DEC-2"]["reward_bdt"]), 1181.25, places=2)
        self.assertAlmostEqual(float(by_code["ORD-DEC-3"]["product_amount"]), 2.01, places=4)
        self.assertAlmostEqual(float(by_code["ORD-DEC-3"]["reward_bdt"]), 160.80, places=2)

        # 2. GET /api/admin/users/{uid}/full-profile
        st_fp, _, body_fp = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}/full-profile",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_fp, 200)
        fp = json.loads(body_fp.decode("utf-8"))["profile"]
        self.assertAlmostEqual(float(fp["available_coupon"]), 13.635, places=4)
        self.assertAlmostEqual(float(fp["available_gpc"]), 2.01, places=4)
        fp_by_code = {o["order_code"]: o for o in fp["orders"]}
        self.assertAlmostEqual(float(fp_by_code["ORD-DEC-2"]["units"]), 13.125, places=4)
        self.assertAlmostEqual(float(fp_by_code["ORD-DEC-2"]["reward_bdt"]), 1181.25, places=2)

        # 3. GET /api/admin/orders
        st_o, _, body_o = handle_admin_api_request(
            method="GET",
            path="/api/admin/orders?search=ORD-DEC-2",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_o, 200)
        ord_rows = json.loads(body_o.decode("utf-8"))["orders"]
        self.assertEqual(len(ord_rows), 1)
        self.assertAlmostEqual(float(ord_rows[0]["product_amount"]), 13.125, places=4)
        self.assertAlmostEqual(float(ord_rows[0]["reward_amount_bdt"]), 1181.25, places=2)

    def test_54_hkd_live_pricing_ratio_and_product_breakdown_parity(self):
        import asyncio
        import json
        from decimal import Decimal
        from unittest.mock import AsyncMock, MagicMock
        from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
        from app.handlers.user_handlers import show_profile
        from app.services.gpc_coupon_service import GpcCouponService
        from app.services.ledger_service import LedgerService
        from app.services.pricing_service import PricingService
        from app.services.settings_service import SettingsService
        from app.services.user_service import UserService

        reset_session_runtime()
        uid = 8560559054
        admin_id = 889904
        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        ss = SettingsService(firestore_repo=self.repo)
        ps = PricingService(firestore_repo=self.repo, settings_service=ss)
        us.get_or_create_user(uid, "hkd_parity_u", "HKD Parity")

        # 1. Configure HKD = 10.0:1 in Currency & Pricing -> GpcCouponService must use 10.0, not hardcoded 8
        ps.update_currency("HKD", ratio="10.0", status="ACTIVE", admin_id=admin_id)
        gpc_svc = GpcCouponService(ss)
        self.assertEqual(gpc_svc.get_conversion_ratio("HKD"), Decimal("10.0"))
        self.assertEqual(gpc_svc.calculate_reward_bdt(Decimal("100"), "Coupon", currency="HKD"), Decimal("700.00"))

        # 2. Historical orders total 117.02 Coupon, withdrawals already paid out 105.02, live remaining is 12
        self.repo.client.collection("orders").document("ORD-HIST-BIG").set({
            "id": "ORD-HIST-BIG",
            "order_code": "ORD-HIST-BIG",
            "order_id": "GPA.9054-0001-0001-00001",
            "user_id": uid,
            "telegram_id": uid,
            "item_type": "COUPON",
            "list_price": 105.02,
            "reward_amount_minor": 735140,
            "submission_status": "APPROVED",
            "status": "APPROVED",
            "financial_status": "CREDITED",
        })
        self.repo.client.collection("withdrawals").document("WD-HIST-BIG").set({
            "id": "WD-HIST-BIG",
            "payout_code": "WD-HIST-BIG",
            "user_id": uid,
            "telegram_id": uid,
            "amount_minor": 735140,
            "status": "PAID",
            "payment_method": "bKash",
        })
        self.repo.client.collection("orders").document("ORD-CURR-12").set({
            "id": "ORD-CURR-12",
            "order_code": "ORD-CURR-12",
            "order_id": "GPA.9054-0002-0002-00002",
            "user_id": uid,
            "telegram_id": uid,
            "item_type": "COUPON",
            "list_price": 120.0,
            "applied_conversion_ratio": 10.0,
            "reward_amount_minor": 84000,
            "submission_status": "APPROVED",
            "status": "APPROVED",
            "financial_status": "CREDITED",
        })
        self.repo.update_balances(
            uid,
            available_paisa=84000,
            lifetime_credited_paisa=819140,
            lifetime_paid_paisa=735140,
            available_gpc=0,
            available_coupon=12,
        )
        self.repo.invalidate_users_cache(uid)
        ls.invalidate_balance_cache(uid)

        # Bot My Profile must show Coupon: 12 (NOT 117.02)
        upd = MagicMock()
        upd.callback_query = None
        upd.effective_user = MagicMock(id=uid, username="hkd_parity_u", first_name="HKD Parity", last_name="", full_name="HKD Parity")
        upd.effective_message = MagicMock()
        upd.effective_message.reply_text = AsyncMock()
        ctx = MagicMock()
        ctx.user_data = {}
        ctx.bot_data = {"firestore_repo": self.repo, "user_service": us, "ledger_service": ls}
        asyncio.run(show_profile(upd, ctx))
        prof_txt = upd.effective_message.reply_text.call_args[0][0]
        self.assertIn("Coupon: 12", prof_txt)
        self.assertNotIn("117.02", prof_txt)

        # Admin User Inspector (/full-profile) must also show available_coupon == 12
        sess = AdminSessionManager(firestore_repo=self.repo)
        tok, _ = sess.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "super_admin", "role": "super_admin"},
            password_verified=True,
        )
        st_fp, _, body_fp = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}/full-profile",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_fp, 200)
        fp = json.loads(body_fp.decode("utf-8"))["profile"]
        self.assertEqual(fp["available_coupon"], 12)
        self.assertEqual(fp["available_bdt"], 840.0)

    def test_55_historical_currency_reconciliation_and_hkd_10_ratio(self):
        import json
        from decimal import Decimal
        from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
        from app.services.gpc_coupon_service import CURRENCY_CONVERSION_RATIOS, GpcCouponService
        from app.services.ledger_service import LedgerService
        from app.services.order_service import OrderService
        from app.services.pricing_service import PricingService
        from app.services.settings_service import SettingsService
        from app.services.user_service import UserService

        reset_session_runtime()
        uid = 8560559055
        admin_id = 889904
        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        ss = SettingsService(firestore_repo=self.repo)
        ps = PricingService(firestore_repo=self.repo, settings_service=ss)
        gpc_svc = GpcCouponService(ss, pricing_service=ps)
        ord_svc = OrderService(
            ledger_service=ls,
            gpc_coupon_service=gpc_svc,
            firestore_repo=self.repo,
            settings_service=ss,
        )
        us.get_or_create_user(uid, "hkd_reconcile_u", "HKD Reconcile")

        # (a) Default HKD ratio is 10.0:1 (never hardcoded 8): 105.00 HKD -> 10.50 units
        self.assertEqual(CURRENCY_CONVERSION_RATIOS["HKD"], Decimal("10.0"))
        self.assertEqual(gpc_svc.get_conversion_ratio("HKD"), Decimal("10.0"))
        self.assertEqual(
            gpc_svc.calculate_reward_bdt(Decimal("105.00"), "Coupon", category_rate=Decimal("90"), currency="HKD"),
            Decimal("945.00"),
        )

        # (b) Seed a historical HKD 105.00 order that was wrongly divided by 8 (13.125 units, 1181.25 BDT = 118125 paisa)
        self.repo.client.collection("orders").document("ORD-HKD-105").set({
            "id": "ORD-HKD-105",
            "order_code": "ORD-HKD-105",
            "order_id": "GPA.9055-0001-0001-00001",
            "order_id_normalized": "GPA.9055-0001-0001-00001",
            "user_id": uid,
            "telegram_id": uid,
            "item_type": "COUPON",
            "currency": "HKD",
            "list_price": 105.0,
            "exact_list_price": 105.0,
            "rounded_amount": 105.0,
            "applied_conversion_ratio": 8.0,
            "applied_reward_rate": 90.0,
            "unit_amount": 13.125,
            "product_amount": 13.125,
            "reward_amount_minor": 118125,
            "submission_status": "APPROVED",
            "status": "APPROVED",
            "financial_status": "CREDITED",
        })
        self.repo.append_ledger_entry({
            "entry_code": "TX-HKD-105",
            "user_id": uid,
            "entry_type": "ORDER_CREDIT",
            "amount_minor": 118125,
            "related_order_id": "ORD-HKD-105",
            "reference_id": "GPA.9055-0001-0001-00001",
        })
        self.repo.invalidate_orders_cache()
        self.repo.invalidate_users_cache(uid)

        # Run one-time idempotent currency conversion reconciliation
        res_rec = ord_svc.reconcile_historical_currency_conversions()
        self.assertEqual(res_rec["status"], "COMPLETED")
        self.assertEqual(res_rec["updated"], 1)

        # Running again is a strict no-op (ALREADY_COMPLETED)
        res_rec2 = ord_svc.reconcile_historical_currency_conversions()
        self.assertEqual(res_rec2["status"], "ALREADY_COMPLETED")
        self.assertEqual(res_rec2["updated"], 0)

        # Verify order, ledger balance, and Admin Panel all reflect 10.50 Coupon & 945.00 BDT (94500 paisa)
        ls.invalidate_balance_cache(uid)
        bal = ls.get_authoritative_user_balance(uid)
        self.assertEqual(bal["available_paisa"], 94500)

        sess = AdminSessionManager(firestore_repo=self.repo)
        tok, _ = sess.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "super_admin", "role": "super_admin"},
            password_verified=True,
        )
        st_fp, _, body_fp = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{uid}/full-profile",
            headers={"Authorization": f"Bearer {tok}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            ledger_service=ls,
            user_service=us,
            admin_ids={admin_id},
        )
        self.assertEqual(st_fp, 200)
        fp = json.loads(body_fp.decode("utf-8"))["profile"]
        self.assertEqual(fp["available_bdt"], 945.0)
        self.assertAlmostEqual(float(fp["orders"][0]["unit_amount"]), 10.5, places=4)
        self.assertAlmostEqual(float(fp["orders"][0]["reward_bdt"]), 945.0, places=2)


if __name__ == "__main__":
    unittest.main()
