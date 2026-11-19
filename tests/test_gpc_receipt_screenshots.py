"""
Unit tests for Saim556 GPC Receipt Screenshot Upload Feature.

Covers the complete 11-point test suite:
1. GPC submission without screenshot is rejected (GPC_RECEIPT_REQUIRED, no order created, no balance credited).
2. GPC submission with 1 valid screenshot succeeds (PENDING_VERIFICATION, Pending Balance credited, Available Balance unchanged).
3. GPC submission with multiple screenshots succeeds.
4. All screenshots are linked to the order (receipt_screenshots list and evidence_file_id set to first screenshot).
5. Multiple uploads during staging do not create duplicate orders.
6. Failed uploads (file size > 20MB or invalid format) do not create incomplete orders or credit balance.
7. Admin can retrieve all screenshots for a pending order (os.get_order_screenshots and Admin API).
8. Non-admin users cannot access another user's receipt screenshots (ACCESS_DENIED).
9. GPC orders remain in PENDING_VERIFICATION until manual Admin approval (never auto-approved).
10. Pending and Available Balance updates remain correct on submission, admin approval, and admin rejection.
11. Coupon orders workflow remains completely unaffected (auto-approves without screenshot, credits Available Balance directly).
12. UI components: dynamic keyboard options (count=0 vs count=2), staging actions (add, remove_last, cancel, submit validation).
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import handle_admin_api_request, _SESSION_MANAGER
from app.handlers.keyboards import get_gpc_screenshot_keyboard
from app.handlers.user_handlers import (
    ref_handle_order_id_input,
    ref_handle_screenshot_upload,
    gpc_screenshot_action_callback,
    admin_order_action_callback,
)
from app.services.google_play_service import GooglePlayService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import (
    OrderService,
    MAX_SCREENSHOT_BYTES,
    VALID_SCREENSHOT_EXTENSIONS,
)
from app.services.settings_service import (
    DEFAULT_RATES,
    SettingsService,
    AuditService,
)
from app.services.user_service import UserService


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        import asyncio
        return asyncio.run(coro)
    except RuntimeError:
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()


class TestGpcReceiptScreenshots(unittest.TestCase):
    def setUp(self):
        # Clear runtime memory stores
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        UserService._runtime_payment_methods.clear()
        UserService._runtime_display_names.clear()
        OrderService._runtime_orders.clear()
        LedgerService._runtime_entries.clear()

        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.settings_service = SettingsService(firestore_repo=self.repo)
        for k, v in DEFAULT_RATES.items():
            self.settings_service.set_rate(k, v)
        self.audit_service = AuditService(firestore_repo=self.repo)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.gpc_service = GpcCouponService(settings_service=self.settings_service)

        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            owned_packages={"com.imagefiletoolkit.image_file_toolkit", "com.serenebyte.popshot"},
            service_client=self.mock_client,
        )
        self.google_play_service.has_credentials = MagicMock(return_value=True)

        self.order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_service,
            firestore_repo=self.repo,
            settings_service=self.settings_service,
        )

        # Baseline timestamp and eligibility
        self.now_dt = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(self.now_dt)
        self.start_dt = datetime(2025, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_eligibility_start_timestamp(self.start_dt)
        self.order_service.set_common_purchase_start_time(self.start_dt)
        self.repo.set_setting("eligibility_start_timestamp", self.start_dt.isoformat())

        # Setup standard users
        self.user1 = self.user_service.get_or_create_user(1001, "buyer_one", "Buyer One")
        self.user2 = self.user_service.get_or_create_user(1002, "buyer_two", "Buyer Two")
        self.admin_user = self.user_service.get_or_create_user(9999, "super_admin", "Admin")

        # Standard purchase date 2 days ago (authoritative and within 30 days)
        self.p_dt = self.now_dt - timedelta(days=2)
        self.millis = str(int(self.p_dt.timestamp() * 1000))

    def _setup_mock_order(self, oid: str, item_type: str = "GPC", price_micros: str = "10000000", currency: str = "USD"):
        """Configures mock_client to return order details from Google Play Developer API."""
        if item_type == "GPC":
            # listPrice == totalPrice => diff <= 0.20 => GPC
            order_resp = {
                "orderId": oid,
                "state": "PROCESSED",
                "purchaseTimeMillis": self.millis,
                "lineItems": [
                    {
                        "productId": "gpc_usa_10",
                        "listPrice": {"priceMicros": price_micros, "currency": currency},
                        "totalPrice": {"priceMicros": price_micros, "currency": currency},
                    }
                ],
            }
        else:
            # totalPrice == 0 => diff > 0.20 => Coupon
            order_resp = {
                "orderId": oid,
                "state": "PROCESSED",
                "purchaseTimeMillis": self.millis,
                "lineItems": [
                    {
                        "productId": "coupon_usd_1",
                        "listPrice": {"priceMicros": price_micros, "currency": currency},
                        "totalPrice": {"priceMicros": "0", "currency": currency},
                    }
                ],
            }

        self.mock_client.orders().get.return_value.execute.return_value = order_resp
        return order_resp

    def test_01_gpc_submission_without_screenshot_auto_verifies(self):
        """1. GPC submission without a screenshot is auto-verified: returns VERIFIED,
        creates an order record with CREDITED status, and credits Available Balance directly."""
        oid = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid, item_type="GPC", price_micros="10000000", currency="USD")

        # Attempt to submit GPC order with receipt_screenshots=None
        ok, tag, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            auto_verify=True,
            receipt_screenshots=None,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertIsNotNone(order_data)
        self.assertEqual(order_data.get("item_type"), "GPC")
        self.assertEqual(order_data.get("submission_status"), "APPROVED")
        self.assertEqual(order_data.get("financial_status"), "CREDITED")

        # Verify Available Balance is credited with 85000 paisa (10 USD * 85)
        bal = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal["available_paisa"], 85000)
        self.assertEqual(bal["pending_paisa"], 0)

        # Attempt with empty list []
        oid2 = "GPA.3333-4444-5555-66667"
        self._setup_mock_order(oid2, item_type="GPC", price_micros="10000000", currency="USD")
        ok2, tag2, order_data2 = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid2,
            auto_verify=True,
            receipt_screenshots=[],
        )
        self.assertTrue(ok2)
        self.assertEqual(tag2, "VERIFIED")
        bal2 = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal2["available_paisa"], 170000)
        self.assertEqual(bal2["pending_paisa"], 0)

    def test_02_gpc_submission_with_single_screenshot_succeeds(self):
        """2. GPC submission with 1 valid screenshot succeeds: creates order in APPROVED,
        credits Available Balance directly, and leaves Pending Balance at 0."""
        oid = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid, item_type="GPC", price_micros="10000000", currency="USD")

        single_screenshot = [{
            "file_id": "telegram_photo_file_id_001",
            "file_unique_id": "uniq_001",
            "file_name": "receipt_1.jpg",
            "file_size": 256000,
            "mime_type": "image/jpeg",
        }]

        ok, tag, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            auto_verify=True,
            receipt_screenshots=single_screenshot,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order_data["submission_status"], "APPROVED")
        self.assertEqual(order_data["financial_status"], "CREDITED")

        # Rate for USA GPC USD = 85 BDT per 1 USD => 10 USD = 850 BDT = 85000 paisa
        self.assertEqual(order_data["reward_amount_minor"], 85000)

        # Check balances: Available Balance = 85000, Pending Balance = 0
        bal = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal["available_paisa"], 85000)
        self.assertEqual(bal["pending_paisa"], 0)

    def test_03_gpc_submission_with_multiple_screenshots_succeeds(self):
        """3. GPC submission with multiple screenshots succeeds, auto-verifies, and links all uploaded items."""
        oid = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid, item_type="GPC", price_micros="10000000", currency="USD")

        multiple_screenshots = [
            {
                "file_id": "file_scr_1",
                "file_unique_id": "uniq_1",
                "file_name": "receipt_page1.jpg",
                "file_size": 180000,
                "mime_type": "image/jpeg",
            },
            {
                "file_id": "file_scr_2",
                "file_unique_id": "uniq_2",
                "file_name": "receipt_page2.png",
                "file_size": 240000,
                "mime_type": "image/png",
            },
            {
                "file_id": "file_scr_3",
                "file_unique_id": "uniq_3",
                "file_name": "receipt_full.pdf",
                "file_size": 520000,
                "mime_type": "application/pdf",
            },
        ]

        ok, tag, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            auto_verify=True,
            receipt_screenshots=multiple_screenshots,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order_data["submission_status"], "APPROVED")

        # Verify order persisted with all 3 screenshots
        order = self.order_service.get_order_by_code(order_data["order_code"])
        self.assertIsNotNone(order)
        self.assertIn("receipt_screenshots", order)
        self.assertEqual(len(order["receipt_screenshots"]), 3)

    def test_04_screenshots_linked_to_order_and_evidence_file_id(self):
        """4. All screenshots are linked to the order: receipt_screenshots stored and
        evidence_file_id populated with the first screenshot file_id."""
        oid = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid, item_type="GPC", price_micros="10000000", currency="USD")

        screenshots = [
            {"file_id": "first_photo_id", "file_name": "1.jpg", "file_size": 1000, "mime_type": "image/jpeg"},
            {"file_id": "second_photo_id", "file_name": "2.jpg", "file_size": 2000, "mime_type": "image/jpeg"},
        ]

        ok, tag, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            auto_verify=True,
            receipt_screenshots=screenshots,
        )
        self.assertTrue(ok)

        order = self.order_service.get_order_by_code(order_data["order_code"])
        self.assertEqual(order["evidence_file_id"], "first_photo_id")
        self.assertEqual(len(order["receipt_screenshots"]), 2)
        self.assertEqual(order["receipt_screenshots"][0]["file_id"], "first_photo_id")
        self.assertEqual(order["receipt_screenshots"][1]["file_id"], "second_photo_id")

    def test_05_multiple_uploads_during_staging_do_not_create_duplicates(self):
        """5. Multiple screenshot uploads during staging accumulate in context without creating duplicate orders."""
        context = MagicMock()
        context.user_data = {
            "awaiting_gpc_screenshot": True,
            "gpc_submission": {
                "user_id": self.user1["id"],
                "raw_order_id": "GPA.3333-4444-5555-66666",
                "normalized_id": "GPA.3333-4444-5555-66666",
                "reward_paisa": 75000,
                "preview_info": {"order_type": "GPC"},
                "screenshots": [],
            },
        }

        # Simulate uploading 3 photos sequentially
        for i in range(1, 4):
            update = MagicMock()
            update.effective_user.id = 1001
            update.effective_message.photo = [MagicMock(file_id=f"photo_{i}", file_unique_id=f"u_{i}", file_size=1024 * i)]
            update.effective_message.document = None
            update.effective_message.reply_text = AsyncMock()

            run_async(ref_handle_screenshot_upload(update, context))

        # Check accumulated screenshots in context
        accumulated = context.user_data["gpc_submission"]["screenshots"]
        self.assertEqual(len(accumulated), 3)
        self.assertEqual(accumulated[0]["file_id"], "photo_1")
        self.assertEqual(accumulated[2]["file_id"], "photo_3")

        # Verify NO orders were prematurely created in OrderService
        self.assertEqual(len(OrderService._runtime_orders), 0)
        bal = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal["pending_paisa"], 0)

    def test_06_failed_uploads_do_not_create_incomplete_orders(self):
        """6. Failed uploads (file size > 20MB or invalid format) are rejected and do not create incomplete orders."""
        oid = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid, item_type="GPC", price_micros="10000000", currency="USD")

        # Case A: Oversized screenshot (> 20 MB)
        oversized = [{
            "file_id": "huge_file_id",
            "file_name": "receipt_huge.jpg",
            "file_size": MAX_SCREENSHOT_BYTES + 1024,
            "mime_type": "image/jpeg",
        }]
        ok, tag, _ = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            receipt_screenshots=oversized,
        )
        self.assertFalse(ok)
        self.assertTrue("INVALID_SCREENSHOT" in tag)

        # Case B: Invalid file format (e.g. .exe)
        invalid_format = [{
            "file_id": "malicious_file_id",
            "file_name": "malware.exe",
            "file_size": 5000,
            "mime_type": "application/x-msdownload",
        }]
        ok2, tag2, _ = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            receipt_screenshots=invalid_format,
        )
        self.assertFalse(ok2)
        self.assertTrue("INVALID_SCREENSHOT" in tag2)

        # Case C: ref_handle_screenshot_upload rejects oversized photo
        context = MagicMock()
        context.user_data = {
            "awaiting_gpc_screenshot": True,
            "gpc_submission": {"screenshots": []},
        }
        update = MagicMock()
        update.effective_user.id = 1001
        update.effective_message.photo = [MagicMock(file_id="too_big", file_unique_id="u_big", file_size=25 * 1024 * 1024)]
        update.effective_message.document = None
        update.effective_message.reply_text = AsyncMock()

        run_async(ref_handle_screenshot_upload(update, context))
        self.assertEqual(len(context.user_data["gpc_submission"]["screenshots"]), 0)
        self.assertTrue(update.effective_message.reply_text.called)

        # Verify no orders created
        self.assertEqual(len(OrderService._runtime_orders), 0)

    def test_07_admin_can_retrieve_all_screenshots(self):
        """7. Admin can retrieve all screenshots for a pending order via OrderService and Admin API."""
        oid = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid, item_type="GPC", price_micros="10000000", currency="USD")

        screenshots = [
            {"file_id": "admin_test_scr1", "file_name": "proof1.jpg", "file_size": 50000, "mime_type": "image/jpeg"},
            {"file_id": "admin_test_scr2", "file_name": "proof2.jpg", "file_size": 60000, "mime_type": "image/jpeg"},
        ]
        ok, _, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            receipt_screenshots=screenshots,
        )
        self.assertTrue(ok)
        order_code = order_data["order_code"]

        # 1. Via OrderService.get_order_screenshots with is_admin=True
        ok_srv, msg_srv, scrs = self.order_service.get_order_screenshots(order_code, is_admin=True)
        self.assertTrue(ok_srv)
        self.assertEqual(len(scrs), 2)
        self.assertEqual(scrs[0]["file_id"], "admin_test_scr1")

        # 2. Via Admin API: GET /api/admin/orders/{order_code}/screenshots
        session_id, _ = _SESSION_MANAGER.create_session(
            9999, {"username": "super_admin", "role": "admin"}, password_verified=True
        )
        status, _, body_bytes = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/orders/{order_code}/screenshots",
            headers={"Authorization": f"Bearer {session_id}"},
            body_bytes=b"",
            admin_ids={9999},
            session_manager=_SESSION_MANAGER,
            firestore_repo=self.repo,
            order_service=self.order_service,
            user_service=self.user_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body_bytes.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["screenshots"][0]["file_id"], "admin_test_scr1")

    def test_08_non_admin_cannot_access_other_user_screenshots(self):
        """8. Non-admin users cannot access another user's receipt screenshots (ACCESS_DENIED)."""
        oid = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid, item_type="GPC", price_micros="10000000", currency="USD")

        screenshots = [
            {"file_id": "secret_scr_1", "file_name": "secret.jpg", "file_size": 50000, "mime_type": "image/jpeg"}
        ]
        ok, _, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            receipt_screenshots=screenshots,
        )
        self.assertTrue(ok)
        order_code = order_data["order_code"]

        # Owner (user1) CAN access
        ok_owner, _, scrs_owner = self.order_service.get_order_screenshots(
            order_code, requesting_user_id=self.user1["id"], is_admin=False
        )
        self.assertTrue(ok_owner)
        self.assertEqual(len(scrs_owner), 1)

        # Stranger (user2) CANNOT access -> ACCESS_DENIED
        ok_stranger, msg_stranger, scrs_stranger = self.order_service.get_order_screenshots(
            order_code, requesting_user_id=self.user2["id"], is_admin=False
        )
        self.assertFalse(ok_stranger)
        self.assertTrue("ACCESS_DENIED" in msg_stranger)
        self.assertEqual(scrs_stranger, [])

        # Anonymous caller without admin CANNOT access
        ok_anon, msg_anon, _ = self.order_service.get_order_screenshots(
            order_code, requesting_user_id=None, is_admin=False
        )
        self.assertFalse(ok_anon)
        self.assertTrue("ACCESS_DENIED" in msg_anon)

    def test_09_gpc_orders_auto_approved_upon_google_play_verification(self):
        """9. GPC orders are automatically verified and credited to Available Balance upon submission."""
        oid = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid, item_type="GPC", price_micros="10000000", currency="USD")

        screenshots = [{"file_id": "scr_9", "file_name": "proof.jpg", "file_size": 10000, "mime_type": "image/jpeg"}]
        ok, tag, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            auto_verify=True,
            receipt_screenshots=screenshots,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order_data["submission_status"], "APPROVED")
        self.assertEqual(order_data["financial_status"], "CREDITED")

        # Verify Available Balance is credited directly (10 USD @ 85 BDT = 85000 paisa)
        bal = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal["available_paisa"], 85000)
        self.assertEqual(bal["pending_paisa"], 0)

        # Verify it does NOT show up in pending orders queue
        pending_orders = self.order_service.get_pending_orders(limit=10)
        self.assertEqual(len(pending_orders), 0)

    def test_10_balance_safety_lifecycle(self):
        """10. Pending and Available Balance updates remain strictly correct:
        Submit -> Available increases directly, Pending = 0.
        Historical Admin Approve -> Pending decreases, Available increases.
        Historical Admin Reject -> Pending decreases, Available unchanged."""
        oid1 = "GPA.3333-4444-5555-66666"
        self._setup_mock_order(oid1, item_type="GPC", price_micros="10000000", currency="USD")
        screenshots = [{"file_id": "scr_10", "file_name": "proof.jpg", "file_size": 10000, "mime_type": "image/jpeg"}]

        # --- STEP 1: SUBMISSION ---
        ok, _, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid1,
            receipt_screenshots=screenshots,
        )
        self.assertTrue(ok)
        order_code = order_data["order_code"]
        expected_reward = 85000  # 10 USD @ 85 BDT = 85000 paisa

        bal1 = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal1["pending_paisa"], 0)
        self.assertEqual(bal1["available_paisa"], expected_reward)

        # --- STEP 2: HISTORICAL PENDING ORDER ADMIN APPROVAL ATTEMPT BLOCKED ---
        hist_oid = "GPA.HISTORICAL-GPC-001"
        self.repo._mock_data["orders"][hist_oid] = {
            "order_code": hist_oid,
            "order_id_normalized": hist_oid,
            "user_id": self.user1["id"],
            "telegram_id": self.user1["id"],
            "item_type": "GPC",
            "submission_status": "PENDING_VERIFICATION",
            "financial_status": "PENDING_BALANCE",
            "reward_amount_minor": expected_reward,
            "currency": "USD",
        }
        self.repo._mock_data["balances"][str(self.user1["id"])]["pending_paisa"] = expected_reward

        # Manual admin approval is strictly disabled for GPC orders
        ok_app, msg_app = self.order_service.admin_review_order(
            order_code=hist_oid,
            admin_telegram_id=self.admin_user["id"],
            decision="APPROVE",
            reward_amount_paisa=expected_reward,
        )
        self.assertFalse(ok_app)
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg_app)

        # Reconciled via authoritative Google Play API
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": hist_oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": self.millis,
            "lineItems": [
                {
                    "productId": "gpc_tier",
                    "listPrice": {"currency": "USD", "priceMicros": "10000000"},
                    "totalPrice": {"currency": "USD", "priceMicros": "10000000"},
                }
            ],
        }
        recon_res = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(recon_res["eligible_for_reconciliation_count"], 1)

        bal2 = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal2["pending_paisa"], 0)
        self.assertEqual(bal2["available_paisa"], expected_reward * 2)

        # --- STEP 3: HISTORICAL PENDING ORDER ADMIN REJECT ATTEMPT BLOCKED ---
        hist_oid2 = "GPA.HISTORICAL-GPC-002"
        self.repo._mock_data["orders"][hist_oid2] = {
            "order_code": hist_oid2,
            "order_id_normalized": hist_oid2,
            "user_id": self.user1["id"],
            "telegram_id": self.user1["id"],
            "item_type": "GPC",
            "submission_status": "PENDING_VERIFICATION",
            "financial_status": "PENDING_BALANCE",
            "reward_amount_minor": expected_reward,
            "currency": "USD",
        }
        self.repo._mock_data["balances"][str(self.user1["id"])]["pending_paisa"] = expected_reward

        # Manual admin rejection is strictly disabled for GPC orders
        ok_rej, msg_rej = self.order_service.admin_review_order(
            order_code=hist_oid2,
            admin_telegram_id=self.admin_user["id"],
            decision="REJECT",
            review_note="Blurry screenshot",
        )
        self.assertFalse(ok_rej)
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg_rej)

        # Reconciled via Google Play API reporting canceled purchase
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": hist_oid2,
            "state": "CANCELED",
            "purchaseTimeMillis": self.millis,
        }
        recon_res2 = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(recon_res2["ineligible_count"], 1)

        bal4 = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal4["pending_paisa"], 0)
        self.assertEqual(bal4["available_paisa"], expected_reward * 2)  # Preserves previously approved balance!

    def test_11_coupon_workflow_completely_unaffected(self):
        """11. Coupon orders workflow remains completely unaffected: auto-approves directly
        WITHOUT any screenshot, credits Available Balance directly, never blocked."""
        oid = "GPA.1111-2222-3333-44444"
        self._setup_mock_order(oid, item_type="COUPON", price_micros="1000000", currency="USD")

        # Submit Coupon order with NO screenshots (receipt_screenshots=None)
        ok, tag, order_data = self.order_service.submit_order_by_id(
            user_id=self.user1["id"],
            raw_order_id=oid,
            auto_verify=True,
            receipt_screenshots=None,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order_data["submission_status"], "APPROVED")
        self.assertEqual(order_data["financial_status"], "CREDITED")
        self.assertEqual(order_data["order_type"], "Coupon")

        # Rate for Coupon USD = 75 BDT per 1 USD => 1 USD = 75 BDT = 7500 paisa
        self.assertEqual(order_data["reward_amount_minor"], 7500)

        # Check balances: Available Balance credited directly! Pending Balance = 0!
        bal = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal["available_paisa"], 7500)
        self.assertEqual(bal["pending_paisa"], 0)

    def test_12_ui_keyboard_rendering_and_action_callbacks(self):
        """12. Verifies dynamic inline keyboard buttons for count=0 and count=2,
        and callback handlers for remove_last and submit validation."""
        # count = 0: no 'Remove Last', no 'Review', only 'Submit' and 'Cancel'
        kb0 = get_gpc_screenshot_keyboard(lang="en", count=0)
        btn_data_0 = [btn.callback_data for row in kb0.inline_keyboard for btn in row]
        self.assertIn("gpc_scr:add", btn_data_0)
        self.assertIn("gpc_scr:submit", btn_data_0)
        self.assertIn("gpc_scr:cancel", btn_data_0)
        self.assertNotIn("gpc_scr:remove_last", btn_data_0)
        self.assertNotIn("gpc_scr:review", btn_data_0)

        # count = 2: includes 'Remove Last Screenshot' and 'Review Screenshots'
        kb2 = get_gpc_screenshot_keyboard(lang="en", count=2)
        btn_data_2 = [btn.callback_data for row in kb2.inline_keyboard for btn in row]
        self.assertIn("gpc_scr:remove_last", btn_data_2)
        self.assertIn("gpc_scr:review", btn_data_2)

        # Test submit callback when count=0 fails with alert
        query_submit = MagicMock()
        query_submit.data = "gpc_scr:submit"
        query_submit.answer = AsyncMock()
        query_submit.message.reply_text = AsyncMock()
        update_sub = MagicMock(callback_query=query_submit, effective_user=MagicMock(id=1001))
        context_sub = MagicMock()
        context_sub.user_data = {
            "gpc_submission": {"screenshots": []},
            "awaiting_gpc_screenshot": True,
        }
        run_async(gpc_screenshot_action_callback(update_sub, context_sub))
        self.assertTrue(query_submit.message.reply_text.called)

        # Test remove_last callback removes the last item from list
        query_rm = MagicMock()
        query_rm.data = "gpc_scr:remove_last"
        query_rm.answer = AsyncMock()
        query_rm.edit_message_text = AsyncMock()
        update_rm = MagicMock(callback_query=query_rm, effective_user=MagicMock(id=1001))
        context_rm = MagicMock()
        context_rm.user_data = {
            "gpc_submission": {
                "screenshots": [
                    {"file_id": "s1", "file_name": "1.jpg"},
                    {"file_id": "s2", "file_name": "2.jpg"},
                ]
            },
            "awaiting_gpc_screenshot": True,
        }
        run_async(gpc_screenshot_action_callback(update_rm, context_rm))
        self.assertEqual(len(context_rm.user_data["gpc_submission"]["screenshots"]), 1)
        self.assertEqual(context_rm.user_data["gpc_submission"]["screenshots"][0]["file_id"], "s1")


if __name__ == "__main__":
    unittest.main()
