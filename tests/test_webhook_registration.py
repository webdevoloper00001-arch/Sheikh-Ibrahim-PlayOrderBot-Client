"""
Unit tests for automatic Telegram Webhook Registration on Render.

Covers:
1. URL resolution and normalization (RENDER_EXTERNAL_URL, WEBHOOK_URL override, quotes, whitespace).
2. URL validation (scheme verification, userinfo rejection, localhost testing support).
3. Async set_webhook registration with secret token and Update.ALL_TYPES.
4. Bounded retry behavior on transient network/timeout errors.
5. Immediate fail-fast behavior on non-transient Telegram API rejections.
6. Synchronous runner registration integration without race conditions.
7. Verification that existing webhook request validation and processing remains unaffected.
"""

import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import telegram.error
from telegram import Update

from app.webhook import (
    resolve_webhook_url,
    register_webhook_async,
    register_webhook_sync,
    handle_webhook_request,
    reset_webhook_runtime,
)


class TestWebhookRegistration(unittest.TestCase):
    def setUp(self) -> None:
        reset_webhook_runtime()
        self._env_backup = dict(os.environ)

    def tearDown(self) -> None:
        reset_webhook_runtime()
        os.environ.clear()
        os.environ.update(self._env_backup)

    # 1. URL resolution from RENDER_EXTERNAL_URL
    def test_resolve_webhook_url_from_render_external_url(self) -> None:
        os.environ.pop("WEBHOOK_URL", None)
        os.environ["RENDER_EXTERNAL_URL"] = "https://playorderbot-client.onrender.com"
        resolved = resolve_webhook_url()
        self.assertEqual(resolved, "https://playorderbot-client.onrender.com/webhook")

    # 2. URL resolution with trailing slash
    def test_resolve_webhook_url_with_trailing_slash(self) -> None:
        os.environ.pop("WEBHOOK_URL", None)
        os.environ["RENDER_EXTERNAL_URL"] = "https://playorderbot-client.onrender.com/"
        resolved = resolve_webhook_url()
        self.assertEqual(resolved, "https://playorderbot-client.onrender.com/webhook")

    # 3. URL override via WEBHOOK_URL takes precedence over RENDER_EXTERNAL_URL
    def test_resolve_webhook_url_override_prefers_webhook_url(self) -> None:
        os.environ["RENDER_EXTERNAL_URL"] = "https://fallback.onrender.com"
        os.environ["WEBHOOK_URL"] = "https://custom-domain.example.com"
        resolved = resolve_webhook_url()
        self.assertEqual(resolved, "https://custom-domain.example.com/webhook")

    # 4. URL resolution preserves supported subpaths (/webhook, /api/webhook)
    def test_resolve_webhook_url_preserves_supported_subpaths(self) -> None:
        os.environ["WEBHOOK_URL"] = "https://custom-domain.example.com/webhook"
        self.assertEqual(resolve_webhook_url(), "https://custom-domain.example.com/webhook")

        os.environ["WEBHOOK_URL"] = "https://custom-domain.example.com/api/webhook"
        self.assertEqual(resolve_webhook_url(), "https://custom-domain.example.com/api/webhook")

    # 5. Strips quotes and surrounding whitespace
    def test_resolve_webhook_url_strips_quotes_and_whitespace(self) -> None:
        os.environ["WEBHOOK_URL"] = "  'https://quoted-domain.example.com'  "
        self.assertEqual(resolve_webhook_url(), "https://quoted-domain.example.com/webhook")

        os.environ["WEBHOOK_URL"] = '  "https://double-quoted.example.com"  '
        self.assertEqual(resolve_webhook_url(), "https://double-quoted.example.com/webhook")

    # 6. Rejects insecure HTTP schemes (unless localhost)
    def test_resolve_webhook_url_rejects_insecure_non_https(self) -> None:
        os.environ["WEBHOOK_URL"] = "http://insecure-domain.example.com"
        self.assertIsNone(resolve_webhook_url())

    # 7. Allows localhost HTTP for local testing
    def test_resolve_webhook_url_allows_localhost_http(self) -> None:
        os.environ["WEBHOOK_URL"] = "http://localhost:8080"
        self.assertEqual(resolve_webhook_url(), "http://localhost:8080/webhook")

        os.environ["WEBHOOK_URL"] = "http://127.0.0.1:10000"
        self.assertEqual(resolve_webhook_url(), "http://127.0.0.1:10000/webhook")

    # 8. Rejects URLs with embedded userinfo/credentials
    def test_resolve_webhook_url_rejects_userinfo(self) -> None:
        os.environ["WEBHOOK_URL"] = "https://user:password@host.example.com"
        self.assertIsNone(resolve_webhook_url())

    # 9. Returns None when neither variable is set
    def test_resolve_webhook_url_returns_none_when_unset(self) -> None:
        os.environ.pop("WEBHOOK_URL", None)
        os.environ.pop("RENDER_EXTERNAL_URL", None)
        self.assertIsNone(resolve_webhook_url())

    # 10. Async registration success
    def test_register_webhook_async_success(self) -> None:
        mock_bot = AsyncMock()
        mock_bot.set_webhook = AsyncMock(return_value=True)

        async def run_test():
            return await register_webhook_async(
                bot=mock_bot,
                webhook_url="https://playorderbot.onrender.com/webhook",
                secret_token="secret_token_abc_12345",
            )

        success = asyncio.run(run_test())
        self.assertTrue(success)
        mock_bot.set_webhook.assert_called_once()
        _, kwargs = mock_bot.set_webhook.call_args
        self.assertEqual(kwargs.get("url"), "https://playorderbot.onrender.com/webhook")
        self.assertEqual(kwargs.get("secret_token"), "secret_token_abc_12345")
        self.assertEqual(kwargs.get("allowed_updates"), list(Update.ALL_TYPES))

    # 11. Async registration retries transient network/timeout error
    def test_register_webhook_async_retries_transient_error(self) -> None:
        call_count = 0
        mock_bot = AsyncMock()

        async def mock_set_webhook(**kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise telegram.error.TimedOut("Transient Telegram API timeout")
            return True

        mock_bot.set_webhook = mock_set_webhook

        async def run_test():
            return await register_webhook_async(
                bot=mock_bot,
                webhook_url="https://playorderbot.onrender.com/webhook",
                secret_token="secret_token_123",
                max_attempts=3,
                initial_delay=0.01,
            )

        success = asyncio.run(run_test())
        self.assertTrue(success)
        self.assertEqual(call_count, 2)

    # 12. Async registration fails fast without retry on non-transient API rejection
    def test_register_webhook_async_fails_fast_on_bad_request(self) -> None:
        call_count = 0
        mock_bot = AsyncMock()

        async def mock_set_webhook(**kwargs):
            nonlocal call_count
            call_count += 1
            raise telegram.error.BadRequest("Bad webhook URL port")

        mock_bot.set_webhook = mock_set_webhook

        async def run_test():
            return await register_webhook_async(
                bot=mock_bot,
                webhook_url="https://playorderbot.onrender.com/webhook",
                secret_token="secret_token_123",
                max_attempts=3,
                initial_delay=0.01,
            )

        success = asyncio.run(run_test())
        self.assertFalse(success)
        self.assertEqual(call_count, 1, "Non-transient BadRequest should not retry")

    # 13. Async registration exhausts retries on persistent timeout
    def test_register_webhook_async_exhausts_retries_and_returns_false(self) -> None:
        call_count = 0
        mock_bot = AsyncMock()

        async def mock_set_webhook(**kwargs):
            nonlocal call_count
            call_count += 1
            raise telegram.error.TimedOut("Persistent timeout")

        mock_bot.set_webhook = mock_set_webhook

        async def run_test():
            return await register_webhook_async(
                bot=mock_bot,
                webhook_url="https://playorderbot.onrender.com/webhook",
                secret_token="secret_token_123",
                max_attempts=3,
                initial_delay=0.01,
            )

        success = asyncio.run(run_test())
        self.assertFalse(success)
        self.assertEqual(call_count, 3)

    # 14. Sync registration skips cleanly when no URL is configured
    def test_register_webhook_sync_skips_when_no_url(self) -> None:
        os.environ.pop("WEBHOOK_URL", None)
        os.environ.pop("RENDER_EXTERNAL_URL", None)
        mock_app = MagicMock()
        mock_app.bot = AsyncMock()

        success = register_webhook_sync(mock_app)
        self.assertFalse(success)
        mock_app.bot.set_webhook.assert_not_called()

    # 15. Sync registration succeeds via RENDER_EXTERNAL_URL
    def test_register_webhook_sync_success_via_render_env(self) -> None:
        os.environ["RENDER_EXTERNAL_URL"] = "https://testbot.onrender.com"
        os.environ["TELEGRAM_WEBHOOK_SECRET"] = "test_webhook_secret_32_characters_long"

        mock_bot = AsyncMock()
        mock_bot.set_webhook = AsyncMock(return_value=True)
        mock_app = MagicMock()
        mock_app.bot = mock_bot

        success = register_webhook_sync(mock_app)
        self.assertTrue(success)
        mock_bot.set_webhook.assert_called_once()
        _, kwargs = mock_bot.set_webhook.call_args
        self.assertEqual(kwargs.get("url"), "https://testbot.onrender.com/webhook")
        self.assertEqual(kwargs.get("secret_token"), "test_webhook_secret_32_characters_long")

    # 16. Existing webhook update processing remains functional
    def test_existing_webhook_update_processing_remains_functional(self) -> None:
        os.environ["TELEGRAM_WEBHOOK_SECRET"] = "correct_secret_token_12345"

        # 1. Secret token header missing returns 403 Forbidden
        status, _, body = handle_webhook_request(
            method="POST",
            path="/webhook",
            headers={},
            body_bytes=b'{"update_id": 1}',
        )
        self.assertEqual(status, 403)

        # 2. Secret token mismatch returns 403 Forbidden
        status, _, body = handle_webhook_request(
            method="POST",
            path="/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong_secret"},
            body_bytes=b'{"update_id": 1}',
        )
        self.assertEqual(status, 403)

    # 17. URL resolution falls back to canonical domain when RENDER=true
    def test_resolve_webhook_url_falls_back_to_production_on_render_env(self) -> None:
        os.environ.pop("WEBHOOK_URL", None)
        os.environ.pop("RENDER_EXTERNAL_URL", None)
        os.environ["RENDER"] = "true"
        resolved = resolve_webhook_url()
        self.assertEqual(resolved, "https://sheikh-ibrahim-playorderbot-client.onrender.com/webhook")

    # 18. /api/webhook/status returns diagnostic report
    def test_webhook_status_endpoint_returns_diagnostic_json(self) -> None:
        os.environ["TELEGRAM_BOT_TOKEN"] = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
        os.environ["TELEGRAM_WEBHOOK_SECRET"] = "valid_secret_123"

        mock_bot = AsyncMock()
        mock_me = MagicMock(id=123456, username="test_bot", first_name="TestBot", can_join_groups=True, can_read_all_group_messages=False)
        mock_bot.get_me = AsyncMock(return_value=mock_me)
        mock_wh = MagicMock(
            url="https://sheikh-ibrahim-playorderbot-client.onrender.com/webhook",
            has_custom_certificate=False,
            pending_update_count=0,
            ip_address="1.2.3.4",
            last_error_date=None,
            last_error_message=None,
            last_synchronization_error_date=None,
            max_connections=40,
            allowed_updates=["message"],
        )
        mock_bot.get_webhook_info = AsyncMock(return_value=mock_wh)
        mock_app = MagicMock(bot=mock_bot)

        with patch("app.webhook.get_webhook_application", return_value=mock_app):
            status, headers, body = handle_webhook_request(
                method="GET",
                path="/api/webhook/status",
                headers={},
                body_bytes=b"",
            )
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data.get("ok"))
            self.assertEqual(data.get("bot", {}).get("username"), "test_bot")
            self.assertEqual(data.get("webhook", {}).get("url"), "https://sheikh-ibrahim-playorderbot-client.onrender.com/webhook")

    # 19. /api/webhook/status rejects unsupported methods
    def test_webhook_status_endpoint_rejects_unsupported_methods(self) -> None:
        status, _, body = handle_webhook_request(
            method="DELETE",
            path="/api/webhook/status",
            headers={},
            body_bytes=b"",
        )
        self.assertEqual(status, 405)


if __name__ == "__main__":
    unittest.main()
