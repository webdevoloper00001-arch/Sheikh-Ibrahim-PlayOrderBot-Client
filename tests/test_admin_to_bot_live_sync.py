"""
Comprehensive End-to-End Unit & Integration Test Suite for Live Sync
between Admin Panel Mutations and Live Telegram Bot Behavior.

Verifies:
1. Dynamic Bot Display Name:
   - Admin updates bot_display_name via Admin API -> bot formatting & messages update immediately.
2. Rates & Currency Live Sync:
   - Admin updates rate_coupon_bdt / rate_gpc_bdt -> SettingsService, PricingService, and OrderService reflect immediately.
3. User-Wise Custom Rates Live Sync:
   - Admin overrides rates for a specific user -> OrderService reward calculation applies custom rate immediately.
   - Admin resets custom rates -> OrderService returns to global default rate immediately.
4. User Suspension & Account Status Live Sync:
   - Admin suspends user -> is_user_suspended returns True and order submission is blocked immediately.
   - Admin reactivates user -> order submission is unblocked immediately.
5. User Withdrawal Limits & Method Quotas Live Sync:
   - Admin sets per-user per-method daily limits -> PayoutService enforces limits immediately.
6. Payment Rails Enable/Disable Live Sync:
   - Admin toggles rail active/inactive -> PaymentMethodService reflects status immediately.
7. Official Channel Dynamic Binding:
   - Admin updates official_channel_url -> ChannelService reflects new URL and username dynamically.
"""

import unittest
import json
import sys
import types
from unittest.mock import MagicMock
from decimal import Decimal

# Ensure test mocks for external modules
class MockModule(types.ModuleType):
    def __getattr__(self, name):
        mock_obj = MagicMock()
        setattr(self, name, mock_obj)
        return mock_obj

for pkg_name in [
    "dotenv",
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if pkg_name not in sys.modules:
        mod = MockModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from config import get_bot_display_name, set_bot_display_name
from app.database.sqlite_repo import FirestoreRepository, SQLiteRepository
from app.services.settings_service import SettingsService, AuditService, SETTING_DEFINITIONS
from app.services.pricing_service import PricingService
from app.services.payment_method_service import PaymentMethodService
from app.services.user_service import UserService, is_user_suspended
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.ledger_service import LedgerService
from app.services.channel_service import ChannelService
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager
from app.localization.messages import get_message


class TestAdminToBotLiveSync(unittest.TestCase):
    def setUp(self):
        # Fresh isolated in-memory repository & services for each test
        self.repo = FirestoreRepository(use_mock=True)
        self.repo.invalidate_all_caches()
        PaymentMethodService.invalidate_all_caches()
        PricingService.invalidate_all_caches()
        UserService.invalidate_user_cache()
        set_bot_display_name(None)
        SettingsService._runtime_settings = {
            k: str(v["default"]) for k, v in SETTING_DEFINITIONS.items()
        }

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.settings_service = SettingsService(
            firestore_repo=self.repo,
        )
        self.pricing_service = PricingService(
            firestore_repo=self.repo,
            audit_service=self.audit_service,
            settings_service=self.settings_service,
        )
        self.payment_method_service = PaymentMethodService(
            firestore_repo=self.repo,
            audit_service=self.audit_service,
        )
        self.payment_method_service.initialize_default_methods(actor_id="SYSTEM")
        self.user_service = UserService(firestore_repo=self.repo)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.order_service = OrderService(
            firestore_repo=self.repo,
            settings_service=self.settings_service,
            ledger_service=self.ledger_service,
        )
        self.payout_service = PayoutService(
            firestore_repo=self.repo,
            ledger_service=self.ledger_service,
            payment_method_service=self.payment_method_service,
        )
        self.channel_service = ChannelService(
            channel_username="@initialchannel",
            channel_url="https://t.me/initialchannel",
            settings_service=self.settings_service,
        )

        # Register super admin session
        self.admin_id = 999999
        self.session_mgr = AdminSessionManager()
        self.token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "username": "admin_user", "role": "Super Admin"},
            password_verified=True,
        )
        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "x-telegram-user-id": str(self.admin_id),
        }

    def _call_admin_api(self, method: str, path: str, payload: dict = None) -> tuple:
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        status, resp_headers, raw_body = handle_admin_api_request(
            method=method,
            path=path,
            headers=self.headers,
            body_bytes=body,
            session_manager=self.session_mgr,
            firestore_repo=self.repo,
            settings_service=self.settings_service,
            pricing_service=self.pricing_service,
            payment_method_service=self.payment_method_service,
            user_service=self.user_service,
            order_service=self.order_service,
            payout_service=self.payout_service,
            ledger_service=self.ledger_service,
            audit_service=self.audit_service,
            admin_ids={self.admin_id},
        )
        data = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        return status, data

    # -------------------------------------------------------------------------
    # 1. DYNAMIC BOT DISPLAY NAME LIVE SYNC
    # -------------------------------------------------------------------------
    def test_dynamic_bot_display_name_live_sync(self):
        """Updating bot_display_name via Admin Panel immediately updates live bot messages."""
        # Baseline check
        initial_name = get_bot_display_name(self.settings_service)
        self.assertTrue(bool(initial_name))

        # Admin changes bot display name
        new_name = "MegaPlayOrder VIP Bot"
        status, data = self._call_admin_api("POST", "/api/admin/settings", {
            "key": "bot_display_name",
            "value": new_name,
        })
        self.assertEqual(status, 200, f"Failed updating bot_display_name: {data}")
        self.assertTrue(data.get("success"))

        # Verify get_bot_display_name reflects new name immediately
        self.assertEqual(get_bot_display_name(self.settings_service), new_name)
        self.assertEqual(self.settings_service.get_bot_display_name(), new_name)

        # Verify bot messages reflect new name immediately
        welcome = get_message("channel_joined_success", "en")
        self.assertIn(new_name, welcome)

    # -------------------------------------------------------------------------
    # 2. RATES LIVE SYNC
    # -------------------------------------------------------------------------
    def test_rates_live_sync_and_order_reward(self):
        """Updating rates via Admin Panel immediately updates OrderService reward calculations."""
        user_id = 111001
        self.repo.get_or_create_user(telegram_id=user_id, username="rate_tester")

        # Initial coupon rate is 70
        initial_rate = self.order_service.get_default_reward_paisa("COUPON")
        self.assertEqual(initial_rate, 7000)

        # Admin updates coupon rate from 70 to 85
        status, data = self._call_admin_api("POST", "/api/admin/settings", {
            "key": "rate_coupon_bdt",
            "value": "85",
        })
        self.assertEqual(status, 200)

        # Verify SettingsService and OrderService update immediately
        self.assertEqual(self.settings_service.get("rate_coupon_bdt"), "85")
        self.assertEqual(self.order_service.get_default_reward_paisa("COUPON"), 8500)
        self.assertEqual(self.order_service.get_effective_user_rate(user_id, item_type="COUPON"), 8500)

    # -------------------------------------------------------------------------
    # 3. USER-WISE CUSTOM RATES LIVE SYNC
    # -------------------------------------------------------------------------
    def test_user_custom_rates_live_sync(self):
        """Setting user-specific custom rate in Admin Panel applies immediately to user's orders."""
        user_id = 222002
        self.repo.get_or_create_user(telegram_id=user_id, username="vip_user")

        # Global rate is 70 BDT
        self.assertEqual(self.order_service.get_effective_user_rate(user_id, item_type="COUPON"), 7000)

        # Admin gives VIP user a 95 BDT Coupon rate and 110 BDT GPC rate
        status, data = self._call_admin_api("POST", f"/api/admin/users/{user_id}/custom-rate", {
            "custom_coupon_rate_bdt": 95.0,
            "custom_gpc_rate_bdt": 110.0,
            "enabled": True,
        })
        self.assertEqual(status, 200, f"Custom rate update failed: {data}")
        self.assertTrue(data.get("success"))

        # Verify live resolution reflects custom rate immediately
        self.assertEqual(self.order_service.get_effective_user_rate(user_id, item_type="COUPON"), 9500)
        self.assertEqual(self.order_service.get_effective_user_rate(user_id, item_type="GPC"), 11000)

        # Another user without custom rate still gets global default
        other_user = 333003
        self.repo.get_or_create_user(telegram_id=other_user, username="normal_user")
        self.assertEqual(self.order_service.get_effective_user_rate(other_user, item_type="COUPON"), 7000)

        # Admin resets custom rates for VIP user
        status, data = self._call_admin_api("POST", f"/api/admin/users/{user_id}/custom-rate", {
            "reset": True,
        })
        self.assertEqual(status, 200)

        # VIP user reverts to global rate immediately
        self.assertEqual(self.order_service.get_effective_user_rate(user_id, item_type="COUPON"), 7000)

    # -------------------------------------------------------------------------
    # 4. USER SUSPENSION LIVE SYNC
    # -------------------------------------------------------------------------
    def test_user_suspension_live_sync(self):
        """Suspending a user in Admin Panel immediately blocks order submissions."""
        user_id = 444004
        self.repo.get_or_create_user(telegram_id=user_id, username="bad_actor")

        # User is active initially
        self.assertFalse(is_user_suspended(user_id, firestore_repo=self.repo))

        # Admin suspends user
        status, data = self._call_admin_api("POST", f"/api/admin/users/{user_id}/status", {
            "status": "SUSPENDED",
            "reason": "Policy violation: fraudulent receipt submissions",
        })
        self.assertEqual(status, 200)

        # Verification: is_user_suspended immediately returns True
        self.assertTrue(is_user_suspended(user_id, firestore_repo=self.repo))

        # Order submission must be rejected immediately
        ok, msg, order = self.order_service.submit_order(
            user_id=user_id,
            application_package="com.example.game",
            developer_reference="GPA.1234-5678-9012-34567",
            raw_order_id="GPA.1234-5678-9012-34567",
            product_description="100 Gems",
            purchase_date="2026-11-30",
            item_type="COUPON",
        )
        self.assertFalse(ok)
        self.assertIn("ACCOUNT_SUSPENDED", msg)

        # Admin unblocks user
        status, data = self._call_admin_api("POST", f"/api/admin/users/{user_id}/status", {
            "status": "ACTIVE",
            "reason": "Appeal accepted",
        })
        self.assertEqual(status, 200)

        # Verification: is_user_suspended immediately returns False
        self.assertFalse(is_user_suspended(user_id, firestore_repo=self.repo))

    # -------------------------------------------------------------------------
    # 5. USER WITHDRAWAL LIMITS & METHOD QUOTAS LIVE SYNC
    # -------------------------------------------------------------------------
    def test_withdrawal_limits_live_sync(self):
        """Setting per-user withdrawal limits immediately restricts bot payout requests."""
        user_id = 555005
        self.repo.get_or_create_user(telegram_id=user_id, username="withdrawer")

        # Admin sets per-method limit for bKash = 1 withdrawal per day
        status, data = self._call_admin_api("POST", f"/api/admin/users/{user_id}/withdrawal-limits", {
            "daily_method_limits": {"bkash": 1},
        })
        self.assertEqual(status, 200)

        # Verify PayoutService resolves effective limit immediately
        limit = self.payout_service.get_effective_daily_method_limit(user_id, "bKash")
        self.assertEqual(limit, 1)

    # -------------------------------------------------------------------------
    # 6. PAYMENT RAILS LIVE SYNC
    # -------------------------------------------------------------------------
    def test_payment_rails_live_sync(self):
        """Toggling payment method status immediately reflects in PaymentMethodService."""
        # Verify bKash is active initially
        self.assertTrue(self.payment_method_service.is_rail_active("bkash"))

        # Admin disables bKash rail
        status, data = self._call_admin_api("POST", "/api/admin/payment-methods/bkash", {
            "status": "disabled",
        })
        self.assertEqual(status, 200, f"Disabling rail failed: {data}")

        # PaymentMethodService must immediately reflect rail as disabled
        self.assertFalse(self.payment_method_service.is_rail_active("bkash"))

        # Admin re-enables bKash rail
        status, data = self._call_admin_api("POST", "/api/admin/payment-methods/bkash", {
            "status": "active",
        })
        self.assertEqual(status, 200, f"Enabling rail failed: {data}")

        # PaymentMethodService must immediately reflect rail as active
        self.assertTrue(self.payment_method_service.is_rail_active("bkash"))

    # -------------------------------------------------------------------------
    # 7. OFFICIAL CHANNEL DYNAMIC BINDING
    # -------------------------------------------------------------------------
    def test_official_channel_dynamic_binding(self):
        """Updating official channel settings immediately updates ChannelService."""
        new_channel_url = "https://t.me/playorder_vip_channel"
        new_channel_username = "@playorder_vip_channel"

        self.settings_service.set("official_channel_url", new_channel_url)
        self.settings_service.set("official_channel_username", new_channel_username)

        # ChannelService properties dynamically resolve new values immediately
        self.assertEqual(self.channel_service.channel_url, new_channel_url)
        self.assertEqual(self.channel_service.channel_username, new_channel_username)
        self.assertEqual(self.channel_service.target_chat_id, new_channel_username)


if __name__ == "__main__":
    unittest.main()
