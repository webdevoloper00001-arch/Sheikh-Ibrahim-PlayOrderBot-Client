"""Unit tests for Verified Orders PDF dynamic status tracking (Available vs. Paid).

Verifies that:
1. Unpaid verified orders render as "Available" in the Status column.
2. Paid verified orders render as "Paid" in the Status column.
3. Partial and full balance withdrawals correctly attribute paid status via FIFO.
4. Integer currency precision (1 BDT = 100 paisa) is strictly maintained.
5. Byte-for-byte SHA256 parity between app/ and functions/app/ is maintained.
"""

import os
import unittest
import hashlib
from app.services.pdf_service import PdfService
from app.database.sqlite_repo import SQLiteRepository


class TestPdfOrderStatusTracking(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.repo = SQLiteRepository()

    def test_unpaid_orders_render_as_available(self):
        """All unpaid verified orders must render as 'Available' in the Status column."""
        orders = [
            {
                "order_id_normalized": "GPA.1000-0000-0000-00001",
                "order_code": "ORD-001",
                "created_at": "2026-11-20 10:00:00",
                "item_type": "GPC",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 10000,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
            {
                "order_id_normalized": "GPA.1000-0000-0000-00002",
                "order_code": "ORD-002",
                "created_at": "2026-11-20 11:00:00",
                "item_type": "Coupon",
                "rounded_amount": 2.00,
                "list_price": 2.00,
                "reward_amount_minor": 15000,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
        ]
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="John Doe",
            telegram_id=12345678,
            orders=orders,
            username="johndoe",
        )
        pdf_str = pdf_bytes.decode("latin-1")
        self.assertIn("(Available)", pdf_str)
        self.assertNotIn("(Paid)", pdf_str)
        self.assertNotIn("(Verified)", pdf_str)

    def test_paid_orders_render_as_paid(self):
        """Orders marked with is_paid or financial_status='PAID' render as 'Paid'."""
        orders = [
            {
                "order_id_normalized": "GPA.1000-0000-0000-00001",
                "order_code": "ORD-001",
                "created_at": "2026-11-20 10:00:00",
                "item_type": "GPC",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 10000,
                "submission_status": "APPROVED",
                "financial_status": "PAID",
                "is_paid": True,
            },
            {
                "order_id_normalized": "GPA.1000-0000-0000-00002",
                "order_code": "ORD-002",
                "created_at": "2026-11-20 11:00:00",
                "item_type": "Coupon",
                "rounded_amount": 2.00,
                "list_price": 2.00,
                "reward_amount_minor": 15000,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
        ]
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="John Doe",
            telegram_id=12345678,
            orders=orders,
            username="johndoe",
        )
        pdf_str = pdf_bytes.decode("latin-1")
        self.assertIn("Paid", pdf_str)
        self.assertIn("Available", pdf_str)

    def test_partial_payout_fifo_resolution(self):
        """Dynamic FIFO resolution correctly marks only budget-covered orders as Paid."""
        orders = [
            {
                "order_id_normalized": "GPA.1000-0000-0000-00001",
                "order_code": "ORD-001",
                "created_at": "2026-11-20 10:00:00",
                "item_type": "GPC",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 10000,  # 100 BDT
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
            {
                "order_id_normalized": "GPA.1000-0000-0000-00002",
                "order_code": "ORD-002",
                "created_at": "2026-11-20 11:00:00",
                "item_type": "Coupon",
                "rounded_amount": 2.00,
                "list_price": 2.00,
                "reward_amount_minor": 15000,  # 150 BDT
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
        ]
        # User has withdrawn 100 BDT (10000 paisa)
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="John Doe",
            telegram_id=12345678,
            orders=orders,
            username="johndoe",
            lifetime_paid_paisa=10000,
        )
        pdf_str = pdf_bytes.decode("latin-1")
        # Should contain both Paid (for ORD-001) and Available (for ORD-002)
        self.assertIn("Paid", pdf_str)
        self.assertIn("Available", pdf_str)

    def test_full_payout_fifo_resolution(self):
        """When lifetime_paid_paisa covers all orders, all render as Paid."""
        orders = [
            {
                "order_id_normalized": "GPA.1000-0000-0000-00001",
                "order_code": "ORD-001",
                "created_at": "2026-11-20 10:00:00",
                "item_type": "GPC",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 10000,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
            {
                "order_id_normalized": "GPA.1000-0000-0000-00002",
                "order_code": "ORD-002",
                "created_at": "2026-11-20 11:00:00",
                "item_type": "Coupon",
                "rounded_amount": 2.00,
                "list_price": 2.00,
                "reward_amount_minor": 15000,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
        ]
        # User has withdrawn all 250 BDT (25000 paisa)
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="John Doe",
            telegram_id=12345678,
            orders=orders,
            username="johndoe",
            lifetime_paid_paisa=25000,
        )
        pdf_str = pdf_bytes.decode("latin-1")
        self.assertIn("Paid", pdf_str)
        self.assertNotIn("Available", pdf_str)

    def test_sqlite_repo_payout_completion_order_attribution(self):
        """Verifies atomic_complete_payout updates orders in repository to PAID via FIFO."""
        uid = 88997766
        # Create user and balance
        self.repo.get_or_create_user(uid, "testuser", "Test")
        self.repo._mock_data.setdefault("balances", {})[str(uid)] = {
            "current_balance_minor": 25000,
            "lifetime_earnings_minor": 25000,
            "lifetime_paid_paisa": 0,
            "reserved_paisa": 10000,
        }
        # Add two orders
        ord1 = {
            "id": "ORD-P1",
            "order_code": "ORD-P1",
            "order_id_normalized": "GPA.9999-0001",
            "user_id": uid,
            "created_at": "2026-11-20 10:00:00",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "reward_amount_minor": 10000,
            "item_type": "GPC",
            "amount": 1.0,
        }
        ord2 = {
            "id": "ORD-P2",
            "order_code": "ORD-P2",
            "order_id_normalized": "GPA.9999-0002",
            "user_id": uid,
            "created_at": "2026-11-20 11:00:00",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "reward_amount_minor": 15000,
            "item_type": "Coupon",
            "amount": 2.0,
        }
        self.repo._mock_data.setdefault("orders", {})["ORD-P1"] = ord1
        self.repo._mock_data.setdefault("orders", {})["ORD-P2"] = ord2

        # Create withdrawal record for 10000 paisa (100 BDT)
        self.repo._mock_data.setdefault("withdrawals", {})["PAY-TEST-01"] = {
            "payout_code": "PAY-TEST-01",
            "user_id": uid,
            "amount_minor": 10000,
            "status": "APPROVED",
        }

        # Complete partial payout of 10000 paisa (100 BDT)
        ok, msg = self.repo.atomic_complete_payout(
            payout_code="PAY-TEST-01",
            admin_telegram_id=99999999,
            payment_reference="TRX123456",
        )
        self.assertTrue(ok)

        # First order must now be marked PAID in repository
        saved_ord1 = self.repo._mock_data["orders"]["ORD-P1"]
        saved_ord2 = self.repo._mock_data["orders"]["ORD-P2"]
        self.assertEqual(saved_ord1.get("financial_status"), "PAID")
        self.assertTrue(saved_ord1.get("is_paid"))
        self.assertEqual(saved_ord1.get("payout_code"), "PAY-TEST-01")

        # Second order must remain unwithdrawn (CREDITED)
        self.assertEqual(saved_ord2.get("financial_status"), "CREDITED")
        self.assertFalse(saved_ord2.get("is_paid", False))

        # PDF generated with these orders
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Test User",
            telegram_id=uid,
            orders=[saved_ord1, saved_ord2],
        )
        pdf_str = pdf_bytes.decode("latin-1")
        self.assertIn("Paid", pdf_str)
        self.assertIn("Available", pdf_str)

    def test_unwithdrawn_order_stays_available_even_with_prior_lifetime_paid(self):
        """Verified unwithdrawn orders covered by available_paisa must render as Available, never Paid."""
        orders = [
            {
                "order_code": "ORD-UNWITHDRAWN-1",
                "order_id_normalized": "GPA.1111-0000-0000-00001",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "item_type": "GPC",
                "rounded_amount": 1.0,
                "reward_amount_minor": 8000,
                "created_at": "2026-12-02 10:00:00",
            },
        ]
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="TestUser",
            telegram_id=123456,
            orders=orders,
            lifetime_paid_paisa=10000,
            available_paisa=8000,
            reserved_paisa=0,
        )
        pdf_str = pdf_bytes.decode("latin-1")
        self.assertIn("(Available)", pdf_str)
        self.assertNotIn("(Paid)", pdf_str)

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
