"""
PlayOrderBot — Authoritative Audit Event Taxonomy & Classification.

Defines standardized event categories, action constants, and canonical mapping
governing institutional audit logging across all application modules.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - Decoupled from platform-specific identifiers.
    - Reusable across microservices, serverless functions, and bot harnesses.
"""

from __future__ import annotations

from enum import Enum
from typing import Dict, List, Optional, Set


class AuditEventCategory(str, Enum):
    """Standardized top-level audit event categories."""
    AUTHENTICATION = "AUTHENTICATION"
    PASSWORD_AND_RECOVERY = "PASSWORD_AND_RECOVERY"
    USER_MANAGEMENT = "USER_MANAGEMENT"
    ORDER_MANAGEMENT = "ORDER_MANAGEMENT"
    FINANCIAL_OPERATIONS = "FINANCIAL_OPERATIONS"
    SYSTEM_AND_CONFIGURATION = "SYSTEM_AND_CONFIGURATION"
    COMMUNICATION = "COMMUNICATION"


class AuditEventType:
    """Standardized action and event type constants."""

    # 1. AUTHENTICATION
    ADMIN_LOGIN_SUCCESS = "ADMIN_LOGIN_SUCCESS"
    ADMIN_LOGIN_FAILED = "ADMIN_LOGIN_FAILED"
    ADMIN_LOGOUT = "ADMIN_LOGOUT"
    ADMIN_SESSION_EXPIRED = "ADMIN_SESSION_EXPIRED"
    ADMIN_SESSION_REVOKED = "ADMIN_SESSION_REVOKED"

    # 2. PASSWORD_AND_RECOVERY
    ADMIN_PASSWORD_INITIALIZED = "ADMIN_PASSWORD_INITIALIZED"
    ADMIN_PASSWORD_VERIFIED = "ADMIN_PASSWORD_VERIFIED"
    ADMIN_PASSWORD_CHANGED = "ADMIN_PASSWORD_CHANGED"
    ADMIN_PASSWORD_RESET = "ADMIN_PASSWORD_RESET"
    ADMIN_RECOVERY_REQUESTED = "ADMIN_RECOVERY_REQUESTED"
    ADMIN_RECOVERY_SUCCESS = "ADMIN_RECOVERY_SUCCESS"
    ADMIN_RECOVERY_FAILED = "ADMIN_RECOVERY_FAILED"
    ADMIN_PASSWORD_RECOVERED = "ADMIN_PASSWORD_RECOVERED"

    # 3. USER_MANAGEMENT
    USER_CREATED = "USER_CREATED"
    USER_UPDATED = "USER_UPDATED"
    USER_SUSPENDED = "USER_SUSPENDED"
    USER_UNSUSPENDED = "USER_UNSUSPENDED"
    USER_BLOCKED = "USER_BLOCKED"
    USER_UNBLOCKED = "USER_UNBLOCKED"
    USER_ROLE_CHANGED = "USER_ROLE_CHANGED"
    USER_STATUS_CHANGE = "USER_STATUS_CHANGE"  # Legacy alias
    USER_PROFILE_INSPECTED = "USER_PROFILE_INSPECTED"
    ADMIN_NOTE_CREATED = "ADMIN_NOTE_CREATED"

    # 4. ORDER_MANAGEMENT & DISPUTES
    ORDER_SUBMITTED = "ORDER_SUBMITTED"
    ORDER_APPROVED = "ORDER_APPROVED"
    ORDER_APPROVE = "ORDER_APPROVE"  # Legacy alias
    ORDER_REJECTED = "ORDER_REJECTED"
    ORDER_REJECT = "ORDER_REJECT"  # Legacy alias
    ORDER_EXPIRED = "ORDER_EXPIRED"
    DISPUTE_CREATED = "DISPUTE_CREATED"
    DISPUTE_STATUS_CHANGED = "DISPUTE_STATUS_CHANGED"
    DISPUTE_RESOLVED = "DISPUTE_RESOLVED"

    # 5. FINANCIAL_OPERATIONS
    BALANCE_ADJUSTED = "BALANCE_ADJUSTED"
    BALANCE_ADJUST = "BALANCE_ADJUST"  # Legacy alias
    PAYOUT_RESERVED = "PAYOUT_RESERVED"
    PAYOUT_COMPLETED = "PAYOUT_COMPLETED"
    PAYOUT_COMPLETE = "PAYOUT_COMPLETE"  # Legacy alias
    PAYOUT_REJECTED = "PAYOUT_REJECTED"
    PAYOUT_REJECT = "PAYOUT_REJECT"  # Legacy alias
    REFUND_ISSUED = "REFUND_ISSUED"
    LEDGER_REVERSAL_CREATED = "LEDGER_REVERSAL_CREATED"
    PAYMENT_ACCOUNT_REVEAL = "PAYMENT_ACCOUNT_REVEAL"

    # 6. SYSTEM_AND_CONFIGURATION
    SETTINGS_UPDATED = "SETTINGS_UPDATED"
    SETTINGS_UPDATE = "SETTINGS_UPDATE"  # Legacy alias
    PAYMENT_METHOD_UPDATED = "PAYMENT_METHOD_UPDATED"
    PAYMENT_METHOD_CONFIG_UPDATE = "PAYMENT_METHOD_CONFIG_UPDATE"  # Legacy alias
    RBAC_PERMISSION_CHANGED = "RBAC_PERMISSION_CHANGED"
    SYSTEM_CONFIGURATION_CHANGED = "SYSTEM_CONFIGURATION_CHANGED"

    # 7. COMMUNICATION
    BROADCAST_CREATED = "BROADCAST_CREATED"
    BROADCAST_SENT = "BROADCAST_SENT"
    BROADCAST_FAILED = "BROADCAST_FAILED"


# Static category mapping registry for fast, deterministic lookups
_EXPLICIT_CATEGORY_MAPPING: Dict[str, AuditEventCategory] = {
    # Authentication
    AuditEventType.ADMIN_LOGIN_SUCCESS: AuditEventCategory.AUTHENTICATION,
    AuditEventType.ADMIN_LOGIN_FAILED: AuditEventCategory.AUTHENTICATION,
    AuditEventType.ADMIN_LOGOUT: AuditEventCategory.AUTHENTICATION,
    AuditEventType.ADMIN_SESSION_EXPIRED: AuditEventCategory.AUTHENTICATION,
    AuditEventType.ADMIN_SESSION_REVOKED: AuditEventCategory.AUTHENTICATION,
    # Password & Recovery
    AuditEventType.ADMIN_PASSWORD_INITIALIZED: AuditEventCategory.PASSWORD_AND_RECOVERY,
    AuditEventType.ADMIN_PASSWORD_VERIFIED: AuditEventCategory.PASSWORD_AND_RECOVERY,
    AuditEventType.ADMIN_PASSWORD_CHANGED: AuditEventCategory.PASSWORD_AND_RECOVERY,
    AuditEventType.ADMIN_PASSWORD_RESET: AuditEventCategory.PASSWORD_AND_RECOVERY,
    AuditEventType.ADMIN_RECOVERY_REQUESTED: AuditEventCategory.PASSWORD_AND_RECOVERY,
    AuditEventType.ADMIN_RECOVERY_SUCCESS: AuditEventCategory.PASSWORD_AND_RECOVERY,
    AuditEventType.ADMIN_RECOVERY_FAILED: AuditEventCategory.PASSWORD_AND_RECOVERY,
    AuditEventType.ADMIN_PASSWORD_RECOVERED: AuditEventCategory.PASSWORD_AND_RECOVERY,
    # User Management
    AuditEventType.USER_CREATED: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.USER_UPDATED: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.USER_SUSPENDED: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.USER_UNSUSPENDED: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.USER_BLOCKED: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.USER_UNBLOCKED: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.USER_ROLE_CHANGED: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.USER_STATUS_CHANGE: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.USER_PROFILE_INSPECTED: AuditEventCategory.USER_MANAGEMENT,
    AuditEventType.ADMIN_NOTE_CREATED: AuditEventCategory.USER_MANAGEMENT,
    # Order Management & Disputes
    AuditEventType.ORDER_SUBMITTED: AuditEventCategory.ORDER_MANAGEMENT,
    AuditEventType.ORDER_APPROVED: AuditEventCategory.ORDER_MANAGEMENT,
    AuditEventType.ORDER_APPROVE: AuditEventCategory.ORDER_MANAGEMENT,
    AuditEventType.ORDER_REJECTED: AuditEventCategory.ORDER_MANAGEMENT,
    AuditEventType.ORDER_REJECT: AuditEventCategory.ORDER_MANAGEMENT,
    AuditEventType.ORDER_EXPIRED: AuditEventCategory.ORDER_MANAGEMENT,
    AuditEventType.DISPUTE_CREATED: AuditEventCategory.ORDER_MANAGEMENT,
    AuditEventType.DISPUTE_STATUS_CHANGED: AuditEventCategory.ORDER_MANAGEMENT,
    AuditEventType.DISPUTE_RESOLVED: AuditEventCategory.ORDER_MANAGEMENT,
    # Financial Operations
    AuditEventType.BALANCE_ADJUSTED: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.BALANCE_ADJUST: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.PAYOUT_RESERVED: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.PAYOUT_COMPLETED: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.PAYOUT_COMPLETE: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.PAYOUT_REJECTED: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.PAYOUT_REJECT: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.REFUND_ISSUED: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.LEDGER_REVERSAL_CREATED: AuditEventCategory.FINANCIAL_OPERATIONS,
    AuditEventType.PAYMENT_ACCOUNT_REVEAL: AuditEventCategory.FINANCIAL_OPERATIONS,
    # System & Configuration
    AuditEventType.SETTINGS_UPDATED: AuditEventCategory.SYSTEM_AND_CONFIGURATION,
    AuditEventType.SETTINGS_UPDATE: AuditEventCategory.SYSTEM_AND_CONFIGURATION,
    AuditEventType.PAYMENT_METHOD_UPDATED: AuditEventCategory.SYSTEM_AND_CONFIGURATION,
    AuditEventType.PAYMENT_METHOD_CONFIG_UPDATE: AuditEventCategory.SYSTEM_AND_CONFIGURATION,
    AuditEventType.RBAC_PERMISSION_CHANGED: AuditEventCategory.SYSTEM_AND_CONFIGURATION,
    AuditEventType.SYSTEM_CONFIGURATION_CHANGED: AuditEventCategory.SYSTEM_AND_CONFIGURATION,
    # Communication
    AuditEventType.BROADCAST_CREATED: AuditEventCategory.COMMUNICATION,
    AuditEventType.BROADCAST_SENT: AuditEventCategory.COMMUNICATION,
    AuditEventType.BROADCAST_FAILED: AuditEventCategory.COMMUNICATION,
}


def get_event_category(action: str) -> str:
    """
    Resolves an action or event type string to its canonical AuditEventCategory.
    Falls back to heuristic substring matching for custom or legacy event names.
    """
    if not action or not str(action).strip():
        return AuditEventCategory.SYSTEM_AND_CONFIGURATION.value

    act = str(action).strip().upper()
    if act in _EXPLICIT_CATEGORY_MAPPING:
        return _EXPLICIT_CATEGORY_MAPPING[act].value

    # Heuristic substring classification for custom/extensible actions
    if any(k in act for k in ("LOGIN", "LOGOUT", "SESSION")):
        return AuditEventCategory.AUTHENTICATION.value
    if any(k in act for k in ("PASSWORD", "RECOVERY", "CREDENTIAL")):
        return AuditEventCategory.PASSWORD_AND_RECOVERY.value
    if any(k in act for k in ("USER", "PROFILE", "ROLE", "SUSPEND", "BLOCK", "NOTE")):
        return AuditEventCategory.USER_MANAGEMENT.value
    if any(k in act for k in ("ORDER", "PURCHASE", "COUPON", "GPC", "DISPUTE")):
        return AuditEventCategory.ORDER_MANAGEMENT.value
    if any(k in act for k in ("BALANCE", "PAYOUT", "WITHDRAW", "REFUND", "LEDGER", "REVERSAL", "REVEAL", "PAYMENT")):
        return AuditEventCategory.FINANCIAL_OPERATIONS.value
    if any(k in act for k in ("BROADCAST", "MESSAGE", "NOTIFY")):
        return AuditEventCategory.COMMUNICATION.value

    return AuditEventCategory.SYSTEM_AND_CONFIGURATION.value


def get_all_categories() -> List[str]:
    """Returns list of all authorized audit event categories."""
    return [c.value for c in AuditEventCategory]
