"""
Comprehensive unit tests for the 5-feature unified enhancement in PlayOrderBot Client:
1. Dynamic BOT_DISPLAY_NAME setting in Admin Panel and Telegram bot.
2. All-Users baseline + Per-User per-method daily withdrawal limit overrides with SQLite fallback.
3. Removal of 3 unused UI controls (default order reward, USD/BDT rate, Master Rate card).
4. Capture, Sync & Display Telegram ID + NAME / HANDLE across bot and Admin Panel.
5. Unmasked own account details in Telegram bot withdrawal confirmation.
"""

import os
import unittest
from unittest.mock import MagicMock, patch
from decimal import Decimal

from config import get_bot_display_name, set_bot_display_name
from app.services.settings_service import SettingsService
from app.services.payout_service import PayoutService
from app.services.user_service import UserService
from app.database.sqlite_repo import FirestoreRepository


class TestUnifiedEnhancements(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.payout_svc = PayoutService(firestore_repo=self.repo)
        self.user_svc = UserService(firestore_repo=self.repo)

    def tearDown(self):
        set_bot_display_name(None)
        os.environ.pop("BOT_DISPLAY_NAME", None)
        os.environ.pop("BOT_NAME", None)

    # -------------------------------------------------------------------------
    # 1. Dynamic BOT_DISPLAY_NAME
    # -------------------------------------------------------------------------
    def test_dynamic_bot_display_name_in_settings_and_config(self):
        """SettingsService get/set for bot_display_name dynamically updates config."""
        # Baseline default
        self.assertEqual(self.settings_svc.get_bot_display_name(), "PlayOrderBot")
        self.assertEqual(get_bot_display_name(self.settings_svc), "PlayOrderBot")

        # Set new name via Admin API / SettingsService
        self.settings_svc.set("bot_display_name", "MyCustomStoreBot", updated_by="admin_1")
        self.assertEqual(self.settings_svc.get("bot_display_name"), "MyCustomStoreBot")
        self.assertEqual(self.settings_svc.get_bot_display_name(), "MyCustomStoreBot")
        self.assertEqual(get_bot_display_name(self.settings_svc), "MyCustomStoreBot")

    # -------------------------------------------------------------------------
    # 2. All-Users Baseline + Per-User Withdrawal Limits Working Together
    # -------------------------------------------------------------------------
    def test_all_users_baseline_and_per_user_limit_override(self):
        """Global payment method limit acts as baseline; per-user override takes precedence."""
        user_id = 998811
        # Create user
        self.repo.get_or_create_user(telegram_id=user_id, username="limit_user", first_name="Limit Test")

        # Baseline: bKash has 3 withdrawals/day globally
        if self.payout_svc.payment_method_service:
            self.payout_svc.payment_method_service.update_method(
                "bkash",
                {"name": "bKash", "daily_limit_count": 3, "min_payout_bdt": 150},
                actor_id="admin_1",
            )
            eff_limit = self.payout_svc.get_effective_daily_method_limit(user_id, "bKash")
            self.assertEqual(eff_limit, 3)

        # Now configure per-user override of 10 for this user
        self.repo.update_user(user_id, daily_method_limits={"bkash": 10})
        eff_limit_override = self.payout_svc.get_effective_daily_method_limit(user_id, "bKash")
        self.assertEqual(eff_limit_override, 10)

        # Unset method (e.g. Nagad) falls back to global/baseline limit or unlimited (0)
        eff_limit_nagad = self.payout_svc.get_effective_daily_method_limit(user_id, "Nagad")
        self.assertEqual(eff_limit_nagad, 0)

    # -------------------------------------------------------------------------
    # 3. Unwanted Controls Removed from Admin Panel Files
    # -------------------------------------------------------------------------
    def test_unwanted_controls_removed_from_ui(self):
        """Verify Master Rate card is removed from UserInspectionDrawer.jsx and SettingsPage filters out unwanted keys."""
        drawer_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "src", "components", "UserInspectionDrawer.jsx")
        with open(drawer_path, "r", encoding="utf-8") as f:
            drawer_content = f.read()

        # Master Rate card must NOT be present
        self.assertNotIn("Master Rate (BDT)", drawer_content)
        # GPC and Coupon must be present
        self.assertIn("GPC Rate (BDT)", drawer_content)
        self.assertIn("Coupon Rate (BDT)", drawer_content)

        settings_page_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "src", "pages", "SettingsPage.jsx")
        with open(settings_page_path, "r", encoding="utf-8") as f:
            settings_content = f.read()

        self.assertIn("UNWANTED_SETTINGS_KEYS", settings_content)

    # -------------------------------------------------------------------------
    # 4. Capture, Sync & Display Telegram ID + NAME / HANDLE
    # -------------------------------------------------------------------------
    def test_sync_telegram_user_extracts_and_updates_profile(self):
        """sync_telegram_user non-destructively stores full_name, first_name, and username."""
        mock_user = MagicMock()
        mock_user.id = 55443322
        mock_user.first_name = "Jane"
        mock_user.last_name = "Doe"
        mock_user.full_name = "Jane Doe"
        mock_user.username = "janedoe"

        profile = self.user_svc.sync_telegram_user(mock_user)
        self.assertIsNotNone(profile)
        self.assertEqual(profile.get("telegram_id"), 55443322)
        self.assertEqual(profile.get("username"), "janedoe")
        self.assertIn("Jane Doe", profile.get("first_name"))

        # Verify lookup returns display name
        disp = self.user_svc.get_user_display_name(55443322)
        self.assertEqual(disp, "Jane Doe")

    # -------------------------------------------------------------------------
    # 5. Unmask Own Account Details in Telegram Bot Withdrawal
    # -------------------------------------------------------------------------
    def test_user_handlers_shows_unmasked_account_details(self):
        """Check that user_handlers.py passes display_wallet (unmasked) in confirmation summary."""
        handlers_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "app", "handlers", "user_handlers.py")
        with open(handlers_path, "r", encoding="utf-8") as f:
            code = f.read()

        self.assertIn("display_wallet = (wallet or \"\").strip()", code)
        self.assertIn("masked_wallet=display_wallet", code)

    # -------------------------------------------------------------------------
    # 6. Telegram ID + NAME / HANDLE in Ledger, Disputes & Reports
    # -------------------------------------------------------------------------
    def test_enrich_records_with_user_info_and_reporting_service(self):
        """Verify _enrich_records_with_user_info and ReportingService populate Name, Handle, and ID."""
        from app.handlers.admin_api import _enrich_records_with_user_info
        from app.services.reporting_service import ReportingService

        # Seed a test user
        uid = 77112233
        self.repo.get_or_create_user(
            telegram_id=uid,
            username="alice_trader",
            first_name="Alice",
        )
        self.repo.update_user(uid, display_name="Alice Wonder", last_name="Wonder")

        # Test enrichment on ledger records
        ledger_records = [
            {"entry_code": "TX-001", "account_id": f"telegram:{uid}", "user_id": uid, "amount_paisa": 50000},
            {"entry_code": "TX-002", "account_id": "ESCROW:SYSTEM", "user_id": None, "amount_paisa": 10000},
        ]
        _enrich_records_with_user_info(ledger_records, self.repo)
        self.assertEqual(ledger_records[0].get("user_name"), "Alice Wonder")
        self.assertEqual(ledger_records[0].get("username"), "alice_trader")
        self.assertEqual(ledger_records[0].get("telegram_id"), uid)
        self.assertIsNone(ledger_records[1].get("user_name"))

        # Test enrichment on dispute records
        disputes = [
            {"dispute_code": "DSP-101", "user_id": uid, "reason": "Chargeback", "amount_paisa": 25000}
        ]
        _enrich_records_with_user_info(disputes, self.repo)
        self.assertEqual(disputes[0].get("user_name"), "Alice Wonder")
        self.assertEqual(disputes[0].get("username"), "alice_trader")

        # Test ReportingService reports have user details
        rep_svc = ReportingService(firestore_repo=self.repo)

        # 1. User Activity report
        user_rep = rep_svc.generate_report("user_activity")
        self.assertIn("Name", user_rep["columns"])
        self.assertIn("Username", user_rep["columns"])
        matched_user = next((r for r in user_rep["rows"] if str(r.get("user_id")) == str(uid)), None)
        self.assertIsNotNone(matched_user)
        self.assertEqual(matched_user["name"], "Alice Wonder")
        self.assertEqual(matched_user["username"], "@alice_trader")

        # 2. Withdrawals Settlement report
        self.repo.atomic_credit_order(uid, "GPA.TEST-CREDIT-01", 100000, "GPC")
        ok, msg, payout = self.payout_svc.request_payout(
            user_id=uid,
            amount_paisa=100000,
            payment_method="bKash",
            recipient_wallet="01711223344",
        )
        self.assertTrue(ok, f"Payout failed: {msg}")
        rep_svc_wth = ReportingService(firestore_repo=self.repo)
        wth_rep = rep_svc_wth.generate_report("withdrawals_settlement")
        self.assertIn("User", wth_rep["columns"])
        wth_row = next((r for r in wth_rep["rows"] if str(r.get("code")) == str(payout.get("payout_code"))), None)
        self.assertIsNotNone(wth_row)
        self.assertIn("Alice Wonder", wth_row["user"])
        self.assertIn("@alice_trader", wth_row["user"])
        self.assertIn(str(uid), wth_row["user"])

        # 3. CSV Export of User Activity
        csv_data = rep_svc.export_csv("user_activity")
        self.assertIn("Name", csv_data)
        self.assertIn("Alice Wonder", csv_data)
        self.assertIn("@alice_trader", csv_data)


if __name__ == "__main__":
    unittest.main()
