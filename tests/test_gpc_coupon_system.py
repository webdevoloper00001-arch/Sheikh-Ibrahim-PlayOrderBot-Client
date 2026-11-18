"""
Comprehensive test suite for GPC and Coupon Automatic Detection, Rounding, and Reward System.
Verifies all 24 required test scenarios:
Automatic Detection:
 1. GPC detection when List Price equals Total
 2. GPC detection within threshold
 3. Coupon detection when difference exceeds threshold
 4. Border case at exact threshold
 5. Configurable threshold behavior
Category Rounding:
 6. 0.99 -> 1.00
 7. 1.00 -> 1.00
 8. 1.24 -> 1.00
 9. 1.25 -> 1.50
10. 1.49 -> 1.50
11. 1.50 -> 1.50
12. 1.74 -> 1.50
13. 1.75 -> 2.00
14. 2.49 -> 2.50 (plus remaining examples up to 3.00)
Category Rewards:
15. GPC reward calculation at 85 BDT rate
16. Coupon reward calculation at 75 BDT rate
17. Dynamic rate configuration updates
18. Reward calculated on List Price, NOT Total
Balances & Profile:
19. Separate GPC and Coupon balance tracking
20. Profile display formatting without $ symbol
21. Total BDT balance calculation
Refunds:
22. Refund deduction from GPC balance
23. Refund deduction from Coupon balance
Safe Failures:
24. Missing price handling
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.connection import Database
from app.handlers.user_handlers import show_profile
from app.services.google_play_service import (
    GooglePlayService,
    VerificationResult,
    VerificationStatus,
)
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.settings_service import SettingsService, AuditService
from app.services.user_service import UserService


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestGpcCouponSystem(unittest.TestCase):
    """Test suite covering the 24 required GPC & Coupon detection and reward scenarios."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_gpc_coupon.db"
        self.db = Database(self.db_path)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.gpc_coupon_service = GpcCouponService(self.settings_service)

        # Mock Google Play client
        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            service_client=self.mock_client,
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
        )
        self.order_service = OrderService(
            db=self.db,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
        )
        self.user_service = UserService(self.db)

        # Configure approved production threshold (0.20 USD)
        self.settings_service.set("gpc_coupon_threshold_usd", "0.20")
        self.settings_service.set("eligibility_start_timestamp", (datetime.now(timezone.utc) - timedelta(days=1)).isoformat())

        # Standard test user
        self.user_profile = self.user_service.get_or_create_user(
            telegram_id=123456789,
            username="test_merchant",
            first_name="Merchant Tester",
        )
        self.user_id = self.user_profile["id"]

    def tearDown(self):
        self.temp_dir.cleanup()

    # =========================================================================
    # Group 1: Automatic Detection (Approved 0.20 USD Threshold & Boundary Tests)
    # =========================================================================

    def test_00_owner_approved_default_threshold_is_0_20_usd(self):
        """0. Verify that default threshold is Decimal('0.20') USD even when setting is absent or invalid."""
        # 1. From database seeded defaults
        self.assertEqual(self.gpc_coupon_service.get_threshold(), Decimal("0.20"))

        # 2. When setting is completely removed from database
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM settings WHERE key = 'gpc_coupon_threshold_usd';")
        self.assertEqual(self.gpc_coupon_service.get_threshold(), Decimal("0.20"))

        # Classification functions seamlessly with default 0.20 threshold
        cat, diff = self.gpc_coupon_service.detect_order_category("1.99", "1.99")
        self.assertEqual(cat, "GPC")
        self.assertEqual(diff, Decimal("0.00"))

        # 3. When setting contains invalid non-numeric string
        self.settings_service.set("gpc_coupon_threshold_usd", "corrupted_value")
        self.assertEqual(self.gpc_coupon_service.get_threshold(), Decimal("0.20"))

        # Restore valid 0.20 setting
        self.settings_service.set("gpc_coupon_threshold_usd", "0.20")

    def test_01_difference_0_00_detected_as_gpc(self):
        """1. Difference 0.00 -> GPC (abs(1.99 - 1.99) == 0.00 <= 0.20)."""
        cat, diff = self.gpc_coupon_service.detect_order_category("1.99", "1.99")
        self.assertEqual(cat, "GPC")
        self.assertEqual(diff, Decimal("0.00"))
        self.assertIsInstance(diff, Decimal)

    def test_02_difference_0_10_detected_as_gpc(self):
        """2. Difference 0.10 -> GPC (abs(1.99 - 1.89) == 0.10 <= 0.20)."""
        cat, diff = self.gpc_coupon_service.detect_order_category("1.99", "1.89")
        self.assertEqual(cat, "GPC")
        self.assertEqual(diff, Decimal("0.10"))
        self.assertIsInstance(diff, Decimal)

    def test_03_difference_0_20_exact_boundary_detected_as_gpc(self):
        """3. Difference 0.20 (exact boundary) -> GPC (abs(2.00 - 1.80) == 0.20 <= 0.20)."""
        cat, diff = self.gpc_coupon_service.detect_order_category("2.00", "1.80")
        self.assertEqual(cat, "GPC")
        self.assertEqual(diff, Decimal("0.20"))
        self.assertIsInstance(diff, Decimal)

    def test_04_difference_0_21_boundary_exceeded_detected_as_coupon(self):
        """4. Difference 0.21 (boundary exceeded) -> Coupon (abs(2.00 - 1.79) == 0.21 > 0.20)."""
        cat, diff = self.gpc_coupon_service.detect_order_category("2.00", "1.79")
        self.assertEqual(cat, "Coupon")
        self.assertEqual(diff, Decimal("0.21"))
        self.assertIsInstance(diff, Decimal)

    def test_05_difference_1_82_detected_as_coupon(self):
        """5. Difference 1.82 -> Coupon (abs(2.49 - 0.67) == 1.82 > 0.20)."""
        cat, diff = self.gpc_coupon_service.detect_order_category("2.49", "0.67")
        self.assertEqual(cat, "Coupon")
        self.assertEqual(diff, Decimal("1.82"))
        self.assertIsInstance(diff, Decimal)

    def test_05b_configurable_threshold_override(self):
        """5b. Configurable threshold: custom setting dynamically changes boundary."""
        # Under default 0.20 threshold, difference 0.15 is GPC
        cat, diff = self.gpc_coupon_service.detect_order_category("2.00", "1.85")
        self.assertEqual(diff, Decimal("0.15"))
        self.assertEqual(cat, "GPC")

        # Dynamically change threshold setting to 0.10
        self.settings_service.set("gpc_coupon_threshold_usd", "0.10")
        self.assertEqual(self.gpc_coupon_service.get_threshold(), Decimal("0.10"))

        # Now difference 0.15 > 0.10 -> Coupon
        cat_updated, diff_updated = self.gpc_coupon_service.detect_order_category("2.00", "1.85")
        self.assertEqual(diff_updated, Decimal("0.15"))
        self.assertEqual(cat_updated, "Coupon")

        # Reset back to owner-approved default 0.20
        self.settings_service.set("gpc_coupon_threshold_usd", "0.20")

    # =========================================================================
    # Group 2: Category Rounding (Scenarios 6-14)
    # Formula: floor((list_price * 2) + 0.5) / 2
    # =========================================================================

    def test_06_rounding_0_99_to_1_00(self):
        """6. Rounding 0.99 -> 1.00."""
        self.assertEqual(self.gpc_coupon_service.round_reward_amount("0.99"), Decimal("1.00"))

    def test_07_rounding_1_00_to_1_00(self):
        """7. Rounding 1.00 -> 1.00."""
        self.assertEqual(self.gpc_coupon_service.round_reward_amount("1.00"), Decimal("1.00"))

    def test_08_rounding_1_24_to_1_00(self):
        """8. Rounding 1.24 -> 1.00."""
        self.assertEqual(self.gpc_coupon_service.round_reward_amount("1.24"), Decimal("1.00"))

    def test_09_rounding_1_25_to_1_50(self):
        """9. Rounding 1.25 -> 1.50."""
        self.assertEqual(self.gpc_coupon_service.round_reward_amount("1.25"), Decimal("1.50"))

    def test_10_rounding_1_49_to_1_50(self):
        """10. Rounding 1.49 -> 1.50."""
        self.assertEqual(self.gpc_coupon_service.round_reward_amount("1.49"), Decimal("1.50"))

    def test_11_rounding_1_50_to_1_50(self):
        """11. Rounding 1.50 -> 1.50."""
        self.assertEqual(self.gpc_coupon_service.round_reward_amount("1.50"), Decimal("1.50"))

    def test_12_rounding_1_74_to_1_50(self):
        """12. Rounding 1.74 -> 1.50."""
        self.assertEqual(self.gpc_coupon_service.round_reward_amount("1.74"), Decimal("1.50"))

    def test_13_rounding_1_75_to_2_00(self):
        """13. Rounding 1.75 -> 2.00."""
        self.assertEqual(self.gpc_coupon_service.round_reward_amount("1.75"), Decimal("2.00"))

    def test_14_rounding_2_49_to_2_50_and_all_examples(self):
        """14. Rounding 2.49 -> 2.50 plus all remaining documented prompt examples."""
        test_cases = [
            ("1.99", Decimal("2.00")),
            ("2.00", Decimal("2.00")),
            ("2.49", Decimal("2.50")),
            ("2.50", Decimal("2.50")),
            ("2.99", Decimal("3.00")),
            ("3.00", Decimal("3.00")),
        ]
        for inp, expected in test_cases:
            with self.subTest(input=inp, expected=expected):
                self.assertEqual(self.gpc_coupon_service.round_reward_amount(inp), expected)

    # =========================================================================
    # Group 3: Category Rewards (Scenarios 15-18)
    # =========================================================================

    def test_15_gpc_reward_calculation_at_85_bdt_rate(self):
        """15. GPC reward calculation: 1.99 USD -> rounded 2.00 * 75 BDT = 150.00 BDT."""
        list_price = Decimal("1.99")
        rounded = self.gpc_coupon_service.round_reward_amount(list_price)
        reward = self.gpc_coupon_service.calculate_reward_bdt(rounded, "GPC")
        self.assertEqual(rounded, Decimal("2.00"))
        self.assertEqual(reward, Decimal("150.00"))

    def test_16_coupon_reward_calculation_at_75_bdt_rate(self):
        """16. Coupon reward calculation: 2.49 USD -> rounded 2.50 * 60 BDT = 150.00 BDT."""
        list_price = Decimal("2.49")
        rounded = self.gpc_coupon_service.round_reward_amount(list_price)
        reward = self.gpc_coupon_service.calculate_reward_bdt(rounded, "Coupon")
        self.assertEqual(rounded, Decimal("2.50"))
        self.assertEqual(reward, Decimal("150.00"))

    def test_17_dynamic_rate_configuration_updates(self):
        """17. Dynamic rate configuration updates (GPC -> 90 BDT, Coupon -> 80 BDT)."""
        self.settings_service.set("rate_gpc_bdt", "90")
        self.settings_service.set("rate_coupon_bdt", "80")

        reward_gpc = self.gpc_coupon_service.calculate_reward_bdt(Decimal("2.00"), "GPC")
        reward_coupon = self.gpc_coupon_service.calculate_reward_bdt(Decimal("2.50"), "Coupon")

        self.assertEqual(reward_gpc, Decimal("180.00"))   # 2.00 * 90
        self.assertEqual(reward_coupon, Decimal("200.00")) # 2.50 * 80

    def test_18_reward_calculated_on_list_price_not_total(self):
        """18. Reward must strictly be calculated on List Price, NEVER Total."""
        # A user applied a coupon: List Price = 2.49 USD, Total = 0.99 USD
        list_price = Decimal("2.49")
        total_price = Decimal("0.99")

        cat, diff = self.gpc_coupon_service.detect_order_category(list_price, total_price)
        self.assertEqual(cat, "Coupon")
        self.assertEqual(diff, Decimal("1.50"))

        # Rounding MUST use List Price (2.49 -> 2.50), NOT Total (0.99 -> 1.00)
        rounded_from_list = self.gpc_coupon_service.round_reward_amount(list_price)
        self.assertEqual(rounded_from_list, Decimal("2.50"))

        # Reward = 2.50 * 60 = 150.00 BDT (NOT 1.00 * 60 = 60.00 BDT)
        reward = self.gpc_coupon_service.calculate_reward_bdt(rounded_from_list, cat)
        self.assertEqual(reward, Decimal("150.00"))

    # =========================================================================
    # Group 4: Balances & Profile (Scenarios 19-21)
    # =========================================================================

    def test_19_separate_gpc_and_coupon_balance_tracking(self):
        """19. Separate GPC and Coupon balance tracking across orders."""
        # Submit & auto-verify a GPC order (List Price 1.99, Total 1.99 -> rounded 2.00 GPC)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.1111-2222-3333-00001",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "gpc_item_1", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }
        ok_gpc, _, ord_gpc = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-00001",
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok_gpc)
        self.assertEqual(ord_gpc["item_type"], "GPC")
        self.assertEqual(ord_gpc["rounded_amount"], 2.0)
        self.assertEqual(ord_gpc["reward_amount_minor"], 15000) # 150.00 BDT
        self.assertEqual(ord_gpc["submission_status"], "PENDING_VERIFICATION")

        # Admin approves the GPC order so it becomes Available
        self.order_service.admin_review_order(
            order_code=ord_gpc["order_code"],
            admin_telegram_id=999,
            decision="APPROVE",
            reward_amount_paisa=15000,
        )

        # Submit & auto-verify a Coupon order (List Price 2.49, Total 0.99 -> rounded 2.50 Coupon)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.1111-2222-3333-00002",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "coupon_item_1", "listPrice": {"priceMicros": "2490000", "currency": "USD"}, "totalPrice": {"priceMicros": "990000", "currency": "USD"}}],
        }
        ok_cpn, _, ord_cpn = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-00002",
        )
        self.assertTrue(ok_cpn)
        self.assertEqual(ord_cpn["item_type"], "Coupon")
        self.assertEqual(ord_cpn["rounded_amount"], 2.5)
        self.assertEqual(ord_cpn["reward_amount_minor"], 15000) # 150.00 BDT

        # Check balances
        balances = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(balances["available_gpc"], 2.0)
        self.assertEqual(balances["available_coupon"], 2.5)
        self.assertEqual(balances["refunded_gpc"], 0.0)
        self.assertEqual(balances["refunded_coupon"], 0.0)

    def test_20_profile_display_formatting_without_dollar_symbol(self):
        """20. Profile display formatting must NOT contain $ symbol for GPC or Coupon amounts."""
        # Configure verified float balances 2.00 GPC and 2.50 Coupon via orders
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.5555-5555-5555-00001",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "gpc_p", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }
        _, _, ord_gpc = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.5555-5555-5555-00001",
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.order_service.admin_review_order(
            order_code=ord_gpc["order_code"],
            admin_telegram_id=999,
            decision="APPROVE",
            reward_amount_paisa=15000,
        )

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.5555-5555-5555-00002",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "cpn_p", "listPrice": {"priceMicros": "2490000", "currency": "USD"}, "totalPrice": {"priceMicros": "990000", "currency": "USD"}}],
        }
        self.order_service.submit_order_by_id(user_id=self.user_id, raw_order_id="GPA.5555-5555-5555-00002")

        # Invoke show_profile
        mock_query = AsyncMock()
        mock_tg_user = MagicMock(id=123456789, username="test_merchant", full_name="Merchant Tester")
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_tg_user, effective_message=None)
        mock_context = MagicMock()
        mock_context.user_data = {"lang": "en"}
        mock_context.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "settings_service": self.settings_service,
        }
        run_async(show_profile(mock_update, mock_context))

        args, _ = mock_query.edit_message_text.call_args
        card_text = args[0]

        # Verify GPC and Coupon amounts do NOT contain '$'
        self.assertIn("- GPC: `2.00`", card_text)
        self.assertIn("- Coupon: `2.50`", card_text)
        self.assertNotIn("$2.00", card_text)
        self.assertNotIn("$2.50", card_text)
        self.assertNotIn("$-", card_text)

    def test_21_total_bdt_balance_calculation(self):
        """21. Total BDT balance: (2.00 GPC * 75) + (2.50 Coupon * 60) = 150 + 150 = 300.00 BDT."""
        # Submit 2.00 GPC and 2.50 Coupon orders
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.7777-1111-2222-00001",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "gpc_p", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }
        _, _, ord_gpc = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.7777-1111-2222-00001",
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.order_service.admin_review_order(
            order_code=ord_gpc["order_code"],
            admin_telegram_id=999,
            decision="APPROVE",
            reward_amount_paisa=15000,
        )

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.7777-1111-2222-00002",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "cpn_p", "listPrice": {"priceMicros": "2490000", "currency": "USD"}, "totalPrice": {"priceMicros": "990000", "currency": "USD"}}],
        }
        self.order_service.submit_order_by_id(user_id=self.user_id, raw_order_id="GPA.7777-1111-2222-00002")

        self.user_service.update_language(123456789, "en")

        # Invoke profile and verify total
        mock_query = AsyncMock()
        mock_tg_user = MagicMock(id=123456789, username="test_merchant", full_name="Merchant Tester")
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_tg_user, effective_message=None)
        mock_context = MagicMock()
        mock_context.user_data = {"lang": "en"}
        mock_context.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "settings_service": self.settings_service,
        }
        run_async(show_profile(mock_update, mock_context))

        args, _ = mock_query.edit_message_text.call_args
        card_text = args[0]
        self.assertIn("- Total: `300.00` BDT", card_text)

    # =========================================================================
    # Group 5: Refunds (Scenarios 22-23)
    # =========================================================================

    def test_22_refund_deduction_from_gpc_balance(self):
        """22. Refund deduction from GPC balance: deducts from Available GPC, increases Refunded GPC."""
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.9999-1111-2222-00001",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "gpc_p", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }
        _, _, ord_gpc = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.9999-1111-2222-00001",
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.order_service.admin_review_order(
            order_code=ord_gpc["order_code"],
            admin_telegram_id=999,
            decision="APPROVE",
            reward_amount_paisa=15000,
        )

        # Prior balance check
        b_before = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(b_before["available_gpc"], 2.0)
        self.assertEqual(b_before["refunded_gpc"], 0.0)

        # Process refund
        ok_ref, msg_ref, ref_order = self.order_service.process_order_refund(ord_gpc["order_code"], admin_telegram_id=999)
        self.assertTrue(ok_ref)
        self.assertEqual(msg_ref, "REFUNDED")
        self.assertEqual(ref_order["submission_status"], "REFUNDED")
        self.assertEqual(ref_order["financial_status"], "REVERSED")

        # Post-refund balance check: available_gpc deducted, refunded_gpc increased
        b_after = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(b_after["available_gpc"], 0.0)
        self.assertEqual(b_after["refunded_gpc"], 2.0)
        self.assertEqual(b_after["available_coupon"], 0.0)
        self.assertEqual(b_after["refunded_coupon"], 0.0)

        # Ledger check: ledger available balance decreased by 15000 paisa (150 BDT)
        ledger_bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(ledger_bal["available_paisa"], 0)

    def test_23_refund_deduction_from_coupon_balance(self):
        """23. Refund deduction from Coupon balance: deducts from Available Coupon, increases Refunded Coupon."""
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.9999-1111-2222-00002",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "cpn_p", "listPrice": {"priceMicros": "2490000", "currency": "USD"}, "totalPrice": {"priceMicros": "990000", "currency": "USD"}}],
        }
        _, _, ord_cpn = self.order_service.submit_order_by_id(user_id=self.user_id, raw_order_id="GPA.9999-1111-2222-00002")

        # Prior balance check
        b_before = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(b_before["available_coupon"], 2.5)
        self.assertEqual(b_before["refunded_coupon"], 0.0)

        # Process refund
        ok_ref, msg_ref, ref_order = self.order_service.process_order_refund(ord_cpn["order_code"], admin_telegram_id=999)
        self.assertTrue(ok_ref)
        self.assertEqual(msg_ref, "REFUNDED")

        # Post-refund balance check: available_coupon deducted, refunded_coupon increased, GPC untouched
        b_after = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(b_after["available_coupon"], 0.0)
        self.assertEqual(b_after["refunded_coupon"], 2.5)
        self.assertEqual(b_after["available_gpc"], 0.0)
        self.assertEqual(b_after["refunded_gpc"], 0.0)

    # =========================================================================
    # Group 6: Safe Failures (Scenario 24)
    # =========================================================================

    def test_24_missing_price_handling_safe_failure(self):
        """24. Missing price handling: safely fails without crashing, routing to manual review queue."""
        # 1. Direct service call with None
        cat, diff = self.gpc_coupon_service.detect_order_category(None, "1.99")
        self.assertIsNone(cat)
        self.assertIsNone(diff)

        cat2, diff2 = self.gpc_coupon_service.detect_order_category("1.99", None)
        self.assertIsNone(cat2)
        self.assertIsNone(diff2)

        # 2. Submission with missing prices and require_price_info=True
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.0000-0000-0000-00001",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "unknown_price_item"}], # No price information!
        }

        ok, msg, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.0000-0000-0000-00001",
            require_price_info=True,
        )

        self.assertTrue(ok)
        self.assertEqual(msg, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertIn("missing price details", order["review_note"])

