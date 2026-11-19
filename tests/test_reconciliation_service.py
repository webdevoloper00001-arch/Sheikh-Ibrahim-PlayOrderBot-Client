"""
Tests for Phase 2, Milestone 2.2 — Read-Only Reconciliation Service.

Verifies:
  - Journal equilibrium checks (Debits == Credits).
  - Line integrity checks (positive amounts, valid Chart of Accounts).
  - User balance drift detection (mathematical ledger vs. balance snapshot).
  - Negative balance detection (available < 0, reserved < 0).
  - Duplicate idempotency key detection.
  - Read-only safety mandate: zero mutations or overwrites to storage.
"""

import copy
import unittest
from typing import Any, Dict

from app.database.daos.balance_dao import BalanceDAO
from app.database.daos.ledger_dao import LedgerDAO
from app.services.reconciliation_service import ReconciliationService


class TestReconciliationService(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger_storage: Dict[str, Dict[str, Any]] = {}
        self.balance_storage: Dict[str, Dict[str, Any]] = {}
        self.ledger_dao = LedgerDAO(mock_storage=self.ledger_storage)
        self.balance_dao = BalanceDAO(mock_storage=self.balance_storage)
        self.service = ReconciliationService(
            ledger_dao=self.ledger_dao,
            balance_dao=self.balance_dao,
        )

    def test_journal_equilibrium_clean_and_discrepancy(self) -> None:
        # Balanced entry
        self.ledger_dao.append_entry({
            "entry_code": "TX-OK-1",
            "entry_type": "ORDER_CREDIT",
            "amount_minor": 5000,
            "lines": [
                {"account_id": "Expense:OrderRewards", "direction": "DEBIT", "amount_minor": 5000},
                {"account_id": "Liability:UserBalance:telegram:101", "direction": "CREDIT", "amount_minor": 5000},
            ],
        })
        discrepancies = self.service.check_journal_equilibrium()
        self.assertEqual(len(discrepancies), 0)

        # Inject unbalanced entry
        self.ledger_dao.append_entry({
            "entry_code": "TX-UNBALANCED-1",
            "entry_type": "ORDER_CREDIT",
            "amount_minor": 5000,
            "lines": [
                {"account_id": "Expense:OrderRewards", "direction": "DEBIT", "amount_minor": 5000},
                {"account_id": "Liability:UserBalance:telegram:101", "direction": "CREDIT", "amount_minor": 4500},
            ],
        })
        disc2 = self.service.check_journal_equilibrium()
        self.assertEqual(len(disc2), 1)
        self.assertEqual(disc2[0]["check_name"], "journal_equilibrium")
        self.assertEqual(disc2[0]["account_or_reference"], "TX-UNBALANCED-1")
        self.assertEqual(disc2[0]["severity"], "CRITICAL")
        self.assertIn("500 paisa mismatch", disc2[0]["difference"])

    def test_journal_line_integrity(self) -> None:
        # Valid entry
        self.ledger_dao.append_entry({
            "entry_code": "TX-LINE-OK",
            "lines": [
                {"account_id": "Expense:OrderRewards", "direction": "DEBIT", "amount_minor": 1000},
                {"account_id": "Liability:UserBalance:telegram:101", "direction": "CREDIT", "amount_minor": 1000},
            ],
        })
        self.assertEqual(len(self.service.check_journal_line_integrity()), 0)

        # Inject invalid account and zero amount
        self.ledger_dao.append_entry({
            "entry_code": "TX-LINE-BAD",
            "lines": [
                {"account_id": "NonExistent:Account:XYZ", "direction": "DEBIT", "amount_minor": 0},
                {"account_id": "Liability:UserBalance:telegram:101", "direction": "CREDIT", "amount_minor": 1000},
            ],
        })
        discs = self.service.check_journal_line_integrity()
        self.assertGreaterEqual(len(discs), 1)
        check_names = [d["check_name"] for d in discs]
        self.assertTrue(all(name == "line_integrity" for name in check_names))

    def test_user_balance_integrity_drift_detection(self) -> None:
        user_id = 2001
        canon_acc = f"Liability:UserBalance:telegram:{user_id}"

        # Setup ledger with 2 order credits: 3000 + 4000 = 7000 paisa
        self.ledger_dao.append_entry({
            "entry_code": "TX-CR-1",
            "user_id": user_id,
            "account_id": f"telegram:{user_id}",
            "lines": [
                {"account_id": "Expense:OrderRewards", "direction": "DEBIT", "amount_minor": 3000},
                {"account_id": canon_acc, "direction": "CREDIT", "amount_minor": 3000},
            ],
        })
        self.ledger_dao.append_entry({
            "entry_code": "TX-CR-2",
            "user_id": user_id,
            "account_id": f"telegram:{user_id}",
            "lines": [
                {"account_id": "Expense:OrderRewards", "direction": "DEBIT", "amount_minor": 4000},
                {"account_id": canon_acc, "direction": "CREDIT", "amount_minor": 4000},
            ],
        })

        # Set cached snapshot balance matching: 7000
        self.balance_dao.update_balance_fields(user_id, available_paisa=7000, reserved_paisa=0)
        discs = self.service.check_user_balance_integrity(user_id)
        self.assertEqual(len(discs), 0)

        # Inject intentional balance drift into snapshot: cached balance has 9000 (drift of +2000)
        self.balance_dao.update_balance_fields(user_id, available_paisa=9000)
        discs_drift = self.service.check_user_balance_integrity(user_id)
        self.assertEqual(len(discs_drift), 1)
        self.assertEqual(discs_drift[0]["check_name"], "user_available_balance_drift")
        self.assertEqual(discs_drift[0]["expected_value"], 7000)
        self.assertEqual(discs_drift[0]["actual_value"], 9000)
        self.assertEqual(discs_drift[0]["difference"], 2000)
        self.assertEqual(discs_drift[0]["severity"], "CRITICAL")

    def test_negative_balance_detection(self) -> None:
        # Valid non-negative balances
        self.balance_dao.update_balance_fields(3001, available_paisa=5000, reserved_paisa=1000)
        self.assertEqual(len(self.service.check_negative_balances()), 0)

        # Inject negative available balance
        self.balance_dao.update_balance_fields(3002, available_paisa=-500, reserved_paisa=0)
        discs = self.service.check_negative_balances()
        self.assertEqual(len(discs), 1)
        self.assertEqual(discs[0]["check_name"], "negative_balance_prohibited")
        self.assertEqual(discs[0]["severity"], "CRITICAL")

        # Inject negative reserved balance
        self.balance_dao.update_balance_fields(3003, available_paisa=1000, reserved_paisa=-200)
        discs2 = self.service.check_negative_balances()
        self.assertEqual(len(discs2), 2)
        rsv_disc = next(d for d in discs2 if d["check_name"] == "negative_reservation_prohibited")
        self.assertEqual(rsv_disc["actual_value"], -200)

    def test_duplicate_idempotency_detection(self) -> None:
        # Two entries with unique keys
        self.ledger_dao.append_entry({"entry_code": "TX-1", "idempotency_key": "KEY-A"})
        self.ledger_dao.append_entry({"entry_code": "TX-2", "idempotency_key": "KEY-B"})
        self.assertEqual(len(self.service.check_duplicate_idempotency()), 0)

        # Inject duplicate key on a different transaction code
        self.ledger_dao.append_entry({"entry_code": "TX-3", "idempotency_key": "KEY-A"})
        discs = self.service.check_duplicate_idempotency()
        self.assertEqual(len(discs), 1)
        self.assertEqual(discs[0]["check_name"], "duplicate_idempotency_key")
        self.assertEqual(discs[0]["account_or_reference"], "KEY-A")
        self.assertEqual(discs[0]["severity"], "CRITICAL")

    def test_run_full_reconciliation_and_read_only_mandate(self) -> None:
        # Setup clean state
        self.balance_dao.update_balance_fields(4001, available_paisa=2500, reserved_paisa=0)
        self.ledger_dao.append_entry({
            "entry_code": "TX-FULL-1",
            "user_id": 4001,
            "account_id": "telegram:4001",
            "idempotency_key": "FULL_IDEM_1",
            "lines": [
                {"account_id": "Expense:OrderRewards", "direction": "DEBIT", "amount_minor": 2500},
                {"account_id": "Liability:UserBalance:telegram:4001", "direction": "CREDIT", "amount_minor": 2500},
            ],
        })

        # Snapshot storage before reconciliation
        ledger_before = copy.deepcopy(self.ledger_storage)
        balance_before = copy.deepcopy(self.balance_storage)

        report = self.service.run_full_reconciliation(user_ids=[4001])
        self.assertEqual(report["status"], "HEALTHY")
        self.assertEqual(report["total_discrepancies"], 0)
        self.assertTrue(report["summary"]["is_solvency_intact"])

        # VERIFY STRICT READ-ONLY MANDATE: Storage is bit-for-bit identical
        self.assertEqual(self.ledger_storage, ledger_before)
        self.assertEqual(self.balance_storage, balance_before)


if __name__ == "__main__":
    unittest.main()
