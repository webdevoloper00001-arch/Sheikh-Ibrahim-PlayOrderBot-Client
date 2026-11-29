"""
Dedicated unit test suite for PlayOrderBot /start onboarding and multilingual flow.
Verifies first-time onboarding, 10-language selection, SQLite persistence,
returning user flow, and language switching.
"""

import unittest
from unittest.mock import AsyncMock, MagicMock
from pathlib import Path
import tempfile

from app.database.connection import Database
from app.services.user_service import UserService
from app.handlers.common import start_handler, callback_router
from app.handlers.keyboards import get_main_menu_keyboard, get_language_keyboard
from app.localization.messages import SUPPORTED_LANGUAGES, get_message


def run_async(coro):
    """Executes a coroutine in sandboxed tests without opening network loopback sockets."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestOnboarding(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_onboarding.db"
        self.db = Database(self.db_path)
        self.user_service = UserService(self.db)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_first_time_user_receives_onboarding_welcome_and_language_selector(self):
        """First-time user sends /start -> gets onboarding welcome + 10-language keyboard."""
        mock_user = MagicMock(id=9001, username="newuser", first_name="Tarek")
        mock_message = AsyncMock()
        mock_update = MagicMock(effective_user=mock_user, effective_message=mock_message)
        mock_context = MagicMock()
        mock_context.args = []
        mock_context.user_data = {}
        mock_context.bot_data = {"user_service": self.user_service}

        run_async(start_handler(mock_update, mock_context))

        mock_message.reply_text.assert_awaited_once()
        args, kwargs = mock_message.reply_text.call_args
        reply_text = args[0]
        reply_markup = kwargs.get("reply_markup")

        # Must contain onboarding greeting
        from config import get_bot_display_name
        self.assertIn(get_bot_display_name(), reply_text)
        self.assertIn("language", reply_text.lower())

        # Keyboard must be the onboarding 10-language keyboard (5 rows of 2, no main menu)
        self.assertIsNotNone(reply_markup)
        self.assertEqual(len(reply_markup.inline_keyboard), 5)
        total_buttons = sum(len(row) for row in reply_markup.inline_keyboard)
        self.assertEqual(total_buttons, 10)
        callbacks = [btn.callback_data for row in reply_markup.inline_keyboard for btn in row]
        self.assertIn("lang:set:bn", callbacks)
        self.assertIn("lang:set:en", callbacks)
        self.assertIn("lang:set:zh", callbacks)
        self.assertNotIn("menu:main", callbacks)

        # In database, user is registered but language_selected is 0
        u = self.user_service.get_user_by_telegram_id(9001)
        self.assertIsNotNone(u)
        self.assertEqual(u["language_selected"], 0)

    def test_selecting_language_saves_to_database_and_shows_main_menu(self):
        """User clicks a language button -> preference saved, language_selected=1, shows main menu."""
        # Create user first
        self.user_service.get_or_create_user(telegram_id=9002, username="zh_fan", first_name="Li")

        for lang_to_select in ("zh", "ru", "en", "bn", "es", "ar"):
            mock_query = AsyncMock()
            mock_query.data = f"lang:set:{lang_to_select}"
            mock_user = MagicMock(id=9002, first_name="Li")
            mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
            mock_context = MagicMock()
            mock_context.user_data = {}
            mock_context.bot_data = {"user_service": self.user_service}

            run_async(callback_router(mock_update, mock_context))

            # Query answered
            mock_query.answer.assert_awaited()
            # Message edited to show confirmation
            mock_query.edit_message_text.assert_awaited()
            # Reference Reply Keyboard mounted via reply_text
            mock_query.message.reply_text.assert_awaited()
            _, reply_kwargs = mock_query.message.reply_text.call_args
            reply_markup = reply_kwargs.get("reply_markup")
            self.assertIsNotNone(reply_markup)
            rows = reply_markup.keyboard
            self.assertEqual(len(rows), 5)
            self.assertEqual(sum(len(r) for r in rows), 9)

            # Verify database state
            u = self.user_service.get_user_by_telegram_id(9002)
            self.assertEqual(u["language"], lang_to_select)
            self.assertEqual(u["language_selected"], 1)
            self.assertTrue(self.user_service.has_saved_language(9002))

    def test_returning_user_receives_welcome_in_saved_language_and_main_menu(self):
        """Returning user with saved language sends /start -> welcome in saved language + 9-button reference keyboard."""
        # Setup user with saved English language
        self.user_service.get_or_create_user(telegram_id=9003, username="existing_en", first_name="John")
        self.user_service.update_language(9003, "en")

        mock_user = MagicMock(id=9003, username="existing_en", first_name="John")
        mock_message = AsyncMock()
        mock_update = MagicMock(effective_user=mock_user, effective_message=mock_message)
        mock_context = MagicMock()
        mock_context.args = []
        mock_context.user_data = {}
        mock_context.bot_data = {"user_service": self.user_service}

        run_async(start_handler(mock_update, mock_context))

        mock_message.reply_text.assert_awaited_once()
        args, kwargs = mock_message.reply_text.call_args
        reply_text = args[0]
        reply_markup = kwargs.get("reply_markup")

        # Must contain English welcome text
        self.assertIn("Welcome, John!", reply_text)

        # Keyboard must be the reference 9-button Reply Keyboard directly
        self.assertIsNotNone(reply_markup)
        rows = reply_markup.keyboard
        self.assertEqual(len(rows), 5)
        self.assertEqual(sum(len(r) for r in rows), 9)
        self.assertIn("🧾", rows[0][0].text)

    def test_change_language_from_menu_shows_settings_keyboard(self):
        """User clicks 'Change Language' button -> shows 10 languages + Back to Main Menu."""
        self.user_service.get_or_create_user(telegram_id=9004, username="switcher", first_name="Sam")
        self.user_service.update_language(9004, "bn")

        mock_query = AsyncMock()
        mock_query.data = "menu:change_language"
        mock_user = MagicMock(id=9004, first_name="Sam")
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock()
        mock_context.user_data = {"lang": "bn"}
        mock_context.bot_data = {"user_service": self.user_service}

        run_async(callback_router(mock_update, mock_context))

        mock_query.edit_message_text.assert_awaited_once()
        _, kwargs = mock_query.edit_message_text.call_args
        reply_markup = kwargs.get("reply_markup")

        # 11 buttons: 10 languages + 1 Back to Main Menu button
        total_buttons = sum(len(row) for row in reply_markup.inline_keyboard)
        self.assertEqual(total_buttons, 11)
        self.assertEqual(reply_markup.inline_keyboard[-1][0].callback_data, "menu:main")


if __name__ == "__main__":
    unittest.main()
