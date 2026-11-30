"""
Tests for All Submitted Orders PDF Verification Filter Fix.
Validates:
1. PDF includes ONLY successfully verified orders (GPC, Coupon, etc.).
2. Rigorously excludes pending_verification, expired, rejected, failed, unverified zero-amount, and refunded/reversed orders.
3. PDF report presentation: title is 'Play Earnings - All Verified Orders', table structure preserved, total credited counts only verified orders.
4. Empty state handling: user with orders but 0 verified receives ref_orders_none_verified and no misleading PDF or ref_orders_none_submitted.
5. 100% SHA256 parity between app/ and functions/app/.
"""

import io
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock
from decimal import Decimal
import hashlib
import os

# Mock external optional dependencies (telegram, dotenv, google, httpx) if not installed in local environment
class MockTelegramModule(types.ModuleType):
    def __getattr__(self, name):
        mock_obj = MagicMock()
        setattr(self, name, mock_obj)
        return mock_obj

for pkg_name in [
    "dotenv",
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if pkg_name not in sys.modules:
        mod = MockTelegramModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from app.services.pdf_service import PdfService
from app.localization.messages import get_message, MESSAGES
from app.handlers.user_handlers import ref_orders_pdf_callback
from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.order_service import OrderService
import asyncio

def run_async(coro):
    return asyncio.run(coro)


class TestAllVerifiedOrdersPdfFilter(unittest.TestCase):
    def setUp(self):
        self.verified_gpc_order = {
            "order_id_normalized": "GPA.1111-2222-3333-11111",
            "order_code": "ORD-VER-01",
            "created_at": "2026-11-20 10:00:00",
            "item_type": "GPC",
            "rounded_amount": 1.00,
            "list_price": 1.00,
            "reward_amount_minor": 8500,
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        self.verified_coupon_order = {
            "order_id_normalized": "GPA.2222-3333-4444-22222",
            "order_code": "ORD-VER-02",
            "created_at": "2026-11-20 11:00:00",
            "item_type": "Coupon",
            "rounded_amount": 5.00,
            "list_price": 5.00,
            "reward_amount_minor": 37500,
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        self.verified_paid_order = {
            "order_id_normalized": "GPA.3333-4444-5555-33333",
            "order_code": "ORD-VER-03",
            "created_at": "2026-11-20 12:00:00",
            "item_type": "GPC",
            "rounded_amount": 2.00,
            "list_price": 2.00,
            "reward_amount_minor": 17000,
            "submission_status": "PAID",
            "financial_status": "PAID",
            "is_paid": True,
        }
        self.pending_verification_order = {
            "order_id_normalized": "GPA.4444-5555-6666-44444",
            "order_code": "ORD-PEND-01",
            "created_at": "2026-11-20 13:00:00",
            "item_type": "GPC",
            "rounded_amount": 1.00,
            "list_price": 1.00,
            "submission_status": "PENDING_VERIFICATION",
            "verification_status": "PENDING_VERIFICATION",
            "financial_status": "AWAITING_CREDIT",
        }
        self.pending_review_order = {
            "order_id_normalized": "GPA.5555-6666-7777-55555",
            "order_code": "ORD-PEND-02",
            "created_at": "2026-11-20 14:00:00",
            "item_type": "GPC",
            "rounded_amount": 1.00,
            "list_price": 1.00,
            "submission_status": "PENDING_REVIEW",
            "verification_status": "NOT_CHECKED",
            "financial_status": "NOT_ELIGIBLE",
        }
        self.expired_order = {
            "order_id_normalized": "GPA.6666-7777-8888-66666",
            "order_code": "ORD-EXP-01",
            "created_at": "2026-11-20 15:00:00",
            "item_type": "GPC",
            "rounded_amount": 1.00,
            "list_price": 1.00,
            "submission_status": "EXPIRED",
            "verification_status": "ORDER_EXPIRED",
            "is_expired": True,
        }
        self.rejected_order = {
            "order_id_normalized": "GPA.7777-8888-9999-77777",
            "order_code": "ORD-REJ-01",
            "created_at": "2026-11-20 16:00:00",
            "item_type": "GPC",
            "rounded_amount": 1.00,
            "list_price": 1.00,
            "submission_status": "REJECTED",
            "verification_status": "REJECTED",
            "is_rejected": True,
            "financial_status": "NOT_ELIGIBLE",
        }
        self.api_failed_order = {
            "order_id_normalized": "GPA.8888-9999-0000-88888",
            "order_code": "ORD-FAIL-01",
            "created_at": "2026-11-20 17:00:00",
            "item_type": "GPC",
            "rounded_amount": 1.00,
            "list_price": 1.00,
            "submission_status": "FAILED",
            "verification_status": "GOOGLE_API_FAILED",
            "financial_status": "NOT_ELIGIBLE",
        }
        self.refunded_order = {
            "order_id_normalized": "GPA.9999-0000-1111-99999",
            "order_code": "ORD-REF-01",
            "created_at": "2026-11-20 18:00:00",
            "item_type": "GPC",
            "rounded_amount": 1.00,
            "list_price": 1.00,
            "submission_status": "REFUNDED",
            "verification_status": "REFUNDED",
            "financial_status": "REFUNDED",
            "is_refunded": True,
        }
        self.zero_amount_unverified_order = {
            "order_id_normalized": "GPA.0000-1111-2222-00000",
            "order_code": "ORD-ZERO-01",
            "created_at": "2026-11-20 19:00:00",
            "item_type": "GPC",
            "rounded_amount": 0.00,
            "list_price": 0.00,
            "reward_amount_minor": 0,
            "submission_status": "APPROVED",
            "financial_status": "NOT_ELIGIBLE",
        }

    # 1. Filter Logic Unit Tests
    def test_filter_submitted_orders_includes_only_verified(self):
        all_test_orders = [
            self.verified_gpc_order,
            self.verified_coupon_order,
            self.verified_paid_order,
            self.pending_verification_order,
            self.pending_review_order,
            self.expired_order,
            self.rejected_order,
            self.api_failed_order,
            self.refunded_order,
            self.zero_amount_unverified_order,
        ]
        filtered = PdfService.filter_submitted_orders(all_test_orders)
        self.assertEqual(len(filtered), 3, "Only 3 verified orders must pass the filter")
        filtered_ids = [o["order_id_normalized"] for o in filtered]
        self.assertIn("GPA.1111-2222-3333-11111", filtered_ids)
        self.assertIn("GPA.2222-3333-4444-22222", filtered_ids)
        self.assertIn("GPA.3333-4444-5555-33333", filtered_ids)

        # Exclusions verified
        self.assertNotIn("GPA.4444-5555-6666-44444", filtered_ids)
        self.assertNotIn("GPA.5555-6666-7777-55555", filtered_ids)
        self.assertNotIn("GPA.6666-7777-8888-66666", filtered_ids)
        self.assertNotIn("GPA.7777-8888-9999-77777", filtered_ids)
        self.assertNotIn("GPA.8888-9999-0000-88888", filtered_ids)
        self.assertNotIn("GPA.9999-0000-1111-99999", filtered_ids)
        self.assertNotIn("GPA.0000-1111-2222-00000", filtered_ids)

    # 2. PDF Content and Layout Verification
    def test_pdf_generation_metadata_and_layout(self):
        orders = [self.verified_gpc_order, self.verified_coupon_order, self.verified_paid_order]
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Tanvir Hossain",
            telegram_id=99887766,
            orders=orders,
            username="tanvir_h",
        )
        self.assertTrue(len(pdf_bytes) > 1000, "PDF must have binary content")
        pdf_str = pdf_bytes.decode("latin-1")

        # Report title updated to All Verified Orders
        self.assertIn("Play Earnings - All Verified Orders", pdf_str)
        # Order count in subtitle
        self.assertIn("3 order", pdf_str)
        # Table columns present
        self.assertIn("Order ID", pdf_str)
        self.assertIn(r"Submitted \(BD\)", pdf_str)
        self.assertIn("Amount", pdf_str)
        self.assertIn("Status", pdf_str)
        # Verified items and quantities
        self.assertIn("GPA.1111-2222-3333-11111", pdf_str)
        self.assertIn("1 GPC", pdf_str)
        self.assertIn("GPA.2222-3333-4444-22222", pdf_str)
        self.assertIn("5 Coupon", pdf_str)
        self.assertIn("GPA.3333-4444-5555-33333", pdf_str)
        self.assertIn("2 GPC", pdf_str)
        # Status column displays Available or Paid
        self.assertIn("Available", pdf_str)
        self.assertIn("Paid", pdf_str)
        # Summary footer accurately totals ONLY verified orders (5 Coupon + 3 GPC)
        self.assertIn(r"Total credited \(refunded orders not counted\): 5 Coupon + 3 GPC", pdf_str)

    # 3. PDF Generator ignores unverified orders even if directly passed to it
    def test_pdf_generator_filters_mixed_orders_directly(self):
        mixed = [
            self.verified_gpc_order,
            self.expired_order,
            self.pending_verification_order,
            self.rejected_order,
            self.refunded_order,
            self.zero_amount_unverified_order,
        ]
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Direct Filter User",
            telegram_id=55443322,
            orders=mixed,
        )
        pdf_str = pdf_bytes.decode("latin-1")
        self.assertIn("1 order", pdf_str)
        self.assertIn("GPA.1111-2222-3333-11111", pdf_str)
        self.assertNotIn("GPA.6666-7777-8888-66666", pdf_str)
        self.assertNotIn("GPA.4444-5555-6666-44444", pdf_str)
        self.assertNotIn("GPA.7777-8888-9999-77777", pdf_str)
        self.assertNotIn("GPA.9999-0000-1111-99999", pdf_str)
        self.assertNotIn("GPA.0000-1111-2222-00000", pdf_str)

    # 4. Empty State Handler Verification
    def test_callback_empty_state_handling(self):
        repo = FirestoreRepository(use_mock=True)
        user_service = UserService(firestore_repo=repo)
        order_service = OrderService(firestore_repo=repo)
        uid = 88776655
        user_service.get_or_create_user(uid, "empty_state_tester")

        # Set language to bn
        user_service.update_language(uid, "bn")

        # Case A: User has 0 submitted orders at all -> ref_orders_none_submitted
        mock_query = AsyncMock()
        mock_query.data = "orders_pdf:all"
        mock_message = AsyncMock()
        update = MagicMock(
            callback_query=mock_query,
            effective_user=MagicMock(id=uid, username="empty_state_tester", first_name="Tester"),
            effective_message=mock_message,
        )
        ctx = MagicMock()
        ctx.user_data = {"lang": "bn"}
        ctx.bot_data = {"user_service": user_service, "order_service": order_service}

        run_async(ref_orders_pdf_callback(update, ctx))
        mock_query.edit_message_text.assert_awaited_once()
        sent_text = mock_query.edit_message_text.call_args[0][0]
        self.assertEqual(sent_text, get_message("ref_orders_none_submitted", "bn"))
        mock_message.reply_document.assert_not_awaited()

        # Case B: User has submitted orders, but NONE are verified (e.g. pending + expired + rejected)
        mock_query.reset_mock()
        mock_message.reset_mock()
        repo._mock_data["orders"]["ORD-T1"] = {
            "order_code": "ORD-T1",
            "user_id": uid,
            "telegram_id": uid,
            "order_id_normalized": "GPA.PEND-001",
            "submission_status": "PENDING_VERIFICATION",
            "verification_status": "PENDING_VERIFICATION",
        }
        repo._mock_data["orders"]["ORD-T2"] = {
            "order_code": "ORD-T2",
            "user_id": uid,
            "telegram_id": uid,
            "order_id_normalized": "GPA.EXP-002",
            "submission_status": "EXPIRED",
            "verification_status": "ORDER_EXPIRED",
            "is_expired": True,
        }

        run_async(ref_orders_pdf_callback(update, ctx))
        mock_query.edit_message_text.assert_awaited_once()
        sent_text = mock_query.edit_message_text.call_args[0][0]
        # Must NOT show ref_orders_none_submitted
        self.assertNotEqual(sent_text, get_message("ref_orders_none_submitted", "bn"))
        # Must show ref_orders_none_verified
        self.assertEqual(sent_text, get_message("ref_orders_none_verified", "bn"))
        # Must NOT generate or send an empty or misleading PDF
        mock_message.reply_document.assert_not_awaited()

    # 5. Localization Messages Check
    def test_localization_messages_presence_and_quality(self):
        self.assertIn("ref_orders_none_verified", MESSAGES["bn"])
        self.assertIn("ref_orders_none_verified", MESSAGES["en"])
        bn_msg = get_message("ref_orders_none_verified", "bn")
        en_msg = get_message("ref_orders_none_verified", "en")
        self.assertTrue(len(bn_msg) > 20)
        self.assertTrue(len(en_msg) > 20)
        self.assertIn("যাচাইকৃত", bn_msg)
        self.assertIn("verified orders", en_msg.lower())

    # 6. app/ and functions/app/ byte-for-byte Parity Check
    def test_parity_between_app_and_functions_app(self):
        project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        app_dir = os.path.join(project_root, "app")
        functions_app_dir = os.path.join(project_root, "functions", "app")

        mismatches = []
        for root, dirs, files in os.walk(app_dir):
            for file in files:
                if file.endswith(".py"):
                    app_file = os.path.join(root, file)
                    rel_path = os.path.relpath(app_file, app_dir)
                    func_file = os.path.join(functions_app_dir, rel_path)
                    self.assertTrue(os.path.exists(func_file), f"Missing counterpart: {func_file}")

                    with open(app_file, "rb") as f1:
                        h1 = hashlib.sha256(f1.read()).hexdigest()
                    with open(func_file, "rb") as f2:
                        h2 = hashlib.sha256(f2.read()).hexdigest()
                    if h1 != h2:
                        mismatches.append(rel_path)

        self.assertEqual(mismatches, [], f"Found byte-parity mismatches in: {mismatches}")


if __name__ == "__main__":
    unittest.main()
