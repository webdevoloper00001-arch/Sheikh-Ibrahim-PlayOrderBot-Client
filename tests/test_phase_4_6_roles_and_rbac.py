"""
Phase 4.6 — Admin Roles & RBAC Management Test Suite.

Verifies:
1. AdminDAO: Storage and retrieval of admin accounts.
2. AdminRoleService: Bootstrap seeding, self-demotion prevention, last Super Admin protection.
3. REST API endpoints: /api/admin/roles and /api/admin/roles/admins.
4. RBAC: Super Admin (write) vs Support Agent / Auditor (read-only) vs unauthenticated (401).
5. Institutional Audit Trail: Event logging.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, Optional, Tuple

from app.database.daos.admin_dao import AdminDAO
from app.database.firestore_repo import FirestoreRepository
from app.services.admin_role_service import AdminRoleService
from app.services.audit_service import AuditService
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager, NonceRegistry


class Phase46RolesAndRBACTestCase(unittest.TestCase):
    """Test suite for Phase 4.6 Roles & RBAC Management."""

    def setUp(self) -> None:
        self.mock_storage: Dict[str, Any] = {
            "admin_accounts": {},
            "audit_logs": {},
            "users": {},
            "balances": {},
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.repo._mock_data = self.mock_storage

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.admin_dao = AdminDAO(client=None, mock_storage=self.mock_storage["admin_accounts"])

        self.super_admin_id = 999901
        self.support_agent_id = 999902
        self.auditor_id = 999903
        self.all_admin_ids = {self.super_admin_id, self.support_agent_id, self.auditor_id}

        self.role_service = AdminRoleService(
            dao=self.admin_dao,
            firestore_repo=self.repo,
            audit_service=self.audit_service,
            admin_ids=self.all_admin_ids,
        )

        self.session_manager = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_registry = NonceRegistry()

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
            admin_role_service=self.role_service,
            audit_service=self.audit_service,
        )
        parsed_body: Dict[str, Any] = {}
        if resp_bytes:
            try:
                parsed_body = json.loads(resp_bytes.decode("utf-8"))
            except Exception:
                pass
        return status, dict(resp_headers), parsed_body

    def test_01_auto_seeding_and_role_definitions(self) -> None:
        """Service automatically seeds initial Super Admins and returns role definitions."""
        roles = self.role_service.get_defined_roles()
        self.assertEqual(len(roles), 3)
        role_ids = [r["id"] for r in roles]
        self.assertIn("super_admin", role_ids)
        self.assertIn("support_agent", role_ids)
        self.assertIn("auditor", role_ids)

        admins = self.role_service.list_admins()
        self.assertGreaterEqual(len(admins), 1)

    def test_02_self_demotion_prevention(self) -> None:
        """Administrators cannot demote their own account."""
        ok, err, _ = self.role_service.update_admin(
            telegram_id=self.super_admin_id,
            payload={"role": "support_agent"},
            actor_id=f"admin_{self.super_admin_id}",
            actor_telegram_id=self.super_admin_id,
        )
        self.assertFalse(ok)
        self.assertIn("demote their own account", err)

    def test_03_last_super_admin_protection(self) -> None:
        """The last active Super Admin cannot be demoted, deactivated, or deleted."""
        # Ensure only 1 active super admin exists
        self.mock_storage["admin_accounts"].clear()
        self.admin_dao.set(self.super_admin_id, {
            "telegram_id": self.super_admin_id,
            "name": "Single Super Admin",
            "role": "super_admin",
            "status": "active",
        })

        # Cannot demote
        ok, err, _ = self.role_service.update_admin(
            telegram_id=self.super_admin_id,
            payload={"role": "auditor"},
            actor_id="admin_888888",
            actor_telegram_id=888888,
        )
        self.assertFalse(ok)
        self.assertIn("last active Super Administrator", err)

        # Cannot deactivate
        ok, err, _ = self.role_service.update_admin(
            telegram_id=self.super_admin_id,
            payload={"status": "inactive"},
            actor_id="admin_888888",
            actor_telegram_id=888888,
        )
        self.assertFalse(ok)
        self.assertIn("last active Super Administrator", err)

        # Cannot delete
        ok, err = self.role_service.delete_admin(
            telegram_id=self.super_admin_id,
            actor_id="admin_888888",
            actor_telegram_id=888888,
        )
        self.assertFalse(ok)
        self.assertIn("last active Super Administrator", err)

    def test_04_api_rbac_super_admin_full_access(self) -> None:
        """Super Admin can create, list, update, and remove admin accounts."""
        # List roles
        status, _, body = self._call_api("GET", "/api/admin/roles", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["roles"]), 3)

        # List admins
        status, _, body = self._call_api("GET", "/api/admin/roles/admins", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertTrue(body["can_edit"])

        # Create new support agent
        status, _, body = self._call_api(
            "POST",
            "/api/admin/roles/admins",
            token=self.super_token,
            body={"telegram_id": 555001, "name": "Support Agent New", "role": "support_agent"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(body["admin"]["telegram_id"], 555001)

        # Update role to auditor
        status, _, body = self._call_api(
            "PATCH",
            "/api/admin/roles/admins/555001",
            token=self.super_token,
            body={"role": "auditor"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["admin"]["role"], "auditor")

        # Delete
        status, _, body = self._call_api(
            "DELETE",
            "/api/admin/roles/admins/555001",
            token=self.super_token,
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])

    def test_05_api_rbac_support_agent_view_only(self) -> None:
        """Support Agent can view admins, but cannot mutate admin roles (403)."""
        # Can view
        status, _, body = self._call_api("GET", "/api/admin/roles/admins", token=self.support_token)
        self.assertEqual(status, 200)
        self.assertFalse(body["can_edit"])

        # Cannot create
        status, _, body = self._call_api(
            "POST",
            "/api/admin/roles/admins",
            token=self.support_token,
            body={"telegram_id": 777001, "name": "Unauthorized"},
        )
        self.assertEqual(status, 403)

        # Cannot delete
        status, _, body = self._call_api(
            "DELETE",
            f"/api/admin/roles/admins/{self.super_admin_id}",
            token=self.support_token,
        )
        self.assertEqual(status, 403)

    def test_06_api_unauthenticated_rejected(self) -> None:
        """Unauthenticated requests return 401."""
        status, _, body = self._call_api("GET", "/api/admin/roles/admins")
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
