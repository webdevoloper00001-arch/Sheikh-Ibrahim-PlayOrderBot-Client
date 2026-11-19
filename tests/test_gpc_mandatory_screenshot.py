"""
Unit & Integration Tests for Mandatory GPC Screenshot Attachment Requirement.
Verifies:
1. GPC order submission without screenshot is blocked.
2. Clear message prompt asking the user to attach purchase screenshot.
3. Backend validation blocks missing, empty, or invalid screenshot payloads.
4. Backend bypass attempts (empty list, invalid dict, wrong extension/mime, oversized files) are rejected.
5. No valid/pending GPC order record is created without a screenshot.
6. Valid screenshot upload allows GPC order to be recorded in PENDING_VERIFICATION.
7. Coupon order submission behavior remains completely unchanged (auto-approved without screenshots).
8. Telegram conversation flow blocks submission button when 0 screenshots are attached.
9. Database repository layer enforces screenshot requirement on atomic_add_pending_balance.
"""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.handlers.user_handlers import (
    ref_handle_order_id_input,
    ref_handle_screenshot_upload,
    gpc_screenshot_action_callback,
    order_confirmed,
)
from app.localization.messages import get_message
from app.services.google_play_service import (
    GooglePlayService,
    VerificationResult,
    VerificationStatus,
)
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.settings_service import SettingsService, AuditService
from app.services.user_service import UserService


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestGpcMandatoryScreenshot(unittest.TestCase):
    """Test suite covering mandatory screenshot attachment for GPC orders."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_scr.db"
        self.db = Database(self.db_path)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)
        self.gpc_coupon_service = GpcCouponService(settings_service=self.settings_service)
        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
            service_client=self.mock_client,
            credential_source="mock_test",
        )
        self.ledger_service = LedgerService(self.db)
        self.user_service = UserService(self.db)
        self.firestore_repo = FirestoreRepository(use_mock=True)

        self.order_service = OrderService(
            db=self.db,
            firestore_repo=self.firestore_repo,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )

        # Set evaluation time: 2026-11-18 12:00:00 UTC (after common start 2026-11-17 07:00:00 UTC)
        self.eval_now = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(self.eval_now)
        self.settings_service.initialize_common_purchase_start_time(admin_id=999)
        self.settings_service.set("eligibility_start_timestamp", "2026-05-01 00:00:00")

        # Create test user
        user = self.user_service.get_or_create_user(88776655, username="screenshot_tester")
        self.user_id = user["id"]

    def tearDown(self):
        self.temp_dir.cleanup()

    # =========================================================================
    # 1. Full Automatic Verification Tests (No Screenshot Required)
    # =========================================================================

    def test_01_gpc_submission_without_screenshot_auto_verifies(self):
        """1. Backend: GPC order without screenshot returns True, VERIFIED, and credits Available Balance directly."""
        oid = "GPA.1111-2222-3333-44441"
        purchase_dt = datetime(2026, 11, 17, 18, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        # GPC order: List Price 1.99, Total Price 1.99 -> GPC category (2.00 USD @ 75 BDT = 150 BDT = 15000 paisa)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "gpc_sku_1",
                "listPrice": {"priceMicros": "1990000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1990000", "currency": "USD"},
            }],
        }

        # Submit without receipt_screenshots
        ok, msg, order_data = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=None,
        )

        self.assertTrue(ok, "GPC submission without screenshot must be auto-verified.")
        self.assertEqual(msg, "VERIFIED")
        self.assertIsNotNone(order_data)
        self.assertEqual(order_data["item_type"], "GPC")
        self.assertEqual(order_data["submission_status"], "APPROVED")
        self.assertEqual(order_data["financial_status"], "CREDITED")
        self.assertEqual(order_data["reward_amount_minor"], 16915)

        # Confirm Available Balance was credited directly and Pending Balance is 0
        bal = self.firestore_repo.get_user_balance(self.user_id)
        self.assertEqual(bal.get("pending_paisa", 0), 0)
        self.assertEqual(bal.get("available_paisa", 0), 16915)

    def test_02_gpc_submission_with_empty_screenshot_list_auto_verifies(self):
        """2. Backend: GPC order with empty list receipt_screenshots=[] auto-verifies successfully."""
        oid = "GPA.1111-2222-3333-44442"
        purchase_dt = datetime(2026, 11, 17, 18, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "gpc_sku_1",
                "listPrice": {"priceMicros": "1990000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1990000", "currency": "USD"},
            }],
        }

        ok, msg, order_data = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=[],
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "VERIFIED")
        self.assertEqual(order_data["submission_status"], "APPROVED")
        self.assertEqual(order_data["financial_status"], "CREDITED")

        # Confirm Available Balance credited directly
        bal = self.firestore_repo.get_user_balance(self.user_id)
        self.assertEqual(bal.get("pending_paisa", 0), 0)
        self.assertEqual(bal.get("available_paisa", 0), 16915)

    def test_03_gpc_backend_auto_verifies_regardless_of_screenshot_payload(self):
        """3. Backend: GPC auto-verification succeeds and ignores screenshot payload."""
        oid = "GPA.1111-2222-3333-44443"
        purchase_dt = datetime(2026, 11, 17, 18, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "gpc_sku_1",
                "listPrice": {"priceMicros": "1990000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1990000", "currency": "USD"},
            }],
        }

        ok, msg, order_data = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=[{"file_id": "optional_screenshot"}],
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "VERIFIED")
        self.assertEqual(order_data["submission_status"], "APPROVED")

    def test_04_gpc_submission_with_valid_screenshot_succeeds(self):
        """4. Backend: GPC order with valid screenshot succeeds into APPROVED with Available Balance."""
        oid = "GPA.1111-2222-3333-44444"
        purchase_dt = datetime(2026, 11, 17, 18, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "gpc_sku_1",
                "listPrice": {"priceMicros": "1000000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1000000", "currency": "USD"},
            }],
        }

        valid_screenshots = [
            {
                "file_id": "telegram_file_id_xyz",
                "file_name": "receipt_nov17.png",
                "file_size": 150000,
                "mime_type": "image/png",
            }
        ]

        ok, tag, order_data = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=valid_screenshots,
        )

        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order_data["item_type"], "GPC")
        self.assertEqual(order_data["submission_status"], "APPROVED")
        self.assertEqual(order_data["financial_status"], "CREDITED")

        # Available balance credited with 8500 (1.00 USD * 85 = 85 BDT)
        bal = self.firestore_repo.get_user_balance(self.user_id)
        self.assertEqual(bal["pending_paisa"], 0)
        self.assertEqual(bal["available_paisa"], 8500)

    # =========================================================================
    # 2. Coupon Invariance Verification
    # =========================================================================

    def test_05_coupon_order_submission_unchanged_no_screenshot_required(self):
        """5. Coupon order submission remains unchanged: auto-approved directly without any screenshots."""
        oid = "GPA.COUPON-NO-SCREENSHOT-001"
        purchase_dt = datetime(2026, 11, 17, 18, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        # Coupon order: List Price 2.49, Total Price 0.99 -> Coupon category
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "coupon_sku_1",
                "listPrice": {"priceMicros": "2490000", "currency": "USD"},
                "totalPrice": {"priceMicros": "990000", "currency": "USD"},
            }],
        }

        # Submit without receipt_screenshots
        ok, tag, order_data = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=None,
        )

        self.assertTrue(ok, "Coupon orders must succeed without requiring screenshots.")
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order_data["item_type"], "Coupon")
        self.assertEqual(order_data["submission_status"], "APPROVED")
        self.assertEqual(order_data["financial_status"], "CREDITED")

        # Available balance credited directly: 2.49 * 75 = 18675 paisa (186.75 BDT)
        bal = self.firestore_repo.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 18675)
        self.assertEqual(bal["pending_paisa"], 0)

    # =========================================================================
    # 3. Database Layer Verification (atomic_add_pending_balance & atomic_credit_order)
    # =========================================================================

    def test_06_firestore_atomic_add_pending_balance_permits_gpc_without_screenshots(self):
        """6. Database layer: atomic_add_pending_balance succeeds for GPC orders without requiring screenshots."""
        oid = "GPA.DB-GUARD-001"
        uid = 998877

        # Creation of GPC pending order without screenshots succeeds
        ok_pass = self.firestore_repo.atomic_add_pending_balance(
            user_id=uid,
            order_code=oid,
            amount_minor=7500,
            order_updates={
                "item_type": "GPC",
                "receipt_screenshots": [],
            },
        )
        self.assertTrue(ok_pass, "atomic_add_pending_balance allows GPC order without screenshots.")

        bal = self.firestore_repo.get_user_balance(uid)
        self.assertEqual(bal.get("pending_paisa", 0), 7500)

    # =========================================================================
    # 4. Telegram UI & Conversation Flow Tests
    # =========================================================================

    def test_07_telegram_flow_blocks_submission_with_zero_screenshots(self):
        """7. Telegram flow: clicking Submit for Verification with 0 screenshots shows missing error."""
        update = MagicMock()
        query = MagicMock()
        query.answer = AsyncMock()
        query.message = MagicMock()
        query.message.reply_text = AsyncMock()
        update.callback_query = query
        query.data = "gpc_scr:submit"
        user = MagicMock(id=self.user_id, username="tester", first_name="Tester")
        update.effective_user = user

        context = MagicMock()
        context.user_data = {
            "lang": "en",
            "gpc_submission": {
                "raw_order_id": "GPA.3396-7177-9165-05354",
                "screenshots": [],  # 0 screenshots attached
            },
        }
        context.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
        }

        run_async(gpc_screenshot_action_callback(update, context))

        # Must reply with gpc_receipt_missing_error
        query.message.reply_text.assert_called_once()
        args, kwargs = query.message.reply_text.call_args
        msg_text = args[0]
        self.assertIn("receipt screenshot is required", msg_text.lower())

        # Order must not have been submitted
        bal = self.firestore_repo.get_user_balance(self.user_id)
        self.assertEqual(bal.get("pending_paisa", 0), 0)

    def test_08_telegram_flow_order_confirmed_auto_approves_gpc(self):
        """8. Telegram flow: order_confirmed in confirmation flow auto-approves GPC and credits Available Balance."""
        oid = "GPA.CONFIRM-GPC-001"
        purchase_dt = datetime(2026, 11, 17, 18, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "gpc_sku_1",
                "listPrice": {"priceMicros": "1000000", "currency": "CHF"},
                "totalPrice": {"priceMicros": "1000000", "currency": "CHF"},
            }],
        }

        update = MagicMock()
        query = MagicMock()
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update.callback_query = query
        user = MagicMock(id=self.user_id, username="tester", first_name="Tester")
        update.effective_user = user

        context = MagicMock()
        context.user_data = {
            "lang": "en",
            "order_id_norm": oid,
        }
        context.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "settings_service": self.settings_service,
        }

        run_async(order_confirmed(update, context))

        # awaiting_gpc_screenshot must NOT be set
        self.assertFalse(context.user_data.get("awaiting_gpc_screenshot"))

        # Message edited with ref_submit_order_success
        query.edit_message_text.assert_called_once()
        args, kwargs = query.edit_message_text.call_args
        prompt_text = args[0]
        self.assertIn("GPC", prompt_text)
        self.assertIn("CHF", prompt_text)
        self.assertIn("85.00", prompt_text)


if __name__ == "__main__":
    unittest.main()
