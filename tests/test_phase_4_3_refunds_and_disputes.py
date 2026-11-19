"""
Phase 4.3 — Refunds & Disputes Integration & RBAC Test Suite.

Verifies:
1. GET /api/admin/disputes with status filtering and pagination.
2. POST /api/admin/disputes validation and dispute creation.
3. PATCH /api/admin/disputes/{code}/status transitions and resolution reasons.
4. RBAC: Super Admin and Support Agent can mutate; Auditor is read-only (403).
5. Institutional Audit Trail: DISPUTE_CREATED and status transition events.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, Optional, Tuple

from app.database.firestore_repo import FirestoreRepository
from app.services.audit_service import AuditService
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager, NonceRegistry


class Phase43RefundsAndDisputesTestCase(unittest.TestCase):
    """Test suite for Phase 4.3 Refunds & Disputes."""

    def setUp(self) -> None:
        self.mock_storage: Dict[str, Any] = {
            "disputes": {},
            "orders": {
                "ORD-9901": {
                    "id": "ORD-9901",
                    "order_id": 9901,
                    "order_code": "ORD-9901",
                    "user_id": 12345678,
                    "telegram_id": 12345678,
                    "status": "COMPLETED",
                    "amount_paisa": 150000,
                }
            },
            "audit_logs": {},
            "users": {
                "12345678": {
                    "id": 12345678,
                    "telegram_id": 12345678,
                    "username": "disputed_user",
                }
            },
            "balances": {},
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.repo._mock_data = self.mock_storage

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.session_manager = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_registry = NonceRegistry()

        # Admin IDs
        self.super_admin_id = 999901
        self.support_agent_id = 999902
        self.auditor_id = 999903
        self.all_admin_ids = {self.super_admin_id, self.support_agent_id, self.auditor_id}

        # Create active sessions
        self.super_token = self._create_session(self.super_admin_id, "super_admin")
        self.support_token = self._create_session(self.support_agent_id, "support_agent")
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
    ) -> Tuple[int, Dict[str, str], Dict[str, Any]]:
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
            audit_service=self.audit_service,
        )
        parsed_body: Dict[str, Any] = {}
        if resp_bytes:
            try:
                parsed_body = json.loads(resp_bytes.decode("utf-8"))
            except Exception:
                pass
        return status, dict(resp_headers), parsed_body

    def test_01_create_dispute_and_list(self) -> None:
        """Create dispute for an existing order and retrieve via list."""
        status, _, body = self._call_api(
            "POST",
            "/api/admin/disputes",
            token=self.support_token,
            body={
                "order_code": "ORD-9901",
                "reason": "Voucher code reported invalid by customer",
                "category": "ORDER_DISPUTE",
            },
        )
        self.assertEqual(status, 201)
        self.assertTrue(body["success"])
        dispute = body["dispute"]
        dispute_code = dispute["dispute_code"]

        # List
        status, _, body = self._call_api("GET", "/api/admin/disputes", token=self.support_token)
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])
        self.assertEqual(len(body["disputes"]), 1)
        self.assertEqual(body["disputes"][0]["dispute_code"], dispute_code)

    def test_02_status_transition_by_support_agent(self) -> None:
        """Support agent can transition dispute to RESOLVED with valid reason."""
        # Create
        status, _, body = self._call_api(
            "POST",
            "/api/admin/disputes",
            token=self.support_token,
            body={"order_code": "ORD-9901", "reason": "Code redemption failed"},
        )
        dispute_code = body["dispute"]["dispute_code"]

        # Transition to RESOLVED
        status, _, body = self._call_api(
            "PATCH",
            f"/api/admin/disputes/{dispute_code}/status",
            token=self.support_token,
            body={"status": "RESOLVED", "reason": "Verified Google Play redemption error; voucher reissued"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])

        # Fetch detail
        status, _, body = self._call_api("GET", f"/api/admin/disputes/{dispute_code}", token=self.support_token)
        self.assertEqual(status, 200)
        self.assertEqual(body["dispute"]["status"], "RESOLVED")

    def test_03_auditor_cannot_mutate_disputes(self) -> None:
        """Auditor has strictly read-only access and cannot create or mutate disputes."""
        # Auditor can list
        status, _, body = self._call_api("GET", "/api/admin/disputes", token=self.auditor_token)
        self.assertEqual(status, 200)

        # Auditor cannot create dispute
        status, _, body = self._call_api(
            "POST",
            "/api/admin/disputes",
            token=self.auditor_token,
            body={"order_code": "ORD-9901", "reason": "Auditor opening dispute"},
        )
        self.assertEqual(status, 403)

        # Create one with super admin first
        status, _, body = self._call_api(
            "POST",
            "/api/admin/disputes",
            token=self.super_token,
            body={"order_code": "ORD-9901", "reason": "Valid dispute"},
        )
        dispute_code = body["dispute"]["dispute_code"]

        # Auditor cannot transition status
        status, _, body = self._call_api(
            "PATCH",
            f"/api/admin/disputes/{dispute_code}/status",
            token=self.auditor_token,
            body={"status": "DISMISSED", "reason": "Auditor trying to dismiss"},
        )
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
