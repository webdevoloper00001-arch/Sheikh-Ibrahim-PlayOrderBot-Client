import unittest
import asyncio
from unittest.mock import MagicMock, AsyncMock
from app.services.user_service import UserService
from app.services.payout_service import PayoutService
from app.services.order_service import OrderService
from app.services.ledger_service import LedgerService
from app.handlers.user_handlers import ref_payment_history_callback
from app.handlers.keyboards import get_payment_history_keyboard, get_payment_history_pagination_keyboard


class TestPaymentHistoryFix(unittest.TestCase):
    def setUp(self):
        # Isolate in-memory runtime caches
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        UserService._runtime_payment_methods.clear()
        UserService._runtime_display_names.clear()
        PayoutService._runtime_payouts.clear()

        self.us = UserService()
        self.ls = LedgerService()
        self.ps = PayoutService(ledger_service=self.ls)

        # Create test users
        self.user_a = self.us.get_or_create_user(telegram_id=111111, username="alice", first_name="Alice")
        self.user_b = self.us.get_or_create_user(telegram_id=222222, username="bob", first_name="Bob")

    def test_01_new_withdrawal_requested_appears_immediately_in_last5(self):
        """Verify that a brand-new withdrawal with status 'REQUESTED' appears immediately in Last 5 Payments."""
        payout_dict = {
            "id": 1,
            "payout_code": "PAY-20260101-0001",
            "user_id": self.user_a["id"],
            "amount_minor": 100000,  # 1000.00 BDT
            "payment_method": "bKash",
            "recipient_wallet": "01711111111",
            "status": "REQUESTED",
            "created_at": "2026-01-01 10:00:00",
            "payment_reference": None,
            "reviewed_by": None,
            "reviewed_at": None,
        }
        PayoutService._runtime_payouts.append(payout_dict)

        # Mock callback query for 'pay_history:last5'
        update = MagicMock()
        update.effective_user.id = 111111
        update.effective_user.username = "alice"
        update.effective_user.first_name = "Alice"
        update.callback_query = MagicMock()
        update.callback_query.data = "pay_history:last5"
        update.callback_query.answer = AsyncMock()
        update.callback_query.edit_message_text = AsyncMock()

        context = MagicMock()
        context.bot_data = {
            "user_service": self.us,
            "payout_service": self.ps,
        }
        context.user_data = {"lang": "en"}

        asyncio.run(ref_payment_history_callback(update, context))

        update.callback_query.edit_message_text.assert_called_once()
        sent_text = update.callback_query.edit_message_text.call_args[0][0]

        # Assert withdrawal details are rendered
        self.assertIn("1000.00 BDT", sent_text)
        self.assertIn("via bKash", sent_text)
        self.assertIn("Requested", sent_text)
        self.assertIn("⏳", sent_text)

    def test_02_new_withdrawal_appears_in_all_payment_history(self):
        """Verify that a newly requested withdrawal appears in All Payment History."""
        payout_dict = {
            "id": 2,
            "payout_code": "PAY-20260101-0002",
            "user_id": self.user_a["id"],
            "amount_minor": 75000,  # 750.00 BDT
            "payment_method": "Nagad",
            "recipient_wallet": "01822222222",
            "status": "REQUESTED",
            "created_at": "2026-01-01 12:00:00",
            "payment_reference": None,
            "reviewed_by": None,
            "reviewed_at": None,
        }
        PayoutService._runtime_payouts.append(payout_dict)

        # Mock callback query for 'pay_history:all:0'
        update = MagicMock()
        update.effective_user.id = 111111
        update.effective_user.username = "alice"
        update.effective_user.first_name = "Alice"
        update.callback_query = MagicMock()
        update.callback_query.data = "pay_history:all:0"
        update.callback_query.answer = AsyncMock()
        update.callback_query.edit_message_text = AsyncMock()

        context = MagicMock()
        context.bot_data = {
            "user_service": self.us,
            "payout_service": self.ps,
        }
        context.user_data = {"lang": "en"}

        asyncio.run(ref_payment_history_callback(update, context))

        update.callback_query.edit_message_text.assert_called_once()
        sent_text = update.callback_query.edit_message_text.call_args[0][0]

        self.assertIn("750.00 BDT", sent_text)
        self.assertIn("via Nagad", sent_text)
        self.assertIn("Requested", sent_text)
        self.assertIn("⏳", sent_text)
        self.assertIn(payout_dict["payout_code"], sent_text)

    def test_03_multiple_withdrawals_sorted_newest_first(self):
        """Verify that multiple payouts are returned sorted newest first (descending)."""
        p1 = {
            "id": 1,
            "payout_code": "P1",
            "user_id": self.user_a["id"],
            "amount_minor": 10000,
            "payment_method": "bKash",
            "status": "REQUESTED",
            "created_at": "2026-01-01 10:00:00",
        }
        p2 = {
            "id": 2,
            "payout_code": "P2",
            "user_id": self.user_a["id"],
            "amount_minor": 20000,
            "payment_method": "bKash",
            "status": "APPROVED",
            "created_at": "2026-01-02 10:00:00",
        }
        p3 = {
            "id": 3,
            "payout_code": "P3",
            "user_id": self.user_a["id"],
            "amount_minor": 30000,
            "payment_method": "bKash",
            "status": "PAID",
            "created_at": "2026-01-03 10:00:00",
        }
        PayoutService._runtime_payouts.extend([p1, p2, p3])

        latest = self.ps.list_user_payouts(self.user_a["id"], limit=5)
        self.assertEqual(len(latest), 3)
        self.assertEqual(latest[0]["amount_minor"], 30000)
        self.assertEqual(latest[1]["amount_minor"], 20000)
        self.assertEqual(latest[2]["amount_minor"], 10000)

    def test_04_older_records_accessible_via_pagination(self):
        """Verify that records beyond PAGE_SIZE (5) are accessible on page 1."""
        for i in range(7):
            PayoutService._runtime_payouts.append({
                "id": i + 1,
                "payout_code": f"P-{i+1}",
                "user_id": self.user_a["id"],
                "amount_minor": (i + 1) * 10000,
                "payment_method": "bKash",
                "status": "REQUESTED",
                "created_at": f"2026-01-0{i+1} 10:00:00",
            })

        # Check page 0
        update_p0 = MagicMock()
        update_p0.effective_user.id = 111111
        update_p0.effective_user.username = "alice"
        update_p0.effective_user.first_name = "Alice"
        update_p0.callback_query = MagicMock()
        update_p0.callback_query.data = "pay_history:all:0"
        update_p0.callback_query.answer = AsyncMock()
        update_p0.callback_query.edit_message_text = AsyncMock()

        context = MagicMock()
        context.bot_data = {"user_service": self.us, "payout_service": self.ps}
        context.user_data = {"lang": "en"}

        asyncio.run(ref_payment_history_callback(update_p0, context))

        text_p0 = update_p0.callback_query.edit_message_text.call_args[0][0]
        # Page 0 shows top 5 (700.00, 600.00, 500.00, 400.00, 300.00)
        self.assertIn("700.00 BDT", text_p0)
        self.assertIn("300.00 BDT", text_p0)
        self.assertNotIn("200.00 BDT", text_p0)
        self.assertNotIn("100.00 BDT", text_p0)

        # Check page 1
        update_p1 = MagicMock()
        update_p1.effective_user.id = 111111
        update_p1.effective_user.username = "alice"
        update_p1.effective_user.first_name = "Alice"
        update_p1.callback_query = MagicMock()
        update_p1.callback_query.data = "pay_history:all:1"
        update_p1.callback_query.answer = AsyncMock()
        update_p1.callback_query.edit_message_text = AsyncMock()

        asyncio.run(ref_payment_history_callback(update_p1, context))

        text_p1 = update_p1.callback_query.edit_message_text.call_args[0][0]
        # Page 1 shows remaining 2 (200.00, 100.00)
        self.assertIn("200.00 BDT", text_p1)
        self.assertIn("100.00 BDT", text_p1)
        self.assertNotIn("700.00 BDT", text_p1)

    def test_05_all_statuses_display_with_correct_icons_and_labels(self):
        """Verify that all lifecycle statuses render correctly with icons."""
        statuses = ["REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PAID", "REJECTED", "CANCELLED"]
        expected_icons = {
            "REQUESTED": "⏳",
            "UNDER_REVIEW": "🔎",
            "APPROVED": "🔄",
            "PROCESSING": "🔄",
            "PAID": "✅",
            "REJECTED": "❌",
            "CANCELLED": "🚫",
        }

        for idx, st in enumerate(statuses):
            PayoutService._runtime_payouts.clear()
            p = {
                "id": idx + 1,
                "payout_code": f"P-{idx+1}",
                "user_id": self.user_a["id"],
                "amount_minor": 50000,
                "payment_method": "bKash",
                "status": st,
                "created_at": "2026-01-01 10:00:00",
            }
            PayoutService._runtime_payouts.append(p)

            update = MagicMock()
            update.effective_user.id = 111111
            update.effective_user.username = "alice"
            update.effective_user.first_name = "Alice"
            update.callback_query = MagicMock()
            update.callback_query.data = "pay_history:last5"
            update.callback_query.answer = AsyncMock()
            update.callback_query.edit_message_text = AsyncMock()

            context = MagicMock()
            context.bot_data = {"user_service": self.us, "payout_service": self.ps}
            context.user_data = {"lang": "en"}

            asyncio.run(ref_payment_history_callback(update, context))

            text = update.callback_query.edit_message_text.call_args[0][0]
            self.assertIn(expected_icons[st], text)

    def test_06_strict_user_isolation_no_leakage(self):
        """Verify that User A cannot see User B's withdrawals under any circumstances."""
        p_alice = {
            "id": 1,
            "payout_code": "P-ALICE",
            "user_id": self.user_a["id"],
            "amount_minor": 10000,
            "payment_method": "bKash",
            "status": "REQUESTED",
            "created_at": "2026-01-01 10:00:00",
        }
        p_bob = {
            "id": 2,
            "payout_code": "P-BOB",
            "user_id": self.user_b["id"],
            "amount_minor": 99900,
            "payment_method": "Nagad",
            "status": "REQUESTED",
            "created_at": "2026-01-01 10:00:00",
        }
        PayoutService._runtime_payouts.extend([p_alice, p_bob])

        # Query Alice
        alice_payouts = self.ps.list_user_payouts(self.user_a["id"])
        self.assertEqual(len(alice_payouts), 1)
        self.assertEqual(alice_payouts[0]["amount_minor"], 10000)

        # Query Bob
        bob_payouts = self.ps.list_user_payouts(self.user_b["id"])
        self.assertEqual(len(bob_payouts), 1)
        self.assertEqual(bob_payouts[0]["amount_minor"], 99900)

        # Ensure Bob's payout is never in Alice's results
        alice_ids = [p["id"] for p in alice_payouts]
        self.assertNotIn(p_bob["id"], alice_ids)

    def test_07_keyboard_navigation_integrity(self):
        """Verify keyboards produce valid buttons and callbacks."""
        kb = get_payment_history_keyboard(lang="en")
        btn_data = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn("pay_history:last5", btn_data)
        self.assertIn("pay_history:all:0", btn_data)
        self.assertIn("pay_history:pdf", btn_data)

        nav_kb = get_payment_history_pagination_keyboard(page=0, total_pages=3, lang="en")
        nav_data = [btn.callback_data for row in nav_kb.inline_keyboard for btn in row]
        self.assertIn("pay_history:all:1", nav_data)
        self.assertIn("pay_history:menu", nav_data)


if __name__ == "__main__":
    unittest.main()
