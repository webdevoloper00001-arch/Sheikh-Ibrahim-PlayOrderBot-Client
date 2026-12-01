"""
Comprehensive Unit & Integration Tests for:
1. Financial Ledger Removal from Admin Panel UI & Routing (`Sidebar.jsx` & `App.jsx`) while
   preserving backend ledger persistence and keeping `web/src/api/client.js` 100% untouched.
2. Admin Portfolio Module (`PortfolioService`, `GET /api/admin/portfolio`, `AdminPortfolioPage.jsx`):
   - Exact integer paisa (`1 BDT = 100 paisa`) GPC & Coupon count and volume aggregations
     with refunded/reversed amounts accurately separated.
   - Paid/disbursed BDT (`PAID`), pending payout obligations, user wallet balances, unrecovered
     recovery balances, and net balance standing.
   - Payment method breakdown (`bKash`, `Nagad`, `Rocket`, `Upay`, `CellFin`, `Bank`, `Binance`).
   - Period filters (`today`, `7d`, `this_month`, `monthly`, and `custom` `start_date`..`end_date`)
     returning `daily_rows` and `monthly_rows`, plus CSV export.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
import sys
import types
import unittest
from typing import Any, Dict, Optional, Tuple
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
from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
from app.services.audit_service import AuditService
from app.services.ledger_service import LedgerService
from app.services.portfolio_service import PortfolioService

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0"


def _read(rel_path: str) -> str:
    with open(os.path.join(PROJECT_ROOT, rel_path), "r", encoding="utf-8") as fh:
        return fh.read()


class TestFinancialLedgerRemovalAndPortfolioUI(unittest.TestCase):
    def test_01_financial_ledger_removed_from_sidebar_and_app_routing(self):
        sidebar = _read("web/src/components/layout/Sidebar.jsx")
        app_src = _read("web/src/App.jsx")

        self.assertNotIn("Financial Ledger", sidebar)
        self.assertNotIn("id: 'ledger'", sidebar)
        self.assertNotIn("case 'ledger':", app_src)
        self.assertNotIn("<LedgerPage", app_src)

        # Admin Portfolio added cleanly
        self.assertIn("{ id: 'portfolio', name: 'Admin Portfolio'", sidebar)
        self.assertIn("case 'portfolio':", app_src)
        self.assertIn("<AdminPortfolioPage />", app_src)

    def test_02_admin_portfolio_page_controls_and_client_js_untouched(self):
        page_src = _read("web/src/pages/AdminPortfolioPage.jsx")
        for expected in (
            "Admin Portfolio",
            "Today",
            "7 Days",
            "This Month",
            "Monthly",
            "Custom Date Range",
            "Export CSV",
            "GPC Reward Volume",
            "Coupon Reward Volume",
            "Total Paid (Disbursed)",
            "Pending Payouts",
            "Net Balance Standing",
            "Payment Method Breakdown",
            "Day-Wise",
            "Month-by-Month",
            "/api/admin/portfolio",
        ):
            self.assertIn(expected, page_src, f"Missing '{expected}' in AdminPortfolioPage.jsx")

        with open(os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js"), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_CLIENT_JS_SHA256)


class TestAdminPortfolioBackendAnalytics(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = FirestoreRepository(use_mock=True)
        # Seed deterministic orders across Nov 2026 and Dec 2026 (BST)
        self.repo._mock_data["orders"] = {
            "ORD-GPC-1": {
                "id": "ORD-GPC-1",
                "order_code": "ORD-GPC-1",
                "user_id": 5001,
                "item_type": "GPC",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 7000,  # 70.00 BDT
                "created_at": "2026-12-01T06:00:00Z",  # 2026-12-01 12:00 BST
            },
            "ORD-GPC-2": {
                "id": "ORD-GPC-2",
                "order_code": "ORD-GPC-2",
                "user_id": 5001,
                "item_type": "GPC",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 8500,  # 85.00 BDT
                "created_at": "2026-11-28T06:00:00Z",  # 2026-11-28 12:00 BST (in 7d, in Nov)
            },
            "ORD-GPC-REF": {
                "id": "ORD-GPC-REF",
                "order_code": "ORD-GPC-REF",
                "user_id": 5002,
                "item_type": "GPC",
                "submission_status": "REFUNDED",
                "financial_status": "REVERSED",
                "is_refunded": True,
                "reward_amount_minor": 7000,
                "reversed_paisa": 7000,  # 70.00 BDT refunded
                "created_at": "2026-12-01T07:00:00Z",
            },
            "ORD-CPN-1": {
                "id": "ORD-CPN-1",
                "order_code": "ORD-CPN-1",
                "user_id": 5002,
                "item_type": "COUPON",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 6000,  # 60.00 BDT
                "created_at": "2026-12-01T08:00:00Z",
            },
            "ORD-REJ-1": {
                "id": "ORD-REJ-1",
                "order_code": "ORD-REJ-1",
                "user_id": 5003,
                "item_type": "GPC",
                "submission_status": "REJECTED",
                "financial_status": "NOT_ELIGIBLE",
                "reward_amount_minor": 0,
                "created_at": "2026-12-01T08:30:00Z",
            },
        }

        self.repo._mock_data["withdrawals"] = {
            "PAY-BK-1": {
                "id": "PAY-BK-1",
                "payout_code": "PAY-BK-1",
                "user_id": 5001,
                "payment_method": "bKash",
                "amount_minor": 10000,  # 100.00 BDT PAID
                "status": "PAID",
                "created_at": "2026-12-01T09:00:00Z",
                "paid_at": "2026-12-01T09:10:00Z",
            },
            "PAY-RK-1": {
                "id": "PAY-RK-1",
                "payout_code": "PAY-RK-1",
                "user_id": 5001,
                "payment_method": "Rocket",
                "amount_minor": 5000,  # 50.00 BDT PAID
                "status": "PAID",
                "created_at": "2026-12-01T09:20:00Z",
                "paid_at": "2026-12-01T09:25:00Z",
            },
            "PAY-UP-1": {
                "id": "PAY-UP-1",
                "payout_code": "PAY-UP-1",
                "user_id": 5002,
                "payment_method": "Upay",
                "amount_minor": 5000,  # 50.00 BDT PAID in Nov
                "status": "PAID",
                "created_at": "2026-11-29T09:00:00Z",
                "paid_at": "2026-11-29T09:15:00Z",
            },
            "PAY-NG-PEND": {
                "id": "PAY-NG-PEND",
                "payout_code": "PAY-NG-PEND",
                "user_id": 5002,
                "payment_method": "Nagad",
                "amount_minor": 6000,  # 60.00 BDT PENDING
                "status": "REQUESTED",
                "created_at": "2026-12-01T09:30:00Z",
            },
        }

        self.repo._mock_data["balances"] = {
            "5001": {"available_paisa": 12000, "outstanding_recovery_paisa": 0},
            "5002": {"available_paisa": 3000, "outstanding_recovery_paisa": 2000},
        }

        self.audit_svc = AuditService(firestore_repo=self.repo)
        self.ledger_svc = LedgerService(firestore_repo=self.repo)
        self.session_mgr = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_reg = NonceRegistry()
        self.admin_id = 889900
        self.token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"user_id": self.admin_id, "username": "portfolio_admin", "role": "super_admin"},
            password_verified=True,
        )
        self.fixed_now = datetime(2026, 12, 1, 11, 0, 0, tzinfo=timezone.utc)

    def _call(self, path: str) -> Tuple[int, Dict[str, str], bytes]:
        headers = {
            "host": "playorderbot-83v8.onrender.com",
            "authorization": f"Bearer {self.token}",
        }
        return handle_admin_api_request(
            method="GET",
            path=path,
            headers=headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            nonce_registry=self.nonce_reg,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            ledger_service=self.ledger_svc,
            audit_service=self.audit_svc,
        )

    def test_01_portfolio_service_exact_paisa_period_and_method_aggregations(self):
        svc = PortfolioService(firestore_repo=self.repo)

        # 1. Today (2026-12-01 BST): ORD-GPC-1 (7000), ORD-CPN-1 (6000), ORD-GPC-REF (7000 refunded)
        #    Paid today: bKash (10000) + Rocket (5000) = 15000 paisa; Pending: Nagad (6000)
        res_today = svc.get_portfolio(period="today", now_utc=self.fixed_now)
        s = res_today["summary"]
        self.assertEqual(s["gpc_count"], 1)
        self.assertEqual(s["gpc_reward_paisa"], 7000)
        self.assertEqual(s["gpc_reward_bdt"], "70.00")
        self.assertEqual(s["gpc_refunded_count"], 1)
        self.assertEqual(s["gpc_refunded_paisa"], 7000)
        self.assertEqual(s["coupon_count"], 1)
        self.assertEqual(s["coupon_reward_paisa"], 6000)
        self.assertEqual(s["total_items_count"], 2)
        self.assertEqual(s["total_reward_paisa"], 13000)
        self.assertEqual(s["total_refunded_paisa"], 7000)
        self.assertEqual(s["rejected_orders_count"], 1)

        self.assertEqual(s["paid_count"], 2)
        self.assertEqual(s["paid_paisa"], 15000)
        self.assertEqual(s["paid_bdt"], "150.00")
        self.assertEqual(s["lifetime_paid_paisa"], 20000)  # includes Nov Upay 5000
        self.assertEqual(s["pending_payout_paisa"], 6000)
        self.assertEqual(s["available_user_balance_paisa"], 15000)
        self.assertEqual(s["outstanding_recovery_paisa"], 2000)
        # net_standing = (15000 + 6000) - 2000 = 19000 paisa
        self.assertEqual(s["net_standing_paisa"], 19000)
        self.assertEqual(s["net_standing_bdt"], "190.00")

        by_m = res_today["by_method"]
        self.assertEqual(by_m["bkash"]["paid_paisa"], 10000)
        self.assertEqual(by_m["rocket"]["paid_paisa"], 5000)
        self.assertEqual(by_m["nagad"]["pending_paisa"], 6000)

        # 2. Last 7 Days (2026-11-25 to 2026-12-01): includes ORD-GPC-2 (8500) & PAY-UP-1 (5000)
        res_7d = svc.get_portfolio(period="7d", now_utc=self.fixed_now)
        self.assertEqual(len(res_7d["daily_rows"]), 7)
        self.assertEqual(res_7d["summary"]["gpc_count"], 2)
        self.assertEqual(res_7d["summary"]["gpc_reward_paisa"], 15500)
        self.assertEqual(res_7d["summary"]["paid_paisa"], 20000)
        self.assertEqual(res_7d["by_method"]["upay"]["paid_paisa"], 5000)

        # 3. Monthly (12-month history): check both 2026-11 and 2026-12 buckets exist
        res_monthly = svc.get_portfolio(period="monthly", now_utc=self.fixed_now)
        m_map = {r["key"]: r for r in res_monthly["monthly_rows"]}
        self.assertIn("2026-11", m_map)
        self.assertIn("2026-12", m_map)
        self.assertEqual(m_map["2026-11"]["gpc_paisa"], 8500)
        self.assertEqual(m_map["2026-11"]["paid_paisa"], 5000)
        self.assertEqual(m_map["2026-12"]["net_reward_paisa"], 13000)
        self.assertEqual(m_map["2026-12"]["paid_paisa"], 15000)

        # 4. Custom Date Range (only Nov 2026: 2026-11-01 to 2026-11-30)
        res_custom = svc.get_portfolio(
            period="custom",
            start_date="2026-11-01",
            end_date="2026-11-30",
            now_utc=self.fixed_now,
        )
        self.assertEqual(res_custom["summary"]["gpc_reward_paisa"], 8500)
        self.assertEqual(res_custom["summary"]["coupon_reward_paisa"], 0)
        self.assertEqual(res_custom["summary"]["paid_paisa"], 5000)

    def test_02_admin_api_portfolio_json_csv_and_backend_ledger_preserved(self):
        # JSON endpoint
        st, _, body = self._call("/api/admin/portfolio?period=all")
        self.assertEqual(st, 200)
        parsed = json.loads(body.decode("utf-8"))
        self.assertTrue(parsed.get("success"))
        self.assertEqual(parsed["summary"]["total_reward_paisa"], 21500)
        self.assertEqual(parsed["summary"]["paid_paisa"], 20000)

        # CSV export endpoint
        st_csv, hdrs_csv, csv_bytes = self._call("/api/admin/portfolio?period=all&format=csv")
        self.assertEqual(st_csv, 200)
        self.assertIn("text/csv", hdrs_csv.get("Content-Type", ""))
        csv_text = csv_bytes.decode("utf-8")
        self.assertIn("Admin Portfolio Statement", csv_text)
        self.assertIn("Rocket", csv_text)
        self.assertIn("Upay", csv_text)

        # Backend ledger API & persistence remain intact (Zero Data Deletion Policy)
        st_led, _, led_bytes = self._call("/api/admin/ledger")
        self.assertEqual(st_led, 200)
        led_json = json.loads(led_bytes.decode("utf-8"))
        self.assertTrue(led_json.get("ok") or led_json.get("success"))


if __name__ == "__main__":
    unittest.main()
