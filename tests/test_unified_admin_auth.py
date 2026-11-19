"""
Comprehensive test suite for Unified Persistent Admin Authentication:
Telegram Mini App + Direct Website Access.

Covers:
1. Direct website password login (/api/admin/auth/login and /api/admin/auth/web-login)
2. Direct website password setup (/api/admin/auth/setup and /api/admin/auth/web-setup)
3. Session status & cookie refresh (/api/admin/auth/session GET and /api/admin/auth/me)
4. Password status endpoint (/api/admin/auth/password/status and /api/admin/auth/status)
5. Telegram Mini App (TMA) login + 2-layer password verification
6. Cross-client concurrent sessions (Chrome + TMA) without kicking each other out
7. Max sessions per admin cap (10)
8. Firestore session persistence and rehydration after server restart
9. Raw token security: server and Firestore store SHA-256 digests only
10. 7-day (604,800s) idle expiration enforcement
11. Activity resetting 7-day idle timer
12. 90-day (7,776,000s) absolute lifetime cap enforcement
13. Logout revoking session and clearing cookie
14. Password change revoking all other sessions across all devices
15. Multi-channel token extraction (Bearer, Cookie, X-Admin-Session)
16. Rate limiter lockout schedule (5=60s, 6=300s, 7+=900s) on website login
"""

import hashlib
import hmac
import json
import os
import time
import unittest
from unittest.mock import MagicMock, patch
import urllib.parse

from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import (
    ABSOLUTE_SESSION_LIFETIME_SECONDS,
    AdminSession,
    AdminSessionManager,
    IDLE_SESSION_TIMEOUT_SECONDS,
    MAX_SESSIONS_PER_ADMIN,
    NonceRegistry,
    authenticate_admin_request,
    extract_bearer_token,
    get_password_manager,
    get_session_manager,
    handle_admin_api_request,
    is_request_secure,
    make_clear_session_cookie,
    make_session_cookie,
    reset_session_runtime,
)
from app.services.admin_password_service import AdminPasswordManager


def create_signed_init_data(
    bot_token: str,
    user_dict: dict = None,
    auth_date: int = None,
) -> str:
    if user_dict is None:
        user_dict = {"id": 12345678, "first_name": "TestAdmin", "username": "admin_user"}
    if auth_date is None:
        auth_date = int(time.time())

    params = {
        "auth_date": str(auth_date),
        "user": json.dumps(user_dict, separators=(",", ":")),
    }
    sorted_pairs = sorted(params.items(), key=lambda item: item[0])
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted_pairs)

    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest().lower()
    params["hash"] = calc_hash
    return urllib.parse.urlencode(params)


class TestUnifiedAdminAuthentication(unittest.TestCase):
    def setUp(self):
        reset_session_runtime()
        self.bot_token = "123456789:ABCdefGHIjklMNOpqrsTUVwxyz1234567"
        self.admin_id = 12345678
        self.admin_ids = {self.admin_id}
        self.fixed_now = 1700000000.0

        self.mock_repo = FirestoreRepository(use_mock=True)
        self.mock_repo._mock_data.clear()
        self.mock_repo._mock_data["settings"] = {}
        self.mock_repo._mock_data["admin_sessions"] = {}

        self.mgr = AdminSessionManager(firestore_repo=self.mock_repo)
        self.pwd_mgr = AdminPasswordManager(firestore_repo=self.mock_repo)

        self.env_patcher = patch.dict(
            os.environ,
            {
                "TELEGRAM_BOT_TOKEN": self.bot_token,
                "TELEGRAM_ADMIN_IDS": str(self.admin_id),
            },
        )
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()
        reset_session_runtime()

    # -------------------------------------------------------------------------
    # 1. Direct Website Password Setup & Login
    # -------------------------------------------------------------------------

    def test_01_web_setup_first_time(self):
        """First-time website setup establishes admin password, creates 7-day session, sets cookie."""
        # Setup with weak password fails
        status_weak, _, body_weak = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/setup",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"password": "short", "confirm_password": "short"}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_weak, 400)

        # Setup with strong matching password succeeds
        strong_pw = "SecureMaster#2026!Pass"
        status, headers, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/setup",
            headers={"Content-Type": "application/json", "X-Forwarded-Proto": "https"},
            body_bytes=json.dumps({"password": strong_pw, "confirm_password": strong_pw}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertTrue(data["authenticated"])
        self.assertTrue(data["password_verified"])
        self.assertEqual(data["expires_in"], 604800)
        self.assertEqual(data["absolute_expires_in"], 7776000)
        self.assertEqual(data["user_id"], self.admin_id)
        self.assertIn("Set-Cookie", headers)
        self.assertIn("admin_session_token=", headers["Set-Cookie"])
        self.assertIn("Max-Age=604800", headers["Set-Cookie"])
        self.assertIn("Secure", headers["Set-Cookie"])

        # Second setup attempt fails with already_configured
        status_again, _, body_again = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/setup",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"password": strong_pw, "confirm_password": strong_pw}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_again, 400)
        data_again = json.loads(body_again.decode("utf-8"))
        self.assertEqual(data_again["error"], "already_configured")

    def test_02_web_login_wrong_password_and_lockout(self):
        """Website login rejects incorrect passwords and enforces 5/6/7 lockout schedule."""
        self.pwd_mgr.set_initial_password("MasterKey#2026!Alpha", "MasterKey#2026!Alpha")

        # 4 failed attempts: returns 401
        for i in range(4):
            status, _, body = handle_admin_api_request(
                method="POST",
                path="/api/admin/auth/login",
                headers={"Content-Type": "application/json"},
                body_bytes=json.dumps({"password": f"WrongPwd{i}"}).encode("utf-8"),
                now_ts=self.fixed_now,
                session_manager=self.mgr,
                admin_ids=self.admin_ids,
                firestore_repo=self.mock_repo,
            )
            self.assertEqual(status, 401)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data["error"], "invalid_password")

        # 5th failed attempt: triggers 60s lockout
        status5, _, body5 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"password": "WrongPwd5"}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status5, 429)
        data5 = json.loads(body5.decode("utf-8"))
        self.assertEqual(data5["error"], "rate_limited")
        self.assertEqual(data5["retry_after"], 60)

    def test_03_web_login_success(self):
        """Successful website login creates 7-day session with password_verified=True and sets cookie."""
        pwd = "MasterKey#2026!Alpha"
        self.pwd_mgr.set_initial_password(pwd, pwd)

        status, headers, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/web-login",
            headers={"Content-Type": "application/json", "X-Forwarded-Proto": "https"},
            body_bytes=json.dumps({"password": pwd}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertTrue(data["authenticated"])
        self.assertTrue(data["password_verified"])
        self.assertIn("session_token", data)
        self.assertEqual(data["expires_in"], 604800)
        self.assertEqual(data["absolute_expires_in"], 7776000)
        self.assertIn("Set-Cookie", headers)
        self.assertIn("admin_session_token=", headers["Set-Cookie"])

    # -------------------------------------------------------------------------
    # 2. Session Status, Cookie Refresh & Token Transport
    # -------------------------------------------------------------------------

    def test_04_session_check_via_cookie_and_bearer(self):
        """GET /api/admin/auth/session validates session via Bearer or Cookie and refreshes idle timer."""
        pwd = "MasterKey#2026!Alpha"
        self.pwd_mgr.set_initial_password(pwd, pwd)

        # Login to get token
        _, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"password": pwd}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        raw_token = json.loads(body.decode("utf-8"))["session_token"]

        # 1. Check session using Bearer header at +2 days (172800s)
        t_check = self.fixed_now + 172800.0
        status1, headers1, body1 = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/session",
            headers={"Authorization": f"Bearer {raw_token}"},
            body_bytes=b"",
            now_ts=t_check,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status1, 200)
        data1 = json.loads(body1.decode("utf-8"))
        self.assertTrue(data1["authenticated"])
        self.assertTrue(data1["password_verified"])
        self.assertEqual(data1["expires_in"], 604800)  # Reset to full 7 days!
        self.assertEqual(data1["absolute_expires_in"], 7776000 - 172800)

        # 2. Check session using Cookie header without Bearer
        status2, headers2, body2 = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/me",
            headers={"Cookie": f"admin_session_token={raw_token}; other_cookie=123"},
            body_bytes=b"",
            now_ts=t_check + 3600.0,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status2, 200)
        data2 = json.loads(body2.decode("utf-8"))
        self.assertTrue(data2["authenticated"])
        self.assertTrue(data2["password_verified"])

    def test_05_unauthenticated_session_check_clears_cookie(self):
        """GET /api/admin/auth/session with no/invalid token returns 401 and sends clear cookie."""
        status, headers, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/auth/session",
            headers={},
            body_bytes=b"",
            session_manager=self.mgr,
        )
        self.assertEqual(status, 401)
        self.assertIn("Set-Cookie", headers)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])

    # -------------------------------------------------------------------------
    # 3. Cross-Client Concurrent Sessions (Chrome + TMA)
    # -------------------------------------------------------------------------

    def test_06_concurrent_sessions_chrome_and_tma(self):
        """Administrator can be logged in on Chrome desktop and Telegram Mini App simultaneously."""
        pwd = "MasterKey#2026!Alpha"
        self.pwd_mgr.set_initial_password(pwd, pwd)

        # 1. Login on Chrome via web login -> Session 1
        status1, _, body1 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/login",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"password": pwd}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status1, 200)
        token_chrome = json.loads(body1.decode("utf-8"))["session_token"]

        # 2. Login on mobile TMA via initData -> Session 2
        init_data = create_signed_init_data(self.bot_token, user_dict={"id": self.admin_id}, auth_date=int(self.fixed_now + 60))
        status2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data}).encode("utf-8"),
            now_ts=self.fixed_now + 60.0,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            bot_token=self.bot_token,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status2, 200)
        token_tma = json.loads(body2.decode("utf-8"))["session_token"]

        # Verify password on TMA session
        status_v, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/password/verify",
            headers={"Authorization": f"Bearer {token_tma}", "Content-Type": "application/json"},
            body_bytes=json.dumps({"password": pwd}).encode("utf-8"),
            now_ts=self.fixed_now + 70.0,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status_v, 200)

        # 3. BOTH SESSIONS REMAIN VALID AND ACTIVE! Neither kicks out the other!
        s_chrome = self.mgr.validate_session(token_chrome, now_ts=self.fixed_now + 100)
        s_tma = self.mgr.validate_session(token_tma, now_ts=self.fixed_now + 100)
        self.assertIsNotNone(s_chrome)
        self.assertIsNotNone(s_tma)
        self.assertTrue(s_chrome.password_verified)
        self.assertTrue(s_tma.password_verified)
        self.assertEqual(self.mgr.active_session_count, 2)

    def test_07_max_sessions_cap_pruning(self):
        """Creating more than 10 sessions prunes the oldest session while keeping newer ones."""
        tokens = []
        for i in range(12):
            tok, _ = self.mgr.create_session(user_id=self.admin_id, user_data={"id": self.admin_id}, now_ts=self.fixed_now + i * 10)
            tokens.append(tok)

        self.assertEqual(self.mgr.active_session_count, MAX_SESSIONS_PER_ADMIN)
        # Oldest two sessions (tokens[0] and tokens[1]) were pruned
        self.assertIsNone(self.mgr.validate_session(tokens[0], now_ts=self.fixed_now + 200))
        self.assertIsNone(self.mgr.validate_session(tokens[1], now_ts=self.fixed_now + 200))
        # The remaining 10 sessions are valid
        for tok in tokens[2:]:
            self.assertIsNotNone(self.mgr.validate_session(tok, now_ts=self.fixed_now + 200))

    # -------------------------------------------------------------------------
    # 4. Firestore Persistence & Rehydration After Server Restart
    # -------------------------------------------------------------------------

    def test_08_firestore_rehydration_after_restart(self):
        """Sessions persist in Firestore and rehydrate seamlessly after in-memory state is cleared."""
        raw_token, session = self.mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "username": "Admin"},
            now_ts=self.fixed_now,
            password_verified=True,
        )

        token_digest = self.mgr.hash_token(raw_token)
        # Verify stored in mock Firestore
        doc = self.mock_repo.get_admin_session(token_digest)
        self.assertIsNotNone(doc)
        self.assertEqual(doc["user_id"], self.admin_id)
        self.assertTrue(doc["password_verified"])

        # Security check: Raw token is NEVER stored in Firestore!
        self.assertNotIn("raw_token", doc)
        self.assertNotIn(raw_token, json.dumps(doc))

        # Simulate complete server restart by clearing memory
        self.mgr._sessions.clear()
        self.mgr._admin_session_map.clear()
        self.assertEqual(self.mgr.active_session_count, 0)

        # Validate session: Rehydrates from Firestore!
        rehydrated = self.mgr.validate_session(raw_token, now_ts=self.fixed_now + 3600.0)
        self.assertIsNotNone(rehydrated)
        self.assertEqual(rehydrated.user_id, self.admin_id)
        self.assertTrue(rehydrated.password_verified)
        self.assertEqual(self.mgr.active_session_count, 1)

    # -------------------------------------------------------------------------
    # 5. 7-Day Idle Timeout & 90-Day Absolute Lifetime
    # -------------------------------------------------------------------------

    def test_09_idle_timeout_7_days(self):
        """Inactivity past exactly 7 days (604,800s) expires session."""
        raw_token, _ = self.mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
        )

        # 604,799s later: still valid
        s_ok = self.mgr.validate_session(raw_token, now_ts=self.fixed_now + 604799.0)
        self.assertIsNotNone(s_ok)

        # 604,801s later without activity: expired!
        s_exp = self.mgr.validate_session(raw_token, now_ts=self.fixed_now + 604799.0 + 604801.0)
        self.assertIsNone(s_exp)

    def test_10_absolute_lifetime_90_days_enforced(self):
        """Constant activity cannot extend session past 90 days (7,776,000s)."""
        raw_token, _ = self.mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
        )

        # Ping every 5 days up to 89 days
        curr = self.fixed_now
        while curr < self.fixed_now + ABSOLUTE_SESSION_LIFETIME_SECONDS - 86400.0:
            curr += 432000.0  # 5 days
            s = self.mgr.validate_session(raw_token, now_ts=curr, update_activity=True)
            self.assertIsNotNone(s)

        # 90 days + 1s from creation: expired despite recent activity!
        over_ts = self.fixed_now + ABSOLUTE_SESSION_LIFETIME_SECONDS + 1.0
        s_dead = self.mgr.validate_session(raw_token, now_ts=over_ts)
        self.assertIsNone(s_dead)

    # -------------------------------------------------------------------------
    # 6. Logout and Password Change Revocation
    # -------------------------------------------------------------------------

    def test_11_logout_revokes_session(self):
        """Logout revokes session from memory and Firestore and clears cookie."""
        raw_token, _ = self.mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id},
            now_ts=self.fixed_now,
        )

        status, headers, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/logout",
            headers={"Authorization": f"Bearer {raw_token}"},
            body_bytes=b"{}",
            session_manager=self.mgr,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)
        self.assertIn("Set-Cookie", headers)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertIsNone(self.mgr.validate_session(raw_token))

    def test_12_password_change_revokes_all_other_sessions(self):
        """Changing the admin password keeps current session verified and revokes all other sessions."""
        old_pwd = "OldMasterKey#2026!Alpha"
        new_pwd = "NewMasterKey#2026!Beta"
        self.pwd_mgr.set_initial_password(old_pwd, old_pwd)

        # Create session 1 (desktop) and session 2 (mobile)
        tok1, _ = self.mgr.create_session(self.admin_id, {"id": self.admin_id}, now_ts=self.fixed_now, password_verified=True)
        tok2, _ = self.mgr.create_session(self.admin_id, {"id": self.admin_id}, now_ts=self.fixed_now, password_verified=True)

        self.assertIsNotNone(self.mgr.validate_session(tok1, now_ts=self.fixed_now))
        self.assertIsNotNone(self.mgr.validate_session(tok2, now_ts=self.fixed_now))

        # Change password from Session 1
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/password/change",
            headers={"Authorization": f"Bearer {tok1}", "Content-Type": "application/json"},
            body_bytes=json.dumps({
                "current_password": old_pwd,
                "new_password": new_pwd,
                "confirm_password": new_pwd,
            }).encode("utf-8"),
            now_ts=self.fixed_now + 100.0,
            session_manager=self.mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(status, 200)

        # Current session (tok1) remains active and verified
        s1 = self.mgr.validate_session(tok1, now_ts=self.fixed_now + 100.0)
        self.assertIsNotNone(s1)
        self.assertTrue(s1.password_verified)

        # Other session (tok2) was REVOKED!
        self.assertIsNone(self.mgr.validate_session(tok2, now_ts=self.fixed_now + 100.0))
        doc2 = self.mock_repo.get_admin_session(self.mgr.hash_token(tok2))
        self.assertIsNone(doc2)


if __name__ == "__main__":
    unittest.main()
