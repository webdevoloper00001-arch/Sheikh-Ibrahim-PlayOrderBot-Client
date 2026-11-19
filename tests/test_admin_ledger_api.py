"""
PlayOrderBot — Unit & Integration Tests for Admin Ledger REST API.
Validates:
1. Authentication & RBAC enforcement (401 unauthenticated, 401 expired, 403 unauthorized role).
2. Super Admin and Auditor permissions grant access.
3. Pagination, limits, and boundary clamping.
4. Filter validation (user_id, account_id, entry_type, status, date ranges).
5. Integer minor-unit precision and Decimal-based BDT conversion.
6. Single entry detail lookup and 404 handling.
7. Database error handling (returns 500 without converting failure to empty results).
8. Strict read-only safety (zero financial mutations or side effects).
"""

import json
import time
import unittest
from unittest.mock import MagicMock

from app.database.daos.ledger_dao import LedgerDAO
from app.handlers.admin_api import (
    AdminSessionManager,
    NonceRegistry,
    handle_admin_api_request,
    reset_session_runtime,
)
from app.services.ledger_service import LedgerService


class TestAdminLedgerAPI(unittest.TestCase):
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

        # Mock storage for LedgerDAO
        self.mock_ledger_storage = {}
        self.ledger_dao = LedgerDAO(mock_storage=self.mock_ledger_storage)
        self.mock_repo = MagicMock()
        self.mock_repo.ledger_dao = self.ledger_dao
        self.mock_repo.config = MagicMock()
        self.mock_repo.config.pagination_max_limit = 100
        self.ledger_service = LedgerService(ledger_dao=self.ledger_dao)

        # Seed sample ledger entries
        self._seed_sample_entries()

    def _seed_sample_entries(self) -> None:
        entries = [
            {
                "entry_code": "TX-CRD-0001",
                "user_id": 1001,
                "account_id": "telegram:1001",
                "entry_type": "ORDER_CREDIT",
                "amount_minor": 6000,
                "currency": "BDT",
                "status": "COMPLETED",
                "created_at": "2026-11-10 10:00:00",
                "created_by": "SYSTEM",
                "reason": "Reward for order ORD-1001",
            },
            {
                "entry_code": "TX-RSV-0002",
                "user_id": 1001,
                "account_id": "telegram:1001",
                "entry_type": "PAYOUT_RESERVATION",
                "amount_minor": 5000,
                "currency": "BDT",
                "status": "COMPLETED",
                "created_at": "2026-11-12 12:00:00",
                "created_by": "SYSTEM",
                "reason": "Payout reservation PAY-2001",
            },
            {
                "entry_code": "TX-CRD-0003",
                "user_id": 1002,
                "account_id": "telegram:1002",
                "entry_type": "ORDER_CREDIT",
                "amount_minor": 12000,
                "currency": "BDT",
                "status": "COMPLETED",
                "created_at": "2026-11-15 15:30:00",
                "created_by": "SYSTEM",
                "reason": "Reward for order ORD-1002",
            },
            {
                "entry_code": "TX-ADJ-0004",
                "user_id": 1003,
                "account_id": "telegram:1003",
                "entry_type": "ADMIN_ADJUSTMENT",
                "amount_minor": 2500,
                "currency": "BDT",
                "status": "COMPLETED",
                "created_at": "2026-11-17 09:00:00",
                "created_by": "admin_99887766",
                "reason": "Goodwill balance credit",
            },
        ]
        for e in entries:
            self.ledger_dao.append_entry(e)

    # -------------------------------------------------------------------------
    # Authentication & RBAC Tests
    # -------------------------------------------------------------------------

    def test_unauthenticated_request_returns_401(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger",
            headers={"Content-Type": "application/json"},
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 401)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))

    def test_expired_session_returns_401(self) -> None:
        now = time.time()
        # Fast forward past session idle timeout
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger",
            headers=self.super_headers,
            body_bytes=b"",
            now_ts=now + 700000.0,
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 401)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))

    def test_unverified_password_session_returns_403(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger",
            headers=self.unverified_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "password_verification_required")

    def test_unauthorized_role_returns_403(self) -> None:
        """Support agents have orders & disputes access only; ledger access is denied."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger",
            headers=self.support_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.support_agent_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "forbidden_insufficient_permissions")

    def test_super_admin_can_access_ledger(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("total"), 4)

    def test_auditor_role_can_access_ledger(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger",
            headers=self.auditor_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.auditor_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("total"), 4)

    def test_tampered_role_in_query_cannot_elevate(self) -> None:
        """User-supplied role in query string cannot bypass server-side session role."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?role=Super+Admin",
            headers=self.support_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.support_agent_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 403)

    # -------------------------------------------------------------------------
    # Pagination & Limit Tests
    # -------------------------------------------------------------------------

    def test_pagination_defaults_and_metadata(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?page=1&page_size=2",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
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

    def test_pagination_page_two(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?page=2&page_size=2",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(len(data["data"]), 2)
        pagination = data["pagination"]
        self.assertEqual(pagination["page"], 2)
        self.assertFalse(pagination["has_next"])
        self.assertTrue(pagination["has_prev"])

    def test_page_size_max_limit_clamping(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?page=1&page_size=5000",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertLessEqual(data["pagination"]["page_size"], 100)

    def test_invalid_page_number_returns_400(self) -> None:
        for bad_page in ("0", "-1", "abc"):
            status, _, body = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/ledger?page={bad_page}",
                headers=self.super_headers,
                body_bytes=b"",
                session_manager=self.session_mgr,
                admin_ids={self.super_admin_id},
                firestore_repo=self.mock_repo,
                ledger_service=self.ledger_service,
            )
            self.assertEqual(status, 400)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("error"), "invalid_page")

    def test_invalid_page_size_returns_400(self) -> None:
        for bad_ps in ("0", "-5", "xyz"):
            status, _, body = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/ledger?page_size={bad_ps}",
                headers=self.super_headers,
                body_bytes=b"",
                session_manager=self.session_mgr,
                admin_ids={self.super_admin_id},
                firestore_repo=self.mock_repo,
                ledger_service=self.ledger_service,
            )
            self.assertEqual(status, 400)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("error"), "invalid_page_size")

    # -------------------------------------------------------------------------
    # Filtering Tests
    # -------------------------------------------------------------------------

    def test_filter_by_user_id(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?user_id=1001",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 2)
        for item in data["data"]:
            self.assertEqual(item["user_id"], 1001)

    def test_invalid_user_id_returns_400(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?user_id=non_numeric",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "invalid_user_id")

    def test_filter_by_entry_type(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?entry_type=ORDER_CREDIT",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 2)
        for item in data["data"]:
            self.assertEqual(item["entry_type"], "ORDER_CREDIT")

    def test_filter_by_date_range(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?start_date=2026-11-11&end_date=2026-11-16",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 2)
        codes = [item["entry_code"] for item in data["data"]]
        self.assertIn("TX-RSV-0002", codes)
        self.assertIn("TX-CRD-0003", codes)

    def test_invalid_date_format_returns_400(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?start_date=invalid-date",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "invalid_date_format")

    def test_inverted_date_range_returns_400(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger?start_date=2026-11-20&end_date=2026-11-10",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "invalid_date_range")

    # -------------------------------------------------------------------------
    # Minor Units & Single Entry Lookup
    # -------------------------------------------------------------------------

    def test_integer_minor_units_preservation(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger/TX-CRD-0001",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        entry = data["data"]
        self.assertIsInstance(entry["amount_minor"], int)
        self.assertEqual(entry["amount_minor"], 6000)
        self.assertEqual(entry["amount_bdt"], 60.0)

    def test_entry_not_found_returns_404(self) -> None:
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger/TX-NONEXISTENT",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status, 404)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "ledger_entry_not_found")

    # -------------------------------------------------------------------------
    # Read-Only Safety & Method Not Allowed
    # -------------------------------------------------------------------------

    def test_non_get_method_returns_405(self) -> None:
        for m in ("POST", "PUT", "DELETE", "PATCH"):
            status, _, body = handle_admin_api_request(
                method=m,
                path="/api/admin/ledger",
                headers=self.super_headers,
                body_bytes=b"{}",
                session_manager=self.session_mgr,
                admin_ids={self.super_admin_id},
                firestore_repo=self.mock_repo,
                ledger_service=self.ledger_service,
            )
            self.assertEqual(status, 405)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("error"), "method_not_allowed")

    def test_read_only_safety_guarantee(self) -> None:
        """Calling GET /api/admin/ledger must never mutate storage or create new entries."""
        initial_count = len(self.mock_ledger_storage)
        handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(len(self.mock_ledger_storage), initial_count)

    def test_database_error_returns_500(self) -> None:
        """Database errors must return 500 without converting failure into false empty success."""
        failing_svc = MagicMock()
        failing_svc.list_entries_paginated.side_effect = RuntimeError("Firestore unavailable")
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/ledger",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=failing_svc,
        )
        self.assertEqual(status, 500)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))
        self.assertEqual(data.get("error"), "database_error")


if __name__ == "__main__":
    unittest.main()
