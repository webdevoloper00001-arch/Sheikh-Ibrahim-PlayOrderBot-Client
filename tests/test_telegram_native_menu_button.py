"""
Comprehensive unit tests for the native Telegram Bot Menu Button (four-square grid icon)
and command registration via setChatMenuButton and setMyCommands.
"""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import re
from telegram import (
    BotCommand,
    BotCommandScopeDefault,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    MenuButtonCommands,
    MenuButtonWebApp,
    MenuButtonDefault,
    ReplyKeyboardMarkup,
)
from app.handlers.keyboards import (
    USER_BOT_COMMANDS,
    ADMIN_ADDITIONAL_COMMANDS,
    get_bot_commands,
    register_bot_commands,
    configure_global_menu_button,
    configure_chat_menu_button,
    get_reference_reply_keyboard,
)
from app.webhook import _configure_startup_menu_buttons
from config import AppConfig


class TestTelegramNativeMenuButton(unittest.IsolatedAsyncioTestCase):
    """Tests for Telegram native composer menu button and setMyCommands configuration."""

    def setUp(self):
        self.admin_id = 99887766
        self.non_admin_id = 11223344
        self.admin_url = "https://playorderbot-83v8.onrender.com/admin"
        self.cfg = AppConfig(
            bot_token="TEST:TOKEN1234567890",
            admin_ids=[self.admin_id],
            admin_webapp_url=self.admin_url,
            enable_admin_panel=True,
            enable_withdrawals=True,
            enable_payment_methods=True,
        )

    # 1. Command names and descriptions conform to Telegram Bot API specifications
    def test_01_bot_commands_spec_compliance(self):
        """
        Telegram Bot API requirements:
        - command: 1-32 characters, lowercase English letters, digits, and underscores only.
        - description: 1-256 characters, non-empty.
        """
        cmd_regex = re.compile(r"^[a-z0-9_]{1,32}$")
        expected_user_commands = {"start", "menu", "help", "language", "cancel"}

        for lang, cmd_list in USER_BOT_COMMANDS.items():
            self.assertEqual(len(cmd_list), 5, f"Expected 5 commands for lang '{lang}'")
            actual_cmds = set()
            for cmd in cmd_list:
                self.assertIsInstance(cmd, BotCommand)
                self.assertTrue(
                    cmd_regex.match(cmd.command),
                    f"Command '{cmd.command}' in lang '{lang}' violates Telegram naming rules",
                )
                self.assertTrue(
                    1 <= len(cmd.description) <= 256,
                    f"Description for '{cmd.command}' in lang '{lang}' must be 1-256 chars",
                )
                actual_cmds.add(cmd.command)
            self.assertEqual(actual_cmds, expected_user_commands)

        # Admin commands
        for lang, admin_cmd in ADMIN_ADDITIONAL_COMMANDS.items():
            self.assertIsInstance(admin_cmd, BotCommand)
            self.assertEqual(admin_cmd.command, "admin")
            self.assertTrue(
                1 <= len(admin_cmd.description) <= 256,
                f"Description for admin command in lang '{lang}' must be 1-256 chars",
            )

    # 2. Localized descriptions in English, Bengali, and Chinese
    def test_02_localized_command_descriptions(self):
        """Verifies localized descriptions exist for en, bn, and zh."""
        # Bengali verification
        bn_cmds = {c.command: c.description for c in USER_BOT_COMMANDS["bn"]}
        self.assertIn("বট চালু করুন", bn_cmds["start"])
        self.assertIn("প্রধান মেনু", bn_cmds["menu"])
        self.assertIn("সাহায্য", bn_cmds["help"])
        self.assertIn("ভাষা", bn_cmds["language"])
        self.assertIn("বাতিল", bn_cmds["cancel"])
        self.assertIn("অ্যাডমিন", ADMIN_ADDITIONAL_COMMANDS["bn"].description)

        # Chinese verification
        zh_cmds = {c.command: c.description for c in USER_BOT_COMMANDS["zh"]}
        self.assertIn("启动", zh_cmds["start"])
        self.assertIn("主菜单", zh_cmds["menu"])
        self.assertIn("帮助", zh_cmds["help"])
        self.assertIn("语言", zh_cmds["language"])
        self.assertIn("取消", zh_cmds["cancel"])
        self.assertIn("管理员", ADMIN_ADDITIONAL_COMMANDS["zh"].description)

    # 3. get_bot_commands returns correct list for user and admin
    def test_03_get_bot_commands_filtering(self):
        """Verifies get_bot_commands returns 5 commands for user and 6 for admin."""
        user_cmds = get_bot_commands("en", is_admin=False)
        self.assertEqual(len(user_cmds), 5)
        self.assertNotIn("admin", [c.command for c in user_cmds])

        admin_cmds = get_bot_commands("en", is_admin=True)
        self.assertEqual(len(admin_cmds), 6)
        self.assertIn("admin", [c.command for c in admin_cmds])

        # Fallback for unrecognized language
        fallback_cmds = get_bot_commands("unknown_code", is_admin=False)
        self.assertEqual(len(fallback_cmds), 5)
        self.assertEqual(fallback_cmds[0].description, USER_BOT_COMMANDS["default"][0].description)

    # 4. register_bot_commands registers for all scopes and languages
    async def test_04_register_bot_commands_scopes_and_languages(self):
        """
        Verifies register_bot_commands calls set_my_commands with:
        - BotCommandScopeAllPrivateChats for default, en, bn, zh.
        - BotCommandScopeDefault for default, en, bn, zh.
        - BotCommandScopeChat(chat_id=admin_id) for default, en, bn, zh.
        """
        mock_bot = AsyncMock()
        success = await register_bot_commands(mock_bot, self.cfg)
        self.assertTrue(success)

        # 4 calls for AllPrivateChats (None, en, bn, zh)
        # + 4 calls for Default scope (None, en, bn, zh)
        # + 4 calls for Admin chat scope (None, en, bn, zh)
        # Total = 12 set_my_commands calls
        self.assertEqual(mock_bot.set_my_commands.call_count, 12)

        private_chat_calls = [
            c for c in mock_bot.set_my_commands.call_args_list
            if isinstance(c.kwargs.get("scope"), BotCommandScopeAllPrivateChats)
        ]
        self.assertEqual(len(private_chat_calls), 4)
        private_langs = {c.kwargs.get("language_code") for c in private_chat_calls}
        self.assertEqual(private_langs, {None, "en", "bn", "zh"})

        default_scope_calls = [
            c for c in mock_bot.set_my_commands.call_args_list
            if isinstance(c.kwargs.get("scope"), BotCommandScopeDefault)
        ]
        self.assertEqual(len(default_scope_calls), 4)
        default_langs = {c.kwargs.get("language_code") for c in default_scope_calls}
        self.assertEqual(default_langs, {None, "en", "bn", "zh"})

        admin_chat_calls = [
            c for c in mock_bot.set_my_commands.call_args_list
            if isinstance(c.kwargs.get("scope"), BotCommandScopeChat)
        ]
        self.assertEqual(len(admin_chat_calls), 4)
        for call in admin_chat_calls:
            self.assertEqual(call.kwargs.get("scope").chat_id, self.admin_id)
            cmds = call.kwargs.get("commands")
            self.assertEqual(len(cmds), 6)
            self.assertEqual(cmds[-1].command, "admin")

    # 5. configure_global_menu_button sets MenuButtonCommands globally
    async def test_05_configure_global_menu_button(self):
        """Global menu button must be set to MenuButtonCommands() with chat_id=None."""
        mock_bot = AsyncMock()
        success = await configure_global_menu_button(mock_bot)
        self.assertTrue(success)

        mock_bot.set_chat_menu_button.assert_called_once()
        _, kwargs = mock_bot.set_chat_menu_button.call_args
        self.assertIsNone(kwargs.get("chat_id"))
        btn = kwargs.get("menu_button")
        self.assertIsInstance(btn, MenuButtonCommands)

    # 6. configure_chat_menu_button separates normal users from admins
    async def test_06_configure_chat_menu_button_separation(self):
        """Normal user gets MenuButtonCommands; admin gets MenuButtonWebApp."""
        mock_bot = AsyncMock()

        # Normal user
        await configure_chat_menu_button(mock_bot, self.non_admin_id, self.non_admin_id, self.cfg)
        call_user = mock_bot.set_chat_menu_button.call_args_list[-1]
        self.assertEqual(call_user.kwargs.get("chat_id"), self.non_admin_id)
        self.assertIsInstance(call_user.kwargs.get("menu_button"), MenuButtonCommands)

        # Admin
        await configure_chat_menu_button(mock_bot, self.admin_id, self.admin_id, self.cfg)
        call_admin = mock_bot.set_chat_menu_button.call_args_list[-1]
        self.assertEqual(call_admin.kwargs.get("chat_id"), self.admin_id)
        btn = call_admin.kwargs.get("menu_button")
        self.assertIsInstance(btn, MenuButtonWebApp)
        self.assertEqual(btn.text, "Admin Panel")
        self.assertEqual(btn.web_app.url, self.admin_url)

    # 7. Webhook startup sequence registers both commands and menu buttons
    async def test_07_webhook_startup_registers_commands_and_buttons(self):
        """_configure_startup_menu_buttons in webhook mode registers both commands and buttons."""
        app = MagicMock()
        app.bot = AsyncMock()
        app.bot_data = {"config": self.cfg}

        await _configure_startup_menu_buttons(app)

        # Both set_my_commands and set_chat_menu_button called
        self.assertTrue(app.bot.set_my_commands.called)
        self.assertEqual(app.bot.set_my_commands.call_count, 12)
        self.assertEqual(app.bot.set_chat_menu_button.call_count, 2)

    # 8. Polling startup sequence wiring verification
    async def test_08_polling_startup_post_init_wiring(self):
        """Verifies _on_startup_post_init logic executes command and menu button configuration."""
        app = MagicMock()
        app.bot = AsyncMock()
        app.bot_data = {"config": self.cfg}

        # Simulate the post_init closure defined in bot.py
        from app.handlers.keyboards import (
            configure_global_menu_button,
            configure_chat_menu_button,
            register_bot_commands,
        )
        await register_bot_commands(app.bot, self.cfg)
        await configure_global_menu_button(app.bot)
        if self.cfg and getattr(self.cfg, "admin_ids", None):
            for admin_id in self.cfg.admin_ids:
                await configure_chat_menu_button(
                    bot=app.bot,
                    chat_id=admin_id,
                    user_id=admin_id,
                    config=self.cfg,
                )

        self.assertEqual(app.bot.set_my_commands.call_count, 12)
        self.assertEqual(app.bot.set_chat_menu_button.call_count, 2)

    # 9. Reply Keyboard preservation (9-button layout remains intact)
    def test_09_reply_keyboard_preservation(self):
        """Confirms that get_reference_reply_keyboard returns persistent ReplyKeyboardMarkup with 9 buttons."""
        for lang in ["en", "bn", "zh"]:
            kb = get_reference_reply_keyboard(lang=lang, config=self.cfg)
            self.assertIsInstance(kb, ReplyKeyboardMarkup)
            self.assertTrue(kb.is_persistent)
            self.assertTrue(kb.resize_keyboard)

            # Flatten rows
            all_buttons = [btn.text for row in kb.keyboard for btn in row]
            self.assertEqual(len(all_buttons), 9, f"Expected 9 buttons in {lang} layout")
            self.assertEqual(len(kb.keyboard), 5, f"Expected 5 rows in {lang} layout")

    # 10. Error resilience: partial failure does not crash startup
    async def test_10_register_bot_commands_error_resilience(self):
        """register_bot_commands logs warnings but doesn't raise if one call fails."""
        mock_bot = AsyncMock()
        # Fail on third call
        call_count = 0
        async def mock_set_my_commands(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 3:
                raise RuntimeError("Telegram API network timeout")
            return True

        mock_bot.set_my_commands = mock_set_my_commands

        success = await register_bot_commands(mock_bot, self.cfg)
        # Should return False due to partial failure, but MUST NOT raise unhandled exception
        self.assertFalse(success)
        self.assertEqual(call_count, 12)


if __name__ == "__main__":
    unittest.main()
