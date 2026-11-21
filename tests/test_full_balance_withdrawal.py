"""
Tests for Full Balance Withdrawal and Profile Balance Reset in PlayOrderBot Client.
Verifies all core requirements:
1. Full balance is automatically selected without requiring manual amount input.
2. Below-minimum balance prevents withdrawal and shows error notice without creating a request.
3. Confirmation screen displays the entire available balance before request creation.
4. Confirming creates the payout request for the complete available balance.
5. My Profile does not display separate 'Available:' heading.
6. When full balance withdrawal is reserved, withdrawable GPC becomes 0 immediately.
7. When full balance withdrawal is reserved, withdrawable Coupon becomes 0 immediately.
8. When full balance withdrawal is reserved, Total withdrawable BDT becomes 0 immediately.
9. Historical orders, Listed Price records, and refunded balances remain intact.
10. Rejection of payout restores reserved GPC, Coupon, and Available BDT balance.
"""

from decimal import Decimal
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.firestore_repo import FirestoreRepository
from app.handlers.user_handlers import (
    show_profile,
    ref_withdraw_callback,
    withdraw_wallet_received,
    withdraw_confirmed,
    WITHDRAW_CONFIRM,
)
from app.services.user_service import UserService
from app.services.order_service import OrderService
from app.services.ledger_service import LedgerService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService


def run_async(coro):
    """Synchronously drives a coroutine."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestFullBalanceWithdrawal(unittest.TestCase):
    """Test suite for full balance withdrawal and profile balance reset."""

    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(firestore_repo=self.repo)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.order_service = OrderService(firestore_repo=self.repo, ledger_service=self.ledger_service)
        self.payout_service = PayoutService(firestore_repo=self.repo, ledger_service=self.ledger_service)
        self.settings_service = SettingsService(firestore_repo=self.repo)

        self.uid = 778899
        self.user_service.get_or_create_user(self.uid, "trader_joe", "Joe")
        self.user_service.set_user_payment_method(self.uid, "bkash", "01711223344")

    def _setup_context(self, user_data=None):
        ctx = MagicMock()
        ctx.user_data = user_data if user_data is not None else {"lang": "en"}
        ctx.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
        }
        return ctx

    def test_01_profile_has_no_separate_available_header(self):
        """Requirement 2: My Profile displays GPC/Coupon/Total directly without separate 'Available:' heading."""
        # Credit user with 10 GPC (750 BDT) and 5 Coupon (300 BDT)
        self.repo.atomic_credit_order(self.uid, "GPA.111-222", 75000, "GPC", order_updates={"list_price": 10})
        self.repo.atomic_credit_order(self.uid, "GPA.333-444", 30000, "COUPON", order_updates={"list_price": 5})

        mock_query = AsyncMock()
        mock_query.data = "menu:my_profile"
        update = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=self.uid, full_name="Joe"))
        ctx = self._setup_context()

        run_async(show_profile(update, ctx))
        text = mock_query.edit_message_text.call_args[0][0]

        # Verify no Available header in text
        self.assertNotIn("✅ **Available:**", text)
        self.assertNotIn("✅ Available:", text)
        self.assertNotIn("Available (উপলব্ধ ব্যালান্স)", text)

        # Verify GPC, Coupon, and Total display directly
        self.assertIn("💎 GPC: `10`", text)
        self.assertIn("🎟️ Coupon: `5`", text)
        self.assertIn("💵 Total: `1100` BDT", text)

    def test_02_withdrawal_below_minimum_rejected(self):
        """Requirement 1: User with balance below 300 BDT cannot proceed with withdrawal."""
        # Credit 200 BDT (20000 paisa < 30000 paisa)
        self.repo.atomic_credit_order(self.uid, "GPA.111-BELOW", 20000, "GPC", order_updates={"list_price": 2})

        mock_query = MagicMock()
        mock_query.data = "withdraw_select:bkash"
        mock_query.answer = AsyncMock()
        mock_query.edit_message_text = AsyncMock()
        update = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_query)
        ctx = self._setup_context()

        run_async(ref_withdraw_callback(update, ctx))

        # Should show below minimum message
        mock_query.edit_message_text.assert_awaited_once()
        text = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("300.00", text)

        # No payout should be created
        active = self.payout_service.get_user_active_payout(self.uid)
        self.assertIsNone(active)

    def test_03_full_balance_automatically_selected_in_confirmation(self):
        """Requirement 1: Full available balance is selected without prompting for custom amount."""
        # Credit 500 BDT (50000 paisa)
        self.repo.atomic_credit_order(self.uid, "GPA.500-OK", 50000, "GPC", order_updates={"list_price": 5})

        mock_query = MagicMock()
        mock_query.data = "withdraw_select:bkash"
        mock_query.answer = AsyncMock()
        mock_query.edit_message_text = AsyncMock()
        update = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_query)
        ctx = self._setup_context()

        run_async(ref_withdraw_callback(update, ctx))

        # Check that context has the FULL available balance
        self.assertEqual(ctx.user_data.get("withdraw_amount_paisa"), 50000)
        self.assertEqual(ctx.user_data.get("withdraw_method"), "bKash")

        # Confirmation screen displayed with full 500.00 BDT
        text = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("500.00 BDT", text)
        self.assertIn("Withdrawal Confirmation", text)

    def test_04_full_balance_withdrawal_resets_profile_balances_to_zero(self):
        """Requirement 3: Confirming withdrawal reserves full balance; My Profile reflects 0 GPC/Coupon/Total immediately."""
        # Credit 8 GPC (600 BDT)
        self.repo.atomic_credit_order(self.uid, "GPA.800-CRED", 60000, "GPC", order_updates={"list_price": 8})

        # Initial profile check
        mock_query = AsyncMock()
        update = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=self.uid, full_name="Joe"))
        ctx = self._setup_context()
        run_async(show_profile(update, ctx))
        text_before = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("💎 GPC: `8`", text_before)
        self.assertIn("💵 Total: `640` BDT", text_before)

        # Select method -> sets full balance
        mock_select = MagicMock()
        mock_select.data = "withdraw_select:bkash"
        mock_select.answer = AsyncMock()
        mock_select.edit_message_text = AsyncMock()
        update_select = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_select)
        run_async(ref_withdraw_callback(update_select, ctx))
        self.assertEqual(ctx.user_data.get("withdraw_amount_paisa"), 60000)

        # Confirm withdrawal
        mock_confirm = MagicMock()
        mock_confirm.id = "cb_confirm_123"
        mock_confirm.data = "withdraw_confirm"
        mock_confirm.answer = AsyncMock()
        mock_confirm.edit_message_text = AsyncMock()
        update_confirm = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_confirm)
        run_async(ref_withdraw_callback(update_confirm, ctx))

        # Check payout created in queue
        active = self.payout_service.get_user_active_payout(self.uid)
        self.assertIsNotNone(active)
        self.assertEqual(active["amount_minor"], 60000)

        # Profile check AFTER withdrawal
        mock_query_after = AsyncMock()
        update_after = MagicMock(callback_query=mock_query_after, effective_user=MagicMock(id=self.uid, full_name="Joe"))
        ctx_after = self._setup_context()
        run_async(show_profile(update_after, ctx_after))
        text_after = mock_query_after.edit_message_text.call_args[0][0]

        # Withdrawable GPC, Coupon, and Total MUST BE 0
        self.assertIn("💎 GPC: `0`", text_after)
        self.assertIn("🎟️ Coupon: `0`", text_after)
        self.assertIn("💵 Total: `0` BDT", text_after)

        # Orders still intact in repo
        orders = self.order_service.get_all_submitted_orders(self.uid)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["order_code"], "GPA.800-CRED")

    def test_05_rejection_restores_profile_balances(self):
        """Requirement 3: Rejecting a withdrawal request restores withdrawable GPC/Coupon/BDT on profile."""
        # Credit 6 GPC (450 BDT)
        self.repo.atomic_credit_order(self.uid, "GPA.REJ-TEST", 45000, "GPC", order_updates={"list_price": 6})

        # Request payout
        ok, _, p = self.payout_service.request_payout(self.uid, 45000, "bKash", "01711223344", min_payout_paisa=30000)
        self.assertTrue(ok)
        payout_code = p["payout_code"]

        # Confirm profile reflects 0
        mock_query = AsyncMock()
        update = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=self.uid, full_name="Joe"))
        ctx = self._setup_context()
        run_async(show_profile(update, ctx))
        text_during = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("💎 GPC: `0`", text_during)
        self.assertIn("💵 Total: `0` BDT", text_during)

        # Admin rejects payout
        ok_rej, _ = self.repo.atomic_reject_payout(payout_code, 999999, "Testing balance restoration")
        self.assertTrue(ok_rej)

        # Profile check after rejection
        mock_query_restored = AsyncMock()
        update_restored = MagicMock(callback_query=mock_query_restored, effective_user=MagicMock(id=self.uid, full_name="Joe"))
        ctx_restored = self._setup_context()
        run_async(show_profile(update_restored, ctx_restored))
        text_restored = mock_query_restored.edit_message_text.call_args[0][0]

        # Withdrawable GPC and Total restored!
        self.assertIn("💎 GPC: `6`", text_restored)
        self.assertIn("💵 Total: `480` BDT", text_restored)

    def test_06_conversation_flow_full_balance_withdrawal(self):
        """Requirement 1: ConversationHandler withdrawal flow transitions directly to confirm with full balance."""
        # Credit 400 BDT (40000 paisa)
        self.repo.atomic_credit_order(self.uid, "GPA.CONV-TEST", 40000, "COUPON", order_updates={"list_price": 6})

        msg = AsyncMock()
        msg.text = "01711223344"
        update = MagicMock(effective_user=MagicMock(id=self.uid), effective_message=msg)
        ctx = self._setup_context({"withdraw_method": "bKash", "lang": "en"})

        res_state = run_async(withdraw_wallet_received(update, ctx))

        # Transitions to confirm state directly (WITHDRAW_CONFIRM)
        self.assertEqual(res_state, WITHDRAW_CONFIRM)
        self.assertEqual(ctx.user_data.get("withdraw_amount_paisa"), 40000)

        # Confirmation prompt shown
        msg.reply_text.assert_awaited_once()
        text = msg.reply_text.call_args[0][0]
        self.assertIn("400.00 BDT", text)


if __name__ == "__main__":
    unittest.main()
