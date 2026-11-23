"""
PlayOrderBot Client — ৳50 Minimum Withdrawal Test Suite

Validates:
1. Exact boundary: ৳49.99 rejects, ৳50.00 accepts, ৳50.01 accepts, ৳300.00 accepts.
2. Full available balance withdrawal above/equal to 50 BDT.
3. Atomic reservation and balance deduction in double-entry ledger.
4. Cancellation and reserved balance restoration.
5. All payment methods supported (bKash, Nagad, Bank, CellFin, Binance).
6. Binance conversion (129 BDT = 1 USDT, 2 decimals, ROUND_HALF_UP).
7. Independence from reward rates and currency conversion settings.
"""

from decimal import Decimal, ROUND_HALF_UP
import unittest

from app.database.firestore_repo import FirestoreRepository
from app.services.ledger_service import LedgerService
from app.services.payout_service import PayoutService
from app.services.pricing_service import PricingService
from app.services.settings_service import SettingsService, SETTING_DEFINITIONS


class TestMinimumWithdrawal50BDT(unittest.TestCase):
    def setUp(self):
        SettingsService._runtime_settings = {
            k: str(v["default"]) for k, v in SETTING_DEFINITIONS.items()
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.ledger_svc = LedgerService(firestore_repo=self.repo)
        self.pricing_svc = PricingService(firestore_repo=self.repo, settings_service=self.settings_svc)
        self.payout_svc = PayoutService(firestore_repo=self.repo)

        # Create test users with balance
        self.user_id = 7001
        self.repo.get_or_create_user(telegram_id=self.user_id, username="withdraw_tester")
        # Credit user 500.00 BDT (50000 paisa)
        self.repo.atomic_credit_order(user_id=self.user_id, order_code="ORD-INIT-CREDIT", amount_minor=50000)

    def test_01_boundary_below_50_rejected(self):
        """1. ৳49.99 (4999 paisa) is strictly rejected with MIN_PAYOUT_ERROR."""
        ok, msg, p = self.payout_svc.request_payout(
            user_id=self.user_id,
            amount_paisa=4999,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertFalse(ok)
        self.assertIn("MIN_PAYOUT_ERROR", msg)
        self.assertIn("50.00 BDT", msg)
        self.assertIsNone(p)

    def test_02_boundary_exact_50_accepted(self):
        """2. ৳50.00 (5000 paisa) is accepted and reserved."""
        uid = 7002
        self.repo.get_or_create_user(telegram_id=uid, username="exact_50_user")
        self.repo.atomic_credit_order(user_id=uid, order_code="ORD-EXACT-50", amount_minor=5000)
        ok, msg, p = self.payout_svc.request_payout(
            user_id=uid,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertTrue(ok)
        self.assertEqual(p["amount_minor"], 5000)
        bal = self.ledger_svc.get_user_balance(uid)
        self.assertEqual(bal["reserved_paisa"], 5000)
        self.assertEqual(bal["available_paisa"], 0)

    def test_03_boundary_above_50_accepted(self):
        """3. ৳50.01 (5001 paisa) is accepted and reserved."""
        uid = 7003
        self.repo.get_or_create_user(telegram_id=uid, username="above_50_user")
        self.repo.atomic_credit_order(user_id=uid, order_code="ORD-ABOVE-50", amount_minor=5001)
        ok, msg, p = self.payout_svc.request_payout(
            user_id=uid,
            amount_paisa=5001,
            payment_method="Nagad",
            recipient_wallet="01812345678",
        )
        self.assertTrue(ok)
        self.assertEqual(p["amount_minor"], 5001)

    def test_04_300_bdt_accepted(self):
        """4. ৳300.00 (30000 paisa) continues to be accepted seamlessly."""
        uid = 7004
        self.repo.get_or_create_user(telegram_id=uid, username="user_300")
        self.repo.atomic_credit_order(user_id=uid, order_code="ORD-300", amount_minor=30000)
        ok, msg, p = self.payout_svc.request_payout(
            user_id=uid,
            amount_paisa=30000,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertTrue(ok)
        self.assertEqual(p["amount_minor"], 30000)

    def test_05_cancellation_and_balance_restoration(self):
        """5. Rejecting or cancelling withdrawal restores reserved balance to available balance atomically."""
        uid = 7005
        self.repo.get_or_create_user(telegram_id=uid, username="cancel_user")
        self.repo.atomic_credit_order(user_id=uid, order_code="ORD-CANCEL", amount_minor=5000)
        ok, _, p = self.payout_svc.request_payout(
            user_id=uid,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertTrue(ok)
        payout_code = p["payout_code"]

        # Cancel/Reject
        rej_ok, rej_msg = self.payout_svc.admin_process_payout(
            payout_code=payout_code,
            admin_telegram_id=99999,
            decision="REJECTED",
            review_note="User requested cancellation",
        )
        self.assertTrue(rej_ok)

        # Verify balance restored
        bal = self.ledger_svc.get_user_balance(uid)
        self.assertEqual(bal["reserved_paisa"], 0)
        self.assertEqual(bal["available_paisa"], 5000)

    def test_06_all_supported_payment_methods(self):
        """6. All payout methods (bKash, Nagad, Bank, CellFin, Binance) support ৳50 minimum."""
        methods_and_wallets = [
            ("bKash", "01712345678"),
            ("Nagad", "01812345678"),
            ("Bank", "Islami Bank - 20501234567890 (Rahim)"),
            ("CellFin", "01912345678"),
            ("Binance", "UID: 98765432"),
        ]
        for idx, (method, wallet) in enumerate(methods_and_wallets):
            uid = 8000 + idx
            self.repo.get_or_create_user(telegram_id=uid, username=f"user_{method}")
            self.repo.atomic_credit_order(user_id=uid, order_code=f"ORD-CREDIT-{method}", amount_minor=5000)

            ok, msg, p = self.payout_svc.request_payout(
                user_id=uid,
                amount_paisa=5000,
                payment_method=method,
                recipient_wallet=wallet,
                idempotency_key=f"idem_{method}",
            )
            self.assertTrue(ok, f"Failed for {method}: {msg}")
            self.assertEqual(p["payment_method"], method)

    def test_07_binance_usdt_conversion(self):
        """7. Binance conversion: 50 BDT at 129 BDT/USDT gives 0.39 USDT."""
        amount_bdt = Decimal("50.00")
        binance_rate = Decimal("129.00")
        usdt_val = (amount_bdt / binance_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(usdt_val, Decimal("0.39"))

        # 300 BDT at 129 BDT/USDT gives 2.33 USDT
        amount_300 = Decimal("300.00")
        usdt_300 = (amount_300 / binance_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(usdt_300, Decimal("2.33"))

    def test_08_partial_withdrawal_rejected(self):
        """8. Partial withdrawal is strictly rejected when amount != available balance."""
        uid = 7008
        self.repo.get_or_create_user(telegram_id=uid, username="partial_user")
        self.repo.atomic_credit_order(user_id=uid, order_code="ORD-PARTIAL", amount_minor=15000)
        ok, msg, p = self.payout_svc.request_payout(
            user_id=uid,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertFalse(ok)
        self.assertIn("FULL_BALANCE_REQUIRED", msg)
        self.assertIsNone(p)

    def test_09_independence_from_pricing_changes(self):
        """9. Minimum withdrawal threshold remains 50 BDT regardless of reward rates or currency ratios."""
        # Change GPC rate from 80 to 95 BDT
        self.pricing_svc.update_reward_rate("GPC", Decimal("95.00"))
        # Change EUR ratio from 1.09 to 1.25
        self.pricing_svc.update_currency("EUR", ratio=Decimal("1.25"))

        # Minimum payout threshold in settings remains 5000 paisa (50 BDT)
        min_p = self.settings_svc.get_int("min_payout_bdt_paisa")
        self.assertEqual(min_p, 5000)

        # 4999 paisa still fails
        ok, msg, _ = self.payout_svc.request_payout(
            user_id=self.user_id,
            amount_paisa=4999,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertFalse(ok)
        self.assertIn("MIN_PAYOUT_ERROR", msg)


if __name__ == "__main__":
    unittest.main()
