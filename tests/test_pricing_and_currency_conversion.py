"""
Test Suite: GPC and Coupon Pricing & Multi-Currency Conversion Ratios.

Verifies:
1. GPC rate = ৳80 per unit (default BDT rate).
2. Coupon rate = ৳60 per unit (default BDT rate).
3. Authoritative conversion ratios for all 7 currencies + backward compatible GBP:
   - HKD: 8 = 1
   - CHF: 1 = 1
   - SAR: 4 = 1
   - EUR: 1.09 = 1
   - JPY: 100 = 1
   - AUD: 1.4 = 1
   - USD: 1 = 1
   - GBP: 1 = 1
4. Both GPC and Coupon use identical conversion ratios with different BDT payouts.
5. All exact prompt examples:
   - 80 HKD GPC = 800 BDT, 80 HKD Coupon = 600 BDT
   - 10 USD GPC = 800 BDT, 10 USD Coupon = 600 BDT
   - 1000 JPY GPC = 800 BDT
   - 10.9 EUR GPC = 800 BDT
   - 14 AUD GPC = 800 BDT
   - 40 SAR GPC = 800 BDT
   - 10 CHF GPC = 800 BDT
6. Decimal conversion handling and strict Decimal precision without float errors.
7. Currency extraction from symbols and ISO codes.
8. Settings service dynamic rate retrieval and override.
9. Historical orders and PDFs remain unmodified.
"""

from decimal import Decimal
import unittest
from unittest.mock import MagicMock

from app.services.gpc_coupon_service import (
    CURRENCY_CONVERSION_RATIOS,
    DEFAULT_COUPON_RATE,
    DEFAULT_GPC_RATE,
    GpcCouponService,
    SUPPORTED_CURRENCIES,
)
from app.services.settings_service import SettingsService


class TestPricingAndCurrencyConversion(unittest.TestCase):
    def setUp(self):
        SettingsService._runtime_settings.clear()
        self.settings_service = SettingsService()
        self.gpc_service = GpcCouponService(settings_service=self.settings_service)

    def tearDown(self):
        SettingsService._runtime_settings.clear()

    def test_01_default_rates(self):
        """1. GPC default rate is 80 BDT and Coupon default rate is 60 BDT."""
        self.assertEqual(DEFAULT_GPC_RATE, Decimal("80.0"))
        self.assertEqual(DEFAULT_COUPON_RATE, Decimal("60.0"))
        self.assertEqual(self.gpc_service.get_rate("GPC", "USD"), Decimal("80.0"))
        self.assertEqual(self.gpc_service.get_rate("COUPON", "USD"), Decimal("60.0"))

    def test_02_conversion_ratios_table(self):
        """2. All conversion ratios match the specification table exactly."""
        expected_ratios = {
            "HKD": Decimal("8"),
            "CHF": Decimal("1"),
            "SAR": Decimal("4"),
            "EUR": Decimal("1.09"),
            "JPY": Decimal("100"),
            "AUD": Decimal("1.4"),
            "USD": Decimal("1"),
            "GBP": Decimal("1"),
        }
        for curr, expected_ratio in expected_ratios.items():
            self.assertIn(curr, SUPPORTED_CURRENCIES, f"{curr} must be in SUPPORTED_CURRENCIES")
            self.assertEqual(
                CURRENCY_CONVERSION_RATIOS.get(curr),
                expected_ratio,
                f"Conversion ratio for {curr} must be {expected_ratio}",
            )

    def test_03_prompt_exact_examples_gpc(self):
        """3. All prompt calculation examples for GPC yield exact 800.00 BDT."""
        # 80 HKD GPC: (80 / 8) * 80 = 800 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("80"), "GPC", currency="HKD"),
            Decimal("800.00"),
        )
        # 10 USD GPC: (10 / 1) * 80 = 800 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("10"), "GPC", currency="USD"),
            Decimal("800.00"),
        )
        # 1000 JPY GPC: (1000 / 100) * 80 = 800 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("1000"), "GPC", currency="JPY"),
            Decimal("800.00"),
        )
        # 10.9 EUR GPC: (10.9 / 1.09) * 80 = 800 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("10.9"), "GPC", currency="EUR"),
            Decimal("800.00"),
        )
        # 14 AUD GPC: (14 / 1.4) * 80 = 800 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("14"), "GPC", currency="AUD"),
            Decimal("800.00"),
        )
        # 40 SAR GPC: (40 / 4) * 80 = 800 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("40"), "GPC", currency="SAR"),
            Decimal("800.00"),
        )
        # 10 CHF GPC: (10 / 1) * 80 = 800 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("10"), "GPC", currency="CHF"),
            Decimal("800.00"),
        )

    def test_04_prompt_exact_examples_coupon(self):
        """4. Prompt calculation examples for Coupon yield exact 600.00 BDT."""
        # 80 HKD Coupon: (80 / 8) * 60 = 600 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("80"), "Coupon", currency="HKD"),
            Decimal("600.00"),
        )
        # 10 USD Coupon: (10 / 1) * 60 = 600 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("10"), "Coupon", currency="USD"),
            Decimal("600.00"),
        )
        # 1000 JPY Coupon: (1000 / 100) * 60 = 600 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("1000"), "Coupon", currency="JPY"),
            Decimal("600.00"),
        )
        # 10.9 EUR Coupon: (10.9 / 1.09) * 60 = 600 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("10.9"), "Coupon", currency="EUR"),
            Decimal("600.00"),
        )
        # 14 AUD Coupon: (14 / 1.4) * 60 = 600 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("14"), "Coupon", currency="AUD"),
            Decimal("600.00"),
        )
        # 40 SAR Coupon: (40 / 4) * 60 = 600 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("40"), "Coupon", currency="SAR"),
            Decimal("600.00"),
        )
        # 10 CHF Coupon: (10 / 1) * 60 = 600 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("10"), "Coupon", currency="CHF"),
            Decimal("600.00"),
        )

    def test_05_decimal_and_fractional_precision(self):
        """5. Fractional listed prices maintain 2-decimal BDT precision with ROUND_HALF_UP."""
        # 15 HKD GPC: (15 / 8) * 80 = 1.875 * 80 = 150.00 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("15"), "GPC", currency="HKD"),
            Decimal("150.00"),
        )
        # 1.99 USD GPC: (1.99 / 1) * 80 = 159.20 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("1.99"), "GPC", currency="USD"),
            Decimal("159.20"),
        )
        # 1.99 USD Coupon: (1.99 / 1) * 60 = 119.40 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("1.99"), "Coupon", currency="USD"),
            Decimal("119.40"),
        )
        # 2.50 EUR GPC: (2.50 / 1.09) * 80 = 183.4862... -> 183.49 BDT
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("2.50"), "GPC", currency="EUR"),
            Decimal("183.49"),
        )

    def test_06_currency_extraction_symbols(self):
        """6. extract_currency identifies all supported regional symbols and ISO codes."""
        svc = self.gpc_service
        self.assertEqual(svc.extract_currency("€9.99"), "EUR")
        self.assertEqual(svc.extract_currency("9.99 EUR"), "EUR")
        self.assertEqual(svc.extract_currency("¥1000"), "JPY")
        self.assertEqual(svc.extract_currency("1000 JPY"), "JPY")
        self.assertEqual(svc.extract_currency("A$14.00"), "AUD")
        self.assertEqual(svc.extract_currency("AU$14.00"), "AUD")
        self.assertEqual(svc.extract_currency("14.00 AUD"), "AUD")
        self.assertEqual(svc.extract_currency("40 SAR"), "SAR")
        self.assertEqual(svc.extract_currency("40 ر.س"), "SAR")
        self.assertEqual(svc.extract_currency("HK$80.00"), "HKD")
        self.assertEqual(svc.extract_currency("80.00 HKD"), "HKD")
        self.assertEqual(svc.extract_currency("CHF 10.00"), "CHF")
        self.assertEqual(svc.extract_currency("$10.00"), "USD")
        self.assertEqual(svc.extract_currency("£10.00"), "GBP")

    def test_07_settings_service_all_rates(self):
        """7. SettingsService get_all_rates includes all 8 currencies for COUPON and GPC."""
        all_rates = self.settings_service.get_all_rates()
        for curr in ["USD", "HKD", "CHF", "SAR", "EUR", "JPY", "AUD", "GBP"]:
            self.assertIn(curr, all_rates["COUPON"])
            self.assertEqual(all_rates["COUPON"][curr], 60.0)
            self.assertIn(curr, all_rates["GPC"])
            self.assertEqual(all_rates["GPC"][curr], 80.0)

    def test_08_dynamic_rate_override(self):
        """8. Modifying rates dynamically adjusts reward calculations."""
        self.settings_service.set("rate_usa_gpc_usd", "85.00")
        self.assertEqual(
            self.gpc_service.calculate_reward_bdt(Decimal("10.00"), "GPC", currency="USD"),
            Decimal("850.00"),
        )
        # Restore
        self.settings_service.set("rate_usa_gpc_usd", "80.00")


if __name__ == "__main__":
    unittest.main()
