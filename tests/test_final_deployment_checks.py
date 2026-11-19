"""
Tests for Final Deployment Authorization Checks.

Verifies the 5 mandatory deployment criteria:
1. Missing or unverifiable Google Play purchase dates must never result in credit.
2. GPC and Coupon orders must never enter manual approval as a fallback for API failures or unverifiable purchase dates.
3. Transient API failures must remain safely retryable.
4. Confirm exact 30-day eligibility in the actual source code.
5. Confirm the exact List Price earning rules remain unchanged.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest
from unittest.mock import MagicMock, patch

from app.database.firestore_repo import FirestoreRepository
from app.services.google_play_service import GooglePlayService, VerificationResult, VerificationStatus
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService


class TestFinalDeploymentChecks(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.gpc_coupon_service = GpcCouponService()
        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
            service_client=self.mock_client,
            credential_source="mock_test",
        )
        self.order_service = OrderService(
            firestore_repo=self.repo,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
        )

        self.user_id = 12345678
        self.now_dt = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(self.now_dt)
        self.order_service.set_common_purchase_start_time(datetime(2026, 10, 1, 0, 0, 0, tzinfo=timezone.utc))

    # -------------------------------------------------------------------------
    # CHECK 1: Missing or unverifiable purchase dates never result in credit
    # -------------------------------------------------------------------------
    def test_01_missing_purchase_date_in_submission_never_credited(self):
        """When purchase date is missing from API response, order is held with 0 credit."""
        raw_order_id = "GPA.DATE-MISSING-001"
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": raw_order_id,
            "state": "PROCESSED",
            # purchaseTimeMillis is absent
            "lineItems": [
                {
                    "productId": "pro_monthly",
                    "listPrice": {"currency": "USD", "priceMicros": "10000000"},
                    "totalPrice": {"currency": "USD", "priceMicros": "10000000"},
                }
            ],
        }

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=raw_order_id,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["verification_status"], "DATE_UNVERIFIABLE")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reward_amount_minor"], 0)

        # Available balance must remain 0
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["lifetime_credited_paisa"], 0)

    def test_02_admin_review_cannot_approve_unverifiable_date_order(self):
        """Admin review cannot approve or credit an order with unverifiable purchase date."""
        raw_order_id = "GPA.DATE-MISSING-002"
        order_dict = {
            "order_code": raw_order_id,
            "order_id_normalized": raw_order_id,
            "user_id": self.user_id,
            "item_type": "OTHER",
            "developer_reference": "GooglePlay",
            "purchase_date": None,
            "submission_status": "PENDING_REVIEW",
            "verification_status": "DATE_UNVERIFIABLE",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 0,
        }
        self.repo.create_order(order_dict)

        adm_ok, adm_msg = self.order_service.admin_review_order(
            order_code=raw_order_id,
            admin_telegram_id=999999,
            decision="APPROVE",
            reward_amount_paisa=8500,
        )
        self.assertFalse(adm_ok)
        self.assertIn("CANNOT_APPROVE_UNVERIFIABLE_DATE", adm_msg)

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    # -------------------------------------------------------------------------
    # CHECK 2: GPC and Coupon orders never enter manual approval
    # -------------------------------------------------------------------------
    def test_03_gpc_and_coupon_orders_blocked_from_manual_review(self):
        """Both GPC and Coupon orders are blocked from admin manual review."""
        # GPC order
        gpc_oid = "GPA.GPC-MANUAL-BLOCK"
        self.repo.create_order({
            "order_code": gpc_oid,
            "order_id_normalized": gpc_oid,
            "user_id": self.user_id,
            "item_type": "GPC",
            "purchase_date": "2026-11-15 10:00:00",
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 8500,
        })
        ok_gpc, msg_gpc = self.order_service.admin_review_order(
            order_code=gpc_oid,
            admin_telegram_id=999,
            decision="APPROVE",
        )
        self.assertFalse(ok_gpc)
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg_gpc)

        # Coupon order
        cpn_oid = "GPA.CPN-MANUAL-BLOCK"
        self.repo.create_order({
            "order_code": cpn_oid,
            "order_id_normalized": cpn_oid,
            "user_id": self.user_id,
            "item_type": "COUPON",
            "purchase_date": "2026-11-15 10:00:00",
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 7500,
        })
        ok_cpn, msg_cpn = self.order_service.admin_review_order(
            order_code=cpn_oid,
            admin_telegram_id=999,
            decision="APPROVE",
        )
        self.assertFalse(ok_cpn)
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg_cpn)

    def test_04_gpc_and_coupon_orders_excluded_from_pending_queue(self):
        """GPC and Coupon orders are excluded from normal manual review pending queue."""
        self.repo.create_order({
            "order_code": "GPA.PND-GPC",
            "user_id": self.user_id,
            "item_type": "GPC",
            "submission_status": "PENDING_REVIEW",
        })
        self.repo.create_order({
            "order_code": "GPA.PND-CPN",
            "user_id": self.user_id,
            "item_type": "COUPON",
            "submission_status": "PENDING_REVIEW",
        })
        self.repo.create_order({
            "order_code": "GPA.PND-OTHER",
            "user_id": self.user_id,
            "item_type": "OTHER",
            "submission_status": "PENDING_REVIEW",
        })

        pending = self.order_service.get_pending_orders(include_gpc=False)
        order_codes = [p["order_code"] for p in pending]
        self.assertIn("GPA.PND-OTHER", order_codes)
        self.assertNotIn("GPA.PND-GPC", order_codes)
        self.assertNotIn("GPA.PND-CPN", order_codes)

    # -------------------------------------------------------------------------
    # CHECK 3: Transient API failures remain safely retryable
    # -------------------------------------------------------------------------
    def test_05_transient_api_failure_does_not_lock_order_and_is_retryable(self):
        """Transient API failure returns API_UNAVAILABLE, stores no order, and allows immediate retry."""
        raw_order_id = "GPA.TRANSIENT-FAIL-001"
        self.mock_client.orders().get.side_effect = Exception("503 Service Unavailable / Connection Timeout")

        ok, msg, order_row = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=raw_order_id,
        )
        self.assertFalse(ok)
        self.assertIn("API_UNAVAILABLE", msg)
        self.assertIsNone(order_row)

        # Confirm order was not created in repository
        stored = self.repo.get_order_by_code(raw_order_id)
        self.assertIsNone(stored)
        self.assertNotIn(raw_order_id, self.repo._mock_data["orders"])

        # Balance remains 0
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

        # Now API recovers -> user retries same order ID successfully
        purchase_millis = str(int((self.now_dt - timedelta(days=2)).timestamp() * 1000))
        self.mock_client.orders().get.side_effect = None
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": raw_order_id,
            "state": "PROCESSED",
            "purchaseTimeMillis": purchase_millis,
            "lineItems": [
                {
                    "productId": "pro_tier",
                    "listPrice": {"currency": "USD", "priceMicros": "10000000"},  # $10.00
                    "totalPrice": {"currency": "USD", "priceMicros": "10000000"},
                }
            ],
        }

        ok2, msg2, order_row2 = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=raw_order_id,
        )
        self.assertTrue(ok2)
        self.assertEqual(msg2, "VERIFIED")
        self.assertIsNotNone(order_row2)

        # Credited 750.00 BDT (75000 paisa)
        bal_after = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal_after["available_paisa"], 75000)

    # -------------------------------------------------------------------------
    # CHECK 4: Confirm exact 30-day eligibility in actual source code
    # -------------------------------------------------------------------------
    def test_06_exact_30_day_boundary_eligibility(self):
        """Order at exactly 30 days is eligible; order at 30 days + 1 second is expired."""
        # 1. Exactly 30 days old: Eligible
        p_30d = self.now_dt - timedelta(days=30)
        raw_id_valid = "GPA.30D-BOUNDARY-VALID"
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": raw_id_valid,
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_30d.timestamp() * 1000)),
            "lineItems": [
                {
                    "productId": "pro_tier",
                    "listPrice": {"currency": "USD", "priceMicros": "1000000"},  # $1.00
                    "totalPrice": {"currency": "USD", "priceMicros": "1000000"},
                }
            ],
        }
        ok_v, msg_v, _ = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=raw_id_valid,
        )
        self.assertTrue(ok_v)
        self.assertEqual(msg_v, "VERIFIED")

        # 2. 30 days + 1 second old: Expired and ineligible (0 credit)
        p_30d_plus = self.now_dt - timedelta(days=30, seconds=1)
        raw_id_expired = "GPA.30D-BOUNDARY-EXPIRED"
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": raw_id_expired,
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_30d_plus.timestamp() * 1000)),
            "lineItems": [
                {
                    "productId": "pro_tier",
                    "listPrice": {"currency": "USD", "priceMicros": "1000000"},
                    "totalPrice": {"currency": "USD", "priceMicros": "1000000"},
                }
            ],
        }
        ok_e, msg_e, row_e = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=raw_id_expired,
        )
        self.assertFalse(ok_e)
        self.assertEqual(msg_e, "ORDER_EXPIRED")
        self.assertTrue(row_e["is_expired"])
        self.assertEqual(row_e["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(row_e["reward_amount_minor"], 0)

    # -------------------------------------------------------------------------
    # CHECK 5: Confirm exact List Price earning rules remain unchanged
    # -------------------------------------------------------------------------
    def test_07_exact_list_price_earnings_unrounded(self):
        """Exact unrounded List Price is multiplied by 75 (GPC) and 60 (Coupon)."""
        # Test $1.01 GPC = ৳75.75
        bdt_gpc_101 = self.gpc_coupon_service.calculate_reward_bdt(Decimal("1.01"), category="GPC")
        self.assertEqual(bdt_gpc_101, Decimal("75.75"))

        # Test $1.01 Coupon = ৳60.60
        bdt_cpn_101 = self.gpc_coupon_service.calculate_reward_bdt(Decimal("1.01"), category="Coupon")
        self.assertEqual(bdt_cpn_101, Decimal("60.60"))

        # Test $1.99 GPC = ৳149.25
        bdt_gpc_199 = self.gpc_coupon_service.calculate_reward_bdt(Decimal("1.99"), category="GPC")
        self.assertEqual(bdt_gpc_199, Decimal("149.25"))

        # Test $1.99 Coupon = ৳119.40
        bdt_cpn_199 = self.gpc_coupon_service.calculate_reward_bdt(Decimal("1.99"), category="Coupon")
        self.assertEqual(bdt_cpn_199, Decimal("119.40"))

        # Test $2.99 GPC = ৳224.25
        bdt_gpc_299 = self.gpc_coupon_service.calculate_reward_bdt(Decimal("2.99"), category="GPC")
        self.assertEqual(bdt_gpc_299, Decimal("224.25"))

        # Test $2.99 Coupon = ৳179.40
        bdt_cpn_299 = self.gpc_coupon_service.calculate_reward_bdt(Decimal("2.99"), category="Coupon")
        self.assertEqual(bdt_cpn_299, Decimal("179.40"))


if __name__ == "__main__":
    unittest.main()
