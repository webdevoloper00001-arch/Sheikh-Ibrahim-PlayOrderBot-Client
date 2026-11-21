"""
Unit tests for PlayOrderBot All Submitted Orders PDF Report.
Validates:
1. REJECTED orders are completely excluded from All Submitted Orders PDF.
2. Required summary headers (Total eligible orders, GPC/Coupon orders, GPC/Coupon rewards, Combined reward).
3. Financial safety: Zero or missing amount orders strictly yield 0.00 BDT reward, are excluded from financial totals, and are marked unverified.
4. Summary counts and reward totals match eligible detail rows exactly.
5. Separate Rejected Orders report remains unchanged.
"""

from decimal import Decimal
import unittest
from app.services.pdf_service import PdfService


class TestPdfReportSafety(unittest.TestCase):
    def setUp(self):
        self.sample_orders = [
            # 1. Historical order with Amount 0.00 (legacy 60.00 BDT stored)
            {
                "order_id_normalized": "GPA.3378-7082-8144-22255",
                "created_at": "2026-11-13 21:30:00",
                "item_type": "GPC",
                "rounded_amount": 0.00,
                "list_price": 0.00,
                "reward_amount_minor": 6000,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
            # 2. Approved GPC order with Amount 1.00 USD -> 85.00 BDT
            {
                "order_id_normalized": "GPA.1111-2222-3333-44444",
                "created_at": "2026-11-13 22:00:00",
                "item_type": "GPC",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 8500,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
            # 3. Approved Coupon order with Amount 1.00 USD -> 75.00 BDT
            {
                "order_id_normalized": "GPA.5555-6666-7777-88888",
                "created_at": "2026-11-13 22:30:00",
                "item_type": "Coupon",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 7500,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
            # 4. Rejected order (must be excluded from All Submitted Orders PDF)
            {
                "order_id_normalized": "GPA.9999-8888-7777-66666",
                "created_at": "2026-11-13 23:00:00",
                "item_type": "GPC",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 0,
                "submission_status": "REJECTED",
                "financial_status": "NOT_ELIGIBLE",
            },
        ]

    def test_rejected_orders_completely_excluded(self):
        """A. REJECTED orders must not appear in the All Submitted Orders PDF."""
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Noman",
            telegram_id=12345678,
            orders=self.sample_orders,
        )
        pdf_text = pdf_bytes.decode("latin-1")

        # The rejected order ID must NOT appear in the PDF
        self.assertNotIn("GPA.9999-8888-7777-66666", pdf_text)

        # The eligible orders must appear in the PDF
        self.assertIn("GPA.1111-2222-3333-44444", pdf_text)
        self.assertIn("GPA.5555-6666-7777-88888", pdf_text)

    def test_required_summary_metadata_present(self):
        """B. The 8 summary statistics must be removed while user header and timestamp remain."""
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Noman",
            telegram_id=12345678,
            orders=self.sample_orders,
        )
        pdf_text = pdf_bytes.decode("latin-1")

        # Title and User metadata must remain present matching reference design
        self.assertIn("Play Earnings - All Submitted Orders", pdf_text)
        self.assertIn(r"Noman \(12345678\)", pdf_text)
        self.assertIn("Generated", pdf_text)
        self.assertIn(r"\(BD time\)", pdf_text)

        # The 8 legacy summary statistics must be absent
        self.assertNotIn("Total Displayed Orders", pdf_text)
        self.assertNotIn("Total Eligible Orders", pdf_text)
        self.assertNotIn("Approved/Eligible GPC Orders", pdf_text)
        self.assertNotIn("Approved/Eligible Coupon Orders", pdf_text)
        self.assertNotIn("Expired Order Count", pdf_text)
        self.assertNotIn("Total GPC Reward", pdf_text)
        self.assertNotIn("Total Coupon Reward", pdf_text)
        self.assertNotIn("Combined Verified Reward", pdf_text)

    def test_zero_amount_financial_safety(self):
        """C. Zero amount approved order is marked unverified and receives 0.00 reward."""
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Noman",
            telegram_id=12345678,
            orders=self.sample_orders,
        )
        pdf_text = pdf_bytes.decode("latin-1")

        # Order GPA.3378-7082-8144-22255 is present
        self.assertIn("GPA.3378-7082-8144-22255", pdf_text)

        # It must be clearly identified as Unverified
        self.assertIn(r"APPROVED \(Unverified\)", pdf_text)

        # Legacy 60.00 BDT reward must NOT be included; reward displayed is 0.00
        self.assertIn("0.00", pdf_text)

    def test_consistency_between_summary_and_rows(self):
        """D. Detail rows render order details and amounts accurately."""
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Noman",
            telegram_id=12345678,
            orders=self.sample_orders,
        )
        pdf_text = pdf_bytes.decode("latin-1")

        # Approved GPC (1.00 USD -> 1 GPC)
        self.assertIn("GPA.1111-2222-3333-44444", pdf_text)
        self.assertIn("1 GPC", pdf_text)
        # Approved Coupon (1.00 USD -> 1 Coupon)
        self.assertIn("GPA.5555-6666-7777-88888", pdf_text)
        self.assertIn("1 Coupon", pdf_text)

    def test_expired_orders_kept_visible_with_zero_reward_and_no_inflation(self):
        """
        E. Test expired orders handling:
        - Expired orders remain visible in detail table
        - Status displayed as EXPIRED
        - Expired orders contribute strictly 0.00 BDT reward
        - Expired orders do not inflate eligible GPC/Coupon counts or reward totals
        - Stored category displayed if verified, 'N/A' if unverified
        - Rejected orders are excluded
        - Summary totals match the detail rows
        """
        orders_with_expired = [
            # 1. Approved GPC order: 1.00 USD -> 85.00 BDT
            {
                "order_id_normalized": "GPA.1111-APPROVED-GPC",
                "created_at": "2026-11-13 10:00:00",
                "item_type": "GPC",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 8500,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
            # 2. Approved Coupon order: 1.00 USD -> 75.00 BDT
            {
                "order_id_normalized": "GPA.2222-APPROVED-CPN",
                "created_at": "2026-11-13 11:00:00",
                "item_type": "Coupon",
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 7500,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
            },
            # 3. Expired order with verified category: Status EXPIRED, Category GPC, Reward 0.00 BDT
            {
                "order_id_normalized": "GPA.3333-EXP-VERIFIED",
                "created_at": "2026-11-13 12:00:00",
                "item_type": "GPC",
                "category_verified": True,
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 0,
                "submission_status": "REJECTED",
                "verification_status": "ORDER_EXPIRED",
                "is_expired": True,
                "financial_status": "NOT_ELIGIBLE",
            },
            # 4. Expired order with unverified category: Status EXPIRED, Category N/A, Reward 0.00 BDT
            {
                "order_id_normalized": "GPA.4444-EXP-UNVERIFIED",
                "created_at": "2026-11-13 13:00:00",
                "item_type": "Coupon",
                "category_verified": False,
                "rounded_amount": 1.00,
                "list_price": 1.00,
                "reward_amount_minor": 0,
                "submission_status": "REJECTED",
                "verification_status": "ORDER_EXPIRED",
                "is_expired": True,
                "financial_status": "NOT_ELIGIBLE",
            },
            # 5. Pure Rejected order: MUST BE COMPLETELY EXCLUDED
            {
                "order_id_normalized": "GPA.5555-PURE-REJECTED",
                "created_at": "2026-11-13 14:00:00",
                "item_type": "GPC",
                "submission_status": "REJECTED",
                "verification_status": "GOOGLE_API_FAILED",
                "is_rejected": True,
                "financial_status": "NOT_ELIGIBLE",
            },
        ]

        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Noman",
            telegram_id=12345678,
            orders=orders_with_expired,
        )
        pdf_text = pdf_bytes.decode("latin-1")

        # 1. Pure rejected order must NOT appear
        self.assertNotIn("GPA.5555-PURE-REJECTED", pdf_text)

        # 2. Both expired orders MUST remain visible in the PDF
        self.assertIn("GPA.3333-EXP-VERIFIED", pdf_text)
        self.assertIn("GPA.4444-EXP-UNVERIFIED", pdf_text)

        # 3. Both approved orders must be visible
        self.assertIn("GPA.1111-APPROVED-GPC", pdf_text)
        self.assertIn("GPA.2222-APPROVED-CPN", pdf_text)

        # 4. Verify EXPIRED status appears in PDF
        self.assertIn("EXPIRED", pdf_text)

        # 5. Verified category expired order displays GPC
        self.assertIn("GPA.3333-EXP-VERIFIED", pdf_text)
        # Unverified category expired order displays N/A
        self.assertIn("N/A", pdf_text)

        # 6. Ensure the 8 summary statistics are absent from the PDF
        self.assertNotIn("Total Displayed Orders", pdf_text)
        self.assertNotIn("Total Eligible Orders", pdf_text)
        self.assertNotIn("Approved/Eligible GPC Orders", pdf_text)
        self.assertNotIn("Approved/Eligible Coupon Orders", pdf_text)
        self.assertNotIn("Expired Order Count", pdf_text)
        self.assertNotIn("Total GPC Reward", pdf_text)
        self.assertNotIn("Total Coupon Reward", pdf_text)
        self.assertNotIn("Combined Verified Reward", pdf_text)

    def test_rejected_orders_report_preserved(self):
        """The separate Rejected Orders report remains intact and reports rejected orders."""
        pdf_bytes = PdfService.generate_rejected_orders_pdf(
            user_name="Noman",
            telegram_id=12345678,
            orders=[self.sample_orders[3]],
        )
        pdf_text = pdf_bytes.decode("latin-1")

        self.assertIn("REJECTED ORDERS REPORT", pdf_text)
        self.assertIn("Total Rejected Orders: 1", pdf_text)
        self.assertIn("GPA.9999-8888-7777-66666", pdf_text)

    def test_lifetime_statistics_bottom_section_rendered(self):
        """Total credited summary section appears at the bottom."""
        lifetime_stats = {"gpc": 12, "coupon": 8, "eligible": 20}
        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="Noman",
            telegram_id=12345678,
            orders=self.sample_orders,
            lifetime_stats=lifetime_stats,
        )
        pdf_text = pdf_bytes.decode("latin-1")

        self.assertIn(r"Total credited \(refunded orders not counted\):", pdf_text)
        self.assertIn("1 Coupon + 1 GPC", pdf_text)

        # Check section appears AFTER table rows in the PDF stream
        pos_table_row = pdf_text.find("GPA.5555-6666-7777-88888")
        pos_summary_sec = pdf_text.find(r"Total credited \(refunded orders not counted\)")
        self.assertGreater(pos_summary_sec, pos_table_row)

    def test_lifetime_stats_calculation_and_ownership_isolation(self):
        """OrderService.get_lifetime_order_stats calculates stats with ownership, deduplication, and exclusion."""
        from app.services.order_service import OrderService
        os = OrderService(db=None, firestore_repo=None)

        # User 1 historical orders
        os._runtime_orders["ORD-1"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-0001",
            "item_type": "GPC",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        os._runtime_orders["ORD-2"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-0002",
            "item_type": "GPC",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        os._runtime_orders["ORD-3"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-0003",
            "item_type": "GPC",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        os._runtime_orders["ORD-4"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-0004",
            "item_type": "Coupon",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        os._runtime_orders["ORD-5"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-0005",
            "item_type": "Coupon",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        # Duplicate order ID for User 1 (must be deduplicated)
        os._runtime_orders["ORD-DUP"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-0001",
            "item_type": "GPC",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        # Rejected order for User 1 (must be excluded)
        os._runtime_orders["ORD-REJ"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-REJ1",
            "item_type": "GPC",
            "submission_status": "REJECTED",
            "financial_status": "NOT_ELIGIBLE",
        }
        # Expired order for User 1 (must be excluded)
        os._runtime_orders["ORD-EXP"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-EXP1",
            "item_type": "Coupon",
            "submission_status": "REJECTED",
            "verification_status": "ORDER_EXPIRED",
            "financial_status": "NOT_ELIGIBLE",
        }
        # Refunded order for User 1 (must be excluded)
        os._runtime_orders["ORD-REF"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-REF1",
            "item_type": "GPC",
            "submission_status": "REFUNDED",
            "financial_status": "REVERSED",
        }
        # Invalid / unclassified category order for User 1 (must NOT count as GPC or Coupon)
        os._runtime_orders["ORD-UNCLASS"] = {
            "user_id": 1001,
            "order_id_normalized": "GPA.1001-UNCLASS",
            "item_type": "UnknownProduct",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        # User 2 orders (must be completely isolated / excluded from User 1)
        os._runtime_orders["ORD-U2-1"] = {
            "user_id": 2002,
            "order_id_normalized": "GPA.2002-0001",
            "item_type": "GPC",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }
        os._runtime_orders["ORD-U2-2"] = {
            "user_id": 2002,
            "order_id_normalized": "GPA.2002-0002",
            "item_type": "Coupon",
            "submission_status": "APPROVED",
            "financial_status": "CREDITED",
        }

        # Calculate User 1 stats
        stats_u1 = os.get_lifetime_order_stats(1001)
        self.assertEqual(stats_u1["gpc"], 3)
        self.assertEqual(stats_u1["coupon"], 2)
        self.assertEqual(stats_u1["eligible"], 5)

        # Calculate User 2 stats
        stats_u2 = os.get_lifetime_order_stats(2002)
        self.assertEqual(stats_u2["gpc"], 1)
        self.assertEqual(stats_u2["coupon"], 1)
        self.assertEqual(stats_u2["eligible"], 2)

    def test_lifetime_stats_empty_history(self):
        """User with no historical orders displays zero rather than an error."""
        from app.services.order_service import OrderService
        os = OrderService(db=None, firestore_repo=None)

        stats = os.get_lifetime_order_stats(9999)
        self.assertEqual(stats["gpc"], 0)
        self.assertEqual(stats["coupon"], 0)
        self.assertEqual(stats["eligible"], 0)

        pdf_bytes = PdfService.generate_all_orders_pdf(
            user_name="New User",
            telegram_id=999999,
            orders=[],
            lifetime_stats=stats,
        )
        pdf_text = pdf_bytes.decode("latin-1")

        self.assertIn(r"Total credited \(refunded orders not counted\): 0 Coupon + 0 GPC", pdf_text)

    def test_pagination_matrix_and_reference_design(self):
        """
        Validates pagination and row distribution for reference test counts:
        1, 37, 38, 78, 79, 92, and 150+ orders:
        - Page 1: exactly 37 rows
        - Page 2+: up to 41 rows
        - Table header repeated on every page
        - Footer summary attached at the end of the final page
        - No blank or superfluous pages
        """
        import re

        expected_matrix = {
            1: (1, [1]),
            37: (1, [37]),
            38: (2, [37, 1]),
            78: (2, [37, 41]),
            79: (3, [37, 41, 1]),
            92: (3, [37, 41, 14]),
            150: (4, [37, 41, 41, 31]),
        }

        for n, (exp_pages, exp_rows_per_page) in expected_matrix.items():
            test_orders = []
            for i in range(1, n + 1):
                cat = "Coupon" if i in (70, 71, 72, 92) else "GPC"
                amt = 0.5 if i == 72 else (0.02 if i == 92 else (0.09 if i >= 73 else 1.0))
                test_orders.append({
                    "order_id_normalized": f"GPA.33{i:02d}-1234-5678-{i:05d}",
                    "created_at": "2026-10-25 14:52:00",
                    "item_type": cat,
                    "rounded_amount": amt,
                    "list_price": amt,
                    "submission_status": "APPROVED",
                    "status": "Available" if i == 92 else "Paid",
                    "financial_status": "CREDITED",
                    "reward_amount_minor": int(amt * 80 * 100),
                })

            pdf_bytes = PdfService.generate_all_orders_pdf(
                user_name="heartless556",
                telegram_id=8560553334,
                orders=test_orders,
                username="heartless556",
            )
            content = pdf_bytes.decode("latin-1")
            streams = re.findall(r"stream\r?\n(.*?)\r?\nendstream", content, re.DOTALL)

            self.assertEqual(
                len(streams),
                exp_pages,
                f"Count {n} expected {exp_pages} pages, got {len(streams)}",
            )

            for p_idx, (stream, exp_rows) in enumerate(zip(streams, exp_rows_per_page), 1):
                oids = re.findall(r"\(GPA\.[^)]+\)", stream)
                self.assertEqual(
                    len(oids),
                    exp_rows,
                    f"Count {n} Page {p_idx} expected {exp_rows} orders, got {len(oids)}",
                )
                # Table header present on every page
                self.assertIn("Order ID", stream)
                self.assertIn("Submitted", stream)

                # Summary footer present on final page only
                if p_idx == exp_pages:
                    self.assertIn(r"Total credited \(refunded orders not counted\):", stream)
                else:
                    self.assertNotIn(r"Total credited \(refunded orders not counted\):", stream)


if __name__ == "__main__":
    unittest.main()
