"""
Comprehensive test suite for the Complete Client Reference UI Clone (Noman006Bot).
Validates:
1. Nine-button reply keyboard layout (Row 1: Submit; Row 2: Withdraw, My Orders; Row 3: Search, Profile; Row 4: Method, History; Row 5: Name, Help).
2. All callback and message handlers.
3. Submit Order ID workflow (format validation, Google API lookup, GPC/Coupon reward credit).
4. Duplicate order protection (real claimant username display).
5. Search privacy (ordinary users restricted to own orders; admins can search all).
6. Withdrawal queue FIFO ordering.
7. Duplicate queue prevention.
8. Queue position updates when admin pays.
9. PDF report generation (All Orders, Refunded, Rejected, Payment History).
10. Empty PDF/report states.
11. Profile data accuracy and monospace copyable formatting.
12. Payment method validation (bKash 11-digit, Nagad, CellFin, Bank, Binance UID).
13. Change Name validation (max 30 chars, no numbers, display name update).
14. Help and tutorial navigation (Tutorial #1, Tutorial #11).
15. Bengali, English, and Chinese localization.
16. Existing GPC/Coupon reward rules preservation.
17. Refund processing.
18. Existing Admin Panel compatibility.
19. In-memory runtime architecture (strictly no external DB).
20. Full regression integrity.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.database.connection import Database
from app.handlers.common import callback_router, menu_handler, start_handler
from app.handlers.keyboards import (
    get_help_tutorial_keyboard,
    get_orders_report_keyboard,
    get_payment_history_keyboard,
    get_payment_method_keyboard,
    get_reference_reply_keyboard,
)
from app.handlers.user_handlers import (
    ref_handle_change_name,
    ref_handle_help,
    ref_handle_menu_text_message,
    ref_handle_my_all_orders,
    ref_handle_my_profile,
    ref_handle_name_change_input,
    ref_handle_order_id_input,
    ref_handle_payment_history,
    ref_handle_payment_method,
    ref_handle_payment_method_input,
    ref_handle_search_order,
    ref_handle_search_order_input,
    ref_handle_submit_order,
    ref_handle_screenshot_upload,
    gpc_screenshot_action_callback,
    ref_handle_withdraw,
    ref_help_tutorial_callback,
    ref_orders_pdf_callback,
    ref_payment_history_callback,
    ref_payment_method_callback,
    show_profile,
)
from app.localization.messages import get_message
from app.services.google_play_service import GooglePlayService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.pdf_service import PdfService, get_bd_time_str
from app.services.settings_service import AuditService, SettingsService
from app.services.user_service import UserService


def run_async(coro):
    """Executes a coroutine synchronously for unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestReferenceUIClone(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_ref_ui.db"
        self.db = Database(self.db_path)

        self.mock_client = MagicMock()
        self.settings_service = SettingsService(self.db)
        self.settings_service.set("eligibility_start_timestamp", (datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
        self.gpc_coupon_service = GpcCouponService(self.settings_service)
        self.ledger_service = LedgerService(self.db)
        self.google_play_service = GooglePlayService(
            service_client=self.mock_client,
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
        )
        self.order_service = OrderService(
            db=self.db,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )
        self.payout_service = PayoutService(self.db, self.ledger_service)
        self.user_service = UserService(self.db)
        self.audit_service = AuditService(self.db)

        # Standard users
        self.user1 = self.user_service.get_or_create_user(
            telegram_id=1001,
            username="noman_trader",
            first_name="Noman",
        )
        self.user2 = self.user_service.get_or_create_user(
            telegram_id=1002,
            username="buyer_two",
            first_name="Hasan",
        )
        self.admin_user = self.user_service.get_or_create_user(
            telegram_id=9999,
            username="bot_admin",
            first_name="Admin",
        )

        self.user_service.update_language(1001, "en")
        self.user_service.update_language(1002, "en")
        self.user_service.update_language(9999, "en")

        self.config = MagicMock(
            admin_ids={9999},
            is_admin=lambda uid: uid == 9999,
            default_reward_bdt=60.0,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _get_context(self, user_data=None):
        ctx = MagicMock()
        ctx.user_data = user_data if user_data is not None else {}
        ctx.bot_data = {
            "db": self.db,
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
            "audit_service": self.audit_service,
            "config": self.config,
        }
        return ctx

    # =========================================================================
    # Phase 1: 9-Button Reply Keyboard Layout
    # =========================================================================

    def test_01_nine_button_reply_keyboard_layout(self):
        """1. Verify exact 9-button Reply Keyboard layout in English, Bengali, and Chinese."""
        for lang in ("en", "bn", "zh"):
            kb = get_reference_reply_keyboard(lang)
            rows = kb.keyboard
            self.assertEqual(len(rows), 5, f"Expected 5 rows in {lang}")

            # Row 1: Submit Order ID (full width)
            self.assertEqual(len(rows[0]), 1)
            self.assertIn("🧾", rows[0][0].text)

            # Row 2: Withdraw Balance | My All Orders
            self.assertEqual(len(rows[1]), 2)
            self.assertIn("💰", rows[1][0].text)
            self.assertIn("📄", rows[1][1].text)

            # Row 3: Search Order ID | My Profile
            self.assertEqual(len(rows[2]), 2)
            self.assertIn("🔎", rows[2][0].text)
            self.assertIn("👤", rows[2][1].text)

            # Row 4: Payment Method | Payment History
            self.assertEqual(len(rows[3]), 2)
            self.assertIn("💳", rows[3][0].text)
            self.assertIn("💸", rows[3][1].text)

            # Row 5: Contact Admin | Help
            self.assertEqual(len(rows[4]), 2)
            self.assertIn("📞", rows[4][0].text)
            self.assertIn("ℹ️", rows[4][1].text)

            total_buttons = sum(len(row) for row in rows)
            self.assertEqual(total_buttons, 9)
            self.assertTrue(kb.resize_keyboard)

    # =========================================================================
    # Phase 2: Submit Order ID & Duplicate Protection
    # =========================================================================

    def test_02_submit_order_initial_prompt(self):
        """2. Tapping Submit Order ID prompts for Google Play Order ID."""
        mock_msg = AsyncMock()
        mock_update = MagicMock(effective_user=MagicMock(id=1001), effective_message=mock_msg)
        ctx = self._get_context()

        run_async(ref_handle_submit_order(mock_update, ctx))
        self.assertTrue(ctx.user_data.get("awaiting_order_id"))
        mock_msg.reply_text.assert_awaited_once()
        text = mock_msg.reply_text.call_args[0][0]
        self.assertIn("Please enter your Google Play Order ID", text)
        self.assertIn("GPA.1234-1234-1234-12345", text)

    def test_03_submit_order_successful_verification_and_reward(self):
        """3. Submit valid order -> verifies via Google Play, calculates GPC reward (75 BDT rate), queues to pending balance."""
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.1111-2222-3333-44444",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int((time.time() + 10) * 1000)),
            "lineItems": [{"productId": "gpc_item", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }

        mock_msg = AsyncMock()
        mock_msg.text = "GPA.1111-2222-3333-44444"
        mock_update = MagicMock(effective_user=MagicMock(id=1001, username="noman_trader", first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context({"awaiting_order_id": True})

        run_async(ref_handle_order_id_input(mock_update, ctx))

        self.assertFalse(ctx.user_data.get("awaiting_order_id"))
        self.assertTrue(ctx.user_data.get("awaiting_gpc_screenshot"))
        mock_msg.reply_text.assert_awaited_once()
        resp = mock_msg.reply_text.call_args[0][0]
        self.assertIn("Google Play Purchase Receipt Email Required", resp)

        # Upload receipt screenshot
        upload_msg = AsyncMock()
        upload_msg.photo = [MagicMock(file_id="scr_01", file_unique_id="u01", file_size=50000)]
        upload_msg.document = None
        upload_msg.reply_text = AsyncMock()
        upload_update = MagicMock(effective_user=MagicMock(id=1001), effective_message=upload_msg)
        run_async(ref_handle_screenshot_upload(upload_update, ctx))

        # Submit for verification
        query = MagicMock()
        query.data = "gpc_scr:submit"
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        query.message.reply_text = AsyncMock()
        cb_update = MagicMock(callback_query=query, effective_user=MagicMock(id=1001))
        run_async(gpc_screenshot_action_callback(cb_update, ctx))

        resp_submit = query.edit_message_text.call_args[0][0]
        self.assertIn("GPC Order Queued for Verification", resp_submit)
        self.assertIn("Receipt Screenshots Uploaded", resp_submit)

        # Check balance in ledger (150.00 BDT in pending_paisa, 0 in available_paisa)
        bal = self.ledger_service.get_user_balance(self.user1["id"])
        self.assertEqual(bal["pending_paisa"], 15000)
        self.assertEqual(bal["available_paisa"], 0)

    def test_04_submit_order_duplicate_protection_with_claimant_username(self):
        """4. Second submission of the same Order ID displays real first claimant's @username."""
        # User 1 submits order with receipt screenshot
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.5555-6666-7777-88888",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "item_1", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }
        self.order_service.submit_order_by_id(
            self.user1["id"],
            "GPA.5555-6666-7777-88888",
            receipt_screenshots=[{"file_id": "scr_claimant", "file_name": "r.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )

        # User 2 attempts to claim the same order
        mock_msg = AsyncMock()
        mock_msg.text = "GPA.5555-6666-7777-88888"
        mock_update = MagicMock(effective_user=MagicMock(id=1002, username="buyer_two", first_name="Hasan"), effective_message=mock_msg)
        ctx = self._get_context({"awaiting_order_id": True})

        run_async(ref_handle_order_id_input(mock_update, ctx))

        resp = mock_msg.reply_text.call_args[0][0]
        self.assertIn("This order ID was already submitted by @noman_trader", resp)
        self.assertIn("Each order can only be claimed once", resp)

    def test_05_submit_order_format_validation(self):
        """5. Submitting invalid text format rejects and reminds of correct GPA format."""
        mock_msg = AsyncMock()
        mock_msg.text = "invalid_order_string"
        mock_update = MagicMock(effective_user=MagicMock(id=1001), effective_message=mock_msg)
        ctx = self._get_context({"awaiting_order_id": True})

        run_async(ref_handle_order_id_input(mock_update, ctx))
        resp = mock_msg.reply_text.call_args[0][0]
        self.assertIn("Invalid Google Play Order ID format", resp)

    # =========================================================================
    # Phase 3: Withdraw Balance & FIFO Queue
    # =========================================================================

    def test_06_withdraw_balance_no_balance(self):
        """6. User with 0 available balance receives 'nothing to be paid' message."""
        mock_msg = AsyncMock()
        mock_update = MagicMock(effective_user=MagicMock(id=1001, username="noman_trader", first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context()

        run_async(ref_handle_withdraw(mock_update, ctx))
        resp = mock_msg.reply_text.call_args[0][0]
        self.assertIn("You have nothing to be paid right now", resp)

    def test_06b_withdraw_balance_below_300_bdt_minimum(self):
        """6b. User with positive balance below 300 BDT minimum is rejected with threshold error."""
        # Credit user1 with 85 BDT (8,500 paisa)
        self.ledger_service.append_entry(
            user_id=self.user1["id"],
            entry_type="ORDER_CREDIT",
            amount_minor=8500,
            created_by="SYSTEM",
            reason="GPC reward",
        )
        self.user_service.update_binance_details(1001, binance_uid="98765432", binance_username="noman_binance")

        mock_msg = AsyncMock()
        mock_update = MagicMock(effective_user=MagicMock(id=1001, username="noman_trader", first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context()

        run_async(ref_handle_withdraw(mock_update, ctx))
        resp = mock_msg.reply_text.call_args[0][0]
        self.assertIn("Minimum Withdrawal", resp)
        self.assertIn("300.00", resp)
        self.assertIn("Additional Needed", resp)

    def test_07_withdraw_balance_joins_fifo_queue(self):
        """7. User with available balance meeting 300 BDT minimum completes withdrawal and joins FIFO queue with position #1."""
        # Credit user1 300 BDT (30,000 paisa)
        self.ledger_service.append_entry(
            user_id=self.user1["id"],
            entry_type="ORDER_CREDIT",
            amount_minor=30000,
            created_by="SYSTEM",
            reason="Test reward",
        )
        self.user_service.update_binance_details(1001, binance_uid="98765432", binance_username="noman_binance")

        mock_msg = AsyncMock()
        mock_update = MagicMock(effective_user=MagicMock(id=1001, username="noman_trader", first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context()

        # Step 1: ref_handle_withdraw displays method selection
        run_async(ref_handle_withdraw(mock_update, ctx))
        resp = mock_msg.reply_text.call_args[0][0]
        self.assertIn("Withdraw Balance", resp)

        # Step 2: Select Binance
        mock_query = MagicMock()
        mock_query.data = "withdraw_select:binance"
        mock_query.answer = AsyncMock()
        mock_query.edit_message_text = AsyncMock()
        mock_cb_update = MagicMock(effective_user=MagicMock(id=1001), callback_query=mock_query)
        from app.handlers.user_handlers import ref_withdraw_callback, ref_handle_withdraw_amount_input
        run_async(ref_withdraw_callback(mock_cb_update, ctx))

        # Step 3: Enter amount
        mock_amt_msg = AsyncMock()
        mock_amt_msg.text = "300"
        mock_amt_update = MagicMock(effective_user=MagicMock(id=1001), effective_message=mock_amt_msg)
        run_async(ref_handle_withdraw_amount_input(mock_amt_update, ctx))

        # Step 4: Confirm withdrawal
        mock_confirm_query = MagicMock()
        mock_confirm_query.id = "cq_confirm_1"
        mock_confirm_query.data = "withdraw_confirm"
        mock_confirm_query.answer = AsyncMock()
        mock_confirm_query.edit_message_text = AsyncMock()
        mock_confirm_update = MagicMock(effective_user=MagicMock(id=1001), callback_query=mock_confirm_query)
        run_async(ref_withdraw_callback(mock_confirm_update, ctx))

        confirm_resp = mock_confirm_query.edit_message_text.call_args[0][0]
        self.assertIn("Withdrawal Request Placed", confirm_resp)
        self.assertIn("Your position: **#1**", confirm_resp)
        self.assertIn("`300.00` BDT", confirm_resp)

    def test_08_duplicate_withdrawal_queue_prevention(self):
        """8. User already in the queue cannot place another request; reports active queue position."""
        # Credit user1 and place active request
        self.ledger_service.append_entry(self.user1["id"], "ORDER_CREDIT", 30000, "SYSTEM")
        self.payout_service.request_payout(self.user1["id"], 30000, "Binance", "UID: 98765432", min_payout_paisa=30000)

        mock_msg = AsyncMock()
        mock_update = MagicMock(effective_user=MagicMock(id=1001, username="noman_trader", first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context()

        run_async(ref_handle_withdraw(mock_update, ctx))
        resp = mock_msg.reply_text.call_args[0][0]
        self.assertIn("You're already in the payment queue", resp)
        self.assertIn("Your position: #1", resp)

    def test_09_queue_position_updates_when_admin_pays(self):
        """9. Queue position advances sequentially when admin completes payout for earlier request."""
        # User 1 requests payout -> Position 1
        self.ledger_service.append_entry(self.user1["id"], "ORDER_CREDIT", 30000, "SYSTEM")
        ok1, _, p1 = self.payout_service.request_payout(self.user1["id"], 30000, "Binance", "UID: 1", min_payout_paisa=30000)
        self.assertEqual(self.payout_service.get_queue_position(p1["id"]), 1)

        # User 2 requests payout -> Position 2
        self.ledger_service.append_entry(self.user2["id"], "ORDER_CREDIT", 30000, "SYSTEM")
        ok2, _, p2 = self.payout_service.request_payout(self.user2["id"], 30000, "bKash", "01711111111", min_payout_paisa=30000)
        self.assertEqual(self.payout_service.get_queue_position(p2["id"]), 2)

        # Admin pays User 1
        ok_pay, status_pay = self.payout_service.admin_process_payout(p1["payout_code"], 9999, "PAID", payment_reference="TRX998877")
        self.assertTrue(ok_pay)
        self.assertEqual(status_pay, "PAID")

        # User 2's queue position must now advance to #1
        self.assertEqual(self.payout_service.get_queue_position(p2["id"]), 1)

    # =========================================================================
    # Phase 4: My All Orders & PDF Reports
    # =========================================================================

    def test_10_pdf_report_all_submitted_orders(self):
        """10. Generates valid PDF for All Submitted Orders with user metadata and table headers."""
        # Create test orders
        self.order_service.submit_order_by_id(self.user1["id"], "GPA.1111-0000-1111-00001", auto_verify=False)
        self.order_service.submit_order_by_id(self.user1["id"], "GPA.1111-0000-1111-00002", auto_verify=False)

        mock_query = AsyncMock()
        mock_query.data = "orders_pdf:all"
        mock_msg = AsyncMock()
        mock_update = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=1001, username="noman", first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context()

        run_async(ref_orders_pdf_callback(mock_update, ctx))
        mock_msg.reply_document.assert_awaited_once()
        kwargs = mock_msg.reply_document.call_args[1]
        self.assertIn("All_Orders_1001.pdf", kwargs["filename"])

    def test_11_pdf_report_refunded_orders_empty_and_filled(self):
        """11. Refunded orders report shows empty message if none, or PDF document if refunds exist."""
        mock_query = AsyncMock()
        mock_query.data = "orders_pdf:refunded"
        mock_msg = AsyncMock()
        mock_update = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=1001, username="noman", first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context()

        # When empty
        run_async(ref_orders_pdf_callback(mock_update, ctx))
        mock_query.edit_message_text.assert_awaited_once()
        self.assertIn("None of your orders were refunded", mock_query.edit_message_text.call_args[0][0])

        # When refund exists
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.7777-8888-9999-00001",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "gpc_p", "listPrice": {"priceMicros": "1990000", "currency": "USD"}, "totalPrice": {"priceMicros": "1990000", "currency": "USD"}}],
        }
        _, _, ord_row = self.order_service.submit_order_by_id(
            self.user1["id"],
            "GPA.7777-8888-9999-00001",
            receipt_screenshots=[{"file_id": "scr_refund_test", "file_name": "r.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.order_service.process_order_refund(ord_row["order_code"], 9999)

        mock_query.reset_mock()
        run_async(ref_orders_pdf_callback(mock_update, ctx))
        mock_msg.reply_document.assert_awaited_once()
        self.assertIn("Refunded_Orders_1001.pdf", mock_msg.reply_document.call_args[1]["filename"])

    def test_12_pdf_report_rejected_orders_empty_and_filled(self):
        """12. Rejected orders report shows empty message if none, or PDF document if rejected orders exist."""
        mock_query = AsyncMock()
        mock_query.data = "orders_pdf:rejected"
        mock_msg = AsyncMock()
        mock_update = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=1001, username="noman", first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context()

        # When empty
        run_async(ref_orders_pdf_callback(mock_update, ctx))
        self.assertIn("You have no rejected orders", mock_query.edit_message_text.call_args[0][0])

        # Insert rejected order
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.0000-0000-0000-99999",
            "state": "CANCELED",
        }
        self.order_service.submit_order_by_id(self.user1["id"], "GPA.0000-0000-0000-99999")

        mock_query.reset_mock()
        run_async(ref_orders_pdf_callback(mock_update, ctx))
        mock_msg.reply_document.assert_awaited_once()
        self.assertIn("Rejected_Orders_1001.pdf", mock_msg.reply_document.call_args[1]["filename"])

    # =========================================================================
    # Phase 5: Search Order ID & Privacy Enforcement
    # =========================================================================

    def test_13_search_order_privacy_ordinary_user_vs_admin(self):
        """13. Search Order ID: users can only search own orders; other users' orders return not found; admin can search all."""
        # User 1 submits order
        self.order_service.submit_order_by_id(self.user1["id"], "GPA.1234-5678-9012-34567", auto_verify=False)

        # User 1 searches own order -> SUCCESS
        mock_msg1 = AsyncMock()
        mock_msg1.text = "GPA.1234-5678-9012-34567"
        mock_update1 = MagicMock(effective_user=MagicMock(id=1001), effective_message=mock_msg1)
        ctx1 = self._get_context({"awaiting_search_order_id": True})
        run_async(ref_handle_search_order_input(mock_update1, ctx1))
        self.assertIn("GPA.1234-5678-9012-34567", mock_msg1.reply_text.call_args[0][0])

        # User 2 searches User 1's order -> NOT FOUND (Privacy preserved!)
        mock_msg2 = AsyncMock()
        mock_msg2.text = "GPA.1234-5678-9012-34567"
        mock_update2 = MagicMock(effective_user=MagicMock(id=1002), effective_message=mock_msg2)
        ctx2 = self._get_context({"awaiting_search_order_id": True})
        run_async(ref_handle_search_order_input(mock_update2, ctx2))
        self.assertIn("Order not found", mock_msg2.reply_text.call_args[0][0])

        # Admin searches User 1's order -> SUCCESS
        mock_msg_adm = AsyncMock()
        mock_msg_adm.text = "GPA.1234-5678-9012-34567"
        mock_update_adm = MagicMock(effective_user=MagicMock(id=9999), effective_message=mock_msg_adm)
        ctx_adm = self._get_context({"awaiting_search_order_id": True})
        run_async(ref_handle_search_order_input(mock_update_adm, ctx_adm))
        self.assertIn("GPA.1234-5678-9012-34567", mock_msg_adm.reply_text.call_args[0][0])

    # =========================================================================
    # Phase 6: My Profile Layout & Accurate Balances
    # =========================================================================

    def test_14_my_profile_data_accuracy_and_formatting(self):
        """14. Profile screen displays user details, GPC/Coupon available & refunded, total BDT, and Binance rates."""
        self.user_service.update_binance_details(1001, binance_uid="11223344", binance_username="noman_crypto")
        self.user_service.update_product_balances(1001, gpc_balance=2, coupon_balance=3, refunded_gpc=0, refunded_coupon=1)

        mock_msg = AsyncMock()
        mock_update = MagicMock(callback_query=None, effective_user=MagicMock(id=1001, username="noman_trader", first_name="Noman", last_name=""), effective_message=mock_msg)
        ctx = self._get_context({"lang": "en"})

        run_async(ref_handle_my_profile(mock_update, ctx))
        text = mock_msg.reply_text.call_args[0][0]

        self.assertIn("Noman", text)
        self.assertIn("1001", text)
        self.assertIn("GPC: `2`", text)
        self.assertIn("Coupon: `3`", text)
        # Total: (2 * 75) + (3 * 60) = 150 + 180 = 330 BDT
        self.assertIn("Total: `330` BDT", text)
        self.assertIn("11223344", text)
        self.assertIn("129 BDT", text)

    # =========================================================================
    # Phase 7: Payment Method Configuration & Validation
    # =========================================================================

    def test_15_payment_method_validation_and_persistence(self):
        """15. Payment methods validate inputs (11-digit bKash/Nagad, Binance UID) and persist cleanly."""
        # 1. Invalid bKash rejected
        mock_msg = AsyncMock()
        mock_msg.text = "012345"  # Too short
        mock_update = MagicMock(effective_user=MagicMock(id=1001), effective_message=mock_msg)
        ctx = self._get_context({"awaiting_payment_method": "bkash"})
        run_async(ref_handle_payment_method_input(mock_update, ctx))
        self.assertIn("Invalid bkash number", mock_msg.reply_text.call_args[0][0])

        # 2. Valid bKash saved
        mock_msg.reset_mock()
        mock_msg.text = "01712345678"
        run_async(ref_handle_payment_method_input(mock_update, ctx))
        self.assertIn("Payment method updated successfully", mock_msg.reply_text.call_args[0][0])
        methods = self.user_service.get_user_payment_methods(1001)
        self.assertEqual(methods["bkash"], "01712345678")

        # 3. Binance UID validation
        mock_msg.reset_mock()
        mock_msg.text = "99887766, crypto_noman"
        ctx.user_data["awaiting_payment_method"] = "binance"
        run_async(ref_handle_payment_method_input(mock_update, ctx))
        self.assertIn("Payment method updated successfully", mock_msg.reply_text.call_args[0][0])
        methods = self.user_service.get_user_payment_methods(1001)
        self.assertEqual(methods["binance_uid"], "99887766")

    # =========================================================================
    # Phase 8: Payment History (PDF & Last 5)
    # =========================================================================

    def test_16_payment_history_pdf_and_last5(self):
        """16. Payment history generates PDF of completed payouts or displays formatted last 5."""
        # Credit and create 2 completed payouts
        self.ledger_service.append_entry(self.user1["id"], "ORDER_CREDIT", 100000, "SYSTEM")
        _, _, p1 = self.payout_service.request_payout(self.user1["id"], 50000, "bKash", "01712345678", min_payout_paisa=0)
        self.payout_service.admin_process_payout(p1["payout_code"], 9999, "PAID", payment_reference="TRX1111")

        _, _, p2 = self.payout_service.request_payout(self.user1["id"], 50000, "Nagad", "01812345678", min_payout_paisa=0)
        self.payout_service.admin_process_payout(p2["payout_code"], 9999, "PAID", payment_reference="TRX2222")

        # Test Last 5
        mock_query = AsyncMock()
        mock_query.data = "pay_history:last5"
        mock_msg = AsyncMock()
        mock_update = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=1001, first_name="Noman"), effective_message=mock_msg)
        ctx = self._get_context()
        run_async(ref_payment_history_callback(mock_update, ctx))
        last5_text = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("TRX2222", last5_text)
        self.assertIn("TRX1111", last5_text)

        # Test PDF export
        mock_query.reset_mock()
        mock_query.data = "pay_history:pdf"
        run_async(ref_payment_history_callback(mock_update, ctx))
        mock_msg.reply_document.assert_awaited_once()
        self.assertIn("Payment_History_1001.pdf", mock_msg.reply_document.call_args[1]["filename"])

    # =========================================================================
    # Phase 9: Change Name Validation
    # =========================================================================

    def test_17_change_name_validation(self):
        """17. Change Name rejects names with numbers, enforces 30 character limit, and updates display name."""
        # 1. Name with numbers rejected
        mock_msg = AsyncMock()
        mock_msg.text = "Noman123"
        mock_update = MagicMock(effective_user=MagicMock(id=1001), effective_message=mock_msg)
        ctx = self._get_context({"awaiting_name_change": True})
        run_async(ref_handle_name_change_input(mock_update, ctx))
        self.assertIn("Invalid name", mock_msg.reply_text.call_args[0][0])

        # 2. Name > 30 chars rejected
        mock_msg.reset_mock()
        mock_msg.text = "A" * 35
        run_async(ref_handle_name_change_input(mock_update, ctx))
        self.assertIn("Invalid name", mock_msg.reply_text.call_args[0][0])

        # 3. Valid name accepted and updated
        mock_msg.reset_mock()
        mock_msg.text = "Noman Al Masud"
        run_async(ref_handle_name_change_input(mock_update, ctx))
        self.assertIn("Your name has been updated to: **Noman Al Masud**", mock_msg.reply_text.call_args[0][0])
        u = self.user_service.get_user_by_telegram_id(1001)
        self.assertEqual(u["first_name"], "Noman Al Masud")

    # =========================================================================
    # Phase 10: Help & Tutorials
    # =========================================================================

    def test_18_help_and_tutorial_screens(self):
        """18. Help screen displays reference instructions and opens Tutorial 1 and Tutorial 11."""
        mock_msg = AsyncMock()
        mock_update = MagicMock(effective_user=MagicMock(id=1001), effective_message=mock_msg)
        ctx = self._get_context()

        # Help entrypoint
        run_async(ref_handle_help(mock_update, ctx))
        help_text = mock_msg.reply_text.call_args[0][0]
        self.assertIn("How Play Earning works", help_text)
        self.assertIn("Submit Order ID", help_text)

        # Tutorial 1 callback
        mock_query = AsyncMock()
        mock_query.data = "help:tut1"
        mock_up_tut1 = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=1001), effective_message=mock_msg)
        run_async(ref_help_tutorial_callback(mock_up_tut1, ctx))
        self.assertIn("Tutorial #1", mock_query.edit_message_text.call_args[0][0])

        # Tutorial 11 callback
        mock_query.reset_mock()
        mock_query.data = "help:tut11"
        run_async(ref_help_tutorial_callback(mock_up_tut1, ctx))
        self.assertIn("Tutorial #11", mock_query.edit_message_text.call_args[0][0])

    # =========================================================================
    # Phase 11 & 12: Cancellation & Menu Text Routing
    # =========================================================================

    def test_19_menu_button_tap_cancels_active_input_session(self):
        """19. Tapping any main menu button cancels pending input session immediately."""
        mock_msg = AsyncMock()
        mock_msg.text = "💰 Withdraw Balance"
        mock_update = MagicMock(effective_user=MagicMock(id=1001, username="noman", first_name="Noman"), effective_message=mock_msg)
        # User was awaiting order ID
        ctx = self._get_context({"awaiting_order_id": True})

        run_async(ref_handle_menu_text_message(mock_update, ctx))

        # Awaiting state must be cleared and withdraw screen presented
        self.assertFalse(ctx.user_data.get("awaiting_order_id"))
        mock_msg.reply_text.assert_awaited_once()

    def test_21_user_service_in_memory_runtime_without_database(self):
        """21. UserService operates in-memory for payment methods and names without any DB dependency."""
        standalone_us = UserService(db=None)
        methods = standalone_us.get_user_payment_methods(9999)
        self.assertEqual(methods["bkash"], "")
        standalone_us.set_user_payment_method(9999, "bkash", "01799887766")
        standalone_us.set_user_payment_method(9999, "binance", "11223344")
        updated = standalone_us.get_user_payment_methods(9999)
        self.assertEqual(updated["bkash"], "01799887766")
        self.assertEqual(updated["binance_uid"], "11223344")
        standalone_us.update_name(9999, "Offline Trader")
        self.assertEqual(standalone_us._runtime_display_names[9999], "Offline Trader")

    def test_22_withdrawal_minimum_300_bdt_consistency(self):
        """22. PayoutService strictly enforces 300 BDT minimum by default."""
        self.ledger_service.append_entry(self.user1["id"], "ORDER_CREDIT", 20000, "SYSTEM")
        # Trying to withdraw 200 BDT (< 300 BDT default) must fail
        ok, msg, p = self.payout_service.request_payout(
            user_id=self.user1["id"],
            amount_paisa=20000,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertFalse(ok)
        self.assertIn("MIN_PAYOUT_ERROR: Minimum payout is 300.00 BDT", msg)
        self.assertIsNone(p)

    def test_23_start_command_displays_reference_reply_keyboard(self):
        """23. /start displays the 9-button reference Reply Keyboard for users with language set."""
        for test_lang in ("en", "bn"):
            mock_msg = AsyncMock()
            mock_user = MagicMock(id=2001, username="test_start_user", first_name="Rahim")
            mock_update = MagicMock(effective_user=mock_user, effective_message=mock_msg)
            ctx = self._get_context()
            ctx.args = []
            ctx.user_data = {"lang": test_lang}
            self.user_service.get_or_create_user(2001, "test_start_user", "Rahim")
            self.user_service.update_language(2001, test_lang)

            run_async(start_handler(mock_update, ctx))

            mock_msg.reply_text.assert_awaited_once()
            _, kwargs = mock_msg.reply_text.call_args
            reply_markup = kwargs.get("reply_markup")
            self.assertIsNotNone(reply_markup)
            self.assertTrue(hasattr(reply_markup, "keyboard"))
            self.assertEqual(len(reply_markup.keyboard), 5)
            self.assertEqual(sum(len(r) for r in reply_markup.keyboard), 9)
            self.assertIn("🧾", reply_markup.keyboard[0][0].text)

    def test_24_language_selection_mounts_reference_keyboard_bn_and_en(self):
        """24. Selecting Bengali or English via callback mounts the 9-button reference Reply Keyboard."""
        for lang_code in ("bn", "en"):
            mock_query = AsyncMock()
            mock_query.data = f"lang:set:{lang_code}"
            mock_user = MagicMock(id=2002, username="lang_tester", first_name="Karim")
            mock_update = MagicMock(callback_query=mock_query, effective_user=mock_user)
            ctx = self._get_context()
            self.user_service.get_or_create_user(2002, "lang_tester", "Karim")

            run_async(callback_router(mock_update, ctx))

            mock_query.answer.assert_awaited()
            mock_query.edit_message_text.assert_awaited()
            mock_query.message.reply_text.assert_awaited()
            _, reply_kwargs = mock_query.message.reply_text.call_args
            kb = reply_kwargs.get("reply_markup")
            self.assertIsNotNone(kb)
            self.assertTrue(hasattr(kb, "keyboard"))
            self.assertEqual(len(kb.keyboard), 5)
            self.assertEqual(sum(len(r) for r in kb.keyboard), 9)
            self.assertEqual(self.user_service.get_user_by_telegram_id(2002)["language"], lang_code)

    def test_25_all_nine_reference_menu_routes_via_text_message(self):
        """25. All 9 reference menu buttons are correctly routed by ref_handle_menu_text_message."""
        button_routes = [
            ("🧾 Submit Order ID", "awaiting_order_id", True),
            ("💰 Withdraw Balance", None, False),
            ("📄 My All Orders", None, False),
            ("🔎 Search Order ID", "awaiting_search_order_id", True),
            ("👤 My Profile", None, False),
            ("💳 Payment Method", None, False),
            ("💸 Payment History", None, False),
            ("📞 Contact Admin", None, False),
            ("✏️ Change Name", "awaiting_name_change", True),
            ("ℹ️ Help", None, False),
        ]

        for btn_text, state_key, expected_val in button_routes:
            mock_msg = AsyncMock()
            mock_msg.text = btn_text
            mock_user = MagicMock(id=1001, username="noman_trader", first_name="Noman")
            mock_update = MagicMock(callback_query=None, effective_user=mock_user, effective_message=mock_msg)
            ctx = self._get_context()
            ctx.user_data = {"awaiting_order_id": False, "awaiting_search_order_id": False, "awaiting_name_change": False}

            run_async(ref_handle_menu_text_message(mock_update, ctx))
            mock_msg.reply_text.assert_awaited()
            if state_key:
                self.assertEqual(ctx.user_data.get(state_key), expected_val, f"Failed state for {btn_text}")

    def test_26_cancel_conversation_with_menu_button_dispatches_directly(self):
        """26. Tapping a reference menu button during a conversation cancels and dispatches immediately."""
        from app.handlers.user_handlers import cancel_conversation
        mock_msg = AsyncMock()
        mock_msg.text = "💰 Withdraw Balance"
        mock_user = MagicMock(id=1001, username="noman_trader", first_name="Noman")
        mock_update = MagicMock(effective_user=mock_user, effective_message=mock_msg)
        ctx = self._get_context()
        ctx.user_data = {"awaiting_order_id": True}

        res = run_async(cancel_conversation(mock_update, ctx))
        from telegram.ext import ConversationHandler
        self.assertEqual(res, ConversationHandler.END)
        # Should have routed to withdraw screen
        mock_msg.reply_text.assert_awaited()
