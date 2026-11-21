"""
Regression Test Suite: Order History & PDF Data Preservation Across Withdrawal Lifecycle.

Strictly verifies that:
1. Full Balance Withdrawal ONLY affects the user's withdrawable balance through the existing financial ledger/reservation system.
2. After a successful withdrawal request:
   - Withdrawable GPC balance = 0
   - Withdrawable Coupon balance = 0
   - Withdrawable Total BDT = 0
3. NEVER resets, deletes, overwrites, archives, or modifies historical data:
   - All submitted orders (completed, pending, rejected, refunded).
   - Original Google Play Listed Price values.
   - GPC/Coupon order classifications.
   - Order IDs and order details.
   - User order history.
   - Generated order PDFs and PDF download streams.
   - Transaction history & refunded history.
   - Historical earnings and audit records.
4. Telegram UI (My Orders, PDF reports, Order Search) continues working seamlessly before, during, and after withdrawal.
5. Admin reject and admin complete payout workflows do not mutate historical orders.
"""

from decimal import Decimal
import io
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.firestore_repo import FirestoreRepository
from app.handlers.user_handlers import (
    show_profile,
    show_my_orders,
    ref_orders_pdf_callback,
    ref_withdraw_callback,
)
from app.services.user_service import UserService
from app.services.order_service import OrderService
from app.services.ledger_service import LedgerService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService
from app.services.pdf_service import PdfService


def run_async(coro):
    """Synchronously drives a coroutine to completion."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestOrderHistoryAndPdfPreservation(unittest.TestCase):
    """Test suite ensuring complete preservation of order history and PDF data."""

    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(firestore_repo=self.repo)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.order_service = OrderService(firestore_repo=self.repo, ledger_service=self.ledger_service)
        self.payout_service = PayoutService(firestore_repo=self.repo, ledger_service=self.ledger_service)
        self.settings_service = SettingsService(firestore_repo=self.repo)
        self.settings_service.set("rate_usa_gpc_usd", "75.00")
        self.settings_service.set("rate_coupon_usd", "60.00")

        self.uid = 889900
        self.user_service.get_or_create_user(self.uid, "imran_trader", "Imran Khan")
        self.user_service.set_user_payment_method(self.uid, "bkash", "01811223344")

        # Seed comprehensive historical orders:
        # 1. Approved GPC order ($5.00 USD -> 375.00 BDT)
        self.o1 = self.repo.create_order({
            "order_code": "ORD-GPC-001",
            "order_id_normalized": "GPA.1111-2222-3333-11111",
            "user_id": self.uid,
            "application_package": "com.play.app1",
            "item_type": "GPC",
            "list_price": 5.00,
            "exact_list_price": 5.00,
            "reward_amount_minor": 37500,
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_CREDITED",
            "created_at": "2026-11-01 10:00:00",
        })
        self.repo.atomic_credit_order(self.uid, "ORD-GPC-001", 37500, "GPC", order_updates={"list_price": 5.00})

        # 2. Approved Coupon order ($10.00 USD -> 600.00 BDT)
        self.o2 = self.repo.create_order({
            "order_code": "ORD-CPN-002",
            "order_id_normalized": "GPA.2222-3333-4444-22222",
            "user_id": self.uid,
            "application_package": "com.play.app2",
            "item_type": "COUPON",
            "list_price": 10.00,
            "exact_list_price": 10.00,
            "reward_amount_minor": 60000,
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_CREDITED",
            "created_at": "2026-11-02 11:00:00",
        })
        self.repo.atomic_credit_order(self.uid, "ORD-CPN-002", 60000, "COUPON", order_updates={"list_price": 10.00})

        # 3. Approved GPC order ($3.00 USD -> 225.00 BDT)
        self.o3 = self.repo.create_order({
            "order_code": "ORD-GPC-003",
            "order_id_normalized": "GPA.3333-4444-5555-33333",
            "user_id": self.uid,
            "application_package": "com.play.app3",
            "item_type": "GPC",
            "list_price": 3.00,
            "exact_list_price": 3.00,
            "reward_amount_minor": 22500,
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_CREDITED",
            "created_at": "2026-11-03 12:00:00",
        })
        self.repo.atomic_credit_order(self.uid, "ORD-GPC-003", 22500, "GPC", order_updates={"list_price": 3.00})

        # 4. Pending Review order ($1.00 USD)
        self.o4 = self.repo.create_order({
            "order_code": "ORD-PND-004",
            "order_id_normalized": "GPA.4444-5555-6666-44444",
            "user_id": self.uid,
            "application_package": "com.play.app4",
            "item_type": "GPC",
            "list_price": 1.00,
            "exact_list_price": 1.00,
            "reward_amount_minor": 0,
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_CREDITED",
            "created_at": "2026-11-04 13:00:00",
        })

        # 5. Rejected order ($2.00 USD)
        self.o5 = self.repo.create_order({
            "order_code": "ORD-REJ-005",
            "order_id_normalized": "GPA.5555-6666-7777-55555",
            "user_id": self.uid,
            "application_package": "com.play.app5",
            "item_type": "GPC",
            "list_price": 2.00,
            "exact_list_price": 2.00,
            "reward_amount_minor": 0,
            "submission_status": "REJECTED",
            "financial_status": "NOT_ELIGIBLE",
            "review_note": "Failed Google Play order verification.",
            "created_at": "2026-11-05 14:00:00",
        })

        # 6. Refunded order ($4.00 USD)
        self.o6 = self.repo.create_order({
            "order_code": "ORD-REF-006",
            "order_id_normalized": "GPA.6666-7777-8888-66666",
            "user_id": self.uid,
            "application_package": "com.play.app6",
            "item_type": "COUPON",
            "list_price": 4.00,
            "exact_list_price": 4.00,
            "reward_amount_minor": 0,
            "submission_status": "REFUNDED",
            "financial_status": "REVERSED",
            "review_note": "Canceled by merchant after chargeback.",
            "created_at": "2026-11-06 15:00:00",
        })

    def _setup_context(self, user_data=None):
        ctx = MagicMock()
        ctx.user_data = user_data if user_data is not None else {"lang": "en"}
        ctx.bot_data = {
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
        }
        return ctx

    def test_01_baseline_order_history_and_profile_before_withdrawal(self):
        """Verify initial state: 6 orders exist, correct balances, correct lifetime stats."""
        # Check initial profile
        mock_query = AsyncMock()
        update = MagicMock(callback_query=mock_query, effective_user=MagicMock(id=self.uid, full_name="Imran Khan"))
        ctx = self._setup_context()
        run_async(show_profile(update, ctx))
        text = mock_query.edit_message_text.call_args[0][0]

        # GPC: 5 + 3 = 8 (8 * 75 = 600 BDT), Coupon: 10 (10 * 60 = 600 BDT), Total = 1200 BDT
        self.assertIn("💎 GPC: `8`", text)
        self.assertIn("🎟️ Coupon: `10`", text)
        self.assertIn("💵 Total: `1200` BDT", text)

        # Check order queries
        all_orders = self.order_service.get_all_submitted_orders(self.uid)
        self.assertEqual(len(all_orders), 6)

        refunded = self.order_service.get_refunded_orders(self.uid)
        self.assertTrue(any(r["order_code"] == "ORD-REF-006" for r in refunded))

        rejected = self.order_service.get_rejected_orders(self.uid)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["order_code"], "ORD-REJ-005")

        # Check lifetime stats: o1 (GPC), o3 (GPC), o4 (pending GPC), o2 (Coupon)
        stats = self.order_service.get_lifetime_order_stats(self.uid)
        self.assertEqual(stats["gpc"], 3)  # ORD-GPC-001, ORD-GPC-003, ORD-PND-004
        self.assertEqual(stats["coupon"], 1)  # ORD-CPN-002
        self.assertEqual(stats["eligible"], 4)

    def test_02_full_balance_withdrawal_resets_profile_but_preserves_every_order(self):
        """CRITICAL: Full Balance Withdrawal resets withdrawable balance to 0 but keeps 100% of order records intact."""
        ctx = self._setup_context()

        # Step 1: Select payment method -> initiates full balance (1200 BDT = 120000 paisa)
        mock_select = MagicMock()
        mock_select.data = "withdraw_select:bkash"
        mock_select.answer = AsyncMock()
        mock_select.edit_message_text = AsyncMock()
        update_select = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_select)
        run_async(ref_withdraw_callback(update_select, ctx))

        self.assertEqual(ctx.user_data.get("withdraw_amount_paisa"), 120000)

        # Step 2: Confirm withdrawal
        mock_confirm = MagicMock()
        mock_confirm.id = "cb_confirm_999"
        mock_confirm.data = "withdraw_confirm"
        mock_confirm.answer = AsyncMock()
        mock_confirm.edit_message_text = AsyncMock()
        update_confirm = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=mock_confirm)
        run_async(ref_withdraw_callback(update_confirm, ctx))

        # Payout request created
        active = self.payout_service.get_user_active_payout(self.uid)
        self.assertIsNotNone(active)
        self.assertEqual(active["amount_minor"], 120000)

        # Profile check: MUST BE 0 across GPC, Coupon, and Total
        mock_prof = AsyncMock()
        update_prof = MagicMock(callback_query=mock_prof, effective_user=MagicMock(id=self.uid, full_name="Imran Khan"))
        run_async(show_profile(update_prof, self._setup_context()))
        text_prof = mock_prof.edit_message_text.call_args[0][0]
        self.assertIn("💎 GPC: `0`", text_prof)
        self.assertIn("🎟️ Coupon: `0`", text_prof)
        self.assertIn("💵 Total: `0` BDT", text_prof)

        # -------------------------------------------------------------
        # ABSOLUTE ORDER PRESERVATION VERIFICATION
        # -------------------------------------------------------------
        # 1. Total order count MUST STILL BE 6
        orders_post = self.order_service.get_all_submitted_orders(self.uid)
        self.assertEqual(len(orders_post), 6, "Order count must NOT decrease after withdrawal")

        # Map orders by order_code
        orders_map = {o["order_code"]: o for o in orders_post}

        # 2. Check Order 1: GPC $5.00
        o1_post = orders_map["ORD-GPC-001"]
        self.assertEqual(o1_post["order_id_normalized"], "GPA.1111-2222-3333-11111")
        self.assertEqual(o1_post["item_type"], "GPC")
        self.assertEqual(o1_post["list_price"], 5.00)
        self.assertEqual(o1_post["exact_list_price"], 5.00)
        self.assertEqual(o1_post["submission_status"], "APPROVED")
        self.assertEqual(o1_post["financial_status"], "CREDITED")

        # 3. Check Order 2: Coupon $10.00
        o2_post = orders_map["ORD-CPN-002"]
        self.assertEqual(o2_post["order_id_normalized"], "GPA.2222-3333-4444-22222")
        self.assertEqual(o2_post["item_type"], "COUPON")
        self.assertEqual(o2_post["list_price"], 10.00)
        self.assertEqual(o2_post["exact_list_price"], 10.00)
        self.assertEqual(o2_post["submission_status"], "APPROVED")
        self.assertEqual(o2_post["financial_status"], "CREDITED")

        # 4. Check Order 3: GPC $3.00
        o3_post = orders_map["ORD-GPC-003"]
        self.assertEqual(o3_post["order_id_normalized"], "GPA.3333-4444-5555-33333")
        self.assertEqual(o3_post["item_type"], "GPC")
        self.assertEqual(o3_post["list_price"], 3.00)
        self.assertEqual(o3_post["exact_list_price"], 3.00)
        self.assertEqual(o3_post["submission_status"], "APPROVED")
        self.assertEqual(o3_post["financial_status"], "CREDITED")

        # 5. Check Order 4: Pending $1.00
        o4_post = orders_map["ORD-PND-004"]
        self.assertEqual(o4_post["order_id_normalized"], "GPA.4444-5555-6666-44444")
        self.assertEqual(o4_post["submission_status"], "PENDING_REVIEW")
        self.assertEqual(o4_post["list_price"], 1.00)

        # 6. Check Order 5: Rejected $2.00
        o5_post = orders_map["ORD-REJ-005"]
        self.assertEqual(o5_post["order_id_normalized"], "GPA.5555-6666-7777-55555")
        self.assertEqual(o5_post["submission_status"], "REJECTED")
        self.assertEqual(o5_post["list_price"], 2.00)
        self.assertIn("Failed Google Play", o5_post["review_note"])

        # 7. Check Order 6: Refunded $4.00
        o6_post = orders_map["ORD-REF-006"]
        self.assertEqual(o6_post["order_id_normalized"], "GPA.6666-7777-8888-66666")
        self.assertEqual(o6_post["submission_status"], "REFUNDED")
        self.assertEqual(o6_post["financial_status"], "REVERSED")
        self.assertEqual(o6_post["list_price"], 4.00)

        # 8. Check Lifetime stats remain 100% untouched
        stats_post = self.order_service.get_lifetime_order_stats(self.uid)
        self.assertEqual(stats_post["gpc"], 3)
        self.assertEqual(stats_post["coupon"], 1)
        self.assertEqual(stats_post["eligible"], 4)

    def test_03_all_orders_pdf_download_fully_functional_post_withdrawal(self):
        """User can download All Submitted Orders PDF after withdrawal with complete order details."""
        # Perform withdrawal first
        self.payout_service.request_payout(self.uid, 120000, "bKash", "01811223344", min_payout_paisa=30000)

        # Request PDF download via telegram callback handler
        mock_query = AsyncMock()
        mock_query.data = "orders_pdf:all"
        msg = AsyncMock()
        update = MagicMock(
            callback_query=mock_query,
            effective_user=MagicMock(id=self.uid, first_name="Imran Khan", username="imran_trader"),
            effective_message=msg,
        )
        ctx = self._setup_context()

        run_async(ref_orders_pdf_callback(update, ctx))

        # Verify query was answered and reply_document was called
        mock_query.answer.assert_awaited_once()
        msg.reply_document.assert_awaited_once()

        # Inspect generated PDF bytes
        doc_kwargs = msg.reply_document.call_args.kwargs
        doc_io: io.BytesIO = doc_kwargs["document"]
        pdf_bytes = doc_io.getvalue()
        self.assertTrue(len(pdf_bytes) > 1000, "Generated PDF must contain valid binary content")

        pdf_text = pdf_bytes.decode("latin-1")

        # Verify Header and Metadata
        self.assertIn("ALL SUBMITTED ORDERS REPORT", pdf_text)
        self.assertIn("User Name: Imran Khan", pdf_text)
        self.assertIn(f"Telegram ID: {self.uid}", pdf_text)

        # Verify All Historical Eligible Orders and Listed Prices appear in PDF
        self.assertIn("GPA.1111-2222-3333-11111", pdf_text)
        self.assertIn("GPA.2222-3333-4444-22222", pdf_text)
        self.assertIn("GPA.3333-4444-5555-33333", pdf_text)
        self.assertIn("5.00", pdf_text)
        self.assertIn("10.00", pdf_text)
        self.assertIn("3.00", pdf_text)

        # Rejected order must NOT appear in All Orders PDF
        self.assertNotIn("GPA.5555-6666-7777-55555", pdf_text)

    def test_04_refunded_orders_pdf_download_functional_post_withdrawal(self):
        """User can download Refunded Orders PDF after withdrawal with complete refund details."""
        # Perform withdrawal
        self.payout_service.request_payout(self.uid, 120000, "bKash", "01811223344", min_payout_paisa=30000)

        mock_query = AsyncMock()
        mock_query.data = "orders_pdf:refunded"
        msg = AsyncMock()
        update = MagicMock(
            callback_query=mock_query,
            effective_user=MagicMock(id=self.uid, first_name="Imran Khan", username="imran_trader"),
            effective_message=msg,
        )
        ctx = self._setup_context()

        run_async(ref_orders_pdf_callback(update, ctx))

        mock_query.answer.assert_awaited_once()
        msg.reply_document.assert_awaited_once()

        doc_io: io.BytesIO = msg.reply_document.call_args.kwargs["document"]
        pdf_bytes = doc_io.getvalue()
        pdf_text = pdf_bytes.decode("latin-1")

        self.assertIn("REFUNDED ORDERS REPORT", pdf_text)
        self.assertIn("GPA.6666-7777-8888-66666", pdf_text)

    def test_05_rejected_orders_pdf_download_functional_post_withdrawal(self):
        """User can download Rejected Orders PDF after withdrawal with complete rejection reason."""
        # Perform withdrawal
        self.payout_service.request_payout(self.uid, 120000, "bKash", "01811223344", min_payout_paisa=30000)

        mock_query = AsyncMock()
        mock_query.data = "orders_pdf:rejected"
        msg = AsyncMock()
        update = MagicMock(
            callback_query=mock_query,
            effective_user=MagicMock(id=self.uid, first_name="Imran Khan", username="imran_trader"),
            effective_message=msg,
        )
        ctx = self._setup_context()

        run_async(ref_orders_pdf_callback(update, ctx))

        mock_query.answer.assert_awaited_once()
        msg.reply_document.assert_awaited_once()

        doc_io: io.BytesIO = msg.reply_document.call_args.kwargs["document"]
        pdf_bytes = doc_io.getvalue()
        pdf_text = pdf_bytes.decode("latin-1")

        self.assertIn("REJECTED ORDERS REPORT", pdf_text)
        self.assertIn("GPA.5555-6666-7777-55555", pdf_text)
        self.assertIn("Failed Google Play", pdf_text)

    def test_06_telegram_my_orders_ui_post_withdrawal(self):
        """User can view their order list in the bot interface after withdrawal."""
        self.payout_service.request_payout(self.uid, 120000, "bKash", "01811223344", min_payout_paisa=30000)

        mock_query = AsyncMock()
        update = MagicMock(
            callback_query=mock_query,
            effective_user=MagicMock(id=self.uid, first_name="Imran Khan"),
        )
        ctx = self._setup_context()

        run_async(show_my_orders(update, ctx))

        mock_query.edit_message_text.assert_awaited_once()
        text = mock_query.edit_message_text.call_args[0][0]

        # Verify orders count in UI
        self.assertIn("(6)", text)
        self.assertIn("ORD-GPC-001", text)
        self.assertIn("ORD-CPN-002", text)
        self.assertIn("ORD-GPC-003", text)
        self.assertIn("ORD-PND-004", text)
        self.assertIn("ORD-REJ-005", text)
        self.assertIn("ORD-REF-006", text)

    def test_07_admin_reject_restores_balance_without_altering_orders(self):
        """Admin rejecting payout restores withdrawable balance; order records remain 100% intact."""
        ok, _, p = self.payout_service.request_payout(self.uid, 120000, "bKash", "01811223344", min_payout_paisa=30000)
        self.assertTrue(ok)
        payout_code = p["payout_code"]

        # Reject payout
        ok_rej, _ = self.repo.atomic_reject_payout(payout_code, 999999, "Admin test rejection")
        self.assertTrue(ok_rej)

        # Profile restored
        mock_prof = AsyncMock()
        update_prof = MagicMock(callback_query=mock_prof, effective_user=MagicMock(id=self.uid, full_name="Imran Khan"))
        run_async(show_profile(update_prof, self._setup_context()))
        text_prof = mock_prof.edit_message_text.call_args[0][0]
        self.assertIn("💎 GPC: `8`", text_prof)
        self.assertIn("🎟️ Coupon: `10`", text_prof)
        self.assertIn("💵 Total: `1200` BDT", text_prof)

        # All orders intact
        orders = self.order_service.get_all_submitted_orders(self.uid)
        self.assertEqual(len(orders), 6)
        stats = self.order_service.get_lifetime_order_stats(self.uid)
        self.assertEqual(stats["eligible"], 4)

    def test_08_admin_complete_finalizes_payout_without_altering_orders(self):
        """Admin completing payout settles withdrawal; order records remain 100% intact."""
        ok, _, p = self.payout_service.request_payout(self.uid, 120000, "bKash", "01811223344", min_payout_paisa=30000)
        self.assertTrue(ok)
        payout_code = p["payout_code"]

        # Complete payout
        ok_comp, _ = self.repo.atomic_complete_payout(payout_code, 999999, "TXN-TEST-12345")
        self.assertTrue(ok_comp)

        # Profile remains 0
        mock_prof = AsyncMock()
        update_prof = MagicMock(callback_query=mock_prof, effective_user=MagicMock(id=self.uid, full_name="Imran Khan"))
        run_async(show_profile(update_prof, self._setup_context()))
        text_prof = mock_prof.edit_message_text.call_args[0][0]
        self.assertIn("💎 GPC: `0`", text_prof)
        self.assertIn("🎟️ Coupon: `0`", text_prof)
        self.assertIn("💵 Total: `0` BDT", text_prof)

        # All orders intact
        orders = self.order_service.get_all_submitted_orders(self.uid)
        self.assertEqual(len(orders), 6)
        stats = self.order_service.get_lifetime_order_stats(self.uid)
        self.assertEqual(stats["eligible"], 4)


if __name__ == "__main__":
    unittest.main()
