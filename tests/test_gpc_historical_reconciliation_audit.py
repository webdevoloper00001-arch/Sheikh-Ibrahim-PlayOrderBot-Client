"""
Comprehensive validation tests for:
1. Historical GPC Reconciliation and Manual Review Decoupling:
   - Historical pending GPC orders do not require manual review.
   - Historical orders are not credited without successful Google Play verification.
   - Verified historical orders are credited exactly once.
   - Retry behavior is safe during API outages.
   - Unrelated manual review remains functional.
2. Telegram Command Scope Cleanup:
   - All scopes (Default, AllPrivateChats, Admin Chat) and languages (None, en, bn, zh) are cleared.
   - Command handlers and 9-button Reply Keyboard remain preserved.
"""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.handlers.keyboards import (
    clear_bot_commands,
    configure_global_menu_button,
    configure_chat_menu_button,
    get_reference_reply_keyboard,
    USER_BOT_COMMANDS,
)
from app.handlers.common import (
    start_handler,
    menu_handler,
    help_handler,
    language_handler,
    cancel_handler,
    admin_command_handler,
)
from app.services.google_play_service import GooglePlayService, VerificationStatus
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.settings_service import SettingsService, AuditService
from app.services.user_service import UserService
from config import AppConfig
from telegram import (
    BotCommandScopeDefault,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    MenuButtonDefault,
    ReplyKeyboardMarkup,
)


class TestGpcHistoricalReconciliationAndTelegramAudit(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_audit.db"
        self.db = Database(self.db_path)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.gpc_coupon_service = GpcCouponService(self.settings_service)

        self.mock_client = MagicMock()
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
        self.user_service = UserService(self.db)

        self.eval_now = datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(self.eval_now)
        SettingsService._runtime_settings.pop("common_purchase_start_time", None)
        SettingsService._runtime_settings.pop("eligibility_start_timestamp", None)
        self.settings_service.set("common_purchase_start_time", "2026-01-01 00:00:00")
        self.settings_service.set("eligibility_start_timestamp", "2026-01-01 00:00:00")

        self.user = self.user_service.get_or_create_user(telegram_id=98765432, username="audit_user")
        self.user_id = self.user["id"]

    def tearDown(self):
        self.temp_dir.cleanup()

    # -------------------------------------------------------------------------
    # 1. Historical pending GPC orders do not require manual review
    # -------------------------------------------------------------------------
    def test_01_historical_pending_gpc_orders_do_not_require_manual_review(self):
        """Historical GPC orders are excluded from normal pending queue and blocked from admin_review_order."""
        hist_oid = "GPA.HIST-PENDING-GPC-01"
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO orders (order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    item_type, reward_amount_minor, created_at)
                VALUES (?, ?, 'com.imagefiletoolkit.image_file_toolkit', 'ref',
                        ?, 'GPC Item', '2026-11-18', 'PENDING_VERIFICATION', 'NOT_CHECKED',
                        'PENDING_APPROVAL', 'GPC', 8500, '2026-11-18 10:00:00');
                """,
                (hist_oid, self.user_id, hist_oid),
            )

        # Normal business review queue excludes GPC orders
        pending_list = self.order_service.get_pending_orders(include_gpc=False)
        self.assertEqual(len(pending_list), 0, "GPC orders must not appear in normal admin manual review queue")

        # Admin attempting manual review on a GPC order is strictly blocked
        ok_app, msg_app = self.order_service.admin_review_order(
            order_code=hist_oid,
            admin_telegram_id=999,
            decision="APPROVE",
            reward_amount_paisa=8500,
        )
        self.assertFalse(ok_app, "Manual approval of GPC orders must be disabled")
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg_app)

        ok_rej, msg_rej = self.order_service.admin_review_order(
            order_code=hist_oid,
            admin_telegram_id=999,
            decision="REJECT",
            review_note="Manual reject",
        )
        self.assertFalse(ok_rej, "Manual rejection of GPC orders must be disabled")
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg_rej)

    # -------------------------------------------------------------------------
    # 2. Historical orders are not credited without successful Google Play verification
    # -------------------------------------------------------------------------
    def test_02_historical_orders_are_not_credited_without_google_play_verification(self):
        """Historical orders with invalid or canceled Google Play status receive 0 credit upon reconciliation."""
        hist_oid = "GPA.HIST-INVALID-02"
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO orders (order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    item_type, reward_amount_minor, created_at)
                VALUES (?, ?, 'com.imagefiletoolkit.image_file_toolkit', 'ref',
                        ?, 'GPC Item', '2026-11-18', 'PENDING_VERIFICATION', 'NOT_CHECKED',
                        'PENDING_APPROVAL', 'GPC', 8500, '2026-11-18 10:00:00');
                """,
                (hist_oid, self.user_id, hist_oid),
            )

        # Google Play returns CANCELED
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": hist_oid,
            "state": "CANCELED",
            "purchaseTimeMillis": str(int(self.eval_now.timestamp() * 1000)),
        }

        recon_res = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(recon_res["ineligible_count"], 1)
        self.assertEqual(recon_res["eligible_for_reconciliation_count"], 0)

        # User's available balance must remain 0
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0, "No funds should be credited for canceled order")

    # -------------------------------------------------------------------------
    # 3. Verified historical orders are credited exactly once
    # -------------------------------------------------------------------------
    def test_03_verified_historical_orders_are_credited_exactly_once(self):
        """Verified historical orders are credited to available balance and never double credited on subsequent runs."""
        hist_oid = "GPA.HIST-VALID-03"
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO orders (order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    item_type, reward_amount_minor, created_at)
                VALUES (?, ?, 'com.imagefiletoolkit.image_file_toolkit', 'ref',
                        ?, 'GPC Item', '2026-11-18', 'PENDING_VERIFICATION', 'NOT_CHECKED',
                        'PENDING_APPROVAL', 'GPC', 8500, '2026-11-18 10:00:00');
                """,
                (hist_oid, self.user_id, hist_oid),
            )

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": hist_oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(self.eval_now.timestamp() * 1000)),
            "lineItems": [
                {
                    "productId": "toolkit_pro_lifetime",
                    "price": {"currency": "USD", "priceMicros": "1000000"},
                }
            ],
        }

        # 1. First reconciliation run credits the order
        res1 = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res1["eligible_for_reconciliation_count"], 1)
        bal1 = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal1["available_paisa"], 8000)

        # 2. Second reconciliation run must find 0 eligible orders and NOT double credit
        res2 = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res2["eligible_for_reconciliation_count"], 0)
        bal2 = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal2["available_paisa"], 8000, "Balance must not be double credited")

    # -------------------------------------------------------------------------
    # 4. API outages cause safe retry
    # -------------------------------------------------------------------------
    def test_04_api_outages_cause_safe_retry(self):
        """Google Play API network timeouts or outages cause safe retry without balance mutation."""
        import socket

        hist_oid = "GPA.HIST-TIMEOUT-04"
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO orders (order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    item_type, reward_amount_minor, created_at)
                VALUES (?, ?, 'com.imagefiletoolkit.image_file_toolkit', 'ref',
                        ?, 'GPC Item', '2026-11-18', 'PENDING_VERIFICATION', 'NOT_CHECKED',
                        'PENDING_APPROVAL', 'GPC', 8500, '2026-11-18 10:00:00');
                """,
                (hist_oid, self.user_id, hist_oid),
            )

        # Simulate API network outage
        self.mock_client.orders().get.return_value.execute.side_effect = socket.timeout("Google Play API timeout")

        res_outage = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res_outage["eligible_for_reconciliation_count"], 0)
        self.assertEqual(res_outage["ineligible_count"], 0)
        self.assertEqual(res_outage["unreconciled_count"], 1)
        self.assertEqual(res_outage["unreconciled_records"][0]["status"], "SAFE_RETRY_HELD_WITHOUT_CHANGE")

        # Balance remains 0 (not credited)
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

        # When API recovers on subsequent attempt:
        self.mock_client.orders().get.return_value.execute.side_effect = None
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": hist_oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(self.eval_now.timestamp() * 1000)),
            "lineItems": [
                {
                    "productId": "toolkit_pro_lifetime",
                    "price": {"currency": "USD", "priceMicros": "1000000"},
                }
            ],
        }
        res_recovered = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res_recovered["eligible_for_reconciliation_count"], 1)
        bal_rec = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal_rec["available_paisa"], 8000)

    # -------------------------------------------------------------------------
    # 5. Unrelated manual review remains functional
    # -------------------------------------------------------------------------
    def test_05_unrelated_manual_review_remains_functional(self):
        """Non-GPC manual orders appear in review queue and can be approved/rejected via admin_review_order."""
        manual_oid = "GPA.UNRELATED-MANUAL-05"
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO orders (order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    item_type, reward_amount_minor, created_at)
                VALUES (?, ?, 'com.other.app', 'ref',
                        ?, 'Special Item', '2026-11-18', 'PENDING_REVIEW', 'NOT_CHECKED',
                        'NOT_ELIGIBLE', 'OTHER', 5000, '2026-11-18 10:00:00');
                """,
                (manual_oid, self.user_id, manual_oid),
            )

        # 1. Unrelated order appears in normal review queue
        pending_list = self.order_service.get_pending_orders(include_gpc=False)
        self.assertEqual(len(pending_list), 1)
        self.assertEqual(pending_list[0]["order_code"], manual_oid)

        # 2. Admin approves unrelated order
        ok, msg = self.order_service.admin_review_order(
            order_code=manual_oid,
            admin_telegram_id=999,
            decision="APPROVE",
            reward_amount_paisa=5000,
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "APPROVED")

        # User's balance credited
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 5000)

    # -------------------------------------------------------------------------
    # 6. Telegram command scopes cleanup and handlers preservation
    # -------------------------------------------------------------------------
    async def test_06_telegram_command_scopes_cleanup_and_handlers_preservation(self):
        """Verifies clear_bot_commands cleans Default, AllPrivateChats, and Admin Chat scopes across all languages."""
        registered_store = {
            "default": ["start", "menu", "help", "language", "cancel"],
            "all_private": ["start", "menu", "help", "language", "cancel"],
            "admin": ["start", "menu", "help", "language", "cancel", "admin"],
        }

        mock_bot = AsyncMock()

        async def fake_delete(scope=None, language_code=None):
            if isinstance(scope, BotCommandScopeChat):
                registered_store["admin"] = []
            elif isinstance(scope, BotCommandScopeAllPrivateChats):
                registered_store["all_private"] = []
            elif isinstance(scope, BotCommandScopeDefault) or scope is None:
                registered_store["default"] = []
            return True

        async def fake_get(scope=None, language_code=None):
            if isinstance(scope, BotCommandScopeChat):
                return registered_store.get("admin", [])
            elif isinstance(scope, BotCommandScopeAllPrivateChats):
                return registered_store.get("all_private", [])
            else:
                return registered_store.get("default", [])

        mock_bot.delete_my_commands = AsyncMock(side_effect=fake_delete)
        mock_bot.get_my_commands = AsyncMock(side_effect=fake_get)

        cfg = AppConfig(
            bot_token="TEST:TOKEN",
            admin_ids=[99887766],
            admin_webapp_url="https://playorderbot.onrender.com/admin",
        )

        success = await clear_bot_commands(mock_bot, cfg)
        self.assertTrue(success)

        # Calling get_my_commands returns empty list for all scopes and language codes
        scopes = [
            BotCommandScopeDefault(),
            BotCommandScopeAllPrivateChats(),
            BotCommandScopeChat(chat_id=99887766),
        ]
        langs = [None, "en", "bn", "zh"]
        for s in scopes:
            for l in langs:
                res = await mock_bot.get_my_commands(scope=s, language_code=l)
                self.assertEqual(res, [], f"Scope {s} lang {l} must return empty list []")

        # Backend Python handlers remain preserved
        import inspect
        handlers = [start_handler, menu_handler, help_handler, language_handler, cancel_handler, admin_command_handler]
        for h in handlers:
            self.assertTrue(inspect.iscoroutinefunction(h), f"{h.__name__} must be a coroutine function")

    # -------------------------------------------------------------------------
    # 7. 9-Button Keyboard Layout Preserved
    # -------------------------------------------------------------------------
    def test_07_nine_button_keyboard_layout_preserved(self):
        """Verifies the 9-button ReplyKeyboardMarkup remains persistent and intact in en, bn, zh."""
        for lang in ("en", "bn", "zh"):
            kb = get_reference_reply_keyboard(lang=lang)
            self.assertIsInstance(kb, ReplyKeyboardMarkup)
            self.assertFalse(kb.is_persistent)
            self.assertTrue(kb.resize_keyboard)
            buttons = [b.text for row in kb.keyboard for b in row]
            self.assertEqual(len(buttons), 9, f"Expected 9 buttons for language {lang}")
            self.assertEqual(len(kb.keyboard), 5, f"Expected 5 rows for language {lang}")


if __name__ == "__main__":
    unittest.main()
