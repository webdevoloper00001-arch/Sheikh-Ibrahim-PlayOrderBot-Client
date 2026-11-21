"""
PlayOrderBot Client — Dedicated Unit & Integration Tests:
My Profile Redesign, Exact Listed Price Balances, and Removal of Pending Balance.

Verifies:
1. GPC order: Listed Price correctly reflected in GPC balance.
2. Coupon order: Listed Price correctly reflected in Coupon balance.
3. Multiple orders: accumulated Listed Price correctly calculated.
4. Different order statuses: only eligible orders (CREDITED/APPROVED) counted.
5. Refunded order: correct deduction from available balance and addition to refunded balance.
6. Duplicate order: no double counting.
7. Zero balance: correctly displayed.
8. Total BDT: correctly calculated using existing configured rates.
9. Pending Balance: completely absent from Profile.
10. Missing username or payment details: graceful handling.
11. Telegram message formatting and copy functionality (backtick monospace formatting).
"""

from decimal import Decimal
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.handlers.user_handlers import show_profile
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService
from app.services.user_service import UserService


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestProfileRedesignListedPrice(unittest.TestCase):
    """Exhaustive tests for My Profile redesign and exact Listed Price balances."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_profile_redesign.db"
        self.db = Database(self.db_path)
        self.repo = FirestoreRepository(use_mock=True)
        self.ledger_service = LedgerService(self.db, firestore_repo=self.repo)
        self.user_service = UserService(self.db, firestore_repo=self.repo)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)
        self.payout_service = PayoutService(self.db, ledger_service=self.ledger_service, firestore_repo=self.repo)

        self.user_id = 987654321
        self.user_profile = self.user_service.get_or_create_user(
            telegram_id=self.user_id,
            username="trader_john",
            first_name="John Trader",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _render_profile(self, telegram_user=None, lang="en") -> str:
        if telegram_user is None:
            telegram_user = MagicMock(id=self.user_id, username="trader_john", first_name="John", full_name="John Trader")

        mock_query = AsyncMock()
        mock_query.data = "menu:my_profile"
        mock_update = MagicMock(callback_query=mock_query, effective_user=telegram_user, effective_message=None)
        mock_context = MagicMock()
        mock_context.user_data = {"lang": lang}
        mock_context.bot_data = {
            "user_service": self.user_service,
            "ledger_service": self.ledger_service,
            "settings_service": self.settings_service,
            "payout_service": self.payout_service,
        }

        run_async(show_profile(mock_update, mock_context))
        args, kwargs = mock_query.edit_message_text.call_args
        return args[0] if args else kwargs.get("text", "")

    # 1. GPC order: Listed Price correctly reflected in GPC balance
    def test_01_gpc_order_listed_price_in_gpc_balance(self):
        """1. A GPC order with list_price 4.99 adds 4.99 to GPC balance, not 1."""
        ok = self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-GPC-001",
            amount_minor=37500,
            item_type="GPC",
            order_updates={"list_price": 4.99, "currency": "USD"},
        )
        self.assertTrue(ok)

        balances = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(balances["available_gpc"], 4.99)
        self.assertEqual(balances["available_coupon"], 0)

        card = self._render_profile()
        self.assertIn("💎 GPC: `4.99`", card)
        self.assertIn("🎟️ Coupon: `0`", card)

    # 2. Coupon order: Listed Price correctly reflected in Coupon balance
    def test_02_coupon_order_listed_price_in_coupon_balance(self):
        """2. A Coupon order with list_price 10.0 adds 10 to Coupon balance, not 1."""
        ok = self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-CPN-001",
            amount_minor=60000,
            item_type="COUPON",
            order_updates={"list_price": 10.0, "currency": "USD"},
        )
        self.assertTrue(ok)

        balances = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(balances["available_coupon"], 10)
        self.assertEqual(balances["available_gpc"], 0)

        card = self._render_profile()
        self.assertIn("🎟️ Coupon: `10`", card)
        self.assertIn("💎 GPC: `0`", card)

    # 3. Multiple orders: accumulated Listed Price correctly calculated
    def test_03_multiple_orders_accumulate_listed_price(self):
        """3. Multiple orders accumulate exact Listed Price."""
        # 1st order: 5.0 GPC
        self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-GPC-M1",
            amount_minor=37500,
            item_type="GPC",
            order_updates={"list_price": 5.0},
        )
        # 2nd order: 10.0 GPC
        self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-GPC-M2",
            amount_minor=75000,
            item_type="GPC",
            order_updates={"list_price": 10.0},
        )
        # 3rd order: 2.5 Coupon
        self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-CPN-M1",
            amount_minor=15000,
            item_type="COUPON",
            order_updates={"list_price": 2.5},
        )

        balances = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(balances["available_gpc"], 15)
        self.assertEqual(balances["available_coupon"], 2.5)

        card = self._render_profile()
        self.assertIn("💎 GPC: `15`", card)
        self.assertIn("🎟️ Coupon: `2.50`", card)

    # 4. Different order statuses: only eligible orders counted
    def test_04_different_order_statuses_only_eligible_counted(self):
        """4. Ineligible/uncredited orders (PENDING, REJECTED) do not count towards available balance."""
        # Add an eligible approved order
        self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-ELIGIBLE",
            amount_minor=37500,
            item_type="GPC",
            order_updates={"list_price": 5.0},
        )
        # Add an uncredited rejected order
        self.repo._mock_data["orders"]["ORD-INELIGIBLE"] = {
            "order_code": "ORD-INELIGIBLE",
            "user_id": self.user_id,
            "submission_status": "REJECTED",
            "financial_status": "NOT_ELIGIBLE",
            "item_type": "GPC",
            "list_price": 20.0,
        }

        balances = self.user_service.get_user_product_balances(self.user_id)
        # Only the eligible 5.0 GPC is counted, NOT 25.0
        self.assertEqual(balances["available_gpc"], 5)
        # And the uncredited rejected order is NOT counted as refunded
        self.assertEqual(balances["refunded_gpc"], 0)

    # 5. Refunded order: correct deduction from available balance
    def test_05_refunded_order_deduction_and_refund_balance(self):
        """5. Refunding an order deducts its exact list_price from available and adds to refunded."""
        self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-TO-REFUND",
            amount_minor=37500,
            item_type="GPC",
            order_updates={"list_price": 5.0},
        )

        bal_before = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(bal_before["available_gpc"], 5)
        self.assertEqual(bal_before["refunded_gpc"], 0)

        # Admin refunds the order
        ok, msg = self.repo.atomic_refund_order(
            order_code="ORD-TO-REFUND",
            admin_telegram_id=999999,
            review_note="User charged back on Google Play",
        )
        self.assertTrue(ok)

        bal_after = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(bal_after["available_gpc"], 0)
        self.assertEqual(bal_after["refunded_gpc"], 5)

        card = self._render_profile()
        self.assertIn("💎 GPC: `0`", card)
        # Under Refunded section:
        refunded_section = card[card.find("↩️ **REFUNDED BALANCE**"):]
        self.assertIn("💎 GPC: `5`", refunded_section)

    # 6. Duplicate order: no double counting
    def test_06_duplicate_order_prevention(self):
        """6. Re-crediting an already credited order is rejected by idempotent atomic guard."""
        ok1 = self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-DUP-01",
            amount_minor=37500,
            item_type="GPC",
            order_updates={"list_price": 5.0, "order_id_normalized": "GPA.1111-2222-3333-44444"},
        )
        self.assertTrue(ok1)

        ok2 = self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-DUP-01",
            amount_minor=37500,
            item_type="GPC",
            order_updates={"list_price": 5.0, "order_id_normalized": "GPA.1111-2222-3333-44444"},
        )
        self.assertFalse(ok2, "Duplicate credit must be rejected")

        balances = self.user_service.get_user_product_balances(self.user_id)
        self.assertEqual(balances["available_gpc"], 5, "Balance must not be doubled")

    # 7. Zero balance: correctly displayed
    def test_07_zero_balance_displayed_cleanly(self):
        """7. A fresh user with 0 orders displays 0 balances cleanly."""
        fresh_user = MagicMock(id=555666, username="brand_new", first_name="Brand", full_name="Brand New")
        card = self._render_profile(fresh_user)

        self.assertIn("💎 GPC: `0`", card)
        self.assertIn("🎟️ Coupon: `0`", card)
        self.assertIn("💵 Total: `0` BDT", card)
        refunded_section = card[card.find("↩️ **REFUNDED BALANCE**"):]
        self.assertIn("💎 GPC: `0`", refunded_section)
        self.assertIn("🎟️ Coupon: `0`", refunded_section)

    # 8. Total BDT: correctly calculated using existing configured rates
    def test_08_total_bdt_calculation_with_rates(self):
        """8. Total BDT is calculated as (available_gpc * gpc_rate) + (available_coupon * coupon_rate)."""
        # Default rates: rate_usa_gpc_usd = 80, rate_coupon_usd = 60
        # 4 GPC * 80 = 320, 2 Coupon * 60 = 120 -> 440 BDT
        self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-TOT-1",
            amount_minor=32000,
            item_type="GPC",
            order_updates={"list_price": 4.0},
        )
        self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-TOT-2",
            amount_minor=12000,
            item_type="COUPON",
            order_updates={"list_price": 2.0},
        )

        card = self._render_profile()
        self.assertIn("💵 Total: `440` BDT", card)

    # 9. Pending Balance: completely absent from Profile
    def test_09_pending_balance_completely_absent(self):
        """9. Pending Balance is strictly NOT present in the Profile card."""
        # Even if ledger has pending_paisa
        self.repo.atomic_add_pending_balance(self.user_id, "ORD-PEND-TEST", 50000)

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["pending_paisa"], 50000)

        card = self._render_profile()
        self.assertNotIn("Pending Balance", card)
        self.assertNotIn("500.00", card)

    # 10. Missing username or payment details: graceful handling
    def test_10_missing_username_or_payment_details_graceful(self):
        """10. Graceful fallback for missing username and missing payment methods."""
        anon_user = MagicMock(id=123123, username=None, first_name="NoUsername", full_name="NoUsername User")
        card = self._render_profile(anon_user)

        self.assertIn("👨‍💻 Name: NoUsername User", card)
        self.assertIn("🆔 Telegram ID: `123123`", card)
        self.assertIn("🔗 Username: None", card)
        self.assertNotIn("Not Added", card)
        self.assertIn("💳 No payment method added yet.", card)

    # 11. Telegram message formatting and copy functionality
    def test_11_copy_formatting_backticks(self):
        """11. Supported important values use backtick monospace formatting for one-tap copy."""
        self.user_service.update_binance_details(
            telegram_id=self.user_id,
            binance_uid="99887766",
            binance_username="john_crypto",
        )
        self.repo.atomic_credit_order(
            user_id=self.user_id,
            order_code="ORD-COPY-1",
            amount_minor=8000,
            item_type="GPC",
            order_updates={"list_price": 1.0},
        )

        card = self._render_profile()
        # Verify copyable fields:
        self.assertIn(f"`{self.user_id}`", card, "Telegram ID must be copyable")
        self.assertIn("`@trader_john`", card, "Username must be copyable")
        self.assertIn("`1`", card, "Available GPC must be copyable")
        self.assertIn("`0`", card, "Available Coupon must be copyable")
        self.assertIn("`80`", card, "Total BDT must be copyable")
        self.assertIn("`99887766`", card, "Binance UID must be copyable")
        self.assertIn("`john_crypto`", card, "Binance Username must be copyable")


if __name__ == "__main__":
    unittest.main()
