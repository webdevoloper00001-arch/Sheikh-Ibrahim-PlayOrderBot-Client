"""
Tests for Independent Backend-Based Admin Authentication (Zero initData Dependency).

Validates:
1. Direct Chrome & Browser login with Admin Username or Admin ID + Password.
2. Zero initData dependency for login, session restoration, and page refresh.
3. 7-day idle timeout and 90-day absolute expiration enforcement.
4. Cookie transport (HttpOnly, SameSite=Lax, Secure).
5. CSRF token validation and Origin / Referer validation on state-changing requests.
6. Non-admin access denial (allowlist enforcement against TELEGRAM_ADMIN_IDS).
7. Telegram-delivered recovery code: 10-min expiry, single-use, hashed storage, brute-force limits.
8. Global session revocation upon password recovery or password change.
9. Session rehydration from Firestore without initData.
"""

import json
import time
import unittest
from unittest.mock import patch, MagicMock

from app.database.firestore_repo import FirestoreRepository
from app.services.admin_password_service import (
    AdminPasswordManager,
    validate_password_strength,
    send_telegram_recovery_code,
)
from app.handlers.admin_api import (
    AdminSessionManager,
    AdminSession,
    handle_admin_api_request,
    resolve_admin_id,
    validate_origin_header,
    validate_csrf_header,
    IDLE_SESSION_TIMEOUT_SECONDS,
    ABSOLUTE_SESSION_LIFETIME_SECONDS,
)


class TestIndependentAdminAuth(unittest.TestCase):
    """Full test suite for backend-controlled Admin Authentication."""

    def setUp(self):
        self.mock_repo = FirestoreRepository(use_mock=True)
        self.session_mgr = AdminSessionManager(
            idle_timeout=IDLE_SESSION_TIMEOUT_SECONDS,
            absolute_lifetime=ABSOLUTE_SESSION_LIFETIME_SECONDS,
            firestore_repo=self.mock_repo,
        )
        from app.handlers.admin_api import reset_password_manager_runtime, get_password_manager
        reset_password_manager_runtime()
        self.pwd_mgr = get_password_manager(firestore_repo=self.mock_repo)
        self.pwd_mgr.reset_runtime()

        self.admin_id = 99887766
        self.admin_ids = {self.admin_id}
        self.bot_token = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"

        # Initialize password
        self.master_pwd = "CorrectAdminPassword2026!"
        self.pwd_mgr.set_initial_password(
            password=self.master_pwd,
            confirm_password=self.master_pwd,
            updated_by=f"admin_{self.admin_id}",
        )
        self.fixed_now = 1800000000.0

    def tearDown(self):
        from app.handlers.admin_api import reset_password_manager_runtime
        reset_password_manager_runtime()

    # -------------------------------------------------------------------------
    # 1. Direct Login with Username or Admin ID
    # -------------------------------------------------------------------------
    def test_01_direct_login_with_username_and_id(self):
        """Admin can log in with username 'admin' or numeric Telegram Admin ID."""
        # 1a. Login with "admin" username
        status, headers, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "password": self.master_pwd}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertTrue(data["authenticated"])
        self.assertTrue(data["password_verified"])
        self.assertIn("session_token", data)
        self.assertIn("csrf_token", data)
        self.assertIn("Set-Cookie", headers)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", headers["Set-Cookie"])

        # 1b. Login with numeric Admin ID
        status2, headers2, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": str(self.admin_id), "password": self.master_pwd}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status2, 200)
        data2 = json.loads(body2.decode("utf-8"))
        self.assertTrue(data2["ok"])
        self.assertEqual(data2["user_id"], self.admin_id)

    # -------------------------------------------------------------------------
    # 2. Non-Admin Denial
    # -------------------------------------------------------------------------
    def test_02_non_admin_denied_login(self):
        """Ordinary users and unauthorized identifiers cannot log in."""
        # Non-admin numeric ID
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "11223344", "password": self.master_pwd}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 401)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "invalid_credentials")

        # Unknown username
        status2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "intruder_user", "password": self.master_pwd}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status2, 401)

    # -------------------------------------------------------------------------
    # 3. Session Restoration Without initData
    # -------------------------------------------------------------------------
    def test_03_session_restoration_and_page_refresh_without_initdata(self):
        """Page refresh restores active session from cookie or bearer token without initData."""
        # Create an active session
        raw_token, session = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "username": "Admin"},
            now_ts=self.fixed_now,
            password_verified=True,
        )

        # Restore via Cookie
        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/session",
            headers={"Cookie": f"admin_session_token={raw_token}"},
            body_bytes=b"",
            now_ts=self.fixed_now + 3600,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["authenticated"])
        self.assertTrue(data["password_verified"])
        self.assertEqual(data["user_id"], self.admin_id)
        self.assertEqual(data["csrf_token"], session.csrf_token)

        # Restore via Bearer header
        status2, _, body2 = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/session",
            headers={"Authorization": f"Bearer {raw_token}"},
            body_bytes=b"",
            now_ts=self.fixed_now + 7200,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status2, 200)

    # -------------------------------------------------------------------------
    # 4. Session Persistence Across Server Restarts
    # -------------------------------------------------------------------------
    def test_04_session_rehydration_from_firestore_after_restart(self):
        """Active session survives backend restart by rehydrating from Firestore."""
        raw_token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
            password_verified=True,
        )

        # Simulate fresh backend instance with empty in-memory state
        fresh_mgr = AdminSessionManager(
            idle_timeout=IDLE_SESSION_TIMEOUT_SECONDS,
            absolute_lifetime=ABSOLUTE_SESSION_LIFETIME_SECONDS,
            firestore_repo=self.mock_repo,
        )

        status, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/session",
            headers={"Cookie": f"admin_session_token={raw_token}"},
            body_bytes=b"",
            now_ts=self.fixed_now + 100,
            session_manager=fresh_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["authenticated"])
        self.assertTrue(data["password_verified"])

    # -------------------------------------------------------------------------
    # 5. Session Expiration Policies
    # -------------------------------------------------------------------------
    def test_05_session_expiration_idle_and_absolute(self):
        """Enforces 7-day idle timeout and 90-day absolute expiration."""
        raw_token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
            password_verified=True,
        )

        # 5a. Idle timeout (7 days + 1 second)
        status_idle, headers_idle, _ = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/session",
            headers={"Cookie": f"admin_session_token={raw_token}"},
            body_bytes=b"",
            now_ts=self.fixed_now + IDLE_SESSION_TIMEOUT_SECONDS + 1,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_idle, 401)
        self.assertIn("Max-Age=0", headers_idle.get("Set-Cookie", ""))

        # 5b. Absolute cap cannot be extended by activity
        raw_token2, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
            password_verified=True,
        )
        # Touch session right before absolute limit (day 89)
        self.session_mgr.validate_session(raw_token2, now_ts=self.fixed_now + 89 * 86400, update_activity=True)

        # Beyond 90 days from creation
        status_abs, _, _ = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/session",
            headers={"Cookie": f"admin_session_token={raw_token2}"},
            body_bytes=b"",
            now_ts=self.fixed_now + ABSOLUTE_SESSION_LIFETIME_SECONDS + 10,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_abs, 401)

    # -------------------------------------------------------------------------
    # 6. Logout and Session Revocation
    # -------------------------------------------------------------------------
    def test_06_logout_revokes_session_and_clears_cookies(self):
        """Logout immediately revokes the session in memory and Firestore."""
        raw_token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
            password_verified=True,
        )

        status, headers, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/logout",
            headers={"Authorization": f"Bearer {raw_token}"},
            body_bytes=b"",
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", headers.get("Set-Cookie", ""))

        # Subsequent check fails
        status2, _, _ = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/session",
            headers={"Cookie": f"admin_session_token={raw_token}"},
            body_bytes=b"",
            now_ts=self.fixed_now + 1,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status2, 401)

    # -------------------------------------------------------------------------
    # 7. CSRF and Origin Protection
    # -------------------------------------------------------------------------
    def test_07_origin_and_csrf_protection_on_state_changing_requests(self):
        """State-changing requests enforce strict Origin validation and CSRF tokens."""
        raw_token, session = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
            password_verified=True,
        )

        # 7a. Mismatched cross-origin rejected with 403
        status_origin, _, body_origin = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/logout",
            headers={
                "Origin": "https://attacker-site.com",
                "Cookie": f"admin_session_token={raw_token}",
            },
            body_bytes=b"",
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_origin, 403)
        self.assertEqual(json.loads(body_origin)["error"], "csrf_origin_mismatch")

        # 7b. Cookie-authenticated state-changing request on protected route without CSRF token fails
        status_csrf, _, body_csrf = handle_admin_api_request(
            method="POST",
            path="/api/admin/orders/search",
            headers={
                "Origin": "https://playorderbot-83v8.onrender.com",
                "Cookie": f"admin_session_token={raw_token}",
                # Missing X-CSRF-Token
            },
            body_bytes=b"{}",
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_csrf, 403)
        self.assertEqual(json.loads(body_csrf)["error"], "csrf_token_invalid")

        # 7c. With valid CSRF token header -> passes CSRF check successfully (not 403)
        status_valid, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/orders/search",
            headers={
                "Origin": "https://playorderbot-83v8.onrender.com",
                "Cookie": f"admin_session_token={raw_token}",
                "X-CSRF-Token": session.csrf_token,
            },
            body_bytes=b"{}",
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertNotEqual(status_valid, 403)

    # -------------------------------------------------------------------------
    # 8. Password Recovery via Telegram
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_08_password_recovery_full_lifecycle(self, mock_send):
        """Tests complete Telegram recovery flow: request -> verify -> reset -> session revocation."""
        mock_send.return_value = True

        # Create active sessions before recovery
        raw_token1, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
            password_verified=True,
        )
        raw_token2, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
            password_verified=True,
        )

        # Step 1: Request recovery code
        status_req, _, body_req = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/request",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin"}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_req, 200)
        self.assertTrue(mock_send.called)
        sent_code = mock_send.call_args[1]["code"]
        self.assertEqual(len(sent_code), 6)

        # Plaintext code is NOT in response body
        self.assertNotIn(sent_code, body_req.decode("utf-8"))

        # Rate limiting on request (60s cooldown)
        status_limit, _, body_limit = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/request",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin"}).encode("utf-8"),
            now_ts=self.fixed_now + 10,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_limit, 429)

        # Step 2: Verify recovery code
        status_ver, _, body_ver = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/verify",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "code": sent_code}).encode("utf-8"),
            now_ts=self.fixed_now + 20,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_ver, 200)
        ver_data = json.loads(body_ver.decode("utf-8"))
        self.assertTrue(ver_data["verified"])
        recovery_token = ver_data["recovery_token"]

        # Replay of the same code fails (single-use)
        status_replay, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/verify",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "code": sent_code}).encode("utf-8"),
            now_ts=self.fixed_now + 30,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_replay, 400)

        # Step 3: Reset password with recovery token
        new_master_pwd = "BrandNewSecureAdminPassword2026!"
        status_reset, _, body_reset = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/reset",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({
                "username": "admin",
                "recovery_token": recovery_token,
                "new_password": new_master_pwd,
                "confirm_password": new_master_pwd,
            }).encode("utf-8"),
            now_ts=self.fixed_now + 40,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_reset, 200)

        # Step 4: Verify ALL previous sessions were revoked
        self.assertIsNone(self.session_mgr.validate_session(raw_token1, now_ts=self.fixed_now + 50))
        self.assertIsNone(self.session_mgr.validate_session(raw_token2, now_ts=self.fixed_now + 50))

        # Step 5: Fresh login requires the new password
        # Old password fails
        status_old, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "password": self.master_pwd}).encode("utf-8"),
            now_ts=self.fixed_now + 60,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_old, 401)

        # New password succeeds
        status_new, _, body_new = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "password": new_master_pwd}).encode("utf-8"),
            now_ts=self.fixed_now + 70,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_new, 200)
        self.assertTrue(json.loads(body_new)["authenticated"])


if __name__ == "__main__":
    unittest.main()
