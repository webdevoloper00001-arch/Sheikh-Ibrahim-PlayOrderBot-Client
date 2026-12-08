"""
Global configuration, settings service, and audit integration for PlayOrderBot.

Provides centralized management for runtime-dynamic operational settings,
validation schemas, versioning, and authoritative audit logging.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple, Union
from app.database.connection import Database

logger = logging.getLogger("PlayOrderBot.Services.Settings")


# -----------------------------------------------------------------------------
# Authoritative Settings Schema & Classification Registry
# -----------------------------------------------------------------------------


from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import zoneinfo

COMMON_PURCHASE_START_KEY: str = "common_purchase_start_time"
INTENDED_COMMON_PURCHASE_START_ISO: str = "2026-11-17T13:00:00+06:00"
INTENDED_COMMON_PURCHASE_START_UTC: str = "2026-11-17T07:00:00Z"

DEFAULT_RATES: Dict[str, Decimal] = {
    "rate_coupon_bdt": Decimal("70.00"),
    "rate_coupon_usd": Decimal("70.00"),
    "rate_coupon_gbp": Decimal("70.00"),
    "rate_coupon_hkd": Decimal("70.00"),
    "rate_coupon_chf": Decimal("70.00"),
    "rate_coupon_sar": Decimal("70.00"),
    "rate_coupon_eur": Decimal("70.00"),
    "rate_coupon_jpy": Decimal("70.00"),
    "rate_coupon_aud": Decimal("70.00"),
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
    "binance_usdt_bdt_rate": "binance_usdt_bdt_rate",
    "binance_rate": "binance_usdt_bdt_rate",
    "binance_usdt_rate": "binance_usdt_bdt_rate",
    "rate_binance_bdt": "binance_usdt_bdt_rate",
    "rate_binance_usdt_bdt": "binance_usdt_bdt_rate",
    "binance_rate_bdt": "binance_usdt_bdt_rate",
    "usdt_bdt_rate": "binance_usdt_bdt_rate",
    "BINANCE_USDT_BDT_RATE": "binance_usdt_bdt_rate",
}

BINANCE_RATE_ALIAS_KEYS: Tuple[str, ...] = (
    "binance_usdt_bdt_rate",
    "binance_rate",
    "binance_usdt_rate",
    "rate_binance_bdt",
    "rate_binance_usdt_bdt",
    "binance_rate_bdt",
    "usdt_bdt_rate",
    "BINANCE_USDT_BDT_RATE",
)

SETTING_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    # 0. General Bot Configuration
    "bot_display_name": {
        "key": "bot_display_name",
        "display_name": "Bot Display Name",
        "description": "Public display name of the Telegram bot and Admin Control Center. Updates dynamically across bot messages and Admin Panel without requiring a server restart.",
        "category": "general",
        "data_type": "string",
        "runtime_behavior": "runtime_dynamic",
        "default": os.getenv("BOT_DISPLAY_NAME") or os.getenv("BOT_NAME") or "PlayOrderBot",
        "is_read_only": False,
    },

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
        "description": "Cash reward credited per verified order in paisa (e.g. 7000 paisa = 70.00 BDT).",
        "category": "rates",
        "data_type": "integer",
        "runtime_behavior": "runtime_dynamic",
        "default": "7000",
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
        "default": "70",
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
        "default": "70.0",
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
        try:
            self.get_bot_display_name()
        except Exception:
            pass
        try:
            self.get_binance_usdt_rate()
        except Exception:
            pass

    def get_bot_display_name(self) -> str:
        """Returns the authoritative dynamic bot display name."""
        from config import set_bot_display_name
        val = self.get("bot_display_name") or self.get("BOT_DISPLAY_NAME")
        if val and str(val).strip():
            set_bot_display_name(str(val).strip())
            return str(val).strip()
        env_val = os.getenv("BOT_DISPLAY_NAME", "").strip() or os.getenv("BOT_NAME", "").strip() or "PlayOrderBot"
        set_bot_display_name(env_val)
        return env_val

    def get_binance_usdt_rate(self) -> Decimal:
        """Returns the authoritative live Binance USDT/BDT conversion rate as Decimal (2 decimal precision)."""
        from config import DEFAULT_BINANCE_USDT_BDT_RATE, set_binance_usdt_bdt_rate
        raw = self.get("binance_usdt_bdt_rate", "")
        if raw and str(raw).strip():
            try:
                dec = Decimal(str(raw).strip())
                if dec > Decimal("0"):
                    q = dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    set_binance_usdt_bdt_rate(q)
                    return q
            except (InvalidOperation, ValueError, TypeError):
                pass
        paisa_raw = self.get("binance_usdt_bdt_rate_paisa", "")
        if paisa_raw and str(paisa_raw).strip():
            try:
                p_int = int(Decimal(str(paisa_raw).strip()))
                if p_int > 0:
                    q = (Decimal(p_int) / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    set_binance_usdt_bdt_rate(q)
                    return q
            except (InvalidOperation, ValueError, TypeError):
                pass
        env_raw = os.getenv("BINANCE_USDT_BDT_RATE", "").strip()
        if env_raw:
            try:
                dec = Decimal(env_raw)
                if dec > Decimal("0"):
                    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            except (InvalidOperation, ValueError, TypeError):
                pass
        return DEFAULT_BINANCE_USDT_BDT_RATE

    def get_binance_usdt_rate_paisa(self) -> int:
        """Returns the authoritative Binance USDT/BDT rate in integer paisa (1 BDT = 100 paisa)."""
        rate_dec = self.get_binance_usdt_rate()
        return int((rate_dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    def get_binance_usdt_rate_display(self) -> str:
        """Returns clean display string for Binance USDT/BDT rate (e.g. '129', '125.5', '125.75')."""
        from config import format_binance_rate
        return format_binance_rate(self.get_binance_usdt_rate())

    # -------------------------------------------------------------------------
    # BASIC ACCESSORS (100% Backward Compatible)
    # -------------------------------------------------------------------------

    def _get_rate_candidates(self, key: str) -> List[str]:
        canon = RATE_ALIAS_MAP.get(key)
        candidates: List[str] = []
        k_lower = str(key or "").strip().lower()
        is_non_rate_setting = k_lower.startswith("gpc_coupon_threshold") or any(
            tok in k_lower for tok in ("threshold", "boundary", "eligibility", "enabled", "screenshot", "limit", "window", "count")
        )
        if not is_non_rate_setting and (
            canon in ("rate_usa_gpc_usd", "rate_gpc_bdt")
            or key in ("rate_usa_gpc_usd", "rate_gpc_bdt", "profile_rate_gpc_bdt", "rate_gpc", "gpc")
            or ("gpc" in k_lower and "rate" in k_lower)
        ):
            # Authoritative BDT rate candidate always evaluated first
            for k in ("rate_gpc_bdt", "rate_usa_gpc_usd", "profile_rate_gpc_bdt", "rate_gpc", key):
                if k not in candidates:
                    candidates.append(k)
        elif not is_non_rate_setting and (
            canon in ("rate_coupon_usd", "rate_coupon_bdt")
            or key in ("rate_coupon_usd", "rate_coupon_bdt", "profile_rate_coupon_bdt", "rate_coupon", "coupon")
            or ("coupon" in k_lower and "rate" in k_lower)
            or key == "default_reward_bdt_paisa"
        ):
            # Authoritative BDT rate candidate always evaluated first
            for k in ("rate_coupon_bdt", "rate_coupon_usd", "profile_rate_coupon_bdt", "rate_coupon", key):
                if k not in candidates:
                    candidates.append(k)
        elif key != "binance_usdt_bdt_rate_paisa" and (canon == "binance_usdt_bdt_rate" or key in BINANCE_RATE_ALIAS_KEYS or ("binance" in key.lower() and "rate" in key.lower() and not key.lower().endswith("_paisa"))):
            for k in BINANCE_RATE_ALIAS_KEYS:
                if k not in candidates:
                    candidates.append(k)
            if key not in candidates:
                candidates.append(key)
        else:
            candidates.append(key)
            if canon and canon != key and canon not in candidates:
                candidates.append(canon)
        return candidates

    def get(self, key: str, default: str = "") -> str:
        """Reads setting string value with prioritized fallback and alias resolution."""
        clean_k = str(key).strip()

        # Direct derivation for default_reward_bdt_paisa from authoritative rate_coupon_bdt
        if clean_k == "default_reward_bdt_paisa":
            # Check if explicit non-default paisa is stored in runtime settings
            runtime_paisa = self._runtime_settings.get("default_reward_bdt_paisa")
            if runtime_paisa is not None and str(runtime_paisa).strip() and str(runtime_paisa).strip() != "6000":
                return str(runtime_paisa).strip()

            stored_paisa = None
            if self.firestore_repo is not None:
                try:
                    v = self.firestore_repo.get_setting("default_reward_bdt_paisa")
                    if v is not None and str(v).strip():
                        stored_paisa = str(v).strip()
                except Exception:
                    pass
            if not stored_paisa and self.db is not None:
                try:
                    with self.db.get_connection() as conn:
                        cur = conn.execute("SELECT value FROM settings WHERE key = 'default_reward_bdt_paisa';")
                        r = cur.fetchone()
                        if r and r["value"]:
                            stored_paisa = str(r["value"]).strip()
                except Exception:
                    pass
            # If stored paisa is set and not stale 6000, return it
            if stored_paisa and stored_paisa != "6000":
                return stored_paisa

            # Otherwise check authoritative rate_coupon_bdt
            cpn_rate = self.get("rate_coupon_bdt", "")
            if cpn_rate and str(cpn_rate).strip():
                try:
                    return str(int(Decimal(str(cpn_rate).strip()) * 100))
                except Exception:
                    pass
            if stored_paisa:
                return stored_paisa

        if clean_k in ("bot_display_name", "bot_name"):
            candidates = ["bot_display_name", "BOT_DISPLAY_NAME", "bot_name", "BOT_NAME"]
        else:
            candidates = self._get_rate_candidates(clean_k) if (clean_k in RATE_ALIAS_MAP or clean_k in DEFAULT_RATES or "rate" in clean_k or clean_k == "default_reward_bdt_paisa") else [clean_k]

        if self.firestore_repo is not None:
            for ck in candidates:
                try:
                    v = self.firestore_repo.get_setting(ck)
                    if v is not None and str(v).strip():
                        return str(v)
                except Exception:
                    pass

        if self.db is not None:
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

        # Check reward_rates_config JSON if individual keys missed in persistent store
        is_rate_lookup = not str(key or "").strip().lower().startswith("gpc_coupon_threshold") and (
            any("coupon" in ck.lower() and "threshold" not in ck.lower() for ck in candidates)
            or any("gpc" in ck.lower() and "threshold" not in ck.lower() for ck in candidates)
        )
        if is_rate_lookup:
            cfg_raw = None
            if self.firestore_repo is not None:
                try:
                    cfg_raw = self.firestore_repo.get_setting("reward_rates_config")
                except Exception:
                    pass
            if not cfg_raw and self.db is not None:
                try:
                    with self.db.get_connection() as conn:
                        cur = conn.execute("SELECT value FROM settings WHERE key = 'reward_rates_config';")
                        r = cur.fetchone()
                        if r and r["value"]:
                            cfg_raw = str(r["value"])
                except Exception:
                    pass
            if cfg_raw:
                try:
                    import json
                    cfg_dict = json.loads(cfg_raw)
                    if any("coupon" in ck.lower() for ck in candidates) and "Coupon" in cfg_dict and "rate_bdt" in cfg_dict["Coupon"]:
                        val = str(cfg_dict["Coupon"]["rate_bdt"]).strip()
                        if val:
                            return val
                    if any("gpc" in ck.lower() for ck in candidates) and "GPC" in cfg_dict and "rate_bdt" in cfg_dict["GPC"]:
                        val = str(cfg_dict["GPC"]["rate_bdt"]).strip()
                        if val:
                            return val
                except Exception:
                    pass

        for ck in candidates:
            if ck in self._runtime_settings and self._runtime_settings[ck] is not None:
                return str(self._runtime_settings[ck])

        return default

    def get_int(self, key: str, default: int = 0) -> int:
        raw = self.get(key, str(default))
        try:
            return int(raw)
        except ValueError:
            try:
                return int(Decimal(str(raw).strip()))
            except (InvalidOperation, ValueError, TypeError):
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
        """Stores raw setting string value across runtime cache, Firestore, and SQLite with full bidirectional synchronization."""
        if key == COMMON_PURCHASE_START_KEY and self.is_common_purchase_start_time_locked():
            raise ValueError("Permanently locked: Modifying common_purchase_start_time is strictly forbidden.")

        clean_k = str(key).strip()
        val_str = str(value).strip()
        canon = RATE_ALIAS_MAP.get(clean_k, clean_k)

        # Build comprehensive sync key-value pairs
        sync_map: Dict[str, str] = {}

        clean_k_lower = clean_k.lower()
        is_non_rate_key = clean_k_lower.startswith("gpc_coupon_threshold") or any(
            tok in clean_k_lower for tok in ("threshold", "boundary", "eligibility", "enabled", "screenshot", "limit", "window", "count")
        )
        is_gpc = not is_non_rate_key and (
            canon in ("rate_usa_gpc_usd", "rate_gpc_bdt")
            or clean_k in ("rate_usa_gpc_usd", "rate_gpc_bdt", "profile_rate_gpc_bdt", "rate_gpc", "gpc")
            or ("gpc" in clean_k_lower and "rate" in clean_k_lower)
        )
        is_coupon = not is_non_rate_key and (
            canon in ("rate_coupon_usd", "rate_coupon_bdt")
            or clean_k in ("rate_coupon_usd", "rate_coupon_bdt", "profile_rate_coupon_bdt", "rate_coupon", "coupon", "default_reward_bdt_paisa")
            or ("coupon" in clean_k_lower and "rate" in clean_k_lower)
        )

        if is_coupon:
            try:
                if clean_k == "default_reward_bdt_paisa":
                    paisa_int = int(Decimal(val_str))
                    rate_dec = (Decimal(paisa_int) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                else:
                    rate_dec = Decimal(val_str).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    paisa_int = int(rate_dec * 100)
                rate_str = val_str if ("." in val_str and clean_k != "default_reward_bdt_paisa") else (str(int(rate_dec)) if rate_dec % 1 == 0 else str(rate_dec))
                paisa_str = str(paisa_int)
                rate_formatted = f"{float(rate_dec):.2f}"
            except Exception:
                rate_str = val_str
                paisa_str = "7000"
                rate_formatted = val_str

            coupon_keys = [
                "rate_coupon_bdt",
                "rate_coupon_usd",
                "profile_rate_coupon_bdt",
                "rate_coupon",
                "rate_coupon_usd_bdt",
                "coupon",
                "rate_coupon_gbp",
                "rate_coupon_hkd",
                "rate_coupon_chf",
                "rate_coupon_sar",
                "rate_coupon_eur",
                "rate_coupon_jpy",
                "rate_coupon_aud",
                clean_k,
            ]
            for ck in coupon_keys:
                sync_map[ck] = rate_str
            sync_map["default_reward_bdt_paisa"] = paisa_str
            sync_map["default_usd_bdt_rate"] = str(float(rate_dec) if 'rate_dec' in locals() else 70.0)

            # Update reward_rates_config JSON preserving GPC
            try:
                import json
                raw_cfg = self._runtime_settings.get("reward_rates_config") or self.get("reward_rates_config", "")
                cfg_obj = json.loads(raw_cfg) if raw_cfg else {}
                if "GPC" not in cfg_obj:
                    gpc_rate_cur = self._runtime_settings.get("rate_gpc_bdt", "80")
                    cfg_obj["GPC"] = {"status": "ACTIVE", "name": "Google Play Card (GPC)", "rate_bdt": str(gpc_rate_cur)}
                if "Coupon" not in cfg_obj:
                    cfg_obj["Coupon"] = {"status": "ACTIVE", "name": "In-App Coupon"}
                cfg_obj["Coupon"]["rate_bdt"] = rate_formatted
                cfg_obj["Coupon"]["status"] = cfg_obj["Coupon"].get("status", "ACTIVE")
                cfg_obj["Coupon"]["updated_at"] = datetime.now(timezone.utc).isoformat()
                cfg_obj["Coupon"]["updated_by"] = str(updated_by)
                sync_map["reward_rates_config"] = json.dumps(cfg_obj)
            except Exception as e:
                logger.debug("Failed preparing reward_rates_config for coupon in settings_service.set: %s", e)

        elif is_gpc:
            try:
                rate_dec = Decimal(val_str).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                rate_str = val_str if ("." in val_str and clean_k != "default_reward_bdt_paisa") else (str(int(rate_dec)) if rate_dec % 1 == 0 else str(rate_dec))
                rate_formatted = f"{float(rate_dec):.2f}"
            except Exception:
                rate_str = val_str
                rate_formatted = val_str

            gpc_keys = [
                "rate_gpc_bdt",
                "rate_usa_gpc_usd",
                "profile_rate_gpc_bdt",
                "rate_gpc",
                "rate_usa_gpc_usd_bdt",
                "rate_gpc_usd_bdt",
                "rate_gpc_usd",
                "gpc",
                "rate_uk_gpc_gbp",
                "rate_hk_gpc_hkd",
                "rate_chf_gpc_chf",
                "rate_sar_gpc_sar",
                "rate_eur_gpc_eur",
                "rate_jpy_gpc_jpy",
                "rate_aud_gpc_aud",
                clean_k,
            ]
            for gk in gpc_keys:
                sync_map[gk] = rate_str

            # Update reward_rates_config JSON preserving Coupon
            try:
                import json
                raw_cfg = self._runtime_settings.get("reward_rates_config") or self.get("reward_rates_config", "")
                cfg_obj = json.loads(raw_cfg) if raw_cfg else {}
                if "Coupon" not in cfg_obj:
                    cpn_rate_cur = self._runtime_settings.get("rate_coupon_bdt", "70")
                    cfg_obj["Coupon"] = {"status": "ACTIVE", "name": "In-App Coupon", "rate_bdt": str(cpn_rate_cur)}
                if "GPC" not in cfg_obj:
                    cfg_obj["GPC"] = {"status": "ACTIVE", "name": "Google Play Card (GPC)"}
                cfg_obj["GPC"]["rate_bdt"] = rate_formatted
                cfg_obj["GPC"]["status"] = cfg_obj["GPC"].get("status", "ACTIVE")
                cfg_obj["GPC"]["updated_at"] = datetime.now(timezone.utc).isoformat()
                cfg_obj["GPC"]["updated_by"] = str(updated_by)
                sync_map["reward_rates_config"] = json.dumps(cfg_obj)
            except Exception as e:
                logger.debug("Failed preparing reward_rates_config for gpc in settings_service.set: %s", e)

        elif clean_k in BINANCE_RATE_ALIAS_KEYS or clean_k == "binance_usdt_bdt_rate_paisa" or canon == "binance_usdt_bdt_rate":
            try:
                from config import format_binance_rate, set_binance_usdt_bdt_rate
                if clean_k == "binance_usdt_bdt_rate_paisa":
                    paisa_int = int(Decimal(val_str))
                    rate_dec = (Decimal(paisa_int) / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                else:
                    rate_dec = Decimal(val_str).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    paisa_int = int((rate_dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                if rate_dec <= Decimal("0"):
                    raise ValueError("Binance rate must be positive.")
                rate_str = format_binance_rate(rate_dec)
                paisa_str = str(paisa_int)
                for bk in BINANCE_RATE_ALIAS_KEYS:
                    sync_map[bk] = rate_str
                sync_map["binance_usdt_bdt_rate_paisa"] = paisa_str
                set_binance_usdt_bdt_rate(rate_dec)
            except Exception as e:
                logger.warning("Failed normalizing binance rate in settings_service.set: %s", e)
                sync_map["binance_usdt_bdt_rate"] = val_str
                sync_map[clean_k] = val_str

        elif clean_k in ("bot_display_name", "bot_name", "BOT_DISPLAY_NAME", "BOT_NAME"):
            sync_map["bot_display_name"] = val_str
            sync_map["BOT_DISPLAY_NAME"] = val_str
            sync_map["bot_name"] = val_str
            sync_map["BOT_NAME"] = val_str
            try:
                from config import set_bot_display_name
                set_bot_display_name(val_str)
            except Exception:
                pass
        else:
            sync_map[clean_k] = val_str
            if canon != clean_k:
                sync_map[canon] = val_str

        # Update in-memory runtime cache
        for s_key, s_val in sync_map.items():
            self._runtime_settings[s_key] = str(s_val)

        # Persist to Firestore / SQLiteRepository
        if self.firestore_repo is not None:
            try:
                for s_key, s_val in sync_map.items():
                    self.firestore_repo.set_setting(
                        s_key,
                        s_val,
                        updated_by=updated_by,
                        version=version,
                        reason=reason,
                    )
            except Exception as exc:
                logger.warning("Failed to persist setting in firestore_repo: %s", exc)

        # Persist directly to SQLite db connection if present
        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    for s_key, s_val in sync_map.items():
                        conn.execute(
                            """
                            INSERT INTO settings (key, value, updated_by, updated_at)
                            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                            ON CONFLICT(key) DO UPDATE SET
                                value = excluded.value,
                                updated_by = excluded.updated_by,
                                updated_at = CURRENT_TIMESTAMP;
                            """,
                            (s_key, str(s_val), updated_by),
                        )
            except Exception as exc:
                logger.warning("Failed to persist setting in SQLite db: %s", exc)

        # Invalidate DAO, Pricing, and Payment Method caches
        try:
            from app.database.daos.settings_dao import SettingsDAO
            SettingsDAO.invalidate_cache()
        except Exception:
            pass

        try:
            from app.services.pricing_service import PricingService
            PricingService.invalidate_all_caches()
        except Exception:
            pass

        try:
            from app.services.payment_method_service import PaymentMethodService
            PaymentMethodService.invalidate_all_caches()
        except Exception:
            pass

    def is_maintenance_mode(self) -> bool:
        raw_env = (os.getenv("MAINTENANCE_MODE") or "").strip().lower()
        if raw_env in ("true", "1", "yes", "on"):
            return True
        if raw_env in ("false", "0", "no", "off"):
            return False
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

        # Guarantee consistency across rate keys
        if "rate_coupon_bdt" in res and res["rate_coupon_bdt"]:
            try:
                cpn_val = str(res["rate_coupon_bdt"]).strip()
                res.setdefault("rate_coupon_usd", cpn_val)
                res.setdefault("profile_rate_coupon_bdt", cpn_val)
                res.setdefault("rate_coupon", cpn_val)
                res.setdefault("default_usd_bdt_rate", str(float(cpn_val)))
                if res.get("default_reward_bdt_paisa") in (None, "", "6000") and cpn_val != "60":
                    res["default_reward_bdt_paisa"] = str(int(Decimal(cpn_val) * 100))
            except Exception:
                pass
        if "rate_gpc_bdt" in res and res["rate_gpc_bdt"]:
            try:
                gpc_val = str(res["rate_gpc_bdt"]).strip()
                res.setdefault("rate_usa_gpc_usd", gpc_val)
                res.setdefault("profile_rate_gpc_bdt", gpc_val)
                res.setdefault("rate_gpc", gpc_val)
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
        elif clean_key in BINANCE_RATE_ALIAS_KEYS:
            clean_key = "binance_usdt_bdt_rate"
        elif clean_key in ("BOT_DISPLAY_NAME", "bot_name", "BOT_NAME"):
            clean_key = "bot_display_name"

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
        elif clean_key in BINANCE_RATE_ALIAS_KEYS:
            clean_key = "binance_usdt_bdt_rate"
        elif clean_key in ("BOT_DISPLAY_NAME", "bot_name", "BOT_NAME"):
            clean_key = "bot_display_name"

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
        elif clean_key in BINANCE_RATE_ALIAS_KEYS:
            clean_key = "binance_usdt_bdt_rate"
        elif clean_key in ("BOT_DISPLAY_NAME", "bot_name", "BOT_NAME"):
            clean_key = "bot_display_name"

        prev_val = self.get(clean_key, "")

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
        norm_type = "GPC" if (str(item_type_or_key).strip().upper() == "GPC" or "gpc" in str(item_type_or_key).lower()) else "Coupon"
        auth_key = "rate_gpc_bdt" if norm_type == "GPC" else "rate_coupon_bdt"
        key = self._resolve_rate_key(item_type_or_key, currency)
        def_val = default if default is not None else DEFAULT_RATES.get(key, Decimal("80.00" if norm_type == "GPC" else "70.00"))

        # 1. Authoritative base rate in BDT from settings
        raw = self.get(auth_key, "")
        if not raw:
            raw = self.get(key, "")
        if not raw:
            raw = self.get(f"{key}_bdt", "")
        if not raw and currency is not None:
            raw = self.get(f"rate_{str(item_type_or_key).lower()}_{str(currency).lower()}_bdt", "")
        if not raw and norm_type == "GPC":
            raw = self.get("rate_gpc_bdt", "") or self.get("rate_usa_gpc_usd", "") or self.get("profile_rate_gpc_bdt", "") or self.get("rate_gpc", "")
        if not raw and norm_type == "Coupon":
            raw = self.get("rate_coupon_bdt", "") or self.get("rate_coupon_usd", "") or self.get("profile_rate_coupon_bdt", "") or self.get("rate_coupon", "")

        # 2. Check reward_rates_config JSON if raw is empty or default
        if not raw or (raw == "60" and norm_type == "Coupon") or (raw == "80" and norm_type == "GPC"):
            cfg_raw = self.get("reward_rates_config", "")
            if cfg_raw:
                try:
                    import json
                    cfg = json.loads(cfg_raw)
                    if norm_type in cfg and "rate_bdt" in cfg[norm_type]:
                        r_bdt = str(cfg[norm_type]["rate_bdt"]).strip()
                        if r_bdt:
                            raw = r_bdt
                except Exception:
                    pass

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
        return r_dec

    def get_all_rates(self) -> Dict[str, Any]:
        base_coupon = self.get_rate("Coupon")
        base_gpc = self.get_rate("GPC")
        res: Dict[str, Any] = {}
        for k in DEFAULT_RATES:
            if "gpc" in k.lower():
                res[k] = base_gpc
            else:
                res[k] = base_coupon
        res["COUPON"] = {
            "USD": float(base_coupon),
            "GBP": float(base_coupon),
            "HKD": float(base_coupon),
            "CHF": float(base_coupon),
            "SAR": float(base_coupon),
            "EUR": float(base_coupon),
            "JPY": float(base_coupon),
            "AUD": float(base_coupon),
        }
        res["GPC"] = {
            "USD": float(base_gpc),
            "GBP": float(base_gpc),
            "HKD": float(base_gpc),
            "CHF": float(base_gpc),
            "SAR": float(base_gpc),
            "EUR": float(base_gpc),
            "JPY": float(base_gpc),
            "AUD": float(base_gpc),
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
