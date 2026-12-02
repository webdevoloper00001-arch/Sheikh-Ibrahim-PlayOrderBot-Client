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
EXPECTED_CLIENT_JS_SHA256 = "B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0"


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


if __name__ == "__main__":
    unittest.main()
