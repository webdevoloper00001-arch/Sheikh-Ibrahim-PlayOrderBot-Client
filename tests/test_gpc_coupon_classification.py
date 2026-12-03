# -*- coding: utf-8 -*-
"""Regression tests for GPC vs Coupon classification (e.g., List=1.01, Total=0.01 -> Coupon)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from app.database.connection import Database
from app.services.google_play_service import GooglePlayService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


class TestGpcCouponClassificationRegression(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_classification.db"
        self.db = Database(self.db_path)
        self.settings_service = SettingsService(self.db)
        self.ledger_service = LedgerService(self.db)
        self.gpc_coupon_service = GpcCouponService(self.settings_service)
        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            service_client=self.mock_client,
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
        )
        self.order_service = OrderService(
            db=self.db,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
        )
        self.user_service = UserService(self.db)
        self.settings_service.set(
            "eligibility_start_timestamp",
            (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        )
        self.user = self.user_service.get_or_create_user(
            telegram_id=987654321,
            username="coupon_tester",
            first_name="Tester",
        )
        self.user_id = self.user["id"]

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_list_1_01_total_0_01_tax_0_00_classifies_as_coupon_70_70_bdt(self):
        """GPA.3352-7981-1668-56870 (List=1.01, Total=0.01, Tax=0.00) must classify as Coupon (70.70 BDT) even if threshold setting was > 0.20."""
        # Even if a restored DB had a stale threshold > 0.20, boundary is capped at 0.20 USD
        self.settings_service.set("gpc_coupon_threshold_usd", "2.00")

        payload = {
            "orderId": "GPA.3352-7981-1668-56870",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "sku_toolkit_1",
                    "listingPrice": {"currencyCode": "USD", "units": "1", "nanos": 10000000},
                    "total": {"currencyCode": "USD", "units": "0", "nanos": 10000000},
                    "tax": {"currencyCode": "USD", "units": "0", "nanos": 0},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = payload

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.3352-7981-1668-56870",
        )
        self.assertTrue(ok, f"Expected ok=True, got {tag}")
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["item_type"], "Coupon")
        self.assertEqual(order["category"], "Coupon")
        self.assertIn("Coupon: List=1.01, Total=0.01", order["review_note"])
        self.assertEqual(order["reward_amount_minor"], 7070)

    def test_list_1_01_total_0_90_classifies_as_gpc_80_80_bdt(self):
        """List=1.01, Total=0.90 (discount=0.11 <= 0.20) must classify as GPC (80.80 BDT)."""
        payload = {
            "orderId": "GPA.3352-7981-1668-56871",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "sku_toolkit_2",
                    "listingPrice": {"currencyCode": "USD", "units": "1", "nanos": 10000000},
                    "total": {"currencyCode": "USD", "units": "0", "nanos": 900000000},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = payload

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.3352-7981-1668-56871",
            receipt_screenshots=[{"file_id": "scr_1", "file_name": "r.jpg", "file_size": 100, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok, f"Expected ok=True, got {tag}")
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["item_type"], "GPC")
        self.assertEqual(order["category"], "GPC")
        self.assertIn("GPC: List=1.01, Total=0.90", order["review_note"])
        self.assertEqual(order["reward_amount_minor"], 8080)

    def test_usd_list_1_01_total_0_85_classifies_as_gpc_80_80_bdt(self):
        """USD List=1.01, Total=0.85 (discount=0.16 <= 0.20) must classify as GPC (80.80 BDT)."""
        payload = {
            "orderId": "GPA.3352-7981-1668-56872",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "sku_toolkit_3",
                    "listingPrice": {"currencyCode": "USD", "units": "1", "nanos": 10000000},
                    "total": {"currencyCode": "USD", "units": "0", "nanos": 850000000},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = payload

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.3352-7981-1668-56872",
            receipt_screenshots=[{"file_id": "scr_2", "file_name": "r2.jpg", "file_size": 100, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok, f"Expected ok=True, got {tag}")
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["item_type"], "GPC")
        self.assertEqual(order["reward_amount_minor"], 8080)

    def test_non_usd_currencies_convert_to_usd_equivalent_for_classification(self):
        """BDT, INR, EUR, HKD, and unknown currencies classify accurately using USD-equivalent $0.20 threshold."""
        # BDT: 120 BDT listed vs 20 BDT total -> discount 100 BDT (~0.83 USD > 0.20) -> Coupon
        cat_bdt_c, diff_bdt_c = self.gpc_coupon_service.detect_order_category(
            Decimal("120"), Decimal("20"), currency="BDT", allow_any_currency=True
        )
        self.assertEqual(cat_bdt_c, "Coupon")
        self.assertGreater(diff_bdt_c, Decimal("0.20"))

        # BDT: 120 BDT listed vs 120 BDT total -> GPC
        cat_bdt_g, diff_bdt_g = self.gpc_coupon_service.detect_order_category(
            Decimal("120"), Decimal("120"), currency="BDT", allow_any_currency=True
        )
        self.assertEqual(cat_bdt_g, "GPC")
        self.assertEqual(diff_bdt_g, Decimal("0.00"))

        # INR: 100 INR listed vs 10 INR total -> Coupon; 100 vs 100 -> GPC
        cat_inr_c, _ = self.gpc_coupon_service.detect_order_category(
            Decimal("100"), Decimal("10"), currency="INR", allow_any_currency=True
        )
        self.assertEqual(cat_inr_c, "Coupon")
        cat_inr_g, _ = self.gpc_coupon_service.detect_order_category(
            Decimal("100"), Decimal("100"), currency="INR", allow_any_currency=True
        )
        self.assertEqual(cat_inr_g, "GPC")

        # EUR: 2.00 EUR listed vs 0.50 EUR total -> Coupon; 2.00 vs 1.90 -> GPC
        cat_eur_c, _ = self.gpc_coupon_service.detect_order_category(
            Decimal("2.00"), Decimal("0.50"), currency="EUR"
        )
        self.assertEqual(cat_eur_c, "Coupon")
        cat_eur_g, _ = self.gpc_coupon_service.detect_order_category(
            Decimal("2.00"), Decimal("1.90"), currency="EUR"
        )
        self.assertEqual(cat_eur_g, "GPC")

        # Unknown currency XYZ: relative discount > 15% -> Coupon, <= 15% -> GPC
        cat_unk_c, _ = self.gpc_coupon_service.detect_order_category(
            Decimal("100"), Decimal("50"), currency="XYZ", allow_any_currency=True
        )
        self.assertEqual(cat_unk_c, "Coupon")
        cat_unk_g, _ = self.gpc_coupon_service.detect_order_category(
            Decimal("100"), Decimal("98"), currency="XYZ", allow_any_currency=True
        )
        self.assertEqual(cat_unk_g, "GPC")


if __name__ == "__main__":
    unittest.main()
