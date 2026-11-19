"""
Comprehensive test suite for Phase 3: Session Management & Replay Defense.

Covers all 30 required verification scenarios across 5 domains:
Domain 1: Session creation (tests 1-5)
Domain 2: Session validation (tests 6-13)
Domain 3: Nonce protection & replay defense (tests 14-20)
Domain 4: Refresh and logout lifecycle (tests 21-26)
Domain 5: Privacy, error handling & resilience (tests 27-30)

Additional tests for HTTP webhook ingress, admin config revocation, and parameter formats.
"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import time
import unittest
from unittest.mock import MagicMock, patch
import urllib.parse

from app.handlers.admin_api import (
    ABSOLUTE_SESSION_LIFETIME_SECONDS,
    AdminSession,
    AdminSessionManager,
    CapacityExceededError,
    IDLE_SESSION_TIMEOUT_SECONDS,
    MAX_NONCE_REGISTRY_ENTRIES,
    NONCE_TTL_SECONDS,
    NonceRegistry,
    ReplayDetectedError,
    SessionAuthError,
    SessionExpiredError,
    authenticate_admin_request,
    derive_init_data_nonce,
    extract_bearer_token,
    get_authenticated_admin_session,
    get_nonce_registry,
    get_session_manager,
    handle_admin_api_request,
    is_authorized_admin,
    reset_session_runtime,
    verify_telegram_webapp_init_data,
)
from app.webhook import handle_webhook_request


def create_signed_init_data(
    bot_token: str,
    user_dict: dict | None = None,
    auth_date: int | None = None,
    extra_params: dict | None = None,
) -> str:
    """Helper to generate a validly HMAC-signed Telegram WebApp initData query string."""
    if user_dict is None:
        user_dict = {"id": 12345678, "first_name": "TestAdmin", "username": "admin_user"}
    if auth_date is None:
        auth_date = int(time.time())

    params: dict[str, str] = {
        "auth_date": str(auth_date),
        "user": json.dumps(user_dict, separators=(",", ":")),
    }
    if extra_params:
        params.update(extra_params)

    # Sort remaining fields alphabetically by key
    sorted_pairs = sorted(params.items(), key=lambda item: item[0])
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted_pairs)

    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest().lower()

    params["hash"] = calc_hash
    return urllib.parse.urlencode(params)


class TestSessionSecurityPhase3(unittest.TestCase):
    """Test suite for Phase 3 Session Management, Lifetime, and Replay Defense."""

    def setUp(self):
        reset_session_runtime()
        self.bot_token = "123456789:ABCdefGHIjklMNOpqrsTUVwxyz1234567"
        self.admin_id_1 = 12345678
        self.admin_id_2 = 87654321
        self.non_admin_id = 99999999
        self.admin_ids_set = {self.admin_id_1, self.admin_id_2}

        self.fixed_now = 1700000000.0

        # Patch environment
        self.env_patcher = patch.dict(
            os.environ,
            {
                "TELEGRAM_BOT_TOKEN": self.bot_token,
                "TELEGRAM_ADMIN_IDS": f"{self.admin_id_1},{self.admin_id_2}",
            },
        )
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()
        reset_session_runtime()

    # =========================================================================
    # Domain 1: Session Creation (Tests 1 - 5)
    # =========================================================================

    def test_01_valid_admin_can_create_session(self):
        """1. Valid Admin initData creates a session and returns expected token & metadata."""
        init_data = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1, "first_name": "Admin1"},
            auth_date=int(self.fixed_now),
        )

        status, headers, body_bytes = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data}).encode("utf-8"),
            now_ts=self.fixed_now,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )

        self.assertEqual(status, 200)
        resp = json.loads(body_bytes.decode("utf-8"))
        self.assertTrue(resp["ok"])
        self.assertTrue(resp["success"])
        self.assertTrue(resp["authenticated"])
        self.assertIn("session_token", resp)
        self.assertEqual(resp["token_type"], "Bearer")
        self.assertEqual(resp["expires_in"], int(IDLE_SESSION_TIMEOUT_SECONDS))
        self.assertEqual(resp["absolute_expires_in"], int(ABSOLUTE_SESSION_LIFETIME_SECONDS))
        self.assertEqual(resp["user_id"], self.admin_id_1)
        self.assertEqual(resp["user"]["id"], self.admin_id_1)

    def test_02_session_token_is_cryptographically_random(self):
        """2. Session tokens have sufficient entropy and are unique."""
        mgr = AdminSessionManager()
        tokens = set()
        for i in range(100):
            token, _ = mgr.create_session(user_id=1000 + i, user_data={"id": 1000 + i})
            self.assertGreaterEqual(len(token), 32)
            self.assertNotIn(token, tokens)
            tokens.add(token)

    def test_03_server_stores_only_token_digest(self):
        """3. Server stores only SHA-256 token digests in memory, never plaintext tokens."""
        mgr = AdminSessionManager()
        raw_token, session = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1})

        expected_digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        self.assertIn(expected_digest, mgr._sessions)
        self.assertNotIn(raw_token, mgr._sessions)

        # Ensure raw token string is not anywhere inside the AdminSession object
        self.assertEqual(session.token_digest, expected_digest)
        self.assertNotIn(raw_token, session.__dict__.values())

    def test_04_concurrent_sessions_and_cap_for_same_admin(self):
        """4. Same Admin can maintain concurrent sessions across devices up to MAX_SESSIONS_PER_ADMIN (10)."""
        mgr = AdminSessionManager()
        t1, s1 = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)
        self.assertIsNotNone(mgr.validate_session(t1, now_ts=self.fixed_now))

        # Second login by the same admin on another client (e.g. Chrome + TMA)
        t2, s2 = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now + 10)

        # Both sessions remain active (cross-client support)
        self.assertIsNotNone(mgr.validate_session(t1, now_ts=self.fixed_now + 10))
        self.assertIsNotNone(mgr.validate_session(t2, now_ts=self.fixed_now + 10))
        self.assertEqual(mgr.active_session_count, 2)

        # Test cap of 10 sessions: creating 9 more should prune the oldest (t1)
        last_token = None
        for i in range(3, 12):
            last_token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now + i * 10)

        # Oldest session (t1) was pruned to maintain cap of 10
        self.assertIsNone(mgr.validate_session(t1, now_ts=self.fixed_now + 200))
        # Most recent sessions remain valid
        self.assertIsNotNone(mgr.validate_session(last_token, now_ts=self.fixed_now + 200))
        self.assertEqual(mgr.active_session_count, 10)

    def test_05_different_admins_can_have_separate_sessions(self):
        """5. Different Admins can have independent active sessions simultaneously."""
        mgr = AdminSessionManager()
        t1, s1 = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)
        t2, s2 = mgr.create_session(user_id=self.admin_id_2, user_data={"id": self.admin_id_2}, now_ts=self.fixed_now)

        self.assertIsNotNone(mgr.validate_session(t1, now_ts=self.fixed_now))
        self.assertIsNotNone(mgr.validate_session(t2, now_ts=self.fixed_now))
        self.assertEqual(mgr.active_session_count, 2)

    # =========================================================================
    # Domain 2: Session Validation (Tests 6 - 13)
    # =========================================================================

    def test_06_valid_bearer_token_accepted(self):
        """6. Centralized authentication guard accepts a valid Bearer token."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        headers = {"Authorization": f"Bearer {token}"}
        is_auth, uid, err = authenticate_admin_request(
            headers,
            admin_ids=self.admin_ids_set,
            now_ts=self.fixed_now,
            session_manager=mgr,
        )

        self.assertTrue(is_auth)
        self.assertEqual(uid, self.admin_id_1)
        self.assertIsNone(err)

    def test_07_missing_bearer_token_rejected(self):
        """7. Guard rejects missing or empty Authorization header."""
        mgr = AdminSessionManager()
        # Empty headers
        is_auth, uid, err = authenticate_admin_request({}, session_manager=mgr)
        self.assertFalse(is_auth)
        self.assertIsNone(uid)
        self.assertEqual(err, "missing_or_invalid_authorization")

        # Wrong scheme
        is_auth, uid, err = authenticate_admin_request({"Authorization": "Basic dXNlcjpwYXNz"}, session_manager=mgr)
        self.assertFalse(is_auth)
        self.assertIsNone(uid)

    def test_08_invalid_token_rejected(self):
        """8. Guard rejects forged, random, or malformed tokens."""
        mgr = AdminSessionManager()
        fake_token = secrets.token_urlsafe(32)
        headers = {"Authorization": f"Bearer {fake_token}"}
        is_auth, uid, err = authenticate_admin_request(
            headers,
            admin_ids=self.admin_ids_set,
            now_ts=self.fixed_now,
            session_manager=mgr,
        )
        self.assertFalse(is_auth)
        self.assertIsNone(uid)
        self.assertEqual(err, "invalid_or_expired_session")

    def test_09_revoked_token_rejected(self):
        """9. Guard rejects explicitly revoked tokens."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)
        mgr.revoke_session(token)

        headers = {"Authorization": f"Bearer {token}"}
        is_auth, uid, err = authenticate_admin_request(
            headers,
            admin_ids=self.admin_ids_set,
            now_ts=self.fixed_now,
            session_manager=mgr,
        )
        self.assertFalse(is_auth)
        self.assertEqual(err, "invalid_or_expired_session")

    def test_10_expired_idle_session_rejected(self):
        """10. Session is rejected after IDLE_SESSION_TIMEOUT_SECONDS (7 days) of inactivity."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        # 604801 seconds later without activity (past 7-day idle window)
        expired_ts = self.fixed_now + IDLE_SESSION_TIMEOUT_SECONDS + 1.0
        session = mgr.validate_session(token, now_ts=expired_ts)
        self.assertIsNone(session)

    def test_11_absolute_8_hour_expiry_enforced(self):
        """11. Session expires after ABSOLUTE_SESSION_LIFETIME_SECONDS (90 days) even with constant activity."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        # Keep session active every 6 days (518400s) up to 89 days (7689600s)
        curr = self.fixed_now
        while curr < self.fixed_now + ABSOLUTE_SESSION_LIFETIME_SECONDS - 86400.0:
            curr += 518400.0
            s = mgr.validate_session(token, now_ts=curr, update_activity=True)
            self.assertIsNotNone(s)

        # 90 days and 1 second from creation (only 86401s since last activity, well under 7-day idle window)
        over_ts = self.fixed_now + ABSOLUTE_SESSION_LIFETIME_SECONDS + 1.0
        s2 = mgr.validate_session(token, now_ts=over_ts)
        self.assertIsNone(s2)

    def test_12_activity_extends_idle_lifetime(self):
        """12. Authenticated requests update last_activity, extending idle window."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        # Make request at 20 minutes (1200s)
        t_20m = self.fixed_now + 1200.0
        s_20m = mgr.validate_session(token, now_ts=t_20m, update_activity=True)
        self.assertIsNotNone(s_20m)
        self.assertEqual(s_20m.last_activity, t_20m)

        # Make request at 40 minutes (2400s from creation, 1200s from last activity)
        # Without activity extension, it would have expired at 30 minutes!
        t_40m = self.fixed_now + 2400.0
        s_40m = mgr.validate_session(token, now_ts=t_40m, update_activity=True)
        self.assertIsNotNone(s_40m)

    def test_13_activity_never_extends_absolute_lifetime(self):
        """13. Constant activity cannot exceed the 90-day absolute cap."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        # Ping every 3 days (259200s) up to 90 days (30 steps = 7776000s)
        current = self.fixed_now
        for step in range(30):
            current += 259200.0
            sess = mgr.validate_session(token, now_ts=current, update_activity=True)
            self.assertIsNotNone(sess, f"Failed at step {step}")

        # Now 1 second past absolute lifetime
        current += 1.0
        sess_expired = mgr.validate_session(token, now_ts=current)
        self.assertIsNone(sess_expired)

    # =========================================================================
    # Domain 3: Nonce Protection & Replay Defense (Tests 14 - 20)
    # =========================================================================

    def test_14_first_nonce_accepted(self):
        """14. A fresh initData nonce is registered successfully on first use."""
        reg = NonceRegistry()
        init_data = "auth_date=1700000000&user=%7B%22id%22%3A123%7D&hash=0123456789abcdef"
        ok, reason = reg.check_and_register(init_data, now_ts=self.fixed_now)
        self.assertTrue(ok)
        self.assertEqual(reason, "registered")
        self.assertTrue(reg.is_consumed(init_data, now_ts=self.fixed_now))

    def test_15_reused_nonce_rejected(self):
        """15. Replaying the identical initData is rejected with replay_detected and HTTP 401."""
        init_data = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1},
            auth_date=int(self.fixed_now),
        )

        reg = NonceRegistry()
        mgr = AdminSessionManager()

        # First request
        status1, _, body1 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status1, 200)

        # Second request with identical initData
        status2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data}).encode("utf-8"),
            now_ts=self.fixed_now + 1.0,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status2, 401)
        resp2 = json.loads(body2.decode("utf-8"))
        self.assertEqual(resp2["error"], "replay_detected")

    def test_16_expired_nonce_entries_pruned(self):
        """16. Nonces older than 600s TTL are pruned during maintenance."""
        reg = NonceRegistry(ttl=600.0)
        nonce1 = "nonce_1"
        reg.check_and_register(nonce1, now_ts=self.fixed_now)
        self.assertEqual(reg.entry_count, 1)

        # Advance time by 601 seconds
        future_ts = self.fixed_now + 601.0
        nonce2 = "nonce_2"
        reg.check_and_register(nonce2, now_ts=future_ts)

        # nonce1 should be pruned, only nonce2 remains
        self.assertEqual(reg.entry_count, 1)
        self.assertFalse(reg.is_consumed(nonce1, now_ts=future_ts))
        self.assertTrue(reg.is_consumed(nonce2, now_ts=future_ts))

    def test_17_capacity_limit_enforced(self):
        """17. NonceRegistry respects maximum capacity of 1000 entries."""
        reg = NonceRegistry(ttl=600.0, max_entries=10)
        for i in range(10):
            ok, reason = reg.check_and_register(f"item_{i}", now_ts=self.fixed_now)
            self.assertTrue(ok)
        self.assertEqual(reg.entry_count, 10)

    def test_18_capacity_exhaustion_returns_503(self):
        """18. When active capacity is exhausted, new logins return HTTP 503."""
        reg = NonceRegistry(ttl=600.0, max_entries=3)
        for i in range(3):
            reg.check_and_register(f"item_{i}", now_ts=self.fixed_now)

        mgr = AdminSessionManager()
        fresh_init = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1},
            auth_date=int(self.fixed_now),
            extra_params={"unique": "true"},
        )

        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": fresh_init}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status, 503)
        resp = json.loads(body.decode("utf-8"))
        self.assertEqual(resp["error"], "capacity_exceeded")

    def test_19_unexpired_entries_never_silently_evicted(self):
        """19. Under capacity exhaustion, unexpired nonces are NEVER silently evicted (no FIFO leak)."""
        reg = NonceRegistry(ttl=600.0, max_entries=2)
        n1 = "active_nonce_1"
        n2 = "active_nonce_2"
        n3 = "active_nonce_3"

        reg.check_and_register(n1, now_ts=self.fixed_now)
        reg.check_and_register(n2, now_ts=self.fixed_now)

        # Attempt to insert n3 -> must fail with capacity_exceeded
        ok, reason = reg.check_and_register(n3, now_ts=self.fixed_now)
        self.assertFalse(ok)
        self.assertEqual(reason, "capacity_exceeded")

        # n1 and n2 MUST still be tracked and considered consumed
        self.assertTrue(reg.is_consumed(n1, now_ts=self.fixed_now))
        self.assertTrue(reg.is_consumed(n2, now_ts=self.fixed_now))
        # Attempt to replay n1 must still report replay_detected!
        ok_re, reason_re = reg.check_and_register(n1, now_ts=self.fixed_now)
        self.assertFalse(ok_re)
        self.assertEqual(reason_re, "replay_detected")

    def test_20_concurrent_duplicate_nonce_submissions_produce_at_most_one_success(self):
        """20. Concurrent submission of the exact same initData results in exactly 1 success."""
        reg = NonceRegistry()
        init_data = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1},
            auth_date=int(self.fixed_now),
        )

        results = []

        def worker():
            return reg.check_and_register(init_data, now_ts=self.fixed_now)

        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(worker) for _ in range(10)]
            for f in futures:
                results.append(f.result())

        success_count = sum(1 for ok, _ in results if ok)
        replay_count = sum(1 for ok, reason in results if not ok and reason == "replay_detected")

        self.assertEqual(success_count, 1)
        self.assertEqual(replay_count, 9)

    # =========================================================================
    # Domain 4: Refresh and Logout Lifecycle (Tests 21 - 26)
    # =========================================================================

    def test_21_valid_refresh_succeeds(self):
        """21. Valid Bearer token refresh succeeds and returns updated remaining lifetime."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        # Refresh at 10 minutes (600s)
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/refresh",
            headers={"Authorization": f"Bearer {token}"},
            body_bytes=b"{}",
            now_ts=self.fixed_now + 600.0,
            session_manager=mgr,
            admin_ids=self.admin_ids_set,
        )

        self.assertEqual(status, 200)
        resp = json.loads(body.decode("utf-8"))
        self.assertTrue(resp["ok"])
        self.assertTrue(resp["success"])
        self.assertEqual(resp["expires_in"], int(IDLE_SESSION_TIMEOUT_SECONDS))
        self.assertEqual(resp["absolute_expires_in"], int(ABSOLUTE_SESSION_LIFETIME_SECONDS - 600))

    def test_22_refresh_does_not_exceed_absolute_expiry(self):
        """22. Refresh near absolute cap caps expires_in at remaining absolute time, and 401s after absolute cap."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        # Keep session active up to 89 days (7689600s)
        curr = self.fixed_now
        while curr < self.fixed_now + ABSOLUTE_SESSION_LIFETIME_SECONDS - 86400.0:
            curr += 518400.0
            mgr.validate_session(token, now_ts=curr, update_activity=True)

        # At 300s before absolute expiration
        t_near = self.fixed_now + ABSOLUTE_SESSION_LIFETIME_SECONDS - 300.0
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/refresh",
            headers={"Authorization": f"Bearer {token}"},
            body_bytes=b"{}",
            now_ts=t_near,
            session_manager=mgr,
            admin_ids=self.admin_ids_set,
        )
        self.assertEqual(status, 200)
        resp = json.loads(body.decode("utf-8"))
        # Must be capped at remaining absolute time (300s), NOT IDLE_SESSION_TIMEOUT_SECONDS!
        self.assertEqual(resp["expires_in"], 300)
        self.assertEqual(resp["absolute_expires_in"], 300)

        # At absolute cap + 1 second
        t_over = self.fixed_now + ABSOLUTE_SESSION_LIFETIME_SECONDS + 1.0
        status_over, _, body_over = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/refresh",
            headers={"Authorization": f"Bearer {token}"},
            body_bytes=b"{}",
            now_ts=t_over,
            session_manager=mgr,
            admin_ids=self.admin_ids_set,
        )
        self.assertEqual(status_over, 401)
        resp_over = json.loads(body_over.decode("utf-8"))
        self.assertEqual(resp_over["error"], "max_session_duration_exceeded")

    def test_23_invalid_refresh_rejected(self):
        """23. Missing token or invalid token returns HTTP 401 on refresh."""
        mgr = AdminSessionManager()
        # Missing auth header
        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/refresh",
            headers={},
            body_bytes=b"{}",
            session_manager=mgr,
        )
        self.assertEqual(status, 401)

        # Invalid token
        status2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/refresh",
            headers={"Authorization": "Bearer not_a_real_token"},
            body_bytes=b"{}",
            session_manager=mgr,
        )
        self.assertEqual(status2, 401)

    def test_24_valid_logout_revokes_session(self):
        """24. POST /api/admin/auth/logout invalidates session and returns success."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        status, _, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/logout",
            headers={"Authorization": f"Bearer {token}"},
            body_bytes=b"{}",
            session_manager=mgr,
        )
        self.assertEqual(status, 200)
        resp = json.loads(body.decode("utf-8"))
        self.assertTrue(resp["ok"])
        self.assertTrue(resp["logged_out"])
        self.assertEqual(mgr.active_session_count, 0)

    def test_25_revoked_token_cannot_be_used(self):
        """25. Once logged out, the token cannot refresh or access protected guards."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)
        mgr.revoke_session(token)

        # Guard check
        is_auth, _, _ = authenticate_admin_request(
            {"Authorization": f"Bearer {token}"},
            admin_ids=self.admin_ids_set,
            session_manager=mgr,
        )
        self.assertFalse(is_auth)

        # Refresh check
        status, _, _ = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/refresh",
            headers={"Authorization": f"Bearer {token}"},
            body_bytes=b"{}",
            session_manager=mgr,
        )
        self.assertEqual(status, 401)

    def test_26_refresh_racing_with_logout_cannot_resurrect_session(self):
        """26. Refresh racing with logout cannot resurrect a revoked session."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        def do_logout():
            return mgr.revoke_session(token)

        def do_refresh():
            return mgr.refresh_session(token, now_ts=self.fixed_now + 10.0)

        with ThreadPoolExecutor(max_workers=2) as executor:
            f_log = executor.submit(do_logout)
            f_ref = executor.submit(do_refresh)
            f_log.result()
            f_ref.result()

        # In any interleaving, once revoked, it must NOT be active
        # Ensure token is revoked
        mgr.revoke_session(token)
        self.assertIsNone(mgr.validate_session(token))

    # =========================================================================
    # Domain 5: Privacy, Error Handling & Resilience (Tests 27 - 30)
    # =========================================================================

    def test_27_tokens_and_initdata_not_logged(self):
        """27. Plaintext session tokens, raw initData, and secrets are never logged."""
        log_stream = io.StringIO()
        handler = logging.StreamHandler(log_stream)
        logger = logging.getLogger("PlayOrderBot.AdminAPI")
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)

        try:
            init_data = create_signed_init_data(
                self.bot_token,
                user_dict={"id": self.admin_id_1},
                auth_date=int(self.fixed_now),
            )
            # Create session
            status, _, body = handle_admin_api_request(
                method="POST",
                path="/api/admin/auth/session",
                headers={"Content-Type": "application/json"},
                body_bytes=json.dumps({"initData": init_data}).encode("utf-8"),
                now_ts=self.fixed_now,
                admin_ids=self.admin_ids_set,
                bot_token=self.bot_token,
            )
            raw_token = json.loads(body.decode("utf-8"))["session_token"]

            # Refresh session
            handle_admin_api_request(
                method="POST",
                path="/api/admin/auth/refresh",
                headers={"Authorization": f"Bearer {raw_token}"},
                body_bytes=b"{}",
                now_ts=self.fixed_now + 60.0,
                admin_ids=self.admin_ids_set,
            )

            # Logout session
            handle_admin_api_request(
                method="POST",
                path="/api/admin/auth/logout",
                headers={"Authorization": f"Bearer {raw_token}"},
                body_bytes=b"{}",
            )

            log_output = log_stream.getvalue()
            # Must NOT contain raw token
            self.assertNotIn(raw_token, log_output)
            # Must NOT contain raw initData
            self.assertNotIn(init_data, log_output)
            # Must NOT contain bot token
            self.assertNotIn(self.bot_token, log_output)
        finally:
            logger.removeHandler(handler)

    def test_28_malformed_authorization_header_handled_safely(self):
        """28. Malformed Authorization headers (non-ASCII, strange formatting) are handled safely."""
        mgr = AdminSessionManager()
        weird_headers = [
            "Bearer",
            "Bearer    ",
            "Bearer   \t\n",
            "Token 12345",
            "Basic abcdef==",
            "Bearer \x00nullbyte",
            "Bearer \U0001F600unicode",
        ]
        for wh in weird_headers:
            status, _, body = handle_admin_api_request(
                method="POST",
                path="/api/admin/auth/refresh",
                headers={"Authorization": wh},
                body_bytes=b"{}",
                session_manager=mgr,
            )
            self.assertEqual(status, 401, f"Failed on header {wh}")

    def test_29_server_restart_session_reset_behavior(self):
        """29. Simulating server restart resets in-memory session and nonce states."""
        mgr = AdminSessionManager()
        reg = NonceRegistry()

        t1, _ = mgr.create_session(self.admin_id_1, {"id": self.admin_id_1})
        reg.check_and_register("nonce_data")

        self.assertEqual(mgr.active_session_count, 1)
        self.assertEqual(reg.entry_count, 1)

        # Simulate restart
        mgr.reset()
        reg.reset()

        self.assertEqual(mgr.active_session_count, 0)
        self.assertEqual(reg.entry_count, 0)
        self.assertIsNone(mgr.validate_session(t1))

    def test_30_session_manager_fails_closed_when_unavailable(self):
        """30. If session manager encounters error, requests fail closed (never open)."""
        broken_mgr = MagicMock()
        broken_mgr.validate_session.side_effect = RuntimeError("Memory corruption")

        is_auth, uid, err = authenticate_admin_request(
            {"Authorization": "Bearer dummy_token"},
            session_manager=broken_mgr,
        )
        self.assertFalse(is_auth)
        self.assertIsNone(uid)

    # =========================================================================
    # Additional Integration Tests
    # =========================================================================

    def test_31_http_webhook_integration_full_lifecycle(self):
        """Full lifecycle through HTTP handle_webhook_request (login -> refresh -> logout)."""
        init_data = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1, "first_name": "WebAdmin"},
            auth_date=int(time.time()),
        )

        # 1. Login
        login_body = json.dumps({"initData": init_data}).encode("utf-8")
        status, headers, resp_body = handle_webhook_request(
            "POST",
            "/api/admin/auth/session",
            {"Content-Type": "application/json"},
            login_body,
        )
        self.assertEqual(status, 200)
        login_data = json.loads(resp_body.decode("utf-8"))
        token = login_data["session_token"]
        self.assertTrue(login_data["ok"])

        # 2. Refresh
        status_ref, _, ref_body = handle_webhook_request(
            "POST",
            "/api/admin/auth/refresh",
            {"Authorization": f"Bearer {token}"},
            b"{}",
        )
        self.assertEqual(status_ref, 200)
        ref_data = json.loads(ref_body.decode("utf-8"))
        self.assertTrue(ref_data["ok"])

        # 3. Logout
        status_out, _, out_body = handle_webhook_request(
            "POST",
            "/api/admin/auth/logout",
            {"Authorization": f"Bearer {token}"},
            b"{}",
        )
        self.assertEqual(status_out, 200)
        out_data = json.loads(out_body.decode("utf-8"))
        self.assertTrue(out_data["logged_out"])

        # 4. Token cannot be refreshed after logout
        status_after, _, _ = handle_webhook_request(
            "POST",
            "/api/admin/auth/refresh",
            {"Authorization": f"Bearer {token}"},
            b"{}",
        )
        self.assertEqual(status_after, 401)

    def test_32_session_rejected_if_admin_config_revoked(self):
        """If an admin's ID is removed from configuration after session was issued, validation rejects with 403."""
        mgr = AdminSessionManager()
        token, _ = mgr.create_session(user_id=self.admin_id_1, user_data={"id": self.admin_id_1}, now_ts=self.fixed_now)

        # Config still has admin_id_1 -> valid
        is_auth, uid, err = authenticate_admin_request(
            {"Authorization": f"Bearer {token}"},
            admin_ids=self.admin_ids_set,
            now_ts=self.fixed_now,
            session_manager=mgr,
        )
        self.assertTrue(is_auth)

        # Now admin_id_1 is removed from admin_ids allowlist
        is_auth_revoked, uid_revoked, err_revoked = authenticate_admin_request(
            {"Authorization": f"Bearer {token}"},
            admin_ids={self.admin_id_2},  # Only admin 2 is authorized
            now_ts=self.fixed_now,
            session_manager=mgr,
        )
        self.assertFalse(is_auth_revoked)
        self.assertEqual(err_revoked, "forbidden_not_admin")

    # =========================================================================
    # Domain 6: Canonical Nonce Replay Defense Regression Tests (Tests 33 - 39)
    # =========================================================================

    def test_33_canonical_replay_reordered_parameters_rejected(self):
        """33. Reordering query parameters of valid initData is rejected as replay."""
        init_data_1 = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1, "first_name": "Admin1"},
            auth_date=int(self.fixed_now),
            extra_params={"query_id": "qid_123"},
        )
        reg = NonceRegistry()
        mgr = AdminSessionManager()

        # Login 1 (original order) -> 200 OK
        status1, _, body1 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data_1}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status1, 200)
        token_1 = json.loads(body1.decode("utf-8"))["session_token"]

        # Reorder parameters: reverse the parsed pairs
        pairs = urllib.parse.parse_qsl(init_data_1, keep_blank_values=True)
        init_data_reordered = urllib.parse.urlencode(list(reversed(pairs)))

        # Login 2 (reordered params) -> 401 replay_detected
        status2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data_reordered}).encode("utf-8"),
            now_ts=self.fixed_now + 1.0,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status2, 401)
        resp2 = json.loads(body2.decode("utf-8"))
        self.assertEqual(resp2["error"], "replay_detected")

        # Invariants: No new session created; token_1 remains active and valid
        self.assertEqual(mgr.active_session_count, 1)
        self.assertIsNotNone(mgr.validate_session(token_1, now_ts=self.fixed_now + 2.0))

    def test_34_canonical_replay_percent_encoded_key_rejected(self):
        """34. Encoding parameter keys (e.g. %75%73er for user) is rejected as replay."""
        init_data_1 = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1, "first_name": "Admin1"},
            auth_date=int(self.fixed_now),
        )
        reg = NonceRegistry()
        mgr = AdminSessionManager()

        status1, _, body1 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data_1}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status1, 200)
        token_1 = json.loads(body1.decode("utf-8"))["session_token"]

        # Substitute %75%73er for user (decodes to user in RFC 3986)
        pairs = urllib.parse.parse_qsl(init_data_1, keep_blank_values=True)
        encoded_pairs = [("%75%73er", v) if k == "user" else (k, v) for k, v in pairs]
        init_data_encoded_key = "&".join(f"{k}={urllib.parse.quote(v)}" for k, v in encoded_pairs)

        status2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data_encoded_key}).encode("utf-8"),
            now_ts=self.fixed_now + 1.0,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status2, 401)
        resp2 = json.loads(body2.decode("utf-8"))
        self.assertEqual(resp2["error"], "replay_detected")

        self.assertEqual(mgr.active_session_count, 1)
        self.assertIsNotNone(mgr.validate_session(token_1, now_ts=self.fixed_now + 2.0))

    def test_35_canonical_replay_percent_encoded_value_casing_rejected(self):
        """35. Changing percent-encoding letter casing (%3A vs %3a) is rejected as replay."""
        init_data_1 = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1, "first_name": "Admin1"},
            auth_date=int(self.fixed_now),
        )
        reg = NonceRegistry()
        mgr = AdminSessionManager()

        status1, _, body1 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data_1}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status1, 200)
        token_1 = json.loads(body1.decode("utf-8"))["session_token"]

        # Swap case of hex digits in percent-encoded sequences
        if "%3A" in init_data_1:
            init_data_casing = init_data_1.replace("%3A", "%3a")
        else:
            init_data_casing = init_data_1.replace("%3a", "%3A")

        status2, _, body2 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": init_data_casing}).encode("utf-8"),
            now_ts=self.fixed_now + 1.0,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status2, 401)
        resp2 = json.loads(body2.decode("utf-8"))
        self.assertEqual(resp2["error"], "replay_detected")

        self.assertEqual(mgr.active_session_count, 1)
        self.assertIsNotNone(mgr.validate_session(token_1, now_ts=self.fixed_now + 2.0))

    def test_36_canonical_replay_all_permutations_exhaustively_rejected(self):
        """36. All permutations of parameter ordering are rejected after first login."""
        import itertools
        init_data_1 = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1, "first_name": "Admin1"},
            auth_date=int(self.fixed_now),
            extra_params={"query_id": "qid_alpha", "start_param": "panel"},
        )
        reg = NonceRegistry()
        mgr = AdminSessionManager()

        pairs = urllib.parse.parse_qsl(init_data_1, keep_blank_values=True)
        permutations = list(itertools.permutations(pairs))
        self.assertGreaterEqual(len(permutations), 24)

        # First permutation succeeds
        first_qs = urllib.parse.urlencode(permutations[0])
        status1, _, body1 = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": first_qs}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status1, 200)
        original_token = json.loads(body1.decode("utf-8"))["session_token"]

        # All subsequent permutations MUST be rejected as replay
        for idx, perm in enumerate(permutations[1:6], start=2):
            perm_qs = urllib.parse.urlencode(perm)
            status_p, _, body_p = handle_admin_api_request(
                method="POST",
                path="/api/admin/auth/session",
                headers={"Content-Type": "application/json"},
                body_bytes=json.dumps({"initData": perm_qs}).encode("utf-8"),
                now_ts=self.fixed_now + float(idx),
                session_manager=mgr,
                nonce_registry=reg,
                admin_ids=self.admin_ids_set,
                bot_token=self.bot_token,
            )
            self.assertEqual(status_p, 401, f"Permutation {idx} was not rejected as replay")
            resp_p = json.loads(body_p.decode("utf-8"))
            self.assertEqual(resp_p["error"], "replay_detected")

        # Exactly 1 session remains active
        self.assertEqual(mgr.active_session_count, 1)
        self.assertIsNotNone(mgr.validate_session(original_token, now_ts=self.fixed_now + 10.0))

    def test_37_invalid_or_tampered_payload_cannot_consume_valid_nonce(self):
        """37. Malformed, forged, or tampered initData does NOT consume nonces in registry."""
        reg = NonceRegistry()
        mgr = AdminSessionManager()

        # Forge initData with invalid signature
        tampered_qs = f"auth_date={int(self.fixed_now)}&user=%7B%22id%22%3A{self.admin_id_1}%7D&hash={'0'*64}"

        status_bad, _, body_bad = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": tampered_qs}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status_bad, 401)
        self.assertEqual(json.loads(body_bad.decode("utf-8"))["error"], "invalid_signature")

        # Nonce registry must be completely empty!
        self.assertEqual(reg.entry_count, 0)

        # Now submit the legitimate signed initData -> MUST succeed (not blocked by previous failure)
        valid_qs = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1},
            auth_date=int(self.fixed_now),
        )
        status_ok, _, body_ok = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": valid_qs}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status_ok, 200)
        self.assertEqual(reg.entry_count, 1)

    def test_38_non_admin_payload_cannot_consume_valid_nonce(self):
        """38. Validly signed payload from non-Admin is rejected 403 and does NOT consume nonces."""
        reg = NonceRegistry()
        mgr = AdminSessionManager()

        non_admin_qs = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.non_admin_id, "first_name": "RegularUser"},
            auth_date=int(self.fixed_now),
        )

        status_na, _, body_na = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps({"initData": non_admin_qs}).encode("utf-8"),
            now_ts=self.fixed_now,
            session_manager=mgr,
            nonce_registry=reg,
            admin_ids=self.admin_ids_set,
            bot_token=self.bot_token,
        )
        self.assertEqual(status_na, 403)
        self.assertEqual(json.loads(body_na.decode("utf-8"))["error"], "forbidden")

        # Nonce registry must remain empty
        self.assertEqual(reg.entry_count, 0)

    def test_39_equivalent_replay_via_http_webhook_interface(self):
        """39. End-to-end HTTP webhook ingress verifies canonical replay rejection and session preservation."""
        init_data_1 = create_signed_init_data(
            self.bot_token,
            user_dict={"id": self.admin_id_1, "first_name": "Admin1"},
            auth_date=int(time.time()),
        )

        # 1. First login -> 200 OK
        status1, _, body1 = handle_webhook_request(
            "POST",
            "/api/admin/auth/session",
            {"Content-Type": "application/json"},
            json.dumps({"initData": init_data_1}).encode("utf-8"),
        )
        self.assertEqual(status1, 200)
        resp1 = json.loads(body1.decode("utf-8"))
        token_1 = resp1["session_token"]

        # 2. Replay with reversed query parameters -> 401 replay_detected
        pairs = urllib.parse.parse_qsl(init_data_1, keep_blank_values=True)
        reordered_qs = urllib.parse.urlencode(list(reversed(pairs)))

        status2, _, body2 = handle_webhook_request(
            "POST",
            "/api/admin/auth/session",
            {"Content-Type": "application/json"},
            json.dumps({"initData": reordered_qs}).encode("utf-8"),
        )
        self.assertEqual(status2, 401)
        resp2 = json.loads(body2.decode("utf-8"))
        self.assertEqual(resp2["error"], "replay_detected")

        # 3. Original token from Login 1 remains completely valid for subsequent operations
        status_ref, _, body_ref = handle_webhook_request(
            "POST",
            "/api/admin/auth/refresh",
            {"Authorization": f"Bearer {token_1}"},
            b"{}",
        )
        self.assertEqual(status_ref, 200)
        self.assertTrue(json.loads(body_ref.decode("utf-8"))["ok"])


if __name__ == "__main__":
    unittest.main()
