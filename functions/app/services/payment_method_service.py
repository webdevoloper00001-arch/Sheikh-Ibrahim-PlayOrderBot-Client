"""
PlayOrderBot — PaymentMethodService.

Provides business logic, validation, audit integration, and management
for global system payment methods in the Admin Control Center.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from app.database.daos.payment_method_dao import PaymentMethodDAO

logger = logging.getLogger("PlayOrderBot.Services.PaymentMethod")

ALLOWED_TYPES = ("MANUAL", "AUTOMATED")
ALLOWED_STATUSES = ("active", "disabled", "maintenance")


class PaymentMethodService:
    """
    Domain service for global payment method configurations.
    Enforces validation, RBAC-appropriate status transitions, and audit trails.
    """

    def __init__(
        self,
        dao: Optional[PaymentMethodDAO] = None,
        audit_service: Optional[Any] = None,
        firestore_repo: Optional[Any] = None,
    ) -> None:
        self.dao = dao or (
            getattr(firestore_repo, "payment_method_dao", None)
            if firestore_repo is not None
            else PaymentMethodDAO()
        )
        self.audit_service = audit_service
        self.firestore_repo = firestore_repo

    def list_methods(self, active_only: bool = False) -> List[Dict[str, Any]]:
        """Lists all system payment methods, optionally filtering for active only."""
        all_methods = self.dao.list_all()
        if active_only:
            return [m for m in all_methods if m.get("status") == "active"]
        return all_methods

    def initialize_default_methods(
        self,
        actor_id: str,
        reason: str = "Initial system setup of default BD payout rails",
    ) -> List[Dict[str, Any]]:
        """
        Explicitly seeds initial system payment methods if empty.
        Records an audit log entry for the initialization.
        """
        seeded = self.dao.seed_initial_defaults()
        self._record_audit(
            actor_id=actor_id,
            action="PAYMENT_METHODS_INITIALIZED",
            target="system_payment_methods",
            details={
                "seeded_count": len(seeded),
                "reason": reason,
            },
        )
        return seeded

    def get_method(self, method_id: str) -> Optional[Dict[str, Any]]:
        """Gets a single payment method by ID."""
        return self.dao.get(str(method_id))

    def validate_payload(self, payload: Dict[str, Any], is_update: bool = False) -> Tuple[bool, str, Dict[str, Any]]:
        """Validates payment method input attributes."""
        cleaned: Dict[str, Any] = {}

        if not is_update or "name" in payload:
            name = str(payload.get("name") or "").strip()
            if len(name) < 2:
                return False, "Name must be at least 2 characters.", {}
            cleaned["name"] = name

        if not is_update or "type" in payload:
            ptype = str(payload.get("type") or "MANUAL").strip().upper()
            if ptype not in ALLOWED_TYPES:
                return False, f"Invalid type '{ptype}'. Allowed: {', '.join(ALLOWED_TYPES)}.", {}
            cleaned["type"] = ptype

        if not is_update or "status" in payload:
            status = str(payload.get("status") or "active").strip().lower()
            if status not in ALLOWED_STATUSES:
                return False, f"Invalid status '{status}'. Allowed: {', '.join(ALLOWED_STATUSES)}.", {}
            cleaned["status"] = status

        if "instructions" in payload:
            cleaned["instructions"] = str(payload.get("instructions") or "").strip()

        if not is_update or "fee_pct" in payload:
            try:
                fee = float(payload.get("fee_pct", 0.0))
                if fee < 0.0 or fee > 100.0:
                    return False, "fee_pct must be between 0.0 and 100.0.", {}
                cleaned["fee_pct"] = round(fee, 2)
            except (ValueError, TypeError):
                return False, "fee_pct must be a valid number.", {}

        min_paisa = payload.get("min_amount_paisa")
        if min_paisa is not None:
            try:
                min_val = int(min_paisa)
                if min_val < 0:
                    return False, "min_amount_paisa cannot be negative.", {}
                cleaned["min_amount_paisa"] = min_val
            except (ValueError, TypeError):
                return False, "min_amount_paisa must be an integer.", {}

        max_paisa = payload.get("max_amount_paisa")
        if max_paisa is not None:
            try:
                max_val = int(max_paisa)
                if max_val < 0:
                    return False, "max_amount_paisa cannot be negative.", {}
                cleaned["max_amount_paisa"] = max_val
            except (ValueError, TypeError):
                return False, "max_amount_paisa must be an integer.", {}

        if "min_amount_paisa" in cleaned and "max_amount_paisa" in cleaned:
            if cleaned["min_amount_paisa"] > cleaned["max_amount_paisa"]:
                return False, "min_amount_paisa cannot exceed max_amount_paisa.", {}

        if "display_order" in payload:
            try:
                cleaned["display_order"] = int(payload["display_order"])
            except (ValueError, TypeError):
                cleaned["display_order"] = 99

        return True, "", cleaned

    def create_method(
        self,
        method_id: str,
        payload: Dict[str, Any],
        actor_id: str,
        reason: str = "",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Creates a new payment method with audit logging."""
        mid = str(method_id).strip().lower().replace(" ", "_")
        if not mid or len(mid) < 2:
            return False, "Payment method ID must be at least 2 characters.", None

        existing = self.dao.get(mid)
        if existing:
            return False, f"Payment method '{mid}' already exists.", None

        valid, err_msg, cleaned = self.validate_payload(payload, is_update=False)
        if not valid:
            return False, err_msg, None

        cleaned["id"] = mid
        created = self.dao.set(mid, cleaned)

        # Audit Trail
        self._record_audit(
            actor_id=actor_id,
            action="PAYMENT_METHOD_CREATED",
            target=mid,
            details={"new_value": created, "reason": reason or "Created new payment method"},
        )
        return True, "", created

    def update_method(
        self,
        method_id: str,
        payload: Dict[str, Any],
        actor_id: str,
        reason: str = "",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Updates an existing payment method with audit logging."""
        mid = str(method_id).strip()
        existing = self.dao.get(mid)
        if not existing:
            return False, f"Payment method '{mid}' not found.", None

        valid, err_msg, cleaned = self.validate_payload(payload, is_update=True)
        if not valid:
            return False, err_msg, None

        updated_data = dict(existing)
        updated_data.update(cleaned)
        saved = self.dao.set(mid, updated_data)

        # Audit Trail
        self._record_audit(
            actor_id=actor_id,
            action="PAYMENT_METHOD_UPDATED",
            target=mid,
            details={
                "previous_value": existing,
                "new_value": saved,
                "reason": reason or "Updated payment method configuration",
            },
        )
        return True, "", saved

    def delete_method(
        self,
        method_id: str,
        actor_id: str,
        reason: str = "",
    ) -> Tuple[bool, str]:
        """Deletes or archives a payment method with audit logging."""
        mid = str(method_id).strip()
        existing = self.dao.get(mid)
        if not existing:
            return False, f"Payment method '{mid}' not found."

        deleted = self.dao.delete(mid)
        if deleted:
            self._record_audit(
                actor_id=actor_id,
                action="PAYMENT_METHOD_DELETED",
                target=mid,
                details={"deleted_record": existing, "reason": reason or "Deleted payment method"},
            )
            return True, ""
        return False, f"Failed to delete payment method '{mid}'."

    def _record_audit(self, actor_id: str, action: str, target: str, details: Dict[str, Any]) -> None:
        """Helper to safely record an audit log event."""
        if not self.audit_service:
            return
        try:
            if hasattr(self.audit_service, "log_event"):
                self.audit_service.log_event(
                    event_type=action,
                    actor_id=actor_id,
                    target_type="payment_method",
                    target_id=target,
                    details=details,
                    category="SYSTEM_AND_CONFIGURATION",
                )
            elif hasattr(self.audit_service, "log"):
                tid = int(actor_id.replace("telegram:", "")) if str(actor_id).startswith("telegram:") and str(actor_id)[9:].isdigit() else 0
                self.audit_service.log(
                    actor_telegram_id=tid,
                    actor_id=str(actor_id),
                    action=action,
                    category="SYSTEM_AND_CONFIGURATION",
                    entity_type="payment_method",
                    entity_id=target,
                    details=details,
                )
        except Exception as exc:
            logger.warning("Failed to record audit log for %s on %s: %s", action, target, exc)
