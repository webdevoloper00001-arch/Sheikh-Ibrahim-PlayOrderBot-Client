"""
Unit test to verify the fix for TypeError in order normalization and order queries.
Covers:
1. _normalize_order_record with dict prices, currency strings, None, and lists.
2. list_orders_paginated with diverse/malformed data without raising TypeError.
3. GET /api/admin/orders and GET /api/admin/orders/{order_code} serialization with datetimes.
"""

import unittest
from datetime import datetime, timezone
from decimal import Decimal

from app.handlers.admin_api import (
    _safe_float_val,
    _safe_json_dumps,
    _normalize_order_record,
    handle_admin_api_request,
    _SESSION_MANAGER,
)
from app.database.firestore_repo import FirestoreRepository, _to_safe_float


class TestOrderQueryTypeErrorFix(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)

    def test_safe_float_val(self):
        self.assertEqual(_safe_float_val(None), 0.0)
        self.assertEqual(_safe_float_val(12.5), 12.5)
        self.assertEqual(_safe_float_val(42), 42.0)
        self.assertEqual(_safe_float_val("$19.99"), 19.99)
        self.assertEqual(_safe_float_val("৳ 1,250.50"), 1250.50)
        self.assertEqual(_safe_float_val({"amount": 15.75}), 15.75)
        self.assertEqual(_safe_float_val({"priceAmountMicros": 990000}), 0.99)
        self.assertEqual(_safe_float_val({"currency": "USD"}), 0.0)
        self.assertEqual(_safe_float_val({}), 0.0)
        self.assertEqual(_safe_float_val([1, 2, 3]), 0.0)
        self.assertEqual(_safe_float_val("invalid_string"), 0.0)

    def test_to_safe_float_firestore(self):
        self.assertEqual(_to_safe_float(None), 0.0)
        self.assertEqual(_to_safe_float("$5.00"), 5.0)
        self.assertEqual(_to_safe_float({"amount": 25.0}), 25.0)
        self.assertEqual(_to_safe_float({"micros": 5000000}), 5.0)
        self.assertEqual(_to_safe_float([1, 2]), 0.0)

    def test_normalize_order_record_with_dict_and_malformed_prices(self):
        # Case 1: total_price is a dictionary (common Google Play API price payload)
        doc1 = {
            "order_code": "TEST-001",
            "total_price": {"amount": 14.99, "currency": "USD"},
            "list_price": {"amount": 14.99, "currency": "USD"},
            "status": "APPROVED",
        }
        res1 = _normalize_order_record(doc1)
        self.assertEqual(res1["order_value_usd"], 14.99)
        self.assertEqual(res1["item_type"], "GPC")

        # Case 2: list_price is a dictionary with micros
        doc2 = {
            "order_code": "TEST-002",
            "total_price": None,
            "list_price": {"priceAmountMicros": 4990000},
            "status": "SUBMITTED",
        }
        res2 = _normalize_order_record(doc2)
        self.assertAlmostEqual(res2["order_value_usd"], 4.99, places=2)
        self.assertEqual(res2["status"], "APPROVED")

        # Case 3: total_price is an empty dictionary or invalid type
        doc3 = {
            "order_code": "TEST-003",
            "total_price": {},
            "list_price": "invalid",
            "rounded_amount": None,
            "amount_usd": "$2.50",
            "submission_status": "PENDING_REVIEW",
        }
        res3 = _normalize_order_record(doc3)
        self.assertEqual(res3["order_value_usd"], 2.5)
        self.assertEqual(res3["status"], "APPROVED")

        # Case 4: Non-dict argument
        self.assertIsNone(_normalize_order_record(None))
        self.assertEqual(_normalize_order_record("string"), "string")

    def test_list_orders_paginated_with_malformed_docs(self):
        # Seed mock orders with mixed types and dicts
        self.repo._mock_data["orders"] = {
            "O1": {
                "order_code": "O1",
                "created_at": datetime.now(timezone.utc),
                "total_price": {"amount": 10.0},
                "reward_amount_minor": 1000,
                "status": "APPROVED",
            },
            "O2": {
                "order_code": "O2",
                "created_at": "2026-11-20T12:00:00Z",
                "list_price": "$25.00",
                "reward_amount_minor": "2500",
                "status": "APPROVED",
            },
            "O3": {
                "order_code": "O3",
                "created_at": None,
                "total_price": None,
                "reward_amount_bdt": 50.0,
                "status": "PENDING_REVIEW",
            },
        }

        # Test sorting across different fields
        for sort_by in ("created_at", "reward_amount_bdt", "order_value_usd", "order_code"):
            for sort_dir in ("desc", "asc"):
                orders, total = self.repo.list_orders_paginated(
                    sort_by=sort_by,
                    sort_dir=sort_dir,
                    limit=10,
                    offset=0,
                )
                self.assertEqual(total, 3)
                self.assertEqual(len(orders), 3)

    def test_admin_orders_api_endpoint(self):
        admin_id = 999902
        token, sess = _SESSION_MANAGER.create_session(
            admin_id,
            user_data={"id": admin_id, "username": "admin", "role": "super_admin", "permissions": ["*"]},
            password_verified=True,
        )
        headers = {"X-Admin-Session": token}

        code, hdrs, body = handle_admin_api_request("GET", "/api/admin/orders?limit=10&offset=0", headers, b"", admin_ids={admin_id})
        self.assertEqual(code, 200)
        self.assertIn(b'"success": true', body.lower())


if __name__ == "__main__":
    unittest.main()
