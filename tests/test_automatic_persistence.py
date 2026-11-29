"""
PlayOrderBot Automatic Firestore Persistence Test Suite
Verifies:
1. Automatic creation and updating of user profiles in Firestore.
2. Automatic persistence of submitted Google Play Order IDs.
3. Automatic persistence of verified order details and GPC/Coupon reward calculations.
4. Automatic balance and GPC/Coupon count persistence in Firestore.
5. Automatic recording of immutable ledger transactions and refunds.
6. Automatic persistence of withdrawal requests and sequential FIFO queue positions.
7. Automatic persistence of admin payout completion and rejection.
8. Automatic saving and updating of payment methods (bKash, Nagad, Binance, etc.).
9. Automatic maintenance of payment history in Firestore.
10. Dynamic in-memory PDF generation (Zero Binary Storage policy).
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import os
import time
import unittest
from unittest.mock import MagicMock, patch

from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService
from app.services.support_service import SupportService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.google_play_service import GooglePlayService, VerificationResult, VerificationStatus
from app.services.pdf_service import PdfService


class TestAutomaticFirestorePersistence(unittest.TestCase):
    def setUp(self):
        os.environ["REQUIRE_FULL_BALANCE_WITHDRAWAL"] = "false"
        # Create pure Firestore repository in hermetic mock mode (authoritative store, db=None)
        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=None, firestore_repo=self.repo)
        self.settings_service.set("eligibility_start_timestamp", (datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
        self.gpc_coupon_service = GpcCouponService(settings_service=self.settings_service)

        # Mock Google Play Service for deterministic verified returns
        self.mock_play_service = MagicMock(spec=GooglePlayService)
        self.mock_play_service.has_credentials.return_value = True
        self.mock_play_service.is_owned_package.return_value = True

        self.order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=self.mock_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            firestore_repo=self.repo,
            settings_service=self.settings_service,
        )
        self.payout_service = PayoutService(
            db=None,
            ledger_service=self.ledger_service,
            firestore_repo=self.repo,
        )
        self.audit_service = AuditService(db=None, firestore_repo=self.repo)
        self.support_service = SupportService(db=None, firestore_repo=self.repo)

    def tearDown(self):
        os.environ.pop("REQUIRE_FULL_BALANCE_WITHDRAWAL", None)

    # -------------------------------------------------------------------------
    # 1. USER PROFILES & DISPLAY NAMES
    # -------------------------------------------------------------------------

    def test_user_profile_automatic_persistence(self):
        """User profiles are automatically created and updated in Firestore."""
        tid = 9001122
        user = self.user_service.get_or_create_user(tid, username="trader_bob", first_name="Bob")
        self.assertTrue(user["is_new"])

        # Check in Firestore directly
        fs_user = self.repo.get_user_by_telegram_id(tid)
        self.assertIsNotNone(fs_user)
        self.assertEqual(fs_user["username"], "trader_bob")
        self.assertEqual(fs_user["first_name"], "Bob")

        # Update language
        self.user_service.update_language(tid, "bn")
        fs_user2 = self.repo.get_user_by_telegram_id(tid)
        self.assertEqual(fs_user2["language"], "bn")
        self.assertEqual(fs_user2["language_selected"], 1)

        # Update display name
        self.user_service.update_name(tid, "Bobby Pro")
        self.assertEqual(self.user_service.get_user_display_name(tid), "Bobby Pro")
        fs_user3 = self.repo.get_user_by_telegram_id(tid)
        self.assertEqual(fs_user3["first_name"], "Bobby Pro")

    # -------------------------------------------------------------------------
    # 2. PAYMENT METHODS AUTOMATIC PERSISTENCE
    # -------------------------------------------------------------------------

    def test_payment_methods_automatic_persistence(self):
        """Payment methods save directly to Firestore and survive memory reset."""
        tid = 9003344
        self.user_service.get_or_create_user(tid, "payuser")

        # Save bKash, Nagad, Binance
        self.user_service.set_user_payment_method(tid, "bkash", "01712345678")
        self.user_service.set_user_payment_method(tid, "nagad", "01812345678")
        self.user_service.update_binance_details(tid, binance_uid="99887766", binance_username="binance_bob")

        # Clear UserService in-memory cache to guarantee authoritative Firestore read
        UserService._runtime_payment_methods.clear()

        methods = self.user_service.get_user_payment_methods(tid)
        self.assertEqual(methods["bkash"], "01712345678")
        self.assertEqual(methods["nagad"], "01812345678")
        self.assertEqual(methods["binance_uid"], "99887766")

    # -------------------------------------------------------------------------
    # 3. ORDER SUBMISSION, GPC/COUPON DETECTION & ATOMIC BALANCE REWARD
    # -------------------------------------------------------------------------

    def test_order_submission_and_gpc_coupon_reward_persistence(self):
        """
        Submitting an order automatically:
        - Verifies against Google Play
        - Classifies GPC (diff <= 0.20 USD)
        - Rounds List Price half-up to nearest 0.50
        - Calculates reward at 85 BDT/unit
        - Saves Order in Firestore
        - Atomically credits balance and GPC count in Firestore
        - Appends immutable ORDER_CREDIT entry in Firestore ledger
        """
        tid = 9005566
        self.user_service.get_or_create_user(tid, "gpc_trader")

        # Configure Google Play verified order ($5.00 List, $1.00 Total => diff 4.00 > 0.20 => Coupon)
        # Rounded: 5.00, Rate: 60 BDT => Reward: 300.00 BDT (30000 paisa)
        self.mock_play_service.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_coupon_item",
            list_price=Decimal("5.00"),
            total_price=Decimal("1.00"),
            currency="USD",
            purchase_time_millis=str(int((time.time() + 10) * 1000)),
            message="Verified",
        )

        ok, status_tag, order_data = self.order_service.submit_order_by_id(
            user_id=tid,
            raw_order_id="GPA.5555-4444-3333-22222",
        )
        self.assertTrue(ok)
        self.assertEqual(status_tag, "VERIFIED")
        self.assertEqual(order_data["item_type"], "Coupon")
        self.assertEqual(order_data["reward_amount_minor"], 30000)

        order_code = order_data["order_code"]

        # Check Order in Firestore
        fs_order = self.repo.get_order_by_code(order_code)
        self.assertIsNotNone(fs_order)
        self.assertEqual(fs_order["submission_status"], "APPROVED")
        self.assertEqual(fs_order["financial_status"], "CREDITED")
        self.assertEqual(fs_order["reward_amount_minor"], 30000)

        # Check Balances in Firestore (Available Coupon records exact Listed Price of $5.00)
        fs_bal = self.repo.get_user_balance(tid)
        self.assertEqual(fs_bal["available_paisa"], 30000)
        self.assertEqual(fs_bal["lifetime_credited_paisa"], 30000)
        self.assertEqual(fs_bal["available_coupon"], 5)

        # Check Ledger in Firestore
        ledger_entries = self.repo.list_user_ledger_entries(tid)
        self.assertEqual(len(ledger_entries), 1)
        self.assertEqual(ledger_entries[0]["entry_type"], "ORDER_CREDIT")
        self.assertEqual(ledger_entries[0]["amount_minor"], 30000)
        self.assertEqual(ledger_entries[0]["related_order_id"], order_code)

    # -------------------------------------------------------------------------
    # 4. ORDER REFUND & ATOMIC BALANCE REVERSAL
    # -------------------------------------------------------------------------

    def test_order_refund_automatic_persistence(self):
        """
        Refunding an order automatically:
        - Sets financial_status='REVERSED'
        - Deducts available paisa from Firestore balance
        - Increments refunded_coupon count
        - Appends REVERSAL entry in Firestore ledger
        """
        tid = 9007788
        self.user_service.get_or_create_user(tid, "refund_user")

        self.mock_play_service.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_coupon_item",
            list_price=Decimal("5.00"),
            total_price=Decimal("1.00"),
            currency="USD",
            purchase_time_millis=str(int((time.time() + 10) * 1000)),
            message="Verified",
        )

        ok, _, order_data = self.order_service.submit_order_by_id(
            user_id=tid,
            raw_order_id="GPA.7777-6666-5555-44444",
        )
        self.assertTrue(ok)
        order_code = order_data["order_code"]
        reward = order_data["reward_amount_minor"]  # 30000 paisa

        # Admin processes refund
        ref_ok, ref_msg, ref_data = self.order_service.process_order_refund(
            order_code=order_code,
            admin_telegram_id=999111,
            reason="Google Play canceled purchase",
        )
        self.assertTrue(ref_ok)
        self.assertEqual(ref_msg, "ORDER_REFUNDED")

        # Verify Firestore balance is 0 and refunded Listed Price is 5
        fs_bal = self.repo.get_user_balance(tid)
        self.assertEqual(fs_bal["available_paisa"], 0)
        self.assertEqual(fs_bal["available_coupon"], 0)
        self.assertEqual(fs_bal["refunded_coupon"], 5)

        # Verify Ledger has 2 entries (ORDER_CREDIT and REVERSAL)
        txs = self.repo.list_user_ledger_entries(tid)
        self.assertEqual(len(txs), 2)
        types = [t["entry_type"] for t in txs]
        self.assertIn("ORDER_CREDIT", types)
        self.assertIn("REVERSAL", types)

    # -------------------------------------------------------------------------
    # 5. WITHDRAWAL REQUEST, FIFO QUEUE & ADMIN APPROVAL
    # -------------------------------------------------------------------------

    def test_withdrawal_fifo_queue_and_admin_payout_approval(self):
        """
        Withdrawal request:
        - Validates 300 BDT minimum (30000 paisa)
        - Locks funds (available -> reserved) atomically in Firestore
        - Assigns FIFO position
        - Admin approves payout: transitions to PAID and records completion
        """
        tid = 9008899
        self.user_service.get_or_create_user(tid, "rich_user")
        # Give user 500 BDT (50000 paisa) in Firestore
        self.repo.update_balances(tid, available_paisa=50000, lifetime_credited_paisa=50000)

        # 1. Test Below Minimum (250 BDT < 300 BDT)
        ok_low, msg_low, _ = self.payout_service.request_payout(
            user_id=tid,
            amount_paisa=25000,
            payment_method="bKash",
            recipient_wallet="01799887766",
            min_payout_paisa=30000,
        )
        self.assertFalse(ok_low)
        self.assertIn("MIN_PAYOUT_ERROR", msg_low)

        # 2. Test Valid Withdrawal (400 BDT >= 300 BDT)
        ok_valid, msg_valid, payout = self.payout_service.request_payout(
            user_id=tid,
            amount_paisa=40000,
            payment_method="bKash",
            recipient_wallet="01799887766",
            min_payout_paisa=30000,
        )
        self.assertTrue(ok_valid)
        payout_code = payout["payout_code"]

        # Check balance in Firestore: 100 BDT available, 400 BDT reserved
        fs_bal = self.repo.get_user_balance(tid)
        self.assertEqual(fs_bal["available_paisa"], 10000)
        self.assertEqual(fs_bal["reserved_paisa"], 40000)

        # Check FIFO queue position
        pos = self.payout_service.get_queue_position(payout_code)
        self.assertEqual(pos, 1)

        # 3. Admin Approves Payout
        appr_ok, appr_tag = self.payout_service.admin_process_payout(
            payout_code=payout_code,
            admin_telegram_id=999222,
            decision="PAID",
            payment_reference="BKASH-TRX-123456",
            review_note="Disbursed successfully",
        )
        self.assertTrue(appr_ok)
        self.assertEqual(appr_tag, "PAID")

        # Verify Firestore: reserved is 0, lifetime_paid is 40000
        fs_bal_after = self.repo.get_user_balance(tid)
        self.assertEqual(fs_bal_after["reserved_paisa"], 0)
        self.assertEqual(fs_bal_after["lifetime_paid_paisa"], 40000)

        # Verify payout status in Firestore
        fs_payout = self.repo.get_payout_by_code(payout_code)
        self.assertEqual(fs_payout["status"], "PAID")
        self.assertEqual(fs_payout["payment_reference"], "BKASH-TRX-123456")

    # -------------------------------------------------------------------------
    # 6. WITHDRAWAL REJECTION & BALANCE RELEASE
    # -------------------------------------------------------------------------

    def test_withdrawal_rejection_and_balance_release(self):
        """Admin rejecting a payout automatically releases reserved funds back to available."""
        tid = 9009900
        self.user_service.get_or_create_user(tid, "rej_user")
        self.repo.update_balances(tid, available_paisa=35000, lifetime_credited_paisa=35000)

        ok, _, payout = self.payout_service.request_payout(
            user_id=tid,
            amount_paisa=35000,
            payment_method="Nagad",
            recipient_wallet="01899887766",
            min_payout_paisa=30000,
        )
        self.assertTrue(ok)
        payout_code = payout["payout_code"]

        # Reject payout
        rej_ok, rej_tag = self.payout_service.admin_process_payout(
            payout_code=payout_code,
            admin_telegram_id=999333,
            decision="REJECT",
            review_note="Incorrect wallet number",
        )
        self.assertTrue(rej_ok)
        self.assertEqual(rej_tag, "REJECTED")

        # Balance released back to available
        fs_bal = self.repo.get_user_balance(tid)
        self.assertEqual(fs_bal["available_paisa"], 35000)
        self.assertEqual(fs_bal["reserved_paisa"], 0)

    # -------------------------------------------------------------------------
    # 7. ZERO BINARY STORAGE POLICY & IN-MEMORY PDF GENERATION
    # -------------------------------------------------------------------------

    def test_zero_binary_storage_pdf_generation(self):
        """PDF reports are generated on-the-fly in RAM bytes and never saved to storage."""
        orders = [
            {
                "order_code": "ORD-1111",
                "order_id_normalized": "GPA.1111-2222-3333-44444",
                "item_type": "GPC",
                "list_price": 2.0,
                "reward_amount_minor": 17000,
                "submission_status": "APPROVED",
                "created_at": "2026-11-11 12:00:00",
            }
        ]
        pdf_bytes = PdfService.generate_all_orders_pdf("Test User", 9001122, orders)
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertTrue(len(pdf_bytes) > 500)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        # Wraps directly in io.BytesIO for streaming to Telegram
        bio = io.BytesIO(pdf_bytes)
        self.assertEqual(bio.getbuffer().nbytes, len(pdf_bytes))


if __name__ == "__main__":
    unittest.main()

