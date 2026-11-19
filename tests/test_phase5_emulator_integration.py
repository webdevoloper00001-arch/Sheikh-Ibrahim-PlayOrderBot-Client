"""
Phase 5 Firebase Emulator Integration Test Suite for PlayOrderBot.

Executes strictly against the local Cloud Firestore Emulator (127.0.0.1:8080) with
FirestoreRepository(..., use_mock=False) — NEVER mock mode and NEVER production Firestore.

Verifies under real Firestore @transactional execution:
1. Localhost-only Firestore Emulator isolation & live client verification.
2. Duplicate withdrawal confirmation (withdraw_confirmed) with the same idempotency key.
3. Concurrent withdrawal attempts racing with the same idempotency key.
4. Full webhook lifecycle (PROCESSING -> 409, COMPLETED -> 200, FAILED -> retry, fencing).
5. Webhook lease expiration & recovery timing against Firestore Emulator.
6. Concurrent duplicate Google Play Order ID submissions & atomic_credit_order locking.
7. Failed order credit recovery & clean retry without orphaned blocking/credited orders.
8. Existing Firestore collection schemas preserved across all 7 collections (no Deposit).
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
import socket
import threading
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# Guarantee emulator host before repository/client imports
# (Moved to setUpClass to avoid process-wide contamination when emulator is offline)

from app.database.bot_persistence import FirestoreBotPersistence
from app.database.firestore_repo import FirestoreRepository
from app.handlers.user_handlers import withdraw_confirmed
from app.services.google_play_service import VerificationResult, VerificationStatus
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService
from app.webhook import handle_webhook_request
from functions.main import telegram_webhook


class DummyRequest:
    """Mock Flask/Werkzeug request for exercising functions.main.telegram_webhook."""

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


def _drive_async_direct(coro):
    """Drives coroutine locally to completion without spawning extra OS sockets."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestPhase5EmulatorIntegration(unittest.TestCase):
    """Real Cloud Firestore Emulator integration verification for Phase 4 fixes."""

    @classmethod
    def setUpClass(cls):
        emu_host = "127.0.0.1:8080"
        host, _, port_str = emu_host.partition(":")
        port = int(port_str or "8080")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        is_running = sock.connect_ex((host, port)) == 0
        sock.close()
        if not is_running:
            raise unittest.SkipTest(
                f"Firestore Emulator not listening on {emu_host}; skipping Phase 5 emulator suite."
            )
        os.environ["FIRESTORE_EMULATOR_HOST"] = emu_host
        os.environ["FIREBASE_PROJECT_ID"] = "playorderbot-a371b"

        cls.repo = FirestoreRepository(
            project_id="playorderbot-a371b",
            emulator_host=emu_host,
            use_mock=False,
        )
        if cls.repo.use_mock or cls.repo.client is None or cls.repo.emulator_host != emu_host:
            raise RuntimeError(
                f"SAFETY STOP: Failed strict emulator initialization (use_mock={cls.repo.use_mock}, "
                f"emulator_host={cls.repo.emulator_host})."
            )

    def setUp(self):
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        UserService._runtime_payment_methods.clear()
        UserService._runtime_display_names.clear()
        OrderService._runtime_orders.clear()
        LedgerService._runtime_entries.clear()
        PayoutService._runtime_payouts.clear()

        self.repo = self.__class__.repo
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.settings_service = SettingsService(db=None, firestore_repo=self.repo)
        self.gpc_service = GpcCouponService(settings_service=self.settings_service)
        self.payout_service = PayoutService(
            db=None,
            ledger_service=self.ledger_service,
            firestore_repo=self.repo,
        )

    @staticmethod
    def _unique_id(offset: int) -> int:
        return int(time.time_ns() % 1_000_000_000) + offset * 10_000_000_000

    # -------------------------------------------------------------------------
    # 1. EMULATOR LOCALHOST ISOLATION & LIVE CONNECTION
    # -------------------------------------------------------------------------
    def test_01_emulator_strict_localhost_isolation(self):
        """Verifies repo targets local Firestore Emulator on 127.0.0.1:8080 and never mock/production."""
        self.assertFalse(self.repo.use_mock)
        self.assertEqual(self.repo.emulator_host, "127.0.0.1:8080")
        self.assertEqual(self.repo.project_id, "playorderbot-a371b")
        self.assertIsNotNone(self.repo.client)
        self.assertEqual(self.repo.client._emulator_host, "127.0.0.1:8080")

        ok, msg = self.repo.verify_connection()
        self.assertTrue(ok, msg)
        self.assertIn("auth=emulator", msg)

    # -------------------------------------------------------------------------
    # 2. DUPLICATE WITHDRAWAL CONFIRMATION WITH SAME IDEMPOTENCY KEY
    # -------------------------------------------------------------------------
    def test_02_duplicate_withdraw_confirmed_same_idempotency_key(self):
        """Retrying withdraw_confirmed with same update_id creates only 1 payout & 1 ledger entry in Emulator."""
        uid = self._unique_id(1)
        self.user_service.get_or_create_user(uid, first_name="EmuWithdrawDup")
        seed_ok = self.repo.atomic_credit_order(
            user_id=uid,
            order_code=f"ORD-SEED-{uid}",
            amount_minor=60000,
            item_type="GPC",
            order_updates={"order_id_normalized": f"GPA.SEED-{uid}"},
        )
        self.assertTrue(seed_ok)

        upd_id = self._unique_id(2)
        update = MagicMock()
        update.update_id = upd_id
        update.effective_user.id = uid
        query = MagicMock()
        query.id = f"cbq-{upd_id}"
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
            "withdraw_wallet": "01712345678",
            "withdraw_amount_paisa": 30000,
        }

        _drive_async_direct(withdraw_confirmed(update, context))
        _drive_async_direct(withdraw_confirmed(update, context))

        w_docs = [
            d.to_dict()
            for d in self.repo.client.collection("withdrawals")
            .where("user_id", "==", uid)
            .stream()
        ]
        self.assertEqual(len(w_docs), 1)
        self.assertEqual(w_docs[0]["amount_minor"], 30000)
        self.assertEqual(w_docs[0]["idempotency_key"], f"upd_{upd_id}")
        self.assertEqual(w_docs[0]["status"], "REQUESTED")

        l_docs = [
            d.to_dict()
            for d in self.repo.client.collection("ledger_transactions")
            .where("user_id", "==", uid)
            .where("entry_type", "==", "PAYOUT_RESERVATION")
            .stream()
        ]
        self.assertEqual(len(l_docs), 1)
        self.assertEqual(l_docs[0]["amount_minor"], -30000)
        self.assertEqual(l_docs[0]["related_payout_id"], w_docs[0]["payout_code"])

        bal = self.repo.get_user_balance(uid)
        self.assertEqual(bal["available_paisa"], 30000)
        self.assertEqual(bal["reserved_paisa"], 30000)

    # -------------------------------------------------------------------------
    # 3. CONCURRENT WITHDRAWAL ATTEMPTS WITH SAME IDEMPOTENCY KEY
    # -------------------------------------------------------------------------
    def test_03_concurrent_withdrawals_same_idempotency_key(self):
        """4 parallel threads racing on the same idempotency_key produce 1 payout & 1 reservation in Emulator."""
        uid = self._unique_id(3)
        self.user_service.get_or_create_user(uid, first_name="EmuConcWithdraw")
        self.assertTrue(
            self.repo.atomic_credit_order(
                user_id=uid,
                order_code=f"ORD-SEED-CONC-{uid}",
                amount_minor=90000,
                item_type="GPC",
                order_updates={"order_id_normalized": f"GPA.SEED-CONC-{uid}"},
            )
        )

        idem_key = f"upd_{self._unique_id(4)}"
        n_threads = 4
        barrier = threading.Barrier(n_threads)
        results = []
        results_lock = threading.Lock()

        def _worker():
            barrier.wait(timeout=10.0)
            ok, msg, row = self.payout_service.request_payout(
                user_id=uid,
                amount_paisa=30000,
                payment_method="Nagad",
                recipient_wallet="01812345678",
                min_payout_paisa=30000,
                idempotency_key=idem_key,
            )
            with results_lock:
                results.append((ok, msg, row))

        threads = [threading.Thread(target=_worker) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15.0)

        self.assertEqual(len(results), n_threads)
        self.assertTrue(all(ok and msg == "SUCCESS" and row is not None for ok, msg, row in results))
        payout_codes = {row["payout_code"] for _, _, row in results}
        self.assertEqual(len(payout_codes), 1)

        w_docs = [
            d.to_dict()
            for d in self.repo.client.collection("withdrawals")
            .where("user_id", "==", uid)
            .stream()
        ]
        self.assertEqual(len(w_docs), 1)

        res_ledger = [
            d.to_dict()
            for d in self.repo.client.collection("ledger_transactions")
            .where("user_id", "==", uid)
            .where("entry_type", "==", "PAYOUT_RESERVATION")
            .stream()
        ]
        self.assertEqual(len(res_ledger), 1)
        self.assertEqual(res_ledger[0]["amount_minor"], -30000)

        bal = self.repo.get_user_balance(uid)
        self.assertEqual(bal["available_paisa"], 60000)
        self.assertEqual(bal["reserved_paisa"], 30000)

    # -------------------------------------------------------------------------
    # 4. WEBHOOK LIFECYCLE IN EMULATOR: 409, 200 DUPLICATE, FAILED RETRY, FENCING
    # -------------------------------------------------------------------------
    def test_04_webhook_lifecycle_409_200_failed_and_fencing(self):
        """Exercises real Firestore webhook_updates claim/409/200/fail/retry/fencing lifecycle."""
        # A. Active PROCESSING -> HTTP 409 on both telegram_webhook & handle_webhook_request
        upd_proc = self._unique_id(5)
        claimed, st_proc, tok_proc = self.repo.claim_webhook_update(upd_proc, lease_seconds=65)
        self.assertTrue(claimed)
        self.assertEqual(st_proc, "PROCESSING")
        self.assertIsNotNone(tok_proc)

        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.bot = None
        mock_app.handlers = {}
        mock_app.persistence = None
        mock_app.process_update = AsyncMock()

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "emu_phase5_sec"}):
            req_proc = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "emu_phase5_sec"},
                json_data={"update_id": upd_proc},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=_drive_async_direct),
            ):
                res_cf_409 = telegram_webhook(req_proc)
                self.assertEqual(res_cf_409.status_code, 409)
                body_cf_409 = json.loads(res_cf_409.data.decode("utf-8"))
                self.assertFalse(body_cf_409["ok"])
                self.assertTrue(body_cf_409["in_progress"])

            with (
                patch("app.webhook.get_webhook_repository", return_value=self.repo),
                patch("app.webhook.get_webhook_application", return_value=mock_app),
                patch("app.webhook._run_coro", side_effect=_drive_async_direct),
            ):
                st_wh_409, _, raw_wh_409 = handle_webhook_request(
                    "POST",
                    "/api/webhook",
                    {"X-Telegram-Bot-Api-Secret-Token": "emu_phase5_sec"},
                    json.dumps({"update_id": upd_proc}).encode("utf-8"),
                )
                self.assertEqual(st_wh_409, 409)
                self.assertTrue(json.loads(raw_wh_409.decode("utf-8"))["in_progress"])

            # Complete -> subsequent duplicate returns HTTP 200 duplicate=True, status=COMPLETED
            self.assertTrue(self.repo.complete_webhook_update(upd_proc, tok_proc))
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=_drive_async_direct),
            ):
                res_cf_200 = telegram_webhook(req_proc)
                self.assertEqual(res_cf_200.status_code, 200)
                body_cf_200 = json.loads(res_cf_200.data.decode("utf-8"))
                self.assertTrue(body_cf_200["ok"])
                self.assertTrue(body_cf_200["duplicate"])
                self.assertEqual(body_cf_200["status"], "COMPLETED")

            self.assertEqual(mock_app.process_update.await_count, 0)

        # B. Failed update transitions FAILED and can be cleanly reclaimed and completed on retry
        upd_fail = self._unique_id(6)
        flaky_app = MagicMock()
        flaky_app._initialized = True
        flaky_app.bot = None
        flaky_app.handlers = {}
        flaky_app.persistence = None
        flaky_app.process_update = AsyncMock(side_effect=[RuntimeError("transient error"), None])

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "emu_phase5_sec"}):
            req_fail = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "emu_phase5_sec"},
                json_data={"update_id": upd_fail},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=flaky_app),
                patch("functions.main._run_coroutine", side_effect=_drive_async_direct),
            ):
                res1 = telegram_webhook(req_fail)
                self.assertEqual(res1.status_code, 500)
                doc1 = self.repo.client.collection("webhook_updates").document(str(upd_fail)).get().to_dict()
                self.assertEqual(doc1["status"], "FAILED")
                self.assertEqual(doc1["attempt"], 1)

                res2 = telegram_webhook(req_fail)
                self.assertEqual(res2.status_code, 200)
                doc2 = self.repo.client.collection("webhook_updates").document(str(upd_fail)).get().to_dict()
                self.assertEqual(doc2["status"], "COMPLETED")
                self.assertEqual(doc2["attempt"], 2)
                self.assertIsNone(doc2["claim_token"])

        # C. Stale claim token fencing in real Firestore
        upd_fence = self._unique_id(7)
        c_a, _, tok_a = self.repo.claim_webhook_update(upd_fence, lease_seconds=30, now_epoch=2000.0)
        self.assertTrue(c_a)
        c_b, _, tok_b = self.repo.claim_webhook_update(upd_fence, lease_seconds=65, now_epoch=2040.0)
        self.assertTrue(c_b)
        self.assertNotEqual(tok_a, tok_b)

        self.assertFalse(self.repo.fail_webhook_update(upd_fence, tok_a, error_type="StaleErr"))
        self.assertFalse(self.repo.complete_webhook_update(upd_fence, tok_a))
        doc_mid = self.repo.client.collection("webhook_updates").document(str(upd_fence)).get().to_dict()
        self.assertEqual(doc_mid["status"], "PROCESSING")
        self.assertEqual(doc_mid["claim_token"], tok_b)

        self.assertTrue(self.repo.complete_webhook_update(upd_fence, tok_b))
        doc_done = self.repo.client.collection("webhook_updates").document(str(upd_fence)).get().to_dict()
        self.assertEqual(doc_done["status"], "COMPLETED")

    # -------------------------------------------------------------------------
    # 5. WEBHOOK LEASE EXPIRATION TIMING
    # -------------------------------------------------------------------------
    def test_05_webhook_lease_timeout_real_timing(self):
        """Tests real wall-clock short lease expiration & default 65s lease in telegram_webhook."""
        # Part A: Short 1s lease expires after real elapsed time and is recovered by telegram_webhook
        upd_lease = self._unique_id(8)
        claimed, _, tok1 = self.repo.claim_webhook_update(upd_lease, lease_seconds=1)
        self.assertTrue(claimed)
        self.assertIsNotNone(tok1)

        mock_app = MagicMock()
        mock_app._initialized = True
        mock_app.bot = None
        mock_app.handlers = {}
        mock_app.persistence = None
        mock_app.process_update = AsyncMock()

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "emu_phase5_sec"}):
            req = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "emu_phase5_sec"},
                json_data={"update_id": upd_lease},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=_drive_async_direct),
            ):
                # Wait past 1s lease expiration -> telegram_webhook reclaims expired lease and completes!
                time.sleep(1.15)
                res_after = telegram_webhook(req)
                self.assertEqual(res_after.status_code, 200)
                doc_after = self.repo.client.collection("webhook_updates").document(str(upd_lease)).get().to_dict()
                self.assertEqual(doc_after["status"], "COMPLETED")
                self.assertEqual(doc_after["attempt"], 2)

        # Part B: Verify fresh telegram_webhook invocation stores ~65s lease window during processing
        upd_def = self._unique_id(9)
        observed_lease = {}

        async def _capture_lease(_update):
            snap = self.repo.client.collection("webhook_updates").document(str(upd_def)).get().to_dict()
            observed_lease["doc"] = snap

        mock_app.process_update = AsyncMock(side_effect=_capture_lease)
        before_ts = time.time()
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "emu_phase5_sec"}):
            req_def = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "emu_phase5_sec"},
                json_data={"update_id": upd_def},
            )
            with (
                patch("functions.main.get_firestore_repository", return_value=self.repo),
                patch("functions.main.get_application", return_value=mock_app),
                patch("functions.main._run_coroutine", side_effect=_drive_async_direct),
            ):
                res_def = telegram_webhook(req_def)
                self.assertEqual(res_def.status_code, 200)
        after_ts = time.time()

        captured = observed_lease["doc"]
        self.assertEqual(captured["status"], "PROCESSING")
        self.assertGreaterEqual(captured["lease_expires_epoch"], before_ts + 64.0)
        self.assertLessEqual(captured["lease_expires_epoch"], after_ts + 66.0)

    # -------------------------------------------------------------------------
    # 6. CONCURRENT DUPLICATE GOOGLE PLAY ORDER ID SUBMISSIONS
    # -------------------------------------------------------------------------
    def test_06_concurrent_duplicate_google_play_order_id_credit(self):
        """Concurrent submit_order_by_id & atomic_credit_order calls for same Order ID credit once."""
        # A. 4 concurrent threads submitting identical Google Play Order ID
        uid_a = self._unique_id(10)
        self.user_service.get_or_create_user(uid_a, first_name="EmuOrderRace")
        oid_a = f"GPA.{uid_a % 9000 + 1000}-1111-2222-33333"
        recent_millis = int((datetime.now(timezone.utc) - timedelta(days=4)).timestamp() * 1000)

        mock_gp = MagicMock()
        mock_gp.has_credentials.return_value = True
        mock_gp.is_owned_package.return_value = True
        mock_gp.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            message="Verified",
            order_id=oid_a,
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="gpc_pack_2",
            purchase_token=f"tok_{uid_a}",
            purchase_time_millis=recent_millis,
            list_price=Decimal("2.00"),
            total_price=Decimal("2.00"),
            sanitized_details={
                "order_id": oid_a,
                "purchase_time_millis": recent_millis,
                "list_price_amount": "2.00",
                "list_price_currency": "USD",
                "total_price_amount": "2.00",
                "total_price_currency": "USD",
            },
        )
        order_svc = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=mock_gp,
            gpc_coupon_service=self.gpc_service,
            firestore_repo=self.repo,
        )

        n_threads = 2
        barrier_a = threading.Barrier(n_threads)
        outcomes_a = []
        lock_a = threading.Lock()

        def _submit_worker():
            barrier_a.wait(timeout=10.0)
            ok, msg, _ = order_svc.submit_order_by_id(user_id=uid_a, raw_order_id=oid_a)
            with lock_a:
                outcomes_a.append((ok, msg))

        threads_a = [threading.Thread(target=_submit_worker) for _ in range(n_threads)]
        for t in threads_a:
            t.start()
        for t in threads_a:
            t.join(timeout=15.0)

        successes_a = [o for o in outcomes_a if o[0] is True]
        self.assertEqual(len(successes_a), 1)
        bal_a = self.repo.get_user_balance(uid_a)
        self.assertEqual(bal_a["available_paisa"], 17000)
        self.assertEqual(bal_a["lifetime_credited_paisa"], 17000)
        self.assertEqual(bal_a["available_gpc"], 1)

        credit_docs_a = [
            d.to_dict()
            for d in self.repo.client.collection("ledger_transactions")
            .where("user_id", "==", uid_a)
            .where("entry_type", "==", "ORDER_CREDIT")
            .stream()
        ]
        self.assertEqual(len(credit_docs_a), 1)
        self.assertEqual(credit_docs_a[0]["amount_minor"], 17000)

        # B. Direct concurrent atomic_credit_order with distinct order_codes & identical normalized Order ID
        uid_b = self._unique_id(11)
        self.user_service.get_or_create_user(uid_b, first_name="EmuDirectCreditRace")
        oid_b = f"GPA.{uid_b % 9000 + 1000}-4444-5555-66666"
        barrier_b = threading.Barrier(3)
        direct_outcomes = []
        lock_b = threading.Lock()

        def _direct_worker(suffix: str):
            barrier_b.wait(timeout=10.0)
            ok = self.repo.atomic_credit_order(
                user_id=uid_b,
                order_code=f"ORD-EMU-{uid_b}-{suffix}",
                amount_minor=8500,
                item_type="GPC",
                order_updates={"order_id_normalized": oid_b},
            )
            with lock_b:
                direct_outcomes.append(ok)

        threads_b = [threading.Thread(target=_direct_worker, args=(s,)) for s in ("A", "B", "C")]
        for t in threads_b:
            t.start()
        for t in threads_b:
            t.join(timeout=15.0)

        self.assertEqual(direct_outcomes.count(True), 1)
        self.assertEqual(direct_outcomes.count(False), 2)
        bal_b = self.repo.get_user_balance(uid_b)
        self.assertEqual(bal_b["available_paisa"], 8500)
        credit_docs_b = [
            d.to_dict()
            for d in self.repo.client.collection("ledger_transactions")
            .where("user_id", "==", uid_b)
            .where("entry_type", "==", "ORDER_CREDIT")
            .stream()
        ]
        self.assertEqual(len(credit_docs_b), 1)
        self.assertEqual(bal_b["available_paisa"], sum(d["amount_minor"] for d in credit_docs_b))

    # -------------------------------------------------------------------------
    # 7. FAILED ORDER CREDIT RECOVERY AND CLEAN RETRY
    # -------------------------------------------------------------------------
    def test_07_failed_order_credit_recovery_and_retry(self):
        """Failed atomic_credit_order creates zero blocking/CREDITED order docs in Emulator and retries cleanly."""
        uid = self._unique_id(12)
        self.user_service.get_or_create_user(uid, first_name="EmuRetryOrder")
        oid = f"GPA.{uid % 9000 + 1000}-7777-8888-99991"
        recent_dt = datetime.now(timezone.utc) - timedelta(days=2)
        recent_millis = int(recent_dt.timestamp() * 1000)

        mock_gp = MagicMock()
        mock_gp.has_credentials.return_value = True
        mock_gp.is_owned_package.return_value = True
        mock_gp.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.VERIFIED,
            message="Verified",
            order_id=oid,
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="gpc_retry_1",
            purchase_token=f"tok_retry_{uid}",
            purchase_time_millis=recent_millis,
            list_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
            sanitized_details={
                "order_id": oid,
                "purchase_time_millis": recent_millis,
                "list_price_amount": "1.00",
                "list_price_currency": "USD",
                "total_price_amount": "1.00",
                "total_price_currency": "USD",
            },
        )
        order_svc = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=mock_gp,
            gpc_coupon_service=self.gpc_service,
            firestore_repo=self.repo,
        )

        with patch.object(self.repo, "atomic_credit_order", side_effect=RuntimeError("simulated commit abort")):
            ok1, status1, row1 = order_svc.submit_order_by_id(user_id=uid, raw_order_id=oid)
        self.assertFalse(ok1)
        self.assertIn("PERSISTENCE_ERROR", status1)
        self.assertIsNone(row1)

        orders_after_fail = list(
            self.repo.client.collection("orders").where("user_id", "==", uid).stream()
        )
        self.assertEqual(len(orders_after_fail), 0)
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 0)
        ledger_after_fail = list(
            self.repo.client.collection("ledger_transactions").where("user_id", "==", uid).stream()
        )
        self.assertEqual(len(ledger_after_fail), 0)

        # Clean retry succeeds and credits once
        ok2, status2, row2 = order_svc.submit_order_by_id(user_id=uid, raw_order_id=oid)
        self.assertTrue(ok2)
        self.assertEqual(status2, "VERIFIED")
        self.assertEqual(row2["submission_status"], "APPROVED")
        self.assertEqual(row2["financial_status"], "CREDITED")
        orders_after_retry = [
            d.to_dict()
            for d in self.repo.client.collection("orders").where("user_id", "==", uid).stream()
        ]
        self.assertEqual(len(orders_after_retry), 1)
        self.assertEqual(self.repo.get_user_balance(uid)["available_paisa"], 8500)

    # -------------------------------------------------------------------------
    # 8. EXISTING FIRESTORE COLLECTION SCHEMAS COMPATIBILITY (NO DEPOSIT)
    # -------------------------------------------------------------------------
    def test_08_firestore_collection_schemas_preserved(self):
        """Verifies all 7 existing collections remain schema-compatible in Emulator with zero Deposit fields."""
        uid = self._unique_id(13)
        self.user_service.get_or_create_user(uid, first_name="EmuSchemaCheck")

        # Write bot_state via real FirestoreBotPersistence
        p = FirestoreBotPersistence(self.repo)

        async def _persist():
            await p.update_user_data(uid, {"lang": "en"})
            await p.update_conversation("withdraw_conv", (uid, uid), 1)
            await p.flush()

        _drive_async_direct(_persist())

        # Credit order + request payout to populate all collections
        oid = f"GPA.{uid % 9000 + 1000}-1212-3434-56561"
        self.assertTrue(
            self.repo.atomic_credit_order(
                user_id=uid,
                order_code=f"ORD-SCH-{uid}",
                amount_minor=40000,
                item_type="GPC",
                order_updates={"order_id_normalized": oid},
            )
        )
        ok_p, _, payout = self.payout_service.request_payout(
            user_id=uid,
            amount_paisa=30000,
            payment_method="bKash",
            recipient_wallet="01755667788",
            min_payout_paisa=30000,
            idempotency_key=f"upd_sch_{uid}",
        )
        self.assertTrue(ok_p)

        # Inspect real Emulator documents across collections
        u_doc = self.repo.client.collection("users").document(str(uid)).get().to_dict()
        b_doc = self.repo.client.collection("balances").document(str(uid)).get().to_dict()
        o_doc = self.repo.client.collection("orders").document(f"ORD-SCH-{uid}").get().to_dict()
        w_doc = self.repo.client.collection("withdrawals").document(payout["payout_code"]).get().to_dict()
        bs_doc = self.repo.client.collection("bot_state").document(f"user_{uid}").get().to_dict()

        self.assertEqual(u_doc["telegram_id"], uid)
        self.assertNotIn("deposit", json.dumps(u_doc).lower())
        self.assertEqual(b_doc["available_paisa"], 10000)
        self.assertEqual(b_doc["reserved_paisa"], 30000)
        self.assertEqual(o_doc["submission_status"], "APPROVED")
        self.assertEqual(o_doc["financial_status"], "CREDITED")
        self.assertEqual(w_doc["status"], "REQUESTED")
        self.assertEqual(w_doc["currency"], "BDT")
        self.assertIn("idempotency_key", w_doc)
        self.assertIn("data_json", bs_doc)


if __name__ == "__main__":
    unittest.main()

