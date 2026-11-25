"""
Unit tests verifying User Directory & Inspection improvements:
- Non-destructive user updates
- Safe status transitions (ACTIVE, SUSPENDED, BLOCKED)
- Server-side user pagination with integer paisa & BDT values
- Full profile retrieval with normalized status
- Double-entry balance adjustment
"""
import json
import unittest
from decimal import Decimal
from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.double_entry_ledger import DoubleEntryLedgerEngine
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager


class TestUserDirectoryAndInspection(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(firestore_repo=self.repo)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.session_mgr = AdminSessionManager()

        self.super_admin_id = 99887766
        self.raw_token, self.session = self.session_mgr.create_session(
            user_id=self.super_admin_id,
            user_data={"id": self.super_admin_id, "first_name": "SuperAdmin", "username": "superadmin", "role": "super_admin"},
            password_verified=True,
        )
        self.token = self.raw_token

        # Create a test user
        self.test_user_id = 77889911
        self.user_data = {
            "id": self.test_user_id,
            "telegram_id": self.test_user_id,
            "username": "testuser",
            "first_name": "Test",
            "last_name": "User",
            "account_status": "ACTIVE",
            "status": "ACTIVE",
            "created_at": "2026-11-20T10:00:00Z",
        }
        self.repo._mock_data["users"][str(self.test_user_id)] = dict(self.user_data)
        self.repo._mock_data["balances"][str(self.test_user_id)] = {
            "user_id": self.test_user_id,
            "telegram_id": self.test_user_id,
            "available_paisa": 15000,
            "reserved_paisa": 5000,
            "balance_minor": 15000,
            "pending_minor": 5000,
            "lifetime_paid_paisa": 0,
        }

    def test_01_update_user_non_destructive(self):
        """update_user must merge fields without destroying existing data."""
        self.repo.update_user(self.test_user_id, account_status="SUSPENDED", status="SUSPENDED")
        u = self.repo.get_user_by_telegram_id(self.test_user_id)
        self.assertEqual(u["account_status"], "SUSPENDED")
        self.assertEqual(u["status"], "SUSPENDED")
        self.assertTrue(u["is_blocked"])
        # Original fields intact
        self.assertEqual(u["username"], "testuser")
        self.assertEqual(u["first_name"], "Test")

    def test_02_user_service_status_allows_blocked(self):
        """set_account_status must support BLOCKED, SUSPENDED, and ACTIVE."""
        # Block
        ok = self.user_service.set_account_status(self.test_user_id, "BLOCKED")
        self.assertTrue(ok)
        u = self.repo.get_user_by_telegram_id(self.test_user_id)
        self.assertEqual(u["account_status"], "BLOCKED")
        self.assertTrue(u["is_blocked"])

        # Unblock / Activate
        ok = self.user_service.set_account_status(self.test_user_id, "ACTIVE")
        self.assertTrue(ok)
        u = self.repo.get_user_by_telegram_id(self.test_user_id)
        self.assertEqual(u["account_status"], "ACTIVE")
        self.assertFalse(u["is_blocked"])

    def test_03_list_users_paginated_returns_balances_and_bdt(self):
        """list_users_paginated returns balance_minor and available_bdt."""
        users, total = self.repo.list_users_paginated(status="ALL", limit=10, offset=0)
        self.assertGreaterEqual(total, 1)
        found = next((u for u in users if u["user_id"] == self.test_user_id), None)
        self.assertIsNotNone(found)
        self.assertEqual(found["balance_minor"], 15000)
        self.assertEqual(found["available_bdt"], 150.00)
        self.assertEqual(found["reserved_bdt"], 50.00)

    def test_04_admin_api_list_users(self):
        """GET /api/admin/users returns augmented users."""
        status_code, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/users",
            headers={"Authorization": f"Bearer {self.token}"},
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.repo,
            user_service=self.user_service,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status_code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        users = data.get("users", [])
        found = next((u for u in users if u["user_id"] == self.test_user_id), None)
        self.assertIsNotNone(found)
        self.assertEqual(found["available_bdt"], 150.00)
        self.assertEqual(found["reserved_bdt"], 50.00)

    def test_05_admin_api_full_profile(self):
        """GET /api/admin/users/{user_id}/full-profile returns complete profile."""
        status_code, _, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.test_user_id}/full-profile",
            headers={"Authorization": f"Bearer {self.token}"},
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.repo,
            user_service=self.user_service,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status_code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        profile = data["profile"]
        self.assertEqual(profile["status"], "ACTIVE")
        self.assertEqual(profile["available_bdt"], 150.00)
        self.assertEqual(profile["balance_minor"], 15000)

    def test_06_admin_api_status_change(self):
        """POST /api/admin/users/{user_id}/status updates status and preserves history."""
        payload = json.dumps({"status": "SUSPENDED", "reason": "Verification required"}).encode("utf-8")
        status_code, _, body = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{self.test_user_id}/status",
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            body_bytes=payload,
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.repo,
            user_service=self.user_service,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status_code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data["status"], "SUSPENDED")

        u = self.repo.get_user_by_telegram_id(self.test_user_id)
        self.assertEqual(u["account_status"], "SUSPENDED")

    def test_07_admin_api_balance_adjustment(self):
        """POST /api/admin/users/{user_id}/balance-adjustment executes ledger mutation."""
        payload = json.dumps({
            "amount_paisa": 5000,
            "direction": "CREDIT",
            "reason": "Administrative goodwill credit",
        }).encode("utf-8")

        status_code, _, body = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{self.test_user_id}/balance-adjustment",
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            body_bytes=payload,
            session_manager=self.session_mgr,
            admin_ids={self.super_admin_id},
            firestore_repo=self.repo,
            user_service=self.user_service,
            ledger_service=self.ledger_service,
        )
        self.assertEqual(status_code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data["previous_balance_paisa"], 15000)
        self.assertEqual(data["new_balance_paisa"], 20000)
        self.assertEqual(data["new_balance_bdt"], 200.00)


if __name__ == "__main__":
    unittest.main()
