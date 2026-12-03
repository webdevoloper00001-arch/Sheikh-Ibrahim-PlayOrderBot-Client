"""
Pricing & Currency Management Service for PlayOrderBot Client.

Authoritative source of truth for:
1. Dynamic Currency Conversion Ratios (CRUD, validation, safe deletion checks).
2. Dynamic Reward Rates (GPC, Coupon, impact preview).
3. Custom Pricing Rules (price range matching, calculation modes).
4. Configuration History and Audit Tracking.
"""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union

logger = logging.getLogger("PlayOrderBot.Services.Pricing")

# Canonical default currencies preserving initial Client Bot values
DEFAULT_CURRENCIES: List[Dict[str, Any]] = [
    {"code": "USD", "name": "US Dollar", "symbol": "$", "ratio": "1.0", "status": "ACTIVE", "is_default": True},
    {"code": "CHF", "name": "Swiss Franc", "symbol": "CHF", "ratio": "1.0", "status": "ACTIVE", "is_default": True},
    {"code": "HKD", "name": "Hong Kong Dollar", "symbol": "HK$", "ratio": "8.0", "status": "ACTIVE", "is_default": False},
    {"code": "SAR", "name": "Saudi Riyal", "symbol": "SAR", "ratio": "4.0", "status": "ACTIVE", "is_default": False},
    {"code": "EUR", "name": "Euro", "symbol": "€", "ratio": "1.09", "status": "ACTIVE", "is_default": False},
    {"code": "JPY", "name": "Japanese Yen", "symbol": "¥", "ratio": "100.0", "status": "ACTIVE", "is_default": False},
    {"code": "AUD", "name": "Australian Dollar", "symbol": "A$", "ratio": "1.4", "status": "ACTIVE", "is_default": False},
    {"code": "GBP", "name": "British Pound", "symbol": "£", "ratio": "1.0", "status": "ACTIVE", "is_default": False},
    {"code": "TWD", "name": "New Taiwan Dollar", "symbol": "NT$", "ratio": "32.2", "status": "ACTIVE", "is_default": False},
]

DEFAULT_REWARD_RATES: Dict[str, Dict[str, Any]] = {
    "GPC": {"rate_bdt": "80.00", "status": "ACTIVE", "name": "Google Play Card (GPC)"},
    "Coupon": {"rate_bdt": "70.00", "status": "ACTIVE", "name": "In-App Coupon"},
}

CURRENCIES_CONFIG_KEY = "currency_conversion_configs"
REWARD_RATES_CONFIG_KEY = "reward_rates_config"
PRICING_RULES_CONFIG_KEY = "pricing_rules_config"


class PricingService:
    """Service managing database-driven currencies, conversion ratios, and reward rates."""

    _cache_epoch: float = 0.0

    @classmethod
    def invalidate_all_caches(cls) -> None:
        """Global cache invalidation across all PricingService instances."""
        cls._cache_epoch = time.time()

    def __init__(
        self,
        firestore_repo: Optional[Any] = None,
        db: Optional[Any] = None,
        audit_service: Optional[Any] = None,
        settings_service: Optional[Any] = None,
    ) -> None:
        self.firestore_repo = firestore_repo
        self.db = db
        self.audit_service = audit_service
        self.settings_service = settings_service
        self._cached_currencies: Optional[List[Dict[str, Any]]] = None
        self._cached_rates: Optional[Dict[str, Dict[str, Any]]] = None
        self._cached_rules: Optional[List[Dict[str, Any]]] = None
        self._cached_epoch: float = 0.0

    def invalidate_cache(self) -> None:
        """Flushes in-memory configuration cache globally and locally."""
        PricingService.invalidate_all_caches()
        self._cached_currencies = None
        self._cached_rates = None
        self._cached_rules = None
        self._cached_epoch = 0.0

    # -------------------------------------------------------------------------
    # PERSISTENCE HELPERS
    # -------------------------------------------------------------------------

    def _get_raw_setting(self, key: str) -> Optional[str]:
        if self.settings_service and hasattr(self.settings_service, "get"):
            val = self.settings_service.get(key, "")
            if val:
                return str(val)
        if self.firestore_repo:
            if hasattr(self.firestore_repo, "get_setting"):
                val = self.firestore_repo.get_setting(key)
                if val:
                    return str(val)
            if hasattr(self.firestore_repo, "get_setting_record"):
                rec = self.firestore_repo.get_setting_record(key)
                if rec and "value" in rec:
                    return str(rec["value"])
        if self.db:
            try:
                with self.db.get_connection() as conn:
                    cur = conn.execute("SELECT value FROM settings WHERE key = ?;", (key,))
                    row = cur.fetchone()
                    if row:
                        return str(row["value"])
            except Exception as e:
                logger.warning("Failed to read setting %s from SQLite: %s", key, e)
        return None

    def _set_raw_setting(self, key: str, value: str, updated_by: str = "SYSTEM") -> None:
        if self.settings_service and hasattr(self.settings_service, "set"):
            try:
                self.settings_service.set(key, value, updated_by=updated_by)
            except Exception:
                pass
        if self.firestore_repo and hasattr(self.firestore_repo, "set_setting"):
            try:
                self.firestore_repo.set_setting(key, value, updated_by=updated_by)
            except Exception:
                pass
        if self.db:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO UPDATE SET
                            value = excluded.value,
                            updated_by = excluded.updated_by,
                            updated_at = CURRENT_TIMESTAMP;
                        """,
                        (key, value, updated_by),
                    )
            except Exception as e:
                logger.warning("Failed to persist setting %s in SQLite: %s", key, e)

    def _log_audit(
        self,
        admin_id: Any,
        action: str,
        entity_type: str,
        entity_id: str,
        details: Dict[str, Any],
    ) -> None:
        if self.audit_service and hasattr(self.audit_service, "log"):
            try:
                self.audit_service.log(
                    actor_telegram_id=int(admin_id or 0),
                    action=action,
                    entity_type=entity_type,
                    entity_id=str(entity_id),
                    details=details,
                )
            except Exception as e:
                logger.warning("Audit logging failed: %s", e)

    # -------------------------------------------------------------------------
    # 1. CURRENCY CONVERSION MANAGEMENT
    # -------------------------------------------------------------------------

    def list_currencies(self, active_only: bool = False) -> List[Dict[str, Any]]:
        """Lists all configured currencies with their conversion ratios and status."""
        if self._cached_currencies is None or self._cached_epoch < PricingService._cache_epoch:
            raw = self._get_raw_setting(CURRENCIES_CONFIG_KEY)
            if raw:
                try:
                    self._cached_currencies = json.loads(raw)
                except Exception:
                    self._cached_currencies = [dict(c) for c in DEFAULT_CURRENCIES]
            else:
                self._cached_currencies = [dict(c) for c in DEFAULT_CURRENCIES]
            self._cached_epoch = PricingService._cache_epoch

        items = self._cached_currencies or []
        if active_only:
            return [c for c in items if str(c.get("status", "ACTIVE")).upper() == "ACTIVE"]
        return list(items)

    def get_currency(self, code: str) -> Optional[Dict[str, Any]]:
        """Finds currency config by code."""
        code_norm = (code or "").strip().upper()
        for c in self.list_currencies(active_only=False):
            if c["code"].upper() == code_norm:
                return dict(c)
        return None

    def get_ratio(self, code: str) -> Decimal:
        """Retrieves active conversion ratio for a currency code. Falls back to 1.0."""
        code_norm = (code or "").strip().upper()
        curr = self.get_currency(code_norm)
        if curr and curr.get("status") == "ACTIVE":
            try:
                r = Decimal(str(curr["ratio"]))
                if r > Decimal("0"):
                    return r
            except (InvalidOperation, ValueError, TypeError):
                pass
        # Fallback to defaults
        for dc in DEFAULT_CURRENCIES:
            if dc["code"] == code_norm:
                return Decimal(dc["ratio"])
        return Decimal("1.0")

    def get_active_currency_ratios(self) -> Dict[str, Decimal]:
        """Returns dictionary of all active currencies mapped to their Decimal ratios."""
        ratios: Dict[str, Decimal] = {}
        for c in self.list_currencies(active_only=True):
            try:
                r = Decimal(str(c["ratio"]))
                if r > Decimal("0"):
                    ratios[c["code"].upper()] = r
            except Exception:
                pass
        return ratios

    def add_currency(
        self,
        code: str,
        name: str,
        ratio: Any,
        symbol: str = "",
        admin_id: Any = 0,
        reason: str = "",
    ) -> Dict[str, Any]:
        """Adds a new currency configuration."""
        code_norm = (code or "").strip().upper()
        if not re.match(r"^[A-Z]{3}$", code_norm):
            raise ValueError("Currency code must be a valid 3-letter ISO code (e.g. USD, HKD, EUR).")

        existing = self.get_currency(code_norm)
        if existing:
            raise ValueError(f"Currency '{code_norm}' already exists. Use edit to modify.")

        try:
            r_dec = Decimal(str(ratio).strip())
            if r_dec <= Decimal("0"):
                raise ValueError("Ratio must be greater than zero.")
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Invalid ratio. Must be a positive decimal number.")

        now_iso = datetime.now(timezone.utc).isoformat()
        new_entry = {
            "code": code_norm,
            "name": (name or code_norm).strip(),
            "symbol": symbol.strip() or code_norm,
            "ratio": str(r_dec),
            "status": "ACTIVE",
            "is_default": False,
            "created_at": now_iso,
            "updated_at": now_iso,
            "updated_by": str(admin_id or "ADMIN"),
        }

        all_currs = self.list_currencies(active_only=False)
        all_currs.append(new_entry)
        self._set_raw_setting(CURRENCIES_CONFIG_KEY, json.dumps(all_currs), updated_by=str(admin_id))
        self.invalidate_cache()

        self._log_audit(
            admin_id=admin_id,
            action="ADD_CURRENCY",
            entity_type="currency",
            entity_id=code_norm,
            details={"new_currency": new_entry, "reason": reason},
        )
        return new_entry

    def update_currency(
        self,
        code: str,
        ratio: Optional[Any] = None,
        name: Optional[str] = None,
        symbol: Optional[str] = None,
        status: Optional[str] = None,
        admin_id: Any = 0,
        reason: str = "",
    ) -> Dict[str, Any]:
        """Updates an existing currency ratio, metadata, or status."""
        code_norm = (code or "").strip().upper()
        all_currs = self.list_currencies(active_only=False)
        target_idx = None
        for i, c in enumerate(all_currs):
            if c["code"].upper() == code_norm:
                target_idx = i
                break

        if target_idx is None:
            raise ValueError(f"Currency '{code_norm}' not found.")

        old_val = dict(all_currs[target_idx])
        now_iso = datetime.now(timezone.utc).isoformat()

        if ratio is not None:
            try:
                r_dec = Decimal(str(ratio).strip())
                if r_dec <= Decimal("0"):
                    raise ValueError("Ratio must be greater than zero.")
                all_currs[target_idx]["ratio"] = str(r_dec)
            except (InvalidOperation, ValueError, TypeError):
                raise ValueError("Invalid ratio. Must be a positive decimal number.")

        if name is not None and name.strip():
            all_currs[target_idx]["name"] = name.strip()

        if symbol is not None:
            all_currs[target_idx]["symbol"] = symbol.strip()

        if status is not None:
            s_norm = status.strip().upper()
            if s_norm not in ("ACTIVE", "INACTIVE"):
                raise ValueError("Status must be ACTIVE or INACTIVE.")
            all_currs[target_idx]["status"] = s_norm

        all_currs[target_idx]["updated_at"] = now_iso
        all_currs[target_idx]["updated_by"] = str(admin_id or "ADMIN")

        self._set_raw_setting(CURRENCIES_CONFIG_KEY, json.dumps(all_currs), updated_by=str(admin_id))
        self.invalidate_cache()

        self._log_audit(
            admin_id=admin_id,
            action="UPDATE_CURRENCY",
            entity_type="currency",
            entity_id=code_norm,
            details={"previous": old_val, "new": all_currs[target_idx], "reason": reason},
        )
        return all_currs[target_idx]

    def toggle_currency(self, code: str, status: str, admin_id: Any = 0, reason: str = "") -> Dict[str, Any]:
        """Enables or disables a currency."""
        return self.update_currency(code, status=status, admin_id=admin_id, reason=reason)

    def delete_currency(self, code: str, admin_id: Any = 0, reason: str = "") -> Dict[str, Any]:
        """
        Safely removes a currency. If referenced by historical orders, refuses hard deletion
        and soft-disables it instead to guarantee data integrity.
        """
        code_norm = (code or "").strip().upper()
        if code_norm in ("USD", "CHF"):
            raise ValueError(f"Core base currency '{code_norm}' cannot be removed.")

        all_currs = self.list_currencies(active_only=False)
        target = self.get_currency(code_norm)
        if not target:
            raise ValueError(f"Currency '{code_norm}' not found.")

        # Check historical references
        has_history = self._has_historical_orders_with_currency(code_norm)
        if has_history:
            # Soft disable
            updated = self.update_currency(code_norm, status="INACTIVE", admin_id=admin_id, reason=f"Soft-disabled due to historical orders: {reason}")
            return {
                "deleted": False,
                "soft_disabled": True,
                "message": f"Currency '{code_norm}' has historical order records. It has been deactivated instead of permanently deleted to preserve auditability.",
                "currency": updated,
            }

        # Safe hard delete
        all_currs = [c for c in all_currs if c["code"].upper() != code_norm]
        self._set_raw_setting(CURRENCIES_CONFIG_KEY, json.dumps(all_currs), updated_by=str(admin_id))
        self.invalidate_cache()

        self._log_audit(
            admin_id=admin_id,
            action="DELETE_CURRENCY",
            entity_type="currency",
            entity_id=code_norm,
            details={"deleted_currency": target, "reason": reason},
        )
        return {"deleted": True, "soft_disabled": False, "message": f"Currency '{code_norm}' successfully deleted."}

    def _has_historical_orders_with_currency(self, code: str) -> bool:
        """Checks if historical orders exist referencing this currency code."""
        code_norm = code.strip().upper()
        if self.firestore_repo:
            if hasattr(self.firestore_repo, "orders_exist_with_currency"):
                return bool(self.firestore_repo.orders_exist_with_currency(code_norm))
            if hasattr(self.firestore_repo, "client") and self.firestore_repo.client:
                try:
                    docs = list(self.firestore_repo.client.collection("orders").where("currency", "==", code_norm).limit(1).stream())
                    if docs:
                        return True
                except Exception:
                    pass
            if hasattr(self.firestore_repo, "_mock_data"):
                orders = self.firestore_repo._mock_data.get("orders", {})
                for o in orders.values():
                    if str(o.get("currency", "")).upper() == code_norm:
                        return True
        if self.db:
            try:
                with self.db.get_connection() as conn:
                    cur = conn.execute("SELECT 1 FROM orders WHERE UPPER(currency) = ? LIMIT 1;", (code_norm,))
                    if cur.fetchone():
                        return True
            except Exception:
                pass
        return False

    # -------------------------------------------------------------------------
    # 2. REWARD RATE MANAGEMENT
    # -------------------------------------------------------------------------

    def get_reward_rates(self) -> Dict[str, Dict[str, Any]]:
        """Retrieves current reward rates for all reward types with instant cache invalidation."""
        if self._cached_rates is None or self._cached_epoch < PricingService._cache_epoch:
            raw = self._get_raw_setting(REWARD_RATES_CONFIG_KEY)
            stored_rates: Dict[str, Any] = {}
            if raw:
                try:
                    stored_rates = json.loads(raw)
                except Exception:
                    stored_rates = {}

            rates: Dict[str, Dict[str, Any]] = {k: dict(v) for k, v in DEFAULT_REWARD_RATES.items()}
            if isinstance(stored_rates, dict):
                for k, v in stored_rates.items():
                    if isinstance(v, dict):
                        rates[k] = dict(v)

            # Check individual authoritative settings to ensure complete freshness
            # 1. Coupon Rate check
            cpn_saved = None
            if self.settings_service and hasattr(self.settings_service, "get"):
                raw_c = self.settings_service.get("rate_coupon_bdt") or self.settings_service.get("rate_coupon_usd")
                if raw_c and str(raw_c).strip():
                    cpn_saved = str(raw_c).strip()
            if not cpn_saved:
                raw_c = self._get_raw_setting("rate_coupon_bdt") or self._get_raw_setting("rate_coupon_usd")
                if raw_c and str(raw_c).strip():
                    cpn_saved = str(raw_c).strip()

            if cpn_saved:
                try:
                    rates["Coupon"]["rate_bdt"] = str(Decimal(cpn_saved).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if '.' in cpn_saved else str(int(Decimal(cpn_saved)))
                except Exception:
                    pass
            elif "Coupon" in stored_rates and "rate_bdt" in stored_rates["Coupon"]:
                rates["Coupon"]["rate_bdt"] = str(stored_rates["Coupon"]["rate_bdt"])

            # 2. GPC Rate check
            gpc_saved = None
            if self.settings_service and hasattr(self.settings_service, "get"):
                raw_g = self.settings_service.get("rate_gpc_bdt") or self.settings_service.get("rate_usa_gpc_usd")
                if raw_g and str(raw_g).strip():
                    gpc_saved = str(raw_g).strip()
            if not gpc_saved:
                raw_g = self._get_raw_setting("rate_gpc_bdt") or self._get_raw_setting("rate_usa_gpc_usd")
                if raw_g and str(raw_g).strip():
                    gpc_saved = str(raw_g).strip()

            if gpc_saved:
                try:
                    rates["GPC"]["rate_bdt"] = str(Decimal(gpc_saved).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if '.' in gpc_saved else str(int(Decimal(gpc_saved)))
                except Exception:
                    pass
            elif "GPC" in stored_rates and "rate_bdt" in stored_rates["GPC"]:
                rates["GPC"]["rate_bdt"] = str(stored_rates["GPC"]["rate_bdt"])

            self._cached_rates = rates
            self._cached_epoch = PricingService._cache_epoch

        return {k: dict(v) for k, v in (self._cached_rates or {}).items()}

    def get_rate(self, reward_type: str, currency: str = "USD") -> Decimal:
        """Retrieves active BDT rate per unit for a reward type."""
        norm_type = "GPC" if (reward_type or "").strip().upper() == "GPC" else "Coupon"
        rates = self.get_reward_rates()
        cfg = rates.get(norm_type)
        if cfg and cfg.get("status") == "ACTIVE":
            try:
                r = Decimal(str(cfg["rate_bdt"]))
                if r > Decimal("0"):
                    return r
            except Exception:
                pass
        return Decimal("80.00" if norm_type == "GPC" else "70.00")

    def get_effective_user_rate(
        self,
        user_id: Any,
        reward_type: str,
        currency: str = "USD",
        user_data: Optional[Dict[str, Any]] = None,
    ) -> Decimal:
        """
        Retrieves the effective rate for a specific user.
        If custom rate is configured and enabled on the user profile, returns that custom rate.
        Otherwise falls back to the active global reward rate.
        """
        norm_type = "GPC" if (reward_type or "").strip().upper() == "GPC" else "Coupon"
        u = user_data
        if not u and user_id and self.firestore_repo and hasattr(self.firestore_repo, "get_user"):
            try:
                u = self.firestore_repo.get_user(user_id)
            except Exception:
                u = None
        if isinstance(u, dict) and u.get("custom_rate_enabled"):
            if norm_type == "GPC" and u.get("custom_gpc_rate_bdt") is not None:
                try:
                    r = Decimal(str(u["custom_gpc_rate_bdt"]))
                    if r > Decimal("0"):
                        return r
                except Exception:
                    pass
            elif norm_type == "Coupon" and u.get("custom_coupon_rate_bdt") is not None:
                try:
                    r = Decimal(str(u["custom_coupon_rate_bdt"]))
                    if r > Decimal("0"):
                        return r
                except Exception:
                    pass
            if u.get("custom_rate_bdt") is not None:
                try:
                    r = Decimal(str(u["custom_rate_bdt"]))
                    if r > Decimal("0"):
                        return r
                except Exception:
                    pass
        return self.get_rate(norm_type, currency)

    def get_binance_rate(self) -> Decimal:
        """Returns the authoritative live Binance USDT/BDT conversion rate."""
        from config import get_binance_usdt_bdt_rate
        return get_binance_usdt_bdt_rate(
            settings_service=self.settings_service,
            firestore_repo=self.firestore_repo,
            db=self.db,
        )

    def update_binance_rate(
        self,
        rate_bdt: Any,
        admin_id: Any = 0,
        reason: str = "",
    ) -> Dict[str, Any]:
        """Updates the authoritative Binance USDT/BDT conversion rate with integer paisa sync and full cache invalidation."""
        from config import format_binance_rate, set_binance_usdt_bdt_rate
        try:
            r_dec = Decimal(str(rate_bdt).strip()).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if r_dec <= Decimal("0") or r_dec > Decimal("10000"):
                raise ValueError("Binance USDT/BDT rate must be between 0.01 and 10000 BDT.")
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Invalid Binance rate. Must be a positive decimal number.")

        old_rate_dec = self.get_binance_rate()
        old_rate = format_binance_rate(old_rate_dec)
        new_rate_str = format_binance_rate(r_dec)
        paisa_int = int((r_dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        paisa_str = str(paisa_int)
        now_iso = datetime.now(timezone.utc).isoformat()

        if self.settings_service and hasattr(self.settings_service, "set"):
            self.settings_service.set("binance_usdt_bdt_rate", new_rate_str, updated_by=str(admin_id), reason=reason)
        else:
            for alias_k in (
                "binance_usdt_bdt_rate",
                "binance_rate",
                "binance_usdt_rate",
                "rate_binance_bdt",
                "rate_binance_usdt_bdt",
                "binance_rate_bdt",
                "usdt_bdt_rate",
                "BINANCE_USDT_BDT_RATE",
            ):
                self._set_raw_setting(alias_k, new_rate_str, updated_by=str(admin_id))
            self._set_raw_setting("binance_usdt_bdt_rate_paisa", paisa_str, updated_by=str(admin_id))
            set_binance_usdt_bdt_rate(r_dec)

        self.invalidate_cache()
        try:
            from app.database.daos.settings_dao import SettingsDAO
            SettingsDAO.invalidate_cache()
        except Exception:
            pass
        try:
            from app.services.payment_method_service import PaymentMethodService
            PaymentMethodService.invalidate_all_caches()
        except Exception:
            pass

        self._log_audit(
            admin_id=admin_id,
            action="UPDATE_BINANCE_RATE",
            entity_type="reward_rate",
            entity_id="Binance",
            details={
                "previous_rate": old_rate,
                "new_rate": new_rate_str,
                "new_rate_paisa": paisa_int,
                "reason": reason,
            },
        )
        return {
            "rate_bdt": new_rate_str,
            "rate_paisa": paisa_int,
            "status": "ACTIVE",
            "name": "Binance USDT/BDT Rate",
            "updated_at": now_iso,
            "updated_by": str(admin_id or "ADMIN"),
        }

    def update_reward_rate(
        self,
        reward_type: str,
        rate_bdt: Any,
        admin_id: Any = 0,
        reason: str = "",
    ) -> Dict[str, Any]:
        """Updates operational BDT reward rate for GPC, Coupon, or Binance USDT/BDT with atomic two-way synchronization."""
        raw_upper = (reward_type or "").strip().upper()
        if raw_upper in ("BINANCE", "BINANCE_USDT", "USDT", "BINANCE_USDT_BDT_RATE", "BINANCE_RATE"):
            return self.update_binance_rate(rate_bdt, admin_id=admin_id, reason=reason)
        norm_type = "GPC" if raw_upper == "GPC" else "Coupon"
        try:
            r_dec = Decimal(str(rate_bdt).strip())
            if r_dec <= Decimal("0"):
                raise ValueError("Reward rate must be greater than zero.")
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Invalid rate. Must be a positive decimal number.")

        current = self.get_reward_rates()
        old_rate = current.get(norm_type, {}).get("rate_bdt", "80.00" if norm_type == "GPC" else "70.00")

        now_iso = datetime.now(timezone.utc).isoformat()
        current[norm_type] = {
            "rate_bdt": str(r_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "status": current.get(norm_type, {}).get("status", "ACTIVE"),
            "name": current.get(norm_type, {}).get("name", "Google Play Card (GPC)" if norm_type == "GPC" else "In-App Coupon"),
            "updated_at": now_iso,
            "updated_by": str(admin_id or "ADMIN"),
        }

        # Persist full reward_rates_config
        self._set_raw_setting(REWARD_RATES_CONFIG_KEY, json.dumps(current), updated_by=str(admin_id))
        
        # Synchronize unified and legacy keys across all services
        legacy_key = "rate_usa_gpc_usd" if norm_type == "GPC" else "rate_coupon_usd"
        unified_key = "rate_gpc_bdt" if norm_type == "GPC" else "rate_coupon_bdt"
        profile_key = "profile_rate_gpc_bdt" if norm_type == "GPC" else "profile_rate_coupon_bdt"
        short_key = "rate_gpc" if norm_type == "GPC" else "rate_coupon"

        rate_val_str = str(rate_bdt).strip() if rate_bdt is not None else (str(int(r_dec)) if r_dec % 1 == 0 else str(r_dec))
        paisa_str = str(int(r_dec * 100))

        if self.settings_service and hasattr(self.settings_service, "set"):
            try:
                self.settings_service.set(unified_key, rate_val_str, updated_by=str(admin_id))
            except Exception:
                pass
        else:
            self._set_raw_setting(unified_key, rate_val_str, updated_by=str(admin_id))
            self._set_raw_setting(legacy_key, rate_val_str, updated_by=str(admin_id))
            self._set_raw_setting(profile_key, rate_val_str, updated_by=str(admin_id))
            self._set_raw_setting(short_key, rate_val_str, updated_by=str(admin_id))
            self._set_raw_setting(f"{legacy_key}_bdt", rate_val_str, updated_by=str(admin_id))
            if norm_type == "Coupon":
                self._set_raw_setting("default_reward_bdt_paisa", paisa_str, updated_by=str(admin_id))
                self._set_raw_setting("default_usd_bdt_rate", str(float(r_dec)), updated_by=str(admin_id))

        self.invalidate_cache()
        try:
            from app.database.daos.settings_dao import SettingsDAO
            SettingsDAO.invalidate_cache()
        except Exception:
            pass

        self._log_audit(
            admin_id=admin_id,
            action="UPDATE_REWARD_RATE",
            entity_type="reward_rate",
            entity_id=norm_type,
            details={"previous_rate": old_rate, "new_rate": str(r_dec), "reason": reason},
        )
        return current[norm_type]

    def toggle_reward_type(self, reward_type: str, status: str, admin_id: Any = 0, reason: str = "") -> Dict[str, Any]:
        """Enables or disables a reward type."""
        norm_type = "GPC" if (reward_type or "").strip().upper() == "GPC" else "Coupon"
        s_norm = (status or "").strip().upper()
        if s_norm not in ("ACTIVE", "INACTIVE"):
            raise ValueError("Status must be ACTIVE or INACTIVE.")

        current = self.get_reward_rates()
        if norm_type not in current:
            current[norm_type] = {"rate_bdt": "80.00" if norm_type == "GPC" else "60.00", "name": norm_type}

        current[norm_type]["status"] = s_norm
        current[norm_type]["updated_at"] = datetime.now(timezone.utc).isoformat()
        current[norm_type]["updated_by"] = str(admin_id or "ADMIN")

        self._set_raw_setting(REWARD_RATES_CONFIG_KEY, json.dumps(current), updated_by=str(admin_id))
        self.invalidate_cache()

        self._log_audit(
            admin_id=admin_id,
            action="TOGGLE_REWARD_TYPE",
            entity_type="reward_rate",
            entity_id=norm_type,
            details={"status": s_norm, "reason": reason},
        )
        return current[norm_type]

    def preview_rate_impact(
        self,
        reward_type: str,
        new_rate: Any,
        sample_amounts: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        """Calculates impact of proposed rate change across standard order amounts (or USDT payouts for Binance)."""
        raw_upper = (reward_type or "").strip().upper()
        if raw_upper in ("BINANCE", "BINANCE_USDT", "USDT", "BINANCE_USDT_BDT_RATE", "BINANCE_RATE"):
            new_rate_dec = Decimal(str(new_rate).strip())
            if new_rate_dec <= Decimal("0"):
                raise ValueError("Binance rate must be greater than zero.")
            current_rate_dec = self.get_binance_rate()
            if sample_amounts is None:
                sample_amounts = [500.0, 1000.0, 1290.0, 2500.0, 5000.0]
            impacts = []
            for amt in sample_amounts:
                amt_dec = Decimal(str(amt))
                cur_usdt = (amt_dec / current_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                new_usdt = (amt_dec / new_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                diff = new_usdt - cur_usdt
                pct_change = ((diff / cur_usdt) * Decimal("100")).quantize(Decimal("0.01")) if cur_usdt > 0 else Decimal("0")
                impacts.append({
                    "units": float(amt),
                    "current_bdt": float(cur_usdt),
                    "new_bdt": float(new_usdt),
                    "current_usdt": float(cur_usdt),
                    "new_usdt": float(new_usdt),
                    "difference_bdt": float(diff),
                    "difference_usdt": float(diff),
                    "percentage_change": float(pct_change),
                })
            diff_rate = new_rate_dec - current_rate_dec
            pct_rate = ((diff_rate / current_rate_dec) * Decimal("100")).quantize(Decimal("0.01")) if current_rate_dec > 0 else Decimal("0")
            return {
                "reward_type": "Binance",
                "unit_label": "BDT",
                "output_currency": "USDT",
                "current_rate": float(current_rate_dec),
                "new_rate": float(new_rate_dec),
                "rate_difference": float(diff_rate),
                "percentage_change": float(pct_rate),
                "samples": impacts,
            }

        norm_type = "GPC" if raw_upper == "GPC" else "Coupon"
        new_rate_dec = Decimal(str(new_rate).strip())
        current_rate_dec = self.get_rate(norm_type)

        if sample_amounts is None:
            sample_amounts = [1.0, 5.0, 10.0, 50.0, 100.0]

        impacts = []
        for amt in sample_amounts:
            amt_dec = Decimal(str(amt))
            cur_bdt = (amt_dec * current_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            new_bdt = (amt_dec * new_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            diff = new_bdt - cur_bdt
            pct_change = ((diff / cur_bdt) * Decimal("100")).quantize(Decimal("0.01")) if cur_bdt > 0 else Decimal("0")
            impacts.append({
                "units": float(amt),
                "current_bdt": float(cur_bdt),
                "new_bdt": float(new_bdt),
                "difference_bdt": float(diff),
                "percentage_change": float(pct_change),
            })

        diff_rate = new_rate_dec - current_rate_dec
        pct_rate = ((diff_rate / current_rate_dec) * Decimal("100")).quantize(Decimal("0.01")) if current_rate_dec > 0 else Decimal("0")

        return {
            "reward_type": norm_type,
            "current_rate": float(current_rate_dec),
            "new_rate": float(new_rate_dec),
            "rate_difference": float(diff_rate),
            "percentage_change": float(pct_rate),
            "samples": impacts,
        }

    # -------------------------------------------------------------------------
    # 3. PRICING RULE MANAGEMENT
    # -------------------------------------------------------------------------

    def list_pricing_rules(self, active_only: bool = False) -> List[Dict[str, Any]]:
        """Lists configured pricing rules."""
        if self._cached_rules is None or self._cached_epoch < PricingService._cache_epoch:
            raw = self._get_raw_setting(PRICING_RULES_CONFIG_KEY)
            if raw:
                try:
                    self._cached_rules = json.loads(raw)
                except Exception:
                    self._cached_rules = []
            else:
                self._cached_rules = []
            self._cached_epoch = PricingService._cache_epoch

        rules = self._cached_rules or []
        if active_only:
            return [r for r in rules if str(r.get("status", "ACTIVE")).upper() == "ACTIVE"]
        return list(rules)

    def get_pricing_rule(self, rule_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves rule by ID."""
        rid = (rule_id or "").strip()
        for r in self.list_pricing_rules(active_only=False):
            if r.get("id") == rid:
                return dict(r)
        return None

    def add_pricing_rule(
        self,
        name: str,
        currency: str = "ALL",
        reward_type: str = "ALL",
        min_price: Optional[Any] = None,
        max_price: Optional[Any] = None,
        calculation_mode: str = "RATIO_RATE",
        multiplier: Optional[Any] = None,
        fixed_reward_bdt: Optional[Any] = None,
        admin_id: Any = 0,
        reason: str = "",
    ) -> Dict[str, Any]:
        """Creates a new pricing rule."""
        if not name or not name.strip():
            raise ValueError("Rule name is required.")

        curr_norm = (currency or "ALL").strip().upper()
        type_norm = (reward_type or "ALL").strip().upper()

        min_p_dec = Decimal(str(min_price)) if min_price is not None and str(min_price).strip() != "" else None
        max_p_dec = Decimal(str(max_price)) if max_price is not None and str(max_price).strip() != "" else None

        if min_p_dec is not None and min_p_dec < Decimal("0"):
            raise ValueError("min_price cannot be negative.")
        if max_p_dec is not None and max_p_dec < Decimal("0"):
            raise ValueError("max_price cannot be negative.")
        if min_p_dec is not None and max_p_dec is not None and max_p_dec < min_p_dec:
            raise ValueError("max_price cannot be less than min_price.")

        calc_mode = (calculation_mode or "RATIO_RATE").strip().upper()
        if calc_mode not in ("RATIO_RATE", "FIXED_REWARD", "MULTIPLIER"):
            raise ValueError("calculation_mode must be RATIO_RATE, FIXED_REWARD, or MULTIPLIER.")

        mul_dec = Decimal(str(multiplier or "1.0")) if calc_mode == "MULTIPLIER" else Decimal("1.0")
        fix_dec = Decimal(str(fixed_reward_bdt)) if calc_mode == "FIXED_REWARD" and fixed_reward_bdt is not None else None

        if calc_mode == "MULTIPLIER" and mul_dec <= Decimal("0"):
            raise ValueError("Multiplier must be positive.")
        if calc_mode == "FIXED_REWARD" and (fix_dec is None or fix_dec <= Decimal("0")):
            raise ValueError("Fixed reward BDT must be positive.")

        all_rules = self.list_pricing_rules(active_only=False)
        rule_id = f"PR-{len(all_rules) + 1:03d}"
        now_iso = datetime.now(timezone.utc).isoformat()

        rule_entry = {
            "id": rule_id,
            "name": name.strip(),
            "currency": curr_norm,
            "reward_type": type_norm,
            "min_price": float(min_p_dec) if min_p_dec is not None else None,
            "max_price": float(max_p_dec) if max_p_dec is not None else None,
            "calculation_mode": calc_mode,
            "multiplier": float(mul_dec) if calc_mode == "MULTIPLIER" else 1.0,
            "fixed_reward_bdt": float(fix_dec) if fix_dec is not None else None,
            "status": "ACTIVE",
            "created_at": now_iso,
            "updated_at": now_iso,
            "updated_by": str(admin_id or "ADMIN"),
        }

        all_rules.append(rule_entry)
        self._set_raw_setting(PRICING_RULES_CONFIG_KEY, json.dumps(all_rules), updated_by=str(admin_id))
        self.invalidate_cache()

        self._log_audit(
            admin_id=admin_id,
            action="ADD_PRICING_RULE",
            entity_type="pricing_rule",
            entity_id=rule_id,
            details={"rule": rule_entry, "reason": reason},
        )
        return rule_entry

    def update_pricing_rule(
        self,
        rule_id: str,
        name: Optional[str] = None,
        currency: Optional[str] = None,
        reward_type: Optional[str] = None,
        min_price: Optional[Any] = None,
        max_price: Optional[Any] = None,
        calculation_mode: Optional[str] = None,
        multiplier: Optional[Any] = None,
        fixed_reward_bdt: Optional[Any] = None,
        status: Optional[str] = None,
        admin_id: Any = 0,
        reason: str = "",
    ) -> Dict[str, Any]:
        """Updates an existing pricing rule."""
        rid = (rule_id or "").strip()
        all_rules = self.list_pricing_rules(active_only=False)
        idx = None
        for i, r in enumerate(all_rules):
            if r.get("id") == rid:
                idx = i
                break

        if idx is None:
            raise ValueError(f"Pricing rule '{rid}' not found.")

        old_val = dict(all_rules[idx])
        now_iso = datetime.now(timezone.utc).isoformat()

        if name is not None and name.strip():
            all_rules[idx]["name"] = name.strip()
        if currency is not None:
            all_rules[idx]["currency"] = currency.strip().upper()
        if reward_type is not None:
            all_rules[idx]["reward_type"] = reward_type.strip().upper()
        if min_price is not None:
            all_rules[idx]["min_price"] = float(Decimal(str(min_price))) if str(min_price).strip() != "" else None
        if max_price is not None:
            all_rules[idx]["max_price"] = float(Decimal(str(max_price))) if str(max_price).strip() != "" else None
        if calculation_mode is not None:
            all_rules[idx]["calculation_mode"] = calculation_mode.strip().upper()
        if multiplier is not None:
            all_rules[idx]["multiplier"] = float(Decimal(str(multiplier)))
        if fixed_reward_bdt is not None:
            all_rules[idx]["fixed_reward_bdt"] = float(Decimal(str(fixed_reward_bdt))) if str(fixed_reward_bdt).strip() != "" else None
        if status is not None:
            all_rules[idx]["status"] = status.strip().upper()

        all_rules[idx]["updated_at"] = now_iso
        all_rules[idx]["updated_by"] = str(admin_id or "ADMIN")

        self._set_raw_setting(PRICING_RULES_CONFIG_KEY, json.dumps(all_rules), updated_by=str(admin_id))
        self.invalidate_cache()

        self._log_audit(
            admin_id=admin_id,
            action="UPDATE_PRICING_RULE",
            entity_type="pricing_rule",
            entity_id=rid,
            details={"previous": old_val, "new": all_rules[idx], "reason": reason},
        )
        return all_rules[idx]

    def toggle_pricing_rule(self, rule_id: str, status: str, admin_id: Any = 0, reason: str = "") -> Dict[str, Any]:
        """Toggles rule between ACTIVE and INACTIVE."""
        return self.update_pricing_rule(rule_id, status=status, admin_id=admin_id, reason=reason)

    def delete_pricing_rule(self, rule_id: str, admin_id: Any = 0, reason: str = "") -> Dict[str, Any]:
        """Deletes pricing rule or soft-disables it."""
        rid = (rule_id or "").strip()
        target = self.get_pricing_rule(rid)
        if not target:
            raise ValueError(f"Pricing rule '{rid}' not found.")

        all_rules = self.list_pricing_rules(active_only=False)
        all_rules = [r for r in all_rules if r.get("id") != rid]

        self._set_raw_setting(PRICING_RULES_CONFIG_KEY, json.dumps(all_rules), updated_by=str(admin_id))
        self.invalidate_cache()

        self._log_audit(
            admin_id=admin_id,
            action="DELETE_PRICING_RULE",
            entity_type="pricing_rule",
            entity_id=rid,
            details={"deleted_rule": target, "reason": reason},
        )
        return {"deleted": True, "message": f"Rule '{rid}' successfully removed."}

    def find_matching_rule(self, currency: str, list_price: Decimal, reward_type: str) -> Optional[Dict[str, Any]]:
        """Finds applicable active pricing rule matching currency, price, and reward type."""
        curr_norm = (currency or "").strip().upper()
        type_norm = (reward_type or "").strip().upper()

        for r in self.list_pricing_rules(active_only=True):
            r_curr = r.get("currency", "ALL").upper()
            if r_curr != "ALL" and r_curr != curr_norm:
                continue

            r_type = r.get("reward_type", "ALL").upper()
            if r_type != "ALL" and r_type != type_norm:
                continue

            min_p = r.get("min_price")
            if min_p is not None and list_price < Decimal(str(min_p)):
                continue

            max_p = r.get("max_price")
            if max_p is not None and list_price > Decimal(str(max_p)):
                continue

            return dict(r)

        return None

    def calculate_reward_with_rules(
        self,
        list_price: Decimal,
        category: str,
        currency: str = "USD",
        user_id: Optional[Any] = None,
        user_rate: Optional[Decimal] = None,
    ) -> Tuple[Decimal, Decimal, Optional[str]]:
        """
        Calculates authoritative reward BDT and effective ratio, applying active pricing rules.
        Returns: (reward_bdt, applied_ratio, applied_rule_id)
        """
        curr_norm = (currency or "USD").strip().upper()
        cat_norm = "GPC" if (category or "").strip().upper() == "GPC" else "Coupon"
        ratio = self.get_ratio(curr_norm)
        if user_rate is not None and user_rate > Decimal("0"):
            base_rate = user_rate
        elif user_id is not None:
            base_rate = self.get_effective_user_rate(user_id, cat_norm, curr_norm)
        else:
            base_rate = self.get_rate(cat_norm, curr_norm)

        matching_rule = self.find_matching_rule(curr_norm, list_price, cat_norm)
        if matching_rule:
            rule_id = matching_rule.get("id")
            mode = matching_rule.get("calculation_mode", "RATIO_RATE")
            if mode == "FIXED_REWARD":
                fixed_bdt = Decimal(str(matching_rule.get("fixed_reward_bdt", base_rate)))
                return fixed_bdt.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ratio, rule_id
            elif mode == "MULTIPLIER":
                mul = Decimal(str(matching_rule.get("multiplier", "1.0")))
                res = ((list_price / ratio) * base_rate * mul).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                return res, ratio, rule_id

        # Standard calculation
        reward_bdt = ((list_price / ratio) * base_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return reward_bdt, ratio, None

    # -------------------------------------------------------------------------
    # 4. CONFIGURATION HISTORY
    # -------------------------------------------------------------------------

    def get_history(self, limit: int = 50, config_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """Retrieves audit trail of configuration changes."""
        history = []
        if self.audit_service and hasattr(self.audit_service, "list_logs"):
            try:
                logs = self.audit_service.list_logs(limit=limit * 2)
                for l in logs:
                    act = str(l.get("action", ""))
                    if act in (
                        "ADD_CURRENCY", "UPDATE_CURRENCY", "TOGGLE_CURRENCY", "DELETE_CURRENCY",
                        "UPDATE_REWARD_RATE", "TOGGLE_REWARD_TYPE", "UPDATE_RATE",
                        "ADD_PRICING_RULE", "UPDATE_PRICING_RULE", "TOGGLE_PRICING_RULE", "DELETE_PRICING_RULE"
                    ):
                        if config_type and config_type.upper() not in act:
                            continue
                        history.append(l)
                        if len(history) >= limit:
                            break
            except Exception as e:
                logger.warning("Failed to fetch audit logs for pricing history: %s", e)
        return history
