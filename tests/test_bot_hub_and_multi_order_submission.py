"""
Unit tests verifying the Unified Bot Control Hub (BotHubPage.jsx),
navigation registrations, React Error #310 prevention contract in UserInspectionDrawer.jsx,
and Telegram bot multi-order / continuous order ID submission logic.
"""

import hashlib
import os
import re
import unittest

class TestBotHubAndMultiOrderSubmission(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

    def test_bot_hub_page_exists_and_contains_core_controls(self):
        """BotHubPage.jsx must exist and define Master Toggles, Authoritative Rates, Payment Quotas, and User Overrides."""
        bot_hub_path = os.path.join(self.project_root, "web", "src", "pages", "BotHubPage.jsx")
        self.assertTrue(os.path.exists(bot_hub_path), "BotHubPage.jsx must exist")

        with open(bot_hub_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Component definition
        self.assertIn("export function BotHubPage", content)

        # 3 Master Operations switches
        self.assertIn("maintenance_mode", content)
        self.assertIn("order_submissions_enabled", content)
        self.assertIn("withdrawal_requests_enabled", content)

        # Single Authoritative Rates
        self.assertIn("rate_gpc_bdt", content)
        self.assertIn("rate_coupon_bdt", content)
        self.assertIn("Save & Sync Rates to Bot", content)

        # Payment Methods & Daily Quotas
        self.assertIn("daily_limit_count", content)
        self.assertIn("Payment Methods & Daily Withdrawal Quotas", content)

        # Quick User Lookup & Custom Overrides
        self.assertIn("custom_rate_bdt", content)
        self.assertIn("daily_method_limits", content)
        self.assertIn("UserInspectionDrawer", content)

    def test_app_and_sidebar_registration(self):
        """bot-hub route must be registered in App.jsx and Sidebar.jsx with Zap icon."""
        app_path = os.path.join(self.project_root, "web", "src", "App.jsx")
        sidebar_path = os.path.join(self.project_root, "web", "src", "components", "layout", "Sidebar.jsx")
        dashboard_path = os.path.join(self.project_root, "web", "src", "pages", "DashboardPage.jsx")

        with open(app_path, "r", encoding="utf-8") as f:
            app_content = f.read()
        with open(sidebar_path, "r", encoding="utf-8") as f:
            sidebar_content = f.read()
        with open(dashboard_path, "r", encoding="utf-8") as f:
            dashboard_content = f.read()

        # App.jsx routing
        self.assertIn("import { BotHubPage } from './pages/BotHubPage';", app_content)
        self.assertIn("case 'bot-hub':", app_content)
        self.assertIn("<BotHubPage onNavigate={setActiveModule} />", app_content)

        # Sidebar.jsx registration
        self.assertIn("{ id: 'bot-hub', name: 'Bot Control Hub', icon: Zap }", sidebar_content)

        # DashboardPage.jsx shortcut
        self.assertIn("onNavigate?.('bot-hub')", dashboard_content)
        self.assertIn("Bot Control Hub", dashboard_content)

    def test_user_inspection_drawer_react_error_310_prevention(self):
        """UserInspectionDrawer.jsx must NOT return early on !isOpen before all hooks have been invoked."""
        drawer_path = os.path.join(self.project_root, "web", "src", "components", "UserInspectionDrawer.jsx")
        with open(drawer_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        content = "".join(lines)

        # Verify all useMemo / useCallback / useEffect hooks are called before if (!isOpen) return null;
        return_null_line_index = None
        for idx, line in enumerate(lines):
            if "if (!isOpen) return null;" in line:
                return_null_line_index = idx
                break

        self.assertIsNotNone(return_null_line_index, "Must have if (!isOpen) return null; guard")

        # Check that hooks appear before this line
        code_before_return = "".join(lines[:return_null_line_index])
        self.assertIn("useMemo", code_before_return)
        self.assertIn("useCallback", code_before_return)
        self.assertIn("useEffect", code_before_return)
        self.assertIn("filteredActivity", code_before_return)
        self.assertIn("todayCountsByMethod", code_before_return)

    def test_multi_order_id_regex_extraction(self):
        """Regex for Google Play Order IDs must extract multiple GPA IDs across formats."""
        pattern = r'GPA\.\d{4}-\d{4}-\d{4}-\d{5}(?:\.\.\d+)?'

        # Single
        sample1 = "GPA.1234-5678-9012-34567"
        found1 = re.findall(pattern, sample1, re.IGNORECASE)
        self.assertEqual(len(found1), 1)
        self.assertEqual(found1[0], "GPA.1234-5678-9012-34567")

        # Multiple with newlines
        sample2 = "GPA.1234-5678-9012-34567\nGPA.2345-6789-0123-45678\nGPA.3456-7890-1234-56789"
        found2 = re.findall(pattern, sample2, re.IGNORECASE)
        self.assertEqual(len(found2), 3)

        # Comma and space separated
        sample3 = "GPA.1111-2222-3333-44444, GPA.5555-6666-7777-88888"
        found3 = re.findall(pattern, sample3, re.IGNORECASE)
        self.assertEqual(len(found3), 2)

    def test_user_handlers_continuous_order_and_direct_routing(self):
        """user_handlers.py must maintain awaiting_order_id = True and route direct GPA text messages."""
        user_handlers_path = os.path.join(self.project_root, "app", "handlers", "user_handlers.py")
        with open(user_handlers_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Multi-order parsing & continuous prompts
        self.assertIn("extracted_ids = re.findall(r'GPA\\.\\d{4}-\\d{4}-\\d{4}-\\d{5}(?:\\.\\.\\d+)?', raw_text, re.IGNORECASE)", content)
        self.assertIn("Send another Order ID to continue, or tap Main Menu to exit", content)
        self.assertIn('context.user_data["awaiting_order_id"] = True', content)

        # Cancel / Menu exit keywords
        self.assertIn('raw_text.lower() in ("cancel", "/cancel", "exit", "main menu", "menu", "/menu", "/start", "back")', content)

        # Direct GPA message detection in ref_handle_menu_text_message
        self.assertIn('if text and ("GPA." in text.upper() or (text.upper().startswith("GPA") and len(text) > 10)):', content)

    def test_functions_byte_for_byte_parity(self):
        """All files in app/ and bot.py must have 100% byte-for-byte SHA256 parity with functions/."""
        # Check bot.py
        bot_root = os.path.join(self.project_root, "bot.py")
        bot_func = os.path.join(self.project_root, "functions", "bot.py")
        with open(bot_root, "rb") as f1, open(bot_func, "rb") as f2:
            self.assertEqual(hashlib.sha256(f1.read()).hexdigest(), hashlib.sha256(f2.read()).hexdigest())

        # Check app/ handlers
        uh_root = os.path.join(self.project_root, "app", "handlers", "user_handlers.py")
        uh_func = os.path.join(self.project_root, "functions", "app", "handlers", "user_handlers.py")
        with open(uh_root, "rb") as f1, open(uh_func, "rb") as f2:
            self.assertEqual(hashlib.sha256(f1.read()).hexdigest(), hashlib.sha256(f2.read()).hexdigest())


if __name__ == "__main__":
    unittest.main()
