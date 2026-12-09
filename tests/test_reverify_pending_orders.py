import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

from app.database.sqlite_repo import SQLiteRepository
from app.services.google_play_service import VerificationResult, VerificationStatus
from app.services.gpc_coupon_service import GpcCouponService
from app.services.order_service import OrderService


class TestReverifyPendingOrders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_reverify.sqlite"
        self.repo = SQLiteRepository(db_path=self.db_path, use_mock=False)
        self.user_id = 9195266251
        self.repo.get_or_create_user(self.user_id, username="superadmin", first_name="Super")

        self.gp = MagicMock()
        self.gp.has_credentials.return_value = True
        self.gpc_svc = GpcCouponService()
        self.ord_svc = OrderService(
            firestore_repo=self.repo,
            db=self.repo.db,
            google_play_service=self.gp,
            gpc_coupon_service=self.gpc_svc,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_reverify_approves_valid_holds_failed_and_is_idempotent(self):
        recent_dt = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
        self.repo.create_order({
            "order_code": "ORD-PEND-VALID",
            "user_id": self.user_id,
            "telegram_id": self.user_id,
            "order_id_normalized": "GPA.3372-9839-6597-08431",
            "submission_status": "PENDING_REVIEW",
            "status": "PENDING_REVIEW",
            "financial_status": "NOT_ELIGIBLE",
            "item_type": "GPC",
            "list_price": 1.0,
            "total_price": 1.0,
            "currency": "USD",
            "created_at": recent_dt,
        })
        self.repo.create_order({
            "order_code": "ORD-PEND-REFUNDED",
            "user_id": self.user_id,
            "telegram_id": self.user_id,
            "order_id_normalized": "GPA.3372-9839-6597-99999",
            "submission_status": "PENDING_REVIEW",
            "status": "PENDING_REVIEW",
            "financial_status": "NOT_ELIGIBLE",
            "item_type": "GPC",
            "list_price": 1.0,
            "total_price": 1.0,
            "currency": "USD",
            "created_at": recent_dt,
        })
        self.repo.create_order({
            "order_code": "ORD-DUP-VALID",
            "user_id": self.user_id,
            "telegram_id": self.user_id,
            "order_id_normalized": "GPA.3372-9839-6597-08431",
            "submission_status": "PENDING_REVIEW",
            "status": "PENDING_REVIEW",
            "financial_status": "NOT_ELIGIBLE",
            "item_type": "GPC",
            "list_price": 1.0,
            "total_price": 1.0,
            "currency": "USD",
            "created_at": recent_dt,
        })

        def _fake_verify(gpa_id, bypass_cache=False):
            if gpa_id == "GPA.3372-9839-6597-08431":
                return VerificationResult(
                    status=VerificationStatus.VERIFIED,
                    message="Verified",
                    order_id=gpa_id,
                    package_name="com.example.app",
                    product_id="sku_1",
                    purchase_token="tok_valid_1",
                    purchase_time_millis=str(int((datetime.now(timezone.utc) - timedelta(days=2)).timestamp() * 1000)),
                    sanitized_details={"list_price": 1.0, "total_price": 1.0, "currency": "USD"},
                )
            return VerificationResult(
                status=VerificationStatus.PURCHASE_CANCELED,
                order_id=gpa_id,
                message="Order refunded/voided",
            )

        self.gp.verify_order_by_id.side_effect = _fake_verify

        res = self.ord_svc.reverify_pending_orders(admin_telegram_id=self.user_id)
        self.assertTrue(res["success"])
        self.assertEqual(res["total_pending_scanned"], 3)
        self.assertEqual(res["verified_and_approved_count"], 1)
        self.assertEqual(res["failed_or_pending_count"], 1)
        self.assertEqual(res["skipped_count"], 1)

        approved_ord = self.repo.get_order_by_code("ORD-PEND-VALID")
        self.assertEqual(approved_ord["submission_status"], "APPROVED")
        self.assertEqual(approved_ord["financial_status"], "CREDITED")

        held_ord = self.repo.get_order_by_code("ORD-PEND-REFUNDED")
        self.assertEqual(held_ord["submission_status"], "PENDING_REVIEW")
        self.assertEqual(held_ord["financial_status"], "NOT_ELIGIBLE")

        bal_before = self.repo.get_balance(self.user_id)["available_paisa"]
        self.assertGreater(bal_before, 0)

        # Second run must be idempotent and never double-credit
        res2 = self.ord_svc.reverify_pending_orders(admin_telegram_id=self.user_id)
        self.assertEqual(res2["verified_and_approved_count"], 0)
        self.assertEqual(self.repo.get_balance(self.user_id)["available_paisa"], bal_before)


if __name__ == "__main__":
    unittest.main()
