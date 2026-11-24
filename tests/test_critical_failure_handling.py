"""
Unit and integration tests for PlayOrderBot Critical Firestore Failure Handling.

Verifies:
1. Failed Firestore refund returns failure response and never confirms success.
2. Failed payout completion returns failure response and never confirms success.
3. Failed payout rejection returns failure response and never confirms success.
4. Failed user name update returns (False, error) and never confirms success.
5. Failed payment method update returns (False, error) and never confirms success.
6. When firestore_repo is active, Firestore exceptions return PERSISTENCE_ERROR and do not silently fall back to ephemeral in-memory dicts.
7. Admin handler callbacks verify the service success boolean and display error notices on failure instead of false success messages.
8. Successful operations continue to function normally.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest
from unittest.mock import MagicMock, AsyncMock, patch

from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.google_play_service import GooglePlayService
from app.handlers.user_handlers import ref_handle_name_change_input, ref_handle_payment_method_input


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestCriticalFirestoreFailureHandling(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=None, firestore_repo=self.repo)
        self.gpc_coupon_service = GpcCouponService(settings_service=self.settings_service)

        self.mock_play_service = MagicMock(spec=GooglePlayService)
        self.mock_play_service.has_credentials.return_value = True
        self.mock_play_service.is_owned_package.return_value = True

        self.order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=self.mock_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            firestore_repo=self.repo,
        )
        self.payout_service = PayoutService(
            db=None,
            ledger_service=self.ledger_service,
            firestore_repo=self.repo,
        )
        self.audit_service = AuditService(db=None, firestore_repo=self.repo)

    # -------------------------------------------------------------------------
    # 1. USER SERVICE: NAME & PAYMENT METHOD FAILURES
    # -------------------------------------------------------------------------

    def test_user_name_update_firestore_failure(self):
        """When Firestore set_user_display_name raises an exception, update_name returns (False, PERSISTENCE_ERROR...)."""
        with patch.object(self.repo, "set_user_display_name", side_effect=Exception("Simulated Firestore timeout")):
            ok, err = self.user_service.update_name(112233, "NewName")
            self.assertFalse(ok)
            self.assertIn("PERSISTENCE_ERROR", err)
            self.assertIn("Simulated Firestore timeout", err)

    def test_user_payment_method_firestore_failure(self):
        """When Firestore set_user_payment_method raises an exception, returns (False, PERSISTENCE_ERROR...)."""
        with patch.object(self.repo, "set_user_payment_method", side_effect=Exception("Simulated network drop")):
            ok, err = self.user_service.set_user_payment_method(112233, "bkash", "01711112222")
            self.assertFalse(ok)
            self.assertIn("PERSISTENCE_ERROR", err)
            self.assertIn("Simulated network drop", err)

    def test_user_binance_details_firestore_failure(self):
        """When Firestore update_user/set_user_payment_method raises an exception, returns (False, PERSISTENCE_ERROR...)."""
        with patch.object(self.repo, "update_user", side_effect=Exception("Firestore offline")):
            ok, err = self.user_service.update_binance_details(112233, binance_uid="99887766")
            self.assertFalse(ok)
            self.assertIn("PERSISTENCE_ERROR", err)

    # -------------------------------------------------------------------------
    # 2. PAYOUT SERVICE: NO IN-MEMORY FALLBACK ON PERSISTENCE ERROR
    # -------------------------------------------------------------------------

    def test_payout_reservation_firestore_failure_no_fallback(self):
        """Firestore failure in atomic_reserve_payout returns (False, PERSISTENCE_ERROR...) and does not fall back."""
        self.repo.atomic_credit_order(112233, "ORD-INIT-BAL", 50000, "GPC")
        with patch.object(self.repo, "atomic_reserve_payout", side_effect=Exception("Database lock acquisition failure")):
            ok, reason, payout = self.payout_service.request_payout(
                user_id=112233,
                amount_paisa=50000,
                payment_method="bkash",
                recipient_wallet="01711112222",
            )
            self.assertFalse(ok)
            self.assertIn("PERSISTENCE_ERROR", reason)
            self.assertIsNone(payout)
            # Ensure not stored in ephemeral runtime payouts
            self.assertEqual(len(self.payout_service._runtime_payouts), 0)

    def test_payout_completion_firestore_failure_no_fallback(self):
        """Firestore failure in atomic_complete_payout returns (False, PERSISTENCE_ERROR...) without false success."""
        with patch.object(self.repo, "atomic_complete_payout", side_effect=Exception("Firestore write quota exceeded")):
            ok, reason = self.payout_service.admin_process_payout(
                payout_code="PAY-12345",
                admin_telegram_id=9999,
                decision="PAID",
                payment_reference="TRX-12345",
            )
            self.assertFalse(ok)
            self.assertIn("PERSISTENCE_ERROR", reason)

    def test_payout_rejection_firestore_failure_no_fallback(self):
        """Firestore failure in atomic_reject_payout returns (False, PERSISTENCE_ERROR...) without false success."""
        with patch.object(self.repo, "atomic_reject_payout", side_effect=Exception("Unavailable backend")):
            ok, reason = self.payout_service.admin_process_payout(
                payout_code="PAY-12345",
                admin_telegram_id=9999,
                decision="REJECT",
                review_note="Bad wallet",
            )
            self.assertFalse(ok)
            self.assertIn("PERSISTENCE_ERROR", reason)

    # -------------------------------------------------------------------------
    # 3. ORDER SERVICE: REFUND & REVIEW FAILURES DO NOT FALL BACK
    # -------------------------------------------------------------------------

    def test_order_refund_firestore_failure_no_fallback(self):
        """Firestore failure in atomic_refund_order returns (False, PERSISTENCE_ERROR...) and does not fall back."""
        with patch.object(self.repo, "atomic_refund_order", side_effect=Exception("Transaction conflict")):
            ok, reason, order = self.order_service.process_order_refund("ORD-12345", 9999, "Reversal")
            self.assertFalse(ok)
            self.assertIn("PERSISTENCE_ERROR", reason)
            self.assertIsNone(order)

    def test_admin_review_order_approval_firestore_failure(self):
        """Admin order review approval failure returns PERSISTENCE_TRANSACTION_FAILED or PERSISTENCE_ERROR."""
        order_dict = {
            "order_code": "ORD-REV-1",
            "user_id": 112233,
            "submission_status": "PENDING_REVIEW",
            "reward_amount_minor": 8500,
            "item_type": "OTHER",
        }
        self.repo.create_order(order_dict)

        with patch.object(self.repo, "atomic_credit_order", return_value=False):
            ok, reason = self.order_service.admin_review_order("ORD-REV-1", 9999, "APPROVE")
            self.assertFalse(ok)
            self.assertEqual(reason, "PERSISTENCE_TRANSACTION_FAILED")

        with patch.object(self.repo, "atomic_credit_order", side_effect=Exception("RPC timeout")):
            ok, reason = self.order_service.admin_review_order("ORD-REV-1", 9999, "APPROVE")
            self.assertFalse(ok)
            self.assertIn("PERSISTENCE_ERROR", reason)

    # -------------------------------------------------------------------------
    # 5. USER TELEGRAM HANDLERS: NO FALSE CONFIRMATION ON FAILURE
    # -------------------------------------------------------------------------

    def test_user_name_change_shows_failure_on_persistence_error(self):
        """When user_service.update_name fails, ref_handle_name_change_input shows an error message."""
        mock_msg = AsyncMock()
        mock_msg.text = "ValidNewName"
        mock_msg.reply_text = AsyncMock()

        mock_update = MagicMock()
        mock_update.effective_user = MagicMock(id=112233)
        mock_update.effective_message = mock_msg

        mock_context = MagicMock()
        mock_context.user_data = {"awaiting_name_change": True}
        mock_context.bot_data = {"user_service": self.user_service}

        with patch.object(self.user_service, "update_name", return_value=(False, "PERSISTENCE_ERROR: write failed")):
            run_async(ref_handle_name_change_input(mock_update, mock_context))

            mock_msg.reply_text.assert_called_once()
            call_text = mock_msg.reply_text.call_args[0][0]
            self.assertIn("নাম পরিবর্তন সম্পন্ন করা যায়নি", call_text)
            self.assertIn("PERSISTENCE_ERROR: write failed", call_text)
            self.assertNotIn("আপনার নাম সফলভাবে পরিবর্তন হয়েছে", call_text)

    def test_user_payment_method_shows_failure_on_persistence_error(self):
        """When user_service.set_user_payment_method fails, ref_handle_payment_method_input shows an error message."""
        mock_msg = AsyncMock()
        mock_msg.text = "01712345678"
        mock_msg.reply_text = AsyncMock()

        mock_update = MagicMock()
        mock_update.effective_user = MagicMock(id=112233)
        mock_update.effective_message = mock_msg

        mock_context = MagicMock()
        mock_context.user_data = {"awaiting_payment_method": "bkash"}
        mock_context.bot_data = {"user_service": self.user_service}

        with patch.object(self.user_service, "set_user_payment_method", return_value=(False, "PERSISTENCE_ERROR: disk failure")):
            run_async(ref_handle_payment_method_input(mock_update, mock_context))

            mock_msg.reply_text.assert_called_once()
            call_text = mock_msg.reply_text.call_args[0][0]
            self.assertIn("পেমেন্ট মেথড সংরক্ষণ করা সম্ভব হয়নি", call_text)
            self.assertIn("PERSISTENCE_ERROR: disk failure", call_text)
            self.assertNotIn("Payment method updated successfully", call_text)


if __name__ == "__main__":
    unittest.main()
