"""
Unit tests verifying the clean, consistent color-coding system across
badges, buttons, text labels, and domain statuses in the Admin Panel.
"""

import os
import unittest

class TestColorSystemAndBadges(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

    def test_badge_component_has_full_color_palette(self):
        """Badge.jsx must define standard and extended color variants with matching dot colors."""
        badge_path = os.path.join(self.project_root, "web", "src", "components", "common", "Badge.jsx")
        self.assertTrue(os.path.exists(badge_path), "Badge.jsx must exist")

        with open(badge_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Core status variants
        self.assertIn("success: 'bg-emerald-50 text-emerald-700 border-emerald-200'", content)
        self.assertIn("warning: 'bg-amber-50 text-amber-700 border-amber-200'", content)
        self.assertIn("danger: 'bg-rose-50 text-rose-700 border-rose-200'", content)
        self.assertIn("info: 'bg-sky-50 text-sky-700 border-sky-200'", content)
        self.assertIn("neutral: 'bg-slate-100 text-slate-700 border-slate-200'", content)

        # Extended category & channel variants
        self.assertIn("purple: 'bg-purple-50 text-purple-700 border-purple-200'", content)
        self.assertIn("cyan: 'bg-cyan-50 text-cyan-700 border-cyan-200'", content)
        self.assertIn("pink: 'bg-pink-50 text-pink-700 border-pink-200'", content)
        self.assertIn("orange: 'bg-orange-50 text-orange-700 border-orange-200'", content)
        self.assertIn("blue: 'bg-blue-50 text-blue-700 border-blue-200'", content)

        # Dot colors
        self.assertIn("success: 'bg-emerald-500'", content)
        self.assertIn("warning: 'bg-amber-500'", content)
        self.assertIn("danger: 'bg-rose-500'", content)
        self.assertIn("purple: 'bg-purple-500'", content)
        self.assertIn("cyan: 'bg-cyan-500'", content)

    def test_button_component_has_action_hierarchy(self):
        """Button.jsx must define success, warning, danger, outline, and xs size styles."""
        btn_path = os.path.join(self.project_root, "web", "src", "components", "common", "Button.jsx")
        self.assertTrue(os.path.exists(btn_path), "Button.jsx must exist")

        with open(btn_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("success: 'bg-emerald-600 text-white hover:bg-emerald-700", content)
        self.assertIn("danger: 'bg-rose-600 text-white hover:bg-rose-700", content)
        self.assertIn("xs: 'text-[11px] px-2 py-1 gap-1'", content)

    def test_user_inspection_drawer_comprehensive_status_badges(self):
        """UserInspectionDrawer.jsx renderStatusBadge must handle user, order, and withdrawal statuses."""
        drawer_path = os.path.join(self.project_root, "web", "src", "components", "UserInspectionDrawer.jsx")
        with open(drawer_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Success states
        self.assertIn("case 'ACTIVE':", content)
        self.assertIn("case 'APPROVED':", content)
        self.assertIn("case 'PAID':", content)

        # Warning states
        self.assertIn("case 'SUSPENDED':", content)
        self.assertIn("case 'PENDING':", content)

        # Danger states
        self.assertIn("case 'BLOCKED':", content)
        self.assertIn("case 'REJECTED':", content)

        # Category tags (GPC vs Coupon)
        self.assertIn('<Badge variant="purple" size="sm">GPC</Badge>', content)
        self.assertIn('<Badge variant="cyan" size="sm">Coupon</Badge>', content)

    def test_orders_page_action_buttons_and_badges(self):
        """OrdersPage.jsx must use distinct category tags and success action buttons."""
        orders_path = os.path.join(self.project_root, "web", "src", "pages", "OrdersPage.jsx")
        with open(orders_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("order.item_type === 'GPC' ? 'purple' : 'cyan'", content)
        self.assertIn('variant="success"', content)

    def test_withdrawals_page_payment_methods_and_action_buttons(self):
        """WithdrawalsPage.jsx must support bKash, Nagad, Bank, Binance, Cellfin and success Mark Paid."""
        withdraw_path = os.path.join(self.project_root, "web", "src", "pages", "WithdrawalsPage.jsx")
        with open(withdraw_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("cellfin", content)
        self.assertIn("variant=\"success\"", content)

    def test_payment_methods_page_brand_styling(self):
        """PaymentMethodsPage.jsx must define brand class mapping for methods and action buttons."""
        pm_path = os.path.join(self.project_root, "web", "src", "pages", "PaymentMethodsPage.jsx")
        with open(pm_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("getMethodBrandClass", content)
        self.assertIn("text-emerald-600 hover:text-emerald-700", content)
        self.assertIn("text-amber-600 hover:text-amber-700", content)

    def test_sidebar_active_accent_indicator(self):
        """Sidebar.jsx must render an active border-l-2 indicator for the selected module."""
        sidebar_path = os.path.join(self.project_root, "web", "src", "components", "layout", "Sidebar.jsx")
        with open(sidebar_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("border-l-2 border-brand-600", content)


if __name__ == "__main__":
    unittest.main()
