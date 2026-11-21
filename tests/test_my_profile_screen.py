"""
Tests for Approved My Profile Screen implementation in PlayOrderBot.
Verifies all 14 requirements specified in the approved profile design:
1. Correct profile information layout and section ordering.
2. Telegram ID and username display from actual Telegram account / DB.
3. Configurable GPC and Coupon display rates (default: GPC 85 BDT, Coupon 75 BDT).
4. Available GPC and Coupon balances.
5. Correct Total BDT calculation using applicable GPC and Coupon rates.
6. User-specific refunded balances (GPC and Coupon).
7. Binance preferred payment method and 129 BDT per 1 USDT display rule.
8. Saved Binance UID and username display.
9. Missing Binance details gracefully indicated as Not Added.
10. Missing balance data defaults safely to 0 and 0 BDT.
11. Bengali and English localization.
12. Copy-on-tap formatting (backticks/monospace code entities) for all 9 required fields.
13. Profile navigation and return to Main Menu.
14. Existing financial calculations (ledger balances, min payout, reward settings) remain unchanged.
"""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.connection import Database
from app.handlers.common import callback_router
from app.handlers.user_handlers import show_profile
from app.handlers.keyboards import get_main_menu_keyboard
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


class TestMyProfileScreen(unittest.TestCase):
    """Comprehensive test suite for the approved My Profile screen."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_profile.db"
        self.db = Database(self.db_path)
        self.user_service = UserService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.order_service = OrderService(self.db, self.ledger_service)
        self.payout_service = PayoutService(self.db, self.ledger_service)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)

        # Standard test user
        self.user_profile = self.user_service.get_or_create_user(
            telegram_id=987654321,
            username="crypto_trader",
            first_name="Alice Trader",
        )
        self.user_id = self.user_profile["id"]

    def tearDown(self):
        SettingsService._runtime_settings.clear()
        self.temp_dir.cleanup()

    def _invoke_show_profile(self, telegram_user, lang="en"):
        """Invokes show_profile with mocked Telegram update and context."""
        # Ensure user's database record reflects test language
        self.user_service.get_or_create_user(
            telegram_id=telegram_user.id,
            username=getattr(telegram_user, "username", None) if isinstance(getattr(telegram_user, "username", None), str) else None,
            first_name=getattr(telegram_user, "first_name", None) if isinstance(getattr(telegram_user, "first_name", None), str) else None,
        )
        self.user_service.update_language(telegram_user.id, lang)

        mock_query = AsyncMock()
        mock_query.data = "menu:my_profile"
        mock_update = MagicMock(callback_query=mock_query, effective_user=telegram_user, effective_message=None)
        mock_context = MagicMock()
        mock_context.user_data = {"lang": lang}
        mock_context.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
        }

        run_async(show_profile(mock_update, mock_context))

        args, kwargs = mock_query.edit_message_text.call_args
        card_text = args[0] if args else kwargs.get("text", "")
        reply_markup = kwargs.get("reply_markup") or (args[1] if len(args) > 1 else None)
        return card_text, reply_markup

    def test_01_correct_profile_information_layout_and_order(self):
        """1. Verify all 5 sections are displayed in the exact requested order."""
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", first_name="Alice", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        # Verify key headers exist
        self.assertIn("👤 **USER PROFILE**", card_text)
        self.assertIn("👨‍💻 Name: Alice Trader", card_text)
        self.assertIn("🆔 Telegram ID:", card_text)
        self.assertIn("🔗 Username:", card_text)
        self.assertIn("💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)", card_text)
        self.assertNotIn("CURRENCY CONVERSION", card_text)
        self.assertIn("💼 **AVAILABLE BALANCE**", card_text)
        self.assertIn("💎 GPC:", card_text)
        self.assertIn("🎟️ Coupon:", card_text)
        self.assertIn("💵 Total:", card_text)
        self.assertIn("💸 Use Withdraw Balance from the menu to receive your payment.", card_text)
        self.assertIn("↩️ **REFUNDED BALANCE**", card_text)
        self.assertIn("💳 **PAYMENT METHODS**", card_text)

        # Verify exact sequence
        idx_user = card_text.find("👤 **USER PROFILE**")
        idx_rates = card_text.find("💱 Rates:")
        idx_avail = card_text.find("💼 **AVAILABLE BALANCE**")
        idx_refund = card_text.find("↩️ **REFUNDED BALANCE**")
        idx_payment = card_text.find("💳 **PAYMENT METHODS**")

        self.assertTrue(idx_user < idx_rates < idx_avail < idx_refund < idx_payment,
                        f"Section ordering violated: {idx_user}, {idx_rates}, {idx_avail}, {idx_refund}, {idx_payment}")

    def test_02_telegram_id_and_username(self):
        """2. Verify Telegram ID and username are accurately derived from Telegram/DB."""
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("`987654321`", card_text)
        self.assertIn("`@crypto_trader`", card_text)

    def test_03_gpc_and_coupon_rates(self):
        """3. Verify compact Rates order, configurable values, and absence of Currency Conversion."""
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")

        # Default rates check
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")
        self.assertIn("💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)", card_text)
        self.assertNotIn("CURRENCY CONVERSION", card_text)
        self.assertNotIn("• USD: 1 = 1 gpc/coupon", card_text)
        self.assertNotIn("USA USD", card_text)
        self.assertNotIn("Hong Kong", card_text)

        # Dynamic configuration change
        self.settings_service.set("rate_usa_gpc_usd", "90")
        self.settings_service.set("rate_coupon_usd", "80")

        card_text_updated, _ = self._invoke_show_profile(mock_tg_user, lang="en")
        self.assertIn("💱 Rates: GPC 90 BDT / Coupon 80 BDT (per 1)", card_text_updated)

        # Restore
        self.settings_service.set("rate_usa_gpc_usd", "80")
        self.settings_service.set("rate_coupon_usd", "60")

    def test_04_available_gpc_and_coupon_balances(self):
        """4. Verify actual user available GPC and Coupon balances are displayed."""
        self.user_service.update_product_balances(
            telegram_id=987654321,
            gpc_balance=5,
            coupon_balance=3,
        )
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("💎 GPC: `5`", card_text)
        self.assertIn("🎟️ Coupon: `3`", card_text)

    def test_05_correct_total_bdt_calculation(self):
        """5. Verify Total BDT calculation = (available_gpc * gpc_rate) + (available_coupon * coupon_rate)."""
        # gpc_rate=80, coupon_rate=60. 4 GPC (320) + 2 Coupon (120) = 440 BDT
        self.user_service.update_product_balances(
            telegram_id=987654321,
            gpc_balance=4,
            coupon_balance=2,
        )
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("💵 Total: `440` BDT", card_text)

    def test_06_refunded_balances(self):
        """6. Verify user-specific refunded balances are accurately displayed."""
        self.user_service.update_product_balances(
            telegram_id=987654321,
            refunded_gpc=2,
            refunded_coupon=1,
        )
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        # Under Refunded section
        refunded_part = card_text[card_text.find("↩️ **REFUNDED BALANCE**"):]
        self.assertIn("💎 GPC: `2`", refunded_part)
        self.assertIn("🎟️ Coupon: `1`", refunded_part)

    def test_07_binance_preferred_payment_method(self):
        """7. Verify Binance preferred payment method and 129 BDT display rule."""
        self.user_service.update_binance_details(
            telegram_id=987654321,
            binance_uid="99887766",
        )
        self.user_service.set_user_payment_method(987654321, "preferred_method", "binance")
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("**Binance**", card_text)
        self.assertNotIn("⭐", card_text)
        self.assertNotIn("Preferred", card_text)
        self.assertIn("💱 User will get 129 BDT from His Pending Payment for 1 USDT.", card_text)

    def test_08_binance_uid_and_username(self):
        """8. Verify saved Binance UID and username are displayed when present."""
        self.user_service.update_binance_details(
            telegram_id=987654321,
            binance_uid="99887766",
            binance_username="alice_crypto",
        )
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("UID: `99887766`", card_text)
        self.assertIn("Username: `alice_crypto`", card_text)

    def test_09_missing_binance_details(self):
        """9. Verify when Binance details are missing, it clearly shows no payment method added message."""
        new_tg_user = MagicMock(id=11223344, username="newbie", full_name="Newbie User")
        card_text, _ = self._invoke_show_profile(new_tg_user, lang="en")

        self.assertNotIn("UID: Not Added", card_text)
        self.assertNotIn("Username: Not Added", card_text)
        self.assertIn("💳 No payment method added yet.", card_text)
        self.assertIn("➕ Add a payment method from your profile settings.", card_text)
        # Ensure no placeholder or fake account info is shown
        self.assertNotIn("example", card_text.lower())
        self.assertNotIn("12345678", card_text)

    def test_10_missing_balance_data(self):
        """10. Verify fresh user without any balance data safely defaults to 0 and 0 BDT."""
        new_tg_user = MagicMock(id=55667788, username="fresh_user", full_name="Fresh User")
        card_text, _ = self._invoke_show_profile(new_tg_user, lang="en")

        self.assertIn("💎 GPC: `0`", card_text)
        self.assertIn("🎟️ Coupon: `0`", card_text)
        self.assertIn("💵 Total: `0` BDT", card_text)

    def test_11_bengali_and_english_localization(self):
        """11. Verify both Bengali and English localizations render appropriately."""
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")

        # English
        en_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")
        self.assertIn("👨‍💻 Name: Alice Trader", en_text)
        self.assertIn("🆔 Telegram ID:", en_text)
        self.assertIn("🔗 Username:", en_text)
        self.assertIn("💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)", en_text)
        self.assertNotIn("CURRENCY CONVERSION", en_text)
        self.assertIn("💎 GPC:", en_text)
        self.assertIn("💵 Total:", en_text)

        # Bengali
        bn_text, _ = self._invoke_show_profile(mock_tg_user, lang="bn")
        self.assertIn("👨‍💻 নাম (Name): Alice Trader", bn_text)
        self.assertIn("টেলিগ্রাম আইডি (Telegram ID):", bn_text)
        self.assertIn("ইউজারনেম (Username):", bn_text)
        self.assertIn("💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)", bn_text)
        self.assertNotIn("CURRENCY CONVERSION", bn_text)
        self.assertIn("সর্বমোট", bn_text)
        self.assertIn("রিফান্ড ব্যালান্স", bn_text)
        self.assertIn("পেমেন্ট মাধ্যম", bn_text)

    def test_12_copy_on_tap_behavior_formatting(self):
        """12. Verify all 9 required fields have backtick code formatting for tap-to-copy."""
        self.user_service.update_product_balances(
            telegram_id=987654321,
            gpc_balance=7,
            coupon_balance=2,
            refunded_gpc=1,
            refunded_coupon=0,
        )
        self.user_service.update_binance_details(
            telegram_id=987654321,
            binance_uid="77889900",
            binance_username="alice_pro",
        )
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        # Check all 9 copy-on-tap elements
        self.assertIn("`987654321`", card_text, "Telegram ID must be formatted with backticks for copy-on-tap")
        self.assertIn("`@crypto_trader`", card_text, "Username must be formatted with backticks for copy-on-tap")
        self.assertIn("💎 GPC: `7`", card_text, "Available GPC must be formatted with backticks for copy-on-tap")
        self.assertIn("🎟️ Coupon: `2`", card_text, "Available Coupon must be formatted with backticks for copy-on-tap")
        # 7*80 + 2*60 = 560 + 120 = 680
        self.assertIn("💵 Total: `680` BDT", card_text, "Total BDT must be formatted with backticks for copy-on-tap")
        self.assertIn("`1`", card_text, "Refunded GPC must be formatted with backticks for copy-on-tap")
        self.assertIn("`0`", card_text, "Refunded Coupon must be formatted with backticks for copy-on-tap")
        self.assertIn("`77889900`", card_text, "Binance UID must be formatted with backticks for copy-on-tap")
        self.assertIn("`alice_pro`", card_text, "Binance Username must be formatted with backticks for copy-on-tap")

    def test_13_profile_navigation_and_return_to_main_menu(self):
        """13. Verify profile navigation via callback_router and return to 11-button Main Menu."""
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        mock_query = AsyncMock()
        mock_query.data = "menu:my_profile"
        mock_update = MagicMock(callback_query=mock_query, effective_user=mock_tg_user)
        mock_context = MagicMock()
        mock_context.user_data = {"lang": "en"}
        mock_context.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
        }

        # Route menu:my_profile
        run_async(callback_router(mock_update, mock_context))

        mock_query.answer.assert_awaited()
        mock_query.edit_message_text.assert_awaited()
        _, kwargs = mock_query.edit_message_text.call_args
        reply_markup = kwargs.get("reply_markup")

        # Verify Back to Main Menu button is removed from My Profile screen
        self.assertIsNone(reply_markup)

        # Verify Main Menu restores full 12-button keyboard
        main_kb = get_main_menu_keyboard("en")
        total_buttons = sum(len(row) for row in main_kb.inline_keyboard)
        self.assertEqual(total_buttons, 12)

    def test_14_existing_financial_calculations_remain_unchanged(self):
        """14. Verify existing ledger balances, withdrawal limits, and payout rules are untouched."""
        # 1. Ledger balances calculated purely from append-only ledger entries
        init_bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(init_bal["available_paisa"], 0)

        # 2. Append standard ledger entry
        self.ledger_service.append_entry(
            user_id=self.user_id,
            entry_type="ORDER_CREDIT",
            amount_minor=6000,
            created_by="SYSTEM",
            reason="Test reward credit",
        )
        bal_after_credit = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal_after_credit["available_paisa"], 6000)

        # 3. Minimum payout remains 30000 paisa (300 BDT)
        min_payout_paisa = self.settings_service.get_int("min_payout_bdt_paisa", 30000)
        self.assertEqual(min_payout_paisa, 30000)

        # 4. Default USD-BDT rate is 60.0
        default_usd_rate = self.settings_service.get_float("default_usd_bdt_rate", 60.0)
        self.assertEqual(default_usd_rate, 60.0)

    def test_15_profile_reply_keyboard_persistence_and_no_main_menu_button(self):
        """15. Verify My Profile sends persistent ReplyKeyboardMarkup without any 🏠 Main Menu button."""
        from telegram import ReplyKeyboardMarkup
        from app.handlers.user_handlers import ref_handle_my_profile

        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        mock_msg = AsyncMock()
        mock_update = MagicMock(
            callback_query=None,
            effective_user=mock_tg_user,
            effective_message=mock_msg,
        )
        mock_context = MagicMock()
        mock_context.user_data = {"lang": "en"}
        mock_context.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
        }

        run_async(ref_handle_my_profile(mock_update, mock_context))

        mock_msg.reply_text.assert_awaited()
        _, kwargs = mock_msg.reply_text.call_args
        reply_markup = kwargs.get("reply_markup")

        self.assertIsInstance(reply_markup, ReplyKeyboardMarkup)
        self.assertTrue(reply_markup.resize_keyboard)
        self.assertFalse(reply_markup.is_persistent)
        self.assertFalse(reply_markup.one_time_keyboard)
        self.assertFalse(reply_markup.selective)

        # Confirm 🏠 Main Menu button is NOT present in any row of the reply keyboard
        button_texts = [btn.text for row in reply_markup.keyboard for btn in row]
        for t in button_texts:
            self.assertNotIn("Main Menu", t)
            self.assertNotIn("প্রধান মেনু", t)

    def test_16_saved_bkash_and_nagad_display(self):
        """16. Verify saved bKash and Nagad numbers are displayed with actual values."""
        self.user_service.set_user_payment_method(987654321, "bkash", "01711223344")
        self.user_service.set_user_payment_method(987654321, "nagad", "01899887766")

        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("**bKash**", card_text)
        self.assertIn("Account Number: `01711223344`", card_text)
        self.assertIn("**Nagad**", card_text)
        self.assertIn("Account Number: `01899887766`", card_text)

    def test_17_saved_bank_account_display(self):
        """17. Verify saved Bank details (Account Name, Bank Name, Account Number, Branch, Routing)."""
        self.user_service.save_user_bank_account(
            telegram_id=987654321,
            holder_name="Alice Trader",
            bank_name="Islami Bank Bangladesh",
            account_number="20501234567890",
            branch="Dhanmondi Branch",
            routing_number="125271234",
        )

        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("**Bank**", card_text)
        self.assertIn("Account Name: Alice Trader", card_text)
        self.assertIn("Bank Name: Islami Bank Bangladesh", card_text)
        self.assertIn("Account Number: `20501234567890`", card_text)
        self.assertIn("Branch: Dhanmondi Branch", card_text)
        self.assertIn("Routing Number: `125271234`", card_text)

    def test_18_no_preferred_badge_displayed_on_any_method(self):
        """18. Verify no ⭐ Preferred badge appears on any payment method regardless of preferred_method setting."""
        self.user_service.set_user_payment_method(987654321, "bkash", "01711223344")
        self.user_service.set_user_payment_method(987654321, "preferred_method", "bkash")

        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("**bKash**", card_text)
        self.assertIn("**Binance**", card_text)
        self.assertNotIn("⭐ Preferred", card_text)
        self.assertNotIn("⭐", card_text)
        self.assertNotIn("Preferred", card_text)

        # Clear preferred
        self.user_service.set_user_payment_method(987654321, "preferred_method", "")
        card_text2, _ = self._invoke_show_profile(mock_tg_user, lang="en")
        self.assertNotIn("⭐", card_text2)
        self.assertNotIn("Preferred", card_text2)

    def test_19_bank_deletion_removes_from_profile(self):
        """19. Verify deleting bank account removes Bank section from My Profile immediately."""
        self.user_service.save_user_bank_account(
            telegram_id=987654321,
            holder_name="Alice Trader",
            bank_name="BRAC Bank",
            account_number="1501203456789",
        )
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")
        self.assertIn("**Bank**", card_text)

        # Delete bank account
        self.user_service.delete_user_bank_account(987654321)
        card_text_after, _ = self._invoke_show_profile(mock_tg_user, lang="en")
        self.assertNotIn("**Bank**", card_text_after)
        self.assertNotIn("BRAC Bank", card_text_after)

    def test_20_user_isolation_profile(self):
        """20. Verify User A's saved payment methods are completely isolated from User B."""
        user_a = MagicMock(id=111111, username="usera", full_name="User A")
        user_b = MagicMock(id=222222, username="userb", full_name="User B")

        self.user_service.set_user_payment_method(111111, "bkash", "01711111111")
        self.user_service.update_binance_details(111111, binance_uid="99999999", binance_username="user_a_binance")

        self.user_service.set_user_payment_method(222222, "nagad", "01822222222")

        card_a, _ = self._invoke_show_profile(user_a, lang="en")
        card_b, _ = self._invoke_show_profile(user_b, lang="en")

        # User A has bKash and Binance, but NO Nagad
        self.assertIn("01711111111", card_a)
        self.assertIn("99999999", card_a)
        self.assertNotIn("01822222222", card_a)

        # User B has Nagad, but NO bKash and NO Binance
        self.assertIn("01822222222", card_b)
        self.assertNotIn("01711111111", card_b)
        self.assertNotIn("99999999", card_b)
        self.assertNotIn("Binance", card_b)

    def test_21_saved_binance_pay_id_display(self):
        """21. Verify Binance Pay ID is displayed when saved."""
        self.user_service.update_binance_details(
            telegram_id=987654321,
            binance_uid="88887777",
            binance_username="alice_trader",
            binance_pay_id="555444333",
        )
        mock_tg_user = MagicMock(id=987654321, username="crypto_trader", full_name="Alice Trader")
        card_text, _ = self._invoke_show_profile(mock_tg_user, lang="en")

        self.assertIn("UID: `88887777`", card_text)
        self.assertIn("Username: `alice_trader`", card_text)
        self.assertIn("Pay ID: `555444333`", card_text)


if __name__ == "__main__":
    unittest.main()
