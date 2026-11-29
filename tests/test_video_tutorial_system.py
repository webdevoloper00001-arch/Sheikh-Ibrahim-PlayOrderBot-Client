import unittest
import asyncio
import os
import tempfile
from unittest.mock import MagicMock, AsyncMock, patch

from telegram import Update, User, Chat, Message, Video, InlineKeyboardMarkup
from telegram.error import TelegramError

from app.services.tutorial_service import (
    TutorialService,
    send_tutorial_video,
    TUTORIAL_VIDEO_SETTING_KEY,
    TUTORIAL_VIDEO_PATH_KEY,
)
from app.services.settings_service import SettingsService
from app.services.user_service import UserService
from app.services.channel_service import ChannelService
from app.handlers.channel_guard import verify_channel_join_callback
from app.handlers.user_handlers import ref_help_tutorial_callback
from app.handlers.keyboards import get_help_tutorial_keyboard


class TestVideoTutorialSystem(unittest.TestCase):
    def setUp(self):
        TutorialService._runtime_file_id = None
        TutorialService._runtime_video_path = None
        SettingsService._runtime_settings.pop(TUTORIAL_VIDEO_SETTING_KEY, None)
        SettingsService._runtime_settings.pop(TUTORIAL_VIDEO_PATH_KEY, None)
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()

        self.ss = SettingsService()
        self.ts = TutorialService(settings_service=self.ss)
        self.mock_bot = MagicMock()
        self.mock_bot.send_video = AsyncMock()
        self.mock_bot.send_message = AsyncMock()

    def test_01_send_tutorial_video_via_file_id(self):
        """Verify video is delivered instantaneously using cached Telegram file_id."""
        self.ts.set_video_file_id("BAACAgIAAxkBAAI...")
        self.assertEqual(self.ts.get_video_file_id(), "BAACAgIAAxkBAAI...")

        mock_msg = MagicMock(spec=Message)
        mock_msg.message_id = 999
        self.mock_bot.send_video.return_value = mock_msg

        ok, msg = asyncio.run(
            self.ts.send_tutorial_video(
                bot=self.mock_bot,
                chat_id=123456,
                lang="en",
                is_welcome=True,
            )
        )

        self.assertTrue(ok)
        self.assertEqual(msg, mock_msg)
        self.mock_bot.send_video.assert_awaited_once()
        kwargs = self.mock_bot.send_video.call_args[1]
        self.assertEqual(kwargs["chat_id"], 123456)
        self.assertEqual(kwargs["video"], "BAACAgIAAxkBAAI...")
        self.assertIn("PlayOrderBot Video Tutorial", kwargs["caption"])
        self.assertTrue(kwargs["supports_streaming"])

    def test_02_send_tutorial_video_via_local_file_and_caches_file_id(self):
        """Verify video uploads from local file, caches file_id, and reuses it on subsequent calls."""
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
            tf.write(b"\x00\x00\x00 ftypisom" + b"0" * 1024)
            temp_path = tf.name

        try:
            self.ts.set_video_file_path(temp_path)
            self.assertIsNone(self.ts.get_video_file_id())

            mock_video = MagicMock(spec=Video)
            mock_video.file_id = "NEW_TELEGRAM_FILE_ID_12345"
            mock_msg = MagicMock(spec=Message)
            mock_msg.video = mock_video
            self.mock_bot.send_video.return_value = mock_msg

            # First send: uploads file
            ok1, msg1 = asyncio.run(
                self.ts.send_tutorial_video(
                    bot=self.mock_bot,
                    chat_id=123456,
                    lang="bn",
                    is_welcome=False,
                )
            )
            self.assertTrue(ok1)
            # Verify file_id was extracted and cached
            self.assertEqual(self.ts.get_video_file_id(), "NEW_TELEGRAM_FILE_ID_12345")
            self.assertEqual(self.ss.get(TUTORIAL_VIDEO_SETTING_KEY), "NEW_TELEGRAM_FILE_ID_12345")

            # Second send: must reuse file_id
            self.mock_bot.send_video.reset_mock()
            self.mock_bot.send_video.return_value = mock_msg

            ok2, msg2 = asyncio.run(
                self.ts.send_tutorial_video(
                    bot=self.mock_bot,
                    chat_id=789012,
                    lang="en",
                    is_welcome=True,
                )
            )
            self.assertTrue(ok2)
            kwargs2 = self.mock_bot.send_video.call_args[1]
            self.assertEqual(kwargs2["video"], "NEW_TELEGRAM_FILE_ID_12345")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_03_tutorial_video_sent_after_channel_verification(self):
        """Verify tutorial video is delivered immediately after channel membership verification."""
        self.ts.set_video_file_id("VERIFIED_FILE_ID_999")

        mock_channel_service = MagicMock(spec=ChannelService)
        mock_channel_service.check_membership = AsyncMock(return_value=(True, "member"))
        mock_channel_service.channel_username = "@popshotchannel"

        mock_user_service = UserService()

        context = MagicMock()
        context.bot = self.mock_bot
        context.bot_data = {
            "channel_service": mock_channel_service,
            "user_service": mock_user_service,
            "tutorial_service": self.ts,
            "settings_service": self.ss,
        }
        context.user_data = {"lang": "en"}

        user = User(id=88888, first_name="Tester", is_bot=False)
        chat = Chat(id=88888, type="private")
        query = MagicMock()
        query.data = "verify_channel_join"
        query.message = MagicMock()
        query.message.delete = AsyncMock()
        query.answer = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.callback_query = query

        asyncio.run(verify_channel_join_callback(update, context))

        # 1. Alert answered
        query.answer.assert_awaited()
        # 2. Join message deleted
        query.message.delete.assert_awaited()
        # 3. Tutorial video sent
        self.mock_bot.send_video.assert_awaited_once()
        video_kwargs = self.mock_bot.send_video.call_args[1]
        self.assertEqual(video_kwargs["chat_id"], 88888)
        self.assertEqual(video_kwargs["video"], "VERIFIED_FILE_ID_999")
        self.assertIn("Welcome", video_kwargs["caption"])
        # 4. Main Menu sent after video
        self.mock_bot.send_message.assert_awaited_once()
        menu_kwargs = self.mock_bot.send_message.call_args[1]
        self.assertEqual(menu_kwargs["chat_id"], 88888)
        self.assertIsNotNone(menu_kwargs["reply_markup"])

    def test_04_tutorial_not_sent_before_channel_verification(self):
        """Verify tutorial video is NOT sent if user fails channel verification."""
        mock_channel_service = MagicMock(spec=ChannelService)
        mock_channel_service.check_membership = AsyncMock(return_value=(False, "left"))
        mock_channel_service.channel_username = "@popshotchannel"

        context = MagicMock()
        context.bot = self.mock_bot
        context.bot_data = {
            "channel_service": mock_channel_service,
            "user_service": UserService(),
            "tutorial_service": self.ts,
        }
        context.user_data = {"lang": "en"}

        user = User(id=88888, first_name="Unverified", is_bot=False)
        chat = Chat(id=88888, type="private")
        query = MagicMock()
        query.data = "verify_channel_join"
        query.answer = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.effective_chat = chat
        update.callback_query = query

        asyncio.run(verify_channel_join_callback(update, context))

        # Alert shown that user must join
        query.answer.assert_awaited_once()
        # Video must NOT be sent
        self.mock_bot.send_video.assert_not_called()
        self.mock_bot.send_message.assert_not_called()

    def test_05_graceful_handling_if_video_delivery_fails(self):
        """Verify that failure to send video does not block main menu delivery."""
        self.ts.set_video_file_id("BROKEN_FILE_ID")
        self.mock_bot.send_video.side_effect = TelegramError("Network timeout")

        mock_channel_service = MagicMock(spec=ChannelService)
        mock_channel_service.check_membership = AsyncMock(return_value=(True, "member"))

        context = MagicMock()
        context.bot = self.mock_bot
        context.bot_data = {
            "channel_service": mock_channel_service,
            "user_service": UserService(),
            "tutorial_service": self.ts,
        }
        context.user_data = {"lang": "en"}

        user = User(id=77777, first_name="Tester", is_bot=False)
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

        # Must not raise exception
        asyncio.run(verify_channel_join_callback(update, context))

        # Main menu MUST still be delivered
        self.mock_bot.send_message.assert_awaited_once()

    def test_06_help_video_tutorial_button_and_callback(self):
        """Verify Help keyboard includes Video Tutorial button and callback delivers video with Back to Help."""
        kb = get_help_tutorial_keyboard(lang="en")
        btn_data = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn("help:video", btn_data)
        self.assertIn("help:tut1", btn_data)
        self.assertIn("help:tut11", btn_data)

        self.ts.set_video_file_id("HELP_FILE_ID_111")
        mock_msg = MagicMock(spec=Message)
        self.mock_bot.send_video.return_value = mock_msg

        user = User(id=55555, first_name="HelpUser", is_bot=False)
        query = MagicMock()
        query.data = "help:video"
        query.message = MagicMock()
        query.message.chat_id = 55555
        query.answer = AsyncMock()

        update = MagicMock(spec=Update)
        update.effective_user = user
        update.callback_query = query

        context = MagicMock()
        context.bot = self.mock_bot
        context.bot_data = {
            "tutorial_service": self.ts,
            "user_service": UserService(),
        }
        context.user_data = {"lang": "en"}

        asyncio.run(ref_help_tutorial_callback(update, context))

        self.mock_bot.send_video.assert_awaited_once()
        kwargs = self.mock_bot.send_video.call_args[1]
        self.assertEqual(kwargs["chat_id"], 55555)
        self.assertEqual(kwargs["video"], "HELP_FILE_ID_111")
        self.assertIsNotNone(kwargs.get("reply_markup"))
        # Check back button callback data
        back_btn_data = [btn.callback_data for row in kwargs["reply_markup"].inline_keyboard for btn in row]
        self.assertIn("help:main", back_btn_data)


if __name__ == "__main__":
    unittest.main()
