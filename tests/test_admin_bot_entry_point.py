"""
Tests for Admin Panel Persistent Telegram Menu Button Entry Point & Security Guard.

Verifies:
1. Authorized admin receives the "Admin Panel" MenuButtonWebApp for their chat.
2. Non-admin users never receive an Admin Panel menu button (receive MenuButtonCommands).
3. Global default menu does not expose the Admin WebApp.
4. Invalid or missing ADMIN_WEBAPP_URL never creates an Admin WebApp button (falls back to MenuButtonCommands).
5. Admin Mini App backend authentication remains strictly mandatory.
6. Direct URL access by non-admin users remains denied (403 Forbidden).
7. Existing Contact Admin and normal user menu functionality remains intact.
8. No duplicate Admin Panel buttons in reference reply keyboard or inline keyboard.
9. Old chat-based Admin Panel remains completely absent.
10. /start handler configures persistent menu button per-chat without duplicate inline messages.
11. /menu handler configures persistent menu button per-chat without duplicate inline messages.
"""

import hmac
import hashlib
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import urllib.parse

from telegram import (
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
    User,
    Chat,
    Message,
    MenuButtonWebApp,
    MenuButtonCommands,
    MenuButtonDefault,
    WebAppInfo,
)
from telegram.ext import ContextTypes

from config import AppConfig, load_config, validate_admin_webapp_url
from app.handlers.keyboards import (
    get_reference_reply_keyboard,
    get_main_menu_keyboard,
    get_admin_webapp_button,
    get_admin_control_center_inline_keyboard,
    configure_chat_menu_button,
    configure_global_menu_button,
)
from app.handlers.common import start_handler, menu_handler, callback_router, admin_command_handler
from app.webhook import _configure_startup_menu_buttons
from app.handlers.admin_api import (
    verify_telegram_webapp_init_data,
    TelegramSignatureError,
    AdminSessionManager,
    NonceRegistry,
    handle_admin_api_request,
)


def _generate_valid_init_data(bot_token: str, user_dict: dict, auth_date: int = None) -> str:
    """Helper to generate cryptographically valid Telegram WebApp initData."""
    if auth_date is None:
        auth_date = int(time.time())
    user_json = json.dumps(user_dict, separators=(",", ":"))
    pairs = [
        ("auth_date", str(auth_date)),
        ("query_id", "AAG_test_qid"),
        ("user", user_json),
    ]
    sorted_pairs = sorted(pairs, key=lambda p: p[0])
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted_pairs)
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    mac = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    query_parts = [f"{k}={urllib.parse.quote(v)}" for k, v in pairs]
    query_parts.append(f"hash={mac}")
    return "&".join(query_parts)


class TestAdminPersistentMenuButton(unittest.IsolatedAsyncioTestCase):
    """Unit and security tests for the Admin Panel persistent Telegram Menu Button."""

    def setUp(self):
        self.bot_token = "123456789:ABCDefGhIJKlmNoPQRsTUVwxyZ"
        self.admin_id = 99887766
        self.non_admin_id = 11223344
        self.admin_url = "https://playorderbot.onrender.com/admin"
        self.cfg = AppConfig(
            bot_token=self.bot_token,
            admin_ids={self.admin_id},
            admin_webapp_url=self.admin_url,
            enable_admin_panel=True,
            enable_admin_api=True,
        )

    # 1. Authorized admin receives the Admin Panel persistent menu button
    async def test_01_authorized_admin_receives_persistent_menu_button(self):
        """Verified admin receives MenuButtonWebApp labeled 'Admin Panel' with validated URL."""
        mock_bot = AsyncMock()
        success = await configure_chat_menu_button(
            bot=mock_bot,
            chat_id=self.admin_id,
            user_id=self.admin_id,
            config=self.cfg,
        )
        self.assertTrue(success)
        mock_bot.set_chat_menu_button.assert_called_once()
        _, kwargs = mock_bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs.get("chat_id"), self.admin_id)
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, MenuButtonWebApp)
        self.assertEqual(btn.text, "Admin Panel")
        self.assertIsNotNone(btn.web_app)
        self.assertEqual(btn.web_app.url, self.admin_url)

    # 2. Non-admin users never receive an Admin Panel menu button
    async def test_02_non_admin_users_never_receive_admin_menu_button(self):
        """Regular users receive MenuButtonDefault (or MenuButtonCommands), never MenuButtonWebApp."""
        mock_bot = AsyncMock()
        success = await configure_chat_menu_button(
            bot=mock_bot,
            chat_id=self.non_admin_id,
            user_id=self.non_admin_id,
            config=self.cfg,
        )
        self.assertTrue(success)
        mock_bot.set_chat_menu_button.assert_called_once()
        _, kwargs = mock_bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs.get("chat_id"), self.non_admin_id)
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, (MenuButtonDefault, MenuButtonCommands))
        self.assertNotIsInstance(btn, MenuButtonWebApp)
        self.assertFalse(hasattr(btn, "web_app"))

    # 3. Global default menu does not expose the Admin WebApp
    async def test_03_global_default_menu_does_not_expose_admin_webapp(self):
        """Global default menu button must be MenuButtonDefault(), never exposing WebApp."""
        mock_bot = AsyncMock()
        success = await configure_global_menu_button(mock_bot)
        self.assertTrue(success)
        mock_bot.set_chat_menu_button.assert_called_once()
        _, kwargs = mock_bot.set_chat_menu_button.call_args
        # chat_id is omitted or None for global default
        self.assertIsNone(kwargs.get("chat_id"))
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, (MenuButtonDefault, MenuButtonCommands))
        self.assertNotIsInstance(btn, MenuButtonWebApp)

    # 4. Invalid or missing ADMIN_WEBAPP_URL never creates an Admin WebApp button
    async def test_04_invalid_or_missing_admin_webapp_url_falls_back_safely(self):
        """When URL is invalid or empty, admin chat menu button falls back to MenuButtonDefault."""
        invalid_or_empty = [
            None,
            "",
            "   ",
            "javascript:alert(1)",
            "ftp://example.com/admin",
            "not-a-url",
            "https://",
            "https://user:password@host.com/admin",
        ]
        for bad_url in invalid_or_empty:
            mock_bot = AsyncMock()
            cfg_bad = AppConfig(
                bot_token=self.bot_token,
                admin_ids={self.admin_id},
                admin_webapp_url=bad_url,
                enable_admin_panel=True,
            )
            success = await configure_chat_menu_button(
                bot=mock_bot,
                chat_id=self.admin_id,
                user_id=self.admin_id,
                config=cfg_bad,
            )
            self.assertTrue(success, f"Should safely handle bad URL: {bad_url}")
            mock_bot.set_chat_menu_button.assert_called_once()
            _, kwargs = mock_bot.set_chat_menu_button.call_args
            btn = kwargs.get("menu_button")
            self.assertIsInstance(
                btn,
                (MenuButtonDefault, MenuButtonCommands),
                f"Bad URL '{bad_url}' must fall back to MenuButtonDefault, not {type(btn)}",
            )

    # 5. Admin Mini App backend authentication remains mandatory
    def test_05_admin_mini_app_backend_auth_remains_mandatory(self):
        """Even if someone accesses the Mini App, cryptographic HMAC signature & admin allowlist are enforced."""
        from app.handlers.admin_api import TelegramForbiddenError

        # A. Valid admin initData succeeds
        admin_init_data = _generate_valid_init_data(
            self.bot_token,
            {"id": self.admin_id, "first_name": "AdminUser"},
        )
        verified = verify_telegram_webapp_init_data(
            admin_init_data,
            bot_token=self.bot_token,
            admin_ids=self.cfg.admin_ids,
        )
        self.assertIsNotNone(verified)
        self.assertEqual(verified.user_id, self.admin_id)

        # B. Tampered initData raises TelegramSignatureError
        tampered = admin_init_data.replace("AdminUser", "HackerUser")
        with self.assertRaises(TelegramSignatureError):
            verify_telegram_webapp_init_data(
                tampered,
                bot_token=self.bot_token,
                admin_ids=self.cfg.admin_ids,
            )

        # C. Non-admin valid initData is rejected with TelegramForbiddenError
        non_admin_init = _generate_valid_init_data(
            self.bot_token,
            {"id": self.non_admin_id, "first_name": "NormalUser"},
        )
        with self.assertRaises(TelegramForbiddenError):
            verify_telegram_webapp_init_data(
                non_admin_init,
                bot_token=self.bot_token,
                admin_ids=self.cfg.admin_ids,
            )

    # 6. Direct URL access by non-admin users remains denied
    def test_06_direct_url_access_by_non_admin_users_denied(self):
        """Non-admin cannot authenticate or consume Admin API endpoints (403 Forbidden)."""
        non_admin_init_data = _generate_valid_init_data(
            self.bot_token,
            {"id": self.non_admin_id, "first_name": "NonAdmin"},
        )
        body = json.dumps({"init_data": non_admin_init_data}).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        }
        status, _, resp_body = handle_admin_api_request(
            method="POST",
            path="/api/admin/auth/session",
            headers=headers,
            body_bytes=body,
            bot_token=self.bot_token,
            admin_ids=self.cfg.admin_ids,
        )
        self.assertEqual(status, 403)
        data = json.loads(resp_body.decode("utf-8"))
        self.assertFalse(data.get("success"))

    # 7. Existing Contact Admin and normal user menu functionality remains intact
    def test_07_existing_contact_admin_and_normal_user_menu_remains_intact(self):
        """User support 'Contact Admin' button remains in Row 5 of reply keyboard for all users."""
        for uid in [None, self.non_admin_id, self.admin_id]:
            kb = get_reference_reply_keyboard(lang="en", config=self.cfg, user_id=uid)
            self.assertEqual(len(kb.keyboard), 5, f"Reply keyboard must have exactly 5 rows for user_id={uid}")
            row5_texts = [btn.text for btn in kb.keyboard[4]]
            self.assertTrue(
                any("Contact Admin" in t for t in row5_texts),
                f"Contact Admin must remain in Row 5 for user_id={uid}",
            )

    # 8. No duplicate Admin Panel buttons in normal chat or inline keyboards
    def test_08_no_duplicate_buttons_in_normal_chat_or_inline_keyboards(self):
        """Admin Control Center is NOT duplicated in reference reply keyboard or main menu inline keyboard."""
        # A. Reply keyboard has exactly 5 rows, zero WebApp buttons
        for uid in [self.admin_id, self.non_admin_id]:
            kb = get_reference_reply_keyboard(lang="en", config=self.cfg, user_id=uid)
            self.assertEqual(len(kb.keyboard), 5)
            for row in kb.keyboard:
                for btn in row:
                    self.assertIsNone(getattr(btn, "web_app", None))
                    self.assertNotIn("Admin Control Center", btn.text)
                    self.assertNotIn("Admin Panel", btn.text)

        # B. Inline main menu has zero WebApp buttons
        for uid in [self.admin_id, self.non_admin_id]:
            ikb = get_main_menu_keyboard(lang="en", config=self.cfg, user_id=uid)
            for row in ikb.inline_keyboard:
                for btn in row:
                    self.assertIsNone(getattr(btn, "web_app", None))
                    self.assertNotIn("Admin Control Center", btn.text)
                    self.assertNotIn("Admin Panel", btn.text)

    # 9. Old chat-based Admin Panel remains absent
    def test_09_old_chat_based_admin_panel_remains_absent(self):
        """bot.py must have zero admin commands, and admin_handlers module must not exist."""
        import bot

        self.assertFalse(hasattr(bot, "admin_handler"))
        self.assertFalse(hasattr(bot, "admin_command"))
        self.assertFalse(hasattr(bot, "show_admin_panel"))
        self.assertFalse(Path("app/handlers/admin_handlers.py").exists())
        self.assertFalse(Path("functions/app/handlers/admin_handlers.py").exists())

    # 10. /start handler configures persistent menu button per-chat
    async def test_10_start_handler_configures_persistent_menu_button_per_chat(self):
        """Admin running /start gets MenuButtonWebApp; regular user gets MenuButtonCommands."""
        # A. Admin user
        update_admin = MagicMock()
        user_admin = MagicMock()
        user_admin.id = self.admin_id
        user_admin.first_name = "Admin"
        update_admin.effective_user = user_admin
        chat_admin = MagicMock()
        chat_admin.id = self.admin_id
        update_admin.effective_chat = chat_admin
        msg_admin = AsyncMock()
        update_admin.effective_message = msg_admin

        ctx_admin = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
        ctx_admin.bot = AsyncMock()
        ctx_admin.bot_data = {"config": self.cfg}
        ctx_admin.user_data = {"lang": "en"}

        await start_handler(update_admin, ctx_admin)

        # Verified bot.set_chat_menu_button called with Admin Panel MenuButtonWebApp
        ctx_admin.bot.set_chat_menu_button.assert_called_once()
        _, kwargs = ctx_admin.bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs.get("chat_id"), self.admin_id)
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, MenuButtonWebApp)
        self.assertEqual(btn.text, "Admin Panel")

        # Exactly 1 message sent to user (no duplicate inline admin message)
        self.assertEqual(msg_admin.reply_text.call_count, 1)

        # B. Non-admin user
        update_user = MagicMock()
        user_reg = MagicMock()
        user_reg.id = self.non_admin_id
        user_reg.first_name = "User"
        update_user.effective_user = user_reg
        chat_reg = MagicMock()
        chat_reg.id = self.non_admin_id
        update_user.effective_chat = chat_reg
        msg_reg = AsyncMock()
        update_user.effective_message = msg_reg

        ctx_user = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
        ctx_user.bot = AsyncMock()
        ctx_user.bot_data = {"config": self.cfg}
        ctx_user.user_data = {"lang": "en"}

        await start_handler(update_user, ctx_user)

        ctx_user.bot.set_chat_menu_button.assert_called_once()
        _, kwargs_reg = ctx_user.bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs_reg.get("chat_id"), self.non_admin_id)
        btn_reg = kwargs_reg.get("menu_button")
        self.assertIsInstance(btn_reg, (MenuButtonDefault, MenuButtonCommands))

        self.assertEqual(msg_reg.reply_text.call_count, 1)

    # 11. /menu handler configures persistent menu button per-chat
    async def test_11_menu_handler_configures_persistent_menu_button_per_chat(self):
        """Admin running /menu gets MenuButtonWebApp; regular user gets MenuButtonCommands."""
        # A. Admin user
        update_admin = MagicMock()
        user_admin = MagicMock()
        user_admin.id = self.admin_id
        user_admin.first_name = "Admin"
        update_admin.effective_user = user_admin
        chat_admin = MagicMock()
        chat_admin.id = self.admin_id
        update_admin.effective_chat = chat_admin
        msg_admin = AsyncMock()
        update_admin.effective_message = msg_admin

        ctx_admin = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
        ctx_admin.bot = AsyncMock()
        ctx_admin.bot_data = {"config": self.cfg}
        ctx_admin.user_data = {"lang": "en"}

        await menu_handler(update_admin, ctx_admin)

        ctx_admin.bot.set_chat_menu_button.assert_called_once()
        _, kwargs = ctx_admin.bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs.get("chat_id"), self.admin_id)
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, MenuButtonWebApp)
        self.assertEqual(btn.text, "Admin Panel")

        # Exactly 1 message sent
        self.assertEqual(msg_admin.reply_text.call_count, 1)

        # B. Non-admin user
        update_user = MagicMock()
        user_reg = MagicMock()
        user_reg.id = self.non_admin_id
        user_reg.first_name = "User"
        update_user.effective_user = user_reg
        chat_reg = MagicMock()
        chat_reg.id = self.non_admin_id
        update_user.effective_chat = chat_reg
        msg_reg = AsyncMock()
        update_user.effective_message = msg_reg

        ctx_user = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
        ctx_user.bot = AsyncMock()
        ctx_user.bot_data = {"config": self.cfg}
        ctx_user.user_data = {"lang": "en"}

        await menu_handler(update_user, ctx_user)

        ctx_user.bot.set_chat_menu_button.assert_called_once()
        _, kwargs_reg = ctx_user.bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs_reg.get("chat_id"), self.non_admin_id)
        btn_reg = kwargs_reg.get("menu_button")
        self.assertIsInstance(btn_reg, (MenuButtonDefault, MenuButtonCommands))

        self.assertEqual(msg_reg.reply_text.call_count, 1)

    # 12. /admin command handler configures menu button and sends inline WebApp button for admin
    async def test_12_admin_command_handler_authorized_admin(self):
        """Admin running /admin gets persistent MenuButtonWebApp AND an inline WebApp button for 1-click access."""
        update = MagicMock()
        user = MagicMock()
        user.id = self.admin_id
        update.effective_user = user
        chat = MagicMock()
        chat.id = self.admin_id
        update.effective_chat = chat
        msg = AsyncMock()
        update.effective_message = msg

        ctx = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
        ctx.bot = AsyncMock()
        ctx.bot_data = {"config": self.cfg}
        ctx.user_data = {"lang": "en"}

        await admin_command_handler(update, ctx)

        # 1. Menu button configured
        ctx.bot.set_chat_menu_button.assert_called_once()
        _, kwargs = ctx.bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs.get("chat_id"), self.admin_id)
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, MenuButtonWebApp)
        self.assertEqual(btn.text, "Admin Panel")

        # 2. Reply message sent with inline WebApp button
        msg.reply_text.assert_called_once()
        sent_args, sent_kwargs = msg.reply_text.call_args
        self.assertIn("Admin Control Center", sent_args[0])
        reply_markup = sent_kwargs.get("reply_markup")
        self.assertIsInstance(reply_markup, InlineKeyboardMarkup)
        inline_btn = reply_markup.inline_keyboard[0][0]
        self.assertIsNotNone(inline_btn.web_app)
        self.assertEqual(inline_btn.web_app.url, self.admin_url)

    # 13. /admin command handler denies access to non-admin
    async def test_13_admin_command_handler_non_admin_denied(self):
        """Non-admin running /admin gets MenuButtonCommands and Access Denied message; no WebApp button exposed."""
        update = MagicMock()
        user = MagicMock()
        user.id = self.non_admin_id
        update.effective_user = user
        chat = MagicMock()
        chat.id = self.non_admin_id
        update.effective_chat = chat
        msg = AsyncMock()
        update.effective_message = msg

        ctx = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
        ctx.bot = AsyncMock()
        ctx.bot_data = {"config": self.cfg}
        ctx.user_data = {"lang": "en"}

        await admin_command_handler(update, ctx)

        # 1. Menu button configured to MenuButtonDefault (or MenuButtonCommands)
        ctx.bot.set_chat_menu_button.assert_called_once()
        _, kwargs = ctx.bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs.get("chat_id"), self.non_admin_id)
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, (MenuButtonDefault, MenuButtonCommands))

        # 2. Access Denied message sent without inline WebApp keyboard
        msg.reply_text.assert_called_once()
        sent_args, sent_kwargs = msg.reply_text.call_args
        self.assertIn("Access Denied", sent_args[0])
        self.assertIsNone(sent_kwargs.get("reply_markup"))

    # 14. Startup menu button configuration
    async def test_14_configure_startup_menu_buttons(self):
        """_configure_startup_menu_buttons sets global default button and per-chat WebApp for admins."""
        app = MagicMock()
        app.bot = AsyncMock()
        app.bot_data = {"config": self.cfg}

        await _configure_startup_menu_buttons(app)

        # Global call (no chat_id) + admin call (chat_id=self.admin_id)
        self.assertEqual(app.bot.set_chat_menu_button.call_count, 2)
        call_0 = app.bot.set_chat_menu_button.call_args_list[0]
        self.assertIsInstance(call_0.kwargs.get("menu_button"), (MenuButtonDefault, MenuButtonCommands))
        self.assertIsNone(call_0.kwargs.get("chat_id"))

        call_1 = app.bot.set_chat_menu_button.call_args_list[1]
        self.assertEqual(call_1.kwargs.get("chat_id"), self.admin_id)
        self.assertIsInstance(call_1.kwargs.get("menu_button"), MenuButtonWebApp)

    # 15. URL sanitizer handles quoted strings and whitespace
    def test_15_validate_admin_webapp_url_strips_quotes_and_whitespace(self):
        """validate_admin_webapp_url properly strips quotes and whitespace."""
        url_single_quotes = " 'https://playorderbot-83v8.onrender.com/admin' "
        url_double_quotes = ' "https://playorderbot-83v8.onrender.com/admin" '

        self.assertEqual(validate_admin_webapp_url(url_single_quotes), "https://playorderbot-83v8.onrender.com/admin")
        self.assertEqual(validate_admin_webapp_url(url_double_quotes), "https://playorderbot-83v8.onrender.com/admin")

    # 16. is_admin handles string and int types
    def test_16_is_admin_handles_strings_and_ints(self):
        """is_admin works whether passed int, string representation, or invalid value."""
        self.assertTrue(self.cfg.is_admin(self.admin_id))
        self.assertTrue(self.cfg.is_admin(str(self.admin_id)))
        self.assertFalse(self.cfg.is_admin(self.non_admin_id))
        self.assertFalse(self.cfg.is_admin(str(self.non_admin_id)))
        self.assertFalse(self.cfg.is_admin("not-an-int"))
        self.assertFalse(self.cfg.is_admin(None))

    # 17. start_handler configures menu button even if channel guard prompts
    async def test_17_start_handler_configures_menu_button_even_if_channel_guard_prompts(self):
        """start_handler configures chat menu button prior to channel guard returning."""
        update = MagicMock()
        user = MagicMock()
        user.id = self.admin_id
        user.username = "admin"
        user.first_name = "Admin"
        update.effective_user = user
        chat = MagicMock()
        chat.id = self.admin_id
        update.effective_chat = chat
        msg = AsyncMock()
        update.effective_message = msg

        mock_user_service = MagicMock()
        mock_user_service.get_or_create_user.return_value = {
            "telegram_id": self.admin_id,
            "language": "en",
            "is_new": False,
            "language_selected": 1,
        }

        # Channel service reports user is NOT a member
        mock_channel_service = MagicMock()
        mock_channel_service.check_membership = AsyncMock(return_value=(False, "not_member"))
        mock_channel_service.channel_url = "https://t.me/test_channel"

        ctx = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
        ctx.bot = AsyncMock()
        ctx.bot_data = {
            "config": self.cfg,
            "user_service": mock_user_service,
            "channel_service": mock_channel_service,
        }
        ctx.user_data = {}
        ctx.args = []

        with patch("app.handlers.channel_guard.send_channel_join_prompt", new=AsyncMock()):
            await start_handler(update, ctx)

        # Verify chat menu button was configured despite channel guard triggering
        ctx.bot.set_chat_menu_button.assert_called_once()
        _, kwargs = ctx.bot.set_chat_menu_button.call_args
        self.assertEqual(kwargs.get("chat_id"), self.admin_id)
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, MenuButtonWebApp)
        self.assertEqual(btn.text, "Admin Panel")


if __name__ == "__main__":
    unittest.main()
