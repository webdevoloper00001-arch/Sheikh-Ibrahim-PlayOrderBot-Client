"""
Comprehensive Unit & Integration Tests for:
1. Financial Ledger Removal from Admin Panel UI & Routing (`Sidebar.jsx` & `App.jsx`) while
   preserving backend ledger persistence and keeping `web/src/api/client.js` 100% untouched.
2. Admin Portfolio Module (`PortfolioService`, `GET /api/admin/portfolio`, `AdminPortfolioPage.jsx`):
   - Exact USD listed price (`1 USD = 100 cents`) GPC & Coupon count and volume aggregations
     (`list_price`, `listed_price_usd`, `usd_price`, `price_usd`, catalog fallback, and safe
     missing/zero fallback) with refunded/reversed USD amounts accurately separated.
   - Paid/disbursed BDT (`PAID`, `1 BDT = 100 paisa`), pending payout obligations, user wallet
     balances, unrecovered recovery balances, and net balance standing.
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
from typing import Dict, Tuple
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
from app.services.portfolio_service import PortfolioService, extract_order_listed_usd_cents

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "DE6EB792114AF763C5BC682955E0DB1A471E8A511C1CD6988678143B996D1CB4"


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

        self.assertIn("{ id: 'portfolio', name: 'Admin Portfolio'", sidebar)
        self.assertIn("case 'portfolio':", app_src)
        self.assertIn("<AdminPortfolioPage />", app_src)

    def test_02_admin_portfolio_page_usd_and_bdt_controls_and_client_js_untouched(self):
        page_src = _read("web/src/pages/AdminPortfolioPage.jsx")
        for expected in (
            "Admin Portfolio",
            "Today",
            "7 Days",
            "This Month",
            "Monthly",
            "Custom Date Range",
            "Export CSV",
            "Export PDF",
            "/api/admin/portfolio/export-pdf",
            "GPC Listed Volume (USD)",
            "Coupon Listed Volume (USD)",
            "Combined Net Volume (USD)",
            "${summary.gpc_usd",
            "${summary.coupon_usd",
            "${summary.total_usd",
            "Total Paid (Disbursed)",
            "৳{summary.paid_bdt",
            "Pending Payouts",
            "Net Balance Standing",
            "Payment Method Breakdown",
            "GPC (USD)",
            "Coupon (USD)",
            "Net Listed (USD)",
            "Day-Wise",
            "Month-by-Month",
            "/api/admin/portfolio",
        ):
            self.assertIn(expected, page_src, f"Missing '{expected}' in AdminPortfolioPage.jsx")

        # Ensure old BDT reward labels for GPC/Coupon are no longer present
        self.assertNotIn("GPC Reward Volume", page_src)
        self.assertNotIn("Coupon Reward Volume", page_src)
        self.assertNotIn("৳{summary.gpc_reward_bdt", page_src)

        with open(os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js"), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_CLIENT_JS_SHA256)


class TestAdminPortfolioBackendUsdAndBdtAnalytics(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = FirestoreRepository(use_mock=True)
        # Pricing catalog fallback for orders referencing SKU only
        self.repo._mock_data["pricing_catalog"] = {
            "sku_pack_10": {"listed_price_usd": "9.99"},
        }
        # Seed deterministic orders across Nov 2026 and Dec 2026 (BST)
        # Note: orders deliberately carry BOTH USD listed price AND BDT reward_amount_minor
        # to prove PortfolioService aggregates USD listed price (NOT BDT reward paisa!).
        self.repo._mock_data["orders"] = {
            "ORD-GPC-BEFORE-CUTOFF": {
                "id": "ORD-GPC-BEFORE-CUTOFF",
                "order_code": "ORD-GPC-BEFORE-CUTOFF",
                "user_id": 5001,
                "item_type": "GPC",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "list_price": 19.99,  # MUST BE EXCLUDED: 2026-12-02 13:59:59 BST (< 2026-12-02 14:00:00 BST)
                "reward_amount_minor": 140000,
                "purchase_date": "2026-12-02T07:59:59Z",  # 2026-12-02 13:59:59 BST
                "created_at": "2026-12-02T08:00:00Z",
            },
            "ORD-GPC-1": {
                "id": "ORD-GPC-1",
                "order_code": "ORD-GPC-1",
                "user_id": 5001,
                "item_type": "GPC",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "list_price": 4.99,          # $4.99 USD listed price (499 cents) — EXACTLY 2026-12-02 14:00:00 BST!
                "reward_amount_minor": 35000,
                "purchase_date": "2026-12-02T08:00:00Z",  # 2026-12-02 14:00:00 BST (at cutoff -> COUNTED)
                "created_at": "2026-12-02T08:00:00Z",
            },
            "ORD-GPC-2": {
                "id": "ORD-GPC-2",
                "order_code": "ORD-GPC-2",
                "user_id": 5001,
                "item_type": "GPC",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "product_id": "sku_pack_10",  # $9.99 USD via pricing_catalog fallback (999 cents)
                "reward_amount_minor": 70000,
                "purchase_date": "2026-12-03T03:00:00Z",  # 2026-12-03 09:00:00 BST (next day morning -> COUNTED!)
                "created_at": "2026-12-03T03:05:00Z",
            },
            "ORD-GPC-REF": {
                "id": "ORD-GPC-REF",
                "order_code": "ORD-GPC-REF",
                "user_id": 5002,
                "item_type": "GPC",
                "submission_status": "REFUNDED",
                "financial_status": "REVERSED",
                "is_refunded": True,
                "listed_price_usd": "$1.99",  # $1.99 USD refunded (199 cents)
                "reward_amount_minor": 14000,
                "reversed_paisa": 14000,
                "purchase_date": "2026-12-02T08:30:00Z",  # 2026-12-02 14:30:00 BST -> COUNTED
                "created_at": "2026-12-02T08:30:00Z",
            },
            "ORD-CPN-1": {
                "id": "ORD-CPN-1",
                "order_code": "ORD-CPN-1",
                "user_id": 5002,
                "item_type": "COUPON",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "usd_price": "2.50",         # $2.50 USD listed price (250 cents)
                "reward_amount_minor": 15000,
                "created_at": "2026-12-02T09:00:00Z",  # 2026-12-02 15:00:00 BST -> COUNTED
            },
            "ORD-CPN-MISSING-USD": {
                "id": "ORD-CPN-MISSING-USD",
                "order_code": "ORD-CPN-MISSING-USD",
                "user_id": 5002,
                "item_type": "COUPON",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                # Missing USD price fields -> must safely contribute $0.00 (0 cents) without crashing
                "reward_amount_minor": 6000,
                "created_at": "2026-12-02T09:15:00Z",  # 2026-12-02 15:15:00 BST -> COUNTED
            },
            "ORD-REJ-1": {
                "id": "ORD-REJ-1",
                "order_code": "ORD-REJ-1",
                "user_id": 5003,
                "item_type": "GPC",
                "submission_status": "REJECTED",
                "financial_status": "NOT_ELIGIBLE",
                "price_usd": 50.00,  # Rejected -> must NOT count in active or refunded USD volume
                "created_at": "2026-12-02T09:30:00Z",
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
                "created_at": "2026-12-02T09:00:00Z",
                "paid_at": "2026-12-02T09:10:00Z",
            },
            "PAY-RK-1": {
                "id": "PAY-RK-1",
                "payout_code": "PAY-RK-1",
                "user_id": 5001,
                "payment_method": "Rocket",
                "amount_minor": 5000,  # 50.00 BDT PAID
                "status": "PAID",
                "created_at": "2026-12-02T09:20:00Z",
                "paid_at": "2026-12-02T09:25:00Z",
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
                "created_at": "2026-12-02T09:30:00Z",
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
        self.fixed_now = datetime(2026, 12, 2, 11, 0, 0, tzinfo=timezone.utc)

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

    def test_01_usd_extractor_handles_all_field_variants_and_missing_values_safely(self):
        self.assertEqual(extract_order_listed_usd_cents({"listed_price_usd": 4.99}), 499)
        self.assertEqual(extract_order_listed_usd_cents({"list_price": "0.99"}), 99)
        self.assertEqual(extract_order_listed_usd_cents({"usd_price": "$12.50"}), 1250)
        self.assertEqual(extract_order_listed_usd_cents({"price_usd": "5 USD"}), 500)
        self.assertEqual(extract_order_listed_usd_cents({"listed_price_usd": 0}), 0)
        self.assertEqual(extract_order_listed_usd_cents({"listed_price_usd": None, "invalid": "abc"}), 0)
        self.assertEqual(extract_order_listed_usd_cents({}), 0)

    def test_02_portfolio_service_usd_listed_volume_and_bdt_payout_aggregations(self):
        svc = PortfolioService(firestore_repo=self.repo)

        # 1. Today (2026-12-01 BST):
        #    GPC active: ORD-GPC-1 ($4.99 = 499 cents, count=1)
        #    GPC refunded: ORD-GPC-REF ($1.99 = 199 cents, count=1)
        #    Coupon active: ORD-CPN-1 ($2.50 = 250 cents) + ORD-CPN-MISSING-USD ($0.00 = 0 cents) -> count=2, 250 cents
        #    Combined Net USD: $4.99 + $2.50 = $7.49 (749 cents)
        #    Paid BDT today: bKash (10000) + Rocket (5000) = 15000 paisa (150.00 BDT)
        res_today = svc.get_portfolio(period="today", now_utc=self.fixed_now)
        s = res_today["summary"]
        self.assertEqual(s["gpc_count"], 1)
        self.assertEqual(s["gpc_usd_cents"], 499)
        self.assertEqual(s["gpc_usd"], "4.99")
        self.assertEqual(s["gpc_refunded_count"], 1)
        self.assertEqual(s["gpc_refunded_usd_cents"], 199)
        self.assertEqual(s["gpc_refunded_usd"], "1.99")

        self.assertEqual(s["coupon_count"], 2)
        self.assertEqual(s["coupon_usd_cents"], 250)
        self.assertEqual(s["coupon_usd"], "2.50")

        self.assertEqual(s["total_items_count"], 3)
        self.assertEqual(s["total_usd_cents"], 749)
        self.assertEqual(s["total_usd"], "7.49")
        self.assertEqual(s["total_refunded_usd_cents"], 199)
        self.assertEqual(s["total_refunded_usd"], "1.99")
        self.assertEqual(s["rejected_orders_count"], 1)

        # BDT Payouts & Standing remain exact in integer paisa
        self.assertEqual(s["paid_count"], 2)
        self.assertEqual(s["paid_paisa"], 15000)
        self.assertEqual(s["paid_bdt"], "150.00")
        self.assertEqual(s["lifetime_paid_paisa"], 20000)
        self.assertEqual(s["pending_payout_paisa"], 6000)
        self.assertEqual(s["available_user_balance_paisa"], 15000)
        self.assertEqual(s["outstanding_recovery_paisa"], 2000)
        self.assertEqual(s["net_standing_paisa"], 19000)
        self.assertEqual(s["net_standing_bdt"], "190.00")

        by_m = res_today["by_method"]
        self.assertEqual(by_m["bkash"]["paid_paisa"], 10000)
        self.assertEqual(by_m["rocket"]["paid_paisa"], 5000)
        self.assertEqual(by_m["nagad"]["pending_paisa"], 6000)

        # 2. Last 7 Days (includes ORD-GPC-2 on 2026-12-03 09:00 AM BST = $9.99 via catalog fallback + PAY-UP-1 = 50.00 BDT)
        res_7d = svc.get_portfolio(period="7d", now_utc=datetime(2026, 12, 3, 11, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(len(res_7d["daily_rows"]), 7)
        self.assertEqual(res_7d["summary"]["gpc_count"], 2)
        self.assertEqual(res_7d["summary"]["gpc_usd_cents"], 499 + 999)  # 1498 cents = $14.98
        self.assertEqual(res_7d["summary"]["gpc_usd"], "14.98")
        self.assertEqual(res_7d["summary"]["total_usd"], "17.48")
        self.assertEqual(res_7d["summary"]["paid_paisa"], 20000)
        self.assertEqual(res_7d["by_method"]["upay"]["paid_paisa"], 5000)

        # 3. Monthly (12-month history): check 2026-11 and 2026-12 USD & BDT buckets
        res_monthly = svc.get_portfolio(period="monthly", now_utc=datetime(2026, 12, 3, 11, 0, 0, tzinfo=timezone.utc))
        m_map = {r["key"]: r for r in res_monthly["monthly_rows"]}
        self.assertEqual(m_map["2026-11"]["gpc_usd"], "0.00")
        self.assertEqual(m_map["2026-11"]["paid_bdt"], "50.00")
        self.assertEqual(m_map["2026-12"]["net_usd"], "17.48")
        self.assertEqual(m_map["2026-12"]["paid_bdt"], "150.00")

        # 4. Custom Date Range (Nov 2026 only — pre-cutoff orders excluded, BDT payouts intact)
        res_custom = svc.get_portfolio(
            period="custom",
            start_date="2026-11-01",
            end_date="2026-11-30",
            now_utc=self.fixed_now,
        )
        self.assertEqual(res_custom["summary"]["gpc_usd"], "0.00")
        self.assertEqual(res_custom["summary"]["coupon_usd"], "0.00")
        self.assertEqual(res_custom["summary"]["paid_bdt"], "50.00")

    def test_03_admin_api_portfolio_json_csv_and_backend_ledger_preserved(self):
        st, _, body = self._call("/api/admin/portfolio?period=all")
        self.assertEqual(st, 200)
        parsed = json.loads(body.decode("utf-8"))
        self.assertTrue(parsed.get("success"))
        self.assertEqual(parsed.get("timezone"), "Asia/Dhaka")
        self.assertEqual(str(parsed.get("today_order_cutoff_bst", "")), "2026-12-02 14:00:00")

        # CSV export formats GPC/Coupon in USD ($) and payouts in BDT
        st_csv, hdrs_csv, csv_bytes = self._call("/api/admin/portfolio?period=all&format=csv")
        self.assertEqual(st_csv, 200)
        self.assertIn("text/csv", hdrs_csv.get("Content-Type", ""))
        csv_text = csv_bytes.decode("utf-8")
        self.assertIn("Order Listed Volume KPIs (USD)", csv_text)
        self.assertIn("$2.50", csv_text)
        self.assertIn("Rocket", csv_text)
        self.assertIn("Upay", csv_text)

        # Backend ledger API & persistence remain intact (Zero Data Deletion Policy)
        st_led, _, led_bytes = self._call("/api/admin/ledger")
        self.assertEqual(st_led, 200)
        led_json = json.loads(led_bytes.decode("utf-8"))
        self.assertTrue(led_json.get("ok") or led_json.get("success"))

    def test_04_admin_portfolio_export_pdf_endpoint_and_contents(self):
        # 1. Dedicated /api/admin/portfolio/export-pdf route (daily breakdown view)
        st_pdf, hdrs_pdf, pdf_bytes = self._call("/api/admin/portfolio/export-pdf?period=all&view=daily")
        self.assertEqual(st_pdf, 200)
        self.assertIn("application/pdf", hdrs_pdf.get("Content-Type", ""))
        self.assertIn("attachment; filename=", hdrs_pdf.get("Content-Disposition", ""))
        self.assertIn(".pdf", hdrs_pdf.get("Content-Disposition", ""))
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
        self.assertIn(b"%%EOF", pdf_bytes)
        self.assertGreater(len(pdf_bytes), 1200)

        pdf_latin1 = (
            pdf_bytes.decode("latin-1", errors="ignore")
            .replace("\\(", "(")
            .replace("\\)", ")")
        )
        for expected_snippet in (
            "ADMIN PORTFOLIO REPORT",
            "GPC Listed Volume (USD)",
            "Coupon Listed Volume (USD)",
            "Combined Net Volume (USD)",
            "Total Paid (Disbursed)",
            "Pending Payouts",
            "Net Balance Standing",
            "Asia/Dhaka",
            "Dec 2, 2026 2:00 PM BST",
            "Payment Method Breakdown",
            "Rocket",
            "Upay",
            "Day-by-Day",
        ):
            self.assertIn(expected_snippet, pdf_latin1, f"Missing '{expected_snippet}' in generated PDF")

        # 2. Query param ?format=pdf&view=monthly on /api/admin/portfolio
        st_pdf_m, hdrs_pdf_m, pdf_bytes_m = self._call("/api/admin/portfolio?period=monthly&format=pdf&view=monthly")
        self.assertEqual(st_pdf_m, 200)
        self.assertIn("application/pdf", hdrs_pdf_m.get("Content-Type", ""))
        self.assertTrue(pdf_bytes_m.startswith(b"%PDF-1.4"))
        self.assertIn("Month-by-Month", pdf_bytes_m.decode("latin-1", errors="ignore"))


if __name__ == "__main__":
    unittest.main()
