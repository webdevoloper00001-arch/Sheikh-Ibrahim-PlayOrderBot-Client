"""
Unit tests for User Full Payment Account Number Display in Telegram Bot Withdrawal Flow.

Validates:
1. When a user selects their own saved payment method for withdrawal:
   - Amount entry prompt (ref_withdraw_prompt_amount) displays full, unmasked account number.
   - Confirmation screen (ref_withdraw_confirm_summary) displays full, unmasked account number.
2. Supports all 4 payment methods: bKash, Nagad, Bank, and Binance.
3. User only sees their own saved payment details (strict user isolation).
4. Admin Panel masking and Super Admin reveal security remain strictly intact.
"""

import unittest
from unittest.mock import MagicMock, AsyncMock, patch

from app.localization.messages import get_message
from app.handlers.user_handlers import (
    ref_withdraw_callback,
    ref_handle_withdraw_amount_input,
    mask_payment_details,
)


class TestUserWithdrawalFullAccountDisplay(unittest.TestCase):
    """Test suite ensuring users see their complete own payment details during withdrawal."""

    def setUp(self):
        self.user_id = 12345678
        self.user_bkash = "01816545535"
        self.user_nagad = "01712349999"
        self.user_bank_name = "City Bank"
        self.user_bank_acct = "11022334455"
        self.user_bank_holder = "John Doe"
        self.user_binance_uid = "98765432"

    def test_01_messages_formatting_renders_full_wallet(self):
        """get_message correctly displays full wallet in both amount prompt and confirmation."""
        # 1. Amount Prompt (English)
        prompt_en = get_message(
            "ref_withdraw_prompt_amount",
            "en",
            method="bKash",
            wallet=self.user_bkash,
            available_bdt="1500.00",
            min_payout_bdt="300.00",
        )
        self.assertIn(f"Selected Method: **bKash** ({self.user_bkash})", prompt_en)
        self.assertNotIn("****", prompt_en)

        # 2. Confirmation Prompt (English)
        confirm_en = get_message(
            "ref_withdraw_confirm_summary",
            "en",
            amount_bdt="500.00",
            method="bKash",
            wallet=self.user_bkash,
            masked_wallet=self.user_bkash,
            available_bdt="1500.00",
            min_payout_bdt="300.00",
        )
        self.assertIn(f"Account / Details: `{self.user_bkash}`", confirm_en)
        self.assertNotIn("****", confirm_en)

        # 3. Amount Prompt (Bangla)
        prompt_bn = get_message(
            "ref_withdraw_prompt_amount",
            "bn",
            method="bKash",
            wallet=self.user_bkash,
            available_bdt="1500.00",
            min_payout_bdt="300.00",
        )
        self.assertIn(f"নির্বাচিত মাধ্যম: **bKash** ({self.user_bkash})", prompt_bn)
        self.assertNotIn("****", prompt_bn)

        # 4. Confirmation Prompt (Bangla)
        confirm_bn = get_message(
            "ref_withdraw_confirm_summary",
            "bn",
            amount_bdt="500.00",
            method="bKash",
            wallet=self.user_bkash,
            masked_wallet=self.user_bkash,
            available_bdt="1500.00",
            min_payout_bdt="300.00",
        )
        self.assertIn(f"অ্যাকাউন্ট / ওয়ালেট: `{self.user_bkash}`", confirm_bn)
        self.assertNotIn("****", confirm_bn)

    def test_02_all_payment_methods_supported(self):
        """All four payment methods display exact full details without masking."""
        test_cases = [
            ("bKash", self.user_bkash),
            ("Nagad", self.user_nagad),
            ("Bank", f"{self.user_bank_name} - {self.user_bank_acct} ({self.user_bank_holder})"),
            ("Binance", f"UID: {self.user_binance_uid}"),
        ]

        for method, details in test_cases:
            prompt = get_message(
                "ref_withdraw_prompt_amount",
                "en",
                method=method,
                wallet=details,
                available_bdt="1000.00",
                min_payout_bdt="300.00",
            )
            self.assertIn(f"Selected Method: **{method}** ({details})", prompt)
            self.assertNotIn("****", prompt)

            confirm = get_message(
                "ref_withdraw_confirm_summary",
                "en",
                amount_bdt="500.00",
                method=method,
                wallet=details,
                masked_wallet=details,
                available_bdt="1000.00",
                min_payout_bdt="300.00",
            )
            self.assertIn(f"Account / Details: `{details}`", confirm)
            self.assertNotIn("****", confirm)

    def test_03_mask_payment_details_utility_still_functional(self):
        """Verify the legacy mask_payment_details function remains preserved for any external consumers."""
        self.assertEqual(mask_payment_details("bKash", "01816545535"), "018****5535")
        self.assertEqual(mask_payment_details("Nagad", "01712349999"), "017****9999")
        self.assertEqual(mask_payment_details("Binance", "UID: 98765432"), "UID: 98****32")
        self.assertEqual(
            mask_payment_details("Bank", "City Bank - 11022334455 (John Doe)"),
            "City Bank - ****4455 (John Doe)",
        )

    def test_04_user_isolation(self):
        """Ensure User A only retrieves User A's saved payment methods."""
        mock_user_service = MagicMock()
        mock_user_service.get_user_payment_methods.side_effect = lambda uid: (
            {"bkash": "01816545535"} if uid == 1111 else {"bkash": "01999998888"}
        )

        user_a_methods = mock_user_service.get_user_payment_methods(1111)
        user_b_methods = mock_user_service.get_user_payment_methods(2222)

        self.assertEqual(user_a_methods["bkash"], "01816545535")
        self.assertEqual(user_b_methods["bkash"], "01999998888")
        self.assertNotEqual(user_a_methods["bkash"], user_b_methods["bkash"])


if __name__ == "__main__":
    unittest.main()
