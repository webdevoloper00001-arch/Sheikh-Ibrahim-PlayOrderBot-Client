"""
Unit and regression tests for Order ID submission resilience.
Verifies that:
1. `ref_submit_order_pending` renders valid Markdown with backticks around `PENDING_REVIEW`.
2. `_safe_reply_text` automatically falls back to plain text when Telegram raises BadRequest on Markdown parsing.
3. `_safe_edit_message_text` automatically falls back to plain text when Markdown parsing fails.
4. `ref_handle_order_id_input` gracefully handles order submissions without crashing into error_generic.
5. `order_confirmed` safely handles None/partial order dictionaries without TypeError.
"""

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import telegram.error
from app.handlers.user_handlers import (
    ref_handle_order_id_input,
    order_confirmed,
    _safe_reply_text,
    _safe_edit_message_text,
)
from app.localization.messages import get_message
from app.services.order_service import OrderService
from app.services.user_service import UserService


def run_async(coro):
    return asyncio.run(coro)


class TestOrderSubmissionResilience(unittest.TestCase):
    def setUp(self):
        self.user = MagicMock()
        self.user.id = 123456789
        self.user.username = "testuser"
        self.user.first_name = "Test"

    def test_01_pending_review_message_has_no_naked_underscores(self):
        """Verify that PENDING_REVIEW in ref_submit_order_pending is wrapped in code backticks."""
        for lang in ("bn", "en"):
            msg = get_message(
                "ref_submit_order_pending",
                lang,
                order_id="GPA.1234-5678-9012-34567",
                reason="Auto-verification disabled or service unconfigured",
            )
            # PENDING_REVIEW must be enclosed in backticks
            self.assertIn("`PENDING_REVIEW`", msg)
            # Ensure no naked PENDING_REVIEW without backticks
            msg_without_backticks = msg.replace("`PENDING_REVIEW`", "")
            self.assertNotIn("PENDING_REVIEW", msg_without_backticks)

    def test_02_safe_reply_text_success_with_markdown(self):
        """Verify _safe_reply_text succeeds normally when no entity parsing error occurs."""
        mock_msg = AsyncMock()
        mock_msg.reply_text.return_value = "sent"

        res = run_async(
            _safe_reply_text(
                mock_msg,
                "Valid *bold* and `code`",
                reply_markup=None,
                parse_mode="Markdown",
            )
        )
        self.assertEqual(res, "sent")
        mock_msg.reply_text.assert_called_once_with(
            "Valid *bold* and `code`",
            reply_markup=None,
            parse_mode="Markdown",
        )

    def test_03_safe_reply_text_fallback_on_bad_request(self):
        """Verify _safe_reply_text falls back to parse_mode=None when Telegram raises Can't parse entities."""
        mock_msg = AsyncMock()
        # First call with parse_mode raises BadRequest; second call without parse_mode succeeds
        mock_msg.reply_text.side_effect = [
            telegram.error.BadRequest("Can't parse entities: can't find end of the entity starting at byte offset 20"),
            "fallback_sent",
        ]

        res = run_async(
            _safe_reply_text(
                mock_msg,
                "Malformed text with _unclosed underscore",
                reply_markup=None,
                parse_mode="Markdown",
            )
        )
        self.assertEqual(res, "fallback_sent")
        self.assertEqual(mock_msg.reply_text.call_count, 2)
        # Second call must be with parse_mode=None
        mock_msg.reply_text.assert_called_with(
            "Malformed text with _unclosed underscore",
            reply_markup=None,
            parse_mode=None,
        )

    def test_04_safe_edit_message_text_fallback_on_bad_request(self):
        """Verify _safe_edit_message_text falls back to parse_mode=None on entity parsing error."""
        mock_query = AsyncMock()
        mock_query.edit_message_text.side_effect = [
            telegram.error.BadRequest("Can't parse entities: invalid entity"),
            "fallback_edited",
        ]

        res = run_async(
            _safe_edit_message_text(
                mock_query,
                "Malformed edit text _unclosed",
                reply_markup=None,
                parse_mode="Markdown",
            )
        )
        self.assertEqual(res, "fallback_edited")
        self.assertEqual(mock_query.edit_message_text.call_count, 2)
        mock_query.edit_message_text.assert_called_with(
            "Malformed edit text _unclosed",
            reply_markup=None,
            parse_mode=None,
        )

    def test_05_ref_handle_order_id_input_manual_review_queued(self):
        """Verify ref_handle_order_id_input sends pending message cleanly when queued for manual review."""
        mock_update = MagicMock()
        mock_update.effective_user = self.user
        mock_message = AsyncMock()
        mock_message.text = "GPA.1234-5678-9012-34567"
        mock_update.effective_message = mock_message

        mock_us = MagicMock()
        mock_us.get_or_create_user.return_value = {"id": self.user.id, "telegram_id": self.user.id}

        mock_os = MagicMock()
        mock_os.submit_order_by_id.return_value = (
            True,
            "MANUAL_REVIEW_QUEUED",
            {
                "order_code": "ORD-12345678",
                "order_id_normalized": "GPA.1234-5678-9012-34567",
                "review_note": "Auto-verification disabled or service unconfigured",
            },
        )

        ctx = MagicMock()
        ctx.bot_data = {
            "user_service": mock_us,
            "order_service": mock_os,
        }
        ctx.user_data = {"awaiting_order_id": True, "lang": "en"}

        run_async(ref_handle_order_id_input(mock_update, ctx))

        self.assertFalse(ctx.user_data["awaiting_order_id"])
        mock_message.reply_text.assert_called_once()
        sent_text = mock_message.reply_text.call_args[0][0]
        self.assertIn("GPA.1234-5678-9012-34567", sent_text)
        self.assertIn("`PENDING_REVIEW`", sent_text)

    def test_06_ref_handle_order_id_input_recovers_if_telegram_fails_markdown(self):
        """Verify ref_handle_order_id_input falls back cleanly if Telegram rejects markdown."""
        mock_update = MagicMock()
        mock_update.effective_user = self.user
        mock_message = AsyncMock()
        mock_message.text = "GPA.1234-5678-9012-34567"
        mock_message.reply_text.side_effect = [
            telegram.error.BadRequest("Can't parse entities: error"),
            "plain_text_success",
        ]
        mock_update.effective_message = mock_message

        mock_us = MagicMock()
        mock_us.get_or_create_user.return_value = {"id": self.user.id, "telegram_id": self.user.id}

        mock_os = MagicMock()
        mock_os.submit_order_by_id.return_value = (
            True,
            "MANUAL_REVIEW_QUEUED",
            {
                "order_code": "ORD-12345678",
                "order_id_normalized": "GPA.1234-5678-9012-34567",
                "review_note": "Service account unconfigured_note_test",
            },
        )

        ctx = MagicMock()
        ctx.bot_data = {
            "user_service": mock_us,
            "order_service": mock_os,
        }
        ctx.user_data = {"awaiting_order_id": True, "lang": "en"}

        run_async(ref_handle_order_id_input(mock_update, ctx))

        self.assertEqual(mock_message.reply_text.call_count, 2)
        # Second attempt sent with parse_mode=None
        self.assertIsNone(mock_message.reply_text.call_args[1].get("parse_mode"))

    def test_07_order_confirmed_handles_none_order_row_safely(self):
        """Verify order_confirmed does not raise TypeError if order_row is None."""
        mock_update = MagicMock()
        mock_update.effective_user = self.user
        mock_query = AsyncMock()
        mock_update.callback_query = mock_query

        mock_us = MagicMock()
        mock_us.get_or_create_user.return_value = {"id": self.user.id}

        mock_os = MagicMock()
        mock_os.submit_order_by_id.return_value = (
            False,
            "PERSISTENCE_ERROR: Firestore write failed",
            None,  # order_row is None
        )

        mock_ss = MagicMock()
        mock_ss.get_int.return_value = 6000

        ctx = MagicMock()
        ctx.bot_data = {
            "user_service": mock_us,
            "order_service": mock_os,
            "settings_service": mock_ss,
            "config": MagicMock(google_play_auto_verify=True),
        }
        ctx.user_data = {"order_id_norm": "GPA.1234-5678-9012-34567", "lang": "en"}

        # Should complete without raising TypeError: 'NoneType' object is not subscriptable
        res = run_async(order_confirmed(mock_update, ctx))
        self.assertEqual(res, -1)  # ConversationHandler.END


if __name__ == "__main__":
    unittest.main()
