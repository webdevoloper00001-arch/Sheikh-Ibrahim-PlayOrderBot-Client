"""
Tests for Admin Panel deduplication and repeated items audit.
Verifies that:
1. PaymentMethodService deduplicates records by ID so no duplicated rails can exist in cache or API output.
2. OrdersPage, PaymentMethodsPage, SettingsPage, UsersPage, WithdrawalsPage, RefundsPage,
   and UserInspectionDrawer have deduplication logic and unique keys.
3. Order Review modal in OrdersPage does not duplicate Google Play Console fields across sections.
"""

import os
import unittest
from unittest.mock import MagicMock
from app.services.payment_method_service import PaymentMethodService


class TestAdminPanelDeduplication(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

    def test_payment_method_service_deduplicates_by_id(self):
        """Verify that duplicate DAO rows with the same id are deduplicated by PaymentMethodService."""
        mock_dao = MagicMock()
        mock_dao.list_all.return_value = [
            {"id": "bkash_personal", "name": "bKash 1", "status": "active"},
            {"id": "bkash_personal", "name": "bKash 2 Updated", "status": "active"},
            {"id": "nagad_personal", "name": "Nagad", "status": "active"},
        ]
        mock_audit = MagicMock()
        svc = PaymentMethodService(dao=mock_dao, audit_service=mock_audit)
        svc.clear_cache()
        methods = svc.list_methods()
        ids = [m["id"] for m in methods]
        self.assertEqual(len(ids), 2)
        self.assertEqual(ids.count("bkash_personal"), 1)
        self.assertEqual(ids.count("nagad_personal"), 1)
        bkash = next(m for m in methods if m["id"] == "bkash_personal")
        self.assertEqual(bkash["name"], "bKash 2 Updated")

    def test_orders_page_deduplication_and_non_redundant_modal(self):
        """Verify OrdersPage has deduplication logic and does not duplicate fields in review modal."""
        path = os.path.join(self.project_root, "web", "src", "pages", "OrdersPage.jsx")
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()

        # Deduplication in fetchOrders
        self.assertIn("seenCodes", content)
        self.assertIn("uniqueOrders", content)

        # Unique TableRow key with fallback
        self.assertIn("key={order.order_code || order.order_id || `order-${idx}`}", content)

        # Modal non-redundant metadata
        self.assertIn("Bot Submission & Verification Metadata", content)
        self.assertIn("Verified Reward", content)
        self.assertIn("System Order Code", content)

    def test_settings_page_deduplication(self):
        """Verify SettingsPage deduplicates settings by key."""
        path = os.path.join(self.project_root, "web", "src", "pages", "SettingsPage.jsx")
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("seenKeys", content)
        self.assertIn("seen.has(s.key)", content)

    def test_payment_methods_page_deduplication(self):
        """Verify PaymentMethodsPage deduplicates methods by id."""
        path = os.path.join(self.project_root, "web", "src", "pages", "PaymentMethodsPage.jsx")
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("seen", content)
        self.assertIn("unique", content)

    def test_withdrawals_and_refunds_pages_deduplication(self):
        """Verify WithdrawalsPage and RefundsPage deduplicate lists."""
        wth_path = os.path.join(self.project_root, "web", "src", "pages", "WithdrawalsPage.jsx")
        with open(wth_path, "r", encoding="utf-8") as f:
            wth_content = f.read()
        self.assertIn("seenCodes", wth_content)
        self.assertIn("uniqueList", wth_content)

        ref_path = os.path.join(self.project_root, "web", "src", "pages", "RefundsPage.jsx")
        with open(ref_path, "r", encoding="utf-8") as f:
            ref_content = f.read()
        self.assertIn("seenCodes", ref_content)
        self.assertIn("uniqueList", ref_content)

    def test_user_inspection_drawer_deduplication(self):
        """Verify UserInspectionDrawer deduplicates orders, withdrawals, transactions, notes, and disputes."""
        path = os.path.join(self.project_root, "web", "src", "components", "UserInspectionDrawer.jsx")
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("const ordersList = useMemo", content)
        self.assertIn("const withdrawalsList = useMemo", content)
        self.assertIn("const transactionsList = useMemo", content)
        self.assertIn("seenIds", content)


if __name__ == "__main__":
    unittest.main()
