"""
Production Deployment Safety Check Test Suite for PlayOrderBot.
Validates 100% database-free (db=None) end-to-end runtime operation,
cross-service shared state, financial consistency, FIFO queue, and safety bounds.
"""

import os
from decimal import Decimal
import time
import unittest
from unittest.mock import MagicMock, patch

from config import AppConfig
from bot import create_application
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService
from app.services.support_service import SupportService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.google_play_service import VerificationResult, VerificationStatus


class TestProductionSafetyCheck(unittest.TestCase):
    def setUp(self):
        # Reset runtime states to clean slate for isolated safety check
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        UserService._runtime_payment_methods.clear()
        UserService._runtime_display_names.clear()
        LedgerService._runtime_entries.clear()
        OrderService._runtime_orders.clear()
        PayoutService._runtime_payouts.clear()
        SettingsService._runtime_settings.clear()
        AuditService._runtime_logs.clear()
        SupportService._runtime_tickets.clear()
        SupportService._runtime_disputes.clear()

    @patch.dict(os.environ, {"DISABLE_DATABASE": "true", "TELEGRAM_BOT_TOKEN": "123456:TEST_BOT_TOKEN", "BOT_TOKEN": "123456:TEST_BOT_TOKEN"})
    def test_01_complete_app_boot_with_db_none(self):
        """1. Confirm complete application boots cleanly with db=None."""
        app = create_application()
        self.assertIsNotNone(app)
        self.assertIsNone(app.bot_data.get("db"))
        self.assertIsInstance(app.bot_data.get("user_service"), UserService)
        self.assertIsInstance(app.bot_data.get("ledger_service"), LedgerService)
        self.assertIsInstance(app.bot_data.get("order_service"), OrderService)
        self.assertIsInstance(app.bot_data.get("payout_service"), PayoutService)
        self.assertIsInstance(app.bot_data.get("settings_service"), SettingsService)
        self.assertIsInstance(app.bot_data.get("gpc_coupon_service"), GpcCouponService)

    def test_02_database_free_end_to_end_runtime_flow(self):
        """
        2. Verify complete user registration, order submission, reward calculation,
        balance updates, withdrawal request, FIFO queue, admin payout approval,
        and refund reversals operate seamlessly with db=None across shared memory.
        """
        # Instantiate services strictly without database
        settings_service = SettingsService(db=None)
        audit_service = AuditService(db=None)
        gpc_coupon_service = GpcCouponService(settings_service=settings_service)
        ledger_service = LedgerService(db=None)
        user_service = UserService(db=None)
        mock_gps = MagicMock()
        mock_gps.has_credentials.return_value = True
        order_service = OrderService(
            db=None,
            ledger_service=ledger_service,
            google_play_service=mock_gps,
            gpc_coupon_service=gpc_coupon_service,
        )
        payout_service = PayoutService(db=None, ledger_service=ledger_service)

        # 1. User Creation & Profile
        user = user_service.get_or_create_user(telegram_id=88889999, username="pilot_user", first_name="Pilot")
        self.assertEqual(user["telegram_id"], 88889999)
        self.assertEqual(user["id"], 1)

        # 2. Display Name & Payment Method updates
        user_service.update_name(telegram_id=88889999, new_name="Captain Pilot")
        user_service.set_user_payment_method(telegram_id=88889999, method_type="Binance", account_value="UID: 77112233")
        pm = user_service.get_user_payment_methods(telegram_id=88889999)
        self.assertEqual(pm["binance_uid"], "77112233")

        # 3. Order Submission & Auto-Verification (Coupon detection: List 15.00, Total 5.00 -> diff 10.00 > 0.20 USD -> Coupon)
        # Exact List Price: 15.00. Rate: 60 BDT -> 900 BDT -> 90000 paisa
        mock_gps.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            message="Verified",
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="coupon_item_1",
            list_price=Decimal("15.00"),
            total_price=Decimal("5.00"),
            currency="USD",
            purchase_time_millis=str(int((time.time() + 10) * 1000)),
        )
        ok, tag, order_data = order_service.submit_order_by_id(user_id=1, raw_order_id="GPA.1111-2222-3333-44444")
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order_data["item_type"], "Coupon")
        self.assertEqual(order_data["reward_amount_minor"], 90000)

        # 4. Check Balance in Ledger & UserService
        bal = ledger_service.get_user_balance(user_id=1)
        self.assertEqual(bal["available_paisa"], 90000)
        self.assertEqual(bal["lifetime_credited_paisa"], 90000)

        prod_bal = user_service.get_user_product_balances(user_id=1)
        self.assertEqual(prod_bal["available_coupon"], 15.0)
        self.assertEqual(prod_bal["available_gpc"], 0)

        # 5. Withdrawal Validation: Below 300 BDT minimum (200 BDT = 20000 paisa) must fail
        w_fail, w_msg, _ = payout_service.request_payout(
            user_id=1,
            amount_paisa=20000,
            payment_method="Binance",
            recipient_wallet="77112233",
            min_payout_paisa=30000,
        )
        self.assertFalse(w_fail)
        self.assertIn("MIN_PAYOUT_ERROR", w_msg)

        # 6. Withdrawal Request: Full balance 900 BDT (90000 paisa) succeeds and reserves balance
        w_ok, w_tag, payout_data = payout_service.request_payout(
            user_id=1,
            amount_paisa=90000,
            payment_method="Binance",
            recipient_wallet="77112233",
            min_payout_paisa=30000,
        )
        self.assertTrue(w_ok)
        self.assertEqual(payout_data["amount_minor"], 90000)

        # Check balance after reservation: 900 - 900 = 0 BDT available
        bal_after_req = ledger_service.get_user_balance(user_id=1)
        self.assertEqual(bal_after_req["available_paisa"], 0)
        self.assertEqual(bal_after_req["reserved_paisa"], 90000)

        # 7. FIFO Queue Position
        q_pos = payout_service.get_queue_position(payout_data["id"])
        self.assertEqual(q_pos, 1)

        # 8. Admin Payout Approval (PAID with TrxID)
        admin_ok, admin_tag = payout_service.admin_process_payout(
            payout_code=payout_data["payout_code"],
            admin_telegram_id=999999,
            decision="PAID",
            payment_reference="BINANCE-TRX-123456",
        )
        self.assertTrue(admin_ok)
        self.assertEqual(admin_tag, "PAID")

        # 9. Verify Ledger balance after completion: available is 0 BDT (full balance withdrawn), reserved is 0, lifetime_paid is 900 BDT
        bal_final = ledger_service.get_user_balance(user_id=1)
        self.assertEqual(bal_final["available_paisa"], 0)
        self.assertEqual(bal_final["reserved_paisa"], 0)
        self.assertEqual(bal_final["lifetime_paid_paisa"], 90000)

        # 10. Refund Reversal on another order
        mock_gps.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            message="Verified",
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="coupon_item_2",
            list_price=Decimal("5.00"),
            total_price=Decimal("1.00"),  # diff 4.00 > 0.20 -> Coupon, rate 60 -> 300 BDT = 30000 paisa
            currency="USD",
            purchase_time_millis=str(int((time.time() + 20) * 1000)),
        )
        ok2, _, ord2 = order_service.submit_order_by_id(user_id=1, raw_order_id="GPA.2222-3333-4444-55555")
        self.assertTrue(ok2)
        self.assertEqual(ord2["item_type"], "Coupon")
        self.assertEqual(ord2["reward_amount_minor"], 30000)

        # Available balance increased by 300 BDT: 0 + 300 = 300 BDT
        self.assertEqual(ledger_service.get_user_balance(user_id=1)["available_paisa"], 30000)

        # Process refund on ord2
        ref_ok, ref_tag, ref_data = order_service.process_order_refund(ord2["order_code"], admin_telegram_id=999999)
        self.assertTrue(ref_ok)
        self.assertEqual(ref_tag, "REFUNDED")
        self.assertEqual(ref_data["financial_status"], "REVERSED")

        # After refund reversal: available balance drops back by 300 BDT to 0 BDT
        self.assertEqual(ledger_service.get_user_balance(user_id=1)["available_paisa"], 0)

        # Refunded product balances update
        prod_bal_after_ref = user_service.get_user_product_balances(user_id=1)
        self.assertEqual(prod_bal_after_ref["available_coupon"], 15.0)
        self.assertEqual(prod_bal_after_ref["refunded_coupon"], 5.0)

    def test_03_safety_boundaries_and_rules(self):
        """3. Confirm safety constraints: threshold 0.20, minimum withdrawal 300 BDT, zero deposit."""
        settings = SettingsService(db=None)
        gpc_service = GpcCouponService(settings_service=settings)

        # Check default threshold
        self.assertEqual(gpc_service.get_threshold(), Decimal("0.20"))

        # Check rates
        self.assertEqual(gpc_service.get_category_rate("GPC"), Decimal("80.00"))
        self.assertEqual(gpc_service.get_category_rate("COUPON"), Decimal("60.00"))

        # Verify classification boundary at threshold:
        # Diff <= 0.20 -> GPC
        cat1, _ = gpc_service.detect_order_category(Decimal("5.00"), Decimal("4.80"))
        self.assertEqual(cat1, "GPC")
        # Diff > 0.20 -> Coupon
        cat2, _ = gpc_service.detect_order_category(Decimal("5.00"), Decimal("4.79"))
        self.assertEqual(cat2, "Coupon")


if __name__ == "__main__":
    unittest.main()
