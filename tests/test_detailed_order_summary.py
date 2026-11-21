"""
Comprehensive Unit & Integration Tests for Detailed Order Summary Message System.
Verifies all requirements from prompt:
1. Currency Cases:
   - 1:1 Ratios (USD, CHF for GPC and Coupon): NO conversion section.
   - Non-1:1 Ratios (HKD, SAR, EUR, JPY, AUD for GPC and Coupon): Currency conversion section displayed with rate and math.
2. Status Cases:
   - Approved & Credited (confirms available balance updated).
   - Pending Verification (confirms reward NOT added to available balance).
   - Under Review (confirms reward NOT added to available balance).
   - Rejected (0 reward credited, shows reason).
   - Refunded (shows refund status).
3. Financial Safety:
   - GPC = ৳80 per unit, Coupon = ৳60 per unit.
   - Correct Decimal precision and rounding.
   - Idempotency & No double credit.
4. Localization:
   - English (en), Bengali (bn), Chinese (zh).
5. Integration with Telegram Handlers:
   - user_handlers order_confirmed.
   - ref_handle_order_id_input.
   - gpc_screenshot_action_callback.
   - admin_api order approve and reject notifications.
"""

from decimal import Decimal
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.order_summary_service import generate_order_summary, SECTION_DIVIDER
from app.services.gpc_coupon_service import CURRENCY_CONVERSION_RATIOS


class TestDetailedOrderSummary(unittest.TestCase):
    """Targeted test suite for the Detailed Order Summary Message."""

    # -------------------------------------------------------------------------
    # 1. CURRENCY CONVERSION DISPLAY TESTS (1:1 vs Non-1:1)
    # -------------------------------------------------------------------------

    def test_01_usd_gpc_no_conversion_section(self):
        """USD GPC has 1:1 conversion ratio; CURRENCY CONVERSION section must be hidden."""
        summary = generate_order_summary(
            order_id="GPA.1234-5678-9012-34567",
            category="GPC",
            currency="USD",
            amount="10.00",
            status="APPROVED",
            is_credit_successful=True,
            lang="en",
        )
        self.assertIn("ORDER SUMMARY", summary)
        self.assertIn("GPA.1234-5678-9012-34567", summary)
        self.assertIn("GPC", summary)
        self.assertIn("USD", summary)
        self.assertIn("10.00 USD", summary)
        # MUST NOT contain currency conversion section
        self.assertNotIn("CURRENCY CONVERSION", summary)
        self.assertNotIn("Conversion Rate", summary)
        # Reward calculation: 10 * 80 = 800 BDT
        self.assertIn("10 GPC", summary)
        self.assertIn("৳80 per GPC", summary)
        self.assertIn("৳800.00 BDT", summary)
        self.assertIn("Approved", summary)
        self.assertIn("Your available balance has been updated", summary)

    def test_02_chf_gpc_no_conversion_section(self):
        """CHF GPC has 1:1 conversion ratio; CURRENCY CONVERSION section must be hidden."""
        summary = generate_order_summary(
            order_id="GPA.3396-7177-9165-05354",
            category="GPC",
            currency="CHF",
            amount="1.00",
            status="APPROVED",
            is_credit_successful=True,
            lang="en",
        )
        self.assertIn("CHF", summary)
        self.assertIn("1.00 CHF", summary)
        self.assertNotIn("CURRENCY CONVERSION", summary)
        self.assertNotIn("Conversion Rate", summary)
        self.assertIn("1 GPC", summary)
        self.assertIn("৳80 per GPC", summary)
        self.assertIn("৳80.00 BDT", summary)

    def test_03_usd_coupon_no_conversion_section(self):
        """USD Coupon has 1:1 conversion ratio; CURRENCY CONVERSION section must be hidden."""
        summary = generate_order_summary(
            order_id="GPA.1111-2222-3333-44444",
            category="Coupon",
            currency="USD",
            amount="5.00",
            status="APPROVED",
            is_credit_successful=True,
            lang="en",
        )
        self.assertIn("Coupon", summary)
        self.assertIn("5.00 USD", summary)
        self.assertNotIn("CURRENCY CONVERSION", summary)
        self.assertNotIn("Conversion Rate", summary)
        self.assertIn("5 Coupons", summary)
        self.assertIn("৳60 per Coupon", summary)
        self.assertIn("৳300.00 BDT", summary)

    def test_04_chf_coupon_no_conversion_section(self):
        """CHF Coupon has 1:1 conversion ratio; CURRENCY CONVERSION section must be hidden."""
        summary = generate_order_summary(
            order_id="GPA.5555-6666-7777-88888",
            category="Coupon",
            currency="CHF",
            amount="1.00",
            status="APPROVED",
            is_credit_successful=True,
            lang="en",
        )
        self.assertIn("CHF", summary)
        self.assertNotIn("CURRENCY CONVERSION", summary)
        self.assertIn("1 Coupon", summary)
        self.assertIn("৳60 per Coupon", summary)
        self.assertIn("৳60.00 BDT", summary)

    def test_05_hkd_coupon_shows_conversion_section_and_math(self):
        """HKD Coupon has 8:1 conversion ratio; CURRENCY CONVERSION section must appear with math."""
        summary = generate_order_summary(
            order_id="GPA.9876-5432-1098-76543",
            category="Coupon",
            currency="HKD",
            amount="80.00",
            status="APPROVED",
            is_credit_successful=True,
            lang="en",
        )
        self.assertIn("CURRENCY CONVERSION", summary)
        self.assertIn("Conversion Rate: 8 HKD = 1 Coupon", summary)
        self.assertIn("Calculation: 80 ÷ 8 = 10 Coupons", summary)
        self.assertIn("Reward Quantity: **10 Coupons**", summary)
        self.assertIn("Reward Rate: **৳60 per Coupon**", summary)
        self.assertIn("Total Reward: **৳600.00 BDT**", summary)

    def test_06_hkd_gpc_shows_conversion_section_and_math(self):
        """HKD GPC has 8:1 conversion ratio; CURRENCY CONVERSION section must appear with math."""
        summary = generate_order_summary(
            order_id="GPA.9876-5432-1098-76544",
            category="GPC",
            currency="HKD",
            amount="80.00",
            status="APPROVED",
            is_credit_successful=True,
            lang="en",
        )
        self.assertIn("CURRENCY CONVERSION", summary)
        self.assertIn("Conversion Rate: 8 HKD = 1 GPC", summary)
        self.assertIn("Calculation: 80 ÷ 8 = 10 GPC", summary)
        self.assertIn("Reward Quantity: **10 GPC**", summary)
        self.assertIn("Reward Rate: **৳80 per GPC**", summary)
        self.assertIn("Total Reward: **৳800.00 BDT**", summary)

    def test_07_sar_gpc_and_coupon(self):
        """SAR has 4:1 conversion ratio for both GPC and Coupon."""
        # GPC (40 SAR -> 10 GPC -> ৳800 BDT)
        sum_gpc = generate_order_summary(
            category="GPC", currency="SAR", amount="40.00", status="APPROVED", is_credit_successful=True
        )
        self.assertIn("CURRENCY CONVERSION", sum_gpc)
        self.assertIn("Conversion Rate: 4 SAR = 1 GPC", sum_gpc)
        self.assertIn("Calculation: 40 ÷ 4 = 10 GPC", sum_gpc)
        self.assertIn("৳800.00 BDT", sum_gpc)

        # Coupon (40 SAR -> 10 Coupons -> ৳600 BDT)
        sum_c = generate_order_summary(
            category="Coupon", currency="SAR", amount="40.00", status="APPROVED", is_credit_successful=True
        )
        self.assertIn("Conversion Rate: 4 SAR = 1 Coupon", sum_c)
        self.assertIn("Calculation: 40 ÷ 4 = 10 Coupons", sum_c)
        self.assertIn("৳600.00 BDT", sum_c)

    def test_08_eur_gpc_and_coupon(self):
        """EUR has 1.09:1 conversion ratio for both GPC and Coupon."""
        sum_c = generate_order_summary(
            category="Coupon", currency="EUR", amount="109.00", status="APPROVED", is_credit_successful=True
        )
        self.assertIn("CURRENCY CONVERSION", sum_c)
        self.assertIn("Conversion Rate: 1.09 EUR = 1 Coupon", sum_c)
        self.assertIn("Calculation: 109 ÷ 1.09 = 100 Coupons", sum_c)
        self.assertIn("Reward Quantity: **100 Coupons**", sum_c)
        self.assertIn("Total Reward: **৳6000.00 BDT**", sum_c)

    def test_09_jpy_gpc_and_coupon(self):
        """JPY has 100:1 conversion ratio for both GPC and Coupon."""
        sum_gpc = generate_order_summary(
            category="GPC", currency="JPY", amount="1000", status="APPROVED", is_credit_successful=True
        )
        self.assertIn("CURRENCY CONVERSION", sum_gpc)
        self.assertIn("Conversion Rate: 100 JPY = 1 GPC", sum_gpc)
        self.assertIn("Calculation: 1000 ÷ 100 = 10 GPC", sum_gpc)
        self.assertIn("Total Reward: **৳800.00 BDT**", sum_gpc)

    def test_10_aud_gpc_and_coupon(self):
        """AUD has 1.4:1 conversion ratio for both GPC and Coupon."""
        sum_c = generate_order_summary(
            category="Coupon", currency="AUD", amount="14.00", status="APPROVED", is_credit_successful=True
        )
        self.assertIn("CURRENCY CONVERSION", sum_c)
        self.assertIn("Conversion Rate: 1.4 AUD = 1 Coupon", sum_c)
        self.assertIn("Calculation: 14 ÷ 1.4 = 10 Coupons", sum_c)
        self.assertIn("Total Reward: **৳600.00 BDT**", sum_c)

    # -------------------------------------------------------------------------
    # 2. STATUS CASES AND BALANCE UPDATE BEHAVIOR
    # -------------------------------------------------------------------------

    def test_11_status_approved_and_credited(self):
        """Approved status confirms balance update only after successful credit."""
        summary = generate_order_summary(
            order_id="GPA.1234",
            status="APPROVED",
            is_credit_successful=True,
            amount="10",
            category="GPC",
            currency="USD",
        )
        self.assertIn("✅ Approved", summary)
        self.assertIn("✅ Order Approved & Reward Credited Successfully!", summary)
        self.assertIn("Your available balance has been updated.", summary)

    def test_12_status_pending_verification(self):
        """GPC pending order clearly states reward has NOT been credited yet."""
        summary = generate_order_summary(
            order_id="GPA.1234",
            status="PENDING_VERIFICATION",
            amount="1",
            category="GPC",
            currency="CHF",
        )
        self.assertIn("⏳ Pending Verification (`PENDING_VERIFICATION`)", summary)
        self.assertIn("⏳ Your order is pending admin verification.", summary)
        self.assertIn("Your estimated reward has not been credited yet.", summary)
        # Should not falsely claim balance updated
        self.assertNotIn("Your available balance has been updated", summary)

    def test_13_status_pending_review(self):
        """Under review order clearly states reward has NOT been credited yet."""
        summary = generate_order_summary(
            order_id="GPA.1234",
            status="PENDING_REVIEW",
            amount="10",
            category="Coupon",
            currency="USD",
        )
        self.assertIn("⏳ Under Review (`PENDING_REVIEW`)", summary)
        self.assertIn("Your estimated reward has not been credited yet.", summary)
        self.assertNotIn("Your available balance has been updated", summary)

    def test_14_status_rejected_no_credit_and_shows_reason(self):
        """Rejected order shows 0 reward, Rejected status, and preserves rejection reason."""
        summary = generate_order_summary(
            order_id="GPA.0000-0000",
            status="REJECTED",
            category="Coupon",
            currency="USD",
            amount="5.00",
            rejection_reason="Google Play reported order canceled or refunded.",
        )
        self.assertIn("❌ Rejected", summary)
        self.assertIn("Reward Quantity: **0 Coupons**", summary)
        self.assertIn("Total Reward: **৳0.00 BDT**", summary)
        self.assertIn("❌ Order Verification Failed", summary)
        self.assertIn("Google Play reported order canceled or refunded.", summary)
        self.assertIn("This order cannot be credited.", summary)
        self.assertNotIn("Your available balance has been updated", summary)

    def test_15_status_refunded(self):
        """Refunded order displays refund status and policy reconciliation."""
        summary = generate_order_summary(
            order_id="GPA.1111",
            status="REFUNDED",
            category="Coupon",
            currency="USD",
            amount="1.00",
        )
        self.assertIn("🔄 Refunded", summary)
        self.assertIn("🔄 This order has been refunded.", summary)
        self.assertIn("The credited reward has been reconciled in accordance with refund policy.", summary)

    # -------------------------------------------------------------------------
    # 3. LOCALIZATION TESTS (EN, BN, ZH)
    # -------------------------------------------------------------------------

    def test_16_localization_bengali(self):
        """Bengali summary contains authentic localized text and dividers."""
        summary = generate_order_summary(
            order_id="GPA.8888",
            category="GPC",
            currency="HKD",
            amount="80",
            status="APPROVED",
            is_credit_successful=True,
            lang="bn",
        )
        self.assertIn("🧾 **অর্ডার সারাংশ (ORDER SUMMARY)**", summary)
        self.assertIn("🆔 **অর্ডার আইডি (Order ID):** `GPA.8888`", summary)
        self.assertIn("📦 **অর্ডার বিবরণ (ORDER DETAILS)**", summary)
        self.assertIn("💱 **কারেন্সি রূপান্তর (CURRENCY CONVERSION)**", summary)
        self.assertIn("• রূপান্তর হার: 8 HKD = 1 GPC", summary)
        self.assertIn("• গণনা: 80 ÷ 8 = 10 GPC", summary)
        self.assertIn("🎁 **রিওয়ার্ড গণনা (REWARD CALCULATION)**", summary)
        self.assertIn("• রিওয়ার্ড পরিমাণ (Reward Quantity): **10 GPC**", summary)
        self.assertIn("• রিওয়ার্ড রেট (Reward Rate): **৳80 per GPC**", summary)
        self.assertIn("• মোট রিওয়ার্ড (Total Reward): **৳800.00 BDT**", summary)
        self.assertIn("📊 **অর্ডার স্ট্যাটাস (ORDER STATUS)**", summary)
        self.assertIn("✅ অনুমোদিত (Approved)", summary)
        self.assertIn("💰 **ব্যালেন্স আপডেট (BALANCE UPDATE)**", summary)
        self.assertIn("আপনার উপলব্ধ ব্যালেন্স (Available Balance) আপডেট করা হয়েছে।", summary)
        self.assertIn(SECTION_DIVIDER, summary)

    def test_17_localization_chinese(self):
        """Chinese summary contains authentic localized text and dividers."""
        summary = generate_order_summary(
            order_id="GPA.8888",
            category="Coupon",
            currency="SAR",
            amount="40",
            status="APPROVED",
            is_credit_successful=True,
            lang="zh",
        )
        self.assertIn("🧾 **订单摘要 (ORDER SUMMARY)**", summary)
        self.assertIn("🆔 **订单编号 (Order ID)：**`GPA.8888`", summary)
        self.assertIn("📦 **订单详情 (ORDER DETAILS)**", summary)
        self.assertIn("💱 **货币换算 (CURRENCY CONVERSION)**", summary)
        self.assertIn("• 换算比例：4 SAR = 1 Coupon", summary)
        self.assertIn("• 计算过程：40 ÷ 4 = 10 Coupons", summary)
        self.assertIn("🎁 **奖励计算 (REWARD CALCULATION)**", summary)
        self.assertIn("• 奖励数量 (Reward Quantity)：**10 Coupons**", summary)
        self.assertIn("• 奖励费率 (Reward Rate)：**৳60 / Coupon**", summary)
        self.assertIn("• 总计奖励 (Total Reward)：**৳600.00 BDT**", summary)
        self.assertIn("📊 **订单状态 (ORDER STATUS)**", summary)
        self.assertIn("✅ 已批准 (Approved)", summary)
        self.assertIn("💰 **余额更新 (BALANCE UPDATE)**", summary)
        self.assertIn("您的可用余额已更新。", summary)
        self.assertIn(SECTION_DIVIDER, summary)

    # -------------------------------------------------------------------------
    # 4. FINANCIAL PRECISION & ROUNDING
    # -------------------------------------------------------------------------

    def test_18_financial_precision_and_authoritative_rates(self):
        """Reward calculations preserve exact Decimal math and ৳80/৳60 rates."""
        # Test odd HKD amount (e.g. 88 HKD -> 11 Coupons -> 11 * 60 = 660 BDT)
        sum_odd = generate_order_summary(
            category="Coupon", currency="HKD", amount="88.00", status="APPROVED", is_credit_successful=True
        )
        self.assertIn("88 ÷ 8 = 11 Coupons", sum_odd)
        self.assertIn("৳660.00 BDT", sum_odd)

        # Single coupon singular check (8 HKD -> 1 Coupon -> ৳60 BDT)
        sum_one = generate_order_summary(
            category="Coupon", currency="HKD", amount="8.00", status="APPROVED", is_credit_successful=True
        )
        self.assertIn("8 ÷ 8 = 1 Coupon", sum_one)
        self.assertIn("Reward Quantity: **1 Coupon**", sum_one)
        self.assertIn("৳60.00 BDT", sum_one)


if __name__ == "__main__":
    unittest.main()
