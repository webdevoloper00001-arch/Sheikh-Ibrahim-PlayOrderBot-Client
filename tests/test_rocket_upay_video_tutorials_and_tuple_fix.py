"""
Comprehensive Unit & Integration Test Suite for:
1. GooglePlayService `Tuple` import fix (prevents NameError on Python 3.11/3.12 eager annotation evaluation).
2. Rocket & Upay payment methods across backend, bot keyboards/services, reporting, and Admin Panel UI.
3. Admin Panel Video Tutorials full CRUD + soft-delete (Zero Data Deletion Policy) + dynamic bot delivery.
4. Protected invariant: `web/src/api/client.js` remains 100% untouched (SHA256 verified).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import types
import unittest
from typing import Any, Dict, Optional, Tuple
from unittest.mock import AsyncMock, MagicMock


class _MockModule(types.ModuleType):
    def __getattr__(self, name):
        m = MagicMock()
        setattr(self, name, m)
        return m


for pkg_name in [
    "dotenv",
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if pkg_name not in sys.modules:
        mod = _MockModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

# Provide real lightweight InlineKeyboardButton / InlineKeyboardMarkup so keyboard tests inspect actual buttons
class _FakeInlineKeyboardButton:
    def __init__(self, text: str, callback_data: Optional[str] = None, url: Optional[str] = None, **kwargs):
        self.text = text
        self.callback_data = callback_data
        self.url = url


class _FakeInlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


sys.modules["telegram"].InlineKeyboardButton = _FakeInlineKeyboardButton
sys.modules["telegram"].InlineKeyboardMarkup = _FakeInlineKeyboardMarkup
sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from app.common.chart_of_accounts import get_merchant_pool_account
from app.common.interfaces import get_payment_rail_adapter
from app.database.daos.payment_method_dao import DEFAULT_SYSTEM_PAYMENT_METHODS, PaymentMethodDAO
from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
from app.handlers.keyboards import (
    get_help_tutorial_keyboard,
    get_payment_method_keyboard,
    get_withdraw_methods_selection_keyboard,
)
from app.services.audit_service import AuditService
from app.services.google_play_service import GooglePlayService
from app.services.ledger_service import LedgerService
from app.services.payment_method_service import PaymentMethodService
from app.services.payout_service import PayoutService
from app.services.reporting_service import ReportingService
from app.services.settings_service import SettingsService
from app.services.tutorial_service import TutorialService, VIDEO_TUTORIALS_COLLECTION
from app.services.user_service import UserService

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0"


def _read(rel_path: str) -> str:
    with open(os.path.join(PROJECT_ROOT, rel_path), "r", encoding="utf-8") as fh:
        return fh.read()


class TestTupleImportFix(unittest.TestCase):
    def test_google_play_service_imports_tuple_and_resolves_annotations(self):
        src = _read("app/services/google_play_service.py")
        self.assertIn("from typing import Any, Dict, List, Optional, Set, Tuple, Union", src)
        # Force annotation evaluation (simulating Python 3.11/3.12 eager evaluation)
        ann = GooglePlayService.detect_refund_in_order_response.__annotations__
        self.assertIn("return", ann)

    def test_google_play_service_functions_parity(self):
        with open(os.path.join(PROJECT_ROOT, "app", "services", "google_play_service.py"), "rb") as f1:
            h1 = hashlib.sha256(f1.read()).hexdigest()
        with open(os.path.join(PROJECT_ROOT, "functions", "app", "services", "google_play_service.py"), "rb") as f2:
            h2 = hashlib.sha256(f2.read()).hexdigest()
        self.assertEqual(h1, h2)


class TestRocketAndUpayPaymentMethods(unittest.TestCase):
    def setUp(self) -> None:
        PaymentMethodDAO.invalidate_cache()
        PaymentMethodService.invalidate_all_caches()
        UserService.invalidate_user_cache()
        self.repo = FirestoreRepository(use_mock=True)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.pm_svc = PaymentMethodService(firestore_repo=self.repo)
        self.ledger_svc = LedgerService(firestore_repo=self.repo)
        self.user_svc = UserService(firestore_repo=self.repo)
        self.payout_svc = PayoutService(
            firestore_repo=self.repo,
            ledger_service=self.ledger_svc,
            payment_method_service=self.pm_svc,
            settings_service=self.settings_svc,
        )

    def test_01_default_system_methods_and_rail_adapters_include_rocket_and_upay(self):
        default_ids = {m["id"] for m in DEFAULT_SYSTEM_PAYMENT_METHODS}
        self.assertIn("rocket_personal", default_ids)
        self.assertIn("upay_personal", default_ids)

        self.assertEqual(self.pm_svc.resolve_rail_key("rocket_personal"), "rocket")
        self.assertEqual(self.pm_svc.resolve_rail_key("Rocket"), "rocket")
        self.assertEqual(self.pm_svc.resolve_rail_key("upay_personal"), "upay")
        self.assertEqual(self.pm_svc.resolve_rail_key("Upay"), "upay")

        active_rails = self.pm_svc.get_all_active_rails()
        self.assertIn("rocket", active_rails)
        self.assertIn("upay", active_rails)

        rocket_adapter = get_payment_rail_adapter("rocket")
        upay_adapter = get_payment_rail_adapter("upay")
        self.assertIsNotNone(rocket_adapter)
        self.assertIsNotNone(upay_adapter)

        # Rocket accepts both 11-digit and 12-digit BD numbers
        self.assertTrue(rocket_adapter.validate_account("01712345678")[0])
        self.assertTrue(rocket_adapter.validate_account("017123456789")[0])
        self.assertFalse(rocket_adapter.validate_account("12345")[0])

        # Upay accepts 11-digit BD mobile numbers
        self.assertTrue(upay_adapter.validate_account("01912345678")[0])
        self.assertFalse(upay_adapter.validate_account("019123456789")[0])

        # Chart of accounts merchant pool resolution
        self.assertEqual(get_merchant_pool_account("Rocket"), "Asset:MerchantPool:Rocket")
        self.assertEqual(get_merchant_pool_account("Upay"), "Asset:MerchantPool:Upay")

    def test_02_user_profile_and_payout_validation_for_rocket_and_upay(self):
        uid = 610011
        self.user_svc.get_or_create_user(uid, "rocket_user", "Rocket User")
        self.assertFalse(self.user_svc.has_any_payment_method(uid))

        ok_r, _ = self.user_svc.set_user_payment_method(uid, "rocket", "017123456789")
        self.assertTrue(ok_r)
        self.assertTrue(self.user_svc.has_any_payment_method(uid))

        ok_u, _ = self.user_svc.set_user_payment_method(uid, "upay", "01912345678")
        self.assertTrue(ok_u)

        methods = self.user_svc.get_user_payment_methods(uid)
        self.assertEqual(methods["rocket"], "017123456789")
        self.assertEqual(methods["upay"], "01912345678")

        # Seed balance and test Rocket (12-digit) & Upay (11-digit) payout requests
        self.repo.update_balances(uid, available_paisa=20000)
        ok_p1, msg_p1, p1 = self.payout_svc.request_payout(
            user_id=uid,
            amount_paisa=20000,
            payment_method="Rocket",
            recipient_wallet="017123456789",
        )
        self.assertTrue(ok_p1, msg_p1)
        self.assertEqual(p1["payment_method"], "Rocket")

        # Test Upay validation & payout on a fresh user (no active payout blocking queue)
        uid2 = 610012
        self.user_svc.get_or_create_user(uid2, "upay_user", "Upay User")
        self.user_svc.set_user_payment_method(uid2, "upay", "01912345678")
        self.repo.update_balances(uid2, available_paisa=10000)

        # Invalid Upay (12 digits) rejected
        ok_bad, msg_bad, _ = self.payout_svc.request_payout(
            user_id=uid2,
            amount_paisa=10000,
            payment_method="Upay",
            recipient_wallet="019123456789",
        )
        self.assertFalse(ok_bad)
        self.assertIn("INVALID_WALLET", msg_bad)

        # Valid Upay (11 digits) accepted
        ok_p2, msg_p2, p2 = self.payout_svc.request_payout(
            user_id=uid2,
            amount_paisa=10000,
            payment_method="Upay",
            recipient_wallet="01912345678",
        )
        self.assertTrue(ok_p2, msg_p2)
        self.assertEqual(p2["payment_method"], "Upay")

        # ReportingService method breakdown includes Rocket & Upay
        rep_svc = ReportingService(firestore_repo=self.repo, ledger_service=self.ledger_svc)
        report = rep_svc._build_withdrawals_settlement(None, None)
        breakdown = report["summary"].get("method_breakdown", {})
        self.assertIn("Rocket", breakdown)
        self.assertIn("Upay", breakdown)
        self.assertEqual(breakdown["Rocket"]["amount_paisa"], 20000)
        self.assertEqual(breakdown["Upay"]["amount_paisa"], 10000)

    def test_03_bot_keyboards_and_admin_ui_surface_rocket_and_upay(self):
        kb = get_payment_method_keyboard(has_rocket=True, has_upay=False)
        callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn("pay_method:rocket", callbacks)
        self.assertIn("pay_method:upay", callbacks)

        wkb = get_withdraw_methods_selection_keyboard({"rocket": True, "upay": True})
        w_callbacks = [btn.callback_data for row in wkb.inline_keyboard for btn in row]
        self.assertIn("withdraw_select:rocket", w_callbacks)
        self.assertIn("withdraw_select:upay", w_callbacks)

        # Admin Panel UI checks
        pm_page = _read("web/src/pages/PaymentMethodsPage.jsx")
        wd_page = _read("web/src/pages/WithdrawalsPage.jsx")
        drawer = _read("web/src/components/UserInspectionDrawer.jsx")
        self.assertIn("rocket", pm_page.lower())
        self.assertIn("upay", pm_page.lower())
        self.assertIn("Rocket", wd_page)
        self.assertIn("Upay", wd_page)
        self.assertIn("paymentMethods.rocket", drawer)
        self.assertIn("paymentMethods.upay", drawer)


class TestAdminVideoTutorialsAndDynamicDelivery(unittest.TestCase):
    def setUp(self) -> None:
        TutorialService.reset_runtime_tutorials()
        self.repo = FirestoreRepository(use_mock=True)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.audit_svc = AuditService(firestore_repo=self.repo)
        self.tut_svc = TutorialService(
            settings_service=self.settings_svc,
            firestore_repo=self.repo,
            audit_service=self.audit_svc,
        )
        self.session_mgr = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_reg = NonceRegistry()
        self.admin_id = 991001
        self.token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"user_id": self.admin_id, "username": "superadmin", "role": "super_admin"},
            password_verified=True,
        )

    def _call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
        headers = {
            "host": "playorderbot-83v8.onrender.com",
            "content-type": "application/json",
            "authorization": f"Bearer {self.token}",
            "x-csrf-token": "csrf_test_token",
        }
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        status, _, resp_bytes = handle_admin_api_request(
            method=method,
            path=path,
            headers=headers,
            body_bytes=raw_body,
            session_manager=self.session_mgr,
            nonce_registry=self.nonce_reg,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
            audit_service=self.audit_svc,
        )
        return status, json.loads(resp_bytes.decode("utf-8")) if resp_bytes else {}

    def test_01_admin_api_video_tutorials_crud_reorder_toggle_and_soft_delete(self):
        # 1. Validation rejects missing URL and file_id
        st_bad, _ = self._call("POST", "/api/admin/video-tutorials", {"title": "Empty Video"})
        self.assertEqual(st_bad, 400)

        # 2. Create two tutorials
        st1, r1 = self._call("POST", "/api/admin/video-tutorials", {
            "title": "Submit Order Guide",
            "video_url": "https://youtu.be/order-guide-1",
            "description": "How to submit your GPA order ID.",
            "display_order": 1,
            "is_active": True,
        })
        self.assertEqual(st1, 201, r1)
        id1 = r1["tutorial"]["id"]

        st2, r2 = self._call("POST", "/api/admin/video-tutorials", {
            "title": "Withdraw Guide",
            "file_id": "BAACAgIAAxk_WITHDRAW_002",
            "description": "How to withdraw to bKash, Nagad, Rocket, or Upay.",
            "display_order": 2,
            "is_active": True,
        })
        self.assertEqual(st2, 201, r2)
        id2 = r2["tutorial"]["id"]

        # 3. Reorder: put id2 before id1
        st_re, r_re = self._call("PUT", "/api/admin/video-tutorials/reorder", {"ordered_ids": [id2, id1]})
        self.assertEqual(st_re, 200, r_re)
        self.assertEqual([t["id"] for t in r_re["tutorials"]], [id2, id1])

        # 4. Update title
        st_upd, r_upd = self._call("PUT", f"/api/admin/video-tutorials/{id1}", {
            "title": "Updated Order Guide",
        })
        self.assertEqual(st_upd, 200, r_upd)
        self.assertEqual(r_upd["tutorial"]["title"], "Updated Order Guide")

        # 5. Toggle id1 inactive
        st_tog, r_tog = self._call("POST", f"/api/admin/video-tutorials/{id1}/toggle", {"is_active": False})
        self.assertEqual(st_tog, 200, r_tog)
        self.assertFalse(r_tog["tutorial"]["is_active"])

        # Dynamic keyboard only shows active tutorial (id2)
        active = self.tut_svc.list_tutorials(active_only=True)
        self.assertEqual([t["id"] for t in active], [id2])
        kb = get_help_tutorial_keyboard("en", tutorials=active)
        cb_list = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn(f"help:vid:{id2}", cb_list)
        self.assertNotIn(f"help:vid:{id1}", cb_list)

        # 6. Soft-delete id2 (Zero Data Deletion Policy)
        st_del, r_del = self._call("DELETE", f"/api/admin/video-tutorials/{id2}")
        self.assertEqual(st_del, 200, r_del)
        # Active list is now empty -> fallback keyboard uses help:video
        self.assertEqual(self.tut_svc.list_tutorials(active_only=True), [])
        fallback_kb = get_help_tutorial_keyboard("en", tutorials=[])
        fb_cbs = [btn.callback_data for row in fallback_kb.inline_keyboard for btn in row]
        self.assertIn("help:video", fb_cbs)

        # Raw record MUST still exist in persistence with is_deleted=True (Zero Data Deletion Policy)
        raw_doc = self.repo._mock_data[VIDEO_TUTORIALS_COLLECTION].get(id2)
        self.assertIsNotNone(raw_doc)
        self.assertTrue(raw_doc["is_deleted"])
        self.assertFalse(raw_doc["is_active"])

    def test_02_dynamic_tutorial_bot_delivery_file_id_and_url(self):
        _, _, t_file = self.tut_svc.create_tutorial({
            "title": "Native Telegram Video",
            "file_id": "BAAC_NATIVE_999",
            "is_active": True,
        })
        _, _, t_url = self.tut_svc.create_tutorial({
            "title": "YouTube Walkthrough",
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "description": "Watch full walkthrough.",
            "is_active": True,
        })

        mock_bot = MagicMock()
        mock_bot.send_video = AsyncMock(return_value=MagicMock(message_id=101))
        mock_bot.send_message = AsyncMock(return_value=MagicMock(message_id=102))

        ok1, _ = asyncio.run(self.tut_svc.send_specific_tutorial(mock_bot, chat_id=12345, tutorial_id=t_file["id"]))
        self.assertTrue(ok1)
        mock_bot.send_video.assert_awaited_once()
        self.assertEqual(mock_bot.send_video.call_args[1]["video"], "BAAC_NATIVE_999")

        ok2, _ = asyncio.run(self.tut_svc.send_specific_tutorial(mock_bot, chat_id=12345, tutorial_id=t_url["id"]))
        self.assertTrue(ok2)
        mock_bot.send_message.assert_awaited_once()
        self.assertIn("YouTube Walkthrough", mock_bot.send_message.call_args[1]["text"])

    def test_03_admin_panel_video_tutorials_ui_and_client_js_untouched(self):
        sidebar = _read("web/src/components/layout/Sidebar.jsx")
        app_jsx = _read("web/src/App.jsx")
        page = _read("web/src/pages/VideoTutorialsPage.jsx")

        self.assertIn("id: 'video-tutorials'", sidebar)
        self.assertIn("Video Tutorials", sidebar)
        self.assertIn("case 'video-tutorials':", app_jsx)
        self.assertIn("<VideoTutorialsPage />", app_jsx)
        self.assertIn("/api/admin/video-tutorials", page)
        self.assertIn("Add Video Tutorial", page)

        # client.js SHA256 untouched check
        with open(os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js"), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_CLIENT_JS_SHA256)


if __name__ == "__main__":
    unittest.main()
