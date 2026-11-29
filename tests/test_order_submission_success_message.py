"""
Unit Tests for Client Bot Order Submission Success Message.
Verifies the exact 9-line Telegram layout across 8 core scenarios:
1. Successful GPC order.
2. Successful Coupon order.
3. Fractional Coupon reward (e.g., 0.5 Coupon).
4. Non-USD currency conversion (HKD, SAR, JPY).
5. User with zero previous balance.
6. User with existing balances.
7. Duplicate order rejection.
8. Failed verification rejection.
"""

from decimal import Decimal
import unittest
from unittest.mock import MagicMock

from app.services.order_summary_service import generate_order_summary, SECTION_DIVIDER
from app.services.gpc_coupon_service import CURRENCY_CONVERSION_RATIOS


class TestOrderSubmissionSuccessMessage(unittest.TestCase):
    """Verifies Telegram Order Submission messages adhere strictly to the clean layout specification."""

    def test_scenario_01_successful_gpc_order(self):
        """Scenario 1: Successful GPC order formats cleanly with fresh balance."""
        msg = generate_order_summary(
            order_id="GPA.1234-5678-9012-34567",
            category="GPC",
            currency="USD",
            amount="10.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 10, "available_coupon": 0, "available_paisa": 80000},
        )
        expected = (
            "✅ Order verified!\n"
            "Order: GPA.1234-5678-9012-34567\n"
            "Amount: 10 GPC\n"
            "Reward: 800 BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            "• GPC: 10\n"
            "• Coupon: 0\n"
            "• Total: 800 BDT"
        )
        self.assertEqual(msg, expected)
        self.assertNotIn(SECTION_DIVIDER, msg)
        self.assertNotIn("ORDER SUMMARY", msg)
        self.assertNotIn("Pending", msg)

    def test_scenario_02_successful_coupon_order(self):
        """Scenario 2: Successful Coupon order formats cleanly with fresh balance."""
        msg = generate_order_summary(
            order_id="GPA.2345-6789-0123-45678",
            category="Coupon",
            currency="USD",
            amount="5.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 5, "available_paisa": 30000},
        )
        expected = (
            "✅ Order verified!\n"
            "Order: GPA.2345-6789-0123-45678\n"
            "Amount: 5 Coupon\n"
            "Reward: 300 BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            "• GPC: 0\n"
            "• Coupon: 5\n"
            "• Total: 300 BDT"
        )
        self.assertEqual(msg, expected)

    def test_scenario_03_fractional_coupon_reward(self):
        """Scenario 3: Fractional Coupon reward (e.g. 0.5 Coupon from 4 HKD)."""
        msg = generate_order_summary(
            order_id="GPA.3456-7890-1234-56789",
            category="Coupon",
            currency="HKD",
            amount="4.00",  # 4 HKD / 8 = 0.5 Coupon
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 0.5, "available_paisa": 3000},
        )
        expected = (
            "✅ Order verified!\n"
            "Order: GPA.3456-7890-1234-56789\n"
            "Amount: 0.5 Coupon\n"
            "Reward: 30 BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            "• GPC: 0\n"
            "• Coupon: 0.5\n"
            "• Total: 30 BDT"
        )
        self.assertEqual(msg, expected)

    def test_scenario_04_non_usd_currency_conversions(self):
        """Scenario 4: Non-USD conversions (HKD 8:1, SAR 4:1, JPY 100:1) calculated accurately without exposing math."""
        # 4a: HKD 80 -> 10 GPC
        msg_hkd = generate_order_summary(
            order_id="GPA.4567-HKD",
            category="GPC",
            currency="HKD",
            amount="80.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 10, "available_coupon": 0, "available_paisa": 80000},
        )
        self.assertIn("Amount: 10 GPC", msg_hkd)
        self.assertIn("• Total: 800 BDT", msg_hkd)
        self.assertNotIn("8 HKD = 1 GPC", msg_hkd)
        self.assertNotIn("80 ÷ 8", msg_hkd)

        # 4b: SAR 40 -> 10 Coupon
        msg_sar = generate_order_summary(
            order_id="GPA.4567-SAR",
            category="Coupon",
            currency="SAR",
            amount="40.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 10, "available_paisa": 60000},
        )
        self.assertIn("Amount: 10 Coupon", msg_sar)
        self.assertIn("• Total: 600 BDT", msg_sar)

        # 4c: JPY 1000 -> 10 GPC
        msg_jpy = generate_order_summary(
            order_id="GPA.4567-JPY",
            category="GPC",
            currency="JPY",
            amount="1000",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 10, "available_coupon": 0, "available_paisa": 80000},
        )
        self.assertIn("Amount: 10 GPC", msg_jpy)
        self.assertIn("• Total: 800 BDT", msg_jpy)

    def test_scenario_05_user_with_zero_previous_balance(self):
        """Scenario 5: User with zero previous balance receives exact post-credit balance."""
        msg = generate_order_summary(
            order_id="GPA.5678-NEW-USER",
            category="GPC",
            currency="USD",
            amount="1.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 1, "available_coupon": 0, "available_paisa": 8000},
        )
        self.assertIn("• GPC: 1", msg)
        self.assertIn("• Coupon: 0", msg)
        self.assertIn("• Total: 80 BDT", msg)

    def test_scenario_06_user_with_existing_balances(self):
        """Scenario 6: User with existing balance (e.g. 5 GPC + 10 Coupon) adds 5 GPC -> 10 GPC + 10 Coupon."""
        # Existing: 5 GPC (400 BDT) + 10 Coupon (600 BDT) = 1000 BDT
        # After 5 GPC credit: 10 GPC (800 BDT) + 10 Coupon (600 BDT) = 1400 BDT
        msg = generate_order_summary(
            order_id="GPA.6789-EXISTING",
            category="GPC",
            currency="USD",
            amount="5.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 10, "available_coupon": 10, "available_paisa": 140000},
        )
        expected = (
            "✅ Order verified!\n"
            "Order: GPA.6789-EXISTING\n"
            "Amount: 5 GPC\n"
            "Reward: 400 BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            "• GPC: 10\n"
            "• Coupon: 10\n"
            "• Total: 1400 BDT"
        )
        self.assertEqual(msg, expected)

    def test_scenario_07_duplicate_order_rejection(self):
        """Scenario 7: Duplicate order rejection displays clean failure message."""
        msg = generate_order_summary(
            order_id="GPA.7890-DUPLICATE",
            category="Coupon",
            currency="USD",
            amount="5.00",
            status="REJECTED",
            rejection_reason="Duplicate order ID: this purchase was already credited.",
        )
        self.assertIn("❌ Order Verification Failed", msg)
        self.assertIn("Duplicate order ID: this purchase was already credited.", msg)
        self.assertNotIn("✅ Order verified!", msg)
        self.assertNotIn("Credited to: Available balance", msg)
        self.assertNotIn(SECTION_DIVIDER, msg)

    def test_scenario_08_failed_verification_rejection(self):
        """Scenario 8: Failed verification (e.g. order older than 30 days) displays clean rejection."""
        msg = generate_order_summary(
            order_id="GPA.8901-EXPIRED",
            category="GPC",
            currency="USD",
            amount="10.00",
            status="REJECTED",
            rejection_reason="Purchase date is older than 30 days. Only purchases made within the last 30 days are eligible.",
        )
        self.assertIn("❌ Order Verification Failed", msg)
        self.assertIn("Purchase date is older than 30 days.", msg)
        self.assertNotIn("✅ Order verified!", msg)


if __name__ == "__main__":
    unittest.main()
