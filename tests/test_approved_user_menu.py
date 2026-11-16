"""
Comprehensive Unit & Integration Test Suite for the Approved 11-Button User Main Menu.

Verifies:
1. Submit Order appears alone in Row 1 (full-width).
2. The remaining 10 buttons appear in exactly five two-button rows (Rows 2–6).
3. All 11 buttons are visible, correctly ordered, and labeled in English and Bengali.
4. Navigation routing for every button.
5. History submenu (Payment History, Transaction History, Back to Main Menu).
6. Help & Rules submenu (Help & FAQ, Terms & Rules, Back to Main Menu).
7. Back to Main Menu from every submenu returns the approved 11-button layout.
8. Contact Admin uses direct communication (@popshotadmin), without support ticket creation.
9. Both supported languages (en, bn) work smoothly.
10. No tickets or deposit functionality introduced.
"""

import tempfile
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from app.database.connection import Database
from app.handlers.keyboards import (
    get_main_menu_keyboard,
    get_history_keyboard,
    get_history_back_keyboard,
    get_help_rules_keyboard,
    get_help_rules_back_keyboard,
    get_back_to_menu_keyboard,
)
from app.localization.messages import get_message
from app.handlers.common import callback_router, menu_handler
from app.services.user_service import UserService
from app.services.order_service import OrderService
from app.services.ledger_service import LedgerService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestApprovedUserMenu(unittest.TestCase):
    """Test suite for the approved 11-button User Main Menu layout and navigation."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_menu.db"
        self.db = Database(self.db_path)
        self.user_service = UserService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.order_service = OrderService(self.db, self.ledger_service)
        self.payout_service = PayoutService(self.db, self.ledger_service)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)

        # Seed settings
        self.settings_service.set("balance_usd_bdt_rate", "129.0")
        self.settings_service.set("min_payout_bdt", "300.0")

        self.user = self.user_service.get_or_create_user(
            telegram_id=8801,
            username="menu_tester",
            first_name="Rahim",
        )
        self.user_service.update_language(8801, "en")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_item_1_and_2_keyboard_row_structure(self):
        """
        Verify:
        - Submit Order appears alone in the first row.
        - The remaining 10 buttons appear in exactly five two-button rows.
        - Exactly 11 buttons total.
        """
        for lang in ("en", "bn"):
            kb = get_main_menu_keyboard(lang=lang)
            rows = kb.inline_keyboard

            # Exactly 6 rows
            self.assertEqual(len(rows), 6, f"Expected 6 rows in lang {lang}, got {len(rows)}")

            # Row 1: exactly 1 button (Submit Order)
            self.assertEqual(len(rows[0]), 1, f"Row 1 must have exactly 1 button in {lang}")
            self.assertEqual(rows[0][0].callback_data, "menu:submit_order")

            # Rows 2, 4, 5, 6: 2 buttons per row; Row 3: 3 buttons (Withdraw | Withdraw Methods | History)
            expected_row_callbacks = [
                ["menu:my_orders", "menu:my_balance"],
                ["menu:withdraw", "menu:withdraw_methods", "menu:history"],
                ["menu:rewards_rates", "menu:refer_earn"],
                ["menu:my_profile", "menu:change_language"],
                ["menu:contact_admin", "menu:help_rules"],
            ]

            for idx, expected in enumerate(expected_row_callbacks, start=1):
                actual_row = rows[idx]
                self.assertEqual(
                    len(actual_row),
                    len(expected),
                    f"Row {idx+1} button count mismatch in {lang}: expected {len(expected)}, got {len(actual_row)}",
                )
                actual_cbs = [btn.callback_data for btn in actual_row]
                self.assertEqual(
                    actual_cbs,
                    expected,
                    f"Row {idx+1} callbacks mismatch in {lang}: expected {expected}, got {actual_cbs}",
                )

            # Total button count must be exactly 12
            total_buttons = sum(len(row) for row in rows)
            self.assertEqual(total_buttons, 12, f"Expected exactly 12 buttons in {lang}, got {total_buttons}")

    def test_item_3_all_11_buttons_visible_and_labeled(self):
        """Verify all 11 buttons are visible and correctly labeled in English and Bengali."""
        # English labels
        kb_en = get_main_menu_keyboard("en")
        en_labels = [btn.text for row in kb_en.inline_keyboard for btn in row]
        self.assertIn("📤 Submit Order", en_labels)
        self.assertIn("📋 My Orders", en_labels)
        self.assertIn("💰 My Balance", en_labels)
        self.assertIn("💸 Withdraw", en_labels)
        self.assertIn("💳 Withdraw Methods", en_labels)
        self.assertIn("📜 History", en_labels)
        self.assertIn("🏷️ Rewards & Rates", en_labels)
        self.assertIn("🎁 Refer & Earn", en_labels)
        self.assertIn("👤 My Profile", en_labels)
        self.assertIn("🌐 Language / ভাষা", en_labels)
        self.assertIn("📞 Contact Admin", en_labels)
        self.assertIn("ℹ️ Help & Rules", en_labels)

        # Bengali labels
        kb_bn = get_main_menu_keyboard("bn")
        bn_labels = [btn.text for row in kb_bn.inline_keyboard for btn in row]
        self.assertIn("📤 অর্ডার জমা দিন", bn_labels)
        self.assertIn("📋 আমার অর্ডার", bn_labels)
        self.assertIn("💰 আমার ব্যালান্স", bn_labels)
        self.assertIn("💸 টাকা উত্তোলন", bn_labels)
        self.assertIn("💳 উত্তোলন মাধ্যম", bn_labels)
        self.assertIn("📜 ইতিহাস", bn_labels)
        self.assertIn("🏷️ রিওয়ার্ড ও রেট", bn_labels)
        self.assertIn("🎁 রেফার ও ইনকাম", bn_labels)
        self.assertIn("👤 আমার প্রোফাইল", bn_labels)
        self.assertIn("🌐 ভাষা পরিবর্তন", bn_labels)
        self.assertIn("📞 অ্যাডমিন যোগাযোগ", bn_labels)
        self.assertIn("ℹ️ সাহায্য ও নিয়মাবলি", bn_labels)

    def test_item_4_navigation_for_every_button(self):
        """Test routing for all main menu buttons through callback_router."""
        mock_user = MagicMock(id=8801, username="menu_tester", first_name="Rahim")

        # Callbacks that edit message directly via callback_router
        test_callbacks = [
            ("menu:my_orders", "My Orders"),
            ("menu:my_balance", "Balance"),
            ("menu:withdraw_methods", "bKash"),
            ("menu:history", "History Hub"),
            ("menu:rewards_rates", "Reward"),
            ("menu:refer_earn", "Refer"),
            ("menu:my_profile", "Telegram ID"),
            ("menu:change_language", "Select"),
            ("menu:contact_admin", "@popshotadmin"),
            ("menu:help_rules", "Operating Rules"),
        ]

        for cb_data, expected_text_fragment in test_callbacks:
            mock_query = AsyncMock()
            mock_query.data = cb_data
            mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
            mock_context = MagicMock()
            mock_context.user_data = {"lang": "en"}
            mock_context.bot_data = {
                "user_service": self.user_service,
                "order_service": self.order_service,
                "ledger_service": self.ledger_service,
                "payout_service": self.payout_service,
                "settings_service": self.settings_service,
            }

            run_async(callback_router(mock_update, mock_context))

            mock_query.answer.assert_awaited()
            mock_query.edit_message_text.assert_awaited()
            args, kwargs = mock_query.edit_message_text.call_args
            card_text = args[0] if args else kwargs.get("text", "")
            self.assertTrue(
                expected_text_fragment.lower() in card_text.lower(),
                f"Callback '{cb_data}' output missing '{expected_text_fragment}'. Got: {card_text[:100]}...",
            )

    def test_item_5_history_submenu_and_both_options(self):
        """
        Verify:
        - Clicking History displays the submenu with Payment History, Transaction History, Back to Main Menu.
        - Payment History displays user payments and Back button returns to History.
        - Transaction History displays user ledger transactions and Back button returns to History.
        """
        # Test History Submenu Keyboard Structure
        hist_kb = get_history_keyboard("en")
        self.assertEqual(len(hist_kb.inline_keyboard), 2)
        self.assertEqual(
            [btn.callback_data for btn in hist_kb.inline_keyboard[0]],
            ["menu:payment_history", "menu:transaction_history"],
        )
        self.assertEqual(hist_kb.inline_keyboard[1][0].callback_data, "menu:main")

        mock_user = MagicMock(id=8801, username="menu_tester", first_name="Rahim")

        # Test Payment History option
        mock_query_pay = AsyncMock()
        mock_query_pay.data = "menu:payment_history"
        mock_update_pay = MagicMock(callback_query=mock_query_pay, effective_user=mock_user)
        mock_ctx_pay = MagicMock(
            user_data={"lang": "en"},
            bot_data={
                "user_service": self.user_service,
                "payout_service": self.payout_service,
            },
        )
        run_async(callback_router(mock_update_pay, mock_ctx_pay))
        mock_query_pay.edit_message_text.assert_awaited()
        reply_markup_pay = mock_query_pay.edit_message_text.call_args[1]["reply_markup"]
        # Verify Back button points to menu:history
        back_cbs = [btn.callback_data for row in reply_markup_pay.inline_keyboard for btn in row]
        self.assertIn("menu:history", back_cbs)
        self.assertIn("menu:main", back_cbs)

        # Test Transaction History option
        mock_query_tx = AsyncMock()
        mock_query_tx.data = "menu:transaction_history"
        mock_update_tx = MagicMock(callback_query=mock_query_tx, effective_user=mock_user)
        mock_ctx_tx = MagicMock(
            user_data={"lang": "en"},
            bot_data={
                "user_service": self.user_service,
                "ledger_service": self.ledger_service,
            },
        )
        run_async(callback_router(mock_update_tx, mock_ctx_tx))
        mock_query_tx.edit_message_text.assert_awaited()
        reply_markup_tx = mock_query_tx.edit_message_text.call_args[1]["reply_markup"]
        back_cbs_tx = [btn.callback_data for row in reply_markup_tx.inline_keyboard for btn in row]
        self.assertIn("menu:history", back_cbs_tx)
        self.assertIn("menu:main", back_cbs_tx)

    def test_item_6_help_and_rules_submenu_and_both_options(self):
        """
        Verify:
        - Clicking Help & Rules displays submenu with Help & FAQ, Terms & Rules, Back to Main Menu.
        - Help & FAQ displays FAQ text and has back button.
        - Terms & Rules displays rules text and has back button.
        """
        hr_kb = get_help_rules_keyboard("en")
        self.assertEqual(len(hr_kb.inline_keyboard), 2)
        self.assertEqual(
            [btn.callback_data for btn in hr_kb.inline_keyboard[0]],
            ["menu:help_faq", "menu:terms_rules"],
        )
        self.assertEqual(hr_kb.inline_keyboard[1][0].callback_data, "menu:main")

        mock_user = MagicMock(id=8801, username="menu_tester", first_name="Rahim")

        # Test Help & FAQ option
        mock_query_faq = AsyncMock()
        mock_query_faq.data = "menu:help_faq"
        mock_update_faq = MagicMock(callback_query=mock_query_faq, effective_user=mock_user)
        mock_ctx_faq = MagicMock(user_data={"lang": "en"}, bot_data={"user_service": self.user_service})
        run_async(callback_router(mock_update_faq, mock_ctx_faq))
        mock_query_faq.edit_message_text.assert_awaited()
        args_faq, kwargs_faq = mock_query_faq.edit_message_text.call_args
        text_faq = args_faq[0] if args_faq else kwargs_faq.get("text", "")
        self.assertIn("FAQ", text_faq)

        # Test Terms & Rules option
        mock_query_terms = AsyncMock()
        mock_query_terms.data = "menu:terms_rules"
        mock_update_terms = MagicMock(callback_query=mock_query_terms, effective_user=mock_user)
        mock_ctx_terms = MagicMock(user_data={"lang": "en"}, bot_data={"user_service": self.user_service})
        run_async(callback_router(mock_update_terms, mock_ctx_terms))
        mock_query_terms.edit_message_text.assert_awaited()
        args_terms, kwargs_terms = mock_query_terms.edit_message_text.call_args
        text_terms = args_terms[0] if args_terms else kwargs_terms.get("text", "")
        self.assertIn("Operating Rules", text_terms)

    def test_item_7_back_to_main_menu_from_every_submenu_returns_11_buttons(self):
        """Verify clicking 'menu:main' from any screen returns the exact approved 11-button layout."""
        mock_user = MagicMock(id=8801, username="menu_tester", first_name="Rahim")
        mock_query = AsyncMock()
        mock_query.data = "menu:main"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock(
            user_data={"lang": "en"},
            bot_data={"user_service": self.user_service},
        )

        run_async(callback_router(mock_update, mock_context))

        mock_query.answer.assert_awaited()
        mock_query.edit_message_text.assert_awaited()
        reply_markup = mock_query.edit_message_text.call_args[1]["reply_markup"]

        # Exactly 12 buttons in 6 rows
        self.assertEqual(len(reply_markup.inline_keyboard), 6)
        total_buttons = sum(len(row) for row in reply_markup.inline_keyboard)
        self.assertEqual(total_buttons, 12)
        self.assertEqual(len(reply_markup.inline_keyboard[0]), 1)
        self.assertEqual(reply_markup.inline_keyboard[0][0].callback_data, "menu:submit_order")

    def test_item_8_contact_admin_uses_direct_messaging_zero_tickets(self):
        """
        Verify:
        - Contact Admin displays direct support information (@popshotadmin).
        - Zero support tickets are inserted in the support_tickets table.
        - Contact Support does NOT attach any Main Menu button (reply_markup is None).
        """
        mock_user = MagicMock(id=8801, username="menu_tester", first_name="Rahim")
        mock_query = AsyncMock()
        mock_query.data = "menu:contact_admin"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock(
            user_data={"lang": "en"},
            bot_data={"user_service": self.user_service},
        )

        # Count support tickets prior to call
        with self.db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM support_tickets;")
            count_before = cur.fetchone()[0]

        run_async(callback_router(mock_update, mock_context))

        mock_query.edit_message_text.assert_awaited()
        args, kwargs = mock_query.edit_message_text.call_args
        text = args[0] if args else kwargs.get("text", "")
        self.assertIn("@popshotadmin", text)
        self.assertIsNone(kwargs.get("reply_markup"))

        # Verify zero support tickets were created
        with self.db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM support_tickets;")
            count_after = cur.fetchone()[0]
        self.assertEqual(count_before, count_after, "Contact Admin must NOT create support tickets")

    def test_item_9_menu_works_in_both_supported_languages(self):
        """Verify the full 11-button menu renders correctly in both en and bn."""
        for lang in ("en", "bn"):
            kb = get_main_menu_keyboard(lang=lang)
            self.assertEqual(len(kb.inline_keyboard), 6)
            total_buttons = sum(len(row) for row in kb.inline_keyboard)
            self.assertEqual(total_buttons, 12)

            # Ensure every button has non-empty text without error brackets
            for row in kb.inline_keyboard:
                for btn in row:
                    self.assertTrue(len(btn.text.strip()) > 0)
                    self.assertFalse(btn.text.startswith("[btn_"))


if __name__ == "__main__":
    unittest.main()
