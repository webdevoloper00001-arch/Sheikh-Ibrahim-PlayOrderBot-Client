"""
PlayOrderBot — Phase 3, Milestone 3.1: Full User Profile REST API & Privacy Masking Engine Tests.

Validates:
1. Authentication & Session RBAC:
   - Missing / invalid bearer token -> 401.
   - Unverified password / 2FA session -> 403.
   - Valid Super Admin session -> authorized for unmasked data.
   - Valid Auditor / Support Agent session -> authorized only for masked data.
2. Profile Data Retrieval & Role-Based Masking:
   - Existing user returns 200 with full financial summary in integer paisa.
   - Missing user returns 404 with standardized error response.
   - Super Admin receives unmasked payment credentials (bKash, Nagad, Bank, Binance UID).
   - Auditor receives masked credentials (e.g. '***5678', '***9012').
   - Support Agent receives masked credentials.
   - Frontend parameters/headers cannot spoof Super Admin privileges.
3. Authoritative Audit Trail Logging:
   - Generates 'USER_PROFILE_INSPECTED' event under 'USER' category.
   - Canonical actor ID and target entity ID recorded.
   - Access mode ('unmasked' vs 'masked') recorded.
   - No raw account numbers or secrets stored in audit details.
4. Read-Only Invariant:
   - User document, balances, orders, and ledger transactions remain strictly unmodified.
   - Non-GET methods rejected with 405 Method Not Allowed.
5. Frontend API Client Contract:
   - usersApi.getFullProfile(userId) follows apiClient conventions.
   - withdrawalsApi.revealAccount(payoutCode) remains intact.
"""

from decimal import Decimal
import json
import re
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


class TestAdminUserProfileAPI(unittest.TestCase):
    def setUp(self) -> None:
        reset_session_runtime()

        self.super_admin_id = 99887766
        self.auditor_id = 44332211
        self.support_agent_id = 55443322
        self.unauthorized_user_id = 11223344
        self.target_user_id = 10001
        self.missing_user_id = 99999

        self.session_mgr = AdminSessionManager()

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

        # Support Agent session (verified)
        support_tok, self.support_session = self.session_mgr.create_session(
            user_id=self.support_agent_id,
            user_data={"id": self.support_agent_id, "username": "support_user", "role": "Support Agent"},
            password_verified=True,
        )
        self.support_headers = {
            "Authorization": f"Bearer {support_tok}",
            "Content-Type": "application/json",
        }

        # Unverified session (password_verified=False)
        unver_tok, self.unver_session = self.session_mgr.create_session(
            user_id=self.super_admin_id,
            user_data={"id": self.super_admin_id, "username": "super_admin", "role": "Super Admin"},
            password_verified=False,
        )
        self.unverified_headers = {
            "Authorization": f"Bearer {unver_tok}",
            "Content-Type": "application/json",
        }

        # In-memory mock repositories and stores
        self.mock_user_doc = {
            "id": self.target_user_id,
            "telegram_id": self.target_user_id,
            "username": "customer_target",
            "first_name": "Target",
            "last_name": "User",
            "display_name": "Target User",
            "status": "ACTIVE",
            "created_at": "2026-10-15 10:00:00",
            "registered_at": "2026-10-15 10:00:00",
            "language": "bn",
            "referred_by": 98765,
            "referral_code": "REF-10001",
        }

        self.mock_payment_methods = {
            "bkash": "01712345678",
            "nagad": "01812345678",
            "cellfin": "01912345678",
            "bank": "123456789012",
            "bank_account_holder": "Target User",
            "bank_name": "Islami Bank Bangladesh",
            "bank_account_number": "123456789012",
            "binance_uid": "987654321",
            "binance_username": "target_binance",
            "preferred_method": "bkash",
        }

        self.mock_balance = {
            "available_paisa": 15000,
            "reserved_paisa": 5000,
            "lifetime_paid_paisa": 80000,
            "lifetime_earned_paisa": 100000,
        }

        self.mock_orders = [
            {
                "order_code": "ORD-001",
                "order_id": "GPA.1234-5678-9012-00001",
                "status": "APPROVED",
                "amount_minor": 50000,
                "reward_minor": 12000,
                "recipient_wallet": "01712345678",
                "created_at": "2026-11-01 12:00:00",
            },
            {
                "order_code": "ORD-002",
                "order_id": "GPA.1234-5678-9012-00002",
                "status": "REJECTED",
                "amount_minor": 30000,
                "reward_minor": 0,
                "created_at": "2026-11-02 12:00:00",
            },
            {
                "order_code": "ORD-003",
                "order_id": "GPA.1234-5678-9012-00003",
                "status": "PENDING_REVIEW",
                "amount_minor": 20000,
                "reward_minor": 5000,
                "created_at": "2026-11-03 12:00:00",
            },
        ]

        self.mock_withdrawals = [
            {
                "payout_code": "WTH-001",
                "status": "PAID",
                "amount_minor": 25000,
                "method": "bkash",
                "payment_method": "bkash",
                "recipient_wallet": "01712345678",
                "account_number": "01712345678",
                "created_at": "2026-11-05 14:00:00",
            }
        ]

        # Setup mock repo
        self.mock_repo = MagicMock()
        self.mock_repo.get_user_by_telegram_id.side_effect = lambda uid: dict(self.mock_user_doc) if uid == self.target_user_id else None
        self.mock_repo.get_user_by_id.side_effect = lambda uid: dict(self.mock_user_doc) if uid == self.target_user_id else None
        self.mock_repo.get_user.side_effect = lambda uid: dict(self.mock_user_doc) if uid == self.target_user_id else None
        self.mock_repo.get_user_payment_methods.side_effect = lambda uid: dict(self.mock_payment_methods) if uid == self.target_user_id else {}
        self.mock_repo.get_user_balance.side_effect = lambda uid: dict(self.mock_balance) if uid == self.target_user_id else {}
        self.mock_repo.list_orders_for_user.side_effect = lambda uid, limit=100: [dict(o) for o in self.mock_orders] if uid == self.target_user_id else []
        self.mock_repo.list_payouts_for_user.side_effect = lambda uid, limit=50: [dict(w) for w in self.mock_withdrawals] if uid == self.target_user_id else []
        self.mock_repo.count_referrals.side_effect = lambda uid: 3 if uid == self.target_user_id else 0

        # Setup AuditService with mock storage
        self.mock_audit_store = {}
        self.audit_dao = AuditDAO(mock_storage=self.mock_audit_store)
        self.audit_service = AuditService(audit_dao=self.audit_dao)

    # =========================================================================
    # 1. AUTHENTICATION & ACCESS CONTROL TESTS
    # =========================================================================

    def test_auth_missing_token_returns_401(self):
        """Missing Authorization header returns 401 Unauthorized."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers={},
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 401)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))

    def test_auth_invalid_token_returns_401(self):
        """Invalid Bearer token returns 401 Unauthorized."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers={"Authorization": "Bearer invalid-garbage-token-12345"},
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 401)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))

    def test_auth_unverified_password_session_rejected_403(self):
        """Unverified password / 2FA session returns 403 Forbidden."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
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

    def test_auth_valid_super_admin_session_authorized(self):
        """Valid Super Admin session is successfully authorized with 200 OK."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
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
        self.assertEqual(data.get("privacy_mode"), "unmasked")

    def test_auth_valid_auditor_session_authorized_masked(self):
        """Valid Auditor session is authorized with 200 OK in masked privacy mode."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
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
        self.assertEqual(data.get("privacy_mode"), "masked")

    def test_auth_valid_support_agent_session_authorized_masked(self):
        """Valid Support Agent session is authorized with 200 OK in masked privacy mode."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.support_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.support_agent_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("privacy_mode"), "masked")

    # =========================================================================
    # 2. PROFILE RETRIEVAL & ROLE-BASED MASKING TESTS
    # =========================================================================

    def test_profile_existing_user_returns_200(self):
        """Existing user returns 200 with full financial summary in integer paisa."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        profile = data["profile"]
        self.assertEqual(profile["user_id"], self.target_user_id)
        self.assertEqual(profile["telegram_id"], self.target_user_id)
        self.assertEqual(profile["username"], "customer_target")
        self.assertEqual(profile["status"], "ACTIVE")

        fin = profile["financial_summary"]
        self.assertEqual(fin["available_paisa"], 15000)
        self.assertEqual(fin["available_bdt"], 150.0)
        self.assertEqual(fin["reserved_paisa"], 5000)
        self.assertEqual(fin["reserved_bdt"], 50.0)
        self.assertEqual(fin["lifetime_paid_paisa"], 80000)
        self.assertEqual(fin["lifetime_paid_bdt"], 800.0)

    def test_profile_missing_user_returns_404(self):
        """Missing user ID returns 404 with standardized error response."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.missing_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 404)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", True))
        self.assertEqual(data.get("error"), "user_not_found")

    def test_profile_super_admin_receives_unmasked_payment_methods(self):
        """Super Admin receives complete unmasked payment accounts and Binance UID."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["privacy_mode"], "unmasked")

        methods = data["profile"]["payment_methods"]
        self.assertEqual(methods["bkash"], "01712345678")
        self.assertEqual(methods["nagad"], "01812345678")
        self.assertEqual(methods["cellfin"], "01912345678")
        self.assertEqual(methods["bank_account_number"], "123456789012")
        self.assertEqual(methods["binance_uid"], "987654321")
        self.assertEqual(methods["bank_name"], "Islami Bank Bangladesh")
        self.assertEqual(methods["bank_account_holder"], "Target User")

    def test_profile_auditor_receives_masked_payment_details(self):
        """Auditor receives strictly masked payment accounts preserving only safe suffixes."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.auditor_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.auditor_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["privacy_mode"], "masked")

        methods = data["profile"]["payment_methods"]
        self.assertEqual(methods["bkash"], "***5678")
        self.assertEqual(methods["nagad"], "***5678")
        self.assertEqual(methods["cellfin"], "***5678")
        self.assertEqual(methods["bank_account_number"], "***9012")
        self.assertEqual(methods["binance_uid"], "***4321")
        self.assertEqual(methods["bank_name"], "Islami Bank Bangladesh")
        self.assertEqual(methods["bank_account_holder"], "Target User")

        # Raw account number must NOT appear anywhere in payload
        raw_json = json.dumps(data)
        self.assertNotIn("01712345678", raw_json)
        self.assertNotIn("01812345678", raw_json)
        self.assertNotIn("123456789012", raw_json)
        self.assertNotIn("987654321", raw_json)

    def test_profile_support_agent_receives_masked_payment_details(self):
        """Support Agent receives strictly masked payment accounts."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.support_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.support_agent_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["privacy_mode"], "masked")

        methods = data["profile"]["payment_methods"]
        self.assertEqual(methods["bkash"], "***5678")
        self.assertEqual(methods["nagad"], "***5678")
        self.assertEqual(methods["bank_account_number"], "***9012")

        raw_json = json.dumps(data)
        self.assertNotIn("01712345678", raw_json)
        self.assertNotIn("123456789012", raw_json)

    def test_profile_frontend_query_role_override_rejected(self):
        """Frontend parameters and headers cannot override server-verified role."""
        status, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile?is_super_admin=true&role=Super+Admin",
            headers={
                **self.support_headers,
                "X-Role": "Super Admin",
                "X-Super-Admin": "true",
            },
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.support_agent_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        # Server must strictly enforce masking regardless of client-supplied claims
        self.assertEqual(data["privacy_mode"], "masked")
        self.assertEqual(data["profile"]["payment_methods"]["bkash"], "***5678")
        self.assertNotIn("01712345678", json.dumps(data))

    # =========================================================================
    # 3. AUTHORITATIVE AUDIT TRAIL LOGGING TESTS
    # =========================================================================

    def test_audit_event_user_profile_inspected_logged_on_success(self):
        """Successful full profile inspection creates 'USER_PROFILE_INSPECTED' event."""
        initial_count = len(self.mock_audit_store)
        status, _, _ = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(self.mock_audit_store), initial_count + 1)

        latest_log = list(self.mock_audit_store.values())[-1]
        self.assertEqual(latest_log["action"], "USER_PROFILE_INSPECTED")
        self.assertEqual(latest_log["category"], "USER")
        self.assertEqual(latest_log["entity_type"], "user")
        self.assertEqual(latest_log["entity_id"], str(self.target_user_id))

    def test_audit_event_actor_id_correct(self):
        """Audit event captures the authenticated admin's canonical actor ID."""
        handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        latest_log = list(self.mock_audit_store.values())[-1]
        self.assertEqual(latest_log["actor_id"], f"telegram:{self.super_admin_id}")
        self.assertEqual(latest_log["actor_telegram_id"], self.super_admin_id)

    def test_audit_event_masking_mode_recorded_correctly(self):
        """Audit details record whether inspection was unmasked (Super Admin) or masked (Auditor)."""
        # Super Admin inspection
        handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        super_log = list(self.mock_audit_store.values())[-1]
        super_details = json.loads(super_log["details"]) if isinstance(super_log["details"], str) else super_log["details"]
        self.assertEqual(super_details["mode"], "unmasked")

        # Auditor inspection
        handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.auditor_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id, self.auditor_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        auditor_log = list(self.mock_audit_store.values())[-1]
        auditor_details = json.loads(auditor_log["details"]) if isinstance(auditor_log["details"], str) else auditor_log["details"]
        self.assertEqual(auditor_details["mode"], "masked")

    def test_audit_event_no_raw_payment_in_audit_details(self):
        """Audit details strictly never contain raw payment account numbers or auth secrets."""
        handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        latest_log = list(self.mock_audit_store.values())[-1]
        raw_log_str = json.dumps(latest_log)
        self.assertNotIn("01712345678", raw_log_str)
        self.assertNotIn("123456789012", raw_log_str)
        self.assertNotIn("987654321", raw_log_str)

    # =========================================================================
    # 4. READ-ONLY INVARIANT TESTS
    # =========================================================================

    def test_readonly_user_balance_unchanged(self):
        """Asserts user balances are not modified during full profile inspection."""
        orig_bal = dict(self.mock_balance)
        handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(self.mock_balance, orig_bal)

    def test_readonly_ledger_transaction_count_unchanged(self):
        """Asserts ledger transaction count remains strictly unchanged during full profile inspection."""
        mock_ledger_store = {"TX-001": {"id": "TX-001"}}
        mock_ledger_dao = MagicMock()
        mock_ledger_dao.count_transactions.return_value = 1
        self.mock_repo.ledger_dao = mock_ledger_dao

        handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        # Ensure no write/append/insert methods were called on ledger DAO
        self.assertFalse(mock_ledger_dao.append_transaction.called)
        self.assertFalse(mock_ledger_dao.post_journal.called if hasattr(mock_ledger_dao, "post_journal") else False)

    def test_readonly_user_document_unchanged(self):
        """Asserts user document attributes are not modified during full profile inspection."""
        orig_user = dict(self.mock_user_doc)
        handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(self.mock_user_doc, orig_user)

    def test_readonly_order_records_unchanged(self):
        """Asserts order records are not modified during full profile inspection."""
        orig_orders = [dict(o) for o in self.mock_orders]
        handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.super_headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.mock_repo,
            audit_service=self.audit_service,
        )
        self.assertEqual(self.mock_orders, orig_orders)

    def test_readonly_non_get_methods_rejected_405(self):
        """Asserts non-GET HTTP methods (POST, PUT, DELETE) are rejected with 405 Method Not Allowed."""
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            status, _, body = handle_admin_api_request(
                method=method,
                path=f"/api/admin/users/{self.target_user_id}/full-profile",
                headers=self.super_headers,
                body_bytes=b"",
                session_manager=self.session_mgr,
                admin_ids={self.super_admin_id},
                firestore_repo=self.mock_repo,
                audit_service=self.audit_service,
            )
            self.assertEqual(status, 405, f"Expected 405 for {method}, got {status}")
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("error"), "method_not_allowed")

    # =========================================================================
    # 5. FRONTEND API CLIENT INTEGRATION CONTRACT
    # =========================================================================

    def test_frontend_client_api_definition(self):
        """Verifies web/src/api/client.js contains usersApi.getFullProfile and revealAccount."""
        with open("web/src/api/client.js", "r", encoding="utf-8") as f:
            content = f.read()

        # Check usersApi.getFullProfile
        self.assertIn("async getFullProfile(userId)", content)
        self.assertIn("/api/admin/users/${encodeURIComponent(userId)}/full-profile", content)

        # Check existing revealAccount is preserved
        self.assertIn("async revealAccount(payoutCode)", content)
        self.assertIn("/api/admin/withdrawals/${encodeURIComponent(payoutCode)}/reveal-account", content)


if __name__ == "__main__":
    unittest.main()
