"""
Unit tests for ReportingService custom fixes:
- Asia/Dhaka preset date resolution
- Integer paisa extraction from BDT and paisa fields
- Executive summary cross-tab merging
- Period labels in CSV/PDF exports
"""
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from app.services.reporting_service import ReportingService, BD_TZ, parse_iso_or_sql_dt


class TestReportingServiceCustom(unittest.TestCase):
    def setUp(self):
        self.rep = ReportingService()

    def test_preset_date_ranges(self):
        s_dt, e_dt = self.rep.resolve_date_range(preset="today")
        self.assertEqual(s_dt.tzinfo, BD_TZ)
        self.assertEqual(e_dt.tzinfo, BD_TZ)
        self.assertEqual(s_dt.hour, 0)
        self.assertEqual(s_dt.minute, 0)
        self.assertEqual(e_dt.hour, 23)
        self.assertEqual(e_dt.minute, 59)

        s_yest, e_yest = self.rep.resolve_date_range(preset="yesterday")
        self.assertEqual(s_yest.tzinfo, BD_TZ)
        self.assertEqual(e_yest.tzinfo, BD_TZ)
        self.assertTrue(s_yest < s_dt)

    def test_paisa_extractions(self):
        ord1 = {"reward_amount_bdt": 160.80}
        ord2 = {"reward_amount_minor": 8000}
        ord3 = {"reward_amount_paisa": 6060}
        ord4 = {"amount_bdt": "50.25"}
        ord5 = {"reward_amount": "120.00"}

        self.assertEqual(self.rep._extract_order_reward_paisa(ord1), 16080)
        self.assertEqual(self.rep._extract_order_reward_paisa(ord2), 8000)
        self.assertEqual(self.rep._extract_order_reward_paisa(ord3), 6060)
        self.assertEqual(self.rep._extract_order_reward_paisa(ord4), 5025)
        self.assertEqual(self.rep._extract_order_reward_paisa(ord5), 12000)

        w1 = {"amount_paisa": 50000}
        w2 = {"amount_bdt": 350.50}
        w3 = {"amount": 100.00}
        self.assertEqual(self.rep._extract_withdrawal_paisa(w1), 50000)
        self.assertEqual(self.rep._extract_withdrawal_paisa(w2), 35050)
        self.assertEqual(self.rep._extract_withdrawal_paisa(w3), 10000)

    def test_generate_report_and_exec_summary(self):
        class MockRepo:
            def list_all_orders(self):
                return [
                    {
                        "order_code": "ORD-1",
                        "submission_status": "APPROVED",
                        "reward_amount_bdt": 160.80,
                        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                    },
                    {
                        "order_code": "ORD-OLD",
                        "submission_status": "APPROVED",
                        "reward_amount_bdt": 500.00,
                        "created_at": "2025-01-01 10:00:00",
                    },
                ]

            def list_all_withdrawals(self):
                return [
                    {
                        "payout_code": "W-1",
                        "status": "PAID",
                        "amount_bdt": 200.00,
                        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                    },
                ]

            def get_all_users(self):
                return [
                    {
                        "id": 1,
                        "account_status": "ACTIVE",
                        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                    }
                ]

        self.rep.repo = MockRepo()
        self.rep.clear_cache()

        res_today = self.rep.generate_report("daily_summary", preset="today")
        summary = res_today["summary"]
        self.assertEqual(summary["total_orders"], 1)
        self.assertEqual(summary["approved_orders"], 1)
        self.assertEqual(summary["total_reward_bdt"], "160.80")
        self.assertEqual(summary["total_withdrawals"], 1)
        self.assertEqual(summary["total_payout_bdt"], "200.00")

        # Sub-category should also have executive summary merged
        res_perf = self.rep.generate_report("order_performance", preset="today")
        self.assertIn("total_orders", res_perf["summary"])
        self.assertIn("total_reward_bdt", res_perf["summary"])
        self.assertEqual(res_perf["summary"]["total_orders"], 1)
        self.assertEqual(res_perf["summary"]["total_reward_bdt"], "160.80")

        # Exports
        csv_out = self.rep.export_csv("daily_summary", preset="today")
        self.assertIn("Period:", csv_out)
        self.assertIn("Total Orders", csv_out)


if __name__ == "__main__":
    unittest.main()
