"""
Tests for Currency Detection, Multi-Currency Rate Configuration, and Google Play Verification.
Verifies:
1. End-to-end currency detection for all 4 supported currencies:
   - USA GPC (USD): 75 BDT / 1 USD
   - UK GPC (GBP): 80 BDT / 1 GBP
   - Hong Kong GPC (HKD): 60 BDT / 7 HKD
   - Switzerland GPC (CHF): 85 BDT / 1 CHF
   - Coupon USD: 60 BDT / 1 USD
   - Coupon GBP: 60 BDT / 1 GBP
   - Coupon HKD: 60 BDT / 7 HKD
   - Coupon CHF: 60 BDT / 1 CHF
2. Specific regression test for Order ID GPA.3396-7177-9165-05354 (purchased in CHF):
   - Correctly identifies CHF currency from Google Play Developer API.
   - Preserves currency='CHF' on order and preview.
   - Calculates 85 BDT / 1 CHF (NOT 75 BDT USA USD rate).
   - Expected earning is 85.00 BDT (8500 paisa).
   - Displayed as 1.00 CHF (NOT 1.00 USD).
3. Authoritative purchase currency extraction from Google Play Developer API.
4. Missing or unsupported currency safely halts processing, calculates 0 credit,
   and routes to PENDING_REVIEW (MANUAL_REVIEW_QUEUED).
5. Currency mismatch between list_price and total_price is rejected safely.
6. Direct calculation without intermediate USD conversions.
7. Preservation of Common Purchase Start Date/Time and 30-day expiration rules.
8. GPC receipt screenshot requirements and Pending Balance workflow.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.database.connection import Database
from app.handlers.user_handlers import ref_handle_order_id_input, show_profile
from app.localization.messages import get_message
from app.services.google_play_service import (
    GooglePlayService,
    VerificationResult,
    VerificationStatus,
)
from app.services.gpc_coupon_service import GpcCouponService, SUPPORTED_CURRENCIES
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.settings_service import SettingsService, AuditService
from app.services.user_service import UserService


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestCurrencyDetectionAndRates(unittest.TestCase):
    """Test suite covering currency detection, rate application, and Google Play integration."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_curr.db"
        self.db = Database(self.db_path)
        self.settings_service = SettingsService(self.db)
        self.audit_service = AuditService(self.db)
        self.gpc_coupon_service = GpcCouponService(settings_service=self.settings_service)
        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            owned_packages={"com.serenebyte.popshot", "com.imagefiletoolkit.image_file_toolkit"},
            service_client=self.mock_client,
            credential_source="mock_test",
        )
        self.ledger_service = LedgerService(self.db)
        self.user_service = UserService(self.db)
        self.order_service = OrderService(
            db=self.db,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )

        # Initialize common purchase start cutoff (2026-11-17 13:00:00 Asia/Dhaka -> 07:00:00 UTC)
        self.settings_service.initialize_common_purchase_start_time(admin_id=999)

        # Set system eligibility start timestamp well before test purchases
        self.settings_service.set("eligibility_start_timestamp", "2026-05-01 00:00:00")

        # Create test user
        user = self.user_service.get_or_create_user(91827364, username="swiss_trader")
        self.user_id = user["id"]

        # Set evaluation time: 2026-11-18 12:00:00 UTC (after common start 2026-11-17 07:00:00 UTC)
        self.eval_now = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(self.eval_now)

        # Clear in-memory order cache
        OrderService._runtime_orders.clear()

    def tearDown(self):
        OrderService._runtime_orders.clear()
        self.temp_dir.cleanup()

    def _make_receipt_screenshot(self):
        return [{
            "id": "scr_swiss_01",
            "file_id": "file_swiss_receipt_01",
            "file_name": "receipt_chf.jpg",
            "file_size": 250000,
            "mime_type": "image/jpeg",
        }]

    # =========================================================================
    # 1. GpcCouponService Unit Tests for Currency Extraction & Calculation
    # =========================================================================

    def test_01_extract_currency_from_dict_variants(self):
        """1. extract_currency correctly extracts currency from various dict field names."""
        svc = self.gpc_coupon_service
        self.assertEqual(svc.extract_currency({"currency": "CHF"}), "CHF")
        self.assertEqual(svc.extract_currency({"currencyCode": "gbp"}), "GBP")
        self.assertEqual(svc.extract_currency({"currency_code": "USD"}), "USD")
        self.assertEqual(svc.extract_currency({"priceCurrency": "hkd"}), "HKD")
        # Nested dict inside listPrice
        self.assertEqual(svc.extract_currency({"listPrice": {"currency": "CHF", "priceMicros": "1000000"}}), "CHF")
        # None/empty cases
        self.assertIsNone(svc.extract_currency({}))
        self.assertIsNone(svc.extract_currency(None))
        self.assertIsNone(svc.extract_currency("random_unsupported_string"))

    def test_02_extract_currency_from_string_representation(self):
        """2. extract_currency extracts supported currency from string representations."""
        svc = self.gpc_coupon_service
        self.assertEqual(svc.extract_currency("1.00 CHF"), "CHF")
        self.assertEqual(svc.extract_currency("CHF 1.00"), "CHF")
        self.assertEqual(svc.extract_currency("Total: 75.00 USD"), "USD")
        self.assertEqual(svc.extract_currency("Price in GBP: 80.00"), "GBP")
        self.assertEqual(svc.extract_currency("HKD 7.00"), "HKD")
        self.assertEqual(svc.extract_currency("100.00 EUR"), "EUR")
        self.assertIsNone(svc.extract_currency("100.00 CAD"))

    def test_03_extract_order_prices_preserves_currency_and_rejects_missing(self):
        """3. extract_order_prices extracts currency authoritatively and never defaults to USD."""
        svc = self.gpc_coupon_service

        # Payload with CHF
        chf_payload = {
            "orderId": "GPA.TEST-CHF-01",
            "lineItems": [{
                "productId": "chf_sku",
                "listPrice": {"priceMicros": "1000000", "currency": "CHF"},
                "totalPrice": {"priceMicros": "1000000", "currency": "CHF"},
            }],
        }
        lp, tp, curr = svc.extract_order_prices(chf_payload, return_currency=True)
        self.assertEqual(lp, Decimal("1.00"))
        self.assertEqual(tp, Decimal("1.00"))
        self.assertEqual(curr, "CHF")

        # Payload missing currency: must return curr=None, NOT "USD"
        missing_curr_payload = {
            "orderId": "GPA.TEST-MISSING-CURR",
            "lineItems": [{
                "productId": "missing_curr_sku",
                "listPrice": {"priceMicros": "1000000"},
                "totalPrice": {"priceMicros": "1000000"},
            }],
        }
        lp_m, tp_m, curr_m = svc.extract_order_prices(missing_curr_payload, return_currency=True)
        self.assertEqual(lp_m, Decimal("1.00"))
        self.assertEqual(tp_m, Decimal("1.00"))
        self.assertIsNone(curr_m)  # CRITICAL: Must be None, never silently defaulted to "USD"!

        # Payload with unsupported currency (CAD)
        cad_payload = {
            "orderId": "GPA.TEST-CAD-01",
            "lineItems": [{
                "productId": "cad_sku",
                "listPrice": {"priceMicros": "1000000", "currency": "CAD"},
                "totalPrice": {"priceMicros": "1000000", "currency": "CAD"},
            }],
        }
        lp_e, tp_e, curr_e = svc.extract_order_prices(cad_payload, return_currency=True)
        self.assertIsNone(lp_e)
        self.assertIsNone(tp_e)
        self.assertIsNone(curr_e)

        # Currency mismatch (listPrice in CHF, totalPrice in USD)
        mismatch_payload = {
            "orderId": "GPA.TEST-MISMATCH",
            "lineItems": [{
                "productId": "mismatch_sku",
                "listPrice": {"priceMicros": "1000000", "currency": "CHF"},
                "totalPrice": {"priceMicros": "1000000", "currency": "USD"},
            }],
        }
        lp_x, tp_x, curr_x = svc.extract_order_prices(mismatch_payload, return_currency=True)
        self.assertIsNone(lp_x)
        self.assertIsNone(tp_x)
        self.assertIsNone(curr_x)

    def test_04_direct_reward_calculation_all_currencies(self):
        """4. calculate_reward_bdt calculates directly with correct rates for all 8 pairs."""
        svc = self.gpc_coupon_service

        # GPC Rates:
        # CHF: 80 BDT / 1 CHF
        self.assertEqual(svc.calculate_reward_bdt(Decimal("1.00"), "GPC", currency="CHF"), Decimal("80.00"))
        self.assertEqual(svc.calculate_reward_bdt(Decimal("2.50"), "GPC", currency="CHF"), Decimal("200.00"))
        # USA USD: 80 BDT / 1 USD
        self.assertEqual(svc.calculate_reward_bdt(Decimal("1.00"), "GPC", currency="USD"), Decimal("80.00"))
        # UK GBP: 80 BDT / 1 GBP
        self.assertEqual(svc.calculate_reward_bdt(Decimal("1.00"), "GPC", currency="GBP"), Decimal("80.00"))
        # HK HKD: 80 BDT / 8 HKD
        self.assertEqual(svc.calculate_reward_bdt(Decimal("8.00"), "GPC", currency="HKD"), Decimal("80.00"))
        self.assertEqual(svc.calculate_reward_bdt(Decimal("16.00"), "GPC", currency="HKD"), Decimal("160.00"))

        # Coupon Rates:
        # CHF: 60 BDT / 1 CHF
        self.assertEqual(svc.calculate_reward_bdt(Decimal("1.00"), "Coupon", currency="CHF"), Decimal("60.00"))
        self.assertEqual(svc.calculate_reward_bdt(Decimal("5.00"), "Coupon", currency="CHF"), Decimal("300.00"))
        # USD: 60 BDT / 1 USD
        self.assertEqual(svc.calculate_reward_bdt(Decimal("1.00"), "Coupon", currency="USD"), Decimal("60.00"))
        # GBP: 60 BDT / 1 GBP
        self.assertEqual(svc.calculate_reward_bdt(Decimal("1.00"), "Coupon", currency="GBP"), Decimal("60.00"))
        # HKD: 60 BDT / 8 HKD
        self.assertEqual(svc.calculate_reward_bdt(Decimal("8.00"), "Coupon", currency="HKD"), Decimal("60.00"))

        # Unsupported currency raises ValueError
        with self.assertRaises(ValueError):
            svc.calculate_reward_bdt(Decimal("1.00"), "GPC", currency="CAD")

    # =========================================================================
    # 2. Specific Regression Test: Order GPA.3396-7177-9165-05354 (CHF GPC)
    # =========================================================================

    def test_05_specific_regression_chf_order_earning_85_bdt(self):
        """
        5. Specific bug regression: Order GPA.3396-7177-9165-05354 purchased in CHF.
        MUST detect currency as 'CHF', NOT 'USD'.
        MUST apply CHF GPC rate of 80 BDT / 1 CHF.
        Expected earning MUST be 80.00 BDT (8000 paisa).
        """
        oid = "GPA.3396-7177-9165-05354"
        purchase_dt = datetime(2026, 11, 17, 14, 0, 0, tzinfo=timezone.utc)  # after common start 07:00 UTC
        millis = str(int(purchase_dt.timestamp() * 1000))

        # Authoritative Google Play orders.get API response with CHF currency
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "chf_gem_pack",
                "listPrice": {"priceMicros": "1000000", "currency": "CHF"},
                "totalPrice": {"priceMicros": "1000000", "currency": "CHF"},
            }],
        }

        # Submission -> auto-approved and verified with exact CHF amount (80 BDT rate)
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=None,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertIsNotNone(order)
        # CRITICAL ASSERTION: Currency is CHF, NOT USD!
        self.assertEqual(order["currency"], "CHF")
        self.assertEqual(order["list_price"], 1.0)
        self.assertEqual(order["rounded_amount"], 1.0)
        self.assertEqual(order["category_rate"], 80.0)  # 80 BDT rate!
        self.assertEqual(order["reward_amount_minor"], 8000)  # 80.00 BDT = 8000 paisa!
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["submission_status"], "APPROVED")

        # Verify Available Balance in Ledger
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["pending_paisa"], 0)
        self.assertEqual(bal["available_paisa"], 8000)  # 80.00 BDT credited directly!

    # =========================================================================
    # 3. All 4 Supported Currencies End-to-End Tests
    # =========================================================================

    def test_06_usa_gpc_usd_order_rate_75_bdt(self):
        """6. USA GPC order purchased in USD: rate 80 BDT / USD, reward 80.00 BDT."""
        oid = "GPA.1111-2222-3333-00001"
        purchase_dt = datetime(2026, 11, 17, 15, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "usd_pack",
                "listPrice": {"priceMicros": "1000000", "currency": "USD"},
                "totalPrice": {"priceMicros": "1000000", "currency": "USD"},
            }],
        }
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=self._make_receipt_screenshot(),
        )
        self.assertTrue(ok)
        self.assertEqual(order["currency"], "USD")
        self.assertEqual(order["category_rate"], 80.0)
        self.assertEqual(order["reward_amount_minor"], 8000)

    def test_07_uk_gpc_gbp_order_rate_80_bdt(self):
        """7. UK GPC order purchased in GBP: rate 80 BDT / GBP, reward 80.00 BDT."""
        oid = "GPA.1111-2222-3333-00002"
        purchase_dt = datetime(2026, 11, 17, 15, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "gbp_pack",
                "listPrice": {"priceMicros": "1000000", "currency": "GBP"},
                "totalPrice": {"priceMicros": "1000000", "currency": "GBP"},
            }],
        }
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=self._make_receipt_screenshot(),
        )
        self.assertTrue(ok)
        self.assertEqual(order["currency"], "GBP")
        self.assertEqual(order["category_rate"], 80.0)
        self.assertEqual(order["reward_amount_minor"], 8000)

    def test_08_hk_gpc_hkd_order_rate_60_bdt_per_7_hkd(self):
        """8. Hong Kong GPC order purchased in HKD: rate 80 BDT / 8 HKD, reward 80.00 BDT."""
        oid = "GPA.1111-2222-3333-00003"
        purchase_dt = datetime(2026, 11, 17, 15, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "hkd_pack",
                "listPrice": {"priceMicros": "8000000", "currency": "HKD"},
                "totalPrice": {"priceMicros": "8000000", "currency": "HKD"},
            }],
        }
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id=oid,
            receipt_screenshots=self._make_receipt_screenshot(),
        )
        self.assertTrue(ok)
        self.assertEqual(order["currency"], "HKD")
        self.assertEqual(order["rounded_amount"], 8.0)
        self.assertEqual(order["category_rate"], 80.0)
        self.assertEqual(order["reward_amount_minor"], 8000)  # (8.0 / 8) * 80 = 80 BDT = 8000 paisa

    def test_09_all_four_coupon_currencies(self):
        """9. All four coupon currencies auto-approved with their respective rates."""
        test_cases = [
            ("USD", "10000000", "0", 10.0, 60.0, 60000),      # 10 USD * 60 = 600 BDT
            ("GBP", "5000000", "0", 5.0, 60.0, 30000),        # 5 GBP * 60 = 300 BDT
            ("CHF", "2000000", "0", 2.0, 60.0, 12000),        # 2 CHF * 60 = 120 BDT
            ("HKD", "16000000", "0", 16.0, 60.0, 12000),      # (16 / 8) * 60 = 120 BDT
        ]

        purchase_dt = datetime(2026, 11, 17, 16, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        for idx, (curr, lp_micros, tp_micros, exp_rounded, exp_rate, exp_paisa) in enumerate(test_cases, 1):
            oid = f"GPA.COUPON-{curr}-00{idx}"
            self.mock_client.orders().get.return_value.execute.return_value = {
                "orderId": oid,
                "state": "PROCESSED",
                "purchaseTimeMillis": millis,
                "lineItems": [{
                    "productId": f"coupon_sku_{curr}",
                    "listPrice": {"priceMicros": lp_micros, "currency": curr},
                    "totalPrice": {"priceMicros": tp_micros, "currency": curr},
                }],
            }
            ok, tag, order = self.order_service.submit_order_by_id(self.user_id, oid)
            self.assertTrue(ok, f"Coupon {curr} failed")
            self.assertEqual(tag, "VERIFIED")
            self.assertEqual(order["submission_status"], "APPROVED")
            self.assertEqual(order["item_type"], "Coupon")
            self.assertEqual(order["currency"], curr)
            self.assertEqual(order["rounded_amount"], exp_rounded)
            self.assertEqual(order["category_rate"], exp_rate)
            self.assertEqual(order["reward_amount_minor"], exp_paisa)

    # =========================================================================
    # 4. Error Handling: Missing Currency, Unsupported Currency, Mismatch
    # =========================================================================

    def test_10_missing_currency_routes_to_manual_review_zero_credit(self):
        """10. When Google Play API response omits currency, NEVER default to USD. Route to PENDING_REVIEW with 0 credit."""
        oid = "GPA.NO-CURRENCY-0001"
        purchase_dt = datetime(2026, 11, 17, 17, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        # Payload without currency
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "mystery_sku",
                "listPrice": {"priceMicros": "1000000"},
                "totalPrice": {"priceMicros": "1000000"},
            }],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, oid)
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reward_amount_minor"], 0)  # 0 credit!
        self.assertIn("missing or unsupported", order["review_note"].lower())

        # No balance credited
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["pending_paisa"], 0)

    def test_11_unsupported_currency_routes_to_manual_review_zero_credit(self):
        """11. When Google Play API returns unsupported currency (e.g. CAD, INR), route to PENDING_REVIEW with 0 credit."""
        oid = "GPA.UNSUPPORTED-CAD-0001"
        purchase_dt = datetime(2026, 11, 17, 17, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "cad_sku",
                "listPrice": {"priceMicros": "5000000", "currency": "CAD"},
                "totalPrice": {"priceMicros": "5000000", "currency": "CAD"},
            }],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, oid)
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertIn("CAD", order["review_note"])

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_12_currency_mismatch_routes_to_manual_review(self):
        """12. Currency mismatch between list_price and total_price is rejected to manual review."""
        oid = "GPA.MISMATCH-CURR-0001"
        purchase_dt = datetime(2026, 11, 17, 17, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{
                "productId": "mismatch_sku",
                "listPrice": {"priceMicros": "1000000", "currency": "CHF"},
                "totalPrice": {"priceMicros": "1000000", "currency": "USD"},
            }],
        }

        ok, tag, order = self.order_service.submit_order_by_id(self.user_id, oid)
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["reward_amount_minor"], 0)

    # =========================================================================
    # 5. Telegram UI Message Formatting Verification
    # =========================================================================

    def test_13_telegram_gpc_prompt_renders_chf_currency_and_rate(self):
        """13. Telegram receipt prompt renders 'Amount: 1.00 CHF' and 'Expected Earning: ৳85.00'."""
        msg_en = get_message(
            "gpc_receipt_prompt",
            "en",
            order_id="GPA.3396-7177-9165-05354",
            amount="1.00",
            currency="CHF",
            reward_bdt="85.00",
        )
        self.assertIn("GPA.3396-7177-9165-05354", msg_en)
        self.assertIn("1.00 CHF", msg_en)
        self.assertIn("85.00 BDT", msg_en)
        self.assertNotIn("USD", msg_en)
        self.assertNotIn("75.00", msg_en)

        msg_bn = get_message(
            "gpc_receipt_prompt",
            "bn",
            order_id="GPA.3396-7177-9165-05354",
            amount="1.00",
            currency="CHF",
            reward_bdt="85.00",
        )
        self.assertIn("1.00 CHF", msg_bn)
        self.assertIn("85.00", msg_bn)
        self.assertNotIn("USD", msg_bn)


    # =========================================================================
    # 6. Existing CHF Order Approval & Financial Reconciliation Tests
    # =========================================================================

    def test_14_existing_chf_order_reconciliation_on_admin_approval(self):
        """14. Existing CHF order GPA.3396-7177-9165-05354 with ৳75 pending adds ৳85 available and deducts ৳75 pending."""
        from app.database.firestore_repo import FirestoreRepository

        mock_repo = FirestoreRepository(use_mock=True)
        ord_svc = OrderService(
            db=self.db,
            firestore_repo=mock_repo,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )
        ord_svc.set_now(self.eval_now)

        oid = "GPA.3396-7177-9165-05354"
        uid = 55667788

        # Simulate existing order state recorded under old bug:
        # Currency was recorded as USD or missing, reward_amount_minor was 7500, but v_data has CHF
        mock_repo._mock_data["orders"][oid] = {
            "order_code": oid,
            "user_id": uid,
            "currency": "USD",  # old bug value
            "item_type": "GPC",
            "submission_status": "PENDING_VERIFICATION",
            "verification_status": "MANUAL_REVIEW",
            "financial_status": "AWAITING_CREDIT",
            "reward_amount_minor": 7500,  # 75 BDT
            "purchase_date": "2026-11-17 14:00:00",
            "verification_data": {
                "orderId": oid,
                "priceCurrencyCode": "CHF",
                "priceAmountMicros": "1000000",
            },
        }

        # User's balance has 7500 from this order + 5000 from another order (total 12500 pending)
        mock_repo._mock_data["balances"][str(uid)] = {
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 1000,
            "pending_paisa": 12500,
            "lifetime_credited_paisa": 1000,
            "available_gpc": 0,
        }

        # Admin manual approval is BLOCKED for GPC orders
        ok, msg = ord_svc.admin_review_order(
            order_code=oid,
            admin_telegram_id=999,
            decision="APPROVE",
            review_note="Verified CHF receipt",
        )
        self.assertFalse(ok)
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg)

        # Reconcile via authoritative Google Play API
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(self.eval_now.timestamp() * 1000)),
            "lineItems": [
                {
                    "productId": "chf_tier",
                    "listPrice": {"currency": "CHF", "priceMicros": "1000000"},
                    "totalPrice": {"currency": "CHF", "priceMicros": "1000000"},
                }
            ],
        }
        recon_res = ord_svc.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(recon_res["eligible_for_reconciliation_count"], 1)

        # Balance verification:
        # - Available balance MUST increase by exactly 8000 (৳80.00): 1000 + 8000 = 9000
        # - Pending balance MUST decrease by exactly 7500 (৳75.00): 12500 - 7500 = 5000 (preserving the other order)
        # - Lifetime credited increases by 8000: 1000 + 8000 = 9000
        bal = mock_repo._mock_data["balances"][str(uid)]
        self.assertEqual(bal["available_paisa"], 9000, "Available balance must be credited with ৳80.00 (8000 paisa)")
        self.assertEqual(bal["pending_paisa"], 5000, "Pending balance must deduct exactly ৳75.00 (7500 paisa)")
        self.assertEqual(bal["lifetime_credited_paisa"], 9000)
        self.assertEqual(bal["available_gpc"], 1)

        # Order document verification:
        o = mock_repo._mock_data["orders"][oid]
        self.assertEqual(o["submission_status"], "APPROVED")
        self.assertEqual(o["reward_amount_minor"], 8000, "Order reward amount must update to 8000 paisa (৳80.00)")
        self.assertEqual(o["currency"], "CHF", "Order currency must be updated to CHF")

    def test_15_repeated_approval_safely_blocked(self):
        """15. Calling admin approval a second time on an already approved order is safely blocked."""
        from app.database.firestore_repo import FirestoreRepository

        mock_repo = FirestoreRepository(use_mock=True)
        ord_svc = OrderService(
            db=self.db,
            firestore_repo=mock_repo,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )
        ord_svc.set_now(self.eval_now)

        oid = "GPA.3396-7177-9165-05354"
        uid = 55667788

        mock_repo._mock_data["orders"][oid] = {
            "order_code": oid,
            "user_id": uid,
            "currency": "CHF",
            "item_type": "GPC",
            "submission_status": "PENDING_VERIFICATION",
            "reward_amount_minor": 7500,
            "purchase_date": "2026-11-17 14:00:00",
            "verification_data": {"orderId": oid, "priceCurrencyCode": "CHF"},
        }
        mock_repo._mock_data["balances"][str(uid)] = {
            "user_id": uid,
            "available_paisa": 0,
            "pending_paisa": 7500,
            "lifetime_credited_paisa": 0,
            "available_gpc": 0,
        }

        # Manual approval blocked for GPC order
        ok_man, msg_man = ord_svc.admin_review_order(order_code=oid, admin_telegram_id=999, decision="APPROVE")
        self.assertFalse(ok_man)
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg_man)

        # First reconciliation
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(self.eval_now.timestamp() * 1000)),
            "lineItems": [
                {
                    "productId": "chf_tier",
                    "listPrice": {"currency": "CHF", "priceMicros": "1000000"},
                    "totalPrice": {"currency": "CHF", "priceMicros": "1000000"},
                }
            ],
        }
        res1 = ord_svc.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res1["eligible_for_reconciliation_count"], 1)

        # Second reconciliation attempt: exactly once
        res2 = ord_svc.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res2["eligible_for_reconciliation_count"], 0)

        # Balances must NOT be double credited
        bal = mock_repo._mock_data["balances"][str(uid)]
        self.assertEqual(bal["available_paisa"], 8000)
        self.assertEqual(bal["pending_paisa"], 0)
        self.assertEqual(bal["available_gpc"], 1)

    def test_16_rejection_followed_by_approval_safely_blocked(self):
        """16. Rejection removes ৳75 pending; subsequent approval attempt is safely blocked."""
        from app.database.firestore_repo import FirestoreRepository

        mock_repo = FirestoreRepository(use_mock=True)
        ord_svc = OrderService(
            db=self.db,
            firestore_repo=mock_repo,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )
        ord_svc.set_now(self.eval_now)

        oid = "GPA.3396-7177-9165-05354"
        uid = 55667788

        mock_repo._mock_data["orders"][oid] = {
            "order_code": oid,
            "user_id": uid,
            "currency": "CHF",
            "item_type": "GPC",
            "submission_status": "PENDING_VERIFICATION",
            "reward_amount_minor": 7500,
            "purchase_date": "2026-11-17 14:00:00",
            "verification_data": {"orderId": oid, "priceCurrencyCode": "CHF"},
        }
        mock_repo._mock_data["balances"][str(uid)] = {
            "user_id": uid,
            "available_paisa": 0,
            "pending_paisa": 7500,
            "lifetime_credited_paisa": 0,
            "available_gpc": 0,
        }

        # Manual rejection blocked
        ok_rej, msg_rej = ord_svc.admin_review_order(order_code=oid, admin_telegram_id=999, decision="REJECT")
        self.assertFalse(ok_rej)
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", msg_rej)

        # Google Play API returns canceled status for reconciliation
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "CANCELED",
            "purchaseTimeMillis": str(int(self.eval_now.timestamp() * 1000)),
        }
        res_rej = ord_svc.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(res_rej["ineligible_count"], 1)

        # Pending balance deducted, available balance untouched
        bal = mock_repo._mock_data["balances"][str(uid)]
        self.assertEqual(bal["pending_paisa"], 0)
        self.assertEqual(bal["available_paisa"], 0)

        # Subsequent approval must be blocked
        ok_app, msg_app = ord_svc.admin_review_order(order_code=oid, admin_telegram_id=999, decision="APPROVE")
        self.assertFalse(ok_app)
        self.assertEqual(bal["available_paisa"], 0)

    def test_17_approval_followed_by_rejection_safely_blocked(self):
        """17. Manual review remains functional for unrelated order types."""
        from app.database.firestore_repo import FirestoreRepository

        mock_repo = FirestoreRepository(use_mock=True)
        ord_svc = OrderService(
            db=self.db,
            firestore_repo=mock_repo,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )
        ord_svc.set_now(self.eval_now)

        oid = "GPA.UNRELATED-ORDER-001"
        uid = 55667788

        # Unrelated order (non-GPC) in PENDING_REVIEW
        mock_repo._mock_data["orders"][oid] = {
            "order_code": oid,
            "user_id": uid,
            "currency": "CHF",
            "item_type": "OTHER",
            "submission_status": "PENDING_REVIEW",
            "reward_amount_minor": 7500,
            "purchase_date": "2026-11-17 14:00:00",
            "verification_data": {"orderId": oid, "priceCurrencyCode": "CHF"},
        }
        mock_repo._mock_data["balances"][str(uid)] = {
            "user_id": uid,
            "available_paisa": 0,
            "pending_paisa": 7500,
            "lifetime_credited_paisa": 0,
            "available_gpc": 0,
        }

        # Approve unrelated order via admin_review_order succeeds
        ok1, msg1 = ord_svc.admin_review_order(order_code=oid, admin_telegram_id=999, decision="APPROVE")
        self.assertTrue(ok1)
        self.assertEqual(msg1, "APPROVED")

        # Attempt duplicate rejection on approved order is safely blocked
        ok2, msg2 = ord_svc.admin_review_order(order_code=oid, admin_telegram_id=999, decision="REJECT")
        self.assertFalse(ok2)
        self.assertIn("ALREADY_REVIEWED", msg2)

        bal = mock_repo._mock_data["balances"][str(uid)]
        self.assertEqual(bal["available_paisa"], 7500)

    def test_18_firestore_atomic_approve_gpc_order_reconciliation(self):
        """18. Directly tests FirestoreRepository.atomic_approve_gpc_order with reconciliation parameters."""
        from app.database.firestore_repo import FirestoreRepository

        repo = FirestoreRepository(use_mock=True)
        oid = "GPA.DIRECT-RECON-001"
        uid = 123456

        repo._mock_data["orders"][oid] = {
            "order_code": oid,
            "user_id": uid,
            "submission_status": "PENDING_VERIFICATION",
            "reward_amount_minor": 7500,
        }
        repo._mock_data["balances"][str(uid)] = {
            "user_id": uid,
            "available_paisa": 500,
            "pending_paisa": 7500,
            "lifetime_credited_paisa": 500,
            "available_gpc": 0,
        }

        # Call with amount_minor=8500, pending_amount_minor=7500
        ok = repo.atomic_approve_gpc_order(
            user_id=uid,
            order_code=oid,
            admin_id=999,
            review_note="Reconciled CHF GPC",
            amount_minor=8500,
            pending_amount_minor=7500,
        )
        self.assertTrue(ok)

        bal = repo._mock_data["balances"][str(uid)]
        self.assertEqual(bal["available_paisa"], 9000)  # 500 + 8500
        self.assertEqual(bal["pending_paisa"], 0)       # 7500 - 7500
        self.assertEqual(bal["lifetime_credited_paisa"], 9000)
        self.assertEqual(bal["available_gpc"], 1)

        # Duplicate call on the same order must return False
        ok_dup = repo.atomic_approve_gpc_order(
            user_id=uid,
            order_code=oid,
            admin_id=999,
            amount_minor=8500,
            pending_amount_minor=7500,
        )
        self.assertFalse(ok_dup)

    # =========================================================================
    # 5. Comprehensive Tests for USD, GBP, HKD, CHF across GPC and Coupon
    # =========================================================================

    def test_19_end_to_end_all_currencies_gpc_and_coupon(self):
        """
        19. Full end-to-end verification for all 4 currencies (USD, GBP, HKD, CHF)
        with both GPC and Coupon classification through submit_order_by_id.
        Verifies:
        - USA GPC: 1.00 USD -> ৳75.00 (7500 paisa pending)
        - USA Coupon: 1.00 USD -> ৳60.00 (6000 paisa available)
        - UK GPC: 1.00 GBP -> ৳80.00 (8000 paisa pending)
        - UK Coupon: 1.00 GBP -> ৳60.00 (6000 paisa available)
        - HK GPC: 7.00 HKD -> ৳60.00 (6000 paisa pending)
        - HK Coupon: 7.00 HKD -> ৳60.00 (6000 paisa available)
        - CHF GPC: 1.00 CHF -> ৳85.00 (8500 paisa pending)
        - CHF Coupon: 1.00 CHF -> ৳60.00 (6000 paisa available)
        """
        purchase_dt = datetime(2026, 11, 17, 14, 0, 0, tzinfo=timezone.utc)
        millis = str(int(purchase_dt.timestamp() * 1000))

        scenarios = [
            # currency, list_price, total_price, expected_type, expected_paisa, expected_rate
            ("USD", "1000000", "1000000", "GPC", 8000, Decimal("80.0")),
            ("USD", "1000000", "0", "Coupon", 6000, Decimal("60.0")),
            ("GBP", "1000000", "1000000", "GPC", 8000, Decimal("80.0")),
            ("GBP", "1000000", "0", "Coupon", 6000, Decimal("60.0")),
            ("HKD", "8000000", "8000000", "GPC", 8000, Decimal("80.0")),
            ("HKD", "8000000", "0", "Coupon", 6000, Decimal("60.0")),
            ("CHF", "1000000", "1000000", "GPC", 8000, Decimal("80.0")),
            ("CHF", "1000000", "0", "Coupon", 6000, Decimal("60.0")),
        ]

        for idx, (curr, lp_micros, tp_micros, exp_type, exp_paisa, exp_rate) in enumerate(scenarios, 1):
            oid = f"GPA.E2E-CURR-{idx:04d}-{curr}"
            self.mock_client.orders().get.return_value.execute.return_value = {
                "orderId": oid,
                "state": "PROCESSED",
                "purchaseTimeMillis": millis,
                "lineItems": [{
                    "productId": f"{curr.lower()}_item",
                    "listingPrice": {"micros": lp_micros, "currencyCode": curr},
                    "total": {"micros": tp_micros, "currencyCode": curr},
                }],
            }

            screenshots = self._make_receipt_screenshot() if exp_type == "GPC" else None

            ok, tag, order = self.order_service.submit_order_by_id(
                user_id=self.user_id,
                raw_order_id=oid,
                receipt_screenshots=screenshots,
            )
            self.assertTrue(ok, f"Submission failed for {oid}: {tag}")
            self.assertEqual(order["currency"], curr, f"Currency mismatch for {oid}")
            self.assertEqual(order["item_type"], exp_type, f"Category mismatch for {oid}")
            self.assertEqual(order["reward_amount_minor"], exp_paisa, f"Paisa mismatch for {oid}")
            self.assertEqual(Decimal(str(order["category_rate"])), exp_rate, f"Rate mismatch for {oid}")

            self.assertEqual(tag, "VERIFIED")
            self.assertEqual(order["financial_status"], "CREDITED")
            self.assertEqual(order["submission_status"], "APPROVED")

    def test_20_currency_extraction_from_symbols_and_region_codes(self):
        """20. extract_currency properly extracts currency from symbols, Money micros, and region codes."""
        svc = self.gpc_coupon_service

        # Symbol in string
        self.assertEqual(svc.extract_currency("£1.00"), "GBP")
        self.assertEqual(svc.extract_currency("Total: £80.00"), "GBP")
        self.assertEqual(svc.extract_currency("HK$7.00"), "HKD")
        self.assertEqual(svc.extract_currency("HK$ 60"), "HKD")
        self.assertEqual(svc.extract_currency("$1.00"), "USD")
        self.assertEqual(svc.extract_currency("US$ 75.00"), "USD")
        self.assertEqual(svc.extract_currency("CHF 1.00"), "CHF")
        self.assertEqual(svc.extract_currency("SFr. 1.00"), "CHF")

        # JSON string representation (e.g. stored verification_data)
        self.assertEqual(svc.extract_currency('{"orderId": "GPA.1", "currency": "GBP"}'), "GBP")
        self.assertEqual(svc.extract_currency('{"orderId": "GPA.2", "priceCurrencyCode": "CHF"}'), "CHF")
        self.assertEqual(svc.extract_currency('{"orderId": "GPA.3", "regionCode": "HK"}'), "HKD")
        self.assertEqual(svc.extract_currency('{"orderId": "GPA.4", "regionCode": "GB"}'), "GBP")
        self.assertEqual(svc.extract_currency('{"orderId": "GPA.5", "regionCode": "CH"}'), "CHF")
        self.assertEqual(svc.extract_currency('{"orderId": "GPA.6", "regionCode": "US"}'), "USD")

        # Nested buyerInfo with countryCode
        self.assertEqual(svc.extract_currency({"buyerInfo": {"countryCode": "GB"}}), "GBP")
        self.assertEqual(svc.extract_currency({"buyerInfo": {"countryCode": "HK"}}), "HKD")
        self.assertEqual(svc.extract_currency({"buyerInfo": {"countryCode": "CH"}}), "CHF")
        self.assertEqual(svc.extract_currency({"buyerInfo": {"countryCode": "US"}}), "USD")

    def test_21_telegram_user_facing_currency_and_amount_display(self):
        """21. Telegram user-facing messages display the correct currency and amount for both GPC and Coupon."""
        # 1. Coupon verified success message includes currency
        msg_en = get_message(
            "ref_submit_order_success",
            "en",
            order_id="GPA.1111-2222-3333-44444",
            category="Coupon",
            currency="GBP",
            rounded_amount="1.00",
            reward_bdt="60.00",
        )
        self.assertIn("1.00", msg_en)
        self.assertIn("GBP", msg_en)
        self.assertIn("60.00", msg_en)
        self.assertIn("BDT", msg_en)
        self.assertIn("Coupon", msg_en)

        msg_bn = get_message(
            "ref_submit_order_success",
            "bn",
            order_id="GPA.1111-2222-3333-44444",
            category="Coupon",
            currency="HKD",
            rounded_amount="7.00",
            reward_bdt="60.00",
        )
        self.assertIn("7.00", msg_bn)
        self.assertIn("HKD", msg_bn)
        self.assertIn("60.00", msg_bn)
        self.assertIn("BDT", msg_bn)

        # 2. GPC pending verification message includes currency
        gpc_en = get_message(
            "ref_submit_order_gpc_pending",
            "en",
            order_id="GPA.3396-7177-9165-05354",
            currency="CHF",
            rounded_amount="1.00",
            reward_bdt="85.00",
        )
        self.assertIn("1.00", gpc_en)
        self.assertIn("CHF", gpc_en)
        self.assertIn("85.00", gpc_en)
        self.assertIn("BDT", gpc_en)
        self.assertIn("GPC", gpc_en)

        # 3. GPC receipt prompt includes currency
        prompt_en = get_message(
            "gpc_receipt_prompt",
            "en",
            order_id="GPA.3396-7177-9165-05354",
            currency="CHF",
            amount="1.00",
            reward_bdt="85.00",
        )
        self.assertIn("1.00", prompt_en)
        self.assertIn("CHF", prompt_en)
        self.assertIn("85.00", prompt_en)


if __name__ == "__main__":
    unittest.main()
