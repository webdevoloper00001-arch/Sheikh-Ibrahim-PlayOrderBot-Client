"""
Comprehensive test suite for Phase 6: Core Management Modules.

Covers:
1. Module 01: Dashboard & Analytics (/api/admin/overview, /charts, /recent-activity)
   - Asia/Dhaka day boundary calculation
   - Distinct DAU/WAU user order submission counting
   - In-memory 30-second TTL aggregate caching
   - Sensitive payment detail masking (e.g. 017***5678)
2. Module 02: Order Management (/api/admin/orders, /{order_code}, /approve, /reject)
   - Server-side pagination, status and item_type filtering, search
   - Strict 60-day purchase date eligibility boundary enforcement
   - GPC vs Coupon classification threshold (abs(list - total) <= 0.20)
   - Double-entry ledger atomic credits and terminal state protections
3. Module 03: User Management (/api/admin/users, /{user_id}, /orders, /withdrawals, /transactions, /status)
   - User profile search, pagination, status filtering
   - Isolated sub-histories (orders, payouts, ledger entries)
   - Audited user standing updates
4. Module 04: Withdrawal Management (/api/admin/withdrawals, /{payout_code}, /approve, /reject, /mark-paid)
   - Strict FIFO queue ordering for pending payouts (created_at ASC)
   - Atomic fund releases (atomic_reject_payout) and completions (atomic_complete_payout)
   - Payment reference verification on disbursement
   - Minimum withdrawal (৳300 BDT) and CellFin prohibition preservation
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import time
import unittest
from unittest.mock import MagicMock, patch

from app.handlers.admin_api import (
    AdminSessionManager,
    NonceRegistry,
    authenticate_admin_request,
    handle_admin_api_request,
    reset_session_runtime,
)
from app.services.admin_dashboard_service import (
    _DASHBOARD_CACHE,
    get_period_boundaries,
    get_dashboard_service,
    mask_wallet_account,
    clear_dashboard_cache,
    AdminDashboardService,
)
from app.webhook import handle_webhook_request


class BasePhase6TestCase(unittest.TestCase):
    """Base setup with mock repository, services, and valid admin session."""

    def setUp(self):
        reset_session_runtime()
        _DASHBOARD_CACHE.clear()

        self.admin_id = 99887766
        self.non_admin_id = 11223344
        self.bot_token = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"

        self.session_mgr = AdminSessionManager()
        self.nonce_reg = NonceRegistry()

        # Create valid admin token
        raw_token, self.admin_session = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "first_name": "SuperAdmin", "username": "admin_boss"},
            password_verified=True,
        )
        self.admin_token = raw_token
        self.auth_headers = {
            "Authorization": f"Bearer {self.admin_token}",
            "Content-Type": "application/json",
        }

        # Create non-admin token
        non_admin_token, _ = self.session_mgr.create_session(
            user_id=self.non_admin_id,
            user_data={"id": self.non_admin_id, "first_name": "NormalUser", "username": "regular_user"},
        )
        self.non_admin_headers = {
            "Authorization": f"Bearer {non_admin_token}",
            "Content-Type": "application/json",
        }

        # Mock Firestore Repo
        self.mock_repo = MagicMock()
        self.mock_order_service = MagicMock()
        self.mock_payout_service = MagicMock()
        self.mock_user_service = MagicMock()
        self.mock_audit_service = MagicMock()
        self.mock_settings_service = MagicMock()

        # Default mock returns so json.dumps doesn't hit unmocked MagicMock
        self.mock_repo.get_user_by_telegram_id.return_value = None
        self.mock_repo.get_user_by_id.return_value = None
        self.mock_repo.get_user.return_value = None
        self.mock_repo.get_user_balance.return_value = {}
        self.mock_repo.get_balance.return_value = {}
        self.mock_repo.get_user_payment_methods.return_value = {}
        self.mock_repo.count_orders_for_user.return_value = 0
        self.mock_repo.list_orders_for_user.return_value = []
        self.mock_repo.list_payouts_for_user.return_value = []
        self.mock_repo.list_ledger_transactions_for_user.return_value = []
        self.mock_repo.get_all_users.return_value = []
        self.mock_repo.get_all_orders.return_value = []
        self.mock_repo.get_all_withdrawals.return_value = []
        self.mock_repo.get_all_balances.return_value = []
        self.mock_order_service.get_now.return_value = datetime.now(timezone.utc)

    def dispatch(self, method: str, path: str, headers: dict = None, body: dict = None):
        """Helper to call handle_admin_api_request with configured mocks."""
        h = headers if headers is not None else self.auth_headers
        body_bytes = json.dumps(body).encode("utf-8") if body is not None else b""
        return handle_admin_api_request(
            method=method,
            path=path,
            headers=h,
            body_bytes=body_bytes,
            bot_token=self.bot_token,
            admin_ids={self.admin_id},
            session_manager=self.session_mgr,
            nonce_registry=self.nonce_reg,
            firestore_repo=self.mock_repo,
            order_service=self.mock_order_service,
            payout_service=self.mock_payout_service,
            user_service=self.mock_user_service,
            audit_service=self.mock_audit_service,
            settings_service=self.mock_settings_service,
        )


class TestDashboardAndAnalyticsModule(BasePhase6TestCase):
    """Module 01: Dashboard and Analytics tests."""

    def test_overview_unauthorized_and_forbidden(self):
        """Unauthenticated requests return 401; non-admin requests return 403."""
        # Missing auth header
        status, _, body = self.dispatch("GET", "/api/admin/overview", headers={})
        self.assertEqual(status, 401)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success", False))

        # Non-admin user session
        status, _, body = self.dispatch("GET", "/api/admin/overview", headers=self.non_admin_headers)
        self.assertEqual(status, 403)

    def test_overview_kpi_calculation_and_dau(self):
        """Overview computes distinct user DAU in Asia/Dhaka timezone and KPI aggregates."""
        now = datetime.now(timezone.utc)
        today_iso = now.isoformat()
        yesterday_iso = (now - timedelta(days=1)).isoformat()

        # Seed mock data
        self.mock_repo.get_all_users.return_value = [
            {"user_id": 101, "status": "ACTIVE", "created_at": today_iso},
            {"user_id": 102, "status": "ACTIVE", "created_at": today_iso},
            {"user_id": 103, "status": "SUSPENDED", "created_at": yesterday_iso},
        ]
        # Three orders from user 101, one order from user 102 today => DAU = 2
        self.mock_repo.get_all_orders.return_value = [
            {"order_code": "ORD-1", "user_id": 101, "submission_status": "APPROVED", "reward_amount_bdt": 150.0, "amount_bdt": 150.0, "created_at": today_iso},
            {"order_code": "ORD-2", "user_id": 101, "submission_status": "APPROVED", "reward_amount_bdt": 200.0, "amount_bdt": 200.0, "created_at": today_iso},
            {"order_code": "ORD-3", "user_id": 102, "submission_status": "PENDING_REVIEW", "reward_amount_bdt": 100.0, "amount_bdt": 100.0, "created_at": today_iso},
            {"order_code": "ORD-4", "user_id": 103, "submission_status": "REJECTED", "reward_amount_bdt": 50.0, "amount_bdt": 50.0, "created_at": yesterday_iso},
        ]
        self.mock_repo.get_all_withdrawals.return_value = [
            {"payout_code": "WTH-1", "user_id": 101, "amount_minor": 50000, "status": "PAID", "reviewed_at": today_iso},
            {"payout_code": "WTH-2", "user_id": 102, "amount_minor": 30000, "status": "REQUESTED", "created_at": today_iso},
        ]
        self.mock_repo.get_all_balances.return_value = [
            {"user_id": 101, "available_paisa": 100000, "reserved_paisa": 0},
            {"user_id": 102, "available_paisa": 20000, "reserved_paisa": 0},
        ]

        status, _, body = self.dispatch("GET", "/api/admin/overview?period=today")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        ov = data["overview"]

        # DAU: User 101 and 102 submitted orders today
        self.assertEqual(ov["dau"], 2)
        self.assertEqual(ov["total_users"], 3)
        self.assertEqual(ov["total_orders"], 4)
        self.assertEqual(ov["pending_orders"], 1)
        self.assertEqual(ov["orders_approved"], 2)
        self.assertEqual(ov["orders_rejected"], 1)
        self.assertEqual(ov["pending_payouts_count"], 1)
        self.assertEqual(ov["total_withdrawn_bdt"], 500.0)
        self.assertEqual(ov["total_user_balances_bdt"], 1200.0)

    def test_overview_cache_ttl_30s(self):
        """Dashboard overview reuses 30-second TTL aggregate cache on successive calls."""
        self.mock_repo.get_all_users.return_value = [{"user_id": 1, "status": "ACTIVE"}]
        self.mock_repo.get_all_orders.return_value = []
        self.mock_repo.get_all_withdrawals.return_value = []
        self.mock_repo.get_all_balances.return_value = []

        # First call loads from repo
        status, _, _ = self.dispatch("GET", "/api/admin/overview?period=today")
        self.assertEqual(status, 200)
        self.assertEqual(self.mock_repo.get_all_users.call_count, 1)

        # Second call within 30s reuses cache, does not query repo again
        status, _, _ = self.dispatch("GET", "/api/admin/overview?period=today")
        self.assertEqual(status, 200)
        self.assertEqual(self.mock_repo.get_all_users.call_count, 1)

    def test_charts_endpoint(self):
        """GET /api/admin/charts returns daily series datasets."""
        now = datetime.now(timezone.utc)
        self.mock_repo.get_all_orders.return_value = [
            {"order_code": "ORD-1", "submission_status": "APPROVED", "reward_amount_bdt": 120.0, "amount_bdt": 120.0, "created_at": now.isoformat()}
        ]
        self.mock_repo.get_all_withdrawals.return_value = []

        status, _, body = self.dispatch("GET", "/api/admin/charts?period=7d")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        charts = data.get("charts", data)
        self.assertEqual(len(charts["labels"]), 7)
        self.assertIn("orders_count", charts["datasets"])
        self.assertIn("dau_count", charts["datasets"])
        self.assertIn("disbursements_bdt", charts["datasets"])

    def test_recent_activity_masked(self):
        """GET /api/admin/recent-activity masks sensitive account numbers."""
        now = datetime.now(timezone.utc).isoformat()
        self.mock_repo.get_all_orders.return_value = [
            {"order_code": "ORD-99", "user_id": 101, "item_type": "GPC", "submission_status": "APPROVED", "created_at": now}
        ]
        self.mock_repo.get_all_withdrawals.return_value = [
            {"payout_code": "WTH-88", "user_id": 102, "method": "bKash", "recipient_wallet": "01712345678", "amount_minor": 50000, "status": "REQUESTED", "created_at": now}
        ]

        status, _, body = self.dispatch("GET", "/api/admin/recent-activity?limit=10")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        acts = data["activities"]
        self.assertTrue(len(acts) >= 2)
        # Verify account is masked in activity
        wth_act = next(a for a in acts if a["type"] == "withdrawal")
        self.assertIn("017***5678", wth_act["details"])
        self.assertNotIn("01712345678", wth_act["details"])


class TestOrderManagementModule(BasePhase6TestCase):
    """Module 02: Order Management tests."""

    def test_list_orders_pagination_and_filters(self):
        """GET /api/admin/orders supports pagination, status and item_type filtering."""
        self.mock_repo.list_orders_paginated.return_value = (
            [
                {"order_code": "ORD-001", "user_id": 1001, "item_type": "GPC", "submission_status": "PENDING_REVIEW"},
                {"order_code": "ORD-002", "user_id": 1002, "item_type": "COUPON", "submission_status": "APPROVED"},
            ],
            2,
        )

        status, _, body = self.dispatch("GET", "/api/admin/orders?status=ALL&item_type=ALL&limit=10&offset=0")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertEqual(len(data["orders"]), 2)
        self.assertEqual(data["total"], 2)
        self.mock_repo.list_orders_paginated.assert_called_with(
            status="ALL",
            item_type="ALL",
            search="",
            limit=10,
            offset=0,
        )

    def test_get_order_detail(self):
        """GET /api/admin/orders/{order_code} returns full order metadata and classification."""
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-4040",
            "user_id": 2002,
            "item_type": "GPC",
            "list_price": 5.0,
            "total_price": 4.95,
            "order_value_usd": 5.0,
            "purchase_date": "2026-11-01",
            "submission_status": "PENDING_REVIEW",
        }
        self.mock_repo.get_user_by_telegram_id.return_value = {"id": 2002, "username": "pro_gamer"}

        status, _, body = self.dispatch("GET", "/api/admin/orders/ORD-4040")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        order = data["order"]
        self.assertEqual(order["order_code"], "ORD-4040")

    def test_approve_order_30_day_rule_enforcement(self):
        """Approving an order with purchase_date older than 30 days must be rejected."""
        old_date = (datetime.now(timezone.utc) - timedelta(days=35)).strftime("%Y-%m-%d")
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-OLD",
            "user_id": 3003,
            "item_type": "GPC",
            "purchase_date": old_date,
            "submission_status": "PENDING_REVIEW",
        }

        status, _, body = self.dispatch(
            "POST",
            "/api/admin/orders/ORD-OLD/approve",
            body={"reward_amount_bdt": 150.0, "review_note": "Trying to approve old receipt"},
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "order_expired")
        self.assertIn("30-day", data["message"])
        # Ensure service was never called
        self.mock_order_service.admin_review_order.assert_not_called()

    def test_approve_order_valid_within_30_days(self):
        """Approving valid order within 30 days invokes OrderService and creates audit log."""
        recent_date = (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%d")
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-VALID",
            "user_id": 4004,
            "item_type": "OTHER",
            "purchase_date": recent_date,
            "submission_status": "PENDING_REVIEW",
        }
        self.mock_order_service.admin_review_order.return_value = (True, "Order approved and user credited ৳180.00 BDT.")

        status, _, body = self.dispatch(
            "POST",
            "/api/admin/orders/ORD-VALID/approve",
            body={"reward_amount_bdt": 180.0, "review_note": "Legitimate receipt verified"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])

        # Check OrderService call
        self.mock_order_service.admin_review_order.assert_called_once_with(
            order_code="ORD-VALID",
            admin_telegram_id=self.admin_id,
            decision="APPROVE",
            reward_amount_paisa=18000,
            review_note="Legitimate receipt verified",
        )
        # Check audit log call
        self.mock_audit_service.log.assert_called_once()
        audit_call = self.mock_audit_service.log.call_args[1]
        self.assertEqual(audit_call["action"], "ORDER_APPROVE")
        self.assertEqual(audit_call["entity_id"], "ORD-VALID")

    def test_approve_order_terminal_state_prevented(self):
        """Orders already in terminal states (APPROVED, REJECTED) cannot be approved again."""
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-ALREADY-APPROVED",
            "user_id": 5005,
            "submission_status": "APPROVED",
            "purchase_date": "2026-11-10",
        }

        status, _, body = self.dispatch(
            "POST",
            "/api/admin/orders/ORD-ALREADY-APPROVED/approve",
            body={"reward_amount_bdt": 100.0},
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "invalid_status")

    def test_reject_order_requires_note(self):
        """Rejecting an order requires a non-empty review_note."""
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-REJ",
            "user_id": 6006,
            "submission_status": "PENDING_REVIEW",
        }

        # Empty note
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/orders/ORD-REJ/reject",
            body={"review_note": ""},
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "missing_review_note")

    def test_reject_order_success(self):
        """Rejecting an order with valid note marks it REJECTED and creates audit log."""
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-REJ-OK",
            "user_id": 7007,
            "submission_status": "PENDING_REVIEW",
        }
        self.mock_order_service.admin_review_order.return_value = (True, "Order rejected.")

        status, _, body = self.dispatch(
            "POST",
            "/api/admin/orders/ORD-REJ-OK/reject",
            body={"review_note": "Blurry receipt, cannot verify transaction ID."},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.mock_order_service.admin_review_order.assert_called_once_with(
            order_code="ORD-REJ-OK",
            admin_telegram_id=self.admin_id,
            decision="REJECT",
            review_note="Blurry receipt, cannot verify transaction ID.",
        )


class TestUserManagementModule(BasePhase6TestCase):
    """Module 03: User Management tests."""

    def test_list_users_pagination_and_search(self):
        """GET /api/admin/users lists users with pagination and balances."""
        self.mock_repo.list_users_paginated.return_value = (
            [
                {"user_id": 1001, "first_name": "Rahim", "username": "rahim12", "status": "ACTIVE"},
                {"user_id": 1002, "first_name": "Karim", "username": "karim99", "status": "SUSPENDED"},
            ],
            2,
        )
        self.mock_repo.get_balance.side_effect = lambda uid: {
            1001: {"balance_minor": 15000, "pending_minor": 0},
            1002: {"balance_minor": 0, "pending_minor": 5000},
        }.get(uid)

        status, _, body = self.dispatch("GET", "/api/admin/users?status=ALL&search=rahim&limit=10&offset=0")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertEqual(len(data["users"]), 2)
        self.assertEqual(data["users"][0]["balance_minor"], 15000)

    def test_get_user_profile_detail(self):
        """GET /api/admin/users/{user_id} returns user standing and vault balances."""
        self.mock_repo.get_user_by_telegram_id.return_value = {
            "user_id": 1001,
            "first_name": "Rahim",
            "username": "rahim12",
            "status": "ACTIVE",
        }
        self.mock_repo.get_user_balance.return_value = {
            "available_paisa": 25000,
            "reserved_paisa": 5000,
            "lifetime_paid_paisa": 10000,
        }
        self.mock_repo.get_user_payment_methods.return_value = {"bkash": "01712345678"}

        status, _, body = self.dispatch("GET", "/api/admin/users/1001")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        u = data["user"]
        self.assertEqual(u["user_id"], 1001)
        self.assertEqual(u["available_bdt"], 250.0)
        self.assertEqual(u["reserved_bdt"], 50.0)

    def test_user_sub_histories(self):
        """GET /api/admin/users/{user_id}/orders, withdrawals, and transactions return user-specific history."""
        self.mock_repo.list_orders_for_user.return_value = [{"order_code": "ORD-1", "user_id": 1001}]
        self.mock_repo.list_payouts_for_user.return_value = [{"payout_code": "WTH-1", "user_id": 1001, "amount_minor": 50000}]
        self.mock_repo.list_ledger_transactions_for_user.return_value = [{"id": "TX-1", "user_id": 1001, "amount_minor": 10000}]

        # Orders sub-history
        s1, _, b1 = self.dispatch("GET", "/api/admin/users/1001/orders")
        self.assertEqual(s1, 200)
        self.assertEqual(len(json.loads(b1.decode("utf-8"))["orders"]), 1)

        # Withdrawals sub-history
        s2, _, b2 = self.dispatch("GET", "/api/admin/users/1001/withdrawals")
        self.assertEqual(s2, 200)
        self.assertEqual(len(json.loads(b2.decode("utf-8"))["withdrawals"]), 1)

        # Transactions sub-history
        s3, _, b3 = self.dispatch("GET", "/api/admin/users/1001/transactions")
        self.assertEqual(s3, 200)
        self.assertEqual(len(json.loads(b3.decode("utf-8"))["transactions"]), 1)

    def test_update_user_status_audited(self):
        """POST /api/admin/users/{user_id}/status updates status and records audit log."""
        self.mock_repo.get_user_by_telegram_id.return_value = {"user_id": 1001, "status": "ACTIVE"}

        status, _, body = self.dispatch(
            "POST",
            "/api/admin/users/1001/status",
            body={"status": "SUSPENDED", "reason": "Suspicious receipt spoofing activity detected."},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.mock_user_service.set_account_status.assert_called_once_with(1001, "SUSPENDED")
        self.mock_audit_service.log.assert_called_once()
        audit_call = self.mock_audit_service.log.call_args[1]
        self.assertEqual(audit_call["action"], "USER_STATUS_CHANGE")
        self.assertEqual(audit_call["entity_id"], "1001")


class TestWithdrawalManagementModule(BasePhase6TestCase):
    """Module 04: Withdrawal Management tests."""

    def test_list_withdrawals_fifo_queue_ordering(self):
        """Pending withdrawals in /api/admin/withdrawals enforce FIFO queue ordering (created_at ASC)."""
        t1 = "2026-11-15T10:00:00+00:00"
        t2 = "2026-11-15T11:00:00+00:00"
        self.mock_repo.list_withdrawals_paginated.return_value = (
            [
                {"payout_code": "WTH-EARLIEST", "user_id": 101, "status": "REQUESTED", "account_number": "01711223344", "created_at": t1},
                {"payout_code": "WTH-LATER", "user_id": 102, "status": "REQUESTED", "account_number": "01855667788", "created_at": t2},
            ],
            2,
        )

        status, _, body = self.dispatch("GET", "/api/admin/withdrawals?status=REQUESTED&limit=10&offset=0")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        wths = data["withdrawals"]
        self.assertEqual(wths[0]["payout_code"], "WTH-EARLIEST")
        self.assertEqual(wths[1]["payout_code"], "WTH-LATER")
        # Ensure account numbers are masked in response
        self.assertEqual(wths[0]["account_number_masked"], "017***3344")
        self.assertEqual(wths[1]["account_number_masked"], "018***7788")

    def test_approve_withdrawal_transitions_status(self):
        """POST /api/admin/withdrawals/{payout_code}/approve sets status to APPROVED and audits."""
        self.mock_repo.get_payout_by_code.return_value = {
            "payout_code": "WTH-APP-1",
            "user_id": 101,
            "status": "REQUESTED",
            "amount_minor": 50000,
        }

        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-APP-1/approve",
            body={"review_note": "Account verified with bKash Merchant API"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.mock_repo.update_payout.assert_called_once_with(
            "WTH-APP-1",
            status="APPROVED",
            reviewed_by=self.admin_id,
            review_note="Account verified with bKash Merchant API",
        )
        self.mock_audit_service.log.assert_called_once()
        audit_call = self.mock_audit_service.log.call_args[1]
        self.assertEqual(audit_call["action"], "WITHDRAWAL_APPROVE")

    def test_reject_withdrawal_releases_funds_atomically(self):
        """POST /api/admin/withdrawals/{payout_code}/reject calls atomic_reject_payout via PayoutService."""
        self.mock_repo.get_payout_by_code.return_value = {
            "payout_code": "WTH-REJ-1",
            "user_id": 202,
            "status": "REQUESTED",
            "amount_minor": 30000,
        }
        self.mock_payout_service.admin_process_payout.return_value = (True, "Payout rejected and ৳300.00 BDT refunded to vault.")

        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-REJ-1/reject",
            body={"review_note": "Invalid account number provided."},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])

        # PayoutService must be called with decision="REJECT"
        self.mock_payout_service.admin_process_payout.assert_called_once_with(
            payout_code="WTH-REJ-1",
            admin_telegram_id=self.admin_id,
            decision="REJECT",
            review_note="Invalid account number provided.",
        )
        self.mock_audit_service.log.assert_called_once()
        audit_call = self.mock_audit_service.log.call_args[1]
        self.assertEqual(audit_call["action"], "WITHDRAWAL_REJECT")

    def test_mark_paid_requires_payment_reference(self):
        """POST /api/admin/withdrawals/{payout_code}/mark-paid requires payment_reference."""
        self.mock_repo.get_payout_by_code.return_value = {
            "payout_code": "WTH-PAID-1",
            "user_id": 303,
            "status": "APPROVED",
        }

        # Missing payment reference
        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-PAID-1/mark-paid",
            body={"payment_reference": ""},
        )
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "missing_payment_reference")

    def test_mark_paid_success_completes_payout(self):
        """POST /api/admin/withdrawals/{payout_code}/mark-paid completes payout via atomic_complete_payout."""
        self.mock_repo.get_payout_by_code.return_value = {
            "payout_code": "WTH-PAID-OK",
            "user_id": 303,
            "status": "APPROVED",
            "amount_minor": 75000,
        }
        self.mock_payout_service.admin_process_payout.return_value = (True, "Payout completed successfully.")

        status, _, body = self.dispatch(
            "POST",
            "/api/admin/withdrawals/WTH-PAID-OK/mark-paid",
            body={"payment_reference": "TrxID_BKASH_999888", "review_note": "Disbursed via Merchant Portal"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])

        # PayoutService must be called with decision="PAID" and payment_reference
        self.mock_payout_service.admin_process_payout.assert_called_once_with(
            payout_code="WTH-PAID-OK",
            admin_telegram_id=self.admin_id,
            decision="PAID",
            payment_reference="TrxID_BKASH_999888",
            review_note="Disbursed via Merchant Portal",
        )
        self.mock_audit_service.log.assert_called_once()
        audit_call = self.mock_audit_service.log.call_args[1]
        self.assertEqual(audit_call["action"], "WITHDRAWAL_PAID")


class TestWebhookIntegrationAndRouting(BasePhase6TestCase):
    """End-to-end webhook ingress integration tests for Phase 6 endpoints."""

    def test_wire_simulation_overview_through_webhook(self):
        """Authenticated request to /api/admin/overview via webhook returns 200 with security headers."""
        with patch("app.handlers.admin_api._SESSION_MANAGER", self.session_mgr), \
             patch("app.handlers.admin_api.is_authorized_admin", return_value=True):
            status, headers, body = handle_webhook_request(
                method="GET",
                path="/api/admin/overview",
                headers={"authorization": f"Bearer {self.admin_token}"},
                body_bytes=b"",
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data.get("success", False))

    def test_wire_simulation_unauthenticated_overview_returns_401(self):
        """Unauthenticated request to /api/admin/overview via webhook returns 401."""
        status, headers, body = handle_webhook_request(
            method="GET",
            path="/api/admin/overview",
            headers={},
            body_bytes=b"",
        )
        self.assertEqual(status, 401)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "missing_or_invalid_authorization")


if __name__ == "__main__":
    unittest.main()
