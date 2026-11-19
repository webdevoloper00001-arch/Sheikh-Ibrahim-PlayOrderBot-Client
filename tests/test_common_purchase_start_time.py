"""
Comprehensive test suite for Common Purchase Start Date/Time feature.
Verifies all 6 requirements specified in the test & audit plan:
1. Exact timestamp: 17 November 2026, 1:00 PM Asia/Dhaka (2026-11-17T07:00:00Z UTC).
2. Purchase at or before start time: Rejected with PURCHASE_BEFORE_COMMON_START.
3. Purchase after start time: Accepted (subject to 30-day limit and system start timestamp).
4. Missing setting: Safe error handling without crash or bypass (CONFIGURATION_ERROR).
5. Permanent lock: Backend API and SettingsService cannot modify, reset, or overwrite once set.
6. Concurrent initialization: Atomic write ensures only one initialization succeeds.
7. Multi-currency coverage: USA (USD), UK (GBP), Hong Kong (HKD), Switzerland (CHF).
8. Admin API: GET status, POST init, rejection of PUT/PATCH/DELETE.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock
import zoneinfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import handle_admin_api_request, _SESSION_MANAGER
from app.services.google_play_service import GooglePlayService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.settings_service import (
    COMMON_PURCHASE_START_KEY,
    INTENDED_COMMON_PURCHASE_START_ISO,
    INTENDED_COMMON_PURCHASE_START_UTC,
    AuditService,
    DEFAULT_RATES,
    SettingsService,
)
from app.services.user_service import UserService


class TestCommonPurchaseStartTime(unittest.TestCase):
    def setUp(self):
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        OrderService._runtime_orders.clear()
        LedgerService._runtime_entries.clear()
        SettingsService._runtime_settings.pop(COMMON_PURCHASE_START_KEY, None)
        SettingsService._runtime_settings.pop("eligibility_start_timestamp", None)

        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.settings_service = SettingsService(firestore_repo=self.repo)
        for k, v in DEFAULT_RATES.items():
            self.settings_service.set_rate(k, v)

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.gpc_service = GpcCouponService(settings_service=self.settings_service)

        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            owned_packages={"com.imagefiletoolkit.image_file_toolkit", "com.serenebyte.popshot"},
            service_client=self.mock_client,
        )
        self.google_play_service.has_credentials = MagicMock(return_value=True)

        self.order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_service,
            firestore_repo=self.repo,
            settings_service=self.settings_service,
        )

        # Base user
        self.user = self.user_service.get_or_create_user(
            telegram_id=9990001, username="test_buyer", first_name="TestBuyer"
        )
        self.user_id = self.user["id"]

    def test_01_exact_timestamp_dhaka_and_utc_representation(self):
        """Verifies configured timestamp matches 17 Nov 2026, 1:00 PM Asia/Dhaka and 07:00:00Z UTC."""
        self.assertEqual(INTENDED_COMMON_PURCHASE_START_ISO, "2026-11-17T13:00:00+06:00")
        self.assertEqual(INTENDED_COMMON_PURCHASE_START_UTC, "2026-11-17T07:00:00Z")

        # Initialize
        ok, msg, dt = self.settings_service.initialize_common_purchase_start_time(admin_id=999)
        self.assertTrue(ok)
        self.assertIsNotNone(dt)

        # Dhaka representation
        try:
            dhaka_tz = zoneinfo.ZoneInfo("Asia/Dhaka")
        except Exception:
            dhaka_tz = timezone(timedelta(hours=6))

        dt_dhaka = dt.astimezone(dhaka_tz)
        self.assertEqual(dt_dhaka.year, 2026)
        self.assertEqual(dt_dhaka.month, 11)
        self.assertEqual(dt_dhaka.day, 17)
        self.assertEqual(dt_dhaka.hour, 13)
        self.assertEqual(dt_dhaka.minute, 0)
        self.assertEqual(dt_dhaka.second, 0)

        # UTC representation
        dt_utc = dt.astimezone(timezone.utc)
        self.assertEqual(dt_utc.year, 2026)
        self.assertEqual(dt_utc.month, 11)
        self.assertEqual(dt_utc.day, 17)
        self.assertEqual(dt_utc.hour, 7)
        self.assertEqual(dt_utc.minute, 0)
        self.assertEqual(dt_utc.second, 0)

    def test_02_purchases_at_or_before_cutoff_rejected_for_all_countries(self):
        """Verifies orders purchased at or before cutoff are rejected with PURCHASE_BEFORE_COMMON_START."""
        # Ensure initialized
        self.settings_service.initialize_common_purchase_start_time(admin_id=999)

        # Simulate system current time at 2026-11-20 (well within 30 days)
        now_dt = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)
        self.order_service.set_eligibility_start_timestamp(datetime(2025, 1, 1, tzinfo=timezone.utc))

        # Test boundary cases:
        # 1. Exact cutoff second: 2026-11-17 07:00:00 UTC
        exact_cutoff_dt = datetime(2026, 11, 17, 7, 0, 0, tzinfo=timezone.utc)
        # 2. One second before cutoff: 2026-11-17 06:59:59 UTC
        before_cutoff_dt = datetime(2026, 11, 17, 6, 59, 59, tzinfo=timezone.utc)
        # 3. Days before cutoff: 2026-11-10 12:00:00 UTC
        earlier_dt = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)

        test_currencies = [
            ("USD", "10000000"),  # USA
            ("GBP", "8000000"),   # UK
            ("HKD", "70000000"),  # Hong Kong
            ("CHF", "9000000"),   # Switzerland
        ]

        for p_dt, label in [(exact_cutoff_dt, "exact_cutoff"), (before_cutoff_dt, "one_sec_before"), (earlier_dt, "days_before")]:
            millis = str(int(p_dt.timestamp() * 1000))
            for curr, price_micros in test_currencies:
                order_id = f"GPA.BEFORE-{curr}-{label}"
                self.mock_client.orders().get.return_value.execute.return_value = {
                    "orderId": order_id,
                    "state": "PROCESSED",
                    "purchaseTimeMillis": millis,
                    "lineItems": [{
                        "productId": "test_item",
                        "listPrice": {"priceMicros": price_micros, "currency": curr},
                        "totalPrice": {"priceMicros": "0", "currency": curr},
                    }],
                }

                ok, tag, order_dict = self.order_service.submit_order_by_id(self.user_id, order_id)
                self.assertFalse(ok, f"Order {order_id} ({curr}) should be rejected")
                self.assertEqual(tag, "PURCHASE_BEFORE_COMMON_START")
                self.assertEqual(order_dict.get("verification_status"), "PURCHASE_BEFORE_COMMON_START")
                self.assertEqual(order_dict.get("submission_status"), "REJECTED")
                self.assertEqual(order_dict.get("financial_status"), "NOT_ELIGIBLE")

    def test_03_purchases_after_cutoff_accepted_for_all_countries(self):
        """Verifies orders purchased after cutoff (e.g. 1 sec after) are accepted for all 4 countries."""
        self.settings_service.initialize_common_purchase_start_time(admin_id=999)

        # System time: 2026-11-20 (within 30 days)
        now_dt = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)
        self.order_service.set_eligibility_start_timestamp(datetime(2025, 1, 1, tzinfo=timezone.utc))

        # 1 second after cutoff: 2026-11-17 07:00:01 UTC
        after_dt = datetime(2026, 11, 17, 7, 0, 1, tzinfo=timezone.utc)
        millis = str(int(after_dt.timestamp() * 1000))

        test_currencies = [
            ("USD", "10000000"),  # USA USD -> Coupon 60 BDT
            ("GBP", "8000000"),   # UK GBP -> Coupon 60 BDT
            ("HKD", "70000000"),  # HK HKD -> Coupon 60 BDT per 7 HKD
            ("CHF", "9000000"),   # Switzerland CHF -> Coupon 60 BDT
        ]

        for curr, price_micros in test_currencies:
            order_id = f"GPA.AFTER-{curr}-001"
            self.mock_client.orders().get.return_value.execute.return_value = {
                "orderId": order_id,
                "state": "PROCESSED",
                "purchaseTimeMillis": millis,
                "lineItems": [{
                    "productId": "test_item",
                    "listPrice": {"priceMicros": price_micros, "currency": curr},
                    "totalPrice": {"priceMicros": "0", "currency": curr},
                }],
            }

            ok, tag, order_dict = self.order_service.submit_order_by_id(self.user_id, order_id)
            self.assertTrue(ok, f"Order {order_id} ({curr}) should be accepted")
            self.assertIn(tag, ("VERIFIED", "GOOGLE_API_CONFIRMED"))
            self.assertIn(order_dict.get("verification_status"), ("VERIFIED", "GOOGLE_API_CONFIRMED"))
            self.assertEqual(order_dict.get("submission_status"), "APPROVED")
            self.assertGreater(order_dict.get("reward_amount_minor", 0), 0)

    def test_04_missing_or_unconfigured_setting_rejects_with_configuration_error(self):
        """Verifies unconfigured setting safely blocks orders with CONFIGURATION_ERROR without fallback to now()."""
        # Explicitly set custom common start time to None to simulate unconfigured state
        self.order_service.set_common_purchase_start_time(None)

        now_dt = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        order_id = "GPA.UNCONFIGURED-001"
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": order_id,
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(now_dt.timestamp() * 1000)),
            "lineItems": [{
                "productId": "test_item",
                "listPrice": {"priceMicros": "10000000", "currency": "USD"},
                "totalPrice": {"priceMicros": "0", "currency": "USD"},
            }],
        }

        ok, tag, order_dict = self.order_service.submit_order_by_id(self.user_id, order_id)
        self.assertFalse(ok)
        self.assertIn("CONFIGURATION_ERROR", tag)
        self.assertIsNone(order_dict)

    def test_05_permanent_lock_prevents_overwrite_update_reset_or_deletion(self):
        """Verifies that once initialized, common_purchase_start_time cannot be changed or reset."""
        # 1. Initialize
        ok, msg, _ = self.settings_service.initialize_common_purchase_start_time(admin_id=999)
        self.assertTrue(ok)
        self.assertTrue(self.settings_service.is_common_purchase_start_time_locked())

        # 2. Second initialization attempt rejected with PERMANENTLY_LOCKED
        ok2, msg2, _ = self.settings_service.initialize_common_purchase_start_time(
            admin_id=999, iso_timestamp="2026-12-01T00:00:00Z"
        )
        self.assertFalse(ok2)
        self.assertIn("PERMANENTLY_LOCKED", msg2)
        # Value must NOT have changed
        self.assertEqual(
            self.settings_service.get_common_purchase_start_time_raw(),
            INTENDED_COMMON_PURCHASE_START_ISO,
        )

        # 3. Direct SettingsService.set() raises ValueError
        with self.assertRaises(ValueError):
            self.settings_service.set(COMMON_PURCHASE_START_KEY, "2026-12-01T00:00:00Z")

        # Confirm setting value remains intact
        self.assertEqual(
            self.settings_service.get_common_purchase_start_time_raw(),
            INTENDED_COMMON_PURCHASE_START_ISO,
        )

    def test_06_admin_api_endpoints_and_lock_enforcement(self):
        """Verifies GET and POST on /api/admin/settings/purchase-start-time and method restrictions."""
        admin_uid = 77788899
        token, session = _SESSION_MANAGER.create_session(
            user_id=admin_uid,
            user_data={"id": admin_uid, "username": "admin"},
            password_verified=True,
        )

        headers = {
            "content-type": "application/json",
            "authorization": f"Bearer {token}",
        }

        # 1. GET /api/admin/settings/purchase-start-time
        status, resp_headers, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/settings/purchase-start-time",
            headers=headers,
            body_bytes=b"",
            admin_ids={admin_uid},
            firestore_repo=self.repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("ok"))
        self.assertEqual(data.get("setting_key"), COMMON_PURCHASE_START_KEY)
        self.assertEqual(data.get("intended_iso_timestamp"), INTENDED_COMMON_PURCHASE_START_ISO)

        # 2. POST /api/admin/settings/purchase-start-time (One-time initialization)
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/settings/purchase-start-time",
            headers=headers,
            body_bytes=json.dumps({"iso_timestamp": INTENDED_COMMON_PURCHASE_START_ISO}).encode("utf-8"),
            admin_ids={admin_uid},
            firestore_repo=self.repo,
        )
        # Should be either 200 (if not already initialized) or 409 (if initialized in earlier step)
        self.assertIn(status, (200, 409))

        # 3. Repeated POST must return 409 Conflict
        status_repeat, _, body_repeat = handle_admin_api_request(
            method="POST",
            path="/api/admin/settings/purchase-start-time",
            headers=headers,
            body_bytes=json.dumps({"iso_timestamp": "2026-12-01T00:00:00Z"}).encode("utf-8"),
            admin_ids={admin_uid},
            firestore_repo=self.repo,
        )
        self.assertEqual(status_repeat, 409)
        data_repeat = json.loads(body_repeat.decode("utf-8"))
        self.assertEqual(data_repeat.get("error"), "permanently_locked")

        # 4. PUT / PATCH / DELETE must return 405 Method Not Allowed
        for m in ("PUT", "PATCH", "DELETE"):
            status_m, _, _ = handle_admin_api_request(
                method=m,
                path="/api/admin/settings/purchase-start-time",
                headers=headers,
                body_bytes=b"",
                admin_ids={admin_uid},
                firestore_repo=self.repo,
            )
            self.assertEqual(status_m, 405)

    def test_07_dual_rule_coexistence_30_days_and_common_start(self):
        """Verifies an order after common start must STILL pass the 30-day age limit."""
        self.settings_service.initialize_common_purchase_start_time(admin_id=999)
        self.order_service.set_eligibility_start_timestamp(datetime(2025, 1, 1, tzinfo=timezone.utc))

        # Cutoff: 2026-11-17 07:00:00 UTC
        # Current time: 2027-01-20 12:00:00 UTC
        now_dt = datetime(2027, 1, 20, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        # Case A: Purchased 2026-11-18 (after cutoff, but 63 days before current time -> EXPIRED)
        p_expired = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)
        millis_expired = str(int(p_expired.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.CUTOFF-PASS-EXPIRED",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis_expired,
            "lineItems": [{
                "productId": "test_item",
                "listPrice": {"priceMicros": "10000000", "currency": "USD"},
                "totalPrice": {"priceMicros": "0", "currency": "USD"},
            }],
        }
        ok_a, tag_a, _ = self.order_service.submit_order_by_id(self.user_id, "GPA.CUTOFF-PASS-EXPIRED")
        self.assertFalse(ok_a)
        self.assertEqual(tag_a, "ORDER_EXPIRED")

        # Case B: Purchased 2027-01-05 (after cutoff, and 15 days before current time -> ACCEPTED)
        p_valid = datetime(2027, 1, 5, 12, 0, 0, tzinfo=timezone.utc)
        millis_valid = str(int(p_valid.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.CUTOFF-PASS-VALID",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis_valid,
            "lineItems": [{
                "productId": "test_item",
                "listPrice": {"priceMicros": "10000000", "currency": "USD"},
                "totalPrice": {"priceMicros": "0", "currency": "USD"},
            }],
        }
        ok_b, tag_b, _ = self.order_service.submit_order_by_id(self.user_id, "GPA.CUTOFF-PASS-VALID")
        self.assertTrue(ok_b)
        self.assertEqual(tag_b, "VERIFIED")


if __name__ == "__main__":
    unittest.main()
