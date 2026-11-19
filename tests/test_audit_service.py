"""
Tests for Phase 2, Milestone 2.3 — Authoritative Centralized AuditService.

Verifies:
  - Standard event logging via `log()`.
  - Canonical `actor_id` and legacy Telegram identity resolution.
  - `log_action()` compatibility (admin_id, action, details).
  - `log_event()` structured event handling.
  - Automatic event categorization via AuditEventCategory.
  - Automated PII scrubbing before persistence.
  - Query filtering and counting via `list_logs()` and `count_logs()`.
  - Failure resilience: persistence errors do not crash caller workflows.
"""

import json
import unittest
from typing import Any, Dict

from app.common.audit_events import AuditEventCategory, AuditEventType
from app.common.pii_sanitizer import REDACTED_MARKER
from app.database.daos.audit_dao import AuditDAO
from app.services.audit_service import AuditService, normalize_actor_id


class TestAuditService(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_storage: Dict[str, Dict[str, Any]] = {}
        self.audit_dao = AuditDAO(mock_storage=self.mock_storage)
        self.service = AuditService(audit_dao=self.audit_dao)
        self.service._runtime_logs.clear()

    def test_normalize_actor_id(self) -> None:
        self.assertEqual(normalize_actor_id(12345), ("telegram:12345", 12345))
        self.assertEqual(normalize_actor_id("12345"), ("telegram:12345", 12345))
        self.assertEqual(normalize_actor_id("telegram:999"), ("telegram:999", 999))
        self.assertEqual(normalize_actor_id("admin:superadmin"), ("admin:superadmin", None))
        self.assertEqual(normalize_actor_id(None), ("", None))
        self.assertEqual(normalize_actor_id(""), ("", None))

    def test_log_legacy_signature_and_automatic_categorization(self) -> None:
        entry = self.service.log(
            actor_telegram_id=987654,
            action="ADMIN_LOGIN_SUCCESS",
            entity_type="admin",
            entity_id="987654",
            details={"ip": "192.168.1.1"},
        )
        self.assertEqual(entry["actor_id"], "telegram:987654")
        self.assertEqual(entry["actor_telegram_id"], 987654)
        self.assertEqual(entry["action"], "ADMIN_LOGIN_SUCCESS")
        self.assertEqual(entry["category"], AuditEventCategory.AUTHENTICATION.value)
        self.assertEqual(entry["status"], "SUCCESS")

        # Verify persisted into DAO
        persisted = self.audit_dao.get_by_id(entry["id"])
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted["action"], "ADMIN_LOGIN_SUCCESS")

    def test_log_action_method_resolution_and_pii_sanitization(self) -> None:
        # Crucial test: proves hasattr(audit_service, 'log_action') works and scrubs secrets
        self.assertTrue(hasattr(self.service, "log_action"))

        entry = self.service.log_action(
            admin_id=11223344,
            action="ADMIN_PASSWORD_INITIALIZED",
            details={
                "admin_id": 11223344,
                "password": "ClearTextPasswordToScrub123!",
                "confirm_password": "ClearTextPasswordToScrub123!",
                "source": "setup",
            },
        )
        self.assertEqual(entry["actor_id"], "telegram:11223344")
        self.assertEqual(entry["actor_telegram_id"], 11223344)
        self.assertEqual(entry["category"], AuditEventCategory.PASSWORD_AND_RECOVERY.value)

        # Confirm PII was scrubbed
        raw_det = entry["raw_details"]
        self.assertEqual(raw_det["password"], REDACTED_MARKER)
        self.assertEqual(raw_det["confirm_password"], REDACTED_MARKER)
        self.assertEqual(raw_det["source"], "setup")

        # Confirm serialized details string is also scrubbed
        self.assertNotIn("ClearTextPasswordToScrub123!", entry["details"])

    def test_log_event_structured_method(self) -> None:
        entry = self.service.log_event(
            event_type=AuditEventType.BALANCE_ADJUSTED,
            actor_id="admin:manager",
            target_type="user",
            target_id="telegram:55555",
            details={
                "previous_balance": 1000,
                "new_balance": 2500,
                "reason": "Customer appeasement credit",
            },
            request_id="REQ-XYZ-999",
        )
        self.assertEqual(entry["actor_id"], "admin:manager")
        self.assertEqual(entry["action"], "BALANCE_ADJUSTED")
        self.assertEqual(entry["category"], AuditEventCategory.FINANCIAL_OPERATIONS.value)
        self.assertEqual(entry["raw_details"]["request_id"], "REQ-XYZ-999")

    def test_query_and_count_with_category_filtering(self) -> None:
        self.service.log(actor_telegram_id=101, action=AuditEventType.ADMIN_LOGIN_SUCCESS)
        self.service.log(actor_telegram_id=101, action=AuditEventType.ADMIN_LOGIN_FAILED, status="FAILURE")
        self.service.log(actor_telegram_id=101, action=AuditEventType.ORDER_APPROVED)
        self.service.log(actor_telegram_id=102, action=AuditEventType.SETTINGS_UPDATED)

        # Count total
        self.assertEqual(self.service.count_logs(), 4)

        # Filter by category
        auth_logs = self.service.list_logs(category=AuditEventCategory.AUTHENTICATION.value)
        self.assertEqual(len(auth_logs), 2)

        fin_logs = self.service.list_logs(category=AuditEventCategory.ORDER_MANAGEMENT.value)
        self.assertEqual(len(fin_logs), 1)

    def test_failure_resilience(self) -> None:
        # Broken DAO should log warning and not raise unhandled exception
        broken_dao = AuditDAO(mock_storage=None)
        broken_dao.append_log = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("Firestore connection dropped"))  # type: ignore

        resilient_service = AuditService(audit_dao=broken_dao)
        # Must not raise
        entry = resilient_service.log(actor_telegram_id=999, action="SAFE_LOG")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["action"], "SAFE_LOG")


if __name__ == "__main__":
    unittest.main()
