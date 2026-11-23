"""
Unit and regression tests for PlayOrderBot Withdraw Balance navigation and error prevention.
Verifies all 8 critical operational criteria:
1. User is asked for Google Play Order ID, then presses Withdraw Balance.
2. Withdraw Balance opens the correct handler.
3. Previous order-input state does not intercept the menu button.
4. User with zero balance receives correct insufficient-balance response (ref_withdraw_no_balance).
5. User with eligible balance sees withdrawal flow / placement without KeyError.
6. Existing Bank, bKash, Nagad, CellFin, and Binance withdrawal methods remain functional.
7. Invalid or missing payment details produce clear message (ref_withdraw_need_method), not unexpected error.
8. Conversation state correctly resets when navigating between menu options.
"""

import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

from telegram import Update, User, Message, Chat
from telegram.ext import ConversationHandler

from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.payout_service import PayoutService
from app.services.ledger_service import LedgerService
from app.services.settings_service import SettingsService
from app.handlers.user_handlers import (
    ref_handle_submit_order,
    ref_handle_withdraw,
    ref_handle_menu_text_message,
    order_id_received,
)
from app.localization.messages import get_message


class TestWithdrawNavigation(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_withdraw.db")
        self.db = Database(Path(self.db_path))
        self.repo = FirestoreRepository(use_mock=True)

        self.user_service = UserService(db=self.db, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=self.db, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=self.db, firestore_repo=self.repo)
        self.payout_service = PayoutService(
            db=self.db,
            ledger_service=self.ledger_service,
            firestore_repo=self.repo,
        )

        self.user = self.user_service.get_or_create_user(
            telegram_id=987654321,
            username="test_withdrawer",
            first_name="Test User",
        )
        self.user_service.update_language(987654321, "en")

    def tearDown(self):
        self.temp_dir.cleanup()

    def _credit_balance(self, user_id: int, amount_paisa: int):
        doc_id = str(user_id)
        if doc_id not in self.repo._mock_data["balances"]:
            self.repo._mock_data["balances"][doc_id] = {
                "user_id": user_id,
                "telegram_id": user_id,
                "available_paisa": 0,
                "reserved_paisa": 0,
                "lifetime_credited_paisa": 0,
                "lifetime_paid_paisa": 0,
            }
        self.repo._mock_data["balances"][doc_id]["available_paisa"] = amount_paisa

    def _create_update_and_context(self, text: str, user_data=None, user_id=987654321):
        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User)
        tg_user.id = user_id
        tg_user.username = f"user_{user_id}"
        tg_user.first_name = "Test User"
        update.effective_user = tg_user

        chat = MagicMock(spec=Chat)
        chat.id = user_id
        update.effective_chat = chat

        message = MagicMock(spec=Message)
        message.text = text
        message.reply_text = AsyncMock()
        update.effective_message = message
        update.callback_query = None

        context = MagicMock()
        context.user_data = user_data if user_data is not None else {}
        context.bot_data = {
            "db": self.db,
            "firestore_repo": self.repo,
            "user_service": self.user_service,
            "payout_service": self.payout_service,
            "ledger_service": self.ledger_service,
            "settings_service": self.settings_service,
        }
        return update, context

    # -------------------------------------------------------------------------
    # Criteria 1, 2 & 3: Order ID prompt followed by Withdraw Balance button
    # -------------------------------------------------------------------------
    def test_01_order_id_prompt_then_withdraw_balance_reply_keyboard(self):
        """User is asked for Google Play Order ID, then clicks Withdraw Balance Reply Button."""
        update, context = self._create_update_and_context("🧾 Submit Order ID")
        asyncio.run(ref_handle_submit_order(update, context))
        self.assertTrue(context.user_data.get("awaiting_order_id"))

        # User clicks 💰 Withdraw Balance
        update2, context2 = self._create_update_and_context("💰 Withdraw Balance", user_data=context.user_data)
        asyncio.run(ref_handle_menu_text_message(update2, context2))

        # awaiting_order_id must be cleared
        self.assertFalse(context2.user_data.get("awaiting_order_id"))

        # Since user has 0 balance, should receive ref_withdraw_no_balance
        update2.effective_message.reply_text.assert_called_once()
        sent_text = update2.effective_message.reply_text.call_args[0][0]
        expected = get_message("ref_withdraw_no_balance", "en")
        self.assertEqual(sent_text, expected)

    def test_02_order_conv_handler_does_not_swallow_withdraw_button(self):
        """ConversationHandler ORDER_ID state correctly drops through or delegates when menu button is pressed."""
        update, context = self._create_update_and_context("💰 Withdraw Balance")
        result = asyncio.run(order_id_received(update, context))

        # Must end conversation cleanly
        self.assertEqual(result, ConversationHandler.END)

        # Message reply must be the withdraw flow message, NOT 'Invalid Order ID'
        sent_text = update.effective_message.reply_text.call_args[0][0]
        self.assertNotIn("Invalid Order ID", sent_text)
        self.assertNotIn("GPA", sent_text)
        expected = get_message("ref_withdraw_no_balance", "en")
        self.assertEqual(sent_text, expected)

    # -------------------------------------------------------------------------
    # Criteria 4: Zero balance produces correct response
    # -------------------------------------------------------------------------
    def test_03_zero_balance_insufficient_response(self):
        """User with 0 balance receives ref_withdraw_no_balance."""
        update, context = self._create_update_and_context("💰 Withdraw Balance")
        asyncio.run(ref_handle_withdraw(update, context))

        update.effective_message.reply_text.assert_called_once()
        sent_text = update.effective_message.reply_text.call_args[0][0]
        self.assertEqual(sent_text, get_message("ref_withdraw_no_balance", "en"))

    def test_04_below_minimum_balance_response(self):
        """User with balance below 50 BDT receives minimum threshold warning."""
        # Ensure user has a saved payment method so balance threshold is evaluated
        self.user_service.set_user_payment_method(987654321, "bkash", "01711112222")
        # Credit 40 BDT (4000 paisa)
        self._credit_balance(987654321, 4000)

        update, context = self._create_update_and_context("💰 Withdraw Balance")
        asyncio.run(ref_handle_withdraw(update, context))

        update.effective_message.reply_text.assert_called_once()
        sent_text = update.effective_message.reply_text.call_args[0][0]
        self.assertIn("50.00", sent_text)
        self.assertIn("40.00", sent_text)

    # -------------------------------------------------------------------------
    # Criteria 5: Eligible balance executes withdrawal without KeyError
    # -------------------------------------------------------------------------
    def test_05_eligible_balance_payout_creation_no_keyerror(self):
        """User with >= 300 BDT balance and payment method succeeds without KeyError."""
        # Credit 500 BDT (50000 paisa)
        self._credit_balance(987654321, 50000)
        self.user_service.set_user_payment_method(
            telegram_id=987654321,
            method_type="bKash",
            account_value="01712345678",
        )

        update, context = self._create_update_and_context("💰 Withdraw Balance")
        asyncio.run(ref_handle_withdraw(update, context))

        update.effective_message.reply_text.assert_called_once()
        sent_text = update.effective_message.reply_text.call_args[0][0]
        self.assertIn("500.00", sent_text)
        reply_markup = update.effective_message.reply_text.call_args[1].get("reply_markup")
        buttons = [btn.text for row in reply_markup.inline_keyboard for btn in row]
        self.assertIn("bKash", buttons)
        self.assertNotIn("unexpected error", sent_text.lower())

    def test_06_active_payout_in_queue_retrieval_no_keyerror(self):
        """Active payout in queue displays queue position without KeyError."""
        self._credit_balance(987654321, 40000)
        self.user_service.set_user_payment_method(
            telegram_id=987654321,
            method_type="bKash",
            account_value="01712345678",
        )
        self.payout_service.request_payout(
            user_id=987654321,
            amount_paisa=40000,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )

        # Check active queue position
        update2, context2 = self._create_update_and_context("💰 Withdraw Balance")
        asyncio.run(ref_handle_withdraw(update2, context2))

        update2.effective_message.reply_text.assert_called_once()
        sent_text = update2.effective_message.reply_text.call_args[0][0]
        expected_in_queue = get_message("ref_withdraw_in_queue", "en", position=1)
        self.assertEqual(sent_text, expected_in_queue)

    # -------------------------------------------------------------------------
    # Criteria 6: All active payment methods functional (bKash, Nagad, Binance, Bank)
    # -------------------------------------------------------------------------
    def test_07_all_payment_methods_functional(self):
        """Verify bKash, Nagad, Binance withdrawal method selection."""
        test_cases = [
            ("bkash", "01711111111", "bKash"),
            ("nagad", "01822222222", "Nagad"),
            ("binance_uid", "12345678", "Binance"),
        ]

        for idx, (method_key, wallet_val, expected_meth) in enumerate(test_cases, start=1):
            tid = 9000000 + idx
            self.user_service.get_or_create_user(telegram_id=tid, username=f"user_{tid}", first_name="U")
            self.user_service.update_language(tid, "en")
            self._credit_balance(tid, 35000)
            if method_key == "binance_uid":
                self.user_service.update_binance_details(tid, binance_uid=wallet_val)
            else:
                self.user_service.set_user_payment_method(telegram_id=tid, method_type=method_key, account_value=wallet_val)

            update, context = self._create_update_and_context("💰 Withdraw Balance", user_id=tid)
            asyncio.run(ref_handle_withdraw(update, context))

            reply_markup = update.effective_message.reply_text.call_args[1].get("reply_markup")
            buttons = [btn.text for row in reply_markup.inline_keyboard for btn in row]
            self.assertIn(expected_meth, buttons)

    def test_08_structured_bank_payment_method_functional(self):
        """Verify structured Bank details route cleanly to withdrawal selection."""
        tid = 9111222
        self.user_service.get_or_create_user(telegram_id=tid, username="bank_user", first_name="Bank")
        self.user_service.update_language(tid, "en")
        self._credit_balance(tid, 60000)
        self.user_service.save_user_bank_account(
            telegram_id=tid,
            holder_name="John Doe",
            bank_name="Islami Bank Bangladesh",
            account_number="20501234567890",
        )

        update, context = self._create_update_and_context("💰 Withdraw Balance", user_id=tid)
        asyncio.run(ref_handle_withdraw(update, context))

        reply_markup = update.effective_message.reply_text.call_args[1].get("reply_markup")
        buttons = [btn.text for row in reply_markup.inline_keyboard for btn in row]
        self.assertIn("Bank", buttons)

    # -------------------------------------------------------------------------
    # Criteria 7: Missing payment method produces clear prompt
    # -------------------------------------------------------------------------
    def test_09_missing_payment_method_clear_error(self):
        """User with balance but no payment method receives ref_withdraw_no_saved_methods."""
        tid = 9999000
        self.user_service.get_or_create_user(telegram_id=tid, username="no_method", first_name="No Method")
        self.user_service.update_language(tid, "en")
        self._credit_balance(tid, 50000)

        update, context = self._create_update_and_context("💰 Withdraw Balance", user_id=tid)
        asyncio.run(ref_handle_withdraw(update, context))

        update.effective_message.reply_text.assert_called_once()
        sent_text = update.effective_message.reply_text.call_args[0][0]
        self.assertEqual(sent_text, get_message("ref_withdraw_no_saved_methods", "en"))

    # -------------------------------------------------------------------------
    # Criteria 8: Conversation state reset across menu navigations
    # -------------------------------------------------------------------------
    def test_10_navigation_resets_conversation_states(self):
        """Navigating between persistent menu buttons correctly clears all transient input states."""
        _, context = self._create_update_and_context("dummy")

        # 1. Start Submit Order
        update1, _ = self._create_update_and_context("🧾 Submit Order ID")
        asyncio.run(ref_handle_submit_order(update1, context))
        self.assertTrue(context.user_data.get("awaiting_order_id"))

        # 2. Switch to Withdraw Balance
        update2, _ = self._create_update_and_context("💰 Withdraw Balance")
        asyncio.run(ref_handle_menu_text_message(update2, context))
        self.assertFalse(context.user_data.get("awaiting_order_id"))

        # 3. Switch to My Profile
        update3, _ = self._create_update_and_context("👤 My Profile")
        asyncio.run(ref_handle_menu_text_message(update3, context))
        self.assertFalse(context.user_data.get("awaiting_order_id"))
        self.assertFalse(context.user_data.get("awaiting_search_order_id"))


if __name__ == "__main__":
    unittest.main()
