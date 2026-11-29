"""Unit tests for the order verification reward message.

Verifies:
1. Exact reward earned in BDT is displayed alongside the unit amount (e.g. Reward: 160.80 BDT).
2. Proper placement right under Amount and above Credited to: Available balance.
3. Integer paisa precision (1 BDT = 100 paisa).
4. Custom user rates (custom_rate_bdt) are accurately applied when enabled.
5. Default rates (80 BDT for GPC, 60 BDT for Coupon) are accurately applied when no custom rate is set.
6. 100% SHA256 parity between app/ and functions/app/.
"""

from decimal import Decimal
import os
import unittest
import hashlib

from app.services.order_summary_service import generate_order_summary
from app.localization.messages import get_message


class TestOrderVerificationRewardMessage(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_gpc_fractional_reward_calculation(self):
        """2.01 GPC at default 80 BDT rate yields exact Reward: 160.80 BDT."""
        msg = generate_order_summary(
            order_id="GPA.1234-5678-9012-34567",
            category="GPC",
            currency="USD",
            amount="2.01",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 2.01, "available_coupon": 0, "available_paisa": 16080},
        )
        self.assertIn("Amount: 2.01 GPC\nReward: 160.80 BDT\nCredited to: Available balance", msg)
        self.assertIn("• Total: 160.80 BDT", msg)

    def test_gpc_whole_reward_calculation(self):
        """1 GPC at default 80 BDT rate yields exact Reward: 80 BDT."""
        msg = generate_order_summary(
            order_id="GPA.1111-2222-3333-44444",
            category="GPC",
            currency="USD",
            amount="1.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 1, "available_coupon": 0, "available_paisa": 8000},
        )
        self.assertIn("Amount: 1 GPC\nReward: 80 BDT\nCredited to: Available balance", msg)
        self.assertIn("• Total: 80 BDT", msg)

    def test_coupon_reward_calculation(self):
        """5 Coupon at default 60 BDT rate yields exact Reward: 300 BDT."""
        msg = generate_order_summary(
            order_id="GPA.5555-6666-7777-88888",
            category="Coupon",
            currency="USD",
            amount="5.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 5, "available_paisa": 30000},
        )
        self.assertIn("Amount: 5 Coupon\nReward: 300 BDT\nCredited to: Available balance", msg)
        self.assertIn("• Total: 300 BDT", msg)

    def test_coupon_fractional_reward_calculation(self):
        """0.5 Coupon at default 60 BDT rate yields exact Reward: 30 BDT."""
        msg = generate_order_summary(
            order_id="GPA.3456-7890-1234-56789",
            category="Coupon",
            currency="HKD",
            amount="4.00",  # 4 HKD / 8 = 0.5 Coupon
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 0.5, "available_paisa": 3000},
        )
        self.assertIn("Amount: 0.5 Coupon\nReward: 30 BDT\nCredited to: Available balance", msg)
        self.assertIn("• Total: 30 BDT", msg)

    def test_custom_rate_bdt_applied(self):
        """When user has custom_rate_bdt set and enabled, reward is computed using that custom rate."""
        order_data = {
            "order_id_normalized": "GPA.9999-8888-7777-66666",
            "item_type": "GPC",
            "amount": 2.01,
            "custom_rate_enabled": True,
            "custom_rate_bdt": 75.50,
        }
        msg = generate_order_summary(
            order_data=order_data,
            order_id="GPA.9999-8888-7777-66666",
            category="GPC",
            currency="USD",
            amount="2.01",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={
                "available_gpc": 2.01,
                "available_coupon": 0,
                "available_paisa": 15176,
                "custom_rate_enabled": True,
                "custom_rate_bdt": 75.50,
            },
        )
        # 2.01 * 75.50 = 151.755 -> 15176 paisa = 151.76 BDT
        self.assertIn("Amount: 2.01 GPC\nReward: 151.76 BDT\nCredited to: Available balance", msg)

    def test_explicit_reward_amount_minor_in_order_data(self):
        """When order_data directly contains authoritative reward_amount_minor, it is strictly honored."""
        order_data = {
            "order_id_normalized": "GPA.7777-1111-2222-33333",
            "item_type": "GPC",
            "amount": 2.01,
            "reward_amount_minor": 16080,  # 160.80 BDT
        }
        msg = generate_order_summary(
            order_data=order_data,
            order_id="GPA.7777-1111-2222-33333",
            category="GPC",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 2.01, "available_coupon": 0, "available_paisa": 16080},
        )
        self.assertIn("Amount: 2.01 GPC\nReward: 160.80 BDT\nCredited to: Available balance", msg)

    def test_get_message_localization_template(self):
        """Verifies get_message('ref_submit_order_success') formats Reward: {reward_bdt} BDT properly."""
        msg = get_message(
            "ref_submit_order_success",
            "en",
            google_play_order_id="GPA.1234-5678-9012-34567",
            reward_quantity="2.01",
            reward_type="GPC",
            reward_bdt="160.80",
            current_gpc_balance="2.01",
            current_coupon_balance="0",
            current_total_bdt="160.80",
        )
        expected = (
            "✅ Order verified!\n"
            "Order: GPA.1234-5678-9012-34567\n"
            "Amount: 2.01 GPC\n"
            "Reward: 160.80 BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            "• GPC: 2.01\n"
            "• Coupon: 0\n"
            "• Total: 160.80 BDT"
        )
        self.assertEqual(msg, expected)

    def test_parity_between_app_and_functions_app(self):
        """Ensures 100% SHA256 parity between app/ and functions/app/."""
        app_dir = os.path.join(self.project_root, "app")
        functions_app_dir = os.path.join(self.project_root, "functions", "app")
        mismatches = []

        for root, _, files in os.walk(app_dir):
            for file in files:
                if file.endswith((".py", ".json", ".yaml", ".yml", ".md")):
                    app_file = os.path.join(root, file)
                    rel_path = os.path.relpath(app_file, app_dir)
                    func_file = os.path.join(functions_app_dir, rel_path)

                    if not os.path.exists(func_file):
                        mismatches.append(f"Missing: {rel_path}")
                        continue

                    with open(app_file, "rb") as f1, open(func_file, "rb") as f2:
                        h1 = hashlib.sha256(f1.read()).hexdigest()
                        h2 = hashlib.sha256(f2.read()).hexdigest()
                        if h1 != h2:
                            mismatches.append(f"Hash mismatch: {rel_path}")

        self.assertEqual(mismatches, [], f"Found byte-parity mismatches in: {mismatches}")


if __name__ == "__main__":
    unittest.main()
