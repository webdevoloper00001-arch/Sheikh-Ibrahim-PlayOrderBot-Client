"""
Phase 4.2 — Payment Methods Integration & RBAC Test Suite.

Verifies:
1. PaymentMethodDAO: CRUD operations, pre-seeded defaults, mock persistence.
2. PaymentMethodService: Schema validation, integer paisa limits, fee validation, audit logging.
3. Server-side RBAC: Super Admin (write) vs Support Agent / Auditor (read-only) vs unauthenticated.
4. REST API Endpoints: GET / POST / PATCH / DELETE /api/admin/payment-methods.
5. Integer paisa preservation: strictly integer calculations.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, Optional, Tuple

from app.database.daos.payment_method_dao import PaymentMethodDAO
from app.database.firestore_repo import FirestoreRepository
from app.services.payment_method_service import PaymentMethodService
from app.services.audit_service import AuditService
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager, NonceRegistry


class Phase42PaymentMethodsTestCase(unittest.TestCase):
    """Test suite for Phase 4.2 Payment Methods API & Services."""

    def setUp(self) -> None:
        self.mock_storage: Dict[str, Any] = {
            "system_payment_methods": {},
            "audit_logs": {},
            "users": {},
            "balances": {},
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.repo._mock_data = self.mock_storage

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.pm_dao = PaymentMethodDAO(client=None, mock_storage=self.mock_storage["system_payment_methods"])
        self.pm_dao.seed_initial_defaults()
        self.pm_service = PaymentMethodService(dao=self.pm_dao, audit_service=self.audit_service, firestore_repo=self.repo)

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
            payment_method_service=self.pm_service,
            audit_service=self.audit_service,
        )
        parsed_body: Dict[str, Any] = {}
        if resp_bytes:
            try:
                parsed_body = json.loads(resp_bytes.decode("utf-8"))
            except Exception:
                pass
        return status, dict(resp_headers), parsed_body

    def test_01_dao_seeds_defaults_and_crud(self) -> None:
        """DAO should seed default payment methods and support CRUD without silent auto-seeding."""
        # Fresh unconfigured DAO returns empty list without silent auto-seeding
        fresh_dao = PaymentMethodDAO(mock_storage={})
        self.assertEqual(fresh_dao.list_all(), [])

        methods = self.pm_dao.list_all()
        self.assertGreaterEqual(len(methods), 4)
        ids = [m["id"] for m in methods]
        self.assertIn("bkash_personal", ids)
        self.assertIn("nagad_personal", ids)

        # Get
        bkash = self.pm_dao.get("bkash_personal")
        self.assertIsNotNone(bkash)
        self.assertEqual(bkash["name"], "bKash Personal Payout")

        # Set
        self.pm_dao.set("test_method", {"id": "test_method", "name": "Test Gateway", "status": "active"})
        got = self.pm_dao.get("test_method")
        self.assertIsNotNone(got)
        self.assertEqual(got["name"], "Test Gateway")

        # Delete
        deleted = self.pm_dao.delete("test_method")
        self.assertTrue(deleted)
        self.assertIsNone(self.pm_dao.get("test_method"))

    def test_02_service_validation_rules(self) -> None:
        """PaymentMethodService enforces strict schema validation and paisa limits."""
        # Invalid fee pct
        valid, err, _ = self.pm_service.validate_payload({"name": "Rocket", "type": "MANUAL", "fee_pct": 105.0})
        self.assertFalse(valid)
        self.assertIn("fee_pct", err)

        # Negative paisa
        valid, err, _ = self.pm_service.validate_payload({"name": "Rocket", "type": "MANUAL", "min_amount_paisa": -500})
        self.assertFalse(valid)
        self.assertIn("min_amount_paisa", err)

        # Min > Max
        valid, err, _ = self.pm_service.validate_payload({
            "name": "Rocket",
            "type": "MANUAL",
            "min_amount_paisa": 50000,
            "max_amount_paisa": 10000,
        })
        self.assertFalse(valid)
        self.assertIn("cannot exceed", err)

    def test_03_service_crud_with_audit(self) -> None:
        """Service creates, updates, and deletes methods while recording audit events."""
        ok, err, created = self.pm_service.create_method(
            method_id="upay_p2p",
            payload={
                "name": "Upay P2P",
                "type": "MANUAL",
                "status": "active",
                "fee_pct": 1.0,
                "min_amount_paisa": 10000,
                "max_amount_paisa": 2500000,
                "instructions": "Send to 018XXXXXXXX",
            },
            actor_id="admin_999901",
            reason="Adding Upay channel",
        )
        self.assertTrue(ok)
        self.assertIsNotNone(created)
        self.assertEqual(created["min_amount_paisa"], 10000)

        # Update
        ok, err, updated = self.pm_service.update_method(
            method_id="upay_p2p",
            payload={"status": "disabled", "fee_pct": 0.5},
            actor_id="admin_999901",
            reason="Temporarily disabled",
        )
        self.assertTrue(ok)
        self.assertEqual(updated["status"], "disabled")
        self.assertEqual(updated["fee_pct"], 0.5)

        # Delete
        ok, err = self.pm_service.delete_method("upay_p2p", actor_id="admin_999901", reason="Decommissioned")
        self.assertTrue(ok)

        # Verify audit logs
        logs = self.audit_service.list_logs(limit=10)
        self.assertGreaterEqual(len(logs), 3)

    def test_04_api_rbac_super_admin_full_access(self) -> None:
        """Super Admin has full CRUD access to /api/admin/payment-methods."""
        # List
        status, _, body = self._call_api("GET", "/api/admin/payment-methods", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])
        self.assertTrue(body["can_edit"])
        self.assertGreaterEqual(len(body["payment_methods"]), 4)

        # Create
        status, _, body = self._call_api(
            "POST",
            "/api/admin/payment-methods",
            token=self.super_token,
            body={
                "id": "rocket_merchant",
                "name": "Rocket Merchant",
                "type": "AUTOMATED",
                "status": "active",
                "fee_pct": 1.2,
                "min_amount_paisa": 50000,
                "max_amount_paisa": 5000000,
                "instructions": "Automated payment checkout",
                "reason": "Expanding automated gateways",
            },
        )
        self.assertEqual(status, 201)
        self.assertTrue(body["success"])
        self.assertEqual(body["payment_method"]["id"], "rocket_merchant")

        # Get Single
        status, _, body = self._call_api("GET", "/api/admin/payment-methods/rocket_merchant", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertEqual(body["payment_method"]["name"], "Rocket Merchant")

        # Update
        status, _, body = self._call_api(
            "PATCH",
            "/api/admin/payment-methods/rocket_merchant",
            token=self.super_token,
            body={"status": "maintenance", "fee_pct": 1.5, "reason": "Gateway scheduled upgrade"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["payment_method"]["status"], "maintenance")

        # Delete
        status, _, body = self._call_api(
            "DELETE",
            "/api/admin/payment-methods/rocket_merchant",
            token=self.super_token,
            body={"reason": "Test gateway removed"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])

    def test_05_api_rbac_support_agent_view_only(self) -> None:
        """Support Agent can view payment methods but cannot modify them."""
        # Can list
        status, _, body = self._call_api("GET", "/api/admin/payment-methods", token=self.support_token)
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])
        self.assertFalse(body["can_edit"])

        # Cannot create
        status, _, body = self._call_api(
            "POST",
            "/api/admin/payment-methods",
            token=self.support_token,
            body={"id": "unauth_method", "name": "Unauthorized Method"},
        )
        self.assertEqual(status, 403)
        self.assertIn("Only Super Administrators", body.get("message", ""))

        # Cannot update
        status, _, body = self._call_api(
            "PATCH",
            "/api/admin/payment-methods/bkash_personal",
            token=self.support_token,
            body={"status": "disabled"},
        )
        self.assertEqual(status, 403)

        # Cannot delete
        status, _, body = self._call_api(
            "DELETE",
            "/api/admin/payment-methods/bkash_personal",
            token=self.support_token,
        )
        self.assertEqual(status, 403)

    def test_06_api_rbac_auditor_view_only(self) -> None:
        """Auditor can view payment methods but cannot modify them."""
        # Can list
        status, _, body = self._call_api("GET", "/api/admin/payment-methods", token=self.auditor_token)
        self.assertEqual(status, 200)
        self.assertFalse(body["can_edit"])

        # Cannot update
        status, _, body = self._call_api(
            "PATCH",
            "/api/admin/payment-methods/bkash_personal",
            token=self.auditor_token,
            body={"fee_pct": 5.0},
        )
        self.assertEqual(status, 403)

    def test_07_api_unauthenticated_rejected(self) -> None:
        """Unauthenticated requests are strictly rejected with 401."""
        status, _, body = self._call_api("GET", "/api/admin/payment-methods")
        self.assertEqual(status, 401)
        self.assertIn(body.get("error"), ("unauthorized", "missing_or_invalid_authorization"))

    def test_08_api_initialize_defaults(self) -> None:
        """Super Admin can explicitly initialize default payout rails; Support Agent is rejected."""
        # Support agent cannot initialize (403)
        status, _, body = self._call_api(
            "POST",
            "/api/admin/payment-methods/initialize",
            token=self.support_token,
        )
        self.assertEqual(status, 403)

        # Super admin can initialize (200)
        status, _, body = self._call_api(
            "POST",
            "/api/admin/payment-methods/initialize",
            token=self.super_token,
            body={"reason": "Testing manual initialization"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])
        self.assertGreaterEqual(len(body["payment_methods"]), 4)


if __name__ == "__main__":
    unittest.main()
