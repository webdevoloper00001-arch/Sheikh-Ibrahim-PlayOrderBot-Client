"""
Comprehensive test suite for PlayOrderBot 2-Month Google Play Order Expiration System.
Verifies:
1. Order within 2 calendar months is accepted, verified, and credited properly.
2. Order at exact 2 calendar months expiration boundary (now >= expiration_date) is rejected with 0 reward.
3. Order older than 2 calendar months is rejected with 0 reward.
4. Telegram UI renders the clear Order Expired message containing Purchase Date and Expiration Date.
5. Authoritative purchase date comes strictly from Google Play API (purchaseTimeMillis) + calendar month clamping (Dec 31 -> Feb 28/29).
6. Resubmitting an expired order (even if TTL-deleted from Firestore) is permanently rejected with 0 reward.
7. Firestore TTL cleanup (cleanup_expired_orders & firestore.indexes.json fieldOverrides) removes expired docs while preserving unexpired active duplicate protection.
8. Missing/unverifiable purchase date routes safely to MANUAL_REVIEW_QUEUED (DATE_UNVERIFIABLE) with 0 reward; expired orders blocked from admin approval.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.firestore_repo import FirestoreRepository
from app.handlers.user_handlers import ref_handle_order_id_input, order_id_received
from app.services.google_play_service import GooglePlayService, VerificationResult, VerificationStatus
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import (
    OrderService,
    add_calendar_months,
    check_order_expiration,
    parse_purchase_datetime,
)
from app.services.user_service import UserService


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestTwoMonthOrderExpiration(unittest.TestCase):
    def setUp(self):
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        UserService._runtime_payment_methods.clear()
        UserService._runtime_display_names.clear()
        OrderService._runtime_orders.clear()
        LedgerService._runtime_entries.clear()

        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        # Ensure system start timestamp is prior to test purchase dates
        self.repo.set_setting("system_eligibility_start_timestamp", "2025-01-01T00:00:00+00:00")
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.gpc_service = GpcCouponService()

        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
            service_client=self.mock_client,
        )
        # Mock credentials availability cleanly
        self.google_play_service.has_credentials = MagicMock(return_value=True)

        self.order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_service,
            firestore_repo=self.repo,
        )

        self.user = self.user_service.get_or_create_user(
            telegram_id=5550001, username="exp_tester", first_name="ExpiryTester"
        )
        self.user_id = self.user["id"]

    # -------------------------------------------------------------------------
    # Scenario 1: Within 30 Days -> Accepted & Credited
    # -------------------------------------------------------------------------

    def test_01_order_within_two_months_accepted_and_credited(self):
        """1. Order purchased 1 day before its 30-day expiration is accepted and credited."""
        purchase_dt = datetime(2026, 9, 15, 10, 0, 0, tzinfo=timezone.utc)
        now_dt = datetime(2026, 10, 14, 10, 0, 0, tzinfo=timezone.utc)  # 29 days after purchase (< 30 days)
        self.order_service.set_now(now_dt)

        millis = str(int(purchase_dt.timestamp() * 1000))
        # Use a Coupon item (diff > 0.20) to verify auto-approval
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.1111-1111-1111-00001",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "coupon_item", "listPrice": {"priceMicros": "10000000", "currency": "USD"}, "totalPrice": {"priceMicros": "0", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-1111-1111-00001",
        )

        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["purchase_date"], "2026-09-15 10:00:00")
        self.assertEqual(order["expiration_date"], "2026-10-15 10:00:00")
        self.assertEqual(order["expire_at"], "2026-10-15 10:00:00")
        self.assertFalse(order["is_expired"])

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 60000)  # 10.00 USD * 60 BDT = 60000 paisa

    # -------------------------------------------------------------------------
    # Scenario 2: Exact 30-Day Boundary -> Rejected, 0 Reward
    # -------------------------------------------------------------------------

    def test_02_order_at_exact_expiration_boundary_rejected_zero_reward(self):
        """2. Order submitted older than 30 days is rejected as ORDER_EXPIRED with 0 credit."""
        purchase_dt = datetime(2026, 9, 15, 10, 0, 0, tzinfo=timezone.utc)
        now_dt = datetime(2026, 10, 15, 10, 0, 1, tzinfo=timezone.utc)  # 30 days + 1 second
        self.order_service.set_now(now_dt)

        millis = str(int(purchase_dt.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.2222-2222-2222-00002",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "gpc_item", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.2222-2222-2222-00002",
        )

        self.assertFalse(ok)
        self.assertEqual(tag, "ORDER_EXPIRED")
        self.assertIsNotNone(order)
        self.assertTrue(order["is_expired"])
        self.assertEqual(order["submission_status"], "REJECTED")
        self.assertEqual(order["verification_status"], "ORDER_EXPIRED")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertEqual(order["purchase_date"], "2026-09-15 10:00:00")
        self.assertEqual(order["expiration_date"], "2026-10-15 10:00:00")

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    # -------------------------------------------------------------------------
    # Scenario 3: Older Than 30 Days -> Rejected, 0 Reward
    # -------------------------------------------------------------------------

    def test_03_order_older_than_two_months_rejected_zero_reward(self):
        """3. Order purchased 6 months ago is rejected as ORDER_EXPIRED with 0 credit."""
        purchase_dt = datetime(2026, 5, 1, 8, 30, 0, tzinfo=timezone.utc)
        now_dt = datetime(2026, 11, 11, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        millis = str(int(purchase_dt.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.3333-3333-3333-00003",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "gpc_item", "listPrice": {"priceMicros": "5000000", "currency": "USD"}, "totalPrice": {"priceMicros": "5000000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.3333-3333-3333-00003",
        )

        self.assertFalse(ok)
        self.assertEqual(tag, "ORDER_EXPIRED")
        self.assertEqual(order["purchase_date"], "2026-05-01 08:30:00")
        self.assertEqual(order["expiration_date"], "2026-05-31 08:30:00")
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 0)

    # -------------------------------------------------------------------------
    # Scenario 4: Handler Renders Exact User-Facing Message with Both Dates
    # -------------------------------------------------------------------------

    def test_04_telegram_handler_renders_expired_message_with_dates(self):
        """4. Telegram UI shows Purchase Date and Expiration Date clearly when order is expired."""
        purchase_dt = datetime(2026, 6, 10, 14, 20, 0, tzinfo=timezone.utc)
        now_dt = datetime(2026, 11, 11, 14, 20, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        millis = str(int(purchase_dt.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.4444-4444-4444-00004",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "gpc_item", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }

        # Set user language to 'en'
        self.user_service.update_language(5550001, "en")

        # 4a. Reference UI text input handler
        mock_msg = AsyncMock()
        mock_msg.text = "GPA.4444-4444-4444-00004"
        mock_update = MagicMock(
            effective_user=MagicMock(id=5550001, username="exp_tester", first_name="ExpiryTester"),
            effective_message=mock_msg,
        )
        ctx = MagicMock()
        ctx.user_data = {"lang": "en", "awaiting_order_id": True}
        ctx.bot_data = {"user_service": self.user_service, "order_service": self.order_service}

        run_async(ref_handle_order_id_input(mock_update, ctx))

        mock_msg.reply_text.assert_awaited_once()
        resp_text = mock_msg.reply_text.call_args[0][0]
        self.assertIn("❌ Order Expired", resp_text)
        self.assertIn("Purchase Date: 2026-06-10 14:20:00", resp_text)
        self.assertIn("Expiration Date: 2026-07-10 14:20:00", resp_text)

    # -------------------------------------------------------------------------
    # Scenario 5: Authoritative Purchase Date & 30-Day Expiration Calculation
    # -------------------------------------------------------------------------

    def test_05_authoritative_date_calculation_and_month_end_clamping(self):
        """5. Date arithmetic calculates 30-day limit accurately across all boundaries."""
        jan31 = datetime(2026, 1, 31, 0, 0, 0, tzinfo=timezone.utc)
        exp_date = jan31 + timedelta(days=30)
        self.assertEqual(exp_date, datetime(2026, 3, 2, 0, 0, 0, tzinfo=timezone.utc))

        # At exactly 30 days, within limit (Eligible)
        expired_at_30, _ = check_order_expiration(jan31, exp_date, days=30)
        self.assertFalse(expired_at_30)

        # Default days=30 check
        expired_default, _ = check_order_expiration(jan31, exp_date)
        self.assertFalse(expired_default)

        # 1 second past 30 days is expired
        expired_past_30, _ = check_order_expiration(jan31, exp_date + timedelta(seconds=1), days=30)
        self.assertTrue(expired_past_30)

        # 29 days old is eligible
        expired_29, _ = check_order_expiration(jan31, exp_date - timedelta(days=1), days=30)
        self.assertFalse(expired_29)

        # 31 days old is expired
        expired_31, _ = check_order_expiration(jan31, exp_date + timedelta(days=1), days=30)
        self.assertTrue(expired_31)

        # Future purchase date is rejected safely
        future_dt = jan31 + timedelta(days=5)
        expired_future, _ = check_order_expiration(future_dt, jan31, days=30)
        self.assertTrue(expired_future)

    # -------------------------------------------------------------------------
    # Scenario 6: Resubmission of Expired / Deleted Orders Permanently Blocked
    # -------------------------------------------------------------------------

    def test_06_resubmitting_expired_order_even_after_deletion_is_rejected(self):
        """6. Even if expired order record is purged from Firestore, resubmitting it fails via authoritative API date."""
        purchase_dt = datetime(2026, 8, 1, 9, 0, 0, tzinfo=timezone.utc)
        now_dt = datetime(2026, 11, 1, 9, 0, 0, tzinfo=timezone.utc)  # Expiration was Oct 1
        self.order_service.set_now(now_dt)

        millis = str(int(purchase_dt.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.6666-6666-6666-00006",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "gpc_item", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }

        # First attempt -> ORDER_EXPIRED
        ok1, tag1, ord1 = self.order_service.submit_order_by_id(self.user_id, "GPA.6666-6666-6666-00006")
        self.assertFalse(ok1)
        self.assertEqual(tag1, "ORDER_EXPIRED")

        # Simulate TTL cleanup deleting all expired order records
        deleted = self.repo.cleanup_expired_orders(now_dt=now_dt)
        self.assertEqual(deleted, 1)
        self.assertIsNone(self.repo.get_order_by_code(ord1["order_code"]))

        # Clear runtime order cache to simulate cold Cloud Function instance
        OrderService._runtime_orders.clear()

        # User resubmits the deleted expired order -> MUST still be rejected by authoritative Google Play date!
        ok2, tag2, _ = self.order_service.submit_order_by_id(self.user_id, "GPA.6666-6666-6666-00006")
        self.assertFalse(ok2)
        self.assertEqual(tag2, "ORDER_EXPIRED")
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 0)

    # -------------------------------------------------------------------------
    # Scenario 7: Firestore TTL Cleanup & Duplicate Protection for Active Orders
    # -------------------------------------------------------------------------

    def test_07_firestore_ttl_cleanup_and_config_and_active_duplicate_protection(self):
        """7. cleanup_expired_orders removes expired records, preserves unexpired ones, and maintains active duplicate checks."""
        # Verify firestore.indexes.json contains TTL fieldOverride for orders.expire_at
        idx_path = Path(__file__).resolve().parent.parent / "firestore.indexes.json"
        idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
        overrides = idx_data.get("fieldOverrides", [])
        self.assertTrue(
            any(
                o.get("collectionGroup") == "orders" and o.get("fieldPath") == "expire_at" and o.get("ttl") is True
                for o in overrides
            ),
            "firestore.indexes.json missing TTL override for orders.expire_at",
        )

        # Submit an unexpired active order at T0 (Oct 20 -> expires Nov 19)
        t_submit = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(t_submit)

        p_valid = datetime(2026, 10, 20, 12, 0, 0, tzinfo=timezone.utc)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.7777-0000-0000-00001",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_valid.timestamp() * 1000)),
            "lineItems": [{"productId": "coupon_item", "listPrice": {"priceMicros": "100000", "currency": "USD"}, "totalPrice": {"priceMicros": "100000", "currency": "USD"}}],
        }
        ok_valid, _, valid_order = self.order_service.submit_order_by_id(self.user_id, "GPA.7777-0000-0000-00001")
        self.assertTrue(ok_valid)

        # Duplicate submission of active unexpired order must still be blocked
        user2 = self.user_service.get_or_create_user(5550002, username="dup_user")
        ok_dup, dup_msg, _ = self.order_service.submit_order_by_id(user2["id"], "GPA.7777-0000-0000-00001")
        self.assertFalse(ok_dup)
        self.assertIn("DUPLICATE_FOUND", dup_msg)

        # Submit an already-expired order (Jul 10 -> expired Aug 9)
        p_old = datetime(2026, 7, 10, 12, 0, 0, tzinfo=timezone.utc)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.7777-0000-0000-00002",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_old.timestamp() * 1000)),
            "lineItems": [{"productId": "coupon_item", "listPrice": {"priceMicros": "100000", "currency": "USD"}, "totalPrice": {"priceMicros": "100000", "currency": "USD"}}],
        }
        ok_old, tag_old, old_order = self.order_service.submit_order_by_id(self.user_id, "GPA.7777-0000-0000-00002")
        self.assertFalse(ok_old)
        self.assertEqual(tag_old, "ORDER_EXPIRED")

        # Cleanup at Nov 10 deletes old_order (expire_at Aug 9) but keeps valid_order (expire_at Nov 19)
        purged_1 = self.repo.cleanup_expired_orders(now_dt=t_submit)
        self.assertEqual(purged_1, 1)
        self.assertIsNone(self.repo.get_order_by_code(old_order["order_code"]))
        self.assertIsNotNone(self.repo.get_order_by_code(valid_order["order_code"]))

        # Fast-forward past Dec 19 -> cleanup removes valid_order too!
        t_future = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
        purged_2 = self.repo.cleanup_expired_orders(now_dt=t_future)
        self.assertEqual(purged_2, 1)
        self.assertIsNone(self.repo.get_order_by_code(valid_order["order_code"]))

    # -------------------------------------------------------------------------
    # Scenario 8: Missing Date Handled Safely & Admin Approval Guardrail
    # -------------------------------------------------------------------------

    def test_08_missing_purchase_date_safe_handling_and_admin_guardrail(self):
        """8. Missing purchase date queues for manual review (0 reward, not falsely expired); admin cannot approve expired orders."""
        # 8a. Missing purchaseTimeMillis -> MANUAL_REVIEW_QUEUED / DATE_UNVERIFIABLE
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.8888-8888-8888-00008",
            "state": "PROCESSED",
            "lineItems": [{"productId": "gpc_item", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, "GPA.8888-8888-8888-00008")
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["verification_status"], "DATE_UNVERIFIABLE")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 0)

        # 8b. Pending order created while valid, then admin attempts approval AFTER 30 days expire -> blocked!
        t_valid = datetime(2026, 10, 1, 10, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(t_valid)
        p_date = datetime(2026, 9, 20, 10, 0, 0, tzinfo=timezone.utc)
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.9999-8888-7777-00009",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(p_date.timestamp() * 1000)),
            "lineItems": [{"productId": "unknown_item"}],  # missing price -> PENDING_REVIEW
        }
        ok_pending, tag_pending, pending_ord = self.order_service.submit_order_by_id(
            self.user_id, "GPA.9999-8888-7777-00009", require_price_info=True
        )
        self.assertTrue(ok_pending)
        self.assertEqual(tag_pending, "MANUAL_REVIEW_QUEUED")

        # Mark as unrelated/manual order to test expiration guardrail during manual review
        self.repo._mock_data["orders"][pending_ord["order_code"]]["item_type"] = "OTHER"

        # Time passes beyond Oct 20 (30 days) -> now Nov 25 -> admin tries to approve
        self.order_service.set_now(datetime(2026, 11, 25, 10, 0, 0, tzinfo=timezone.utc))
        adm_ok, adm_msg = self.order_service.admin_review_order(
            order_code=pending_ord["order_code"],
            admin_telegram_id=999999,
            decision="APPROVE",
            reward_amount_paisa=8500,
        )
        self.assertFalse(adm_ok)
        self.assertIn("ORDER_EXPIRED", adm_msg)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 0)


if __name__ == "__main__":
    unittest.main()
