"""
PlayOrderBot Client — User Inspection Real Bot Parity Test Suite
Validates that Admin Panel User Inspection (/full-profile and UserInspectionDrawer.jsx)
accurately reflects real Telegram bot user state:
1. Live product balances (available_gpc, available_coupon, refunded_gpc, refunded_coupon).
2. Effective user rates (custom_rate_bdt override vs global defaults for GPC and Coupon).
3. Integer paisa financial balances (available_paisa, pending_paisa, lifetime_paid_paisa, lifetime_earned_paisa).
4. Real-bot reward valuation calculation formula: (available_gpc * gpc_rate) + (available_coupon * coupon_rate).
5. UserInspectionDrawer.jsx syntax and absence of duplicate function declarations.
"""

import hashlib
import json
import os
import sys
import types
import unittest
from decimal import Decimal
from unittest.mock import MagicMock

# Mock external optional Google dependencies if not installed
for pkg_name in ["google", "google.oauth2", "googleapiclient"]:
    if pkg_name not in sys.modules:
        mod = types.ModuleType(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod
for submod in ["google.oauth2.service_account", "googleapiclient.discovery", "googleapiclient.errors"]:
    if submod not in sys.modules:
        sys.modules[submod] = MagicMock()

# Mock httpx if missing
if "httpx" not in sys.modules:
    h_mod = types.ModuleType("httpx")
    h_mod.Client = MagicMock()
    h_mod.AsyncClient = MagicMock()
    sys.modules["httpx"] = h_mod
elif not hasattr(sys.modules["httpx"], "Client"):
    sys.modules["httpx"].Client = MagicMock()

from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
from app.services.audit_service import AuditService
from app.services.ledger_service import LedgerService
from app.services.user_service import UserService


class TestUserInspectionRealBotSync(unittest.TestCase):
    def setUp(self):
        reset_session_runtime()
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.repo = FirestoreRepository(use_mock=True)
        self.ledger_svc = LedgerService(self.repo)
        self.user_svc = UserService(self.repo, self.ledger_svc)
        self.audit_svc = AuditService(self.repo)

        self.admin_id = 999888111
        self.session_mgr = AdminSessionManager()
        raw_token, self.session = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"role": "Super Admin", "is_super_admin": True, "roles": ["super_admin"]},
            password_verified=True,
        )
        self.admin_token = raw_token

        self.target_user_id = 777666555
        self.repo.get_or_create_user(
            self.target_user_id,
            username="testbotuser",
            first_name="Sheikh",
        )

    def test_full_profile_returns_real_bot_product_balances_and_rates(self):
        """GET /api/admin/users/{user_id}/full-profile includes product balances and effective rates."""
        user_id = 777666501
        self.repo.get_or_create_user(
            user_id,
            username="botuser1",
            first_name="Sheikh",
        )
        self.repo.set_setting("rate_usa_gpc_usd", "160.80")
        self.repo.set_setting("rate_coupon_usd", "140.00")
        # Credit user with GPC and Coupon balances
        self.repo.update_balances(
            user_id,
            available_paisa=50000,
            available_gpc=3,
            available_coupon=2,
            refunded_gpc=1,
            refunded_coupon=1,
        )

        status, headers, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{user_id}/full-profile",
            headers={"authorization": f"Bearer {self.admin_token}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            user_service=self.user_svc,
            ledger_service=self.ledger_svc,
            audit_service=self.audit_svc,
            admin_ids={self.admin_id},
            session_manager=self.session_mgr,
        )

        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        profile = data.get("profile", {})

        # Verify product counts
        self.assertEqual(profile.get("available_gpc"), 3)
        self.assertEqual(profile.get("available_coupon"), 2)
        self.assertEqual(profile.get("refunded_gpc"), 1)
        self.assertEqual(profile.get("refunded_coupon"), 1)

        # Verify financial summary includes product metrics
        fin = profile.get("financial_summary", {})
        self.assertEqual(fin.get("available_gpc"), 3)
        self.assertEqual(fin.get("available_coupon"), 2)
        self.assertEqual(fin.get("available_paisa"), 50000)
        self.assertEqual(fin.get("available_bdt"), 500.0)

        # Verify effective rates (default rates when no custom rate is set)
        eff = profile.get("effective_rates", {})
        self.assertEqual(eff.get("effective_gpc_rate"), 160.80)
        self.assertEqual(eff.get("effective_coupon_rate"), 140.00)
        self.assertFalse(eff.get("custom_rate_enabled"))

        # Verify calculated product reward: 3 * 160.80 + 2 * 140.00 = 482.40 + 280.00 = 762.40
        expected_calc = round((3 * 160.80) + (2 * 140.00), 2)
        self.assertEqual(profile.get("calculated_product_reward_bdt"), expected_calc)
        self.assertEqual(fin.get("calculated_product_reward_bdt"), expected_calc)

    def test_full_profile_custom_rate_override_real_bot_sync(self):
        """When custom_rate_enabled=True, effective rates and product reward valuation reflect custom rate."""
        user_id = 777666502
        self.repo.get_or_create_user(
            user_id,
            username="botuser2",
            first_name="Ibrahim",
        )
        self.repo.update_user(
            user_id,
            custom_rate_bdt=150.00,
            custom_rate_enabled=True,
        )
        self.repo.update_balances(
            user_id,
            available_paisa=30000,
            available_gpc=2,
            available_coupon=1,
        )

        status, headers, body = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{user_id}/full-profile",
            headers={"authorization": f"Bearer {self.admin_token}"},
            body_bytes=b"",
            firestore_repo=self.repo,
            user_service=self.user_svc,
            ledger_service=self.ledger_svc,
            audit_service=self.audit_svc,
            admin_ids={self.admin_id},
            session_manager=self.session_mgr,
        )

        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        profile = data.get("profile", {})
        eff = profile.get("effective_rates", {})

        self.assertTrue(eff.get("custom_rate_enabled"))
        self.assertEqual(eff.get("effective_gpc_rate"), 150.00)
        self.assertEqual(eff.get("effective_coupon_rate"), 150.00)

        # 2 * 150.00 + 1 * 150.00 = 450.00
        self.assertEqual(profile.get("calculated_product_reward_bdt"), 450.00)

    def test_frontend_drawer_has_no_duplicate_daily_limits_declaration(self):
        """UserInspectionDrawer.jsx contains exactly one handleSaveDailyLimits declaration."""
        drawer_path = os.path.join(self.project_root, "web", "src", "components", "UserInspectionDrawer.jsx")
        with open(drawer_path, "r", encoding="utf-8") as f:
            content = f.read()

        declarations = [
            line for line in content.splitlines()
            if "const handleSaveDailyLimits = async () =>" in line or "const handleSaveDailyLimits =" in line
        ]
        self.assertEqual(
            len(declarations),
            1,
            f"Expected exactly 1 declaration of handleSaveDailyLimits, found: {len(declarations)}",
        )

    def test_frontend_drawer_renders_real_bot_product_breakdown(self):
        """UserInspectionDrawer.jsx renders Real-Bot Live Product Breakdown."""
        drawer_path = os.path.join(self.project_root, "web", "src", "components", "UserInspectionDrawer.jsx")
        with open(drawer_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("Real-Bot Live Product Breakdown", content)
        self.assertIn("Available GPC", content)
        self.assertIn("Available Coupon", content)
        self.assertIn("Refunded GPC", content)
        self.assertIn("Refunded Coupon", content)
        self.assertIn("Bot Valuation:", content)

    def test_frontend_drawer_renders_activity_stream_and_controls(self):
        """UserInspectionDrawer.jsx renders Activity Stream, User-Wise Custom Rates, and Withdrawal Limits."""
        drawer_path = os.path.join(self.project_root, "web", "src", "components", "UserInspectionDrawer.jsx")
        with open(drawer_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("Complete User Activity Stream", content)
        self.assertIn("User-Wise Custom Reward Rates", content)
        self.assertIn("User Daily Withdrawal Limits & Quotas", content)
        self.assertIn("Min Withdrawal (BDT)", content)
        self.assertIn("Max Withdrawal (BDT)", content)
        self.assertIn("Daily Payout Count", content)
        self.assertIn("Master Rate (BDT)", content)
        self.assertIn("GPC Rate (BDT)", content)
        self.assertIn("Coupon Rate (BDT)", content)

    def test_protected_files_remain_clean_and_untouched(self):
        """Protected files must remain byte-for-byte unmodified."""
        expected_hashes = {
            os.path.join(self.project_root, "app", "handlers", "user_handlers.py"): "BA019817B89E7FFD90F79C54038DDEB4373ED6C35DE0DE44D50F0D7348F97826",
            os.path.join(self.project_root, "app", "localization", "messages.py"): "6A70791BD8C85855049C337C0143FD034F30636668181A9E07EAEAAA3964A9B3",
            os.path.join(self.project_root, "web", "src", "pages", "WithdrawalsPage.jsx"): "3F00C2FD54F30C358C4B05B6B7AF57CFE90C2263C7594301A13BE652E36659BC",
            os.path.join(self.project_root, "web", "src", "api", "client.js"): "B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0",
        }
        for file_path, expected_hash in expected_hashes.items():
            self.assertTrue(os.path.exists(file_path), f"File {file_path} must exist")
            with open(file_path, "rb") as f:
                actual_hash = hashlib.sha256(f.read()).hexdigest().upper()
            self.assertEqual(actual_hash, expected_hash, f"Integrity check failed for {file_path}")


if __name__ == "__main__":
    unittest.main()
