"""
Module 01 Dashboard Comprehensive Bugfix & Regression Test Battery.

Covers:
1. RBAC authorization (Super Admin, Auditor, Support Agent, unauthenticated, password gate).
2. Custom date ranges (valid ranges, start > end inversion, 90-day cap, presets, Dhaka timezone).
3. Registration timestamps (created_at, registered_at, missing, duplicates).
4. Queue latency metrics (pending order age, pending payout age, empty queue handling).
5. Recent activity events (user registrations, chronological order, deduplication, PII masking).
"""

import json
import unittest
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

from app.services.admin_dashboard_service import (
    AdminDashboardService,
    get_period_boundaries,
    get_dhaka_now,
    parse_iso_or_sql_dt,
    mask_wallet_account,
    clear_dashboard_cache,
    DHAKA_TZ,
)
from app.handlers.admin_api import (
    has_admin_permission,
    handle_admin_api_request,
    AdminSessionManager,
)


class TestModule01DashboardBugfix(unittest.TestCase):
    """Deep verification of all Module 01 Dashboard fixes."""

    def setUp(self):
        clear_dashboard_cache()
        self.ref_now = datetime(2026, 11, 23, 12, 0, 0, tzinfo=timezone.utc)
        self.ref_ts = self.ref_now.timestamp()

        # Seed mock repository
        self.mock_repo = MagicMock()
        self.mock_repo.use_mock = True
        self.mock_repo._mock_data = {
            "users": {},
            "orders": {},
            "withdrawals": {},
            "balances": {},
            "audit_logs": {},
        }

        self.service = AdminDashboardService(firestore_repo=self.mock_repo)

    # -------------------------------------------------------------------------
    # 1. RBAC Tests
    # -------------------------------------------------------------------------
    def test_rbac_super_admin_has_dashboard_permission(self):
        """Super Admin has full dashboard:read permission."""
        user_data = {"id": 1815918735, "role": "super_admin"}
        self.assertTrue(
            has_admin_permission(1815918735, "dashboard:read", user_data=user_data, admin_ids={1815918735})
        )

    def test_rbac_auditor_has_dashboard_permission(self):
        """Auditor / Compliance has read-only dashboard:read permission."""
        user_data = {"id": 222333, "role": "auditor"}
        self.assertTrue(
            has_admin_permission(222333, "dashboard:read", user_data=user_data, admin_ids={1815918735, 222333})
        )

    def test_rbac_operator_has_dashboard_permission(self):
        """Operator role has operational dashboard:read permission."""
        user_data = {"id": 333444, "role": "operator"}
        self.assertTrue(
            has_admin_permission(333444, "dashboard:read", user_data=user_data, admin_ids={1815918735, 333444})
        )

    def test_rbac_viewer_has_dashboard_permission(self):
        """Viewer / ReadOnly role has dashboard:read permission."""
        user_data = {"id": 444555, "role": "viewer"}
        self.assertTrue(
            has_admin_permission(444555, "dashboard:read", user_data=user_data, admin_ids={1815918735, 444555})
        )

    def test_rbac_support_agent_denied_dashboard_permission(self):
        """Support Agent lacks dashboard:read permission (prevent financial metric exposure)."""
        user_data = {"id": 555666, "role": "support_agent"}
        self.assertFalse(
            has_admin_permission(555666, "dashboard:read", user_data=user_data, admin_ids={1815918735, 555666})
        )

    def test_rbac_support_alias_denied_dashboard_permission(self):
        """Generic 'support' or 'agent' role is strictly denied dashboard:read."""
        for role_name in ("support", "agent"):
            user_data = {"id": 777888, "role": role_name}
            self.assertFalse(
                has_admin_permission(777888, "dashboard:read", user_data=user_data, admin_ids={1815918735, 777888})
            )

    def test_rbac_unauthorized_user_denied_dashboard_permission(self):
        """Non-admin user ID is denied dashboard:read."""
        self.assertFalse(
            has_admin_permission(999999, "dashboard:read", user_data=None, admin_ids={1815918735})
        )

    def test_api_endpoint_rbac_enforcement_for_support_agent(self):
        """Support agent session hitting /api/admin/overview receives HTTP 403 Forbidden."""
        session_mgr = AdminSessionManager(firestore_repo=self.mock_repo)
        token, session = session_mgr.create_session(
            user_id=555666,
            user_data={"id": 555666, "role": "support_agent"},
            password_verified=True,
        )

        headers = {
            "Authorization": f"Bearer {token}",
            "Host": "localhost",
        }

        # 1. Overview
        code, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/overview",
            headers=headers,
            body_bytes=b"",
            admin_ids={1815918735, 555666},
            session_manager=session_mgr,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(code, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "forbidden_insufficient_permissions")

        # 2. Charts
        code, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/charts",
            headers=headers,
            body_bytes=b"",
            admin_ids={1815918735, 555666},
            session_manager=session_mgr,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(code, 403)

        # 3. Recent Activity
        code, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/recent-activity",
            headers=headers,
            body_bytes=b"",
            admin_ids={1815918735, 555666},
            session_manager=session_mgr,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(code, 403)

    def test_api_endpoint_rbac_allow_super_admin(self):
        """Super Admin session hitting /api/admin/overview receives HTTP 200 OK."""
        session_mgr = AdminSessionManager(firestore_repo=self.mock_repo)
        token, session = session_mgr.create_session(
            user_id=1815918735,
            user_data={"id": 1815918735, "role": "super_admin"},
            password_verified=True,
        )

        headers = {
            "Authorization": f"Bearer {token}",
            "Host": "localhost",
        }

        code, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/overview",
            headers=headers,
            body_bytes=b"",
            admin_ids={1815918735},
            session_manager=session_mgr,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertIn("overview", data)

    def test_api_endpoint_password_gate_unverified_returns_403(self):
        """Admin without password verification is gated with password_verification_required."""
        session_mgr = AdminSessionManager(firestore_repo=self.mock_repo)
        token, session = session_mgr.create_session(
            user_id=1815918735,
            user_data={"id": 1815918735, "role": "super_admin"},
            password_verified=False,
        )

        headers = {
            "Authorization": f"Bearer {token}",
            "Host": "localhost",
        }

        code, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/overview",
            headers=headers,
            body_bytes=b"",
            admin_ids={1815918735},
            session_manager=session_mgr,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(code, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "password_verification_required")

    def test_api_endpoint_unauthenticated_returns_401(self):
        """Unauthenticated call to /api/admin/overview returns HTTP 401 Unauthorized."""
        session_mgr = AdminSessionManager(firestore_repo=self.mock_repo)
        code, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/overview",
            headers={"Host": "localhost"},
            body_bytes=b"",
            admin_ids={1815918735},
            session_manager=session_mgr,
            firestore_repo=self.mock_repo,
        )
        self.assertEqual(code, 401)

    # -------------------------------------------------------------------------
    # 2. Custom Date Range Tests
    # -------------------------------------------------------------------------
    def test_custom_date_range_boundaries(self):
        """Verify custom date range produces correct UTC boundaries from Dhaka dates."""
        s_utc, e_utc, norm_period = get_period_boundaries(
            period="custom",
            start_date_str="2026-11-01",
            end_date_str="2026-11-15",
            now_dt=self.ref_now,
        )
        self.assertEqual(norm_period, "custom")
        # In Dhaka (UTC+6):
        s_dhaka = s_utc.astimezone(DHAKA_TZ)
        e_dhaka = e_utc.astimezone(DHAKA_TZ)
        self.assertEqual(s_dhaka.strftime("%Y-%m-%d %H:%M:%S"), "2026-11-01 00:00:00")
        self.assertEqual(e_dhaka.strftime("%Y-%m-%d %H:%M:%S"), "2026-11-15 23:59:59")

    def test_custom_date_range_inverted_auto_swap(self):
        """Start date after end date is automatically safely swapped by backend."""
        s_utc, e_utc, norm_period = get_period_boundaries(
            period="custom",
            start_date_str="2026-11-20",
            end_date_str="2026-11-10",
            now_dt=self.ref_now,
        )
        self.assertEqual(norm_period, "custom")
        self.assertTrue(s_utc < e_utc)
        self.assertEqual(s_utc.astimezone(DHAKA_TZ).strftime("%Y-%m-%d"), "2026-11-10")
        self.assertEqual(e_utc.astimezone(DHAKA_TZ).strftime("%Y-%m-%d"), "2026-11-20")

    def test_custom_date_range_90_day_cap(self):
        """Custom windows greater than 90 days are capped at 90 days."""
        s_utc, e_utc, _ = get_period_boundaries(
            period="custom",
            start_date_str="2026-01-01",
            end_date_str="2026-06-01",
            now_dt=self.ref_now,
        )
        delta_days = (e_utc - s_utc).days
        self.assertLessEqual(delta_days, 91)

    # -------------------------------------------------------------------------
    # 3. Registration Timestamp Tests
    # -------------------------------------------------------------------------
    def test_user_registration_timestamp_created_at_and_registered_at(self):
        """Users with created_at or legacy registered_at are both recognized."""
        now_iso = self.ref_now.isoformat()
        sample_users = [
            {"id": 101, "created_at": now_iso},
            {"id": 102, "registered_at": now_iso},
            {"id": 103, "created_at": (self.ref_now - timedelta(days=10)).isoformat()},
            {"id": 104, "missing_all_dates": True},  # Missing timestamp
        ]
        self.mock_repo.get_all_users.return_value = sample_users
        res = self.service.get_overview(period="today", now_ts=self.ref_ts, bypass_cache=True)
        self.assertTrue(res.get("success"))
        kpis = res["kpis"]
        self.assertEqual(kpis["total_users"], 4)
        # Users 101 and 102 are today
        self.assertEqual(kpis["new_users_today"], 2)

    def test_user_registration_duplicate_prevention(self):
        """Duplicate user IDs across collections are counted once."""
        now_iso = self.ref_now.isoformat()
        sample_users = [
            {"id": 101, "telegram_id": 101, "created_at": now_iso},
            {"id": 101, "telegram_id": 101, "registered_at": now_iso},  # Duplicate ID
            {"id": 102, "created_at": now_iso},
        ]
        self.mock_repo.get_all_users.return_value = sample_users
        res = self.service.get_overview(period="today", now_ts=self.ref_ts, bypass_cache=True)
        self.assertEqual(res["kpis"]["total_users"], 2)
        self.assertEqual(res["kpis"]["new_users_today"], 2)

    # -------------------------------------------------------------------------
    # 4. Queue Latency Tests
    # -------------------------------------------------------------------------
    def test_queue_latency_calculations_with_pending_items(self):
        """Oldest pending order and payout ages in minutes are accurately calculated."""
        order_age_minutes = 45
        payout_age_minutes = 75

        orders = [
            {
                "order_code": "ORD-P1",
                "submission_status": "PENDING",
                "created_at": (self.ref_now - timedelta(minutes=order_age_minutes)).isoformat(),
            }
        ]
        withdrawals = [
            {
                "payout_code": "PAY-P1",
                "status": "REQUESTED",
                "created_at": (self.ref_now - timedelta(minutes=payout_age_minutes)).isoformat(),
            }
        ]

        self.mock_repo.get_all_orders.return_value = orders
        self.mock_repo.get_all_withdrawals.return_value = withdrawals
        self.mock_repo.get_all_users.return_value = []
        self.mock_repo.get_all_balances.return_value = []

        res = self.service.get_overview(period="today", now_ts=self.ref_ts, bypass_cache=True)
        qh = res.get("queue_health", {})

        self.assertEqual(qh["pending_orders"], 1)
        self.assertEqual(qh["pending_payouts"], 1)
        self.assertAlmostEqual(qh["oldest_order_age_minutes"], order_age_minutes, delta=1)
        self.assertAlmostEqual(qh["oldest_payout_age_minutes"], payout_age_minutes, delta=1)

    def test_queue_latency_empty_queues_return_zero(self):
        """When no pending items exist, oldest ages return 0."""
        self.mock_repo.get_all_orders.return_value = [
            {"order_code": "ORD-D1", "submission_status": "APPROVED", "created_at": self.ref_now.isoformat()}
        ]
        self.mock_repo.get_all_withdrawals.return_value = [
            {"payout_code": "PAY-D1", "status": "PAID", "created_at": self.ref_now.isoformat()}
        ]
        self.mock_repo.get_all_users.return_value = []
        self.mock_repo.get_all_balances.return_value = []

        res = self.service.get_overview(period="today", now_ts=self.ref_ts, bypass_cache=True)
        qh = res.get("queue_health", {})

        self.assertEqual(qh["pending_orders"], 0)
        self.assertEqual(qh["pending_payouts"], 0)
        self.assertEqual(qh["oldest_order_age_minutes"], 0)
        self.assertEqual(qh["oldest_payout_age_minutes"], 0)

    # -------------------------------------------------------------------------
    # 5. Recent Activity Stream Tests
    # -------------------------------------------------------------------------
    def test_recent_activity_includes_user_registrations(self):
        """Recent activity feed includes user registration events."""
        u_dt = (self.ref_now - timedelta(minutes=10)).isoformat()
        o_dt = (self.ref_now - timedelta(minutes=5)).isoformat()
        w_dt = (self.ref_now - timedelta(minutes=2)).isoformat()

        self.mock_repo.get_all_orders.return_value = [
            {"order_code": "ORD-ACT-1", "submission_status": "APPROVED", "created_at": o_dt, "reward_amount_minor": 10000}
        ]
        self.mock_repo.get_all_withdrawals.return_value = [
            {"payout_code": "PAY-ACT-1", "status": "REQUESTED", "created_at": w_dt, "amount_minor": 5000, "recipient_wallet": "01712345678"}
        ]
        self.mock_repo.get_all_users.return_value = [
            {"id": 987654, "username": "newtrader", "account_status": "active", "created_at": u_dt}
        ]
        self.mock_repo.get_recent_audit_logs.return_value = []

        events = self.service.get_recent_activity(limit=10)
        self.assertEqual(len(events), 3)

        # Reverse chronological ordering check: w_dt (2m ago) > o_dt (5m ago) > u_dt (10m ago)
        self.assertEqual(events[0]["type"], "withdrawal")
        self.assertEqual(events[1]["type"], "order")
        self.assertEqual(events[2]["type"], "user")

        user_evt = events[2]
        self.assertEqual(user_evt["id"], "evt_user_987654")
        self.assertEqual(user_evt["status"], "ACTIVE")
        self.assertTrue(user_evt["status"].isupper())
        self.assertIn("@ne***", user_evt["title"])
        self.assertEqual(user_evt["user_id"], 987654)

    def test_recent_activity_deduplication_and_masking(self):
        """Duplicate users are not added twice and sensitive information is masked."""
        now_iso = self.ref_now.isoformat()
        self.mock_repo.get_all_orders.return_value = []
        self.mock_repo.get_all_withdrawals.return_value = [
            {"payout_code": "PAY-M1", "status": "PAID", "created_at": now_iso, "amount_minor": 15000, "recipient_wallet": "01887654321"}
        ]
        self.mock_repo.get_all_users.return_value = [
            {"id": 111, "username": "alice_secret", "created_at": now_iso},
            {"id": 111, "username": "alice_secret", "registered_at": now_iso},  # Duplicate
        ]
        self.mock_repo.get_recent_audit_logs.return_value = []

        events = self.service.get_recent_activity(limit=10)
        user_events = [e for e in events if e["type"] == "user"]
        self.assertEqual(len(user_events), 1)

        # Masking check: wallet in withdrawal is masked
        withdrawal_evt = [e for e in events if e["type"] == "withdrawal"][0]
        self.assertIn("018***4321", withdrawal_evt["details"])


if __name__ == "__main__":
    unittest.main()
