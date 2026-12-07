"""
Unit tests for Order ID Submission 2:00 PM BST (14:00:00 Asia/Dhaka) Today Purchase Cutoff.

Verifies:
1. check_today_2pm_bst_cutoff evaluates Asia/Dhaka (UTC+06:00) 14:00:00 boundary accurately.
2. OrderService.submit_order_by_id rejects orders purchased before 14:00:00 BST today
   (e.g., 13:59:59 BST today or previous days) with PURCHASE_BEFORE_TODAY_2PM_BST and 0 credit.
3. OrderService.submit_order_by_id accepts orders purchased at or after 14:00:00 BST today
   (e.g., 14:00:00 BST and 16:30:00 BST today).
4. OrderService.submit_order also enforces the 14:00:00 BST today cutoff.
5. Clear English user-facing copy in messages.py & user_handlers.py for PURCHASE_BEFORE_TODAY_2PM_BST.
6. web/src/api/client.js remains completely untouched.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import os
import sys
import types
import unittest
from unittest.mock import MagicMock


class _MockModule(types.ModuleType):
    def __getattr__(self, name):
        m = MagicMock()
        setattr(self, name, m)
        return m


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
        mod = _MockModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

from app.database.firestore_repo import FirestoreRepository
from app.localization.messages import get_message
from app.services.google_play_service import VerificationResult, VerificationStatus
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService, check_today_2pm_bst_cutoff

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "1CE14D84B6AD674EFC545AB6C3B6ABCC11E7F088F7784964D51CA9DA043DB58E"
BST_TZ = timezone(timedelta(hours=6), name="BST")


class _StubGooglePlayService:
    def __init__(self, purchase_time_millis=None, sanitized_details=None):
        self.purchase_time_millis = purchase_time_millis
        self.sanitized_details = sanitized_details or {}

    def has_credentials(self) -> bool:
        return True

    def is_owned_package(self, pkg: str) -> bool:
        return True

    def verify_order_by_id(self, order_id: str) -> VerificationResult:
        details = dict(self.sanitized_details)
        if self.purchase_time_millis is not None and "purchase_time_millis" not in details:
            details["purchase_time_millis"] = self.purchase_time_millis
        return VerificationResult(
            status=VerificationStatus.VERIFIED,
            message="Verified",
            order_id=order_id,
            package_name="com.example.app",
            product_id="coupon_pack_100",
            purchase_token=f"tok-{order_id}",
            purchase_time_millis=self.purchase_time_millis,
            list_price=Decimal("2.00"),
            total_price=Decimal("1.00"),
            currency="USD",
            sanitized_details=details,
        )

    def verify_product_purchase(
        self,
        package_name: str,
        product_id: str,
        purchase_token: str,
        expected_order_id: str | None = None,
    ) -> VerificationResult:
        return self.verify_order_by_id(expected_order_id or "GPA.1111-2222-3333-44444")


class TestOrderSubmission2PmBstCutoff(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = FirestoreRepository(use_mock=True)
        self.ledger = LedgerService(firestore_repo=self.repo)
        self.user_id = 777101
        self.repo.get_or_create_user(self.user_id, username="cutoff_tester", first_name="Tester")
        # Fixed current time: 2026-12-01 18:45:00 BST (12:45:00 UTC)
        self.now_utc = datetime(2026, 12, 1, 12, 45, 0, tzinfo=timezone.utc)

    def _make_service(self, purchase_dt_bst: datetime, use_sanitized_only: bool = False) -> OrderService:
        millis = int(purchase_dt_bst.timestamp() * 1000)
        if use_sanitized_only:
            gp = _StubGooglePlayService(
                purchase_time_millis=None,
                sanitized_details={
                    "purchased_at": purchase_dt_bst.isoformat(),
                    "currency": "USD",
                    "list_price": 0.99,
                },
            )
        else:
            gp = _StubGooglePlayService(
                purchase_time_millis=millis,
                sanitized_details={
                    "purchase_time_millis": millis,
                    "currency": "USD",
                    "list_price": 2.00,
                    "line_items": [
                        {
                            "productId": "coupon_pack_100",
                            "productTitle": "Pack",
                            "listingPrice": {"currency": "USD", "priceMicros": "2000000"},
                            "total": {"currency": "USD", "priceMicros": "1000000"},
                        }
                    ],
                },
            )
        svc = OrderService(
            ledger_service=self.ledger,
            google_play_service=gp,
            firestore_repo=self.repo,
        )
        svc.set_now(self.now_utc)
        svc.set_common_purchase_start_time(datetime(2026, 11, 17, 7, 0, 0, tzinfo=timezone.utc))
        return svc

    def test_01_boundary_helper_asia_dhaka_14_00_00(self):
        dec1_evening = datetime(2026, 12, 1, 18, 36, 25, tzinfo=BST_TZ)
        dec2_before_1s = datetime(2026, 12, 2, 13, 59, 59, tzinfo=BST_TZ)
        dec2_at_cutoff = datetime(2026, 12, 2, 14, 0, 0, tzinfo=BST_TZ)
        dec3_morning = datetime(2026, 12, 3, 9, 0, 0, tzinfo=BST_TZ)

        self.assertTrue(check_today_2pm_bst_cutoff(dec1_evening, self.now_utc)[0])
        self.assertTrue(check_today_2pm_bst_cutoff(dec2_before_1s, self.now_utc)[0])
        self.assertFalse(check_today_2pm_bst_cutoff(dec2_at_cutoff, self.now_utc)[0])
        # Next day morning (9:00 AM BST) must NOT be blocked by a rolling 2 PM check
        self.assertFalse(check_today_2pm_bst_cutoff(dec3_morning, datetime(2026, 12, 3, 3, 30, 0, tzinfo=timezone.utc))[0])

    def test_02_submit_order_by_id_rejects_before_dec2_2pm_bst(self):
        # (a) 2026-12-01 18:36:25 BST -> REJECTED
        svc_a = self._make_service(datetime(2026, 12, 1, 18, 36, 25, tzinfo=BST_TZ))
        svc_a.set_now(datetime(2026, 12, 2, 8, 30, 0, tzinfo=timezone.utc))
        ok_a, tag_a, order_a = svc_a.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.2026-1201-1836-25001",
            reward_amount_paisa=7000,
            require_price_info=False,
        )
        self.assertFalse(ok_a)
        self.assertEqual(tag_a, "PURCHASE_BEFORE_TODAY_2PM_BST")
        self.assertEqual(order_a.get("submission_status"), "REJECTED")
        self.assertEqual(order_a.get("reward_amount_minor"), 0)

        # (b) 2026-12-02 13:59:59 BST -> REJECTED
        svc_b = self._make_service(datetime(2026, 12, 2, 13, 59, 59, tzinfo=BST_TZ))
        svc_b.set_now(datetime(2026, 12, 2, 8, 30, 0, tzinfo=timezone.utc))
        ok_b, tag_b, order_b = svc_b.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.2026-1202-1359-59002",
            reward_amount_paisa=7000,
            require_price_info=False,
        )
        self.assertFalse(ok_b)
        self.assertEqual(tag_b, "PURCHASE_BEFORE_TODAY_2PM_BST")
        self.assertEqual(order_b.get("submission_status"), "REJECTED")
        self.assertEqual(order_b.get("reward_amount_minor"), 0)
        self.assertIn("Dec 2, 2026 2:00 PM BST", order_b.get("review_note", ""))
        self.assertEqual(self.repo.get_user_balance(self.user_id).get("available_paisa", 0), 0)

    def test_03_submit_order_by_id_rejects_yesterday_via_purchased_at_field(self):
        svc = self._make_service(
            datetime(2026, 11, 30, 18, 0, 0, tzinfo=BST_TZ),
            use_sanitized_only=True,
        )
        svc.set_now(datetime(2026, 12, 2, 8, 30, 0, tzinfo=timezone.utc))
        ok, tag, order_data = svc.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.2026-1130-1800-00002",
            reward_amount_paisa=7000,
            require_price_info=False,
        )
        self.assertFalse(ok)
        self.assertEqual(tag, "PURCHASE_BEFORE_TODAY_2PM_BST")
        self.assertEqual(order_data.get("submission_status"), "REJECTED")

    def test_04_submit_order_by_id_accepts_dec2_2pm_bst_and_subsequent_days(self):
        # (c) Exactly 2026-12-02 14:00:00 BST -> ACCEPTED
        svc_exact = self._make_service(datetime(2026, 12, 2, 14, 0, 0, tzinfo=BST_TZ))
        svc_exact.set_now(datetime(2026, 12, 2, 8, 30, 0, tzinfo=timezone.utc))
        ok1, tag1, ord1 = svc_exact.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.2026-1202-1400-00003",
            reward_amount_paisa=7000,
            require_price_info=False,
        )
        self.assertTrue(ok1, tag1)
        self.assertEqual(tag1, "VERIFIED")
        self.assertEqual(ord1.get("submission_status"), "APPROVED")
        self.assertGreater(ord1.get("reward_amount_minor", 0), 0)

        # (d) 2026-12-03 09:00:00 BST (next day morning, before 2 PM) -> ACCEPTED
        svc_next_day = self._make_service(datetime(2026, 12, 3, 9, 0, 0, tzinfo=BST_TZ))
        svc_next_day.set_now(datetime(2026, 12, 3, 3, 30, 0, tzinfo=timezone.utc))
        ok2, tag2, ord2 = svc_next_day.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.2026-1203-0900-00004",
            reward_amount_paisa=7000,
            require_price_info=False,
        )
        self.assertTrue(ok2, tag2)
        self.assertEqual(tag2, "VERIFIED")
        self.assertEqual(ord2.get("submission_status"), "APPROVED")

    def test_05_submit_order_also_enforces_dec2_2pm_bst_cutoff(self):
        svc_before = self._make_service(datetime(2026, 12, 2, 10, 15, 0, tzinfo=BST_TZ))
        svc_before.set_now(datetime(2026, 12, 2, 8, 30, 0, tzinfo=timezone.utc))
        ok_b, tag_b, _ = svc_before.submit_order(
            user_id=self.user_id,
            application_package="com.example.app",
            developer_reference="GooglePlay",
            raw_order_id="GPA.2026-1202-1015-00005",
            purchase_token="tok-before-2pm",
            product_description="Test",
            purchase_date="2026-12-02",
            auto_verify=True,
        )
        self.assertFalse(ok_b)
        self.assertEqual(tag_b, "PURCHASE_BEFORE_TODAY_2PM_BST")

    def test_06_clear_english_bot_copy_and_client_js_untouched(self):
        for lang in ("en", "bn", "banglish"):
            msg = get_message("order_before_today_2pm_bst", lang, purchase_time_bst="2026-12-02 01:59:59 PM BST")
            self.assertIn("December 2, 2026 at 2:00 PM BST", msg)
            self.assertIn("not accepted", msg)
            self.assertIn("from December 2, 2026 at 2:00 PM BST onward", msg)

        with open(os.path.join(PROJECT_ROOT, "app", "handlers", "user_handlers.py"), "r", encoding="utf-8") as fh:
            handlers_src = fh.read()
        self.assertIn("PURCHASE_BEFORE_TODAY_2PM_BST", handlers_src)
        self.assertIn("order_before_today_2pm_bst", handlers_src)

        with open(os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js"), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_CLIENT_JS_SHA256)


if __name__ == "__main__":
    unittest.main()
