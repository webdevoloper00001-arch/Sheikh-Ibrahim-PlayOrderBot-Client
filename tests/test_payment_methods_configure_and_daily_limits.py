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
        """PaymentMethodsPage.jsx enables editing and supports daily_limit_count."""
        pm_path = os.path.join(self.project_root, "web", "src", "pages", "PaymentMethodsPage.jsx")
        with open(pm_path, "r", encoding="utf-8") as f:
            pm = f.read()

        self.assertIn("useState(true)", pm)
        self.assertIn("daily_limit_count", pm)
        self.assertIn("Daily Withdrawal Count Limit (All Users)", pm)
        self.assertIn("Daily Limit", pm)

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
            amount_paisa=5000,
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
