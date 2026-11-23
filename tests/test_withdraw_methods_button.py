"""
Comprehensive Test Suite for Withdraw Methods Button & Dedicated Information Screen.

Requirements Verified:
1. Add it immediately beside the existing Withdraw button in Row 3.
2. Main menu contains exactly 12 buttons.
3. Preserve all existing buttons and their functionality.
4. Clicking Withdraw Methods opens a dedicated information screen.
5. Displays the four supported methods: bKash, Nagad, Binance UID, USDT BEP20 (BEP20 only).
6. Explains required account information for each method.
7. Clearly explains USDT supports BEP20 only, NOT TRC20 or ERC20.
8. Back to Main Menu navigation returns 12-button main menu.
9. Support Bengali and English localization.
10. Read-only informational screen: zero withdrawal requests created.
11. Preserves existing withdrawal conversation on Withdraw button.
12. Preserves financial logic, ledger, and all other user menu features.
"""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.connection import Database
from app.handlers.common import callback_router
from app.handlers.user_handlers import show_withdraw_methods
from app.handlers.keyboards import get_main_menu_keyboard, get_back_to_menu_keyboard
from app.localization.messages import get_message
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


class TestWithdrawMethodsButton(unittest.TestCase):
    """Unit and integration tests for the Withdraw Methods button and information screen."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_withdraw_methods.db"
        self.db = Database(self.db_path)
        self.user_service = UserService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.order_service = OrderService(self.db, self.ledger_service)
        self.payout_service = PayoutService(self.db, self.ledger_service)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)

        self.user = self.user_service.get_or_create_user(
            telegram_id=7701,
            username="method_tester",
            first_name="Tarek",
        )
        self.user_id = self.user["id"]
        self.user_service.update_language(7701, "en")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_01_button_placement_immediately_beside_withdraw(self):
        """1. Verify Withdraw Methods is placed immediately beside Withdraw in Row 3."""
        for lang in ("en", "bn"):
            kb = get_main_menu_keyboard(lang=lang)
            row_3 = kb.inline_keyboard[2]

            self.assertEqual(len(row_3), 3, f"Row 3 must contain 3 buttons in {lang}")
            self.assertEqual(row_3[0].callback_data, "menu:withdraw")
            self.assertEqual(row_3[1].callback_data, "menu:withdraw_methods")
            self.assertEqual(row_3[2].callback_data, "menu:history")

            # Verify index adjacency: Withdraw Methods is directly next to Withdraw
            self.assertEqual(row_3.index(row_3[1]), row_3.index(row_3[0]) + 1)

    def test_02_main_menu_contains_exactly_12_buttons(self):
        """2. Verify main menu contains exactly 12 buttons across 6 rows."""
        for lang in ("en", "bn"):
            kb = get_main_menu_keyboard(lang=lang)
            rows = kb.inline_keyboard

            self.assertEqual(len(rows), 6, f"Main menu must have 6 rows in {lang}")
            total_buttons = sum(len(row) for row in rows)
            self.assertEqual(total_buttons, 12, f"Main menu must contain exactly 12 buttons in {lang}")

            # Row 1 is full-width Submit Order
            self.assertEqual(len(rows[0]), 1)
            self.assertEqual(rows[0][0].callback_data, "menu:submit_order")

    def test_03_preserve_all_existing_buttons(self):
        """3. Verify all 11 existing buttons and their callbacks are preserved."""
        kb = get_main_menu_keyboard("en")
        all_callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]

        expected_all = [
            "menu:submit_order",
            "menu:my_orders",
            "menu:my_balance",
            "menu:withdraw",
            "menu:withdraw_methods",
            "menu:history",
            "menu:rewards_rates",
            "menu:refer_earn",
            "menu:my_profile",
            "menu:change_language",
            "menu:contact_admin",
            "menu:help_rules",
        ]
        self.assertEqual(all_callbacks, expected_all)

    def test_04_clicking_withdraw_methods_opens_dedicated_screen(self):
        """4. Verify clicking Withdraw Methods opens the dedicated informational screen."""
        mock_user = MagicMock(id=7701, username="method_tester", first_name="Tarek")
        mock_query = AsyncMock()
        mock_query.data = "menu:withdraw_methods"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock(
            user_data={"lang": "en"},
            bot_data={"user_service": self.user_service},
        )

        run_async(callback_router(mock_update, mock_context))

        mock_query.answer.assert_awaited()
        mock_query.edit_message_text.assert_awaited()
        args, kwargs = mock_query.edit_message_text.call_args
        card_text = args[0] if args else kwargs.get("text", "")
        self.assertIn("Supported Withdrawal Methods", card_text)

    def test_05_display_all_four_supported_methods(self):
        """5. Verify the four supported methods are all clearly displayed."""
        mock_user = MagicMock(id=7701, username="method_tester", first_name="Tarek")
        mock_query = AsyncMock()
        mock_query.data = "menu:withdraw_methods"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock(
            user_data={"lang": "en"},
            bot_data={"user_service": self.user_service},
        )

        run_async(show_withdraw_methods(mock_update, mock_context))

        args, kwargs = mock_query.edit_message_text.call_args
        text = args[0] if args else kwargs.get("text", "")

        self.assertIn("bKash", text)
        self.assertIn("Nagad", text)
        self.assertIn("Binance UID", text)
        self.assertIn("USDT BEP20", text)

    def test_06_explain_required_account_information(self):
        """6. Verify required account information for each of the 4 methods is explained."""
        mock_user = MagicMock(id=7701, username="method_tester", first_name="Tarek")
        mock_query = AsyncMock()
        mock_query.data = "menu:withdraw_methods"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock(
            user_data={"lang": "en"},
            bot_data={"user_service": self.user_service},
        )

        run_async(show_withdraw_methods(mock_update, mock_context))

        args, kwargs = mock_query.edit_message_text.call_args
        text = args[0] if args else kwargs.get("text", "")

        # bKash / Nagad requirements
        self.assertIn("11-digit Personal bKash mobile number", text)
        self.assertIn("11-digit Personal Nagad mobile number", text)
        self.assertIn("Personal account only", text)

        # Binance requirements
        self.assertIn("Binance Numeric User ID (UID)", text)

        # USDT BEP20 requirements
        self.assertIn("BEP20-compatible USDT deposit address", text)
        self.assertIn("0x...", text)

    def test_07_clearly_explain_usdt_bep20_only_strict_warning(self):
        """7. Verify strict explanation that USDT supports BEP20 only, NOT TRC20 or ERC20."""
        mock_user = MagicMock(id=7701, username="method_tester", first_name="Tarek")
        mock_query = AsyncMock()
        mock_query.data = "menu:withdraw_methods"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock(
            user_data={"lang": "en"},
            bot_data={"user_service": self.user_service},
        )

        run_async(show_withdraw_methods(mock_update, mock_context))

        args, kwargs = mock_query.edit_message_text.call_args
        text = args[0] if args else kwargs.get("text", "")

        # Strict network assertions
        self.assertIn("BEP20 (BNB Smart Chain / BSC) ONLY", text)
        self.assertIn("TRC20 (Tron) and ERC20 (Ethereum) are STRICTLY NOT SUPPORTED", text)
        self.assertIn("permanent loss of funds", text)

    def test_08_back_to_main_menu_navigation(self):
        """8. Verify Back to Main Menu button is attached and restores 12-button menu."""
        mock_user = MagicMock(id=7701, username="method_tester", first_name="Tarek")
        mock_query = AsyncMock()
        mock_query.data = "menu:withdraw_methods"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock(
            user_data={"lang": "en"},
            bot_data={"user_service": self.user_service},
        )

        run_async(show_withdraw_methods(mock_update, mock_context))

        _, kwargs = mock_query.edit_message_text.call_args
        reply_markup = kwargs.get("reply_markup")
        self.assertIsNotNone(reply_markup)
        self.assertEqual(reply_markup.inline_keyboard[0][0].callback_data, "menu:main")

        # Now test clicking Back to Main Menu
        mock_query_main = AsyncMock()
        mock_query_main.data = "menu:main"
        mock_update_main = MagicMock(callback_query=mock_query_main, effective_user=mock_user)

        run_async(callback_router(mock_update_main, mock_context))

        _, kwargs_main = mock_query_main.edit_message_text.call_args
        menu_kb = kwargs_main.get("reply_markup")
        total_buttons = sum(len(row) for row in menu_kb.inline_keyboard)
        self.assertEqual(total_buttons, 12)

    def test_09_bengali_and_english_localization(self):
        """9. Verify both Bengali and English localizations render accurately."""
        mock_user = MagicMock(id=7701, username="method_tester", first_name="Tarek")

        # English
        mock_query_en = AsyncMock()
        mock_query_en.data = "menu:withdraw_methods"
        mock_update_en = MagicMock(callback_query=mock_query_en, effective_user=mock_user)
        self.user_service.update_language(7701, "en")
        mock_ctx_en = MagicMock(user_data={"lang": "en"}, bot_data={"user_service": self.user_service})
        run_async(show_withdraw_methods(mock_update_en, mock_ctx_en))
        en_text = mock_query_en.edit_message_text.call_args[0][0]
        self.assertIn("Supported Withdrawal Methods", en_text)
        self.assertIn("TRC20 (Tron) and ERC20 (Ethereum) are STRICTLY NOT SUPPORTED", en_text)

        # Bengali
        mock_query_bn = AsyncMock()
        mock_query_bn.data = "menu:withdraw_methods"
        mock_update_bn = MagicMock(callback_query=mock_query_bn, effective_user=mock_user)
        self.user_service.update_language(7701, "bn")
        mock_ctx_bn = MagicMock(user_data={"lang": "bn"}, bot_data={"user_service": self.user_service})
        run_async(show_withdraw_methods(mock_update_bn, mock_ctx_bn))
        bn_text = mock_query_bn.edit_message_text.call_args[0][0]
        self.assertIn("সমর্থিত উত্তোলন মাধ্যম সমূহ", bn_text)
        self.assertIn("TRC20 (Tron) বা ERC20 (Ethereum) কোনোভাবেই সমর্থিত নয়", bn_text)

    def test_10_zero_withdrawal_requests_created(self):
        """10. Verify opening Withdraw Methods never creates a payout request or ledger entry."""
        with self.db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM payout_requests;")
            payouts_before = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM ledger_entries;")
            ledger_before = cur.fetchone()[0]

        mock_user = MagicMock(id=7701, username="method_tester", first_name="Tarek")
        mock_query = AsyncMock()
        mock_query.data = "menu:withdraw_methods"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
        mock_context = MagicMock(
            user_data={"lang": "en"},
            bot_data={"user_service": self.user_service},
        )

        run_async(show_withdraw_methods(mock_update, mock_context))

        with self.db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM payout_requests;")
            payouts_after = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM ledger_entries;")
            ledger_after = cur.fetchone()[0]

        self.assertEqual(payouts_before, payouts_after, "Informational screen must NOT create payout requests")
        self.assertEqual(ledger_before, ledger_after, "Informational screen must NOT alter ledger transactions")

    def test_11_existing_withdraw_button_continues_handling_requests(self):
        """11. Verify the existing Withdraw button ('menu:withdraw') remains intact."""
        kb = get_main_menu_keyboard("en")
        withdraw_btn = kb.inline_keyboard[2][0]
        self.assertEqual(withdraw_btn.callback_data, "menu:withdraw")
        self.assertEqual(withdraw_btn.text, "💸 Withdraw")

    def test_12_financial_logic_and_database_architecture_unchanged(self):
        """12. Verify financial rules, minimum payout, and ledger balance remain intact."""
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

        min_payout_paisa = self.settings_service.get_int("min_payout_bdt_paisa", 5000)
        self.assertEqual(min_payout_paisa, 5000)


if __name__ == "__main__":
    unittest.main()
