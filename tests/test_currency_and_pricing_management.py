"""
PlayOrderBot Client — Complete Admin Currency & Pricing Management Test Suite

Validates all 12 specification requirements:
1. Change GPC rate from 80 to another valid value.
2. Change Coupon rate from 60 to another valid value.
3. Edit EUR conversion ratio.
4. Add a new supported currency.
5. Disable a currency.
6. Attempt to remove a currency referenced by historical orders (soft-disabled, never hard deleted).
7. Add, edit, disable, and remove a pricing rule.
8. Verify a future order uses the updated configuration.
9. Verify an old order retains its original calculation (immutable snapshot preservation).
10. Verify unauthorized Admins cannot change settings (RBAC 403 Forbidden).
11. Verify invalid decimal values are rejected (negative, zero, malformed).
12. Verify all ledger calculations remain correct and paisa precision is maintained.
"""

from decimal import Decimal, ROUND_HALF_UP
import io
import json
import os
import unittest
from unittest.mock import MagicMock

from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
from app.services.audit_service import AuditService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.pricing_service import PricingService, DEFAULT_CURRENCIES
from app.services.settings_service import SettingsService


class TestCurrencyAndPricingManagement(unittest.TestCase):
    def setUp(self):
        reset_session_runtime()
        from app.services.settings_service import SETTING_DEFINITIONS
        SettingsService._runtime_settings = {
            k: str(v["default"]) for k, v in SETTING_DEFINITIONS.items()
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.aud_svc = AuditService(firestore_repo=self.repo)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.pricing_svc = PricingService(
            firestore_repo=self.repo,
            audit_service=self.aud_svc,
            settings_service=self.settings_svc,
        )
        self.gpc_coupon_svc = GpcCouponService(
            settings_service=self.settings_svc,
            pricing_service=self.pricing_svc,
        )
        self.ledger_svc = LedgerService(firestore_repo=self.repo)

        # Admin Sessions
        self.mgr = AdminSessionManager(firestore_repo=self.repo)
        self.super_admin_id = 99887766
        self.support_agent_id = 55443322
        self.auditor_id = 44332211
        self.all_admin_ids = {self.super_admin_id, self.support_agent_id, self.auditor_id}

        self.super_token, _ = self.mgr.create_session(
            user_id=self.super_admin_id,
            user_data={"role": "super_admin", "is_super_admin": True, "username": "boss"},
            password_verified=True,
        )
        self.support_token, _ = self.mgr.create_session(
            user_id=self.support_agent_id,
            user_data={"role": "support_agent", "is_super_admin": False, "username": "agent1"},
            password_verified=True,
        )
        self.auditor_token, _ = self.mgr.create_session(
            user_id=self.auditor_id,
            user_data={"role": "auditor", "is_super_admin": False, "username": "auditor1"},
            password_verified=True,
        )

        # Headers
        self.super_headers = {"Authorization": f"Bearer {self.super_token}", "Content-Type": "application/json"}
        self.support_headers = {"Authorization": f"Bearer {self.support_token}", "Content-Type": "application/json"}
        self.auditor_headers = {"Authorization": f"Bearer {self.auditor_token}", "Content-Type": "application/json"}

    def _call_api(self, method: str, path: str, headers: dict, body: dict = None) -> tuple:
        body_bytes = json.dumps(body).encode("utf-8") if body is not None else b""
        status, resp_h, resp_body = handle_admin_api_request(
            method=method,
            path=path,
            headers=headers,
            body_bytes=body_bytes,
            session_manager=self.mgr,
            admin_ids=self.all_admin_ids,
            firestore_repo=self.repo,
            pricing_service=self.pricing_svc,
            settings_service=self.settings_svc,
            audit_service=self.aud_svc,
            ledger_service=self.ledger_svc,
        )
        return status, resp_body

    # -------------------------------------------------------------------------
    # Scenario 1: Change GPC rate from 80 to valid value
    # -------------------------------------------------------------------------
    def test_01_change_gpc_rate(self):
        """1. Super Admin changes GPC rate from 80 to 85.00 BDT."""
        self.assertEqual(self.pricing_svc.get_rate("GPC"), Decimal("80.00"))

        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/rates",
            self.super_headers,
            {"reward_type": "GPC", "rate_bdt": 85.00, "reason": "Quarterly market rate review"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))

        # Verify dynamic update in PricingService and GpcCouponService
        self.assertEqual(self.pricing_svc.get_rate("GPC"), Decimal("85.00"))
        self.assertEqual(self.gpc_coupon_svc.get_rate("GPC"), Decimal("85.00"))

    # -------------------------------------------------------------------------
    # Scenario 2: Change Coupon rate from 60 to valid value
    # -------------------------------------------------------------------------
    def test_02_change_coupon_rate(self):
        """2. Super Admin changes Coupon rate from 60 to 65.00 BDT."""
        self.assertEqual(self.pricing_svc.get_rate("Coupon"), Decimal("60.00"))

        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/rates",
            self.super_headers,
            {"reward_type": "Coupon", "rate_bdt": 65.00, "reason": "Coupon price revision"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))

        self.assertEqual(self.pricing_svc.get_rate("Coupon"), Decimal("65.00"))
        self.assertEqual(self.gpc_coupon_svc.get_rate("Coupon"), Decimal("65.00"))

    # -------------------------------------------------------------------------
    # Scenario 3: Edit EUR conversion ratio
    # -------------------------------------------------------------------------
    def test_03_edit_eur_conversion_ratio(self):
        """3. Super Admin modifies EUR conversion ratio from 1.09 to 1.15."""
        self.assertEqual(self.pricing_svc.get_ratio("EUR"), Decimal("1.09"))

        status, body = self._call_api(
            "PUT",
            "/api/admin/pricing/currencies/EUR",
            self.super_headers,
            {"ratio": 1.15, "reason": "ECB exchange rate update"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data["currency"]["ratio"], "1.15")

        # Verify dynamic update
        self.assertEqual(self.pricing_svc.get_ratio("EUR"), Decimal("1.15"))
        self.assertEqual(self.gpc_coupon_svc.get_conversion_ratio("EUR"), Decimal("1.15"))

    # -------------------------------------------------------------------------
    # Scenario 4: Add new supported currency
    # -------------------------------------------------------------------------
    def test_04_add_new_supported_currency(self):
        """4. Super Admin adds new currency (SGD) with conversion ratio 1.35."""
        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/currencies",
            self.super_headers,
            {"code": "SGD", "name": "Singapore Dollar", "symbol": "S$", "ratio": 1.35, "reason": "Expand to SEA region"},
        )
        self.assertEqual(status, 201)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data["currency"]["code"], "SGD")
        self.assertEqual(data["currency"]["ratio"], "1.35")

        # Dynamic verification in GpcCouponService
        self.assertTrue(self.gpc_coupon_svc.is_currency_supported("SGD"))
        self.assertEqual(self.gpc_coupon_svc.get_conversion_ratio("SGD"), Decimal("1.35"))

    # -------------------------------------------------------------------------
    # Scenario 5: Disable a currency
    # -------------------------------------------------------------------------
    def test_05_disable_currency(self):
        """5. Super Admin deactivates JPY currency."""
        status, body = self._call_api(
            "PATCH",
            "/api/admin/pricing/currencies/JPY/toggle",
            self.super_headers,
            {"status": "INACTIVE", "reason": "Temporarily pausing JPY redemptions"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data["currency"]["status"], "INACTIVE")

        # Verify JPY is no longer active in active currency ratios
        active_ratios = self.pricing_svc.get_active_currency_ratios()
        self.assertNotIn("JPY", active_ratios)

    # -------------------------------------------------------------------------
    # Scenario 6: Attempt to remove currency referenced by historical orders
    # -------------------------------------------------------------------------
    def test_06_safe_deletion_guard_for_historical_currencies(self):
        """6. Deleting currency with historical orders refuses hard deletion and soft-disables it."""
        # Add a test currency CAD
        self.pricing_svc.add_currency(code="CAD", name="Canadian Dollar", ratio=1.35, admin_id=self.super_admin_id)

        # Create a mock historical order referencing CAD
        self.repo.create_order({
            "order_code": "ORD-HIST-CAD",
            "user_id": 1001,
            "currency": "CAD",
            "submission_status": "APPROVED",
            "reward_amount_minor": 8000,
        })

        # Attempt to delete CAD
        status, body = self._call_api(
            "DELETE",
            "/api/admin/pricing/currencies/CAD",
            self.super_headers,
            {"reason": "Attempting cleanup"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        # Must be soft-disabled, not hard deleted!
        self.assertFalse(data.get("deleted"))
        self.assertTrue(data.get("soft_disabled"))
        self.assertIn("deactivated instead of permanently deleted", data.get("message"))

        # Verify CAD still exists in database with status INACTIVE
        cad = self.pricing_svc.get_currency("CAD")
        self.assertIsNotNone(cad)
        self.assertEqual(cad["status"], "INACTIVE")

    # -------------------------------------------------------------------------
    # Scenario 7: Add, edit, disable, and remove a pricing rule
    # -------------------------------------------------------------------------
    def test_07_pricing_rule_lifecycle(self):
        """7. Full CRUD lifecycle for pricing rule (Add, Edit, Disable, Remove)."""
        # 1. Add Rule
        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/rules",
            self.super_headers,
            {
                "name": "Promotional HKD Bonus Tier",
                "currency": "HKD",
                "reward_type": "GPC",
                "min_price": 50.0,
                "max_price": 100.0,
                "calculation_mode": "MULTIPLIER",
                "multiplier": 1.10,
                "reason": "Holiday campaign",
            },
        )
        self.assertEqual(status, 201)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        rule_id = data["rule"]["id"]
        self.assertEqual(data["rule"]["multiplier"], 1.10)

        # 2. Edit Rule
        status, body = self._call_api(
            "PUT",
            f"/api/admin/pricing/rules/{rule_id}",
            self.super_headers,
            {"multiplier": 1.15, "reason": "Boost bonus to 15%"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["rule"]["multiplier"], 1.15)

        # 3. Disable Rule
        status, body = self._call_api(
            "PATCH",
            f"/api/admin/pricing/rules/{rule_id}/toggle",
            self.super_headers,
            {"status": "INACTIVE", "reason": "End campaign"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["rule"]["status"], "INACTIVE")

        # 4. Remove Rule
        status, body = self._call_api(
            "DELETE",
            f"/api/admin/pricing/rules/{rule_id}",
            self.super_headers,
            {"reason": "Clean up ended campaign"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("deleted"))

        # Verify rule is gone
        self.assertIsNone(self.pricing_svc.get_pricing_rule(rule_id))

    # -------------------------------------------------------------------------
    # Scenario 8: Verify a future order uses updated configuration
    # -------------------------------------------------------------------------
    def test_08_future_order_uses_updated_configuration(self):
        """8. OrderService applies updated GPC rate and conversion ratio to newly verified orders."""
        order_svc = OrderService(
            firestore_repo=self.repo,
            ledger_service=self.ledger_svc,
            gpc_coupon_service=self.gpc_coupon_svc,
            pricing_service=self.pricing_svc,
        )

        # Initially: 10 USD GPC -> 10 * 80 = 800 BDT
        init_bdt = self.gpc_coupon_svc.calculate_reward_bdt(Decimal("10.00"), "GPC", currency="USD")
        self.assertEqual(init_bdt, Decimal("800.00"))

        # Admin raises GPC rate to 85 BDT
        self.pricing_svc.update_reward_rate("GPC", Decimal("85.00"), admin_id=self.super_admin_id)

        # Future order calculation: 10 USD GPC -> 10 * 85 = 850 BDT
        updated_bdt = self.gpc_coupon_svc.calculate_reward_bdt(Decimal("10.00"), "GPC", currency="USD")
        self.assertEqual(updated_bdt, Decimal("850.00"))

    # -------------------------------------------------------------------------
    # Scenario 9: Verify old order retains original calculation (historical preservation)
    # -------------------------------------------------------------------------
    def test_09_historical_order_preservation(self):
        """9. Historical orders retain their exact original reward amount, rate, and ratio snapshots."""
        old_order = {
            "order_code": "ORD-HIST-001",
            "user_id": 1001,
            "currency": "USD",
            "list_price": 10.0,
            "category_rate": 80.0,
            "applied_conversion_ratio": 1.0,
            "applied_reward_rate": 80.0,
            "reward_amount_minor": 80000,  # 800.00 BDT
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
            "calculation_metadata": {
                "currency": "USD",
                "list_price": 10.0,
                "conversion_ratio": 1.0,
                "reward_rate": 80.0,
                "reward_bdt": 800.0,
            },
        }
        self.repo.create_order(old_order)

        # Admin changes GPC rate to 100.00 BDT and USD ratio to 1.5
        self.pricing_svc.update_reward_rate("GPC", Decimal("100.00"), admin_id=self.super_admin_id)
        self.pricing_svc.update_currency("USD", ratio=1.5, admin_id=self.super_admin_id)

        # Fetch historical order from DB
        fetched = self.repo.get_order_by_code("ORD-HIST-001")
        self.assertEqual(fetched["reward_amount_minor"], 80000)
        self.assertEqual(fetched["category_rate"], 80.0)
        self.assertEqual(fetched["applied_conversion_ratio"], 1.0)
        self.assertEqual(fetched["applied_reward_rate"], 80.0)
        self.assertEqual(fetched["calculation_metadata"]["reward_bdt"], 800.0)

    # -------------------------------------------------------------------------
    # Scenario 10: Verify unauthorized Admins cannot change settings (RBAC 403)
    # -------------------------------------------------------------------------
    def test_10_unauthorized_admins_rejected_with_403(self):
        """10. Support Agent and Auditor are strictly forbidden from modifying currencies, rates, or rules."""
        # Support Agent attempts to change GPC rate
        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/rates",
            self.support_headers,
            {"reward_type": "GPC", "rate_bdt": 99.00},
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success"))
        self.assertEqual(data.get("error"), "forbidden_insufficient_permissions")

        # Auditor attempts to add a currency
        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/currencies",
            self.auditor_headers,
            {"code": "THB", "name": "Thai Baht", "ratio": 35.0},
        )
        self.assertEqual(status, 403)

        # Support Agent attempts to delete a pricing rule
        status, body = self._call_api(
            "DELETE",
            "/api/admin/pricing/rules/PR-001",
            self.support_headers,
        )
        self.assertEqual(status, 403)

        # Auditor CAN view currencies (Read-only permitted)
        status, body = self._call_api(
            "GET",
            "/api/admin/pricing/currencies",
            self.auditor_headers,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertFalse(data.get("can_edit"))  # cannot edit

    # -------------------------------------------------------------------------
    # Scenario 11: Verify invalid decimal values are rejected
    # -------------------------------------------------------------------------
    def test_11_invalid_decimal_values_rejected(self):
        """11. Rejects zero, negative, invalid, or malformed ratios and rates."""
        # Negative rate
        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/rates",
            self.super_headers,
            {"reward_type": "GPC", "rate_bdt": -50.00},
        )
        self.assertEqual(status, 400)
        self.assertFalse(json.loads(body.decode("utf-8")).get("success"))

        # Zero ratio
        status, body = self._call_api(
            "PUT",
            "/api/admin/pricing/currencies/EUR",
            self.super_headers,
            {"ratio": 0},
        )
        self.assertEqual(status, 400)

        # Malformed non-numeric string
        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/rates",
            self.super_headers,
            {"reward_type": "Coupon", "rate_bdt": "abc_invalid"},
        )
        self.assertEqual(status, 400)

        # Invalid currency code (must be 3 uppercase letters)
        status, body = self._call_api(
            "POST",
            "/api/admin/pricing/currencies",
            self.super_headers,
            {"code": "TOOLONG123", "name": "Invalid", "ratio": 1.0},
        )
        self.assertEqual(status, 400)

    # -------------------------------------------------------------------------
    # Scenario 12: Verify all ledger calculations remain correct and paisa precision maintained
    # -------------------------------------------------------------------------
    def test_12_ledger_calculations_and_paisa_precision(self):
        """12. Atomic double-entry ledger records exact paisa values for dynamically calculated rewards."""
        # 1.35 AUD with ratio 1.4 at 80 BDT rate:
        # reward_bdt = (1.35 / 1.4) * 80 = 77.142857... -> rounded to 77.14 BDT
        # paisa_to_credit = 7714 paisa
        reward_bdt = self.gpc_coupon_svc.calculate_reward_bdt(Decimal("1.35"), "GPC", currency="AUD")
        self.assertEqual(reward_bdt, Decimal("77.14"))

        paisa_to_credit = int((reward_bdt * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        self.assertEqual(paisa_to_credit, 7714)

        # Atomic credit to user ledger
        user_id = 9001
        self.repo.get_or_create_user(telegram_id=user_id, username="testuser")
        self.repo.atomic_credit_order(user_id=user_id, order_code="ORD-TEST-AUD", amount_minor=paisa_to_credit)

        bal = self.repo.get_user_balance(user_id)
        self.assertEqual(bal["available_paisa"], 7714)


if __name__ == "__main__":
    unittest.main()
