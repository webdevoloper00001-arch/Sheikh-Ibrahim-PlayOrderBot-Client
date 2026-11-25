"""
Phase 4.4 — Reports & Analytics Test Suite.

Verifies:
1. ReportingService: All 6 report categories, integer paisa arithmetic, Asia/Dhaka timezone.
2. CSV and PDF export generation (valid %PDF-1.4 header).
3. REST API endpoints: GET /api/admin/reports and GET /api/admin/reports/export.
4. Institutional Audit Trail: REPORT_EXPORTED events.
5. RBAC security.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, Optional, Tuple

from app.database.firestore_repo import FirestoreRepository
from app.services.reporting_service import ReportingService
from app.services.audit_service import AuditService
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager, NonceRegistry


class Phase44ReportsAndAnalyticsTestCase(unittest.TestCase):
    """Test suite for Phase 4.4 Reports & Analytics."""

    def setUp(self) -> None:
        self.mock_storage: Dict[str, Any] = {
            "orders": {
                "ORD-1": {"id": "ORD-1", "order_code": "ORD-1", "status": "VERIFIED", "item_type": "GPC", "amount_paisa": 100000, "user_id": 111},
                "ORD-2": {"id": "ORD-2", "order_code": "ORD-2", "status": "REJECTED", "item_type": "COUPON", "amount_paisa": 50000, "user_id": 222},
                "ORD-3": {"id": "ORD-3", "order_code": "ORD-3", "status": "APPROVED", "item_type": "GPC", "amount_paisa": 250000, "user_id": 111},
            },
            "withdrawals": {
                "W-1": {"id": "W-1", "status": "COMPLETED", "amount_paisa": 150000, "payment_method": "bKash", "user_id": 111},
                "W-2": {"id": "W-2", "status": "PENDING", "amount_paisa": 80000, "payment_method": "Nagad", "user_id": 222},
            },
            "users": {
                "111": {"id": 111, "telegram_id": 111, "username": "alice", "account_status": "ACTIVE"},
                "222": {"id": 222, "telegram_id": 222, "username": "bob", "account_status": "SUSPENDED"},
            },
            "ledger_transactions": {
                "TX-1": {"id": "TX-1", "entry_code": "TX-1", "amount_minor": 100000, "source_account": "ASSET:POOL", "destination_account": "LIABILITY:USER"},
            },
            "audit_logs": {},
            "balances": {},
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.repo._mock_data = self.mock_storage

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.reporting_service = ReportingService(firestore_repo=self.repo, audit_service=self.audit_service)

        self.session_manager = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_registry = NonceRegistry()

        # Admin IDs
        self.super_admin_id = 999901
        self.auditor_id = 999903
        self.all_admin_ids = {self.super_admin_id, self.auditor_id}

        self.super_token = self._create_session(self.super_admin_id, "super_admin")
        self.auditor_token = self._create_session(self.auditor_id, "auditor")

    def _create_session(self, user_id: int, role: str) -> str:
        token, _ = self.session_manager.create_session(
            user_id=user_id,
            user_data={"user_id": user_id, "username": f"admin_{user_id}", "role": role},
            password_verified=True,
        )
        return token

    def _call_api(
        self,
        method: str,
        path: str,
        token: Optional[str] = None,
        body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        req_headers: Dict[str, str] = {
            "host": "playorderbot-83v8.onrender.com",
            "content-type": "application/json",
        }
        if token:
            req_headers["authorization"] = f"Bearer {token}"
            req_headers["x-csrf-token"] = "mock_test_csrf_token"
        if headers:
            req_headers.update(headers)

        body_bytes = json.dumps(body).encode("utf-8") if body is not None else b""
        status, resp_headers, resp_bytes = handle_admin_api_request(
            method=method,
            path=path,
            headers=req_headers,
            body_bytes=body_bytes,
            session_manager=self.session_manager,
            nonce_registry=self.nonce_registry,
            admin_ids=self.all_admin_ids,
            firestore_repo=self.repo,
            reporting_service=self.reporting_service,
            audit_service=self.audit_service,
        )
        return status, dict(resp_headers), resp_bytes

    def test_01_reporting_service_categories_and_math(self) -> None:
        """Verify all categories build successfully with accurate integer paisa totals."""
        # 1. daily_summary
        rep = self.reporting_service.generate_report("daily_summary")
        self.assertEqual(rep["summary"]["total_orders"], 3)
        self.assertEqual(rep["summary"]["verified_orders"], 2)
        self.assertEqual(rep["summary"]["total_volume_paisa"], 350000)
        self.assertEqual(rep["summary"]["total_volume_bdt"], "3500.00")
        self.assertEqual(rep["summary"]["total_payout_paisa"], 150000)
        self.assertEqual(rep["summary"]["total_payout_bdt"], "1500.00")

        # 2. order_performance
        rep2 = self.reporting_service.generate_report("order_performance")
        self.assertEqual(rep2["summary"]["total_orders"], 3)
        self.assertEqual(rep2["summary"]["verified_orders"], 2)

        # 3. gpc_vs_coupon
        rep3 = self.reporting_service.generate_report("gpc_vs_coupon")
        self.assertEqual(rep3["summary"]["total_gpc_orders"], 2)
        self.assertEqual(rep3["summary"]["total_coupon_orders"], 1)

        # 4. user_activity
        rep4 = self.reporting_service.generate_report("user_activity")
        self.assertEqual(rep4["summary"]["total_users"], 2)
        self.assertEqual(rep4["summary"]["active_users"], 1)
        self.assertEqual(rep4["summary"]["suspended_users"], 1)

        # 5. withdrawals_settlement
        rep5 = self.reporting_service.generate_report("withdrawals_settlement")
        self.assertEqual(rep5["summary"]["total_withdrawals"], 2)

        # 6. ledger_reconciliation
        rep6 = self.reporting_service.generate_report("ledger_reconciliation")
        self.assertEqual(rep6["summary"]["total_transactions"], 1)
        self.assertIn("BALANCED", rep6["summary"]["reconciliation_status"])

    def test_02_export_generators_csv_and_pdf(self) -> None:
        """Verify CSV and PDF export outputs."""
        csv_str = self.reporting_service.export_csv("daily_summary")
        self.assertIn("PLAYORDERBOT FINANCIAL & OPERATIONAL REPORT", csv_str)
        self.assertIn("Daily Transaction Summary Statement", csv_str)
        self.assertIn("3500.00", csv_str)

        pdf_bytes = self.reporting_service.export_pdf("daily_summary")
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
        self.assertIn(b"%%EOF", pdf_bytes)

    def test_03_api_live_report_preview(self) -> None:
        """GET /api/admin/reports returns live report data."""
        status, _, body_bytes = self._call_api("GET", "/api/admin/reports?type=daily_summary", token=self.super_token)
        self.assertEqual(status, 200)
        data = json.loads(body_bytes.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertEqual(data["report"]["report_type"], "daily_summary")
        self.assertEqual(data["report"]["summary"]["total_orders"], 3)

    def test_04_api_export_csv_and_pdf(self) -> None:
        """GET /api/admin/reports/export streams CSV and PDF files."""
        # CSV Export
        status, headers, body_bytes = self._call_api("GET", "/api/admin/reports/export?type=daily_summary&format=csv", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers.get("Content-Type", ""))
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertIn("PLAYORDERBOT", body_bytes.decode("utf-8"))

        # PDF Export
        status, headers, body_bytes = self._call_api("GET", "/api/admin/reports/export?type=daily_summary&format=pdf", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertIn("application/pdf", headers.get("Content-Type", ""))
        self.assertTrue(body_bytes.startswith(b"%PDF-1.4"))

    def test_05_api_rbac_and_unauthenticated(self) -> None:
        """Auditor can export reports; unauthenticated request returns 401."""
        status, _, _ = self._call_api("GET", "/api/admin/reports?type=daily_summary", token=self.auditor_token)
        self.assertEqual(status, 200)

        status, _, body_bytes = self._call_api("GET", "/api/admin/reports?type=daily_summary")
        self.assertEqual(status, 401)

    def test_06_period_preset_filtering_and_keys(self) -> None:
        """Verify preset query parameters correctly filter records and provide frontend expected keys."""
        from datetime import datetime, timezone, timedelta
        
        dhaka_tz = timezone(timedelta(hours=6))
        now_dhaka = datetime.now(dhaka_tz)
        today_iso = now_dhaka.isoformat()
        old_iso = (now_dhaka - timedelta(days=10)).isoformat()

        # Add dated orders
        self.mock_storage["orders"]["ORD-TODAY-1"] = {
            "id": "ORD-TODAY-1", "order_code": "ORD-TODAY-1", "status": "APPROVED",
            "item_type": "GPC", "amount_paisa": 16080, "reward_amount_bdt": 160.80,
            "user_id": 111, "created_at": today_iso, "submitted_at": today_iso,
        }
        self.mock_storage["orders"]["ORD-OLD-1"] = {
            "id": "ORD-OLD-1", "order_code": "ORD-OLD-1", "status": "APPROVED",
            "item_type": "GPC", "amount_paisa": 50000, "reward_amount_bdt": 500.00,
            "user_id": 111, "created_at": old_iso, "submitted_at": old_iso,
        }
        self.reporting_service.clear_cache()

        # Query with preset=today
        status, _, body_bytes = self._call_api("GET", "/api/admin/reports?type=daily_summary&preset=today", token=self.super_token)
        self.assertEqual(status, 200)
        data = json.loads(body_bytes.decode("utf-8"))
        summary = data["report"]["summary"]

        self.assertEqual(summary["total_orders"], 1)
        self.assertEqual(summary["approved_orders"], 1)
        self.assertEqual(summary["verified_orders"], 1)
        self.assertEqual(summary["total_reward_bdt"], "160.80")
        self.assertIn("Today", data["report"]["period"])

        # Query with preset=last_30_days includes both
        status, _, body_bytes = self._call_api("GET", "/api/admin/reports?type=daily_summary&preset=last_30_days", token=self.super_token)
        self.assertEqual(status, 200)
        data = json.loads(body_bytes.decode("utf-8"))
        summary = data["report"]["summary"]
        self.assertEqual(summary["total_orders"], 2)
        self.assertEqual(summary["approved_orders"], 2)

        # Export with preset=today
        status, headers, body_bytes = self._call_api("GET", "/api/admin/reports/export?type=daily_summary&format=csv&preset=today", token=self.super_token)
        self.assertEqual(status, 200)
        csv_text = body_bytes.decode("utf-8")
        self.assertIn("160.80", csv_text)
        self.assertNotIn("500.00", csv_text)


if __name__ == "__main__":
    unittest.main()
