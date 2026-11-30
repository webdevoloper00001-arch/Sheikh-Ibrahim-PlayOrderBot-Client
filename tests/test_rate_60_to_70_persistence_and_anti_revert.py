"""
Unit tests verifying that changing Coupon/GPC rates from 60 to 70 (or any custom rate)
persists durably across persistence layers, synchronizes all alias keys, invalidates caches,
and never automatically reverts back to 60.
"""

from decimal import Decimal
import json
import unittest
from unittest.mock import MagicMock

from app.database.firestore_repo import FirestoreRepository
from app.services.settings_service import SettingsService, DEFAULT_RATES
from app.services.pricing_service import PricingService
from app.services.order_service import OrderService
from app.services.order_summary_service import generate_order_summary, _resolve_default_rates_from_repo


class TestRate60To70PersistenceAndAntiRevert(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.pricing_svc = PricingService(firestore_repo=self.repo, settings_service=self.settings_svc)
        self.order_svc = OrderService(firestore_repo=self.repo, settings_service=self.settings_svc, pricing_service=self.pricing_svc)

    def test_default_rate_is_70_not_60(self):
        """Baseline default for Coupon rate is 70 BDT / 7000 paisa, not 60."""
        self.assertEqual(self.settings_svc.get_rate("Coupon", "USD"), Decimal("70.00"))
        self.assertEqual(self.settings_svc.get("rate_coupon_bdt"), "70")
        self.assertEqual(self.settings_svc.get("default_reward_bdt_paisa"), "7000")
        rates = self.pricing_svc.get_reward_rates()
        self.assertEqual(float(rates["Coupon"]["rate_bdt"]), 70.0)

    def test_update_from_60_to_70_via_settings_service_does_not_revert(self):
        """Changing rate from 60 to 70 via SettingsService updates all aliases and never reverts."""
        # First set to 60
        self.settings_svc.set("rate_coupon_bdt", "60")
        self.assertEqual(self.settings_svc.get("rate_coupon_bdt"), "60")
        self.assertEqual(self.settings_svc.get("rate_coupon_usd"), "60")
        self.assertEqual(self.settings_svc.get("default_reward_bdt_paisa"), "6000")

        # Now update to 70
        self.settings_svc.set("rate_coupon_bdt", "70")
        self.assertEqual(self.settings_svc.get("rate_coupon_bdt"), "70")
        self.assertEqual(self.settings_svc.get("rate_coupon_usd"), "70")
        self.assertEqual(self.settings_svc.get("profile_rate_coupon_bdt"), "70")
        self.assertEqual(self.settings_svc.get("default_reward_bdt_paisa"), "7000")

        # Verify PricingService reads 70 and does NOT overwrite back to 60
        self.pricing_svc.invalidate_cache()
        p_rates = self.pricing_svc.get_reward_rates()
        self.assertEqual(float(p_rates["Coupon"]["rate_bdt"]), 70.0)

        # Verify fresh PricingService instance also sees 70
        fresh_pricing = PricingService(firestore_repo=self.repo, settings_service=self.settings_svc)
        fresh_rates = fresh_pricing.get_reward_rates()
        self.assertEqual(float(fresh_rates["Coupon"]["rate_bdt"]), 70.0)

        # Verify get_all_rates returns 70
        all_rates = self.settings_svc.get_all_rates()
        self.assertEqual(all_rates["COUPON"]["USD"], 70.0)
        self.assertEqual(self.settings_svc.get("rate_coupon_bdt"), "70")

    def test_update_from_60_to_70_via_pricing_service_does_not_revert(self):
        """Changing rate from 60 to 70 via PricingService updates SettingsService and persists."""
        # Update via pricing service
        rate_entry = self.pricing_svc.update_reward_rate("Coupon", "70.00", admin_id=1, reason="Test 70 update")
        self.assertEqual(float(rate_entry["rate_bdt"]), 70.0)

        # Verify SettingsService is synchronized to 70
        self.assertEqual(float(self.settings_svc.get("rate_coupon_bdt")), 70.0)
        self.assertEqual(float(self.settings_svc.get("rate_coupon_usd")), 70.0)
        self.assertEqual(float(self.settings_svc.get("profile_rate_coupon_bdt")), 70.0)
        self.assertEqual(self.settings_svc.get("default_reward_bdt_paisa"), "7000")

        # Call get_reward_rates multiple times to ensure no auto-revert loop
        for _ in range(5):
            rates = self.pricing_svc.get_reward_rates()
            self.assertEqual(float(rates["Coupon"]["rate_bdt"]), 70.0)

    def test_order_service_calculates_reward_at_70_not_60(self):
        """OrderService default reward resolves to 7000 paisa (70 BDT) and not 6000."""
        self.settings_svc.set("rate_coupon_bdt", "70")
        paisa = self.order_svc.get_default_reward_paisa("Coupon")
        self.assertEqual(paisa, 7000)

        effective = self.order_svc.get_effective_user_rate(user_id=123, default_paisa=None, item_type="Coupon")
        self.assertEqual(effective, 7000)

    def test_order_summary_service_resolves_70_from_repo(self):
        """OrderSummaryService resolves 70.0 BDT for coupon and 80.0 BDT for GPC."""
        self.repo.set_setting("rate_coupon_bdt", "70")
        self.repo.set_setting("rate_gpc_bdt", "80")
        def_gpc, def_coupon = _resolve_default_rates_from_repo(self.repo)
        self.assertEqual(def_coupon, 70.0)
        self.assertEqual(def_gpc, 80.0)

        # Generate summary text and verify it reflects the 70 BDT reward
        order_data = {
            "order_id_normalized": "GPA.1234-5678-9012-34567",
            "category": "Coupon",
            "user_id": 123,
            "reward_amount_minor": 7000,
        }
        user_balance = {"available_paisa": 7000, "available_gpc": 0, "available_coupon": 1}
        summary_text = generate_order_summary(order_data, user_balance=user_balance, repo=self.repo)
        self.assertIn("70", summary_text)
        self.assertNotIn("60.00 BDT", summary_text)


if __name__ == "__main__":
    unittest.main()
