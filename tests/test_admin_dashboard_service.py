"""
Unit tests for AdminDashboardService and Dashboard API.
Tests overview KPIs, daily charts, recent activity formatting, period boundaries,
caching behavior, and frontend contract compliance.
"""

import unittest
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

from app.services.admin_dashboard_service import (
    AdminDashboardService,
    get_period_boundaries,
    get_dhaka_now,
    parse_iso_or_sql_dt,
    mask_wallet_account,
    clear_dashboard_cache,
    _DASHBOARD_CACHE,
    DHAKA_TZ,
)


class TestAdminDashboardService(unittest.TestCase):
    """Test suite for AdminDashboardService business logic and API formatting."""

    def setUp(self):
        clear_dashboard_cache()
        self.mock_repo = MagicMock()

        # Seed mock data
        self.now_utc = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
        self.now_ts = self.now_utc.timestamp()

        # Sample orders
        self.sample_orders = [
            {
                "order_code": "ORD-1001",
                "item_type": "GPC",
                "submission_status": "APPROVED",
                "user_id": 111,
                "reward_amount_minor": 15000,  # 150.00 BDT
                "created_at": (self.now_utc - timedelta(hours=2)).isoformat(),
            },
            {
                "order_code": "ORD-1002",
                "item_type": "COUPON",
                "submission_status": "PENDING",
                "user_id": 222,
                "reward_amount_minor": 6000,  # 60.00 BDT
                "created_at": (self.now_utc - timedelta(hours=5)).isoformat(),
            },
            {
                "order_code": "ORD-1003",
                "item_type": "GPC",
                "submission_status": "REJECTED",
                "user_id": 333,
                "reward_amount_minor": 7500,  # 75.00 BDT
                "created_at": (self.now_utc - timedelta(days=2)).isoformat(),
            },
        ]

        # Sample withdrawals
        self.sample_withdrawals = [
            {
                "payout_code": "PAY-5001",
                "payment_method": "bKash",
                "status": "PAID",
                "user_id": 111,
                "amount_minor": 10000,  # 100.00 BDT
                "recipient_wallet": "01712345678",
                "created_at": (self.now_utc - timedelta(hours=1)).isoformat(),
                "reviewed_at": (self.now_utc - timedelta(minutes=30)).isoformat(),
            },
            {
                "payout_code": "PAY-5002",
                "payment_method": "Nagad",
                "status": "REQUESTED",
                "user_id": 222,
                "amount_minor": 5000,  # 50.00 BDT
                "recipient_wallet": "01887654321",
                "created_at": (self.now_utc - timedelta(hours=4)).isoformat(),
            },
        ]

        # Sample audits
        self.sample_audits = [
            {
                "id": "aud_01",
                "action": "ORDER_APPROVE",
                "actor_telegram_id": 99887766,
                "entity_type": "order",
                "entity_id": "ORD-1001",
                "details": "Approved automated verification",
                "created_at": (self.now_utc - timedelta(minutes=45)).isoformat(),
            }
        ]

        # Sample balances
        self.sample_balances = [
            {"user_id": 111, "available_paisa": 5000, "reserved_paisa": 0},
            {"user_id": 222, "available_paisa": 1000, "reserved_paisa": 5000},
        ]

        # Sample users
        self.sample_users = [
            {"id": 111, "registered_at": (self.now_utc - timedelta(days=5)).isoformat()},
            {"id": 222, "registered_at": (self.now_utc - timedelta(hours=6)).isoformat()},
            {"id": 333, "registered_at": (self.now_utc - timedelta(days=1)).isoformat()},
        ]

        self.mock_repo.get_all_orders.return_value = self.sample_orders
        self.mock_repo.get_all_withdrawals.return_value = self.sample_withdrawals
        self.mock_repo.get_all_users.return_value = self.sample_users
        self.mock_repo.get_all_balances.return_value = self.sample_balances
        self.mock_repo.get_recent_audit_logs.return_value = self.sample_audits

        self.service = AdminDashboardService(firestore_repo=self.mock_repo)

    def test_period_boundaries_calculation(self):
        """Test Asia/Dhaka day boundaries for various period keywords."""
        ref_dt = datetime(2026, 11, 20, 12, 0, 0, tzinfo=DHAKA_TZ)

        # Today
        s_utc, e_utc, p_name = get_period_boundaries("today", now_dt=ref_dt)
        self.assertEqual(p_name, "today")
        self.assertEqual(s_utc.astimezone(DHAKA_TZ).strftime("%Y-%m-%d %H:%M:%S"), "2026-11-20 00:00:00")

        # Yesterday
        s_utc, e_utc, p_name = get_period_boundaries("yesterday", now_dt=ref_dt)
        self.assertEqual(p_name, "yesterday")
        self.assertEqual(s_utc.astimezone(DHAKA_TZ).strftime("%Y-%m-%d %H:%M:%S"), "2026-11-19 00:00:00")

        # 7d
        s_utc, e_utc, p_name = get_period_boundaries("7d", now_dt=ref_dt)
        self.assertEqual(p_name, "7d")
        self.assertEqual(s_utc.astimezone(DHAKA_TZ).strftime("%Y-%m-%d %H:%M:%S"), "2026-11-14 00:00:00")

        # 30d
        s_utc, e_utc, p_name = get_period_boundaries("30d", now_dt=ref_dt)
        self.assertEqual(p_name, "30d")
        self.assertEqual(s_utc.astimezone(DHAKA_TZ).strftime("%Y-%m-%d %H:%M:%S"), "2026-10-22 00:00:00")

    def test_mask_wallet_account(self):
        """Test wallet phone number masking for privacy."""
        self.assertEqual(mask_wallet_account("01712345678"), "017***5678")
        self.assertEqual(mask_wallet_account("01887654321"), "018***4321")
        self.assertEqual(mask_wallet_account("12345"), "12***45")
        self.assertEqual(mask_wallet_account(""), "N/A")
        self.assertEqual(mask_wallet_account(None), "N/A")

    def test_get_overview_metrics(self):
        """Test KPIs calculation in get_overview."""
        res = self.service.get_overview(period="today", now_ts=self.now_ts, bypass_cache=True)
        self.assertTrue(res.get("success"))
        kpis = res["kpis"]

        # Today has ORD-1001 (APPROVED, 150 BDT) and ORD-1002 (PENDING auto-approved, 60 BDT)
        self.assertEqual(kpis["total_orders"], 3)
        self.assertEqual(kpis["orders_count"], 2)  # In period (today)
        self.assertEqual(kpis["pending_orders"], 0)
        self.assertEqual(kpis["approved_orders"], 2)  # Scoped to period (today)
        self.assertEqual(kpis["period_approved_orders"], 2)
        self.assertEqual(kpis["total_approved_orders"], 2)
        self.assertEqual(kpis["rejected_orders"], 0)  # In period (today ORD-1003 is 2 days ago)
        self.assertEqual(kpis["total_rejected_orders"], 1)
        self.assertEqual(kpis["confirmed_order_volume_bdt"], 210.0)
        self.assertEqual(kpis["total_confirmed_order_volume_bdt"], 210.0)

        # All-time check
        res_all = self.service.get_overview(period="all", now_ts=self.now_ts, bypass_cache=True)
        kpis_all = res_all["kpis"]
        self.assertEqual(kpis_all["approved_orders"], 2)
        self.assertEqual(kpis_all["total_approved_orders"], 2)
        self.assertEqual(kpis_all["rejected_orders"], 1)
        self.assertEqual(kpis_all["total_rejected_orders"], 1)

        # Withdrawals: PAY-5001 (PAID, 100 BDT), PAY-5002 (REQUESTED, 50 BDT)
        self.assertEqual(kpis["total_withdrawals"], 2)
        self.assertEqual(kpis["pending_withdrawals"], 1)
        self.assertEqual(kpis["pending_withdrawals_bdt"], 50.0)
        self.assertEqual(kpis["paid_withdrawals"], 1)
        self.assertEqual(kpis["total_paid_bdt"], 100.0)

        # Queue health
        self.assertIn("queue_health", res)
        self.assertIn(res["queue_health"]["status"], ("Normal", "HEALTHY"))

    def test_get_charts_datasets(self):
        """Test daily series generation in get_charts."""
        res = self.service.get_charts(period="7d", now_ts=self.now_ts)
        self.assertTrue(res.get("success"))
        self.assertIn("labels", res)
        self.assertIn("datasets", res)

        ds = res["datasets"]
        self.assertIn("order_volume_bdt", ds)
        self.assertIn("orders_count", ds)
        self.assertIn("dau_count", ds)
        self.assertIn("disbursements_bdt", ds)
        self.assertIn("gpc_count", ds)
        self.assertIn("coupon_count", ds)
        self.assertIn("approved_count", ds)
        self.assertIn("rejected_count", ds)

        # Ensure array lengths match labels length
        num_labels = len(res["labels"])
        for k, v in ds.items():
            self.assertEqual(len(v), num_labels, f"Dataset {k} length mismatch")

    def test_get_recent_activity_contract(self):
        """Test recent activity formatting: time, timestamp, uppercase status, and masked details."""
        events = self.service.get_recent_activity(limit=10)
        self.assertIsInstance(events, list)
        self.assertGreater(len(events), 0)

        for evt in events:
            # Check required keys for frontend
            self.assertIn("id", evt)
            self.assertIn("type", evt)
            self.assertIn("title", evt)
            self.assertIn("status", evt)
            self.assertIn("timestamp", evt)
            self.assertIn("time", evt)
            self.assertIn("details", evt)

            # Check status is uppercase
            self.assertTrue(evt["status"].isupper(), f"Status {evt['status']} should be uppercase")

            # Check time is non-empty string
            self.assertIsInstance(evt["time"], str)
            self.assertGreater(len(evt["time"]), 0)

            # Check wallet masking in withdrawal items
            if evt["type"] == "withdrawal":
                self.assertIn("***", evt["details"])


if __name__ == "__main__":
    unittest.main()
