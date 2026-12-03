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

    def test_reconcile_misclassified_gpc_coupon_orders_idempotent(self):
        """
        (a) Misclassified order (List=1.01, Total=0.01 stored as GPC 80.80 BDT) -> Coupon 70.70 BDT, balance -10.10 BDT.
        (b) Running reconciliation a second time is a strict no-op (never double-deducts).
        (c) Valid GPC order (List=1.01, Total=0.90 -> 80.80 BDT) is untouched.
        """
        from app.database.sqlite_repo import SQLiteRepository
        from app.services.ledger_service import LedgerService
        from app.services.settings_service import SettingsService
        from app.services.gpc_coupon_service import GpcCouponService
        from app.services.order_service import OrderService
        import tempfile, shutil
        from pathlib import Path

        tmp = Path(tempfile.mkdtemp(prefix="pob_rec_test_"))
        try:
            repo = SQLiteRepository(db_path=tmp / "rec.sqlite", use_mock=False)
            from app.services.user_service import UserService
            settings = SettingsService(firestore_repo=repo)
            repo.set_setting("rate_gpc_bdt", "80")
            repo.set_setting("rate_coupon_bdt", "70")
            gpc_svc = GpcCouponService(settings)
            ledger_svc = LedgerService(firestore_repo=repo)
            order_svc = OrderService(
                ledger_service=ledger_svc,
                gpc_coupon_service=gpc_svc,
                firestore_repo=repo,
                settings_service=settings,
            )

            uid = 555777
            UserService(firestore_repo=repo).get_or_create_user(uid, username="rec_user")
            # Seed 2 orders:
            # 1) Misclassified Coupon stored as GPC (List=1.01, Total=0.01 -> 8080 paisa instead of 7070 paisa)
            repo.create_order({
                "order_code": "ORD-0B2EC8D5",
                "user_id": uid,
                "telegram_id": uid,
                "order_id_normalized": "GPA.3352-7981-1668-56870",
                "item_type": "GPC",
                "category": "GPC",
                "list_price": 1.01,
                "total_price": 0.01,
                "currency": "USD",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 8080,
                "review_note": "Auto-verified by Google Play Developer API orders.get (GPC: List=1.01, Total=0.01, Rounded=1.01)",
            })
            # 2) Valid GPC order (List=1.01, Total=0.90 -> discount 0.11 <= 0.20 -> GPC 8080 paisa)
            repo.create_order({
                "order_code": "ORD-VALIDGPC1",
                "user_id": uid,
                "telegram_id": uid,
                "order_id_normalized": "GPA.3352-7981-1668-99999",
                "item_type": "GPC",
                "category": "GPC",
                "list_price": 1.01,
                "total_price": 0.90,
                "currency": "USD",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 8080,
                "review_note": "Auto-verified by Google Play Developer API orders.get (GPC: List=1.01, Total=0.90, Rounded=1.01)",
            })
            # Initial balance = 8080 + 8080 = 16160 paisa (161.60 BDT)
            repo.update_balances(uid, available_paisa=16160, balance_minor=16160, lifetime_credited_paisa=16160)

            # First reconciliation run
            res1 = order_svc.reconcile_misclassified_gpc_coupon_orders()
            self.assertEqual(res1["scanned"], 2)
            self.assertEqual(res1["corrected"], 1)
            self.assertEqual(res1["net_delta_paisa"], -1010)

            # Verify misclassified order updated to Coupon 7070 paisa
            orders_by_code = {o["order_code"]: o for o in repo.get_all_orders()}
            o_bad = orders_by_code["ORD-0B2EC8D5"]
            self.assertEqual(o_bad["item_type"], "Coupon")
            self.assertEqual(o_bad["reward_amount_minor"], 7070)
            self.assertIn("[RECONCILED_CATEGORY]", o_bad["review_note"])

            # Verify valid GPC order untouched
            o_good = orders_by_code["ORD-VALIDGPC1"]
            self.assertEqual(o_good["item_type"], "GPC")
            self.assertEqual(o_good["reward_amount_minor"], 8080)
            self.assertNotIn("[RECONCILED_CATEGORY]", o_good["review_note"])

            # Verify user balance reduced by 10.10 BDT (16160 -> 15150)
            bal1 = repo.get_user_balance(uid)
            self.assertEqual(bal1["available_paisa"], 15150)

            # Second reconciliation run -> strict no-op
            res2 = order_svc.reconcile_misclassified_gpc_coupon_orders()
            self.assertEqual(res2["corrected"], 0)
            self.assertEqual(res2["net_delta_paisa"], 0)
            bal2 = repo.get_user_balance(uid)
            self.assertEqual(bal2["available_paisa"], 15150)
        finally:
            SQLiteRepository.invalidate_all_caches()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_twd_currency_supported_and_classified_cleanly(self):
        """TWD orders classify GPC vs Coupon cleanly with zero unsupported-currency warnings."""
        import logging
        self.assertTrue(self.gpc_coupon_service.is_currency_supported("TWD"))

        with self.assertLogs("PlayOrderBot.Services.GpcCoupon", level="WARNING") as cm:
            # Emit a dummy warning so assertLogs doesn't fail when NO TWD warning occurs
            logging.getLogger("PlayOrderBot.Services.GpcCoupon").warning("SENTINEL_CHECK")
            # TWD GPC: List=33.00 TWD, Total=33.00 TWD -> discount 0.00 -> GPC
            cat_gpc, diff_gpc = self.gpc_coupon_service.detect_order_category(
                Decimal("33.00"), Decimal("33.00"), currency="TWD"
            )
            # TWD Coupon: List=33.00 TWD, Total=1.00 TWD -> discount 32.00 TWD (~0.99 USD > 0.20) -> Coupon
            cat_cpn, diff_cpn = self.gpc_coupon_service.detect_order_category(
                Decimal("33.00"), Decimal("1.00"), currency="TWD"
            )
            # extract_order_prices with TWD
            lp, tp, curr = self.gpc_coupon_service.extract_order_prices({
                "lineItems": [{
                    "listingPrice": {"currencyCode": "TWD", "units": "33", "nanos": 0},
                    "total": {"currencyCode": "TWD", "units": "33", "nanos": 0},
                }]
            }, return_currency=True)

        self.assertEqual(cat_gpc, "GPC")
        self.assertEqual(diff_gpc, Decimal("0.00"))
        self.assertEqual(cat_cpn, "Coupon")
        self.assertGreater(diff_cpn, Decimal("0.20"))
        self.assertEqual(curr, "TWD")
        self.assertEqual(lp, Decimal("33.00"))
        self.assertEqual(tp, Decimal("33.00"))
        joined_logs = "\n".join(cm.output)
        self.assertNotIn("Unsupported currency", joined_logs)
        self.assertNotIn("TWD", joined_logs)


if __name__ == "__main__":
    unittest.main()
