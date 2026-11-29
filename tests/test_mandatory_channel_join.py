"""
Test Suite for Mandatory Official Telegram Channel Join System.

Covers all 15 required verification scenarios:
1. New user who has not joined.
2. Existing user who has not joined.
3. User with member status.
4. User with administrator status.
5. User with creator status.
6. User with left status.
7. User with kicked status.
8. User pressing verification without joining.
9. User joining and then verifying successfully.
10. User leaving after previously joining.
11. ReplyKeyboard bypass prevention.
12. Inline callback bypass prevention.
13. Command bypass prevention.
14. Telegram API error handling.
15. Existing user features remain functional after verification.
"""

import asyncio
from dataclasses import dataclass
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import (
    Chat,
    ChatMember,
    ChatMemberAdministrator,
    ChatMemberBanned,
    ChatMemberLeft,
    ChatMemberMember,
    ChatMemberOwner,
    ChatMemberRestricted,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)
from telegram.error import BadRequest, NetworkError, TimedOut
from telegram.ext import ApplicationHandlerStop, ContextTypes

from app.services.channel_service import ChannelService
from app.handlers.channel_guard import (
    channel_membership_guard,
    verify_channel_join_callback,
    get_user_lang,
    send_channel_join_prompt,
)
from app.handlers.common import start_handler
from app.handlers.keyboards import get_channel_join_keyboard
from app.services.user_service import UserService


class TestMandatoryChannelJoinSystem(unittest.TestCase):
    """Comprehensive test suite for mandatory Telegram channel join & access protection."""

    def setUp(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TEST_BOT_TOKEN"
        self.channel_username = "@popshotchannel"
        self.channel_url = "https://t.me/popshotchannel"
        self.channel_service = ChannelService(
            channel_username=self.channel_username,
            channel_url=self.channel_url,
            cache_ttl_seconds=30,
        )
        self.mock_bot = MagicMock()
        self.mock_bot.get_chat_member = AsyncMock()

        # Mock User Service
        self.mock_user_service = MagicMock(spec=UserService)
        self.mock_user_service.get_or_create_user = MagicMock(return_value={
            "telegram_id": 12345,
            "username": "testuser",
            "language": "en",
            "language_selected": 1,
            "is_new": False,
        })
        self.mock_user_service.get_user_by_telegram_id = MagicMock(return_value={
            "telegram_id": 12345,
            "username": "testuser",
            "language": "en",
            "language_selected": 1,
        })

        # Mock Context
        self.mock_context = MagicMock()
        self.mock_context.bot = self.mock_bot
        self.mock_context.bot_data = {
            "channel_service": self.channel_service,
            "user_service": self.mock_user_service,
        }
        self.mock_context.user_data = {"lang": "en"}
        self.mock_context.args = []

    def _drive_coroutine(self, coro):
        """Drives asyncio coroutine safely."""
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    # -------------------------------------------------------------------------
    # 1. New user who has not joined
    # -------------------------------------------------------------------------
    def test_01_new_user_who_has_not_joined(self):
        """New user sending /start without joining sees mandatory join prompt and is recorded."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)
        self.mock_user_service.get_or_create_user.return_value = {
            "telegram_id": 99999,
            "username": "newbie",
            "language": "en",
            "language_selected": 0,
            "is_new": True,
        }

        user = User(id=99999, first_name="Newbie", is_bot=False, username="newbie")
        chat = Chat(id=99999, type="private")
        message = MagicMock(spec=Message)
        message.text = "/start"
        message.from_user = user
        message.chat = chat
        message.reply_text = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.message = message
        update.callback_query = None

        with self.assertRaises(ApplicationHandlerStop):
            self._drive_coroutine(channel_membership_guard(update, self.mock_context))

        # Confirms user was recorded
        self.mock_user_service.get_or_create_user.assert_called_once_with(
            telegram_id=99999,
            username="newbie",
            first_name="Newbie",
            referrer_id=None,
        )

        # Confirms join prompt was sent with both buttons
        message.reply_text.assert_awaited_once()
        args, kwargs = message.reply_text.call_args
        self.assertIn("Join Our Official Channel", args[0])
        self.assertIn("Please join our official Telegram channel to use this bot.", args[0])
        reply_markup = kwargs.get("reply_markup")
        self.assertIsInstance(reply_markup, InlineKeyboardMarkup)
        buttons = reply_markup.inline_keyboard
        self.assertEqual(len(buttons), 2)
        self.assertEqual(buttons[0][0].text, "📢 Join Official Channel")
        self.assertEqual(buttons[0][0].url, self.channel_url)
        self.assertEqual(buttons[1][0].text, "✅ I've Joined")
        self.assertEqual(buttons[1][0].callback_data, "verify_channel_join")

    # -------------------------------------------------------------------------
    # 2. Existing user who has not joined
    # -------------------------------------------------------------------------
    def test_02_existing_user_who_has_not_joined(self):
        """Existing user without channel membership is stopped on /start."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)
        user = User(id=12345, first_name="OldUser", is_bot=False, username="olduser")
        chat = Chat(id=12345, type="private")
        message = MagicMock(spec=Message)
        message.text = "/start"
        message.reply_text = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.message = message
        update.callback_query = None

        with self.assertRaises(ApplicationHandlerStop):
            self._drive_coroutine(channel_membership_guard(update, self.mock_context))

        message.reply_text.assert_awaited_once()

    # -------------------------------------------------------------------------
    # 3. User with member status
    # -------------------------------------------------------------------------
    def test_03_user_with_member_status(self):
        """User with member status is accepted and passes access guard."""
        member_mock = MagicMock(status=ChatMember.MEMBER)
        self.mock_bot.get_chat_member.return_value = member_mock

        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 12345, use_cache=False)
        )
        self.assertTrue(is_mem)
        self.assertEqual(status, "member")

        user = User(id=12345, first_name="MemberUser", is_bot=False)
        chat = Chat(id=12345, type="private")
        message = MagicMock(spec=Message)
        message.text = "/start"
        message.reply_text = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.message = message
        update.callback_query = None

        # Guard does not stop execution
        self._drive_coroutine(channel_membership_guard(update, self.mock_context))
        message.reply_text.assert_not_called()

    # -------------------------------------------------------------------------
    # 4. User with administrator status
    # -------------------------------------------------------------------------
    def test_04_user_with_administrator_status(self):
        """User with administrator status is accepted."""
        admin_mock = MagicMock(status=ChatMember.ADMINISTRATOR)
        self.mock_bot.get_chat_member.return_value = admin_mock

        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 54321, use_cache=False)
        )
        self.assertTrue(is_mem)
        self.assertEqual(status, "administrator")

    # -------------------------------------------------------------------------
    # 5. User with creator status
    # -------------------------------------------------------------------------
    def test_05_user_with_creator_status(self):
        """User with creator status is accepted."""
        owner_mock = MagicMock(status=ChatMember.OWNER)
        self.mock_bot.get_chat_member.return_value = owner_mock

        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 11111, use_cache=False)
        )
        self.assertTrue(is_mem)
        self.assertEqual(status, "creator")

    # -------------------------------------------------------------------------
    # 6. User with left status
    # -------------------------------------------------------------------------
    def test_06_user_with_left_status(self):
        """User with left status is rejected."""
        left_mock = MagicMock(status=ChatMember.LEFT)
        self.mock_bot.get_chat_member.return_value = left_mock

        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 22222, use_cache=False)
        )
        self.assertFalse(is_mem)
        self.assertEqual(status, "left")

    # -------------------------------------------------------------------------
    # 7. User with kicked status & restricted status checks
    # -------------------------------------------------------------------------
    def test_07_user_with_kicked_and_restricted_status(self):
        """User with kicked/banned status is rejected; restricted checked via is_member."""
        # Kicked
        kicked_mock = MagicMock(status=ChatMember.BANNED)
        self.mock_bot.get_chat_member.return_value = kicked_mock

        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 33333, use_cache=False)
        )
        self.assertFalse(is_mem)
        self.assertEqual(status, "kicked")

        # Restricted with is_member = True
        restr_true = MagicMock(status=ChatMember.RESTRICTED, is_member=True)
        self.mock_bot.get_chat_member.return_value = restr_true
        is_mem, _ = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 44444, use_cache=False)
        )
        self.assertTrue(is_mem)

        # Restricted with is_member = False
        restr_false = MagicMock(status=ChatMember.RESTRICTED, is_member=False)
        self.mock_bot.get_chat_member.return_value = restr_false
        is_mem, _ = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 55555, use_cache=False)
        )
        self.assertFalse(is_mem)

    # -------------------------------------------------------------------------
    # 8. User pressing verification without joining
    # -------------------------------------------------------------------------
    def test_08_user_pressing_verification_without_joining(self):
        """Pressing 'I've Joined' without actual subscription alerts user and retains prompt."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)

        user = User(id=66666, first_name="Cheater", is_bot=False)
        chat = Chat(id=66666, type="private")
        query = MagicMock()
        query.data = "verify_channel_join"
        query.message = MagicMock()
        query.message.delete = AsyncMock()
        query.answer = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.callback_query = query

        self._drive_coroutine(verify_channel_join_callback(update, self.mock_context))

        # Alert is shown
        query.answer.assert_awaited_once()
        alert_text = query.answer.call_args[1].get("text")
        self.assertIn("You have not joined", alert_text)
        self.assertTrue(query.answer.call_args[1].get("show_alert"))

        # Message is NOT deleted
        query.message.delete.assert_not_called()

    # -------------------------------------------------------------------------
    # 9. User joining and then verifying successfully
    # -------------------------------------------------------------------------
    def test_09_user_joining_and_then_verifying_successfully(self):
        """User joins channel and verifies: message is deleted and main menu is displayed."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.MEMBER)
        self.mock_bot.send_message = AsyncMock()

        user = User(id=77777, first_name="GoodUser", is_bot=False)
        chat = Chat(id=77777, type="private")
        query = MagicMock()
        query.data = "verify_channel_join"
        query.message = MagicMock()
        query.message.delete = AsyncMock()
        query.answer = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.callback_query = query

        self._drive_coroutine(verify_channel_join_callback(update, self.mock_context))

        # Success alert answered
        query.answer.assert_awaited_once()
        # Join message deleted
        query.message.delete.assert_awaited_once()
        # Main menu sent with persistent ReplyKeyboard
        self.mock_bot.send_message.assert_awaited_once()
        send_kwargs = self.mock_bot.send_message.call_args[1]
        self.assertIn("Welcome", send_kwargs.get("text"))
        self.assertIsNotNone(send_kwargs.get("reply_markup"))

    # -------------------------------------------------------------------------
    # 10. User leaving after previously joining
    # -------------------------------------------------------------------------
    def test_10_user_leaving_after_previously_joining(self):
        """User leaves channel: cache expiration or fresh check restricts access again."""
        user_id = 88888
        # Step 1: User is member
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.MEMBER)
        is_mem, _ = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, user_id, use_cache=True)
        )
        self.assertTrue(is_mem)

        # Step 2: User leaves channel, cache is invalidated
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)
        self.channel_service.invalidate_cache(user_id)

        user = User(id=user_id, first_name="Leaver", is_bot=False)
        chat = Chat(id=user_id, type="private")
        message = MagicMock(spec=Message)
        message.text = "💰 Withdraw Balance"
        message.reply_text = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.message = message
        update.callback_query = None

        with self.assertRaises(ApplicationHandlerStop):
            self._drive_coroutine(channel_membership_guard(update, self.mock_context))

        message.reply_text.assert_awaited_once()

    # -------------------------------------------------------------------------
    # 11. ReplyKeyboard bypass prevention
    # -------------------------------------------------------------------------
    def test_11_reply_keyboard_bypass_prevention(self):
        """All persistent ReplyKeyboard button presses are blocked for non-members."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)
        user = User(id=99901, first_name="BypassTester", is_bot=False)
        chat = Chat(id=99901, type="private")

        reply_buttons = [
            "🧾 Submit Order ID",
            "💰 Withdraw Balance",
            "📄 My All Orders",
            "🔎 Search Order ID",
            "👤 My Profile",
            "💳 Payment Method",
            "💸 Payment History",
            "📞 Contact Admin",
            "ℹ️ Help",
        ]

        for btn_text in reply_buttons:
            self.channel_service.clear_cache()
            message = MagicMock(spec=Message)
            message.text = btn_text
            message.reply_text = AsyncMock()

            update = MagicMock(spec=Update)
            update.effective_user = user
            update.effective_chat = chat
            update.message = message
            update.callback_query = None

            with self.assertRaises(ApplicationHandlerStop, msg=f"Failed to block ReplyKeyboard button: {btn_text}"):
                self._drive_coroutine(channel_membership_guard(update, self.mock_context))

            message.reply_text.assert_awaited_once()
            args, _ = message.reply_text.call_args
            self.assertIn("Join Our Official Channel", args[0])

    # -------------------------------------------------------------------------
    # 12. Inline callback bypass prevention
    # -------------------------------------------------------------------------
    def test_12_inline_callback_bypass_prevention(self):
        """Arbitrary inline callback buttons are intercepted and stopped."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)
        user = User(id=99902, first_name="CallbackBypasser", is_bot=False)
        chat = Chat(id=99902, type="private")

        callbacks_to_test = [
            "menu:submit_order",
            "menu:withdraw",
            "orders_pdf:all",
            "pay_method:bkash",
            "bank:view",
            "menu:my_profile",
        ]

        for cb_data in callbacks_to_test:
            self.channel_service.clear_cache()
            query = MagicMock()
            query.data = cb_data
            query.answer = AsyncMock()
            query.message = MagicMock(spec=Message)
            query.message.reply_text = AsyncMock()

            update = MagicMock(spec=Update)
            update.effective_user = user
            update.effective_chat = chat
            update.message = None
            update.callback_query = query
            update.effective_message = query.message

            with self.assertRaises(ApplicationHandlerStop, msg=f"Failed to block callback: {cb_data}"):
                self._drive_coroutine(channel_membership_guard(update, self.mock_context))

            query.answer.assert_awaited_once()
            self.assertTrue(query.answer.call_args[1].get("show_alert"))

    # -------------------------------------------------------------------------
    # 13. Command bypass prevention
    # -------------------------------------------------------------------------
    def test_13_command_bypass_prevention(self):
        """Direct commands (/help, /menu, /language, /cancel) are blocked for non-members."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)
        user = User(id=99903, first_name="CommandTester", is_bot=False)
        chat = Chat(id=99903, type="private")

        commands = ["/help", "/menu", "/language", "/cancel"]
        for cmd in commands:
            self.channel_service.clear_cache()
            message = MagicMock(spec=Message)
            message.text = cmd
            message.reply_text = AsyncMock()

            update = MagicMock(spec=Update)
            update.effective_user = user
            update.effective_chat = chat
            update.message = message
            update.callback_query = None

            with self.assertRaises(ApplicationHandlerStop, msg=f"Failed to block command: {cmd}"):
                self._drive_coroutine(channel_membership_guard(update, self.mock_context))

            message.reply_text.assert_awaited_once()

    # -------------------------------------------------------------------------
    # 14. Telegram API error handling
    # -------------------------------------------------------------------------
    def test_14_telegram_api_error_handling(self):
        """Telegram API exceptions fail securely (no bypass granted)."""
        # User not found (BadRequest) -> treated safely as not member
        self.mock_bot.get_chat_member.side_effect = BadRequest("User not found")
        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 99911, use_cache=False)
        )
        self.assertFalse(is_mem)
        self.assertEqual(status, "left")

        # Channel/Bot configuration error (Chat not found / Not enough rights)
        self.mock_bot.get_chat_member.side_effect = BadRequest("Chat not found")
        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 99912, use_cache=False)
        )
        self.assertFalse(is_mem)
        self.assertEqual(status, "config_error")

        # NetworkError
        self.mock_bot.get_chat_member.side_effect = NetworkError("Connection reset")
        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 99913, use_cache=False)
        )
        self.assertFalse(is_mem)
        self.assertEqual(status, "api_error")

        # TimedOut
        self.mock_bot.get_chat_member.side_effect = TimedOut("Socket timed out")
        is_mem, status = self._drive_coroutine(
            self.channel_service.check_membership(self.mock_bot, 99914, use_cache=False)
        )
        self.assertFalse(is_mem)
        self.assertEqual(status, "api_error")

    # -------------------------------------------------------------------------
    # 15. Existing user features remain functional after verification
    # -------------------------------------------------------------------------
    def test_15_existing_user_features_functional_after_verification(self):
        """Once verified, existing features, commands, and menus function completely."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.MEMBER)
        user = User(id=12345, first_name="VerifiedUser", is_bot=False, username="vuser")
        chat = Chat(id=12345, type="private")

        # Verify access guard does NOT raise ApplicationHandlerStop for verified member
        actions = [
            "/start",
            "/menu",
            "/help",
            "🧾 Submit Order ID",
            "💰 Withdraw Balance",
            "👤 My Profile",
            "💳 Payment Method",
        ]

        for act in actions:
            message = MagicMock(spec=Message)
            message.text = act
            message.reply_text = AsyncMock()

            update = MagicMock(spec=Update)
            update.effective_user = user
            update.effective_chat = chat
            update.message = message
            update.callback_query = None

            # Must run smoothly without raising ApplicationHandlerStop
            self._drive_coroutine(channel_membership_guard(update, self.mock_context))
            # Did not block or send the join prompt
            message.reply_text.assert_not_called()

    # -------------------------------------------------------------------------
    # 16. Fallback on Markdown parsing error during join prompt sending
    # -------------------------------------------------------------------------
    def test_16_markdown_parsing_failure_fallback_to_plain_text(self):
        """When Markdown entity parsing fails, prompt is retried and delivered in plain text."""
        target = MagicMock()
        target.reply_text = AsyncMock(
            side_effect=[
                BadRequest("Can't parse entities: can't find end of entity"),
                MagicMock(),
            ]
        )

        result = self._drive_coroutine(
            send_channel_join_prompt(target, channel_url=self.channel_url, lang="en")
        )
        self.assertEqual(target.reply_text.call_count, 2)
        # First call used Markdown
        first_call = target.reply_text.call_args_list[0]
        self.assertEqual(first_call[1].get("parse_mode"), "Markdown")
        # Second call fell back to plain text without parse_mode
        second_call = target.reply_text.call_args_list[1]
        self.assertNotIn("parse_mode", second_call[1])
        self.assertIn("Join Our Official Channel", second_call[0][0])
        self.assertIsInstance(second_call[1].get("reply_markup"), InlineKeyboardMarkup)

    # -------------------------------------------------------------------------
    # 17. ApplicationHandlerStop guaranteed even on message send failure
    # -------------------------------------------------------------------------
    def test_17_guard_always_raises_application_handler_stop_on_send_error(self):
        """Even if Telegram send fails completely, guard halts update processing."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)
        user = User(id=88899, first_name="BlockedUser", is_bot=False)
        chat = Chat(id=88899, type="private")
        message = MagicMock(spec=Message)
        message.text = "/start"
        message.reply_text = AsyncMock(side_effect=BadRequest("Chat not found"))

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.message = message
        update.callback_query = None

        with self.assertRaises(ApplicationHandlerStop):
            self._drive_coroutine(channel_membership_guard(update, self.mock_context))

    # -------------------------------------------------------------------------
    # 18. start_handler blocks non-member and delivers join prompt
    # -------------------------------------------------------------------------
    def test_18_start_handler_blocks_non_member(self):
        """start_handler directly sends join prompt and halts if non-member reaches it."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.LEFT)
        user = User(id=77788, first_name="DirectStarter", is_bot=False)
        chat = Chat(id=77788, type="private")
        message = MagicMock(spec=Message)
        message.text = "/start"
        message.reply_text = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.message = message
        update.effective_message = message
        update.callback_query = None

        self._drive_coroutine(start_handler(update, self.mock_context))
        message.reply_text.assert_awaited()
        sent_text = message.reply_text.call_args[0][0]
        self.assertIn("Join Our Official Channel", sent_text)
        reply_markup = message.reply_text.call_args[1].get("reply_markup")
        self.assertIsInstance(reply_markup, InlineKeyboardMarkup)

    # -------------------------------------------------------------------------
    # 19. Existing member sends /start repeatedly without prompts
    # -------------------------------------------------------------------------
    def test_19_existing_member_sends_start_repeatedly(self):
        """Verified member sending /start repeatedly gets Main Menu without join prompt."""
        self.mock_bot.get_chat_member.return_value = MagicMock(status=ChatMember.MEMBER)
        user = User(id=12345, first_name="RepeatMember", is_bot=False)
        chat = Chat(id=12345, type="private")

        for _ in range(3):
            message = MagicMock(spec=Message)
            message.text = "/start"
            message.reply_text = AsyncMock()

            update = MagicMock(spec=Update)
            update.effective_user = user
            update.effective_chat = chat
            update.message = message
            update.effective_message = message
            update.callback_query = None

            # 1. Guard check passes without raising ApplicationHandlerStop
            self._drive_coroutine(channel_membership_guard(update, self.mock_context))
            # Guard did not block or send join prompt
            message.reply_text.assert_not_called()

            # 2. start_handler sends welcome with Main Menu ReplyKeyboard
            self._drive_coroutine(start_handler(update, self.mock_context))
            message.reply_text.assert_awaited_once()
            welcome_text = message.reply_text.call_args[0][0]
            self.assertNotIn("Join Our Official Channel", welcome_text)
            self.assertIn("Welcome", welcome_text)
            self.assertIsNotNone(message.reply_text.call_args[1].get("reply_markup"))

    # -------------------------------------------------------------------------
    # 20. Official Channel URL parsing & username derivation
    # -------------------------------------------------------------------------
    def test_20_parse_telegram_channel_url_valid_formats(self):
        """Verify various valid Telegram channel URL formats normalize and derive username."""
        from config import parse_telegram_channel_url

        cases = [
            ("https://t.me/popshotchannel", "https://t.me/popshotchannel", "@popshotchannel"),
            ("https://t.me/popshotchannel/", "https://t.me/popshotchannel", "@popshotchannel"),
            ("http://t.me/popshotchannel", "https://t.me/popshotchannel", "@popshotchannel"),
            ("https://telegram.me/popshotchannel", "https://t.me/popshotchannel", "@popshotchannel"),
            ("t.me/popshotchannel", "https://t.me/popshotchannel", "@popshotchannel"),
            ("  https://t.me/popshotchannel  ", "https://t.me/popshotchannel", "@popshotchannel"),
            ('"https://t.me/popshotchannel"', "https://t.me/popshotchannel", "@popshotchannel"),
            ("https://t.me/popshotchannel?utm_source=tg", "https://t.me/popshotchannel", "@popshotchannel"),
            ("@popshotchannel", "https://t.me/popshotchannel", "@popshotchannel"),
        ]
        for raw, expected_url, expected_user in cases:
            with self.subTest(raw=raw):
                norm_url, derived_user = parse_telegram_channel_url(raw)
                self.assertEqual(norm_url, expected_url)
                self.assertEqual(derived_user, expected_user)

    def test_21_parse_telegram_channel_url_invalid_formats_rejected(self):
        """Verify invalid or dangerous Telegram channel URLs are safely rejected."""
        from config import parse_telegram_channel_url

        invalid_cases = [
            "https://evil.com/popshotchannel",
            "https://t.me/",
            "https://t.me",
            "https://t.me/joinchat/AAAAAE...",
            "https://t.me/+AbCdEfGhIj",
            "https://user:pass@t.me/popshotchannel",
            "https://t.me/invalid*character!",
            "https://t.me/popshotchannel/extra_path",
            "https://t.me/share",
            "javascript:alert(1)",
        ]
        for bad_url in invalid_cases:
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    parse_telegram_channel_url(bad_url, default_url=None)

    def test_22_config_loads_official_channel_url_from_env(self):
        """Verify load_config derives official_channel_username from OFFICIAL_CHANNEL_URL."""
        from config import load_config

        with patch.dict(os.environ, {
            "OFFICIAL_CHANNEL_URL": "https://t.me/popshotchannel",
            "OFFICIAL_CHANNEL_USERNAME": "",
        }, clear=False):
            cfg = load_config()
            self.assertEqual(cfg.official_channel_url, "https://t.me/popshotchannel")
            self.assertEqual(cfg.official_channel_username, "@popshotchannel")

    def test_23_config_default_when_env_omitted(self):
        """Verify load_config uses safe documented default when env var is absent."""
        from config import load_config, DEFAULT_OFFICIAL_CHANNEL_URL, DEFAULT_OFFICIAL_CHANNEL_USERNAME

        env_copy = dict(os.environ)
        env_copy.pop("OFFICIAL_CHANNEL_URL", None)
        env_copy.pop("OFFICIAL_CHANNEL_USERNAME", None)
        with patch.dict(os.environ, env_copy, clear=True):
            cfg = load_config()
            self.assertEqual(cfg.official_channel_url, DEFAULT_OFFICIAL_CHANNEL_URL)
            self.assertEqual(cfg.official_channel_username, DEFAULT_OFFICIAL_CHANNEL_USERNAME)
            self.assertNotIn("udayvaiok", cfg.official_channel_url)
            self.assertNotIn("udayvaiok", cfg.official_channel_username)
            self.assertNotIn("saimbot556", cfg.official_channel_url)
            self.assertNotIn("saimbot556", cfg.official_channel_username)

    def test_24_config_invalid_channel_url_raises_error(self):
        """Verify load_config fails fast with ValueError if OFFICIAL_CHANNEL_URL is invalid."""
        from config import load_config

        with patch.dict(os.environ, {"OFFICIAL_CHANNEL_URL": "https://not-telegram.com/channel"}, clear=False):
            with self.assertRaises(ValueError):
                load_config()

        with patch.dict(os.environ, {"OFFICIAL_CHANNEL_URL": ""}, clear=False):
            with self.assertRaises(ValueError):
                load_config()

    def test_25_channel_service_auto_derives_username(self):
        """Verify ChannelService derives username when only channel_url is provided."""
        svc = ChannelService(channel_url="https://t.me/popshotchannel")
        self.assertEqual(svc.channel_url, "https://t.me/popshotchannel")
        self.assertEqual(svc.channel_username, "@popshotchannel")
        self.assertEqual(svc.target_chat_id, "@popshotchannel")

    def test_26_channel_join_keyboard_uses_configured_url(self):
        """Verify channel join keyboard creates URL button pointing to target channel."""
        from app.handlers.keyboards import get_channel_join_keyboard

        kb = get_channel_join_keyboard(channel_url="https://t.me/popshotchannel", lang="en")
        join_btn = kb.inline_keyboard[0][0]
        self.assertEqual(join_btn.url, "https://t.me/popshotchannel")
        self.assertIn("Join Official Channel", join_btn.text)

        verify_btn = kb.inline_keyboard[1][0]
        self.assertEqual(verify_btn.callback_data, "verify_channel_join")

    def test_27_no_udayvaiok_references_in_runtime_and_config(self):
        """Verify that old channels @about_udayvaiok and @saimbot556 are nowhere in active defaults."""
        from config import (
            DEFAULT_OFFICIAL_CHANNEL_URL,
            DEFAULT_OFFICIAL_CHANNEL_USERNAME,
            load_config,
        )

        for old_id in ("udayvaiok", "saimbot556"):
            self.assertNotIn(old_id, DEFAULT_OFFICIAL_CHANNEL_URL)
            self.assertNotIn(old_id, DEFAULT_OFFICIAL_CHANNEL_USERNAME)

        default_app_cfg = load_config()
        for old_id in ("udayvaiok", "saimbot556"):
            self.assertNotIn(old_id, default_app_cfg.official_channel_url)
            self.assertNotIn(old_id, default_app_cfg.official_channel_username)

        svc = ChannelService()
        for old_id in ("udayvaiok", "saimbot556"):
            self.assertNotIn(old_id, svc.channel_url)
            self.assertNotIn(old_id, svc.channel_username)


if __name__ == "__main__":
    unittest.main()
