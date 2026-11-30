import unittest
import os
import sys
import types
import tempfile
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, AsyncMock, patch

class MockModule(types.ModuleType):
    def __getattr__(self, name):
        mock_obj = MagicMock()
        setattr(self, name, mock_obj)
        return mock_obj

for pkg_name in [
    "dotenv",
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if pkg_name not in sys.modules:
        mod = MockModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

class MockInlineKeyboardButton:
    def __init__(self, text, callback_data=None, **kwargs):
        self.text = text
        self.callback_data = callback_data

class MockInlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard

sys.modules["telegram"].InlineKeyboardButton = MockInlineKeyboardButton
sys.modules["telegram"].InlineKeyboardMarkup = MockInlineKeyboardMarkup
sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from app.database.connection import Database
from app.services.user_service import UserService
from app.localization.messages import get_message
from app.handlers.keyboards import get_payment_method_keyboard


class TestMandatoryPaymentMethodOnboarding(unittest.TestCase):
    def setUp(self):
        self.temp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.temp_db_path = self.temp_db.name
        self.temp_db.close()

        self.db = Database(db_path=Path(self.temp_db_path))
        self.user_service = UserService(db=self.db)

    def tearDown(self):
        if os.path.exists(self.temp_db_path):
            try:
                os.unlink(self.temp_db_path)
            except Exception:
                pass

    def test_new_user_onboarding_status_defaults_to_false(self):
        """A new user has not completed payment method onboarding."""
        user = self.user_service.get_or_create_user(
            telegram_id=987654321,
            username="new_onboard_user",
            first_name="Newbie",
        )
        self.assertEqual(user.get("payment_method_setup_completed"), 0)
        self.assertFalse(self.user_service.has_any_payment_method(987654321))
        self.assertFalse(self.user_service.is_payment_method_onboarding_completed(987654321))

    def test_adding_bkash_completes_onboarding(self):
        """Saving bKash completes payment method onboarding."""
        self.user_service.get_or_create_user(
            telegram_id=111222333,
            username="bkash_user",
            first_name="BkashUser",
        )
        self.assertFalse(self.user_service.is_payment_method_onboarding_completed(111222333))

        ok, msg = self.user_service.set_user_payment_method(111222333, "bkash", "01712345678")
        self.assertTrue(ok)
        self.assertTrue(self.user_service.has_any_payment_method(111222333))
        self.assertTrue(self.user_service.is_payment_method_onboarding_completed(111222333))

        # Check DB persistence
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT payment_method_setup_completed FROM users WHERE telegram_id = ?;", (111222333,)).fetchone()
            self.assertEqual(row["payment_method_setup_completed"], 1)

    def test_adding_bank_completes_onboarding(self):
        """Saving a structured bank account completes payment method onboarding."""
        self.user_service.get_or_create_user(
            telegram_id=222333444,
            username="bank_user",
            first_name="BankUser",
        )
        self.assertFalse(self.user_service.is_payment_method_onboarding_completed(222333444))

        ok, msg = self.user_service.save_user_bank_account(
            222333444,
            holder_name="John Doe",
            bank_name="Islami Bank",
            account_number="20501234567890",
        )
        self.assertTrue(ok)
        self.assertTrue(self.user_service.has_any_payment_method(222333444))
        self.assertTrue(self.user_service.is_payment_method_onboarding_completed(222333444))

    def test_adding_cellfin_completes_onboarding(self):
        """Saving CellFin account completes payment method onboarding."""
        self.user_service.get_or_create_user(
            telegram_id=333444555,
            username="cellfin_user",
            first_name="CellfinUser",
        )
        self.assertFalse(self.user_service.is_payment_method_onboarding_completed(333444555))

        ok, msg = self.user_service.save_user_cellfin_account(
            333444555,
            account_name="Rahim Khan",
            mobile_number="01812345678",
        )
        self.assertTrue(ok)
        self.assertTrue(self.user_service.has_any_payment_method(333444555))
        self.assertTrue(self.user_service.is_payment_method_onboarding_completed(333444555))

    def test_adding_binance_completes_onboarding(self):
        """Saving Binance details completes payment method onboarding."""
        self.user_service.get_or_create_user(
            telegram_id=444555666,
            username="binance_user",
            first_name="BinanceUser",
        )
        self.assertFalse(self.user_service.is_payment_method_onboarding_completed(444555666))

        ok, msg = self.user_service.update_binance_details(
            444555666,
            binance_uid="99887766",
            binance_username="trader1",
        )
        self.assertTrue(ok)
        self.assertTrue(self.user_service.has_any_payment_method(444555666))
        self.assertTrue(self.user_service.is_payment_method_onboarding_completed(444555666))

    def test_existing_user_with_balance_auto_completes(self):
        """Existing users who already have balance are never locked out."""
        self.user_service.get_or_create_user(
            telegram_id=555666777,
            username="existing_vip",
            first_name="VIP",
        )
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE users SET gpc_balance = 500, payment_method_setup_completed = 0 WHERE telegram_id = ?;",
                (555666777,),
            )
        self.assertTrue(self.user_service.is_payment_method_onboarding_completed(555666777))

    def test_messages_and_keyboard_rendering(self):
        """Check onboarding messages and keyboard options."""
        msg_en = get_message("onboarding_payment_method_required", "en")
        self.assertIn("Payment Method Setup Required", msg_en)

        msg_success = get_message("onboarding_payment_method_success", "en")
        self.assertIn("Payment Method Configured Successfully", msg_success)

        kb = get_payment_method_keyboard(is_onboarding=True)
        # All buttons should start with ➕ Add
        btn_texts = [btn.text for row in kb.inline_keyboard for btn in row]
        self.assertTrue(any("Add bKash" in t for t in btn_texts))
        self.assertTrue(any("Add Nagad" in t for t in btn_texts))
        self.assertTrue(any("Add CellFin" in t for t in btn_texts))
        self.assertTrue(any("Add Bank" in t for t in btn_texts))
        self.assertTrue(any("Add Binance" in t for t in btn_texts))

    async def _async_test_channel_guard_onboarding_redirect(self):
        """Channel join verification triggers payment method setup when user has no payment method."""
        from app.handlers.channel_guard import verify_channel_join_callback
        from unittest.mock import AsyncMock, patch

        mock_update = MagicMock()
        mock_user = MagicMock()
        mock_user.id = 777888999
        mock_user.username = "newbie"
        mock_user.first_name = "Newbie"
        mock_update.effective_user = mock_user
        mock_chat = MagicMock()
        mock_chat.id = 777888999
        mock_update.effective_chat = mock_chat

        mock_query = MagicMock()
        mock_query.answer = AsyncMock()
        mock_query.message = MagicMock()
        mock_query.message.delete = AsyncMock()
        mock_update.callback_query = mock_query

        mock_channel_service = MagicMock()
        mock_channel_service.check_membership = AsyncMock(return_value=(True, "member"))

        mock_bot = MagicMock()
        mock_bot.send_message = AsyncMock()

        mock_context = MagicMock()
        mock_context.bot = mock_bot
        mock_context.bot_data = {
            "channel_service": mock_channel_service,
            "user_service": self.user_service,
        }
        mock_context.user_data = {}

        await verify_channel_join_callback(mock_update, mock_context)

        # Should set onboarding_payment_method_pending = True
        self.assertTrue(mock_context.user_data.get("onboarding_payment_method_pending"))
        # Should have sent message with onboarding_payment_method_required
        mock_bot.send_message.assert_called_once()
        sent_call = mock_bot.send_message.call_args
        self.assertIn("Payment Method Setup Required", sent_call.kwargs.get("text") or sent_call[1].get("text"))

    def test_channel_guard_onboarding_redirect(self):
        import asyncio
        asyncio.run(self._async_test_channel_guard_onboarding_redirect())

    async def _async_test_payment_method_input_completion(self):
        """When onboarding user submits their payment method, onboarding completes and mounts main menu."""
        from app.handlers.user_handlers import ref_handle_payment_method_input

        # User is in onboarding state
        uid = 888999000
        self.user_service.get_or_create_user(telegram_id=uid, username="newbie_input", first_name="NewbieInput")
        self.assertFalse(self.user_service.is_payment_method_onboarding_completed(uid))

        mock_update = MagicMock()
        mock_user = MagicMock()
        mock_user.id = uid
        mock_update.effective_user = mock_user
        mock_chat = MagicMock()
        mock_chat.id = uid
        mock_update.effective_chat = mock_chat

        mock_msg = MagicMock()
        mock_msg.text = "01799887766"
        mock_msg.reply_text = AsyncMock()
        mock_update.effective_message = mock_msg

        mock_bot = MagicMock()
        mock_bot.send_message = AsyncMock()

        mock_context = MagicMock()
        mock_context.bot = mock_bot
        mock_context.bot_data = {
            "user_service": self.user_service,
        }
        mock_context.user_data = {
            "onboarding_payment_method_pending": True,
            "awaiting_payment_method": "bkash",
            "lang": "en",
        }

        with patch("app.services.tutorial_service.send_tutorial_video", new_callable=AsyncMock) as mock_video:
            await ref_handle_payment_method_input(mock_update, mock_context)
            # Onboarding marked completed
            self.assertTrue(self.user_service.is_payment_method_onboarding_completed(uid))
            self.assertFalse(mock_context.user_data.get("onboarding_payment_method_pending", False))
            # Tutorial video sent
            mock_video.assert_called_once()
            # Success confirmation message sent
            mock_msg.reply_text.assert_called_once()
            call_kw = mock_msg.reply_text.call_args.kwargs or mock_msg.reply_text.call_args[1]
            call_args = mock_msg.reply_text.call_args.args or mock_msg.reply_text.call_args[0]
            text_sent = call_kw.get("text") or (call_args[0] if call_args else "")
            self.assertIn("Payment Method Configured Successfully", text_sent)

    def test_payment_method_input_completion(self):
        import asyncio
        asyncio.run(self._async_test_payment_method_input_completion())


if __name__ == "__main__":
    unittest.main()
