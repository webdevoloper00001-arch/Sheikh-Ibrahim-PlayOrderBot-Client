"""
Unit and regression tests for Telegram API Startup Timeout Resilience.
Verifies:
- Configurable HTTPXRequest timeouts (connect, read, write, pool) with safe production defaults.
- Bounded retry logic for transient network/timeout errors during Application.initialize().
- Immediate fail-fast behavior for invalid token or authentication errors.
- Verification that no duplicate Application or Bot instances are created during retry.
- Webhook runtime initialization resilience.
"""

import asyncio
import os
import unittest
from unittest.mock import MagicMock, patch

import httpx
import telegram.error
from telegram import User
from telegram.ext import Application, ExtBot
from telegram.request import HTTPXRequest

from config import AppConfig, load_config
from bot import create_application
from app.webhook import (
    _initialize_application_with_retry,
    get_webhook_application,
    reset_webhook_runtime,
)


class TestStartupTimeoutResilience(unittest.TestCase):
    """Test suite for Telegram API startup timeout resilience."""

    def setUp(self) -> None:
        reset_webhook_runtime()
        # Ensure clean environment for config tests
        self._env_backup = dict(os.environ)
        os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456:TEST_TOKEN")

    def tearDown(self) -> None:
        reset_webhook_runtime()
        os.environ.clear()
        os.environ.update(self._env_backup)

    def test_config_telegram_timeouts_defaults(self) -> None:
        """Verify AppConfig default timeout settings provide safe production headroom."""
        for var in ("TELEGRAM_CONNECT_TIMEOUT", "TELEGRAM_READ_TIMEOUT", "TELEGRAM_WRITE_TIMEOUT", "TELEGRAM_POOL_TIMEOUT"):
            os.environ.pop(var, None)
        cfg = load_config()
        self.assertEqual(cfg.telegram_connect_timeout, 15.0)
        self.assertEqual(cfg.telegram_read_timeout, 20.0)
        self.assertEqual(cfg.telegram_write_timeout, 20.0)
        self.assertEqual(cfg.telegram_pool_timeout, 10.0)

    def test_config_telegram_timeouts_custom_env(self) -> None:
        """Verify custom environment variables override timeout defaults correctly."""
        os.environ["TELEGRAM_CONNECT_TIMEOUT"] = "25.5"
        os.environ["TELEGRAM_READ_TIMEOUT"] = "30.0"
        os.environ["TELEGRAM_WRITE_TIMEOUT"] = "35.0"
        os.environ["TELEGRAM_POOL_TIMEOUT"] = "12.0"
        cfg = load_config()
        self.assertEqual(cfg.telegram_connect_timeout, 25.5)
        self.assertEqual(cfg.telegram_read_timeout, 30.0)
        self.assertEqual(cfg.telegram_write_timeout, 35.0)
        self.assertEqual(cfg.telegram_pool_timeout, 12.0)

    def test_create_application_configures_httpx_request(self) -> None:
        """Verify create_application passes HTTPXRequest with configured timeouts to Application."""
        os.environ["TELEGRAM_CONNECT_TIMEOUT"] = "18.0"
        os.environ["TELEGRAM_READ_TIMEOUT"] = "22.0"
        os.environ["TELEGRAM_WRITE_TIMEOUT"] = "24.0"
        os.environ["TELEGRAM_POOL_TIMEOUT"] = "11.0"
        os.environ["DISABLE_DATABASE"] = "true"

        app = create_application(is_webhook=True)
        self.assertIsInstance(app, Application)
        bot_request = app.bot.request
        self.assertIsInstance(bot_request, HTTPXRequest)
        self.assertEqual(bot_request.read_timeout, 22.0)

        # Inspect internal client kwargs for all timeout fields
        client_kwargs = getattr(bot_request, "_client_kwargs", {})
        timeout_obj = client_kwargs.get("timeout")
        self.assertIsNotNone(timeout_obj)
        self.assertEqual(getattr(timeout_obj, "connect", None), 18.0)
        self.assertEqual(getattr(timeout_obj, "read", None), 22.0)
        self.assertEqual(getattr(timeout_obj, "write", None), 24.0)
        self.assertEqual(getattr(timeout_obj, "pool", None), 11.0)

    def test_initialize_with_retry_succeeds_after_transient_timeouts(self) -> None:
        """Verify bounded retry recovers from transient TimedOut without creating duplicate instances."""
        app = Application.builder().token("123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789").updater(None).build()
        original_bot_id = id(app.bot)
        call_count = 0
        fake_raw = {"id": 12345, "first_name": "ResilientBot", "is_bot": True, "username": "resilient_bot"}

        async def mock_post(self_bot, endpoint, *args, **kwargs):
            nonlocal call_count
            if endpoint == "getMe":
                call_count += 1
                if call_count <= 2:
                    raise telegram.error.TimedOut("Telegram API handshake timed out (test simulated)")
                return fake_raw
            return {}

        async def run_test():
            with patch.object(ExtBot, "_post", mock_post):
                await _initialize_application_with_retry(app, max_attempts=3, initial_delay=0.01)

        asyncio.run(run_test())

        self.assertEqual(call_count, 3)
        self.assertTrue(app._initialized)
        self.assertTrue(app.bot._bot_initialized)
        self.assertEqual(app.bot.username, "resilient_bot")
        # Assert same instance preserved (no duplicate Application or Bot)
        self.assertEqual(id(app.bot), original_bot_id)

    def test_initialize_with_retry_succeeds_after_httpx_timeout(self) -> None:
        """Verify retry recovers when httpx.TimeoutException is raised directly."""
        app = Application.builder().token("123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789").updater(None).build()
        call_count = 0
        fake_raw = {"id": 12345, "first_name": "ResilientBot", "is_bot": True, "username": "resilient_bot"}

        async def mock_post(self_bot, endpoint, *args, **kwargs):
            nonlocal call_count
            if endpoint == "getMe":
                call_count += 1
                if call_count == 1:
                    raise httpx.ReadTimeout("HTTPX read timeout")
                return fake_raw
            return {}

        async def run_test():
            with patch.object(ExtBot, "_post", mock_post):
                await _initialize_application_with_retry(app, max_attempts=3, initial_delay=0.01)

        asyncio.run(run_test())

        self.assertEqual(call_count, 2)
        self.assertTrue(app._initialized)
        self.assertEqual(app.bot.username, "resilient_bot")

    def test_initialize_with_retry_fails_immediately_on_invalid_token(self) -> None:
        """Verify InvalidToken is NOT caught or retried; fails fast on attempt 1."""
        app = Application.builder().token("123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789").updater(None).build()
        call_count = 0

        async def mock_post(self_bot, endpoint, *args, **kwargs):
            nonlocal call_count
            if endpoint == "getMe":
                call_count += 1
                raise telegram.error.InvalidToken("The token was rejected by the server.")
            return {}

        async def run_test():
            with patch.object(ExtBot, "_post", mock_post):
                with self.assertRaises(telegram.error.InvalidToken):
                    await _initialize_application_with_retry(app, max_attempts=3, initial_delay=0.01)

        asyncio.run(run_test())
        self.assertEqual(call_count, 1, "InvalidToken should fail immediately without retrying")
        self.assertFalse(app._initialized)

    def test_initialize_with_retry_fails_immediately_on_unrelated_error(self) -> None:
        """Verify non-transient configuration or runtime errors fail immediately without retry."""
        app = Application.builder().token("123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789").updater(None).build()
        call_count = 0

        async def mock_post(self_bot, endpoint, *args, **kwargs):
            nonlocal call_count
            if endpoint == "getMe":
                call_count += 1
                raise RuntimeError("Internal database or config assertion failed")
            return {}

        async def run_test():
            with patch.object(ExtBot, "_post", mock_post):
                with self.assertRaises(RuntimeError):
                    await _initialize_application_with_retry(app, max_attempts=3, initial_delay=0.01)

        asyncio.run(run_test())
        self.assertEqual(call_count, 1, "RuntimeError should fail immediately without retrying")
        self.assertFalse(app._initialized)

    def test_initialize_with_retry_exhausts_retries_and_reraises(self) -> None:
        """Verify persistent TimedOut raises after bounded retries are exhausted."""
        app = Application.builder().token("123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789").updater(None).build()
        call_count = 0

        async def mock_post(self_bot, endpoint, *args, **kwargs):
            nonlocal call_count
            if endpoint == "getMe":
                call_count += 1
                raise telegram.error.TimedOut("Persistent timeout")
            return {}

        async def run_test():
            with patch.object(ExtBot, "_post", mock_post):
                with self.assertRaises(telegram.error.TimedOut):
                    await _initialize_application_with_retry(app, max_attempts=3, initial_delay=0.01)

        asyncio.run(run_test())
        self.assertEqual(call_count, 3, "Expected exactly 3 bounded attempts before failure")
        self.assertFalse(app._initialized)

    def test_get_webhook_application_recovers_from_transient_timeout(self) -> None:
        """Verify get_webhook_application initializes cleanly when transient timeout occurs."""
        os.environ["DISABLE_DATABASE"] = "true"
        os.environ["FIRESTORE_ALLOW_MOCK"] = "true"
        os.environ["TELEGRAM_WEBHOOK_SECRET"] = "valid_secret_12345"

        call_count = 0
        fake_raw = {"id": 99999, "first_name": "WebhookBot", "is_bot": True, "username": "webhook_bot"}

        async def mock_post(self_bot, endpoint, *args, **kwargs):
            nonlocal call_count
            if endpoint == "getMe":
                call_count += 1
                if call_count == 1:
                    raise telegram.error.TimedOut("Simulated webhook startup timeout")
                return fake_raw
            return {}

        with patch.object(ExtBot, "_post", mock_post):
            app = get_webhook_application()
            self.assertIsNotNone(app)
            self.assertTrue(app._initialized)
            self.assertEqual(call_count, 2)


if __name__ == "__main__":
    unittest.main()
