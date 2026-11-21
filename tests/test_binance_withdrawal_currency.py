"""
Unit and regression test suite for Payment-Method-Based Withdrawal Currency in PlayOrderBot Client.
Verifies all requirements:
1. Binance withdrawal converts eligible BDT amount into USDT at fixed rate: 129 BDT = 1 USDT.
2. Formula: USDT Amount = Eligible BDT Amount / 129.
3. Confirmation message displays original BDT amount, conversion rate (129 BDT = 1 USDT), and calculated USDT amount.
4. Clearly identifies payout currency as USDT.
5. Consistent Decimal precision (2 decimal places, ROUND_HALF_UP).
6. Preserves original BDT amount in authoritative ledger and transaction records.
7. Stores / displays calculated USDT payout amount in withdrawal record and history.
8. Other withdrawal methods (bKash, Nagad, Bank) keep currency in BDT without conversion rate.
9. Financial safety: applies conversion only for Binance, does not change underlying BDT balance.
10. Preserves minimum requirements (300 BDT), reservation, rejection restoration, and PDF reporting.
"""

from decimal import Decimal
import io
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.firestore_repo import FirestoreRepository
from app.handlers.user_handlers import (
    ref_handle_withdraw_amount_input,
    ref_payment_history_callback,
    ref_withdraw_callback,
    withdraw_amount_received,
)
from app.localization.messages import get_message
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import (
    BINANCE_USDT_CONVERSION_RATE,
    PayoutService,
    calculate_binance_usdt,
)
from app.services.pdf_service import PdfService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


def run_async(coro):
    """Synchronously drives a coroutine."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestBinanceWithdrawalCurrency(unittest.TestCase):
    """Comprehensive test cases for Binance USDT withdrawal currency conversion."""

    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(firestore_repo=self.repo)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.order_service = OrderService(firestore_repo=self.repo, ledger_service=self.ledger_service)
        self.payout_service = PayoutService(firestore_repo=self.repo, ledger_service=self.ledger_service)
        self.settings_service = SettingsService(firestore_repo=self.repo)

        self.uid = 998877
        self.user_service.get_or_create_user(self.uid, "crypto_trader", "CryptoTrader")

    def _setup_context(self, user_data=None):
        ctx = MagicMock()
        ctx.user_data = user_data if user_data is not None else {"lang": "en"}
        ctx.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
        }
        return ctx

    def test_01_binance_conversion_math(self):
        """Verifies fixed rate 129 BDT = 1 USDT and rounding to 2 decimals."""
        self.assertEqual(BINANCE_USDT_CONVERSION_RATE, Decimal("129"))

        # 1290 BDT / 129 = 10.00 USDT
        self.assertEqual(calculate_binance_usdt(1290), Decimal("10.00"))
        self.assertEqual(calculate_binance_usdt("1290.00"), Decimal("10.00"))

        # 129 BDT / 129 = 1.00 USDT
        self.assertEqual(calculate_binance_usdt(129), Decimal("1.00"))

        # 500 BDT / 129 = 3.87596899... -> 3.88 USDT (ROUND_HALF_UP)
        self.assertEqual(calculate_binance_usdt(500), Decimal("3.88"))

        # 300 BDT / 129 = 2.32558... -> 2.33 USDT (ROUND_HALF_UP)
        self.assertEqual(calculate_binance_usdt(300), Decimal("2.33"))

        # 2580 BDT / 129 = 20.00 USDT
        self.assertEqual(calculate_binance_usdt(2580), Decimal("20.00"))

    def test_02_binance_request_payout_creates_usdt_record(self):
        """Binance payout request stores payout_currency=USDT, payout_amount_usdt, and preserves BDT in ledger."""
        # Credit user 1290 BDT (129000 paisa)
        self.repo.atomic_credit_order(self.uid, "GPA.BINANCE-01", 129000, "GPC", order_updates={"list_price": 10})

        ok, reason, payout = self.payout_service.request_payout(
            user_id=self.uid,
            amount_paisa=129000,
            payment_method="Binance",
            recipient_wallet="88991122",
        )
        self.assertTrue(ok, f"Request failed: {reason}")
        self.assertIsNotNone(payout)

        # Authoritative currency in ledger remains BDT
        self.assertEqual(payout.get("currency"), "BDT")
        self.assertEqual(payout.get("amount_minor"), 129000)

        # Calculated payout is USDT
        self.assertEqual(payout.get("payout_currency"), "USDT")
        self.assertEqual(payout.get("payout_amount_usdt"), 10.0)
        self.assertEqual(payout.get("conversion_rate"), 129.0)

        # Verify ledger balance: available balance is 0, reserved is 129000 paisa (1290 BDT)
        bal = self.ledger_service.get_user_balance(self.uid)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["reserved_paisa"], 129000)

    def test_03_bkash_request_payout_retains_bdt_currency(self):
        """bKash payout request retains BDT currency without USDT conversion rate."""
        self.repo.atomic_credit_order(self.uid, "GPA.BKASH-01", 50000, "GPC", order_updates={"list_price": 5})

        ok, reason, payout = self.payout_service.request_payout(
            user_id=self.uid,
            amount_paisa=50000,
            payment_method="bKash",
            recipient_wallet="01711223344",
        )
        self.assertTrue(ok, f"Request failed: {reason}")
        self.assertEqual(payout.get("currency"), "BDT")
        self.assertEqual(payout.get("payout_currency"), "BDT")
        self.assertIsNone(payout.get("payout_amount_usdt"))
        self.assertIsNone(payout.get("conversion_rate"))

    def test_04_nagad_and_bank_retain_bdt_currency(self):
        """Nagad and Bank payout requests retain BDT currency without USDT conversion."""
        # Nagad
        uid_nagad = 998878
        self.user_service.get_or_create_user(uid_nagad, "nagad_user", "NagadUser")
        self.repo.atomic_credit_order(uid_nagad, "GPA.NAGAD-01", 60000, "GPC", order_updates={"list_price": 6})
        ok_n, _, payout_n = self.payout_service.request_payout(
            user_id=uid_nagad,
            amount_paisa=60000,
            payment_method="Nagad",
            recipient_wallet="01811223344",
        )
        self.assertTrue(ok_n)
        self.assertEqual(payout_n.get("payout_currency"), "BDT")
        self.assertIsNone(payout_n.get("payout_amount_usdt"))
        self.assertIsNone(payout_n.get("conversion_rate"))

        # Bank
        uid_bank = 998879
        self.user_service.get_or_create_user(uid_bank, "bank_user", "BankUser")
        self.repo.atomic_credit_order(uid_bank, "GPA.BANK-01", 100000, "GPC", order_updates={"list_price": 10})
        ok_b, _, payout_b = self.payout_service.request_payout(
            user_id=uid_bank,
            amount_paisa=100000,
            payment_method="Bank",
            recipient_wallet="City Bank - AC 123456789",
        )
        self.assertTrue(ok_b)
        self.assertEqual(payout_b.get("payout_currency"), "BDT")
        self.assertIsNone(payout_b.get("payout_amount_usdt"))
        self.assertIsNone(payout_b.get("conversion_rate"))

    def test_05_binance_confirmation_screen_displays_required_fields(self):
        """When selecting Binance, confirmation message contains original BDT, 129 BDT = 1 USDT, calculated USDT, and USDT currency."""
        # Credit 1290 BDT
        self.repo.atomic_credit_order(self.uid, "GPA.BINANCE-CONF", 129000, "GPC", order_updates={"list_price": 10})
        self.user_service.set_user_payment_method(self.uid, "binance", "88991122")

        mock_query = AsyncMock()
        mock_query.data = "withdraw_select:binance"
        update = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_query)
        ctx = self._setup_context(user_data={"lang": "en"})

        run_async(ref_withdraw_callback(update, ctx))

        text = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("1290.00 BDT", text)
        self.assertIn("129 BDT = 1 USDT", text)
        self.assertIn("10.00 USDT", text)
        self.assertIn("USDT", text)
        self.assertIn("Binance", text)

    def test_06_bkash_confirmation_screen_has_no_usdt_or_rate(self):
        """When selecting bKash, confirmation message does NOT contain USDT or conversion rate."""
        self.repo.atomic_credit_order(self.uid, "GPA.BKASH-CONF", 50000, "GPC", order_updates={"list_price": 5})
        self.user_service.set_user_payment_method(self.uid, "bkash", "01711223344")

        mock_query = AsyncMock()
        mock_query.data = "withdraw_select:bkash"
        update = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_query)
        ctx = self._setup_context(user_data={"lang": "en"})

        run_async(ref_withdraw_callback(update, ctx))

        text = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("500.00 BDT", text)
        self.assertNotIn("USDT", text)
        self.assertNotIn("129 BDT = 1 USDT", text)

    def test_07_binance_success_message_displays_usdt_payout(self):
        """After confirming Binance withdrawal, success message displays original BDT, rate, and USDT payout."""
        self.repo.atomic_credit_order(self.uid, "GPA.BINANCE-SUCC", 129000, "GPC", order_updates={"list_price": 10})

        mock_query = AsyncMock()
        mock_query.data = "withdraw_confirm"
        update = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_query)
        ctx = self._setup_context(user_data={
            "lang": "en",
            "withdraw_method": "Binance",
            "withdraw_wallet": "88991122",
            "withdraw_amount_paisa": 129000,
        })

        run_async(ref_withdraw_callback(update, ctx))

        text = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("1290.00", text)
        self.assertIn("BDT", text)
        self.assertIn("129 BDT = 1 USDT", text)
        self.assertIn("10.00 USDT", text)
        self.assertIn("USDT", text)
        self.assertIn("Binance", text)

    def test_08_payment_history_shows_usdt_for_binance_only(self):
        """Payment history shows **{amt} BDT ({usdt} USDT)** for Binance and **{amt} BDT** for bKash."""
        # Credit and create Binance payout
        self.repo.atomic_credit_order(self.uid, "GPA.HIST-BIN", 129000, "GPC", order_updates={"list_price": 10})
        self.payout_service.request_payout(self.uid, 129000, "Binance", "88991122")

        # Mark paid
        active = self.payout_service.get_user_active_payout(self.uid)
        self.repo.atomic_complete_payout(active["payout_code"], admin_telegram_id=1, payment_reference="TRX-BIN-01")

        # Credit and create bKash payout
        self.repo.atomic_credit_order(self.uid, "GPA.HIST-BKS", 50000, "GPC", order_updates={"list_price": 5})
        self.payout_service.request_payout(self.uid, 50000, "bKash", "01711223344")

        # Check pay_history:last5
        mock_query = AsyncMock()
        mock_query.data = "pay_history:last5"
        update = MagicMock(effective_user=MagicMock(id=self.uid, first_name="CryptoTrader"), callback_query=mock_query)
        ctx = self._setup_context(user_data={"lang": "en"})

        run_async(ref_payment_history_callback(update, ctx))

        text = mock_query.edit_message_text.call_args[0][0]
        # Binance line contains both BDT and USDT
        self.assertIn("1290.00 BDT (10.00 USDT)", text)
        # bKash line contains only BDT
        self.assertIn("500.00 BDT** via bKash", text)

    def test_09_all_payments_pdf_shows_usdt_for_binance(self):
        """Completed payments PDF report shows Currency=USDT and USDT amount for Binance, BDT for bKash."""
        payouts = [
            {
                "amount_minor": 129000,
                "currency": "BDT",
                "payout_currency": "USDT",
                "payout_amount_usdt": 10.0,
                "conversion_rate": 129.0,
                "payment_method": "Binance",
                "payment_reference": "TRX-BIN-99",
                "status": "PAID",
                "created_at": "2026-11-21 10:00:00",
            },
            {
                "amount_minor": 50000,
                "currency": "BDT",
                "payout_currency": "BDT",
                "payout_amount_usdt": None,
                "conversion_rate": None,
                "payment_method": "bKash",
                "payment_reference": "TRX-BKS-99",
                "status": "PAID",
                "created_at": "2026-11-21 09:00:00",
            },
        ]
        pdf_bytes = PdfService.generate_all_payments_pdf("CryptoTrader", self.uid, payouts)
        self.assertTrue(len(pdf_bytes) > 0)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        # Verify text elements inside PDF
        pdf_str = pdf_bytes.decode("latin1", errors="ignore")
        self.assertIn("USDT", pdf_str)
        self.assertIn("10.00", pdf_str)
        self.assertIn("500.00", pdf_str)
        self.assertIn("BDT", pdf_str)

    def test_10_multilingual_binance_confirmation(self):
        """Tests Binance confirmation message in English, Bengali, and Chinese."""
        for lang in ("en", "bn", "zh"):
            msg = get_message(
                "ref_withdraw_confirm_summary_binance",
                lang,
                amount_bdt="1290.00",
                amount_usdt="10.00",
                method="Binance",
                masked_wallet="8899****",
                available_bdt="1290.00",
                min_payout_bdt="300.00",
            )
            self.assertIn("1290.00 BDT", msg)
            self.assertIn("129 BDT = 1 USDT", msg)
            self.assertIn("10.00 USDT", msg)
            self.assertIn("USDT", msg)
            self.assertIn("Binance", msg)

    def test_11_minimum_balance_and_rejection_safety(self):
        """Balance below 300 BDT is blocked, and rejecting payout restores original BDT balance."""
        # 250 BDT is below 300 BDT minimum
        self.repo.atomic_credit_order(self.uid, "GPA.LOW-01", 25000, "GPC", order_updates={"list_price": 2.5})
        ok, reason, _ = self.payout_service.request_payout(self.uid, 25000, "Binance", "88991122")
        self.assertFalse(ok)
        self.assertIn("MIN_PAYOUT_ERROR", reason)

        # Credit up to 1290 BDT
        self.repo.atomic_credit_order(self.uid, "GPA.RESTORE-01", 104000, "GPC", order_updates={"list_price": 10.4})
        ok, _, payout = self.payout_service.request_payout(self.uid, 129000, "Binance", "88991122")
        self.assertTrue(ok)
        code = payout["payout_code"]

        # Reject payout
        ok_rej, _ = self.repo.atomic_reject_payout(code, admin_telegram_id=1, review_note="User requested cancellation")
        self.assertTrue(ok_rej)

        # User's BDT balance is fully restored to 129000 paisa (1290 BDT)
        bal = self.ledger_service.get_user_balance(self.uid)
        self.assertEqual(bal["available_paisa"], 129000)
        self.assertEqual(bal["reserved_paisa"], 0)

    def test_12_format_admin_payout_details(self):
        """Admin payout details for Binance includes Payout Currency and Calculated Payout."""
        binance_payout = {
            "payout_code": "PAY-TESTBIN01",
            "user_name": "CryptoTrader",
            "telegram_id": self.uid,
            "amount_minor": 129000,
            "payment_method": "Binance",
            "recipient_wallet": "88991122",
            "status": "REQUESTED",
            "payout_currency": "USDT",
            "payout_amount_usdt": 10.0,
            "conversion_rate": 129.0,
            "created_at": "2026-11-21 10:00:00",
        }
        details_bin = self.payout_service.format_admin_payout_details(binance_payout)
        self.assertIn("Payout Currency:** USDT", details_bin)
        self.assertIn("Calculated Payout:** 10.00 USDT (Rate: 129 BDT = 1 USDT)", details_bin)
        self.assertIn("Amount:** 1290.00 BDT", details_bin)

        bkash_payout = {
            "payout_code": "PAY-TESTBKS01",
            "user_name": "CryptoTrader",
            "telegram_id": self.uid,
            "amount_minor": 50000,
            "payment_method": "bKash",
            "recipient_wallet": "01711223344",
            "status": "REQUESTED",
            "payout_currency": "BDT",
            "created_at": "2026-11-21 10:00:00",
        }
        details_bks = self.payout_service.format_admin_payout_details(bkash_payout)
        self.assertNotIn("USDT", details_bks)
        self.assertIn("Amount:** 500.00 BDT", details_bks)


if __name__ == "__main__":
    unittest.main()
