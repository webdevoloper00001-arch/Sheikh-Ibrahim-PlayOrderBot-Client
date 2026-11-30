"""
Unit tests verifying unified display and operational rates (single rate per item)
and per-user per-method daily withdrawal count limits.
"""

from decimal import Decimal
import json
import unittest
from unittest.mock import MagicMock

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
from app.services.settings_service import SettingsService, SETTING_DEFINITIONS, RATE_ALIAS_MAP, DEFAULT_RATES
from app.services.payment_method_service import PaymentMethodService
from app.services.pricing_service import PricingService
from app.services.payout_service import PayoutService
from app.services.order_summary_service import generate_order_summary


class TestUnifiedDisplayAndOperationalRates(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.pm_svc = PaymentMethodService(firestore_repo=self.repo)
        self.pricing_svc = PricingService(
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
        )
        self.payout_svc = PayoutService(
            firestore_repo=self.repo,
            payment_method_service=self.pm_svc,
        )

    def test_setting_definitions_contain_single_unified_rates(self):
        """Definitions must contain rate_gpc_bdt and rate_coupon_bdt, not separate profile display duplicates."""
        defs = self.settings_svc.get_definitions()
        self.assertIn("rate_gpc_bdt", defs)
        self.assertIn("rate_coupon_bdt", defs)
        self.assertNotIn("profile_rate_gpc_bdt", defs)
        self.assertNotIn("profile_rate_coupon_bdt", defs)
        self.assertEqual(defs["rate_gpc_bdt"]["display_name"], "GPC Rate (BDT)")
        self.assertEqual(defs["rate_coupon_bdt"]["display_name"], "Coupon Rate (BDT)")

    def test_validate_setting_normalizes_legacy_aliases(self):
        """Updating legacy alias keys like profile_rate_gpc_bdt or rate_usa_gpc_usd should validate against unified schema."""
        valid, err, norm = self.settings_svc.validate_setting("profile_rate_gpc_bdt", 85)
        self.assertTrue(valid)
        self.assertEqual(norm, "85")

        valid, err, norm = self.settings_svc.validate_setting("rate_gpc_bdt", 90)
        self.assertTrue(valid)
        self.assertEqual(norm, "90")

        valid, err, norm = self.settings_svc.validate_setting("rate_usa_gpc_usd", 95)
        self.assertTrue(valid)
        self.assertEqual(norm, "95")

        valid, err, norm = self.settings_svc.validate_setting("profile_rate_coupon_bdt", 65)
        self.assertTrue(valid)
        self.assertEqual(norm, "65")

    def test_setting_unified_rate_syncs_all_legacy_aliases_and_pricing_service(self):
        """Setting rate_gpc_bdt must update rate_usa_gpc_usd, profile_rate_gpc_bdt, and pricing_service."""
        self.settings_svc.set("rate_gpc_bdt", "88")
        self.assertEqual(self.settings_svc.get("rate_gpc_bdt"), "88")
        self.assertEqual(self.settings_svc.get("rate_usa_gpc_usd"), "88")
        self.assertEqual(self.settings_svc.get("profile_rate_gpc_bdt"), "88")
        self.assertEqual(self.settings_svc.get("rate_gpc"), "88")

        # Invalidate pricing service cache and verify it reads the synchronized rate
        self.pricing_svc.invalidate_cache()
        rates = self.pricing_svc.get_reward_rates()
        self.assertEqual(rates["GPC"]["rate_bdt"], "88")

    def test_pricing_service_update_syncs_to_settings_service(self):
        """Setting rate via pricing_service must update rate_gpc_bdt and profile_rate_gpc_bdt."""
        self.pricing_svc.update_reward_rate("GPC", "92.50", admin_id=1, reason="Market test")
        self.assertEqual(self.settings_svc.get("rate_gpc_bdt"), "92.50")
        self.assertEqual(self.settings_svc.get("profile_rate_gpc_bdt"), "92.50")
        self.assertEqual(self.settings_svc.get("rate_usa_gpc_usd"), "92.50")

        self.pricing_svc.update_reward_rate("Coupon", "72.00", admin_id=1, reason="Coupon test")
        self.assertEqual(self.settings_svc.get("rate_coupon_bdt"), "72.00")
        self.assertEqual(self.settings_svc.get("profile_rate_coupon_bdt"), "72.00")
        self.assertEqual(self.settings_svc.get("rate_coupon_usd"), "72.00")

    def test_per_user_per_method_daily_limits_hierarchy(self):
        """User-specific per-method limit takes precedence over global limit."""
        user_id = 998877
        self.repo.get_or_create_user(user_id, username="limituser")

        # Set user-wise daily method limits: bkash = 1, nagad = 3
        self.repo.update_user(user_id, daily_method_limits={
            "bkash": 1,
            "nagad": 3,
        })

        eff_bkash = self.payout_svc.get_effective_daily_method_limit(user_id, "bkash")
        eff_nagad = self.payout_svc.get_effective_daily_method_limit(user_id, "nagad")
        eff_cellfin = self.payout_svc.get_effective_daily_method_limit(user_id, "cellfin")

        self.assertEqual(eff_bkash, 1)
        self.assertEqual(eff_nagad, 3)
        self.assertEqual(eff_cellfin, 0)  # Default unlimited

    def test_order_summary_uses_unified_settings_rate(self):
        """generate_order_summary must read live unified rates from repo."""
        self.repo.set_setting("rate_gpc_bdt", "95.00")
        self.repo.set_setting("rate_coupon_bdt", "75.00")

        order_data = {
            "order_code": "GPA.TEST-UNIFIED",
            "quantity": 1,
            "category": "GPC",
            "user_id": 12345,
            "reward_amount_minor": 9500,
        }
        user_bal = {
            "available_gpc": 1,
            "available_coupon": 0,
        }

        summary = generate_order_summary(order_data, repo=self.repo, user_balance=user_bal)
        self.assertIn("95 BDT", summary)


if __name__ == "__main__":
    unittest.main()
