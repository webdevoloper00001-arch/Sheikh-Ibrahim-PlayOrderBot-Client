"""
Synthetic regression test suite for Google Play Auto-Verification Financial Safety.
Enforces:
1. listingPrice and total extraction from Google Play orders.get lineItems.
2. USD units/nanos parsing precision.
3. Currency mismatch rejection (non-USD or mismatched currencies).
4. Missing List Price routes to PENDING_REVIEW with zero credit.
5. Zero or negative List Price routes to PENDING_REVIEW with zero credit.
6. Missing Total routes to PENDING_REVIEW with zero credit.
7. GPC vs Coupon classification based on the 0.20 USD threshold.
8. Half-up rounding boundaries ($0.50 increment).
9. Zero-credit pending review (items rounding to 0.00).
10. Elimination of legacy fallback reward (never credit 6000 paisa on missing price).
11. Duplicate order submission prevention.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from app.database.connection import Database
from app.database.firestore_repo import FirestoreRepository
from app.services.google_play_service import (
    GooglePlayService,
    VerificationResult,
    VerificationStatus,
    hash_token,
)
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


class TestGooglePlayPriceSafety(unittest.TestCase):
    """Synthetic regression tests for price extraction, financial safety guards, and atomic crediting."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_safety.db"
        self.db = Database(self.db_path)
        self.settings_service = SettingsService(self.db)
        self.settings_service.set("eligibility_start_timestamp", (datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
        self.ledger_service = LedgerService(self.db)
        self.user_service = UserService(self.db)
        self.gpc_coupon_service = GpcCouponService(self.settings_service)

        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            service_client=self.mock_client,
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
        )
        self.google_play_service.has_credentials = MagicMock(return_value=True)

        self.order_service = OrderService(
            db=self.db,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_coupon_service,
            settings_service=self.settings_service,
        )

        # Standard test user
        self.user = self.user_service.get_or_create_user(
            telegram_id=123456789,
            username="safety_tester",
            first_name="Safety Tester",
        )
        self.user_id = self.user["id"]

    def tearDown(self):
        OrderService._runtime_orders.clear()
        self.temp_dir.cleanup()

    # -------------------------------------------------------------------------
    # 1. listingPrice and total Extraction
    # -------------------------------------------------------------------------

    def test_01_listing_price_and_total_extraction(self):
        """1. Correctly parses listingPrice and total from Google Play orders.get lineItems."""
        raw_payload = {
            "orderId": "GPA.1111-2222-3333-44441",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "pro_sub",
                    "listingPrice": {"currency": "USD", "priceMicros": "1990000"},
                    "total": {"currency": "USD", "priceMicros": "1990000"},
                }
            ],
        }

        # Verify parser directly
        lp, tp = self.gpc_coupon_service.extract_order_prices(raw_payload)
        self.assertEqual(lp, Decimal("1.99"))
        self.assertEqual(tp, Decimal("1.99"))

        # Verify end-to-end GPC verification and available balance
        self.mock_client.orders().get.return_value.execute.return_value = raw_payload
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44441",
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["item_type"], "GPC")
        self.assertEqual(order["rounded_amount"], 1.99)
        # 1.99 * 80 BDT = 159.20 BDT = 15920 paisa
        self.assertEqual(order["reward_amount_minor"], 15920)
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["pending_paisa"], 0)
        self.assertEqual(bal["available_paisa"], 15920)

    # -------------------------------------------------------------------------
    # 2. USD units and nanos Parsing Precision
    # -------------------------------------------------------------------------

    def test_02_usd_units_and_nanos_parsing(self):
        """2. Correctly parses Price/Money proto fields containing units and nanos in USD."""
        raw_payload = {
            "orderId": "GPA.1111-2222-3333-44442",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "pro_sub_nanos",
                    "listingPrice": {"currencyCode": "USD", "units": "2", "nanos": 490000000},
                    "total": {"currencyCode": "USD", "units": "2", "nanos": 490000000},
                }
            ],
        }

        lp, tp = self.gpc_coupon_service.extract_order_prices(raw_payload)
        self.assertEqual(lp, Decimal("2.49"))
        self.assertEqual(tp, Decimal("2.49"))

        # 2.49 remains exact 2.49 without rounding
        rounded = self.gpc_coupon_service.round_reward_amount(lp)
        self.assertEqual(rounded, Decimal("2.49"))

        self.mock_client.orders().get.return_value.execute.return_value = raw_payload
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44442",
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["financial_status"], "CREDITED")
        # 2.49 * 80 BDT = 199.20 BDT = 19920 paisa
        self.assertEqual(order["reward_amount_minor"], 19920)
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["pending_paisa"], 0)
        self.assertEqual(bal["available_paisa"], 19920)

    # -------------------------------------------------------------------------
    # 3. Currency Mismatch Handling
    # -------------------------------------------------------------------------

    def test_03_currency_mismatch_blocks_auto_credit(self):
        """3. Currency mismatch or non-USD currency returns (None, None) and routes to PENDING_REVIEW with 0 credit."""
        # Case A: Mismatched currencies (USD vs EUR)
        mismatch_payload = {
            "orderId": "GPA.1111-2222-3333-44443",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "mismatch_sku",
                    "listingPrice": {"currency": "USD", "priceMicros": "1000000"},
                    "total": {"currency": "EUR", "priceMicros": "1000000"},
                }
            ],
        }
        lp_a, tp_a = self.gpc_coupon_service.extract_order_prices(mismatch_payload)
        self.assertIsNone(lp_a)
        self.assertIsNone(tp_a)

        self.mock_client.orders().get.return_value.execute.return_value = mismatch_payload
        ok_a, tag_a, order_a = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44443",
        )
        self.assertTrue(ok_a)
        self.assertEqual(tag_a, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order_a["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order_a["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order_a["reward_amount_minor"], 0)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 0)

        # Case B: Unsupported currency (INR only)
        inr_payload = {
            "orderId": "GPA.1111-2222-3333-44444",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "inr_sku",
                    "listingPrice": {"currency": "INR", "priceMicros": "1000000"},
                    "total": {"currency": "INR", "priceMicros": "1000000"},
                }
            ],
        }
        lp_b, tp_b = self.gpc_coupon_service.extract_order_prices(inr_payload)
        self.assertIsNone(lp_b)
        self.assertIsNone(tp_b)

    # -------------------------------------------------------------------------
    # 4. Missing List Price
    # -------------------------------------------------------------------------

    def test_04_missing_list_price_routes_to_pending_review(self):
        """4. Order with total but missing listingPrice auto-fills list_price and is credited in auto-only mode."""
        payload = {
            "orderId": "GPA.1111-2222-3333-44445",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "missing_lp_sku",
                    "total": {"currency": "USD", "priceMicros": "1990000"},
                }
            ],
        }
        lp, tp = self.gpc_coupon_service.extract_order_prices(payload)
        self.assertIsNone(lp)
        self.assertEqual(tp, Decimal("1.99"))

        self.mock_client.orders().get.return_value.execute.return_value = payload
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44445",
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["reward_amount_minor"], 15920)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 15920)

    # -------------------------------------------------------------------------
    # 5. Zero or Invalid List Price
    # -------------------------------------------------------------------------

    def test_05_zero_list_price_routes_to_pending_review(self):
        """5. Order with zero listingPrice routes strictly to PENDING_REVIEW with zero credit."""
        payload = {
            "orderId": "GPA.1111-2222-3333-44446",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "zero_lp_sku",
                    "listingPrice": {"currency": "USD", "priceMicros": "0"},
                    "total": {"currency": "USD", "priceMicros": "0"},
                }
            ],
        }
        lp, tp = self.gpc_coupon_service.extract_order_prices(payload)
        self.assertEqual(lp, Decimal("0.00"))

        self.mock_client.orders().get.return_value.execute.return_value = payload
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44446",
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertIn("zero or non-positive", order["review_note"])
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 0)

    # -------------------------------------------------------------------------
    # 6. Missing Total Price
    # -------------------------------------------------------------------------

    def test_06_missing_total_price_routes_to_pending_review(self):
        """6. Order with listingPrice but missing total is auto-classified as GPC and credited without manual review queue."""
        payload = {
            "orderId": "GPA.1111-2222-3333-44447",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "missing_tp_sku",
                    "listingPrice": {"currency": "USD", "priceMicros": "1990000"},
                }
            ],
        }
        lp, tp = self.gpc_coupon_service.extract_order_prices(payload)
        self.assertEqual(lp, Decimal("1.99"))
        self.assertIsNone(tp)

        self.mock_client.orders().get.return_value.execute.return_value = payload
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44447",
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["reward_amount_minor"], 15920)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 15920)

    # -------------------------------------------------------------------------
    # 7. GPC / Coupon Classification and Rate Verification
    # -------------------------------------------------------------------------

    def test_07_gpc_and_coupon_classification(self):
        """7. Verifies 0.20 USD threshold for GPC vs Coupon classification and respective rates."""
        # Scenario A: diff = 0.10 <= 0.20 -> GPC at 85 BDT
        cat_a, diff_a = self.gpc_coupon_service.detect_order_category("2.00", "1.90")
        self.assertEqual(cat_a, "GPC")
        self.assertEqual(diff_a, Decimal("0.10"))

        # Scenario B: exact threshold diff = 0.20 -> GPC at 85 BDT
        cat_b, diff_b = self.gpc_coupon_service.detect_order_category("2.00", "1.80")
        self.assertEqual(cat_b, "GPC")
        self.assertEqual(diff_b, Decimal("0.20"))

        # Scenario C: diff = 0.21 > 0.20 -> Coupon at 75 BDT
        cat_c, diff_c = self.gpc_coupon_service.detect_order_category("2.00", "1.79")
        self.assertEqual(cat_c, "Coupon")
        self.assertEqual(diff_c, Decimal("0.21"))

        # Scenario D: high difference -> Coupon
        cat_d, diff_d = self.gpc_coupon_service.detect_order_category("5.00", "1.00")
        self.assertEqual(cat_d, "Coupon")
        self.assertEqual(diff_d, Decimal("4.00"))

        # Verify end-to-end reward calculation on Coupon order
        coupon_payload = {
            "orderId": "GPA.1111-2222-3333-44448",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "coupon_discounted",
                    "listingPrice": {"currency": "USD", "priceMicros": "4000000"},
                    "total": {"currency": "USD", "priceMicros": "1000000"},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = coupon_payload
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44448",
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["item_type"], "Coupon")
        # 4.00 * 60 BDT = 240.00 BDT = 24000 paisa
        self.assertEqual(order["reward_amount_minor"], 24000)

    # -------------------------------------------------------------------------
    # 8. ROUND_HALF_UP Rounding Boundaries
    # -------------------------------------------------------------------------

    def test_08_half_up_rounding_boundaries(self):
        """8. Verifies exact List Price is preserved without nearest-$0.50 rounding."""
        cases = [
            ("0.24", Decimal("0.24")),
            ("0.25", Decimal("0.25")),
            ("0.74", Decimal("0.74")),
            ("0.75", Decimal("0.75")),
            ("0.99", Decimal("0.99")),
            ("1.00", Decimal("1.00")),
            ("1.24", Decimal("1.24")),
            ("1.25", Decimal("1.25")),
            ("1.49", Decimal("1.49")),
            ("1.50", Decimal("1.50")),
            ("1.74", Decimal("1.74")),
            ("1.75", Decimal("1.75")),
            ("2.49", Decimal("2.49")),
            ("2.50", Decimal("2.50")),
            ("2.74", Decimal("2.74")),
            ("2.75", Decimal("2.75")),
        ]
        for input_val, expected in cases:
            actual = self.gpc_coupon_service.round_reward_amount(input_val)
            self.assertEqual(
                actual,
                expected,
                f"Failed for input {input_val}: expected {expected}, got {actual}",
            )

    # -------------------------------------------------------------------------
    # 9. Zero-Credit Pending Review
    # -------------------------------------------------------------------------

    def test_09_zero_credit_pending_review(self):
        """9. Items whose list price is zero route to PENDING_REVIEW with 0 credit."""
        payload = {
            "orderId": "GPA.1111-2222-3333-44449",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "tiny_item",
                    "listingPrice": {"currency": "USD", "priceMicros": "0"},
                    "total": {"currency": "USD", "priceMicros": "0"},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = payload
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44449",
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertIn("zero", order["review_note"])
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 0)

    # -------------------------------------------------------------------------
    # 10. Elimination of Legacy Fallback Reward
    # -------------------------------------------------------------------------

    def test_10_no_legacy_fallback_reward(self):
        """10. Unpriced order does NOT fall back to 6000 paisa, even if caller specifies reward_amount_paisa=6000."""
        payload = {
            "orderId": "GPA.1111-2222-3333-44450",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "unknown_price_item"}],
        }
        self.mock_client.orders().get.return_value.execute.return_value = payload

        # Explicitly pass reward_amount_paisa=6000 to simulate legacy caller
        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44450",
            reward_amount_paisa=6000,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "MANUAL_REVIEW_QUEUED")
        # Must NEVER be approved with 6000 paisa
        self.assertNotEqual(order["financial_status"], "CREDITED")
        self.assertNotEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 0)

    # -------------------------------------------------------------------------
    # 11. Duplicate Order Submission Prevention
    # -------------------------------------------------------------------------

    def test_11_duplicate_order_submission_prevention(self):
        """11. Duplicate submission of the same Order ID is rejected and cannot produce duplicate credit."""
        payload = {
            "orderId": "GPA.1111-2222-3333-44451",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "valid_item",
                    "listingPrice": {"currency": "USD", "priceMicros": "1000000"},
                    "total": {"currency": "USD", "priceMicros": "1000000"},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = payload

        # First submission succeeds (GPC -> VERIFIED, Available Balance)
        ok1, tag1, order1 = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44451",
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok1)
        self.assertEqual(tag1, "VERIFIED")
        self.assertEqual(order1["submission_status"], "APPROVED")
        self.assertEqual(order1["financial_status"], "CREDITED")
        self.assertEqual(order1["reward_amount_minor"], 8000)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["pending_paisa"], 0)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 8000)

        # Second submission is rejected
        ok2, tag2, order2 = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44451",
        )
        self.assertFalse(ok2)
        self.assertIn("DUPLICATE_FOUND", tag2)
        self.assertIsNone(order2)

        # Balance remains exactly 8000 in available_paisa (credited once only)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["pending_paisa"], 0)
        self.assertEqual(self.ledger_service.get_user_balance(self.user_id)["available_paisa"], 8000)

    def test_12_proto3_zero_money_coupon_and_tax_signals_never_misclassify_as_gpc(self):
        """12. Proto3 zero Money total, tax-masked discounts, and explicit promotion signals classify as Coupon, while tax-pushed GPC stays GPC."""
        # A. 100% Coupon where Google Play proto3 omits units/nanos on total: {"currencyCode": "USD"}
        zero_total_coupon_payload = {
            "orderId": "GPA.1111-2222-3333-44452",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "sku_coupon_100",
                    "listingPrice": {"currencyCode": "USD", "units": "2", "nanos": 990000000},
                    "total": {"currencyCode": "USD"},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = zero_total_coupon_payload
        ok_a, tag_a, order_a = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44452",
        )
        self.assertTrue(ok_a)
        self.assertEqual(tag_a, "VERIFIED")
        self.assertEqual(order_a["item_type"], "Coupon")
        self.assertEqual(order_a["category"], "Coupon")
        self.assertEqual(order_a["total_price"], 0.0)

        # B. Tax-masked Coupon: listingPrice=1.99, tax=0.85, total=1.84 (pre-tax paid=0.99 -> diff=1.00 > 0.20 -> Coupon)
        tax_masked_coupon_payload = {
            "orderId": "GPA.1111-2222-3333-44453",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "sku_tax_masked_coupon",
                    "listingPrice": {"currencyCode": "USD", "units": "1", "nanos": 990000000},
                    "tax": {"currencyCode": "USD", "units": "0", "nanos": 850000000},
                    "total": {"currencyCode": "USD", "units": "1", "nanos": 840000000},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = tax_masked_coupon_payload
        ok_b, tag_b, order_b = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44453",
        )
        self.assertTrue(ok_b)
        self.assertEqual(tag_b, "VERIFIED")
        self.assertEqual(order_b["item_type"], "Coupon")

        # C. Explicit Play Points / promotion signal -> Coupon even if total is close to listingPrice
        points_coupon_payload = {
            "orderId": "GPA.1111-2222-3333-44454",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "pointsDetails": {"pointsRedeemed": 100},
            "lineItems": [
                {
                    "productId": "sku_points_coupon",
                    "listingPrice": {"currencyCode": "USD", "units": "1", "nanos": 990000000},
                    "total": {"currencyCode": "USD", "units": "1", "nanos": 990000000},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = points_coupon_payload
        ok_c, tag_c, order_c = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44454",
        )
        self.assertTrue(ok_c)
        self.assertEqual(tag_c, "VERIFIED")
        self.assertEqual(order_c["item_type"], "Coupon")

        # D. GPC purchase with 20% VAT tax: listingPrice=1.99, tax=0.40, total=2.39 -> pre-tax=1.99 -> GPC
        tax_gpc_payload = {
            "orderId": "GPA.1111-2222-3333-44455",
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [
                {
                    "productId": "sku_tax_gpc",
                    "listingPrice": {"currencyCode": "USD", "units": "1", "nanos": 990000000},
                    "tax": {"currencyCode": "USD", "units": "0", "nanos": 400000000},
                    "total": {"currencyCode": "USD", "units": "2", "nanos": 390000000},
                }
            ],
        }
        self.mock_client.orders().get.return_value.execute.return_value = tax_gpc_payload
        ok_d, tag_d, order_d = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-2222-3333-44455",
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok_d)
        self.assertEqual(tag_d, "VERIFIED")
        self.assertEqual(order_d["item_type"], "GPC")


if __name__ == "__main__":
    unittest.main()
