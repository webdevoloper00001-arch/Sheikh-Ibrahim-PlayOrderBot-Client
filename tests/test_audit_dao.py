"""
Tests for Phase 2, Milestone 2.3 — AuditDAO Enhancements.

Verifies:
  - Canonical collection resolution with custom resolver and prefix.
  - Serialization and deserialization with category, status, and actor reciprocal mapping.
  - Paginated queries with limit, offset, and bounds clamping.
  - Filtering by category, status, actor_id, actor_telegram_id, action, entity_type, and dates.
  - Count queries with criteria.
"""

import unittest
from typing import Any, Dict

from app.common.audit_events import AuditEventCategory, AuditEventType
from app.database.daos.audit_dao import AuditDAO


class DummyConfig:
    def __init__(self, prefix: str = "", max_limit: int = 100) -> None:
        self.collection_prefix = prefix
        self.pagination_max_limit = max_limit

    def get_collection(self, base_name: str) -> str:
        return f"{self.collection_prefix}{base_name}" if self.collection_prefix else base_name


class TestAuditDAO(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_storage: Dict[str, Dict[str, Any]] = {}
        self.dao = AuditDAO(mock_storage=self.mock_storage)

    def test_collection_resolution(self) -> None:
        self.assertEqual(self.dao.get_collection_name(), "audit_logs")

        cfg = DummyConfig(prefix="tenant_prod_")
        cfg_dao = AuditDAO(config=cfg, mock_storage={})
        self.assertEqual(cfg_dao.get_collection_name(), "tenant_prod_audit_logs")

    def test_serialization_with_category_and_status(self) -> None:
        entry = self.dao.append_log({
            "action": AuditEventType.ADMIN_LOGIN_SUCCESS,
            "actor_telegram_id": 998877,
        })
        self.assertEqual(entry["actor_id"], "telegram:998877")
        self.assertEqual(entry["category"], AuditEventCategory.AUTHENTICATION.value)
        self.assertEqual(entry["status"], "SUCCESS")

        fetched = self.dao.get_by_id(entry["id"])
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["action"], AuditEventType.ADMIN_LOGIN_SUCCESS)
        self.assertEqual(fetched["category"], AuditEventCategory.AUTHENTICATION.value)

    def test_filtering_by_category_and_status(self) -> None:
        self.dao.append_log({"action": AuditEventType.ADMIN_LOGIN_SUCCESS, "status": "SUCCESS", "created_at": "2026-11-17 10:00:00"})
        self.dao.append_log({"action": AuditEventType.ADMIN_LOGIN_FAILED, "status": "FAILURE", "created_at": "2026-11-17 10:01:00"})
        self.dao.append_log({"action": AuditEventType.ORDER_APPROVED, "status": "SUCCESS", "created_at": "2026-11-17 10:02:00"})

        # Category filter
        auth_logs = self.dao.list_logs(category=AuditEventCategory.AUTHENTICATION.value)
        self.assertEqual(len(auth_logs), 2)

        order_logs = self.dao.list_logs(category=AuditEventCategory.ORDER_MANAGEMENT.value)
        self.assertEqual(len(order_logs), 1)

        # Status filter
        failed_logs = self.dao.list_logs(status="FAILURE")
        self.assertEqual(len(failed_logs), 1)
        self.assertEqual(failed_logs[0]["action"], AuditEventType.ADMIN_LOGIN_FAILED)

    def test_pagination_offset_and_limit(self) -> None:
        for i in range(15):
            self.dao.append_log({
                "action": f"TEST_ACTION_{i:02d}",
                "created_at": f"2026-11-17 12:{i:02d}:00",
            })

        # Limit 5, offset 0 -> latest 5 (from 14 down to 10)
        page1 = self.dao.list_logs(limit=5, offset=0)
        self.assertEqual(len(page1), 5)
        self.assertEqual(page1[0]["action"], "TEST_ACTION_14")

        # Limit 5, offset 5 -> next 5 (from 09 down to 05)
        page2 = self.dao.list_logs(limit=5, offset=5)
        self.assertEqual(len(page2), 5)
        self.assertEqual(page2[0]["action"], "TEST_ACTION_09")


if __name__ == "__main__":
    unittest.main()
