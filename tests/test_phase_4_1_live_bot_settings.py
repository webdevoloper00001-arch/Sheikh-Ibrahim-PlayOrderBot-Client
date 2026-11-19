"""
Phase 4.1 — Live Bot Settings Comprehensive Test Suite.

Verifies:
1. SettingsDAO: storage, version tracking, fallback mock behavior.
2. SettingsService: schema validation, types, boundaries, read-only protection.
3. Server-side RBAC: Super Admin vs Support Agent vs Auditor.
4. Admin API endpoints: GET /api/admin/settings, POST /api/admin/settings,
   GET/PATCH /api/admin/settings/{key}, GET /api/admin/settings/history.
5. Atomic batch updates: zero mutation on partial failure.
6. Institutional Audit Logging: SETTINGS_UPDATED events with old/new values and reason.
7. Runtime dynamic refresh: instant propagation into SettingsService and FirestoreRepository.
8. Zero financial side effects: zero ledger entries, balance preservation.
9. Secret protection: credentials and secrets never exposed or editable.
10. Fixed business rules: 60-day eligibility, USD 0.20 threshold, BDT integer paisa immutable.
"""

from __future__ import annotations

import json
import time
import unittest
from typing import Any, Dict, Optional

from app.database.daos.settings_dao import SettingsDAO
from app.database.firestore_repo import FirestoreRepository
from app.services.settings_service import SettingsService, SETTING_DEFINITIONS
from app.services.audit_service import AuditService
from app.common.audit_events import AuditEventType, AuditEventCategory
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager, NonceRegistry


class Phase41LiveBotSettingsTestCase(unittest.TestCase):
    """Authoritative test suite for Phase 4.1 Live Bot Settings."""

    def setUp(self) -> None:
        self.mock_storage: Dict[str, Any] = {
            "settings": {},
            "audit_logs": {},
            "ledger_transactions": {},
            "balances": {},
            "users": {},
            "admin_users": {},
        }
        self.repo = FirestoreRepository(use_mock=True)
        self.repo._mock_data = self.mock_storage

        self.audit_service = AuditService(firestore_repo=self.repo)
        self.settings_service = SettingsService(firestore_repo=self.repo)

        self.session_manager = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_registry = NonceRegistry()

        # Admin IDs
        self.super_admin_id = 999901
        self.support_agent_id = 999902
        self.auditor_id = 999903
        self.all_admin_ids = {self.super_admin_id, self.support_agent_id, self.auditor_id}

        # Create active sessions
        self.super_token = self._create_session(self.super_admin_id, "super_admin")
        self.support_token = self._create_session(self.support_agent_id, "support_agent")
        self.auditor_token = self._create_session(self.auditor_id, "auditor")

    def _create_session(self, user_id: int, role: str) -> str:
        token, _ = self.session_manager.create_session(
            user_id=user_id,
            user_data={"user_id": user_id, "username": f"admin_{user_id}", "role": role},
            password_verified=True,
        )
        return token

    def _call_api(
        self,
        method: str,
        path: str,
        token: Optional[str] = None,
        body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, Dict[str, str], Dict[str, Any]]:
        req_headers = {"Content-Type": "application/json"}
        if token:
            req_headers["Authorization"] = f"Bearer {token}"
            # Supply matching CSRF token for state-changing requests
            sess = self.session_manager.validate_session(token)
            if sess:
                req_headers["X-CSRF-Token"] = sess.csrf_token
        if headers:
            req_headers.update(headers)

        body_bytes = json.dumps(body).encode("utf-8") if body is not None else b""
        status, resp_headers, resp_bytes = handle_admin_api_request(
            method=method,
            path=path,
            headers=req_headers,
            body_bytes=body_bytes,
            session_manager=self.session_manager,
            nonce_registry=self.nonce_registry,
            admin_ids=self.all_admin_ids,
            firestore_repo=self.repo,
            audit_service=self.audit_service,
            settings_service=self.settings_service,
        )
        try:
            parsed = json.loads(resp_bytes.decode("utf-8")) if resp_bytes else {}
        except Exception:
            parsed = {"raw": resp_bytes.decode("utf-8", errors="ignore")}
        return status, resp_headers, parsed

    # -------------------------------------------------------------------------
    # 1. SETTINGS DAO TESTS
    # -------------------------------------------------------------------------

    def test_01_settings_dao_crud_and_versioning(self) -> None:
        """SettingsDAO performs CRUD, version increment, and metadata storage."""
        dao = SettingsDAO(mock_storage=self.mock_storage["settings"])

        # Initial write
        p1 = dao.set("test_key", "val_1", updated_by="admin_1", reason="Initial")
        self.assertEqual(p1["value"], "val_1")
        self.assertEqual(p1["version"], 1)
        self.assertEqual(p1["updated_by"], "admin_1")

        # Second write increments version
        p2 = dao.set("test_key", "val_2", updated_by="admin_2", reason="Update")
        self.assertEqual(p2["value"], "val_2")
        self.assertEqual(p2["version"], 2)
        self.assertEqual(p2["updated_by"], "admin_2")

        # Read back
        doc = dao.get("test_key")
        self.assertIsNotNone(doc)
        self.assertEqual(doc["value"], "val_2")
        self.assertEqual(doc["version"], 2)

        # Get value helper
        self.assertEqual(dao.get_value("test_key"), "val_2")
        self.assertEqual(dao.get_value("missing_key", "default_val"), "default_val")

    # -------------------------------------------------------------------------
    # 2. SETTINGS SERVICE VALIDATION TESTS
    # -------------------------------------------------------------------------

    def test_02_schema_validation_types_and_bounds(self) -> None:
        """SettingsService validates types and enforces min/max boundaries."""
        svc = self.settings_service

        # Boolean validation
        ok, err, norm = svc.validate_setting("maintenance_mode", True)
        self.assertTrue(ok)
        self.assertEqual(norm, "true")

        ok, err, norm = svc.validate_setting("maintenance_mode", "false")
        self.assertTrue(ok)
        self.assertEqual(norm, "false")

        ok, err, norm = svc.validate_setting("maintenance_mode", "invalid_bool")
        self.assertFalse(ok)
        self.assertIn("boolean", err)

        # Integer limits validation
        ok, err, norm = svc.validate_setting("min_payout_bdt_paisa", 35000)
        self.assertTrue(ok)
        self.assertEqual(norm, "35000")

        # Below minimum bound
        ok, err, norm = svc.validate_setting("min_payout_bdt_paisa", 500)
        self.assertFalse(ok)
        self.assertIn("below the allowed minimum", err)

        # Above maximum bound
        ok, err, norm = svc.validate_setting("min_payout_bdt_paisa", 99999999)
        self.assertFalse(ok)
        self.assertIn("exceeds the allowed maximum", err)

        # Float rate validation
        ok, err, norm = svc.validate_setting("binance_usdt_bdt_rate", 135.5)
        self.assertTrue(ok)
        self.assertEqual(norm, "135.5")

        ok, err, norm = svc.validate_setting("binance_usdt_bdt_rate", -10)
        self.assertFalse(ok)
        self.assertIn("below the allowed minimum", err)

    def test_03_rejection_of_unknown_and_read_only_settings(self) -> None:
        """Fixed business rules and arbitrary keys cannot be modified."""
        svc = self.settings_service

        # Unknown setting key
        ok, err, _ = svc.validate_setting("arbitrary_unknown_key", "123")
        self.assertFalse(ok)
        self.assertIn("Unknown or unsupported", err)

        # Read-only fixed business rules
        ok, err, _ = svc.validate_setting("gpc_coupon_threshold_usd", "0.50")
        self.assertFalse(ok)
        self.assertIn("fixed business rule", err)

        ok, err, _ = svc.validate_setting("order_eligibility_days", "90")
        self.assertFalse(ok)
        self.assertIn("fixed business rule", err)

        ok, err, _ = svc.validate_setting("currency_code", "USD")
        self.assertFalse(ok)
        self.assertIn("fixed business rule", err)

    # -------------------------------------------------------------------------
    # 3. RBAC API ENDPOINT PERMISSION TESTS
    # -------------------------------------------------------------------------

    def test_04_unauthorized_requests_return_401(self) -> None:
        """Requests without valid admin authentication are rejected with 401."""
        status, _, body = self._call_api("GET", "/api/admin/settings")
        self.assertEqual(status, 401)
        self.assertFalse(body.get("success", True))

    def test_05_authorized_reads_allowed_for_all_roles(self) -> None:
        """Super Admin, Support Agent, and Auditor can all read settings."""
        # Super Admin
        status, _, body = self._call_api("GET", "/api/admin/settings", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertTrue(body.get("success"))
        self.assertTrue(body.get("can_edit"))
        self.assertIsInstance(body.get("settings"), list)

        # Support Agent
        status, _, body = self._call_api("GET", "/api/admin/settings", token=self.support_token)
        self.assertEqual(status, 200)
        self.assertTrue(body.get("success"))
        self.assertFalse(body.get("can_edit"))

        # Auditor
        status, _, body = self._call_api("GET", "/api/admin/settings", token=self.auditor_token)
        self.assertEqual(status, 200)
        self.assertTrue(body.get("success"))
        self.assertFalse(body.get("can_edit"))

    def test_06_mutation_strictly_rejected_for_non_super_admins(self) -> None:
        """Support Agent and Auditor are strictly forbidden (403) from mutating settings."""
        payload = {"key": "maintenance_mode", "value": "true"}

        # Support Agent POST -> 403
        status, _, body = self._call_api("POST", "/api/admin/settings", token=self.support_token, body=payload)
        self.assertEqual(status, 403)
        self.assertEqual(body.get("error"), "forbidden_insufficient_permissions")

        # Auditor POST -> 403
        status, _, body = self._call_api("POST", "/api/admin/settings", token=self.auditor_token, body=payload)
        self.assertEqual(status, 403)
        self.assertEqual(body.get("error"), "forbidden_insufficient_permissions")

        # Support Agent PATCH -> 403
        status, _, body = self._call_api("PATCH", "/api/admin/settings/maintenance_mode", token=self.support_token, body={"value": "true"})
        self.assertEqual(status, 403)

        # Auditor PATCH -> 403
        status, _, body = self._call_api("PATCH", "/api/admin/settings/maintenance_mode", token=self.auditor_token, body={"value": "true"})
        self.assertEqual(status, 403)

    # -------------------------------------------------------------------------
    # 4. SUPER ADMIN MUTATIONS & DYNAMIC PROPAGATION
    # -------------------------------------------------------------------------

    def test_07_super_admin_single_setting_update_and_live_propagation(self) -> None:
        """Super Admin can update settings with instant live runtime propagation."""
        # 1. Update maintenance mode to true
        status, _, body = self._call_api(
            "POST",
            "/api/admin/settings",
            token=self.super_token,
            body={"key": "maintenance_mode", "value": True, "reason": "System scheduled maintenance"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body.get("success"))
        self.assertEqual(body["setting"]["value"], "true")

        # Verify live runtime reflection
        self.assertTrue(self.settings_service.is_maintenance_mode())
        self.assertFalse(self.settings_service.is_order_submission_enabled())
        self.assertFalse(self.settings_service.is_withdrawals_enabled())
        self.assertEqual(self.repo.get_setting("maintenance_mode"), "true")

        # 2. Update minimum payout
        status, _, body = self._call_api(
            "PATCH",
            "/api/admin/settings/min_payout_bdt_paisa",
            token=self.super_token,
            body={"value": "45000", "reason": "Adjust minimum payout policy"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.settings_service.get_int("min_payout_bdt_paisa"), 45000)
        self.assertEqual(self.repo.get_setting("min_payout_bdt_paisa"), "45000")

    def test_08_super_admin_batch_update_atomicity(self) -> None:
        """Batch update succeeds atomically when all settings are valid, but rolls back if any fails."""
        # Successful batch
        status, _, body = self._call_api(
            "POST",
            "/api/admin/settings",
            token=self.super_token,
            body={
                "settings": {
                    "default_reward_bdt_paisa": "7500",
                    "profile_rate_gpc_bdt": "90",
                    "binance_usdt_bdt_rate": "132.5",
                },
                "reason": "Promotional rate adjustment",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(body.get("success"))
        self.assertEqual(self.settings_service.get_int("default_reward_bdt_paisa"), 7500)
        self.assertEqual(self.settings_service.get_int("profile_rate_gpc_bdt"), 90)
        self.assertEqual(self.settings_service.get_float("binance_usdt_bdt_rate"), 132.5)

        # Partially invalid batch (one invalid setting)
        initial_reward = self.settings_service.get_int("default_reward_bdt_paisa")
        status, _, body = self._call_api(
            "POST",
            "/api/admin/settings",
            token=self.super_token,
            body={
                "settings": {
                    "default_reward_bdt_paisa": "8000",
                    "min_payout_bdt_paisa": "-500",  # INVALID negative paisa
                },
                "reason": "Atomic rollback test",
            },
        )
        self.assertEqual(status, 400)
        self.assertFalse(body.get("success", False))
        # Atomicity check: default_reward_bdt_paisa was NOT mutated to 8000
        self.assertEqual(self.settings_service.get_int("default_reward_bdt_paisa"), initial_reward)

    def test_09_super_admin_mutation_validations(self) -> None:
        """Super Admin mutations validate bounds and reject read-only rules."""
        # Attempt to modify read-only GPC threshold
        status, _, body = self._call_api(
            "POST",
            "/api/admin/settings",
            token=self.super_token,
            body={"key": "gpc_coupon_threshold_usd", "value": "0.50"},
        )
        self.assertEqual(status, 400)
        self.assertIn("fixed business rule", body.get("message", ""))

        # Attempt to modify unknown key
        status, _, body = self._call_api(
            "POST",
            "/api/admin/settings",
            token=self.super_token,
            body={"key": "totally_unknown_key", "value": "bar"},
        )
        self.assertEqual(status, 400)
        self.assertIn("Unknown or unsupported", body.get("message", ""))

        # Missing value
        status, _, body = self._call_api(
            "POST",
            "/api/admin/settings",
            token=self.super_token,
            body={"key": "maintenance_mode"},
        )
        self.assertEqual(status, 400)

    # -------------------------------------------------------------------------
    # 5. AUDIT TRAIL LOGGING INTEGRATION
    # -------------------------------------------------------------------------

    def test_10_audit_logging_and_history_endpoint(self) -> None:
        """Settings changes create SETTINGS_UPDATED audit events viewable via history endpoint."""
        # Super Admin updates a setting
        status, _, _ = self._call_api(
            "POST",
            "/api/admin/settings",
            token=self.super_token,
            body={"key": "default_reward_bdt_paisa", "value": "6500", "reason": "Campaign reward bump"},
        )
        self.assertEqual(status, 200)

        # Query history endpoint
        status, _, body = self._call_api("GET", "/api/admin/settings/history", token=self.super_token)
        self.assertEqual(status, 200)
        self.assertTrue(body.get("success"))
        history = body.get("history", [])
        self.assertGreaterEqual(len(history), 1)

        latest_log = history[-1]
        self.assertEqual(latest_log.get("action"), AuditEventType.SETTINGS_UPDATED)
        self.assertEqual(latest_log.get("category"), AuditEventCategory.SYSTEM_AND_CONFIGURATION)

        details = latest_log.get("raw_details") or latest_log.get("details") or {}
        if isinstance(details, str):
            details = json.loads(details)
        self.assertEqual(details.get("setting_key"), "default_reward_bdt_paisa")
        self.assertEqual(str(details.get("new_value")), "6500")
        self.assertEqual(details.get("reason"), "Campaign reward bump")

    # -------------------------------------------------------------------------
    # 6. ZERO FINANCIAL MUTATION INVARIANT
    # -------------------------------------------------------------------------

    def test_11_settings_mutations_produce_zero_financial_side_effects(self) -> None:
        """Updating settings produces zero ledger records and zero balance modifications."""
        initial_tx_count = len(self.mock_storage["ledger_transactions"])
        initial_balance_count = len(self.mock_storage["balances"])

        status, _, _ = self._call_api(
            "POST",
            "/api/admin/settings",
            token=self.super_token,
            body={"key": "min_payout_bdt_paisa", "value": "50000", "reason": "Security threshold update"},
        )
        self.assertEqual(status, 200)

        # Invariant: Ledger transactions count unchanged
        self.assertEqual(len(self.mock_storage["ledger_transactions"]), initial_tx_count)
        # Invariant: Balances count unchanged
        self.assertEqual(len(self.mock_storage["balances"]), initial_balance_count)

    # -------------------------------------------------------------------------
    # 7. SECRET AND SENSITIVE DATA PROTECTION
    # -------------------------------------------------------------------------

    def test_12_secrets_never_present_in_settings_catalog(self) -> None:
        """Secrets (bot tokens, passwords, service account keys) are never exposed in settings catalog."""
        status, _, body = self._call_api("GET", "/api/admin/settings", token=self.super_token)
        self.assertEqual(status, 200)
        settings_list = body.get("settings", [])

        exposed_keys = {s["key"] for s in settings_list}
        self.assertNotIn("bot_token", exposed_keys)
        self.assertNotIn("TELEGRAM_BOT_TOKEN", exposed_keys)
        self.assertNotIn("google_service_account_info", exposed_keys)
        self.assertNotIn("password_hash", exposed_keys)
        self.assertNotIn("session_secret", exposed_keys)


if __name__ == "__main__":
    unittest.main()
