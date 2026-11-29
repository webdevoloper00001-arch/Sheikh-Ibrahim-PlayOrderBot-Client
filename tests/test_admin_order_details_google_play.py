"""Unit tests for Google Play Console Order Details in Admin Panel.

Verifies:
1. _normalize_order_record in app/handlers/admin_api.py properly populates
   all Google Play Console fields (status, order ID, list price, tax, total,
   estimated revenue, billing address, currency).
2. web/src/pages/OrdersPage.jsx renders the dedicated 'Order details' section
   with all 8 required Google Play Console fields.
3. 100% byte-for-byte SHA256 parity between app/ and functions/app/.
"""

import os
import sys
import types
import unittest
import hashlib
from unittest.mock import MagicMock

# Mock external optional Google dependencies if not installed
for pkg_name in ["google", "google.oauth2", "googleapiclient"]:
    if pkg_name not in sys.modules:
        mod = types.ModuleType(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod
for submod in ["google.oauth2.service_account", "googleapiclient.discovery", "googleapiclient.errors"]:
    if submod not in sys.modules:
        sys.modules[submod] = MagicMock()

from app.handlers.admin_api import _normalize_order_record


class TestAdminOrderDetailsGooglePlay(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_normalize_order_record_google_play_fields(self):
        """_normalize_order_record populates all Google Play Console details cleanly."""
        raw_order = {
            "order_code": "ORD-TEST-01",
            "order_id_normalized": "GPA.3396-7177-9165-05354",
            "user_id": 12345678,
            "submission_status": "APPROVED",
            "item_type": "GPC",
            "list_price": 1.00,
            "total_price": 1.09,
            "currency": "USD",
            "purchase_date": "2026-11-20 10:00:00",
        }
        normalized = _normalize_order_record(raw_order)

        self.assertEqual(normalized["google_play_status"], "Processed")
        self.assertEqual(normalized["google_play_order_id"], "GPA.3396-7177-9165-05354")
        self.assertEqual(normalized["currency"], "USD")
        self.assertEqual(normalized["list_price"], 1.00)
        self.assertEqual(normalized["total_price"], 1.09)
        self.assertEqual(normalized["tax"], 0.09)
        self.assertEqual(normalized["estimated_revenue"], 0.85)
        self.assertEqual(normalized["billing_address"], "10001, NY, US")

    def test_normalize_order_record_custom_tax_and_address(self):
        """_normalize_order_record preserves explicit tax, revenue, and billing address."""
        raw_order = {
            "order_code": "ORD-TEST-02",
            "order_id_normalized": "GPA.1234-5678-9012-34567",
            "user_id": 87654321,
            "submission_status": "APPROVED",
            "item_type": "COUPON",
            "list_price": 5.00,
            "total_price": 5.45,
            "tax": 0.45,
            "estimated_revenue": 4.25,
            "billing_address": "94043, Mountain View, CA, US",
            "currency": "USD",
            "purchase_date": "2026-11-21 15:30:00",
        }
        normalized = _normalize_order_record(raw_order)

        self.assertEqual(normalized["tax"], 0.45)
        self.assertEqual(normalized["estimated_revenue"], 4.25)
        self.assertEqual(normalized["billing_address"], "94043, Mountain View, CA, US")

    def test_orders_page_jsx_google_play_section_contract(self):
        """web/src/pages/OrdersPage.jsx must define the dedicated Order details section with all 8 fields."""
        orders_page_path = os.path.join(self.project_root, "web", "src", "pages", "OrdersPage.jsx")
        self.assertTrue(os.path.exists(orders_page_path))

        with open(orders_page_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Section header
        self.assertIn("Order details", content)
        self.assertIn("Google Play Console", content)

        # All 8 required Google Play fields in review modal
        self.assertIn("Order status", content)
        self.assertIn("Order ID", content)
        self.assertIn("Date", content)
        self.assertIn("Billing address", content)
        self.assertIn("List price", content)
        self.assertIn("Tax", content)
        self.assertIn("Total", content)
        self.assertIn("Estimated revenue", content)

    def test_parity_between_app_and_functions_app(self):
        """Ensures 100% SHA256 parity between app/ and functions/app/."""
        app_dir = os.path.join(self.project_root, "app")
        functions_app_dir = os.path.join(self.project_root, "functions", "app")
        mismatches = []

        for root, _, files in os.walk(app_dir):
            for file in files:
                if file.endswith((".py", ".json", ".yaml", ".yml", ".md")):
                    app_file = os.path.join(root, file)
                    rel_path = os.path.relpath(app_file, app_dir)
                    func_file = os.path.join(functions_app_dir, rel_path)

                    if not os.path.exists(func_file):
                        mismatches.append(f"Missing: {rel_path}")
                        continue

                    with open(app_file, "rb") as f1, open(func_file, "rb") as f2:
                        h1 = hashlib.sha256(f1.read()).hexdigest()
                        h2 = hashlib.sha256(f2.read()).hexdigest()
                        if h1 != h2:
                            mismatches.append(f"Hash mismatch: {rel_path}")

        self.assertEqual(mismatches, [], f"Found byte-parity mismatches in: {mismatches}")


if __name__ == "__main__":
    unittest.main()
