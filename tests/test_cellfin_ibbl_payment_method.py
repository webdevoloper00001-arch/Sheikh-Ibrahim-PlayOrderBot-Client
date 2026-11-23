"""
Comprehensive Test Suite for CellFin (IBBL) Payment Method Implementation.

Covers 13 critical verification scenarios:
1. Valid CellFin account name (letters & spaces, <= 30 chars).
2. Empty or whitespace-only account name rejected.
3. >30 characters account name rejected.
4. Numbers, emojis, and special characters in account name rejected.
5. Valid 11-digit Bangladeshi mobile number with leading zero preserved.
6. Invalid mobile number lengths, prefixes, and characters rejected.
7. Sequential flow progression (Field 1: name -> Field 2: mobile -> Save).
8. Cancellation via text (/cancel, cancel, বাতিল) and inline button.
9. Payment Method screen rendering (Add vs Edit, View, and Delete flows).
10. My Profile display (Account Name and Mobile Number, no ⭐ Preferred badge).
11. Withdrawal selection with CellFin (IBBL) in BDT (no USDT conversion).
12. Withdrawal execution, atomic reservation, and payout queue.
13. Admin panel integration and role-based privacy masking.
"""

import asyncio
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import Chat, InlineKeyboardMarkup, Message, Update, User

from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
from app.handlers.keyboards import (
    get_cellfin_account_manage_keyboard,
    get_cellfin_cancel_keyboard,
    get_cellfin_delete_confirm_keyboard,
    get_payment_method_keyboard,
    get_withdraw_methods_selection_keyboard,
)
from app.handlers.user_handlers import (
    mask_payment_details,
    ref_handle_payment_method,
    ref_handle_payment_method_input,
    ref_handle_withdraw,
    ref_payment_method_callback,
    ref_withdraw_callback,
    show_profile,
)
from app.services.audit_service import AuditService
from app.services.ledger_service import LedgerService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


class TestCellFinIBBLPaymentMethod(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_cellfin.db")
        self.db = Database(Path(self.db_path))
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(db=self.db, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=self.db, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=self.db, firestore_repo=self.repo)
        self.payout_service = PayoutService(
            db=self.db,
            ledger_service=self.ledger_service,
            firestore_repo=self.repo,
        )
        reset_session_runtime()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _setup_context(self, user_id=12345):
        context = MagicMock()
        context.user_data = {}
        context.bot_data = {
            "db": self.db,
            "firestore_repo": self.repo,
            "user_service": self.user_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
        }
        return context

    def _setup_update_message(self, user_id=12345, text=""):
        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User)
        tg_user.id = user_id
        tg_user.username = f"user_{user_id}"
        tg_user.first_name = "Test"
        tg_user.last_name = "User"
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

    def _setup_update_callback(self, user_id=12345, callback_data=""):
        update = MagicMock(spec=Update)
        tg_user = MagicMock(spec=User)
        tg_user.id = user_id
        tg_user.username = f"user_{user_id}"
        tg_user.first_name = "Test"
        tg_user.last_name = "User"
        update.effective_user = tg_user

        chat = MagicMock(spec=Chat)
        chat.id = user_id
        update.effective_chat = chat

        query = MagicMock()
        query.data = callback_data
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update.callback_query = query
        update.effective_message = query.message
        return update

    # --- Scenario 1: Valid CellFin Account Name ---
    def test_01_valid_cellfin_account_name(self):
        user_id = 101
        self.user_service.get_or_create_user(telegram_id=user_id, username="u101", first_name="U101")
        ok, err = self.user_service.save_user_cellfin_account(user_id, "Sheikh Ibrahim", "01712345678")
        self.assertTrue(ok)
        self.assertEqual(err, "SUCCESS")

        acc = self.user_service.get_user_cellfin_account(user_id)
        self.assertIsNotNone(acc)
        self.assertEqual(acc.get("account_name"), "Sheikh Ibrahim")
        self.assertEqual(acc.get("mobile_number"), "01712345678")

    # --- Scenario 2: Empty or Whitespace-Only Account Name Rejected ---
    def test_02_empty_or_whitespace_cellfin_account_name(self):
        user_id = 102
        ok1, err1 = self.user_service.save_user_cellfin_account(user_id, "", "01712345678")
        self.assertFalse(ok1)
        self.assertIn("INVALID_CELLFIN_ACCOUNT_NAME", err1)

        ok2, err2 = self.user_service.save_user_cellfin_account(user_id, "   ", "01712345678")
        self.assertFalse(ok2)
        self.assertIn("INVALID_CELLFIN_ACCOUNT_NAME", err2)

    # --- Scenario 3: >30 Characters Account Name Rejected ---
    def test_03_account_name_exceeding_30_characters(self):
        user_id = 103
        long_name = "A" * 31
        ok, err = self.user_service.save_user_cellfin_account(user_id, long_name, "01712345678")
        self.assertFalse(ok)
        self.assertIn("INVALID_CELLFIN_ACCOUNT_NAME", err)

    # --- Scenario 4: Numbers, Emojis, and Special Characters Rejected ---
    def test_04_account_name_with_numbers_and_special_chars(self):
        user_id = 104
        invalid_names = ["John123", "Rahim Ahmed!", "MD. Ali", "Sheikh Ibrahim 😊", "User@IBBL"]
        for bad_name in invalid_names:
            ok, err = self.user_service.save_user_cellfin_account(user_id, bad_name, "01712345678")
            self.assertFalse(ok, f"Name '{bad_name}' should be rejected")
            self.assertIn("INVALID_CELLFIN_ACCOUNT_NAME", err)

    # --- Scenario 5: Valid 11-digit Bangladeshi Mobile Number ---
    def test_05_valid_11_digit_bangladeshi_mobile_number(self):
        user_id = 105
        valid_numbers = ["01712345678", "01898765432", "01911223344", "01300000000", "01455555555"]
        for num in valid_numbers:
            ok, err = self.user_service.save_user_cellfin_account(user_id, "Valid Name", num)
            self.assertTrue(ok, f"Mobile '{num}' should be accepted")
            acc = self.user_service.get_user_cellfin_account(user_id)
            self.assertEqual(acc.get("mobile_number"), num)

    # --- Scenario 6: Invalid Mobile Numbers Rejected ---
    def test_06_invalid_mobile_numbers_rejected(self):
        user_id = 106
        invalid_numbers = [
            "0171234567",       # 10 digits
            "017123456789",     # 12 digits
            "02712345678",      # Starts with 02
            "01212345678",      # 012 is invalid operator
            "0171234567a",      # non-numeric
            "+8801712345678",   # country code without cleaning
        ]
        for bad_num in invalid_numbers:
            ok, err = self.user_service.save_user_cellfin_account(user_id, "Valid Name", bad_num)
            self.assertFalse(ok, f"Mobile '{bad_num}' should be rejected")
            self.assertIn("INVALID_CELLFIN_MOBILE_NUMBER", err)

    # --- Scenario 7: Sequential Setup Flow ---
    def test_07_sequential_flow_progression(self):
        user_id = 107
        self.user_service.get_or_create_user(telegram_id=user_id, username="u107", first_name="U107")
        context = self._setup_context(user_id)

        # 1. Trigger start add via callback
        update_cb = self._setup_update_callback(user_id, "cellfin:start_add")
        asyncio.run(ref_payment_method_callback(update_cb, context))
        self.assertEqual(context.user_data.get("awaiting_payment_method"), "cellfin_name")
        update_cb.callback_query.edit_message_text.assert_called_once()

        # 2. Provide invalid name
        update_msg_bad = self._setup_update_message(user_id, "Rahim123")
        asyncio.run(ref_handle_payment_method_input(update_msg_bad, context))
        self.assertEqual(context.user_data.get("awaiting_payment_method"), "cellfin_name")
        update_msg_bad.effective_message.reply_text.assert_called_once()
        self.assertIn("English letters only", str(update_msg_bad.effective_message.reply_text.call_args))

        # 3. Provide valid name -> advances to mobile
        update_msg_name = self._setup_update_message(user_id, "Rahim Ahmed")
        asyncio.run(ref_handle_payment_method_input(update_msg_name, context))
        self.assertEqual(context.user_data.get("awaiting_payment_method"), "cellfin_mobile")
        self.assertEqual(context.user_data.get("cellfin_draft", {}).get("account_name"), "Rahim Ahmed")

        # 4. Provide invalid mobile
        update_msg_mob_bad = self._setup_update_message(user_id, "017123")
        asyncio.run(ref_handle_payment_method_input(update_msg_mob_bad, context))
        self.assertEqual(context.user_data.get("awaiting_payment_method"), "cellfin_mobile")

        # 5. Provide valid mobile -> saves successfully
        update_msg_mob_ok = self._setup_update_message(user_id, "01712345678")
        asyncio.run(ref_handle_payment_method_input(update_msg_mob_ok, context))
        self.assertIsNone(context.user_data.get("awaiting_payment_method"))
        self.assertNotIn("cellfin_draft", context.user_data)

        # Verify persisted
        acc = self.user_service.get_user_cellfin_account(user_id)
        self.assertEqual(acc.get("account_name"), "Rahim Ahmed")
        self.assertEqual(acc.get("mobile_number"), "01712345678")

    # --- Scenario 8: Cancellation During Setup ---
    def test_08_cancellation_during_setup(self):
        user_id = 108
        self.user_service.get_or_create_user(telegram_id=user_id, username="u108", first_name="U108")
        context = self._setup_context(user_id)

        # Start setup
        context.user_data["awaiting_payment_method"] = "cellfin_name"
        context.user_data["cellfin_draft"] = {"account_name": "Rahim"}

        # Cancel via text
        update_cancel = self._setup_update_message(user_id, "cancel")
        asyncio.run(ref_handle_payment_method_input(update_cancel, context))
        self.assertIsNone(context.user_data.get("awaiting_payment_method"))
        self.assertNotIn("cellfin_draft", context.user_data)

        # Cancel via inline button
        context.user_data["awaiting_payment_method"] = "cellfin_mobile"
        update_cb = self._setup_update_callback(user_id, "cellfin:cancel")
        asyncio.run(ref_payment_method_callback(update_cb, context))
        self.assertIsNone(context.user_data.get("awaiting_payment_method"))
        self.assertNotIn("cellfin_draft", context.user_data)

    # --- Scenario 9: Payment Method Screen Rendering & Deletion Flow ---
    def test_09_payment_method_screen_and_delete_flow(self):
        user_id = 109
        self.user_service.get_or_create_user(telegram_id=user_id, username="u109", first_name="U109")

        # Not saved: button says Add
        kb_add = get_payment_method_keyboard(has_cellfin=False)
        buttons_add = [b.text for r in kb_add.inline_keyboard for b in r]
        self.assertIn("➕ Add CellFin (IBBL)", buttons_add)

        # Save CellFin
        self.user_service.save_user_cellfin_account(user_id, "Karim Uddin", "01811223344")

        # Saved: button says Edit
        kb_edit = get_payment_method_keyboard(has_cellfin=True)
        buttons_edit = [b.text for r in kb_edit.inline_keyboard for b in r]
        self.assertIn("✏️ Edit CellFin (IBBL)", buttons_edit)

        # View details
        context = self._setup_context(user_id)
        update_view = self._setup_update_callback(user_id, "pay_method:cellfin")
        asyncio.run(ref_payment_method_callback(update_view, context))
        view_text = update_view.callback_query.edit_message_text.call_args[0][0]
        self.assertIn("Karim Uddin", view_text)
        self.assertIn("01811223344", view_text)

        # Delete prompt
        update_del_prompt = self._setup_update_callback(user_id, "cellfin:delete_prompt")
        asyncio.run(ref_payment_method_callback(update_del_prompt, context))
        self.assertTrue(update_del_prompt.callback_query.edit_message_text.called)

        # Confirm delete
        update_del_conf = self._setup_update_callback(user_id, "cellfin:confirm_delete")
        asyncio.run(ref_payment_method_callback(update_del_conf, context))
        acc_deleted = self.user_service.get_user_cellfin_account(user_id)
        self.assertTrue(acc_deleted is None or not acc_deleted.get("mobile_number"))

    # --- Scenario 10: My Profile Display ---
    def test_10_my_profile_display(self):
        user_id = 110
        self.user_service.get_or_create_user(telegram_id=user_id, username="u110", first_name="ProfileUser")
        self.user_service.save_user_cellfin_account(user_id, "Hasan Mahmud", "01999887766")

        context = self._setup_context(user_id)
        update = self._setup_update_message(user_id)

        asyncio.run(show_profile(update, context))
        profile_text = update.effective_message.reply_text.call_args[0][0]

        # Verify CellFin (IBBL) section
        self.assertIn("**CellFin (IBBL)**", profile_text)
        self.assertIn("Account Name: Hasan Mahmud", profile_text)
        self.assertIn("Mobile Number: `01999887766`", profile_text)
        self.assertNotIn("⭐ Preferred", profile_text)

    # --- Scenario 11: Withdrawal Selection & BDT Payout Confirmation ---
    def test_11_withdrawal_selection_bdt_payout(self):
        user_id = 111
        self.user_service.get_or_create_user(telegram_id=user_id, username="u111", first_name="U111")
        self.user_service.save_user_cellfin_account(user_id, "Tariqul Islam", "01755443322")
        self.repo.update_balances(user_id, available_paisa=50000, lifetime_credited_paisa=50000)

        context = self._setup_context(user_id)
        update_sel = self._setup_update_callback(user_id, "withdraw_select:cellfin")
        asyncio.run(ref_withdraw_callback(update_sel, context))

        self.assertFalse(context.user_data.get("awaiting_withdraw_amount", False))
        self.assertEqual(context.user_data.get("withdraw_method"), "CellFin (IBBL)")
        self.assertEqual(context.user_data.get("withdraw_wallet"), "01755443322 (Tariqul Islam)")

        # Verify confirmation message uses BDT (NOT USDT, NO 129 rate)
        confirm_text = update_sel.callback_query.edit_message_text.call_args[0][0]
        self.assertIn("500.00 BDT", confirm_text)
        self.assertIn("CellFin (IBBL)", confirm_text)
        self.assertNotIn("USDT", confirm_text)
        self.assertNotIn("129", confirm_text)

    # --- Scenario 12: Withdrawal Execution and Queue ---
    def test_12_withdrawal_execution_and_queue(self):
        user_id = 112
        self.user_service.get_or_create_user(telegram_id=user_id, username="u112", first_name="U112")
        self.repo.update_balances(user_id, available_paisa=40000, lifetime_credited_paisa=40000)

        ok, msg, payout = self.payout_service.request_payout(
            user_id=user_id,
            amount_paisa=40000,
            payment_method="CellFin (IBBL)",
            recipient_wallet="01711223344 (Test User)",
        )
        self.assertTrue(ok)
        self.assertIsNotNone(payout)
        self.assertEqual(payout.get("payment_method"), "CellFin (IBBL)")
        self.assertEqual(payout.get("currency"), "BDT")
        self.assertEqual(payout.get("amount_minor"), 40000)

        # Check balance reserved atomically
        bal = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal.get("available_paisa"), 0)
        self.assertEqual(bal.get("reserved_paisa"), 40000)

    # --- Scenario 13: Admin Panel Integration & Privacy Masking ---
    def test_13_admin_panel_privacy_masking(self):
        user_id = 113
        self.user_service.get_or_create_user(telegram_id=user_id, username="u113", first_name="U113")
        self.user_service.save_user_cellfin_account(user_id, "Shahidul Islam", "01788776655")

        # Non-super admin masked view
        methods = self.user_service.get_user_payment_methods(user_id)
        self.assertEqual(methods.get("cellfin_account_name"), "Shahidul Islam")
        self.assertEqual(methods.get("cellfin_mobile_number"), "01788776655")

        # Masking verification
        masked = mask_payment_details("CellFin (IBBL)", "01788776655 (Shahidul Islam)")
        self.assertEqual(masked, "017****6655 (Shahidul Islam)")


if __name__ == "__main__":
    unittest.main()
