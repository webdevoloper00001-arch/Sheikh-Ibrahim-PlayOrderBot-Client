"""
Global configuration, settings service, and audit integration for PlayOrderBot.

Provides centralized management for runtime-dynamic operational settings,
validation schemas, versioning, and authoritative audit logging.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, List, Optional, Tuple, Union
from app.database.connection import Database

logger = logging.getLogger("PlayOrderBot.Services.Settings")


# -----------------------------------------------------------------------------
# Authoritative Settings Schema & Classification Registry
# -----------------------------------------------------------------------------


from decimal import Decimal, InvalidOperation
import zoneinfo

COMMON_PURCHASE_START_KEY: str = "common_purchase_start_time"
INTENDED_COMMON_PURCHASE_START_ISO: str = "2026-11-17T13:00:00+06:00"
INTENDED_COMMON_PURCHASE_START_UTC: str = "2026-11-17T07:00:00Z"

DEFAULT_RATES: Dict[str, Decimal] = {
    "rate_coupon_bdt": Decimal("60.00"),
    "rate_coupon_usd": Decimal("60.00"),
    "rate_coupon_gbp": Decimal("60.00"),
    "rate_coupon_hkd": Decimal("60.00"),
    "rate_coupon_chf": Decimal("60.00"),
    "rate_coupon_sar": Decimal("60.00"),
    "rate_coupon_eur": Decimal("60.00"),
    "rate_coupon_jpy": Decimal("60.00"),
    "rate_coupon_aud": Decimal("60.00"),
    "rate_gpc_bdt": Decimal("80.00"),
    "rate_usa_gpc_usd": Decimal("80.00"),
    "rate_uk_gpc_gbp": Decimal("80.00"),
    "rate_hk_gpc_hkd": Decimal("80.00"),
    "rate_chf_gpc_chf": Decimal("80.00"),
    "rate_sar_gpc_sar": Decimal("80.00"),
    "rate_eur_gpc_eur": Decimal("80.00"),
    "rate_jpy_gpc_jpy": Decimal("80.00"),
    "rate_aud_gpc_aud": Decimal("80.00"),
}

RATE_ALIAS_MAP: Dict[str, str] = {
    "rate_coupon_bdt": "rate_coupon_bdt",
    "rate_coupon": "rate_coupon_bdt",
    "coupon": "rate_coupon_bdt",
    "profile_rate_coupon_bdt": "rate_coupon_bdt",
    "rate_coupon_usd": "rate_coupon_bdt",
    "rate_coupon_gbp": "rate_coupon_gbp",
    "rate_coupon_hkd": "rate_coupon_hkd",
    "rate_coupon_chf": "rate_coupon_chf",
    "rate_coupon_sar": "rate_coupon_sar",
    "rate_coupon_eur": "rate_coupon_eur",
    "rate_coupon_jpy": "rate_coupon_jpy",
    "rate_coupon_aud": "rate_coupon_aud",
    "rate_gpc_bdt": "rate_gpc_bdt",
    "rate_gpc": "rate_gpc_bdt",
    "gpc": "rate_gpc_bdt",
    "profile_rate_gpc_bdt": "rate_gpc_bdt",
    "rate_usa_gpc_usd": "rate_gpc_bdt",
    "rate_uk_gpc_gbp": "rate_uk_gpc_gbp",
    "rate_hk_gpc_hkd": "rate_hk_gpc_hkd",
    "rate_chf_gpc_chf": "rate_chf_gpc_chf",
    "rate_sar_gpc_sar": "rate_sar_gpc_sar",
    "rate_eur_gpc_eur": "rate_eur_gpc_eur",
    "rate_jpy_gpc_jpy": "rate_jpy_gpc_jpy",
    "rate_aud_gpc_aud": "rate_aud_gpc_aud",
    "rate_coupon_usd_bdt": "rate_coupon_bdt",
    "rate_coupon_gbp_bdt": "rate_coupon_gbp",
    "rate_coupon_hkd_bdt": "rate_coupon_hkd",
    "rate_coupon_chf_bdt": "rate_coupon_chf",
    "rate_coupon_sar_bdt": "rate_coupon_sar",
    "rate_coupon_eur_bdt": "rate_coupon_eur",
    "rate_coupon_jpy_bdt": "rate_coupon_jpy",
    "rate_coupon_aud_bdt": "rate_coupon_aud",
    "rate_gpc_usd_bdt": "rate_gpc_bdt",
    "rate_gpc_gbp_bdt": "rate_uk_gpc_gbp",
    "rate_gpc_hkd_bdt": "rate_hk_gpc_hkd",
    "rate_gpc_chf_bdt": "rate_chf_gpc_chf",
    "rate_gpc_sar_bdt": "rate_sar_gpc_sar",
    "rate_gpc_eur_bdt": "rate_eur_gpc_eur",
    "rate_gpc_jpy_bdt": "rate_jpy_gpc_jpy",
    "rate_gpc_aud_bdt": "rate_aud_gpc_aud",
    "rate_gpc_usd": "rate_gpc_bdt",
    "rate_gpc_gbp": "rate_uk_gpc_gbp",
    "rate_gpc_hkd": "rate_hk_gpc_hkd",
    "rate_gpc_chf": "rate_chf_gpc_chf",
    "rate_gpc_sar": "rate_sar_gpc_sar",
    "rate_gpc_eur": "rate_eur_gpc_eur",
    "rate_gpc_jpy": "rate_jpy_gpc_jpy",
    "rate_gpc_aud": "rate_aud_gpc_aud",
}

SETTING_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    # 1. Operational & Availability Settings
    "maintenance_mode": {
        "key": "maintenance_mode",
        "display_name": "Maintenance Mode",
        "description": "Temporarily pause user order submissions and withdrawals for system maintenance.",
        "category": "operations",
        "data_type": "boolean",
        "runtime_behavior": "runtime_dynamic",
        "default": "false",
        "is_read_only": False,
    },
    "enable_order_submission": {
        "key": "enable_order_submission",
        "display_name": "Order Submissions",
        "description": "Allow regular users to submit new Google Play purchase orders.",
        "category": "features",
        "data_type": "boolean",
        "runtime_behavior": "runtime_dynamic",
        "default": "true",
        "is_read_only": False,
    },
    "enable_withdrawals": {
        "key": "enable_withdrawals",
        "display_name": "Withdrawal Requests",
        "description": "Allow verified users to initiate payout withdrawal requests.",
        "category": "features",
        "data_type": "boolean",
        "runtime_behavior": "runtime_dynamic",
        "default": "true",
        "is_read_only": False,
    },

    # 2. Financial & Withdrawal Limits (Integer Paisa)
    "min_payout_bdt_paisa": {
        "key": "min_payout_bdt_paisa",
        "display_name": "Minimum Withdrawal (Paisa)",
        "description": "Minimum single withdrawal threshold in paisa (e.g. 5000 paisa = 50.00 BDT).",
        "category": "limits",
        "data_type": "integer",
        "runtime_behavior": "runtime_dynamic",
        "default": "5000",
        "min_value": 1000,       # 10.00 BDT
        "max_value": 5000000,    # 50,000.00 BDT
        "is_read_only": False,
    },
    "max_payout_bdt_paisa": {
        "key": "max_payout_bdt_paisa",
        "display_name": "Maximum Withdrawal (Paisa)",
        "description": "Maximum single withdrawal threshold in paisa (e.g. 2500000 paisa = 25,000.00 BDT).",
        "category": "limits",
        "data_type": "integer",
        "runtime_behavior": "runtime_dynamic",
        "default": "2500000",
        "min_value": 1000,       # 10.00 BDT
        "max_value": 10000000,   # 100,000.00 BDT
        "is_read_only": False,
    },

    # 3. Operational Rates & Rewards
    "default_reward_bdt_paisa": {
        "key": "default_reward_bdt_paisa",
        "display_name": "Default Order Reward (Paisa)",
        "description": "Cash reward credited per verified order in paisa (e.g. 6000 paisa = 60.00 BDT).",
        "category": "rates",
        "data_type": "integer",
        "runtime_behavior": "runtime_dynamic",
        "default": "6000",
        "min_value": 0,
        "max_value": 500000,     # 5,000.00 BDT
        "is_read_only": False,
    },
    "rate_gpc_bdt": {
        "key": "rate_gpc_bdt",
        "display_name": "GPC Rate (BDT)",
        "description": "Authoritative rate in BDT for Google Play Card (GPC) orders. Drives user profile display, bot rates, and operational reward credits.",
        "category": "rates",
        "data_type": "integer",
        "runtime_behavior": "runtime_dynamic",
        "default": "80",
        "min_value": 1,
        "max_value": 1000,
        "is_read_only": False,
    },
    "rate_coupon_bdt": {
        "key": "rate_coupon_bdt",
        "display_name": "Coupon Rate (BDT)",
        "description": "Authoritative rate in BDT for Coupon orders. Drives user profile display, bot rates, and operational reward credits.",
        "category": "rates",
        "data_type": "integer",
        "runtime_behavior": "runtime_dynamic",
        "default": "60",
        "min_value": 1,
        "max_value": 1000,
        "is_read_only": False,
    },
    "binance_usdt_bdt_rate": {
        "key": "binance_usdt_bdt_rate",
        "display_name": "Binance USDT/BDT Rate",
        "description": "USDT to BDT conversion rate for Binance payouts.",
        "category": "rates",
        "data_type": "float",
        "runtime_behavior": "runtime_dynamic",
        "default": "129",
        "min_value": 1.0,
        "max_value": 500.0,
        "is_read_only": False,
    },
    "default_usd_bdt_rate": {
        "key": "default_usd_bdt_rate",
        "display_name": "Reference USD/BDT Rate",
        "description": "Reference currency conversion rate from USD to BDT.",
        "category": "rates",
        "data_type": "float",
        "runtime_behavior": "runtime_dynamic",
        "default": "60.0",
        "min_value": 1.0,
        "max_value": 500.0,
        "is_read_only": False,
    },
    "commission_rate_percent": {
        "key": "commission_rate_percent",
        "display_name": "Commission Rate (%)",
        "description": "Operational platform fee percentage (0-100%).",
        "category": "rates",
        "data_type": "float",
        "runtime_behavior": "runtime_dynamic",
        "default": "0",
        "min_value": 0.0,
        "max_value": 100.0,
        "is_read_only": False,
    },

    # 4. Security & Session Settings (Restart-Required)
    "session_idle_timeout_seconds": {
        "key": "session_idle_timeout_seconds",
        "display_name": "Admin Session Idle Timeout (Seconds)",
        "description": "Inactivity idle timeout for admin web dashboard sessions.",
        "category": "system",
        "data_type": "integer",
        "runtime_behavior": "restart_required",
        "default": "604800",
        "min_value": 300,
        "max_value": 7776000,
        "is_read_only": False,
    },
    "password_max_attempts": {
        "key": "password_max_attempts",
        "display_name": "Admin Password Max Attempts",
        "description": "Consecutive failed password attempts before temporary security lockout.",
        "category": "system",
        "data_type": "integer",
        "runtime_behavior": "restart_required",
        "default": "5",
        "min_value": 3,
        "max_value": 20,
        "is_read_only": False,
    },
    "password_lockout_seconds": {
        "key": "password_lockout_seconds",
        "display_name": "Password Lockout Duration (Seconds)",
        "description": "Duration in seconds of administrator lockout after exceeding max attempts.",
        "category": "system",
        "data_type": "integer",
        "runtime_behavior": "restart_required",
        "default": "60",
        "min_value": 30,
        "max_value": 3600,
        "is_read_only": False,
    },

    # 5. Fixed Business Rules & Infrastructure (Deployment-Required / Read-Only)
    "gpc_coupon_threshold_usd": {
        "key": "gpc_coupon_threshold_usd",
        "display_name": "GPC / Coupon Price Boundary (USD)",
        "description": "Fixed business rule: Absolute price difference <= USD 0.20 is GPC, otherwise Coupon.",
        "category": "system",
        "data_type": "float",
        "runtime_behavior": "deployment_required",
        "default": "0.20",
        "is_read_only": True,
    },
    "order_eligibility_days": {
        "key": "order_eligibility_days",
        "display_name": "Order Eligibility Window (Days)",
        "description": "Fixed business rule: 60-day / 2 calendar months purchase eligibility with month-end clamping.",
        "category": "system",
        "data_type": "integer",
        "runtime_behavior": "deployment_required",
        "default": "60",
        "is_read_only": True,
    },
    "currency_code": {
        "key": "currency_code",
        "display_name": "Accounting Base Currency",
        "description": "Fixed system currency for balance calculations (BDT / paisa).",
        "category": "system",
        "data_type": "string",
        "runtime_behavior": "deployment_required",
        "default": "BDT",
        "is_read_only": True,
    },
}


class SettingsService:
    """
    Authoritative operational settings manager for PlayOrderBot.
    Provides schema-driven validation, versioning, runtime dynamic refresh,
    and institutional audit logging integration.
    """

    _runtime_settings: Dict[str, str] = {
        k: str(v["default"]) for k, v in SETTING_DEFINITIONS.items()
    }

    def __init__(self, db: Optional[Database] = None, firestore_repo: Optional[Any] = None) -> None:
        self.db = db
        self.firestore_repo = firestore_repo

    # -------------------------------------------------------------------------
    # BASIC ACCESSORS (100% Backward Compatible)
    # -------------------------------------------------------------------------

    def _get_rate_candidates(self, key: str) -> List[str]:
        canon = RATE_ALIAS_MAP.get(key)
        candidates: List[str] = [key]
        if canon and canon != key:
            candidates.append(canon)
        if canon in ("rate_usa_gpc_usd", "rate_gpc_bdt") or key in ("rate_usa_gpc_usd", "rate_gpc_bdt", "profile_rate_gpc_bdt", "rate_gpc", "gpc"):
            for k in ("rate_gpc_bdt", "rate_usa_gpc_usd", "profile_rate_gpc_bdt", "rate_gpc"):
                if k not in candidates:
                    candidates.append(k)
        elif canon in ("rate_coupon_usd", "rate_coupon_bdt") or key in ("rate_coupon_usd", "rate_coupon_bdt", "profile_rate_coupon_bdt", "rate_coupon", "coupon"):
            for k in ("rate_coupon_bdt", "rate_coupon_usd", "profile_rate_coupon_bdt", "rate_coupon"):
                if k not in candidates:
                    candidates.append(k)
        return candidates

    def get(self, key: str, default: str = "") -> str:
        """Reads setting string value with prioritized fallback and alias resolution."""
        candidates = self._get_rate_candidates(key) if (key in RATE_ALIAS_MAP or key in DEFAULT_RATES or "rate" in key) else [key]

        if self.firestore_repo is not None:
            for ck in candidates:
                try:
                    v = self.firestore_repo.get_setting(ck)
                    if v is not None and str(v).strip():
                        return str(v)
                except Exception:
                    pass

        if self.db is None:
            for ck in candidates:
                if ck in self._runtime_settings and self._runtime_settings[ck] is not None:
                    return str(self._runtime_settings[ck])
            return default

        try:
            with self.db.get_connection() as conn:
                for ck in candidates:
                    cursor = conn.execute(
                        "SELECT value FROM settings WHERE key = ?;",
                        (ck,),
                    )
                    row = cursor.fetchone()
                    if row and row["value"]:
                        return str(row["value"])
        except Exception:
            pass

        for ck in candidates:
            if ck in self._runtime_settings and self._runtime_settings[ck] is not None:
                return str(self._runtime_settings[ck])

        return default

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.get(key, str(default)))
        except ValueError:
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get(key, str(default)))
        except ValueError:
            return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        val = self.get(key, "true" if default else "false").lower()
        return val in ("true", "1", "yes", "on")

    def set(
        self,
        key: str,
        value: str,
        updated_by: str = "SYSTEM",
        version: Optional[int] = None,
        reason: Optional[str] = None,
    ) -> None:
        """Stores raw setting string value across runtime cache, Firestore, and SQLite."""
        if key == COMMON_PURCHASE_START_KEY and self.is_common_purchase_start_time_locked():
            raise ValueError("Permanently locked: Modifying common_purchase_start_time is strictly forbidden.")

        canon = RATE_ALIAS_MAP.get(key, key)
        if key in RATE_ALIAS_MAP or key in DEFAULT_RATES or "rate" in key:
            if canon in ("rate_usa_gpc_usd", "rate_gpc_bdt") or key in ("rate_usa_gpc_usd", "rate_gpc_bdt", "profile_rate_gpc_bdt", "rate_gpc", "gpc"):
                sync_keys = ["rate_gpc_bdt", "rate_usa_gpc_usd", "profile_rate_gpc_bdt", "rate_gpc", "rate_usa_gpc_usd_bdt", "rate_gpc_usd_bdt", "rate_gpc_usd", "gpc", key]
            elif canon in ("rate_coupon_usd", "rate_coupon_bdt") or key in ("rate_coupon_usd", "rate_coupon_bdt", "profile_rate_coupon_bdt", "rate_coupon", "coupon"):
                sync_keys = ["rate_coupon_bdt", "rate_coupon_usd", "profile_rate_coupon_bdt", "rate_coupon", "rate_coupon_usd_bdt", "coupon", key]
            else:
                sync_keys = list(set([k for k, target in RATE_ALIAS_MAP.items() if target == canon] + [canon, key]))
        else:
            sync_keys = [key]

        # De-duplicate while preserving order
        unique_sync_keys = list(dict.fromkeys(sync_keys))

        for s_key in unique_sync_keys:
            self._runtime_settings[s_key] = str(value)

        # Synchronize pricing service reward_rates_config if setting GPC/Coupon
        if any(k in ("rate_gpc_bdt", "rate_coupon_bdt") for k in unique_sync_keys):
            try:
                import json
                raw_cfg = self._runtime_settings.get("reward_rates_config")
                if not raw_cfg:
                    raw_cfg = self.get("reward_rates_config", "")
                cfg_obj = json.loads(raw_cfg) if raw_cfg else {}
                changed = False
                if any(k in ("rate_gpc_bdt", "rate_usa_gpc_usd") for k in unique_sync_keys):
                    if "GPC" not in cfg_obj:
                        cfg_obj["GPC"] = {"status": "ACTIVE", "name": "Google Play Card (GPC)"}
                    cfg_obj["GPC"]["rate_bdt"] = str(value)
                    changed = True
                if any(k in ("rate_coupon_bdt", "rate_coupon_usd") for k in unique_sync_keys):
                    if "Coupon" not in cfg_obj:
                        cfg_obj["Coupon"] = {"status": "ACTIVE", "name": "In-App Coupon"}
                    cfg_obj["Coupon"]["rate_bdt"] = str(value)
                    changed = True
                if changed:
                    self._runtime_settings["reward_rates_config"] = json.dumps(cfg_obj)
                    if self.firestore_repo is not None:
                        try:
                            self.firestore_repo.set_setting("reward_rates_config", json.dumps(cfg_obj))
                        except Exception:
                            pass
                    if self.db is not None:
                        try:
                            with self.db.transaction() as conn:
                                conn.execute(
                                    """
                                    INSERT INTO settings (key, value, updated_by, updated_at)
                                    VALUES ('reward_rates_config', ?, ?, CURRENT_TIMESTAMP)
                                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP;
                                    """,
                                    (json.dumps(cfg_obj), updated_by),
                                )
                        except Exception:
                            pass
            except Exception as e:
                logger.debug("Failed syncing reward_rates_config in settings_service.set: %s", e)

        if self.firestore_repo is not None:
            try:
                for s_key in unique_sync_keys:
                    self.firestore_repo.set_setting(
                        s_key,
                        value,
                        updated_by=updated_by,
                        version=version,
                        reason=reason,
                    )
            except Exception as exc:
                logger.warning("Failed to persist setting in firestore_repo: %s", exc)

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    for s_key in unique_sync_keys:
                        conn.execute(
                            """
                            INSERT INTO settings (key, value, updated_by, updated_at)
                            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                            ON CONFLICT(key) DO UPDATE SET
                                value = excluded.value,
                                updated_by = excluded.updated_by,
                                updated_at = CURRENT_TIMESTAMP;
                            """,
                            (s_key, str(value), updated_by),
                        )
            except Exception as exc:
                logger.warning("Failed to persist setting in SQLite db: %s", exc)

    def is_maintenance_mode(self) -> bool:
        return self.get_bool("maintenance_mode", False)

    def is_order_submission_enabled(self) -> bool:
        """Returns True if order submissions are allowed (maintenance mode must also be False)."""
        if self.is_maintenance_mode():
            return False
        return self.get_bool("enable_order_submission", True)

    def is_withdrawals_enabled(self) -> bool:
        """Returns True if withdrawals are allowed (maintenance mode must also be False)."""
        if self.is_maintenance_mode():
            return False
        return self.get_bool("enable_withdrawals", True)

    def get_all(self) -> Dict[str, str]:
        """Returns all system settings as key-value string dictionary."""
        res = dict(self._runtime_settings)
        if self.firestore_repo is not None:
            try:
                res.update(self.firestore_repo.get_all_settings())
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute("SELECT key, value FROM settings;")
                    for r in cursor.fetchall():
                        res[r["key"]] = str(r["value"])
            except Exception:
                pass
        return res

    # -------------------------------------------------------------------------
    # SCHEMA VALIDATION & METADATA
    # -------------------------------------------------------------------------

    @classmethod
    def get_definitions(cls) -> Dict[str, Dict[str, Any]]:
        """Returns copy of authoritative setting definitions dictionary."""
        return {k: dict(v) for k, v in SETTING_DEFINITIONS.items()}

    def validate_setting(self, key: str, value: Any) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Validates setting key and value against authoritative schema.
        Returns: (is_valid, error_message, normalized_string_value)
        """
        clean_key = str(key).strip()
        # Backward-compatible alias normalization to single authoritative keys
        if clean_key in ("profile_rate_gpc_bdt", "rate_usa_gpc_usd", "rate_gpc", "gpc"):
            clean_key = "rate_gpc_bdt"
        elif clean_key in ("profile_rate_coupon_bdt", "rate_coupon_usd", "rate_coupon", "coupon"):
            clean_key = "rate_coupon_bdt"

        defn = SETTING_DEFINITIONS.get(clean_key)
        if not defn:
            return False, f"Unknown or unsupported setting key '{clean_key}'.", None

        if defn.get("is_read_only", False):
            return False, f"Setting '{clean_key}' is a fixed business rule / deployment configuration and cannot be modified via Live Settings.", None

        data_type = defn.get("data_type", "string")

        # 1. Boolean validation
        if data_type == "boolean":
            if isinstance(value, bool):
                return True, None, "true" if value else "false"
            val_str = str(value).strip().lower()
            if val_str in ("true", "1", "yes", "on"):
                return True, None, "true"
            if val_str in ("false", "0", "no", "off"):
                return True, None, "false"
            return False, f"Setting '{clean_key}' requires a boolean value (true/false). Got '{value}'.", None

        # 2. Integer validation
        if data_type == "integer":
            try:
                val_int = int(str(value).strip())
            except (ValueError, TypeError):
                return False, f"Setting '{clean_key}' requires a valid integer value. Got '{value}'.", None

            min_val = defn.get("min_value")
            if min_val is not None and val_int < min_val:
                return False, f"Setting '{clean_key}' value {val_int} is below the allowed minimum of {min_val}.", None

            max_val = defn.get("max_value")
            if max_val is not None and val_int > max_val:
                return False, f"Setting '{clean_key}' value {val_int} exceeds the allowed maximum of {max_val}.", None

            return True, None, str(val_int)

        # 3. Float validation
        if data_type == "float":
            try:
                val_flt = float(str(value).strip())
            except (ValueError, TypeError):
                return False, f"Setting '{clean_key}' requires a valid numeric/float value. Got '{value}'.", None

            min_val = defn.get("min_value")
            if min_val is not None and val_flt < min_val:
                return False, f"Setting '{clean_key}' value {val_flt} is below the allowed minimum of {min_val}.", None

            max_val = defn.get("max_value")
            if max_val is not None and val_flt > max_val:
                return False, f"Setting '{clean_key}' value {val_flt} exceeds the allowed maximum of {max_val}.", None

            return True, None, str(val_flt)

        # 4. String validation
        val_str = str(value).strip()
        if not val_str:
            return False, f"Setting '{clean_key}' cannot be empty.", None

        return True, None, val_str

    def get_setting_with_metadata(self, key: str) -> Optional[Dict[str, Any]]:
        """
        Retrieves full setting object with metadata schema, current value,
        typed value, updated timestamp, and version.
        """
        clean_key = str(key).strip()
        # Backward-compatible alias normalization to single authoritative keys
        if clean_key in ("profile_rate_gpc_bdt", "rate_usa_gpc_usd", "rate_gpc", "gpc"):
            clean_key = "rate_gpc_bdt"
        elif clean_key in ("profile_rate_coupon_bdt", "rate_coupon_usd", "rate_coupon", "coupon"):
            clean_key = "rate_coupon_bdt"

        defn = SETTING_DEFINITIONS.get(clean_key)
        if not defn:
            return None

        raw_val = self.get(clean_key, str(defn["default"]))
        data_type = defn.get("data_type", "string")

        # Parse typed value
        typed_val: Any = raw_val
        if data_type == "boolean":
            typed_val = raw_val.lower() in ("true", "1", "yes", "on")
        elif data_type == "integer":
            try:
                typed_val = int(raw_val)
            except ValueError:
                typed_val = int(defn["default"])
        elif data_type == "float":
            try:
                typed_val = float(raw_val)
            except ValueError:
                typed_val = float(defn["default"])

        record = dict(defn)
        record["value"] = raw_val
        record["typed_value"] = typed_val

        # Enrich with stored document metadata if available
        if self.firestore_repo is not None and hasattr(self.firestore_repo, "get_setting_record"):
            try:
                doc = self.firestore_repo.get_setting_record(clean_key)
                if doc:
                    record["updated_by"] = doc.get("updated_by", "SYSTEM")
                    record["updated_at"] = doc.get("updated_at")
                    record["version"] = doc.get("version", 1)
                    if "reason" in doc:
                        record["reason"] = doc["reason"]
            except Exception:
                pass

        record.setdefault("updated_by", "SYSTEM")
        record.setdefault("updated_at", None)
        record.setdefault("version", 1)
        return record

    def get_all_with_metadata(self) -> List[Dict[str, Any]]:
        """Returns list of all registered system settings with metadata and typed values."""
        results: List[Dict[str, Any]] = []
        for key in SETTING_DEFINITIONS:
            item = self.get_setting_with_metadata(key)
            if item:
                results.append(item)
        return results

    # -------------------------------------------------------------------------
    # MUTATION WITH ATOMICITY & AUDIT TRAIL
    # -------------------------------------------------------------------------

    def update_setting(
        self,
        key: str,
        value: Any,
        updated_by: str = "SYSTEM",
        reason: str = "",
        audit_service: Optional[Any] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
        """
        Validates, persists, updates runtime cache, and logs an institutional audit event.
        Returns: (success, error_message, updated_setting_record)
        """
        is_valid, err, norm_val = self.validate_setting(key, value)
        if not is_valid or norm_val is None:
            return False, err, None

        clean_key = str(key).strip()
        if clean_key in ("profile_rate_gpc_bdt", "rate_usa_gpc_usd", "rate_gpc", "gpc"):
            clean_key = "rate_gpc_bdt"
        elif clean_key in ("profile_rate_coupon_bdt", "rate_coupon_usd", "rate_coupon", "coupon"):
            clean_key = "rate_coupon_bdt"

        # Retrieve current version to increment
        current_version = 0
        if self.firestore_repo is not None and hasattr(self.firestore_repo, "get_setting_record"):
            try:
                rec = self.firestore_repo.get_setting_record(clean_key)
                if rec and "version" in rec:
                    current_version = int(rec["version"])
            except Exception:
                pass
        new_version = current_version + 1

        # Persist setting
        self.set(
            clean_key,
            norm_val,
            updated_by=updated_by,
            version=new_version,
            reason=reason,
        )

        # Institutional Audit Logging
        if audit_service is not None:
            try:
                from app.common.audit_events import AuditEventType, AuditEventCategory
                actor_tid = None
                try:
                    if str(updated_by).isdigit():
                        actor_tid = int(updated_by)
                    elif str(updated_by).startswith("telegram:"):
                        actor_tid = int(updated_by.split(":", 1)[1])
                except (ValueError, TypeError):
                    pass

                audit_service.log(
                    actor_telegram_id=actor_tid,
                    actor_id=str(updated_by),
                    action=AuditEventType.SETTINGS_UPDATED,
                    category=AuditEventCategory.SYSTEM_AND_CONFIGURATION,
                    entity_type="setting",
                    entity_id=clean_key,
                    details={
                        "setting_key": clean_key,
                        "previous_value": prev_val,
                        "new_value": norm_val,
                        "version": new_version,
                        "reason": str(reason).strip() if reason else "Live settings update",
                    },
                    ip_address=ip_address,
                    user_agent=user_agent,
                    status="SUCCESS",
                )
            except Exception as audit_exc:
                logger.warning("Failed to record settings audit log: %s", audit_exc)

        updated_record = self.get_setting_with_metadata(clean_key)
        return True, None, updated_record

    def update_many(
        self,
        settings_map: Dict[str, Any],
        updated_by: str = "SYSTEM",
        reason: str = "",
        audit_service: Optional[Any] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Tuple[bool, Optional[str], List[Dict[str, Any]]]:
        """
        Atomically validates all settings before applying any mutations.
        If validation fails on any single setting, zero updates are applied.
        """
        if not settings_map or not isinstance(settings_map, dict):
            return False, "Settings payload must be a non-empty dictionary.", []

        # 1. Pre-validation phase (Zero mutations applied if any fails)
        validated_pairs: List[Tuple[str, str]] = []
        for k, v in settings_map.items():
            is_valid, err, norm_val = self.validate_setting(k, v)
            if not is_valid or norm_val is None:
                return False, f"Validation failed for '{k}': {err}", []
            validated_pairs.append((k, norm_val))

        # 2. Execution phase
        updated_list: List[Dict[str, Any]] = []
        for k, norm_val in validated_pairs:
            ok, err, record = self.update_setting(
                key=k,
                value=norm_val,
                updated_by=updated_by,
                reason=reason,
                audit_service=audit_service,
                ip_address=ip_address,
                user_agent=user_agent,
            )
            if ok and record:
                updated_list.append(record)

        return True, None, updated_list

    def _resolve_rate_key(self, item_type_or_key: str, currency: Optional[str] = None) -> str:
        if currency is not None:
            cat = str(item_type_or_key).strip().upper()
            curr = str(currency).strip().upper()
            if cat == "COUPON":
                return f"rate_coupon_{curr.lower()}"
            elif cat == "GPC":
                if curr == "USD":
                    return "rate_usa_gpc_usd"
                elif curr == "GBP":
                    return "rate_uk_gpc_gbp"
                elif curr == "HKD":
                    return "rate_hk_gpc_hkd"
                elif curr == "CHF":
                    return "rate_chf_gpc_chf"
                elif curr == "SAR":
                    return "rate_sar_gpc_sar"
                elif curr == "EUR":
                    return "rate_eur_gpc_eur"
                elif curr == "JPY":
                    return "rate_jpy_gpc_jpy"
                elif curr == "AUD":
                    return "rate_aud_gpc_aud"
            return f"rate_{cat.lower()}_{curr.lower()}"
        norm = str(item_type_or_key).strip().lower()
        return RATE_ALIAS_MAP.get(norm, norm)

    def get_rate(self, item_type_or_key: str, currency: Optional[str] = None, default: Optional[Decimal] = None) -> Decimal:
        key = self._resolve_rate_key(item_type_or_key, currency)
        def_val = default if default is not None else DEFAULT_RATES.get(key, Decimal("60.00"))
        raw = self.get(key, "")
        if not raw:
            raw = self.get(f"{key}_bdt", "")
        if not raw and currency is not None:
            raw = self.get(f"rate_{str(item_type_or_key).lower()}_{str(currency).lower()}_bdt", "")
        if not raw and key in ("rate_usa_gpc_usd", "rate_gpc_bdt"):
            raw = self.get("rate_gpc_bdt", "") or self.get("rate_usa_gpc_usd", "") or self.get("profile_rate_gpc_bdt", "") or self.get("rate_gpc", "")
        if not raw and key in ("rate_coupon_usd", "rate_coupon_bdt"):
            raw = self.get("rate_coupon_bdt", "") or self.get("rate_coupon_usd", "") or self.get("profile_rate_coupon_bdt", "") or self.get("rate_coupon", "")
        if raw and str(raw).strip():
            try:
                return Decimal(str(raw).strip())
            except (InvalidOperation, ValueError):
                pass
        return Decimal(str(def_val))

    def set_rate(self, item_type_or_key: str, currency_or_rate: Any = None, rate: Any = None, updated_by: str = "ADMIN") -> Decimal:
        if rate is not None:
            key = self._resolve_rate_key(item_type_or_key, currency_or_rate)
            val = rate
        else:
            key = self._resolve_rate_key(item_type_or_key, None)
            val = currency_or_rate

        r_dec = Decimal(str(val).strip())
        if r_dec <= Decimal("0"):
            raise ValueError("Rate must be positive")
        self.set(key, str(r_dec), updated_by=updated_by)
        self.set(f"{key}_bdt", str(r_dec), updated_by=updated_by)
        if key in ("rate_usa_gpc_usd", "rate_gpc_bdt"):
            self.set("rate_gpc_bdt", str(r_dec), updated_by=updated_by)
            self.set("rate_usa_gpc_usd", str(r_dec), updated_by=updated_by)
            self.set("profile_rate_gpc_bdt", str(r_dec), updated_by=updated_by)
        elif key in ("rate_coupon_usd", "rate_coupon_bdt"):
            self.set("rate_coupon_bdt", str(r_dec), updated_by=updated_by)
            self.set("rate_coupon_usd", str(r_dec), updated_by=updated_by)
            self.set("profile_rate_coupon_bdt", str(r_dec), updated_by=updated_by)
        return r_dec

    def get_all_rates(self) -> Dict[str, Any]:
        res: Dict[str, Any] = {}
        for k in DEFAULT_RATES:
            res[k] = self.get_rate(k)
        res["COUPON"] = {
            "USD": float(res.get("rate_coupon_usd", 60.0)),
            "GBP": float(res.get("rate_coupon_gbp", 60.0)),
            "HKD": float(res.get("rate_coupon_hkd", 60.0)),
            "CHF": float(res.get("rate_coupon_chf", 60.0)),
            "SAR": float(res.get("rate_coupon_sar", 60.0)),
            "EUR": float(res.get("rate_coupon_eur", 60.0)),
            "JPY": float(res.get("rate_coupon_jpy", 60.0)),
            "AUD": float(res.get("rate_coupon_aud", 60.0)),
        }
        res["GPC"] = {
            "USD": float(res.get("rate_usa_gpc_usd", 80.0)),
            "GBP": float(res.get("rate_uk_gpc_gbp", 80.0)),
            "HKD": float(res.get("rate_hk_gpc_hkd", 80.0)),
            "CHF": float(res.get("rate_chf_gpc_chf", 80.0)),
            "SAR": float(res.get("rate_sar_gpc_sar", 80.0)),
            "EUR": float(res.get("rate_eur_gpc_eur", 80.0)),
            "JPY": float(res.get("rate_jpy_gpc_jpy", 80.0)),
            "AUD": float(res.get("rate_aud_gpc_aud", 80.0)),
        }
        return res

    def get_or_init_eligibility_start_timestamp(self) -> datetime:
        key = "eligibility_start_timestamp"
        existing = self.get(key, "")
        if existing and str(existing).strip():
            try:
                return datetime.fromisoformat(str(existing).strip())
            except Exception:
                pass

        try:
            dhaka_tz = zoneinfo.ZoneInfo("Asia/Dhaka")
        except Exception:
            dhaka_tz = timezone(timedelta(hours=6))

        now_dhaka = datetime.now(dhaka_tz)
        now_dhaka_str = now_dhaka.isoformat()

        if self.firestore_repo is not None:
            try:
                if hasattr(self.firestore_repo, "get_or_init_setting"):
                    val = self.firestore_repo.get_or_init_setting(key, now_dhaka_str, updated_by="SYSTEM_INIT")
                    self._runtime_settings[key] = str(val)
                    return datetime.fromisoformat(str(val))
            except Exception as exc:
                logger.warning("Firestore get_or_init_setting error: %s", exc)

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, 'SYSTEM_INIT', CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO NOTHING;
                        """,
                        (key, now_dhaka_str),
                    )
                    row = conn.execute("SELECT value FROM settings WHERE key = ?;", (key,)).fetchone()
                    if row and row["value"]:
                        val = str(row["value"])
                        self._runtime_settings[key] = val
                        return datetime.fromisoformat(val)
            except Exception as exc:
                logger.warning("DB get_or_init_setting error: %s", exc)

        if key not in self._runtime_settings:
            self._runtime_settings[key] = now_dhaka_str
        return datetime.fromisoformat(self._runtime_settings[key])

    def get_common_purchase_start_time_raw(self) -> Optional[str]:
        """Returns the raw ISO string for common_purchase_start_time or None if unconfigured."""
        val = self.get(COMMON_PURCHASE_START_KEY, "")
        if val and str(val).strip():
            return str(val).strip()
        return None

    def get_common_purchase_start_time(self) -> Optional[datetime]:
        """
        Returns the parsed timezone-aware datetime for common_purchase_start_time.
        Returns None if unconfigured or invalid.
        """
        raw = self.get_common_purchase_start_time_raw()
        if not raw:
            return None
        try:
            cleaned = raw.replace("Z", "+00:00")
            dt = datetime.fromisoformat(cleaned)
            if dt.tzinfo is None:
                try:
                    dhaka_tz = zoneinfo.ZoneInfo("Asia/Dhaka")
                except Exception:
                    dhaka_tz = timezone(timedelta(hours=6))
                dt = dt.replace(tzinfo=dhaka_tz)
            return dt
        except Exception as exc:
            logger.error("Failed to parse common_purchase_start_time '%s': %s", raw, exc)
            return None

    def is_common_purchase_start_time_locked(self) -> bool:
        """Returns True if common_purchase_start_time is configured and permanently locked."""
        return self.get_common_purchase_start_time_raw() is not None

    def initialize_common_purchase_start_time(
        self,
        admin_id: int = 0,
        iso_timestamp: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[datetime]]:
        """
        Atomically initializes the one-time global common_purchase_start_time.
        Once initialized, backend permanently locks this setting against all modifications.
        """
        if self.is_common_purchase_start_time_locked():
            return (
                False,
                "PERMANENTLY_LOCKED: Common purchase start date/time has already been initialized and cannot be modified.",
                self.get_common_purchase_start_time(),
            )

        target_iso = (iso_timestamp or INTENDED_COMMON_PURCHASE_START_ISO).strip()
        try:
            cleaned = target_iso.replace("Z", "+00:00")
            parsed_dt = datetime.fromisoformat(cleaned)
            if parsed_dt.tzinfo is None:
                try:
                    dhaka_tz = zoneinfo.ZoneInfo("Asia/Dhaka")
                except Exception:
                    dhaka_tz = timezone(timedelta(hours=6))
                parsed_dt = parsed_dt.replace(tzinfo=dhaka_tz)
        except Exception as exc:
            return False, f"INVALID_TIMESTAMP: Invalid ISO timestamp '{target_iso}': {exc}", None

        # 1. Atomic Firestore persistence
        if self.firestore_repo is not None:
            try:
                if hasattr(self.firestore_repo, "init_setting_atomic"):
                    created, actual_val = self.firestore_repo.init_setting_atomic(
                        COMMON_PURCHASE_START_KEY,
                        target_iso,
                        updated_by=f"ADMIN_{admin_id}",
                    )
                    if not created:
                        self._runtime_settings[COMMON_PURCHASE_START_KEY] = str(actual_val)
                        return (
                            False,
                            "PERMANENTLY_LOCKED: Setting was concurrently initialized and is permanently locked.",
                            self.get_common_purchase_start_time(),
                        )
                elif hasattr(self.firestore_repo, "get_or_init_setting"):
                    actual_val = self.firestore_repo.get_or_init_setting(
                        COMMON_PURCHASE_START_KEY,
                        target_iso,
                        updated_by=f"ADMIN_{admin_id}",
                    )
                    if actual_val != target_iso:
                        self._runtime_settings[COMMON_PURCHASE_START_KEY] = str(actual_val)
                        return (
                            False,
                            "PERMANENTLY_LOCKED: Setting was concurrently initialized and is permanently locked.",
                            self.get_common_purchase_start_time(),
                        )
            except Exception as exc:
                logger.error("Firestore init_setting_atomic error: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}", None

        # 2. Atomic SQLite persistence
        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO NOTHING;
                        """,
                        (COMMON_PURCHASE_START_KEY, target_iso, f"ADMIN_{admin_id}"),
                    )
                    if cursor.rowcount == 0:
                        row = conn.execute("SELECT value FROM settings WHERE key = ?;", (COMMON_PURCHASE_START_KEY,)).fetchone()
                        actual_val = str(row["value"]) if row else target_iso
                        self._runtime_settings[COMMON_PURCHASE_START_KEY] = actual_val
                        return (
                            False,
                            "PERMANENTLY_LOCKED: Setting was concurrently initialized and is permanently locked.",
                            self.get_common_purchase_start_time(),
                        )
            except Exception as exc:
                logger.error("DB init common_purchase_start_time error: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}", None

        self._runtime_settings[COMMON_PURCHASE_START_KEY] = target_iso
        return True, "SUCCESS", self.get_common_purchase_start_time()

    def get_or_init_common_purchase_start_time(self) -> Optional[datetime]:
        """
        Atomically ensures common_purchase_start_time exists in Firestore/DB.
        If it already exists, reads and returns it without modifying.
        If it does not exist, initializes it with INTENDED_COMMON_PURCHASE_START_ISO ('2026-11-17T13:00:00+06:00').
        """
        raw = self.get_common_purchase_start_time_raw()
        if raw is not None:
            return self.get_common_purchase_start_time()

        success, msg, dt = self.initialize_common_purchase_start_time(
            admin_id=0,
            iso_timestamp=INTENDED_COMMON_PURCHASE_START_ISO,
        )
        if success and dt is not None:
            return dt
        return self.get_common_purchase_start_time()






from app.services.audit_service import AuditService, normalize_actor_id
