"""
Global configuration and audit services for PlayOrderBot.
"""

from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
import json
import logging
from typing import Any, Dict, List, Optional
import zoneinfo
from app.database.connection import Database

logger = logging.getLogger("PlayOrderBot.Services.Settings")

DEFAULT_RATES: Dict[str, Decimal] = {
    "rate_coupon_usd": Decimal("60.00"),
    "rate_coupon_gbp": Decimal("60.00"),
    "rate_coupon_hkd": Decimal("60.00"),
    "rate_coupon_chf": Decimal("60.00"),
    "rate_usa_gpc_usd": Decimal("75.00"),
    "rate_uk_gpc_gbp": Decimal("80.00"),
    "rate_hk_gpc_hkd": Decimal("60.00"),
    "rate_chf_gpc_chf": Decimal("85.00"),
}

RATE_ALIAS_MAP: Dict[str, str] = {
    "rate_coupon_usd": "rate_coupon_usd",
    "rate_coupon_gbp": "rate_coupon_gbp",
    "rate_coupon_hkd": "rate_coupon_hkd",
    "rate_coupon_chf": "rate_coupon_chf",
    "rate_usa_gpc_usd": "rate_usa_gpc_usd",
    "rate_uk_gpc_gbp": "rate_uk_gpc_gbp",
    "rate_hk_gpc_hkd": "rate_hk_gpc_hkd",
    "rate_chf_gpc_chf": "rate_chf_gpc_chf",
    "rate_coupon_usd_bdt": "rate_coupon_usd",
    "rate_coupon_gbp_bdt": "rate_coupon_gbp",
    "rate_coupon_hkd_bdt": "rate_coupon_hkd",
    "rate_coupon_chf_bdt": "rate_coupon_chf",
    "rate_gpc_usd_bdt": "rate_usa_gpc_usd",
    "rate_gpc_gbp_bdt": "rate_uk_gpc_gbp",
    "rate_gpc_hkd_bdt": "rate_hk_gpc_hkd",
    "rate_gpc_chf_bdt": "rate_chf_gpc_chf",
    "rate_gpc_usd": "rate_usa_gpc_usd",
    "rate_gpc_gbp": "rate_uk_gpc_gbp",
    "rate_gpc_hkd": "rate_hk_gpc_hkd",
    "rate_gpc_chf": "rate_chf_gpc_chf",
    "rate_gpc_bdt": "rate_usa_gpc_usd",
    "rate_gpc": "rate_usa_gpc_usd",
    "gpc": "rate_usa_gpc_usd",
    "profile_rate_gpc_bdt": "rate_usa_gpc_usd",
    "rate_coupon_bdt": "rate_coupon_usd",
    "rate_coupon": "rate_coupon_usd",
    "coupon": "rate_coupon_usd",
    "profile_rate_coupon_bdt": "rate_coupon_usd",
}


class SettingsService:
    DEFAULT_RATES = DEFAULT_RATES

    _runtime_settings: Dict[str, str] = {
        "default_reward_bdt_paisa": "6000",
        "min_payout_bdt_paisa": "30000",
        "default_usd_bdt_rate": "60.0",
        "maintenance_mode": "false",
        "commission_rate_percent": "0",
        "profile_rate_gpc_bdt": "75",
        "profile_rate_coupon_bdt": "60",
        "rate_gpc_bdt": "75",
        "rate_coupon_bdt": "60",
        # 8 Canonical Rates
        "rate_coupon_usd": "60.0",
        "rate_coupon_gbp": "60.0",
        "rate_coupon_hkd": "60.0",
        "rate_coupon_chf": "60.0",
        "rate_usa_gpc_usd": "75.0",
        "rate_uk_gpc_gbp": "80.0",
        "rate_hk_gpc_hkd": "60.0",
        "rate_chf_gpc_chf": "85.0",
        "rate_coupon_usd_bdt": "60.0",
        "rate_coupon_gbp_bdt": "60.0",
        "rate_coupon_hkd_bdt": "60.0",
        "rate_coupon_chf_bdt": "60.0",
        "rate_gpc_usd_bdt": "75.0",
        "rate_gpc_gbp_bdt": "80.0",
        "rate_gpc_hkd_bdt": "60.0",
        "rate_gpc_chf_bdt": "85.0",
        "gpc_coupon_threshold_usd": "0.20",
        "binance_usdt_bdt_rate": "129",
    }

    _default_settings: Dict[str, str] = dict(_runtime_settings)

    def __init__(self, db: Optional[Database] = None, firestore_repo: Optional[Any] = None) -> None:
        self.db = db
        self.firestore_repo = firestore_repo
        self._runtime_settings = dict(self._default_settings)

    def get(self, key: str, default: str = "") -> str:
        if self.firestore_repo is not None:
            try:
                v = self.firestore_repo.get_setting(key)
                if v is not None:
                    return str(v)
            except Exception:
                pass
        if self.db is None:
            return self._runtime_settings.get(key, default)
        try:
            with self.db.get_connection() as conn:
                cursor = conn.execute(
                    "SELECT value FROM settings WHERE key = ?;",
                    (key,),
                )
                row = cursor.fetchone()
                return str(row["value"]) if row else self._runtime_settings.get(key, default)
        except Exception:
            return self._runtime_settings.get(key, default)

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
        return val in ("true", "1", "yes")

    def set(self, key: str, value: str, updated_by: str = "SYSTEM") -> None:
        keys_to_set = [key]
        canonical = RATE_ALIAS_MAP.get(key)
        if canonical and canonical not in keys_to_set:
            keys_to_set.append(canonical)
        target = canonical or key
        for k, v in RATE_ALIAS_MAP.items():
            if (v == key or v == target) and k not in keys_to_set:
                keys_to_set.append(k)

        for k in keys_to_set:
            self._runtime_settings[k] = str(value)

        if self.firestore_repo is not None:
            try:
                for k in keys_to_set:
                    self.firestore_repo.set_setting(k, value, updated_by=updated_by)
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    for k in keys_to_set:
                        conn.execute(
                            """
                            INSERT INTO settings (key, value, updated_by, updated_at)
                            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                            ON CONFLICT(key) DO UPDATE SET
                                value = excluded.value,
                                updated_by = excluded.updated_by,
                                updated_at = CURRENT_TIMESTAMP;
                            """,
                            (k, str(value), updated_by),
                        )
            except Exception:
                pass

    def is_maintenance_mode(self) -> bool:
        return self.get_bool("maintenance_mode", False)

    def get_all(self) -> Dict[str, str]:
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
        res: Dict[str, Any] = {}
        for k in DEFAULT_RATES:
            res[k] = self.get_rate(k)
        res["COUPON"] = {
            "USD": float(res["rate_coupon_usd"]),
            "GBP": float(res["rate_coupon_gbp"]),
            "HKD": float(res["rate_coupon_hkd"]),
            "CHF": float(res["rate_coupon_chf"]),
        }
        res["GPC"] = {
            "USD": float(res["rate_usa_gpc_usd"]),
            "GBP": float(res["rate_uk_gpc_gbp"]),
            "HKD": float(res["rate_hk_gpc_hkd"]),
            "CHF": float(res["rate_chf_gpc_chf"]),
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


class AuditService:
    _runtime_logs: List[Dict[str, Any]] = []

    def __init__(self, db: Optional[Database] = None, firestore_repo: Optional[Any] = None) -> None:
        self.db = db
        self.firestore_repo = firestore_repo

    def log(
        self,
        actor_telegram_id: int,
        action: str,
        entity_type: str,
        entity_id: Optional[str] = None,
        details: Optional[Dict[str, Any] | str] = None,
    ) -> None:
        details_str = json.dumps(details) if isinstance(details, dict) else (details or "")
        log_entry = {
            "id": len(self._runtime_logs) + 1,
            "actor_telegram_id": actor_telegram_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "details": details_str,
            "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._runtime_logs.append(log_entry)
        if self.firestore_repo is not None:
            try:
                self.firestore_repo.record_audit(
                    actor_telegram_id=actor_telegram_id,
                    action=action,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    details=details_str,
                )
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO audit_logs (actor_telegram_id, action, entity_type, entity_id, details)
                        VALUES (?, ?, ?, ?, ?);
                        """,
                        (actor_telegram_id, action, entity_type, entity_id, details_str),
                    )
            except Exception as exc:
                logger.error("Failed to write audit log: %s", exc)

    def list_logs(self, limit: int = 25) -> List[Dict[str, Any]]:
        if self.db is None:
            return list(reversed(self._runtime_logs[-limit:]))
        try:
            with self.db.get_connection() as conn:
                cursor = conn.execute(
                    "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?;",
                    (limit,),
                )
                return [dict(r) for r in cursor.fetchall()]
        except Exception:
            return list(reversed(self._runtime_logs[-limit:]))

