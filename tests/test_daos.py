"""
Tests for Phase 2, Milestone 2.1 — DAO Layer Foundation (LedgerDAO, AuditDAO, BalanceDAO).

Verifies:
  - DAO initialization and collection resolver integration.
  - Custom collection prefixes and dynamic table resolution.
  - Serialization, deserialization, and integer minor-unit normalization.
  - Query filtering (actor, action, user_id, account_id, entry_type, status, date ranges).
  - Pagination enforcement and bounds clamping.
  - Missing records and invalid input handling.
  - Compatibility with FirestoreRepository, LedgerService, and AuditService.
"""

import unittest
from datetime import datetime, timezone
from typing import Any, Dict

from app.database.daos.ledger_dao import LedgerDAO
from app.database.daos.audit_dao import AuditDAO
from app.database.daos.balance_dao import BalanceDAO
from app.database.firestore_repo import FirestoreRepository
from app.services.ledger_service import LedgerService
from app.services.settings_service import AuditService


class DummyConfig:
    def __init__(self, prefix: str = "", max_limit: int = 100) -> None:
        self.collection_prefix = prefix
        self.pagination_max_limit = max_limit

    def get_collection(self, base_name: str) -> str:
        return f"{self.collection_prefix}{base_name}" if self.collection_prefix else base_name


class TestLedgerDAO(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_storage: Dict[str, Dict[str, Any]] = {}
        self.dao = LedgerDAO(mock_storage=self.mock_storage)

    def test_initialization_and_collection_resolver(self) -> None:
        self.assertEqual(self.dao.get_collection_name(), "ledger_transactions")

        # Custom resolver function
        resolver_dao = LedgerDAO(
            collection_resolver=lambda name: f"tenant_1_{name}",
            mock_storage={},
        )
        self.assertEqual(resolver_dao.get_collection_name(), "tenant_1_ledger_transactions")

        # Config-driven resolver
        cfg = DummyConfig(prefix="prod_v2_")
        cfg_dao = LedgerDAO(config=cfg, mock_storage={})
        self.assertEqual(cfg_dao.get_collection_name(), "prod_v2_ledger_transactions")

    def test_append_and_get_entry(self) -> None:
        entry = self.dao.append_entry({
            "entry_code": "TX-TEST-001",
            "user_id": 12345,
            "entry_type": "ORDER_CREDIT",
            "amount_minor": 6000,
            "created_by": "SYSTEM",
            "reason": "Test reward",
        })
        self.assertEqual(entry["entry_code"], "TX-TEST-001")
        self.assertEqual(entry["user_id"], 12345)
        self.assertEqual(entry["account_id"], "telegram:12345")
        self.assertEqual(entry["amount_minor"], 6000)
        self.assertEqual(entry["currency"], "BDT")

        fetched = self.dao.get_by_entry_code("TX-TEST-001")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["amount_minor"], 6000)

        # Missing record returns None
        self.assertIsNone(self.dao.get_by_entry_code("TX-NON-EXISTENT"))
        self.assertIsNone(self.dao.get_by_entry_code(""))

    def test_serialization_and_deserialization(self) -> None:
        raw = {
            "amount_minor": "7500",
            "user_id": "99999",
            "entry_type": "ADMIN_ADJUSTMENT",
        }
        serialized = self.dao.serialize_entry(raw)
        self.assertEqual(serialized["amount_minor"], 7500)
        self.assertEqual(serialized["user_id"], 99999)
        self.assertEqual(serialized["account_id"], "telegram:99999")
        self.assertTrue(serialized["entry_code"].startswith("TX-"))

        deserialized = self.dao.deserialize_entry(serialized)
        self.assertEqual(deserialized["amount_minor"], 7500)
        self.assertIsNone(self.dao.deserialize_entry(None))

    def test_query_filtering_and_pagination(self) -> None:
        for i in range(1, 16):
            self.dao.append_entry({
                "entry_code": f"TX-SEQ-{i:03d}",
                "user_id": 1001 if i <= 10 else 2002,
                "entry_type": "ORDER_CREDIT" if i % 2 == 0 else "PAYOUT_RESERVATION",
                "status": "COMPLETED" if i <= 8 else "PENDING",
                "amount_minor": i * 1000,
                "created_at": f"2026-11-{i:02d} 10:00:00",
            })

        # Filter by user_id
        u1_entries = self.dao.list_entries(user_id=1001, limit=50)
        self.assertEqual(len(u1_entries), 10)
        self.assertEqual(self.dao.count_entries(user_id=1001), 10)

        # Filter by entry_type
        credit_entries = self.dao.list_entries(entry_type="ORDER_CREDIT", limit=50)
        self.assertEqual(len(credit_entries), 7)

        # Filter by date range
        date_entries = self.dao.list_entries(
            start_date="2026-11-05 00:00:00",
            end_date="2026-11-10 23:59:59",
            limit=50,
        )
        self.assertEqual(len(date_entries), 6)

        # Pagination: limit & offset
        page1 = self.dao.list_entries(user_id=1001, limit=4, offset=0)
        page2 = self.dao.list_entries(user_id=1001, limit=4, offset=4)
        self.assertEqual(len(page1), 4)
        self.assertEqual(len(page2), 4)
        self.assertNotEqual(page1[0]["entry_code"], page2[0]["entry_code"])

        # Pagination clamping: limit beyond max (100) is clamped
        clamped = self.dao.list_entries(limit=500)
        self.assertLessEqual(len(clamped), 100)


class TestAuditDAO(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_storage: Dict[str, Dict[str, Any]] = {}
        self.dao = AuditDAO(mock_storage=self.mock_storage)

    def test_initialization_and_collection_resolver(self) -> None:
        self.assertEqual(self.dao.get_collection_name(), "audit_logs")

        resolver_dao = AuditDAO(
            collection_resolver=lambda name: f"custom_{name}",
            mock_storage={},
        )
        self.assertEqual(resolver_dao.get_collection_name(), "custom_audit_logs")

    def test_append_and_get_log(self) -> None:
        log = self.dao.append_log({
            "action": "WITHDRAWAL_APPROVE",
            "actor_telegram_id": 998877,
            "entity_type": "withdrawal",
            "entity_id": "WTH-101",
            "details": {"amount_minor": 30000},
        })
        self.assertTrue(log["id"].startswith("AUD-"))
        self.assertEqual(log["actor_telegram_id"], 998877)
        self.assertEqual(log["actor_id"], "telegram:998877")
        self.assertEqual(log["action"], "WITHDRAWAL_APPROVE")

        fetched = self.dao.get_by_id(log["id"])
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["action"], "WITHDRAWAL_APPROVE")

        self.assertIsNone(self.dao.get_by_id("AUD-DOES-NOT-EXIST"))
        self.assertIsNone(self.dao.get_by_id(""))

    def test_actor_id_reciprocal_resolution(self) -> None:
        log1 = self.dao.serialize_log({
            "actor_id": "telegram:554433",
            "action": "TEST",
        })
        self.assertEqual(log1["actor_telegram_id"], 554433)
        self.assertEqual(log1["actor_id"], "telegram:554433")

        log2 = self.dao.serialize_log({
            "actor_telegram_id": 112233,
            "action": "TEST",
        })
        self.assertEqual(log2["actor_telegram_id"], 112233)
        self.assertEqual(log2["actor_id"], "telegram:112233")

    def test_query_filtering_and_pagination(self) -> None:
        for i in range(1, 11):
            self.dao.append_log({
                "action": "ORDER_APPROVE" if i % 2 == 0 else "ORDER_REJECT",
                "actor_telegram_id": 100 if i <= 5 else 200,
                "entity_type": "order",
                "entity_id": f"ORD-{i:03d}",
                "created_at": f"2026-11-{i:02d} 12:00:00",
            })

        # Filter by action
        approvals = self.dao.list_logs(action="ORDER_APPROVE", limit=20)
        self.assertEqual(len(approvals), 5)

        # Filter by actor
        actor_logs = self.dao.list_logs(actor_telegram_id=100, limit=20)
        self.assertEqual(len(actor_logs), 5)

        # Filter by date
        date_logs = self.dao.list_logs(
            start_date="2026-11-03 00:00:00",
            end_date="2026-11-07 23:59:59",
            limit=20,
        )
        self.assertEqual(len(date_logs), 5)

        # Count
        self.assertEqual(self.dao.count_logs(action="ORDER_APPROVE"), 5)
        self.assertEqual(self.dao.count_logs(action="ORDER_REJECT"), 5)


class TestBalanceDAO(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_storage: Dict[str, Dict[str, Any]] = {}
        self.dao = BalanceDAO(mock_storage=self.mock_storage)

    def test_initialization_and_collection_resolver(self) -> None:
        self.assertEqual(self.dao.get_collection_name(), "balances")

        resolver_dao = BalanceDAO(
            collection_resolver=lambda name: f"ns_{name}",
            mock_storage={},
        )
        self.assertEqual(resolver_dao.get_collection_name(), "ns_balances")

    def test_default_balance_when_missing(self) -> None:
        b = self.dao.get_balance(user_id=777)
        self.assertEqual(b["user_id"], 777)
        self.assertEqual(b["telegram_id"], 777)
        self.assertEqual(b["account_id"], "telegram:777")
        self.assertEqual(b["available_paisa"], 0)
        self.assertEqual(b["reserved_paisa"], 0)
        self.assertEqual(b["lifetime_credited_paisa"], 0)
        self.assertEqual(b["lifetime_paid_paisa"], 0)
        self.assertEqual(b["available_gpc"], 0)
        self.assertEqual(b["available_coupon"], 0)

    def test_set_and_update_balance_fields(self) -> None:
        self.dao.set_balance(user_id=888, balance_data={
            "available_paisa": 15000,
            "reserved_paisa": 5000,
            "available_gpc": 3,
        })
        b = self.dao.get_balance(888)
        self.assertEqual(b["available_paisa"], 15000)
        self.assertEqual(b["reserved_paisa"], 5000)
        self.assertEqual(b["available_gpc"], 3)
        self.assertEqual(b["gpc_balance"], 3)  # Synced alias

        # Update specific fields
        self.dao.update_balance_fields(888, available_paisa=20000, available_coupon=2)
        b_updated = self.dao.get_balance(888)
        self.assertEqual(b_updated["available_paisa"], 20000)
        self.assertEqual(b_updated["reserved_paisa"], 5000)
        self.assertEqual(b_updated["available_coupon"], 2)
        self.assertEqual(b_updated["coupon_balance"], 2)  # Synced alias

    def test_batch_listing_and_counting(self) -> None:
        for uid in (101, 102, 103, 104, 105):
            self.dao.set_balance(uid, {"available_paisa": uid * 100})

        self.assertEqual(self.dao.count_balances(), 5)
        balances = self.dao.list_all_balances(limit=3, offset=0)
        self.assertEqual(len(balances), 3)


class TestDAOServiceIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = FirestoreRepository(use_mock=True)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.audit_service = AuditService(firestore_repo=self.repo)

    def test_repo_has_all_daos(self) -> None:
        self.assertIsInstance(self.repo.ledger_dao, LedgerDAO)
        self.assertIsInstance(self.repo.audit_dao, AuditDAO)
        self.assertIsInstance(self.repo.balance_dao, BalanceDAO)

    def test_repo_balance_delegation(self) -> None:
        # Default balance through repo uses BalanceDAO
        bal = self.repo.get_user_balance(5001)
        self.assertEqual(bal["available_paisa"], 0)

        # Update balance
        self.repo.update_balances(5001, available_paisa=9000, reserved_paisa=3000)
        bal_after = self.repo.get_user_balance(5001)
        self.assertEqual(bal_after["available_paisa"], 9000)
        self.assertEqual(bal_after["reserved_paisa"], 3000)

        # Directly verifiable in balance_dao
        dao_bal = self.repo.balance_dao.get_balance(5001)
        self.assertEqual(dao_bal["available_paisa"], 9000)

    def test_repo_audit_delegation(self) -> None:
        self.repo.record_audit(
            actor_telegram_id=999,
            action="ORDER_APPROVE",
            entity_type="order",
            entity_id="ORD-777",
            details="Approved by test",
        )
        logs = self.repo.audit_dao.list_logs(action="ORDER_APPROVE")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["entity_id"], "ORD-777")
        self.assertEqual(logs[0]["actor_id"], "telegram:999")

    def test_repo_ledger_delegation(self) -> None:
        entry = self.repo.append_ledger_entry({
            "entry_code": "TX-DEL-001",
            "user_id": 6001,
            "entry_type": "ORDER_CREDIT",
            "amount_minor": 6000,
        })
        self.assertEqual(entry["entry_code"], "TX-DEL-001")

        entries = self.repo.list_user_ledger_entries(6001)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["entry_code"], "TX-DEL-001")

    def test_ledger_service_delegation(self) -> None:
        self.assertEqual(self.ledger_service.ledger_dao, self.repo.ledger_dao)
        self.assertEqual(self.ledger_service.balance_dao, self.repo.balance_dao)

        # Append via ledger service
        entry = self.ledger_service.append_entry(
            user_id=7001,
            entry_type="ORDER_CREDIT",
            amount_minor=8000,
            created_by="TEST_ADMIN",
            reason="Order approval test",
        )
        self.assertIsNotNone(entry.get("entry_code"))

        # Verify entry exists in DAO
        txs = self.repo.ledger_dao.list_entries(user_id=7001)
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0]["amount_minor"], 8000)

    def test_audit_service_delegation(self) -> None:
        self.assertEqual(self.audit_service.audit_dao, self.repo.audit_dao)

        self.audit_service.log(
            actor_telegram_id=888,
            action="USER_STATUS_CHANGE",
            entity_type="user",
            entity_id="12345",
            details={"new_status": "SUSPENDED"},
        )

        logs = self.audit_service.list_logs(limit=10)
        self.assertGreaterEqual(len(logs), 1)
        self.assertEqual(logs[0]["action"], "USER_STATUS_CHANGE")


if __name__ == "__main__":
    unittest.main()
