"""
Unit & Integration Test Suite for Simplifying the Admin Panel Refunds Module.

Verifies:
1. Sidebar navigation labels the `refunds` module strictly as `Refunds` (no `Refunds & Disputes`)
   while preserving the `refunds` route ID and Header title synchronization.
2. RefundsPage.jsx focuses strictly on Refunds (header, tabs, direct `Process Refund` via
   `ordersApi.refund`, `Sync Google Play Refunds`, `Export PDF`, and `seenCodes`/`uniqueList`
   deduplication) without customer dispute-case terminology or dispute-only tabs.
3. ReportsPage.jsx uses `Refunds` instead of `Refunds / Disputes`.
4. `web/src/api/client.js` remains 100% untouched (verified by SHA256).
5. End-to-end refund execution via `POST /api/admin/orders/{code}/refund` and listing via
   `GET /api/admin/disputes?status=ALL` preserves zero-data-deletion invariants and returns
   enriched user identity + exact integer paisa amounts.
"""

from __future__ import annotations

import hashlib
import json
import os
import unittest
from typing import Any, Dict, Optional, Tuple

from app.database.firestore_repo import FirestoreRepository
from app.services.audit_service import AuditService
from app.handlers.admin_api import (
    handle_admin_api_request,
    AdminSessionManager,
    NonceRegistry,
)


PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "21BE2D8C3F3AADE1A7E5F9BB6D820B2F0E8D4153999BFB49362200ABCA598E2D"


def _read_text(rel_path: str) -> str:
    full_path = os.path.join(PROJECT_ROOT, rel_path)
    with open(full_path, "r", encoding="utf-8") as fh:
        return fh.read()


class TestRefundsModuleUISimplification(unittest.TestCase):
    """Static verification of the simplified Admin Panel Refunds UI and invariants."""

    def test_01_sidebar_and_header_use_refunds_label(self):
        sidebar_src = _read_text("web/src/components/layout/Sidebar.jsx")
        header_src = _read_text("web/src/components/layout/Header.jsx")
        app_src = _read_text("web/src/App.jsx")

        self.assertIn("{ id: 'refunds', name: 'Refunds', icon: RotateCcw }", sidebar_src)
        self.assertNotIn("Refunds & Disputes", sidebar_src)
        self.assertIn("MODULES.find((m) => m.id === activeModule)", header_src)
        self.assertIn("case 'refunds':", app_src)
        self.assertIn("<RefundsPage />", app_src)

    def test_02_refunds_page_focuses_strictly_on_refunds(self):
        src = _read_text("web/src/pages/RefundsPage.jsx")

        # Required simplified Refunds UI elements
        self.assertIn("Refunds", src)
        self.assertIn("Process Refund", src)
        self.assertIn("Process Order Refund", src)
        self.assertIn("Sync Google Play Refunds", src)
        self.assertIn("Export PDF", src)
        self.assertIn("useState('ALL')", src)
        self.assertIn("{ id: 'ALL', label: 'All Refunds' }", src)
        self.assertIn("{ id: 'REVERSED', label: 'Refunded' }", src)
        self.assertIn("ordersApi.refund(cleanCode", src)
        self.assertIn("ordersApi.reconcileRefunds()", src)

        # Deduplication invariants required by admin panel audit
        self.assertIn("seenCodes", src)
        self.assertIn("uniqueList", src)

        # Dispute-case terminology and dispute-only tabs removed
        forbidden_phrases = [
            "Refunds & Disputes",
            "Refunds & Customer Disputes",
            "Open Customer Dispute Case",
            "Transition Dispute Status",
            "All Cases",
            "Open Cases",
            "In Review",
            "Dismissed",
            "Open New Dispute",
        ]
        for phrase in forbidden_phrases:
            self.assertNotIn(phrase, src, f"Dispute-centric phrase '{phrase}' should not appear in RefundsPage.jsx")

    def test_03_reports_page_uses_refunds_label(self):
        src = _read_text("web/src/pages/ReportsPage.jsx")
        self.assertNotIn("Refunds / Disputes", src)
        self.assertNotIn("Refunds & Disputes", src)

    def test_04_client_js_completely_untouched(self):
        client_path = os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js")
        with open(client_path, "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(
            digest,
            EXPECTED_CLIENT_JS_SHA256,
            "web/src/api/client.js must remain completely untouched.",
        )


class TestRefundsBackendWorkflowPreserved(unittest.TestCase):
    """End-to-end verification of direct refund execution & listing with zero data deletion."""

    def setUp(self) -> None:
        self.mock_storage: Dict[str, Any] = {
            "disputes": {},
            "orders": {
                "ORD-2026-REF1": {
                    "id": "ORD-2026-REF1",
                    "order_code": "ORD-2026-REF1",
                    "order_id": "GPA.3333-4444-5555-66661",
                    "user_id": 7001,
                    "telegram_id": 7001,
                    "item_type": "GPC",
                    "status": "APPROVED",
                    "submission_status": "APPROVED",
                    "financial_status": "CREDITED",
                    "amount_paisa": 7000,
                    "reward_paisa": 7000,
                    "reward_amount_minor": 7000,
                    "created_at": "2026-12-01T08:00:00Z",
                },
            },
            "users": {
                "7001": {
                    "id": 7001,
                    "telegram_id": 7001,
                    "first_name": "Rafiq",
                    "last_name": "Hasan",
                    "username": "rafiq_h",
                },
            },
            "balances": {
                "7001": {
                    "available_paisa": 15000,
                    "balance_paisa": 15000,
                    "outstanding_recovery_paisa": 0,
                    "unrecovered_negative_balance_paisa": 0,
                },
            },
            "ledger_transactions": {},
            "audit_logs": {},
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.repo._mock_data = self.mock_storage
        self.audit_service = AuditService(firestore_repo=self.repo)
        self.session_manager = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_registry = NonceRegistry()
        self.admin_id = 888001
        self.token, _ = self.session_manager.create_session(
            user_id=self.admin_id,
            user_data={"user_id": self.admin_id, "username": "owner", "role": "super_admin"},
            password_verified=True,
        )

    def _call_api(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        headers = {
            "host": "playorderbot-83v8.onrender.com",
            "content-type": "application/json",
            "authorization": f"Bearer {self.token}",
            "x-csrf-token": "test_csrf_token",
        }
        body_bytes = json.dumps(body).encode("utf-8") if body is not None else b""
        status, _, resp_bytes = handle_admin_api_request(
            method=method,
            path=path,
            headers=headers,
            body_bytes=body_bytes,
            session_manager=self.session_manager,
            nonce_registry=self.nonce_registry,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            audit_service=self.audit_service,
        )
        parsed = json.loads(resp_bytes.decode("utf-8")) if resp_bytes else {}
        return status, parsed

    def test_01_direct_order_refund_surfaces_in_refunds_list_with_zero_deletion(self):
        # Execute direct refund as RefundsPage's "Process Refund" modal does
        status, refund_resp = self._call_api(
            "POST",
            "/api/admin/orders/ORD-2026-REF1/refund",
            body={"reason": "Google Play refund confirmed by admin"},
        )
        self.assertEqual(status, 200, f"Expected 200 OK from refund endpoint, got {status}: {refund_resp}")
        self.assertTrue(refund_resp.get("success"))

        # Original order record must remain persisted (Zero Data Deletion Policy)
        order_doc = self.mock_storage["orders"].get("ORD-2026-REF1")
        self.assertIsNotNone(order_doc)
        self.assertEqual(order_doc.get("submission_status"), "REFUNDED")
        self.assertEqual(order_doc.get("financial_status"), "REVERSED")
        self.assertTrue(order_doc.get("is_refunded"))

        # Balance reversed in integer paisa: 15000 - 7000 = 8000 paisa
        self.assertEqual(self.mock_storage["balances"]["7001"]["available_paisa"], 8000)

        # Refunds listing API returns the refunded order enriched with user name/handle/ID
        list_status, list_resp = self._call_api("GET", "/api/admin/disputes?status=ALL&limit=50")
        self.assertEqual(list_status, 200)
        records = list_resp.get("disputes", [])
        matching = [r for r in records if r.get("order_code") == "ORD-2026-REF1"]
        self.assertEqual(len(matching), 1)
        rec = matching[0]
        self.assertIn(str(rec.get("status", "")).upper(), ("REVERSED", "REFUNDED"))
        self.assertEqual(rec.get("user_id"), 7001)
        self.assertEqual(rec.get("username"), "rafiq_h")


if __name__ == "__main__":
    unittest.main()
