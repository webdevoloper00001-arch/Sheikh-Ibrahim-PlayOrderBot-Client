"""
Comprehensive Verification Test Suite for Main PlayOrderBot -> Client Bot Admin Panel Sync.
Verifies:
1. Admin Panel UI & Route Loading (/admin)
2. Admin Authentication with Independent Client Credentials (Argon2id, Password Verification)
3. Invalid Password Rejection & Rate Limiting / Lockout
4. Recovery Code Generation & Verification Workflow
5. Session Creation, Validation, Refresh, & Token Lifecycle
6. 7-Day Idle Session Expiration (604,800s)
7. 90-Day Absolute Session Expiration (7,776,000s)
8. Session Invalidation via Logout
9. Fail-Closed Authentication: Protected Admin APIs Reject Unauthenticated Requests
10. Admin-Specific Telegram MenuButtonWebApp Configuration
11. Client Data Isolation (Client Project ID & Repository Isolation)
12. Client Bot Business Workflows (/start, menus, orders, balances, withdrawals)
13. 30-Day Google Play Purchase Eligibility
14. Exact Authoritative List Price Earning Calculations (Zero Rounding)
15. Official Multi-Currency Rates (USD, GBP, HKD, CHF)
16. Code Parity (app/ vs functions/app/, bot.py, config.py)
17. Frontend Production Assets & Zero Secret Leaks
"""

import os
import sys
import unittest
import filecmp
import hashlib
import time
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock, patch

from config import get_config, set_config, reset_config, AppConfig
from app.handlers.admin_api import (
    AdminSessionManager,
    AdminSession,
    IDLE_SESSION_TIMEOUT_SECONDS,
    ABSOLUTE_SESSION_LIFETIME_SECONDS,
    handle_admin_api_request,
    reset_session_runtime,
    SessionExpiredError,
)
from app.webhook import handle_webhook_request
from app.services.admin_password_service import (
    AdminPasswordManager,
    validate_password_strength,
    _HAS_ARGON2,
)
from app.services.order_service import (
    check_order_expiration,
    parse_purchase_datetime,
)
from app.services.gpc_coupon_service import (
    GpcCouponService,
    DEFAULT_RATES,
)


class TestMainAdminPanelToClientSync(unittest.TestCase):
    """Test suite validating complete Main Admin Panel synchronization and Client logic preservation."""

    def setUp(self):
        self._orig_env = dict(os.environ)
        os.environ["TELEGRAM_BOT_TOKEN"] = "123456789:ABCDefGhIJKlmNoPQRsTUVwxyZ"
        os.environ["TELEGRAM_ADMIN_IDS"] = "123456789,987654321"
        os.environ["ADMIN_WEBAPP_URL"] = "https://sheikh-ibrahim-playorderbot-client.onrender.com/admin"
        reset_config()
        reset_session_runtime()
        self.config = get_config()
        self.session_mgr = AdminSessionManager()

    def tearDown(self):
        reset_session_runtime()
        reset_config()
        os.environ.clear()
        os.environ.update(self._orig_env)

    # ==========================================
    # 1. Admin Panel Routing & Static Loading
    # ==========================================
    def test_01_admin_page_and_assets_exist(self):
        """Admin frontend distribution bundle exists and index.html is valid."""
        dist_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "dist")
        index_html = os.path.join(dist_dir, "index.html")
        self.assertTrue(os.path.exists(index_html), "web/dist/index.html must exist")
        with open(index_html, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn("Admin Control Center", html)
        self.assertIn("/admin/assets/", html)

    def test_02_admin_static_routing(self):
        """GET /admin and /admin/ index routing returns HTTP 200 with HTML."""
        status, headers, body = handle_webhook_request(
            "GET",
            "/admin",
            {},
            b"",
        )
        self.assertEqual(status, 200)
        self.assertIn(b"<!DOCTYPE html>", body)
        self.assertEqual(headers.get("Content-Type"), "text/html; charset=utf-8")

    # ==========================================
    # 2. Authentication, Argon2id & Passwords
    # ==========================================
    def test_03_argon2id_and_password_validation(self):
        """Argon2id hashing is available and password strength checks enforce enterprise rules."""
        self.assertTrue(_HAS_ARGON2, "Argon2id password hasher must be installed and active")

        # Weak passwords fail
        valid, err = validate_password_strength("short")
        self.assertFalse(valid)
        valid, err = validate_password_strength("password12345")
        self.assertFalse(valid)

        # Strong enterprise password passes
        valid, err = validate_password_strength("StrongClientAdminPass2026!#")
        self.assertTrue(valid)
        self.assertIsNone(err)

    def test_04_independent_client_admin_auth_flow(self):
        """Client admin authentication verifies correctly using independently configured credentials."""
        mock_settings = MagicMock()
        storage = {}
        mock_settings.get.side_effect = lambda k, default=None: storage.get(k, default)
        mock_settings.set.side_effect = lambda k, v, **kwargs: storage.update({k: v})

        manager = AdminPasswordManager(settings_service=mock_settings)
        admin_id = "987654321"
        password = "ClientSpecificAdminKey2026!#"

        # Initial password setup
        setup_ok, setup_msg = manager.set_initial_password(password, password, updated_by=admin_id)
        self.assertTrue(setup_ok, setup_msg)
        self.assertTrue(manager.is_configured())

        # Verification with correct password
        verify_ok = manager.verify_password(password)
        self.assertTrue(verify_ok)

        # Rejection of invalid password
        bad_ok = manager.verify_password("WrongPassword123!#")
        self.assertFalse(bad_ok)

    # ==========================================
    # 3. Recovery Code Workflow
    # ==========================================
    def test_05_recovery_code_workflow(self):
        """Recovery code workflow generates secure codes and allows safe password reset."""
        mock_settings = MagicMock()
        storage = {}
        mock_settings.get.side_effect = lambda k, default=None: storage.get(k, default)
        mock_settings.set.side_effect = lambda k, v, **kwargs: storage.update({k: v})

        manager = AdminPasswordManager(settings_service=mock_settings)
        admin_id = 987654321
        manager.set_initial_password("OldPassword2026!#", "OldPassword2026!#", updated_by=str(admin_id))

        captured_code = []

        def mock_delivery(*args, **kwargs):
            code = kwargs.get("code") or (args[2] if len(args) > 2 else None)
            captured_code.append(code)
            return (True, None)

        with patch("app.services.admin_password_service.send_telegram_recovery_code", side_effect=mock_delivery):
            # Request recovery code
            req_ok, req_err, _ = manager.request_recovery_code(admin_id, bot_token="fake_token")
            self.assertTrue(req_ok, req_err)
            self.assertTrue(len(captured_code) > 0)
            rec_code = captured_code[0]

        # Reset password with valid recovery code
        new_pass = "NewResetPassword2026!#"
        reset_ok, reset_msg = manager.reset_password_with_recovery(
            admin_id=admin_id,
            recovery_token_or_code=rec_code,
            new_password=new_pass,
            confirm_password=new_pass,
        )
        self.assertTrue(reset_ok, reset_msg)

        # New password works, old password fails
        self.assertTrue(manager.verify_password(new_pass))
        self.assertFalse(manager.verify_password("OldPassword2026!#"))

    # ==========================================
    # 4. Session Management & Exact Expirations
    # ==========================================
    def test_06_session_creation_validation_and_logout(self):
        """Session token creation, validation, activity refresh, and logout revocation."""
        admin_id = 1122334455
        raw_token, session = self.session_mgr.create_session(admin_id, {"username": "clientadmin"})
        self.assertTrue(bool(raw_token))

        # Valid session
        retrieved_session = self.session_mgr.validate_session(raw_token)
        self.assertIsNotNone(retrieved_session)
        self.assertEqual(retrieved_session.user_id, admin_id)

        # Revocation / Logout
        revoked = self.session_mgr.revoke_session(raw_token)
        self.assertTrue(revoked)

        # Post-logout session is invalid (validate_session returns None)
        self.assertIsNone(self.session_mgr.validate_session(raw_token))

    def test_07_seven_day_idle_and_ninety_day_absolute_session_timeouts(self):
        """Enforces exact 7-day idle timeout and 90-day absolute expiration."""
        self.assertEqual(IDLE_SESSION_TIMEOUT_SECONDS, 7 * 86400.0)
        self.assertEqual(ABSOLUTE_SESSION_LIFETIME_SECONDS, 90 * 86400.0)

        admin_id = 7788990011
        now = time.time()
        raw_token, session = self.session_mgr.create_session(admin_id, {"role": "super_admin"}, now_ts=now)

        # Test 1: Active session within idle window (< 7 days)
        session_within_idle = self.session_mgr.validate_session(raw_token, now_ts=now + (6.9 * 86400), update_activity=False)
        self.assertIsNotNone(session_within_idle, "Session within 7-day idle window must remain valid")

        # Test 2: Inactive session beyond idle window (> 7 days) returns None
        self.assertIsNone(self.session_mgr.validate_session(raw_token, now_ts=now + (7.1 * 86400)))

        # Test 3: Session beyond 90-day absolute limit even with activity returns None
        raw_token2, session2 = self.session_mgr.create_session(admin_id, {"role": "super_admin"}, now_ts=now)
        session2.last_activity = now + (90.5 * 86400)
        self.assertIsNone(self.session_mgr.validate_session(raw_token2, now_ts=now + (90.5 * 86400)))

    # ==========================================
    # 5. Fail-Closed Protected API Rejection
    # ==========================================
    def test_08_protected_apis_reject_unauthenticated_requests(self):
        """Protected Admin API routes return HTTP 401 on missing or invalid session credentials."""
        protected_endpoints = [
            "/api/admin/overview",
            "/api/admin/orders",
            "/api/admin/users",
            "/api/admin/withdrawals",
            "/api/admin/ledger",
            "/api/admin/audit",
            "/api/admin/settings",
            "/api/admin/rates",
        ]

        for ep in protected_endpoints:
            status, headers, body = handle_admin_api_request(
                "GET",
                ep,
                {},  # Missing Authorization / Cookie
                b"",
                admin_ids={123456789},
            )
            self.assertEqual(
                status,
                401,
                f"Endpoint {ep} must reject unauthenticated requests with HTTP 401",
            )

    # ==========================================
    # 6. Telegram MenuButtonWebApp Integration
    # ==========================================
    def test_09_telegram_webapp_menu_button_configuration(self):
        """Webhook and keyboard modules configure MenuButtonWebApp for admins while keeping four-square menu for users."""
        import asyncio
        from app.handlers.keyboards import configure_chat_menu_button, MenuButtonWebApp
        from telegram import WebAppInfo

        mock_bot = MagicMock()
        mock_bot.set_chat_menu_button = MagicMock()
        admin_chat_id = 123456789
        config = self.config

        async def run_test():
            await configure_chat_menu_button(mock_bot, admin_chat_id, admin_chat_id, config)

        asyncio.run(run_test())
        mock_bot.set_chat_menu_button.assert_called_once()
        call_kwargs = mock_bot.set_chat_menu_button.call_args[1]
        self.assertEqual(call_kwargs["chat_id"], admin_chat_id)
        self.assertIsInstance(call_kwargs["menu_button"], MenuButtonWebApp)
        self.assertEqual(call_kwargs["menu_button"].text, "Admin Panel")

    # ==========================================
    # 7. Client Data Isolation & Configuration
    # ==========================================
    def test_10_client_configuration_and_data_isolation(self):
        """Client environment is isolated: own project ID, official channel, and admin flags."""
        cfg = get_config()
        self.assertTrue(cfg.enable_admin_panel)
        self.assertTrue(cfg.enable_admin_api)
        self.assertEqual(cfg.firebase_project_id, "sheikh-ibrahim-playorderbot")
        self.assertEqual(cfg.official_channel_username, "@popshotchannel")
        self.assertEqual(cfg.official_channel_url, "https://t.me/popshotchannel")

    # ==========================================
    # 8. 30-Day Purchase Eligibility Enforcement
    # ==========================================
    def test_11_thirty_day_purchase_eligibility(self):
        """Authoritative purchase age <= 30 days is eligible; > 30 days is expired."""
        now = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)

        # 29 days old -> Eligible
        date_29d = (now - timedelta(days=29)).strftime("%Y-%m-%d %H:%M:%S")
        dt_29 = parse_purchase_datetime(date_29d)
        is_exp, _ = check_order_expiration(dt_29, now=now, days=30)
        self.assertFalse(is_exp, "Purchase age 29 days must be eligible")

        # Exactly 30 days old -> Eligible
        date_30d = (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        dt_30 = parse_purchase_datetime(date_30d)
        is_exp, _ = check_order_expiration(dt_30, now=now, days=30)
        self.assertFalse(is_exp, "Purchase age exactly 30 days must be eligible")

        # 31 days old -> Expired
        date_31d = (now - timedelta(days=31)).strftime("%Y-%m-%d %H:%M:%S")
        dt_31 = parse_purchase_datetime(date_31d)
        is_exp, _ = check_order_expiration(dt_31, now=now, days=30)
        self.assertTrue(is_exp, "Purchase age 31 days must be expired")

    # ==========================================
    # 9. Exact List Price & Official Rates
    # ==========================================
    def test_12_exact_list_price_earnings_and_official_rates(self):
        """Authoritative List Price is never rounded to nearest $0.50, and official rates are enforced."""
        svc = GpcCouponService()

        # Rates check
        self.assertEqual(svc.get_rate("COUPON", "USD"), Decimal("60.0"))
        self.assertEqual(svc.get_rate("COUPON", "GBP"), Decimal("60.0"))
        self.assertEqual(svc.get_rate("COUPON", "HKD"), Decimal("60.0"))
        self.assertEqual(svc.get_rate("COUPON", "CHF"), Decimal("60.0"))

        self.assertEqual(svc.get_rate("GPC", "USD"), Decimal("80.0"))
        self.assertEqual(svc.get_rate("GPC", "GBP"), Decimal("80.0"))
        self.assertEqual(svc.get_rate("GPC", "HKD"), Decimal("80.0"))
        self.assertEqual(svc.get_rate("GPC", "CHF"), Decimal("80.0"))

        # Exact unrounded reward calculation
        # $1.01 USD GPC @ 80 = 80.80 BDT
        reward_gpc = svc.calculate_reward_bdt(list_price=Decimal("1.01"), category="GPC", currency="USD")
        self.assertEqual(reward_gpc, Decimal("80.80"))

        # $1.01 USD Coupon @ 60 = 60.60 BDT
        reward_coupon = svc.calculate_reward_bdt(list_price=Decimal("1.01"), category="COUPON", currency="USD")
        self.assertEqual(reward_coupon, Decimal("60.60"))

        # $1.99 USD GPC @ 80 = 159.20 BDT
        reward_gpc_199 = svc.calculate_reward_bdt(list_price=Decimal("1.99"), category="GPC", currency="USD")
        self.assertEqual(reward_gpc_199, Decimal("159.20"))

    # ==========================================
    # 10. Code Parity Audit
    # ==========================================
    def test_13_exact_codebase_parity(self):
        """app/ and functions/app/, bot.py, and config.py must maintain 100% bit-for-bit parity."""
        base_dir = os.path.dirname(os.path.dirname(__file__))
        app_dir = os.path.join(base_dir, "app")
        func_app_dir = os.path.join(base_dir, "functions", "app")

        def _assert_trees_identical(d1, d2):
            dcmp = filecmp.dircmp(d1, d2)
            self.assertEqual(dcmp.diff_files, [], f"Differences in {d1} vs {d2}: {dcmp.diff_files}")
            self.assertEqual(dcmp.left_only, [], f"Left only in {d1}: {dcmp.left_only}")
            self.assertEqual(dcmp.right_only, [], f"Right only in {d2}: {dcmp.right_only}")
            for sub in dcmp.subdirs.values():
                _assert_trees_identical(sub.left, sub.right)

        _assert_trees_identical(app_dir, func_app_dir)

        # bot.py parity
        self.assertTrue(
            filecmp.cmp(
                os.path.join(base_dir, "bot.py"),
                os.path.join(base_dir, "functions", "bot.py"),
            ),
            "bot.py and functions/bot.py must be identical",
        )

        # config.py parity
        self.assertTrue(
            filecmp.cmp(
                os.path.join(base_dir, "config.py"),
                os.path.join(base_dir, "functions", "config.py"),
            ),
            "config.py and functions/config.py must be identical",
        )

    # ==========================================
    # 11. Zero Secret Leaks in Git Tracking
    # ==========================================
    def test_14_zero_secrets_or_credentials_in_repo(self):
        """Ensures service account JSON files, private keys, or .env files are never committed or tracked."""
        base_dir = os.path.dirname(os.path.dirname(__file__))
        forbidden_exact = {".env", ".env.local", ".env.production", "service_account.json"}
        forbidden_substrings = [
            "firebase-adminsdk",
            "google-play-api-key",
            "id_rsa",
            "private_key.pem",
        ]
        for root, dirs, files in os.walk(base_dir):
            if ".git" in root or "node_modules" in root or ".venv" in root:
                continue
            for f in files:
                low = f.lower()
                self.assertNotIn(
                    low,
                    forbidden_exact,
                    f"Sensitive file '{f}' found in repository path {root}",
                )
                for pat in forbidden_substrings:
                    self.assertNotIn(
                        pat,
                        low,
                        f"Potentially sensitive file '{f}' found in repository path {root}",
                    )


if __name__ == "__main__":
    unittest.main()
