"""
PlayOrderBot — AdminRoleService (RBAC & Admin Management Service).

Provides authoritative administration of privileged admin accounts,
enforcing self-demotion prevention, last Super Admin protection, and institutional audit trail.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Set, Tuple

from app.database.daos.admin_dao import AdminDAO

logger = logging.getLogger("PlayOrderBot.Services.AdminRole")

VALID_ROLES = {
    "super_admin": {
        "id": "super_admin",
        "name": "Super Admin",
        "scope": "Full System Access (Settings, Payment Methods, Broadcast, Balance Adjustments, User Mutations, RBAC Management)",
        "level": 100,
    },
    "support_agent": {
        "id": "support_agent",
        "name": "Support Agent",
        "scope": "Orders, Disputes, Notes, and User Profiles (Read/Write)",
        "level": 50,
    },
    "auditor": {
        "id": "auditor",
        "name": "Auditor / Compliance",
        "scope": "Read-Only Access to Audit Trail, Ledger, Reports, and System Settings",
        "level": 10,
    },
}


class AdminRoleService:
    """
    Domain service for Role-Based Access Control and Admin Account Management.
    """

    def __init__(
        self,
        dao: Optional[AdminDAO] = None,
        firestore_repo: Optional[Any] = None,
        audit_service: Optional[Any] = None,
        admin_ids: Optional[Set[int]] = None,
    ) -> None:
        self.repo = firestore_repo
        self.dao = dao or (
            getattr(firestore_repo, "admin_dao", None)
            if firestore_repo is not None
            else AdminDAO()
        )
        self.audit_service = audit_service
        self.admin_ids = admin_ids or set()
        self._ensure_initial_super_admins()

    def _ensure_initial_super_admins(self) -> None:
        """Auto-seeds initial Super Admin accounts from configuration if empty."""
        existing = self.dao.list_all()
        if not existing:
            seed_ids = list(self.admin_ids) if self.admin_ids else [1815918735]
            for aid in seed_ids:
                self.dao.set(aid, {
                    "telegram_id": int(aid),
                    "name": f"Admin {aid}" if aid != 1815918735 else "Owner (Primary Super Admin)",
                    "role": "super_admin",
                    "status": "active",
                    "created_by": "system_bootstrap",
                })

    def count_active_super_admins(self) -> int:
        """Returns the number of active Super Admin accounts."""
        admins = self.dao.list_all()
        count = 0
        for a in admins:
            if a.get("role") == "super_admin" and a.get("status") == "active":
                count += 1
        return count

    def get_defined_roles(self) -> List[Dict[str, Any]]:
        """Returns defined system roles and metadata."""
        return list(VALID_ROLES.values())

    def list_admins(self) -> List[Dict[str, Any]]:
        """Lists all admin accounts."""
        return self.dao.list_all()

    def get_admin(self, telegram_id: int) -> Optional[Dict[str, Any]]:
        """Gets admin account details by numeric Telegram ID."""
        return self.dao.get(int(telegram_id))

    def create_admin(
        self,
        telegram_id: int,
        name: str,
        role: str,
        actor_id: str,
        reason: str = "",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Creates a new admin account with audit trail."""
        tid = int(telegram_id)
        if tid <= 0:
            return False, "Valid positive Telegram User ID is required.", None

        c_name = str(name or "").strip()
        if len(c_name) < 2:
            return False, "Admin name must be at least 2 characters.", None

        c_role = str(role or "support_agent").strip().lower()
        if c_role not in VALID_ROLES:
            return False, f"Invalid role '{c_role}'. Allowed: {', '.join(VALID_ROLES.keys())}.", None

        existing = self.dao.get(tid)
        if existing:
            return False, f"Admin account with Telegram ID {tid} already exists.", None

        doc_data = {
            "telegram_id": tid,
            "name": c_name,
            "role": c_role,
            "status": "active",
            "created_by": actor_id,
        }
        created = self.dao.set(tid, doc_data)

        self._record_audit(
            actor_id=actor_id,
            action="ADMIN_CREATED",
            target=str(tid),
            details={
                "telegram_id": tid,
                "name": c_name,
                "role": c_role,
                "reason": reason or "New administrator account created",
            },
        )
        return True, "", created

    def update_admin(
        self,
        telegram_id: int,
        payload: Dict[str, Any],
        actor_id: str,
        actor_telegram_id: int,
        reason: str = "",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Updates role or status with self-demotion and last Super Admin safeguards."""
        tid = int(telegram_id)
        existing = self.dao.get(tid)
        if not existing:
            return False, f"Admin account with Telegram ID {tid} not found.", None

        updated_fields: Dict[str, Any] = {}

        # 1. Name update
        if "name" in payload:
            n = str(payload["name"]).strip()
            if len(n) < 2:
                return False, "Admin name must be at least 2 characters.", None
            updated_fields["name"] = n

        # 2. Role update
        new_role = payload.get("role")
        if new_role is not None:
            c_role = str(new_role).strip().lower()
            if c_role not in VALID_ROLES:
                return False, f"Invalid role '{c_role}'. Allowed: {', '.join(VALID_ROLES.keys())}.", None

            if c_role != existing.get("role"):
                # Self-demotion check
                if actor_telegram_id == tid and existing.get("role") == "super_admin" and c_role != "super_admin":
                    return False, "Administrators cannot demote their own account from Super Admin.", None

                # Last Super Admin check
                if existing.get("role") == "super_admin" and c_role != "super_admin":
                    if self.count_active_super_admins() <= 1:
                        return False, "Cannot demote the last active Super Administrator.", None

                updated_fields["role"] = c_role

        # 3. Status update
        new_status = payload.get("status")
        if new_status is not None:
            c_status = str(new_status).strip().lower()
            if c_status not in ("active", "inactive"):
                return False, "Status must be either 'active' or 'inactive'.", None

            if c_status != existing.get("status"):
                # Self-deactivation check
                if actor_telegram_id == tid and c_status == "inactive":
                    return False, "Administrators cannot deactivate their own account.", None

                # Last Super Admin check
                if existing.get("role") == "super_admin" and c_status == "inactive":
                    if self.count_active_super_admins() <= 1:
                        return False, "Cannot deactivate the last active Super Administrator.", None

                updated_fields["status"] = c_status

        if not updated_fields:
            return True, "", existing

        merged = dict(existing)
        merged.update(updated_fields)
        saved = self.dao.set(tid, merged)

        action_type = "ADMIN_ROLE_UPDATED" if "role" in updated_fields else "ADMIN_STATUS_UPDATED"
        self._record_audit(
            actor_id=actor_id,
            action=action_type,
            target=str(tid),
            details={
                "previous_value": existing,
                "updated_fields": updated_fields,
                "reason": reason or "Updated administrator account",
            },
        )
        return True, "", saved

    def delete_admin(
        self,
        telegram_id: int,
        actor_id: str,
        actor_telegram_id: int,
        reason: str = "",
    ) -> Tuple[bool, str]:
        """Deletes an admin account with self-deletion and last Super Admin safeguards."""
        tid = int(telegram_id)
        existing = self.dao.get(tid)
        if not existing:
            return False, f"Admin account with Telegram ID {tid} not found."

        # Self-deletion prevention
        if actor_telegram_id == tid:
            return False, "Administrators cannot delete their own account."

        # Last Super Admin protection
        if existing.get("role") == "super_admin" and existing.get("status") == "active":
            if self.count_active_super_admins() <= 1:
                return False, "Cannot delete the last active Super Administrator."

        deleted = self.dao.delete(tid)
        if deleted:
            self._record_audit(
                actor_id=actor_id,
                action="ADMIN_DELETED",
                target=str(tid),
                details={"deleted_account": existing, "reason": reason or "Deleted administrator account"},
            )
            return True, ""
        return False, f"Failed to delete admin account {tid}."

    def _record_audit(self, actor_id: str, action: str, target: str, details: Dict[str, Any]) -> None:
        if not self.audit_service:
            return
        try:
            if hasattr(self.audit_service, "log_event"):
                self.audit_service.log_event(
                    event_type=action,
                    actor_id=actor_id,
                    target_type="admin_account",
                    target_id=target,
                    details=details,
                    category="SYSTEM_AND_CONFIGURATION",
                )
            elif hasattr(self.audit_service, "log"):
                numeric_tid = int(actor_id.replace("telegram:", "")) if str(actor_id).startswith("telegram:") and str(actor_id)[9:].isdigit() else 0
                self.audit_service.log(
                    actor_telegram_id=numeric_tid,
                    actor_id=str(actor_id),
                    action=action,
                    category="SYSTEM_AND_CONFIGURATION",
                    entity_type="admin_account",
                    entity_id=target,
                    details=details,
                )
        except Exception as exc:
            logger.warning("Admin audit logging error: %s", exc)
