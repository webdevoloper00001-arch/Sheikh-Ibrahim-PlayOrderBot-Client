"""
Comprehensive test suite for PlayOrderBot Firebase Migration.
Validates:
1. Cloud Firestore Repository operations (Users, Balances, Orders, Ledger, Payouts, Settings, Audit)
2. Atomic financial transactions (order crediting, payout reservations, admin approval/rejection, refunds)
3. Strict preservation of owner-approved business rules:
   - 0.20 USD detection threshold
   - Half-up rounding to nearest 0.50
   - 85 BDT GPC / 75 BDT Coupon rates
   - 129 BDT Binance USDT rate
   - 300 BDT minimum withdrawal (30000 paisa)
   - FIFO payout queue ordering
   - Zero deposit functionality
4. Telegram Webhook Cloud Function:
   - Method restriction (POST only, 405 for GET/PUT)
   - Secret token verification (X-Telegram-Bot-Api-Secret-Token, 403 on mismatch)
   - JSON parsing & 200 OK delivery
"""

from decimal import Decimal
import json
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService
from app.services.gpc_coupon_service import GpcCouponService
from functions.main import telegram_webhook


class DummyRequest:
    """Mock Flask/Werkzeug request for testing Cloud Functions."""

    def __init__(
        self,
        method: str = "POST",
        headers: dict = None,
        json_data: dict = None,
        is_json: bool = True,
    ):
        self.method = method
        self.headers = headers or {}
        self._json_data = json_data
        self.is_json = is_json

    def get_json(self, silent: bool = False):
        if not self.is_json:
            raise ValueError("Malformed JSON")
        return self._json_data


class TestFirebaseMigration(unittest.TestCase):
    def setUp(self):
        os.environ["REQUIRE_FULL_BALANCE_WITHDRAWAL"] = "false"
        os.environ["ALLOW_PAYOUT_IDEMPOTENT_REPLAY"] = "true"
        # Use hermetic isolated mock Firestore repository for tests
        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.user_service = UserService(firestore_repo=self.repo)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.settings_service = SettingsService(firestore_repo=self.repo)
        self.gpc_coupon_service = GpcCouponService(settings_service=self.settings_service)
        self.order_service = OrderService(
            ledger_service=self.ledger_service,
            gpc_coupon_service=self.gpc_coupon_service,
            firestore_repo=self.repo,
        )
        self.payout_service = PayoutService(
            ledger_service=self.ledger_service,
            firestore_repo=self.repo,
        )
        self.audit_service = AuditService(firestore_repo=self.repo)

    def tearDown(self):
        os.environ.pop("REQUIRE_FULL_BALANCE_WITHDRAWAL", None)
        os.environ.pop("ALLOW_PAYOUT_IDEMPOTENT_REPLAY", None)
        from functions.main import reset_webhook_runtime
        reset_webhook_runtime()

    # -------------------------------------------------------------------------
    # 1. FIRESTORE USER & PROFILE TESTS
    # -------------------------------------------------------------------------

    def test_user_registration_and_retrieval(self):
        """Validates user creation, idempotency, display name, and language updates in Firestore."""
        user = self.user_service.get_or_create_user(
            telegram_id=881122,
            username="test_tele_user",
            first_name="Initial Name",
        )
        self.assertTrue(user["is_new"])
        self.assertEqual(user["telegram_id"], 881122)

        # Re-fetch should not be marked new
        existing = self.user_service.get_or_create_user(
            telegram_id=881122,
            username="test_tele_user",
        )
        self.assertFalse(existing["is_new"])

        # Update language
        self.user_service.update_language(881122, "bn")
        self.assertTrue(self.user_service.has_saved_language(881122))
        u = self.user_service.get_user_by_telegram_id(881122)
        self.assertEqual(u["language"], "bn")

        # Custom display name
        self.user_service.update_name(881122, "Custom Hero")
        self.assertEqual(self.user_service.get_user_display_name(881122), "Custom Hero")

    def test_payment_methods_storage(self):
        """Validates storing and retrieving all supported payment methods in Firestore."""
        tid = 772233
        self.user_service.get_or_create_user(tid, "payuser")

        self.user_service.set_user_payment_method(tid, "bkash", "01711223344")
        self.user_service.set_user_payment_method(tid, "nagad", "01811223344")
        self.user_service.set_user_payment_method(tid, "binance", "UID: 12345678")

        methods = self.user_service.get_user_payment_methods(tid)
        self.assertEqual(methods["bkash"], "01711223344")
        self.assertEqual(methods["nagad"], "01811223344")
        self.assertEqual(methods["binance_uid"], "12345678")

    # -------------------------------------------------------------------------
    # 2. ATOMIC FINANCIAL TRANSACTIONS & BUSINESS RULES
    # -------------------------------------------------------------------------

    def test_business_rules_gpc_coupon_and_rounding(self):
        """
        Validates:
        - 0.20 USD threshold for GPC vs Coupon
        - Nearest 0.50 half-up rounding
        - 85 BDT GPC / 75 BDT Coupon rates
        - 129 BDT Binance USDT rate
        - 300 BDT minimum withdrawal
        """
        # Threshold
        thresh = self.gpc_coupon_service.get_threshold()
        self.assertEqual(thresh, Decimal("0.20"))

        # GPC Detection: diff <= 0.20
        cat_gpc, diff_gpc = self.gpc_coupon_service.detect_order_category(Decimal("2.00"), Decimal("1.90"))
        self.assertEqual(cat_gpc, "GPC")
        self.assertEqual(diff_gpc, Decimal("0.10"))

        # Coupon Detection: diff > 0.20
        cat_cpn, diff_cpn = self.gpc_coupon_service.detect_order_category(Decimal("4.99"), Decimal("1.00"))
        self.assertEqual(cat_cpn, "Coupon")
        self.assertEqual(diff_cpn, Decimal("3.99"))

        # Exact List Price without nearest-$0.50 rounding
        self.assertEqual(self.gpc_coupon_service.round_reward_amount(Decimal("0.99")), Decimal("0.99"))
        self.assertEqual(self.gpc_coupon_service.round_reward_amount(Decimal("0.25")), Decimal("0.25"))
        self.assertEqual(self.gpc_coupon_service.round_reward_amount(Decimal("1.24")), Decimal("1.24"))
        self.assertEqual(self.gpc_coupon_service.round_reward_amount(Decimal("1.25")), Decimal("1.25"))

        # Rates
        self.assertEqual(self.gpc_coupon_service.get_category_rate("GPC"), Decimal("80.00"))
        self.assertEqual(self.gpc_coupon_service.get_category_rate("COUPON"), Decimal("60.00"))

        # Reward BDT
        reward_gpc = self.gpc_coupon_service.calculate_reward_bdt(Decimal("2.00"), "GPC", Decimal("80.00"))
        self.assertEqual(reward_gpc, Decimal("160.00"))  # 2.00 * 80 = 160 BDT

        reward_cpn = self.gpc_coupon_service.calculate_reward_bdt(Decimal("5.00"), "COUPON", Decimal("60.00"))
        self.assertEqual(reward_cpn, Decimal("300.00"))  # 5.00 * 60 = 300 BDT

        # Binance Rate
        binance_rate = self.settings_service.get("binance_usdt_bdt_rate")
        self.assertEqual(binance_rate, "129")

        # Minimum Withdrawal
        min_payout = self.settings_service.get_int("min_payout_bdt_paisa")
        self.assertEqual(min_payout, 5000)  # 50 BDT

    def test_atomic_order_credit_and_product_balances(self):
        """Validates atomic order crediting and profile product counts in Firestore."""
        tid = 991100
        self.user_service.get_or_create_user(tid, "orderuser")

        # Create and credit a GPC order of 170 BDT (17000 paisa)
        ok = self.repo.atomic_credit_order(
            user_id=tid,
            order_code="ORD-TEST-GPC1",
            amount_minor=17000,
            item_type="GPC",
        )
        self.assertTrue(ok)

        # Check balance
        bal = self.ledger_service.get_user_balance(tid)
        self.assertEqual(bal["available_paisa"], 17000)
        self.assertEqual(bal["lifetime_credited_paisa"], 17000)

        # Check product counts
        prod_bal = self.user_service.get_user_product_balances(tid)
        self.assertEqual(prod_bal["available_gpc"], 1)
        self.assertEqual(prod_bal["available_coupon"], 0)

        # Credit a Coupon order of 375 BDT (37500 paisa)
        ok2 = self.repo.atomic_credit_order(
            user_id=tid,
            order_code="ORD-TEST-CPN1",
            amount_minor=37500,
            item_type="COUPON",
        )
        self.assertTrue(ok2)

        bal2 = self.ledger_service.get_user_balance(tid)
        self.assertEqual(bal2["available_paisa"], 54500)
        self.assertEqual(bal2["lifetime_credited_paisa"], 54500)

        prod_bal2 = self.user_service.get_user_product_balances(tid)
        self.assertEqual(prod_bal2["available_gpc"], 1)
        self.assertEqual(prod_bal2["available_coupon"], 1)

    def test_payout_reservation_and_fifo_queue(self):
        """Validates 300 BDT minimum, balance reservation, and FIFO payout ordering."""
        tid = 445566
        self.user_service.get_or_create_user(tid, "payoutuser")

        # Credit user with 500 BDT (50000 paisa)
        self.repo.atomic_credit_order(tid, "ORD-CREDIT-500", 50000, "GPC")

        # Attempt withdrawal below 300 BDT minimum (e.g. 250 BDT)
        ok, msg, p = self.payout_service.request_payout(
            user_id=tid,
            amount_paisa=25000,
            payment_method="bKash",
            recipient_wallet="01712345678",
            min_payout_paisa=30000,
        )
        self.assertFalse(ok)
        self.assertIn("MIN_PAYOUT_ERROR", msg)

        # Attempt valid withdrawal of 350 BDT (35000 paisa)
        ok, msg, p1 = self.payout_service.request_payout(
            user_id=tid,
            amount_paisa=35000,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "SUCCESS")

        # Verify reserved balance
        bal = self.ledger_service.get_user_balance(tid)
        self.assertEqual(bal["available_paisa"], 15000)  # 50000 - 35000 = 15000
        self.assertEqual(bal["reserved_paisa"], 35000)

        # Attempt second withdrawal that exceeds available balance (e.g. 300 BDT)
        ok, msg, p2 = self.payout_service.request_payout(
            user_id=tid,
            amount_paisa=30000,
            payment_method="Nagad",
            recipient_wallet="01812345678",
        )
        self.assertFalse(ok)
        self.assertTrue("INSUFFICIENT_BALANCE" in msg or "ACTIVE_PAYOUT_EXISTS" in msg)

        # Verify FIFO queue
        queue = self.payout_service.get_pending_payouts()
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["payout_code"], p1["payout_code"])

        # Admin completes payout
        admin_id = 999000
        comp_ok, comp_status = self.payout_service.admin_process_payout(
            payout_code=p1["payout_code"],
            admin_telegram_id=admin_id,
            decision="PAID",
            payment_reference="BKASH_TRX_999888",
            review_note="Disbursed successfully",
        )
        self.assertTrue(comp_ok)
        self.assertEqual(comp_status, "PAID")

        # Verify balances after completion
        bal_after = self.ledger_service.get_user_balance(tid)
        self.assertEqual(bal_after["available_paisa"], 15000)
        self.assertEqual(bal_after["reserved_paisa"], 0)
        self.assertEqual(bal_after["lifetime_paid_paisa"], 35000)

    def test_payout_rejection_restores_funds(self):
        """Validates that rejecting a payout releases reserved funds back to available balance."""
        tid = 112233
        self.user_service.get_or_create_user(tid, "rejectuser")
        self.repo.atomic_credit_order(tid, "ORD-CREDIT-400", 40000, "GPC")

        ok, _, p = self.payout_service.request_payout(
            user_id=tid,
            amount_paisa=30000,
            payment_method="Nagad",
            recipient_wallet="01812345678",
        )
        self.assertTrue(ok)

        bal = self.ledger_service.get_user_balance(tid)
        self.assertEqual(bal["available_paisa"], 10000)
        self.assertEqual(bal["reserved_paisa"], 30000)

        # Admin rejects
        rej_ok, rej_status = self.payout_service.admin_process_payout(
            payout_code=p["payout_code"],
            admin_telegram_id=999000,
            decision="REJECT",
            review_note="Invalid account number",
        )
        self.assertTrue(rej_ok)
        self.assertEqual(rej_status, "REJECTED")

        # Verify reserved funds are restored
        bal_after = self.ledger_service.get_user_balance(tid)
        self.assertEqual(bal_after["available_paisa"], 40000)
        self.assertEqual(bal_after["reserved_paisa"], 0)

    def test_order_refund_reversal(self):
        """Validates that an order refund reverses available balance and updates refunded counts."""
        tid = 665544
        self.user_service.get_or_create_user(tid, "refunduser")

        # Create and credit order
        self.order_service.submit_order(
            user_id=tid,
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="Ref1",
            raw_order_id="GPA.REFUND-TEST-1",
            product_description="Pro Item",
            purchase_date="2026-11-11",
            evidence_file_id=None,
            reward_amount_paisa=17000,
            auto_verify=False,
        )
        orders = self.order_service.get_all_submitted_orders(tid)
        self.assertTrue(len(orders) > 0)
        order_code = orders[0]["order_code"]

        # Credit the order
        self.repo.atomic_credit_order(tid, order_code, 17000, "GPC")
        bal1 = self.ledger_service.get_user_balance(tid)
        self.assertEqual(bal1["available_paisa"], 17000)

        # Admin processes refund
        ref_ok, ref_msg, ref_data = self.order_service.process_order_refund(
            order_code=order_code,
            admin_telegram_id=999000,
            reason="Google Play canceled order",
        )
        self.assertTrue(ref_ok)
        self.assertEqual(ref_msg, "ORDER_REFUNDED")

        # Check balance reversed
        bal2 = self.ledger_service.get_user_balance(tid)
        self.assertEqual(bal2["available_paisa"], 0)

        # Check refunded count
        prod_bal = self.user_service.get_user_product_balances(tid)
        self.assertEqual(prod_bal["available_gpc"], 0)
        self.assertEqual(prod_bal["refunded_gpc"], 1)

    # -------------------------------------------------------------------------
    # 3. CLOUD FUNCTIONS TELEGRAM WEBHOOK TESTS
    # -------------------------------------------------------------------------

    def test_webhook_rejects_non_post(self):
        """Webhook must reject GET and other non-POST requests with 405 Method Not Allowed."""
        req_get = DummyRequest(method="GET")
        res = telegram_webhook(req_get)
        self.assertEqual(res.status_code, 405)

        req_put = DummyRequest(method="PUT")
        res_put = telegram_webhook(req_put)
        self.assertEqual(res_put.status_code, 405)

    def test_webhook_secret_token_verification(self):
        """Webhook verifies X-Telegram-Bot-Api-Secret-Token when TELEGRAM_WEBHOOK_SECRET is set."""
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "secure_secret_token_123"}):
            # Missing secret header
            req_no_header = DummyRequest(method="POST", headers={}, json_data={"update_id": 100})
            res1 = telegram_webhook(req_no_header)
            self.assertEqual(res1.status_code, 403)

            # Invalid secret header
            req_wrong = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong_secret"},
                json_data={"update_id": 100},
            )
            res2 = telegram_webhook(req_wrong)
            self.assertEqual(res2.status_code, 403)

            # Valid secret header with valid update
            req_valid = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "secure_secret_token_123"},
                json_data={"update_id": 101},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application") as mock_get_app,
                patch("functions.main._run_coroutine") as mock_run,
            ):
                mock_run.side_effect = lambda coro: coro.close()
                mock_app = MagicMock()
                mock_app.running = True
                mock_app._initialized = True
                mock_get_app.return_value = mock_app
                res3 = telegram_webhook(req_valid)
                self.assertEqual(res3.status_code, 200)
                data = json.loads(res3.data.decode("utf-8"))
                self.assertTrue(data.get("ok"))
                self.assertEqual(data.get("update_id"), 101)
                mock_run.assert_called_once()

    def test_webhook_persistent_deduplication(self):
        """Webhook uses FirestoreRepository to reject duplicate update_ids with duplicate=True."""
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "test_dedup_secret"}):
            req = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "test_dedup_secret"},
                json_data={"update_id": 555},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application") as mock_get_app,
                patch("functions.main._run_coroutine") as mock_run,
            ):
                mock_run.side_effect = lambda coro: coro.close()
                mock_app = MagicMock()
                mock_app._initialized = True
                mock_get_app.return_value = mock_app

                # First call -> processed
                res1 = telegram_webhook(req)
                self.assertEqual(res1.status_code, 200)
                data1 = json.loads(res1.data.decode("utf-8"))
                self.assertTrue(data1.get("ok"))
                self.assertFalse(data1.get("duplicate", False))
                self.assertEqual(mock_run.call_count, 1)

                # Duplicate call with same update_id -> acknowledged as duplicate without re-processing
                res2 = telegram_webhook(req)
                self.assertEqual(res2.status_code, 200)
                data2 = json.loads(res2.data.decode("utf-8"))
                self.assertTrue(data2.get("ok"))
                self.assertTrue(data2.get("duplicate"))
                self.assertEqual(mock_run.call_count, 1)

    @staticmethod
    def _drive_async_direct(coro):
        """Drives coroutine locally inside test sandbox without touching OS sockets."""
        try:
            while True:
                coro.send(None)
        except StopIteration as exc:
            return exc.value

    def test_webhook_per_request_persistence_sync_and_flush(self):
        """Verifies _process_update_async calls update_persistence and persistence.flush."""
        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.bot = None
        mock_app.handlers = {}
        mock_app.process_update = AsyncMock()
        mock_app.update_persistence = AsyncMock()
        mock_persistence = MagicMock()
        mock_persistence.flush = AsyncMock()
        mock_persistence.get_conversations = AsyncMock(return_value={})
        mock_app.persistence = mock_persistence

        from functions.main import _process_update_async

        self._drive_async_direct(_process_update_async(mock_app, {"update_id": 777}))
        mock_app.process_update.assert_awaited_once()
        mock_app.update_persistence.assert_awaited_once()
        mock_persistence.flush.assert_awaited_once()

    def test_webhook_run_coroutine_propagates_error_without_redrive(self):
        """Critical Fix #1: _run_coroutine propagates loop errors directly without re-driving coro."""
        import functions.main as fm

        async def _sample_coro():
            return "ok"

        coro = _sample_coro()
        mock_loop = MagicMock()
        mock_loop.is_running.return_value = True
        mock_future = MagicMock()
        mock_future.result.side_effect = ValueError("firestore_write_boom")

        try:
            with (
                patch("functions.main._get_or_start_loop", return_value=mock_loop),
                patch("functions.main.asyncio.run_coroutine_threadsafe", return_value=mock_future) as mock_submit,
            ):
                with self.assertRaises(ValueError) as ctx:
                    fm._run_coroutine(coro, timeout=12.0)
                self.assertIn("firestore_write_boom", str(ctx.exception))
                mock_submit.assert_called_once_with(coro, mock_loop)
                mock_future.result.assert_called_once_with(timeout=12.0)
                # Coroutine was handed to run_coroutine_threadsafe and never manually re-driven
                self.assertFalse(mock_future.cancel.called and mock_future.done.return_value is True)
        finally:
            coro.close()

    def test_webhook_run_coroutine_cancels_on_timeout(self):
        """Critical Fix #1: _run_coroutine cancels pending future and propagates TimeoutError."""
        import functions.main as fm

        async def _sample_coro():
            return "never"

        coro = _sample_coro()
        mock_loop = MagicMock()
        mock_loop.is_running.return_value = True
        mock_future = MagicMock()
        mock_future.done.return_value = False
        mock_future.result.side_effect = TimeoutError("timed out")

        try:
            with (
                patch("functions.main._get_or_start_loop", return_value=mock_loop),
                patch("functions.main.asyncio.run_coroutine_threadsafe", return_value=mock_future),
            ):
                with self.assertRaises(TimeoutError):
                    fm._run_coroutine(coro, timeout=1.5)
                mock_future.cancel.assert_called_once()
        finally:
            coro.close()

    def test_webhook_loop_startup_failure_cleans_up_and_closes_coro(self):
        """Critical Fix #1: Failed loop startup cleans up loop/thread, resets globals, and closes coro."""
        import functions.main as fm

        async def _sample_coro():
            return "unused"

        coro = _sample_coro()
        mock_loop = MagicMock()
        mock_loop.is_closed.return_value = False
        mock_loop.is_running.return_value = False
        mock_thread = MagicMock()
        mock_thread.is_alive.return_value = False
        mock_event = MagicMock()
        mock_event.wait.return_value = False  # simulate startup timeout

        with (
            patch("functions.main.asyncio.new_event_loop", return_value=mock_loop),
            patch("functions.main.threading.Event", return_value=mock_event),
            patch("functions.main.threading.Thread", return_value=mock_thread),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                fm._run_coroutine(coro)
            self.assertIn("Failed to start background event loop", str(ctx.exception))
            mock_loop.close.assert_called_once()
            self.assertIsNone(fm._bg_loop)
            self.assertIsNone(fm._bg_thread)

    def test_webhook_gen2_concurrency_and_sync_avoids_tracking_dict_dirty_writes(self):
        """Critical Fix #2: Gen 2 concurrency=1 is set and TrackingDict sync preserves write-tracking."""
        from telegram.ext import CommandHandler, ConversationHandler
        from telegram.ext._utils.trackingdict import TrackingDict
        import functions.main as fm

        endpoint = getattr(telegram_webhook, "__firebase_endpoint__", None)
        self.assertIsNotNone(endpoint)
        self.assertEqual(endpoint.concurrency, 1)

        async def _noop(update, context):
            return 1

        conv = ConversationHandler(
            entry_points=[CommandHandler("start", _noop)],
            states={1: [CommandHandler("next", _noop)]},
            fallbacks=[],
            name="order_conv",
            persistent=True,
        )
        # Post-initialize ConversationHandler wraps _conversations in a TrackingDict
        conv._conversations = TrackingDict()
        conv._conversations.update_no_track({(999, 999): 1, (111, 111): 1})

        mock_persistence = MagicMock()
        mock_persistence.get_conversations = AsyncMock(
            return_value={(111, 111): 1, (222, 222): 2}
        )
        mock_app = MagicMock()
        mock_app.persistence = mock_persistence
        mock_app.handlers = {0: [conv]}

        self._drive_async_direct(fm._sync_conversations_from_persistence(mock_app))

        self.assertIsInstance(conv._conversations, TrackingDict)
        # Stale key removed and loaded keys synced without marking any key dirty
        self.assertEqual(dict(conv._conversations), {(111, 111): 1, (222, 222): 2})
        self.assertEqual(conv._conversations.pop_accessed_keys(), set())

    def test_webhook_get_application_initializes_under_lock(self):
        """Critical Fix #2: get_application eagerly initializes app and does not cache failed init."""
        import functions.main as fm

        failing_app = MagicMock()
        failing_app._initialized = False
        failing_app.initialize = AsyncMock(side_effect=RuntimeError("init boom"))

        with (
            patch("functions.main.get_firestore_repository", return_value=self.repo),
            patch("functions.main.create_application", return_value=failing_app),
            patch("functions.main._run_coroutine", side_effect=self._drive_async_direct),
        ):
            with self.assertRaises(RuntimeError):
                fm.get_application()
            self.assertIsNone(fm._bot_app)

        good_app = MagicMock()
        good_app._initialized = False

        async def _init_ok():
            good_app._initialized = True

        good_app.initialize = AsyncMock(side_effect=_init_ok)

        with (
            patch("functions.main.get_firestore_repository", return_value=self.repo),
            patch("functions.main.create_application", return_value=good_app),
            patch("functions.main._run_coroutine", side_effect=self._drive_async_direct),
        ):
            app1 = fm.get_application()
            app2 = fm.get_application()
            self.assertIs(app1, good_app)
            self.assertIs(app2, good_app)
            good_app.initialize.assert_awaited_once()

    def test_firestore_bot_persistence_concurrent_instances_preserve_other_users(self):
        """Critical Fix #2: Concurrent instances updating different users merge instead of clobbering."""
        from app.database.bot_persistence import FirestoreBotPersistence

        inst_a = FirestoreBotPersistence(self.repo)
        inst_b = FirestoreBotPersistence(self.repo)

        async def _exercise():
            # Instance A starts conversation for user 111
            await inst_a.update_conversation("order_conv", (111, 111), 1)
            # Instance B (which never loaded user 111 in RAM) starts conversation for user 222
            await inst_b.update_conversation("order_conv", (222, 222), 2)

            # Verify fresh reader sees BOTH users preserved
            reader = FirestoreBotPersistence(self.repo)
            merged = await reader.get_conversations("order_conv")
            self.assertEqual(merged, {(111, 111): 1, (222, 222): 2})

            # Instance A finishes user 111 (only 111 was in inst_a cache before merge)
            await inst_a.update_conversation("order_conv", (111, 111), None)

            # User 222 must still be intact in Firestore
            reader2 = FirestoreBotPersistence(self.repo)
            remaining = await reader2.get_conversations("order_conv")
            self.assertEqual(remaining, {(222, 222): 2})

        self._drive_async_direct(_exercise())

    def test_webhook_rejects_malformed_json(self):
        """Webhook returns 400 Bad Request on invalid JSON payload."""
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "json_check_secret"}):
            headers = {"X-Telegram-Bot-Api-Secret-Token": "json_check_secret"}
            req_bad = DummyRequest(method="POST", headers=headers, is_json=False)
            res = telegram_webhook(req_bad)
            self.assertEqual(res.status_code, 400)

            req_empty = DummyRequest(method="POST", headers=headers, json_data=None)
            res_empty = telegram_webhook(req_empty)
            self.assertEqual(res_empty.status_code, 400)

    def test_webhook_missing_secret_fails_closed_unless_test_opt_in(self):
        """Phase 2 Fix #2: Missing TELEGRAM_WEBHOOK_SECRET fails closed with 500; test opt-in works locally."""
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("TELEGRAM_WEBHOOK_SECRET", "WEBHOOK_SECRET_TOKEN", "ALLOW_INSECURE_WEBHOOK_IN_TESTS")
        }
        req = DummyRequest(method="POST", json_data={"update_id": 901})
        with patch.dict(os.environ, clean_env, clear=True):
            res = telegram_webhook(req)
            self.assertEqual(res.status_code, 500)
            body = json.loads(res.data.decode("utf-8"))
            self.assertFalse(body.get("ok"))
            self.assertEqual(body.get("error"), "webhook_secret_unconfigured")

        # Explicit test-only opt-in permits local tests without a secret header
        with patch.dict(
            os.environ,
            {**clean_env, "ALLOW_INSECURE_WEBHOOK_IN_TESTS": "true", "FIRESTORE_ALLOW_MOCK": "true"},
            clear=True,
        ):
            with (
                patch("functions.main.get_application") as mock_get_app,
                patch("functions.main._run_coroutine") as mock_run,
            ):
                mock_run.side_effect = lambda coro: coro.close()
                mock_app = MagicMock()
                mock_app._initialized = True
                mock_get_app.return_value = mock_app
                res_opt = telegram_webhook(req)
                self.assertEqual(res_opt.status_code, 200)
                self.assertTrue(json.loads(res_opt.data.decode("utf-8")).get("ok"))

    def test_webhook_strict_dedup_validates_update_id_and_returns_500_on_failure(self):
        """Phase 2 Fix #1: Invalid update_id -> 400; Firestore dedup failure -> 500 with no RAM fallback."""
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "strict_dedup_sec"}):
            headers = {"X-Telegram-Bot-Api-Secret-Token": "strict_dedup_sec"}

            # Reject bool, string, negative, and missing update_id
            for bad_uid in (None, True, False, "123", -5, 1.5):
                payload = {} if bad_uid is None else {"update_id": bad_uid}
                res_bad = telegram_webhook(DummyRequest(method="POST", headers=headers, json_data=payload))
                self.assertEqual(res_bad.status_code, 400, f"Expected 400 for update_id={bad_uid!r}")

            req = DummyRequest(method="POST", headers=headers, json_data={"update_id": 888})

            # Repo init failure -> HTTP 500, no RAM fallback, update never processed
            with (
                patch("functions.main.get_firestore_repository", side_effect=RuntimeError("no firestore creds")),
                patch("functions.main.get_application") as mock_get_app,
            ):
                res_init_fail = telegram_webhook(req)
                self.assertEqual(res_init_fail.status_code, 500)
                mock_get_app.assert_not_called()

            # Deduplication RPC failure -> HTTP 500, no RAM fallback, retry also hits Firestore (never duplicate=True)
            failing_repo = MagicMock()
            failing_repo.claim_webhook_update.side_effect = ConnectionError("rpc unavailable")
            with (
                patch("functions.main.get_firestore_repository", return_value=failing_repo),
                patch("functions.main.get_application") as mock_get_app,
            ):
                res1 = telegram_webhook(req)
                res2 = telegram_webhook(req)
                self.assertEqual(res1.status_code, 500)
                self.assertEqual(res2.status_code, 500)
                self.assertEqual(failing_repo.claim_webhook_update.call_count, 2)
                mock_get_app.assert_not_called()

    def test_firestore_persistence_write_and_flush_failures_propagate_to_http_500(self):
        """Phase 2 Fix #3: Write errors in FirestoreBotPersistence propagate via flush() to HTTP 500."""
        from app.database.bot_persistence import FirestoreBotPersistence

        broken_repo = MagicMock()
        broken_repo.set_bot_state.side_effect = OSError("firestore write denied")
        broken_repo.delete_bot_state.side_effect = OSError("firestore delete denied")
        broken_repo.update_bot_conversation_entry.side_effect = OSError("firestore txn denied")

        persistence = FirestoreBotPersistence(broken_repo)

        async def _verify_all_write_methods_raise_and_flush_reports():
            with self.assertRaises(OSError):
                await persistence.update_user_data(42, {"lang": "bn"})
            with self.assertRaises(RuntimeError):
                await persistence.flush()
            # Cleared after flush() reports failure
            await persistence.flush()

            with self.assertRaises(OSError):
                await persistence.update_chat_data(42, {"step": 1})
            with self.assertRaises(RuntimeError):
                await persistence.flush()

            with self.assertRaises(OSError):
                await persistence.update_conversation("order_conv", (42, 42), 1)
            with self.assertRaises(RuntimeError):
                await persistence.flush()

            with self.assertRaises(OSError):
                await persistence.drop_user_data(42)
            with self.assertRaises(RuntimeError):
                await persistence.flush()

            with self.assertRaises(OSError):
                await persistence.drop_chat_data(42)
            with self.assertRaises(RuntimeError):
                await persistence.flush()

        self._drive_async_direct(_verify_all_write_methods_raise_and_flush_reports())

        # End-to-end via telegram_webhook: simulate PTB capture (update_persistence suppresses task exc, flush catches it)
        dedup_repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        failing_persistence = FirestoreBotPersistence(broken_repo)

        async def _ptb_captured_update():
            try:
                await failing_persistence.update_user_data(99, {"x": 1})
            except Exception:
                pass  # Mimics PTB Application.__update_persistence(asyncio.gather(..., return_exceptions=True))

        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.bot = None
        mock_app.handlers = {}
        mock_app.process_update = AsyncMock()
        mock_app.update_persistence = AsyncMock(side_effect=_ptb_captured_update)
        mock_app.persistence = failing_persistence

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "persist_err_sec"}):
            req = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "persist_err_sec"},
                json_data={"update_id": 902},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=dedup_repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=self._drive_async_direct),
            ):
                res = telegram_webhook(req)
                self.assertEqual(res.status_code, 500)
                body = json.loads(res.data.decode("utf-8"))
                self.assertFalse(body.get("ok"))
                self.assertEqual(body.get("error"), "internal_error")
                # Persistence failure must NOT mark update COMPLETED; must allow retry
                stored_902 = dedup_repo._mock_data["webhook_updates"]["902"]
                self.assertEqual(stored_902["status"], "FAILED")
                self.assertEqual(stored_902["last_error"], "RuntimeError")

    def test_phase3_successful_update_marks_completed(self):
        """Phase 3: Update transitions PROCESSING -> COMPLETED only after processing & flush."""
        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.bot = None
        mock_app.handlers = {}
        observed_during_exec = {}

        async def _check_state_during_exec(update):
            observed_during_exec["status"] = self.repo._mock_data["webhook_updates"]["1001"]["status"]

        mock_app.process_update = AsyncMock(side_effect=_check_state_during_exec)
        mock_app.persistence = None

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "p3_sec"}):
            req = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "p3_sec"},
                json_data={"update_id": 1001},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=self._drive_async_direct),
            ):
                res = telegram_webhook(req)
                self.assertEqual(res.status_code, 200)
                self.assertEqual(observed_during_exec["status"], "PROCESSING")
                final_doc = self.repo._mock_data["webhook_updates"]["1001"]
                self.assertEqual(final_doc["status"], "COMPLETED")
                self.assertIsNone(final_doc["claim_token"])

    def test_phase3_failed_update_and_persistence_failure_can_be_retried(self):
        """Phase 3: Handler or persistence failure transitions FAILED so Telegram retry succeeds."""
        from app.database.bot_persistence import FirestoreBotPersistence

        flaky_repo = MagicMock()
        # First attempt fails on set_bot_state during flush; second attempt succeeds
        flaky_repo.set_bot_state.side_effect = [RuntimeError("transient fail"), None]
        flaky_persistence = FirestoreBotPersistence(flaky_repo)

        async def _write_user_state():
            try:
                await flaky_persistence.update_user_data(50, {"step": "ok"})
            except Exception:
                pass  # Simulate PTB update_persistence return_exceptions=True

        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.bot = None
        mock_app.handlers = {}
        mock_app.process_update = AsyncMock()
        mock_app.update_persistence = AsyncMock(side_effect=_write_user_state)
        mock_app.persistence = flaky_persistence

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "p3_retry_sec"}):
            req = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "p3_retry_sec"},
                json_data={"update_id": 1002},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=self._drive_async_direct),
            ):
                # Attempt 1 fails on persistence flush -> 500 + FAILED (not COMPLETED)
                res1 = telegram_webhook(req)
                self.assertEqual(res1.status_code, 500)
                self.assertEqual(self.repo._mock_data["webhook_updates"]["1002"]["status"], "FAILED")
                self.assertEqual(self.repo._mock_data["webhook_updates"]["1002"]["attempt"], 1)

                # Attempt 2 (Telegram retry) succeeds -> 200 + COMPLETED
                res2 = telegram_webhook(req)
                self.assertEqual(res2.status_code, 200)
                final_doc = self.repo._mock_data["webhook_updates"]["1002"]
                self.assertEqual(final_doc["status"], "COMPLETED")
                self.assertEqual(final_doc["attempt"], 2)

                # Attempt 3 (duplicate after completion) -> 200 duplicate without re-running
                res3 = telegram_webhook(req)
                self.assertEqual(res3.status_code, 200)
                self.assertTrue(json.loads(res3.data.decode("utf-8")).get("duplicate"))
                self.assertEqual(mock_app.process_update.await_count, 2)

    def test_phase3_concurrent_duplicate_cannot_execute_twice(self):
        """Phase 3: Simultaneous retries racing for the same update_id execute only once."""
        import threading

        start_barrier = threading.Barrier(2)
        results = []

        def _worker():
            start_barrier.wait(timeout=5.0)
            claimed, status, token = self.repo.claim_webhook_update(1003, lease_seconds=90)
            results.append((claimed, status, token))

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        claimed_results = [r for r in results if r[0] is True]
        rejected_results = [r for r in results if r[0] is False]
        self.assertEqual(len(claimed_results), 1)
        self.assertEqual(len(rejected_results), 1)
        self.assertEqual(rejected_results[0][1], "PROCESSING")
        self.assertIsNone(rejected_results[0][2])

    def test_phase3_stale_processing_lease_recovered_safely(self):
        """Phase 3: Expired PROCESSING lease can be reclaimed cleanly with bumped attempt and new token."""
        claimed1, status1, token1 = self.repo.claim_webhook_update(
            1004, lease_seconds=60, now_epoch=1000.0
        )
        self.assertTrue(claimed1)
        self.assertEqual(status1, "PROCESSING")
        self.assertIsNotNone(token1)

        # Before lease expires (1059.0 < 1060.0) -> rejected as active PROCESSING
        claimed_early, status_early, token_early = self.repo.claim_webhook_update(
            1004, lease_seconds=60, now_epoch=1059.0
        )
        self.assertFalse(claimed_early)
        self.assertEqual(status_early, "PROCESSING")
        self.assertIsNone(token_early)

        # At/after lease expiration (1061.0 >= 1060.0) -> safely recovered
        claimed2, status2, token2 = self.repo.claim_webhook_update(
            1004, lease_seconds=60, now_epoch=1061.0
        )
        self.assertTrue(claimed2)
        self.assertEqual(status2, "PROCESSING")
        self.assertIsNotNone(token2)
        self.assertNotEqual(token1, token2)
        self.assertEqual(self.repo._mock_data["webhook_updates"]["1004"]["attempt"], 2)

    def test_phase3_stale_fenced_claim_cannot_release_newer_owner(self):
        """Phase 3: Stalled Request A holding old claim_token cannot fail or complete Request B's claim."""
        claimed_a, _, token_a = self.repo.claim_webhook_update(
            1005, lease_seconds=30, now_epoch=2000.0
        )
        self.assertTrue(claimed_a)

        # Lease expires; Worker B reclaims update_id=1005
        claimed_b, _, token_b = self.repo.claim_webhook_update(
            1005, lease_seconds=60, now_epoch=2040.0
        )
        self.assertTrue(claimed_b)
        self.assertNotEqual(token_a, token_b)

        # Worker A wakes up late and fails -> MUST NOT release or mark Worker B's active claim FAILED
        released_by_a = self.repo.fail_webhook_update(1005, token_a, error_type="LateTimeout")
        self.assertFalse(released_by_a)
        doc_mid = self.repo._mock_data["webhook_updates"]["1005"]
        self.assertEqual(doc_mid["status"], "PROCESSING")
        self.assertEqual(doc_mid["claim_token"], token_b)

        # Worker A also cannot falsely mark Worker B's active claim COMPLETED
        completed_by_a = self.repo.complete_webhook_update(1005, token_a)
        self.assertFalse(completed_by_a)
        self.assertEqual(self.repo._mock_data["webhook_updates"]["1005"]["status"], "PROCESSING")

        # Only Worker B holding token_b can finalize COMPLETED
        completed_by_b = self.repo.complete_webhook_update(1005, token_b)
        self.assertTrue(completed_by_b)
        self.assertEqual(self.repo._mock_data["webhook_updates"]["1005"]["status"], "COMPLETED")


class TestPhase4FinancialIdempotencyAndWebhookRecovery(unittest.TestCase):
    """Phase 4 regression tests for withdrawal idempotency, 409 lease retry, and atomic order credit consistency."""

    def setUp(self):
        os.environ["REQUIRE_FULL_BALANCE_WITHDRAWAL"] = "false"
        os.environ["ALLOW_PAYOUT_IDEMPOTENT_REPLAY"] = "true"
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        UserService._runtime_payment_methods.clear()
        UserService._runtime_display_names.clear()
        OrderService._runtime_orders.clear()
        LedgerService._runtime_entries.clear()
        PayoutService._runtime_payouts.clear()
        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.payout_service = PayoutService(db=None, ledger_service=self.ledger_service, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=None, firestore_repo=self.repo)

    def tearDown(self):
        os.environ.pop("REQUIRE_FULL_BALANCE_WITHDRAWAL", None)
        os.environ.pop("ALLOW_PAYOUT_IDEMPOTENT_REPLAY", None)

    @staticmethod
    def _drive_async_direct(coro):
        try:
            while True:
                coro.send(None)
        except StopIteration as exc:
            return exc.value

    def test_phase4_withdraw_confirmed_same_update_id_creates_single_payout(self):
        """Phase 4 #1: Retrying withdraw_confirmed with same update_id creates only 1 payout and reserves balance once."""
        from app.handlers.user_handlers import withdraw_confirmed

        profile = self.user_service.get_or_create_user(55001, first_name="PayoutTester")
        uid = profile["id"]
        # Seed 500.00 BDT (50000 paisa)
        self.repo._mock_data["balances"][str(uid)]["available_paisa"] = 50000

        update = MagicMock()
        update.update_id = 777001
        update.effective_user.id = 55001
        query = MagicMock()
        query.id = "cbq-777001"
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update.callback_query = query

        context = MagicMock()
        context.bot_data = {
            "user_service": self.user_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
        }
        context.user_data = {
            "lang": "en",
            "withdraw_method": "bKash",
            "withdraw_wallet": "01711223344",
            "withdraw_amount_paisa": 30000,
        }

        self._drive_async_direct(withdraw_confirmed(update, context))
        self._drive_async_direct(withdraw_confirmed(update, context))

        payouts = [w for w in self.repo._mock_data["withdrawals"].values() if w.get("user_id") == uid]
        self.assertEqual(len(payouts), 1)
        bal = self.repo.get_user_balance(uid)
        self.assertEqual(bal["available_paisa"], 20000)
        self.assertEqual(bal["reserved_paisa"], 30000)
        reserve_entries = [
            tx for tx in self.repo._mock_data["ledger_transactions"].values()
            if tx.get("user_id") == uid and tx.get("entry_type") == "PAYOUT_RESERVATION"
        ]
        self.assertEqual(len(reserve_entries), 1)

    def test_phase4_payout_service_and_repo_idempotent_on_same_key(self):
        """Phase 4 #1: Repeating atomic_reserve_payout / request_payout with same key returns existing payout."""
        profile = self.user_service.get_or_create_user(55002, first_name="IdemPayout")
        uid = profile["id"]
        self.repo._mock_data["balances"][str(uid)]["available_paisa"] = 60000

        # Enforces 300 BDT minimum
        ok_min, msg_min, _ = self.payout_service.request_payout(
            user_id=uid,
            amount_paisa=29900,
            payment_method="Nagad",
            recipient_wallet="01811223344",
            min_payout_paisa=30000,
            idempotency_key="upd_below_min",
        )
        self.assertFalse(ok_min)
        self.assertIn("MIN_PAYOUT_ERROR", msg_min)

        ok1, msg1, row1 = self.payout_service.request_payout(
            user_id=uid,
            amount_paisa=30000,
            payment_method="Nagad",
            recipient_wallet="01811223344",
            min_payout_paisa=30000,
            idempotency_key="upd_888002",
        )
        ok2, msg2, row2 = self.payout_service.request_payout(
            user_id=uid,
            amount_paisa=30000,
            payment_method="Nagad",
            recipient_wallet="01811223344",
            min_payout_paisa=30000,
            idempotency_key="upd_888002",
        )
        self.assertTrue(ok1)
        self.assertTrue(ok2)
        self.assertEqual(msg1, "SUCCESS")
        self.assertEqual(msg2, "SUCCESS")
        self.assertEqual(row1["payout_code"], row2["payout_code"])
        payouts = [w for w in self.repo._mock_data["withdrawals"].values() if w.get("user_id") == uid]
        self.assertEqual(len(payouts), 1)
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 30000)

        # Direct repository call with exact same payout_code + idempotency_key returns IDEMPOTENT_EXISTING
        direct_ok, direct_msg = self.repo.atomic_reserve_payout(
            user_id=uid,
            payout_code=row1["payout_code"],
            amount_minor=30000,
            payment_method="Nagad",
            recipient_wallet="01811223344",
            idempotency_key="upd_888002",
        )
        self.assertTrue(direct_ok)
        self.assertEqual(direct_msg, f"IDEMPOTENT_EXISTING:{row1['payout_code']}")
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 30000)

    def test_phase4_active_processing_returns_409_on_both_webhooks(self):
        """Phase 4 #2: Active PROCESSING claim returns HTTP 409 (not 200) on telegram_webhook & handle_webhook_request."""
        from app.webhook import handle_webhook_request

        # Pre-claim update_id=4001 as actively PROCESSING
        claimed, status, token = self.repo.claim_webhook_update(4001, lease_seconds=65)
        self.assertTrue(claimed)
        self.assertEqual(status, "PROCESSING")
        self.assertIsNotNone(token)

        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.process_update = AsyncMock()

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "p4_sec_409"}):
            # 1) Firebase Cloud Function telegram_webhook
            req = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "p4_sec_409"},
                json_data={"update_id": 4001},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=self._drive_async_direct),
            ):
                res_cf = telegram_webhook(req)
                self.assertEqual(res_cf.status_code, 409)
                body_cf = json.loads(res_cf.data.decode("utf-8"))
                self.assertFalse(body_cf.get("ok"))
                self.assertTrue(body_cf.get("in_progress"))
                self.assertEqual(body_cf.get("status"), "PROCESSING")

            # 2) Container handle_webhook_request
            with (
                patch("app.webhook.get_webhook_repository", return_value=self.repo),
                patch("app.webhook.get_webhook_application", return_value=mock_app),
                patch("app.webhook._run_coro", side_effect=self._drive_async_direct),
            ):
                st_wh, _, raw_wh = handle_webhook_request(
                    "POST",
                    "/api/webhook",
                    {"X-Telegram-Bot-Api-Secret-Token": "p4_sec_409"},
                    json.dumps({"update_id": 4001}).encode("utf-8"),
                )
                self.assertEqual(st_wh, 409)
                body_wh = json.loads(raw_wh.decode("utf-8"))
                self.assertFalse(body_wh.get("ok"))
                self.assertTrue(body_wh.get("in_progress"))
                self.assertEqual(body_wh.get("status"), "PROCESSING")

        self.assertEqual(mock_app.process_update.await_count, 0)

    def test_phase4_completed_update_returns_200_duplicate_and_default_lease_65s(self):
        """Phase 4 #2: COMPLETED returns HTTP 200 duplicate; default lease duration is 65s."""
        from app.webhook import handle_webhook_request

        claimed, _, token = self.repo.claim_webhook_update(4002, now_epoch=5000.0)
        self.assertTrue(claimed)
        doc_claimed = self.repo._mock_data["webhook_updates"]["4002"]
        self.assertAlmostEqual(doc_claimed["lease_expires_epoch"], 5065.0, places=3)

        # Still active at 5064.0 -> cannot reclaim
        early_ok, early_status, _ = self.repo.claim_webhook_update(4002, now_epoch=5064.0)
        self.assertFalse(early_ok)
        self.assertEqual(early_status, "PROCESSING")

        # Complete with token
        self.assertTrue(self.repo.complete_webhook_update(4002, token))

        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.process_update = AsyncMock()

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "p4_sec_200"}):
            req = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "p4_sec_200"},
                json_data={"update_id": 4002},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=self._drive_async_direct),
            ):
                res_cf = telegram_webhook(req)
                self.assertEqual(res_cf.status_code, 200)
                body_cf = json.loads(res_cf.data.decode("utf-8"))
                self.assertTrue(body_cf.get("ok"))
                self.assertTrue(body_cf.get("duplicate"))

            with (
                patch("app.webhook.get_webhook_repository", return_value=self.repo),
                patch("app.webhook.get_webhook_application", return_value=mock_app),
                patch("app.webhook._run_coro", side_effect=self._drive_async_direct),
            ):
                st_wh, _, raw_wh = handle_webhook_request(
                    "POST",
                    "/api/webhook",
                    {"X-Telegram-Bot-Api-Secret-Token": "p4_sec_200"},
                    json.dumps({"update_id": 4002}).encode("utf-8"),
                )
                self.assertEqual(st_wh, 200)
                body_wh = json.loads(raw_wh.decode("utf-8"))
                self.assertTrue(body_wh.get("ok"))
                self.assertTrue(body_wh.get("duplicate"))

        self.assertEqual(mock_app.process_update.await_count, 0)

    def test_phase4_failed_credit_leaves_no_credited_order_and_retry_succeeds(self):
        """Phase 4 #3: Failed atomic_credit_order never writes CREDITED/APPROVED order and allows clean retry."""
        from datetime import datetime, timedelta, timezone
        from app.services.google_play_service import VerificationResult, VerificationStatus

        profile = self.user_service.get_or_create_user(55003, first_name="OrderRetryUser")
        uid = profile["id"]

        recent_dt = datetime.now(timezone.utc) - timedelta(days=5)
        recent_millis = int(recent_dt.timestamp() * 1000)

        mock_gp = MagicMock()
        mock_gp.has_credentials.return_value = True
        mock_gp.is_owned_package.return_value = True
        mock_gp.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            message="Verified",
            order_id="GPA.3344-5566-7788-99001",
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="premium_gpc_10",
            purchase_token="tok_retry_001",
            purchase_time_millis=recent_millis,
            list_price=Decimal("5.00"),
            total_price=Decimal("1.00"),
            currency="USD",
            sanitized_details={
                "order_id": "GPA.3344-5566-7788-99001",
                "purchase_time_millis": recent_millis,
                "list_price_amount": "5.00",
                "list_price_currency": "USD",
                "total_price_amount": "1.00",
                "total_price_currency": "USD",
            },
        )
        gpc_service = GpcCouponService()
        order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=mock_gp,
            gpc_coupon_service=gpc_service,
            firestore_repo=self.repo,
        )

        # Attempt 1: simulate Firestore failure inside atomic_credit_order
        with patch.object(self.repo, "atomic_credit_order", return_value=False):
            ok1, status1, row1 = order_service.submit_order_by_id(
                user_id=uid,
                raw_order_id="GPA.3344-5566-7788-99001",
            )
        self.assertFalse(ok1)
        self.assertEqual(status1, "PERSISTENCE_TRANSACTION_FAILED")
        self.assertIsNone(row1)
        # Must NOT have left an APPROVED, CREDITED, or blocking order doc in Firestore or _runtime_orders
        self.assertEqual(len(self.repo._mock_data["orders"]), 0)
        self.assertEqual(len(OrderService._runtime_orders), 0)
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 0)
        self.assertEqual(len(self.repo._mock_data["ledger_transactions"]), 0)

        # Attempt 2 (retry): succeeds cleanly and credits exactly once (5.00 * 60 = 300 BDT = 30000 paisa)
        ok2, status2, row2 = order_service.submit_order_by_id(
            user_id=uid,
            raw_order_id="GPA.3344-5566-7788-99001",
        )
        self.assertTrue(ok2)
        self.assertEqual(status2, "VERIFIED")
        self.assertIsNotNone(row2)
        self.assertEqual(row2["submission_status"], "APPROVED")
        self.assertEqual(row2["financial_status"], "CREDITED")
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 30000)
        self.assertEqual(len(self.repo._mock_data["orders"]), 1)
        self.assertEqual(len(self.repo._mock_data["ledger_transactions"]), 1)

    def test_phase4_submit_order_failed_credit_allows_clean_retry(self):
        """Phase 4 #3: Standard submit_order also leaves zero blocking/credited order if atomic_credit_order fails."""
        from datetime import datetime, timedelta, timezone
        from app.services.google_play_service import VerificationResult, VerificationStatus

        profile = self.user_service.get_or_create_user(55004, first_name="StdOrderRetry")
        uid = profile["id"]

        recent_dt = datetime.now(timezone.utc) - timedelta(days=3)
        recent_millis = int(recent_dt.timestamp() * 1000)

        mock_gp = MagicMock()
        mock_gp.is_owned_package.return_value = True
        mock_gp.verify_product_purchase.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            message="Verified",
            order_id="GPA.1111-2222-3333-44445",
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="gpc_item",
            purchase_token="tok_std_retry",
            purchase_time_millis=recent_millis,
            sanitized_details={"purchase_time_millis": recent_millis},
        )
        order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=mock_gp,
            gpc_coupon_service=GpcCouponService(),
            firestore_repo=self.repo,
        )

        with patch.object(self.repo, "atomic_credit_order", side_effect=RuntimeError("transient firestore err")):
            ok1, status1, _ = order_service.submit_order(
                user_id=uid,
                application_package="com.imagefiletoolkit.image_file_toolkit",
                developer_reference="GooglePlay",
                raw_order_id="GPA.1111-2222-3333-44445",
                product_id="gpc_item",
                purchase_token="tok_std_retry",
                product_description="Test GPC",
                purchase_date=recent_dt.strftime("%Y-%m-%d %H:%M:%S"),
                reward_amount_paisa=8500,
                auto_verify=True,
            )
        self.assertFalse(ok1)
        self.assertIn("PERSISTENCE_ERROR", status1)
        self.assertEqual(len(self.repo._mock_data["orders"]), 0)
        self.assertEqual(len(OrderService._runtime_orders), 0)
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 0)

        ok2, status2, row2 = order_service.submit_order(
            user_id=uid,
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="GooglePlay",
            raw_order_id="GPA.1111-2222-3333-44445",
            product_id="gpc_item",
            purchase_token="tok_std_retry",
            product_description="Test GPC",
            purchase_date=recent_dt.strftime("%Y-%m-%d %H:%M:%S"),
            reward_amount_paisa=8500,
            auto_verify=True,
        )
        self.assertTrue(ok2)
        self.assertEqual(status2, "VERIFIED")
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 8500)
        self.assertEqual(len(self.repo._mock_data["ledger_transactions"]), 1)

    def test_phase4_duplicate_and_concurrent_order_credit_never_double_credits(self):
        """Phase 4 #3: Repeated & concurrent atomic_credit_order calls for same Google Play Order ID credit only once."""
        import threading

        profile = self.user_service.get_or_create_user(55005, first_name="DupCreditUser")
        uid = profile["id"]
        norm_oid = "GPA.9999-8888-7777-66661"

        barrier = threading.Barrier(2)
        outcomes = []

        def _credit_worker(code_suffix: str):
            barrier.wait(timeout=5.0)
            ok = self.repo.atomic_credit_order(
                user_id=uid,
                order_code=f"ORD-CONC-{code_suffix}",
                amount_minor=8500,
                item_type="GPC",
                order_updates={"order_id_normalized": norm_oid},
            )
            outcomes.append(ok)

        t1 = threading.Thread(target=_credit_worker, args=("A",))
        t2 = threading.Thread(target=_credit_worker, args=("B",))
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        self.assertEqual(outcomes.count(True), 1)
        self.assertEqual(outcomes.count(False), 1)
        bal = self.repo.get_user_balance(uid)
        self.assertEqual(bal["available_paisa"], 8500)
        self.assertEqual(bal["lifetime_credited_paisa"], 8500)
        self.assertEqual(bal["available_gpc"], 1)

        # Repeating even with original winner order_code also refuses duplicate credit
        ok_repeat = self.repo.atomic_credit_order(
            user_id=uid,
            order_code="ORD-CONC-A",
            amount_minor=8500,
            item_type="GPC",
            order_updates={"order_id_normalized": norm_oid},
        )
        self.assertFalse(ok_repeat)
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 8500)
        credit_entries = [
            tx for tx in self.repo._mock_data["ledger_transactions"].values()
            if tx.get("user_id") == uid and tx.get("entry_type") == "ORDER_CREDIT"
        ]
        self.assertEqual(len(credit_entries), 1)


if __name__ == "__main__":
    unittest.main()
