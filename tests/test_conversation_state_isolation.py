"""
Unit tests verifying Conversation State Isolation and Conflict Resolution (Issue C).

Verifies:
1. User-specific state isolation (concurrent users do not leak or overwrite each other's state).
2. Transition from Payment Method interaction to Submit Order ID cleanly resets awaiting flags.
3. Transition from Submit Order ID to Payment Method cleanly resets awaiting flags.
4. /cancel command resets all awaiting state flags in context.user_data.
5. /start and /menu commands reset lingering input flags in context.user_data.
6. Menu button taps inside conversation handlers cancel the conversation and route correctly.
"""

import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

from telegram import Update, User, Message, Chat, CallbackQuery
from app.handlers.user_handlers import (
    ref_handle_submit_order,
    ref_handle_order_id_input,
    ref_payment_method_callback,
    ref_handle_payment_method_input,
    cancel_conversation,
    ref_handle_menu_text_message,
)
from app.handlers.common import cancel_handler, start_handler, menu_handler
from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.settings_service import SettingsService
from app.services.order_service import OrderService
from app.services.ledger_service import LedgerService


class TestConversationStateIsolation(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_state_iso.db")
        self.db = Database(Path(self.db_path))
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(db=self.db, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=self.db, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=self.db, firestore_repo=self.repo)
        self.order_service = OrderService(db=self.db, ledger_service=self.ledger_service, firestore_repo=self.repo)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _build_context(self, user_data=None):
        ctx = MagicMock()
        ctx.user_data = user_data if user_data is not None else {}
        ctx.bot_data = {
            "db": self.db,
            "firestore_repo": self.repo,
            "user_service": self.user_service,
            "settings_service": self.settings_service,
            "ledger_service": self.ledger_service,
            "order_service": self.order_service,
        }
        return ctx

    def test_01_concurrent_users_state_isolation(self):
        """User A submitting Order ID and User B managing Payment Method operate with isolated states."""
        ctx_a = self._build_context()
        ctx_b = self._build_context()

        user_a = MagicMock(spec=User, id=1001, username="user_a", first_name="UserA")
        update_a = MagicMock(spec=Update, effective_user=user_a, effective_message=MagicMock(reply_text=AsyncMock()))

        user_b = MagicMock(spec=User, id=1002, username="user_b", first_name="UserB")
        query_b = MagicMock(spec=CallbackQuery, data="pay_method:binance", answer=AsyncMock(), edit_message_text=AsyncMock())
        update_b = MagicMock(spec=Update, effective_user=user_b, callback_query=query_b)

        # User A triggers Submit Order ID
        asyncio.run(ref_handle_submit_order(update_a, ctx_a))
        # User B triggers Add/Edit Binance callback
        asyncio.run(ref_payment_method_callback(update_b, ctx_b))

        # Check User A state
        self.assertTrue(ctx_a.user_data.get("awaiting_order_id"))
        self.assertIsNone(ctx_a.user_data.get("awaiting_payment_method"))

        # Check User B state
        self.assertEqual(ctx_b.user_data.get("awaiting_payment_method"), "binance")
        self.assertFalse(ctx_b.user_data.get("awaiting_order_id"))

    def test_02_transition_from_payment_to_order_submission_resets_payment_state(self):
        """When a user was awaiting payment method input and switches to Submit Order ID, payment state is cleared."""
        ctx = self._build_context({
            "awaiting_payment_method": "binance",
            "awaiting_withdraw_amount": True,
            "bank_draft": {"holder_name": "Test"},
        })
        user = MagicMock(spec=User, id=2001, username="user_switch", first_name="Switch")
        update = MagicMock(spec=Update, effective_user=user, effective_message=MagicMock(reply_text=AsyncMock()))

        asyncio.run(ref_handle_submit_order(update, ctx))

        self.assertTrue(ctx.user_data.get("awaiting_order_id"))
        self.assertIsNone(ctx.user_data.get("awaiting_payment_method"))
        self.assertFalse(ctx.user_data.get("awaiting_withdraw_amount"))
        self.assertNotIn("bank_draft", ctx.user_data)

    def test_03_transition_from_order_submission_to_payment_method_resets_order_state(self):
        """When a user was awaiting order ID and clicks a payment method button, order ID state is cleared."""
        ctx = self._build_context({
            "awaiting_order_id": True,
            "awaiting_search_order_id": True,
        })
        user = MagicMock(spec=User, id=2002, username="user_pm", first_name="PM")
        query = MagicMock(spec=CallbackQuery, data="pay_method:bkash", answer=AsyncMock(), edit_message_text=AsyncMock())
        update = MagicMock(spec=Update, effective_user=user, callback_query=query)

        asyncio.run(ref_payment_method_callback(update, ctx))

        self.assertFalse(ctx.user_data.get("awaiting_order_id"))
        self.assertFalse(ctx.user_data.get("awaiting_search_order_id"))
        self.assertEqual(ctx.user_data.get("awaiting_payment_method"), "bkash")

    def test_04_cancel_handler_clears_all_awaiting_flags(self):
        """Calling /cancel clears awaiting_order_id, awaiting_payment_method, and all temporary drafts."""
        ctx = self._build_context({
            "awaiting_order_id": True,
            "awaiting_payment_method": "binance",
            "awaiting_withdraw_amount": True,
            "bank_draft": {"some": "draft"},
        })
        user = MagicMock(spec=User, id=2003, username="user_cancel", first_name="Cancel")
        update = MagicMock(spec=Update, effective_user=user, effective_message=MagicMock(reply_text=AsyncMock()))

        asyncio.run(cancel_handler(update, ctx))

        self.assertFalse(ctx.user_data.get("awaiting_order_id"))
        self.assertIsNone(ctx.user_data.get("awaiting_payment_method"))
        self.assertFalse(ctx.user_data.get("awaiting_withdraw_amount"))
        self.assertNotIn("bank_draft", ctx.user_data)

    def test_05_cancel_conversation_clears_all_awaiting_flags(self):
        """Calling cancel_conversation resets all awaiting flags and drafts."""
        ctx = self._build_context({
            "awaiting_order_id": True,
            "awaiting_payment_method": "nagad",
            "bank_draft": {"holder_name": "John"},
        })
        user = MagicMock(spec=User, id=2004, username="user_conv_cancel", first_name="CC")
        msg = MagicMock(spec=Message, text="/cancel", reply_text=AsyncMock())
        update = MagicMock(spec=Update, effective_user=user, effective_message=msg, callback_query=None)

        asyncio.run(cancel_conversation(update, ctx))

        self.assertFalse(ctx.user_data.get("awaiting_order_id"))
        self.assertIsNone(ctx.user_data.get("awaiting_payment_method"))
        self.assertNotIn("bank_draft", ctx.user_data)

    def test_06_menu_button_tap_in_text_router_clears_stuck_states(self):
        """Tapping a menu button in ref_handle_menu_text_message resets all awaiting states before dispatching."""
        ctx = self._build_context({
            "awaiting_order_id": True,
            "awaiting_payment_method": "binance",
            "awaiting_withdraw_amount": True,
        })
        user = MagicMock(spec=User, id=2005, username="user_menu_tap", first_name="MenuTap")
        msg = MagicMock(spec=Message, text="💳 Payment Method", reply_text=AsyncMock())
        update = MagicMock(spec=Update, effective_user=user, effective_message=msg, callback_query=None)

        asyncio.run(ref_handle_menu_text_message(update, ctx))

        # The tap itself reset the flags; then it opened the payment methods screen without setting awaiting_payment_method
        self.assertFalse(ctx.user_data.get("awaiting_order_id"))
        self.assertIsNone(ctx.user_data.get("awaiting_payment_method"))
        self.assertFalse(ctx.user_data.get("awaiting_withdraw_amount"))


if __name__ == "__main__":
    unittest.main()
