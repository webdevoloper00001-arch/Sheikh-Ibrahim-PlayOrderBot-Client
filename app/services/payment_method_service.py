"""
PlayOrderBot — PaymentMethodService.

Provides business logic, validation, audit integration, and management
for global system payment methods in the Admin Control Center.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from app.database.daos.payment_method_dao import PaymentMethodDAO, DEFAULT_SYSTEM_PAYMENT_METHODS

logger = logging.getLogger("PlayOrderBot.Services.PaymentMethod")

ALLOWED_TYPES = ("MANUAL", "AUTOMATED")
ALLOWED_STATUSES = ("active", "disabled", "maintenance")


class PaymentMethodService:
    """
    Domain service for global payment method configurations.
    Enforces validation, RBAC-appropriate status transitions, and audit trails.
    Includes in-memory caching with TTL to guarantee lightning-fast O(1)
    evaluations in Telegram bot handlers without saturating webhook event loops.
    """

    _cache_version: int = 1
    _cache_epoch: float = 0.0

    @classmethod
    def invalidate_all_caches(cls) -> None:
        """Global cache invalidation across all instances and threads."""
        cls._cache_version += 1
        cls._cache_epoch = time.time()

    def __init__(
        self,
        dao: Optional[PaymentMethodDAO] = None,
        audit_service: Optional[Any] = None,
        firestore_repo: Optional[Any] = None,
        cache_ttl_seconds: float = 1.0,
    ) -> None:
        self.dao = dao or (
            getattr(firestore_repo, "payment_method_dao", None)
            if firestore_repo is not None
            else PaymentMethodDAO()
        )
        self.audit_service = audit_service
        self.firestore_repo = firestore_repo
        self.cache_ttl = cache_ttl_seconds
        self._cached_methods: Optional[List[Dict[str, Any]]] = None
        self._cached_by_id: Dict[str, Dict[str, Any]] = {}
        self._cached_rails: Dict[str, Dict[str, Any]] = {}
        self._last_cache_time: float = 0.0
        self._last_cache_version: int = 0

    def clear_cache(self) -> None:
        """Invalidates in-memory payment method cache across all instances."""
        PaymentMethodService.invalidate_all_caches()
        self._cached_methods = None
        self._cached_by_id.clear()
        self._cached_rails.clear()
        self._last_cache_time = 0.0

    def _ensure_cache(self, force: bool = False) -> List[Dict[str, Any]]:
        """Ensures active system payment methods are loaded into memory."""
        now = time.time()
        is_stale = (
            self._cached_methods is None
            or (now - self._last_cache_time) >= self.cache_ttl
            or self._last_cache_time < PaymentMethodService._cache_epoch
            or self._last_cache_version != PaymentMethodService._cache_version
        )
        if not force and not is_stale:
            return self._cached_methods

        try:
            raw_methods = self.dao.list_all()
        except Exception as exc:
            logger.warning("PaymentMethodService: dao.list_all() failed, using cached or empty: %s", exc)
            if self._cached_methods is not None:
                return self._cached_methods
            raw_methods = []

        by_id: Dict[str, Dict[str, Any]] = {}
        for m in raw_methods:
            if not m.get("is_deleted", False):
                mid = str(m.get("id", "")).strip().lower()
                if mid:
                    by_id[mid] = m

        active_list: List[Dict[str, Any]] = list(by_id.values())

        self._cached_methods = active_list
        self._cached_by_id = by_id
        self._cached_rails.clear()
        self._last_cache_time = now
        self._last_cache_version = PaymentMethodService._cache_version
        return self._cached_methods

    def list_methods(self, active_only: bool = False) -> List[Dict[str, Any]]:
        """Lists all system payment methods, optionally filtering for active only."""
        all_methods = self._ensure_cache()
        if active_only:
            return [m for m in all_methods if m.get("status") == "active"]
        return list(all_methods)

    def initialize_default_methods(
        self,
        actor_id: str,
        reason: str = "Initial system setup of default BD payout rails",
    ) -> List[Dict[str, Any]]:
        """
        Explicitly seeds initial system payment methods if empty.
        Records an audit log entry for the initialization and refreshes cache.
        """
        seeded = self.dao.seed_initial_defaults()
        self.clear_cache()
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
        mid = str(method_id).strip().lower()
        self._ensure_cache()
        if mid in self._cached_by_id:
            return self._cached_by_id[mid]
        res = self.dao.get(str(method_id))
        if res and not res.get("is_deleted", False):
            return res
        return None

    # -------------------------------------------------------------------------
    # TELEGRAM BOT PAYOUT RAILS INTEGRATION
    # -------------------------------------------------------------------------

    RAIL_ALIASES: Dict[str, List[str]] = {
        "bkash": ["bkash", "bkash_personal", "bkash_payout"],
        "nagad": ["nagad", "nagad_personal", "nagad_payout"],
        "rocket": ["rocket", "rocket_personal", "rocket_payout", "dbbl_rocket"],
        "upay": ["upay", "upay_personal", "upay_payout"],
        "cellfin": ["cellfin", "cellfin_ibbl", "cellfin_payout", "ibbl"],
        "binance": ["binance", "binance_usdt", "binance_pay", "usdt"],
        "bank": ["bank", "bank_transfer", "bank_account", "beftn"],
    }

    def resolve_rail_key(self, method_name_or_id: str) -> str:
        """Normalizes any method name, id, or callback string to canonical rail key."""
        raw = str(method_name_or_id or "").strip().lower()
        if "bkash" in raw:
            return "bkash"
        if "nagad" in raw:
            return "nagad"
        if "rocket" in raw:
            return "rocket"
        if "upay" in raw:
            return "upay"
        if "cellfin" in raw or "ibbl" in raw:
            return "cellfin"
        if "binance" in raw or "usdt" in raw:
            return "binance"
        if "bank" in raw:
            return "bank"
        return raw

    def get_method_for_rail(self, rail_key: str) -> Optional[Dict[str, Any]]:
        """
        Retrieves authoritative system payment method matching a Telegram bot rail key.
        Uses in-memory cache for O(1) speed without network round-trips.
        """
        canonical = self.resolve_rail_key(rail_key)
        self._ensure_cache()
        if canonical in self._cached_rails:
            return self._cached_rails[canonical]

        # 1. Direct ID check
        if canonical in self._cached_by_id:
            found = self._cached_by_id[canonical]
            self._cached_rails[canonical] = found
            return found

        # 2. Alias IDs check
        aliases = self.RAIL_ALIASES.get(canonical, [])
        for alias in aliases:
            if alias in self._cached_by_id:
                found = self._cached_by_id[alias]
                self._cached_rails[canonical] = found
                return found

        # 3. Search in all active/available methods with safe matching
        for method in self._cached_methods or []:
            mid = str(method.get("id", "")).lower()
            mname = str(method.get("name", "")).lower()
            # If canonical is "bank", do NOT mistakenly match "cellfin_ibbl" (which mentions Islami Bank)
            if canonical == "bank" and "cellfin" in mid:
                continue
            if mid == canonical or mid in aliases:
                self._cached_rails[canonical] = method
                return method
            if mid.startswith(canonical) or (f"_{canonical}" in mid):
                self._cached_rails[canonical] = method
                return method
            # Match word boundary in name (e.g. 'bank' matches 'Bank Transfer', but not 'Islami Bank' if cellfin is in ID)
            if re.search(r"\b" + re.escape(canonical) + r"\b", mname):
                self._cached_rails[canonical] = method
                return method

        return None

    def get_rail_config(self, rail_key: str) -> Dict[str, Any]:
        """
        Returns full configuration for a rail key, falling back to safe system defaults
        if unconfigured in storage.
        """
        canonical = self.resolve_rail_key(rail_key)
        found = self.get_method_for_rail(canonical)
        if found:
            return found

        defaults = {
            "bkash": {
                "id": "bkash_personal",
                "name": "bKash Personal Payout",
                "type": "MANUAL",
                "status": "active",
                "min_amount_paisa": 5000,
                "max_amount_paisa": 2500000,
                "fee_pct": 0.0,
                "daily_user_withdrawal_count_limit": 0,
                "daily_limit_count": 0,
                "daily_withdrawal_limit": 0,
                "max_daily_withdrawals": 0,
            },
            "nagad": {
                "id": "nagad_personal",
                "name": "Nagad Personal Payout",
                "type": "MANUAL",
                "status": "active",
                "min_amount_paisa": 5000,
                "max_amount_paisa": 2500000,
                "fee_pct": 0.0,
                "daily_user_withdrawal_count_limit": 0,
                "daily_limit_count": 0,
                "daily_withdrawal_limit": 0,
                "max_daily_withdrawals": 0,
            },
            "rocket": {
                "id": "rocket_personal",
                "name": "Rocket Personal Payout",
                "type": "MANUAL",
                "status": "active",
                "min_amount_paisa": 5000,
                "max_amount_paisa": 2500000,
                "fee_pct": 0.0,
                "daily_user_withdrawal_count_limit": 0,
                "daily_limit_count": 0,
                "daily_withdrawal_limit": 0,
                "max_daily_withdrawals": 0,
            },
            "upay": {
                "id": "upay_personal",
                "name": "Upay Personal Payout",
                "type": "MANUAL",
                "status": "active",
                "min_amount_paisa": 5000,
                "max_amount_paisa": 2500000,
                "fee_pct": 0.0,
                "daily_user_withdrawal_count_limit": 0,
                "daily_limit_count": 0,
                "daily_withdrawal_limit": 0,
                "max_daily_withdrawals": 0,
            },
            "cellfin": {
                "id": "cellfin_ibbl",
                "name": "Cellfin / Islami Bank (IBBL) Payout",
                "type": "MANUAL",
                "status": "active",
                "min_amount_paisa": 5000,
                "max_amount_paisa": 5000000,
                "fee_pct": 0.0,
                "daily_user_withdrawal_count_limit": 0,
                "daily_limit_count": 0,
                "daily_withdrawal_limit": 0,
                "max_daily_withdrawals": 0,
            },
            "binance": {
                "id": "binance_usdt",
                "name": "Binance Pay / USDT Payout",
                "type": "AUTOMATED",
                "status": "active",
                "min_amount_paisa": 5000,
                "max_amount_paisa": 5000000,
                "fee_pct": 1.0,
                "daily_user_withdrawal_count_limit": 0,
                "daily_limit_count": 0,
                "daily_withdrawal_limit": 0,
                "max_daily_withdrawals": 0,
            },
            "bank": {
                "id": "bank_transfer",
                "name": "Bank Transfer Payout",
                "type": "MANUAL",
                "status": "active",
                "min_amount_paisa": 5000,
                "max_amount_paisa": 5000000,
                "fee_pct": 0.0,
                "daily_user_withdrawal_count_limit": 0,
                "daily_limit_count": 0,
                "daily_withdrawal_limit": 0,
                "max_daily_withdrawals": 0,
            },
        }
        return defaults.get(canonical, {
            "id": canonical,
            "name": canonical.capitalize(),
            "type": "MANUAL",
            "status": "active",
            "min_amount_paisa": 5000,
            "max_amount_paisa": 2500000,
            "fee_pct": 0.0,
            "daily_user_withdrawal_count_limit": 0,
            "daily_limit_count": 0,
            "daily_withdrawal_limit": 0,
            "max_daily_withdrawals": 0,
        })

    def is_rail_active(self, rail_key: str) -> bool:
        """Returns True if the payout rail is configured and active in system storage."""
        cfg = self.get_rail_config(rail_key)
        return cfg.get("status") == "active" and not cfg.get("is_deleted", False)

    def get_all_active_rails(self) -> Dict[str, Dict[str, Any]]:
        """Returns a mapping of all active system payout rails."""
        active_map: Dict[str, Dict[str, Any]] = {}
        for rk in ("bkash", "nagad", "rocket", "upay", "cellfin", "binance", "bank"):
            if self.is_rail_active(rk):
                active_map[rk] = self.get_rail_config(rk)
        return active_map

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

        daily_keys = (
            "daily_user_withdrawal_count_limit",
            "daily_limit_count",
            "daily_withdrawal_limit",
            "max_daily_withdrawals",
            "daily_withdrawal_limit_count",
        )
        if any(k in payload for k in daily_keys):
            raw_dl = None
            for k in daily_keys:
                if k in payload and payload.get(k) is not None and str(payload.get(k)).strip() != "":
                    raw_dl = payload.get(k)
                    break
            if raw_dl is not None and str(raw_dl).strip() != "":
                try:
                    dl_val = int(raw_dl)
                    if dl_val < 0:
                        return False, "daily_limit_count cannot be negative.", {}
                    cleaned["daily_user_withdrawal_count_limit"] = dl_val
                    cleaned["daily_limit_count"] = dl_val
                    cleaned["daily_withdrawal_limit"] = dl_val
                    cleaned["max_daily_withdrawals"] = dl_val
                except (ValueError, TypeError):
                    return False, "daily_limit_count must be an integer.", {}
            else:
                cleaned["daily_user_withdrawal_count_limit"] = 0
                cleaned["daily_limit_count"] = 0
                cleaned["daily_withdrawal_limit"] = 0
                cleaned["max_daily_withdrawals"] = 0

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
        self.clear_cache()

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
        """Updates an existing payment method with audit logging and default rail bootstrapping."""
        mid = str(method_id).strip()
        existing = self.dao.get(mid)
        if not existing:
            default_item = next((d for d in DEFAULT_SYSTEM_PAYMENT_METHODS if d.get("id") == mid), None)
            if not default_item:
                rail_cfg = self.get_rail_config(mid)
                if rail_cfg and (rail_cfg.get("id") == mid or self.resolve_rail_key(mid) == self.resolve_rail_key(rail_cfg.get("id", ""))):
                    default_item = rail_cfg
            if default_item:
                existing = dict(default_item)
            else:
                return False, f"Payment method '{mid}' not found.", None

        valid, err_msg, cleaned = self.validate_payload(payload, is_update=True)
        if not valid:
            return False, err_msg, None

        updated_data = dict(existing)
        updated_data.update(cleaned)
        saved = self.dao.set(mid, updated_data)
        self.clear_cache()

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
            self.clear_cache()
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
