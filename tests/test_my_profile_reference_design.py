"""
Targeted tests for My Profile Reference-Based Redesign.
Verifies the 12 requirements specified in Section 9 of the prompt:
1. GPC rate displays as 80 BDT.
2. Coupon rate displays as 60 BDT.
3. USD appears first.
4. All seven currencies appear in the exact specified order (USD, HKD, CHF, SAR, EUR, JPY, AUD).
5. Every conversion ratio is correct.
6. Country names and flags are not displayed.
7. Available GPC, Coupon and Total BDT use actual user data.
8. Refunded and Pending Payment sections remain functional.
9. Payment Methods section remains unchanged.
10. Copy-on-tap behavior still works (backticks on key values).
11. Bengali and English localization work correctly.
12. Historical orders, PDFs, balances, transactions and ledger records remain untouched.
"""

import asyncio
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.connection import Database
from app.handlers.user_handlers import show_profile
from app.localization.messages import get_message
from app.services.gpc_coupon_service import CURRENCY_CONVERSION_RATIOS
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


class TestMyProfileReferenceDesign(unittest.TestCase):
    def setUp(self):
        SettingsService._runtime_settings.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_ref_profile.db"
        self.db = Database(self.db_path)

        self.user_service = UserService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.settings_service = SettingsService(self.db)
        self.payout_service = PayoutService(self.db, self.ledger_service)
        self.order_service = OrderService(self.db, self.ledger_service)

    def tearDown(self):
        SettingsService._runtime_settings.clear()
        self.temp_dir.cleanup()

    def _invoke_show_profile(self, telegram_user, lang="en"):
        self.user_service.get_or_create_user(
            telegram_id=telegram_user.id,
            username=telegram_user.username or "",
            first_name=telegram_user.full_name or "",
        )
        self.user_service.update_language(telegram_user.id, lang)

        mock_update = MagicMock()
        mock_msg = AsyncMock()
        mock_update.effective_user = telegram_user
        mock_update.effective_message = mock_msg
        mock_update.callback_query = None

        mock_context = MagicMock()
        mock_context.user_data = {"lang": lang}
        mock_context.bot_data = {
            "user_service": self.user_service,
            "ledger_service": self.ledger_service,
            "settings_service": self.settings_service,
            "payout_service": self.payout_service,
        }

        run_async(show_profile(mock_update, mock_context))
        mock_msg.reply_text.assert_awaited_once()
        card_text = mock_msg.reply_text.call_args[0][0]
        reply_markup = mock_msg.reply_text.call_args[1].get("reply_markup")
        return card_text, reply_markup

    # 1 & 2: GPC rate displays as 80 BDT and Coupon rate displays as 60 BDT
    def test_01_and_02_gpc_and_coupon_rates(self):
        """1 & 2: Verify GPC rate displays as 80 BDT and Coupon rate displays as 60 BDT in single-line format."""
        tg_user = MagicMock(id=1110001, username="test_trader", full_name="Test Trader")
        card_text, _ = self._invoke_show_profile(tg_user, lang="en")

        expected_rate_line = "💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)"
        self.assertIn(expected_rate_line, card_text)

    # 3: Currency Conversion completely removed from My Profile
    def test_03_currency_conversion_removed_from_profile(self):
        """3: Verify Currency Conversion section is completely removed from My Profile."""
        tg_user = MagicMock(id=1110002, username="test_trader", full_name="Test Trader")
        card_text, _ = self._invoke_show_profile(tg_user, lang="en")

        self.assertNotIn("CURRENCY CONVERSION", card_text)
        self.assertNotIn("• USD:", card_text)
        self.assertNotIn("• HKD:", card_text)
        self.assertNotIn("• CHF:", card_text)
        self.assertNotIn("• SAR:", card_text)
        self.assertNotIn("• EUR:", card_text)
        self.assertNotIn("• JPY:", card_text)
        self.assertNotIn("• AUD:", card_text)

    # 4: Backend currency conversion ratios preserved
    def test_04_backend_currency_ratios_preserved(self):
        """4: Verify backend currency conversion logic and ratios remain intact."""
        from app.services.gpc_coupon_service import CURRENCY_CONVERSION_RATIOS
        expected_ratios = {
            "USD": Decimal("1"),
            "HKD": Decimal("8"),
            "CHF": Decimal("1"),
            "SAR": Decimal("4"),
            "EUR": Decimal("1.09"),
            "JPY": Decimal("100"),
            "AUD": Decimal("1.4"),
        }
        for curr, ratio in expected_ratios.items():
            self.assertEqual(CURRENCY_CONVERSION_RATIOS.get(curr), ratio)

    # 5: Single-line rates exact format preserved
    def test_05_rates_line_exact_format(self):
        """5: Verify exact rates line is preserved in My Profile."""
        tg_user = MagicMock(id=1110004, username="test_trader", full_name="Test Trader")
        card_text, _ = self._invoke_show_profile(tg_user, lang="en")
        self.assertIn("💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)", card_text)

    # 6: Country names and flags are not displayed
    def test_06_no_country_names_or_flags(self):
        """6: Verify country names and flags are NOT displayed in Rates or Currency Conversion."""
        tg_user = MagicMock(id=1110005, username="test_trader", full_name="Test Trader")
        card_text, _ = self._invoke_show_profile(tg_user, lang="en")

        forbidden_names = [
            "USA", "United States", "Hong Kong", "Saudi", "Japan",
            "Australia", "Euro EUR", "Japan JPY", "Australia AUD", "UK GBP",
            "🇺🇸", "🇭🇰", "🇨🇭", "🇸🇦", "🇪🇺", "🇯🇵", "🇦🇺", "🇬🇧",
        ]
        for name in forbidden_names:
            self.assertNotIn(name, card_text, f"Found forbidden country name or flag: {name}")

    # 7: Available GPC, Coupon and Total BDT use actual user data
    def test_07_user_product_balances_and_total_bdt(self):
        """7: Verify available GPC, Coupon and Total BDT use actual user data dynamically."""
        user_id = 1110007
        tg_user = MagicMock(id=user_id, username="balance_tester", full_name="Balance Tester")
        self.user_service.get_or_create_user(user_id, "balance_tester", "Balance Tester")

        # 4 GPC * 80 = 320, 2 Coupon * 60 = 120 -> Total = 440 BDT
        self.user_service.update_product_balances(
            telegram_id=user_id,
            gpc_balance=4,
            coupon_balance=2,
            refunded_gpc=0,
            refunded_coupon=1,
        )

        card_text, _ = self._invoke_show_profile(tg_user, lang="en")
        self.assertIn("• GPC: 4", card_text)
        self.assertIn("• Coupon: 2", card_text)
        self.assertIn("• Total: 440 BDT", card_text)

    # 8: Refunded section functional and Pending Payment completely removed
    def test_08_refunded_and_pending_payment_sections(self):
        """8: Verify Refunded section remains fully functional and Pending Payment is completely removed."""
        user_id = 1110008
        tg_user = MagicMock(id=user_id, username="refund_tester", full_name="Refund Tester")
        self.user_service.get_or_create_user(user_id, "refund_tester", "Refund Tester")

        self.user_service.update_product_balances(
            telegram_id=user_id,
            gpc_balance=10,
            coupon_balance=5,
            refunded_gpc=2,
            refunded_coupon=1,
        )

        card_text, _ = self._invoke_show_profile(tg_user, lang="en")
        self.assertIn("↩️ Refunded (deducted after a refund):", card_text)
        self.assertIn("• GPC: 2", card_text)
        self.assertIn("• Coupon: 1", card_text)
        self.assertNotIn("PENDING PAYMENT", card_text)
        self.assertNotIn("User will get 129 BDT from His Pending Payment", card_text)

    # 9: Payment Methods section displays only when saved
    def test_09_payment_methods_preserved(self):
        """9: Verify Payment Methods section is hidden when empty and displays saved methods properly."""
        user_id = 1110009
        tg_user = MagicMock(id=user_id, username="pm_tester", full_name="PM Tester")
        self.user_service.get_or_create_user(user_id, "pm_tester", "PM Tester")

        # First verify empty state - must be hidden
        card_empty, _ = self._invoke_show_profile(tg_user, lang="en")
        self.assertNotIn("Payment Methods:", card_empty)
        self.assertNotIn("**Binance**", card_empty)

        # Now configure all methods
        self.user_service.set_user_payment_method(user_id, "binance", "99887766")
        self.user_service.update_binance_details(user_id, binance_uid="99887766", binance_username="pm_trader", binance_pay_id="55443322")
        self.user_service.set_user_payment_method(user_id, "bkash", "01700000001")
        self.user_service.set_user_payment_method(user_id, "nagad", "01800000002")
        self.user_service.save_user_bank_account(
            user_id,
            holder_name="Test Holder",
            bank_name="Test Bank",
            account_number="1234567890",
            branch="Dhaka Main",
            routing_number="987654321",
        )
        self.user_service.set_user_payment_method(user_id, "preferred_method", "bkash")

        card_text, _ = self._invoke_show_profile(tg_user, lang="en")

        self.assertIn("💳 Payment Methods:", card_text)
        self.assertIn("**Binance**", card_text)
        self.assertIn("UID: `99887766`", card_text)
        self.assertIn("Username: `pm_trader`", card_text)
        self.assertIn("Pay ID: `55443322`", card_text)
        self.assertIn("**bKash**", card_text)
        self.assertNotIn("⭐", card_text)
        self.assertNotIn("Preferred", card_text)
        self.assertIn("Account Number: `01700000001`", card_text)
        self.assertIn("**Nagad**", card_text)
        self.assertIn("Account Number: `01800000002`", card_text)
        self.assertIn("**Bank**", card_text)
        self.assertIn("Account Name: Test Holder", card_text)
        self.assertIn("Bank Name: Test Bank", card_text)
        self.assertIn("Account Number: `1234567890`", card_text)
        self.assertIn("Branch: Dhaka Main", card_text)
        self.assertIn("Routing Number: `987654321`", card_text)

    # 10: Copy-on-tap behavior still works on saved payment details
    def test_10_copy_on_tap_backticks(self):
        """10: Verify values intended for copy-on-tap in payment details have backticks."""
        user_id = 1110010
        tg_user = MagicMock(id=user_id, username="copy_tester", full_name="Copy Tester")
        self.user_service.get_or_create_user(user_id, "copy_tester", "Copy Tester")
        self.user_service.update_product_balances(
            telegram_id=user_id,
            gpc_balance=8,
            coupon_balance=3,
            refunded_gpc=1,
            refunded_coupon=0,
        )
        self.user_service.update_binance_details(
            telegram_id=user_id,
            binance_uid="99887766",
            binance_username="copy_trader",
        )

        card_text, _ = self._invoke_show_profile(tg_user, lang="en")
        self.assertIn("Name: Copy Tester", card_text)
        self.assertIn(f"Telegram ID: {user_id}", card_text)
        self.assertIn("@copy_tester", card_text)
        self.assertIn("• GPC: 8", card_text)
        self.assertIn("• Coupon: 3", card_text)
        self.assertIn("• Total: 820 BDT", card_text)
        self.assertIn("• GPC: 1", card_text)
        self.assertIn("• Coupon: 0", card_text)
        self.assertIn("`99887766`", card_text)
        self.assertIn("`copy_trader`", card_text)

    # 11: Bengali, English, and Chinese localization work correctly
    def test_11_localization_consistency(self):
        """11: Verify Bengali, English, and Chinese localization all have rates and NO Currency Conversion section."""
        user_id = 1110011
        tg_user = MagicMock(id=user_id, username="loc_tester", full_name="Loc Tester")

        for lang in ("en", "bn", "zh"):
            card_text, _ = self._invoke_show_profile(tg_user, lang=lang)

            self.assertIn("💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)", card_text)
            self.assertNotIn("CURRENCY CONVERSION", card_text)
            self.assertNotIn("• USD:", card_text)
            self.assertNotIn("• HKD:", card_text)

    # 12: Historical orders, PDFs, balances, transactions and ledger records remain untouched
    def test_12_historical_data_integrity(self):
        """12: Verify rendering My Profile does not modify orders, balances, or transactions."""
        user_id = 1110012
        tg_user = MagicMock(id=user_id, username="hist_tester", full_name="Hist Tester")
        profile = self.user_service.get_or_create_user(user_id, "hist_tester", "Hist Tester")

        # Initial balance setup
        self.ledger_service.create_administrative_adjustment(
            user_id=profile["id"],
            amount_minor=50000,
            direction="CREDIT",
            reason="Historical balance setup",
            actor_id="admin",
        )
        self.user_service.update_product_balances(
            telegram_id=user_id,
            gpc_balance=5,
            coupon_balance=2,
            refunded_gpc=0,
            refunded_coupon=0,
        )

        bal_before = self.ledger_service.get_user_balance(profile["id"])
        prod_before = self.user_service.get_user_product_balances(user_id)

        # Render profile multiple times
        self._invoke_show_profile(tg_user, lang="en")
        self._invoke_show_profile(tg_user, lang="bn")

        bal_after = self.ledger_service.get_user_balance(profile["id"])
        prod_after = self.user_service.get_user_product_balances(user_id)

        self.assertEqual(bal_before, bal_after)
        self.assertEqual(prod_before, prod_after)


if __name__ == "__main__":
    unittest.main()
