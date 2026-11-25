"""
Unit test suite verifying that refunded/returned orders appear in the Refunds & Disputes module.

Verifies:
1. Orders refunded via atomic_refund_order sync to a dispute/refund record.
2. Historical refunded orders in orders collection surface dynamically in list_disputes_paginated.
3. No duplicate records are created when an order has both a dispute and an order doc.
4. Dispute stats aggregate both disputes and refunded orders.
5. Admin API endpoint GET /api/admin/disputes returns disputes, refunded orders, and stats.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, Optional, Tuple

from app.database.firestore_repo import FirestoreRepository
from app.services.audit_service import AuditService
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager, NonceRegistry


class RefundsInDisputesViewTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_storage: Dict[str, Any] = {
            "disputes": {},
            "orders": {
                "ORD-HIST-01": {
                    "id": "ORD-HIST-01",
                    "order_code": "ORD-HIST-01",
                    "order_id": "GPA.1111-2222-3333-44444",
                    "user_id": 1001,
                    "telegram_id": 1001,
                    "status": "REFUNDED",
                    "submission_status": "REFUNDED",
                    "financial_status": "REVERSED",
                    "is_refunded": True,
                    "amount_paisa": 12000,
                    "reward_paisa": 12000,
                    "reversed_paisa": 12000,
                    "refund_source": "VOIDED_PURCHASES_API",
                    "refunded_at": "2026-11-20T10:00:00Z",
                    "created_at": "2026-11-19T08:00:00Z",
                },
                "ORD-ACTIVE-02": {
                    "id": "ORD-ACTIVE-02",
                    "order_code": "ORD-ACTIVE-02",
                    "order_id": "GPA.5555-6666-7777-88888",
                    "user_id": 1002,
                    "telegram_id": 1002,
                    "status": "APPROVED",
                    "submission_status": "APPROVED",
                    "financial_status": "SETTLED",
                    "amount_paisa": 25000,
                    "reward_paisa": 25000,
                    "created_at": "2026-11-22T10:00:00Z",
                },
            },
            "audit_logs": {},
            "users": {
                "1001": {"id": 1001, "telegram_id": 1001, "username": "user1"},
                "1002": {"id": 1002, "telegram_id": 1002, "username": "user2"},
            },
            "balances": {
                "1001": {"balance_paisa": 0, "unrecovered_negative_balance_paisa": 0},
                "1002": {"balance_paisa": 50000, "unrecovered_negative_balance_paisa": 0},
            },
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.repo._mock_data = self.mock_storage

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.session_manager = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_registry = NonceRegistry()

        self.super_admin_id = 999901
        self.all_admin_ids = {self.super_admin_id}
        self.super_token, _ = self.session_manager.create_session(
            user_id=self.super_admin_id,
            user_data={"user_id": self.super_admin_id, "username": "superadmin", "role": "super_admin"},
            password_verified=True,
        )

    def _call_api(
        self,
        method: str,
        path: str,
        token: Optional[str] = None,
        body: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, str], Dict[str, Any]]:
        req_headers: Dict[str, str] = {
            "host": "playorderbot-83v8.onrender.com",
            "content-type": "application/json",
        }
        if token:
            req_headers["authorization"] = f"Bearer {token}"
            req_headers["x-csrf-token"] = "mock_test_csrf_token"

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
            audit_service=self.audit_service,
        )
        parsed_body: Dict[str, Any] = {}
        if resp_bytes:
            try:
                parsed_body = json.loads(resp_bytes.decode("utf-8"))
            except Exception:
                pass
        return status, dict(resp_headers), parsed_body

    def test_historical_refunded_order_surfaced_in_disputes_list(self):
        """Historical refunded orders should appear in list_disputes_paginated without manual dispute doc."""
        disputes, total = self.repo.list_disputes_paginated(status="ALL")
        self.assertGreaterEqual(total, 1)
        found = next((d for d in disputes if d.get("order_code") == "ORD-HIST-01"), None)
        self.assertIsNotNone(found)
        self.assertEqual(found["status"], "REVERSED")
        self.assertEqual(found["category"], "ORDER_REFUND")
        self.assertEqual(found["refund_source"], "VOIDED_PURCHASES_API")
        self.assertEqual(found["order_id"], "GPA.1111-2222-3333-44444")

    def test_atomic_refund_syncs_to_dispute(self):
        """When an active order is refunded, a dispute record REF-{code} should be synced."""
        success, msg = self.repo.atomic_refund_order(
            order_code="ORD-ACTIVE-02",
            admin_telegram_id=999901,
            review_note="Voided by Google Play",
            refund_source="VOIDED_PURCHASES_API",
        )
        self.assertTrue(success, msg)
        
        # Check that REF-ORD-ACTIVE-02 exists in disputes
        dispute = self.repo.get_dispute("REF-ORD-ACTIVE-02")
        self.assertIsNotNone(dispute)
        self.assertEqual(dispute["order_code"], "ORD-ACTIVE-02")
        self.assertEqual(dispute["status"], "REVERSED")
        self.assertEqual(dispute["category"], "ORDER_REFUND")
        self.assertEqual(dispute["refund_source"], "VOIDED_PURCHASES_API")
        self.assertEqual(dispute["order_id"], "GPA.5555-6666-7777-88888")

    def test_no_duplicate_records_when_dispute_and_order_exist(self):
        """Deduplication ensures only one entry per order code is returned."""
        # Create an explicit dispute for ORD-ACTIVE-02
        self.repo.create_dispute({
            "order_code": "ORD-ACTIVE-02",
            "user_id": 1002,
            "reason": "Customer dispute before refund",
            "category": "ORDER_DISPUTE",
            "opened_by_admin": "support",
            "status": "OPEN",
        })
        # Now refund the order
        success, msg = self.repo.atomic_refund_order(
            order_code="ORD-ACTIVE-02",
            admin_telegram_id=999901,
            review_note="Admin resolved dispute by refunding",
            refund_source="MANUAL_ADMIN",
        )
        self.assertTrue(success, msg)

        # List all disputes
        disputes, total = self.repo.list_disputes_paginated(status="ALL")
        matching = [d for d in disputes if d.get("order_code") == "ORD-ACTIVE-02"]
        self.assertEqual(len(matching), 1, f"Expected 1 record for ORD-ACTIVE-02, got {len(matching)}: {matching}")
        self.assertEqual(matching[0]["status"], "REVERSED")

    def test_dispute_stats_calculation(self):
        """get_dispute_stats includes both disputes and refunded orders."""
        stats = self.repo.get_dispute_stats()
        self.assertIn("total", stats)
        self.assertIn("reversed", stats)
        # ORD-HIST-01 is refunded, so reversed >= 1
        self.assertGreaterEqual(stats["reversed"], 1)
        self.assertGreaterEqual(stats["total"], 1)

    def test_admin_api_disputes_returns_refunds_and_stats(self):
        """GET /api/admin/disputes returns disputes list and stats."""
        status_code, _, body = self._call_api(
            method="GET",
            path="/api/admin/disputes?status=ALL",
            token=self.super_token,
        )
        self.assertEqual(status_code, 200)
        self.assertTrue(body.get("success"))
        self.assertIn("disputes", body)
        self.assertIn("stats", body)
        disputes = body["disputes"]
        found = any(d.get("order_code") == "ORD-HIST-01" for d in disputes)
        self.assertTrue(found, "Historical refund ORD-HIST-01 should be in API response")
        self.assertGreaterEqual(body["stats"]["reversed"], 1)


if __name__ == "__main__":
    unittest.main()
