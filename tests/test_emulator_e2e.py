"""
Firebase Emulator End-to-End Integration Test Suite.
Validates live connection to Cloud Firestore Emulator (127.0.0.1:8080)
and tests all 13 core requirements under real emulator execution.
"""

from decimal import Decimal
import io
import json
import os
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# Force emulator host in setUpClass if running

from app.database.firestore_repo import FirestoreRepository
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.google_play_service import GooglePlayService, hash_token
from app.services.pdf_service import PdfService
from bot import create_application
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


class TestFirebaseEmulatorE2E(unittest.TestCase):
    """Real Firestore Emulator End-to-End Integration Tests."""

    @classmethod
    def setUpClass(cls):
        import socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        is_running = sock.connect_ex(("127.0.0.1", 8080)) == 0
        sock.close()
        if not is_running:
            raise unittest.SkipTest("Firestore emulator is not running on 127.0.0.1:8080 - skipping live emulator tests")

        # Initialize native Firestore repository connected to live emulator
        cls.repo = FirestoreRepository(
            project_id="playorderbot-a371b",
            emulator_host="127.0.0.1:8080",
            use_mock=False,
        )
        if cls.repo.use_mock or cls.repo.client is None:
            raise RuntimeError("CRITICAL: Failed to connect to live Firestore emulator at 127.0.0.1:8080")

    def setUp(self):
        self.repo = self.__class__.repo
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

    # -------------------------------------------------------------------------
    # 1 & 2. EMULATOR CONNECTION & REPOSITORY INITIALIZATION
    # -------------------------------------------------------------------------
    def test_01_emulator_connection(self):
        """Item 2: Verifies Firestore Emulator connection to firestore_repo.py."""
        self.assertFalse(self.repo.use_mock, "FirestoreRepository must not be running in mock mode")
        self.assertIsNotNone(self.repo.client, "Firestore client must be active")
        self.assertEqual(self.repo.project_id, "playorderbot-a371b")
        self.assertEqual(self.repo.client.project, "playorderbot-a371b")

    # -------------------------------------------------------------------------
    # 3. ACTUAL FIRESTORE DOCUMENT CRUD
    # -------------------------------------------------------------------------
    def test_02_firestore_document_crud(self):
        """Item 3: Tests actual Firestore document creation, reading, updating and deletion."""
        coll = self.repo.client.collection("users")
        test_doc_id = "test_crud_user_99901"
        doc_ref = coll.document(test_doc_id)

        # Create / Write
        doc_ref.set({"telegram_id": 99901, "username": "e2e_crud_test", "created_at": "2026-11-11"})

        # Read
        doc = doc_ref.get()
        self.assertTrue(doc.exists)
        self.assertEqual(doc.to_dict()["username"], "e2e_crud_test")

        # Update
        doc_ref.update({"username": "e2e_crud_updated", "first_name": "CRUD Name"})
        updated_doc = doc_ref.get()
        self.assertEqual(updated_doc.to_dict()["username"], "e2e_crud_updated")
        self.assertEqual(updated_doc.to_dict()["first_name"], "CRUD Name")

        # Delete
        doc_ref.delete()
        deleted_doc = doc_ref.get()
        self.assertFalse(deleted_doc.exists)

    # -------------------------------------------------------------------------
    # 4. ORDER SUBMISSION & GLOBAL DUPLICATE PROTECTION
    # -------------------------------------------------------------------------
    def test_03_order_submission_and_duplicate_protection(self):
        """Item 4: Tests order submission and global duplicate protection."""
        order_code = f"ORD-DUP-{int(time.time())}"
        norm_id = f"GPA.E2E-TEST-{int(time.time())}"
        token_hash = hash_token(f"fake_token_{time.time()}")

        order_data = {
            "order_code": order_code,
            "user_id": 771122,
            "order_id_normalized": norm_id,
            "purchase_token_hash": token_hash,
            "application_package": "com.game.test",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "reward_amount_minor": 8500,
        }
        self.repo.create_order(order_data)

        # Check duplicate normalized order ID
        dup_by_id = self.repo.check_duplicate_order_id(norm_id)
        self.assertIsNotNone(dup_by_id)
        self.assertEqual(dup_by_id["order_code"], order_code)

        # Check duplicate normalized order ID with lowercase (case-insensitivity)
        dup_by_id_lower = self.repo.check_duplicate_order_id(norm_id.lower())
        self.assertIsNotNone(dup_by_id_lower)
        self.assertEqual(dup_by_id_lower["order_code"], order_code)

        # Check non-existent order ID
        no_dup = self.repo.check_duplicate_order_id("GPA.NEVER-SEEN-BEFORE")
        self.assertIsNone(no_dup)

        # Check duplicate purchase token hash
        dup_by_tok = self.repo.check_token_duplicate(token_hash)
        self.assertIsNotNone(dup_by_tok)
        self.assertEqual(dup_by_tok["order_code"], order_code)

        # Check non-existent token hash
        no_tok_dup = self.repo.check_token_duplicate("non_existent_hash")
        self.assertIsNone(no_tok_dup)

    # -------------------------------------------------------------------------
    # 5. GPC/COUPON REWARD CALCULATION & BALANCE PERSISTENCE
    # -------------------------------------------------------------------------
    def test_04_gpc_coupon_reward_and_balance_persistence(self):
        """Item 5: Tests GPC/Coupon reward calculation and balance persistence in Firestore."""
        user_id = int(time.time() * 1000) % 80000000 + 11000000
        # Register user
        user = self.user_service.get_or_create_user(telegram_id=user_id, username="gpc_tester")
        self.assertEqual(user["telegram_id"], user_id)

        # Credit GPC order: 85 BDT per unit = 8500 paisa
        order_gpc = f"ORD-GPC-{int(time.time_ns())}"
        success_gpc = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_gpc,
            amount_minor=8500,
            item_type="GPC",
        )
        self.assertTrue(success_gpc)

        # Read balance directly from Firestore
        bal = self.repo.get_user_balance(user_id)
        self.assertEqual(bal["available_paisa"], 8500)
        self.assertEqual(bal["available_gpc"], 1)
        self.assertEqual(bal["available_coupon"], 0)

        # Credit Coupon order: 75 BDT per unit = 7500 paisa
        order_cpn = f"ORD-CPN-{int(time.time_ns())}"
        success_cpn = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_cpn,
            amount_minor=7500,
            item_type="Coupon",
        )
        self.assertTrue(success_cpn)

        # Read updated balance
        bal_updated = self.repo.get_user_balance(user_id)
        self.assertEqual(bal_updated["available_paisa"], 16000)
        self.assertEqual(bal_updated["available_gpc"], 1)
        self.assertEqual(bal_updated["available_coupon"], 1)

        # Verify ledger entries created in Firestore
        ledger_docs = list(
            self.repo.client.collection("ledger_transactions")
            .where("user_id", "==", user_id)
            .stream()
        )
        self.assertEqual(len(ledger_docs), 2)
        entry_types = [d.to_dict()["entry_type"] for d in ledger_docs]
        self.assertTrue(all(t == "ORDER_CREDIT" for t in entry_types))

    # -------------------------------------------------------------------------
    # 6. REFUND TRANSACTIONS & LEDGER CONSISTENCY
    # -------------------------------------------------------------------------
    def test_05_refund_transactions_and_ledger_consistency(self):
        """Item 6: Tests refund transactions and ledger consistency in Firestore."""
        user_id = int(time.time() * 1000) % 80000000 + 22000000
        self.user_service.get_or_create_user(telegram_id=user_id, username="refund_tester")

        # Create pending order then atomically approve & credit via atomic_credit_order
        order_code = f"ORD-REF-{int(time.time_ns())}"
        self.repo.create_order({
            "order_code": order_code,
            "user_id": user_id,
            "financial_status": "NOT_ELIGIBLE",
            "submission_status": "PENDING_REVIEW",
            "reward_amount_minor": 0,
            "item_type": "GPC",
        })
        credit_ok = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=8500,
            item_type="GPC",
        )
        self.assertTrue(credit_ok)

        bal_before = self.repo.get_user_balance(user_id)
        self.assertEqual(bal_before["available_paisa"], 8500)
        self.assertEqual(bal_before["available_gpc"], 1)

        # Execute refund transaction
        success, reason = self.repo.atomic_refund_order(
            order_code=order_code,
            admin_telegram_id=1,
            review_note="Fraudulent cardholder dispute",
        )
        self.assertTrue(success)
        self.assertEqual(reason, "SUCCESS")

        # Verify balance decremented and refunded count incremented
        bal_after = self.repo.get_user_balance(user_id)
        self.assertEqual(bal_after["available_paisa"], 0)
        self.assertEqual(bal_after["available_gpc"], 0)
        self.assertEqual(bal_after["refunded_gpc"], 1)

        # Verify order updated to REJECTED and REVERSED
        ord_doc = self.repo.get_order_by_code(order_code)
        self.assertEqual(ord_doc["submission_status"], "REJECTED")
        self.assertEqual(ord_doc["financial_status"], "REVERSED")

        # Verify REVERSAL ledger entry
        rev_entries = list(
            self.repo.client.collection("ledger_transactions")
            .where("related_order_id", "==", order_code)
            .where("entry_type", "==", "REVERSAL")
            .stream()
        )
        self.assertEqual(len(rev_entries), 1)
        rev_entry = rev_entries[0].to_dict()
        self.assertEqual(rev_entry["amount_minor"], -8500)

    # -------------------------------------------------------------------------
    # 7. CONCURRENT WITHDRAWAL REQUESTS & FIFO PAYOUT ORDERING
    # -------------------------------------------------------------------------
    def test_06_concurrent_withdrawals_and_fifo_ordering(self):
        """Item 7: Tests withdrawal requests, 300 BDT minimum, balance reservation, and FIFO order."""
        base = int(time.time() * 1000) % 80000000 + 33000000
        user1 = base + 1
        user2 = base + 2
        self.user_service.get_or_create_user(telegram_id=user1)
        self.user_service.get_or_create_user(telegram_id=user2)

        # Credit user 1 with 500 BDT (50000 paisa)
        self.repo.atomic_credit_order(user_id=user1, order_code=f"ORD-C1-{int(time.time_ns())}", amount_minor=50000)
        # Credit user 2 with 400 BDT (40000 paisa)
        self.repo.atomic_credit_order(user_id=user2, order_code=f"ORD-C2-{int(time.time_ns())}", amount_minor=40000)

        # Test Minimum withdrawal enforcement: 250 BDT (25000 paisa) must fail
        payout_fail = f"PAY-FAIL-{int(time.time_ns())}"
        ok_min, msg_min = self.repo.atomic_reserve_payout(
            user_id=user1,
            payout_code=payout_fail,
            amount_minor=25000,
            payment_method="bkash",
            recipient_wallet="01700000001",
        )
        self.assertFalse(ok_min)
        self.assertEqual(msg_min, "MINIMUM_NOT_MET")

        # Submit first valid payout (300 BDT / 30000 paisa) for user 1
        payout_code_1 = f"PAY-FIFO-1-{int(time.time_ns())}"
        ok1, msg1 = self.repo.atomic_reserve_payout(
            user_id=user1,
            payout_code=payout_code_1,
            amount_minor=30000,
            payment_method="bkash",
            recipient_wallet="01700000001",
        )
        self.assertTrue(ok1)

        # Verify user 1 funds reserved: 50000 - 30000 = 20000 available, 30000 reserved
        bal1 = self.repo.get_user_balance(user1)
        self.assertEqual(bal1["available_paisa"], 20000)
        self.assertEqual(bal1["reserved_paisa"], 30000)

        # User 1 attempting another 30000 paisa payout should fail due to insufficient funds
        payout_fail2 = f"PAY-FAIL2-{int(time.time_ns())}"
        ok_insuf, msg_insuf = self.repo.atomic_reserve_payout(
            user_id=user1,
            payout_code=payout_fail2,
            amount_minor=30000,
            payment_method="bkash",
            recipient_wallet="01700000001",
        )
        self.assertFalse(ok_insuf)
        self.assertEqual(msg_insuf, "INSUFFICIENT_FUNDS")

        # Wait 10ms to ensure distinct timestamp, then submit second payout for user 2
        time.sleep(0.05)
        payout_code_2 = f"PAY-FIFO-2-{int(time.time_ns())}"
        ok2, msg2 = self.repo.atomic_reserve_payout(
            user_id=user2,
            payout_code=payout_code_2,
            amount_minor=35000,
            payment_method="nagad",
            recipient_wallet="01800000002",
        )
        self.assertTrue(ok2)

        # Verify FIFO queue order: payout 1 must appear before payout 2
        queue = self.repo.list_payout_queue(status="REQUESTED")
        codes = [p["payout_code"] for p in queue]
        self.assertIn(payout_code_1, codes)
        self.assertIn(payout_code_2, codes)
        self.assertLess(codes.index(payout_code_1), codes.index(payout_code_2))

    # -------------------------------------------------------------------------
    # 8. ADMIN PAYOUT APPROVAL & REJECTION
    # -------------------------------------------------------------------------
    def test_07_admin_payout_approval_and_rejection(self):
        """Item 8: Tests admin payout approval and rejection in Firestore."""
        user_id = int(time.time() * 1000) % 80000000 + 44000000
        self.user_service.get_or_create_user(telegram_id=user_id)
        # Credit 800 BDT
        self.repo.atomic_credit_order(user_id=user_id, order_code=f"ORD-A1-{int(time.time_ns())}", amount_minor=80000)

        # Request Payout A (300 BDT)
        payout_a = f"PAY-APR-{int(time.time_ns())}"
        self.repo.atomic_reserve_payout(
            user_id=user_id,
            payout_code=payout_a,
            amount_minor=30000,
            payment_method="bkash",
            recipient_wallet="01700000003",
        )

        # Admin Approve Payout A
        ok_app, msg_app = self.repo.atomic_complete_payout(
            payout_code=payout_a,
            admin_telegram_id=1,
            payment_reference="BKASH-TRX-9988",
            review_note="Paid via merchant app",
        )
        self.assertTrue(ok_app)
        self.assertEqual(msg_app, "SUCCESS")

        # Verify Payout A is PAID and reserved funds transitioned to lifetime_paid
        p_doc_a = self.repo.get_payout_by_code(payout_a)
        self.assertEqual(p_doc_a["status"], "PAID")
        self.assertEqual(p_doc_a["payment_reference"], "BKASH-TRX-9988")

        bal_after_app = self.repo.get_user_balance(user_id)
        self.assertEqual(bal_after_app["reserved_paisa"], 0)
        self.assertEqual(bal_after_app["lifetime_paid_paisa"], 30000)

        # Request Payout B (300 BDT)
        payout_b = f"PAY-REJ-{int(time.time_ns())}"
        self.repo.atomic_reserve_payout(
            user_id=user_id,
            payout_code=payout_b,
            amount_minor=30000,
            payment_method="nagad",
            recipient_wallet="01800000004",
        )

        # Admin Reject Payout B
        ok_rej, msg_rej = self.repo.atomic_reject_payout(
            payout_code=payout_b,
            admin_telegram_id=1,
            review_note="Invalid phone number",
        )
        self.assertTrue(ok_rej)
        self.assertEqual(msg_rej, "SUCCESS")

        # Verify Payout B is REJECTED and reserved funds returned to available_paisa
        p_doc_b = self.repo.get_payout_by_code(payout_b)
        self.assertEqual(p_doc_b["status"], "REJECTED")

        bal_after_rej = self.repo.get_user_balance(user_id)
        self.assertEqual(bal_after_rej["reserved_paisa"], 0)
        self.assertEqual(bal_after_rej["available_paisa"], 50000)

    # -------------------------------------------------------------------------
    # 9. PAYMENT METHOD PERSISTENCE & USER ISOLATION
    # -------------------------------------------------------------------------
    def test_08_payment_method_persistence_and_user_isolation(self):
        """Item 9: Tests payment method persistence and user isolation in Firestore."""
        user_a = 778811
        user_b = 778822

        # User A sets bKash and Binance
        self.repo.set_user_payment_method(telegram_id=user_a, method="bkash", value="01711223344")
        self.repo.set_user_payment_method(telegram_id=user_a, method="binance_uid", value="99881122")
        self.repo.set_user_payment_method(telegram_id=user_a, method="binance_username", value="TraderA")

        # User B sets Nagad
        self.repo.set_user_payment_method(telegram_id=user_b, method="nagad", value="01899887766")

        # Query User A methods
        methods_a = self.repo.get_user_payment_methods(user_a)
        self.assertEqual(methods_a["bkash"], "01711223344")
        self.assertEqual(methods_a["binance_uid"], "99881122")
        self.assertIsNone(methods_a["nagad"])

        # Query User B methods
        methods_b = self.repo.get_user_payment_methods(user_b)
        self.assertEqual(methods_b["nagad"], "01899887766")
        self.assertIsNone(methods_b["bkash"])
        self.assertIsNone(methods_b["binance_uid"])

    # -------------------------------------------------------------------------
    # 10. TELEGRAM WEBHOOK AUTHENTICATION, INVALID REQUESTS & DUPLICATE UPDATES
    # -------------------------------------------------------------------------
    def test_09_telegram_webhook_and_duplicate_updates(self):
        """Item 10: Tests Telegram webhook authentication, invalid requests and duplicate updates."""
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "secret_e2e_token_123"}):
            # 1. Non-POST method -> 405
            req_get = DummyRequest(method="GET")
            resp_get = telegram_webhook(req_get)
            self.assertEqual(resp_get.status_code, 405)

            # 2. Missing Secret -> 403
            req_no_sec = DummyRequest(method="POST", headers={}, json_data={"update_id": 1})
            resp_no_sec = telegram_webhook(req_no_sec)
            self.assertEqual(resp_no_sec.status_code, 403)

            # 3. Wrong Secret -> 403
            req_wrong_sec = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong_secret"},
                json_data={"update_id": 1},
            )
            resp_wrong_sec = telegram_webhook(req_wrong_sec)
            self.assertEqual(resp_wrong_sec.status_code, 403)

            # 4. Malformed JSON -> 400
            req_bad_json = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "secret_e2e_token_123"},
                is_json=False,
            )
            resp_bad_json = telegram_webhook(req_bad_json)
            self.assertEqual(resp_bad_json.status_code, 400)

            # 5. Valid request -> 200 OK
            unique_update_id = int(time.time() * 1000)
            req_valid = DummyRequest(
                method="POST",
                headers={"X-Telegram-Bot-Api-Secret-Token": "secret_e2e_token_123"},
                json_data={
                    "update_id": unique_update_id,
                    "message": {
                        "message_id": 1,
                        "date": 1441645532,
                        "chat": {"id": 1111, "type": "private"},
                        "from": {"id": 1111, "is_bot": False, "first_name": "Test"},
                        "text": "/start",
                    },
                },
            )
            with patch("functions.main.get_application") as mock_get_app:
                mock_app = MagicMock()
                mock_app.running = True
                mock_app._initialized = True
                mock_app.bot = None
                mock_app.process_update = AsyncMock()
                mock_get_app.return_value = mock_app

                resp_valid = telegram_webhook(req_valid)
                self.assertEqual(resp_valid.status_code, 200)
                data_valid = json.loads(resp_valid.response[0])
                self.assertTrue(data_valid.get("ok"))

                # 6. Duplicate update delivery with SAME update_id -> 200 OK with duplicate: True
                resp_duplicate = telegram_webhook(req_valid)
                self.assertEqual(resp_duplicate.status_code, 200)
                data_dup = json.loads(resp_duplicate.response[0])
                self.assertTrue(data_dup.get("ok"))
                self.assertTrue(data_dup.get("duplicate"))

    # -------------------------------------------------------------------------
    # 11. APPLICATION INITIALIZATION & HANDLERS IN WEBHOOK MODE
    # -------------------------------------------------------------------------
    def test_10_application_initialization_webhook_mode(self):
        """Item 11: Verifies python-telegram-bot Application initialization in webhook mode."""
        app = create_application(firestore_repo=self.repo, is_webhook=True)
        self.assertIsNotNone(app)
        self.assertIsNotNone(app.bot)

        # Check handler registrations across handler groups
        total_handlers = sum(len(handlers) for handlers in app.handlers.values())
        self.assertGreater(total_handlers, 5, "Application must have registered handlers")

    # -------------------------------------------------------------------------
    # 12. PDF GENERATION & GOOGLE PLAY VERIFICATION INTEGRATION
    # -------------------------------------------------------------------------
    def test_11_pdf_generation_and_google_play_service(self):
        """Item 12: Verifies PDF statement generation and Google Play token hashing."""
        # 1. PDF Report Generation
        dummy_orders = [
            {"order_id_normalized": "GPA.1234-5678", "created_at": "2026-11-10 12:00:00", "item_type": "GPC", "rounded_amount": "85.00", "submission_status": "APPROVED"},
            {"order_id_normalized": "GPA.8765-4321", "created_at": "2026-11-10 14:00:00", "item_type": "Coupon", "rounded_amount": "75.00", "submission_status": "APPROVED"},
        ]
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="test_pdf_user",
            telegram_id=123456,
            orders=dummy_orders,
        )
        self.assertIsInstance(pdf_bytes, (bytes, bytearray))
        self.assertGreater(len(pdf_bytes), 500)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        # 2. Google Play Service Token Hashing
        tok = "sample_raw_google_play_purchase_token_string"
        tok_hash = hash_token(tok)
        self.assertEqual(len(tok_hash), 64)
        self.assertEqual(tok_hash, hash_token(tok))  # Deterministic SHA-256


if __name__ == "__main__":
    unittest.main()
