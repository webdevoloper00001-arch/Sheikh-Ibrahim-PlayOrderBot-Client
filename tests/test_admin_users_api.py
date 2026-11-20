"""
Unit tests for Admin Users API (Module 03: users).
Tests user listing, canonical ID normalization, status filtering, profile inspection,
orders summary metric aggregation, status transition state machine,
and Super Admin double-entry balance adjustment integrity.
"""

import json
import unittest
from unittest.mock import MagicMock

from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request
from app.services.admin_dashboard_service import _DASHBOARD_CACHE


class TestAdminUsersAPI(unittest.TestCase):
    """Test suite for Admin Users API endpoints and operations."""

    def setUp(self):
        _DASHBOARD_CACHE.clear()
        self.session_mgr = AdminSessionManager()
        self.admin_id = 99887766
        self.raw_token, self.session = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "first_name": "SuperAdmin", "username": "superadmin", "role": "super_admin"},
            password_verified=True,
        )
        self.headers = {
            "Authorization": f"Bearer {self.raw_token}",
            "Content-Type": "application/json",
        }
        self.mock_repo = MagicMock()
        self.mock_usr_svc = MagicMock()
        self.mock_led_svc = MagicMock()
        self.mock_aud_svc = MagicMock()

    def test_list_users_paginated_canonical_fields(self):
        """Verify list_users normalizes user_id, telegram_id, and status consistently."""
        raw_users = [
            {"telegram_id": 123456, "first_name": "Alice", "account_status": "ACTIVE"},
            {"id": "789012", "first_name": "Bob", "status": "SUSPENDED"},
        ]
        self.mock_repo.list_users_paginated.return_value = (raw_users, 2)
        self.mock_repo.get_balance.return_value = {"balance_minor": 50000, "pending_minor": 15000}

        status, _, body = handle_admin_api_request(
            "GET",
            "/api/admin/users?limit=20&offset=0",
            self.headers,
            b"",
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            user_service=self.mock_usr_svc,
            ledger_service=self.mock_led_svc,
            audit_service=self.mock_aud_svc,
        )

        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertEqual(len(data["users"]), 2)

        u1 = data["users"][0]
        self.assertEqual(u1["user_id"], 123456)
        self.assertEqual(u1["telegram_id"], 123456)
        self.assertEqual(u1["status"], "ACTIVE")
        self.assertEqual(u1["balance_minor"], 50000)

        u2 = data["users"][1]
        self.assertEqual(u2["user_id"], 789012)
        self.assertEqual(u2["telegram_id"], 789012)
        self.assertEqual(u2["status"], "SUSPENDED")

    def test_list_users_unauthenticated_returns_401(self):
        """Verify unauthenticated requests return 401."""
        status, _, body = handle_admin_api_request(
            "GET",
            "/api/admin/users",
            {},
            b"",
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
        )
        self.assertEqual(status, 401)

    def test_get_user_full_profile_orders_summary(self):
        """Verify full-profile correctly calculates orders_summary including PENDING_VERIFICATION."""
        target_uid = 55443322
        user_record = {
            "telegram_id": target_uid,
            "first_name": "Target",
            "username": "target_user",
            "account_status": "ACTIVE",
            "created_at": "2026-01-01T00:00:00Z",
        }
        self.mock_repo.get_user_by_telegram_id.return_value = user_record
        self.mock_repo.get_user_balance.return_value = {
            "available_paisa": 10000,
            "reserved_paisa": 5000,
            "lifetime_paid_paisa": 25000,
            "lifetime_earned_paisa": 40000,
        }
        self.mock_repo.get_user_payment_methods.return_value = {"bkash": "01711223344"}
        self.mock_repo.list_orders_for_user.return_value = [
            {"order_code": "ORD-1", "status": "COMPLETED", "reward_paisa": 6000},
            {"order_code": "ORD-2", "status": "PENDING_VERIFICATION", "reward_paisa": 7500},
            {"order_code": "ORD-3", "status": "REJECTED", "reward_paisa": 0},
        ]
        self.mock_repo.list_payouts_for_user.return_value = []
        self.mock_repo.get_referrals_by_referrer.return_value = []

        status, _, body = handle_admin_api_request(
            "GET",
            f"/api/admin/users/{target_uid}/full-profile",
            self.headers,
            b"",
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            user_service=self.mock_usr_svc,
            ledger_service=self.mock_led_svc,
            audit_service=self.mock_aud_svc,
        )

        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        profile = data["profile"]
        summary = profile["orders_summary"]

        self.assertEqual(summary["total_orders"], 3)
        self.assertEqual(summary["approved_orders"], 1)
        self.assertEqual(summary["pending_orders"], 1)  # PENDING_VERIFICATION counted
        self.assertEqual(summary["rejected_orders"], 1)
        self.assertEqual(summary["total_reward_earned_paisa"], 6000)

    def test_user_status_transition_super_admin_required(self):
        """Verify non-super admin cannot modify user status."""
        op_token, _ = self.session_mgr.create_session(
            user_id=88776655,
            user_data={"id": 88776655, "role": "operations_admin"},
            password_verified=True,
        )
        op_headers = {"Authorization": f"Bearer {op_token}", "Content-Type": "application/json"}

        status, _, body = handle_admin_api_request(
            "POST",
            "/api/admin/users/12345/status",
            op_headers,
            json.dumps({"status": "SUSPENDED", "reason": "Investigation"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id, 88776655},
        )
        self.assertEqual(status, 403)

    def test_user_status_transition_valid_and_invalid(self):
        """Verify valid status transition with reason and rejection of invalid changes."""
        target_uid = 12345
        user_record = {"telegram_id": target_uid, "account_status": "ACTIVE"}
        self.mock_repo.get_user_by_telegram_id.return_value = user_record

        # Missing reason for SUSPENDED returns 400
        status, _, body = handle_admin_api_request(
            "POST",
            f"/api/admin/users/{target_uid}/status",
            self.headers,
            json.dumps({"status": "SUSPENDED", "reason": "ab"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            user_service=self.mock_usr_svc,
            ledger_service=self.mock_led_svc,
            audit_service=self.mock_aud_svc,
        )
        self.assertEqual(status, 400)
        self.assertIn("minimum 3 characters", json.loads(body.decode("utf-8"))["message"])

        # Redundant transition returns 400
        status, _, body = handle_admin_api_request(
            "POST",
            f"/api/admin/users/{target_uid}/status",
            self.headers,
            json.dumps({"status": "ACTIVE"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            user_service=self.mock_usr_svc,
            ledger_service=self.mock_led_svc,
            audit_service=self.mock_aud_svc,
        )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body.decode("utf-8"))["error"], "redundant_status_change")

        # Valid transition ACTIVE -> SUSPENDED returns 200
        status, _, body = handle_admin_api_request(
            "POST",
            f"/api/admin/users/{target_uid}/status",
            self.headers,
            json.dumps({"status": "SUSPENDED", "reason": "Chargeback investigation"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            user_service=self.mock_usr_svc,
            ledger_service=self.mock_led_svc,
            audit_service=self.mock_aud_svc,
        )
        self.assertEqual(status, 200)
        res = json.loads(body.decode("utf-8"))
        self.assertTrue(res["success"])
        self.assertEqual(res["account_status"], "SUSPENDED")
        self.mock_repo.update_user.assert_called_with(
            target_uid, account_status="SUSPENDED", status="SUSPENDED", status_reason="Chargeback investigation"
        )
        self.mock_aud_svc.log.assert_called()

    def test_balance_adjustment_float_rejected(self):
        """Verify floating-point amounts are strictly rejected."""
        target_uid = 12345
        self.mock_repo.get_user_by_telegram_id.return_value = {"telegram_id": target_uid}

        status, _, body = handle_admin_api_request(
            "POST",
            f"/api/admin/users/{target_uid}/balance-adjustment",
            self.headers,
            json.dumps({"amount_paisa": 125.50, "direction": "CREDIT", "reason": "Test"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.mock_led_svc,
        )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body.decode("utf-8"))["error"], "floating_point_rejected")

    def test_balance_adjustment_debit_insufficient_funds(self):
        """Verify debit is rejected if amount exceeds available balance."""
        target_uid = 12345
        self.mock_repo.get_user_by_telegram_id.return_value = {"telegram_id": target_uid}
        self.mock_repo.get_user_balance.return_value = {"available_paisa": 5000}

        status, _, body = handle_admin_api_request(
            "POST",
            f"/api/admin/users/{target_uid}/balance-adjustment",
            self.headers,
            json.dumps({"amount_paisa": 6000, "direction": "DEBIT", "reason": "Overpayment correction"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.mock_led_svc,
        )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body.decode("utf-8"))["error"], "insufficient_funds")

    def test_balance_adjustment_credit_success(self):
        """Verify successful credit adjustment backed by ledger and audit logging."""
        target_uid = 12345
        self.mock_repo.get_user_by_telegram_id.return_value = {"telegram_id": target_uid}
        self.mock_repo.get_user_balance.side_effect = [
            {"available_paisa": 5000},  # before
            {"available_paisa": 15000},  # after
        ]
        self.mock_led_svc.create_administrative_adjustment.return_value = (
            True,
            "SUCCESS",
            {"entry_code": "JRN-12345", "transaction_id": "TXN-999"},
        )

        status, _, body = handle_admin_api_request(
            "POST",
            f"/api/admin/users/{target_uid}/balance-adjustment",
            self.headers,
            json.dumps({"amount_paisa": 10000, "direction": "CREDIT", "reason": "Campaign bonus credit"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            ledger_service=self.mock_led_svc,
            audit_service=self.mock_aud_svc,
        )
        self.assertEqual(status, 200)
        res = json.loads(body.decode("utf-8"))
        self.assertTrue(res["success"])
        self.assertEqual(res["new_balance_paisa"], 15000)
        self.assertEqual(res["new_balance_bdt"], 150.0)
        self.mock_led_svc.create_administrative_adjustment.assert_called_with(
            user_id=target_uid,
            amount_minor=10000,
            direction="CREDIT",
            reason="Campaign bonus credit",
            actor_id=f"telegram:{self.admin_id}",
            idempotency_key=None,
            reference_id=None,
        )
        self.mock_aud_svc.log.assert_called()


if __name__ == "__main__":
    unittest.main()
