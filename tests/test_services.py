"""
Comprehensive unit test suite for PlayOrderBot database and service layer.
Uses isolated in-memory or temporary SQLite databases to guarantee test safety.
"""

from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile
import unittest
from app.database.connection import Database
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService


class TestServices(unittest.TestCase):
    def setUp(self):
        self.recent_date = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d")
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_playorderbot.db"
        self.db = Database(self.db_path)
        self.user_service = UserService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.order_service = OrderService(self.db, self.ledger_service)
        self.payout_service = PayoutService(self.db, self.ledger_service)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_user_registration_and_referral(self):
        # Register user 1
        u1 = self.user_service.get_or_create_user(
            telegram_id=1001, username="alice", first_name="Alice"
        )
        self.assertEqual(u1["telegram_id"], 1001)
        self.assertEqual(u1["account_status"], "ACTIVE")

        # Register user 2 referred by user 1
        u2 = self.user_service.get_or_create_user(
            telegram_id=1002, username="bob", first_name="Bob", referrer_id=1001
        )
        self.assertEqual(u2["referred_by"], 1001)
        self.assertEqual(self.user_service.count_referrals(1001), 1)

        # Test self-referral prevention
        u3 = self.user_service.get_or_create_user(
            telegram_id=1003, referrer_id=1003
        )
        self.assertIsNone(u3["referred_by"])

    def test_order_submission_and_duplicate_prevention(self):
        user = self.user_service.get_or_create_user(telegram_id=2001)
        user_id = user["id"]

        success, msg, order1 = self.order_service.submit_order(
            user_id=user_id,
            application_package="com.example.app",
            developer_reference="GooglePlay",
            raw_order_id="GPA.1234-5678-9012-34567",
            product_description="100 Gems",
            purchase_date=self.recent_date,
        )
        self.assertTrue(success)
        self.assertEqual(order1["submission_status"], "PENDING_REVIEW")

        # Duplicate check across users
        user2 = self.user_service.get_or_create_user(telegram_id=2002)
        success2, msg2, order2 = self.order_service.submit_order(
            user_id=user2["id"],
            application_package="com.example.app",
            developer_reference="GooglePlay",
            raw_order_id="gpa.1234-5678-9012-34567",  # case insensitive
            product_description="100 Gems",
            purchase_date=self.recent_date,
        )
        self.assertFalse(success2)
        self.assertIn("DUPLICATE_FOUND", msg2)

    def test_order_approval_and_ledger_crediting(self):
        user = self.user_service.get_or_create_user(telegram_id=3001)
        user_id = user["id"]

        _, _, order = self.order_service.submit_order(
            user_id=user_id,
            application_package="com.test.game",
            developer_reference="GooglePlay",
            raw_order_id="GPA.9999-0000-1111-22222",
            product_description="Starter Pack",
            purchase_date=self.recent_date,
        )

        # Initial balance should be 0
        bal = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal["available_paisa"], 0)

        # Admin approves order with 6000 paisa (60.00 BDT)
        ok, res = self.order_service.admin_review_order(
            order_code=order["order_code"],
            admin_telegram_id=999,
            decision="APPROVE",
            reward_amount_paisa=6000,
        )
        self.assertTrue(ok)
        self.assertEqual(res, "APPROVED")

        # Balance must now reflect 6000 paisa
        bal_after = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal_after["available_paisa"], 6000)
        self.assertEqual(bal_after["lifetime_credited_paisa"], 6000)

        # Double approval must be rejected
        ok2, res2 = self.order_service.admin_review_order(
            order_code=order["order_code"],
            admin_telegram_id=999,
            decision="APPROVE",
        )
        self.assertFalse(ok2)

    def test_payout_lifecycle_reservation_and_completion(self):
        user = self.user_service.get_or_create_user(telegram_id=4001)
        user_id = user["id"]

        # Directly credit user 30,000 paisa (300 BDT)
        self.ledger_service.append_entry(
            user_id=user_id,
            entry_type="ADMIN_ADJUSTMENT",
            amount_minor=30000,
            created_by="TEST",
            reason="Initial test balance",
        )

        # Request payout of full balance: 30,000 paisa (300 BDT)
        ok, msg, payout = self.payout_service.request_payout(
            user_id=user_id,
            amount_paisa=30000,
            payment_method="bKash",
            recipient_wallet="01711223344",
            min_payout_paisa=30000,
        )
        self.assertTrue(ok)
        self.assertEqual(payout["status"], "REQUESTED")

        # Available balance must immediately decrease to 0, reserved balance must be 300 BDT
        bal = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["reserved_paisa"], 30000)

        # Double spend attempt: requesting 25,000 BDT while active payout exists fails
        ok_ds, msg_ds, _ = self.payout_service.request_payout(
            user_id=user_id,
            amount_paisa=25000,
            payment_method="bKash",
            recipient_wallet="01711223344",
            min_payout_paisa=20000,
        )
        self.assertFalse(ok_ds)
        self.assertTrue("INSUFFICIENT_BALANCE" in msg_ds or "ACTIVE_PAYOUT_EXISTS" in msg_ds)

        # Admin marks payout as PAID
        ok_paid, res_paid = self.payout_service.admin_process_payout(
            payout_code=payout["payout_code"],
            admin_telegram_id=999,
            decision="PAID",
            payment_reference="BKASH_TRX_999888",
        )
        self.assertTrue(ok_paid)
        self.assertEqual(res_paid, "PAID")

        # Reserved balance must drop to 0, available remains 0
        bal_final = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal_final["available_paisa"], 0)
        self.assertEqual(bal_final["reserved_paisa"], 0)

    def test_payout_rejection_and_balance_release(self):
        user = self.user_service.get_or_create_user(telegram_id=5001)
        user_id = user["id"]

        self.ledger_service.append_entry(
            user_id=user_id,
            entry_type="ADMIN_ADJUSTMENT",
            amount_minor=40000,
            created_by="TEST",
        )

        ok, _, payout = self.payout_service.request_payout(
            user_id=user_id,
            amount_paisa=40000,
            payment_method="Nagad",
            recipient_wallet="01811223344",
            min_payout_paisa=30000,
        )
        self.assertTrue(ok)

        # Before rejection: available = 0, reserved = 40,000
        bal1 = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal1["available_paisa"], 0)
        self.assertEqual(bal1["reserved_paisa"], 40000)

        # Admin rejects payout
        ok_rej, res_rej = self.payout_service.admin_process_payout(
            payout_code=payout["payout_code"],
            admin_telegram_id=999,
            decision="REJECT",
            review_note="Invalid account",
        )
        self.assertTrue(ok_rej)
        self.assertEqual(res_rej, "REJECTED")

        # After rejection: the 40,000 must be released back to available balance!
        bal2 = self.ledger_service.get_user_balance(user_id)
        self.assertEqual(bal2["available_paisa"], 40000)
        self.assertEqual(bal2["reserved_paisa"], 0)

    def test_settings_and_maintenance_mode(self):
        self.assertFalse(self.settings_service.is_maintenance_mode())
        self.settings_service.set("maintenance_mode", "true", "ADMIN")
        self.assertTrue(self.settings_service.is_maintenance_mode())
        self.settings_service.set("maintenance_mode", "false", "ADMIN")
        self.assertFalse(self.settings_service.is_maintenance_mode())

    def test_language_preferences_and_onboarding_persistence(self):
        # 1. New user registration: is_new=True, language_selected=0
        u = self.user_service.get_or_create_user(telegram_id=5001, username="polyglot", first_name="Poly")
        self.assertTrue(u["is_new"])
        self.assertEqual(u["language_selected"], 0)
        self.assertFalse(self.user_service.has_saved_language(5001))

        # 2. Update language to each of the 10 supported languages
        languages = ["bn", "en", "hi", "ar", "ur", "es", "fr", "pt", "ru", "zh"]
        for lang in languages:
            self.user_service.update_language(telegram_id=5001, language=lang)
            user_rec = self.user_service.get_user_by_telegram_id(5001)
            self.assertEqual(user_rec["language"], lang)
            self.assertEqual(user_rec["language_selected"], 1)
            self.assertTrue(self.user_service.has_saved_language(5001))

        # 3. Invalid language code falls back to 'bn'
        self.user_service.update_language(telegram_id=5001, language="invalid_xyz")
        user_rec = self.user_service.get_user_by_telegram_id(5001)
        self.assertEqual(user_rec["language"], "bn")
        self.assertEqual(user_rec["language_selected"], 1)

        # 4. Existing user re-login / get_or_create_user: is_new=False, language preserved
        u_existing = self.user_service.get_or_create_user(telegram_id=5001, username="polyglot", first_name="Poly")
        self.assertFalse(u_existing["is_new"])
        self.assertEqual(u_existing["language_selected"], 1)
        self.assertTrue(self.user_service.has_saved_language(5001))


if __name__ == "__main__":
    unittest.main()

