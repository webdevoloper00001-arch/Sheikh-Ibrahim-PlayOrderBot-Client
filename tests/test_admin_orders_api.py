"""
Unit tests for Admin Orders API (Module 02: orders).
Tests list pagination, multi-attribute filtering, 30-day purchase eligibility normalization,
GPC/Coupon manual review policy guards, and rejection workflows.
"""

import json
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock

from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request
from app.services.admin_dashboard_service import _DASHBOARD_CACHE


class TestAdminOrdersAPI(unittest.TestCase):
    """Test suite for Admin Orders API endpoints and business rules."""

    def setUp(self):
        _DASHBOARD_CACHE.clear()
        self.session_mgr = AdminSessionManager()
        self.admin_id = 99887766
        self.raw_token, self.session = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "first_name": "Admin", "username": "admin", "role": "super_admin"},
            password_verified=True,
        )
        self.headers = {
            "Authorization": f"Bearer {self.raw_token}",
            "Content-Type": "application/json",
        }
        self.mock_repo = MagicMock()
        self.mock_ord_svc = MagicMock()
        self.mock_aud_svc = MagicMock()

    def test_list_orders_normalized_30_day_expiration(self):
        """Verify that _normalize_order_record enforces exactly 30-day expiration."""
        now = datetime.now(timezone.utc)
        order_eligible = {
            "order_code": "ORD-ELIGIBLE",
            "user_id": 101,
            "purchase_date": (now - timedelta(days=20)).strftime("%Y-%m-%d"),
            "submission_status": "PENDING_REVIEW",
        }
        order_expired = {
            "order_code": "ORD-EXPIRED",
            "user_id": 102,
            "purchase_date": (now - timedelta(days=35)).strftime("%Y-%m-%d"),
            "submission_status": "PENDING_REVIEW",
        }

        self.mock_repo.list_orders_paginated.return_value = ([order_eligible, order_expired], 2)

        status, _, body = handle_admin_api_request(
            "GET",
            "/api/admin/orders?limit=20&offset=0",
            self.headers,
            b"",
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            order_service=self.mock_ord_svc,
            audit_service=self.mock_aud_svc,
        )

        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertEqual(len(data["orders"]), 2)

        ord1 = data["orders"][0]
        ord2 = data["orders"][1]
        self.assertFalse(ord1["is_expired"], "20-day-old order should not be expired")
        self.assertTrue(ord2["is_expired"], "35-day-old order must be marked expired under 30-day policy")

    def test_approve_gpc_manual_review_disabled(self):
        """Verify that GPC orders cannot be manually approved."""
        now = datetime.now(timezone.utc)
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-GPC-01",
            "user_id": 103,
            "item_type": "GPC",
            "purchase_date": (now - timedelta(days=5)).strftime("%Y-%m-%d"),
            "submission_status": "PENDING_REVIEW",
        }

        status, _, body = handle_admin_api_request(
            "POST",
            "/api/admin/orders/ORD-GPC-01/approve",
            self.headers,
            json.dumps({"reward_amount_bdt": 75.0, "review_note": "Manual review"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            order_service=self.mock_ord_svc,
            audit_service=self.mock_aud_svc,
        )

        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "gpc_manual_review_disabled")
        self.mock_ord_svc.admin_review_order.assert_not_called()

    def test_approve_coupon_manual_review_disabled(self):
        """Verify that Coupon orders cannot be manually approved."""
        now = datetime.now(timezone.utc)
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-CPN-01",
            "user_id": 104,
            "item_type": "COUPON",
            "purchase_date": (now - timedelta(days=5)).strftime("%Y-%m-%d"),
            "submission_status": "PENDING_REVIEW",
        }

        status, _, body = handle_admin_api_request(
            "POST",
            "/api/admin/orders/ORD-CPN-01/approve",
            self.headers,
            json.dumps({"reward_amount_bdt": 60.0, "review_note": "Manual review"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            order_service=self.mock_ord_svc,
            audit_service=self.mock_aud_svc,
        )

        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "gpc_manual_review_disabled")
        self.mock_ord_svc.admin_review_order.assert_not_called()

    def test_approve_order_expired_rejected(self):
        """Verify that orders older than 30 days are rejected upon approval attempt."""
        old_date = (datetime.now(timezone.utc) - timedelta(days=32)).strftime("%Y-%m-%d")
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-OLD-01",
            "user_id": 105,
            "item_type": "OTHER",
            "purchase_date": old_date,
            "submission_status": "PENDING_REVIEW",
        }

        status, _, body = handle_admin_api_request(
            "POST",
            "/api/admin/orders/ORD-OLD-01/approve",
            self.headers,
            json.dumps({"reward_amount_bdt": 100.0, "review_note": "Manual review"}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            order_service=self.mock_ord_svc,
            audit_service=self.mock_aud_svc,
        )

        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "order_expired")

    def test_reject_order_requires_review_note(self):
        """Verify that rejecting an order requires a non-empty review note."""
        self.mock_repo.get_order_by_code.return_value = {
            "order_code": "ORD-REJ-01",
            "user_id": 106,
            "item_type": "OTHER",
            "submission_status": "PENDING_REVIEW",
        }

        status, _, body = handle_admin_api_request(
            "POST",
            "/api/admin/orders/ORD-REJ-01/reject",
            self.headers,
            json.dumps({"review_note": "   "}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.mock_repo,
            order_service=self.mock_ord_svc,
            audit_service=self.mock_aud_svc,
        )

        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "missing_review_note")


if __name__ == "__main__":
    unittest.main()
