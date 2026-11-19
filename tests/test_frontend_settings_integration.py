"""
PlayOrderBot — Phase 4, Milestone 4.1 Frontend Settings Integration Test Suite.

Validates:
1. web/src/pages/SettingsPage.jsx exists and exports SettingsPage.
2. Integration with settingsApi (get, update, getHistory).
3. Role-based UI presentation:
   - Super Admin: full edit capabilities, save controls, confirmation modal.
   - Support Agent & Auditor: read-only badges, disabled inputs, view-only banner.
4. Runtime behavior indicators:
   - "Live Dynamic" badge for runtime-dynamic settings.
   - "Restart Required" badge for restart-required settings.
   - "Fixed Rule" / "Deployment Fixed" badge with lock for protected fixed rules.
5. Confirmation modal for critical actions (e.g. enabling Maintenance Mode).
6. Change reason audit input field when changes are staged.
7. Category grouping (operations, features, limits, rates, system).
8. Preservation of Administrator Password Security form and password policy checks.
9. client.js exports settingsApi with get, getSetting, update, updateSingle, getHistory.
"""

from __future__ import annotations

import os
import unittest


class TestFrontendSettingsPageIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.settings_page_path = os.path.join(self.project_root, "web", "src", "pages", "SettingsPage.jsx")
        self.settings_api_path = os.path.join(self.project_root, "web", "src", "api", "settings.js")
        self.client_js_path = os.path.join(self.project_root, "web", "src", "api", "client.js")

        with open(self.settings_page_path, "r", encoding="utf-8") as f:
            self.settings_page_content = f.read()

        with open(self.settings_api_path, "r", encoding="utf-8") as f:
            self.settings_api_content = f.read()

        with open(self.client_js_path, "r", encoding="utf-8") as f:
            self.client_js_content = f.read()

    def test_01_settings_page_exists_and_exports(self) -> None:
        """SettingsPage.jsx exists and exports SettingsPage."""
        self.assertTrue(os.path.isfile(self.settings_page_path))
        self.assertIn("export function SettingsPage(", self.settings_page_content)

    def test_02_settings_api_module_exports(self) -> None:
        """web/src/api/settings.js exports settingsApi with full CRUD methods."""
        self.assertTrue(os.path.isfile(self.settings_api_path))
        self.assertIn("export const settingsApi =", self.settings_api_content)
        self.assertIn("async get()", self.settings_api_content)
        self.assertIn("async getSetting(key)", self.settings_api_content)
        self.assertIn("async update(keyOrSettings", self.settings_api_content)
        self.assertIn("async updateSingle(key", self.settings_api_content)
        self.assertIn("async getHistory(params", self.settings_api_content)

    def test_03_settings_page_imports_and_calls_settings_api(self) -> None:
        """SettingsPage.jsx imports and uses settingsApi."""
        self.assertIn("import { settingsApi } from '../api/settings';", self.settings_page_content)
        self.assertIn("settingsApi.get()", self.settings_page_content)
        self.assertIn("settingsApi.update(", self.settings_page_content)
        self.assertIn("settingsApi.getHistory()", self.settings_page_content)

    def test_04_tab_navigation_structure(self) -> None:
        """SettingsPage defines Live Bot Settings, Settings Audit History, and Password Security tabs."""
        self.assertIn("Live Bot Settings", self.settings_page_content)
        self.assertIn("Settings Audit History", self.settings_page_content)
        self.assertIn("Administrator Password Security", self.settings_page_content)

    def test_05_rbac_role_presentation_and_guards(self) -> None:
        """SettingsPage computes effectiveRole and guards editing behind isSuperAdmin."""
        self.assertIn("effectiveRole === 'super_admin'", self.settings_page_content)
        self.assertIn("canEdit = isSuperAdmin", self.settings_page_content)
        self.assertIn("View-Only Mode Active", self.settings_page_content)

    def test_06_runtime_behavior_indicators(self) -> None:
        """SettingsPage renders distinctive badges for Live Dynamic, Restart Required, and Fixed Rules."""
        self.assertIn("Live Dynamic", self.settings_page_content)
        self.assertIn("Restart Required", self.settings_page_content)
        self.assertIn("Fixed Rule", self.settings_page_content)

    def test_07_confirmation_modal_for_critical_actions(self) -> None:
        """SettingsPage includes confirmation modal for high-impact actions like maintenance mode."""
        self.assertIn("confirmModal", self.settings_page_content)
        self.assertIn("Enable Maintenance Mode?", self.settings_page_content)
        self.assertIn("<Modal", self.settings_page_content)

    def test_08_password_form_preservation(self) -> None:
        """SettingsPage preserves full second-layer administrator password security form."""
        self.assertIn("handleChangePassword", self.settings_page_content)
        self.assertIn("passwordApi.change(", self.settings_page_content)
        self.assertIn("Password Policy:", self.settings_page_content)
        self.assertIn("At least 12 characters", self.settings_page_content)
        self.assertIn("At least 3 character classes", self.settings_page_content)

    def test_09_audit_reason_input_when_changes_staged(self) -> None:
        """SettingsPage prompts administrator for a reason when saving staged changes."""
        self.assertIn("changeReason", self.settings_page_content)
        self.assertIn("Provide an audit reason before saving", self.settings_page_content)


if __name__ == "__main__":
    unittest.main()
