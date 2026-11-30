"""
Tests for Payment Methods Live Bot Synchronization & Admin API End-to-End.

Verifies:
1. Webhook server routing:
   - PATCH /api/admin/payment-methods/:id is allowed (no 405) with CORS headers.
   - OPTIONS /api/admin/payment-methods/:id returns 204 No Content with CORS headers.
2. Immediate Live Synchronization:
   - Updating status to disabled immediately reflects in PaymentMethodService and PayoutService.
   - PayoutService auto-resolves PaymentMethodService from firestore_repo if passed None.
   - Minimum/maximum amounts and daily limit count updates take effect immediately.
   - user_handlers fallback gracefully resolves PaymentMethodService from firestore_repo.
"""

import json
import os
import sys
import types
import unittest
from decimal import Decimal
from unittest.mock import MagicMock

# Safe Telegram mock modules
class MockTelegramModule(types.ModuleType):
    def __getattr__(self, name):
        mock_obj = MagicMock()
        setattr(self, name, mock_obj)
        return mock_obj

for mod_name in [
    "dotenv",
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "telegram.helpers",
    "telegram.request",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if mod_name not in sys.modules:
        mod = MockTelegramModule(mod_name)
        mod.__path__ = []
        sys.modules[mod_name] = mod

sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from app.database.firestore_repo import FirestoreRepository
from app.services.payment_method_service import PaymentMethodService
from app.services.payout_service import PayoutService
from app.database.daos.payment_method_dao import PaymentMethodDAO
from app.webhook import dispatch_admin_api_request, handle_webhook_request


class TestPaymentMethodsLiveBotSync(unittest.TestCase):
    def setUp(self):
        PaymentMethodDAO.invalidate_cache()
        PaymentMethodService.invalidate_all_caches()
        self.repo = FirestoreRepository(use_mock=True)

    def test_options_preflight_returns_204_with_cors(self):
        """OPTIONS preflight requests to Admin API return 204 with full CORS headers."""
        status, headers, body = dispatch_admin_api_request(
            method="OPTIONS",
            path="/api/admin/payment-methods/bkash_personal",
            headers={"Origin": "https://example.com"},
            body_bytes=b"",
        )
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
        self.assertIn("PATCH", headers.get("Access-Control-Allow-Methods", ""))

    def test_webhook_dispatch_allows_patch(self):
        """The HTTP dispatcher in webhook.py allows PATCH without returning 405."""
        status, headers, body = handle_webhook_request(
            method="PATCH",
            path="/api/admin/payment-methods/bkash_personal",
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer dev_bypass_token",
            },
            body_bytes=json.dumps({"status": "disabled", "reason": "Test disable"}).encode("utf-8"),
        )
        self.assertNotEqual(status, 405, "PATCH method must not be rejected with 405 Method Not Allowed")
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")

    def test_payment_method_update_syncs_to_service_immediately(self):
        """Updating a payment method via update_method immediately reflects in is_rail_active and get_rail_config."""
        pm_svc = PaymentMethodService(firestore_repo=self.repo, cache_ttl_seconds=1.0)
        self.assertTrue(pm_svc.is_rail_active("bkash"))

        ok, err, updated = pm_svc.update_method(
            method_id="bkash_personal",
            payload={
                "status": "disabled",
                "fee_pct": 2.5,
                "min_amount_paisa": 10000,
                "max_amount_paisa": 50000,
                "daily_limit_count": 2,
            },
            actor_id="admin_123",
            reason="Disable bKash for maintenance",
        )
        self.assertTrue(ok, f"update_method failed: {err}")
        self.assertEqual(updated["status"], "disabled")
        self.assertEqual(updated["min_amount_paisa"], 10000)
        self.assertEqual(updated["max_amount_paisa"], 50000)
        self.assertEqual(updated["daily_limit_count"], 2)

        # Immediate verification via service
        self.assertFalse(pm_svc.is_rail_active("bkash"))
        cfg = pm_svc.get_rail_config("bkash")
        self.assertEqual(cfg.get("status"), "disabled")
        self.assertEqual(cfg.get("min_amount_paisa"), 10000)
        self.assertEqual(cfg.get("max_amount_paisa"), 50000)
        self.assertEqual(cfg.get("daily_limit_count"), 2)

    def test_payout_service_auto_initializes_payment_method_service(self):
        """PayoutService auto-initializes PaymentMethodService from firestore_repo when passed None."""
        ps = PayoutService(firestore_repo=self.repo, payment_method_service=None)
        self.assertIsNotNone(ps.payment_method_service)

        # Disable Nagad in repo
        pm_svc = ps.payment_method_service
        pm_svc.update_method(
            method_id="nagad_personal",
            payload={"status": "disabled"},
            actor_id="admin_123",
        )

        # PayoutService should immediately block payout for disabled rail
        ok, reason, _ = ps.request_payout(
            user_id=123456,
            amount_paisa=5000,
            payment_method="Nagad",
            recipient_wallet="01711111111",
        )
        self.assertFalse(ok)
        self.assertIn("PAYMENT_METHOD_DISABLED", reason)

    def test_daily_withdrawal_limit_enforced_in_payout_service(self):
        """PayoutService enforces configured daily_limit_count for payment methods."""
        ps = PayoutService(firestore_repo=self.repo)
        pm_svc = ps.payment_method_service
        pm_svc.update_method(
            method_id="bkash_personal",
            payload={"status": "active", "daily_limit_count": 1},
            actor_id="admin_123",
        )

        eff_limit = ps.get_effective_daily_method_limit(user_id=999, payment_method="bKash")
        self.assertEqual(eff_limit, 1)

    def test_min_and_max_amounts_enforced_in_payout_service(self):
        """PayoutService enforces method-specific min_amount_paisa and max_amount_paisa."""
        ps = PayoutService(firestore_repo=self.repo)
        pm_svc = ps.payment_method_service
        pm_svc.update_method(
            method_id="bkash_personal",
            payload={
                "status": "active",
                "min_amount_paisa": 10000,
                "max_amount_paisa": 50000,
            },
            actor_id="admin_123",
        )

        # Below min (50 BDT = 5000 paisa < 10000)
        ok, reason, _ = ps.request_payout(
            user_id=123,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01711111111",
            min_payout_paisa=5000,
        )
        self.assertFalse(ok)
        self.assertIn("MIN_PAYOUT_ERROR", reason)

        # Above max (600 BDT = 60000 paisa > 50000)
        ok, reason, _ = ps.request_payout(
            user_id=123,
            amount_paisa=60000,
            payment_method="bKash",
            recipient_wallet="01711111111",
            min_payout_paisa=5000,
        )
        self.assertFalse(ok)
        self.assertIn("MAX_PAYOUT_ERROR", reason)

    def test_bot_handlers_auto_recover_pm_svc_and_respect_disabled_rail(self):
        """ref_handle_withdraw auto-recovers pm_svc from firestore_repo and reflects disabled rail."""
        from app.handlers.user_handlers import ref_handle_withdraw, ref_withdraw_callback
        from app.services.user_service import UserService
        from app.services.ledger_service import LedgerService
        from unittest.mock import AsyncMock
        import asyncio

        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        ps = PayoutService(firestore_repo=self.repo)
        us.get_or_create_user(98765, "test_user", "Test")
        self.repo._mock_data["balances"]["98765"] = {"available_paisa": 10000, "pending_paisa": 0}  # 100 BDT
        us.set_user_payment_method(98765, "bkash", "01711223344")

        # Disable bKash
        pm_svc = PaymentMethodService(firestore_repo=self.repo)
        pm_svc.update_method("bkash_personal", {"status": "disabled"}, actor_id="admin_1")

        # Mock update and context WITHOUT payment_method_service in bot_data
        context = MagicMock()
        context.bot_data = {
            "firestore_repo": self.repo,
            "user_service": us,
            "ledger_service": ls,
            "payout_service": ps,
            # Notice: payment_method_service is deliberately omitted to test auto-recovery!
        }
        context.user_data = {}

        update = MagicMock()
        update.effective_user.id = 98765
        update.effective_user.username = "test_user"
        update.effective_user.first_name = "Test"
        update.effective_message.reply_text = AsyncMock()

        asyncio.run(ref_handle_withdraw(update, context))

        # Verify payment_method_service was auto-populated into bot_data
        self.assertIn("payment_method_service", context.bot_data)
        self.assertIsNotNone(context.bot_data["payment_method_service"])

        # Since bKash was the only saved method and is disabled, the maintenance message was shown
        call_args = update.effective_message.reply_text.call_args[0][0]
        self.assertIn("disabled for maintenance", call_args.lower())

    def test_bot_handlers_amount_input_enforces_rail_min_and_max(self):
        """ref_handle_withdraw_amount_input enforces rail min/max amount and maintenance status."""
        from app.handlers.user_handlers import ref_handle_withdraw_amount_input
        from app.services.user_service import UserService
        from app.services.ledger_service import LedgerService
        from unittest.mock import AsyncMock
        import asyncio

        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        us.get_or_create_user(555, "user_555", "User")
        self.repo._mock_data["balances"]["555"] = {"available_paisa": 80000, "pending_paisa": 0}  # 800 BDT

        pm_svc = PaymentMethodService(firestore_repo=self.repo)
        pm_svc.update_method(
            "bkash_personal",
            {
                "status": "active",
                "min_amount_paisa": 100000,  # 1000 BDT min
                "max_amount_paisa": 300000,  # 3000 BDT max
            },
            actor_id="admin_1",
        )

        context = MagicMock()
        context.bot_data = {
            "firestore_repo": self.repo,
            "user_service": us,
            "ledger_service": ls,
            "payment_method_service": pm_svc,
        }
        context.user_data = {
            "withdraw_method": "bKash",
            "withdraw_wallet": "01711223344",
        }

        # 1. Full balance entered (800 BDT), but below method min (1000 BDT)
        update = MagicMock()
        update.effective_user.id = 555
        update.effective_message.text = "800"
        update.effective_message.reply_text = AsyncMock()

        asyncio.run(ref_handle_withdraw_amount_input(update, context))
        msg = update.effective_message.reply_text.call_args[0][0]
        self.assertIn("Minimum withdrawal amount for bKash", msg)

        # 2. When method is disabled
        pm_svc.update_method("bkash_personal", {"status": "disabled"}, actor_id="admin_1")
        update.effective_message.reply_text = AsyncMock()
        asyncio.run(ref_handle_withdraw_amount_input(update, context))
        msg = update.effective_message.reply_text.call_args[0][0]
        self.assertIn("disabled for maintenance", msg)

    def test_withdraw_balance_and_confirmation_both_display_exact_admin_min_withdrawal(self):
        """
        Verify that when Admin Panel configures Minimum Withdrawal to 150.00 BDT (15000 paisa),
        both 'Withdraw Balance (Select Payment Method)' and 'Withdrawal Confirmation'
        display the exact live 150.00 BDT without conflicting or showing stale 50.00 BDT.
        """
        from app.handlers.user_handlers import ref_handle_withdraw, ref_withdraw_callback
        from app.services.user_service import UserService
        from app.services.ledger_service import LedgerService
        from app.services.settings_service import SettingsService
        from unittest.mock import AsyncMock
        import asyncio

        # 1. Admin configures live minimum withdrawal to 150.00 BDT (15000 paisa)
        settings_svc = SettingsService(firestore_repo=self.repo)
        settings_svc.set("min_payout_bdt_paisa", "15000", updated_by="admin_1")

        us = UserService(firestore_repo=self.repo)
        ls = LedgerService(firestore_repo=self.repo)
        ps = PayoutService(firestore_repo=self.repo, payment_method_service=None)
        pm_svc = PaymentMethodService(firestore_repo=self.repo)

        # Seed default payment methods (bKash has default 5000 paisa in DB)
        pm_svc.dao.seed_initial_defaults()

        # User has 300.00 BDT balance and registered bKash wallet
        user_id = 777001
        us.get_or_create_user(user_id, "withdraw_tester", "Tester")
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 30000, "pending_paisa": 0}
        us.set_user_payment_method(user_id, "bkash", "01712345678")

        context = MagicMock()
        context.bot_data = {
            "firestore_repo": self.repo,
            "user_service": us,
            "ledger_service": ls,
            "payout_service": ps,
            "settings_service": settings_svc,
            "payment_method_service": pm_svc,
        }
        context.user_data = {}

        # Screen 1: User taps 'Withdraw Balance' -> ref_handle_withdraw
        update1 = MagicMock()
        update1.effective_user.id = user_id
        update1.effective_user.username = "withdraw_tester"
        update1.effective_user.first_name = "Tester"
        update1.effective_message.reply_text = AsyncMock()

        asyncio.run(ref_handle_withdraw(update1, context))

        update1.effective_message.reply_text.assert_called_once()
        screen1_text = update1.effective_message.reply_text.call_args[0][0]

        # Verify Screen 1 displays 150.00 BDT and NEVER 50.00 BDT
        self.assertIn("`150.00` BDT", screen1_text)
        self.assertNotIn("`50.00`", screen1_text)
        self.assertIn("Minimum Withdrawal: `150.00` BDT", screen1_text)

        # Screen 2: User selects bKash -> ref_withdraw_callback with 'withdraw_select:bkash'
        update2 = MagicMock()
        update2.effective_user.id = user_id
        update2.callback_query.data = "withdraw_select:bkash"
        update2.callback_query.edit_message_text = AsyncMock()
        update2.callback_query.answer = AsyncMock()

        asyncio.run(ref_withdraw_callback(update2, context))

        update2.callback_query.edit_message_text.assert_called_once()
        screen2_text = update2.callback_query.edit_message_text.call_args[0][0]

        # Verify Screen 2 (Confirmation) displays 150.00 BDT and NEVER 50.00 BDT
        self.assertIn("`150.00` BDT", screen2_text)
        self.assertNotIn("`50.00`", screen2_text)
        self.assertIn("Minimum Requirement: `150.00` BDT", screen2_text)


if __name__ == "__main__":
    unittest.main()
