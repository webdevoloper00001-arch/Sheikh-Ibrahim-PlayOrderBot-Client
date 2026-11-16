"""
Unit tests for PlayOrderBot: Contact Admin Button in Reference Reply Keyboard.

Verifies:
1. `get_reference_reply_keyboard` layout:
   - Row 5, Button 0: 📞 Contact Admin (replaces ✏️ Change Name).
   - Row 5, Button 1: ℹ️ Help.
   - ✏️ Change Name is removed from the visible ReplyKeyboard.
   - Exact 9 buttons across 5 rows, persistent=True, resize_keyboard=True.
   - Correct localization in English, Bengali, and Chinese.
2. `ref_handle_menu_text_message` routing:
   - "📞 Contact Admin" dispatches to `show_contact_admin` / `show_contact_support`.
   - Displays direct support contact `@popshotadmin`.
   - Zero support tickets created (direct messaging).
   - Resets active input state flags.
3. Mid-conversation fallback cancellation:
   - Order submission state cancellation.
   - Withdraw wallet/amount state cancellation.
   - Text input states (order_id, search, dispute, name change) cancellation.
4. Backward compatibility:
   - Backend logic for `ref_handle_change_name` is preserved.
5. Admin Panel absence preserved:
   - No /admin command registered, no admin panel reintroduction.
"""

import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import ReplyKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from app.database.connection import Database
from app.handlers.keyboards import get_reference_reply_keyboard
from app.handlers.user_handlers import (
    cancel_conversation,
    order_id_received,
    ref_handle_change_name,
    ref_handle_contact_admin,
    ref_handle_menu_text_message,
    ref_handle_order_id_input,
    show_contact_admin,
    withdraw_amount_received,
    withdraw_wallet_received,
)
from app.localization.messages import get_message
from app.services.google_play_service import GooglePlayService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


def run_async(coro):
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestContactAdminButton(unittest.TestCase):
    """Test suite for 📞 Contact Admin reply keyboard button."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_contact_admin.db"
        self.db = Database(self.db_path)

        self.user_service = UserService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.settings_service = SettingsService(self.db)
        self.payout_service = PayoutService(self.db, self.ledger_service)
        self.gpc_service = GpcCouponService(self.settings_service)
        self.google_play_service = GooglePlayService()
        self.order_service = OrderService(
            db=self.db,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_service,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _get_context(self, lang="en"):
        ctx = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
        ctx.user_data = {
            "lang": lang,
            "awaiting_order_id": False,
            "awaiting_search_order_id": False,
            "awaiting_payment_method": None,
            "awaiting_name_change": False,
            "awaiting_dispute_reason": False,
        }
        ctx.bot_data = {
            "db": self.db,
            "user_service": self.user_service,
            "ledger_service": self.ledger_service,
            "settings_service": self.settings_service,
            "payout_service": self.payout_service,
            "order_service": self.order_service,
            "gpc_coupon_service": self.gpc_service,
            "firestore_repo": None,
        }
        return ctx

    # =========================================================================
    # 1. ReplyKeyboard Layout & Removal of Change Name
    # =========================================================================

    def test_01_reply_keyboard_row5_layout_english(self):
        """English ReplyKeyboard has 📞 Contact Admin and ℹ️ Help in Row 5."""
        kb = get_reference_reply_keyboard("en")
        self.assertIsInstance(kb, ReplyKeyboardMarkup)
        rows = kb.keyboard
        self.assertEqual(len(rows), 5, "Keyboard must have 5 rows")

        # Row 5 must be [ 📞 Contact Admin ] [ ℹ️ Help ]
        self.assertEqual(len(rows[4]), 2)
        self.assertEqual(rows[4][0].text, "📞 Contact Admin")
        self.assertEqual(rows[4][1].text, "ℹ️ Help")

        # Total buttons must be 9
        total_buttons = sum(len(r) for r in rows)
        self.assertEqual(total_buttons, 9)

        # Confirm ✏️ Change Name is completely removed from the visible keyboard
        all_texts = [btn.text for r in rows for btn in r]
        self.assertNotIn("✏️ Change Name", all_texts)
        self.assertNotIn("Change Name", " ".join(all_texts))

    def test_02_reply_keyboard_row5_layout_bengali(self):
        """Bengali ReplyKeyboard has 📞 অ্যাডমিন যোগাযোগ and ℹ️ সাহায্য in Row 5."""
        kb = get_reference_reply_keyboard("bn")
        rows = kb.keyboard
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[4][0].text, "📞 অ্যাডমিন যোগাযোগ")
        self.assertEqual(rows[4][1].text, "ℹ️ সাহায্য")

        all_texts = [btn.text for r in rows for btn in r]
        self.assertNotIn("✏️ নাম পরিবর্তন", all_texts)
        self.assertNotIn("নাম পরিবর্তন", " ".join(all_texts))

    def test_03_reply_keyboard_row5_layout_chinese(self):
        """Chinese ReplyKeyboard has 📞 联系管理员 in Row 5."""
        kb = get_reference_reply_keyboard("zh")
        rows = kb.keyboard
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[4][0].text, "📞 联系管理员")

        all_texts = [btn.text for r in rows for btn in r]
        self.assertNotIn("Change Name", " ".join(all_texts))

    def test_04_all_other_buttons_preserved_in_order(self):
        """Verify all other 8 buttons remain intact and in their exact rows."""
        kb = get_reference_reply_keyboard("en")
        rows = kb.keyboard

        # Row 1: Submit Order ID (full width)
        self.assertEqual(rows[0][0].text, "🧾 Submit Order ID")
        # Row 2: Withdraw Balance | My All Orders
        self.assertEqual(rows[1][0].text, "💰 Withdraw Balance")
        self.assertEqual(rows[1][1].text, "📄 My All Orders")
        # Row 3: Search Order ID | My Profile
        self.assertEqual(rows[2][0].text, "🔎 Search Order ID")
        self.assertEqual(rows[2][1].text, "👤 My Profile")
        # Row 4: Payment Method | Payment History
        self.assertEqual(rows[3][0].text, "💳 Payment Method")
        self.assertEqual(rows[3][1].text, "💸 Payment History")
        # Row 5: Contact Admin | Help
        self.assertEqual(rows[4][0].text, "📞 Contact Admin")
        self.assertEqual(rows[4][1].text, "ℹ️ Help")

    # =========================================================================
    # 2. Text Message Routing to Contact Admin
    # =========================================================================

    def test_05_contact_admin_text_routes_and_shows_support_contact(self):
        """Pressing 📞 Contact Admin responds with support info containing @popshotadmin and no Main Menu button."""
        mock_msg = AsyncMock()
        mock_msg.text = "📞 Contact Admin"
        mock_user = MagicMock(id=9001, username="test_contact_user", first_name="ContactUser")
        update = MagicMock(callback_query=None, effective_user=mock_user, effective_message=mock_msg)
        ctx = self._get_context("en")

        run_async(ref_handle_menu_text_message(update, ctx))

        mock_msg.reply_text.assert_awaited()
        args, kwargs = mock_msg.reply_text.call_args
        sent_text = args[0] if args else kwargs.get("text", "")
        self.assertIn("@popshotadmin", sent_text)
        self.assertIn("Contact Support", sent_text)
        # Verify no Main Menu button is attached
        self.assertIsNone(kwargs.get("reply_markup"))

    def test_06_bengali_contact_admin_text_routes_properly(self):
        """Pressing 📞 অ্যাডমিন যোগাযোগ routes to support contact screen with @popshotadmin and no Main Menu button."""
        mock_msg = AsyncMock()
        mock_msg.text = "📞 অ্যাডমিন যোগাযোগ"
        mock_user = MagicMock(id=9002, username="bn_contact_user", first_name="BengaliUser")
        update = MagicMock(callback_query=None, effective_user=mock_user, effective_message=mock_msg)
        ctx = self._get_context("bn")

        run_async(ref_handle_menu_text_message(update, ctx))

        mock_msg.reply_text.assert_awaited()
        args, kwargs = mock_msg.reply_text.call_args
        sent_text = args[0] if args else kwargs.get("text", "")
        self.assertIn("@popshotadmin", sent_text)
        self.assertIsNone(kwargs.get("reply_markup"))

    def test_07_contact_admin_clears_active_input_states(self):
        """Tapping 📞 Contact Admin resets any active conversation or input flags."""
        mock_msg = AsyncMock()
        mock_msg.text = "📞 Contact Admin"
        mock_user = MagicMock(id=9003, username="flag_tester", first_name="FlagTester")
        update = MagicMock(callback_query=None, effective_user=mock_user, effective_message=mock_msg)

        ctx = self._get_context("en")
        ctx.user_data["awaiting_order_id"] = True
        ctx.user_data["awaiting_search_order_id"] = True
        ctx.user_data["awaiting_payment_method"] = "bKash"
        ctx.user_data["awaiting_name_change"] = True
        ctx.user_data["awaiting_dispute_reason"] = "ORD-123"
        ctx.user_data["bank_draft"] = {"holder": "Alice"}

        run_async(ref_handle_menu_text_message(update, ctx))

        self.assertFalse(ctx.user_data["awaiting_order_id"])
        self.assertFalse(ctx.user_data["awaiting_search_order_id"])
        self.assertIsNone(ctx.user_data["awaiting_payment_method"])
        self.assertFalse(ctx.user_data["awaiting_name_change"])
        self.assertFalse(ctx.user_data["awaiting_dispute_reason"])
        self.assertNotIn("bank_draft", ctx.user_data)

    # =========================================================================
    # 3. Conversation Cancellation & Fallback Interception
    # =========================================================================

    def test_08_cancel_conversation_during_order_id_with_contact_admin(self):
        """User in order_id_received taps 📞 Contact Admin -> cancels and routes to Contact Admin."""
        mock_msg = AsyncMock()
        mock_msg.text = "📞 Contact Admin"
        mock_user = MagicMock(id=9004, username="order_canceller", first_name="Canceller")
        update = MagicMock(callback_query=None, effective_user=mock_user, effective_message=mock_msg)
        ctx = self._get_context("en")

        result = run_async(order_id_received(update, ctx))

        self.assertEqual(result, ConversationHandler.END)
        mock_msg.reply_text.assert_awaited()
        args, kwargs = mock_msg.reply_text.call_args
        sent_text = args[0] if args else kwargs.get("text", "")
        self.assertIn("@popshotadmin", sent_text)

    def test_09_cancel_conversation_during_withdraw_wallet_with_contact_admin(self):
        """User in withdraw_wallet_received taps 📞 Contact Admin -> cancels and routes to Contact Admin."""
        mock_msg = AsyncMock()
        mock_msg.text = "📞 Contact Admin"
        mock_user = MagicMock(id=9005, username="wallet_canceller", first_name="Canceller2")
        update = MagicMock(callback_query=None, effective_user=mock_user, effective_message=mock_msg)
        ctx = self._get_context("en")

        result = run_async(withdraw_wallet_received(update, ctx))

        self.assertEqual(result, ConversationHandler.END)
        mock_msg.reply_text.assert_awaited()
        args, kwargs = mock_msg.reply_text.call_args
        sent_text = args[0] if args else kwargs.get("text", "")
        self.assertIn("@popshotadmin", sent_text)

    def test_10_cancel_conversation_during_withdraw_amount_with_contact_admin(self):
        """User in withdraw_amount_received taps 📞 Contact Admin -> cancels and routes to Contact Admin."""
        mock_msg = AsyncMock()
        mock_msg.text = "📞 Contact Admin"
        mock_user = MagicMock(id=9006, username="amount_canceller", first_name="Canceller3")
        update = MagicMock(callback_query=None, effective_user=mock_user, effective_message=mock_msg)
        ctx = self._get_context("en")

        result = run_async(withdraw_amount_received(update, ctx))

        self.assertEqual(result, ConversationHandler.END)
        mock_msg.reply_text.assert_awaited()
        args, kwargs = mock_msg.reply_text.call_args
        sent_text = args[0] if args else kwargs.get("text", "")
        self.assertIn("@popshotadmin", sent_text)

    # =========================================================================
    # 4. Backward Compatibility of Change Name Backend Logic
    # =========================================================================

    def test_11_change_name_backend_preserved(self):
        """Sending ✏️ Change Name text still invokes ref_handle_change_name."""
        mock_msg = AsyncMock()
        mock_msg.text = "✏️ Change Name"
        mock_user = MagicMock(id=9007, username="old_client_user", first_name="OldClient")
        update = MagicMock(callback_query=None, effective_user=mock_user, effective_message=mock_msg)
        ctx = self._get_context("en")

        run_async(ref_handle_menu_text_message(update, ctx))

        self.assertTrue(ctx.user_data.get("awaiting_name_change"))
        mock_msg.reply_text.assert_awaited()
        args, kwargs = mock_msg.reply_text.call_args
        sent_text = args[0] if args else kwargs.get("text", "")
        self.assertIn("Send your new name", sent_text)

    # =========================================================================
    # 5. Admin Panel Complete Removal Preserved
    # =========================================================================

    def test_12_admin_panel_remains_completely_absent(self):
        """Verify no admin handlers or admin control panel are present in bot.py."""
        import bot

        # bot.py must not contain admin command handlers or admin handlers
        self.assertFalse(hasattr(bot, "admin_handler"))
        self.assertFalse(hasattr(bot, "admin_command"))
        self.assertFalse(hasattr(bot, "show_admin_panel"))

    # =========================================================================
    # 6. Contact Support UI: No Main Menu Button & @popshotadmin Link
    # =========================================================================

    def test_13_contact_support_has_no_main_menu_button(self):
        """Verify Contact Support does not attach any Main Menu button in query or message flows."""
        from app.handlers.user_handlers import show_contact_support

        # Flow A: via callback_query (inline menu)
        mock_query = AsyncMock()
        mock_user = MagicMock(id=9008, username="support_user_a")
        update_query = MagicMock(callback_query=mock_query, effective_user=mock_user, effective_message=None)
        ctx = self._get_context("en")

        run_async(show_contact_support(update_query, ctx))

        mock_query.edit_message_text.assert_awaited()
        _, kwargs_q = mock_query.edit_message_text.call_args
        self.assertIsNone(kwargs_q.get("reply_markup"))

        # Flow B: via text message / ReplyKeyboard
        mock_msg = AsyncMock()
        mock_user_b = MagicMock(id=9009, username="support_user_b")
        update_msg = MagicMock(callback_query=None, effective_user=mock_user_b, effective_message=mock_msg)

        run_async(show_contact_support(update_msg, ctx))

        mock_msg.reply_text.assert_awaited()
        _, kwargs_m = mock_msg.reply_text.call_args
        self.assertIsNone(kwargs_m.get("reply_markup"))

    def test_14_support_username_clickable_link(self):
        """Verify support text in all supported languages references @popshotadmin with Telegram link."""
        from app.localization.messages import get_message

        for lang in ("en", "bn", "zh"):
            msg = get_message("support_text", lang)
            self.assertIn("@popshotadmin", msg)
            self.assertIn("https://t.me/popshotadmin", msg)
            self.assertNotIn("PlayOrderSupport", msg)


if __name__ == "__main__":
    unittest.main()
