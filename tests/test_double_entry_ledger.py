"""
Tests for Phase 2, Milestone 2.2 — Double-Entry Ledger Engine.

Verifies:
  - Chart of accounts structure and canonical lookup.
  - JournalLine and JournalTransaction initialization, validation, and serialization.
  - Total debits == Total credits equilibrium invariant.
  - DoubleEntryLedgerEngine validation, posting, and idempotency.
  - Atomic balance mutations (available_paisa, reserved_paisa) and insufficient funds protection.
  - Non-destructive compensating reversal transactions.
"""

import unittest
from typing import Any, Dict

from app.common.chart_of_accounts import (
    AccountCategory,
    NormalBalance,
    get_account_definition,
    get_merchant_pool_account,
    get_pending_payouts_account,
    get_user_balance_account,
    is_valid_account,
    normalize_account_id,
)
from app.database.daos.balance_dao import BalanceDAO
from app.database.daos.ledger_dao import LedgerDAO
from app.services.double_entry_ledger import (
    DoubleEntryLedgerEngine,
    JournalLine,
    JournalTransaction,
)


class TestChartOfAccounts(unittest.TestCase):
    def test_account_definitions(self) -> None:
        self.assertTrue(is_valid_account("1110"))
        self.assertTrue(is_valid_account("Asset:Cash:bKash"))
        self.assertTrue(is_valid_account("2100"))
        self.assertTrue(is_valid_account("Liability:UserBalance"))
        self.assertTrue(is_valid_account("Liability:UserBalance:telegram:12345"))
        self.assertTrue(is_valid_account("Liability:PendingPayouts:telegram:12345"))
        self.assertTrue(is_valid_account("4100"))
        self.assertTrue(is_valid_account("Revenue:OrderCommissions"))
        self.assertTrue(is_valid_account("5100"))
        self.assertTrue(is_valid_account("Expense:OrderRewards"))

        # Invalid accounts
        self.assertFalse(is_valid_account("9999"))
        self.assertFalse(is_valid_account("Fake:Account"))
        self.assertFalse(is_valid_account(""))

    def test_dynamic_user_account_helpers(self) -> None:
        user_acc = get_user_balance_account(12345)
        self.assertEqual(user_acc, "Liability:UserBalance:telegram:12345")
        self.assertTrue(is_valid_account(user_acc))

        payout_acc = get_pending_payouts_account("telegram:12345")
        self.assertEqual(payout_acc, "Liability:PendingPayouts:telegram:12345")
        self.assertTrue(is_valid_account(payout_acc))

        bkash_pool = get_merchant_pool_account("bKash")
        self.assertEqual(bkash_pool, "Asset:MerchantPool:bKash")
        self.assertTrue(is_valid_account(bkash_pool))


class TestJournalDataStructures(unittest.TestCase):
    def test_journal_line_validation(self) -> None:
        line = JournalLine(
            account_id="Asset:Cash:bKash",
            direction="debit",
            amount_minor=5000,
            description="Test deposit",
        )
        self.assertEqual(line.direction, "DEBIT")
        self.assertEqual(line.amount_minor, 5000)

        # Invalid direction
        with self.assertRaises(ValueError):
            JournalLine(account_id="1110", direction="INVALID", amount_minor=100)

        # Zero or negative amount
        with self.assertRaises(ValueError):
            JournalLine(account_id="1110", direction="DEBIT", amount_minor=0)
        with self.assertRaises(ValueError):
            JournalLine(account_id="1110", direction="DEBIT", amount_minor=-500)

        # Non-numeric amount
        with self.assertRaises(ValueError):
            JournalLine(account_id="1110", direction="DEBIT", amount_minor="abc")  # type: ignore

    def test_journal_transaction_equilibrium_and_serialization(self) -> None:
        lines = [
            JournalLine("Expense:OrderRewards", "DEBIT", 6000),
            JournalLine("Liability:UserBalance:telegram:1001", "CREDIT", 6000),
        ]
        tx = JournalTransaction(
            entry_type="ORDER_CREDIT",
            description="Order reward credit for #101",
            lines=lines,
            entry_code="TX-TEST-EQ1",
        )
        self.assertEqual(tx.total_debit_minor, 6000)
        self.assertEqual(tx.total_credit_minor, 6000)
        self.assertTrue(tx.is_balanced)

        payload = tx.to_dict()
        self.assertEqual(payload["entry_code"], "TX-TEST-EQ1")
        self.assertEqual(payload["entry_type"], "ORDER_CREDIT")
        self.assertEqual(payload["total_debit_minor"], 6000)
        self.assertEqual(payload["total_credit_minor"], 6000)
        self.assertTrue(payload["is_balanced"])
        self.assertEqual(payload["user_id"], 1001)
        self.assertEqual(payload["amount_minor"], 6000)
        self.assertEqual(len(payload["lines"]), 2)


class TestDoubleEntryLedgerEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger_storage: Dict[str, Dict[str, Any]] = {}
        self.balance_storage: Dict[str, Dict[str, Any]] = {}
        self.ledger_dao = LedgerDAO(mock_storage=self.ledger_storage)
        self.balance_dao = BalanceDAO(mock_storage=self.balance_storage)
        self.engine = DoubleEntryLedgerEngine(
            ledger_dao=self.ledger_dao,
            balance_dao=self.balance_dao,
        )

    def test_validate_journal_unbalanced_and_invalid_account(self) -> None:
        # Unbalanced: 6000 debit != 5000 credit
        unbalanced = JournalTransaction(
            entry_type="ORDER_CREDIT",
            description="Mismatched amounts",
            lines=[
                JournalLine("Expense:OrderRewards", "DEBIT", 6000),
                JournalLine("Liability:UserBalance:telegram:1001", "CREDIT", 5000),
            ],
        )
        is_valid, err = self.engine.validate_journal(unbalanced)
        self.assertFalse(is_valid)
        self.assertIn("UNBALANCED_JOURNAL", str(err))

        # Invalid account
        invalid_acc = JournalTransaction(
            entry_type="ORDER_CREDIT",
            description="Invalid account code",
            lines=[
                JournalLine("9999_Unknown_Account", "DEBIT", 5000),
                JournalLine("Liability:UserBalance:telegram:1001", "CREDIT", 5000),
            ],
        )
        is_valid, err = self.engine.validate_journal(invalid_acc)
        self.assertFalse(is_valid)
        self.assertIn("INVALID_ACCOUNT", str(err))

    def test_post_journal_order_credit_atomic_balance_mutation(self) -> None:
        # Initially user has 0 balance
        bal = self.balance_dao.get_balance(1001)
        self.assertEqual(bal["available_paisa"], 0)

        journal = JournalTransaction(
            entry_type="ORDER_CREDIT",
            description="Reward for order 501",
            lines=[
                JournalLine("Expense:OrderRewards", "DEBIT", 7500),
                JournalLine("Liability:UserBalance:telegram:1001", "CREDIT", 7500),
            ],
            entry_code="TX-ORD-7500",
            idempotency_key="ORDER_501_REWARD",
        )

        success, msg, payload = self.engine.post_journal(journal)
        self.assertTrue(success)
        self.assertEqual(msg, "POSTED")
        self.assertIsNotNone(payload)

        # Check balance updated
        updated_bal = self.balance_dao.get_balance(1001)
        self.assertEqual(updated_bal["available_paisa"], 7500)
        self.assertEqual(updated_bal["reserved_paisa"], 0)
        self.assertEqual(updated_bal["lifetime_credited_paisa"], 7500)

        # Check ledger record
        entry = self.ledger_dao.get_by_entry_code("TX-ORD-7500")
        self.assertIsNotNone(entry)
        self.assertTrue(entry["is_balanced"])
        self.assertEqual(entry["total_debit_minor"], 7500)

        # Idempotent re-post should succeed without double-crediting
        success2, msg2, payload2 = self.engine.post_journal(journal)
        self.assertTrue(success2)
        self.assertEqual(msg2, "IDEMPOTENT_EXISTING")
        bal_after_repost = self.balance_dao.get_balance(1001)
        self.assertEqual(bal_after_repost["available_paisa"], 7500)

    def test_insufficient_funds_protection(self) -> None:
        # User has 2000 available
        self.balance_dao.update_balance_fields(1001, available_paisa=2000)

        # Attempt to withdraw / debit 5000 paisa
        journal = JournalTransaction(
            entry_type="PAYOUT_RESERVATION",
            description="Payout reservation #1",
            lines=[
                JournalLine("Liability:UserBalance:telegram:1001", "DEBIT", 5000),
                JournalLine("Liability:PendingPayouts:telegram:1001", "CREDIT", 5000),
            ],
            entry_code="TX-PAY-RESERVATION-FAIL",
        )

        success, msg, payload = self.engine.post_journal(journal)
        self.assertFalse(success)
        self.assertIn("INSUFFICIENT_FUNDS", msg)
        self.assertIsNone(payload)

        # Balance remains unchanged
        bal = self.balance_dao.get_balance(1001)
        self.assertEqual(bal["available_paisa"], 2000)
        self.assertEqual(bal["reserved_paisa"], 0)

    def test_payout_lifecycle_accounting(self) -> None:
        # Step 1: User has 10,000 available
        self.balance_dao.update_balance_fields(1001, available_paisa=10000)

        # Step 2: Reserve 4,000 for payout
        reserve_tx = JournalTransaction(
            entry_type="PAYOUT_RESERVATION",
            description="Reserve for payout #99",
            lines=[
                JournalLine("Liability:UserBalance:telegram:1001", "DEBIT", 4000),
                JournalLine("Liability:PendingPayouts:telegram:1001", "CREDIT", 4000),
            ],
            entry_code="TX-RSV-99",
        )
        ok1, msg1, _ = self.engine.post_journal(reserve_tx)
        self.assertTrue(ok1)

        bal1 = self.balance_dao.get_balance(1001)
        self.assertEqual(bal1["available_paisa"], 6000)
        self.assertEqual(bal1["reserved_paisa"], 4000)

        # Step 3: Complete payout via bKash (Asset cash decreases, Pending payout decreases)
        payout_complete = JournalTransaction(
            entry_type="PAYOUT_COMPLETED",
            description="Payout #99 disbursed via bKash",
            lines=[
                JournalLine("Liability:PendingPayouts:telegram:1001", "DEBIT", 4000),
                JournalLine("Asset:Cash:bKash", "CREDIT", 4000),
            ],
            entry_code="TX-DISB-99",
        )
        ok2, msg2, _ = self.engine.post_journal(payout_complete)
        self.assertTrue(ok2)

        bal2 = self.balance_dao.get_balance(1001)
        self.assertEqual(bal2["available_paisa"], 6000)
        self.assertEqual(bal2["reserved_paisa"], 0)
        self.assertEqual(bal2["lifetime_paid_paisa"], 4000)

    def test_create_reversal_atomic_compensation(self) -> None:
        # Setup: Post an order credit of 5,000 paisa
        journal = JournalTransaction(
            entry_type="ORDER_CREDIT",
            description="Reward for order 900",
            lines=[
                JournalLine("Expense:OrderRewards", "DEBIT", 5000),
                JournalLine("Liability:UserBalance:telegram:1001", "CREDIT", 5000),
            ],
            entry_code="TX-ORIG-900",
        )
        ok, _, orig_payload = self.engine.post_journal(journal)
        self.assertTrue(ok)
        self.assertEqual(self.balance_dao.get_balance(1001)["available_paisa"], 5000)

        # Execute reversal
        rev_ok, rev_msg, rev_payload = self.engine.create_reversal(
            original_entry_code="TX-ORIG-900",
            actor_id="admin:superadmin",
            reason="Fraudulent order detected during audit",
        )
        self.assertTrue(rev_ok)
        self.assertEqual(rev_msg, "REVERSED")
        self.assertIsNotNone(rev_payload)

        # Verify reversal payload is balanced and inverted
        self.assertTrue(rev_payload["is_balanced"])
        self.assertEqual(rev_payload["reversal_of"], "TX-ORIG-900")
        self.assertEqual(rev_payload["entry_type"], "REVERSAL")

        # Verify original entry is marked as reversed_by
        orig_updated = self.ledger_dao.get_by_entry_code("TX-ORIG-900")
        self.assertEqual(orig_updated["reversed_by"], rev_payload["entry_code"])
        self.assertEqual(orig_updated["status"], "REVERSED")

        # Verify user balance was decremented back to 0
        self.assertEqual(self.balance_dao.get_balance(1001)["available_paisa"], 0)

        # Attempting to reverse again must be rejected
        rev2_ok, rev2_msg, _ = self.engine.create_reversal(
            original_entry_code="TX-ORIG-900",
            actor_id="admin:superadmin",
            reason="Duplicate reversal attempt",
        )
        self.assertFalse(rev2_ok)
        self.assertIn("ALREADY_REVERSED", rev2_msg)

        # Attempting to reverse the reversal itself must be rejected
        rev3_ok, rev3_msg, _ = self.engine.create_reversal(
            original_entry_code=rev_payload["entry_code"],
            actor_id="admin:superadmin",
            reason="Cannot reverse reversal",
        )
        self.assertFalse(rev3_ok)
        self.assertIn("CANNOT_REVERSE_REVERSAL", rev3_msg)


if __name__ == "__main__":
    unittest.main()
