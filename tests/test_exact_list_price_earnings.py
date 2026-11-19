"""
Regression tests for Exact Google Play List Price Earning Calculation:
1. $1.01 GPC -> ৳85.85 (8585 paisa)
2. $1.01 Coupon -> ৳75.75 (7575 paisa)
3. $1.40 GPC -> ৳119.00 (11900 paisa)
4. $1.99 GPC -> ৳169.15 (16915 paisa)
5. $2.25 Coupon -> ৳168.75 (16875 paisa)
6. $2.99 GPC -> ৳254.15 (25415 paisa)
7. Exact List Price is used without intermediate rounding.
8. Total does not affect earning calculation.
9. GPC/Coupon classification remains unchanged.
10. Multi-currency handling remains unchanged.
11. Historical reconciliation uses exact List Price and credits exactly once.
12. Existing CHF reconciliation and previous safety tests pass.
"""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.services.google_play_service import GooglePlayService, VerificationResult, VerificationStatus
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


class TestExactListPriceEarnings(unittest.TestCase):
    """Verifies that all list price rounding is removed and exact List Price is used for earnings."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_exact.db"
        self.db = Database(self.db_path)
        self.settings_service = SettingsService(db=self.db)
        self.settings_service.initialize_common_purchase_start_time(admin_id=999)
        self.settings_service.set("eligibility_start_timestamp", "2026-05-01 00:00:00")
        self.gpc_coupon_service = GpcCouponService(settings_service=self.settings_service)
        self.ledger_service = LedgerService(db=self.db)
        self.user_service = UserService(db=self.db)

        # Mock Google Play API
        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            owned_packages={"com.serenebyte.popshot", "com.imagefiletoolkit.image_file_toolkit"},
            service_client=self.mock_client,
            credential_source="mock_test",
        )

        self.order_service = OrderService(
            db=self.db,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )
        self.eval_now = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(self.eval_now)

        user = self.user_service.get_or_create_user(telegram_id=99887711, username="test_exact_user")
        self.user_id = user["id"]
        OrderService._runtime_orders.clear()

    def tearDown(self):
        OrderService._runtime_orders.clear()
        if hasattr(self, "temp_dir"):
            self.temp_dir.cleanup()

    def _make_receipt_screenshot(self):
        return [{
            "file_id": "file_screenshot_exact_123",
            "file_name": "receipt.jpg",
            "mime_type": "image/jpeg",
            "file_size": 1024,
        }]

    # =========================================================================
    # 1. Exact Calculation Unit Tests: GPC & Coupon
    # =========================================================================

    def test_01_exact_list_price_all_examples(self):
        """Verifies exact calculations on all 6 user-specified examples with Decimal precision."""
        cases = [
            # (list_price, category, expected_bdt, expected_paisa)
            ("1.01", "GPC", Decimal("85.85"), 8585),
            ("1.01", "Coupon", Decimal("75.75"), 7575),
            ("1.40", "GPC", Decimal("119.00"), 11900),
            ("1.99", "GPC", Decimal("169.15"), 16915),
            ("2.25", "Coupon", Decimal("168.75"), 16875),
            ("2.99", "GPC", Decimal("254.15"), 25415),
            ("2.99", "Coupon", Decimal("224.25"), 22425),
        ]
        for lp_str, cat, exp_bdt, exp_paisa in cases:
            with self.subTest(list_price=lp_str, category=cat):
                # Calculate using gpc_coupon_service directly
                bdt = self.gpc_coupon_service.calculate_reward_bdt(
                    list_price=Decimal(lp_str),
                    category=cat,
                    currency="USD",
                )
                self.assertEqual(bdt, exp_bdt)
                paisa = int(bdt * Decimal("100"))
                self.assertEqual(paisa, exp_paisa)

    def test_02_no_intermediate_rounding(self):
        """Proves that nearest-$0.50 rounding is eliminated: $1.01 does not become $1.00, $1.40 not $1.50, $1.99 not $2.00."""
        inputs = ["1.01", "1.40", "1.99", "2.25", "2.99"]
        for val_str in inputs:
            dec_val = Decimal(val_str)
            res = self.gpc_coupon_service.round_reward_amount(dec_val)
            self.assertEqual(res, dec_val, f"{val_str} must remain exactly {val_str} without rounding")

    def test_03_total_does_not_affect_earning_calculation(self):
        """Proves that Total price is only used for classification, never for earning calculation basis."""
        # List Price = 2.99 USD, Total = 0.99 USD (diff = 2.00 > 0.20 -> Coupon)
        cat, diff = self.gpc_coupon_service.detect_order_category(
            list_price=Decimal("2.99"),
            total_price=Decimal("0.99"),
            currency="USD",
        )
        self.assertEqual(cat, "Coupon")
        self.assertEqual(diff, Decimal("2.00"))

        # Earning must be calculated on exact List Price 2.99 * 75 = 224.25 BDT, NOT Total 0.99 * 75 = 74.25 BDT
        earning = self.gpc_coupon_service.calculate_reward_bdt(
            list_price=Decimal("2.99"),
            category=cat,
            currency="USD",
        )
        self.assertEqual(earning, Decimal("224.25"))

    def test_04_gpc_coupon_classification_threshold_preserved(self):
        """Proves that classification threshold (0.20 USD) remains intact."""
        # diff = 0.10 <= 0.20 -> GPC
        cat1, diff1 = self.gpc_coupon_service.detect_order_category("1.99", "1.89", currency="USD")
        self.assertEqual(cat1, "GPC")
        self.assertEqual(diff1, Decimal("0.10"))

        # diff = 0.20 <= 0.20 -> GPC
        cat2, diff2 = self.gpc_coupon_service.detect_order_category("1.99", "1.79", currency="USD")
        self.assertEqual(cat2, "GPC")
        self.assertEqual(diff2, Decimal("0.20"))

        # diff = 0.21 > 0.20 -> Coupon
        cat3, diff3 = self.gpc_coupon_service.detect_order_category("1.99", "1.78", currency="USD")
        self.assertEqual(cat3, "Coupon")
        self.assertEqual(diff3, Decimal("0.21"))

    def test_05_multi_currency_rates_preserved(self):
        """Verifies multi-currency rates: USD GPC 85, Coupon 75, CHF GPC 85, GBP GPC 80, HKD GPC 60/7."""
        # USD
        self.assertEqual(self.gpc_coupon_service.get_rate("GPC", "USD"), Decimal("85.0"))
        self.assertEqual(self.gpc_coupon_service.get_rate("COUPON", "USD"), Decimal("75.0"))

        # CHF
        self.assertEqual(self.gpc_coupon_service.get_rate("GPC", "CHF"), Decimal("85.0"))
        self.assertEqual(
            self.gpc_coupon_service.calculate_reward_bdt(Decimal("1.00"), "GPC", currency="CHF"),
            Decimal("85.00"),
        )

        # GBP
        self.assertEqual(self.gpc_coupon_service.get_rate("GPC", "GBP"), Decimal("80.0"))
        self.assertEqual(
            self.gpc_coupon_service.calculate_reward_bdt(Decimal("1.00"), "GPC", currency="GBP"),
            Decimal("80.00"),
        )

        # HKD
        self.assertEqual(self.gpc_coupon_service.get_rate("GPC", "HKD"), Decimal("60.0"))
        self.assertEqual(
            self.gpc_coupon_service.calculate_reward_bdt(Decimal("7.00"), "GPC", currency="HKD"),
            Decimal("60.00"),
        )

    # =========================================================================
    # 2. End-to-End Submission Tests with Exact List Price Credit
    # =========================================================================

    def test_06_submit_order_1_01_gpc_credits_8585_paisa(self):
        """Submits $1.01 GPC order: List Price 1.01 -> credited with exactly 8585 paisa (৳85.85)."""
        oid = "GPA.1010-0000-0000-00001"
        purchase_dt = datetime(2026, 11, 17, 15, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "test_item_1",
                "listPrice": {"priceMicros": "1010000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1010000", "currency": "USD"},
            }],
        }
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=self._make_receipt_screenshot(),
        )
        self.assertTrue(ok, f"Expected order success, got tag: {tag}")
        self.assertEqual(order["list_price"], 1.01)
        self.assertEqual(order["rounded_amount"], 1.01)
        self.assertEqual(order["reward_amount_minor"], 8585)
        self.assertEqual(order["financial_status"], "CREDITED")

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 8585)

    def test_07_submit_order_1_99_gpc_credits_16915_paisa(self):
        """Submits $1.99 GPC order: List Price 1.99 -> credited with exactly 16915 paisa (৳169.15)."""
        oid = "GPA.1990-0000-0000-00002"
        purchase_dt = datetime(2026, 11, 17, 15, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "test_item_2",
                "listPrice": {"priceMicros": "1990000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1990000", "currency": "USD"},
            }],
        }
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=self._make_receipt_screenshot(),
        )
        self.assertTrue(ok, f"Expected order success, got tag: {tag}")
        self.assertEqual(order["list_price"], 1.99)
        self.assertEqual(order["rounded_amount"], 1.99)
        self.assertEqual(order["reward_amount_minor"], 16915)

    def test_08_submit_order_2_25_coupon_credits_16875_paisa(self):
        """Submits $2.25 Coupon order (Total $1.00): credited with exactly 16875 paisa (৳168.75)."""
        oid = "GPA.2250-0000-0000-00003"
        purchase_dt = datetime(2026, 11, 17, 15, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "test_item_3",
                "listPrice": {"priceMicros": "2250000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1000000", "currency": "USD"},
            }],
        }
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
        )
        self.assertTrue(ok, f"Expected order success, got tag: {tag}")
        self.assertEqual(order["item_type"], "Coupon")
        self.assertEqual(order["list_price"], 2.25)
        self.assertEqual(order["rounded_amount"], 2.25)
        self.assertEqual(order["reward_amount_minor"], 16875)

    def test_09_historical_reconciliation_exact_list_price_credit_once(self):
        """Historical GPC reconciliation verifies with exact list price ($1.99 -> 16915 paisa) and credits exactly once."""
        oid = "GPA.HIST-EXACT-001"
        order_code = "ORD-HIST-001"
        purchase_dt = datetime(2026, 11, 17, 15, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))
        now_str = purchase_dt.strftime("%Y-%m-%d %H:%M:%S")

        # Seed pending historical GPC order with 10000 pending paisa
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO orders (
                    order_code, user_id, application_package, developer_reference,
                    order_id_normalized, product_id, product_description, purchase_date,
                    submission_status, verification_status, financial_status, item_type,
                    reward_amount_minor, created_at, updated_at
                ) VALUES (?, ?, 'com.imagefiletoolkit.image_file_toolkit', 'Ref', ?, 'sku1', 'desc', ?,
                    'PENDING_VERIFICATION', 'NOT_CHECKED', 'NOT_ELIGIBLE', 'GPC', 10000, ?, ?);
                """,
                (order_code, self.user_id, oid, now_str, now_str, now_str),
            )

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "sku1",
                "listPrice": {"priceMicros": "1990000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1990000", "currency": "USD"},
            }],
        }

        # Run reconciliation
        res = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res["eligible_for_reconciliation_count"], 1)
        rec = res["eligible_records"][0]
        self.assertEqual(rec["authoritative_earning_paisa"], 16915)

        # Check balance: available increases by 16915
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 16915)

        # Re-run reconciliation: must find 0 pending GPC orders (exactly-once credit)
        res2 = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res2["total_pending_gpc"], 0)
        self.assertEqual(res2["eligible_for_reconciliation_count"], 0)


if __name__ == "__main__":
    unittest.main()
