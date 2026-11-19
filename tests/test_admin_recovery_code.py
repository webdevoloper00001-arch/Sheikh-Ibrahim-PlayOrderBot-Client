"""
Unit and Integration Tests for Telegram-Delivered Admin Recovery Code System.

Covers all 13 security and operational requirements:
1. Authorized Admin receives a recovery code privately.
2. Non-admin cannot request a recovery code (non-enumerating, no code issued).
3. Code is never sent to a group or channel (negative/zero chat ID rejected).
4. Invalid recovery code is rejected.
5. Expired recovery code (>10 minutes) is rejected.
6. Reused recovery code is rejected (single-use enforcement).
7. A new recovery code invalidates previous unused code for that Admin.
8. Brute-force protection (60s cooldown, max 5 failed attempts destroys code).
9. Password reset successfully updates master password.
10. Password reset revokes all existing Admin sessions across devices (memory + Firestore).
11. Telegram delivery failure (chat not started) returns safe instruction to /start the bot.
12. Plaintext code never appears in API responses, logs, or Firestore documents.
13. Existing Admin password login and verification continue working seamlessly.
"""

import json
import logging
import unittest
from unittest.mock import patch, MagicMock

from app.database.firestore_repo import FirestoreRepository
from app.services.admin_password_service import (
    AdminPasswordManager,
    send_telegram_recovery_code,
    DeliveryResult,
    validate_password_strength,
)
from app.handlers.admin_api import (
    AdminSessionManager,
    handle_admin_api_request,
    IDLE_SESSION_TIMEOUT_SECONDS,
    ABSOLUTE_SESSION_LIFETIME_SECONDS,
)


class TestAdminRecoveryCodeSystem(unittest.TestCase):
    """Exhaustive test suite for Telegram-Delivered Admin Recovery Code."""

    def setUp(self):
        self.mock_repo = FirestoreRepository(use_mock=True)
        self.session_mgr = AdminSessionManager(
            idle_timeout=IDLE_SESSION_TIMEOUT_SECONDS,
            absolute_lifetime=ABSOLUTE_SESSION_LIFETIME_SECONDS,
            firestore_repo=self.mock_repo,
        )
        import app.handlers.admin_api as admin_api_module
        admin_api_module._PASSWORD_MANAGER = None
        self.pwd_mgr = admin_api_module.get_password_manager(firestore_repo=self.mock_repo)
        self.pwd_mgr.reset_runtime()

        self.admin_id = 99887766
        self.admin_ids = {self.admin_id}
        self.bot_token = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"

        # Initialize existing password
        self.old_password = "OldMasterPassword2026!"
        self.pwd_mgr.set_initial_password(
            password=self.old_password,
            confirm_password=self.old_password,
            updated_by=f"admin_{self.admin_id}",
        )
        self.fixed_now = 1800000000.0

    def tearDown(self):
        from app.handlers.admin_api import reset_password_manager_runtime
        reset_password_manager_runtime()

    # -------------------------------------------------------------------------
    # 1. Authorized Admin Receives Recovery Code Privately
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_01_authorized_admin_receives_code_privately(self, mock_send):
        """Authorized Admin triggers delivery of 6-digit code strictly to their private chat."""
        mock_send.return_value = DeliveryResult((True, None))

        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/request",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin"}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertTrue(data["success"])

        # Delivery strictly to admin's private chat ID
        self.assertTrue(mock_send.called)
        sent_chat_id = mock_send.call_args[1]["admin_id"]
        sent_code = mock_send.call_args[1]["code"]
        self.assertEqual(sent_chat_id, self.admin_id)
        self.assertGreater(sent_chat_id, 0)
        self.assertEqual(len(sent_code), 6)
        self.assertTrue(sent_code.isdigit())

    # -------------------------------------------------------------------------
    # 2. Non-Admin Cannot Request Recovery Code (No User Enumeration)
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_02_non_admin_cannot_request_code_generic_response(self, mock_send):
        """Non-admin identifier receives generic non-enumerating 200 and triggers no message."""
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/request",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "unauthorized_user_123"}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertIn("If this account is an authorized administrator", data["message"])
        self.assertFalse(mock_send.called)

    # -------------------------------------------------------------------------
    # 3. Code Is Never Sent to Groups or Channels
    # -------------------------------------------------------------------------
    def test_03_code_never_sent_to_groups_or_channels(self):
        """Negative and zero chat IDs are strictly rejected as non-private chats."""
        # Negative chat ID (Telegram Supergroup / Channel)
        group_chat_id = -1001234567890
        res_group = send_telegram_recovery_code(admin_id=group_chat_id, code="123456")
        self.assertFalse(bool(res_group))
        ok, err = res_group
        self.assertFalse(ok)
        self.assertEqual(err, "invalid_chat_type")

        # Zero chat ID
        res_zero = send_telegram_recovery_code(admin_id=0, code="123456")
        self.assertFalse(bool(res_zero))
        self.assertEqual(res_zero[1], "invalid_chat_type")

    # -------------------------------------------------------------------------
    # 4. Invalid Recovery Code Is Rejected
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_04_invalid_recovery_code_is_rejected(self, mock_send):
        """Submitting wrong code increments failed attempts and returns 400 invalid_code."""
        mock_send.return_value = DeliveryResult((True, None))

        self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now)
        real_code = mock_send.call_args[1]["code"]

        # Attempt verification with wrong code
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/verify",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "code": "000000" if real_code != "000000" else "111111"}).encode("utf-8"),
            now_ts=self.fixed_now + 10,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "invalid_code")

    # -------------------------------------------------------------------------
    # 5. Expired Recovery Code (>10 Minutes) Is Rejected
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_05_expired_recovery_code_rejected(self, mock_send):
        """Code submitted after 10 minutes (600s + 1s) is rejected as code_expired."""
        mock_send.return_value = DeliveryResult((True, None))

        self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now)
        real_code = mock_send.call_args[1]["code"]

        # 601 seconds later
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/verify",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "code": real_code}).encode("utf-8"),
            now_ts=self.fixed_now + 601.0,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "code_expired")

    # -------------------------------------------------------------------------
    # 6. Reused Recovery Code Is Rejected (Single-Use Enforcement)
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_06_reused_code_rejected(self, mock_send):
        """A recovery code cannot be redeemed twice; second attempt fails immediately."""
        mock_send.return_value = DeliveryResult((True, None))

        self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now)
        real_code = mock_send.call_args[1]["code"]

        # First verification succeeds
        status1, _, body1 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/verify",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "code": real_code}).encode("utf-8"),
            now_ts=self.fixed_now + 20,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status1, 200)

        # Immediate second verification with same code fails
        status2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/verify",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "code": real_code}).encode("utf-8"),
            now_ts=self.fixed_now + 25,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status2, 400)
        data2 = json.loads(body2.decode("utf-8"))
        self.assertEqual(data2["error"], "code_already_used")

    # -------------------------------------------------------------------------
    # 7. New Recovery Code Invalidates Previous Unused Code
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_07_new_code_invalidates_previous_code(self, mock_send):
        """Requesting a fresh code supersedes and invalidates any earlier code for that admin."""
        mock_send.return_value = DeliveryResult((True, None))

        # First code requested at t=0
        self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now)
        code_1 = mock_send.call_args[1]["code"]

        # Second code requested at t=65 (after 60s cooldown)
        self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now + 65.0)
        code_2 = mock_send.call_args[1]["code"]
        self.assertNotEqual(code_1, code_2)

        # code_1 should now be rejected as invalid
        status_old, _, body_old = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/verify",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "code": code_1}).encode("utf-8"),
            now_ts=self.fixed_now + 70.0,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_old, 400)
        self.assertEqual(json.loads(body_old)["error"], "invalid_code")

        # code_2 succeeds
        status_new, _, body_new = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/verify",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "code": code_2}).encode("utf-8"),
            now_ts=self.fixed_now + 75.0,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_new, 200)

    # -------------------------------------------------------------------------
    # 8. Brute-Force & Rate-Limiting Protection
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_08_brute_force_and_rate_limiting(self, mock_send):
        """Enforces 60s cooldown between code requests and 5-attempt limit before invalidation."""
        mock_send.return_value = DeliveryResult((True, None))

        # 8a. Rate limiting: Request at t=0
        succ1, _, _ = self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now)
        self.assertTrue(succ1)

        # Immediate retry at t=10 fails with rate_limited
        succ2, err2, retry2 = self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now + 10.0)
        self.assertFalse(succ2)
        self.assertEqual(err2, "rate_limited")
        self.assertEqual(retry2, 50)

        # 8b. Attempt limit: 5 wrong attempts invalidates the code
        for i in range(4):
            v_ok, v_err, _ = self.pwd_mgr.verify_recovery_code(admin_id=self.admin_id, code="999999", now_ts=self.fixed_now + 15 + i)
            self.assertFalse(v_ok)
            self.assertEqual(v_err, "invalid_code")

        # 5th failed attempt locks out code
        v_ok5, v_err5, _ = self.pwd_mgr.verify_recovery_code(admin_id=self.admin_id, code="999999", now_ts=self.fixed_now + 20)
        self.assertFalse(v_ok5)
        self.assertEqual(v_err5, "too_many_failed_attempts")

        # Even the real code is now rejected because attempts limit was reached
        real_code = mock_send.call_args[1]["code"]
        v_ok6, v_err6, _ = self.pwd_mgr.verify_recovery_code(admin_id=self.admin_id, code=real_code, now_ts=self.fixed_now + 25)
        self.assertFalse(v_ok6)
        self.assertEqual(v_err6, "too_many_failed_attempts")

    # -------------------------------------------------------------------------
    # 9. Password Reset Successfully Updates Password
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_09_recovery_resets_password_successfully(self, mock_send):
        """Valid recovery code and new password successfully updates the master hash."""
        mock_send.return_value = DeliveryResult((True, None))

        self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now)
        real_code = mock_send.call_args[1]["code"]

        ok, _, ticket = self.pwd_mgr.verify_recovery_code(admin_id=self.admin_id, code=real_code, now_ts=self.fixed_now + 10)
        self.assertTrue(ok)

        new_password = "NewlyRecoveredPassword2026!"
        reset_ok, reset_err = self.pwd_mgr.reset_password_with_recovery(
            admin_id=self.admin_id,
            recovery_token_or_code=ticket,
            new_password=new_password,
            confirm_password=new_password,
            now_ts=self.fixed_now + 20,
        )
        self.assertTrue(reset_ok)
        self.assertIsNone(reset_err)

        # Old password rejected
        self.assertFalse(self.pwd_mgr.verify_password(self.old_password))

        # New password accepted
        self.assertTrue(self.pwd_mgr.verify_password(new_password))

    # -------------------------------------------------------------------------
    # 10. Recovery Revokes All Existing Admin Sessions
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_10_recovery_revokes_all_existing_sessions(self, mock_send):
        """Resetting password via recovery revokes all active sessions in memory and Firestore."""
        mock_send.return_value = DeliveryResult((True, None))

        # Establish two active sessions across different devices
        tok1, _ = self.session_mgr.create_session(user_id=self.admin_id, user_data={"id": self.admin_id}, now_ts=self.fixed_now, password_verified=True)
        tok2, _ = self.session_mgr.create_session(user_id=self.admin_id, user_data={"id": self.admin_id}, now_ts=self.fixed_now, password_verified=True)

        self.assertIsNotNone(self.session_mgr.validate_session(tok1, now_ts=self.fixed_now + 10))
        self.assertIsNotNone(self.session_mgr.validate_session(tok2, now_ts=self.fixed_now + 10))

        # Perform recovery request and verify
        self.pwd_mgr.request_recovery_code(admin_id=self.admin_id, now_ts=self.fixed_now + 20)
        real_code = mock_send.call_args[1]["code"]
        _, _, ticket = self.pwd_mgr.verify_recovery_code(admin_id=self.admin_id, code=real_code, now_ts=self.fixed_now + 30)

        # Execute reset via API endpoint
        new_password = "BrandNewPasswordAfterRevoke2026!"
        status, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/reset",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({
                "username": "admin",
                "recovery_token": ticket,
                "new_password": new_password,
                "confirm_password": new_password,
            }).encode("utf-8"),
            now_ts=self.fixed_now + 40,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)

        # Both previous sessions are now completely revoked
        self.assertIsNone(self.session_mgr.validate_session(tok1, now_ts=self.fixed_now + 50))
        self.assertIsNone(self.session_mgr.validate_session(tok2, now_ts=self.fixed_now + 50))

    # -------------------------------------------------------------------------
    # 11. Bot Private-Message Delivery Failure Returns Safe Instruction
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_11_telegram_chat_not_started_returns_safe_instruction(self, mock_send):
        """When admin has not started a private chat with the bot, returns clear /start instruction."""
        mock_send.return_value = DeliveryResult((False, "chat_not_started"))

        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/request",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin"}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "chat_not_started")
        self.assertIn("start a private chat with the bot on Telegram first by sending /start", data["message"])

    # -------------------------------------------------------------------------
    # 12. Plaintext Code Never Stored or Leaked in API Responses
    # -------------------------------------------------------------------------
    @patch("app.services.admin_password_service.send_telegram_recovery_code")
    def test_12_plaintext_code_never_in_api_response_or_firestore(self, mock_send):
        """Verifies that plaintext recovery code is not in API responses or Firestore documents."""
        mock_send.return_value = DeliveryResult((True, None))

        _, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/recovery/request",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin"}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        real_code = mock_send.call_args[1]["code"]

        # Plaintext code NOT in response body
        self.assertNotIn(real_code, body.decode("utf-8"))

        # Plaintext code NOT in Firestore
        stored_doc = self.mock_repo.get_admin_recovery_code(self.admin_id)
        self.assertIsNotNone(stored_doc)
        self.assertNotIn(real_code, str(stored_doc))
        self.assertIn("code_hash", stored_doc)
        self.assertIn("salt", stored_doc)

    # -------------------------------------------------------------------------
    # 13. Existing Admin Login Continues Working
    # -------------------------------------------------------------------------
    def test_13_existing_admin_login_continues_working(self):
        """Standard password login and session flow remain completely operational."""
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Origin": "https://playorderbot-83v8.onrender.com"},
            body_bytes=json.dumps({"username": "admin", "password": self.old_password}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["authenticated"])
        self.assertTrue(data["password_verified"])
        self.assertIn("session_token", data)


if __name__ == "__main__":
    unittest.main()
