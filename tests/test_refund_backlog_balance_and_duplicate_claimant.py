import unittest
from decimal import Decimal
from typing import Any, Dict

from app.database.sqlite_repo import SQLiteRepository
from app.services.order_service import OrderService
from app.services.order_summary_service import generate_order_summary
from app.services.user_service import UserService


class RefundBacklogBalanceAndDuplicateClaimantTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_data: Dict[str, Any] = {
            "users": {
                "101": {
                    "id": 101,
                    "telegram_id": 101,
                    "username": "sheikhibrahim",
                    "first_name": "Sheikh",
                    "custom_rate_enabled": True,
                    "custom_rate_bdt": 70.0,
                },
                "102": {
                    "id": 102,
                    "telegram_id": 102,
                    "username": "original_claimant",
                    "first_name": "Original",
                },
            },
            "orders": {
                "ORD-HIST-01": {
                    "id": 1,
                    "order_code": "ORD-HIST-01",
                    "order_id": "GPA.1111-2222-3333-44444",
                    "order_id_normalized": "GPA.1111-2222-3333-44444",
                    "user_id": 102,
                    "telegram_id": 102,
                    "submission_status": "APPROVED",
                    "financial_status": "CREDITED",
                    "item_type": "Coupon",
                    "reward_amount_minor": 29400,
                    "list_price": 4.20,
                    "is_refunded": False,
                },
                "ORD-TO-REFUND": {
                    "id": 2,
                    "order_code": "ORD-TO-REFUND",
                    "order_id": "GPA.5555-6666-7777-88888",
                    "order_id_normalized": "GPA.5555-6666-7777-88888",
                    "user_id": 101,
                    "telegram_id": 101,
                    "submission_status": "APPROVED",
                    "financial_status": "CREDITED",
                    "item_type": "Coupon",
                    "reward_amount_minor": 29400,
                    "list_price": 4.20,
                    "is_refunded": False,
                },
            },
            "balances": {
                "101": {
                    "user_id": 101,
                    "telegram_id": 101,
                    "available_paisa": 29400,
                    "reserved_paisa": 0,
                    "outstanding_recovery_paisa": 0,
                    "refunded_balance_paisa": 0,
                    "available_coupon": 4.20,
                    "refunded_coupon": 0.0,
                    "available_gpc": 0.0,
                    "refunded_gpc": 0.0,
                },
                "102": {
                    "user_id": 102,
                    "telegram_id": 102,
                    "available_paisa": 50000,
                    "reserved_paisa": 0,
                    "outstanding_recovery_paisa": 0,
                    "refunded_balance_paisa": 0,
                    "available_coupon": 5.0,
                    "refunded_coupon": 0.0,
                    "available_gpc": 0.0,
                    "refunded_gpc": 0.0,
                },
            },
            "disputes": {},
            "ledger_transactions": {},
        }
        self.repo = SQLiteRepository(use_mock=True)
        self.repo._mock_data = self.mock_data
        self.user_service = UserService(firestore_repo=self.repo)
        self.order_service = OrderService(firestore_repo=self.repo)

    def test_instant_refund_deduction_from_user_balance(self):
        """Refund immediately deducts reward amount from available_paisa and updates product balance."""
        init_bal = self.repo.get_user_balance(101)
        self.assertEqual(init_bal["available_paisa"], 29400)

        ok, msg = self.repo.atomic_refund_order(
            order_code="ORD-TO-REFUND",
            admin_telegram_id=999,
            review_note="Google Play refund detected",
            refund_source="RTDN",
        )
        self.assertTrue(ok, f"atomic_refund_order failed: {msg}")

        # Verify immediate balance deduction
        post_bal = self.repo.get_user_balance(101)
        self.assertEqual(post_bal["available_paisa"], 0, "available_paisa must be 0 after deducting 29400 paisa")
        self.assertEqual(post_bal["refunded_balance_paisa"], 29400)
        self.assertEqual(float(post_bal["available_coupon"]), 0.0)
        self.assertEqual(float(post_bal["refunded_coupon"]), 4.20)

    def test_open_disputes_does_not_pull_historical_refunds(self):
        """Listing OPEN disputes must NOT return refunded orders with status REVERSED/REFUNDED."""
        # Refund one order
        self.repo.atomic_refund_order("ORD-TO-REFUND", admin_telegram_id=999)

        # Query OPEN disputes
        open_disputes, open_total = self.repo.list_disputes_paginated(status="OPEN")
        self.assertEqual(open_total, 0, "No open disputes should exist")
        self.assertEqual(len(open_disputes), 0)

        # Query REVERSED/REFUNDED
        ref_disputes, ref_total = self.repo.list_disputes_paginated(status="REVERSED")
        self.assertGreaterEqual(ref_total, 1)

    def test_order_summary_uses_user_balance_or_custom_rate(self):
        """Order verification summary shows 294 BDT when coupon 4.20 is at user rate 70 BDT."""
        order_data = {
            "order_id": "GPA.9999-8888-7777-66666",
            "order_id_normalized": "GPA.9999-8888-7777-66666",
            "user_id": 101,
            "item_type": "Coupon",
            "rounded_amount": 4.20,
            "currency": "USD",
            "submission_status": "APPROVED",
        }
        user_balance = {
            "available_paisa": 29400,
            "available_coupon": 4.20,
            "available_gpc": 0.0,
        }
        msg = generate_order_summary(
            order_data,
            order_id="GPA.9999-8888-7777-66666",
            status="APPROVED",
            is_credit_successful=True,
            user_balance=user_balance,
            repo=self.repo,
        )
        self.assertIn("Total: 294 BDT", msg, f"Summary message must show 294 BDT, got: {msg}")
        self.assertNotIn("252 BDT", msg, "Old hardcoded 60 rate (252 BDT) must not be displayed")

    def test_duplicate_order_displays_claimant_username(self):
        """Duplicate order message surfaces the original submitter's @username instead of raw numeric ID."""
        dup_order = self.repo.check_duplicate_order_id("GPA.1111-2222-3333-44444")
        self.assertIsNotNone(dup_order)
        claimant = self.order_service._resolve_claimant_username(dup_order)
        self.assertEqual(claimant, "@original_claimant", "Claimant must be @original_claimant")

    def test_auto_only_order_processing_bypasses_pending_review_queue(self):
        """Order missing total_price is auto-filled from list_price and approved directly (no PENDING_REVIEW queue)."""
        from unittest.mock import MagicMock
        from app.services.google_play_service import VerificationResult, VerificationStatus

        mock_gps = MagicMock()
        mock_gps.has_credentials.return_value = True
        mock_gps.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            message="Verified",
            order_id="GPA.7777-8888-9999-00001",
            purchase_time_millis="1795959530000",
            package_name="com.test.app",
            product_id="test_sku",
            list_price=Decimal("2.50"),
            total_price=None,  # Missing total price from Google Play
            currency="USD",
        )
        self.order_service.google_play_service = mock_gps

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=101,
            raw_order_id="GPA.7777-8888-9999-00001",
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED", "Status tag must be VERIFIED, not MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "APPROVED", "Order must be APPROVED without PENDING_REVIEW queue")
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["item_type"], "GPC")
        self.assertEqual(order["total_price"], 2.50)
        self.assertEqual(order["reward_amount_minor"], 17500)  # 2.50 * 70 (user's custom rate) = 175 BDT = 17500 paisa


if __name__ == "__main__":
    unittest.main()
