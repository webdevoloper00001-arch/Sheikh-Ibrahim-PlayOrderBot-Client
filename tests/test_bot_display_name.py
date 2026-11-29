"""
Unit tests for environment-driven bot display name support in PlayOrderBot Client.
Verifies:
1. Default bot display name ("PlayOrderBot").
2. Dynamic environment configuration via BOT_DISPLAY_NAME.
3. Fallback to BOT_NAME when BOT_DISPLAY_NAME is unset.
4. Message localization formatting with dynamic bot display name across languages.
5. Webhook /health endpoint reflects the configured bot display name.
"""

import json
import os
import unittest
from unittest.mock import patch

from config import DEFAULT_BOT_DISPLAY_NAME, get_bot_display_name, load_config
from app.localization.messages import get_message
from app.webhook import _get_health_json


class TestBotDisplayNameConfiguration(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("BOT_DISPLAY_NAME", None)
        os.environ.pop("BOT_NAME", None)

    def test_default_bot_display_name(self):
        """When no environment variables are set, default is PlayOrderBot."""
        os.environ.pop("BOT_DISPLAY_NAME", None)
        os.environ.pop("BOT_NAME", None)
        self.assertEqual(get_bot_display_name(), "PlayOrderBot")
        self.assertEqual(DEFAULT_BOT_DISPLAY_NAME, "PlayOrderBot")

    def test_bot_display_name_from_env(self):
        """BOT_DISPLAY_NAME environment variable overrides default."""
        with patch.dict(os.environ, {"BOT_DISPLAY_NAME": "Sheikh Ibrahim Bot", "TELEGRAM_BOT_TOKEN": "mock_token_123:ABC"}):
            self.assertEqual(get_bot_display_name(), "Sheikh Ibrahim Bot")
            cfg = load_config()
            self.assertEqual(cfg.bot_display_name, "Sheikh Ibrahim Bot")

    def test_bot_name_fallback_from_env(self):
        """BOT_NAME serves as fallback when BOT_DISPLAY_NAME is empty."""
        with patch.dict(os.environ, {"BOT_DISPLAY_NAME": "", "BOT_NAME": "CustomBotFallback", "TELEGRAM_BOT_TOKEN": "mock_token_123:ABC"}):
            self.assertEqual(get_bot_display_name(), "CustomBotFallback")
            cfg = load_config()
            self.assertEqual(cfg.bot_display_name, "CustomBotFallback")

    def test_messages_interpolation_with_bot_name(self):
        """get_message interpolates dynamic bot display name without explicit kwargs."""
        with patch.dict(os.environ, {"BOT_DISPLAY_NAME": "Sheikh Ibrahim Bot"}):
            en_onboarding = get_message("onboarding_welcome", "en")
            self.assertIn("Sheikh Ibrahim Bot", en_onboarding)

            bn_onboarding = get_message("onboarding_welcome", "bn")
            self.assertIn("Sheikh Ibrahim Bot", bn_onboarding)

            en_welcome = get_message("welcome", "en", name="TestUser")
            self.assertIn("Sheikh Ibrahim Bot", en_welcome)
            self.assertIn("TestUser", en_welcome)

            zh_welcome = get_message("welcome", "zh", name="测试用户")
            self.assertIn("Sheikh Ibrahim Bot", zh_welcome)

            # Payout methods info
            payout_info = get_message("withdraw_methods_info", "en")
            self.assertIn("Sheikh Ibrahim Bot", payout_info)

    def test_webhook_health_json_reflects_bot_name(self):
        """_get_health_json in webhook reflects configured bot display name."""
        with patch.dict(os.environ, {"BOT_DISPLAY_NAME": "Sheikh Ibrahim Bot"}):
            health_bytes = _get_health_json()
            data = json.loads(health_bytes.decode("utf-8"))
            self.assertEqual(data.get("status"), "ok")
            self.assertEqual(data.get("service"), "Sheikh Ibrahim Bot")

    def test_purchase_before_system_start_message_is_clean_english(self):
        """User-facing message for purchase before system start is polite English."""
        msg = get_message("order_purchase_before_system_start", "en")
        self.assertIn("Order Not Eligible", msg)
        self.assertIn("before our system eligibility start date", msg)
        self.assertNotIn("PURCHASE_BEFORE_SYSTEM_START:", msg)

    def test_invalid_order_id_prompt_is_clean_english(self):
        """Invalid Google Play Order ID error message is clear English."""
        for lang in ("en", "bn"):
            msg = get_message("ref_submit_order_invalid", lang)
            self.assertIn("Invalid Google Play Order ID format", msg)
            self.assertNotIn("ভুল", msg)

    def test_reference_buttons_are_clean_english(self):
        """Reference keyboard buttons are translated into clean English."""
        for lang in ("en", "bn"):
            btn_order = get_message("btn_ref_submit_order", lang)
            self.assertEqual(btn_order, "🧾 Submit Order ID")
            self.assertNotIn("জমা দিন", btn_order)

    def test_enforce_english_configuration(self):
        """Config defaults to enforcing English copy."""
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "mock_token_123:ABC"}):
            cfg = load_config()
            self.assertTrue(cfg.enforce_english)
            self.assertEqual(cfg.default_language, "en")


if __name__ == "__main__":
    unittest.main()
