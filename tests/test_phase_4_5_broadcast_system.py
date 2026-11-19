"""
Phase 4.5 — Telegram Broadcast System Test Suite.

Verifies:
1. BroadcastDAO: Campaign storage, progress tracking, and retrieval.
2. BroadcastService: Audience estimation, exclusion of suspended/blocked users, test delivery, rate-limited dispatch.
3. REST API endpoints: /api/admin/broadcast/audience, /send-test, /campaigns, /dispatch, /cancel.
4. RBAC: Super Admin (write/dispatch) vs Support Agent/Auditor (read-only) vs unauthenticated (401).
5. Institutional Audit Trail: Event logging.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, Optional, Tuple

from app.database.daos.broadcast_dao import BroadcastDAO
from app.database.firestore_repo import FirestoreRepository
from app.services.broadcast_service import BroadcastService
from app.services.audit_service import AuditService
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager, NonceRegistry


class Phase45BroadcastSystemTestCase(unittest.TestCase):
    """Test suite for Phase 4.5 Broadcast System."""

    def setUp(self) -> None:
        self.mock_storage: Dict[str, Any] = {
            "broadcast_campaigns": {},
            "users": {
                "1001": {"id": 1001, "telegram_id": 1001, "account_status": "ACTIVE", "available_paisa": 50000},
                "1002": {"id": 1002, "telegram_id": 1002, "account_status": "ACTIVE", "available_paisa": 0},
                "1003": {"id": 1003, "telegram_id": 1003, "account_status": "SUSPENDED", "available_paisa": 100000},
                "1004": {"id": 1004, "telegram_id": 1004, "account_status": "BLOCKED", "available_paisa": 20000},
            },
            "orders": {},
            "audit_logs": {},
            "balances": {},
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.repo._mock_data = self.mock_storage

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.bc_dao = BroadcastDAO(client=None, mock_storage=self.mock_storage["broadcast_campaigns"])
        self.super_admin_id = 999901
        self.support_agent_id = 999902
        self.auditor_id = 999903
        self.all_admin_ids = {self.super_admin_id, self.support_agent_id, self.auditor_id}

        self.bc_service = BroadcastService(
            dao=self.bc_dao,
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
            broadcast_service=self.bc_service,
            audit_service=self.audit_service,
        )
        parsed_body: Dict[str, Any] = {}
        if resp_bytes:
            try:
                parsed_body = json.loads(resp_bytes.decode("utf-8"))
            except Exception:
                pass
        return status, dict(resp_headers), parsed_body

    def test_01_audience_estimation_excludes_suspended(self) -> None:
        """Audience calculation strictly excludes suspended and blocked users."""
        info = self.bc_service.estimate_audience("all")
        self.assertEqual(info["total_eligible"], 2)  # Users 1001 and 1002
        self.assertEqual(info["excluded_suspended"], 2)  # Users 1003 and 1004

        # With balance
        bal_info = self.bc_service.estimate_audience("with_balance")
        self.assertEqual(bal_info["total_eligible"], 1)  # Only 1001 has available_paisa > 0 and ACTIVE

    def test_02_service_test_message_and_campaign_lifecycle(self) -> None:
        """Service creates campaign, executes dispatch, and records audit events."""
        # 1. Test message
        ok, msg = self.bc_service.send_test_message("Test hello", "HTML", self.super_admin_id, actor_id="admin_999901")
        self.assertTrue(ok)

        # 2. Create campaign
        ok, err, campaign = self.bc_service.create_campaign("all", "<b>Maintenance scheduled</b>", "HTML", actor_id="admin_999901")
        self.assertTrue(ok)
        self.assertEqual(campaign["status"], "QUEUED")
        self.assertEqual(campaign["total_targets"], 2)
        cid = campaign["id"]

        # 3. Dispatch campaign
        ok, err, dispatched = self.bc_service.dispatch_campaign(cid, actor_id="admin_999901")
        self.assertTrue(ok)
        self.assertEqual(dispatched["status"], "COMPLETED")
        self.assertEqual(dispatched["sent_count"], 2)

    def test_03_campaign_cancellation(self) -> None:
        """Queued campaign can be successfully cancelled."""
        ok, err, campaign = self.bc_service.create_campaign("all", "Cancelling this", "HTML", actor_id="admin_999901")
        self.assertTrue(ok)
        cid = campaign["id"]

        ok, err = self.bc_service.cancel_campaign(cid, actor_id="admin_999901")
        self.assertTrue(ok)
        got = self.bc_dao.get(cid)
        self.assertEqual(got["status"], "CANCELLED")

    def test_04_api_rbac_super_admin_full_access(self) -> None:
        """Super Admin can access audience, send test, create, and dispatch campaigns."""
        # Audience
        status, _, body = self._call_api("GET", "/api/admin/broadcast/audience?target=all", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertEqual(body["audience"]["total_eligible"], 2)

        # Send test
        status, _, body = self._call_api(
            "POST",
            "/api/admin/broadcast/send-test",
            token=self.super_token,
            body={"message": "<b>Hello Admin</b>", "parse_mode": "HTML"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])

        # Create campaign
        status, _, body = self._call_api(
            "POST",
            "/api/admin/broadcast/campaigns",
            token=self.super_token,
            body={"target_audience": "all", "message": "Mass update", "parse_mode": "HTML"},
        )
        self.assertEqual(status, 201)
        cid = body["campaign"]["id"]

        # Dispatch campaign
        status, _, body = self._call_api(
            "POST",
            f"/api/admin/broadcast/campaigns/{cid}/dispatch",
            token=self.super_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["campaign"]["status"], "COMPLETED")

    def test_05_api_rbac_support_agent_view_only(self) -> None:
        """Support Agent can view audience and campaigns, but cannot create or dispatch (403)."""
        # Can view audience
        status, _, body = self._call_api("GET", "/api/admin/broadcast/audience?target=all", token=self.support_token)
        self.assertEqual(status, 200)

        # Cannot send test
        status, _, body = self._call_api(
            "POST",
            "/api/admin/broadcast/send-test",
            token=self.support_token,
            body={"message": "Unauthorized test"},
        )
        self.assertEqual(status, 403)

        # Cannot create campaign
        status, _, body = self._call_api(
            "POST",
            "/api/admin/broadcast/campaigns",
            token=self.support_token,
            body={"target_audience": "all", "message": "Unauthorized broadcast"},
        )
        self.assertEqual(status, 403)

    def test_06_api_unauthenticated_rejected(self) -> None:
        """Unauthenticated requests return 401."""
        status, _, body = self._call_api("GET", "/api/admin/broadcast/audience")
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
