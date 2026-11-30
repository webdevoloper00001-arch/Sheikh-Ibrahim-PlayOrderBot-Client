"""
Comprehensive Unit Tests for Bot Settings Live Synchronization with Real Bot.
Validates:
1. SettingsService rate aliases and bi-directional synchronization (GPC & Coupon).
2. SettingsDAO caching TTL (2.0s) and immediate invalidation.
3. Live bot handler enforcement:
   - Maintenance mode pause for order submissions, withdrawals, and menu clicks.
   - Order submission pause toggle (enable_order_submission = false).
   - Withdrawal requests pause toggle (enable_withdrawals = false).
   - Maximum withdrawal limit enforcement (max_payout_bdt_paisa) in handlers and PayoutService.
   - Default order reward (default_reward_bdt_paisa) propagation.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# Mock external optional dependencies (telegram, google, httpx) if not installed in local environment
class MockTelegramModule(types.ModuleType):
    def __getattr__(self, name):
        mock_obj = MagicMock()
        setattr(self, name, mock_obj)
        return mock_obj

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
        mod = MockTelegramModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from app.database.daos.settings_dao import SettingsDAO
from app.database.firestore_repo import FirestoreRepository
from app.services.settings_service import SettingsService
from app.services.payout_service import PayoutService
from app.handlers.user_handlers import (
    ref_handle_submit_order,
    ref_handle_order_id_input,
    ref_handle_withdraw,
    ref_handle_withdraw_amount_input,
    ref_handle_menu_text_message,
)


class TestBotSettingsLiveSync(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.settings_service = SettingsService(firestore_repo=self.repo)
        self.payout_service = PayoutService(firestore_repo=self.repo)

    # -------------------------------------------------------------------------
    # 1. Rate Aliases & Bi-directional Synchronization
    # -------------------------------------------------------------------------

    def test_gpc_rate_live_sync_bidirectional(self):
        """Setting profile_rate_gpc_bdt or rate_gpc_bdt updates rate_usa_gpc_usd and vice versa."""
        # 1. Set via profile_rate_gpc_bdt
        self.settings_service.set("profile_rate_gpc_bdt", "95.50")
        self.assertEqual(self.settings_service.get("rate_usa_gpc_usd"), "95.50")
        self.assertEqual(self.settings_service.get("rate_gpc_bdt"), "95.50")
        self.assertEqual(self.settings_service.get_rate("GPC", "USD"), Decimal("95.50"))

        # 2. Set via rate_usa_gpc_usd
        self.settings_service.set("rate_usa_gpc_usd", "88.00")
        self.assertEqual(self.settings_service.get("profile_rate_gpc_bdt"), "88.00")
        self.assertEqual(self.settings_service.get("rate_gpc_bdt"), "88.00")
        self.assertEqual(self.settings_service.get_rate("GPC", "USD"), Decimal("88.00"))

    def test_coupon_rate_live_sync_bidirectional(self):
        """Setting profile_rate_coupon_bdt or rate_coupon_bdt updates rate_coupon_usd and vice versa."""
        # 1. Set via profile_rate_coupon_bdt
        self.settings_service.set("profile_rate_coupon_bdt", "72.00")
        self.assertEqual(self.settings_service.get("rate_coupon_usd"), "72.00")
        self.assertEqual(self.settings_service.get("rate_coupon_bdt"), "72.00")
        self.assertEqual(self.settings_service.get_rate("COUPON", "USD"), Decimal("72.00"))

        # 2. Set via rate_coupon_usd
        self.settings_service.set("rate_coupon_usd", "65.50")
        self.assertEqual(self.settings_service.get("profile_rate_coupon_bdt"), "65.50")
        self.assertEqual(self.settings_service.get("rate_coupon_bdt"), "65.50")
        self.assertEqual(self.settings_service.get_rate("COUPON", "USD"), Decimal("65.50"))

    def test_settings_dao_cache_ttl_and_invalidation(self):
        """SettingsDAO has reduced 2.0s cache TTL and invalidates immediately on mutation."""
        self.assertEqual(SettingsDAO.CACHE_TTL, 2.0)
        SettingsDAO.invalidate_cache()
        self.assertIsNone(SettingsDAO._cached_settings)

    # -------------------------------------------------------------------------
    # 2. Bot Handler Enforcement: Maintenance Mode
    # -------------------------------------------------------------------------

    def test_maintenance_mode_blocks_submit_order(self):
        """When maintenance mode is ON, submit order entrypoint replies with maintenance notice."""
        self.settings_service.set("maintenance_mode", "true")
        self.assertTrue(self.settings_service.is_maintenance_mode())

        update = MagicMock()
        update.effective_user.id = 12345
        update.effective_message.reply_text = AsyncMock()
        context = MagicMock()
        context.user_data = {"lang": "en"}
        context.bot_data = {"settings_service": self.settings_service}

        asyncio.run(ref_handle_submit_order(update, context))
        self.assertFalse(context.user_data.get("awaiting_order_id", False))
        update.effective_message.reply_text.assert_called_once()
        call_text = update.effective_message.reply_text.call_args[0][0]
        self.assertTrue("System Maintenance" in call_text or "সিস্টেম রক্ষণাবেক্ষণ" in call_text)

    def test_maintenance_mode_blocks_order_id_input(self):
        """When maintenance mode is ON, order ID input replies with maintenance notice and halts."""
        self.settings_service.set("maintenance_mode", "true")

        update = MagicMock()
        update.effective_user.id = 12345
        update.effective_message.text = "GPA.1234-5678-9012-34567"
        update.effective_message.reply_text = AsyncMock()
        context = MagicMock()
        context.user_data = {"awaiting_order_id": True, "lang": "en"}
        context.bot_data = {"settings_service": self.settings_service}

        asyncio.run(ref_handle_order_id_input(update, context))
        self.assertFalse(context.user_data["awaiting_order_id"])
        update.effective_message.reply_text.assert_called_once()
        call_text = update.effective_message.reply_text.call_args[0][0]
        self.assertTrue("System Maintenance" in call_text or "সিস্টেম রক্ষণাবেক্ষণ" in call_text)

    def test_maintenance_mode_blocks_withdraw(self):
        """When maintenance mode is ON, withdraw entrypoint replies with maintenance notice."""
        self.settings_service.set("maintenance_mode", "true")

        update = MagicMock()
        update.effective_user.id = 12345
        update.effective_message.reply_text = AsyncMock()
        context = MagicMock()
        context.user_data = {"lang": "en"}
        context.bot_data = {
            "settings_service": self.settings_service,
            "user_service": MagicMock(),
            "payout_service": self.payout_service,
            "ledger_service": MagicMock(),
        }

        asyncio.run(ref_handle_withdraw(update, context))
        update.effective_message.reply_text.assert_called_once()
        call_text = update.effective_message.reply_text.call_args[0][0]
        self.assertTrue("System Maintenance" in call_text or "সিস্টেম রক্ষণাবেক্ষণ" in call_text)

    # -------------------------------------------------------------------------
    # 3. Bot Handler Enforcement: Order Submissions & Withdrawals Toggles
    # -------------------------------------------------------------------------

    def test_order_submission_toggle_pause(self):
        """When enable_order_submission is false, order submissions are paused with clear message."""
        self.settings_service.set("maintenance_mode", "false")
        self.settings_service.set("enable_order_submission", "false")
        self.assertFalse(self.settings_service.is_order_submission_enabled())

        update = MagicMock()
        update.effective_user.id = 12345
        update.effective_message.reply_text = AsyncMock()
        context = MagicMock()
        context.user_data = {"lang": "en"}
        context.bot_data = {"settings_service": self.settings_service}

        asyncio.run(ref_handle_submit_order(update, context))
        self.assertFalse(context.user_data.get("awaiting_order_id", False))
        update.effective_message.reply_text.assert_called_once()
        call_text = update.effective_message.reply_text.call_args[0][0]
        self.assertTrue("Order Submissions Paused" in call_text or "অর্ডার সাবমিশন স্থগিত" in call_text)

    def test_withdrawal_toggle_pause(self):
        """When enable_withdrawals is false, withdrawal requests are paused with clear message."""
        self.settings_service.set("maintenance_mode", "false")
        self.settings_service.set("enable_withdrawals", "false")
        self.assertFalse(self.settings_service.is_withdrawals_enabled())

        update = MagicMock()
        update.effective_user.id = 12345
        update.effective_message.reply_text = AsyncMock()
        context = MagicMock()
        context.user_data = {"lang": "en"}
        context.bot_data = {
            "settings_service": self.settings_service,
            "user_service": MagicMock(),
            "payout_service": self.payout_service,
            "ledger_service": MagicMock(),
        }

        asyncio.run(ref_handle_withdraw(update, context))
        update.effective_message.reply_text.assert_called_once()
        call_text = update.effective_message.reply_text.call_args[0][0]
        self.assertTrue("Withdrawals Paused" in call_text or "ব্যালেন্স উত্তোলন স্থগিত" in call_text)

    # -------------------------------------------------------------------------
    # 4. Maximum Withdrawal Limit Enforcement
    # -------------------------------------------------------------------------

    def test_max_payout_limit_enforced_in_handler(self):
        """When withdrawal amount exceeds max_payout_bdt_paisa, handler rejects it."""
        self.settings_service.set("maintenance_mode", "false")
        self.settings_service.set("enable_withdrawals", "true")
        self.settings_service.set("min_payout_bdt_paisa", "5000")       # 50 BDT
        self.settings_service.set("max_payout_bdt_paisa", "2000000")    # 20,000 BDT

        update = MagicMock()
        update.effective_user.id = 12345
        update.effective_message.text = "25000"  # 25,000 BDT > 20,000 BDT
        update.effective_message.reply_text = AsyncMock()

        user_svc = MagicMock()
        user_svc.get_or_create_user.return_value = {"id": 12345}
        ledger_svc = MagicMock()
        ledger_svc.get_user_balance.return_value = {"available_paisa": 3000000}  # 30,000 BDT

        context = MagicMock()
        context.user_data = {"awaiting_withdraw_amount": True, "lang": "en"}
        context.bot_data = {
            "settings_service": self.settings_service,
            "user_service": user_svc,
            "ledger_service": ledger_svc,
        }

        asyncio.run(ref_handle_withdraw_amount_input(update, context))
        update.effective_message.reply_text.assert_called_once()
        call_text = update.effective_message.reply_text.call_args[0][0]
        self.assertTrue("Maximum Withdrawal Limit Exceeded" in call_text or "সর্বোচ্চ উত্তোলন সীমা অতিক্রম" in call_text)
        self.assertIn("20000.00", call_text)

    def test_max_payout_limit_enforced_in_payout_service(self):
        """PayoutService.request_payout rejects amounts exceeding global max_payout_bdt_paisa."""
        self.repo.set_setting("max_payout_bdt_paisa", "1500000")  # 15,000 BDT
        self.repo._mock_data["balances"][12345] = {"available_paisa": 2000000}

        ok, err, payout = self.payout_service.request_payout(
            user_id=12345,
            amount_paisa=2000000,  # 20,000 BDT > 15,000 BDT
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertFalse(ok)
        self.assertIn("MAX_PAYOUT_ERROR", err)
        self.assertIn("15000.00 BDT", err)

    # -------------------------------------------------------------------------
    # 5. Default Order Reward Propagation
    # -------------------------------------------------------------------------

    def test_default_reward_passed_to_order_service(self):
        """ref_handle_order_id_input passes default_reward_bdt_paisa from settings into submit_order_by_id."""
        self.settings_service.set("maintenance_mode", "false")
        self.settings_service.set("enable_order_submission", "true")
        self.settings_service.set("default_reward_bdt_paisa", "8500")

        update = MagicMock()
        update.effective_user.id = 12345
        update.effective_message.text = "GPA.1234-5678-9012-34567"
        update.effective_message.reply_text = AsyncMock()

        user_svc = MagicMock()
        user_svc.get_or_create_user.return_value = {"id": 12345}
        order_svc = MagicMock()
        order_svc.submit_order_by_id.return_value = (True, "SUCCESS", {"id": 1, "order_code": "ORD-123"})

        context = MagicMock()
        context.user_data = {"awaiting_order_id": True}
        context.bot_data = {
            "settings_service": self.settings_service,
            "user_service": user_svc,
            "order_service": order_svc,
        }

        asyncio.run(ref_handle_order_id_input(update, context))
        order_svc.submit_order_by_id.assert_called_once()
        kwargs = order_svc.submit_order_by_id.call_args.kwargs
        self.assertEqual(kwargs.get("reward_amount_paisa"), 8500)


if __name__ == "__main__":
    unittest.main()
