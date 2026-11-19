"""
Unit tests for Canonical Identity Foundation.
Tests actor_id / actor_telegram_id handling in AuditService,
and account_id / user_id handling in LedgerService.
"""

import unittest

from app.database.firestore_repo import FirestoreRepository
from app.services.ledger_service import LedgerService
from app.services.settings_service import AuditService


class TestCanonicalIdentity(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = FirestoreRepository(use_mock=True)
        AuditService._runtime_logs.clear()
        LedgerService._runtime_entries.clear()

    def test_audit_service_legacy_telegram_id(self) -> None:
        aud = AuditService(firestore_repo=self.repo)
        aud.log(
            actor_telegram_id=987654321,
            action="APPROVE_ORDER",
            entity_type="order",
            entity_id="ORD-101",
            details={"notes": "Manual approval"},
        )
        self.assertEqual(len(aud._runtime_logs), 1)
        entry = aud._runtime_logs[0]
        self.assertEqual(entry["actor_telegram_id"], 987654321)
        self.assertEqual(entry["actor_id"], "telegram:987654321")
        self.assertEqual(entry["action"], "APPROVE_ORDER")

    def test_audit_service_canonical_actor_id(self) -> None:
        aud = AuditService(firestore_repo=self.repo)
        aud.log(
            actor_id="telegram:555444333",
            action="UPDATE_SETTING",
            entity_type="setting",
            entity_id="min_payout",
            details="changed to 35000",
        )
        self.assertEqual(len(aud._runtime_logs), 1)
        entry = aud._runtime_logs[0]
        self.assertEqual(entry["actor_id"], "telegram:555444333")
        self.assertEqual(entry["actor_telegram_id"], 555444333)

    def test_audit_service_non_telegram_actor_id(self) -> None:
        aud = AuditService(firestore_repo=self.repo)
        aud.log(
            actor_id="webadmin:alice",
            action="TRIGGER_SYNC",
            entity_type="system",
        )
        self.assertEqual(len(aud._runtime_logs), 1)
        entry = aud._runtime_logs[0]
        self.assertEqual(entry["actor_id"], "webadmin:alice")
        self.assertIsNone(entry["actor_telegram_id"])

    def test_ledger_service_legacy_user_id(self) -> None:
        ledger = LedgerService(firestore_repo=self.repo)
        entry = ledger.append_entry(
            user_id=12345,
            entry_type="CREDIT",
            amount_minor=6000,
            created_by="system",
            reason="Order reward",
        )
        self.assertEqual(entry["user_id"], 12345)
        self.assertEqual(entry["account_id"], "telegram:12345")
        self.assertEqual(entry["amount_minor"], 6000)

    def test_ledger_service_canonical_account_id(self) -> None:
        ledger = LedgerService(firestore_repo=self.repo)
        entry = ledger.append_entry(
            user_id=12345,
            account_id="wallet:sub_account_02",
            entry_type="DEBIT",
            amount_minor=3000,
            created_by="payout_processor",
            reason="Withdrawal payout",
        )
        self.assertEqual(entry["user_id"], 12345)
        self.assertEqual(entry["account_id"], "wallet:sub_account_02")
        self.assertEqual(entry["amount_minor"], 3000)


if __name__ == "__main__":
    unittest.main()
