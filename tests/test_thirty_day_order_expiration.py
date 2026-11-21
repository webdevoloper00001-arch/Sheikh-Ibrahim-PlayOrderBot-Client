"""
Unit and regression tests for 30-Day Purchase Eligibility Business Rule:
1. Exactly 30 days old: Eligible.
2. 30 days plus one second old: Expired.
3. 29 days old: Eligible.
4. 31 days old: Expired.
5. Future purchase date: Reject safely with 0 credit.
6. Missing or unverifiable purchase date: No credit.
7. New GPC and Coupon eligibility under 30 days.
8. Historical GPC reconciliation eligibility (valid credited once, expired rejected with 0 credit).
9. Idempotent reconciliation (no duplicate credit).
10. Consistent timezone and date-boundary handling.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from app.database.connection import Database
from app.services.google_play_service import GooglePlayService, VerificationResult, VerificationStatus
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import (
    OrderService,
    check_order_expiration,
    parse_purchase_datetime,
)
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


class TestThirtyDayOrderExpiration(unittest.TestCase):
    """Exhaustive boundary and workflow test suite for the 30-Day Order Eligibility Policy."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_30d.db"
        self.db = Database(self.db_path)
        self.settings_service = SettingsService(db=self.db)
        self.settings_service.initialize_common_purchase_start_time(admin_id=999)
        # Cutoff is 2026-11-17 07:00:00 UTC. All test purchase dates are after this cutoff.
        self.settings_service.set("eligibility_start_timestamp", "2026-11-17 07:00:00")
        self.gpc_coupon_service = GpcCouponService(settings_service=self.settings_service)
        self.ledger_service = LedgerService(db=self.db)
        self.user_service = UserService(db=self.db)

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

        user = self.user_service.get_or_create_user(telegram_id=99112233, username="user_30d_test")
        self.user_id = user["id"]
        OrderService._runtime_orders.clear()

    def tearDown(self):
        OrderService._runtime_orders.clear()
        if hasattr(self, "temp_dir"):
            self.temp_dir.cleanup()

    # =========================================================================
    # 1. Exact 30-Day Boundary Tests
    # =========================================================================

    def test_01_boundary_exactly_30_days_old_eligible(self):
        """Order at exactly 30 days old is eligible and credited."""
        p_date = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
        now_dt = p_date + timedelta(days=30)  # exactly 30 days: 2026-12-20 10:00:00 UTC
        self.order_service.set_now(now_dt)

        # Direct check_order_expiration
        is_exp, exp_dt = check_order_expiration(p_date, now_dt, days=30)
        self.assertFalse(is_exp)
        self.assertEqual(exp_dt, now_dt)

        # Submission test: GPC order $1.99 -> 16915 paisa
        millis = str(int(p_date.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.30D-EXACT-001",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "item_gpc", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, "GPA.30D-EXACT-001")
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertFalse(order["is_expired"])
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["reward_amount_minor"], 15920)

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 15920)

    def test_02_boundary_30_days_plus_one_second_expired(self):
        """Order at 30 days + 1 second is expired and rejected with 0 credit."""
        p_date = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
        now_dt = p_date + timedelta(days=30, seconds=1)  # 30 days + 1s: 2026-12-20 10:00:01 UTC
        self.order_service.set_now(now_dt)

        is_exp, _ = check_order_expiration(p_date, now_dt, days=30)
        self.assertTrue(is_exp)

        millis = str(int(p_date.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.30D-PLUS1S-002",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "item_gpc", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, "GPA.30D-PLUS1S-002")
        self.assertFalse(ok)
        self.assertEqual(tag, "ORDER_EXPIRED")
        self.assertTrue(order["is_expired"])
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reward_amount_minor"], 0)

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_03_boundary_29_days_old_eligible(self):
        """Order at 29 days old is eligible and credited."""
        p_date = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
        now_dt = p_date + timedelta(days=29)  # 29 days old: 2026-12-19 10:00:00 UTC
        self.order_service.set_now(now_dt)

        is_exp, _ = check_order_expiration(p_date, now_dt, days=30)
        self.assertFalse(is_exp)

        millis = str(int(p_date.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.30D-29DAYS-003",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "item_coupon", "listPrice": {"priceMicros": "1010000", "currency": "USD"}, "totalPrice": {"priceMicros": "0", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, "GPA.30D-29DAYS-003")
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertFalse(order["is_expired"])
        # Coupon $1.01 * 60 = 60.60 BDT = 6060 paisa
        self.assertEqual(order["reward_amount_minor"], 6060)

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 6060)

    def test_04_boundary_31_days_old_expired(self):
        """Order at 31 days old is expired and rejected with 0 credit."""
        p_date = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
        now_dt = p_date + timedelta(days=31)  # 31 days old: 2026-12-21 10:00:00 UTC
        self.order_service.set_now(now_dt)

        is_exp, _ = check_order_expiration(p_date, now_dt, days=30)
        self.assertTrue(is_exp)

        millis = str(int(p_date.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.30D-31DAYS-004",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "item_gpc", "listPrice": {"priceMicros": "1010000", "currency": "USD"}, "totalPrice": {"priceMicros": "1010000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, "GPA.30D-31DAYS-004")
        self.assertFalse(ok)
        self.assertEqual(tag, "ORDER_EXPIRED")
        self.assertTrue(order["is_expired"])
        self.assertEqual(order["reward_amount_minor"], 0)

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    # =========================================================================
    # 2. Future Purchase Date Safety
    # =========================================================================

    def test_05_future_purchase_date_reject_safely(self):
        """Order with a future purchase date is rejected safely without credit."""
        now_dt = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        # 5 days in the future (Nov 30)
        future_p_date = now_dt + timedelta(days=5)

        # check_order_expiration must identify future date as expired/ineligible
        is_exp, _ = check_order_expiration(future_p_date, now_dt, days=30)
        self.assertTrue(is_exp)

        millis = str(int(future_p_date.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.30D-FUTURE-005",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "item_gpc", "listPrice": {"priceMicros": "2990000", "currency": "USD"}, "totalPrice": {"priceMicros": "2990000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, "GPA.30D-FUTURE-005")
        self.assertFalse(ok)
        self.assertIn(tag, ("FUTURE_PURCHASE_DATE", "ORDER_EXPIRED"))
        self.assertEqual(order["submission_status"], "REJECTED")
        self.assertEqual(order["reward_amount_minor"], 0)

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    # =========================================================================
    # 3. Missing or Unverifiable Purchase Date
    # =========================================================================

    def test_06_missing_or_unverifiable_purchase_date_no_credit(self):
        """Missing purchaseTimeMillis routes safely to manual review with 0 reward and 0 credit."""
        now_dt = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.30D-NODATE-006",
            "state": "PROCESSED",
            # purchaseTimeMillis is completely missing
            "lineItems": [{"productId": "item_gpc", "listPrice": {"priceMicros": "2990000", "currency": "USD"}, "totalPrice": {"priceMicros": "2990000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, "GPA.30D-NODATE-006")
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["reward_amount_minor"], 0)

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    # =========================================================================
    # 4. New GPC and Coupon Orders Under 30-Day Rule
    # =========================================================================

    def test_07_new_gpc_and_coupon_eligibility(self):
        """Verifies both GPC and Coupon orders strictly adhere to the 30-day rule."""
        now_dt = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        # 1. Eligible GPC (10 days old < 30: Nov 30) -> auto-verified at 85 BDT/USD
        p_gpc_valid = now_dt - timedelta(days=10)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.NEW-GPC-VALID",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_gpc_valid.timestamp() * 1000)),
            "lineItems": [{"productId": "popshot_gpc", "listPrice": {"priceMicros": "1010000", "currency": "USD"}, "totalPrice": {"priceMicros": "1010000", "currency": "USD"}}],
        }
        ok1, tag1, ord1 = self.order_service.submit_order_by_id(self.user_id, "GPA.NEW-GPC-VALID")
        self.assertTrue(ok1)
        self.assertEqual(tag1, "VERIFIED")
        self.assertEqual(ord1["item_type"], "GPC")
        self.assertEqual(ord1["reward_amount_minor"], 8080)  # $1.01 * 80 = 80.80 BDT = 8080 paisa

        # 2. Expired GPC (32 days old > 30: Nov 8) -> rejected with 0 credit
        p_gpc_exp = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)
        now_late = p_gpc_exp + timedelta(days=32)
        self.order_service.set_now(now_late)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.NEW-GPC-EXP",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_gpc_exp.timestamp() * 1000)),
            "lineItems": [{"productId": "popshot_gpc", "listPrice": {"priceMicros": "1010000", "currency": "USD"}, "totalPrice": {"priceMicros": "1010000", "currency": "USD"}}],
        }
        ok2, tag2, ord2 = self.order_service.submit_order_by_id(self.user_id, "GPA.NEW-GPC-EXP")
        self.assertFalse(ok2)
        self.assertEqual(tag2, "ORDER_EXPIRED")
        self.assertEqual(ord2["reward_amount_minor"], 0)

        # 3. Eligible Coupon (20 days old < 30: Nov 20) -> auto-verified at 60 BDT/USD
        self.order_service.set_now(now_dt)
        p_cpn_valid = now_dt - timedelta(days=20)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.NEW-CPN-VALID",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_cpn_valid.timestamp() * 1000)),
            "lineItems": [{"productId": "popshot_cpn", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "0", "currency": "USD"}}],
        }
        ok3, tag3, ord3 = self.order_service.submit_order_by_id(self.user_id, "GPA.NEW-CPN-VALID")
        self.assertTrue(ok3)
        self.assertEqual(tag3, "VERIFIED")
        self.assertEqual(ord3["item_type"], "Coupon")
        self.assertEqual(ord3["reward_amount_minor"], 11940)  # $1.99 * 60 = 119.40 BDT = 11940 paisa

        # 4. Expired Coupon (35 days old > 30) -> rejected with 0 credit
        p_cpn_exp = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)
        now_late_cpn = p_cpn_exp + timedelta(days=35)
        self.order_service.set_now(now_late_cpn)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.NEW-CPN-EXP",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_cpn_exp.timestamp() * 1000)),
            "lineItems": [{"productId": "popshot_cpn", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "0", "currency": "USD"}}],
        }
        ok4, tag4, ord4 = self.order_service.submit_order_by_id(self.user_id, "GPA.NEW-CPN-EXP")
        self.assertFalse(ok4)
        self.assertEqual(tag4, "ORDER_EXPIRED")
        self.assertEqual(ord4["reward_amount_minor"], 0)

        # Ledger check: only valid GPC (8080) + valid Coupon (11940) = 20020 paisa
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 20020)

    # =========================================================================
    # 5. Historical GPC Reconciliation & Exactly-Once Crediting
    # =========================================================================

    def test_08_historical_gpc_reconciliation_30_day_rule_and_no_duplicate_credit(self):
        """Historical GPC orders: <= 30 days verified and credited once; > 30 days rejected; no duplicate credit."""
        now_dt = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        # Insert two historical PENDING_VERIFICATION GPC orders into DB
        # Order 1: Purchased 15 days ago (Nov 25: Valid <= 30 days and after cutoff)
        p_valid = now_dt - timedelta(days=15)
        # Order 2: Purchased 35 days ago (Nov 5: Expired > 30 days)
        p_expired = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)  # after cutoff, but 35 days before now_late
        now_late_recon = p_expired + timedelta(days=35)
        self.order_service.set_now(now_late_recon)

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO orders (
                    order_code, user_id, application_package, developer_reference,
                    order_id_normalized, product_id, purchase_date,
                    submission_status, verification_status, financial_status,
                    reward_amount_minor, item_type
                ) VALUES
                ('ORD-HIST-VALID', ?, 'com.serenebyte.popshot', 'GooglePlay', 'GPA.HIST-VALID', 'popshot_gpc', ?, 'PENDING_VERIFICATION', 'PENDING_VERIFICATION', 'PENDING', 8500, 'GPC'),
                ('ORD-HIST-EXPIRED', ?, 'com.serenebyte.popshot', 'GooglePlay', 'GPA.HIST-EXPIRED', 'popshot_gpc', ?, 'PENDING_VERIFICATION', 'PENDING_VERIFICATION', 'PENDING', 8500, 'GPC');
                """,
                (self.user_id, p_valid.strftime("%Y-%m-%d %H:%M:%S"), self.user_id, p_expired.strftime("%Y-%m-%d %H:%M:%S")),
            )

        # Setup mock for Google Play API
        def mock_orders_get(packageName, orderId):
            mock_req = MagicMock()
            if orderId == "GPA.HIST-VALID":
                mock_req.execute.return_value = {
                    "orderId": "GPA.HIST-VALID",
                    "state": "PROCESSED",
                    "purchaseTimeMillis": str(int(p_valid.timestamp() * 1000)),
                    "lineItems": [{"productId": "popshot_gpc", "listPrice": {"priceMicros": "1000000", "currency": "USD"}, "totalPrice": {"priceMicros": "1000000", "currency": "USD"}}],
                }
            elif orderId == "GPA.HIST-EXPIRED":
                mock_req.execute.return_value = {
                    "orderId": "GPA.HIST-EXPIRED",
                    "state": "PROCESSED",
                    "purchaseTimeMillis": str(int(p_expired.timestamp() * 1000)),
                    "lineItems": [{"productId": "popshot_gpc", "listPrice": {"priceMicros": "1000000", "currency": "USD"}, "totalPrice": {"priceMicros": "1000000", "currency": "USD"}}],
                }
            return mock_req

        self.mock_client.orders().get.side_effect = mock_orders_get

        # First reconciliation run
        report1 = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(report1["eligible_for_reconciliation_count"], 1)
        self.assertEqual(report1["ineligible_count"], 1)
        self.assertEqual(len(report1["eligible_records"]), 1)
        self.assertEqual(report1["eligible_records"][0]["order_code"], "ORD-HIST-VALID")
        self.assertEqual(len(report1["ineligible_records"]), 1)
        self.assertEqual(report1["ineligible_records"][0]["order_code"], "ORD-HIST-EXPIRED")
        self.assertIn("30-day", report1["ineligible_records"][0]["reason"])

        # Check balance: credited exactly once (1.00 USD * 80 = 8000 paisa)
        bal1 = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal1["available_paisa"], 8000)

        # Second reconciliation run (Idempotency check: no duplicate credit!)
        report2 = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(report2["total_pending_gpc"], 0)
        self.assertEqual(report2["eligible_for_reconciliation_count"], 0)
        self.assertEqual(report2["ineligible_count"], 0)

        bal2 = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal2["available_paisa"], 8000)

    # =========================================================================
    # 6. Timezone Handling
    # =========================================================================

    def test_09_timezone_parsing_and_boundary_consistency(self):
        """Verifies UTC conversion and boundary checks with various timezone inputs."""
        # Purchase with +06:00 offset (Dhaka time: 2026-11-20 16:00:00 +06:00 == 2026-11-20 10:00:00 UTC)
        dhaka_dt = datetime.fromisoformat("2026-11-20T16:00:00+06:00")
        utc_dt = dhaka_dt.astimezone(timezone.utc)
        self.assertEqual(utc_dt.hour, 10)

        # Check expiration exactly 30 days later
        now_utc = utc_dt + timedelta(days=30)
        is_exp, _ = check_order_expiration(dhaka_dt, now_utc, days=30)
        self.assertFalse(is_exp)

        # Check expiration 30 days + 1 second later
        is_exp_past, _ = check_order_expiration(dhaka_dt, now_utc + timedelta(seconds=1), days=30)
        self.assertTrue(is_exp_past)


if __name__ == "__main__":
    unittest.main()
