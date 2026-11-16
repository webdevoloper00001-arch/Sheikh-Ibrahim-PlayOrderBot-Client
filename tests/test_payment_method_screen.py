"""
Unit tests verifying the Payment Method management screen keyboard layout and Binance configuration accuracy.
Confirms:
1. '✏️ Edit CellFin' and '➕ Add CellFin' are no longer present on the Payment Method keyboard.
2. The remaining 4 buttons (bKash, Nagad, Bank, Binance) remain present and operational.
3. Both 'Edit' and 'Add' states for bKash, Nagad, Bank, and Binance render as expected based on actual persistence.
4. Unconfigured Binance is not falsely represented as configured (no fake 'UID: Not set' under saved methods).
5. When Binance is not configured, button renders '➕ Add Binance'; when configured, '✏️ Edit Binance'.
6. Incomplete configuration (UID without username) is handled safely.
7. CellFin backend logic, user service data, and payout methods remain intact.
"""

import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

from telegram import Update, User, Message, Chat
from app.handlers.keyboards import get_payment_method_keyboard
from app.handlers.user_handlers import ref_handle_payment_method
from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.settings_service import SettingsService


class TestPaymentMethodScreenKeyboard(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_pm.db")
        self.db = Database(Path(self.db_path))
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(db=self.db, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=self.db, firestore_repo=self.repo)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_01_cellfin_button_removed_when_user_has_cellfin(self):
        """Even when has_cellfin=True, no CellFin button is present on the keyboard."""
        kb = get_payment_method_keyboard(
            has_bkash=True,
            has_nagad=False,
            has_cellfin=True,
            has_bank=False,
            has_binance=False,
        )
        all_buttons = [btn for row in kb.inline_keyboard for btn in row]
        button_texts = [btn.text for btn in all_buttons]
        callback_datas = [btn.callback_data for btn in all_buttons]

        # Confirm CellFin is removed
        for text in button_texts:
            self.assertNotIn("CellFin", text)
            self.assertNotIn("cellfin", text.lower())
        self.assertNotIn("pay_method:cellfin", callback_datas)

        # Confirm the other 4 expected buttons are present
        self.assertIn("✏️ Edit bKash", button_texts)
        self.assertIn("➕ Add Nagad", button_texts)
        self.assertIn("➕ Add Bank", button_texts)
        self.assertIn("➕ Add Binance", button_texts)
        self.assertNotIn("⭐ Choose preferred method", button_texts)
        self.assertNotIn("pay_pref:choose", callback_datas)
        self.assertEqual(len(all_buttons), 4)

    def test_02_cellfin_button_removed_when_user_has_no_cellfin(self):
        """When has_cellfin=False, no CellFin button is present, and has_binance=True renders Edit Binance."""
        kb = get_payment_method_keyboard(
            has_bkash=False,
            has_nagad=True,
            has_cellfin=False,
            has_bank=True,
            has_binance=True,
        )
        all_buttons = [btn for row in kb.inline_keyboard for btn in row]
        button_texts = [btn.text for btn in all_buttons]
        callback_datas = [btn.callback_data for btn in all_buttons]

        # Confirm CellFin is removed
        for text in button_texts:
            self.assertNotIn("CellFin", text)
        self.assertNotIn("pay_method:cellfin", callback_datas)

        # Confirm the other 4 expected buttons in their alternate state
        self.assertIn("➕ Add bKash", button_texts)
        self.assertIn("✏️ Edit Nagad", button_texts)
        self.assertIn("✏️ Edit Bank", button_texts)
        self.assertIn("✏️ Edit Binance", button_texts)
        self.assertNotIn("⭐ Choose preferred method", button_texts)
        self.assertNotIn("pay_pref:choose", callback_datas)
        self.assertEqual(len(all_buttons), 4)

    def test_03_ref_handle_payment_method_screen_render(self):
        """Verify the full screen render uses the updated keyboard without CellFin, and reflects unconfigured Binance."""
        user_id = 888777
        self.user_service.get_or_create_user(telegram_id=user_id, username="pm_user", first_name="PM")
        self.user_service.set_user_payment_method(telegram_id=user_id, method_type="bkash", account_value="01712345678")

        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User)
        tg_user.id = user_id
        tg_user.username = "pm_user"
        tg_user.first_name = "PM"
        update.effective_user = tg_user

        chat = MagicMock(spec=Chat)
        chat.id = user_id
        update.effective_chat = chat

        message = MagicMock(spec=Message)
        message.reply_text = AsyncMock()
        update.effective_message = message
        update.callback_query = None

        context = MagicMock()
        context.user_data = {}
        context.bot_data = {
            "db": self.db,
            "firestore_repo": self.repo,
            "user_service": self.user_service,
            "settings_service": self.settings_service,
        }

        asyncio.run(ref_handle_payment_method(update, context))

        update.effective_message.reply_text.assert_called_once()
        args, kwargs = update.effective_message.reply_text.call_args
        msg_text = args[0] if args else kwargs.get("text", "")
        reply_markup = kwargs.get("reply_markup")
        self.assertIsNotNone(reply_markup)

        # Message text verification: bKash is shown, unconfigured Binance is NOT shown as configured
        self.assertIn("bKash: `01712345678`", msg_text)
        self.assertNotIn("UID: `Not set`", msg_text)

        all_rendered_buttons = [btn for row in reply_markup.inline_keyboard for btn in row]
        button_texts = [btn.text for btn in all_rendered_buttons]
        callback_datas = [btn.callback_data for btn in all_rendered_buttons]

        # Verify CellFin button is NOT in the keyboard markup
        for text in button_texts:
            self.assertNotIn("CellFin", text)
        self.assertNotIn("pay_method:cellfin", callback_datas)

        # Verify the 4 active buttons: Binance is unconfigured so it must show '➕ Add Binance'
        self.assertIn("✏️ Edit bKash", button_texts)
        self.assertIn("➕ Add Nagad", button_texts)
        self.assertIn("➕ Add Bank", button_texts)
        self.assertIn("➕ Add Binance", button_texts)
        self.assertNotIn("✏️ Edit Binance", button_texts)
        self.assertEqual(len(all_rendered_buttons), 4)

    def test_04_cellfin_backend_data_retrieval_preserved(self):
        """Verify that CellFin backend user data storage and retrieval is untouched for historical data."""
        user_id = 999888
        self.user_service.get_or_create_user(telegram_id=user_id, username="cellfin_user", first_name="CU")
        # Direct repository insertion simulating legacy / historical CellFin data
        self.repo.set_user_payment_method(user_id, "cellfin", "01511223344")
        self.user_service._runtime_payment_methods.pop(user_id, None)

        methods = self.user_service.get_user_payment_methods(user_id)
        self.assertEqual(methods.get("cellfin"), "01511223344")

    def test_05_binance_add_vs_edit_button_logic(self):
        """Explicitly test that has_binance parameter toggles between Add and Edit Binance."""
        kb_unconfigured = get_payment_method_keyboard(has_binance=False)
        buttons_unconf = [btn.text for row in kb_unconfigured.inline_keyboard for btn in row]
        self.assertIn("➕ Add Binance", buttons_unconf)
        self.assertNotIn("✏️ Edit Binance", buttons_unconf)

        kb_configured = get_payment_method_keyboard(has_binance=True)
        buttons_conf = [btn.text for row in kb_configured.inline_keyboard for btn in row]
        self.assertIn("✏️ Edit Binance", buttons_conf)
        self.assertNotIn("➕ Add Binance", buttons_conf)

    def test_06_binance_configured_screen_render(self):
        """User with configured Binance sees Binance UID, username, rate, and '✏️ Edit Binance' button."""
        user_id = 888999
        self.user_service.get_or_create_user(telegram_id=user_id, username="binance_user", first_name="BU")
        self.user_service.update_binance_details(telegram_id=user_id, binance_uid="12345678", binance_username="my_binance")

        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User, id=user_id, username="binance_user", first_name="BU")
        update.effective_user = tg_user
        update.effective_chat = MagicMock(spec=Chat, id=user_id)
        message = MagicMock(spec=Message, reply_text=AsyncMock())
        update.effective_message = message
        update.callback_query = None

        context = MagicMock()
        context.user_data = {"lang": "en"}
        context.bot_data = {
            "db": self.db,
            "firestore_repo": self.repo,
            "user_service": self.user_service,
            "settings_service": self.settings_service,
        }

        asyncio.run(ref_handle_payment_method(update, context))

        update.effective_message.reply_text.assert_called_once()
        args, kwargs = update.effective_message.reply_text.call_args
        msg_text = args[0] if args else kwargs.get("text", "")
        reply_markup = kwargs.get("reply_markup")

        # Configured Binance details must appear
        self.assertIn("Binance", msg_text)
        self.assertIn("UID: `12345678`", msg_text)
        self.assertIn("Username: `my_binance`", msg_text)
        self.assertIn("129 BDT per 1 USDT", msg_text)

        button_texts = [btn.text for row in reply_markup.inline_keyboard for btn in row]
        self.assertIn("✏️ Edit Binance", button_texts)
        self.assertNotIn("➕ Add Binance", button_texts)

    def test_07_binance_incomplete_configuration_handling(self):
        """User with Binance UID but omitted username is handled safely without error."""
        user_id = 888111
        self.user_service.get_or_create_user(telegram_id=user_id, username="partial_user", first_name="PU")
        self.user_service.update_binance_details(telegram_id=user_id, binance_uid="87654321", binance_username=None)

        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User, id=user_id, username="partial_user", first_name="PU")
        update.effective_user = tg_user
        update.effective_chat = MagicMock(spec=Chat, id=user_id)
        message = MagicMock(spec=Message, reply_text=AsyncMock())
        update.effective_message = message
        update.callback_query = None

        context = MagicMock()
        context.user_data = {"lang": "en"}
        context.bot_data = {
            "db": self.db,
            "firestore_repo": self.repo,
            "user_service": self.user_service,
            "settings_service": self.settings_service,
        }

        asyncio.run(ref_handle_payment_method(update, context))

        update.effective_message.reply_text.assert_called_once()
        args, kwargs = update.effective_message.reply_text.call_args
        msg_text = args[0] if args else kwargs.get("text", "")
        reply_markup = kwargs.get("reply_markup")

        self.assertIn("Binance", msg_text)
        self.assertIn("UID: `87654321`", msg_text)
        self.assertIn("Username: `Not set`", msg_text)

        button_texts = [btn.text for row in reply_markup.inline_keyboard for btn in row]
        self.assertIn("✏️ Edit Binance", button_texts)

    def test_08_no_saved_payment_methods_display(self):
        """When user has NO payment methods saved at all, clear message displays and all 4 buttons show '➕ Add'."""
        user_id = 888222
        self.user_service.get_or_create_user(telegram_id=user_id, username="empty_user", first_name="EU")

        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User, id=user_id, username="empty_user", first_name="EU")
        update.effective_user = tg_user
        update.effective_chat = MagicMock(spec=Chat, id=user_id)
        message = MagicMock(spec=Message, reply_text=AsyncMock())
        update.effective_message = message
        update.callback_query = None

        context = MagicMock()
        context.user_data = {"lang": "en"}
        context.bot_data = {
            "db": self.db,
            "firestore_repo": self.repo,
            "user_service": self.user_service,
            "settings_service": self.settings_service,
        }

        asyncio.run(ref_handle_payment_method(update, context))

        update.effective_message.reply_text.assert_called_once()
        args, kwargs = update.effective_message.reply_text.call_args
        msg_text = args[0] if args else kwargs.get("text", "")
        reply_markup = kwargs.get("reply_markup")

        # Must display no saved payment methods warning, NOT false Binance data
        self.assertIn("You have not saved any payment methods yet", msg_text)
        self.assertNotIn("UID: `Not set`", msg_text)

        button_texts = [btn.text for row in reply_markup.inline_keyboard for btn in row]
        self.assertIn("➕ Add bKash", button_texts)
        self.assertIn("➕ Add Nagad", button_texts)
        self.assertIn("➕ Add Bank", button_texts)
        self.assertIn("➕ Add Binance", button_texts)
        self.assertNotIn("✏️ Edit Binance", button_texts)


if __name__ == "__main__":
    unittest.main()
