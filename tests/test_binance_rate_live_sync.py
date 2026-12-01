"""
Comprehensive unit & integration test suite verifying that setting or updating
the Binance USDT/BDT rate from the Admin Panel persists durably (with integer
paisa precision), syncs all aliases, invalidates caches, and takes effect
immediately across:
1. Admin Settings API (/api/admin/settings)
2. Admin Pricing API (/api/admin/pricing/rates & /api/admin/pricing/rates/preview)
3. Admin Payment Methods API (/api/admin/payment-methods/{id})
4. PayoutService.request_payout() & format_admin_payout_details()
5. SQLiteRepository.atomic_reserve_payout()
6. Live Telegram Bot handlers (Payment Method screen, Withdrawal confirmation,
   Withdrawal success message, Payment history, and localized messages)
"""

from decimal import Decimal
import json
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock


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

class MockInlineKeyboardButton:
    def __init__(self, text, callback_data=None, **kwargs):
        self.text = text
        self.callback_data = callback_data


class MockInlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


sys.modules["telegram"].InlineKeyboardButton = MockInlineKeyboardButton
sys.modules["telegram"].InlineKeyboardMarkup = MockInlineKeyboardMarkup
sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from config import (
    binance_rate_to_paisa,
    format_binance_rate,
    get_binance_usdt_bdt_rate,
    set_binance_usdt_bdt_rate,
)
from app.database.sqlite_repo import FirestoreRepository
from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request
from app.handlers.user_handlers import (
    _render_payment_methods_screen,
    ref_withdraw_callback,
)
from app.localization.messages import get_message
from app.services.ledger_service import LedgerService
from app.services.payment_method_service import PaymentMethodService
from app.services.payout_service import PayoutService, calculate_binance_usdt
from app.services.pricing_service import PricingService
from app.services.settings_service import AuditService, SETTING_DEFINITIONS, SettingsService
from app.services.user_service import UserService


def run_async(coro):
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestBinanceRateLiveSync(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.repo.invalidate_all_caches()
        PaymentMethodService.invalidate_all_caches()
        PricingService.invalidate_all_caches()
        UserService.invalidate_user_cache()
        set_binance_usdt_bdt_rate(None)
        SettingsService._runtime_settings = {
            k: str(v["default"]) for k, v in SETTING_DEFINITIONS.items()
        }

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.settings_service = SettingsService(firestore_repo=self.repo)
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
        self.payout_service = PayoutService(
            firestore_repo=self.repo,
            ledger_service=self.ledger_service,
            payment_method_service=self.payment_method_service,
            settings_service=self.settings_service,
        )

        self.admin_id = 999888
        self.session_mgr = AdminSessionManager()
        self.token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "username": "admin_binance", "role": "Super Admin"},
            password_verified=True,
        )
        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "x-telegram-user-id": str(self.admin_id),
        }

        self.uid = 776655
        self.user_service.get_or_create_user(self.uid, "binance_tester", "Binance Tester")
        self.user_service.update_binance_details(self.uid, binance_uid="11223344", binance_username="bin_user")

    def tearDown(self):
        set_binance_usdt_bdt_rate(None)
        SettingsService._runtime_settings = {
            k: str(v["default"]) for k, v in SETTING_DEFINITIONS.items()
        }

    def _call_admin_api(self, method: str, path: str, payload: dict = None) -> tuple:
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        status, _, raw_body = handle_admin_api_request(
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
            payout_service=self.payout_service,
            ledger_service=self.ledger_service,
            audit_service=self.audit_service,
            admin_ids={self.admin_id},
        )
        data = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        return status, data

    def _make_ctx(self, user_data=None):
        ctx = MagicMock()
        ctx.user_data = user_data if user_data is not None else {"lang": "en"}
        ctx.bot_data = {
            "user_service": self.user_service,
            "ledger_service": self.ledger_service,
            "payout_service": self.payout_service,
            "settings_service": self.settings_service,
            "payment_method_service": self.payment_method_service,
            "pricing_service": self.pricing_service,
            "firestore_repo": self.repo,
        }
        return ctx

    def test_01_admin_settings_update_binance_rate_syncs_aliases_and_paisa(self):
        """Saving binance_usdt_bdt_rate via Settings API updates aliases, integer paisa, and get_int without reverting to 129."""
        status, data = self._call_admin_api("POST", "/api/admin/settings", {
            "key": "binance_usdt_bdt_rate",
            "value": "125",
        })
        self.assertEqual(status, 200, f"Update failed: {data}")
        self.assertTrue(data.get("success"))

        # Verify authoritative value, aliases, integer paisa, and get_int (previously broken on '125.0')
        self.assertEqual(self.settings_service.get("binance_usdt_bdt_rate"), "125")
        self.assertEqual(self.settings_service.get("binance_rate"), "125")
        self.assertEqual(self.settings_service.get("binance_usdt_rate"), "125")
        self.assertEqual(self.settings_service.get("rate_binance_bdt"), "125")
        self.assertEqual(self.settings_service.get("binance_usdt_bdt_rate_paisa"), "12500")
        self.assertEqual(self.settings_service.get_int("binance_usdt_bdt_rate", 129), 125)
        self.assertEqual(self.settings_service.get_binance_usdt_rate(), Decimal("125.00"))
        self.assertEqual(self.settings_service.get_binance_usdt_rate_paisa(), 12500)
        self.assertEqual(get_binance_usdt_bdt_rate(self.settings_service), Decimal("125.00"))

        # Verify decimal rate (e.g., 126.75 -> 12675 paisa)
        status2, data2 = self._call_admin_api("POST", "/api/admin/settings", {
            "key": "binance_usdt_bdt_rate",
            "value": "126.75",
        })
        self.assertEqual(status2, 200, f"Decimal update failed: {data2}")
        self.assertEqual(self.settings_service.get("binance_usdt_bdt_rate"), "126.75")
        self.assertEqual(self.settings_service.get_binance_usdt_rate_paisa(), 12675)
        self.assertEqual(format_binance_rate(self.settings_service.get_binance_usdt_rate()), "126.75")
        self.assertEqual(binance_rate_to_paisa("126.75"), 12675)

    def test_02_pricing_api_saves_and_previews_binance_rate(self):
        """Currency & Pricing API updates Binance rate without touching Coupon rate and previews USDT impact."""
        status, data = self._call_admin_api("POST", "/api/admin/pricing/rates", {
            "rates": {
                "GPC": "85",
                "Coupon": "75",
                "Binance": "120",
            },
            "reason": "Market rate adjustment",
        })
        self.assertEqual(status, 200, f"Pricing update failed: {data}")
        self.assertEqual(data.get("binance_usdt_bdt_rate"), "120")
        self.assertEqual(data.get("binance_rate_paisa"), 12000)
        self.assertEqual(float(data["rates"]["Coupon"]["rate_bdt"]), 75.0)
        self.assertEqual(float(data["rates"]["GPC"]["rate_bdt"]), 85.0)

        # GET /api/admin/pricing/rates returns synced binance_usdt_bdt_rate
        g_status, g_data = self._call_admin_api("GET", "/api/admin/pricing/rates")
        self.assertEqual(g_status, 200)
        self.assertEqual(g_data.get("binance_usdt_bdt_rate"), "120")

        # Preview impact for changing Binance rate from 120 to 125
        p_status, p_data = self._call_admin_api("POST", "/api/admin/pricing/rates/preview", {
            "reward_type": "Binance",
            "new_rate": "125",
            "sample_amounts": [1250],
        })
        self.assertEqual(p_status, 200, f"Preview failed: {p_data}")
        impact = p_data["impact"]
        self.assertEqual(impact["output_currency"], "USDT")
        self.assertEqual(impact["samples"][0]["new_usdt"], 10.0)

    def test_03_payment_methods_api_updates_and_exposes_binance_rate(self):
        """Payment Methods API exposes live Binance rate and saves updates cleanly."""
        status, data = self._call_admin_api("POST", "/api/admin/payment-methods/binance_usdt", {
            "binance_usdt_bdt_rate": "135.5",
            "reason": "Updated from payment methods page",
        })
        self.assertEqual(status, 200, f"PM update failed: {data}")
        self.assertEqual(data["payment_method"]["binance_usdt_bdt_rate"], "135.5")
        self.assertEqual(self.settings_service.get("binance_usdt_bdt_rate"), "135.5")

        # List payment methods exposes updated rate on binance_usdt
        l_status, l_data = self._call_admin_api("GET", "/api/admin/payment-methods")
        self.assertEqual(l_status, 200)
        binance_method = next((m for m in l_data["payment_methods"] if m["id"] == "binance_usdt"), None)
        self.assertIsNotNone(binance_method)
        self.assertEqual(binance_method["binance_usdt_bdt_rate"], "135.5")
        self.assertEqual(binance_method["conversion_rate_paisa"], 13550)

    def test_04_payout_service_uses_live_configured_binance_rate(self):
        """PayoutService calculates USDT payout and stores conversion_rate using configured Binance rate."""
        # Set Binance rate to 125 BDT = 1 USDT
        status, _ = self._call_admin_api("POST", "/api/admin/settings", {
            "key": "binance_usdt_bdt_rate",
            "value": "125",
        })
        self.assertEqual(status, 200)

        # Credit 1250 BDT (125000 paisa) -> at 125 BDT/USDT, payout MUST be 10.00 USDT (not 9.69 USDT at 129!)
        self.repo.atomic_credit_order(self.uid, "GPA.BIN-LIVE-1", 125000, "GPC", order_updates={"list_price": 10})
        ok, reason, payout = self.payout_service.request_payout(
            user_id=self.uid,
            amount_paisa=125000,
            payment_method="Binance",
            recipient_wallet="11223344",
        )
        self.assertTrue(ok, f"Payout failed: {reason}")
        self.assertEqual(payout.get("payout_currency"), "USDT")
        self.assertEqual(payout.get("conversion_rate"), 125.0)
        self.assertEqual(payout.get("payout_amount_usdt"), 10.0)

        # Admin payout details must display 125 BDT = 1 USDT and 10.00 USDT
        details = self.payout_service.format_admin_payout_details(payout)
        self.assertIn("10.00 USDT", details)
        self.assertIn("Rate: 125 BDT = 1 USDT", details)
        self.assertNotIn("129 BDT = 1 USDT", details)

    def test_05_telegram_bot_screens_reflect_updated_binance_rate_immediately(self):
        """Telegram bot Payment Method screen, withdrawal confirmation, and success message all use updated Binance rate."""
        # Admin updates Binance rate to 120 BDT = 1 USDT
        status, _ = self._call_admin_api("POST", "/api/admin/settings", {
            "key": "binance_usdt_bdt_rate",
            "value": "120",
        })
        self.assertEqual(status, 200)

        # 1. Payment Method management screen shows "120 BDT per 1 USDT"
        mock_msg = AsyncMock()
        update_pm = MagicMock(
            effective_user=MagicMock(id=self.uid, username="binance_tester", first_name="Binance Tester"),
            effective_message=mock_msg,
            callback_query=None,
        )
        ctx = self._make_ctx(user_data={"lang": "en"})
        run_async(_render_payment_methods_screen(update_pm, ctx))
        pm_text = mock_msg.reply_text.call_args[0][0]
        self.assertIn("120 BDT per 1 USDT", pm_text)
        self.assertNotIn("129 BDT per 1 USDT", pm_text)

        # 2. Withdrawal selection confirmation shows 120 BDT = 1 USDT and 10.00 USDT for 1200 BDT
        self.repo.atomic_credit_order(self.uid, "GPA.BIN-LIVE-2", 120000, "GPC", order_updates={"list_price": 10})
        mock_query = AsyncMock()
        mock_query.data = "withdraw_select:binance"
        update_sel = MagicMock(
            effective_user=MagicMock(id=self.uid, username="binance_tester", first_name="Binance Tester"),
            callback_query=mock_query,
        )
        run_async(ref_withdraw_callback(update_sel, ctx))
        conf_text = mock_query.edit_message_text.call_args[0][0]
        self.assertIn("1200.00 BDT", conf_text)
        self.assertIn("120 BDT = 1 USDT", conf_text)
        self.assertIn("10.00 USDT", conf_text)
        self.assertNotIn("129 BDT = 1 USDT", conf_text)

        # 3. Withdrawal confirmation submission shows 120 BDT = 1 USDT and 10.00 USDT
        mock_query_confirm = AsyncMock()
        mock_query_confirm.id = "cbq-bin-120"
        mock_query_confirm.data = "withdraw_confirm"
        update_conf = MagicMock(
            effective_user=MagicMock(id=self.uid, username="binance_tester", first_name="Binance Tester"),
            callback_query=mock_query_confirm,
        )
        run_async(ref_withdraw_callback(update_conf, ctx))
        succ_text = mock_query_confirm.edit_message_text.call_args[0][0]
        self.assertIn("120 BDT = 1 USDT", succ_text)
        self.assertIn("10.00 USDT", succ_text)
        self.assertNotIn("129 BDT = 1 USDT", succ_text)

        # 4. Informational withdrawal methods message also uses live rate
        info_en = get_message("withdraw_methods_info", "en")
        self.assertIn("120 BDT per 1 USDT", info_en)
        self.assertNotIn("129 BDT per 1 USDT", info_en)

    def test_06_calculate_binance_usdt_with_explicit_rate(self):
        """calculate_binance_usdt honors explicit rate_bdt with ROUND_HALF_UP precision."""
        self.assertEqual(calculate_binance_usdt(Decimal("1250"), rate_bdt=Decimal("125")), Decimal("10.00"))
        self.assertEqual(calculate_binance_usdt(Decimal("500"), rate_bdt=Decimal("120")), Decimal("4.17"))
        self.assertEqual(calculate_binance_usdt(Decimal("1290")), Decimal("10.00"))


if __name__ == "__main__":
    unittest.main()
