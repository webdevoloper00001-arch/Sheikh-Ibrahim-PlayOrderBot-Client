"""
Phase 6.1 Security Remediation Regression Test Suite for PlayOrderBot.

Validates:
1. Suspended user enforcement across handlers (order & withdrawal flows) and services.
2. Admin authorization consistency via config.is_admin(user.id) + missing/empty admin config fail-closed.
3. Container webhook (app/webhook.py) security alignment with functions/main.py.
4. Application initialization exception propagation (no sys.exit(1) in create_application / webhook HTTP 500).
5. Exact Decimal withdrawal parsing & validation (min 300 BDT, NaN/Infinity/negatives/precision).
"""

import json
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from telegram.ext import ConversationHandler
from telegram.ext._utils.trackingdict import TrackingDict

from bot import create_application
from config import AppConfig
from app.database.firestore_repo import FirestoreRepository
from app.handlers.common import callback_router
from app.handlers.user_handlers import (
    WITHDRAW_AMOUNT,
    WITHDRAW_CONFIRM,
    order_confirmed,
    order_id_received,
    parse_withdrawal_bdt_to_paisa,
    ref_handle_order_id_input,
    ref_handle_search_order_input,
    ref_handle_submit_order,
    ref_handle_withdraw,
    start_order_submission,
    start_withdrawal,
    withdraw_amount_received,
    withdraw_confirmed,
)
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import AuditService, SettingsService
from app.services.user_service import UserService
from app.webhook import handle_webhook_request, reset_webhook_runtime
import functions.main as fm


def _drive_async_direct(coro):
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class DummyRequest:
    def __init__(self, method="POST", headers=None, json_data=None, is_json=True):
        self.method = method
        self.headers = headers or {}
        self._json_data = json_data
        self.is_json = is_json

    def get_json(self, silent=False):
        if not self.is_json:
            raise ValueError("Malformed JSON")
        return self._json_data


class TestSuspendedAccountEnforcement(unittest.TestCase):
    """SEC-01: Suspended users are blocked from submitting orders or withdrawing funds."""

    def setUp(self):
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        OrderService._runtime_orders.clear()
        LedgerService._runtime_entries.clear()
        PayoutService._runtime_payouts.clear()

        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=None, firestore_repo=self.repo)
        self.gpc_service = GpcCouponService(settings_service=self.settings_service)
        self.order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            gpc_coupon_service=self.gpc_service,
            firestore_repo=self.repo,
        )
        self.payout_service = PayoutService(
            db=None,
            ledger_service=self.ledger_service,
            firestore_repo=self.repo,
        )
        self.audit_service = AuditService(db=None, firestore_repo=self.repo)
        self.config = AppConfig(bot_token="123:TEST", admin_ids={9999})

        # Create suspended user with pre-existing 500 BDT balance
        self.uid = 61001
        self.user_service.get_or_create_user(self.uid, username="blocked_user", first_name="Blocked")
        self.repo.atomic_credit_order(
            user_id=self.uid,
            order_code="ORD-PRE-61001",
            amount_minor=50000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.0000-0000-0000-61001"},
        )
        self.assertTrue(self.user_service.set_account_status(self.uid, "SUSPENDED"))
        self.assertEqual(self.repo.get_user_by_telegram_id(self.uid)["account_status"], "SUSPENDED")

    def _ctx(self, user_data=None):
        ctx = MagicMock()
        ctx.user_data = user_data if user_data is not None else {"lang": "en"}
        ctx.bot_data = {
            "config": self.config,
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
            "audit_service": self.audit_service,
        }
        return ctx

    def test_service_level_blocks_suspended_orders_and_payouts(self):
        ok1, msg1, row1 = self.order_service.submit_order(
            user_id=self.uid,
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="GooglePlay",
            raw_order_id="GPA.1111-2222-3333-61001",
            product_description="Test",
            purchase_date="2026-11-10 00:00:00",
        )
        self.assertFalse(ok1)
        self.assertIn("ACCOUNT_SUSPENDED", msg1)
        self.assertIsNone(row1)

        ok2, msg2, row2 = self.order_service.submit_order_by_id(
            user_id=self.uid,
            raw_order_id="GPA.1111-2222-3333-61002",
        )
        self.assertFalse(ok2)
        self.assertIn("ACCOUNT_SUSPENDED", msg2)
        self.assertIsNone(row2)

        ok3, msg3, row3 = self.payout_service.request_payout(
            user_id=self.uid,
            amount_paisa=30000,
            payment_method="bKash",
            recipient_wallet="01711223344",
            min_payout_paisa=30000,
            idempotency_key="upd_susp_61001",
        )
        self.assertFalse(ok3)
        self.assertIn("ACCOUNT_SUSPENDED", msg3)
        self.assertIsNone(row3)

        # Balances and orders remain unchanged
        bal = self.repo.get_user_balance(self.uid)
        self.assertEqual(bal["available_paisa"], 50000)
        self.assertEqual(bal["reserved_paisa"], 0)
        self.assertEqual(len(self.repo._mock_data["withdrawals"]), 0)
        self.assertEqual(len(self.repo._mock_data["orders"]), 1)

    def test_handler_level_blocks_suspended_order_and_withdrawal_flows(self):
        # 1. Conversation start_order_submission
        q = MagicMock()
        q.edit_message_text = AsyncMock()
        upd = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=q, effective_message=None)
        res = _drive_async_direct(start_order_submission(upd, self._ctx()))
        self.assertEqual(res, ConversationHandler.END)
        self.assertIn("SUSPENDED", q.edit_message_text.call_args[0][0])

        # 2. Conversation order_id_received
        msg = AsyncMock(text="GPA.1111-2222-3333-61003")
        upd_msg = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=None, effective_message=msg)
        self.assertEqual(_drive_async_direct(order_id_received(upd_msg, self._ctx())), ConversationHandler.END)

        # 3. Conversation order_confirmed
        q_oc = MagicMock(answer=AsyncMock(), edit_message_text=AsyncMock())
        upd_oc = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=q_oc)
        self.assertEqual(
            _drive_async_direct(order_confirmed(upd_oc, self._ctx({"order_id_norm": "GPA.1111-2222-3333-61004", "lang": "en"}))),
            ConversationHandler.END,
        )

        # 4. Reference UI ref_handle_submit_order & ref_handle_order_id_input
        msg_ref1 = AsyncMock()
        ctx_ref = self._ctx({"awaiting_order_id": True, "lang": "en"})
        _drive_async_direct(ref_handle_submit_order(MagicMock(effective_user=MagicMock(id=self.uid), callback_query=None, effective_message=msg_ref1), ctx_ref))
        self.assertFalse(ctx_ref.user_data["awaiting_order_id"])

        msg_ref2 = AsyncMock(text="GPA.1111-2222-3333-61005")
        _drive_async_direct(ref_handle_order_id_input(MagicMock(effective_user=MagicMock(id=self.uid), callback_query=None, effective_message=msg_ref2), self._ctx({"awaiting_order_id": True, "lang": "en"})))
        self.assertIn("SUSPENDED", msg_ref2.reply_text.call_args[0][0])

        # 5. Withdraw flows: start_withdrawal, withdraw_amount_received, withdraw_confirmed, ref_handle_withdraw
        q_sw = MagicMock(edit_message_text=AsyncMock())
        self.assertEqual(
            _drive_async_direct(start_withdrawal(MagicMock(effective_user=MagicMock(id=self.uid), callback_query=q_sw), self._ctx())),
            ConversationHandler.END,
        )
        msg_wa = AsyncMock(text="300")
        self.assertEqual(
            _drive_async_direct(withdraw_amount_received(MagicMock(effective_user=MagicMock(id=self.uid), callback_query=None, effective_message=msg_wa), self._ctx())),
            ConversationHandler.END,
        )
        q_wc = MagicMock(id="cbq_susp", answer=AsyncMock(), edit_message_text=AsyncMock())
        self.assertEqual(
            _drive_async_direct(
                withdraw_confirmed(
                    MagicMock(update_id=61099, effective_user=MagicMock(id=self.uid), callback_query=q_wc),
                    self._ctx({"lang": "en", "withdraw_method": "bKash", "withdraw_wallet": "01711223344", "withdraw_amount_paisa": 30000}),
                )
            ),
            ConversationHandler.END,
        )
        msg_rw = AsyncMock()
        _drive_async_direct(ref_handle_withdraw(MagicMock(effective_user=MagicMock(id=self.uid), callback_query=None, effective_message=msg_rw), self._ctx()))
        self.assertIn("SUSPENDED", msg_rw.reply_text.call_args[0][0])

        # Existing balance intact, zero withdrawals created
        self.assertEqual(self.repo.get_user_balance(self.uid)["available_paisa"], 50000)
        self.assertEqual(len(self.repo._mock_data["withdrawals"]), 0)

    def test_admin_can_toggle_suspension_and_missing_status_defaults_safe(self):
        # Missing account_status user profile defaults to not suspended
        no_status_uid = 61002
        self.repo._mock_data["users"][str(no_status_uid)] = {"id": no_status_uid, "telegram_id": no_status_uid}
        self.repo._mock_data["balances"][str(no_status_uid)] = {"user_id": no_status_uid, "available_paisa": 30000, "reserved_paisa": 0}
        ok_p, _, _ = self.payout_service.request_payout(no_status_uid, 30000, "bKash", "01711223344", 30000, "upd_default_ok")
        self.assertTrue(ok_p)

        # Unblock user 61001 via service -> payout succeeds afterward
        self.user_service.set_account_status(self.uid, "ACTIVE")
        self.assertEqual(self.repo.get_user_by_telegram_id(self.uid)["account_status"], "ACTIVE")

        ok_after, _, _ = self.payout_service.request_payout(self.uid, 50000, "bKash", "01711223344", 30000, "upd_after_unblock")
        self.assertTrue(ok_after)


class TestAdminAuthorizationConsistency(unittest.TestCase):
    """SEC-02: Admin checks consistently enforce config.is_admin(user.id) and fail closed."""

    def setUp(self):
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        OrderService._runtime_orders.clear()
        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.order_service = OrderService(db=None, ledger_service=self.ledger_service, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=None, firestore_repo=self.repo)
        self.payout_service = PayoutService(db=None, ledger_service=self.ledger_service, firestore_repo=self.repo)
        self.audit_service = AuditService(db=None, firestore_repo=self.repo)

        self.user_service.get_or_create_user(1001, username="normal_user", first_name="Normal")
        self.user_service.get_or_create_user(9999, username="admin_user", first_name="Admin")
        self.order_service.submit_order_by_id(1001, "GPA.2222-3333-4444-55555", auto_verify=False)

    def _ctx(self, config):
        ctx = MagicMock()
        ctx.user_data = {"lang": "en"}
        ctx.bot_data = {
            "config": config,
            "user_service": self.user_service,
            "order_service": self.order_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
            "audit_service": self.audit_service,
        }
        return ctx

    def test_search_order_admin_authorized_vs_unauthorized_and_empty_config(self):
        # Authorized admin via AppConfig.is_admin -> can search user 1001's order
        cfg_ok = AppConfig(bot_token="123:TEST", admin_ids={9999})
        msg_adm = AsyncMock(text="GPA.2222-3333-4444-55555")
        _drive_async_direct(
            ref_handle_search_order_input(
                MagicMock(effective_user=MagicMock(id=9999, username="admin_user", first_name="Admin"), effective_message=msg_adm),
                self._ctx(cfg_ok),
            )
        )
        self.assertIn("GPA.2222-3333-4444-55555", msg_adm.reply_text.call_args[0][0])

        # Normal user cannot search user 1001's order
        self.user_service.get_or_create_user(1002, username="other_user", first_name="Other")
        msg_norm = AsyncMock(text="GPA.2222-3333-4444-55555")
        _drive_async_direct(
            ref_handle_search_order_input(
                MagicMock(effective_user=MagicMock(id=1002, username="other_user", first_name="Other"), effective_message=msg_norm),
                self._ctx(cfg_ok),
            )
        )
        self.assertIn("Order not found", msg_norm.reply_text.call_args[0][0])

        # Empty/missing admin configuration fails closed even for 9999
        cfg_empty = AppConfig(bot_token="123:TEST", admin_ids=set())
        msg_empty = AsyncMock(text="GPA.2222-3333-4444-55555")
        _drive_async_direct(
            ref_handle_search_order_input(
                MagicMock(effective_user=MagicMock(id=9999, username="admin_user", first_name="Admin"), effective_message=msg_empty),
                self._ctx(cfg_empty),
            )
        )
        self.assertIn("Order not found", msg_empty.reply_text.call_args[0][0])

        # None config fails closed
        msg_none = AsyncMock(text="GPA.2222-3333-4444-55555")
        _drive_async_direct(
            ref_handle_search_order_input(
                MagicMock(effective_user=MagicMock(id=9999, username="admin_user", first_name="Admin"), effective_message=msg_none),
                self._ctx(None),
            )
        )
        self.assertIn("Order not found", msg_none.reply_text.call_args[0][0])


class TestWebhookAlignmentAndInitErrors(unittest.TestCase):
    """SEC-03 & SEC-04: Container webhook fail-closed alignment & create_application error propagation."""

    def setUp(self):
        reset_webhook_runtime()
        fm.reset_webhook_runtime()
        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)

    def tearDown(self):
        reset_webhook_runtime()
        fm.reset_webhook_runtime()

    def test_container_webhook_fails_closed_when_secret_missing(self):
        with patch.dict(os.environ, {}, clear=True):
            st, _, raw = handle_webhook_request(
                "POST",
                "/api/webhook",
                {},
                json.dumps({"update_id": 81001}).encode("utf-8"),
            )
            self.assertEqual(st, 500)
            body = json.loads(raw.decode("utf-8"))
            self.assertEqual(body, {"ok": False, "error": "webhook_secret_unconfigured"})

    def test_container_webhook_trackingdict_sync_no_false_dirty_writes(self):
        from app.webhook import _sync_conversations_from_persistence

        persisted = {(111, 111): 1}
        td = TrackingDict()
        handler = MagicMock(spec=ConversationHandler)
        handler.persistent = True
        handler.name = "withdraw_conv"
        handler._conversations = td

        persistence = MagicMock()
        persistence.get_conversations = AsyncMock(return_value=persisted)

        app = MagicMock()
        app.persistence = persistence
        app.handlers = {0: [handler]}

        _drive_async_direct(_sync_conversations_from_persistence(app))
        self.assertEqual(dict(td), persisted)
        self.assertEqual(td.pop_accessed_write_items(), [])

    def test_create_application_missing_token_raises_runtime_error_not_sys_exit(self):
        with (
            patch("config.load_dotenv"),
            patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": ""}, clear=False),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                create_application(firestore_repo=self.repo, is_webhook=True)
            self.assertIn("Application configuration failed", str(ctx.exception))

    def test_webhooks_handle_failed_initialization_safely_without_leaking(self):
        # Cloud Function telegram_webhook marks FAILED & returns 500 JSON without sys.exit crash
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "sec_init_test"}):
            req = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "sec_init_test"},
                json_data={"update_id": 81002},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.create_application", side_effect=RuntimeError("Application configuration failed: ValueError")),
            ):
                res = fm.telegram_webhook(req)
                self.assertEqual(res.status_code, 500)
                body = json.loads(res.data.decode("utf-8"))
                self.assertEqual(body, {"ok": False, "error": "internal_error"})
                self.assertEqual(self.repo._mock_data["webhook_updates"]["81002"]["status"], "FAILED")

            # Container webhook likewise marks FAILED & returns 500 JSON
            with (
                patch("app.webhook.get_webhook_repository", return_value=self.repo),
                patch("bot.create_application", side_effect=RuntimeError("Application configuration failed: ValueError")),
            ):
                st, _, raw = handle_webhook_request(
                    "POST",
                    "/api/webhook",
                    {"X-Telegram-Bot-Api-Secret-Token": "sec_init_test"},
                    json.dumps({"update_id": 81003}).encode("utf-8"),
                )
                self.assertEqual(st, 500)
                self.assertEqual(json.loads(raw.decode("utf-8")), {"error": "internal_error"})
                self.assertEqual(self.repo._mock_data["webhook_updates"]["81003"]["status"], "FAILED")


class TestWithdrawalDecimalParsing(unittest.TestCase):
    """SEC-06: Exact Decimal parsing and strict validation for withdrawal amounts."""

    def setUp(self):
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=None, firestore_repo=self.repo)

        self.uid = 62001
        self.user_service.get_or_create_user(self.uid, username="dec_user", first_name="Dec")
        self.repo.atomic_credit_order(
            user_id=self.uid,
            order_code="ORD-DEC-62001",
            amount_minor=100000,  # 1000.00 BDT
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.0000-0000-0000-62001"},
        )

    def _run_amount_step(self, raw_input: str):
        msg = AsyncMock(text=raw_input)
        upd = MagicMock(effective_user=MagicMock(id=self.uid), callback_query=None, effective_message=msg)
        ctx = MagicMock()
        ctx.user_data = {"lang": "en", "withdraw_method": "bKash", "withdraw_wallet": "01711223344"}
        ctx.bot_data = {
            "user_service": self.user_service,
            "ledger_service": self.ledger_service,
            "settings_service": self.settings_service,
        }
        state = _drive_async_direct(withdraw_amount_received(upd, ctx))
        return state, ctx.user_data.get("withdraw_amount_paisa")

    def test_valid_decimal_amounts_and_exact_paisa(self):
        self.assertEqual(parse_withdrawal_bdt_to_paisa("300"), 30000)
        self.assertEqual(parse_withdrawal_bdt_to_paisa("300.00"), 30000)
        self.assertEqual(parse_withdrawal_bdt_to_paisa("300.01"), 30001)
        self.assertEqual(parse_withdrawal_bdt_to_paisa("300.14"), 30014)  # No float truncation

        for val, expected_paisa in [("300", 30000), ("300.00", 30000), ("300.01", 30001), ("300.14", 30014)]:
            self.repo.update_balances(self.uid, available_paisa=expected_paisa, lifetime_credited_paisa=expected_paisa)
            st, paisa = self._run_amount_step(val)
            self.assertEqual(st, WITHDRAW_CONFIRM, f"Failed for {val}")
            self.assertEqual(paisa, expected_paisa)

    def test_invalid_nan_inf_negative_below_min_and_precision_rejected(self):
        # Parser rejects invalid/non-finite/negative/excessive precision
        for bad in ("0", "0.00", "-300", "-0.01", "abc", "", "3e2", "NaN", "nan", "Infinity", "-Infinity", "inf", "300.001", "300.123", "300.000"):
            self.assertIsNone(parse_withdrawal_bdt_to_paisa(bad), f"Should reject {bad!r}")

        # Handler keeps state in WITHDRAW_AMOUNT for all invalid values and 49.99 (< 50 BDT min)
        for bad in ("49.99", "0", "-300", "abc", "NaN", "Infinity", "-Infinity", "300.001", "300.1234"):
            st, paisa = self._run_amount_step(bad)
            self.assertEqual(st, WITHDRAW_AMOUNT, f"Handler should reject {bad!r}")
            self.assertIsNone(paisa)


if __name__ == "__main__":
    unittest.main()
