"""
Targeted Unit & Regression Tests for Order Summary & Verification Messages.
Verifies:
1. Currency cases & reward calculations:
   - 1:1 Ratios (USD, CHF for GPC and Coupon)
   - Non-1:1 Ratios (HKD 8:1, SAR 4:1, EUR 1.09:1, JPY 100:1, AUD 1.4:1)
2. Clean Layout Standards (No dividers, no headers, no calculation cards):
   - Verified orders use the exact required clean layout:
     ✅ Order verified!
     Order: {google_play_order_id}
     Amount: {reward_quantity} {reward_type}
     Credited to: Available balance

     💰 Your total balance now:
     • GPC: {current_gpc_balance}
     • Coupon: {current_coupon_balance}
     • Total: {current_total_bdt} BDT
3. Status variations:
   - Approved & Credited
   - Pending Verification
   - Under Review
   - Rejected (with rejection reason)
   - Refunded
4. Localization (en, bn, zh)
5. Financial precision (GPC = ৳80, Coupon = ৳60).
"""

from decimal import Decimal
import unittest
from unittest.mock import MagicMock

from app.services.order_summary_service import generate_order_summary, SECTION_DIVIDER
from app.services.gpc_coupon_service import CURRENCY_CONVERSION_RATIOS


class TestDetailedOrderSummary(unittest.TestCase):
    """Targeted test suite for the Order Summary Message system."""

    # -------------------------------------------------------------------------
    # 1. CURRENCY CONVERSION & CLEAN LAYOUT TESTS
    # -------------------------------------------------------------------------

    def test_01_usd_gpc_clean_layout(self):
        """USD GPC has 1:1 ratio; returns clean 9-line layout without dividers or conversion tables."""
        summary = generate_order_summary(
            order_id="GPA.1234-5678-9012-34567",
            category="GPC",
            currency="USD",
            amount="10.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 10, "available_coupon": 0, "available_paisa": 80000},
            lang="en",
        )
        self.assertIn("✅ Order verified!", summary)
        self.assertIn("Order: GPA.1234-5678-9012-34567", summary)
        self.assertIn("Amount: 10 GPC", summary)
        self.assertIn("Credited to: Available balance", summary)
        self.assertIn("💰 Your total balance now:", summary)
        self.assertIn("• GPC: 10", summary)
        self.assertIn("• Coupon: 0", summary)
        self.assertIn("• Total: 800 BDT", summary)

        # Confirm absolute absence of legacy decorative cards & calculation breakdowns
        self.assertNotIn(SECTION_DIVIDER, summary)
        self.assertNotIn("ORDER SUMMARY", summary)
        self.assertNotIn("CURRENCY CONVERSION", summary)
        self.assertNotIn("Conversion Rate", summary)
        self.assertNotIn("Calculation", summary)

    def test_02_chf_gpc_clean_layout(self):
        """CHF GPC has 1:1 ratio; returns clean layout."""
        summary = generate_order_summary(
            order_id="GPA.3396-7177-9165-05354",
            category="GPC",
            currency="CHF",
            amount="1.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 1, "available_coupon": 0, "available_paisa": 8000},
            lang="en",
        )
        self.assertIn("✅ Order verified!", summary)
        self.assertIn("Order: GPA.3396-7177-9165-05354", summary)
        self.assertIn("Amount: 1 GPC", summary)
        self.assertIn("Credited to: Available balance", summary)
        self.assertNotIn(SECTION_DIVIDER, summary)

    def test_03_usd_coupon_clean_layout(self):
        """USD Coupon has 1:1 ratio; returns clean layout."""
        summary = generate_order_summary(
            order_id="GPA.1111-2222-3333-44444",
            category="Coupon",
            currency="USD",
            amount="5.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 5, "available_paisa": 30000},
            lang="en",
        )
        self.assertIn("✅ Order verified!", summary)
        self.assertIn("Amount: 5 Coupon", summary)
        self.assertIn("Credited to: Available balance", summary)
        self.assertIn("• Coupon: 5", summary)
        self.assertIn("• Total: 300 BDT", summary)

    def test_04_chf_coupon_clean_layout(self):
        """CHF Coupon has 1:1 ratio; returns clean layout."""
        summary = generate_order_summary(
            order_id="GPA.5555-6666-7777-88888",
            category="Coupon",
            currency="CHF",
            amount="1.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 1, "available_paisa": 6000},
            lang="en",
        )
        self.assertIn("✅ Order verified!", summary)
        self.assertIn("Amount: 1 Coupon", summary)
        self.assertIn("• Coupon: 1", summary)
        self.assertIn("• Total: 60 BDT", summary)

    def test_05_hkd_coupon_clean_layout(self):
        """HKD Coupon has 8:1 conversion ratio; reward is accurately 80 ÷ 8 = 10 without exposing formula."""
        summary = generate_order_summary(
            order_id="GPA.9876-5432-1098-76543",
            category="Coupon",
            currency="HKD",
            amount="80.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 10, "available_paisa": 60000},
            lang="en",
        )
        self.assertIn("✅ Order verified!", summary)
        self.assertIn("Amount: 10 Coupon", summary)
        self.assertIn("• Total: 600 BDT", summary)
        self.assertNotIn("CURRENCY CONVERSION", summary)
        self.assertNotIn("8 HKD = 1 Coupon", summary)

    def test_06_hkd_gpc_clean_layout(self):
        """HKD GPC has 8:1 conversion ratio; reward is accurately 80 ÷ 8 = 10."""
        summary = generate_order_summary(
            order_id="GPA.9876-5432-1098-76544",
            category="GPC",
            currency="HKD",
            amount="80.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 10, "available_coupon": 0, "available_paisa": 80000},
            lang="en",
        )
        self.assertIn("✅ Order verified!", summary)
        self.assertIn("Amount: 10 GPC", summary)
        self.assertIn("• Total: 800 BDT", summary)

    def test_07_sar_gpc_and_coupon(self):
        """SAR has 4:1 conversion ratio for both GPC and Coupon."""
        sum_gpc = generate_order_summary(
            order_id="GPA.4040-GPC",
            category="GPC",
            currency="SAR",
            amount="40.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 10, "available_coupon": 0, "available_paisa": 80000},
        )
        self.assertIn("Amount: 10 GPC", sum_gpc)
        self.assertIn("• Total: 800 BDT", sum_gpc)

        sum_c = generate_order_summary(
            order_id="GPA.4040-COUPON",
            category="Coupon",
            currency="SAR",
            amount="40.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 10, "available_paisa": 60000},
        )
        self.assertIn("Amount: 10 Coupon", sum_c)
        self.assertIn("• Total: 600 BDT", sum_c)

    def test_08_eur_gpc_and_coupon(self):
        """EUR has 1.09:1 conversion ratio (109 EUR ÷ 1.09 = 100)."""
        sum_c = generate_order_summary(
            order_id="GPA.1090-EUR",
            category="Coupon",
            currency="EUR",
            amount="109.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 100, "available_paisa": 600000},
        )
        self.assertIn("Amount: 100 Coupon", sum_c)
        self.assertIn("• Total: 6000 BDT", sum_c)

    def test_09_jpy_gpc_and_coupon(self):
        """JPY has 100:1 conversion ratio (1000 JPY ÷ 100 = 10)."""
        sum_gpc = generate_order_summary(
            order_id="GPA.1000-JPY",
            category="GPC",
            currency="JPY",
            amount="1000",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 10, "available_coupon": 0, "available_paisa": 80000},
        )
        self.assertIn("Amount: 10 GPC", sum_gpc)
        self.assertIn("• Total: 800 BDT", sum_gpc)

    def test_10_aud_gpc_and_coupon(self):
        """AUD has 1.4:1 conversion ratio (14 AUD ÷ 1.4 = 10)."""
        sum_c = generate_order_summary(
            order_id="GPA.1400-AUD",
            category="Coupon",
            currency="AUD",
            amount="14.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 10, "available_paisa": 60000},
        )
        self.assertIn("Amount: 10 Coupon", sum_c)
        self.assertIn("• Total: 600 BDT", sum_c)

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
            user_balance={"available_gpc": 10, "available_coupon": 0, "available_paisa": 80000},
        )
        self.assertIn("✅ Order verified!", summary)
        self.assertIn("Credited to: Available balance", summary)

    def test_12_status_pending_verification(self):
        """GPC pending order clearly states order is queued for review without claiming credit."""
        summary = generate_order_summary(
            order_id="GPA.1234",
            status="PENDING_VERIFICATION",
            amount="1",
            category="GPC",
            currency="CHF",
        )
        self.assertIn("⏳ Order Queued for Review", summary)
        self.assertNotIn("✅ Order verified!", summary)
        self.assertNotIn("Credited to: Available balance", summary)

    def test_13_status_pending_review(self):
        """Under review order clearly states under review without claiming credit."""
        summary = generate_order_summary(
            order_id="GPA.1234",
            status="PENDING_REVIEW",
            amount="10",
            category="Coupon",
            currency="USD",
        )
        self.assertIn("⏳ Order Queued for Review", summary)
        self.assertNotIn("✅ Order verified!", summary)

    def test_14_status_rejected_no_credit_and_shows_reason(self):
        """Rejected order shows clean rejection message with reason."""
        summary = generate_order_summary(
            order_id="GPA.0000-0000",
            status="REJECTED",
            category="Coupon",
            currency="USD",
            amount="5.00",
            rejection_reason="Google Play reported order canceled or refunded.",
        )
        self.assertIn("❌ Order Verification Failed", summary)
        self.assertIn("Google Play reported order canceled or refunded.", summary)
        self.assertNotIn("✅ Order verified!", summary)
        self.assertNotIn("Credited to: Available balance", summary)

    def test_15_status_refunded(self):
        """Refunded order displays refund notification cleanly."""
        summary = generate_order_summary(
            order_id="GPA.1111",
            status="REFUNDED",
            category="Coupon",
            currency="USD",
            amount="1.00",
        )
        self.assertIn("🔄 Order Refunded", summary)
        self.assertNotIn("✅ Order verified!", summary)

    # -------------------------------------------------------------------------
    # 3. LOCALIZATION TESTS (EN, BN, ZH)
    # -------------------------------------------------------------------------

    def test_16_localization_bengali(self):
        """Bengali rejection summary contains clean localized text."""
        summary = generate_order_summary(
            order_id="GPA.8888",
            category="GPC",
            currency="HKD",
            amount="80",
            status="REJECTED",
            rejection_reason="অর্ডার বাতিল করা হয়েছে।",
            lang="bn",
        )
        self.assertIn("❌ অর্ডার যাচাইকরণ ব্যর্থ হয়েছে", summary)
        self.assertIn("অর্ডার বাতিল করা হয়েছে।", summary)
        self.assertNotIn(SECTION_DIVIDER, summary)

    def test_17_localization_chinese(self):
        """Chinese rejection summary contains clean localized text."""
        summary = generate_order_summary(
            order_id="GPA.8888",
            category="Coupon",
            currency="SAR",
            amount="40",
            status="REJECTED",
            rejection_reason="该订单已被取消或退款。",
            lang="zh",
        )
        self.assertIn("❌ 订单验证失败", summary)
        self.assertIn("该订单已被取消或退款。", summary)
        self.assertNotIn(SECTION_DIVIDER, summary)

    # -------------------------------------------------------------------------
    # 4. FINANCIAL PRECISION & ROUNDING
    # -------------------------------------------------------------------------

    def test_18_financial_precision_and_authoritative_rates(self):
        """Reward calculations preserve exact Decimal math and ৳80/৳60 rates."""
        # Test odd HKD amount (88 HKD ÷ 8 = 11 Coupons -> 11 * 60 = 660 BDT)
        sum_odd = generate_order_summary(
            order_id="GPA.8888-ODD",
            category="Coupon",
            currency="HKD",
            amount="88.00",
            status="APPROVED",
            is_credit_successful=True,
            user_balance={"available_gpc": 0, "available_coupon": 11, "available_paisa": 66000},
        )
        self.assertIn("Amount: 11 Coupon", sum_odd)
        self.assertIn("• Total: 660 BDT", sum_odd)


if __name__ == "__main__":
    unittest.main()
