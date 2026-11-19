"""
PlayOrderBot — Unit & Integration Tests for Admin Audit Logs REST API.
Validates:
1. Authentication & RBAC enforcement (401 unauthenticated, 401 expired, 403 unauthorized role).
2. Super Admin and Auditor permissions grant access.
3. Pagination, limits, and boundary clamping.
4. Filter validation (actor_telegram_id, actor_id, category, action, date ranges).
5. Canonical identity & legacy Telegram ID handling (None preserved, never converted to 0).
6. Automated PII & secret sanitization on API outputs.
7. Single log detail lookup and 404 handling.
8. Database error handling (returns 500 without converting failure to empty results).
9. Strict read-only safety (zero audit log mutations or side effects).
"""

import json
import time
import unittest
from unittest.mock import MagicMock

from app.database.daos.audit_dao import AuditDAO
from app.handlers.admin_api import (
    AdminSessionManager,
    NonceRegistry,
    handle_admin_api_request,
    reset_session_runtime,
)
from app.services.audit_service import AuditService


class TestAdminAuditLogsAPI(unittest.TestCase):
    def setUp(self) -> None:
        reset_session_runtime()

        self.super_admin_id = 99887766
        self.auditor_id = 44332211
        self.support_agent_id = 55443322
        self.regular_user_id = 11223344

        self.session_mgr = AdminSessionManager()
        self.nonce_reg = NonceRegistry()

        # Super Admin session (verified)
        super_tok, self.super_session = self.session_mgr.create_session(
            user_id=self.super_admin_id,
            user_data={"id": self.super_admin_id, "username": "super_admin", "role": "Super Admin"},
            password_verified=True,
        )
        self.super_headers = {
            "Authorization": f"Bearer {super_tok}",
            "Content-Type": "application/json",
        }

        # Auditor session (verified)
        auditor_tok, self.auditor_session = self.session_mgr.create_session(
            user_id=self.auditor_id,
            user_data={"id": self.auditor_id, "username": "auditor_user", "role": "Auditor"},
            password_verified=True,
        )
        self.auditor_headers = {
            "Authorization": f"Bearer {auditor_tok}",
            "Content-Type": "application/json",
        }

        # Support Agent session (restricted role)
        support_tok, self.support_session = self.session_mgr.create_session(
            user_id=self.support_agent_id,
            user_data={"id": self.support_agent_id, "username": "support_user", "role": "Support Agent"},
            password_verified=True,
        )
        self.support_headers = {
            "Authorization": f"Bearer {support_tok}",
            "Content-Type": "application/json",
        }

        # Unverified Super Admin session
        unver_tok, self.unver_session = self.session_mgr.create_session(
            user_id=self.super_admin_id,
            user_data={"id": self.super_admin_id, "username": "super_admin"},
            password_verified=False,
        )
        self.unverified_headers = {
            "Authorization": f"Bearer {unver_tok}",
            "Content-Type": "application/json",
        }

        # Mock storage for AuditDAO
        self.mock_audit_storage = {}
        self.audit_dao = AuditDAO(mock_storage=self.mock_audit_storage)
        self.mock_repo = MagicMock()
        self.mock_repo.audit_dao = self.audit_dao
        self.mock_repo.config = MagicMock()
        self.mock_repo.config.pagination_max_limit = 100
        self.audit_service = AuditService(audit_dao=self.audit_dao)

        # Seed sample audit logs
        self._seed_sample_logs()

    def _seed_sample_logs(self) -> None:
        logs = [
            {
                "id": "AUD-LOG-0001",
                "actor_id": "telegram:99887766",
                "actor_telegram_id": 99887766,
                "action": "ADMIN_LOGIN_SUCCESS",
                "category": "AUTHENTICATION",
                "status": "SUCCESS",
                "created_at": "2026-11-10 08:30:00",
                "details": json.dumps({"ip": "127.0.0.1", "browser": "Chrome"}),
                "raw_details": {"ip": "127.0.0.1", "browser": "Chrome"},
            },
            {
                "id": "AUD-LOG-0002",
                "actor_id": "webadmin:alice",
                "actor_telegram_id": None,  # Non-Telegram actor
                "action": "SETTINGS_UPDATE",
                "category": "SYSTEM_AND_CONFIGURATION",
                "status": "SUCCESS",
                "created_at": "2026-11-12 11:15:00",
                "details": json.dumps({"key": "min_payout_minor", "old": 3000, "new": 5000}),
                "raw_details": {"key": "min_payout_minor", "old": 3000, "new": 5000},
            },
            {
                "id": "AUD-LOG-0003",
                "actor_id": "telegram:99887766",
                "actor_telegram_id": 99887766,
                "action": "WITHDRAWAL_PAID",
                "category": "FINANCIAL_OPERATIONS",
                "status": "SUCCESS",
                "entity_type": "withdrawal",
                "entity_id": "PAY-9001",
                "created_at": "2026-11-15 14:00:00",
                # Simulated sensitive details containing unmasked account and auth token
                "details": json.dumps({
                    "payment_reference": "TXN-887766",
                    "bank_account_number": "12345678901234",
                    "default_wallet_number": "01712345678",
                    "secret_token": "bearer-secret-xyz-123",
                    "amount_minor": 50000,
                }),
                "raw_details": {
                    "payment_reference": "TXN-887766",
                    "bank_account_number": "12345678901234",
                    "default_wallet_number": "01712345678",
                    "secret_token": "bearer-secret-xyz-123",
                    "amount_minor": 50000,
                },
            },
            {
                "id": "AUD-LOG-0004",
                "actor_id": "system",
                "actor_telegram_id": None,
                "action": "ADMIN_LOGIN_FAILED",
                "category": "AUTHENTICATION",
                "status": "FAILURE",
                "created_at": "2026-11-17 18:45:00",
                "details": json.dumps({"reason": "invalid_password", "raw_password": "PlaintextPassword!"}),
                "raw_details": {"reason": "invalid_password", "raw_password": "PlaintextPassword!"},
            },
        ]
        for l in logs:
            self.audit_dao.append_log(l)

    # -------------------------------------------------------------------------
    # Authentication & RBAC Tests
    # -------------------------------------------------------------------------

    def test_unauthenticated_request_returns_401(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs",
            headers={"Content-Type": "application/json"},
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 401)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))

    def test_expired_session_returns_401(self) -> None:
        now = time.time()
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs",
            headers=self.super_headers,
            body_bytes=b"",
            now_ts=now + 700000.0,
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 401)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))

    def test_unverified_password_session_returns_403(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs",
            headers=self.unverified_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "password_verification_required")

    def test_unauthorized_role_returns_403(self) -> None:
        """Support agents have orders & disputes access only; audit logs access is denied."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs",
            headers=self.support_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.support_agent_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "forbidden_insufficient_permissions")

    def test_super_admin_can_access_audit_logs(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("total"), 4)

    def test_auditor_role_can_access_audit_logs(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs",
            headers=self.auditor_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.auditor_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("total"), 4)

    def test_tampered_role_in_query_cannot_elevate(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?role=Super+Admin",
            headers=self.support_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.support_agent_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 403)

    # -------------------------------------------------------------------------
    # Pagination & Limit Tests
    # -------------------------------------------------------------------------

    def test_pagination_defaults_and_metadata(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?page=1&page_size=2",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(len(data["data"]), 2)
        pagination = data["pagination"]
        self.assertEqual(pagination["page"], 1)
        self.assertEqual(pagination["page_size"], 2)
        self.assertEqual(pagination["total"], 4)
        self.assertEqual(pagination["total_pages"], 2)
        self.assertTrue(pagination["has_next"])
        self.assertFalse(pagination["has_prev"])

    def test_page_size_max_limit_clamping(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?page=1&page_size=5000",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertLessEqual(data["pagination"]["page_size"], 100)

    def test_invalid_page_number_returns_400(self) -> None:
        for bad_page in ("0", "-2", "abc"):
            status, _, body = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/audit-logs?page={bad_page}",
                headers=self.super_headers,
                body_bytes=b"",
                session_manager=self.session_mgr,
                admin_ids={self.super_admin_id},
                firestore_repo=self.mock_repo,
                audit_service=self.audit_service,
            )
            self.assertEqual(status, 400)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("error"), "invalid_page")

    def test_invalid_page_size_returns_400(self) -> None:
        for bad_ps in ("0", "-3", "xyz"):
            status, _, body = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/audit-logs?page_size={bad_ps}",
                headers=self.super_headers,
                body_bytes=b"",
                session_manager=self.session_mgr,
                admin_ids={self.super_admin_id},
                firestore_repo=self.mock_repo,
                audit_service=self.audit_service,
            )
            self.assertEqual(status, 400)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("error"), "invalid_page_size")

    # -------------------------------------------------------------------------
    # Filtering Tests
    # -------------------------------------------------------------------------

    def test_filter_by_category(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?category=AUTHENTICATION",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 2)
        for item in data["data"]:
            self.assertEqual(item["category"], "AUTHENTICATION")

    def test_filter_by_action(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?action=SETTINGS_UPDATE",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["data"][0]["action"], "SETTINGS_UPDATE")

    def test_filter_by_canonical_actor_id(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?actor_id=webadmin:alice",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["data"][0]["actor_id"], "webadmin:alice")
        self.assertIsNone(data["data"][0]["actor_telegram_id"])

    def test_filter_by_legacy_actor_telegram_id(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?actor_telegram_id=99887766",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 2)
        for item in data["data"]:
            self.assertEqual(item["actor_telegram_id"], 99887766)

    def test_invalid_actor_telegram_id_returns_400(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?actor_telegram_id=not_an_int",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "invalid_actor_telegram_id")

    def test_filter_by_date_range(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?start_date=2026-11-11&end_date=2026-11-16",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 2)
        ids = [item["id"] for item in data["data"]]
        self.assertIn("AUD-LOG-0002", ids)
        self.assertIn("AUD-LOG-0003", ids)

    def test_invalid_date_format_returns_400(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?start_date=bad-date",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "invalid_date_format")

    def test_inverted_date_range_returns_400(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs?start_date=2026-11-20&end_date=2026-11-10",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "invalid_date_range")

    # -------------------------------------------------------------------------
    # Canonical Identity & PII Sanitization Tests
    # -------------------------------------------------------------------------

    def test_non_telegram_actor_telegram_id_remains_none(self) -> None:
        """Non-Telegram actors must have actor_telegram_id=None, never coerced to 0."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs/AUD-LOG-0002",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        entry = data["data"]
        self.assertEqual(entry["actor_id"], "webadmin:alice")
        self.assertIsNone(entry["actor_telegram_id"])

    def test_pii_sanitization_masks_accounts_and_redacts_secrets(self) -> None:
        """Verifies API response scrubs bank accounts, wallet numbers, and secret tokens."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs/AUD-LOG-0003",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        entry = data["data"]
        raw_details = entry["raw_details"]

        # Secrets must be redacted
        self.assertEqual(raw_details.get("secret_token"), "[REDACTED]")
        self.assertNotIn("bearer-secret-xyz-123", json.dumps(entry))

        # Financial accounts must be masked to last 4
        self.assertEqual(raw_details.get("bank_account_number"), "***1234")
        self.assertEqual(raw_details.get("default_wallet_number"), "***5678")
        self.assertNotIn("12345678901234", json.dumps(entry))
        self.assertNotIn("01712345678", json.dumps(entry))

        # Safe metadata must remain intact
        self.assertEqual(raw_details.get("payment_reference"), "TXN-887766")
        self.assertEqual(raw_details.get("amount_minor"), 50000)

    def test_pii_sanitization_redacts_passwords_in_failed_login(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs/AUD-LOG-0004",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        entry = data["data"]
        raw_details = entry["raw_details"]
        self.assertEqual(raw_details.get("raw_password"), "[REDACTED]")
        self.assertNotIn("PlaintextPassword!", json.dumps(entry))

    def test_single_log_not_found_returns_404(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs/AUD-NONEXISTENT",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 404)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "audit_log_not_found")

    # -------------------------------------------------------------------------
    # Read-Only Safety & Error Handling
    # -------------------------------------------------------------------------

    def test_non_get_method_returns_405(self) -> None:
        for m in ("POST", "PUT", "DELETE", "PATCH"):
            status, _, body = handle_admin_api_request(
                method=m,
                path="/api/admin/audit-logs",
                headers=self.super_headers,
                body_bytes=b"{}",
                session_manager=self.session_mgr,
                admin_ids={self.super_admin_id},
                firestore_repo=self.mock_repo,
                audit_service=self.audit_service,
            )
            self.assertEqual(status, 405)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("error"), "method_not_allowed")

    def test_read_only_safety_guarantee(self) -> None:
        """Calling GET /api/admin/audit-logs must never mutate audit logs."""
        initial_count = len(self.mock_audit_storage)
        handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(len(self.mock_audit_storage), initial_count)

    def test_database_error_returns_500(self) -> None:
        failing_svc = MagicMock()
        failing_svc.list_logs_paginated.side_effect = RuntimeError("Firestore query failed")
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/audit-logs",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=failing_svc,
        )
        self.assertEqual(status, 500)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))
        self.assertEqual(data.get("error"), "database_error")


if __name__ == "__main__":
    unittest.main()
