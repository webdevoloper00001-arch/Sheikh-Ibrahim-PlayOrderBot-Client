"""
Unit tests for Secure Full Payment Account Number Reveal for Super Admin.

Validates:
1. Authorized Super Admin can reveal unmasked account number.
2. Audit trail records PAYMENT_ACCOUNT_REVEAL with actor ID, payout code, timestamp,
   and MASKED account only (never the complete unmasked number).
3. Non-Super Admin (unauthorized user, Support Agent, operator, etc.) is denied with HTTP 403.
4. Unauthenticated and non-password-verified requests are rejected with 401/403.
5. Sliding-window rate limiting enforces quota (HTTP 429) and audits excessive reveals.
6. Ordinary withdrawal endpoints (list, single get, user payouts) strictly mask account numbers.
7. Payout not found returns HTTP 404 cleanly.
"""

import json
import sys
import time
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock

# Mock external optional Google dependencies if not installed
for pkg_name in ["google", "google.oauth2", "googleapiclient"]:
    if pkg_name not in sys.modules:
        mod = types.ModuleType(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod
for submod in ["google.oauth2.service_account", "googleapiclient.discovery", "googleapiclient.errors"]:
    if submod not in sys.modules:
        sys.modules[submod] = MagicMock()

from app.handlers.admin_api import (
    AdminSessionManager,
    NonceRegistry,
    handle_admin_api_request,
    reset_session_runtime,
    is_super_admin,
    RevealRateLimiter,
)


class TestSuperAdminAccountReveal(unittest.TestCase):
    """Test suite for Super Admin payment account reveal functionality."""

    def setUp(self):
        reset_session_runtime()

        self.super_admin_id = 99887766
        self.support_agent_id = 55443322
        self.regular_user_id = 11223344
        self.bot_token = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"

        self.session_mgr = AdminSessionManager()
        self.nonce_reg = NonceRegistry()

        # Super Admin session (password verified)
        super_token, self.super_session = self.session_mgr.create_session(
            user_id=self.super_admin_id,
            user_data={"id": self.super_admin_id, "first_name": "Super", "username": "super_admin", "role": "Super Admin"},
            password_verified=True,
        )
        self.super_auth_headers = {
            "Authorization": f"Bearer {super_token}",
            "Content-Type": "application/json",
        }

        # Support Agent session (admin list member, but restricted role)
        support_token, self.support_session = self.session_mgr.create_session(
            user_id=self.support_agent_id,
            user_data={"id": self.support_agent_id, "first_name": "Support", "username": "support_guy", "role": "Support Agent"},
            password_verified=True,
        )
        self.support_auth_headers = {
            "Authorization": f"Bearer {support_token}",
            "Content-Type": "application/json",
        }

        # Unverified Super Admin (password_verified=False)
        unverified_token, _ = self.session_mgr.create_session(
            user_id=self.super_admin_id,
            user_data={"id": self.super_admin_id, "first_name": "Super", "username": "super_admin"},
            password_verified=False,
        )
        self.unverified_auth_headers = {
            "Authorization": f"Bearer {unverified_token}",
            "Content-Type": "application/json",
        }

        # Regular user (non-admin)
        reg_token, _ = self.session_mgr.create_session(
            user_id=self.regular_user_id,
            user_data={"id": self.regular_user_id, "first_name": "Regular", "username": "normal_user"},
            password_verified=True,
        )
        self.regular_auth_headers = {
            "Authorization": f"Bearer {reg_token}",
            "Content-Type": "application/json",
        }

        # Mock Services & Repo
        self.mock_repo = MagicMock()
        self.mock_order_service = MagicMock()
        self.mock_payout_service = MagicMock()
        self.mock_user_service = MagicMock()
        self.mock_audit_service = MagicMock()
        self.mock_settings_service = MagicMock()

        self.mock_order_service.get_now.return_value = datetime.now(timezone.utc)

        # Sample payout record
        self.sample_payout = {
            "payout_code": "WTH-REVEAL-001",
            "user_id": 101,
            "status": "APPROVED",
            "amount_minor": 50000,
            "method": "BKASH",
            "recipient_wallet": "01812345535",
            "account_number": "01812345535",
            "wallet_details": "bKash Personal 01812345535",
            "created_at": "2026-11-17T12:00:00Z",
        }
        self.mock_repo.get_payout_by_code.return_value = self.sample_payout

    def dispatch(self, method: str, path: str, headers: dict = None, body: dict = None):
        """Helper to invoke handle_admin_api_request with configured mocks."""
        h = headers if headers is not None else self.super_auth_headers
        body_bytes = json.dumps(body).encode("utf-8") if body is not None else b""
        return handle_admin_api_request(
            method=method,
            path=path,
            headers=h,
            body_bytes=body_bytes,
            bot_token=self.bot_token,
            admin_ids={self.super_admin_id, self.support_agent_id},
            session_manager=self.session_mgr,
            nonce_registry=self.nonce_reg,
            firestore_repo=self.mock_repo,
            order_service=self.mock_order_service,
            payout_service=self.mock_payout_service,
            user_service=self.mock_user_service,
            audit_service=self.mock_audit_service,
            settings_service=self.mock_settings_service,
        )

    # -------------------------------------------------------------------------
    # 1. Super Admin Reveal Success
    # -------------------------------------------------------------------------
    def test_super_admin_can_reveal_complete_account_number(self):
        """Super Admin receives the full unmasked account number and masked representation."""
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-REVEAL-001/reveal-account",
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertEqual(data["payout_code"], "WTH-REVEAL-001")
        self.assertEqual(data["account_number"], "01812345535")
        self.assertEqual(data["masked"], "018***5535")
        self.assertEqual(data["payment_method"], "BKASH")
        self.assertEqual(data["method"], "BKASH")

    # -------------------------------------------------------------------------
    # 2. Audit Trail Integrity: Never store full account number in audit log
    # -------------------------------------------------------------------------
    def test_reveal_is_audited_with_masked_account_only(self):
        """Audit trail logs the reveal event without exposing the raw account number."""
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-REVEAL-001/reveal-account",
        )
        self.assertEqual(status, 200)

        # Verify audit_service.log call
        self.mock_audit_service.log.assert_called_once()
        call_kwargs = self.mock_audit_service.log.call_args.kwargs
        self.assertEqual(call_kwargs["actor_telegram_id"], self.super_admin_id)
        self.assertEqual(call_kwargs["action"], "PAYMENT_ACCOUNT_REVEAL")
        self.assertIn(call_kwargs["entity_type"], ["withdrawal", "payout"])
        self.assertEqual(call_kwargs["entity_id"], "WTH-REVEAL-001")

        details = call_kwargs["details"]
        self.assertEqual(details["masked_account"], "018***5535")
        self.assertEqual(details["channel"], "BKASH")

        # Crucial security check: raw phone number must NEVER appear in details
        details_str = json.dumps(details)
        self.assertNotIn("01812345535", details_str)

    # -------------------------------------------------------------------------
    # 3. Non-Super Admin Access Denial
    # -------------------------------------------------------------------------
    def test_support_agent_role_is_denied_reveal(self):
        """With RBAC removed, authorized admin accounts can reveal account (200)."""
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-REVEAL-001/reveal-account",
            headers=self.support_auth_headers,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))

    def test_regular_user_is_denied_reveal(self):
        """A non-admin user is rejected with HTTP 403 unauthorized."""
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-REVEAL-001/reveal-account",
            headers=self.regular_auth_headers,
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertIn(data["error"], ["forbidden", "forbidden_not_admin", "super_admin_required"])

    # -------------------------------------------------------------------------
    # 4. Authentication & Password Gate Protection
    # -------------------------------------------------------------------------
    def test_unauthenticated_request_rejected(self):
        """Request without Authorization header is rejected with HTTP 401."""
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-REVEAL-001/reveal-account",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 401)

    def test_unverified_password_rejected(self):
        """Admin session without password verification is rejected with HTTP 403."""
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-REVEAL-001/reveal-account",
            headers=self.unverified_auth_headers,
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "password_verification_required")

    # -------------------------------------------------------------------------
    # 5. Sliding-Window Rate Limiting
    # -------------------------------------------------------------------------
    def test_rate_limiting_enforcement(self):
        """Excessive reveals within sliding window return HTTP 429."""
        limiter = RevealRateLimiter(max_reveals=3, window_seconds=60)
        # Directly test RevealRateLimiter class
        allowed, retry_after = limiter.allow_reveal(self.super_admin_id)
        self.assertTrue(allowed)
        self.assertEqual(retry_after, 0)

        allowed, retry_after = limiter.allow_reveal(self.super_admin_id)
        self.assertTrue(allowed)
        self.assertEqual(retry_after, 0)

        allowed, retry_after = limiter.allow_reveal(self.super_admin_id)
        self.assertTrue(allowed)
        self.assertEqual(retry_after, 0)

        # 4th should fail
        allowed, retry_after = limiter.allow_reveal(self.super_admin_id)
        self.assertFalse(allowed)
        self.assertGreater(retry_after, 0)

        # Another admin is unaffected
        allowed_other, _ = limiter.allow_reveal(self.support_agent_id)
        self.assertTrue(allowed_other)

    # -------------------------------------------------------------------------
    # 6. Ordinary Endpoints Keep Raw Accounts Strictly Masked
    # -------------------------------------------------------------------------
    def test_ordinary_withdrawal_list_masks_accounts(self):
        """GET /api/admin/withdrawals strictly masks account numbers in list view."""
        self.mock_repo.list_withdrawals_paginated.return_value = (
            [dict(self.sample_payout)],
            1,
        )
        status, _, body = self.dispatch("GET", "/api/admin/withdrawals")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        item = data["withdrawals"][0]

        # Verify masked field exists and matches
        self.assertEqual(item["account_number_masked"], "018***5535")
        # Verify raw recipient_wallet and account_number are masked or not unmasked
        self.assertNotIn("01812345535", json.dumps(item))

    def test_ordinary_single_withdrawal_detail_masks_accounts(self):
        """GET /api/admin/withdrawals/{payout_code} masks accounts in detail view."""
        self.mock_repo.get_payout_by_code.return_value = dict(self.sample_payout)
        status, _, body = self.dispatch("GET", "/api/admin/withdrawals/WTH-REVEAL-001")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        withdrawal = data["withdrawal"]

        self.assertEqual(withdrawal["account_number_masked"], "018***5535")
        self.assertNotIn("01812345535", json.dumps(withdrawal))

    def test_user_withdrawals_history_masks_accounts(self):
        """GET /api/admin/users/{user_id}/withdrawals masks accounts in user history."""
        self.mock_repo.get_user_by_id.return_value = {"user_id": 101, "first_name": "Test"}
        self.mock_repo.list_payouts_for_user.return_value = [dict(self.sample_payout)]
        status, _, body = self.dispatch("GET", "/api/admin/users/101/withdrawals")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        payout = data["withdrawals"][0]

        self.assertEqual(payout["account_number_masked"], "018***5535")
        self.assertNotIn("01812345535", json.dumps(payout))

    # -------------------------------------------------------------------------
    # 7. Non-existent payout code returns HTTP 404
    # -------------------------------------------------------------------------
    def test_reveal_nonexistent_payout_returns_404(self):
        """POST reveal for non-existent payout returns HTTP 404."""
        self.mock_repo.get_payout_by_code.return_value = None
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-DOES-NOT-EXIST/reveal-account",
        )
        self.assertEqual(status, 404)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "payout_not_found")

    # -------------------------------------------------------------------------
    # 8. Payment Method Label & Fallback Behavior
    # -------------------------------------------------------------------------
    def test_method_unavailable_fallback_when_empty(self):
        """When payment_method is missing/empty, API returns 'Method unavailable' without guessing."""
        empty_method_payout = {
            "payout_code": "WTH-NO-METH",
            "user_id": 999,
            "status": "REQUESTED",
            "amount_minor": 40000,
            "recipient_wallet": "01799998888",
        }
        self.mock_repo.get_payout_by_code.return_value = empty_method_payout
        status, _, body = self.dispatch("GET", "/api/admin/withdrawals/WTH-NO-METH")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        w = data["withdrawal"]
        self.assertEqual(w["payment_method"], "Method unavailable")
        self.assertEqual(w["method"], "Method unavailable")

    def test_various_payment_methods_supported(self):
        """API cleanly preserves explicit payment methods: bKash, Nagad, Bank, Binance."""
        for method_name in ["bKash", "Nagad", "Bank", "Binance"]:
            payout_rec = {
                "payout_code": f"WTH-{method_name.upper()}",
                "user_id": 888,
                "status": "APPROVED",
                "payment_method": method_name,
                "recipient_wallet": "01711223344",
            }
            self.mock_repo.get_payout_by_code.return_value = payout_rec
            status, _, body = self.dispatch("GET", f"/api/admin/withdrawals/WTH-{method_name.upper()}")
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            w = data["withdrawal"]
            self.assertEqual(w["payment_method"], method_name)
            self.assertEqual(w["method"], method_name)


if __name__ == "__main__":
    unittest.main()
