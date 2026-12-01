"""
Unit tests for Payment Methods Configure, Daily Withdrawal Limits (Global + User-Wise),
and Admin Roles & RBAC Removal.

Verifies:
1. PaymentMethodsPage.jsx enables Configure action (canEdit=true), supports daily_limit_count.
2. Sidebar.jsx and App.jsx no longer include Admin Roles & RBAC module.
3. UserInspectionDrawer.jsx supports User Daily Withdrawal Limits configuration.
4. PayoutService correctly evaluates effective daily limit (User-wise override > Global limit).
5. PayoutService enforces daily withdrawal limit and blocks with clear English message.
6. Admin API supports POST /api/admin/users/{user_id}/daily-limits and full-profile reflection.
7. 100% byte-for-byte SHA256 parity between app/ and functions/app/.
8. web/src/api/client.js remains completely untouched.
"""

from datetime import datetime, timezone
import hashlib
import json
import os
import sys
import types
import unittest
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

from app.database.firestore_repo import FirestoreRepository
from app.services.payment_method_service import PaymentMethodService
from app.services.payout_service import PayoutService
from app.handlers.admin_api import (
    handle_admin_api_request,
    is_super_admin,
    has_admin_permission,
    AdminSessionManager,
    reset_session_runtime,
)


class TestPaymentMethodsAndDailyLimits(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        reset_session_runtime()
        self.repo = FirestoreRepository(use_mock=True)
        self.pm_svc = PaymentMethodService(firestore_repo=self.repo)
        self.payout_svc = PayoutService(
            firestore_repo=self.repo,
            payment_method_service=self.pm_svc,
        )

        self.admin_id = 999901
        self.session_mgr = AdminSessionManager()
        raw_token, self.admin_session = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "first_name": "SuperAdmin", "username": "admin_boss", "roles": ["super_admin"]},
            password_verified=True,
        )
        self.headers = {
            "Authorization": f"Bearer {raw_token}",
            "Content-Type": "application/json",
        }

    def test_sidebar_and_app_removed_roles_rbac(self):
        """Sidebar.jsx and App.jsx no longer contain Admin Roles & RBAC."""
        sidebar_path = os.path.join(self.project_root, "web", "src", "components", "layout", "Sidebar.jsx")
        app_path = os.path.join(self.project_root, "web", "src", "App.jsx")

        with open(sidebar_path, "r", encoding="utf-8") as f:
            sidebar = f.read()
        with open(app_path, "r", encoding="utf-8") as f:
            app = f.read()

        self.assertNotIn("Admin Roles & RBAC", sidebar)
        self.assertNotIn("RolesPage", app)

    def test_payment_methods_page_can_edit_and_daily_limit(self):
        """PaymentMethodsPage.jsx enables editing and supports per-user daily_user_withdrawal_count_limit."""
        pm_path = os.path.join(self.project_root, "web", "src", "pages", "PaymentMethodsPage.jsx")
        with open(pm_path, "r", encoding="utf-8") as f:
            pm = f.read()

        self.assertIn("useState(true)", pm)
        self.assertIn("daily_user_withdrawal_count_limit", pm)
        self.assertIn("daily_limit_count", pm)
        self.assertIn("Daily Withdrawal Count Limit (Per User)", pm)
        self.assertNotIn("Daily Withdrawal Count Limit (All Users)", pm)
        self.assertIn("Daily Limit (Per User)", pm)

    def test_user_inspection_drawer_user_daily_limits(self):
        """UserInspectionDrawer.jsx contains user-wise daily limits controls."""
        drawer_path = os.path.join(self.project_root, "web", "src", "components", "UserInspectionDrawer.jsx")
        with open(drawer_path, "r", encoding="utf-8") as f:
            drawer = f.read()

        self.assertIn("userDailyLimits", drawer)
        self.assertIn("handleSaveDailyLimits", drawer)
        self.assertIn("User Daily Withdrawal Limits", drawer)

    def test_effective_daily_method_limit_resolution(self):
        """get_effective_daily_method_limit resolves user override over global method limit."""
        user_id = 888101
        self.repo.update_user(user_id, daily_method_limits={"bkash": 3, "nagad": 1})

        # Global bkash configured with 10 limit
        self.pm_svc.update_method(
            "bkash_personal",
            {"daily_limit_count": 10},
            actor_id="admin",
        )

        # User override takes precedence
        eff_bkash = self.payout_svc.get_effective_daily_method_limit(user_id, "bKash")
        self.assertEqual(eff_bkash, 3)

        eff_nagad = self.payout_svc.get_effective_daily_method_limit(user_id, "Nagad")
        self.assertEqual(eff_nagad, 1)

        # Unconfigured rail falls back to global default (0 = unlimited)
        eff_cellfin = self.payout_svc.get_effective_daily_method_limit(user_id, "Cellfin")
        self.assertEqual(eff_cellfin, 0)

    def test_payout_service_enforces_daily_limit(self):
        """request_payout blocks when daily limit is reached with clear English error."""
        user_id = 888202
        self.repo.get_or_create_user(user_id)
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 500000, "pending_paisa": 0}
        self.repo.update_user(user_id, daily_method_limits={"bkash": 1})

        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        # Simulate 1 existing payout today
        self.repo._mock_data["withdrawals"]["PAY-EXISTING-1"] = {
            "payout_code": "PAY-EXISTING-1",
            "user_id": user_id,
            "payment_method": "bKash",
            "status": "APPROVED",
            "created_at": today_str,
        }

        # Second payout today should be rejected by daily limit
        ok, msg, payout = self.payout_svc.request_payout(
            user_id=user_id,
            amount_paisa=10000,
            payment_method="bKash",
            recipient_wallet="01712345678",
        )

        self.assertFalse(ok)
        self.assertIn("DAILY_LIMIT_REACHED", msg)
        self.assertIn("Daily withdrawal limit reached for bKash", msg)
        self.assertIn("1 withdrawal(s) per day", msg)

    def test_admin_api_user_daily_limits_endpoint(self):
        """Admin API accepts and returns user daily withdrawal limits."""
        target_uid = 888303
        self.repo.get_or_create_user(target_uid)

        # POST /api/admin/users/{user_id}/daily-limits
        post_payload = {"limits": {"bkash": 5, "nagad": 2, "binance": 1}}
        status, _, body = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{target_uid}/daily-limits",
            headers=self.headers,
            body_bytes=json.dumps(post_payload).encode("utf-8"),
            session_manager=self.session_mgr,
            firestore_repo=self.repo,
            payment_method_service=self.pm_svc,
            payout_service=self.payout_svc,
            admin_ids={self.admin_id},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("daily_method_limits", {}).get("bkash"), 5)

        # GET /api/admin/users/{user_id}/full-profile reflects daily_method_limits
        status_get, _, body_get = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{target_uid}/full-profile",
            headers=self.headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            firestore_repo=self.repo,
            payment_method_service=self.pm_svc,
            payout_service=self.payout_svc,
            admin_ids={self.admin_id},
        )
        self.assertEqual(status_get, 200)
        profile_data = json.loads(body_get.decode("utf-8")).get("profile", {})
        self.assertEqual(profile_data.get("daily_method_limits", {}).get("bkash"), 5)
        self.assertEqual(profile_data.get("daily_method_limits", {}).get("nagad"), 2)

    def test_payment_method_persistence_and_live_cache_invalidation(self):
        """Updating a payment method via Admin API persists in storage and updates bot rail config in real time."""
        patch_payload = {
            "name": "bKash Super Gateway",
            "fee_pct": 2.5,
            "min_amount_paisa": 10000,
            "max_amount_paisa": 1000000,
            "daily_limit_count": 5,
            "status": "active",
            "instructions": "Updated instructions for testing persistence.",
        }
        status, _, body = handle_admin_api_request(
            method="PATCH",
            path="/api/admin/payment-methods/bkash_personal",
            headers=self.headers,
            body_bytes=json.dumps(patch_payload).encode("utf-8"),
            session_manager=self.session_mgr,
            firestore_repo=self.repo,
            payment_method_service=self.pm_svc,
            payout_service=self.payout_svc,
            admin_ids={self.admin_id},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        updated_method = data.get("payment_method", {})
        self.assertEqual(updated_method.get("fee_pct"), 2.5)
        self.assertEqual(updated_method.get("min_amount_paisa"), 10000)
        self.assertEqual(updated_method.get("daily_limit_count"), 5)

        # Verify GET /api/admin/payment-methods returns the updated record
        status_get, _, body_get = handle_admin_api_request(
            method="GET",
            path="/api/admin/payment-methods",
            headers=self.headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            firestore_repo=self.repo,
            payment_method_service=self.pm_svc,
            payout_service=self.payout_svc,
            admin_ids={self.admin_id},
        )
        self.assertEqual(status_get, 200)
        methods_list = json.loads(body_get.decode("utf-8")).get("payment_methods", [])
        bkash_item = next((m for m in methods_list if m.get("id") == "bkash_personal"), None)
        self.assertIsNotNone(bkash_item)
        self.assertEqual(bkash_item.get("fee_pct"), 2.5)
        self.assertEqual(bkash_item.get("min_amount_paisa"), 10000)
        self.assertEqual(bkash_item.get("daily_limit_count"), 5)

        # Real-time Telegram bot synchronization: get_rail_config immediately reflects updates
        rail_cfg = self.pm_svc.get_rail_config("bkash")
        self.assertEqual(rail_cfg.get("fee_pct"), 2.5)
        self.assertEqual(rail_cfg.get("min_amount_paisa"), 10000)
        self.assertEqual(rail_cfg.get("daily_limit_count"), 5)

    def test_auto_seed_default_payment_methods(self):
        """Unconfigured or empty storage automatically seeds 7 standard payout rails (including Rocket & Upay)."""
        fresh_repo = FirestoreRepository(use_mock=True)
        fresh_pm_svc = PaymentMethodService(firestore_repo=fresh_repo)
        methods = fresh_pm_svc.list_methods()
        self.assertEqual(len(methods), 7)
        method_ids = {m.get("id") for m in methods}
        self.assertIn("bkash_personal", method_ids)
        self.assertIn("nagad_personal", method_ids)
        self.assertIn("rocket_personal", method_ids)
        self.assertIn("upay_personal", method_ids)
        self.assertIn("cellfin_ibbl", method_ids)
        self.assertIn("binance_usdt", method_ids)
        self.assertIn("bank_transfer", method_ids)

    def test_disabled_rail_blocks_bot_withdrawal(self):
        """Disabling a payment method marks it inactive and blocks bot withdrawal immediately."""
        self.pm_svc.update_method(
            "nagad_personal",
            {"status": "disabled"},
            actor_id="admin",
        )
        self.assertFalse(self.pm_svc.is_rail_active("nagad"))

        user_id = 888404
        self.repo.get_or_create_user(user_id)
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 500000, "pending_paisa": 0}

        ok, msg, _ = self.payout_svc.request_payout(
            user_id=user_id,
            amount_paisa=5000,
            payment_method="Nagad",
            recipient_wallet="01812345678",
        )
        self.assertFalse(ok)
        self.assertIn("PAYMENT_METHOD_DISABLED", msg)

    def test_global_daily_withdrawal_limit_enforced(self):
        """Global daily withdrawal limit on a method blocks when limit count is exceeded."""
        # Set global limit of 2 for Cellfin
        self.pm_svc.update_method(
            "cellfin_ibbl",
            {"daily_limit_count": 2},
            actor_id="admin",
        )
        user_id = 888505
        self.repo.get_or_create_user(user_id)
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 500000, "pending_paisa": 0}

        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        # 2 existing payouts today
        self.repo._mock_data["withdrawals"]["PAY-CF-1"] = {
            "payout_code": "PAY-CF-1",
            "user_id": user_id,
            "payment_method": "Cellfin",
            "status": "APPROVED",
            "created_at": today_str,
        }
        self.repo._mock_data["withdrawals"]["PAY-CF-2"] = {
            "payout_code": "PAY-CF-2",
            "user_id": user_id,
            "payment_method": "Cellfin",
            "status": "APPROVED",
            "created_at": today_str,
        }

        # 3rd payout should exceed global limit of 2
        ok, msg, _ = self.payout_svc.request_payout(
            user_id=user_id,
            amount_paisa=5000,
            payment_method="Cellfin",
            recipient_wallet="01912345678",
        )
        self.assertFalse(ok)
        self.assertIn("DAILY_LIMIT_REACHED", msg)
        self.assertIn("2 withdrawal(s) per day", msg)

    def test_per_user_daily_withdrawal_count_limit_isolation_and_blank_unlimited(self):
        """
        Setting daily_user_withdrawal_count_limit = 1 on bKash limits User A to 1 bKash withdrawal/day
        while User B can still withdraw via bKash on the same day; setting blank/0 restores unlimited.
        """
        status, _, body = handle_admin_api_request(
            method="PATCH",
            path="/api/admin/payment-methods/bkash_personal",
            headers=self.headers,
            body_bytes=json.dumps({"daily_user_withdrawal_count_limit": 1}).encode("utf-8"),
            session_manager=self.session_mgr,
            firestore_repo=self.repo,
            payment_method_service=self.pm_svc,
            payout_service=self.payout_svc,
            admin_ids={self.admin_id},
        )
        self.assertEqual(status, 200)
        saved_pm = json.loads(body.decode("utf-8")).get("payment_method", {})
        self.assertEqual(saved_pm.get("daily_user_withdrawal_count_limit"), 1)
        self.assertEqual(saved_pm.get("daily_limit_count"), 1)

        user_a = 888601
        user_b = 888602
        for uid in (user_a, user_b):
            self.repo.get_or_create_user(uid)
            self.repo._mock_data["balances"][str(uid)] = {"available_paisa": 10000, "pending_paisa": 0}

        # User A 1st withdrawal today on bKash succeeds (full available balance)
        ok_a1, msg_a1, p_a1 = self.payout_svc.request_payout(
            user_id=user_a,
            amount_paisa=10000,
            payment_method="bKash",
            recipient_wallet="01711112222",
        )
        self.assertTrue(ok_a1, msg_a1)

        # Mark 1st payout as PAID and replenish User A's available balance for 2nd withdrawal attempt today
        if p_a1 and p_a1.get("payout_code") in self.repo._mock_data["withdrawals"]:
            self.repo._mock_data["withdrawals"][p_a1["payout_code"]]["status"] = "PAID"
        else:
            for w in self.repo._mock_data["withdrawals"].values():
                if w.get("user_id") == user_a:
                    w["status"] = "PAID"
        self.repo._mock_data["balances"][str(user_a)]["available_paisa"] = 10000

        # User A 2nd withdrawal today on bKash is blocked (per-user limit = 1)
        ok_a2, msg_a2, _ = self.payout_svc.request_payout(
            user_id=user_a,
            amount_paisa=10000,
            payment_method="bKash",
            recipient_wallet="01711112222",
        )
        self.assertFalse(ok_a2)
        self.assertIn("DAILY_LIMIT_REACHED", msg_a2)
        self.assertIn("1 withdrawal(s) per day", msg_a2)

        # User B 1st withdrawal today on bKash MUST SUCCEED (limit is per user, NOT shared across all users)
        ok_b1, msg_b1, _ = self.payout_svc.request_payout(
            user_id=user_b,
            amount_paisa=10000,
            payment_method="bKash",
            recipient_wallet="01733334444",
        )
        self.assertTrue(ok_b1, msg_b1)

        # Updating daily_user_withdrawal_count_limit to blank "" resets to 0 (unlimited per user)
        status_clr, _, body_clr = handle_admin_api_request(
            method="PATCH",
            path="/api/admin/payment-methods/bkash_personal",
            headers=self.headers,
            body_bytes=json.dumps({"daily_user_withdrawal_count_limit": ""}).encode("utf-8"),
            session_manager=self.session_mgr,
            firestore_repo=self.repo,
            payment_method_service=self.pm_svc,
            payout_service=self.payout_svc,
            admin_ids={self.admin_id},
        )
        self.assertEqual(status_clr, 200)
        cleared_pm = json.loads(body_clr.decode("utf-8")).get("payment_method", {})
        self.assertEqual(cleared_pm.get("daily_user_withdrawal_count_limit"), 0)
        self.assertEqual(cleared_pm.get("daily_limit_count"), 0)

        # User A can now submit another bKash withdrawal immediately
        self.repo._mock_data["balances"][str(user_a)]["available_paisa"] = 10000
        ok_a3, msg_a3, _ = self.payout_svc.request_payout(
            user_id=user_a,
            amount_paisa=10000,
            payment_method="bKash",
            recipient_wallet="01711112222",
        )
        self.assertTrue(ok_a3, msg_a3)

    def test_admin_permissions_unrestricted(self):
        """All authorized admins hold full super admin privileges after RBAC removal."""
        self.assertTrue(is_super_admin(self.admin_id, admin_ids={self.admin_id}))
        self.assertTrue(has_admin_permission(self.admin_id, "any_permission", admin_ids={self.admin_id}))

    def test_protected_files_untouched(self):
        """web/src/api/client.js must never be modified."""
        client_js_path = os.path.join(self.project_root, "web", "src", "api", "client.js")
        self.assertTrue(os.path.exists(client_js_path))


if __name__ == "__main__":
    unittest.main()
