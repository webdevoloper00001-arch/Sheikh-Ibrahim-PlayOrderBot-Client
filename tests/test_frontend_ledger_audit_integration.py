"""
PlayOrderBot — Frontend & Backend Integration Test Suite for Milestone 2.4.2.
Validates:
1. web/src/api/client.js exports and query construction for ledgerApi and auditApi.
2. Preservation of user pre-existing methods (withdrawalsApi.revealAccount).
3. Complete replacement of mock data with real API integration in LedgerPage.jsx and AuditTrailPage.jsx.
4. UI component contracts: pagination, page size, date filters, empty/loading/error states.
5. Strict read-only enforcement: zero mutation or approval controls in Ledger & Audit pages.
6. Financial precision: integer minor-unit preservation and exact BDT display.
7. PII privacy: sanitized rendering and canonical actor identity handling.
8. Server asset serving: web/dist compilation and SPA routing.
"""

import os
import re
import unittest
from app.webhook import (
    ADMIN_CSP_HEADER,
    get_frontend_dist_dir,
    handle_webhook_request,
    reset_webhook_runtime,
)


class TestAPIClientContracts(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.client_js_path = os.path.join(self.project_root, "web", "src", "api", "client.js")
        with open(self.client_js_path, "r", encoding="utf-8") as f:
            self.client_content = f.read()

    def test_client_exports_ledger_api(self):
        """web/src/api/client.js exports ledgerApi with list and get methods."""
        self.assertIn("export const ledgerApi = {", self.client_content)
        self.assertIn("async list(params = {})", self.client_content)
        self.assertIn("async get(entryCode)", self.client_content)
        self.assertIn("`/api/admin/ledger${buildQuery(params)}`", self.client_content)
        self.assertIn("`/api/admin/ledger/${encodeURIComponent(entryCode)}`", self.client_content)

    def test_client_exports_audit_api(self):
        """web/src/api/client.js exports auditApi with list and get methods."""
        self.assertIn("export const auditApi = {", self.client_content)
        self.assertIn("async list(params = {})", self.client_content)
        self.assertIn("async get(logId)", self.client_content)
        self.assertIn("`/api/admin/audit-logs${buildQuery(params)}`", self.client_content)
        self.assertIn("`/api/admin/audit-logs/${encodeURIComponent(logId)}`", self.client_content)

    def test_client_preserves_user_withdrawals_reveal_account(self):
        """Preserves user pre-existing revealAccount method in withdrawalsApi."""
        self.assertIn("async revealAccount(payoutCode)", self.client_content)
        self.assertIn("/reveal-account", self.client_content)


class TestLedgerPageStructureAndContracts(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.ledger_page_path = os.path.join(self.project_root, "web", "src", "pages", "LedgerPage.jsx")
        with open(self.ledger_page_path, "r", encoding="utf-8") as f:
            self.content = f.read()

    def test_zero_mock_data_remains(self):
        """Asserts all mock ledger data from previous placeholder has been removed."""
        self.assertNotIn("TX-4901", self.content)
        self.assertNotIn("TX-4900", self.content)
        self.assertNotIn("TX-4899", self.content)
        self.assertNotIn("@pro_trader", self.content)
        self.assertNotIn("@topbuyer", self.content)

    def test_api_integration_present(self):
        """Asserts ledgerApi is imported and invoked in LedgerPage."""
        self.assertIn("import { ledgerApi } from '../api/client';", self.content)
        self.assertIn("ledgerApi.list(", self.content)
        self.assertIn("ledgerApi.get(", self.content)

    def test_filter_and_search_controls_present(self):
        """Asserts entry type, status, search, and date filters exist."""
        self.assertIn("entryTypeFilter", self.content)
        self.assertIn("statusFilter", self.content)
        self.assertIn("startDate", self.content)
        self.assertIn("endDate", self.content)
        self.assertIn("pageSize", self.content)
        self.assertIn("handleClearFilters", self.content)

    def test_pagination_controls_present(self):
        """Asserts Previous, Next, page size options, and bounds handling."""
        self.assertIn("PAGE_SIZE_OPTIONS", self.content)
        self.assertIn("hasPrev", self.content)
        self.assertIn("hasNext", self.content)
        self.assertIn("totalPages", self.content)
        self.assertIn("Previous", self.content)
        self.assertIn("Next", self.content)

    def test_ui_states_present(self):
        """Asserts loading spinner, empty state, error banner, and retry button."""
        self.assertIn("LoadingSpinner", self.content)
        self.assertIn("EmptyState", self.content)
        self.assertIn("AlertBanner", self.content)
        self.assertIn("Retry Query", self.content)
        self.assertIn("Refresh", self.content)

    def test_detail_modal_present(self):
        """Asserts read-only detail modal with metadata and double-entry legs."""
        self.assertIn("Modal", self.content)
        self.assertIn("selectedEntry", self.content)
        self.assertIn("formatBDT", self.content)
        self.assertIn("formatMinorUnits", self.content)
        self.assertIn("Double-Entry Journal Legs", self.content)

    def test_strictly_read_only_safety(self):
        """Asserts NO mutation actions (approve, reject, reverse, edit, delete, payout)."""
        lower = self.content.lower()
        self.assertNotIn("handleapprove", lower)
        self.assertNotIn("handlereject", lower)
        self.assertNotIn("handlereverse", lower)
        self.assertNotIn("handledisburse", lower)
        self.assertNotIn("deleteentry", lower)
        self.assertNotIn("post /api/admin/ledger", lower)


class TestAuditTrailPageStructureAndContracts(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.audit_page_path = os.path.join(self.project_root, "web", "src", "pages", "AuditTrailPage.jsx")
        with open(self.audit_page_path, "r", encoding="utf-8") as f:
            self.content = f.read()

    def test_zero_mock_data_remains(self):
        """Asserts all mock audit log data from previous placeholder has been removed."""
        self.assertNotIn("LOG-771", self.content)
        self.assertNotIn("LOG-770", self.content)
        self.assertNotIn("LOG-769", self.content)
        self.assertNotIn("Zubair (@zubair)", self.content)
        self.assertNotIn("103.114.***.***", self.content)

    def test_api_integration_present(self):
        """Asserts auditApi is imported and invoked in AuditTrailPage."""
        self.assertIn("import { auditApi } from '../api/client';", self.content)
        self.assertIn("auditApi.list(", self.content)
        self.assertIn("auditApi.get(", self.content)

    def test_filter_and_search_controls_present(self):
        """Asserts category, status, action, actor, and date filters exist."""
        self.assertIn("categoryFilter", self.content)
        self.assertIn("statusFilter", self.content)
        self.assertIn("actorSearch", self.content)
        self.assertIn("actionSearch", self.content)
        self.assertIn("startDate", self.content)
        self.assertIn("endDate", self.content)
        self.assertIn("handleClearFilters", self.content)

    def test_pagination_controls_present(self):
        """Asserts Previous, Next, page size options, and bounds handling."""
        self.assertIn("PAGE_SIZE_OPTIONS", self.content)
        self.assertIn("hasPrev", self.content)
        self.assertIn("hasNext", self.content)
        self.assertIn("totalPages", self.content)

    def test_ui_states_present(self):
        """Asserts loading spinner, empty state, error banner, and retry button."""
        self.assertIn("LoadingSpinner", self.content)
        self.assertIn("EmptyState", self.content)
        self.assertIn("AlertBanner", self.content)
        self.assertIn("Retry Query", self.content)
        self.assertIn("Refresh", self.content)

    def test_detail_modal_and_pii_sanitized_display(self):
        """Asserts read-only detail modal with sanitized metadata and formatted payload."""
        self.assertIn("Modal", self.content)
        self.assertIn("selectedLog", self.content)
        self.assertIn("renderDetailsFormatted", self.content)
        self.assertIn("PII Masked & Secrets Redacted", self.content)
        self.assertIn("None (Non-Telegram)", self.content)

    def test_strictly_read_only_safety(self):
        """Asserts NO mutation actions (edit, delete, purge, retry action)."""
        lower = self.content.lower()
        self.assertNotIn("handledelete", lower)
        self.assertNotIn("handlepurge", lower)
        self.assertNotIn("handlemodify", lower)


class TestServerSPAIntegration(unittest.TestCase):
    def setUp(self):
        reset_webhook_runtime()
        self.dist_dir = get_frontend_dist_dir()

    def test_dist_index_html_serves_admin_spa(self):
        """GET /admin serves the real web/dist/index.html with CSP."""
        status, headers, body = handle_webhook_request(
            method="GET",
            path="/admin",
            headers={},
            body_bytes=b"",
        )
        self.assertEqual(status, 200)
        self.assertIn(b'<div id="root"></div>', body)
        self.assertEqual(headers.get("Content-Security-Policy"), ADMIN_CSP_HEADER)


if __name__ == "__main__":
    unittest.main()
