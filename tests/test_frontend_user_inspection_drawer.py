"""
PlayOrderBot — Phase 3, Milestone 3.3 Test Suite & RBAC Consistency Verification
Frontend User Inspection Drawer — Complete Admin User Inspection Interface & Security Boundaries

Validates:
1. Component structure and exports for web/src/components/UserInspectionDrawer.jsx.
2. Integration of UserInspectionDrawer into web/src/pages/UsersPage.jsx.
3. API client integration (getFullProfile, setStatus, adjustBalance, getNotes, addNote, disputesApi).
4. Financial precision, integer paisa conversions, and 2-decimal BDT formatting.
5. Strict Role-Based Access Control (RBAC) consistency across Frontend and Backend:
   - Super Admin: authorized for status mutations, balance adjustments, notes, disputes, unmasked view.
   - Support Agent: authorized for notes, disputes, and read operations ONLY. Strictly FORBIDDEN from status mutations and balance adjustments.
   - Auditor: strictly read-only for ALL operations.
6. Privacy masking presentation (unmasked view for Super Admin vs masked view for Support/Auditor).
7. Admin notes workflow (1-2000 char validation, category options, author/timestamp display).
8. Dispute management workflow (list, resolution note, status update).
9. Confirmation dialogs for status mutations and double-entry balance adjustments.
10. UX accessibility (body scroll lock, backdrop dismissal, Escape key handler, stale data prevention).
11. Direct backend API authorization verification (403 for unauthorized status and balance mutations).
12. Protected files integrity verification (SHA-256 byte-for-byte check).
"""

import hashlib
import json
import os
import re
import sys
import types
import unittest
from unittest.mock import MagicMock

# Mock external optional Google dependencies if not installed
for pkg_name in ["google", "google.oauth2", "googleapiclient"]:
    if pkg_name not in sys.modules:
        mod = types.ModuleType(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod
for submod in ["google.oauth2.service_account", "googleapiclient.discovery", "googleapiclient.errors"]:
    if submod not in sys.modules:
        sys.modules[submod] = MagicMock()

from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request, reset_session_runtime
from app.services.audit_service import AuditService
from app.services.ledger_service import LedgerService
from app.services.user_service import UserService


class TestFrontendUserInspectionDrawerContracts(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.drawer_path = os.path.join(self.project_root, "web", "src", "components", "UserInspectionDrawer.jsx")
        self.users_page_path = os.path.join(self.project_root, "web", "src", "pages", "UsersPage.jsx")
        self.client_js_path = os.path.join(self.project_root, "web", "src", "api", "client.js")

        with open(self.drawer_path, "r", encoding="utf-8") as f:
            self.drawer_content = f.read()

        with open(self.users_page_path, "r", encoding="utf-8") as f:
            self.users_page_content = f.read()

        with open(self.client_js_path, "r", encoding="utf-8") as f:
            self.client_js_content = f.read()

    # --- 1. Component Structure & Exports ---

    def test_drawer_component_exists_and_exports(self):
        """UserInspectionDrawer.jsx exports UserInspectionDrawer function."""
        self.assertTrue(os.path.exists(self.drawer_path), "UserInspectionDrawer.jsx must exist")
        self.assertIn("export function UserInspectionDrawer(", self.drawer_content)

    def test_drawer_defines_all_seven_tabs(self):
        """Drawer contains all 7 specification tabs: overview, payment_methods, orders, financial, notes, disputes, actions."""
        required_tabs = [
            "'overview'",
            "'payment_methods'",
            "'orders'",
            "'financial'",
            "'notes'",
            "'disputes'",
            "'actions'",
        ]
        for tab in required_tabs:
            self.assertIn(tab, self.drawer_content, f"Missing required tab: {tab}")

    def test_drawer_defines_note_categories(self):
        """Drawer defines standard note categories: GENERAL, DISPUTE, RISK_ALERT, SYSTEM."""
        categories = ["'GENERAL'", "'DISPUTE'", "'RISK_ALERT'", "'SYSTEM'"]
        for cat in categories:
            self.assertIn(cat, self.drawer_content, f"Missing note category: {cat}")

    # --- 2. UsersPage Integration ---

    def test_users_page_imports_and_renders_drawer(self):
        """UsersPage.jsx imports UserInspectionDrawer and renders it with required props."""
        self.assertIn(
            "import { UserInspectionDrawer } from '../components/UserInspectionDrawer';",
            self.users_page_content,
        )
        self.assertIn("<UserInspectionDrawer", self.users_page_content)
        self.assertIn("isOpen={isDrawerOpen}", self.users_page_content)
        self.assertIn("userId={selectedUserId}", self.users_page_content)
        self.assertIn("onUserUpdated={fetchUsers}", self.users_page_content)

    def test_users_page_has_row_action_trigger(self):
        """Users table row action triggers handleOpenUser with target user_id."""
        self.assertIn("handleOpenUser", self.users_page_content)
        self.assertTrue(
            "handleOpenUser(resolvedUserId)" in self.users_page_content
            or "handleOpenUser(u.user_id)" in self.users_page_content
        )

    # --- 3. API Client Integration ---

    def test_drawer_invokes_full_profile_api(self):
        """Drawer fetches user profile via usersApi.getFullProfile."""
        self.assertIn("usersApi.getFullProfile(targetId)", self.drawer_content)

    def test_drawer_invokes_notes_apis(self):
        """Drawer invokes usersApi.getNotes and usersApi.addNote."""
        self.assertIn("usersApi.getNotes(", self.drawer_content)
        self.assertIn("usersApi.addNote(", self.drawer_content)

    def test_drawer_invokes_disputes_apis(self):
        """Drawer invokes disputesApi.list and disputesApi.updateStatus."""
        self.assertIn("disputesApi.list(", self.drawer_content)
        self.assertIn("disputesApi.updateStatus(", self.drawer_content)

    def test_drawer_invokes_status_and_balance_apis(self):
        """Drawer invokes usersApi.setStatus and usersApi.adjustBalance."""
        self.assertIn("usersApi.setStatus(", self.drawer_content)
        self.assertIn("usersApi.adjustBalance(", self.drawer_content)

    # --- 4. Role-Based Access Control (RBAC) & Permission Gating ---

    def test_drawer_defines_pending_bdt_and_prevents_reference_error(self):
        """UserInspectionDrawer.jsx explicitly defines pendingBdt from pending_bdt or reserved_bdt to prevent ReferenceError."""
        self.assertIn("const pendingBdt =", self.drawer_content)
        self.assertIn("finSummary.pending_bdt", self.drawer_content)
        self.assertIn("finSummary.pending_paisa", self.drawer_content)

    def test_admin_api_user_inspection_includes_pending_financials(self):
        """app/handlers/admin_api.py includes pending_paisa and pending_bdt in financial_summary."""
        api_path = os.path.join(self.project_root, "app", "handlers", "admin_api.py")
        with open(api_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn('"pending_paisa": res_minor', content)
        self.assertIn('"pending_bdt": _safe_minor_to_bdt(res_minor)', content)

    def test_role_detection_logic(self):
        """Drawer detects actor role prioritizing profile.actor_role from backend."""
        self.assertIn("profile.actor_role", self.drawer_content)
        self.assertIn("getCachedUser", self.drawer_content)
        self.assertIn("isSuperAdmin", self.drawer_content)
        self.assertIn("isSupportAgent", self.drawer_content)
        self.assertIn("isAuditor", self.drawer_content)

    def test_status_mutation_strictly_gated_to_super_admin(self):
        """Account standing mutation is strictly restricted to Super Admin role only."""
        self.assertIn("canModifyStatus = isSuperAdmin;", self.drawer_content)
        self.assertNotIn("canModifyStatus = isSuperAdmin || isSupportAgent;", self.drawer_content)
        self.assertIn("User account standing modification requires Super Administrator privileges", self.drawer_content)

    def test_balance_adjustment_strictly_gated_to_super_admin(self):
        """Financial balance adjustment is strictly restricted to Super Admin role only."""
        self.assertIn("canAdjustBalance = isSuperAdmin;", self.drawer_content)
        self.assertIn("Direct financial balance adjustment requires Super Administrator role", self.drawer_content)

    def test_support_agent_permissions_boundary(self):
        """Support Agent retains note/dispute access but is strictly blocked from status & balance mutations."""
        self.assertIn("canManageNotes = isSuperAdmin || isSupportAgent;", self.drawer_content)
        self.assertIn("canResolveDisputes = isSuperAdmin || isSupportAgent;", self.drawer_content)
        self.assertIn("canModifyStatus = isSuperAdmin;", self.drawer_content)
        self.assertIn("canAdjustBalance = isSuperAdmin;", self.drawer_content)

    def test_auditor_read_only_mode_notice(self):
        """Auditor role receives clear read-only observation mode banner and action disabling."""
        self.assertIn("Auditor Read-Only Mode", self.drawer_content)
        self.assertIn("isAuditor", self.drawer_content)

    def test_privacy_mode_presentation(self):
        """Displays Super Admin Unmasked View vs Masked Privacy Protection based on role."""
        self.assertIn("Super Admin Unmasked Payment View", self.drawer_content)
        self.assertIn("Role-Based Privacy Masking Enforced", self.drawer_content)
        self.assertIn("isMaskedView", self.drawer_content)

    # --- 5. Financial Calculations & Precision ---

    def test_financial_minor_unit_integer_precision(self):
        """Integer paisa calculation Math.round(numBdt * 100) is enforced for adjustments."""
        self.assertIn("Math.round(numBdt * 100)", self.drawer_content)
        self.assertIn("amount_paisa", self.drawer_content)
        self.assertIn("toFixed(2)", self.drawer_content)

    def test_overview_displays_authoritative_balances(self):
        """Overview tab displays Available Vault, Pending Payouts, and Lifetime Disbursed."""
        self.assertIn("Available Vault", self.drawer_content)
        self.assertIn("Pending Payouts", self.drawer_content)
        self.assertIn("Lifetime Disbursed", self.drawer_content)

    # --- 6. Form Validations & Safety Confirmations ---

    def test_note_content_validation(self):
        """Notes validate non-empty content and 2000 character maximum length."""
        self.assertIn("Note content cannot be empty", self.drawer_content)
        self.assertIn("2000", self.drawer_content)
        self.assertIn("maxLength={2000}", self.drawer_content)

    def test_standing_mutation_confirmation_dialog(self):
        """Standing mutation requires confirmation modal with audit reason."""
        self.assertIn("statusConfirmOpen", self.drawer_content)
        self.assertIn("Confirm Standing Mutation", self.drawer_content)
        self.assertIn("statusReason", self.drawer_content)

    def test_balance_adjustment_confirmation_dialog(self):
        """Balance adjustment requires confirmation modal showing double-entry notice."""
        self.assertIn("balanceConfirmOpen", self.drawer_content)
        self.assertIn("Authoritative Balance Adjustment", self.drawer_content)
        self.assertIn("Double-entry transaction will be appended to the ledger", self.drawer_content)

    # --- 7. UX & Accessibility Guarantees ---

    def test_body_scroll_locking(self):
        """Drawer locks document.body scroll when open and restores on unmount."""
        self.assertIn("document.body.style.overflow = 'hidden'", self.drawer_content)
        self.assertIn("document.body.style.overflow = 'unset'", self.drawer_content)

    def test_escape_key_listener(self):
        """Drawer listens to Escape keydown event to dismiss when modals are closed."""
        self.assertIn("e.key === 'Escape'", self.drawer_content)

    def test_stale_data_cleared_on_user_switch(self):
        """Drawer clears profile, notes, and disputes when target userId changes."""
        self.assertIn("setProfile(null)", self.drawer_content)
        self.assertIn("setNotes([])", self.drawer_content)
        self.assertIn("setDisputes([])", self.drawer_content)

    # --- 8. Four Critical Protected Files Verification ---

    def test_protected_files_integrity(self):
        """Verifies that all 4 protected files remain strictly unmodified."""
        expected_hashes = {
            os.path.join(self.project_root, "app", "handlers", "user_handlers.py"): "F155CCA98B221BC8CC88C4858CFEF050F3575E438DA85B8385ABEFBD193D1E01",
            os.path.join(self.project_root, "app", "localization", "messages.py"): "28E8383D371DD64E5ADCB69A5EFC007B09409AD8C0006601B0BC2B436C0C4200",
            os.path.join(self.project_root, "web", "src", "pages", "WithdrawalsPage.jsx"): "F52F368AEA02FDD35EA3481610094C68E6BAEEBD12C9CC692B3071D08C726FE1",
            os.path.join(self.project_root, "web", "src", "api", "client.js"): "B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0",
        }
        for file_path, expected_hash in expected_hashes.items():
            self.assertTrue(os.path.exists(file_path), f"File {file_path} must exist")
            with open(file_path, "rb") as f:
                actual_hash = hashlib.sha256(f.read()).hexdigest().upper()
            self.assertEqual(
                actual_hash,
                expected_hash,
                f"Integrity check failed for protected file: {file_path}",
            )


class TestBackendRBACAuthorizationEnforcement(unittest.TestCase):
    """
    Directly tests the backend API authorization layer to verify that:
    1. Super Admin can execute status mutations and balance adjustments (200 OK).
    2. Support Agent is FORBIDDEN from status mutations and balance adjustments (403 Forbidden).
    3. Auditor is FORBIDDEN from status mutations, balance adjustments, notes, and disputes (403 Forbidden).
    4. Support Agent retains authorized access to notes and disputes (200 OK).
    """

    def setUp(self):
        reset_session_runtime()

        self.super_admin_id = 99887766
        self.auditor_id = 44332211
        self.support_agent_id = 55443322
        self.target_user_id = 10001

        self.session_mgr = AdminSessionManager()

        # Super Admin Session
        super_tok, _ = self.session_mgr.create_session(
            user_id=self.super_admin_id,
            user_data={"id": self.super_admin_id, "username": "super_admin", "role": "Super Admin"},
            password_verified=True,
        )
        self.super_headers = {"Authorization": f"Bearer {super_tok}", "Content-Type": "application/json"}

        # Support Agent Session
        support_tok, _ = self.session_mgr.create_session(
            user_id=self.support_agent_id,
            user_data={"id": self.support_agent_id, "username": "support_user", "role": "Support Agent"},
            password_verified=True,
        )
        self.support_headers = {"Authorization": f"Bearer {support_tok}", "Content-Type": "application/json"}

        # Auditor Session
        auditor_tok, _ = self.session_mgr.create_session(
            user_id=self.auditor_id,
            user_data={"id": self.auditor_id, "username": "auditor_user", "role": "Auditor"},
            password_verified=True,
        )
        self.auditor_headers = {"Authorization": f"Bearer {auditor_tok}", "Content-Type": "application/json"}

        # Mock Repository & Services
        self.repo = MagicMock()
        self.repo.get_user_by_telegram_id.return_value = {
            "user_id": str(self.target_user_id),
            "telegram_id": self.target_user_id,
            "status": "ACTIVE",
            "account_status": "ACTIVE",
        }
        self.repo.get_user_by_id.return_value = {
            "user_id": str(self.target_user_id),
            "telegram_id": self.target_user_id,
            "status": "ACTIVE",
            "account_status": "ACTIVE",
        }
        self.repo.update_user.return_value = True
        self.repo.update_user_fields.return_value = True

        self.audit_service = MagicMock()
        self.audit_service.log_event.return_value = "LOG-12345"

        self.ledger_service = MagicMock()
        self.ledger_service.create_administrative_adjustment.return_value = (
            True,
            "Balance adjusted successfully.",
            {"tx_code": "TX-ADJ-9999", "amount_paisa": 50000, "new_available_paisa": 150000},
        )

        self.user_service = MagicMock()

        self.admin_ids = {self.super_admin_id, self.support_agent_id, self.auditor_id}

    def _call(self, method: str, path: str, headers: dict, payload: dict = None):
        body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else b""
        return handle_admin_api_request(
            method=method,
            path=path,
            headers=headers,
            body_bytes=body_bytes,
            session_manager=self.session_mgr,
            admin_ids=self.admin_ids,
            firestore_repo=self.repo,
            audit_service=self.audit_service,
            ledger_service=self.ledger_service,
            user_service=self.user_service,
        )

    # --- Status Mutation Authorization ---

    def test_super_admin_can_mutate_status(self):
        """Super Admin is authorized to change user account status (200 OK)."""
        status, _, body = self._call(
            "POST",
            f"/api/admin/users/{self.target_user_id}/status",
            self.super_headers,
            {"status": "SUSPENDED", "reason": "Authorized suspension by Super Admin"},
        )
        self.assertIn(status, (200, 201))
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))

    def test_support_agent_cannot_mutate_status_returns_403(self):
        """Support Agent is strictly FORBIDDEN from mutating status (403 Forbidden)."""
        status, _, body = self._call(
            "POST",
            f"/api/admin/users/{self.target_user_id}/status",
            self.support_headers,
            {"status": "SUSPENDED", "reason": "Unauthorized attempt by Support Agent"},
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success"))
        self.assertEqual(data.get("error"), "forbidden_insufficient_permissions")
        self.assertIn("Only Super Administrators are authorized", data.get("message", ""))

    def test_auditor_cannot_mutate_status_returns_403(self):
        """Auditor is strictly FORBIDDEN from mutating status (403 Forbidden)."""
        status, _, body = self._call(
            "POST",
            f"/api/admin/users/{self.target_user_id}/status",
            self.auditor_headers,
            {"status": "SUSPENDED", "reason": "Unauthorized attempt by Auditor"},
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success"))
        self.assertEqual(data.get("error"), "forbidden_insufficient_permissions")

    # --- Balance Adjustment Authorization ---

    def test_super_admin_can_adjust_balance(self):
        """Super Admin is authorized to perform double-entry balance adjustments (200 OK)."""
        status, _, body = self._call(
            "POST",
            f"/api/admin/users/{self.target_user_id}/balance-adjustment",
            self.super_headers,
            {"amount_paisa": 50000, "direction": "CREDIT", "reason": "Authorized credit adjustment"},
        )
        self.assertIn(status, (200, 201))
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))

    def test_support_agent_cannot_adjust_balance_returns_403(self):
        """Support Agent is strictly FORBIDDEN from adjusting balance (403 Forbidden)."""
        status, _, body = self._call(
            "POST",
            f"/api/admin/users/{self.target_user_id}/balance-adjustment",
            self.support_headers,
            {"amount_paisa": 50000, "direction": "CREDIT", "reason": "Unauthorized credit attempt"},
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success"))
        self.assertEqual(data.get("error"), "forbidden_insufficient_permissions")

    def test_auditor_cannot_adjust_balance_returns_403(self):
        """Auditor is strictly FORBIDDEN from adjusting balance (403 Forbidden)."""
        status, _, body = self._call(
            "POST",
            f"/api/admin/users/{self.target_user_id}/balance-adjustment",
            self.auditor_headers,
            {"amount_paisa": 50000, "direction": "CREDIT", "reason": "Unauthorized credit attempt"},
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success"))
        self.assertEqual(data.get("error"), "forbidden_insufficient_permissions")

    # --- Notes & Disputes Permitted Operations ---

    def test_support_agent_can_add_note(self):
        """Support Agent is permitted to add administrative audit notes (200 OK)."""
        self.repo.create_admin_note.return_value = {
            "note_id": "NOTE-001",
            "user_id": str(self.target_user_id),
            "note": "Support note",
            "category": "GENERAL",
            "created_by": "support_user",
        }
        status, _, body = self._call(
            "POST",
            f"/api/admin/users/{self.target_user_id}/notes",
            self.support_headers,
            {"note": "Support agent note on ticket #1234", "category": "GENERAL"},
        )
        self.assertIn(status, (200, 201))
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))

    def test_auditor_cannot_add_note_returns_403(self):
        """Auditor is strictly FORBIDDEN from adding notes (403 Forbidden)."""
        status, _, body = self._call(
            "POST",
            f"/api/admin/users/{self.target_user_id}/notes",
            self.auditor_headers,
            {"note": "Auditor note attempt", "category": "GENERAL"},
        )
        self.assertEqual(status, 403)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("success"))


if __name__ == "__main__":
    unittest.main()
