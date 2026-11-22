"""
Test suite verifying the clean text-based My Profile message redesign across all 5 user scenarios.
"""
import unittest
from unittest.mock import MagicMock, patch
from app.localization.messages import get_message

class TestProfileCleanTextRedesignScenarios(unittest.TestCase):
    def setUp(self):
        self.gpc_rate = 80
        self.coupon_rate = 60

    def test_scenario_1_zero_balances_no_payment_methods(self):
        """Scenario 1: User with zero balances and no saved payment methods."""
        user_name = "John Doe"
        telegram_id = "123456789"
        username_display = "@johndoe"
        gpc_bal = 0
        coupon_bal = 0
        total_bal = (gpc_bal * self.gpc_rate) + (coupon_bal * self.coupon_rate)
        ref_gpc = 0
        ref_coupon = 0

        # No payment methods -> payment_methods_section must be empty string
        payment_methods_section = ""

        msg = get_message(
            "profile_card",
            "en",
            user_name=user_name,
            telegram_id=telegram_id,
            gpc_rate=self.gpc_rate,
            coupon_rate=self.coupon_rate,
            username=username_display,
            username_display=username_display,
            gpc_balance=gpc_bal,
            coupon_balance=coupon_bal,
            total_balance=total_bal,
            refunded_gpc=ref_gpc,
            refunded_coupon=ref_coupon,
            payment_methods_section=payment_methods_section,
        )

        # Assert structure
        self.assertIn("👤 Name: John Doe", msg)
        self.assertIn("🆔 Telegram ID: 123456789", msg)
        self.assertIn("💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)", msg)
        self.assertIn("Username: @johndoe", msg)
        self.assertIn("✅ Available:\n• GPC: 0\n• Coupon: 0\n• Total: 0 BDT", msg)
        self.assertIn("Use Withdraw Balance option from menu to get payment.", msg)
        self.assertIn("↩️ Refunded (deducted after a refund):\n• GPC: 0\n• Coupon: 0", msg)

        # Assert Payment Methods is NOT in the message
        self.assertNotIn("💳 Payment Methods:", msg)
        # Assert Pending Payment is NOT in the message
        self.assertNotIn("Pending Payment", msg)
        self.assertNotIn("PENDING PAYMENT", msg)
        self.assertNotIn("USDT", msg)
        # No decorative dividers
        self.assertNotIn("━", msg)

    def test_scenario_2_nonzero_balances(self):
        """Scenario 2: User with non-zero GPC and Coupon balances."""
        user_name = "Alice Wonder"
        telegram_id = "987654321"
        username_display = "@alicew"
        gpc_bal = 15
        coupon_bal = 25
        total_bal = (gpc_bal * self.gpc_rate) + (coupon_bal * self.coupon_rate)
        ref_gpc = 0
        ref_coupon = 0
        payment_methods_section = ""

        msg = get_message(
            "profile_card",
            "en",
            user_name=user_name,
            telegram_id=telegram_id,
            gpc_rate=self.gpc_rate,
            coupon_rate=self.coupon_rate,
            username=username_display,
            username_display=username_display,
            gpc_balance=gpc_bal,
            coupon_balance=coupon_bal,
            total_balance=total_bal,
            refunded_gpc=ref_gpc,
            refunded_coupon=ref_coupon,
            payment_methods_section=payment_methods_section,
        )

        self.assertIn("• GPC: 15", msg)
        self.assertIn("• Coupon: 25", msg)
        self.assertIn("• Total: 2700 BDT", msg)  # 15*80 + 25*60 = 1200 + 1500 = 2700
        self.assertNotIn("Pending Payment", msg)

    def test_scenario_3_saved_payment_methods(self):
        """Scenario 3: User with saved payment methods (bKash, CellFin, Binance)."""
        user_name = "Bob Builder"
        telegram_id = "555666777"
        username_display = "@bob_builder"
        gpc_bal = 10
        coupon_bal = 5
        total_bal = 1100
        ref_gpc = 2
        ref_coupon = 1

        saved_methods = [
            "• bKash: 01712345678 (Personal)",
            "• CellFin (IBBL): 01812345678 (A/C: 2050123456789012)",
            "• Binance Pay: 987654321"
        ]
        payment_methods_section = "\n\n💳 Payment Methods:\n" + "\n".join(saved_methods)

        msg = get_message(
            "profile_card",
            "en",
            user_name=user_name,
            telegram_id=telegram_id,
            gpc_rate=self.gpc_rate,
            coupon_rate=self.coupon_rate,
            username=username_display,
            username_display=username_display,
            gpc_balance=gpc_bal,
            coupon_balance=coupon_bal,
            total_balance=total_bal,
            refunded_gpc=ref_gpc,
            refunded_coupon=ref_coupon,
            payment_methods_section=payment_methods_section,
        )

        self.assertIn("💳 Payment Methods:", msg)
        self.assertIn("• bKash: 01712345678 (Personal)", msg)
        self.assertIn("• CellFin (IBBL): 01812345678 (A/C: 2050123456789012)", msg)
        self.assertIn("• Binance Pay: 987654321", msg)
        self.assertNotIn("Pending Payment", msg)

    def test_scenario_4_hidden_payment_methods_when_empty(self):
        """Scenario 4: User without saved payment methods - Payment Methods section completely hidden."""
        user_name = "Charlie"
        telegram_id = "11223344"
        username_display = "None"
        gpc_bal = 0
        coupon_bal = 0
        total_bal = 0
        ref_gpc = 0
        ref_coupon = 0
        payment_methods_section = ""

        msg = get_message(
            "profile_card",
            "en",
            user_name=user_name,
            telegram_id=telegram_id,
            gpc_rate=self.gpc_rate,
            coupon_rate=self.coupon_rate,
            username=username_display,
            username_display=username_display,
            gpc_balance=gpc_bal,
            coupon_balance=coupon_bal,
            total_balance=total_bal,
            refunded_gpc=ref_gpc,
            refunded_coupon=ref_coupon,
            payment_methods_section=payment_methods_section,
        )

        self.assertNotIn("Payment Methods", msg)
        self.assertNotIn("💳", msg)
        self.assertTrue(msg.endswith("• Coupon: 0"))

    def test_scenario_5_refunded_balances(self):
        """Scenario 5: User with refunded balances."""
        user_name = "David"
        telegram_id = "99887766"
        username_display = "@david99"
        gpc_bal = 5
        coupon_bal = 10
        total_bal = (5 * 80) + (10 * 60)
        ref_gpc = 8
        ref_coupon = 4
        payment_methods_section = "\n\n💳 Payment Methods:\n• Nagad: 01912345678 (Personal)"

        msg = get_message(
            "profile_card",
            "en",
            user_name=user_name,
            telegram_id=telegram_id,
            gpc_rate=self.gpc_rate,
            coupon_rate=self.coupon_rate,
            username=username_display,
            username_display=username_display,
            gpc_balance=gpc_bal,
            coupon_balance=coupon_bal,
            total_balance=total_bal,
            refunded_gpc=ref_gpc,
            refunded_coupon=ref_coupon,
            payment_methods_section=payment_methods_section,
        )

        self.assertIn("↩️ Refunded (deducted after a refund):\n• GPC: 8\n• Coupon: 4", msg)
        self.assertIn("• Nagad: 01912345678 (Personal)", msg)
        self.assertNotIn("Pending Payment", msg)


if __name__ == "__main__":
    unittest.main()
