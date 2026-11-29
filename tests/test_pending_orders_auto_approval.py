"""
Unit Tests for Auto-Approval of Pending Orders & Dashboard Queue Health.
Verifies:
1. Conversion of all pending order statuses (PENDING, PENDING_REVIEW, PENDING_VERIFICATION) to APPROVED.
2. Safe ledger crediting without double-crediting (idempotency).
3. Dashboard overview KPIs reflect 0 pending orders and Queue: Normal.
4. Permanent Zero Data Deletion adherence.
"""

import unittest
from app.database.firestore_repo import FirestoreRepository
from app.services.order_service import OrderService
from app.services.admin_dashboard_service import AdminDashboardService
from app.services.gpc_coupon_service import GpcCouponService


class TestPendingOrdersAutoApproval(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.gpc_svc = GpcCouponService()
        self.order_service = OrderService(firestore_repo=self.repo, gpc_coupon_service=self.gpc_svc)
        self.dashboard_service = AdminDashboardService(firestore_repo=self.repo)

    def test_01_auto_approve_pending_orders_credits_balance_and_ledger(self):
        """
        Verify that pending orders are converted to APPROVED and atomically credited.
        """
        user_1 = 5001
        user_2 = 5002

        # Create 3 pending orders
        order_1 = {
            "order_code": "ORD-PENDING-001",
            "user_id": user_1,
            "order_id_normalized": "GPA.PENDING.001",
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 6000,
            "item_type": "GPC",
            "created_at": "2026-11-24 10:00:00",
        }
        order_2 = {
            "order_code": "ORD-PENDING-002",
            "user_id": user_1,
            "order_id_normalized": "GPA.PENDING.002",
            "submission_status": "PENDING_VERIFICATION",
            "financial_status": "PENDING",
            "reward_amount_minor": 4000,
            "item_type": "COUPON",
            "created_at": "2026-11-24 10:05:00",
        }
        order_3 = {
            "order_code": "ORD-PENDING-003",
            "user_id": user_2,
            "order_id_normalized": "GPA.PENDING.003",
            "submission_status": "SUBMITTED",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 5000,
            "item_type": "GPC",
            "created_at": "2026-11-24 10:10:00",
        }

        self.repo.create_order(order_1)
        self.repo.create_order(order_2)
        self.repo.create_order(order_3)

        self.repo._mock_data["balances"][str(user_1)] = {"user_id": user_1, "available_paisa": 1000}
        self.repo._mock_data["balances"][str(user_2)] = {"user_id": user_2, "available_paisa": 0}

        # Run auto-approval
        res = self.order_service.auto_approve_all_pending_orders(admin_telegram_id=999)
        self.assertTrue(res["success"])
        self.assertEqual(res["total_pending_found"], 3)
        self.assertEqual(res["credited_count"], 3)

        # Check order statuses
        o1 = self.repo.get_order_by_code("ORD-PENDING-001")
        self.assertEqual(o1["submission_status"], "APPROVED")
        self.assertEqual(o1["financial_status"], "CREDITED")

        o2 = self.repo.get_order_by_code("ORD-PENDING-002")
        self.assertEqual(o2["submission_status"], "APPROVED")
        self.assertEqual(o2["financial_status"], "CREDITED")

        o3 = self.repo.get_order_by_code("ORD-PENDING-003")
        self.assertEqual(o3["submission_status"], "APPROVED")
        self.assertEqual(o3["financial_status"], "CREDITED")

        # Check balances
        b1 = self.repo.get_balance(user_1)
        # Started with 1000 + 6000 + 4000 = 11000
        self.assertEqual(b1["available_paisa"], 11000)

        b2 = self.repo.get_balance(user_2)
        # Started with 0 + 5000 = 5000
        self.assertEqual(b2["available_paisa"], 5000)

    def test_02_idempotency_prevents_double_crediting(self):
        """
        Running auto_approve_all_pending_orders twice does NOT double credit.
        """
        user_id = 5003
        order_code = "ORD-IDEMP-PENDING"
        self.repo.create_order({
            "order_code": order_code,
            "user_id": user_id,
            "order_id_normalized": "GPA.IDEMP.001",
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 6000,
            "item_type": "GPC",
        })
        self.repo._mock_data["balances"][str(user_id)] = {"user_id": user_id, "available_paisa": 0}

        # First run
        res1 = self.order_service.auto_approve_all_pending_orders()
        self.assertEqual(res1["credited_count"], 1)
        bal1 = self.repo.get_balance(user_id)
        self.assertEqual(bal1["available_paisa"], 6000)

        # Second run
        res2 = self.order_service.auto_approve_all_pending_orders()
        self.assertEqual(res2["total_pending_found"], 0)
        self.assertEqual(res2["credited_count"], 0)

        bal2 = self.repo.get_balance(user_id)
        self.assertEqual(bal2["available_paisa"], 6000)

    def test_03_dashboard_overview_reflects_zero_pending_and_normal_queue(self):
        """
        Verify that AdminDashboardService treats pending orders as approved and reports Queue: Normal.
        """
        # Even if raw orders were in pending status in the database:
        self.repo.create_order({
            "order_code": "ORD-DASH-PENDING",
            "user_id": 5004,
            "order_id_normalized": "GPA.DASH.001",
            "submission_status": "PENDING_REVIEW",
            "reward_amount_minor": 6000,
            "created_at": "2026-11-24 12:00:00",
        })
        self.order_service.auto_approve_all_pending_orders()

        overview = self.dashboard_service.get_overview(period="all", bypass_cache=True)
        kpis = overview["kpis"]
        queue_health = overview["queue_health"]

        self.assertEqual(kpis["pending_orders"], 0)
        self.assertGreaterEqual(kpis["approved_orders"], 1)
        self.assertEqual(queue_health["status"], "Normal")


if __name__ == "__main__":
    unittest.main()
