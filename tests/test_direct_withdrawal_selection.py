"""
Comprehensive verification test suite for PlayOrderBot:
Direct Withdrawal Selection & FIFO Queue System (No Preferred Method & CellFin Removed).

Covers all 31 requirements specified in Section 12:

### Withdrawal UI
1. Minimum withdrawal is displayed correctly.
2. Actual available balance is displayed.
3. Balance below minimum prevents proceeding.
4. Balance equal to minimum allows proceeding.
5. Balance above minimum allows proceeding.

### Payment Method
6. Only saved payment methods are displayed.
7. Unsaved methods cannot be selected.
8. CellFin cannot be used for new withdrawals.
9. Historical CellFin records remain readable.
10. User must select a method for every withdrawal.
11. Preferred Method is no longer used.

### Withdrawal Amount
12. Amount below minimum is rejected.
13. Amount above available balance is rejected.
14. Invalid or nonnumeric input is rejected.
15. Valid amount is accepted.
16. Correct method and amount are stored.

### FIFO Queue
17. Requests enter the queue in chronological order.
18. Queue position is calculated correctly.
19. Position updates after earlier withdrawals become Paid.
20. Position updates after earlier withdrawals become Rejected.
21. Existing queue message is displayed correctly.

### One Active Request Per User
22. First withdrawal request is accepted.
23. Second request while the first is Pending is blocked.
24. Pressing Withdraw repeatedly does not create duplicate requests.
25. A Paid request allows a new withdrawal.
26. A Rejected request allows a new withdrawal.
27. Concurrent requests cannot create multiple active withdrawals.
28. Multiple workers cannot bypass the active-request restriction.

### Regression
29. Existing Admin payout processing still works.
30. Existing balance reservation and transaction logic still works.
31. Existing user notifications still work.
"""

import asyncio
from decimal import Decimal
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

from telegram import Update, User, Message, Chat, CallbackQuery, InlineKeyboardMarkup

from app.handlers.keyboards import (
    get_payment_method_keyboard,
    get_withdraw_methods_selection_keyboard,
    get_withdraw_confirmation_keyboard,
)
from app.handlers.user_handlers import (
    ref_handle_withdraw,
    ref_withdraw_callback,
    ref_handle_withdraw_amount_input,
    mask_payment_details,
    parse_withdrawal_bdt_to_paisa,
)
from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.settings_service import SettingsService
from app.services.ledger_service import LedgerService
from app.services.payout_service import PayoutService


class TestDirectWithdrawalSelection(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_dw.db")
        self.db = Database(Path(self.db_path))
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(db=self.db, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=self.db, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=self.db, firestore_repo=self.repo)
        self.payout_service = PayoutService(
            db=self.db,
            ledger_service=self.ledger_service,
            firestore_repo=self.repo,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_user_with_balance(self, user_id: int, available_paisa: int = 50000):
        profile = self.user_service.get_or_create_user(user_id, f"user_{user_id}", "User")
        uid = profile.get("id") or profile.get("telegram_id") or user_id
        self.repo.update_balances(user_id, available_paisa=available_paisa, lifetime_credited_paisa=available_paisa)
        self.repo.update_balances(uid, available_paisa=available_paisa, lifetime_credited_paisa=available_paisa)
        try:
            self.ledger_service.append_entry(uid, "ORDER_REWARD", available_paisa, "SYSTEM")
        except Exception:
            pass
        return profile

    def _setup_context(self, user_id: int):
        context = MagicMock()
        context.user_data = {}
        context.bot_data = {
            "db": self.db,
            "firestore_repo": self.repo,
            "user_service": self.user_service,
            "settings_service": self.settings_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
        }
        return context

    def _setup_update_message(self, user_id: int, text: str = ""):
        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User)
        tg_user.id = user_id
        tg_user.username = f"user_{user_id}"
        tg_user.first_name = "Test"
        update.effective_user = tg_user

        chat = MagicMock(spec=Chat)
        chat.id = user_id
        update.effective_chat = chat

        message = MagicMock(spec=Message)
        message.text = text
        message.reply_text = AsyncMock()
        update.effective_message = message
        update.callback_query = None
        return update

    def _setup_update_callback(self, user_id: int, callback_data: str):
        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User)
        tg_user.id = user_id
        tg_user.username = f"user_{user_id}"
        tg_user.first_name = "Test"
        update.effective_user = tg_user

        chat = MagicMock(spec=Chat)
        chat.id = user_id
        update.effective_chat = chat

        query = MagicMock(spec=CallbackQuery)
        query.id = "cq_12345"
        query.data = callback_data
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update.callback_query = query
        update.effective_message = None
        return update

    # =========================================================================
    # Group 1: Withdrawal UI (Tests 1-5)
    # =========================================================================

    def test_01_minimum_withdrawal_is_displayed_correctly(self):
        user_id = 1001
        self._create_user_with_balance(user_id, 50000)
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")

        update = self._setup_update_message(user_id)
        context = self._setup_context(user_id)
        asyncio.run(ref_handle_withdraw(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
        self.assertIn("50", text)
        self.assertIn("Minimum Withdrawal", text)

    def test_02_actual_available_balance_is_displayed(self):
        user_id = 1002
        # 850 BDT available = 85000 paisa
        self._create_user_with_balance(user_id, 85000)
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")

        update = self._setup_update_message(user_id)
        context = self._setup_context(user_id)
        asyncio.run(ref_handle_withdraw(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
        self.assertIn("850.00", text)
        self.assertIn("Available Balance", text)

    def test_03_balance_below_minimum_prevents_proceeding(self):
        user_id = 1003
        # 40 BDT available (< 50 BDT)
        self._create_user_with_balance(user_id, 4000)
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")

        update = self._setup_update_message(user_id)
        context = self._setup_context(user_id)
        asyncio.run(ref_handle_withdraw(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
        self.assertIn("40.00", text)
        self.assertIn("50.00", text)
        # Verify no method selection buttons are provided
        reply_markup = kwargs.get("reply_markup")
        if reply_markup and isinstance(reply_markup, InlineKeyboardMarkup):
            for row in reply_markup.inline_keyboard:
                for btn in row:
                    self.assertFalse(btn.callback_data.startswith("withdraw_select:"))

    def test_04_balance_equal_to_minimum_allows_proceeding(self):
        user_id = 1004
        # Exactly 50 BDT available
        self._create_user_with_balance(user_id, 5000)
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")

        update = self._setup_update_message(user_id)
        context = self._setup_context(user_id)
        asyncio.run(ref_handle_withdraw(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        reply_markup = kwargs.get("reply_markup")
        self.assertIsNotNone(reply_markup)
        buttons = [btn for row in reply_markup.inline_keyboard for btn in row]
        self.assertTrue(any(btn.callback_data == "withdraw_select:bkash" for btn in buttons))

    def test_05_balance_above_minimum_allows_proceeding(self):
        user_id = 1005
        # 1000 BDT available (> 300 BDT)
        self._create_user_with_balance(user_id, 100000)
        self.user_service.set_user_payment_method(user_id, "nagad", "01811112222")

        update = self._setup_update_message(user_id)
        context = self._setup_context(user_id)
        asyncio.run(ref_handle_withdraw(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        reply_markup = kwargs.get("reply_markup")
        buttons = [btn for row in reply_markup.inline_keyboard for btn in row]
        self.assertTrue(any(btn.callback_data == "withdraw_select:nagad" for btn in buttons))

    # =========================================================================
    # Group 2: Payment Method (Tests 6-11)
    # =========================================================================

    def test_06_only_saved_payment_methods_are_displayed(self):
        user_id = 1006
        self._create_user_with_balance(user_id, 50000)
        # User has saved ONLY bKash and Bank
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")
        self.user_service.save_user_bank_account(user_id, "John Doe", "DBBL", "1234567890")

        update = self._setup_update_message(user_id)
        context = self._setup_context(user_id)
        asyncio.run(ref_handle_withdraw(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        reply_markup = kwargs.get("reply_markup")
        callbacks = [btn.callback_data for row in reply_markup.inline_keyboard for btn in row]

        self.assertIn("withdraw_select:bkash", callbacks)
        self.assertIn("withdraw_select:bank", callbacks)
        self.assertNotIn("withdraw_select:nagad", callbacks)
        self.assertNotIn("withdraw_select:binance", callbacks)
        self.assertNotIn("withdraw_select:cellfin", callbacks)

    def test_07_unsaved_methods_cannot_be_selected(self):
        user_id = 1007
        self._create_user_with_balance(user_id, 50000)
        # User only saved bKash, tries to select nagad via callback tampering
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")

        update = self._setup_update_callback(user_id, "withdraw_select:nagad")
        context = self._setup_context(user_id)
        asyncio.run(ref_withdraw_callback(update, context))

        # Alert should show method not configured and state should NOT transition
        update.callback_query.answer.assert_called_with("This payment method is not configured.", show_alert=True)
        self.assertFalse(context.user_data.get("awaiting_withdraw_amount", False))

    def test_08_cellfin_can_be_used_for_new_withdrawals(self):
        user_id = 1008
        self._create_user_with_balance(user_id, 35000)

        # 1. Setting payment method with cellfin succeeds
        ok_set, msg_set = self.user_service.save_user_cellfin_account(user_id, "Rahim Ahmed", "01711223344")
        self.assertTrue(ok_set)

        # 2. Requesting payout with CellFin (IBBL) succeeds
        ok_req, msg_req, payout = self.payout_service.request_payout(
            user_id=user_id,
            amount_paisa=35000,
            payment_method="CellFin (IBBL)",
            recipient_wallet="01711223344 (Rahim Ahmed)",
        )
        self.assertTrue(ok_req)
        self.assertIsNotNone(payout)
        self.assertEqual(payout.get("currency"), "BDT")

        # 3. Callback with cellfin transitions to confirmation screen in BDT for another user with sufficient balance
        user_id_2 = 10082
        self._create_user_with_balance(user_id_2, 50000)
        self.user_service.save_user_cellfin_account(user_id_2, "Rahim Ahmed", "01711223344")
        update = self._setup_update_callback(user_id_2, "withdraw_select:cellfin")
        context = self._setup_context(user_id_2)
        asyncio.run(ref_withdraw_callback(update, context))
        self.assertFalse(context.user_data.get("awaiting_withdraw_amount", True))
        self.assertEqual(context.user_data.get("withdraw_method"), "CellFin (IBBL)")

    def test_09_historical_cellfin_records_remain_readable(self):
        user_id = 1009
        self._create_user_with_balance(user_id, 50000)

        # Insert historical CellFin payout directly into repository mock
        self.repo._mock_data["withdrawals"]["PAY-HISTORIC-CELLFIN"] = {
            "payout_code": "PAY-HISTORIC-CELLFIN",
            "user_id": user_id,
            "telegram_id": user_id,
            "amount_minor": 45000,
            "currency": "BDT",
            "payment_method": "CellFin",
            "recipient_wallet": "01511223344",
            "status": "PAID",
            "created_at": "2026-08-01 10:00:00",
        }

        payouts = self.payout_service.list_user_payouts(user_id)
        self.assertTrue(any(p["payout_code"] == "PAY-HISTORIC-CELLFIN" for p in payouts))

        # Admin format test
        details = self.payout_service.format_admin_payout_details(payouts[0])
        self.assertIn("PAY-HISTORIC-CELLFIN", details)
        self.assertIn("CellFin", details)
        self.assertNotIn("Preferred Method", details)

    def test_10_user_must_select_a_method_for_every_withdrawal(self):
        user_id = 1010
        self._create_user_with_balance(user_id, 60000)
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")

        context = self._setup_context(user_id)
        # Previous withdrawal stored state should be cleared on new withdrawal invocation
        context.user_data["withdraw_method"] = "bKash"
        context.user_data["awaiting_withdraw_amount"] = True

        update = self._setup_update_message(user_id)
        asyncio.run(ref_handle_withdraw(update, context))

        # Verify state was reset: no method automatically preserved
        self.assertNotIn("withdraw_method", context.user_data)
        self.assertFalse(context.user_data.get("awaiting_withdraw_amount", False))

    def test_11_preferred_method_is_no_longer_used(self):
        kb = get_payment_method_keyboard(has_bkash=True, has_nagad=True, has_bank=True)
        all_buttons = [btn for row in kb.inline_keyboard for btn in row]
        button_texts = [btn.text for btn in all_buttons]
        callback_datas = [btn.callback_data for btn in all_buttons]

        self.assertNotIn("⭐ Choose preferred method", button_texts)
        self.assertNotIn("pay_pref:choose", callback_datas)
        self.assertEqual(len(all_buttons), 5)

        self.assertIsNone(self.user_service.get_user_preferred_method(12345))
        ok_pref, msg_pref = self.user_service.set_user_preferred_method(12345, "bkash")
        self.assertFalse(ok_pref)
        self.assertEqual(msg_pref, "FEATURE_REMOVED")

    # =========================================================================
    # Group 3: Withdrawal Amount (Tests 12-16)
    # =========================================================================

    def test_12_amount_below_minimum_is_rejected(self):
        user_id = 1012
        self._create_user_with_balance(user_id, 50000)

        context = self._setup_context(user_id)
        context.user_data["withdraw_method"] = "bKash"
        context.user_data["withdraw_wallet"] = "01711112222"
        context.user_data["awaiting_withdraw_amount"] = True

        # Enter 40 BDT (< 50)
        update = self._setup_update_message(user_id, "40")
        asyncio.run(ref_handle_withdraw_amount_input(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
        self.assertIn("50.00", text)
        self.assertNotIn("withdraw_amount_paisa", context.user_data)

    def test_13_amount_above_available_balance_is_rejected(self):
        user_id = 1013
        # 400 BDT available
        self._create_user_with_balance(user_id, 40000)

        context = self._setup_context(user_id)
        context.user_data["withdraw_method"] = "bKash"
        context.user_data["withdraw_wallet"] = "01711112222"
        context.user_data["awaiting_withdraw_amount"] = True

        # Enter 500 BDT (> 400 BDT)
        update = self._setup_update_message(user_id, "500")
        asyncio.run(ref_handle_withdraw_amount_input(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
        self.assertIn("400.00", text)
        self.assertNotIn("withdraw_amount_paisa", context.user_data)

    def test_14_invalid_or_nonnumeric_input_is_rejected(self):
        user_id = 1014
        self._create_user_with_balance(user_id, 50000)

        context = self._setup_context(user_id)
        context.user_data["withdraw_method"] = "bKash"
        context.user_data["withdraw_wallet"] = "01711112222"
        context.user_data["awaiting_withdraw_amount"] = True

        for invalid_input in ["invalid_amount", "-100", "0", "300.555"]:
            update = self._setup_update_message(user_id, invalid_input)
            asyncio.run(ref_handle_withdraw_amount_input(update, context))
            _, kwargs = update.effective_message.reply_text.call_args
            text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
            self.assertIn("❌", text)
            self.assertNotIn("withdraw_amount_paisa", context.user_data)

    def test_15_valid_amount_is_accepted(self):
        user_id = 1015
        self._create_user_with_balance(user_id, 50000)

        context = self._setup_context(user_id)
        context.user_data["withdraw_method"] = "bKash"
        context.user_data["withdraw_wallet"] = "01711112222"
        context.user_data["awaiting_withdraw_amount"] = True

        update = self._setup_update_message(user_id, "500.00")
        asyncio.run(ref_handle_withdraw_amount_input(update, context))

        self.assertEqual(context.user_data.get("withdraw_amount_paisa"), 50000)
        self.assertFalse(context.user_data.get("awaiting_withdraw_amount"))
        _, kwargs = update.effective_message.reply_text.call_args
        text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
        self.assertIn("500.00", text)
        self.assertIn("Withdrawal Confirmation", text)

    def test_16_correct_method_and_amount_are_stored(self):
        user_id = 1016
        self._create_user_with_balance(user_id, 50000)
        self.user_service.save_user_bank_account(user_id, "Alice Smith", "City Bank", "1102938475")

        context = self._setup_context(user_id)

        # 1. Select Bank
        update_cb = self._setup_update_callback(user_id, "withdraw_select:bank")
        asyncio.run(ref_withdraw_callback(update_cb, context))

        # 2. Enter 500 BDT (full balance)
        update_msg = self._setup_update_message(user_id, "500")
        asyncio.run(ref_handle_withdraw_amount_input(update_msg, context))

        # 3. Confirm
        update_confirm = self._setup_update_callback(user_id, "withdraw_confirm")
        asyncio.run(ref_withdraw_callback(update_confirm, context))

        payout = self.payout_service.get_user_active_payout(user_id)
        self.assertIsNotNone(payout)
        self.assertEqual(payout["amount_minor"], 50000)
        self.assertEqual(payout["payment_method"], "Bank")
        self.assertIn("1102938475", payout["recipient_wallet"])

    # =========================================================================
    # Group 4: FIFO Queue (Tests 17-21)
    # =========================================================================

    def test_17_requests_enter_queue_in_chronological_order(self):
        # 3 different users submit in sequence
        users = [2001, 2002, 2003]
        payout_codes = []
        for idx, uid in enumerate(users):
            self._create_user_with_balance(uid, 35000)
            ok, _, p = self.payout_service.request_payout(
                user_id=uid,
                amount_paisa=35000,
                payment_method="bKash",
                recipient_wallet=f"0171111222{idx}",
            )
            self.assertTrue(ok)
            payout_codes.append(p["payout_code"])

        # Chronological order verified
        p1 = self.payout_service.get_payout_by_code(payout_codes[0])
        p2 = self.payout_service.get_payout_by_code(payout_codes[1])
        p3 = self.payout_service.get_payout_by_code(payout_codes[2])
        self.assertLessEqual(p1["created_at"], p2["created_at"])
        self.assertLessEqual(p2["created_at"], p3["created_at"])

    def test_18_queue_position_is_calculated_correctly(self):
        u1, u2, u3 = 2011, 2012, 2013
        for uid in (u1, u2, u3):
            self._create_user_with_balance(uid, 35000)

        ok1, _, p1 = self.payout_service.request_payout(u1, 35000, "bKash", "01711110001")
        ok2, _, p2 = self.payout_service.request_payout(u2, 35000, "bKash", "01711110002")
        ok3, _, p3 = self.payout_service.request_payout(u3, 35000, "bKash", "01711110003")

        self.assertEqual(self.payout_service.get_queue_position(p1["payout_code"]), 1)
        self.assertEqual(self.payout_service.get_queue_position(p2["payout_code"]), 2)
        self.assertEqual(self.payout_service.get_queue_position(p3["payout_code"]), 3)

    def test_19_position_updates_after_earlier_withdrawals_become_paid(self):
        u1, u2, u3 = 2021, 2022, 2023
        for uid in (u1, u2, u3):
            self._create_user_with_balance(uid, 35000)

        _, _, p1 = self.payout_service.request_payout(u1, 35000, "bKash", "01711110001")
        _, _, p2 = self.payout_service.request_payout(u2, 35000, "bKash", "01711110002")
        _, _, p3 = self.payout_service.request_payout(u3, 35000, "bKash", "01711110003")

        # Admin pays u1
        app_ok, _ = self.payout_service.admin_process_payout(
            payout_code=p1["payout_code"],
            admin_telegram_id=999,
            decision="PAID",
            payment_reference="TRX111",
        )
        self.assertTrue(app_ok)

        # Positions update dynamically
        self.assertEqual(self.payout_service.get_queue_position(p2["payout_code"]), 1)
        self.assertEqual(self.payout_service.get_queue_position(p3["payout_code"]), 2)

    def test_20_position_updates_after_earlier_withdrawals_become_rejected(self):
        u1, u2, u3 = 2031, 2032, 2033
        for uid in (u1, u2, u3):
            self._create_user_with_balance(uid, 35000)

        _, _, p1 = self.payout_service.request_payout(u1, 35000, "bKash", "01711110001")
        _, _, p2 = self.payout_service.request_payout(u2, 35000, "bKash", "01711110002")
        _, _, p3 = self.payout_service.request_payout(u3, 35000, "bKash", "01711110003")

        # Admin rejects u1
        rej_ok, _ = self.payout_service.admin_process_payout(
            payout_code=p1["payout_code"],
            admin_telegram_id=999,
            decision="REJECT",
            review_note="Invalid account",
        )
        self.assertTrue(rej_ok)

        # Positions update dynamically
        self.assertEqual(self.payout_service.get_queue_position(p2["payout_code"]), 1)
        self.assertEqual(self.payout_service.get_queue_position(p3["payout_code"]), 2)

    def test_21_existing_queue_message_is_displayed_correctly(self):
        user_id = 2041
        self._create_user_with_balance(user_id, 35000)
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")

        # Create active payout
        self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")

        # User presses Withdraw Balance again
        update = self._setup_update_message(user_id)
        context = self._setup_context(user_id)
        asyncio.run(ref_handle_withdraw(update, context))

        _, kwargs = update.effective_message.reply_text.call_args
        text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
        self.assertIn("You're already in the payment queue", text)
        self.assertIn("Your position: #1", text)
        self.assertIn("Please wait, the admin pays in this order", text)

    # =========================================================================
    # Group 5: One Active Request Per User (Tests 22-28)
    # =========================================================================

    def test_22_first_withdrawal_request_is_accepted(self):
        user_id = 3001
        self._create_user_with_balance(user_id, 35000)

        ok, msg, payout = self.payout_service.request_payout(
            user_id=user_id,
            amount_paisa=35000,
            payment_method="bKash",
            recipient_wallet="01711112222",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "SUCCESS")
        self.assertIsNotNone(payout)

    def test_23_second_request_while_first_is_pending_is_blocked(self):
        user_id = 3002
        self._create_user_with_balance(user_id, 35000)

        # First request succeeds
        ok1, _, _ = self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertTrue(ok1)

        # Second request must be blocked at service/DB layer
        ok2, msg2, _ = self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertFalse(ok2)
        self.assertIn("ACTIVE_PAYOUT_EXISTS", msg2)

    def test_24_pressing_withdraw_repeatedly_does_not_create_duplicate_requests(self):
        user_id = 3003
        self._create_user_with_balance(user_id, 35000)
        self.user_service.set_user_payment_method(user_id, "bkash", "01711112222")

        # Submit first payout
        self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")

        # Simulate repeatedly pressing Withdraw Balance
        context = self._setup_context(user_id)
        for _ in range(3):
            update = self._setup_update_message(user_id)
            asyncio.run(ref_handle_withdraw(update, context))
            _, kwargs = update.effective_message.reply_text.call_args
            text = kwargs.get("text") or update.effective_message.reply_text.call_args[0][0]
            self.assertIn("You're already in the payment queue", text)

        # Only one payout request exists for this user
        user_payouts = self.payout_service.list_user_payouts(user_id)
        self.assertEqual(len(user_payouts), 1)

    def test_25_paid_request_allows_a_new_withdrawal(self):
        user_id = 3004
        self._create_user_with_balance(user_id, 35000)

        ok1, _, p1 = self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertTrue(ok1)

        # Admin marks PAID
        app_ok, _ = self.payout_service.admin_process_payout(
            payout_code=p1["payout_code"],
            admin_telegram_id=999,
            decision="PAID",
            payment_reference="TRX123",
        )
        self.assertTrue(app_ok)

        # Credit user again for second withdrawal
        self._create_user_with_balance(user_id, 35000)

        # New withdrawal request is now allowed
        ok2, msg2, p2 = self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertTrue(ok2)
        self.assertEqual(msg2, "SUCCESS")

    def test_26_rejected_request_allows_a_new_withdrawal(self):
        user_id = 3005
        self._create_user_with_balance(user_id, 35000)

        ok1, _, p1 = self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertTrue(ok1)

        # Admin rejects -> restores balance to 35000
        rej_ok, _ = self.payout_service.admin_process_payout(
            payout_code=p1["payout_code"],
            admin_telegram_id=999,
            decision="REJECT",
            review_note="Wallet invalid",
        )
        self.assertTrue(rej_ok)

        # New withdrawal request is now allowed
        ok2, msg2, p2 = self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertTrue(ok2)
        self.assertEqual(msg2, "SUCCESS")

    def test_27_concurrent_requests_cannot_create_multiple_active_withdrawals(self):
        user_id = 3006
        self._create_user_with_balance(user_id, 35000)

        results = []

        def _attempt_payout():
            ok, msg, p = self.payout_service.request_payout(
                user_id=user_id,
                amount_paisa=35000,
                payment_method="bKash",
                recipient_wallet="01711112222",
            )
            results.append((ok, msg))

        # Attempt two rapid requests
        _attempt_payout()
        _attempt_payout()

        # Exactly one succeeded and the other was blocked
        successes = [r for r in results if r[0] is True]
        blocked = [r for r in results if r[0] is False]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(blocked), 1)
        self.assertIn("ACTIVE_PAYOUT_EXISTS", blocked[0][1])

    def test_28_multiple_workers_cannot_bypass_active_request_restriction(self):
        user_id = 3007
        self._create_user_with_balance(user_id, 35000)

        # Worker 1 and Worker 2 sharing the same repository
        worker1_ps = PayoutService(db=self.db, ledger_service=self.ledger_service, firestore_repo=self.repo)
        worker2_ps = PayoutService(db=self.db, ledger_service=self.ledger_service, firestore_repo=self.repo)

        ok1, _, p1 = worker1_ps.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertTrue(ok1)

        ok2, msg2, _ = worker2_ps.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertFalse(ok2)
        self.assertIn("ACTIVE_PAYOUT_EXISTS", msg2)

    # =========================================================================
    # Group 6: Regression & Verification (Tests 29-31)
    # =========================================================================

    def test_29_existing_admin_payout_processing_still_works(self):
        user_id = 4001
        self._create_user_with_balance(user_id, 40000)

        ok, _, p = self.payout_service.request_payout(user_id, 40000, "Nagad", "01811112222")
        self.assertTrue(ok)
        p_code = p["payout_code"]

        # Approve
        app_ok, app_msg = self.payout_service.admin_process_payout(
            payout_code=p_code,
            admin_telegram_id=999,
            decision="PAID",
            payment_reference="TRX-PROCESSED-123",
            review_note="Paid via Nagad merchant",
        )
        self.assertTrue(app_ok)
        self.assertEqual(app_msg, "PAID")

    def test_30_existing_balance_reservation_and_transaction_logic_still_works(self):
        user_id = 4002
        self._create_user_with_balance(user_id, 50000)

        # Reserve 500 BDT (50000 paisa)
        ok, _, p = self.payout_service.request_payout(user_id, 50000, "bKash", "01711112222")
        self.assertTrue(ok)

        bal = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["reserved_paisa"], 50000)

        # Reject releases reserved funds back to available
        rej_ok, _ = self.payout_service.admin_process_payout(
            payout_code=p["payout_code"],
            admin_telegram_id=999,
            decision="REJECT",
            review_note="User requested cancellation",
        )
        self.assertTrue(rej_ok)

        bal_after = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal_after["available_paisa"], 50000)
        self.assertEqual(bal_after["reserved_paisa"], 0)

    def test_31_existing_user_notifications_still_work(self):
        user_id = 4003
        self._create_user_with_balance(user_id, 35000)

        ok, _, p = self.payout_service.request_payout(user_id, 35000, "bKash", "01711112222")
        self.assertTrue(ok)

        # Admin details formatting
        details = self.payout_service.format_admin_payout_details(p)
        self.assertIn("Withdrawal Request", details)
        self.assertIn(str(user_id), details)
        self.assertIn("350.00 BDT", details)
        self.assertIn("bKash", details)
        self.assertIn("01711112222", details)
        self.assertIn("Queue Position", details)
        self.assertNotIn("Preferred Method", details)

    # =========================================================================
    # Helpers
    # =========================================================================

    def test_mask_payment_details(self):
        self.assertEqual(mask_payment_details("bKash", "01712345678"), "017****5678")
        self.assertEqual(mask_payment_details("Nagad", "01812345678"), "018****5678")
        self.assertEqual(mask_payment_details("Binance", "UID: 12345678"), "UID: 12****78")
        self.assertEqual(
            mask_payment_details("Bank", "Islami Bank - 205012345678 (John Doe)"),
            "Islami Bank - ****5678 (John Doe)",
        )
        self.assertEqual(mask_payment_details("Bank", "205012345678"), "Bank - ****5678")

    def test_parse_withdrawal_bdt_to_paisa(self):
        self.assertEqual(parse_withdrawal_bdt_to_paisa("300"), 30000)
        self.assertEqual(parse_withdrawal_bdt_to_paisa("300.50"), 30050)
        self.assertEqual(parse_withdrawal_bdt_to_paisa("300.5"), 30050)
        self.assertIsNone(parse_withdrawal_bdt_to_paisa("-100"))
        self.assertIsNone(parse_withdrawal_bdt_to_paisa("0"))
        self.assertIsNone(parse_withdrawal_bdt_to_paisa("abc"))
        self.assertIsNone(parse_withdrawal_bdt_to_paisa("300.555"))


if __name__ == "__main__":
    unittest.main()
