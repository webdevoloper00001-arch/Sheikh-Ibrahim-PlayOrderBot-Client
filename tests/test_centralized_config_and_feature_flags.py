"""
Comprehensive test suite for PlayOrderBot Centralized Configuration & Feature Flags.
Validates:
1. Main vs Client configuration profiles.
2. Independent Firebase vs Google Play credentials and package configuration.
3. Feature flag gates and inaccessibility of disabled features (Telegram & Webhook).
4. Adaptive UI visibility in Main Menu and Reference Reply Keyboard.
5. Ingress HTTP routing behavior for Admin API and Admin SPA under feature flags.
6. Error handling on missing or invalid environment variables.
"""

import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from config import AppConfig, load_config, parse_admin_ids, _parse_bool_env
from app.handlers.keyboards import (
    get_main_menu_keyboard,
    get_reference_reply_keyboard,
    get_admin_webapp_button,
    get_admin_control_center_inline_keyboard,
)
from app.handlers.common import (
    callback_router,
)
from app.handlers.user_handlers import ref_handle_menu_text_message
from app.webhook import handle_webhook_request, reset_webhook_runtime


class TestCentralizedConfiguration(unittest.TestCase):
    """Tests environment variable loading, validation, and profile resolution."""

    def setUp(self):
        self._orig_env = dict(os.environ)
        self._dotenv_patcher = patch("config.load_dotenv")
        self._dotenv_patcher.start()

    def tearDown(self):
        self._dotenv_patcher.stop()
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_main_default_profile(self):
        """Main profile defaults to Admin Panel enabled, Admin API enabled, and Main package."""
        env = {
            "TELEGRAM_BOT_TOKEN": "123456789:MAIN_TEST_TOKEN",
            "TELEGRAM_ADMIN_IDS": "111,222",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = load_config()
            self.assertEqual(cfg.bot_token, "123456789:MAIN_TEST_TOKEN")
            self.assertEqual(cfg.admin_ids, {111, 222})
            self.assertTrue(cfg.enable_admin_panel)
            self.assertTrue(cfg.enable_admin_api)
            self.assertTrue(cfg.enable_google_play_verification)
            self.assertFalse(cfg.enable_firestore)
            self.assertTrue(cfg.enable_referral)
            self.assertTrue(cfg.enable_rewards)
            self.assertTrue(cfg.enable_withdrawals)
            self.assertTrue(cfg.enable_payment_methods)
            self.assertTrue(cfg.enable_channel_guard)
            self.assertIn("com.serenebyte.popshot", cfg.owned_package_names)
            self.assertTrue(cfg.is_feature_enabled("admin_panel"))
            self.assertTrue(cfg.is_feature_enabled("withdrawals"))

    def test_client_profile_configuration(self):
        """Client profile with disabled Admin Panel & Admin API, and client package."""
        env = {
            "TELEGRAM_BOT_TOKEN": "987654321:CLIENT_TEST_TOKEN",
            "TELEGRAM_ADMIN_IDS": "",
            "ENABLE_ADMIN_PANEL": "false",
            "ENABLE_ADMIN_API": "false",
            "GOOGLE_PLAY_OWNED_PACKAGES": "com.sereneybyte.popshot",
            "FIREBASE_PROJECT_ID": "client-firebase-proj",
            "ENABLE_WITHDRAWALS": "true",
            "ENABLE_REFERRAL": "false",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = load_config()
            self.assertEqual(cfg.bot_token, "987654321:CLIENT_TEST_TOKEN")
            self.assertEqual(cfg.admin_ids, {9195266251})
            self.assertFalse(cfg.enable_admin_panel)
            self.assertFalse(cfg.enable_admin_api)
            self.assertIn("com.sereneybyte.popshot", cfg.owned_package_names)
            self.assertNotIn("com.imagefiletoolkit.image_file_toolkit", cfg.owned_package_names)
            self.assertEqual(cfg.firebase_project_id, "client-firebase-proj")
            self.assertTrue(cfg.enable_withdrawals)
            self.assertFalse(cfg.enable_referral)
            self.assertFalse(cfg.is_feature_enabled("admin_panel"))
            self.assertFalse(cfg.is_feature_enabled("referral"))
            self.assertTrue(cfg.is_feature_enabled("withdrawals"))

    def test_missing_bot_token_uses_fallback_default(self):
        """Missing TELEGRAM_BOT_TOKEN falls back to embedded default token."""
        with patch.dict(os.environ, {}, clear=True):
            cfg = load_config()
            self.assertTrue(bool(cfg.bot_token))
            self.assertIn(9195266251, cfg.admin_ids)
            self.assertEqual(cfg.port, 8080)
            self.assertFalse(cfg.webhook_mode)
            self.assertFalse(cfg.enable_firestore)

    def test_boolean_env_parsing_matrix(self):
        """Validates case-insensitive boolean environment variable parsing."""
        truthy = ["true", "True", "TRUE", "1", "yes", "YES", "on", "enable", "enabled"]
        falsy = ["false", "False", "0", "no", "off", "disable", "disabled", "random"]
        for val in truthy:
            with patch.dict(os.environ, {"TEST_BOOL": val}):
                self.assertTrue(_parse_bool_env("TEST_BOOL", default=False))
        for val in falsy:
            with patch.dict(os.environ, {"TEST_BOOL": val}):
                self.assertFalse(_parse_bool_env("TEST_BOOL", default=True))

    def test_google_play_and_firebase_credential_separation(self):
        """Verifies that Google Play credentials and Firebase credentials use separate sources."""
        env = {
            "TELEGRAM_BOT_TOKEN": "123:TOKEN",
            "GOOGLE_SERVICE_ACCOUNT_JSON": json.dumps({
                "type": "service_account",
                "client_email": "google-play@playorderbot.iam.gserviceaccount.com",
                "private_key": "-----BEGIN RSA PRIVATE KEY-----\\nFAKE_KEY\\n-----END RSA PRIVATE KEY-----",
                "token_uri": "https://oauth2.googleapis.com/token",
            }),
            "FIREBASE_SERVICE_ACCOUNT_JSON": json.dumps({
                "type": "service_account",
                "project_id": "firebase-isolated-proj",
                "client_email": "firebase-adminsdk@firebase-isolated-proj.iam.gserviceaccount.com",
                "private_key": "-----BEGIN RSA PRIVATE KEY-----\\nFAKE_FB_KEY\\n-----END RSA PRIVATE KEY-----",
                "token_uri": "https://oauth2.googleapis.com/token",
            }),
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = load_config()
            self.assertIsNotNone(cfg.google_service_account_info)
            self.assertEqual(
                cfg.google_service_account_info.get("client_email"),
                "google-play@playorderbot.iam.gserviceaccount.com",
            )
            self.assertEqual(cfg.google_service_account_source, "JSON environment variable")

            # Verify firestore credential resolution handles its own distinct key
            from app.database.firestore_repo import _resolve_firestore_credentials
            with patch("google.oauth2.service_account.Credentials.from_service_account_info") as mock_from_info:
                mock_from_info.return_value = MagicMock()
                creds, proj, source_tag = _resolve_firestore_credentials()
                self.assertEqual(proj, "firebase-isolated-proj")
                self.assertEqual(source_tag, "env:FIREBASE_SERVICE_ACCOUNT_JSON")


class TestFeatureFlagUIVisibility(unittest.TestCase):
    """Tests that keyboard builders adapt visibility based on feature flags."""

    def test_main_menu_keyboard_all_enabled(self):
        """When all features enabled, all 12 buttons are rendered in 6 rows."""
        cfg = AppConfig(
            bot_token="tok",
            enable_withdrawals=True,
            enable_rewards=True,
            enable_referral=True,
        )
        kb = get_main_menu_keyboard(lang="en", config=cfg)
        flattened = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn("menu:submit_order", flattened)
        self.assertIn("menu:my_orders", flattened)
        self.assertIn("menu:my_balance", flattened)
        self.assertIn("menu:withdraw", flattened)
        self.assertIn("menu:withdraw_methods", flattened)
        self.assertIn("menu:history", flattened)
        self.assertIn("menu:rewards_rates", flattened)
        self.assertIn("menu:refer_earn", flattened)
        self.assertIn("menu:my_profile", flattened)
        self.assertIn("menu:change_language", flattened)
        self.assertIn("menu:contact_admin", flattened)
        self.assertIn("menu:help_rules", flattened)
        self.assertEqual(len(flattened), 12)

    def test_main_menu_keyboard_withdrawals_disabled(self):
        """When enable_withdrawals=False, withdraw and withdraw_methods buttons are omitted."""
        cfg = AppConfig(
            bot_token="tok",
            enable_withdrawals=False,
            enable_rewards=True,
            enable_referral=True,
        )
        kb = get_main_menu_keyboard(lang="en", config=cfg)
        flattened = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertNotIn("menu:withdraw", flattened)
        self.assertNotIn("menu:withdraw_methods", flattened)
        self.assertIn("menu:history", flattened)
        self.assertEqual(len(flattened), 10)

    def test_main_menu_keyboard_rewards_and_referral_disabled(self):
        """When enable_rewards=False and enable_referral=False, row 4 is omitted entirely."""
        cfg = AppConfig(
            bot_token="tok",
            enable_withdrawals=True,
            enable_rewards=False,
            enable_referral=False,
        )
        kb = get_main_menu_keyboard(lang="en", config=cfg)
        flattened = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertNotIn("menu:rewards_rates", flattened)
        self.assertNotIn("menu:refer_earn", flattened)
        self.assertEqual(len(flattened), 10)

    def test_reference_reply_keyboard_visibility(self):
        """Tests that reference reply keyboard omits disabled action buttons cleanly."""
        cfg_disabled = AppConfig(
            bot_token="tok",
            enable_withdrawals=False,
            enable_payment_methods=False,
        )
        kb = get_reference_reply_keyboard(lang="en", config=cfg_disabled)
        texts = [btn.text for row in kb.keyboard for btn in row]
        # Must not contain Withdraw Balance
        self.assertFalse(any("Withdraw" in t for t in texts))
        # Must not contain Payment Method
        self.assertFalse(any("Payment Method" in t for t in texts))
        # Must still contain Submit Order, My All Orders, Profile, Help
        self.assertTrue(any("Submit" in t for t in texts))
        self.assertTrue(any("My All Orders" in t for t in texts))
        self.assertTrue(any("Help" in t for t in texts))


class TestFeatureFlagAccessControl(unittest.IsolatedAsyncioTestCase):
    """Tests runtime access control and inaccessibility of disabled features."""

    def _build_mock_update_query(self, callback_data: str, user_id: int = 12345):
        update = MagicMock()
        query = AsyncMock()
        query.data = callback_data
        update.callback_query = query
        user = MagicMock()
        user.id = user_id
        user.first_name = "TestUser"
        user.username = "testuser"
        update.effective_user = user
        return update, query

    def test_admin_panel_disabled_omits_webapp_button(self):
        """When ENABLE_ADMIN_PANEL=false, admin webapp button is omitted from keyboards even for admin."""
        cfg = AppConfig(
            bot_token="tok",
            admin_ids={12345},
            enable_admin_panel=False,
            admin_webapp_url="https://admin.example.com",
        )
        # Reply keyboard omits row 6
        kb = get_reference_reply_keyboard(lang="en", config=cfg, user_id=12345)
        for row in kb.keyboard:
            for btn in row:
                self.assertIsNone(getattr(btn, "web_app", None))

        # Main menu omits admin webapp button
        ikb = get_main_menu_keyboard(lang="en", config=cfg, user_id=12345)
        for row in ikb.inline_keyboard:
            for btn in row:
                self.assertIsNone(getattr(btn, "web_app", None))

    async def test_unrecognized_admin_callbacks_gracefully_unrouted(self):
        """Unrecognized admin callbacks must safely answer without crashing."""
        cfg = AppConfig(bot_token="tok", admin_ids={12345}, enable_admin_panel=False)
        context = MagicMock()
        context.bot_data = {"config": cfg}
        context.user_data = {}

        for test_cb in ["admin:dashboard", "adm_appr_ord:ORD-123"]:
            update, query = self._build_mock_update_query(test_cb)
            await callback_router(update, context)
            query.answer.assert_called()

    async def test_disabled_user_feature_callbacks_rejected(self):
        """User callback routes for disabled features must answer with disabled message."""
        cfg = AppConfig(
            bot_token="tok",
            enable_withdrawals=False,
            enable_referral=False,
            enable_rewards=False,
            enable_payment_methods=False,
        )
        context = MagicMock()
        context.bot_data = {"config": cfg}
        context.user_data = {}

        cases = [
            ("menu:withdraw", "Withdrawals are currently disabled."),
            ("withdraw_select:bkash", "Withdrawals are currently disabled."),
            ("menu:refer_earn", "Referral system is currently disabled."),
            ("menu:rewards_rates", "Rewards & rates are currently disabled."),
            ("menu:payment_method", "Payment method management is currently disabled."),
            ("pay_method:bkash", "Payment method management is currently disabled."),
        ]
        for cb, expected_msg in cases:
            update, query = self._build_mock_update_query(cb)
            await callback_router(update, context)
            query.answer.assert_called_with(expected_msg, show_alert=True)

    async def test_disabled_reply_button_text_tap_rejected(self):
        """Tapping a disabled feature reply button (e.g. Withdraw) replies with disabled alert."""
        cfg = AppConfig(bot_token="tok", enable_withdrawals=False, enable_payment_methods=False)
        context = MagicMock()
        context.bot_data = {"config": cfg}
        context.user_data = {}

        update = MagicMock()
        msg = AsyncMock()
        msg.text = "💰 Withdraw Balance"
        update.effective_message = msg
        await ref_handle_menu_text_message(update, context)
        msg.reply_text.assert_called_with("Withdrawals are currently disabled.")

        msg2 = AsyncMock()
        msg2.text = "💳 Payment Method"
        update.effective_message = msg2
        await ref_handle_menu_text_message(update, context)
        msg2.reply_text.assert_called_with("Payment method management is currently disabled.")


class TestWebhookIngressFeatureFlags(unittest.TestCase):
    """Tests that Webhook HTTP ingress enforces ENABLE_ADMIN_API and ENABLE_ADMIN_PANEL."""

    def setUp(self):
        reset_webhook_runtime()

    def test_admin_api_disabled_returns_404(self):
        """When ENABLE_ADMIN_API=false, requests to /api/admin/* return HTTP 404."""
        with patch.dict(os.environ, {"ENABLE_ADMIN_API": "false"}):
            status, headers, body = handle_webhook_request(
                method="GET",
                path="/api/admin/health",
                headers={},
                body_bytes=b"",
            )
            self.assertEqual(status, 404)
            resp = json.loads(body.decode("utf-8"))
            self.assertEqual(resp.get("error"), "not_found")
            self.assertIn("Admin API is disabled", resp.get("message", ""))

    def test_admin_panel_spa_disabled_returns_404(self):
        """When ENABLE_ADMIN_PANEL=false, requests to /admin or /admin/assets/* return HTTP 404."""
        with patch.dict(os.environ, {"ENABLE_ADMIN_PANEL": "false"}):
            # Test SPA fallback route
            status_spa, _, body_spa = handle_webhook_request(
                method="GET",
                path="/admin",
                headers={},
                body_bytes=b"",
            )
            self.assertEqual(status_spa, 404)
            resp_spa = json.loads(body_spa.decode("utf-8"))
            self.assertIn("Admin panel is disabled", resp_spa.get("message", ""))

            # Test asset route
            status_asset, _, body_asset = handle_webhook_request(
                method="GET",
                path="/admin/assets/app.js",
                headers={},
                body_bytes=b"",
            )
            self.assertEqual(status_asset, 404)
            resp_asset = json.loads(body_asset.decode("utf-8"))
            self.assertIn("Admin panel is disabled", resp_asset.get("message", ""))

    def test_admin_api_enabled_reaches_dispatcher(self):
        """When ENABLE_ADMIN_API=true, requests to /api/admin/* reach the dispatcher."""
        with patch.dict(os.environ, {"ENABLE_ADMIN_API": "true"}):
            status, _, body = handle_webhook_request(
                method="GET",
                path="/api/admin/auth/ping",
                headers={},
                body_bytes=b"",
            )
            # Must not be 404 disabled
            self.assertNotEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
