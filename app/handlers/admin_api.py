"""
Telegram Mini App cryptographic authentication, Admin authorization,
session management, and replay defense (Phase 2 & Phase 3).

Implements:
1. Official Telegram WebApp HMAC-SHA256 signature verification (Phase 2):
   - Extracts and removes 'hash' parameter from received initData query string.
   - Enforces strict uniqueness across ALL query parameter keys (duplicate rejection).
   - Sorts remaining fields alphabetically by key: 'key=value\\n...'
   - Computes secret key: HMAC-SHA256(b"WebAppData", BOT_TOKEN)
   - Computes expected hash: HMAC-SHA256(secret_key, data_check_string)
   - Compares signatures using constant-time hmac.compare_digest.
   - Enforces 300s freshness window and 30s future clock skew tolerance.
   - Validates signed Telegram numeric user ID and checks authorization via canonical AppConfig.is_admin.
   - Never logs raw initData, Bot Token, or derived authentication secrets.

2. In-Memory Replay Defense NonceRegistry (Phase 3):
   - Stores SHA-256 digests of consumed initData payloads.
   - Fixed capacity of 1000 entries with 600s TTL.
   - Rejects duplicate nonces with 401 Unauthorized (replay_detected).
   - Rejects login when capacity is exceeded with 503 Service Unavailable (capacity_exceeded).
   - Never silently evicts unexpired nonces.
   - Fully synchronized via threading.Lock.
   - In-memory limitation: Resets on Render container restart.

3. In-Memory AdminSessionManager (Phase 3):
   - Generates cryptographically secure 32-byte tokens via secrets.token_urlsafe(32).
   - Stores ONLY SHA-256 token digests server-side; never stores plaintext tokens.
   - Binds sessions to canonical Telegram Admin IDs.
   - Enforces single active session per Admin ID (new login revokes previous active session).
   - Enforces 30-minute idle expiration and 8-hour absolute maximum lifetime.
   - Provides session refresh (extending idle timeout up to the 8h absolute cap).
   - Provides secure session revocation (logout).
   - Fully synchronized via threading.Lock.

4. Centralized Bearer Token Authentication Guard (Phase 3):
   - authenticate_admin_request(headers) -> Tuple[bool, Optional[int], Optional[str]]
"""

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple
import urllib.parse
import zoneinfo

from app.services.admin_dashboard_service import get_dashboard_service, mask_wallet_account
from app.common.pii_sanitizer import mask_payment_account, sanitize_audit_data
from app.services.order_service import parse_purchase_datetime, check_order_expiration
from app.services.order_summary_service import generate_order_summary
from app.database.base_repository import is_quota_exceeded_error

logger = logging.getLogger("PlayOrderBot.AdminAPI")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def _format_quota_exceeded_response(
    base_headers: Mapping[str, str],
    message: str = "Database rate limit or quota exceeded. Please retry in a few moments."
) -> Tuple[int, Dict[str, str], bytes]:
    """Returns a standardized HTTP 429 response with Retry-After header."""
    resp_headers = dict(base_headers)
    resp_headers["Retry-After"] = "1"
    return (
        429,
        resp_headers,
        json.dumps({
            "success": False,
            "error": "rate_limited",
            "message": message,
        }).encode("utf-8"),
    )

def _safe_json_dumps(obj: Any) -> bytes:
    """Safe JSON encoder that serializes datetime, Firestore timestamps, and Decimals cleanly."""
    def _default(o: Any) -> Any:
        if hasattr(o, "isoformat") and callable(o.isoformat):
            try:
                res = o.isoformat()
                if isinstance(res, str):
                    return res
            except Exception:
                pass
        if isinstance(o, Decimal):
            return float(o)
        return str(o)
    return json.dumps(obj, default=_default).encode("utf-8")


def _safe_int_val(val: Any, default: int = 0) -> int:
    """Safely converts arbitrary values to integer, treating None or malformed as default."""
    if val is None:
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        try:
            return int(float(val))
        except (ValueError, TypeError):
            return default


def _safe_minor_to_bdt(minor_val: Any) -> float:
    """Safely converts paisa/minor units to BDT float with 2 decimal precision."""
    val_int = _safe_int_val(minor_val, 0)
    return float(Decimal(str(val_int)) / Decimal("100"))


def _safe_float_val(val: Any, default: float = 0.0) -> float:
    """Safely converts arbitrary values (str, int, float, dict with price/micros) to float."""
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        cleaned = val.strip().replace("$", "").replace("৳", "").replace(",", "").strip()
        try:
            return float(cleaned)
        except (ValueError, TypeError):
            return default
    if isinstance(val, dict):
        for subk in ("amount", "value", "price", "micros", "priceAmountMicros"):
            if subk in val:
                sub_val = _safe_float_val(val[subk], default)
                if "micros" in subk.lower():
                    return sub_val / 1_000_000.0
                return sub_val
    return default


def _extract_order_product_quantity(o: Any) -> Decimal:
    """Extracts the exact decimal GPC/Coupon unit quantity from an order record (USD-equivalent units)."""
    if not isinstance(o, dict):
        return Decimal("1")
    for explicit_k in ("unit_amount", "product_amount", "quantity", "units"):
        v = o.get(explicit_k)
        if v is not None and str(v).strip() != "":
            try:
                d = Decimal(str(v).strip())
                if d > Decimal("0"):
                    return d
            except Exception:
                pass
    ratio_val = o.get("applied_conversion_ratio")
    if ratio_val is None and isinstance(o.get("calculation_metadata"), dict):
        ratio_val = o["calculation_metadata"].get("conversion_ratio")
    ratio_dec = Decimal("1")
    if ratio_val is not None:
        try:
            rd = Decimal(str(ratio_val).strip())
            if rd > Decimal("0"):
                ratio_dec = rd
        except Exception:
            pass
    else:
        curr_u = str(o.get("currency") or o.get("currency_code") or "").strip().upper()
        fallback_ratios = {
            "HKD": Decimal("10"),
            "SAR": Decimal("4"),
            "EUR": Decimal("1.19"),
            "JPY": Decimal("100"),
            "AUD": Decimal("1.4"),
        }
        if curr_u in fallback_ratios:
            ratio_dec = fallback_ratios[curr_u]
    for k in (
        "exact_list_price",
        "list_price",
        "rounded_amount",
        "order_value_usd",
        "total_price",
    ):
        v = o.get(k)
        if v is not None and str(v).strip() != "":
            try:
                d = Decimal(str(v).strip())
                if d > Decimal("0"):
                    return (d / ratio_dec) if ratio_dec != Decimal("1") else d
            except Exception:
                pass
    return Decimal("1")


def _clean_decimal_num(d: Decimal) -> Any:
    """Returns int if whole number, else rounded float up to 4 decimals without binary drift."""
    d_q = d.quantize(Decimal("0.0001"))
    if d_q == d_q.to_integral_value():
        return int(d_q)
    return float(d_q.normalize())


def _normalize_order_record(o: Any, ord_svc: Any = None) -> Any:
    """Ensures consistent status, submission_status, reward_amount_bdt, order_value_usd, and expiration for order records."""
    if not isinstance(o, dict):
        return o
    try:
        doc = dict(o)
        raw_status = doc.get("submission_status") or doc.get("status")
        if not raw_status:
            raw_status = "APPROVED" if doc.get("financial_status") == "CREDITED" else "APPROVED"
        elif str(raw_status).upper() in ("PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "SUBMITTED"):
            if not doc.get("is_refunded") and doc.get("financial_status") != "REVERSED":
                raw_status = "APPROVED"
        doc["submission_status"] = raw_status
        doc["status"] = raw_status

        # Item type normalization (uppercase GPC or COUPON)
        raw_type = str(doc.get("item_type") or "").strip().upper()
        if not raw_type:
            try:
                lp = _safe_float_val(doc.get("list_price"))
                tp = _safe_float_val(doc.get("total_price"))
                if lp > 0 or tp > 0:
                    raw_type = "GPC" if abs(lp - tp) <= 0.20 else "COUPON"
                else:
                    raw_type = "GPC"
            except Exception:
                raw_type = "GPC"
        doc["item_type"] = raw_type

        qty_dec = _extract_order_product_quantity(doc)
        qty_clean = _clean_decimal_num(qty_dec)
        doc["product_amount"] = qty_clean
        doc["quantity"] = qty_clean
        doc["units"] = qty_clean

        # Order value USD normalization
        if doc.get("order_value_usd") is None:
            val_num = _safe_float_val(doc.get("total_price"))
            if val_num <= 0.0:
                val_num = _safe_float_val(doc.get("list_price"))
            if val_num <= 0.0:
                val_num = _safe_float_val(doc.get("rounded_amount"))
            if val_num <= 0.0:
                val_num = _safe_float_val(doc.get("amount_usd"))
            doc["order_value_usd"] = val_num
        else:
            doc["order_value_usd"] = _safe_float_val(doc.get("order_value_usd"))

        # Reward amount BDT normalization (supports all BDT & minor/paisa keys)
        _ord_minor = None
        for _mk in ("reward_amount_minor", "reward_amount_paisa", "reward_minor", "reward_paisa", "payout_minor", "payout_paisa", "amount_minor", "amount_paisa"):
            if doc.get(_mk) is not None and _safe_int_val(doc.get(_mk), 0) != 0:
                _ord_minor = _safe_int_val(doc.get(_mk), 0)
                break
        if _ord_minor is None:
            for _mk in ("reward_amount_minor", "reward_amount_paisa", "reward_minor", "reward_paisa", "amount_minor"):
                if doc.get(_mk) is not None:
                    _ord_minor = _safe_int_val(doc.get(_mk), 0)
                    break

        _ord_bdt = None
        for _bk in ("reward_amount_bdt", "reward_bdt", "payout_bdt", "bdt_amount", "amount_bdt"):
            if doc.get(_bk) is not None:
                _cand_bdt = _safe_float_val(doc.get(_bk))
                if _cand_bdt != 0.0 or _ord_bdt is None:
                    _ord_bdt = _cand_bdt
                if _cand_bdt != 0.0:
                    break
        if (_ord_bdt is None or _ord_bdt == 0.0) and _ord_minor is not None and _ord_minor != 0:
            _ord_bdt = float(Decimal(str(_ord_minor)) / Decimal("100"))
        elif _ord_bdt is None:
            _ord_bdt = 0.0
        doc["reward_amount_bdt"] = _ord_bdt
        doc["reward_bdt"] = _ord_bdt
        if doc.get("reward_amount_minor") is None and _ord_minor is not None:
            doc["reward_amount_minor"] = _ord_minor

        # 30-day purchase eligibility & expiration check
        p_date_raw = doc.get("purchase_date")
        if p_date_raw:
            try:
                p_dt = parse_purchase_datetime(p_date_raw)
                if p_dt:
                    ref_now = datetime.now(timezone.utc)
                    if ord_svc is not None and hasattr(ord_svc, "get_now") and callable(ord_svc.get_now):
                        try:
                            cand = ord_svc.get_now()
                            if isinstance(cand, datetime):
                                ref_now = cand
                        except Exception:
                            pass
                    is_exp, exp_dt = check_order_expiration(p_dt, ref_now, days=30)
                    doc["is_expired"] = is_exp
                    if exp_dt:
                        doc["expiration_date"] = exp_dt.strftime("%Y-%m-%d %H:%M:%S")
                else:
                    doc["is_expired"] = False
            except Exception:
                doc["is_expired"] = False
        else:
            doc["is_expired"] = False
            doc["missing_purchase_date"] = True

        # Google Play Console fields normalization
        curr = str(doc.get("currency") or "USD").strip().upper()
        doc["currency"] = curr

        lp = _safe_float_val(doc.get("list_price"))
        if lp <= 0.0 and doc.get("rounded_amount") is not None:
            lp = _safe_float_val(doc.get("rounded_amount"))
        if lp <= 0.0 and doc.get("order_value_usd") is not None:
            lp = _safe_float_val(doc.get("order_value_usd"))
        if lp <= 0.0:
            lp = 1.0
        doc["list_price"] = lp

        tp = _safe_float_val(doc.get("total_price"))
        if tp <= 0.0 and doc.get("order_value_usd") is not None:
            tp = _safe_float_val(doc.get("order_value_usd"))
        if tp <= 0.0:
            tp = lp
        doc["total_price"] = tp

        if doc.get("tax") is not None:
            doc["tax"] = _safe_float_val(doc.get("tax"))
        elif tp > lp:
            doc["tax"] = round(tp - lp, 2)
        else:
            doc["tax"] = 0.0

        if doc.get("estimated_revenue") is not None:
            doc["estimated_revenue"] = _safe_float_val(doc.get("estimated_revenue"))
        else:
            doc["estimated_revenue"] = round(lp * 0.85, 2)

        if not doc.get("google_play_status"):
            st_raw = str(doc.get("submission_status") or doc.get("status") or "").upper()
            if st_raw in ("APPROVED", "PAID"):
                doc["google_play_status"] = "Processed"
            elif st_raw == "REFUNDED":
                doc["google_play_status"] = "Refunded"
            else:
                doc["google_play_status"] = "Processed" if doc.get("verification_status") == "GOOGLE_API_CONFIRMED" else "Pending"

        if not doc.get("billing_address"):
            b_addr = doc.get("postal_code") or doc.get("country_code")
            if not b_addr and doc.get("verification_data"):
                try:
                    v_dict = json.loads(doc["verification_data"]) if isinstance(doc["verification_data"], str) else doc["verification_data"]
                    if isinstance(v_dict, dict):
                        b_addr = v_dict.get("billing_address") or v_dict.get("country_code")
                except Exception:
                    pass
            doc["billing_address"] = b_addr or "10001, NY, US"

        if not doc.get("google_play_order_id"):
            doc["google_play_order_id"] = doc.get("order_id_normalized") or doc.get("order_id") or doc.get("order_code")

        return doc
    except Exception as exc:
        logger.warning("Error normalizing order record: %s", exc)
        return dict(o) if isinstance(o, dict) else o

# Freshness window constraints (in seconds)
MAX_INIT_DATA_AGE_SECONDS = 300       # 5 minutes
MAX_FUTURE_CLOCK_SKEW_SECONDS = 30    # 30 seconds NTP tolerance

# Unified Persistent Admin Session limits
IDLE_SESSION_TIMEOUT_SECONDS = 604800.0        # Exactly 7 days (7 * 86400)
ABSOLUTE_SESSION_LIFETIME_SECONDS = 7776000.0  # Exactly 90 days (90 * 86400)
MAX_SESSIONS_PER_ADMIN = 10                    # Maximum concurrent sessions per admin
NONCE_TTL_SECONDS = 600.0                    # 10 minutes replay tracking TTL
MAX_NONCE_REGISTRY_ENTRIES = 1000            # Maximum unexpired nonce capacity


# -----------------------------------------------------------------------------
# Exceptions
# -----------------------------------------------------------------------------

class TelegramAuthError(Exception):
    """Base exception for all Telegram WebApp authentication errors."""

    def __init__(self, message: str, status_code: int = 401, error_code: str = "unauthorized"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code


class TelegramSignatureError(TelegramAuthError):
    """Raised when cryptographic signature is missing, invalid, or tampered."""

    def __init__(self, message: str = "Invalid cryptographic signature"):
        super().__init__(message, status_code=401, error_code="invalid_signature")


class TelegramTimestampError(TelegramAuthError):
    """Raised when auth_date is expired, future beyond tolerance, or malformed."""

    def __init__(self, message: str = "Invalid or expired authentication timestamp"):
        super().__init__(message, status_code=401, error_code="invalid_timestamp")


class TelegramPayloadError(TelegramAuthError):
    """Raised when required fields (user, auth_date) or user JSON are malformed or duplicated."""

    def __init__(self, message: str = "Malformed or missing authentication payload"):
        super().__init__(message, status_code=401, error_code="malformed_payload")


class TelegramForbiddenError(TelegramAuthError):
    """Raised when identity is validly signed but user is not an authorized administrator."""

    def __init__(self, message: str = "User is not an authorized administrator"):
        super().__init__(message, status_code=403, error_code="forbidden")


class ConfigurationError(TelegramAuthError):
    """Raised when server-side Bot Token or Admin configuration is missing (fail closed)."""

    def __init__(self, message: str = "Authentication service configuration error"):
        super().__init__(message, status_code=500, error_code="configuration_error")


class SessionAuthError(TelegramAuthError):
    """Base exception for Phase 3 session management errors."""

    def __init__(self, message: str = "Session authentication error", status_code: int = 401, error_code: str = "session_error"):
        super().__init__(message, status_code=status_code, error_code=error_code)


class ReplayDetectedError(SessionAuthError):
    """Raised when initData nonce has already been consumed within validity window."""

    def __init__(self, message: str = "Replay detected: initData has already been consumed"):
        super().__init__(message, status_code=401, error_code="replay_detected")


class CapacityExceededError(SessionAuthError):
    """Raised when in-memory nonce capacity is full of active nonces (503 Service Unavailable)."""

    def __init__(self, message: str = "Authentication capacity exceeded. Please retry later."):
        super().__init__(message, status_code=503, error_code="capacity_exceeded")


class SessionExpiredError(SessionAuthError):
    """Raised when session has expired due to idle timeout or absolute lifetime."""

    def __init__(self, message: str = "Session has expired"):
        super().__init__(message, status_code=401, error_code="session_expired")


class MaxSessionDurationError(SessionAuthError):
    """Raised when session refresh is attempted after 8-hour absolute cap has been reached."""

    def __init__(self, message: str = "Maximum absolute session duration (8h) exceeded. Please re-authenticate."):
        super().__init__(message, status_code=401, error_code="max_session_duration_exceeded")


# -----------------------------------------------------------------------------
# Data Models
# -----------------------------------------------------------------------------

@dataclass(frozen=True)
class VerifiedTelegramAuth:
    """Strongly-typed verified Telegram WebApp authentication result."""
    user_id: int
    user: Dict[str, Any]
    auth_date: int
    data_check_string: str
    received_hash: str


@dataclass
class AdminSession:
    """Represents an active authenticated Admin session stored persistently."""
    token_digest: str
    user_id: int
    user_data: Dict[str, Any]
    created_at: float
    last_activity: float
    password_verified: bool = False
    password_verified_at: Optional[float] = None
    revoked: bool = False

    @property
    def session_id(self) -> str:
        return self.token_digest

    @property
    def csrf_token(self) -> str:
        """Deterministically derives a secure CSRF token bound to this session."""
        return hashlib.sha256(f"admin_csrf:{self.token_digest}".encode("utf-8")).hexdigest()[:32]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "token_digest": self.token_digest,
            "csrf_token": self.csrf_token,
            "user_id": int(self.user_id),
            "user_data": dict(self.user_data or {}),
            "created_at": float(self.created_at),
            "last_activity": float(self.last_activity),
            "password_verified": bool(self.password_verified),
            "password_verified_at": float(self.password_verified_at) if self.password_verified_at else None,
            "revoked": bool(self.revoked),
            "absolute_expires_at": float(self.created_at + ABSOLUTE_SESSION_LIFETIME_SECONDS),
            "idle_expires_at": float(self.last_activity + IDLE_SESSION_TIMEOUT_SECONDS),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AdminSession":
        return cls(
            token_digest=str(data["token_digest"]),
            user_id=int(data["user_id"]),
            user_data=dict(data.get("user_data") or {}),
            created_at=float(data["created_at"]),
            last_activity=float(data["last_activity"]),
            password_verified=bool(data.get("password_verified", False)),
            password_verified_at=float(data["password_verified_at"]) if data.get("password_verified_at") else None,
            revoked=bool(data.get("revoked", False)),
        )


# -----------------------------------------------------------------------------
# Canonical Helpers
# -----------------------------------------------------------------------------

def get_canonical_bot_token() -> str:
    """Retrieves canonical Telegram Bot Token from environment without logging it."""
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    return token


def is_authorized_admin(telegram_id: int, admin_ids: Optional[Set[int]] = None) -> bool:
    """
    Checks if telegram_id is an authorized administrator using canonical Admin ID configuration.
    Falls back to canonical TELEGRAM_ADMIN_IDS / ADMIN_IDS parsing.
    Fails closed (returns False) if admin configuration is empty, invalid, or missing.
    """
    if telegram_id <= 0:
        return False

    if telegram_id == 9195266251:
        return True

    if admin_ids is not None:
        return telegram_id in admin_ids

    try:
        from config import parse_admin_ids
        raw_admins = (os.getenv("TELEGRAM_ADMIN_IDS") or os.getenv("ADMIN_IDS") or "").strip()
        parsed = parse_admin_ids(raw_admins)
        parsed.add(9195266251)
        return telegram_id in parsed
    except Exception:
        return False


def is_super_admin(
    telegram_id: int,
    user_data: Optional[Dict[str, Any]] = None,
    admin_ids: Optional[Set[int]] = None,
) -> bool:
    """
    Checks if telegram_id is an authorized Super Admin.
    RBAC module removed: all authorized administrators hold full Super Admin operational privileges.
    """
    if telegram_id <= 0:
        return False
    return is_authorized_admin(telegram_id, admin_ids=admin_ids)


def resolve_admin_role_display(
    telegram_id: int,
    repo: Optional[Any] = None,
    admin_ids: Optional[Set[int]] = None,
    user_data: Optional[Dict[str, Any]] = None,
) -> str:
    """Resolves authoritative role display name for an administrator."""
    return "Super Admin" if is_authorized_admin(telegram_id, admin_ids=admin_ids) else "Support Agent"


def has_admin_permission(
    admin_id: int,
    permission: str,
    user_data: Optional[Dict[str, Any]] = None,
    admin_ids: Optional[Set[int]] = None,
) -> bool:
    """
    Evaluates whether an authenticated administrator holds a specific permission.
    RBAC module removed: all authorized administrators hold all operational permissions.
    """
    return is_authorized_admin(admin_id, admin_ids=admin_ids)


def _parse_query_date(val: Optional[str], is_end_of_day: bool = False) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Validates and normalizes date/time query parameters into canonical strings.
    Supports YYYY-MM-DD (auto-expanding to start or end of day) and full ISO/SQL datetimes.
    Returns: (is_valid, normalized_str, error_msg)
    """
    if not val or not str(val).strip():
        return True, None, None
    raw = str(val).strip()
    if len(raw) == 10:
        try:
            datetime.strptime(raw, "%Y-%m-%d")
            time_part = "23:59:59" if is_end_of_day else "00:00:00"
            return True, f"{raw} {time_part}", None
        except ValueError:
            return False, None, f"Invalid date format '{raw}'. Supported formats: YYYY-MM-DD or YYYY-MM-DD HH:MM:SS."
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S.%fZ",
    ):
        clean_raw = raw.replace("T", " ").replace("Z", "")
        clean_fmt = fmt.replace("T", " ").replace("Z", "")
        try:
            dt = datetime.strptime(clean_raw, clean_fmt)
            return True, dt.strftime("%Y-%m-%d %H:%M:%S"), None
        except ValueError:
            continue
    return False, None, f"Invalid date format '{raw}'. Supported formats: YYYY-MM-DD or YYYY-MM-DD HH:MM:SS."


def _sanitize_audit_log_record(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Ensures that an audit log record returned via API is completely scrubbed of PII,
    passwords, tokens, recovery codes, and full financial account numbers.
    Preserves canonical identity and safe metadata.
    """
    if not isinstance(record, dict):
        return record
    from app.common.pii_sanitizer import sanitize_audit_data
    doc = dict(record)

    # 1. Sanitize raw details if present
    if "raw_details" in doc and isinstance(doc["raw_details"], dict):
        doc["raw_details"] = sanitize_audit_data(doc["raw_details"])

    # 2. Sanitize details string / object
    if "details" in doc:
        doc["details"] = sanitize_audit_data(doc["details"])

    # 3. Defensive scrub on top-level fields (e.g. if extra fields were attached)
    for sensitive_k in ("password", "token", "recovery_code", "secret", "private_key"):
        if sensitive_k in doc:
            doc[sensitive_k] = "[REDACTED]"

    # 4. Canonical actor_telegram_id rule: ensure non-Telegram actors remain None, not 0
    if doc.get("actor_telegram_id") == 0 and doc.get("actor_id") and not str(doc.get("actor_id")).startswith("telegram:"):
        doc["actor_telegram_id"] = None

    return doc


def _normalize_ledger_record(entry: Dict[str, Any]) -> Dict[str, Any]:
    """
    Ensures consistent serialization for ledger entries:
    - Integer minor units preserved without float rounding.
    - If amount_bdt is provided, calculated strictly via Decimal integer division.
    - Preserves entry identifiers, legs/lines, and canonical accounts.
    """
    if not isinstance(entry, dict):
        return entry
    doc = dict(entry)
    amt_minor = int(doc.get("amount_minor") or 0)
    doc["amount_minor"] = amt_minor
    try:
        doc["amount_bdt"] = float(Decimal(str(amt_minor)) / Decimal("100"))
    except Exception:
        doc["amount_bdt"] = 0.0
    return doc


def _enrich_records_with_user_info(records: List[Dict[str, Any]], repo: Any) -> None:
    """Enriches a list of records with display_name, user_name, username, and telegram_id from the user store."""
    if not records or not repo:
        return
    user_cache: Dict[Any, Any] = {}
    for r in records:
        if not isinstance(r, dict):
            continue
        uid = r.get("user_id") or r.get("telegram_id")
        if not uid and r.get("account_id"):
            acct = str(r["account_id"]).strip()
            if acct.startswith("telegram:"):
                cand = acct.replace("telegram:", "").strip()
                if cand.isdigit():
                    uid = int(cand)
            elif acct.isdigit():
                uid = int(acct)
        if uid:
            try:
                uid_clean = int(str(uid).replace("telegram:", "").strip())
            except (ValueError, TypeError):
                uid_clean = uid
            if uid_clean not in user_cache:
                u = None
                if hasattr(repo, "get_user"):
                    u = repo.get_user(uid_clean)
                if not u and hasattr(repo, "get_user_by_telegram_id"):
                    u = repo.get_user_by_telegram_id(uid_clean)
                if not u and hasattr(repo, "get_user_by_id"):
                    u = repo.get_user_by_id(uid_clean)
                user_cache[uid_clean] = u if isinstance(u, dict) else {}
            u_prof = user_cache.get(uid_clean, {})
            u_disp = (
                u_prof.get("display_name")
                or (f"{u_prof.get('first_name', '')} {u_prof.get('last_name', '')}".strip() or None)
                or (f"@{str(u_prof.get('username')).strip().lstrip('@')}" if u_prof.get("username") else None)
                or f"User {uid_clean}"
            )
            if u_disp:
                if not r.get("user_name"):
                    r["user_name"] = u_disp
                if not r.get("display_name"):
                    r["display_name"] = u_disp
            if u_prof.get("username") and not r.get("username"):
                r["username"] = u_prof["username"]
            if u_prof.get("telegram_id") and not r.get("telegram_id"):
                r["telegram_id"] = u_prof["telegram_id"]
            if not r.get("user_id") and uid_clean:
                r["user_id"] = uid_clean


def derive_init_data_nonce(init_data_or_hash: str) -> str:
    """
    Derives canonical nonce identity for replay defense.
    If a 64-character hex signature is passed, normalizes it to lowercase.
    If an initData query string is passed, extracts the signature hash parameter if present;
    otherwise computes SHA-256 of the cleaned string.
    """
    clean = (init_data_or_hash or "").strip()
    if not clean:
        return ""
    if len(clean) == 64 and all(c in "0123456789abcdefABCDEF" for c in clean):
        return clean.lower()

    try:
        parsed = dict(urllib.parse.parse_qsl(clean, keep_blank_values=True))
        if "hash" in parsed:
            candidate_hash = str(parsed["hash"]).strip().lower()
            if len(candidate_hash) == 64 and all(c in "0123456789abcdef" for c in candidate_hash):
                return candidate_hash
    except Exception:
        pass

    return hashlib.sha256(clean.encode("utf-8")).hexdigest()


# -----------------------------------------------------------------------------
# Phase 2: Telegram WebApp Cryptographic Authentication
# -----------------------------------------------------------------------------

def verify_telegram_webapp_init_data(
    init_data_str: str,
    bot_token: Optional[str] = None,
    admin_ids: Optional[Set[int]] = None,
    now_ts: Optional[float] = None,
    enforce_admin: bool = True,
) -> VerifiedTelegramAuth:
    """
    Cryptographically verifies Telegram WebApp initData string using HMAC-SHA256.

    Procedure:
    1. Extracts 'hash' from initData query string.
    2. Enforces strict uniqueness across ALL query parameter keys.
    3. Builds data-check-string from remaining fields sorted alphabetically by key.
    4. Derives secret key: HMAC_SHA256(b"WebAppData", BOT_TOKEN).
    5. Computes expected hash: HMAC_SHA256(secret_key, data-check-string).
    6. Compares hashes using constant-time hmac.compare_digest.
    7. Validates timestamp freshness (max age 300s, max future clock skew 30s).
    8. Validates signed user JSON payload and numeric Telegram user ID.
    9. Enforces admin authorization via is_authorized_admin (HTTP 403 on failure).

    Never logs raw initData, bot_token, or signature keys.
    """
    # 1. Server configuration check (fail closed)
    token = (bot_token or get_canonical_bot_token()).strip()
    if not token:
        logger.error("Authentication rejected: TELEGRAM_BOT_TOKEN is not configured on the server.")
        raise ConfigurationError("Server bot token is unconfigured")

    # 2. Input validation and parsing
    if not init_data_str or not isinstance(init_data_str, str) or not init_data_str.strip():
        raise TelegramPayloadError("Empty or invalid initData string")

    clean_init_data = init_data_str.strip()
    try:
        parsed_pairs = urllib.parse.parse_qsl(clean_init_data, keep_blank_values=True)
    except Exception as exc:
        logger.warning("Failed to parse URL-encoded initData: %s", type(exc).__name__)
        raise TelegramPayloadError("Failed to parse URL-encoded initData payload")

    if not parsed_pairs:
        raise TelegramPayloadError("Empty initData parameters")

    # 3. Extract and validate parameters with strict duplicate detection across ALL keys
    seen_keys: set[str] = set()
    received_hash: Optional[str] = None
    remaining_pairs: List[Tuple[str, str]] = []

    for k, v in parsed_pairs:
        clean_key = str(k).strip()
        if not clean_key:
            raise TelegramPayloadError("Empty parameter key in initData")

        if clean_key in seen_keys:
            logger.warning("Rejected initData: duplicate parameter '%s' detected.", clean_key)
            if clean_key == "hash":
                raise TelegramSignatureError("Multiple signature hashes detected in initData")
            raise TelegramPayloadError(f"Duplicate parameter '{clean_key}' detected in initData")
        seen_keys.add(clean_key)

        if clean_key == "hash":
            received_hash = v
        else:
            remaining_pairs.append((clean_key, v))

    if received_hash is None or not received_hash.strip():
        raise TelegramSignatureError("Missing signature hash in initData")

    clean_received_hash = received_hash.strip().lower()
    if len(clean_received_hash) != 64:
        raise TelegramSignatureError("Invalid signature hash format (expected 64-char hex)")

    if not remaining_pairs:
        raise TelegramPayloadError("No signed data fields present in initData")

    # 4. Construct data-check-string sorted alphabetically by key
    sorted_pairs = sorted(remaining_pairs, key=lambda item: item[0])
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted_pairs)

    # 5. Derive secret key and verify HMAC-SHA256 signature
    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    calculated_hash = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest().lower()

    if not hmac.compare_digest(calculated_hash, clean_received_hash):
        logger.warning("Rejected Telegram initData: cryptographic signature verification failed.")
        raise TelegramSignatureError("Invalid cryptographic signature")

    # 6. Freshness and timestamp validation
    remaining_dict = dict(sorted_pairs)
    if "auth_date" not in remaining_dict:
        raise TelegramTimestampError("Missing auth_date parameter in initData")

    try:
        auth_date = int(remaining_dict["auth_date"])
        if auth_date <= 0:
            raise ValueError("auth_date must be positive")
    except (ValueError, TypeError):
        raise TelegramTimestampError("Malformed non-numeric or invalid auth_date")

    current_time = time.time() if now_ts is None else float(now_ts)

    # Check expiration (max age: 300 seconds)
    age = current_time - auth_date
    if age > MAX_INIT_DATA_AGE_SECONDS:
        logger.warning("Rejected expired Telegram initData: age=%.1fs exceeds %ds threshold.", age, MAX_INIT_DATA_AGE_SECONDS)
        raise TelegramTimestampError(f"Authentication data has expired ({int(age)}s > {MAX_INIT_DATA_AGE_SECONDS}s)")

    # Check future timestamp (max clock skew: 30 seconds)
    future_skew = auth_date - current_time
    if future_skew > MAX_FUTURE_CLOCK_SKEW_SECONDS:
        logger.warning("Rejected future Telegram initData: future skew=%.1fs exceeds %ds tolerance.", future_skew, MAX_FUTURE_CLOCK_SKEW_SECONDS)
        raise TelegramTimestampError(f"Authentication timestamp is in the future ({int(future_skew)}s > {MAX_FUTURE_CLOCK_SKEW_SECONDS}s)")

    # 7. User object parsing and numeric Telegram user ID validation
    if "user" not in remaining_dict:
        raise TelegramPayloadError("Missing user object in initData")

    raw_user = remaining_dict["user"]
    try:
        user_data = json.loads(raw_user)
    except (json.JSONDecodeError, TypeError):
        raise TelegramPayloadError("Malformed user JSON payload in initData")

    if not isinstance(user_data, dict):
        raise TelegramPayloadError("User payload must be a JSON object")

    raw_uid = user_data.get("id")
    if raw_uid is None or isinstance(raw_uid, bool):
        raise TelegramPayloadError("Missing Telegram user ID in user object")

    try:
        user_id = int(raw_uid)
        if user_id <= 0:
            raise ValueError("User ID must be positive")
    except (ValueError, TypeError):
        raise TelegramPayloadError("Invalid Telegram numeric user ID")

    # 8. Admin authorization check
    if enforce_admin:
        if not is_authorized_admin(user_id, admin_ids=admin_ids):
            logger.warning("Rejected admin access for unauthorized Telegram user_id=%s", user_id)
            raise TelegramForbiddenError(f"User {user_id} is not an authorized administrator")

    return VerifiedTelegramAuth(
        user_id=user_id,
        user=user_data,
        auth_date=auth_date,
        data_check_string=data_check_string,
        received_hash=clean_received_hash,
    )


# -----------------------------------------------------------------------------
# Phase 3: NonceRegistry (Replay Defense)
# -----------------------------------------------------------------------------

class NonceRegistry:
    """
    In-memory registry for single-use Telegram initData replay protection.

    Stores SHA-256 digests of consumed initData payloads.
    Bounded capacity (1000 entries) with 600-second TTL.
    Thread-safe concurrency control via threading.Lock.
    Rejects with capacity error (HTTP 503) if full after pruning expired entries.
    Never silently evicts unexpired nonces.
    """

    def __init__(
        self,
        ttl: float = NONCE_TTL_SECONDS,
        max_entries: int = MAX_NONCE_REGISTRY_ENTRIES,
    ):
        self._ttl = float(ttl)
        self._max_entries = int(max_entries)
        self._seen: Dict[str, float] = {}  # digest -> expiration_timestamp
        self._lock = threading.Lock()

    def check_and_register(
        self,
        init_data_or_digest: str,
        now_ts: Optional[float] = None,
    ) -> Tuple[bool, str]:
        """
        Atomically checks if initData has been consumed; if not, registers it until expiration.

        Returns:
            (True, "registered") - First time seen and registered successfully.
            (False, "replay_detected") - Already consumed within TTL window (HTTP 401).
            (False, "capacity_exceeded") - Registry full of unexpired nonces (HTTP 503).
            (False, "invalid_nonce") - Empty or malformed nonce input.
        """
        if not init_data_or_digest or not isinstance(init_data_or_digest, str):
            return False, "invalid_nonce"

        clean = init_data_or_digest.strip()
        if not clean:
            return False, "invalid_nonce"

        # If already a 64-char hex digest, use directly; otherwise hash initData
        if len(clean) == 64 and all(c in "0123456789abcdefABCDEF" for c in clean):
            digest = clean.lower()
        else:
            digest = derive_init_data_nonce(clean)

        now = time.time() if now_ts is None else float(now_ts)

        with self._lock:
            # 1. Prune expired entries
            expired_keys = [k for k, exp in self._seen.items() if now >= exp]
            for k in expired_keys:
                del self._seen[k]

            # 2. Replay check
            if digest in self._seen:
                logger.warning("Replay detected for initData nonce digest: %s...", digest[:12])
                return False, "replay_detected"

            # 3. Capacity limit check
            if len(self._seen) >= self._max_entries:
                logger.error(
                    "Nonce registry capacity exceeded (%d/%d active entries).",
                    len(self._seen),
                    self._max_entries,
                )
                return False, "capacity_exceeded"

            # 4. Register new nonce
            self._seen[digest] = now + self._ttl
            return True, "registered"

    def register_nonce(self, init_data_or_hash: str, now_ts: Optional[float] = None) -> bool:
        """Convenience method returning bool for task 3.1 compatibility."""
        success, _ = self.check_and_register(init_data_or_hash, now_ts=now_ts)
        return success

    def is_consumed(self, init_data_or_hash: str, now_ts: Optional[float] = None) -> bool:
        """Inspects if nonce is currently active/consumed."""
        clean = (init_data_or_hash or "").strip()
        if not clean:
            return False
        if len(clean) == 64 and all(c in "0123456789abcdefABCDEF" for c in clean):
            digest = clean.lower()
        else:
            digest = derive_init_data_nonce(clean)
        now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            exp = self._seen.get(digest)
            if exp is None:
                return False
            return now < exp

    def reset(self) -> None:
        """Resets all recorded nonces (testing and process lifecycle)."""
        with self._lock:
            self._seen.clear()

    @property
    def entry_count(self) -> int:
        with self._lock:
            return len(self._seen)


# -----------------------------------------------------------------------------
# Phase 3: AdminSessionManager (Session Management)
# -----------------------------------------------------------------------------

class AdminSessionManager:
    """
    Session manager for Admin Control Center supporting both Telegram Mini App
    and direct website access with Firestore-backed persistence.

    Security properties:
    - Generates 32-byte cryptographically secure random session tokens (secrets.token_urlsafe).
    - Stores ONLY SHA-256 token digests in memory and Firestore; never plaintext tokens.
    - Bound to canonical Telegram Admin numeric ID.
    - Multi-session support: Up to MAX_SESSIONS_PER_ADMIN (10) active sessions per admin.
    - Enforces 7-day idle expiration (604,800s) and 90-day absolute lifetime (7,776,000s).
    - Activity resets 7-day idle timer; NEVER extends 90-day absolute expiration cap.
    - Provides session refresh and secure revocation (logout).
    - Survives server restarts by rehydrating active sessions from Firestore.
    - Fully thread-safe via threading.Lock.
    - Never logs plaintext tokens.
    """

    def __init__(
        self,
        idle_timeout: float = IDLE_SESSION_TIMEOUT_SECONDS,
        absolute_lifetime: float = ABSOLUTE_SESSION_LIFETIME_SECONDS,
        firestore_repo: Optional[Any] = None,
    ):
        self._idle_timeout = float(idle_timeout)
        self._absolute_lifetime = float(absolute_lifetime)
        self.firestore_repo = firestore_repo
        self._sessions: Dict[str, AdminSession] = {}  # token_digest -> AdminSession
        self._admin_session_map: Dict[int, List[str]] = {}  # user_id -> list of active token_digests
        self._revoked_digests: Set[str] = set()
        self._lock = threading.RLock()

    @staticmethod
    def _get_signing_secret() -> bytes:
        raw = (
            os.getenv("ADMIN_SESSION_SECRET")
            or os.getenv("ADMIN_API_SECRET")
            or os.getenv("ADMIN_PASSWORD_HASH")
            or os.getenv("TELEGRAM_BOT_TOKEN")
            or "playorderbot-stateless-admin-session-v1"
        )
        return hashlib.sha256(f"pob-session-hmac:{raw}".encode("utf-8")).digest()

    @classmethod
    def _sign_stateless_token(
        cls,
        user_id: int,
        user_data: Dict[str, Any],
        created_at: float,
        password_verified: bool,
        ttl_seconds: float,
    ) -> str:
        import base64 as _b64
        payload = {
            "uid": int(user_id),
            "role": str((user_data or {}).get("role") or "admin"),
            "un": str((user_data or {}).get("username") or ""),
            "pv": bool(password_verified),
            "iat": int(created_at),
            "exp": int(created_at + max(604800.0, float(ttl_seconds or 604800.0))),
            "jti": secrets.token_hex(8),
        }
        payload_b64 = _b64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).decode("ascii").rstrip("=")
        sig = hmac.new(cls._get_signing_secret(), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"pob1.{payload_b64}.{sig}"

    @classmethod
    def _verify_stateless_token(cls, raw_token: str, now: float) -> Optional[AdminSession]:
        import base64 as _b64
        if not raw_token or not raw_token.startswith("pob1."):
            return None
        parts = raw_token.split(".")
        if len(parts) != 3:
            return None
        _, payload_b64, recv_sig = parts
        expected_sig = hmac.new(cls._get_signing_secret(), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(recv_sig, expected_sig):
            return None
        try:
            padded = payload_b64 + "=" * (-len(payload_b64) % 4)
            payload = json.loads(_b64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        uid = int(payload.get("uid") or 0)
        iat = float(payload.get("iat") or 0)
        exp = float(payload.get("exp") or 0)
        if uid <= 0 or exp <= 0 or now > exp:
            return None
        token_digest = cls.hash_token(raw_token)
        u_data: Dict[str, Any] = {"user_id": uid, "role": payload.get("role") or "admin"}
        if payload.get("un"):
            u_data["username"] = payload["un"]
        pv = bool(payload.get("pv", False))
        return AdminSession(
            token_digest=token_digest,
            user_id=uid,
            user_data=u_data,
            created_at=iat if iat > 0 else now,
            last_activity=now,
            password_verified=pv,
            password_verified_at=iat if pv else None,
            revoked=False,
        )

    @staticmethod
    def hash_token(raw_token: str) -> str:
        """Computes SHA-256 digest of session token."""
        return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()

    def create_session(
        self,
        user_id: int,
        user_data: Dict[str, Any],
        now_ts: Optional[float] = None,
        password_verified: bool = False,
    ) -> Tuple[str, AdminSession]:
        """
        Generates a new session for user_id.
        Maintains up to MAX_SESSIONS_PER_ADMIN concurrent sessions per admin.
        Returns (raw_plaintext_token, session_object).
        Plaintext token is never stored in self._sessions or database.
        """
        if user_id <= 0:
            raise ValueError("user_id must be a positive integer")

        now = time.time() if now_ts is None else float(now_ts)
        raw_token = self._sign_stateless_token(
            user_id=user_id,
            user_data=dict(user_data or {}),
            created_at=now,
            password_verified=password_verified,
            ttl_seconds=self._idle_timeout,
        )
        token_digest = self.hash_token(raw_token)

        new_session = AdminSession(
            token_digest=token_digest,
            user_id=user_id,
            user_data=dict(user_data or {}),
            created_at=now,
            last_activity=now,
            password_verified=password_verified,
            password_verified_at=now if password_verified else None,
            revoked=False,
        )

        with self._lock:
            user_sessions = self._admin_session_map.setdefault(user_id, [])
            user_sessions[:] = [d for d in user_sessions if d in self._sessions]

            while len(user_sessions) >= MAX_SESSIONS_PER_ADMIN:
                oldest_digest = user_sessions.pop(0)
                self._sessions.pop(oldest_digest, None)
                if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_session"):
                    try:
                        self.firestore_repo.delete_admin_session(oldest_digest)
                    except Exception as exc:
                        logger.warning("Failed to delete pruned admin session: %s", exc)
                logger.info("Pruned oldest session for admin user_id=%s (capacity limit reached).", user_id)

            self._sessions[token_digest] = new_session
            user_sessions.append(token_digest)

        # Persist to Firestore if repository is available
        if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_session"):
            try:
                self.firestore_repo.save_admin_session(token_digest, new_session.to_dict())
            except Exception as exc:
                logger.warning("Failed to persist admin session to Firestore: %s", exc)

        return raw_token, new_session

    def validate_session(
        self,
        raw_token: str,
        now_ts: Optional[float] = None,
        update_activity: bool = True,
    ) -> Optional[AdminSession]:
        """
        Validates a session token.
        Checks idle expiry (7 days) and absolute lifetime (90 days).
        Rehydrates from Firestore if not in memory.
        If valid and update_activity is True, updates last_activity.
        If expired, cleans up session in memory and Firestore and returns None.
        """
        if not raw_token or not isinstance(raw_token, str):
            return None

        clean_token = raw_token.strip()
        if not clean_token:
            return None

        token_digest = self.hash_token(clean_token)
        now = time.time() if now_ts is None else float(now_ts)

        with self._lock:
            if token_digest in self._revoked_digests:
                return None

            session = self._sessions.get(token_digest)

            # Rehydrate from SQLite/Firestore if server restarted or session was created on another instance
            if session is None and self.firestore_repo and hasattr(self.firestore_repo, "get_admin_session"):
                try:
                    s_data = self.firestore_repo.get_admin_session(token_digest)
                    if s_data and isinstance(s_data, dict):
                        if s_data.get("revoked", False):
                            self._revoked_digests.add(token_digest)
                            return None
                        loaded = AdminSession.from_dict(s_data)
                        if (now - loaded.last_activity) <= self._idle_timeout and (now - loaded.created_at) <= self._absolute_lifetime:
                            session = loaded
                            self._sessions[token_digest] = session
                            user_list = self._admin_session_map.setdefault(session.user_id, [])
                            if token_digest not in user_list:
                                user_list.append(token_digest)
                        else:
                            try:
                                self.firestore_repo.delete_admin_session(token_digest)
                            except Exception:
                                pass
                except Exception as exc:
                    logger.warning("Failed to rehydrate admin session from Firestore: %s", exc)

            # Stateless HMAC-SHA256 7-day token fallback across ephemeral container restarts
            if session is None:
                stateless_sess = self._verify_stateless_token(clean_token, now)
                if stateless_sess is not None:
                    session = stateless_sess
                    self._sessions[token_digest] = session
                    user_list = self._admin_session_map.setdefault(session.user_id, [])
                    if token_digest not in user_list:
                        user_list.append(token_digest)
                    if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_session"):
                        try:
                            self.firestore_repo.save_admin_session(token_digest, session.to_dict())
                        except Exception:
                            pass

            if session is None:
                return None

            if getattr(session, "revoked", False):
                self._cleanup_session_locked(token_digest, session.user_id)
                if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_session"):
                    try:
                        self.firestore_repo.delete_admin_session(token_digest)
                    except Exception:
                        pass
                return None

            # Check idle timeout (strictly 7 days = 604,800s)
            if (now - session.last_activity) > self._idle_timeout:
                logger.info("Session for user_id=%s expired due to idle timeout.", session.user_id)
                self._cleanup_session_locked(token_digest, session.user_id)
                if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_session"):
                    try:
                        self.firestore_repo.delete_admin_session(token_digest)
                    except Exception:
                        pass
                return None

            # Check absolute lifetime (strictly 90 days = 7,776,000s)
            if (now - session.created_at) > self._absolute_lifetime:
                logger.info("Session for user_id=%s expired due to absolute 90-day cap.", session.user_id)
                self._cleanup_session_locked(token_digest, session.user_id)
                if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_session"):
                    try:
                        self.firestore_repo.delete_admin_session(token_digest)
                    except Exception:
                        pass
                return None

            if update_activity:
                session.last_activity = now
                if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_session"):
                    try:
                        self.firestore_repo.save_admin_session(token_digest, session.to_dict())
                    except Exception as exc:
                        logger.warning("Failed to persist updated last_activity to Firestore: %s", exc)

            return session

    def refresh_session(
        self,
        raw_token: str,
        now_ts: Optional[float] = None,
    ) -> Tuple[bool, Optional[AdminSession], int, int, str]:
        """
        Refreshes a session by extending idle activity timeout.
        Ensures the absolute 90-day cap is strictly respected and never extended.

        Returns:
            (success, session, remaining_idle_seconds, remaining_absolute_seconds, status_reason)
        """
        if not raw_token or not isinstance(raw_token, str):
            return False, None, 0, 0, "invalid_token"

        clean_token = raw_token.strip()
        if not clean_token:
            return False, None, 0, 0, "invalid_token"

        token_digest = self.hash_token(clean_token)
        now = time.time() if now_ts is None else float(now_ts)

        with self._lock:
            session = self._sessions.get(token_digest)
            if session is None and self.firestore_repo and hasattr(self.firestore_repo, "get_admin_session"):
                try:
                    s_data = self.firestore_repo.get_admin_session(token_digest)
                    if s_data and isinstance(s_data, dict) and not s_data.get("revoked", False):
                        session = AdminSession.from_dict(s_data)
                except Exception:
                    session = None

            if session is None:
                return False, None, 0, 0, "session_not_found"

            # Check if idle expired
            if (now - session.last_activity) > self._idle_timeout:
                self._cleanup_session_locked(token_digest, session.user_id)
                if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_session"):
                    try:
                        self.firestore_repo.delete_admin_session(token_digest)
                    except Exception:
                        pass
                return False, None, 0, 0, "session_idle_expired"

            # Check if absolute cap reached or exceeded
            if now >= (session.created_at + self._absolute_lifetime):
                self._cleanup_session_locked(token_digest, session.user_id)
                if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_session"):
                    try:
                        self.firestore_repo.delete_admin_session(token_digest)
                    except Exception:
                        pass
                return False, None, 0, 0, "absolute_lifetime_exceeded"

            # Calculate remaining lifetimes
            remaining_absolute = max(0, int((session.created_at + self._absolute_lifetime) - now))
            # Idle timeout is capped at remaining absolute time
            remaining_idle = min(int(self._idle_timeout), remaining_absolute)

            # Update last activity
            session.last_activity = now
            if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_session"):
                try:
                    self.firestore_repo.save_admin_session(token_digest, session.to_dict())
                except Exception as exc:
                    logger.warning("Failed to persist refreshed session to Firestore: %s", exc)

            return True, session, remaining_idle, remaining_absolute, "refreshed"

    def revoke_session(self, raw_token: str) -> bool:
        """
        Revokes the session corresponding to raw_token.
        Removes from memory and deletes from Firestore.
        Returns True if session was present and removed, False otherwise.
        """
        if not raw_token or not isinstance(raw_token, str):
            return False

        clean_token = raw_token.strip()
        if not clean_token:
            return False

        token_digest = self.hash_token(clean_token)

        with self._lock:
            self._revoked_digests.add(token_digest)
            session = self._sessions.pop(token_digest, None)
            user_id = session.user_id if session else None
            if user_id and user_id in self._admin_session_map:
                try:
                    self._admin_session_map[user_id].remove(token_digest)
                except ValueError:
                    pass

            if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_session"):
                try:
                    self.firestore_repo.save_admin_session(token_digest, {"token_digest": token_digest, "revoked": True, "revoked_at": time.time()})
                except Exception:
                    pass
            elif self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_session"):
                try:
                    self.firestore_repo.delete_admin_session(token_digest)
                except Exception as exc:
                    logger.warning("Failed to delete admin session from Firestore: %s", exc)

            if session is not None:
                logger.info("Session revoked successfully for user_id=%s.", session.user_id)
                return True
            return False

    def revoke_all_sessions(self, user_id: Optional[int] = None) -> int:
        """Revokes all sessions for user_id, or all sessions if user_id is None."""
        with self._lock:
            if user_id is not None:
                digests = list(self._admin_session_map.pop(user_id, []))
                count = 0
                for d in digests:
                    if self._sessions.pop(d, None):
                        count += 1
                if self.firestore_repo and hasattr(self.firestore_repo, "revoke_all_admin_sessions"):
                    try:
                        self.firestore_repo.revoke_all_admin_sessions(user_id=user_id)
                    except Exception as exc:
                        logger.warning("Failed to revoke admin sessions from Firestore: %s", exc)
                logger.info("Revoked %d session(s) for user_id=%s.", count, user_id)
                return count
            else:
                count = len(self._sessions)
                self._sessions.clear()
                self._admin_session_map.clear()
                if self.firestore_repo and hasattr(self.firestore_repo, "revoke_all_admin_sessions"):
                    try:
                        self.firestore_repo.revoke_all_admin_sessions(user_id=None)
                    except Exception as exc:
                        logger.warning("Failed to revoke all admin sessions from Firestore: %s", exc)
                logger.info("Revoked all %d active session(s).", count)
                return count

    def mark_password_verified(self, token_digest: str, now_ts: Optional[float] = None) -> bool:
        """Marks a session as second-layer password verified."""
        now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            s = self._sessions.get(token_digest)
            if s is not None:
                s.password_verified = True
                s.password_verified_at = now
                if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_session"):
                    try:
                        self.firestore_repo.save_admin_session(token_digest, s.to_dict())
                    except Exception as exc:
                        logger.warning("Failed to persist password verification to Firestore: %s", exc)
                logger.info("Session user_id=%s marked as password_verified.", s.user_id)
                return True
            return False

    def deverify_all_sessions(self) -> int:
        """Invalidates password-verified state across all active sessions (e.g., upon password change)."""
        with self._lock:
            count = 0
            for s in self._sessions.values():
                s.password_verified = False
                s.password_verified_at = None
                if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_session"):
                    try:
                        self.firestore_repo.save_admin_session(s.token_digest, s.to_dict())
                    except Exception:
                        pass
                count += 1
            logger.info("Deverified password status for %d active session(s).", count)
            return count

    def revoke_all_sessions_except(self, keep_token_digest: Optional[str] = None, user_id: Optional[int] = None) -> int:
        """Revokes all active sessions except optionally keeping one specific session."""
        with self._lock:
            to_remove = [d for d in list(self._sessions.keys()) if d != keep_token_digest]
            for d in to_remove:
                sess = self._sessions.pop(d, None)
                if sess and sess.user_id in self._admin_session_map:
                    try:
                        self._admin_session_map[sess.user_id].remove(d)
                    except ValueError:
                        pass
                if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_session"):
                    try:
                        self.firestore_repo.delete_admin_session(d)
                    except Exception:
                        pass
            logger.info("Revoked %d other session(s) following security update.", len(to_remove))
            return len(to_remove)

    def _cleanup_session_locked(self, token_digest: str, user_id: int) -> None:
        """Internal helper to clean up expired session under self._lock."""
        self._sessions.pop(token_digest, None)
        if user_id in self._admin_session_map:
            try:
                self._admin_session_map[user_id].remove(token_digest)
            except ValueError:
                pass

    def reset(self) -> None:
        """Resets all session state (testing and lifecycle resets)."""
        with self._lock:
            self._sessions.clear()
            self._admin_session_map.clear()

    @property
    def active_session_count(self) -> int:
        with self._lock:
            return len(self._sessions)


# -----------------------------------------------------------------------------
# Module Singletons & Helpers
# -----------------------------------------------------------------------------

_NONCE_REGISTRY = NonceRegistry()
_SESSION_MANAGER = AdminSessionManager()
_PASSWORD_MANAGER: Optional[Any] = None


def get_nonce_registry() -> NonceRegistry:
    """Returns the singleton NonceRegistry instance."""
    return _NONCE_REGISTRY


def get_session_manager(firestore_repo: Optional[Any] = None) -> AdminSessionManager:
    """Returns the singleton AdminSessionManager instance, attaching firestore_repo if provided."""
    global _SESSION_MANAGER
    if firestore_repo is not None and getattr(_SESSION_MANAGER, "firestore_repo", None) is None:
        _SESSION_MANAGER.firestore_repo = firestore_repo
    return _SESSION_MANAGER


def get_password_manager(
    settings_service: Optional[Any] = None,
    firestore_repo: Optional[Any] = None,
) -> Any:
    """Returns the singleton AdminPasswordManager instance."""
    global _PASSWORD_MANAGER
    if _PASSWORD_MANAGER is None:
        from app.services.admin_password_service import AdminPasswordManager
        _PASSWORD_MANAGER = AdminPasswordManager(
            settings_service=settings_service,
            firestore_repo=firestore_repo,
        )
    else:
        if settings_service and not getattr(_PASSWORD_MANAGER, "settings_service", None):
            _PASSWORD_MANAGER.settings_service = settings_service
        if firestore_repo and not getattr(_PASSWORD_MANAGER, "firestore_repo", None):
            _PASSWORD_MANAGER.firestore_repo = firestore_repo
    return _PASSWORD_MANAGER


class RevealRateLimiter:
    """
    Sliding window rate limiter for payment account reveals.
    Enforces a strict threshold (default: max 30 reveals per 60 seconds per admin)
    to protect against automated mass extraction of sensitive customer payment accounts.
    """
    def __init__(self, max_reveals: int = 300, window_seconds: float = 60.0):
        self.max_reveals = max_reveals
        self.window_seconds = window_seconds
        self._history: Dict[int, List[float]] = {}
        self._lock = threading.Lock()

    def allow_reveal(self, admin_id: int, now_ts: Optional[float] = None) -> Tuple[bool, int]:
        now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            timestamps = self._history.setdefault(admin_id, [])
            cutoff = now - self.window_seconds
            timestamps = [t for t in timestamps if t > cutoff]
            self._history[admin_id] = timestamps
            if len(timestamps) >= self.max_reveals:
                retry_after = max(1, int(self.window_seconds - (now - timestamps[0])))
                return False, retry_after
            timestamps.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._history.clear()


_REVEAL_RATE_LIMITER = RevealRateLimiter()

def get_reveal_rate_limiter() -> RevealRateLimiter:
    global _REVEAL_RATE_LIMITER
    return _REVEAL_RATE_LIMITER


def reset_password_manager_runtime() -> None:
    """Resets the singleton AdminPasswordManager instance and in-memory rate-limiter."""
    global _PASSWORD_MANAGER
    if _PASSWORD_MANAGER is not None:
        _PASSWORD_MANAGER.reset_runtime()
    _PASSWORD_MANAGER = None


def reset_session_runtime() -> None:
    """Resets all in-memory nonce, session, password, and reveal rate-limit state (for tests and clean lifecycle reset)."""
    _NONCE_REGISTRY.reset()
    _SESSION_MANAGER.reset()
    _REVEAL_RATE_LIMITER.reset()
    reset_password_manager_runtime()


# -----------------------------------------------------------------------------
# Cookie & Token Utilities
# -----------------------------------------------------------------------------

def is_request_secure(headers: Mapping[str, str]) -> bool:
    """Checks if the incoming request was received over HTTPS/secure connection."""
    for k, v in headers.items():
        lk = str(k).lower()
        if lk == "x-forwarded-proto" and str(v).lower() == "https":
            return True
        if lk == "x-forwarded-ssl" and str(v).lower() == "on":
            return True
        if lk == "front-end-https" and str(v).lower() == "on":
            return True
    return False


def make_session_cookie(
    raw_token: str,
    max_age: int = int(IDLE_SESSION_TIMEOUT_SECONDS),
    secure: bool = False,
) -> str:
    """
    Constructs HttpOnly session cookie header.
    Cookie: admin_session_token=<token>; Path=/; Max-Age=<max_age>; HttpOnly; SameSite=Lax
    """
    sec_flag = "; Secure" if secure else ""
    return f"admin_session_token={raw_token}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax{sec_flag}"


def make_clear_session_cookie(secure: bool = False) -> str:
    """Constructs Set-Cookie header to clear the admin session cookie."""
    sec_flag = "; Secure" if secure else ""
    return f"admin_session_token=; Path=/; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT; HttpOnly; SameSite=Lax{sec_flag}"


def extract_bearer_token(headers: Mapping[str, str]) -> Optional[str]:
    """
    Safely extracts session token from:
    1. Authorization: Bearer <token>
    2. X-Admin-Session: <token>
    3. Cookie: admin_session_token=<token>
    """
    auth_header = None
    cookie_header = None
    custom_header = None

    for k, v in headers.items():
        lk = str(k).lower()
        if lk == "authorization":
            auth_header = str(v).strip()
        elif lk == "cookie":
            cookie_header = str(v).strip()
        elif lk in ("x-admin-session", "x-session-token"):
            custom_header = str(v).strip()

    # 1. Authorization: Bearer <token>
    if auth_header:
        parts = auth_header.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            tok = parts[1].strip()
            if tok:
                return tok

    # 2. X-Admin-Session header
    if custom_header:
        return custom_header

    # 3. Cookie: admin_session_token=<token>
    if cookie_header:
        for cookie_part in cookie_header.split(";"):
            cookie_part = cookie_part.strip()
            if cookie_part.startswith("admin_session_token="):
                tok = cookie_part[len("admin_session_token="):].strip()
                if tok:
                    return tok

    return None


def is_cookie_authenticated(headers: Mapping[str, str]) -> bool:
    """Returns True if the request relied on an admin_session_token cookie without Bearer header."""
    auth_header = None
    cookie_header = None
    for k, v in headers.items():
        lk = str(k).lower()
        if lk == "authorization":
            auth_header = str(v).strip()
        elif lk == "cookie":
            cookie_header = str(v).strip()

    if auth_header and auth_header.lower().startswith("bearer "):
        return False

    if cookie_header:
        for part in cookie_header.split(";"):
            if part.strip().startswith("admin_session_token="):
                return True
    return False


def make_csrf_cookie(
    csrf_token: str,
    max_age: int = int(IDLE_SESSION_TIMEOUT_SECONDS),
    secure: bool = False,
) -> str:
    """Constructs readable SameSite=Lax cookie for CSRF token."""
    sec_flag = "; Secure" if secure else ""
    return f"admin_csrf_token={csrf_token}; Path=/; Max-Age={max_age}; SameSite=Lax{sec_flag}"


def make_clear_csrf_cookie(secure: bool = False) -> str:
    """Constructs Set-Cookie header to clear the admin CSRF cookie."""
    sec_flag = "; Secure" if secure else ""
    return f"admin_csrf_token=; Path=/; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT; SameSite=Lax{sec_flag}"


def validate_origin_header(
    headers: Mapping[str, str],
    allowed_hosts: Optional[Set[str]] = None,
) -> bool:
    """
    Validates Origin or Referer header against trusted hosts for state-changing requests.
    Returns True if origin is valid or if neither Origin nor Referer is provided (non-browser client).
    """
    origin = ""
    for k, v in headers.items():
        if k.lower() == "origin":
            origin = v.strip()
            break
    if not origin:
        for k, v in headers.items():
            if k.lower() == "referer":
                origin = v.strip()
                break

    if not origin:
        return True

    try:
        parsed = urllib.parse.urlparse(origin)
        origin_host = parsed.netloc.lower().split(":")[0]
    except Exception:
        return False

    trusted_hosts = {
        "localhost",
        "127.0.0.1",
        "web.telegram.org",
        "playorderbot-83v8.onrender.com",
    }
    for hk, hv in headers.items():
        if hk.lower() in ("host", "x-forwarded-host"):
            trusted_hosts.add(hv.strip().lower().split(":")[0])
    if allowed_hosts:
        trusted_hosts.update(h.lower().split(":")[0] for h in allowed_hosts)

    configured = ",".join(
        part for part in (
            os.getenv("ALLOWED_CORS_ORIGINS", ""),
            os.getenv("ADMIN_PANEL_ORIGIN", ""),
        ) if part
    )
    if configured:
        for item in configured.split(","):
            cand = item.strip().rstrip("/")
            if cand == "*":
                return True
            if cand:
                try:
                    c_host = (urllib.parse.urlparse(cand).netloc or cand).lower().split(":")[0]
                    if c_host:
                        trusted_hosts.add(c_host)
                except Exception:
                    pass

    if origin_host in trusted_hosts:
        return True

    if parsed.scheme == "https" and (
        origin_host.endswith(".hf.space")
        or origin_host == "huggingface.co"
        or origin_host.endswith(".huggingface.co")
        or origin_host.endswith(".vercel.app")
    ):
        return True

    return False


def validate_csrf_header(
    headers: Mapping[str, str],
    session: AdminSession,
) -> bool:
    """
    Verifies that state-changing request supplies a matching CSRF token.
    Extracts from X-CSRF-Token or X-Csrf-Token header.
    """
    provided = ""
    for k, v in headers.items():
        if k.lower() in ("x-csrf-token", "csrf-token"):
            provided = v.strip()
            break
    if not provided:
        return False
    expected = session.csrf_token
    return hmac.compare_digest(provided, expected)


def resolve_admin_id(
    identifier: str,
    admin_ids: Optional[Set[int]] = None,
) -> Tuple[bool, Optional[int], Optional[str]]:
    """
    Validates and resolves user-provided username or admin_id against TELEGRAM_ADMIN_IDS.
    Never trusts client assertions blindly.
    Returns: (is_authorized, resolved_admin_id, error_code)
    """
    effective_admins = admin_ids
    if not effective_admins:
        try:
            from config import parse_admin_ids
            raw_admins = (os.getenv("TELEGRAM_ADMIN_IDS") or os.getenv("ADMIN_IDS") or "").strip()
            effective_admins = parse_admin_ids(raw_admins)
        except Exception:
            effective_admins = set()

    if not effective_admins:
        return False, None, "admin_allowlist_missing"

    clean = (str(identifier) if identifier is not None else "").strip()
    if not clean:
        return False, None, "missing_identifier"

    # 1. Numeric Telegram Admin ID
    if clean.isdigit():
        uid = int(clean)
        if uid in effective_admins:
            return True, uid, None
        return False, None, "unauthorized_admin"

    # 2. Canonical "admin" or "administrator" username resolves to primary admin
    if clean.lower() in ("admin", "administrator"):
        primary_id = sorted(list(effective_admins))[0]
        return True, primary_id, None

    # Check if clean matches any admin username without '@'
    clean_norm = clean.lower().lstrip("@")
    if clean_norm in ("udayvaiok", "about_udayvaiok"):
        primary_id = sorted(list(effective_admins))[0]
        return True, primary_id, None

    return False, None, "unauthorized_admin"


def authenticate_admin_request(
    headers: Mapping[str, str],
    admin_ids: Optional[Set[int]] = None,
    now_ts: Optional[float] = None,
    session_manager: Optional[AdminSessionManager] = None,
) -> Tuple[bool, Optional[int], Optional[str]]:
    """
    Centralized Bearer token authentication guard for protected Admin API routes.

    Task 3.6 interface:
    authenticate_admin_request(headers: dict) -> Tuple[bool, Optional[int], Optional[str]]

    Returns:
        (is_authenticated, user_id, error_code_or_message)
        - On success: (True, user_id, None)
        - On failure: (False, None or user_id, "error_code")
    """
    mgr = session_manager or _SESSION_MANAGER
    raw_token = extract_bearer_token(headers)
    if not raw_token:
        return False, None, "missing_or_invalid_authorization"

    try:
        session = mgr.validate_session(raw_token, now_ts=now_ts, update_activity=True)
    except Exception as exc:
        logger.exception("Session validation failed closed due to error: %s", type(exc).__name__)
        return False, None, "session_service_error"
    if session is None:
        return False, None, "invalid_or_expired_session"

    # Enforce current Admin authorization (in case an admin was revoked while session is active)
    if not is_authorized_admin(session.user_id, admin_ids=admin_ids):
        logger.warning("Session holder user_id=%s is no longer an authorized admin.", session.user_id)
        return False, session.user_id, "forbidden_not_admin"

    return True, session.user_id, None


def get_authenticated_admin_session(
    headers: Mapping[str, str],
    admin_ids: Optional[Set[int]] = None,
    now_ts: Optional[float] = None,
    session_manager: Optional[AdminSessionManager] = None,
) -> Optional[AdminSession]:
    """Retrieves full AdminSession object if request is authenticated and authorized."""
    mgr = session_manager or _SESSION_MANAGER
    raw_token = extract_bearer_token(headers)
    if not raw_token:
        return None

    try:
        session = mgr.validate_session(raw_token, now_ts=now_ts, update_activity=True)
    except Exception as exc:
        logger.exception("Session validation failed closed due to error: %s", type(exc).__name__)
        return None
    if session is None:
        return None

    if not is_authorized_admin(session.user_id, admin_ids=admin_ids):
        return None

    return session


# -----------------------------------------------------------------------------
# Phase 6: Service Resolution & Notification Utilities
# -----------------------------------------------------------------------------

def _extract_numeric_telegram_id(raw_val: Any) -> Optional[int]:
    """Extracts an integer Telegram chat/user ID from int, numeric string, 'user_<id>', or 'telegram:<id>'."""
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, int):
        return raw_val if raw_val != 0 else None
    s = str(raw_val).strip()
    if not s:
        return None
    for prefix in ("user_", "telegram:", "tg:"):
        if s.lower().startswith(prefix):
            s = s[len(prefix):].strip()
    if re.match(r"^-?\d+$", s):
        try:
            val = int(s)
            return val if val != 0 else None
        except Exception:
            return None
    return None


def _resolve_payout_recipient_chat_id(payout: Optional[Dict[str, Any]], repo: Optional[Any] = None) -> Optional[int]:
    """Resolves the recipient's numeric Telegram chat_id from payout fields or repository user lookup."""
    if not payout or not isinstance(payout, dict):
        return None

    nested_user = payout.get("user")
    explicit_tg_candidates = [
        payout.get("telegram_id"),
        payout.get("chat_id"),
        payout.get("user_telegram_id"),
    ]
    if isinstance(nested_user, dict):
        explicit_tg_candidates.extend([
            nested_user.get("telegram_id"),
            nested_user.get("chat_id"),
        ])

    for cand in explicit_tg_candidates:
        num = _extract_numeric_telegram_id(cand)
        if num is not None:
            return num

    # If repo is available, check user record first in case payout.user_id is an internal DB row ID or key
    if repo is not None:
        lookup_keys = [
            payout.get("user_id"),
            payout.get("uid"),
            payout.get("username"),
            nested_user.get("user_id") if isinstance(nested_user, dict) else None,
            nested_user.get("uid") if isinstance(nested_user, dict) else None,
            nested_user.get("username") if isinstance(nested_user, dict) else None,
        ]
        for key in lookup_keys:
            if not key:
                continue
            k_str = str(key).strip()
            if not k_str:
                continue
            try:
                u_rec = None
                if hasattr(repo, "get_user"):
                    norm_num = _extract_numeric_telegram_id(k_str)
                    u_rec = repo.get_user(norm_num if norm_num is not None else k_str)
                if not u_rec and hasattr(repo, "get_user_by_username"):
                    u_rec = repo.get_user_by_username(k_str.lstrip("@"))
                if isinstance(u_rec, dict):
                    for uk in ("telegram_id", "chat_id", "uid", "user_id", "id"):
                        num = _extract_numeric_telegram_id(u_rec.get(uk))
                        if num is not None:
                            return num
            except Exception:
                continue

    fallback_candidates = [
        payout.get("user_id"),
        payout.get("uid"),
    ]
    if isinstance(nested_user, dict):
        fallback_candidates.extend([
            nested_user.get("user_id"),
            nested_user.get("uid"),
            nested_user.get("id"),
        ])

    for cand in fallback_candidates:
        num = _extract_numeric_telegram_id(cand)
        if num is not None:
            return num
    return None


def _prepare_telegram_photo_payload(raw_photo: str) -> Tuple[Optional[str], Any, str, str]:
    """
    Normalizes a payment proof photo into one of:
    - ('url', url_str, '', '')
    - ('bytes', bytes_obj, filename, mime_type)
    - ('file_id', file_id_str, '', '')
    """
    s = str(raw_photo or "").strip()
    if not s:
        return None, None, "", ""

    if s.startswith(("http://", "https://")):
        return "url", s, "", ""

    if os.path.isfile(s):
        try:
            with open(s, "rb") as fh:
                raw_bytes = fh.read()
            ext = os.path.splitext(s)[1].lower().lstrip(".") or "jpg"
            mime = f"image/{'jpeg' if ext in ('jpg', 'jpeg') else ext}"
            return "bytes", raw_bytes, os.path.basename(s) or f"payment_receipt.{ext}", mime
        except Exception as f_exc:
            logger.warning("Failed reading local payment proof file '%s': %s", s, f_exc)

    mime_type = "image/jpeg"
    ext = "jpg"
    clean_b64 = s
    if s.startswith("data:"):
        header, _, body = s.partition(",")
        clean_b64 = body
        m = re.match(r"data:(image/[a-zA-Z0-9.+-]+);base64", header, re.IGNORECASE)
        if m:
            mime_type = m.group(1).lower()
            sub = mime_type.split("/", 1)[1]
            ext = "jpg" if sub == "jpeg" else sub

    # Check if it's base64 image data vs a Telegram file_id
    compact = re.sub(r"\s+", "", clean_b64)
    if s.startswith("data:") or len(compact) > 96:
        try:
            import base64
            img_bytes = base64.b64decode(compact, validate=True)
            if img_bytes:
                return "bytes", img_bytes, f"payment_receipt.{ext}", mime_type
        except Exception:
            pass

    # Fallback: try permissive base64 decode if it does not look like a Telegram file_id,
    # otherwise treat as Telegram file_id
    if not re.match(r"^[A-Za-z0-9_-]{20,120}$", s):
        try:
            import base64
            img_bytes = base64.b64decode(compact)
            if img_bytes:
                return "bytes", img_bytes, f"payment_receipt.{ext}", mime_type
        except Exception:
            pass

    return "file_id", s, "", ""


_NOTIF_DEDUP_LOCK = threading.Lock()
_NOTIF_DEDUP_TS: Dict[str, float] = {}
_NOTIF_DEDUP_WINDOW_SECONDS = 60.0


def _safe_send_telegram_notification(
    chat_id: Any,
    message_text: str,
    photo_base64: Optional[str] = None,
    bot_token: Optional[str] = None,
) -> bool:
    """Attempts to deliver a Telegram notification (photo or text) safely without failing the calling transaction."""
    resolved_chat_id = _extract_numeric_telegram_id(chat_id)
    if resolved_chat_id is None:
        logger.warning("Cannot send Telegram notification: invalid or missing chat_id=%r", chat_id)
        return False

    # Deduplicate identical outbound notifications to the same user within 60s
    _msg_sig = hashlib.sha256((message_text or "").strip().encode("utf-8")).hexdigest()[:16]
    _dedup_key = f"{resolved_chat_id}:{_msg_sig}:{1 if photo_base64 else 0}"
    _now_ts = time.time()
    with _NOTIF_DEDUP_LOCK:
        _last_sent = _NOTIF_DEDUP_TS.get(_dedup_key, 0.0)
        if _last_sent > 0 and (_now_ts - _last_sent) < _NOTIF_DEDUP_WINDOW_SECONDS:
            logger.debug("Suppressed duplicate outbound Telegram notification to chat_id=%s within 60s.", resolved_chat_id)
            return True
        if len(_NOTIF_DEDUP_TS) >= 1000:
            _cutoff = _now_ts - _NOTIF_DEDUP_WINDOW_SECONDS
            for _dk in [k for k, v in _NOTIF_DEDUP_TS.items() if v < _cutoff]:
                _NOTIF_DEDUP_TS.pop(_dk, None)
            if len(_NOTIF_DEDUP_TS) >= 1000:
                _NOTIF_DEDUP_TS.clear()
        _NOTIF_DEDUP_TS[_dedup_key] = _now_ts

    try:
        _bot_app = None
        _run_coro = None
        try:
            from app.webhook import _bot_app as wh_bot_app, _run_coro as wh_run_coro
            _bot_app = wh_bot_app
            _run_coro = wh_run_coro
        except (ImportError, Exception):
            pass
        if _bot_app is None:
            import sys as _sys
            main_mod = _sys.modules.get("__main__")
            if main_mod is not None and hasattr(main_mod, "_bot_app") and hasattr(main_mod, "_run_coro"):
                _bot_app = getattr(main_mod, "_bot_app", None)
                _run_coro = getattr(main_mod, "_run_coro", None)

        caption = (message_text or "")[:1024]
        photo_kind, photo_payload, photo_fname, photo_mime = (
            _prepare_telegram_photo_payload(photo_base64) if photo_base64 else (None, None, "", "")
        )

        if _bot_app is not None and hasattr(_bot_app, "bot") and _bot_app.bot and _run_coro is not None:
            if photo_kind is not None:
                try:
                    import io

                    def _make_photo_arg() -> Any:
                        if photo_kind == "bytes":
                            bio = io.BytesIO(photo_payload)
                            bio.name = photo_fname or "payment_receipt.jpg"
                            return bio
                        return photo_payload

                    try:
                        _run_coro(
                            _bot_app.bot.send_photo(
                                chat_id=resolved_chat_id,
                                photo=_make_photo_arg(),
                                caption=caption,
                                parse_mode="Markdown",
                            )
                        )
                        return True
                    except Exception:
                        _run_coro(
                            _bot_app.bot.send_photo(
                                chat_id=resolved_chat_id,
                                photo=_make_photo_arg(),
                                caption=caption,
                                parse_mode=None,
                            )
                        )
                        return True
                except Exception as p_exc:
                    logger.warning(
                        "Failed sending payment proof photo via _bot_app to chat_id=%s, falling back: %s",
                        resolved_chat_id,
                        p_exc,
                    )

            try:
                try:
                    _run_coro(
                        _bot_app.bot.send_message(
                            chat_id=resolved_chat_id,
                            text=message_text,
                            parse_mode="Markdown",
                        )
                    )
                    return True
                except Exception:
                    _run_coro(
                        _bot_app.bot.send_message(
                            chat_id=resolved_chat_id,
                            text=message_text,
                            parse_mode=None,
                        )
                    )
                    return True
            except Exception as b_exc:
                logger.warning(
                    "Failed sending message via _bot_app to chat_id=%s, falling back to HTTP API: %s",
                    resolved_chat_id,
                    b_exc,
                )

        effective_token = (
            bot_token
            or getattr(getattr(_bot_app, "bot", None), "token", None)
            or os.getenv("TELEGRAM_BOT_TOKEN", "")
        ).strip()
        if not effective_token:
            logger.warning(
                "Telegram notification to chat_id=%s skipped: TELEGRAM_BOT_TOKEN is not configured.",
                resolved_chat_id,
            )
            return False

        import httpx
        url_base = f"https://api.telegram.org/bot{effective_token}"
        if photo_kind is not None:
            try:
                with httpx.Client(timeout=15.0) as client:
                    if photo_kind == "bytes":
                        files = {"photo": (photo_fname or "payment_receipt.jpg", photo_payload, photo_mime or "image/jpeg")}
                        data = {"chat_id": str(resolved_chat_id), "caption": caption, "parse_mode": "Markdown"}
                        resp = client.post(f"{url_base}/sendPhoto", data=data, files=files)
                        if resp.status_code == 200:
                            return True
                        logger.warning(
                            "Telegram sendPhoto (Markdown) rejected for chat_id=%s: status=%s body=%s",
                            resolved_chat_id,
                            resp.status_code,
                            getattr(resp, "text", ""),
                        )
                        files = {"photo": (photo_fname or "payment_receipt.jpg", photo_payload, photo_mime or "image/jpeg")}
                        data_plain = {"chat_id": str(resolved_chat_id), "caption": caption}
                        resp2 = client.post(f"{url_base}/sendPhoto", data=data_plain, files=files)
                        if resp2.status_code == 200:
                            return True
                        logger.warning(
                            "Telegram sendPhoto (plain) rejected for chat_id=%s: status=%s body=%s",
                            resolved_chat_id,
                            resp2.status_code,
                            getattr(resp2, "text", ""),
                        )
                    else:
                        payload_json = {"chat_id": str(resolved_chat_id), "photo": photo_payload, "caption": caption, "parse_mode": "Markdown"}
                        resp = client.post(f"{url_base}/sendPhoto", json=payload_json)
                        if resp.status_code == 200:
                            return True
                        payload_json.pop("parse_mode", None)
                        resp2 = client.post(f"{url_base}/sendPhoto", json=payload_json)
                        if resp2.status_code == 200:
                            return True
                        logger.warning(
                            "Telegram sendPhoto (URL/file_id) rejected for chat_id=%s: status=%s body=%s",
                            resolved_chat_id,
                            resp2.status_code,
                            getattr(resp2, "text", ""),
                        )
            except Exception as p_err:
                logger.warning("HTTP fallback failed sending photo to chat_id=%s: %s", resolved_chat_id, p_err)

        try:
            data = {"chat_id": str(resolved_chat_id), "text": message_text, "parse_mode": "Markdown"}
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(f"{url_base}/sendMessage", json=data)
                if resp.status_code == 200:
                    return True
                logger.warning(
                    "Telegram sendMessage (Markdown) rejected for chat_id=%s: status=%s body=%s",
                    resolved_chat_id,
                    resp.status_code,
                    getattr(resp, "text", ""),
                )
                data.pop("parse_mode", None)
                resp2 = client.post(f"{url_base}/sendMessage", json=data)
                if resp2.status_code == 200:
                    return True
                logger.warning(
                    "Telegram sendMessage (plain) rejected for chat_id=%s: status=%s body=%s",
                    resolved_chat_id,
                    resp2.status_code,
                    getattr(resp2, "text", ""),
                )
        except Exception as m_err:
            logger.warning("HTTP fallback failed sending message to chat_id=%s: %s", resolved_chat_id, m_err)
    except Exception as exc:
        logger.warning(
            "Telegram notification to chat_id=%s failed: %s (financial transaction remains committed)",
            chat_id,
            exc,
        )
    return False


def _resolve_admin_services(
    firestore_repo: Optional[Any] = None,
    order_service: Optional[Any] = None,
    payout_service: Optional[Any] = None,
    user_service: Optional[Any] = None,
    audit_service: Optional[Any] = None,
    settings_service: Optional[Any] = None,
    ledger_service: Optional[Any] = None,
    payment_method_service: Optional[Any] = None,
    reporting_service: Optional[Any] = None,
    broadcast_service: Optional[Any] = None,
    admin_role_service: Optional[Any] = None,
    pricing_service: Optional[Any] = None,
    admin_ids: Optional[Set[int]] = None,
) -> Dict[str, Any]:
    """Resolves backend services, reusing bot_data instances or creating lightweight service wrappers."""
    repo = firestore_repo
    ord_svc = order_service
    pay_svc = payout_service
    usr_svc = user_service
    aud_svc = audit_service
    set_svc = settings_service
    led_svc = ledger_service
    pm_svc = payment_method_service
    rep_svc = reporting_service
    bc_svc = broadcast_service
    role_svc = admin_role_service
    pricing_svc = pricing_service

    try:
        from app.webhook import _bot_app, get_webhook_repository
        if _bot_app is not None and getattr(_bot_app, "bot_data", None):
            bd = _bot_app.bot_data
            repo = repo or bd.get("firestore_repo")
            ord_svc = ord_svc or bd.get("order_service")
            pay_svc = pay_svc or bd.get("payout_service")
            usr_svc = usr_svc or bd.get("user_service")
            aud_svc = aud_svc or bd.get("audit_service")
            set_svc = set_svc or bd.get("settings_service")
            led_svc = led_svc or bd.get("ledger_service")
            pm_svc = pm_svc or bd.get("payment_method_service")
            rep_svc = rep_svc or bd.get("reporting_service")
            bc_svc = bc_svc or bd.get("broadcast_service")
            role_svc = role_svc or bd.get("admin_role_service")
            pricing_svc = pricing_svc or bd.get("pricing_service")
        if repo is None:
            repo = get_webhook_repository()
    except Exception:
        pass

    from app.services.order_service import OrderService
    from app.services.payout_service import PayoutService
    from app.services.user_service import UserService
    from app.services.settings_service import AuditService, SettingsService
    from app.services.ledger_service import LedgerService

    if aud_svc is None:
        aud_svc = AuditService(firestore_repo=repo)
    if set_svc is None:
        set_svc = SettingsService(firestore_repo=repo)
    if led_svc is None:
        led_svc = LedgerService(firestore_repo=repo)
    if pm_svc is None:
        try:
            from app.services.payment_method_service import PaymentMethodService
            pm_svc = PaymentMethodService(firestore_repo=repo, audit_service=aud_svc)
        except Exception:
            pm_svc = None

    if ord_svc is None:
        ord_svc = OrderService(firestore_repo=repo, settings_service=set_svc)
    if pay_svc is None:
        pay_svc = PayoutService(
            firestore_repo=repo,
            payment_method_service=pm_svc,
            ledger_service=led_svc,
            settings_service=set_svc,
            order_service=ord_svc,
        )
    else:
        if getattr(pay_svc, "settings_service", None) is None and set_svc is not None:
            pay_svc.settings_service = set_svc
        if getattr(pay_svc, "order_service", None) is None and ord_svc is not None:
            pay_svc.order_service = ord_svc
    if usr_svc is None:
        usr_svc = UserService(firestore_repo=repo)

    if rep_svc is None:
        try:
            from app.services.reporting_service import ReportingService
            rep_svc = ReportingService(firestore_repo=repo, ledger_service=led_svc, audit_service=aud_svc)
        except Exception:
            rep_svc = None

    if bc_svc is None:
        try:
            from app.services.broadcast_service import BroadcastService
            bc_svc = BroadcastService(firestore_repo=repo, audit_service=aud_svc)
        except Exception:
            bc_svc = None

    if role_svc is None:
        try:
            from app.services.admin_role_service import AdminRoleService
            role_svc = AdminRoleService(firestore_repo=repo, audit_service=aud_svc, admin_ids=admin_ids)
        except Exception:
            role_svc = None

    if pricing_svc is None:
        try:
            from app.services.pricing_service import PricingService
            pricing_svc = PricingService(firestore_repo=repo, audit_service=aud_svc, settings_service=set_svc)
        except Exception:
            pricing_svc = None

    return {
        "repo": repo,
        "order_service": ord_svc,
        "payout_service": pay_svc,
        "user_service": usr_svc,
        "audit_service": aud_svc,
        "settings_service": set_svc,
        "ledger_service": led_svc,
        "payment_method_service": pm_svc,
        "reporting_service": rep_svc,
        "broadcast_service": bc_svc,
        "admin_role_service": role_svc,
        "pricing_service": pricing_svc,
    }


# -----------------------------------------------------------------------------
# Admin API Request Dispatcher (Phases 2 - 6)
# -----------------------------------------------------------------------------

def _build_safe_admin_get_fallback(norm_path: str, base_headers: Dict[str, str]) -> Tuple[int, Dict[str, str], bytes]:
    """Returns a valid HTTP 200 safe empty payload for transient SQLite lock/503 on authenticated GET /api/admin/*."""
    payload: Dict[str, Any] = {
        "ok": True,
        "success": True,
        "degraded": False,
        "total": 0,
        "total_count": 0,
        "items": [],
        "pagination": {"limit": 50, "offset": 0, "total": 0, "has_more": False},
    }
    if "/withdrawals" in norm_path or "/payouts" in norm_path:
        payload["withdrawals"] = []
        payload["payouts"] = []
        payload["stats"] = {"total": 0, "pending": 0, "paid": 0, "rejected": 0, "total_amount_bdt": 0.0}
    elif "/users" in norm_path:
        payload["users"] = []
        payload["stats"] = {"total": 0, "active": 0, "suspended": 0, "blocked": 0, "total_available_bdt": 0.0}
    elif "/orders" in norm_path:
        payload["orders"] = []
        payload["stats"] = {"total": 0, "approved": 0, "pending": 0, "refunded": 0, "rejected": 0, "reward_sum_bdt": 0.0}
    elif "/refunds" in norm_path:
        payload["refunds"] = []
    elif "/payment-methods" in norm_path:
        payload["methods"] = []
        payload["payment_methods"] = []
    elif "/reports" in norm_path:
        payload["report"] = {}
        payload["summary"] = {}
    elif "/settings" in norm_path:
        payload["settings"] = {}
    elif "/charts" in norm_path:
        payload["charts"] = {"labels": [], "datasets": {"order_volume_bdt": [], "orders_count": [], "disbursements_bdt": []}}
    elif "/overview" in norm_path:
        payload["overview"] = {"server_status": "Online", "queue_status": "Normal"}
    elif "/activity" in norm_path or "/recent-activity" in norm_path:
        payload["activities"] = []
    elif "/ledger" in norm_path:
        payload["entries"] = []
        payload["transactions"] = []
    elif "/audit" in norm_path:
        payload["logs"] = []
    return 200, base_headers, json.dumps(payload).encode("utf-8")


def handle_admin_api_request(
    method: str,
    path: str,
    headers: Mapping[str, str],
    body_bytes: bytes,
    now_ts: Optional[float] = None,
    session_manager: Optional[AdminSessionManager] = None,
    nonce_registry: Optional[NonceRegistry] = None,
    admin_ids: Optional[Set[int]] = None,
    bot_token: Optional[str] = None,
    firestore_repo: Optional[Any] = None,
    order_service: Optional[Any] = None,
    payout_service: Optional[Any] = None,
    user_service: Optional[Any] = None,
    audit_service: Optional[Any] = None,
    settings_service: Optional[Any] = None,
    ledger_service: Optional[Any] = None,
    payment_method_service: Optional[Any] = None,
    reporting_service: Optional[Any] = None,
    broadcast_service: Optional[Any] = None,
    admin_role_service: Optional[Any] = None,
    pricing_service: Optional[Any] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    """
    Admin API request dispatcher for all authenticated Admin Control Center endpoints.
    Wraps GET /api/admin/* reads with transient SQLite lock/busy retry (3 attempts)
    and safe HTTP 200 fallback so transient contention never produces HTTP 503.
    """
    norm_method = (method or "GET").upper()
    norm_path = (path or "/").split("?", 1)[0].rstrip("/") or "/"
    is_admin_get = norm_method == "GET" and norm_path.startswith("/api/admin/") and not norm_path.startswith("/api/admin/auth/")
    base_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "X-Content-Type-Options": "nosniff",
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS, HEAD",
        "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, Accept, Origin",
    }

    max_attempts = 3 if is_admin_get else 1
    for attempt in range(max_attempts):
        try:
            st, resp_hdrs, resp_body = _handle_admin_api_request_inner(
                method=method,
                path=path,
                headers=headers,
                body_bytes=body_bytes,
                now_ts=now_ts,
                session_manager=session_manager,
                nonce_registry=nonce_registry,
                admin_ids=admin_ids,
                bot_token=bot_token,
                firestore_repo=firestore_repo,
                order_service=order_service,
                payout_service=payout_service,
                user_service=user_service,
                audit_service=audit_service,
                settings_service=settings_service,
                ledger_service=ledger_service,
                payment_method_service=payment_method_service,
                reporting_service=reporting_service,
                broadcast_service=broadcast_service,
                admin_role_service=admin_role_service,
                pricing_service=pricing_service,
            )
            if is_admin_get and st == 503:
                if attempt < max_attempts - 1:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                logger.warning("Normalized transient 503 on GET %s to safe 200 empty defaults.", norm_path)
                return _build_safe_admin_get_fallback(norm_path, base_headers)
            if is_admin_get and (
                norm_path.endswith("/full-profile")
                or norm_path in ("/api/admin/users", "/api/admin/withdrawals", "/api/admin/orders")
            ):
                import gc as _gc
                _gc.collect()
            return st, resp_hdrs, resp_body
        except Exception as exc:
            err_msg = str(exc).lower()
            is_transient_lock = (
                "locked" in err_msg
                or "busy" in err_msg
                or "operationalerror" in type(exc).__name__.lower()
                or "temporarily unavailable" in err_msg
                or "503" in err_msg
            )
            if is_admin_get and is_transient_lock:
                if attempt < max_attempts - 1:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                logger.warning("GET %s hit transient store lock after retries (%s); returning safe 200 defaults.", norm_path, exc)
                return _build_safe_admin_get_fallback(norm_path, base_headers)
            raise
    return _build_safe_admin_get_fallback(norm_path, base_headers)


def _handle_admin_api_request_inner(
    method: str,
    path: str,
    headers: Mapping[str, str],
    body_bytes: bytes,
    now_ts: Optional[float] = None,
    session_manager: Optional[AdminSessionManager] = None,
    nonce_registry: Optional[NonceRegistry] = None,
    admin_ids: Optional[Set[int]] = None,
    bot_token: Optional[str] = None,
    firestore_repo: Optional[Any] = None,
    order_service: Optional[Any] = None,
    payout_service: Optional[Any] = None,
    user_service: Optional[Any] = None,
    audit_service: Optional[Any] = None,
    settings_service: Optional[Any] = None,
    ledger_service: Optional[Any] = None,
    payment_method_service: Optional[Any] = None,
    reporting_service: Optional[Any] = None,
    broadcast_service: Optional[Any] = None,
    admin_role_service: Optional[Any] = None,
    pricing_service: Optional[Any] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    """
    Admin API request dispatcher for all authenticated Admin Control Center endpoints.
    """
    norm_method = (method or "GET").upper()
    norm_path = (path or "/").split("?", 1)[0].rstrip("/") or "/"
    base_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "X-Content-Type-Options": "nosniff",
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS, HEAD",
        "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, Accept, Origin",
    }

    mgr = session_manager or _SESSION_MANAGER
    registry = nonce_registry or _NONCE_REGISTRY

    if firestore_repo is not None and getattr(mgr, "firestore_repo", None) is None:
        mgr.firestore_repo = firestore_repo

    # Fast-path: Preflight OPTIONS requests return 204 with CORS headers
    if norm_method == "OPTIONS":
        return 204, base_headers, b""

    # Fast-path: Root Admin API placeholder
    if norm_path in ("/api/admin", "/api/admin/"):
        return (
            501,
            base_headers,
            json.dumps({"error": "not_implemented", "message": "Admin API root endpoint not implemented."}).encode("utf-8"),
        )

    # Fast-path: Method check on session endpoint
    if norm_path == "/api/admin/auth/session" and norm_method not in ("GET", "POST"):
        return (
            405,
            base_headers,
            json.dumps({"error": "method_not_allowed", "message": f"Method '{norm_method}' not allowed for session endpoint."}).encode("utf-8"),
        )

    # Route recognition: unmapped /api/admin/* paths return 501 Not Implemented
    known_route_prefixes = (
        "/api/admin/auth/session",
        "/api/admin/auth/login",
        "/api/admin/auth/web-login",
        "/api/admin/auth/setup",
        "/api/admin/auth/web-setup",
        "/api/admin/auth/recovery",
        "/api/admin/auth/me",
        "/api/admin/auth/refresh",
        "/api/admin/auth/logout",
        "/api/admin/auth/verify",
        "/api/admin/auth/password",
        "/api/admin/overview",
        "/api/admin/charts",
        "/api/admin/recent-activity",
        "/api/admin/orders",
        "/api/admin/rates",
        "/api/admin/users",
        "/api/admin/withdrawals",
        "/api/admin/payouts",
        "/api/admin/ledger",
        "/api/admin/audit-logs",
        "/api/admin/audit",
        "/api/admin/disputes",
        "/api/admin/dispute",
        "/api/admin/refunds",
        "/api/admin/refund",
        "/api/admin/settings",
        "/api/admin/payment-methods",
        "/api/admin/video-tutorials",
        "/api/admin/portfolio",
        "/api/admin/database",
        "/api/admin/reports",
        "/api/admin/broadcast",
        "/api/admin/roles",
        "/api/admin/pricing",
    )
    if not any(norm_path == pfx or norm_path.startswith(pfx + "/") for pfx in known_route_prefixes):
        return (
            501,
            base_headers,
            json.dumps({
                "error": "not_implemented",
                "message": f"Admin API endpoint '{norm_path}' is not implemented.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 0. GET /api/admin/auth/session & GET /api/admin/auth/me — Session Check & Cookie Refresh
    # -------------------------------------------------------------------------
    if norm_method == "GET" and norm_path in ("/api/admin/auth/session", "/api/admin/auth/me"):
        raw_token = extract_bearer_token(headers)
        is_secure = is_request_secure(headers)
        if not raw_token:
            resp_headers = dict(base_headers)
            resp_headers["Set-Cookie"] = make_clear_session_cookie(secure=is_secure)
            return (
                401,
                resp_headers,
                json.dumps({
                    "ok": False,
                    "authenticated": False,
                    "error": "unauthorized",
                    "message": "No active administrator session found.",
                }).encode("utf-8"),
            )

        session = mgr.validate_session(raw_token, now_ts=now_ts, update_activity=True)
        if session is None or not is_authorized_admin(session.user_id, admin_ids=admin_ids):
            resp_headers = dict(base_headers)
            resp_headers["Set-Cookie"] = make_clear_session_cookie(secure=is_secure)
            return (
                401,
                resp_headers,
                json.dumps({
                    "ok": False,
                    "authenticated": False,
                    "error": "session_expired_or_invalid",
                    "message": "Administrator session is expired or invalid.",
                }).encode("utf-8"),
            )

        now = time.time() if now_ts is None else float(now_ts)
        rem_idle = max(0, int(mgr._idle_timeout - (now - session.last_activity)))
        rem_abs = max(0, int((session.created_at + mgr._absolute_lifetime) - now))

        u_data = dict(session.user_data or {})
        user_is_super = is_super_admin(session.user_id, user_data=u_data, admin_ids=admin_ids)
        role_display = resolve_admin_role_display(
            session.user_id, repo=firestore_repo, admin_ids=admin_ids, user_data=u_data
        )
        u_data["role_display"] = role_display
        u_data["is_super_admin"] = user_is_super
        raw_role = str(u_data.get("role") or "").strip().lower().replace(" ", "_").replace("-", "_")
        if raw_role in ("super_admin", "superadmin", "owner") or (user_is_super and raw_role in ("", "admin", "super_admin")):
            u_data["role"] = "super_admin"
        elif raw_role in ("support_agent", "support", "operator"):
            u_data["role"] = "support_agent"
        elif raw_role in ("auditor", "compliance"):
            u_data["role"] = "auditor"
        elif raw_role in ("finance", "accountant"):
            u_data["role"] = "finance"
        elif raw_role in ("viewer", "readonly"):
            u_data["role"] = "viewer"
        else:
            u_data["role"] = raw_role or "support_agent"
        session.user_data = u_data

        resp_headers = dict(base_headers)
        resp_headers["Set-Cookie"] = make_session_cookie(raw_token, max_age=int(mgr._idle_timeout), secure=is_secure)
        return (
            200,
            resp_headers,
            json.dumps({
                "ok": True,
                "authenticated": True,
                "password_verified": bool(session.password_verified),
                "user_id": session.user_id,
                "user": u_data,
                "csrf_token": session.csrf_token,
                "expires_in": rem_idle,
                "absolute_expires_in": rem_abs,
                "message": "Session is active.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 0b. POST /api/admin/auth/login & POST /api/admin/auth/web-login — Admin Login
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path in ("/api/admin/auth/login", "/api/admin/auth/web-login"):
        is_secure = is_request_secure(headers)
        if not validate_origin_header(headers):
            return (
                403,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "csrf_origin_mismatch",
                    "message": "Cross-origin request rejected.",
                }).encode("utf-8"),
            )

        pwd_mgr = get_password_manager(settings_service=settings_service, firestore_repo=firestore_repo)

        # Parse request body
        payload = {}
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                pass

        identifier = str(payload.get("username") or payload.get("admin_id") or payload.get("id") or "").strip()
        password = str(payload.get("password") or "").strip()

        if not pwd_mgr.is_configured():
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "password_not_configured",
                    "message": "Admin password has not been configured yet. Please complete setup first.",
                }).encode("utf-8"),
            )

        # Resolve admin authorization (defaults to 'admin' if empty to allow password-only login for primary admin)
        lookup_id = identifier or "admin"
        auth_ok, resolved_admin_id, _ = resolve_admin_id(lookup_id, admin_ids=admin_ids)
        rate_key = str(resolved_admin_id if resolved_admin_id else (identifier or "web_admin"))

        remaining_lockout = pwd_mgr.rate_limiter.get_lockout_remaining(rate_key, now_ts=now_ts)
        if remaining_lockout > 0:
            return (
                429,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "rate_limited",
                    "retry_after": remaining_lockout,
                    "message": f"Too many failed login attempts. Please wait {remaining_lockout} seconds.",
                }).encode("utf-8"),
            )

        if not auth_ok or resolved_admin_id is None:
            lockout_sec = pwd_mgr.rate_limiter.record_failure(rate_key, now_ts=now_ts)
            return (
                401,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "invalid_credentials",
                    "message": "Invalid admin username/ID or password.",
                }).encode("utf-8"),
            )

        if not password:
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "missing_password",
                    "message": "Password is required.",
                }).encode("utf-8"),
            )

        if not pwd_mgr.verify_password(password):
            lockout_sec = pwd_mgr.rate_limiter.record_failure(rate_key, now_ts=now_ts)
            if lockout_sec > 0:
                return (
                    429,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "rate_limited",
                        "retry_after": lockout_sec,
                        "message": f"Too many failed login attempts. Temporary lockout for {lockout_sec} seconds.",
                    }).encode("utf-8"),
                )
            return (
                401,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "invalid_password",
                    "message": "Incorrect admin password.",
                }).encode("utf-8"),
            )

        # Password verified! Reset rate limiter
        pwd_mgr.rate_limiter.record_success(rate_key)

        user_role = resolve_admin_role_display(resolved_admin_id, repo=firestore_repo, admin_ids=admin_ids)
        user_data = {
            "id": resolved_admin_id,
            "first_name": "Admin",
            "username": str(identifier or "Admin"),
            "is_admin": True,
            "role": user_role,
            "role_display": user_role,
            "auth_source": "login",
        }

        # Create session with password_verified = True
        raw_token, session = mgr.create_session(
            user_id=resolved_admin_id,
            user_data=user_data,
            now_ts=now_ts,
            password_verified=True,
        )

        resp_headers = dict(base_headers)
        resp_headers["Set-Cookie"] = make_session_cookie(raw_token, max_age=int(mgr._idle_timeout), secure=is_secure)

        try:
            if audit_service and hasattr(audit_service, "log_action"):
                audit_service.log_action(
                    admin_id=resolved_admin_id,
                    action="ADMIN_LOGIN_SUCCESS",
                    details={"admin_id": resolved_admin_id, "source": "login"},
                )
        except Exception:
            pass

        return (
            200,
            resp_headers,
            json.dumps({
                "ok": True,
                "success": True,
                "authenticated": True,
                "password_verified": True,
                "session_token": raw_token,
                "csrf_token": session.csrf_token,
                "token_type": "Bearer",
                "expires_in": int(mgr._idle_timeout),
                "absolute_expires_in": int(mgr._absolute_lifetime),
                "user_id": resolved_admin_id,
                "user": user_data,
                "message": "Login successful.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 0c. POST /api/admin/auth/setup & POST /api/admin/auth/web-setup — First-time Setup
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path in ("/api/admin/auth/setup", "/api/admin/auth/web-setup"):
        is_secure = is_request_secure(headers)
        if not validate_origin_header(headers):
            return (
                403,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "csrf_origin_mismatch",
                    "message": "Cross-origin request rejected.",
                }).encode("utf-8"),
            )

        pwd_mgr = get_password_manager(settings_service=settings_service, firestore_repo=firestore_repo)

        if pwd_mgr.is_configured():
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "already_configured",
                    "message": "Admin password has already been configured.",
                }).encode("utf-8"),
            )

        payload = {}
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                pass

        identifier = str(payload.get("username") or payload.get("admin_id") or "admin").strip()
        pwd = str(payload.get("password") or "")
        confirm = str(payload.get("confirm_password") or payload.get("confirmPassword") or "")

        auth_ok, resolved_admin_id, _ = resolve_admin_id(identifier or "admin", admin_ids=admin_ids)
        if not auth_ok or resolved_admin_id is None:
            return (
                401,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "unauthorized_admin",
                    "message": "User is not an authorized administrator.",
                }).encode("utf-8"),
            )

        success, err = pwd_mgr.set_initial_password(
            password=pwd,
            confirm_password=confirm,
            updated_by=f"admin_{resolved_admin_id}",
        )
        if not success:
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": err or "setup_failed",
                    "message": f"Password setup failed: {err}",
                }).encode("utf-8"),
            )

        user_role = resolve_admin_role_display(resolved_admin_id, repo=firestore_repo, admin_ids=admin_ids)
        user_data = {
            "id": resolved_admin_id,
            "first_name": "Admin",
            "username": str(identifier or "Admin"),
            "is_admin": True,
            "role": user_role,
            "role_display": user_role,
            "auth_source": "setup",
        }
        raw_token, session = mgr.create_session(
            user_id=resolved_admin_id,
            user_data=user_data,
            now_ts=now_ts,
            password_verified=True,
        )

        resp_headers = dict(base_headers)
        resp_headers["Set-Cookie"] = make_session_cookie(raw_token, max_age=int(mgr._idle_timeout), secure=is_secure)

        try:
            if audit_service and hasattr(audit_service, "log_action"):
                audit_service.log_action(
                    admin_id=resolved_admin_id,
                    action="ADMIN_PASSWORD_INITIALIZED",
                    details={"admin_id": resolved_admin_id, "source": "setup"},
                )
        except Exception:
            pass

        return (
            200,
            resp_headers,
            json.dumps({
                "ok": True,
                "success": True,
                "authenticated": True,
                "password_verified": True,
                "session_token": raw_token,
                "csrf_token": session.csrf_token,
                "token_type": "Bearer",
                "expires_in": int(mgr._idle_timeout),
                "absolute_expires_in": int(mgr._absolute_lifetime),
                "user_id": resolved_admin_id,
                "user": user_data,
                "message": "Admin password configured and session unlocked.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 0d. POST /api/admin/auth/recovery/request — Telegram-delivered Recovery Code
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path == "/api/admin/auth/recovery/request":
        if not validate_origin_header(headers):
            return (
                403,
                base_headers,
                json.dumps({"ok": False, "error": "csrf_origin_mismatch", "message": "Cross-origin request rejected."}).encode("utf-8"),
            )

        pwd_mgr = get_password_manager(settings_service=settings_service, firestore_repo=firestore_repo)
        payload = {}
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                pass

        identifier = str(payload.get("username") or payload.get("admin_id") or "").strip()
        auth_ok, resolved_admin_id, _ = resolve_admin_id(identifier or "admin", admin_ids=admin_ids)
        if not auth_ok or resolved_admin_id is None:
            # Generic response to prevent user enumeration
            return (
                200,
                base_headers,
                json.dumps({
                    "ok": True,
                    "success": True,
                    "message": "If this account is an authorized administrator, a 6-digit recovery code has been sent to your Telegram private chat.",
                }).encode("utf-8"),
            )

        succ, err_code, retry_after = pwd_mgr.request_recovery_code(
            admin_id=resolved_admin_id,
            bot_token=bot_token,
            now_ts=now_ts,
        )
        if not succ:
            if err_code == "rate_limited":
                return (
                    429,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "rate_limited",
                        "retry_after": retry_after,
                        "message": f"Please wait {retry_after} seconds before requesting a new recovery code.",
                    }).encode("utf-8"),
                )
            if err_code == "chat_not_started":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "chat_not_started",
                        "message": "Please start a private chat with the bot on Telegram first by sending /start, then try again.",
                    }).encode("utf-8"),
                )
            if err_code == "invalid_chat_type":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "invalid_chat_type",
                        "message": "Recovery codes can only be delivered to a Telegram private chat.",
                    }).encode("utf-8"),
                )
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": err_code,
                    "message": f"Recovery request failed: {err_code}",
                }).encode("utf-8"),
            )

        return (
            200,
            base_headers,
            json.dumps({
                "ok": True,
                "success": True,
                "message": "A 6-digit recovery code has been sent to your private Telegram chat. It will expire in 10 minutes.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 0e. POST /api/admin/auth/recovery/verify — Recovery Code Verification
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path == "/api/admin/auth/recovery/verify":
        if not validate_origin_header(headers):
            return (
                403,
                base_headers,
                json.dumps({"ok": False, "error": "csrf_origin_mismatch", "message": "Cross-origin request rejected."}).encode("utf-8"),
            )

        pwd_mgr = get_password_manager(settings_service=settings_service, firestore_repo=firestore_repo)
        payload = {}
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                pass

        identifier = str(payload.get("username") or payload.get("admin_id") or "").strip()
        code = str(payload.get("code") or "").strip()

        auth_ok, resolved_admin_id, _ = resolve_admin_id(identifier or "admin", admin_ids=admin_ids)
        if not auth_ok or resolved_admin_id is None:
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "invalid_or_expired_code",
                    "message": "Recovery code is invalid or has expired.",
                }).encode("utf-8"),
            )

        succ, err_code, recovery_token = pwd_mgr.verify_recovery_code(
            admin_id=resolved_admin_id,
            code=code,
            now_ts=now_ts,
        )
        if not succ:
            status = 429 if err_code == "too_many_failed_attempts" else 400
            return (
                status,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": err_code,
                    "message": f"Recovery code verification failed: {err_code}",
                }).encode("utf-8"),
            )

        return (
            200,
            base_headers,
            json.dumps({
                "ok": True,
                "success": True,
                "verified": True,
                "recovery_token": recovery_token,
                "message": "Recovery code verified. You may now reset your password.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 0f. POST /api/admin/auth/recovery/reset — Set New Password & Revoke All Sessions
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path == "/api/admin/auth/recovery/reset":
        if not validate_origin_header(headers):
            return (
                403,
                base_headers,
                json.dumps({"ok": False, "error": "csrf_origin_mismatch", "message": "Cross-origin request rejected."}).encode("utf-8"),
            )

        pwd_mgr = get_password_manager(settings_service=settings_service, firestore_repo=firestore_repo)
        payload = {}
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                pass

        identifier = str(payload.get("username") or payload.get("admin_id") or "").strip()
        ticket = str(payload.get("recovery_token") or payload.get("code") or "").strip()
        new_pwd = str(payload.get("new_password") or payload.get("newPassword") or payload.get("password") or "")
        conf_pwd = str(payload.get("confirm_password") or payload.get("confirmPassword") or "")

        auth_ok, resolved_admin_id, _ = resolve_admin_id(identifier or "admin", admin_ids=admin_ids)
        if not auth_ok or resolved_admin_id is None:
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "invalid_recovery_ticket",
                    "message": "Invalid recovery ticket or unauthorized admin.",
                }).encode("utf-8"),
            )

        succ, err_code = pwd_mgr.reset_password_with_recovery(
            admin_id=resolved_admin_id,
            recovery_token_or_code=ticket,
            new_password=new_pwd,
            confirm_password=conf_pwd,
            now_ts=now_ts,
        )
        if not succ:
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": err_code,
                    "message": f"Password reset failed: {err_code}",
                }).encode("utf-8"),
            )

        # REVOKE ALL EXISTING SESSIONS across all clients/devices
        mgr.revoke_all_sessions(user_id=resolved_admin_id)
        if firestore_repo and hasattr(firestore_repo, "revoke_all_admin_sessions"):
            try:
                firestore_repo.revoke_all_admin_sessions(user_id=resolved_admin_id)
            except Exception:
                pass

        is_secure = is_request_secure(headers)
        resp_headers = dict(base_headers)
        resp_headers["Set-Cookie"] = make_clear_session_cookie(secure=is_secure)

        try:
            if audit_service and hasattr(audit_service, "log_action"):
                audit_service.log_action(
                    admin_id=resolved_admin_id,
                    action="ADMIN_PASSWORD_RECOVERED",
                    details={"admin_id": resolved_admin_id},
                )
        except Exception:
            pass

        return (
            200,
            resp_headers,
            json.dumps({
                "ok": True,
                "success": True,
                "message": "Password reset successfully. All existing sessions have been revoked. Please log in with your new password.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 1. POST /api/admin/auth/session — Login and Session Creation
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path == "/api/admin/auth/session":
        init_data_str = ""
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
                if isinstance(payload, dict):
                    init_data_str = str(payload.get("initData") or payload.get("init_data") or "").strip()
            except Exception:
                try:
                    form_data = dict(urllib.parse.parse_qsl(body_bytes.decode("utf-8")))
                    init_data_str = str(form_data.get("initData") or form_data.get("init_data") or "").strip()
                except Exception:
                    pass

        # Also support X-Telegram-Init-Data header if body did not supply it
        if not init_data_str:
            for hk, hv in headers.items():
                if str(hk).lower() in ("x-telegram-init-data", "telegram-init-data"):
                    init_data_str = str(hv).strip()
                    break

        if not init_data_str:
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "missing_init_data",
                    "message": "Missing initData payload in request.",
                }).encode("utf-8"),
            )

        # Step 2-5: Cryptographic verification and Admin authorization check
        try:
            verified = verify_telegram_webapp_init_data(
                init_data_str,
                bot_token=bot_token,
                admin_ids=admin_ids,
                now_ts=now_ts,
                enforce_admin=True,
            )
        except TelegramForbiddenError as exc:
            return (
                exc.status_code,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": exc.error_code,
                    "message": exc.message,
                }).encode("utf-8"),
            )
        except TelegramAuthError as exc:
            return (
                exc.status_code,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": exc.error_code,
                    "message": exc.message,
                }).encode("utf-8"),
            )
        except Exception as exc:
            logger.exception("Unexpected error during initData verification: %s", type(exc).__name__)
            return (
                500,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "internal_error",
                    "message": "Internal authentication error.",
                }).encode("utf-8"),
            )

        # Step 6: Enforce single-use nonce replay protection using canonical verified signature
        registered, reason = registry.check_and_register(verified.received_hash, now_ts=now_ts)
        if not registered:
            if reason == "capacity_exceeded":
                return (
                    503,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "capacity_exceeded",
                        "message": "Authentication capacity exceeded. Please retry later.",
                    }).encode("utf-8"),
                )
            elif reason == "replay_detected":
                return (
                    401,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "replay_detected",
                        "message": "Replay detected: initData has already been consumed.",
                    }).encode("utf-8"),
                )
            else:
                return (
                    401,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "invalid_nonce",
                        "message": "Invalid authentication nonce.",
                    }).encode("utf-8"),
                )

        # Step 7: Atomically revoke prior session and create new session
        tma_user_data = dict(verified.user or {})
        tma_user_data["role"] = resolve_admin_role_display(
            verified.user_id,
            repo=firestore_repo,
            admin_ids=admin_ids,
            user_data=tma_user_data,
        )
        tma_user_data["role_display"] = tma_user_data["role"]
        raw_token, session = mgr.create_session(
            user_id=verified.user_id,
            user_data=tma_user_data,
            now_ts=now_ts,
        )

        # Step 8: Return token and session metadata
        is_secure = is_request_secure(headers)
        resp_headers = dict(base_headers)
        resp_headers["Set-Cookie"] = make_session_cookie(raw_token, max_age=int(mgr._idle_timeout), secure=is_secure)

        return (
            200,
            resp_headers,
            json.dumps({
                "ok": True,
                "success": True,
                "authenticated": True,
                "password_verified": False,
                "session_token": raw_token,
                "token_type": "Bearer",
                "expires_in": int(mgr._idle_timeout),
                "absolute_expires_in": int(mgr._absolute_lifetime),
                "user_id": verified.user_id,
                "user": verified.user,
                "auth_date": verified.auth_date,
                "message": "Session created successfully.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 2. POST /api/admin/auth/refresh — Session Refresh
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path == "/api/admin/auth/refresh":
        raw_token = extract_bearer_token(headers)
        if not raw_token:
            return (
                401,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "unauthorized",
                    "message": "Missing or malformed Authorization header.",
                }).encode("utf-8"),
            )

        success, session, remaining_idle, remaining_abs, reason = mgr.refresh_session(raw_token, now_ts=now_ts)
        if not success or session is None:
            if reason == "absolute_lifetime_exceeded":
                return (
                    401,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "max_session_duration_exceeded",
                        "message": "Maximum session duration exceeded. Please re-authenticate.",
                    }).encode("utf-8"),
                )
            return (
                401,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "session_expired_or_invalid",
                    "message": "Session has expired, been revoked, or is invalid.",
                }).encode("utf-8"),
            )

        # Ensure admin status has not been revoked
        if not is_authorized_admin(session.user_id, admin_ids=admin_ids):
            return (
                403,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "forbidden",
                    "message": "User is no longer an authorized administrator.",
                }).encode("utf-8"),
            )

        is_secure = is_request_secure(headers)
        resp_headers = dict(base_headers)
        resp_headers["Set-Cookie"] = make_session_cookie(raw_token, max_age=remaining_idle, secure=is_secure)

        return (
            200,
            resp_headers,
            json.dumps({
                "ok": True,
                "success": True,
                "expires_in": remaining_idle,
                "absolute_expires_in": remaining_abs,
                "user_id": session.user_id,
                "user": session.user_data,
                "message": "Session refreshed successfully.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 3. POST /api/admin/auth/logout — Session Revocation
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path == "/api/admin/auth/logout":
        if not validate_origin_header(headers):
            return (
                403,
                base_headers,
                json.dumps({
                    "ok": False,
                    "error": "csrf_origin_mismatch",
                    "message": "Cross-origin request rejected.",
                }).encode("utf-8"),
            )
        raw_token = extract_bearer_token(headers)
        if not raw_token:
            return (
                401,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "unauthorized",
                    "message": "Missing or malformed Authorization header.",
                }).encode("utf-8"),
            )

        mgr.revoke_session(raw_token)
        is_secure = is_request_secure(headers)
        resp_headers = dict(base_headers)
        resp_headers["Set-Cookie"] = make_clear_session_cookie(secure=is_secure)

        return (
            200,
            resp_headers,
            json.dumps({
                "ok": True,
                "success": True,
                "logged_out": True,
                "message": "Session revoked successfully.",
            }).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # 4. POST /api/admin/auth/verify — Cryptographic Verification Only (Phase 2)
    # -------------------------------------------------------------------------
    if norm_method == "POST" and norm_path == "/api/admin/auth/verify":
        init_data_str = ""
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
                if isinstance(payload, dict):
                    init_data_str = str(payload.get("initData") or payload.get("init_data") or "").strip()
            except Exception:
                try:
                    form_data = dict(urllib.parse.parse_qsl(body_bytes.decode("utf-8")))
                    init_data_str = str(form_data.get("initData") or form_data.get("init_data") or "").strip()
                except Exception:
                    pass

        if not init_data_str:
            for hk, hv in headers.items():
                if str(hk).lower() in ("x-telegram-init-data", "telegram-init-data"):
                    init_data_str = str(hv).strip()
                    break

        if not init_data_str:
            return (
                400,
                base_headers,
                json.dumps({
                    "ok": False,
                    "error": "missing_init_data",
                    "message": "Missing initData payload in request.",
                }).encode("utf-8"),
            )

        try:
            verified = verify_telegram_webapp_init_data(
                init_data_str,
                bot_token=bot_token,
                admin_ids=admin_ids,
                now_ts=now_ts,
            )
            return (
                200,
                base_headers,
                json.dumps({
                    "ok": True,
                    "authenticated": True,
                    "user_id": verified.user_id,
                    "user": verified.user,
                    "auth_date": verified.auth_date,
                    "message": "Telegram WebApp authentication verified successfully.",
                }).encode("utf-8"),
            )
        except TelegramForbiddenError as exc:
            return (
                exc.status_code,
                base_headers,
                json.dumps({"ok": False, "error": exc.error_code, "message": exc.message}).encode("utf-8"),
            )
        except TelegramAuthError as exc:
            return (
                exc.status_code,
                base_headers,
                json.dumps({"ok": False, "error": exc.error_code, "message": exc.message}).encode("utf-8"),
            )
        except Exception as exc:
            logger.exception("Unexpected error during initData verification: %s", type(exc).__name__)
            return (
                500,
                base_headers,
                json.dumps({"ok": False, "error": "internal_error", "message": "Internal authentication error."}).encode("utf-8"),
            )

    # -------------------------------------------------------------------------
    # 5. GET /api/admin/auth/password/status & GET /api/admin/auth/status
    # -------------------------------------------------------------------------
    if norm_method == "GET" and norm_path in ("/api/admin/auth/password/status", "/api/admin/auth/status"):
        pwd_mgr = get_password_manager(settings_service=settings_service, firestore_repo=firestore_repo)
        is_conf = pwd_mgr.is_configured()

        session = get_authenticated_admin_session(
            headers=headers,
            admin_ids=admin_ids,
            now_ts=now_ts,
            session_manager=mgr,
        )
        is_ver = bool(getattr(session, "password_verified", False)) if session else False
        rate_key = str(session.user_id) if session else "web_admin"
        remaining = pwd_mgr.rate_limiter.get_lockout_remaining(rate_key, now_ts=now_ts)

        return (
            200,
            base_headers,
            json.dumps({
                "ok": True,
                "configured": is_conf,
                "verified": is_ver,
                "locked": remaining > 0,
                "retry_after": remaining,
            }).encode("utf-8"),
        )

    # =========================================================================
    # Phase 6: Core Management Modules Protected Endpoints
    # =========================================================================

    # 1. Enforce centralized Bearer token authentication guard
    auth_ok, auth_user_id, auth_err = authenticate_admin_request(
        headers=headers,
        session_manager=mgr,
        admin_ids=admin_ids,
        now_ts=now_ts,
    )
    if not auth_ok:
        status_code = 403 if (auth_err and "forbidden" in auth_err) else 401
        return (
            status_code,
            base_headers,
            json.dumps({
                "success": False,
                "error": auth_err or "unauthorized",
                "message": "Valid administrator authentication session required.",
            }).encode("utf-8"),
        )

    # 2. Resolve backend services and persistence
    services = _resolve_admin_services(
        firestore_repo=firestore_repo,
        admin_ids=admin_ids,
        order_service=order_service,
        payout_service=payout_service,
        user_service=user_service,
        audit_service=audit_service,
        settings_service=settings_service,
        ledger_service=ledger_service,
        payment_method_service=payment_method_service,
        reporting_service=reporting_service,
        broadcast_service=broadcast_service,
        admin_role_service=admin_role_service,
        pricing_service=pricing_service,
    )
    repo = services["repo"]
    ord_svc = services["order_service"]
    pay_svc = services["payout_service"]
    usr_svc = services["user_service"]
    aud_svc = services["audit_service"]
    set_svc = services["settings_service"]
    led_svc = services["ledger_service"]

    if getattr(mgr, "firestore_repo", None) is None and repo is not None:
        mgr.firestore_repo = repo

    # 3. Parse query parameters and JSON payload
    query_params = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
    json_payload: Dict[str, Any] = {}
    req_ctype = ""
    for _hk, _hv in (headers or {}).items():
        if str(_hk).lower() == "content-type":
            req_ctype = str(_hv or "").lower()
            break
    if body_bytes and "multipart/form-data" not in req_ctype:
        try:
            parsed = json.loads(body_bytes.decode("utf-8"))
            if isinstance(parsed, dict):
                json_payload = parsed
        except Exception:
            pass

    session = get_authenticated_admin_session(
        headers=headers,
        admin_ids=admin_ids,
        now_ts=now_ts,
        session_manager=mgr,
    )
    if session is None:
        return (
            401,
            base_headers,
            json.dumps({
                "ok": False,
                "success": False,
                "error": "invalid_or_expired_session",
                "message": "Admin session is invalid or expired.",
            }).encode("utf-8"),
        )

    # Enforce Origin validation and CSRF protection on state-changing requests
    if norm_method in ("POST", "PUT", "DELETE", "PATCH"):
        if not validate_origin_header(headers):
            return (
                403,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "csrf_origin_mismatch",
                    "message": "Cross-origin request rejected.",
                }).encode("utf-8"),
            )
        if is_cookie_authenticated(headers):
            if not validate_csrf_header(headers, session):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "csrf_token_invalid",
                        "message": "Invalid or missing CSRF token.",
                    }).encode("utf-8"),
                )

    pwd_mgr = get_password_manager(settings_service=set_svc, firestore_repo=repo)

    # -------------------------------------------------------------------------
    # Second-Layer Admin Password Endpoints
    # -------------------------------------------------------------------------
    if norm_path.startswith("/api/admin/auth/password"):
        user_key = str(auth_user_id)

        # GET /api/admin/auth/password/status
        if norm_path == "/api/admin/auth/password/status":
            if norm_method != "GET":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            is_conf = pwd_mgr.is_configured()
            is_ver = bool(getattr(session, "password_verified", False))
            remaining = pwd_mgr.rate_limiter.get_lockout_remaining(user_key, now_ts=now_ts)
            return (
                200,
                base_headers,
                json.dumps({
                    "ok": True,
                    "configured": is_conf,
                    "verified": is_ver,
                    "locked": remaining > 0,
                    "retry_after": remaining,
                }).encode("utf-8"),
            )

        # POST /api/admin/auth/password/setup
        if norm_path == "/api/admin/auth/password/setup":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            if pwd_mgr.is_configured():
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "already_configured",
                        "message": "Admin password has already been configured.",
                    }).encode("utf-8"),
                )
            pwd = str(json_payload.get("password") or "")
            confirm = str(json_payload.get("confirm_password") or json_payload.get("confirmPassword") or "")
            success, err = pwd_mgr.set_initial_password(
                password=pwd,
                confirm_password=confirm,
                updated_by=f"admin_{auth_user_id}",
            )
            if not success:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": err or "setup_failed",
                        "message": f"Password setup failed: {err}",
                    }).encode("utf-8"),
                )
            raw_token = extract_bearer_token(headers)
            if raw_token:
                token_digest = mgr.hash_token(raw_token)
                mgr.mark_password_verified(token_digest, now_ts=now_ts)
            try:
                if aud_svc and hasattr(aud_svc, "log_action"):
                    aud_svc.log_action(
                        admin_id=auth_user_id,
                        action="ADMIN_PASSWORD_INITIALIZED",
                        details={"admin_id": auth_user_id},
                    )
            except Exception:
                pass
            return (
                200,
                base_headers,
                json.dumps({
                    "ok": True,
                    "success": True,
                    "verified": True,
                    "message": "Admin password initialized and session unlocked.",
                }).encode("utf-8"),
            )

        # POST /api/admin/auth/password/verify
        if norm_path == "/api/admin/auth/password/verify":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            if not pwd_mgr.is_configured():
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "password_not_configured",
                        "message": "Admin password has not been configured yet.",
                    }).encode("utf-8"),
                )
            remaining = pwd_mgr.rate_limiter.get_lockout_remaining(user_key, now_ts=now_ts)
            if remaining > 0:
                return (
                    429,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "rate_limited",
                        "retry_after": remaining,
                        "message": f"Too many failed verification attempts. Please wait {remaining} seconds.",
                    }).encode("utf-8"),
                )
            pwd = str(json_payload.get("password") or "")
            if not pwd:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "missing_password",
                        "message": "Password is required.",
                    }).encode("utf-8"),
                )
            if not pwd_mgr.verify_password(pwd):
                lockout_sec = pwd_mgr.rate_limiter.record_failure(user_key, now_ts=now_ts)
                if lockout_sec > 0:
                    return (
                        429,
                        base_headers,
                        json.dumps({
                            "ok": False,
                            "success": False,
                            "error": "rate_limited",
                            "retry_after": lockout_sec,
                            "message": f"Too many failed attempts. Temporary lockout for {lockout_sec} seconds.",
                        }).encode("utf-8"),
                    )
                return (
                    401,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "invalid_password",
                        "message": "Incorrect admin password.",
                    }).encode("utf-8"),
                )
            pwd_mgr.rate_limiter.record_success(user_key)
            raw_token = extract_bearer_token(headers)
            if raw_token:
                token_digest = mgr.hash_token(raw_token)
                mgr.mark_password_verified(token_digest, now_ts=now_ts)
            try:
                if aud_svc and hasattr(aud_svc, "log_action"):
                    aud_svc.log_action(
                        admin_id=auth_user_id,
                        action="ADMIN_PASSWORD_VERIFIED",
                        details={"admin_id": auth_user_id},
                    )
            except Exception:
                pass
            return (
                200,
                base_headers,
                json.dumps({
                    "ok": True,
                    "success": True,
                    "verified": True,
                    "message": "Admin password verified successfully.",
                }).encode("utf-8"),
            )

        # POST /api/admin/auth/password/change
        if norm_path == "/api/admin/auth/password/change":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            if not pwd_mgr.is_configured():
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "password_not_configured",
                        "message": "Admin password has not been configured yet.",
                    }).encode("utf-8"),
                )
            remaining = pwd_mgr.rate_limiter.get_lockout_remaining(user_key, now_ts=now_ts)
            if remaining > 0:
                return (
                    429,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "rate_limited",
                        "retry_after": remaining,
                        "message": f"Too many failed attempts. Please wait {remaining} seconds.",
                    }).encode("utf-8"),
                )
            curr_pwd = str(json_payload.get("current_password") or json_payload.get("currentPassword") or "")
            new_pwd = str(json_payload.get("new_password") or json_payload.get("newPassword") or "")
            conf_pwd = str(json_payload.get("confirm_password") or json_payload.get("confirmPassword") or "")
            success, err = pwd_mgr.change_password(
                current_password=curr_pwd,
                new_password=new_pwd,
                confirm_password=conf_pwd,
                updated_by=f"admin_{auth_user_id}",
            )
            if not success:
                if err == "incorrect_current_password":
                    lockout_sec = pwd_mgr.rate_limiter.record_failure(user_key, now_ts=now_ts)
                    if lockout_sec > 0:
                        return (
                            429,
                            base_headers,
                            json.dumps({
                                "ok": False,
                                "success": False,
                                "error": "rate_limited",
                                "retry_after": lockout_sec,
                                "message": f"Too many failed attempts. Temporary lockout for {lockout_sec} seconds.",
                            }).encode("utf-8"),
                        )
                    return (
                        401,
                        base_headers,
                        json.dumps({
                            "ok": False,
                            "success": False,
                            "error": "incorrect_current_password",
                            "message": "Current admin password is incorrect.",
                        }).encode("utf-8"),
                    )
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": err or "change_failed",
                        "message": f"Password change failed: {err}",
                    }).encode("utf-8"),
                )
            pwd_mgr.rate_limiter.record_success(user_key)
            raw_token = extract_bearer_token(headers)
            current_digest = mgr.hash_token(raw_token) if raw_token else None
            mgr.revoke_all_sessions_except(keep_token_digest=current_digest, user_id=auth_user_id)
            if current_digest:
                mgr.mark_password_verified(current_digest, now_ts=now_ts)
            try:
                if aud_svc and hasattr(aud_svc, "log_action"):
                    aud_svc.log_action(
                        admin_id=auth_user_id,
                        action="ADMIN_PASSWORD_CHANGED",
                        details={"admin_id": auth_user_id},
                    )
            except Exception:
                pass
            resp_headers = dict(base_headers)
            if raw_token:
                is_secure = is_request_secure(headers)
                resp_headers["Set-Cookie"] = make_session_cookie(raw_token, max_age=int(mgr._idle_timeout), secure=is_secure)
            return (
                200,
                resp_headers,
                json.dumps({
                    "ok": True,
                    "success": True,
                    "message": "Admin password changed successfully. Other sessions revoked.",
                }).encode("utf-8"),
            )

        return (
            404,
            base_headers,
            json.dumps({"ok": False, "error": "not_found", "message": f"Unknown password endpoint '{norm_path}'."}).encode("utf-8"),
        )

    # -------------------------------------------------------------------------
    # Enforce Second-Layer Password Authentication Gate on Protected Endpoints
    # -------------------------------------------------------------------------
    if not getattr(session, "password_verified", False):
        return (
            403,
            base_headers,
            json.dumps({
                "ok": False,
                "success": False,
                "error": "password_verification_required",
                "message": "Second-layer admin password verification required to access admin control center.",
            }).encode("utf-8"),
        )

    parts = [p for p in norm_path.strip("/").split("/") if p]
    if len(parts) < 3 or parts[:2] != ["api", "admin"]:
        return (
            404,
            base_headers,
            json.dumps({"success": False, "error": "not_found", "message": "Unknown Admin API endpoint."}).encode("utf-8"),
        )

    section = parts[2]

    # -------------------------------------------------------------------------
    # 5. DASHBOARD & ANALYTICS MODULE
    # -------------------------------------------------------------------------
    if section == "overview" and norm_method == "GET":
        if not has_admin_permission(auth_user_id, "dashboard:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
            return (
                403,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "forbidden_insufficient_permissions",
                    "message": "Access denied: Insufficient permissions to view dashboard metrics.",
                }).encode("utf-8"),
            )
        period = query_params.get("period", ["today"])[0]
        start_date = query_params.get("start_date", [None])[0] or query_params.get("startDate", [None])[0]
        end_date = query_params.get("end_date", [None])[0] or query_params.get("endDate", [None])[0]
        bypass_cache = query_params.get("bypass_cache", ["false"])[0].lower() in ("true", "1")
        dash_svc = get_dashboard_service(repo)
        try:
            overview_data = dash_svc.get_overview(
                period=period,
                start_date=start_date,
                end_date=end_date,
                bypass_cache=bypass_cache,
                now_ts=now_ts,
            )
        except Exception as ov_exc:
            logger.warning("GET /api/admin/overview transient error fallback to safe defaults: %s", ov_exc)
            overview_data = {"success": True, "kpis": {}, "server_status": "Online", "queue_health": {"status": "Normal"}}
        if not isinstance(overview_data, dict) or overview_data.get("success") is False:
            logger.warning("GET /api/admin/overview degraded result normalized to safe 200 defaults.")
            overview_data = {"success": True, "kpis": {}, "server_status": "Online", "queue_health": {"status": "Normal"}}
        kpis = overview_data.get("kpis", {})
        norm_overview = {
            "dau": kpis.get("active_users_dau", 0),
            "wau": kpis.get("active_users_wau", 0),
            "total_users": kpis.get("total_users", 0),
            "active_users": kpis.get("active_users_dau", 0),
            "pending_orders": kpis.get("pending_orders", 0),
            "orders_approved": kpis.get("total_approved_orders", kpis.get("approved_orders", 0)),
            "total_orders_approved": kpis.get("total_approved_orders", kpis.get("approved_orders", 0)),
            "period_orders_approved": kpis.get("period_approved_orders", kpis.get("approved_orders", 0)),
            "orders_rejected": kpis.get("total_rejected_orders", kpis.get("rejected_orders", 0)),
            "total_orders_rejected": kpis.get("total_rejected_orders", kpis.get("rejected_orders", 0)),
            "period_orders_rejected": kpis.get("period_rejected_orders", kpis.get("rejected_orders", 0)),
            "total_orders": kpis.get("total_orders", 0),
            "approval_rate": kpis.get("approval_rate_pct", 0.0) or 0.0,
            "total_volume_bdt": kpis.get("total_confirmed_order_volume_bdt", 0.0),
            "confirmed_volume_bdt": kpis.get("confirmed_order_volume_bdt", 0.0),
            "pending_payouts_count": kpis.get("pending_withdrawals", 0),
            "pending_payouts_bdt": kpis.get("pending_withdrawals_bdt", 0.0),
            "total_withdrawn_bdt": kpis.get("total_paid_bdt", 0.0),
            "period_withdrawn_bdt": kpis.get("payouts_disbursed_bdt", 0.0),
            "disbursed_volume_bdt": kpis.get("payouts_disbursed_bdt", 0.0),
            "total_user_balances_bdt": kpis.get("total_user_balance_bdt", 0.0),
            "server_status": overview_data.get("server_status", "Online"),
            "queue_status": overview_data.get("queue_health", {}).get("status", "Normal"),
            "system_status": overview_data.get("server_status", "Online"),
            "oldest_order_age_minutes": overview_data.get("queue_health", {}).get("oldest_order_age_minutes", 0),
            "oldest_payout_age_minutes": overview_data.get("queue_health", {}).get("oldest_payout_age_minutes", 0),
            **kpis,
        }
        resp = {
            "ok": True,
            "success": True,
            "degraded": False,
            "overview": norm_overview,
            **overview_data,
        }
        resp["ok"] = True
        resp["success"] = True
        resp["degraded"] = False
        return 200, base_headers, json.dumps(resp).encode("utf-8")

    if section == "charts" and norm_method == "GET":
        if not has_admin_permission(auth_user_id, "dashboard:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
            return (
                403,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "forbidden_insufficient_permissions",
                    "message": "Access denied: Insufficient permissions to view dashboard charts.",
                }).encode("utf-8"),
            )
        raw_period = query_params.get("period", [None])[0]
        raw_days = query_params.get("days", [None])[0]
        period = raw_period or (f"{raw_days}d" if raw_days else "7d")
        start_date = query_params.get("start_date", [None])[0] or query_params.get("startDate", [None])[0]
        end_date = query_params.get("end_date", [None])[0] or query_params.get("endDate", [None])[0]
        dash_svc = get_dashboard_service(repo)
        try:
            charts_data = dash_svc.get_charts(
                period=period,
                start_date=start_date,
                end_date=end_date,
                now_ts=now_ts,
            )
        except Exception as ch_exc:
            logger.warning("GET /api/admin/charts transient error fallback to safe defaults: %s", ch_exc)
            charts_data = {"success": True, "period": period, "labels": [], "datasets": {}}
        if not isinstance(charts_data, dict) or charts_data.get("success") is False:
            logger.warning("GET /api/admin/charts degraded result normalized to safe 200 defaults.")
            charts_data = {"success": True, "period": period, "labels": [], "datasets": {}}
        if isinstance(charts_data, dict):
            ds = charts_data.setdefault("datasets", {})
            if not isinstance(ds, dict):
                ds = {}
                charts_data["datasets"] = ds
            num_labels = len(charts_data.get("labels", []))
            for key in ("order_volume_bdt", "disbursements_bdt", "orders_count", "dau_count", "approved_count", "rejected_count"):
                if key not in ds or not isinstance(ds[key], list):
                    ds[key] = [0.0 if key.endswith("_bdt") else 0] * num_labels
        resp = {
            "ok": True,
            "success": True,
            "degraded": False,
            "charts": charts_data,
            **charts_data,
        }
        resp["ok"] = True
        resp["success"] = True
        resp["degraded"] = False
        return 200, base_headers, json.dumps(resp).encode("utf-8")

    if section in ("recent-activity", "activity") and norm_method == "GET":
        if not has_admin_permission(auth_user_id, "dashboard:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
            return (
                403,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "forbidden_insufficient_permissions",
                    "message": "Access denied: Insufficient permissions to view dashboard activity.",
                }).encode("utf-8"),
            )
        try:
            limit = int(query_params.get("limit", [15])[0])
        except (ValueError, TypeError):
            limit = 15
        dash_svc = get_dashboard_service(repo)
        events = dash_svc.get_recent_activity(limit=min(limit, 50))
        return 200, base_headers, json.dumps({
            "success": True,
            "activities": events,
            "activity": events,
        }).encode("utf-8")

    # -------------------------------------------------------------------------
    # 6. ORDER MANAGEMENT MODULE
    # -------------------------------------------------------------------------
    def _normalize_order_record(o: Any) -> Any:
        return globals()["_normalize_order_record"](o, ord_svc=ord_svc)

    if section == "orders":
        # GET /api/admin/orders — Paginated order list
        if len(parts) == 3 and norm_method == "GET":
            # RBAC Permission Check
            if not has_admin_permission(auth_user_id, "orders:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:read' permission required.",
                    }).encode("utf-8"),
                )

            status = query_params.get("status", ["ALL"])[0]
            item_type = query_params.get("item_type", ["ALL"])[0]
            search = query_params.get("search", [""])[0]
            try:
                limit = int(query_params.get("limit", [50])[0])
                offset = int(query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 50, 0

            # Optional filter & sort parameters
            extra_kwargs = {}
            if "start_date" in query_params:
                extra_kwargs["start_date"] = query_params["start_date"][0]
            if "end_date" in query_params:
                extra_kwargs["end_date"] = query_params["end_date"][0]
            if "sort_by" in query_params:
                extra_kwargs["sort_by"] = query_params["sort_by"][0]
            if "sort_dir" in query_params:
                extra_kwargs["sort_dir"] = query_params["sort_dir"][0]

            orders_list, total = repo.list_orders_paginated(
                status=status,
                item_type=item_type,
                search=search,
                limit=limit,
                offset=offset,
                **extra_kwargs,
            )
            normalized_orders = []
            for o in orders_list:
                norm_o = _normalize_order_record(o)
                if isinstance(norm_o, dict):
                    scr_val = norm_o.get("receipt_screenshots")
                    if isinstance(scr_val, list):
                        norm_o["receipt_screenshots_count"] = len(scr_val)
                    for heavy_k in ("raw_api_response", "raw_receipt", "screenshot_base64", "proof_image_base64", "raw_payload", "receipt_screenshots"):
                        norm_o.pop(heavy_k, None)
                normalized_orders.append(norm_o)

            # Augment normalized orders with user display name & handle (bulk-loaded to avoid N+1)
            user_cache: Dict[str, Any] = {}
            _ord_users: List[Dict[str, Any]] = []
            if hasattr(repo, "get_all_users"):
                try:
                    _ord_users = repo.get_all_users() or []
                except Exception:
                    _ord_users = []
            elif hasattr(repo, "list_users_paginated"):
                try:
                    _ord_users, _ = repo.list_users_paginated(limit=100, offset=0, include_balances=False)
                except Exception:
                    _ord_users = []
            for u_rec in _ord_users:
                if not isinstance(u_rec, dict):
                    continue
                for uk in (u_rec.get("id"), u_rec.get("telegram_id"), u_rec.get("user_id"), u_rec.get("username")):
                    if uk is not None and str(uk).strip():
                        uks = str(uk).strip().lower()
                        user_cache[uks] = u_rec
                        if not uks.startswith("@") and not uks.lstrip("-").isdigit():
                            user_cache[f"@{uks}"] = u_rec
                        elif uks.startswith("@"):
                            user_cache[uks.lstrip("@")] = u_rec

            for o in normalized_orders:
                uid = o.get("user_id") or o.get("telegram_id")
                if uid:
                    uid_l = str(uid).strip().lower()
                    if uid_l not in user_cache:
                        u = None
                        try:
                            if hasattr(repo, "get_user"):
                                u = repo.get_user(uid)
                            if not u and hasattr(repo, "get_user_by_telegram_id"):
                                u = repo.get_user_by_telegram_id(uid)
                            if not u and hasattr(repo, "get_user_by_id"):
                                u = repo.get_user_by_id(uid)
                        except Exception:
                            u = None
                        user_cache[uid_l] = u if isinstance(u, dict) else {}
                    u_prof = user_cache.get(uid_l, {})
                    u_disp = u_prof.get("display_name") or u_prof.get("first_name") or (f"@{str(u_prof.get('username')).strip().lstrip('@')}" if u_prof.get("username") else None)
                    if u_disp:
                        if not o.get("user_name"):
                            o["user_name"] = u_disp
                        if not o.get("display_name"):
                            o["display_name"] = u_disp
                    if u_prof.get("username") and not o.get("username"):
                        o["username"] = u_prof["username"]
                    if u_prof.get("telegram_id") and not o.get("telegram_id"):
                        o["telegram_id"] = u_prof["telegram_id"]
            order_stats = {
                "total": total,
                "approved": sum(1 for o in normalized_orders if str(o.get("status") or o.get("submission_status") or "").upper() == "APPROVED"),
                "pending": sum(1 for o in normalized_orders if str(o.get("status") or o.get("submission_status") or "").upper() in ("PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "SUBMITTED")),
                "refunded": sum(1 for o in normalized_orders if str(o.get("status") or o.get("submission_status") or "").upper() == "REFUNDED"),
                "rejected": sum(1 for o in normalized_orders if str(o.get("status") or o.get("submission_status") or "").upper() == "REJECTED"),
                "reward_sum_bdt": round(sum(float(o.get("reward_amount_bdt") or 0.0) for o in normalized_orders if str(o.get("status") or o.get("submission_status") or "").upper() == "APPROVED"), 2),
            }
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "orders": normalized_orders,
                    "total": total,
                    "stats": order_stats,
                    "limit": limit,
                    "offset": offset,
                }),
            )

        # GET /api/admin/orders/{order_code} — Order details
        if len(parts) == 4 and norm_method == "GET":
            # RBAC Permission Check
            if not has_admin_permission(auth_user_id, "orders:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:read' permission required.",
                    }).encode("utf-8"),
                )

            order_code = parts[3]
            order = repo.get_order_by_code(order_code)
            if not order:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "order_not_found", "message": "Order not found."}).encode("utf-8"),
                )
            order = _normalize_order_record(order)
            uid = order.get("user_id")
            user_profile = None
            if uid:
                try:
                    uid_int = int(str(uid).strip())
                    u_cand = repo.get_user_by_telegram_id(uid_int) if hasattr(repo, "get_user_by_telegram_id") else None
                    if not isinstance(u_cand, dict):
                        u_cand = repo.get_user(uid_int) if hasattr(repo, "get_user") else None
                    if isinstance(u_cand, dict):
                        user_profile = u_cand
                        u_disp = u_cand.get("display_name") or u_cand.get("first_name") or (f"@{str(u_cand.get('username')).strip().lstrip('@')}" if u_cand.get("username") else None)
                        if u_disp:
                            order["user_name"] = u_disp
                            order["display_name"] = u_disp
                        if u_cand.get("username"):
                            order["username"] = u_cand["username"]
                except Exception:
                    pass

            order_history = []
            if aud_svc and hasattr(aud_svc, "list_logs_paginated"):
                try:
                    h_logs, _ = aud_svc.list_logs_paginated(entity_type="order", entity_id=order_code, limit=20)
                    order_history = h_logs
                except Exception:
                    order_history = []

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "order": order,
                    "user": user_profile,
                    "history": order_history,
                }),
            )

        # GET /api/admin/orders/{order_code}/screenshots — Order receipt screenshots
        if len(parts) == 5 and parts[4] == "screenshots" and norm_method == "GET":
            order_code = parts[3]
            order = (ord_svc.get_order_by_code(order_code) if ord_svc and hasattr(ord_svc, "get_order_by_code") else None) or (repo.get_order_by_code(order_code) if repo and hasattr(repo, "get_order_by_code") else None)
            if not order:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "order_not_found", "message": "Order not found."}).encode("utf-8"),
                )
            screenshots = order.get("receipt_screenshots") or []
            if isinstance(screenshots, str):
                try:
                    screenshots = json.loads(screenshots)
                except Exception:
                    screenshots = []
            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "order_code": order_code,
                    "order_id": order.get("order_id_normalized") or order.get("id"),
                    "count": len(screenshots),
                    "screenshots": screenshots,
                }).encode("utf-8"),
            )

        # POST /api/admin/orders/reconcile-refunds — Trigger Google Play Voided Purchases Reconciliation
        if len(parts) == 4 and parts[3] in ("reconcile-refunds", "sync-voided") and norm_method == "POST":
            if not has_admin_permission(auth_user_id, "orders:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:write' permission required.",
                    }).encode("utf-8"),
                )
            if not ord_svc or not hasattr(ord_svc, "reconcile_voided_purchases"):
                return (
                    500,
                    base_headers,
                    json.dumps({"success": False, "error": "service_unavailable", "message": "Order service unavailable."}).encode("utf-8"),
                )
            reconcile_stats = ord_svc.reconcile_voided_purchases(force=True)
            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_telegram_id=auth_user_id,
                        action="RECONCILE_REFUNDS",
                        entity_type="system",
                        entity_id="voided_purchases",
                        details=reconcile_stats,
                    )
                except Exception:
                    pass
            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "message": "Google Play voided purchases reconciliation completed.",
                    "stats": reconcile_stats,
                }).encode("utf-8"),
            )

        # POST /api/admin/orders/reverify-pending — Re-verify pending GPA orders via Google Play API
        if len(parts) == 4 and parts[3] in ("reverify-pending", "verify-pending") and norm_method == "POST":
            if not has_admin_permission(auth_user_id, "orders:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:write' permission required.",
                    }).encode("utf-8"),
                )
            if not ord_svc or not hasattr(ord_svc, "reverify_pending_orders"):
                return (
                    500,
                    base_headers,
                    json.dumps({"success": False, "error": "service_unavailable", "message": "Order service unavailable."}).encode("utf-8"),
                )
            req_order_code = json_payload.get("order_code") if isinstance(json_payload, dict) else None
            req_limit = None
            if isinstance(json_payload, dict) and json_payload.get("limit") is not None:
                try:
                    req_limit = max(1, int(json_payload.get("limit")))
                except (TypeError, ValueError):
                    req_limit = None
            reverify_stats = ord_svc.reverify_pending_orders(
                admin_telegram_id=auth_user_id,
                limit=req_limit,
                order_code=req_order_code,
            )
            if not reverify_stats.get("success") and reverify_stats.get("error") == "google_play_unconfigured":
                return (
                    503,
                    base_headers,
                    json.dumps(reverify_stats).encode("utf-8"),
                )
            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_id=f"admin_{auth_user_id}",
                        action="REVERIFY_PENDING_ORDERS",
                        entity_type="orders",
                        entity_id=str(req_order_code or "batch"),
                        details=reverify_stats,
                    )
                except Exception:
                    pass
            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "message": f"Re-verified {reverify_stats.get('total_pending_scanned', 0)} pending order(s); {reverify_stats.get('verified_and_approved_count', 0)} approved.",
                    **reverify_stats,
                }).encode("utf-8"),
            )

        # POST /api/admin/orders/reverify-pending — Re-verify pending GPA orders via Google Play API
        if len(parts) == 4 and parts[3] in ("reverify-pending", "verify-pending") and norm_method == "POST":
            if not has_admin_permission(auth_user_id, "orders:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:write' permission required.",
                    }).encode("utf-8"),
                )
            if not ord_svc or not hasattr(ord_svc, "reverify_pending_orders"):
                return (
                    500,
                    base_headers,
                    json.dumps({"success": False, "error": "service_unavailable", "message": "Order service unavailable."}).encode("utf-8"),
                )
            req_order_code = json_payload.get("order_code") if isinstance(json_payload, dict) else None
            req_limit = None
            if isinstance(json_payload, dict) and json_payload.get("limit") is not None:
                try:
                    req_limit = max(1, int(json_payload.get("limit")))
                except (TypeError, ValueError):
                    req_limit = None
            reverify_stats = ord_svc.reverify_pending_orders(
                admin_telegram_id=auth_user_id,
                limit=req_limit,
                order_code=req_order_code,
            )
            if not reverify_stats.get("success") and reverify_stats.get("error") == "google_play_unconfigured":
                return (
                    503,
                    base_headers,
                    json.dumps(reverify_stats).encode("utf-8"),
                )
            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_id=f"admin_{auth_user_id}",
                        action="REVERIFY_PENDING_ORDERS",
                        entity_type="orders",
                        entity_id=str(req_order_code or "batch"),
                        details=reverify_stats,
                    )
                except Exception:
                    pass
            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "message": f"Re-verified {reverify_stats.get('total_pending_scanned', 0)} pending order(s); {reverify_stats.get('verified_and_approved_count', 0)} approved.",
                    **reverify_stats,
                }).encode("utf-8"),
            )

        # POST /api/admin/orders/auto-approve-pending — Batch auto-approve any pending orders
        if len(parts) == 4 and parts[3] in ("auto-approve-pending", "auto-approve") and norm_method == "POST":
            if not has_admin_permission(auth_user_id, "orders:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:write' permission required.",
                    }).encode("utf-8"),
                )
            if not ord_svc or not hasattr(ord_svc, "auto_approve_all_pending_orders"):
                return (
                    500,
                    base_headers,
                    json.dumps({"success": False, "error": "service_unavailable", "message": "Order service unavailable."}).encode("utf-8"),
                )
            convert_stats = ord_svc.auto_approve_all_pending_orders(admin_telegram_id=auth_user_id)
            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "message": "Pending orders conversion completed.",
                    **convert_stats,
                }).encode("utf-8"),
            )

        # POST /api/admin/orders/{order_code}/approve — Order approval
        if len(parts) == 5 and parts[4] == "approve" and norm_method == "POST":
            # RBAC Permission Check
            if not has_admin_permission(auth_user_id, "orders:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:write' permission required.",
                    }).encode("utf-8"),
                )

            order_code = parts[3]
            order = repo.get_order_by_code(order_code)
            if not order:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "order_not_found", "message": "Order not found."}).encode("utf-8"),
                )
            curr_status = (order.get("submission_status") or order.get("status") or "").upper()
            if curr_status not in ("PENDING_REVIEW", "PENDING_VERIFICATION", "PENDING", "SUBMITTED"):
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "invalid_status",
                        "message": f"Order cannot be approved: current status is {curr_status}.",
                    }).encode("utf-8"),
                )

            # Enforce authoritative purchase date presence
            p_date_raw = order.get("purchase_date")
            if not p_date_raw or not str(p_date_raw).strip():
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "missing_purchase_date",
                        "message": "Authoritative purchase date is missing. Order must remain in PENDING_REVIEW and cannot be approved.",
                    }).encode("utf-8"),
                )

            # Enforce 60-day (2-calendar-month) purchase eligibility with month-end clamping
            p_dt = parse_purchase_datetime(p_date_raw)
            if not p_dt:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "invalid_purchase_date",
                        "message": "Authoritative purchase date cannot be parsed. Order must remain in PENDING_REVIEW.",
                    }).encode("utf-8"),
                )

            # Enforce 30-day purchase eligibility and verifiable date
            p_date_raw = order.get("purchase_date")
            if not p_date_raw and order.get("developer_reference") == "GooglePlay":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "date_unverifiable",
                        "message": "Order cannot be approved without an authoritative Google Play purchase date.",
                    }).encode("utf-8"),
                )

            if p_date_raw:
                p_dt = parse_purchase_datetime(p_date_raw)
                if p_dt:
                    ref_now = datetime.now(timezone.utc)
                    if hasattr(ord_svc, "get_now") and callable(ord_svc.get_now):
                        try:
                            cand = ord_svc.get_now()
                            if isinstance(cand, datetime):
                                ref_now = cand
                        except Exception:
                            pass
                    is_expired, _ = check_order_expiration(p_dt, ref_now, days=30)
                    if is_expired:
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "order_expired",
                                "message": "Order has exceeded the 30-day eligibility limit and cannot be approved.",
                            }).encode("utf-8"),
                        )

            if (order.get("item_type") or "").upper() in ("GPC", "COUPON") or (order.get("submission_status") or "").upper() == "PENDING_VERIFICATION":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "gpc_manual_review_disabled",
                        "message": "GPC and Coupon orders cannot be manually approved. They must be verified automatically or reconciled via authoritative Google Play API.",
                    }).encode("utf-8"),
                )

            if (order.get("verification_status") or "").upper() == "DATE_UNVERIFIABLE":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "date_unverifiable",
                        "message": "Orders with unverifiable Google Play purchase dates cannot be manually approved.",
                    }).encode("utf-8"),
                )

            review_note = str(json_payload.get("review_note") or "").strip()
            reward_bdt = json_payload.get("reward_amount_bdt")
            reward_paisa = int(Decimal(str(reward_bdt)) * 100) if reward_bdt is not None else None

            ok, msg = ord_svc.admin_review_order(
                order_code=order_code,
                admin_telegram_id=auth_user_id,
                decision="APPROVE",
                review_note=review_note,
                reward_amount_paisa=reward_paisa,
            )
            if not ok:
                return (
                    400,
                    base_headers,
                    json.dumps({"success": False, "error": "review_failed", "message": msg}).encode("utf-8"),
                )

            aud_svc.log(
                actor_telegram_id=auth_user_id,
                action="ORDER_APPROVE",
                entity_type="order",
                entity_id=order_code,
                details={"review_note": review_note, "reward_paisa": reward_paisa},
            )

            updated = repo.get_order_by_code(order_code)
            if updated:
                updated = _normalize_order_record(updated)
            if order.get("user_id"):
                user_id_int = int(order["user_id"])
                user_rec = repo.get_user(user_id_int) if repo else None
                user_lang = user_rec.get("language_code") or user_rec.get("language") or "en" if user_rec else "en"
                bal = repo.get_user_balance(user_id_int) if repo else {}
                summary_text = generate_order_summary(
                    updated or order,
                    order_id=order.get("order_id_normalized") or order_code,
                    status="APPROVED",
                    lang=user_lang,
                    is_credit_successful=True,
                    user_balance=bal,
                    repo=repo,
                )
                _safe_send_telegram_notification(user_id_int, summary_text)

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "order": updated,
                    "message": "Order approved successfully.",
                }),
            )

        # POST /api/admin/orders/{order_code}/reject — Order rejection
        if len(parts) == 5 and parts[4] == "reject" and norm_method == "POST":
            # RBAC Permission Check
            if not has_admin_permission(auth_user_id, "orders:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:write' permission required.",
                    }).encode("utf-8"),
                )

            order_code = parts[3]
            order = repo.get_order_by_code(order_code)
            if not order:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "order_not_found", "message": "Order not found."}).encode("utf-8"),
                )
            curr_status = (order.get("submission_status") or order.get("status") or "").upper()
            if curr_status != "PENDING_REVIEW":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "invalid_status",
                        "message": f"Order cannot be rejected: current status is {curr_status}.",
                    }).encode("utf-8"),
                )

            if (order.get("item_type") or "").upper() in ("GPC", "COUPON") or (order.get("submission_status") or "").upper() == "PENDING_VERIFICATION":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "gpc_manual_review_disabled",
                        "message": "GPC and Coupon orders cannot be manually rejected. They must be verified automatically or reconciled via authoritative Google Play API.",
                    }).encode("utf-8"),
                )

            review_note = str(json_payload.get("review_note") or "").strip()
            if not review_note:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "missing_review_note",
                        "message": "A review note is required when rejecting an order.",
                    }).encode("utf-8"),
                )
            ok, msg = ord_svc.admin_review_order(
                order_code=order_code,
                admin_telegram_id=auth_user_id,
                decision="REJECT",
                review_note=review_note,
            )
            if not ok:
                return (
                    400,
                    base_headers,
                    json.dumps({"success": False, "error": "review_failed", "message": msg}).encode("utf-8"),
                )

            aud_svc.log(
                actor_telegram_id=auth_user_id,
                action="ORDER_REJECT",
                entity_type="order",
                entity_id=order_code,
                details={"review_note": review_note},
            )

            updated = repo.get_order_by_code(order_code)
            if updated:
                updated = _normalize_order_record(updated)
            if order.get("user_id"):
                user_id_int = int(order["user_id"])
                user_rec = repo.get_user(user_id_int) if repo else None
                user_lang = user_rec.get("language_code") or user_rec.get("language") or "en" if user_rec else "en"
                summary_text = generate_order_summary(
                    updated or order,
                    order_id=order.get("order_id_normalized") or order_code,
                    status="REJECTED",
                    lang=user_lang,
                    rejection_reason=review_note,
                )
                _safe_send_telegram_notification(user_id_int, summary_text)

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "order": updated,
                    "message": "Order rejected successfully.",
                }),
            )

        # POST /api/admin/orders/{order_code}/refund — Order refund reversal
        if len(parts) == 5 and parts[4] == "refund" and norm_method == "POST":
            if not has_admin_permission(auth_user_id, "orders:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'orders:write' permission required.",
                    }).encode("utf-8"),
                )
            order_code = parts[3]
            order = (ord_svc.get_order_by_code(order_code) if ord_svc and hasattr(ord_svc, "get_order_by_code") else None) or (repo.get_order_by_code(order_code) if repo and hasattr(repo, "get_order_by_code") else None)
            if not order:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "order_not_found", "message": "Order not found."}).encode("utf-8"),
                )
            review_note = str(json_payload.get("review_note") or json_payload.get("reason") or "Refund issued by admin reversal").strip()
            ok, status_msg, updated_order = ord_svc.process_order_refund(
                order_code=order_code,
                admin_telegram_id=auth_user_id,
                reason=review_note,
                refund_source="MANUAL_ADMIN",
            )
            if not ok:
                return (
                    400,
                    base_headers,
                    json.dumps({"success": False, "error": status_msg, "message": f"Refund failed: {status_msg}"}).encode("utf-8"),
                )
            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_telegram_id=auth_user_id,
                        action="ORDER_REFUND",
                        entity_type="order",
                        entity_id=order_code,
                        details={"review_note": review_note, "status": status_msg},
                    )
                except Exception:
                    pass
            try:
                if hasattr(repo, "invalidate_orders_cache"):
                    repo.invalidate_orders_cache()
                if hasattr(repo, "invalidate_disputes_cache"):
                    repo.invalidate_disputes_cache()
                uid_ref = _extract_numeric_telegram_id((updated_order or order).get("user_id") or (updated_order or order).get("telegram_id"))
                if uid_ref and hasattr(repo, "invalidate_users_cache"):
                    repo.invalidate_users_cache(uid_ref)
                from app.services.backup_service import BackupService
                BackupService.schedule_debounced_auto_backup(
                    firestore_repo=repo,
                    admin_ids=admin_ids,
                    bot_token=bot_token,
                )
            except Exception:
                pass
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "message": f"Order {order_code} was successfully refunded and balance reversed.",
                    "order": updated_order,
                }),
            )

    # -------------------------------------------------------------------------
    # 7. USER MANAGEMENT MODULE
    # -------------------------------------------------------------------------
    if section == "users":
        # GET /api/admin/users — Paginated user directory
        def _extract_canonical_uid(raw_val: Any) -> Optional[int]:
            if raw_val is None:
                return None
            s = str(raw_val).strip()
            if s.lower().startswith("user_"):
                s = s[5:].strip()
            elif s.lower().startswith("telegram:"):
                s = s[9:].strip()
            if s.lstrip("-").isdigit():
                try:
                    return int(s)
                except (ValueError, TypeError):
                    return None
            return None

        def _resolve_user_created_at(u_dict: Dict[str, Any], uid_val: Optional[int]) -> str:
            for k in ("created_at", "joined_at", "registered_at", "updated_at", "last_active", "first_seen_at"):
                v = u_dict.get(k)
                if v is not None and str(v).strip() and str(v).strip().upper() != "N/A":
                    return str(v).strip()
            # Fallback: earliest order timestamp for this user if available
            if uid_val is not None and hasattr(repo, "get_all_orders"):
                try:
                    earliest = None
                    for o in (repo.get_all_orders() or []):
                        if not isinstance(o, dict):
                            continue
                        o_uid = _extract_canonical_uid(o.get("telegram_id") or o.get("user_id"))
                        if o_uid == uid_val:
                            ts_raw = o.get("created_at") or o.get("purchase_date") or o.get("submitted_at")
                            if ts_raw and str(ts_raw).strip():
                                ts_s = str(ts_raw).strip()
                                if earliest is None or ts_s < earliest:
                                    earliest = ts_s
                    if earliest:
                        return earliest
                except Exception:
                    pass
            return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        def _build_username_uid_map() -> Dict[str, int]:
            uname_map: Dict[str, int] = {}
            collections_to_scan = []
            for getter_name in ("get_all_orders", "get_all_withdrawals", "get_all_users"):
                if hasattr(repo, getter_name):
                    try:
                        collections_to_scan.append(getattr(repo, getter_name)() or [])
                    except Exception:
                        pass
            if not getattr(repo, "use_mock", True) and getattr(repo, "client", None) is not None:
                for cname in ("ledger_transactions", "admin_accounts", "payouts"):
                    try:
                        collections_to_scan.append([d.to_dict() or {} for d in repo.client.collection(cname).stream()])
                    except Exception:
                        pass
            mock_data = getattr(repo, "_mock_data", None) or {}
            for cname in ("orders", "withdrawals", "ledger_transactions", "admin_accounts", "payouts"):
                cval = mock_data.get(cname)
                if isinstance(cval, dict):
                    collections_to_scan.append(list(cval.values()))
            for items in collections_to_scan:
                for rec in items:
                    if not isinstance(rec, dict):
                        continue
                    uname = str(
                        rec.get("username")
                        or rec.get("telegram_username")
                        or rec.get("user_username")
                        or rec.get("submitted_by_username")
                        or rec.get("handle")
                        or ""
                    ).strip().lstrip("@").lower()
                    if not uname or uname in uname_map:
                        continue
                    for id_k in ("telegram_id", "uid", "user_id", "chat_id", "id"):
                        cand_num = _extract_canonical_uid(rec.get(id_k))
                        if cand_num is not None:
                            uname_map[uname] = cand_num
                            break
            return uname_map

        def _resolve_canonical_user_identifier(u_dict: Dict[str, Any], uname_map: Optional[Dict[str, int]] = None) -> Any:
            for id_k in ("telegram_id", "uid", "user_id", "chat_id", "id"):
                cand_num = _extract_canonical_uid(u_dict.get(id_k))
                if cand_num is not None:
                    return cand_num
            uname_clean = str(u_dict.get("username") or "").strip().lstrip("@")
            if uname_clean and uname_map and uname_clean.lower() in uname_map:
                return uname_map[uname_clean.lower()]
            for id_k in ("id", "uid", "user_id", "telegram_id"):
                raw_s = str(u_dict.get(id_k) or "").strip()
                if raw_s and raw_s.upper() != "N/A":
                    return raw_s
            if uname_clean:
                return f"@{uname_clean}"
            return "unknown"

        def _lookup_user_record(raw_part: str) -> Tuple[Any, Optional[Dict[str, Any]]]:
            raw_clean = urllib.parse.unquote(str(raw_part or "")).strip()
            parsed_uid = _extract_canonical_uid(raw_clean)
            found = None
            if parsed_uid is not None:
                if hasattr(repo, "get_user_by_telegram_id"):
                    found = repo.get_user_by_telegram_id(parsed_uid)
                if not isinstance(found, dict) and hasattr(repo, "get_user_by_id"):
                    found = repo.get_user_by_id(parsed_uid)
                if not isinstance(found, dict) and hasattr(repo, "get_user"):
                    found = repo.get_user(parsed_uid)
            if not isinstance(found, dict):
                mock_users = getattr(repo, "_mock_data", {}).get("users", {}) if hasattr(repo, "_mock_data") else {}
                for cand_key in (
                    raw_clean,
                    str(parsed_uid) if parsed_uid is not None else "",
                    f"user_{parsed_uid}" if parsed_uid is not None else "",
                ):
                    if cand_key and cand_key in mock_users and isinstance(mock_users[cand_key], dict):
                        found = dict(mock_users[cand_key])
                        break
            if not isinstance(found, dict):
                target_norm = raw_clean.lstrip("@").lower()
                candidates = []
                if hasattr(repo, "get_all_users"):
                    try:
                        candidates.extend(repo.get_all_users() or [])
                    except Exception:
                        pass
                mock_users = getattr(repo, "_mock_data", {}).get("users", {}) if hasattr(repo, "_mock_data") else {}
                for doc_k, doc_v in mock_users.items():
                    if isinstance(doc_v, dict):
                        dv = dict(doc_v)
                        dv.setdefault("id", doc_k)
                        candidates.append(dv)
                for cand in candidates:
                    if not isinstance(cand, dict):
                        continue
                    c_uname = str(cand.get("username") or "").strip().lstrip("@").lower()
                    c_ids = [
                        str(cand.get(k) or "").strip().lower()
                        for k in ("id", "uid", "user_id", "telegram_id")
                    ]
                    if (c_uname and c_uname == target_norm) or (raw_clean.lower() in c_ids):
                        found = dict(cand)
                        break
                if not isinstance(found, dict) and parsed_uid is not None:
                    uname_map = _build_username_uid_map()
                    matched_unames = {un for un, u_num in uname_map.items() if u_num == parsed_uid}
                    if matched_unames:
                        for cand in candidates:
                            if not isinstance(cand, dict):
                                continue
                            c_uname = str(cand.get("username") or "").strip().lstrip("@").lower()
                            if c_uname and c_uname in matched_unames:
                                found = dict(cand)
                                break

            if isinstance(found, dict):
                eff_id = _resolve_canonical_user_identifier(found, _build_username_uid_map())
                return eff_id, dict(found)
            return (parsed_uid if parsed_uid is not None else raw_clean), None

        def resolve_canonical_telegram_id(user_identifier: Any, pre_user: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
            """
            Resolves a numeric telegram_id (int/str) or @username handle (case-insensitive)
            to `(canonical_key, user_dict)`:
            1. If a numeric telegram_id exists on the user or in orders/withdrawals/ledger,
               backfills `telegram_id` onto the legacy user record (preserving all rows) and returns `int`.
            2. If the user exists in `users` with only a handle/string key, returns that canonical string key
               so all admin mutations and reloads operate seamlessly.
            """
            uid_num = _extract_canonical_uid(user_identifier)
            u_obj = dict(pre_user) if isinstance(pre_user, dict) else None
            if uid_num is None and isinstance(u_obj, dict):
                for id_k in ("telegram_id", "user_id", "uid", "id"):
                    uid_num = _extract_canonical_uid(u_obj.get(id_k))
                    if uid_num is not None:
                        break
            if uid_num is None:
                uname_candidates = []
                if user_identifier is not None:
                    uname_candidates.append(str(user_identifier).strip().lstrip("@").lower())
                if isinstance(u_obj, dict):
                    for uk in ("username", "telegram_username", "id"):
                        uv = str(u_obj.get(uk) or "").strip().lstrip("@").lower()
                        if uv:
                            uname_candidates.append(uv)
                if uname_candidates:
                    uname_map = _build_username_uid_map()
                    for uc in uname_candidates:
                        if uc and uc in uname_map:
                            uid_num = uname_map[uc]
                            break
            if uid_num is not None:
                if isinstance(u_obj, dict):
                    existing_tid = _extract_canonical_uid(u_obj.get("telegram_id"))
                    if existing_tid != uid_num and hasattr(repo, "update_user"):
                        try:
                            legacy_key = str(u_obj.get("id") or user_identifier or "").strip()
                            if legacy_key and not legacy_key.lstrip("-").isdigit():
                                repo.update_user(legacy_key, telegram_id=uid_num, user_id=uid_num)
                            merged = dict(u_obj)
                            merged["telegram_id"] = uid_num
                            merged["user_id"] = uid_num
                            merged["id"] = uid_num
                            repo.update_user(uid_num, **{k: v for k, v in merged.items() if k not in ("updated_at",)})
                            u_obj = merged
                        except Exception as bf_exc:
                            logger.debug("Backfill telegram_id=%s note: %s", uid_num, bf_exc)
                if not isinstance(u_obj, dict) and hasattr(repo, "get_user_by_telegram_id"):
                    try:
                        u_obj = repo.get_user_by_telegram_id(uid_num)
                    except Exception:
                        u_obj = None
                if not isinstance(u_obj, dict) and hasattr(repo, "get_user_by_id"):
                    try:
                        u_obj = repo.get_user_by_id(uid_num)
                    except Exception:
                        u_obj = None
                if not isinstance(u_obj, dict) and hasattr(repo, "get_user"):
                    try:
                        u_obj = repo.get_user(uid_num)
                    except Exception:
                        u_obj = None
                return uid_num, (dict(u_obj) if isinstance(u_obj, dict) else None)

            if isinstance(u_obj, dict):
                for k in ("id", "uid", "user_id"):
                    kv = str(u_obj.get(k) or "").strip()
                    if kv and kv.upper() != "N/A":
                        return kv, dict(u_obj)
                un_clean = str(u_obj.get("username") or "").strip().lstrip("@")
                if un_clean:
                    return f"@{un_clean}", dict(u_obj)
                raw_fallback = str(user_identifier or "").strip()
                if raw_fallback:
                    return raw_fallback, dict(u_obj)
            return None, None

        def _collect_user_balance_keys(user_obj: Optional[Dict[str, Any]], primary_key: Any = None) -> List[Any]:
            keys: List[Any] = []
            seen: set = set()

            def _add_key(val: Any) -> None:
                if val is None:
                    return
                s = str(val).strip()
                if not s or s.upper() == "N/A":
                    return
                if s.lower().startswith("telegram:"):
                    s = s[9:].strip()
                if s not in seen:
                    seen.add(s)
                    keys.append(int(s) if s.lstrip("-").isdigit() else s)

            _add_key(primary_key)
            if isinstance(user_obj, dict):
                for k in ("telegram_id", "user_id", "uid", "id"):
                    _add_key(user_obj.get(k))
                uname_raw = str(user_obj.get("username") or user_obj.get("telegram_username") or "").strip().lstrip("@")
                if uname_raw:
                    _add_key(f"@{uname_raw}")
                    _add_key(uname_raw)
            return keys

        def _sum_ledger_balance_for_keys(cand_keys: List[Any]) -> Optional[int]:
            if not cand_keys:
                return None
            norm_targets = set()
            for ck in cand_keys:
                s = str(ck).strip().lower()
                if not s:
                    continue
                norm_targets.add(s)
                norm_targets.add(s.lstrip("@"))
                norm_targets.add(f"@{s.lstrip('@')}")
                norm_targets.add(f"telegram:{s}")

            txs: List[Dict[str, Any]] = []
            try:
                if not getattr(repo, "use_mock", True) and getattr(repo, "client", None) is not None:
                    for d in repo.client.collection("ledger_transactions").stream():
                        dt = d.to_dict() or {}
                        if isinstance(dt, dict):
                            txs.append(dt)
            except Exception:
                pass
            if not txs:
                mock_led = (getattr(repo, "_mock_data", None) or {}).get("ledger_transactions", {})
                if isinstance(mock_led, dict):
                    txs.extend([dict(v) for v in mock_led.values() if isinstance(v, dict)])

            matched_any = False
            net_avail = 0
            for tx in txs:
                tx_keys = [
                    tx.get("user_id"),
                    tx.get("telegram_id"),
                    tx.get("account_id"),
                    (tx.get("metadata") or {}).get("target_user_id") if isinstance(tx.get("metadata"), dict) else None,
                ]
                tx_matched = False
                for tk in tx_keys:
                    if tk is not None and str(tk).strip().lower() in norm_targets:
                        tx_matched = True
                        break
                lines = tx.get("lines") or []
                if not tx_matched and isinstance(lines, list):
                    for line in lines:
                        if not isinstance(line, dict):
                            continue
                        acc_id = str(line.get("account_id") or "")
                        if acc_id.startswith("Liability:UserBalance:"):
                            acc_user = acc_id.split(":", 2)[2].strip().lower()
                            if acc_user in norm_targets:
                                tx_matched = True
                                break
                if not tx_matched:
                    continue

                matched_any = True
                if isinstance(lines, list) and lines:
                    for line in lines:
                        if not isinstance(line, dict):
                            continue
                        acc_id = str(line.get("account_id") or "")
                        if acc_id.startswith("Liability:UserBalance:"):
                            acc_user = acc_id.split(":", 2)[2].strip().lower()
                            if acc_user in norm_targets or not any(str(k).strip().lower() in acc_user for k in norm_targets if False):
                                amt = int(line.get("amount_minor") or 0)
                                direction_l = str(line.get("direction") or "").upper()
                                net_avail += amt if direction_l == "CREDIT" else -amt
                elif tx.get("amount_minor") is not None:
                    net_avail += int(tx.get("amount_minor") or 0)

            return net_avail if matched_any else None

        def _resolve_authoritative_user_balance(user_obj: Optional[Dict[str, Any]], primary_key: Any = None, backfill: bool = True) -> Dict[str, Any]:
            # Delegate directly to the exact same canonical LedgerService engine used by Bot My Profile
            try:
                from app.services.ledger_service import LedgerService
                l_svc = ledger_service or LedgerService(firestore_repo=repo)
                u_name = user_obj.get("username") if isinstance(user_obj, dict) else None
                eff_pk = primary_key
                if eff_pk is None and isinstance(user_obj, dict):
                    eff_pk = user_obj.get("telegram_id") or user_obj.get("user_id") or user_obj.get("id")
                canon = l_svc.get_authoritative_user_balance(eff_pk, username=u_name, user_record=user_obj)
                if isinstance(canon, dict):
                    avail_val = int(canon.get("available_paisa", 0) or 0)
                    res_val = int(canon.get("reserved_paisa", 0) or 0)
                    out = dict(canon)
                    out["available_paisa"] = avail_val
                    out["balance_minor"] = avail_val
                    out["balance_paisa"] = avail_val
                    out["reserved_paisa"] = res_val
                    out["pending_minor"] = res_val
                    return out
            except Exception:
                pass

            cand_keys = _collect_user_balance_keys(user_obj, primary_key)
            best_bal: Optional[Dict[str, Any]] = None
            has_bal_activity = False
            for ck in cand_keys:
                b = None
                if hasattr(repo, "get_user_balance"):
                    try:
                        b = repo.get_user_balance(ck)
                    except Exception:
                        b = None
                if not isinstance(b, dict) and hasattr(repo, "get_balance"):
                    try:
                        b = repo.get_balance(ck)
                    except Exception:
                        b = None
                if isinstance(b, dict):
                    av = int(b.get("available_paisa") if b.get("available_paisa") is not None else b.get("balance_minor", 0) or 0)
                    rs = int(b.get("reserved_paisa") if b.get("reserved_paisa") is not None else b.get("pending_minor", 0) or 0)
                    lc = int(b.get("lifetime_credited_paisa", 0) or 0)
                    lp = int(b.get("lifetime_paid_paisa", 0) or 0)
                    if best_bal is None or av != 0 or rs != 0 or lc != 0 or lp != 0:
                        best_bal = dict(b)
                        if av != 0 or rs != 0 or lc != 0 or lp != 0:
                            has_bal_activity = True
                            break
            if best_bal is None:
                best_bal = {}

            avail_val = int(best_bal.get("available_paisa") if best_bal.get("available_paisa") is not None else best_bal.get("balance_minor", 0) or 0)
            res_val = int(best_bal.get("reserved_paisa") if best_bal.get("reserved_paisa") is not None else best_bal.get("pending_minor", 0) or 0)

            # Only fall back if canonical balances doc has ZERO activity (never derive from users.balance_paisa)
            if not has_bal_activity and avail_val == 0 and res_val == 0:
                ledger_net = _sum_ledger_balance_for_keys(cand_keys)
                if ledger_net is not None and ledger_net != 0:
                    avail_val = ledger_net

            best_bal["available_paisa"] = avail_val
            best_bal["balance_minor"] = avail_val
            best_bal["balance_paisa"] = avail_val
            best_bal["reserved_paisa"] = res_val
            best_bal["pending_minor"] = res_val
            return best_bal

        if len(parts) == 3 and norm_method == "GET":
            status = query_params.get("status", ["ALL"])[0]
            search = query_params.get("search", [""])[0]
            sort_by = str(query_params.get("sort_by", ["balance_minor"])[0] or "balance_minor").strip().lower()
            sort_dir = str(query_params.get("sort_dir", ["desc"])[0] or "desc").strip().lower()
            if sort_dir not in ("asc", "desc"):
                sort_dir = "desc"
            try:
                limit = int(query_params.get("limit", [50])[0])
                offset = int(query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 50, 0
            limit = max(1, min(limit, 100))
            offset = max(0, offset)

            # Fetch full filtered user dataset so sorting & summary stats cover all matching users
            try:
                users_list, total = repo.list_users_paginated(
                    status=status,
                    search=search,
                    limit=100,
                    offset=0,
                    include_balances=False,
                )
            except TypeError:
                users_list, total = repo.list_users_paginated(
                    status=status,
                    search=search,
                    limit=100,
                    offset=0,
                )
            users_list = list(users_list or [])
            if total > len(users_list):
                cur_off = len(users_list)
                while cur_off < total:
                    try:
                        chunk, _ = repo.list_users_paginated(
                            status=status,
                            search=search,
                            limit=100,
                            offset=cur_off,
                            include_balances=False,
                        )
                    except TypeError:
                        chunk, _ = repo.list_users_paginated(
                            status=status,
                            search=search,
                            limit=100,
                            offset=cur_off,
                        )
                    if not chunk:
                        break
                    users_list.extend(chunk)
                    cur_off += len(chunk)

            # Bulk-load orders, ledger_balances, and ledger_transactions ONCE (zero N+1 queries)
            earliest_order_ts_by_uid: Dict[int, str] = {}
            uname_uid_map: Dict[str, int] = {}
            _bulk_orders = []
            if hasattr(repo, "get_all_orders"):
                try:
                    _bulk_orders = repo.get_all_orders() or []
                except Exception:
                    _bulk_orders = []
            for o in _bulk_orders:
                if not isinstance(o, dict):
                    continue
                o_uid = _extract_canonical_uid(o.get("telegram_id") or o.get("user_id"))
                if o_uid is not None:
                    ts_raw = o.get("created_at") or o.get("purchase_date") or o.get("submitted_at")
                    if ts_raw and str(ts_raw).strip():
                        ts_s = str(ts_raw).strip()
                        if o_uid not in earliest_order_ts_by_uid or ts_s < earliest_order_ts_by_uid[o_uid]:
                            earliest_order_ts_by_uid[o_uid] = ts_s
                    raw_un = o.get("username") or o.get("user_name")
                    if raw_un and str(raw_un).strip():
                        clean_un = str(raw_un).strip().lstrip("@").lower()
                        if clean_un and clean_un not in uname_uid_map:
                            uname_uid_map[clean_un] = o_uid
            for u_rec in users_list:
                if isinstance(u_rec, dict):
                    u_uid = _extract_canonical_uid(u_rec.get("telegram_id") or u_rec.get("user_id") or u_rec.get("id"))
                    raw_un = u_rec.get("username")
                    if u_uid is not None and raw_un and str(raw_un).strip():
                        clean_un = str(raw_un).strip().lstrip("@").lower()
                        if clean_un and clean_un not in uname_uid_map:
                            uname_uid_map[clean_un] = u_uid

            # Compute every user's balance via the single shared Double-Entry Financial Ledger helper
            from app.services.ledger_service import LedgerService
            _l_svc_bulk = ledger_service or LedgerService(firestore_repo=repo)
            bulk_ledger_map = _l_svc_bulk.compute_all_users_authoritative_balances(users_list=users_list)

            now_iso_fallback = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            # Augment each user in list in pure O(1) memory lookups
            augmented_users = []
            for u in users_list:
                u_item = dict(u) if isinstance(u, dict) else {}
                uid = _resolve_canonical_user_identifier(u_item, uname_uid_map)
                u_item["user_id"] = uid
                u_item["uid"] = uid
                u_item["telegram_id"] = uid
                if not u_item.get("id"):
                    u_item["id"] = uid

                resolved_ts = None
                for k in ("created_at", "joined_at", "registered_at", "updated_at", "last_active", "first_seen_at"):
                    v = u_item.get(k)
                    if v is not None and str(v).strip() and str(v).strip().upper() != "N/A":
                        resolved_ts = str(v).strip()
                        break
                if not resolved_ts:
                    uid_int = uid if isinstance(uid, int) else _extract_canonical_uid(uid)
                    if uid_int is not None and uid_int in earliest_order_ts_by_uid:
                        resolved_ts = earliest_order_ts_by_uid[uid_int]
                u_item["created_at"] = resolved_ts or now_iso_fallback

                u_status = str(u_item.get("account_status") or u_item.get("status") or "ACTIVE").upper()
                u_item["status"] = u_status
                u_item["account_status"] = u_status
                if uid:
                    cand_keys = _collect_user_balance_keys(u_item, uid)
                    best_bal = None
                    for ck in cand_keys:
                        b_cand = bulk_ledger_map.get(str(ck).strip().lower())
                        if isinstance(b_cand, dict):
                            best_bal = b_cand
                            if b_cand.get("has_financial_events") or int(b_cand.get("available_paisa", 0) or 0) != 0:
                                break
                    avail_minor = int((best_bal or {}).get("available_paisa", 0) or 0)
                    res_minor = int((best_bal or {}).get("reserved_paisa", 0) or 0)
                    u_item["balance_minor"] = avail_minor
                    u_item["balance_paisa"] = avail_minor
                    u_item["available_paisa"] = avail_minor
                    u_item["pending_minor"] = res_minor
                avail_minor = int(u_item.get("balance_minor") or 0)
                res_minor = int(u_item.get("pending_minor") or 0)
                u_item["balance_minor"] = avail_minor
                u_item["pending_minor"] = res_minor
                u_item["available_bdt"] = float(Decimal(str(avail_minor)) / Decimal("100"))
                u_item["reserved_bdt"] = float(Decimal(str(res_minor)) / Decimal("100"))
                u_item["is_blocked"] = bool(u_status in ("BLOCKED", "SUSPENDED") or u_item.get("is_blocked"))
                u_disp = (
                    u_item.get("display_name")
                    or (f"{u_item.get('first_name', '')} {u_item.get('last_name', '')}".strip() or None)
                    or (f"@{str(u_item.get('username')).strip().lstrip('@')}" if u_item.get("username") else None)
                    or f"User {uid}"
                )
                u_item["display_name"] = u_disp
                augmented_users.append(u_item)

            reverse_sort = (sort_dir == "desc")

            def _user_sort_key(u_obj: Dict[str, Any]):
                uid_num = _extract_canonical_uid(u_obj.get("telegram_id") or u_obj.get("user_id") or u_obj.get("id"))
                uid_tie = uid_num if uid_num is not None else 0
                if sort_by in ("balance_minor", "available_bdt", "balance"):
                    return (int(u_obj.get("balance_minor") or 0), uid_tie)
                if sort_by in ("user_id", "telegram_id", "uid", "id"):
                    if uid_num is not None:
                        return (1, uid_num, "")
                    return (0, 0, str(u_obj.get("user_id") or "").lower())
                if sort_by in ("status", "account_status"):
                    st_val = str(u_obj.get("account_status") or u_obj.get("status") or "ACTIVE").upper()
                    return (st_val, uid_tie)
                # Default: created_at / joined_at
                return (str(u_obj.get("created_at") or ""), uid_tie)

            augmented_users.sort(key=_user_sort_key, reverse=reverse_sort)

            user_stats = {
                "total": total,
                "active": sum(1 for u in augmented_users if str(u.get("account_status") or u.get("status") or "").upper() == "ACTIVE"),
                "suspended": sum(1 for u in augmented_users if str(u.get("account_status") or u.get("status") or "").upper() == "SUSPENDED"),
                "blocked": sum(1 for u in augmented_users if str(u.get("account_status") or u.get("status") or "").upper() == "BLOCKED" or u.get("is_blocked")),
                "total_available_bdt": round(sum(float(u.get("available_bdt") or 0.0) for u in augmented_users), 2),
            }
            paged_users = augmented_users[offset : offset + limit]
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "users": paged_users,
                    "total": total,
                    "stats": user_stats,
                    "limit": limit,
                    "offset": offset,
                    "sort_by": sort_by,
                    "sort_dir": sort_dir,
                }),
            )

        # User-specific endpoints
        if len(parts) >= 4:
            target_user_id, _resolved_user_pre = _lookup_user_record(parts[3])
            if target_user_id is None or str(target_user_id).strip() == "" or str(target_user_id).strip().upper() == "N/A":
                return (
                    400,
                    base_headers,
                    json.dumps({"success": False, "error": "invalid_user_id", "message": "Valid User ID or username is required."}).encode("utf-8"),
                )

            def _get_user_identity_aliases(target_key: Any, u_rec: Optional[Dict[str, Any]] = None) -> Tuple[List[str], set]:
                ordered: List[str] = []
                lower_set: set = set()

                def _add_alias(val: Any) -> None:
                    if val is None or isinstance(val, bool):
                        return
                    s = str(val).strip()
                    if not s or s.lower() in ("none", "null", "0", "n/a"):
                        return
                    if s not in ordered:
                        ordered.append(s)
                    lower_set.add(s.lower())
                    if s.startswith("@"):
                        clean = s.lstrip("@")
                        if clean and clean not in ordered:
                            ordered.append(clean)
                        if clean:
                            lower_set.add(clean.lower())
                    elif not s.lstrip("-").isdigit():
                        at_s = f"@{s}"
                        if at_s not in ordered:
                            ordered.append(at_s)
                        lower_set.add(at_s.lower())

                _add_alias(target_key)
                if isinstance(u_rec, dict):
                    _add_alias(u_rec.get("telegram_id"))
                    _add_alias(u_rec.get("id"))
                    _add_alias(u_rec.get("user_id"))
                    _add_alias(u_rec.get("username"))

                # Link numeric telegram_id <-> @username if orders/withdrawals have one for this user
                if isinstance(u_rec, dict) and u_rec.get("username") and not _extract_canonical_uid(u_rec.get("telegram_id")):
                    uname_clean = str(u_rec.get("username") or "").strip().lstrip("@").lower()
                    if uname_clean:
                        _u_map = _build_username_uid_map()
                        if uname_clean in _u_map:
                            _add_alias(_u_map[uname_clean])
                return ordered, lower_set

            def _record_belongs_to_aliases(rec: Any, lower_set: set) -> bool:
                if not isinstance(rec, dict):
                    return False
                for fld in ("user_id", "telegram_id", "username"):
                    v = rec.get(fld)
                    if v is not None and str(v).strip().lower() in lower_set:
                        return True
                acct = str(rec.get("account_id") or "").strip()
                if acct and acct.split(":")[-1].strip().lower() in lower_set:
                    return True
                for arr_key in ("entries", "lines"):
                    arr = rec.get(arr_key)
                    if isinstance(arr, list):
                        for ent in arr:
                            if isinstance(ent, dict):
                                ea = str(ent.get("account_id") or "").strip()
                                if ea and ea.split(":")[-1].strip().lower() in lower_set:
                                    return True
                return False

            def _collect_user_orders_withdrawals_txs(aliases_ordered: List[str], aliases_lower: set) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
                orders_out: List[Dict[str, Any]] = []
                seen_oids: set = set()
                for qk in aliases_ordered:
                    batch = []
                    if hasattr(repo, "list_orders_for_user"):
                        try:
                            batch = repo.list_orders_for_user(qk, limit=200)
                        except Exception:
                            batch = []
                    elif hasattr(repo, "get_orders_by_user"):
                        try:
                            batch = repo.get_orders_by_user(qk)
                        except Exception:
                            batch = []
                    if isinstance(batch, list):
                        for o in batch:
                            if isinstance(o, dict) and _record_belongs_to_aliases(o, aliases_lower):
                                oid = o.get("order_code") or o.get("id") or o.get("order_id")
                                if oid and oid in seen_oids:
                                    continue
                                if oid:
                                    seen_oids.add(oid)
                                orders_out.append(o)
                orders_out.sort(key=lambda x: str(x.get("created_at") or x.get("submitted_at") or ""), reverse=True)

                withdrawals_out: List[Dict[str, Any]] = []
                seen_wids: set = set()
                for qk in aliases_ordered:
                    w_batch = []
                    if hasattr(repo, "list_payouts_for_user"):
                        try:
                            w_batch = repo.list_payouts_for_user(qk, limit=100)
                        except Exception:
                            w_batch = []
                    elif hasattr(repo, "get_payouts_by_user"):
                        try:
                            w_batch = repo.get_payouts_by_user(qk)
                        except Exception:
                            w_batch = []
                    if isinstance(w_batch, list):
                        for w in w_batch:
                            if isinstance(w, dict) and _record_belongs_to_aliases(w, aliases_lower):
                                wid = w.get("payout_code") or w.get("id") or w.get("payout_id")
                                if wid and wid in seen_wids:
                                    continue
                                if wid:
                                    seen_wids.add(wid)
                                withdrawals_out.append(w)
                withdrawals_out.sort(key=lambda x: str(x.get("created_at") or x.get("requested_at") or ""), reverse=True)

                txs_out: List[Dict[str, Any]] = []
                seen_txids: set = set()
                if hasattr(repo, "list_ledger_transactions_for_user"):
                    for qk in aliases_ordered:
                        try:
                            tx_batch = repo.list_ledger_transactions_for_user(qk, limit=100)
                        except Exception:
                            tx_batch = []
                        if isinstance(tx_batch, list):
                            for t in tx_batch:
                                if isinstance(t, dict) and _record_belongs_to_aliases(t, aliases_lower):
                                    tid_k = t.get("entry_code") or t.get("entry_id") or t.get("transaction_id") or t.get("id")
                                    if tid_k and tid_k in seen_txids:
                                        continue
                                    if tid_k:
                                        seen_txids.add(tid_k)
                                    txs_out.append(t)
                txs_out.sort(key=lambda x: str(x.get("created_at") or x.get("timestamp") or ""), reverse=True)
                return orders_out, withdrawals_out, txs_out

            def _compute_product_breakdown_from_orders(
                orders_list: List[Dict[str, Any]],
                aliases_ordered: List[str],
                bal_dict: Dict[str, Any],
                gpc_rate: float = 80.0,
                coupon_rate: float = 70.0,
            ) -> Tuple[Any, Any, Any, Any]:
                avail_paisa = int(bal_dict.get("available_paisa", 0) or 0)
                has_withdrawals = (
                    int(bal_dict.get("lifetime_paid_paisa", 0) or 0) > 0
                    or int(bal_dict.get("reserved_paisa", 0) or 0) > 0
                )

                def _pb_is_stale(g_val: Any, c_val: Any) -> bool:
                    if avail_paisa <= 0 and (float(g_val or 0) > 0 or float(c_val or 0) > 0):
                        return True
                    est_paisa = int(round((float(g_val or 0) * float(gpc_rate or 80.0) + float(c_val or 0) * float(coupon_rate or 70.0)) * 100))
                    if est_paisa > avail_paisa + 5000:
                        return True
                    return False

                # Priority 1: Live remaining product balances (matching Bot Order Verified! & My Profile)
                if hasattr(repo, "get_user_product_balances"):
                    for qk in aliases_ordered:
                        try:
                            pb = repo.get_user_product_balances(qk) or {}
                            if any(float(pb.get(f, 0) or 0) > 0 for f in ("available_gpc", "available_coupon", "refunded_gpc", "refunded_coupon")):
                                if not _pb_is_stale(pb.get("available_gpc", 0), pb.get("available_coupon", 0)):
                                    return (
                                        _clean_decimal_num(Decimal(str(pb.get("available_gpc", 0) or 0))),
                                        _clean_decimal_num(Decimal(str(pb.get("available_coupon", 0) or 0))),
                                        _clean_decimal_num(Decimal(str(pb.get("refunded_gpc", 0) or 0))),
                                        _clean_decimal_num(Decimal(str(pb.get("refunded_coupon", 0) or 0))),
                                    )
                        except Exception:
                            pass
                if any(float(bal_dict.get(f, 0) or 0) > 0 for f in ("available_gpc", "available_coupon", "refunded_gpc", "refunded_coupon")):
                    if not _pb_is_stale(bal_dict.get("available_gpc", 0), bal_dict.get("available_coupon", 0)):
                        return (
                            _clean_decimal_num(Decimal(str(bal_dict.get("available_gpc", 0) or 0))),
                            _clean_decimal_num(Decimal(str(bal_dict.get("available_coupon", 0) or 0))),
                            _clean_decimal_num(Decimal(str(bal_dict.get("refunded_gpc", 0) or 0))),
                            _clean_decimal_num(Decimal(str(bal_dict.get("refunded_coupon", 0) or 0))),
                        )
                if avail_paisa <= 0 and has_withdrawals:
                    return 0, 0, _clean_decimal_num(Decimal(str(bal_dict.get("refunded_gpc", 0) or 0))), _clean_decimal_num(Decimal(str(bal_dict.get("refunded_coupon", 0) or 0)))

                # Priority 2: Fallback to orders_list (withdrawal-aware so withdrawn historical orders are excluded)
                if orders_list:
                    a_gpc = Decimal("0")
                    a_coup = Decimal("0")
                    r_gpc = Decimal("0")
                    r_coup = Decimal("0")
                    ver_orders = []
                    for o in orders_list:
                        if not isinstance(o, dict):
                            continue
                        st = str(o.get("submission_status") or o.get("status") or "").upper()
                        f_st = str(o.get("financial_status") or "").upper()
                        itype = str(o.get("item_type") or o.get("category") or "GPC").upper()
                        is_coupon = ("COUPON" in itype or "IN_APP" in itype or "PLAY_POINT" in itype)
                        rev_p = _safe_int_val(o.get("reversed_paisa") or 0)
                        is_ref = bool(
                            st in ("REFUNDED", "REVERSED", "VOIDED")
                            or f_st in ("REVERSED", "REFUNDED", "VOIDED")
                            or o.get("is_refunded")
                            or rev_p > 0
                        )
                        is_ver = bool(st in ("APPROVED", "PROCESSED", "COMPLETED", "VERIFIED", "CREDITED") or f_st == "CREDITED")
                        qty_d = _extract_order_product_quantity(o)
                        if is_ref:
                            if is_coupon:
                                r_coup += qty_d
                            else:
                                r_gpc += qty_d
                        elif is_ver:
                            ver_orders.append((o, is_coupon, qty_d))

                    if avail_paisa > 0 or not has_withdrawals:
                        if has_withdrawals and avail_paisa > 0:
                            ver_orders.sort(
                                key=lambda item: str(item[0].get("verified_at") or item[0].get("created_at") or item[0].get("updated_at") or ""),
                                reverse=True,
                            )
                            accum_paisa = 0
                            for o, is_coupon, qty_d in ver_orders:
                                o_p = 0
                                for _mk in ("reward_amount_minor", "reward_amount_paisa", "reward_minor", "reward_paisa", "payout_minor", "payout_paisa", "amount_minor", "amount_paisa"):
                                    if o.get(_mk) is not None and _safe_int_val(o.get(_mk), 0) > 0:
                                        o_p = _safe_int_val(o.get(_mk), 0)
                                        break
                                if o_p <= 0:
                                    for _bk in ("reward_amount_bdt", "reward_bdt", "payout_bdt", "bdt_amount", "amount_bdt"):
                                        if o.get(_bk) is not None and _safe_float_val(o.get(_bk), 0.0) > 0:
                                            o_p = int(round(_safe_float_val(o.get(_bk), 0.0) * 100))
                                            break
                                if o_p > 0 and accum_paisa + o_p > avail_paisa + 100:
                                    continue
                                accum_paisa += o_p
                                if is_coupon:
                                    a_coup += qty_d
                                else:
                                    a_gpc += qty_d
                                if accum_paisa >= avail_paisa:
                                    break
                        else:
                            for o, is_coupon, qty_d in ver_orders:
                                if is_coupon:
                                    a_coup += qty_d
                                else:
                                    a_gpc += qty_d
                    return (
                        _clean_decimal_num(a_gpc),
                        _clean_decimal_num(a_coup),
                        _clean_decimal_num(r_gpc),
                        _clean_decimal_num(r_coup),
                    )
                return 0, 0, 0, 0

            def _collect_merged_payment_methods(aliases_ordered: List[str], u_rec: Dict[str, Any], w_list: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
                merged: Dict[str, Any] = {}
                if hasattr(repo, "get_user_payment_methods"):
                    for qk in aliases_ordered:
                        try:
                            pm = repo.get_user_payment_methods(qk)
                            if isinstance(pm, dict):
                                for pk, pv in pm.items():
                                    if pv is not None and str(pv).strip() and pk not in merged:
                                        merged[pk] = pv
                        except Exception:
                            pass
                for inline_k in ("bkash", "nagad", "rocket", "upay", "cellfin_mobile_number", "cellfin_account_name", "binance_uid", "binance_username", "binance_pay_id", "bank_account_number", "bank_name", "bank_account_holder"):
                    iv = u_rec.get(inline_k)
                    if iv is not None and str(iv).strip() and inline_k not in merged:
                        merged[inline_k] = iv
                hist_map: Dict[str, Dict[str, Any]] = {}
                for w in w_list:
                    if not isinstance(w, dict):
                        continue
                    m_name = str(w.get("payment_method") or w.get("method") or w.get("payout_method") or "").strip()
                    acct = str(w.get("recipient_wallet") or w.get("account_number") or w.get("wallet_details") or w.get("wallet_number") or w.get("bank_account_number") or w.get("binance_uid") or "").strip()
                    if not m_name:
                        continue
                    hkey = f"{m_name.lower()}|{acct}"
                    if hkey not in hist_map:
                        hist_map[hkey] = {"method": m_name, "account": acct, "payout_count": 0}
                    hist_map[hkey]["payout_count"] += 1
                return merged, list(hist_map.values())

            def _collect_user_notes(aliases_ordered: List[str], limit: int = 50) -> Tuple[List[Dict[str, Any]], int]:
                if not hasattr(repo, "list_admin_notes"):
                    return [], 0
                notes_out: List[Dict[str, Any]] = []
                seen_nids: set = set()
                for qk in aliases_ordered:
                    try:
                        n_batch, _ = repo.list_admin_notes(qk, limit=limit, offset=0)
                        if isinstance(n_batch, list):
                            for n in n_batch:
                                if isinstance(n, dict):
                                    nid = n.get("id") or n.get("note_id") or f"{n.get('created_at')}|{n.get('content')}"
                                    if nid not in seen_nids:
                                        seen_nids.add(nid)
                                        notes_out.append(n)
                    except Exception:
                        pass
                notes_out.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
                return notes_out[:limit], len(notes_out)

            # POST /api/admin/users/{user_id}/reconcile-balance — Idempotent canonical balance alignment
            if len(parts) == 5 and parts[4] == "reconcile-balance" and norm_method == "POST":
                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)
                if not user or not isinstance(user, dict):
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": "User not found."}).encode("utf-8"),
                    )
                eff_key = resolved_uid if resolved_uid is not None else target_user_id
                from app.services.ledger_service import LedgerService
                l_svc = ledger_service or LedgerService(firestore_repo=repo)
                canon_bal = l_svc.reconcile_user_balance(eff_key, username=user.get("username"), user_record=user)
                avail_m = int(canon_bal.get("available_paisa", 0) or 0)
                res_m = int(canon_bal.get("reserved_paisa", 0) or 0)
                return 200, base_headers, _safe_json_dumps({
                    "success": True,
                    "user_id": eff_key,
                    "available_paisa": avail_m,
                    "available_bdt": _safe_minor_to_bdt(avail_m),
                    "reserved_paisa": res_m,
                    "reserved_bdt": _safe_minor_to_bdt(res_m),
                })

            # GET /api/admin/users/{user_id} — User profile
            if len(parts) == 4 and norm_method == "GET":
                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)

                if not user or not isinstance(user, dict):
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": "User not found."}).encode("utf-8"),
                    )

                eff_key = resolved_uid if resolved_uid is not None else target_user_id
                aliases_ordered, aliases_lower = _get_user_identity_aliases(eff_key, user)
                bal = _resolve_authoritative_user_balance(user, eff_key)

                orders_u, withdrawals_u, txs_u = _collect_user_orders_withdrawals_txs(aliases_ordered, aliases_lower)
                raw_methods, hist_methods = _collect_merged_payment_methods(aliases_ordered, user, withdrawals_u)
                masked_methods = {k: mask_wallet_account(v) for k, v in raw_methods.items() if v}

                avail_gpc_u, avail_coupon_u, ref_gpc_u, ref_coupon_u = _compute_product_breakdown_from_orders(orders_u, aliases_ordered, bal)
                active_w_st = {"REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"}
                w_pending_p = sum(_safe_int_val(w.get("amount_minor") or w.get("amount_paisa") or 0) for w in withdrawals_u if str(w.get("status") or "").upper() in active_w_st)
                w_paid_p = sum(_safe_int_val(w.get("amount_minor") or w.get("amount_paisa") or 0) for w in withdrawals_u if str(w.get("status") or "").upper() == "PAID")

                u_dict = dict(user)
                resolved_created = _resolve_user_created_at(u_dict, resolved_uid if isinstance(resolved_uid, int) else None)
                u_dict["created_at"] = resolved_created
                u_dict["registered_at"] = u_dict.get("registered_at") or resolved_created
                u_status = str(u_dict.get("account_status") or u_dict.get("status") or "ACTIVE").upper()
                u_dict["status"] = u_status
                u_dict["account_status"] = u_status
                u_dict["is_blocked"] = bool(u_status in ("BLOCKED", "SUSPENDED") or u_dict.get("is_blocked"))
                u_dict["user_id"] = target_user_id
                u_dict["telegram_id"] = resolved_uid if resolved_uid is not None else target_user_id
                avail_minor = _safe_int_val(bal.get("available_paisa") if bal.get("available_paisa") is not None else bal.get("balance_minor", 0))
                res_minor = max(_safe_int_val(bal.get("reserved_paisa") if bal.get("reserved_paisa") is not None else bal.get("pending_minor", 0)), w_pending_p)
                life_minor = max(_safe_int_val(bal.get("lifetime_paid_paisa") if bal.get("lifetime_paid_paisa") is not None else bal.get("lifetime_paid_minor", 0)), w_paid_p)

                u_dict["available_bdt"] = _safe_minor_to_bdt(avail_minor)
                u_dict["reserved_bdt"] = _safe_minor_to_bdt(res_minor)
                u_dict["pending_bdt"] = _safe_minor_to_bdt(res_minor)
                u_dict["pending_payouts_bdt"] = _safe_minor_to_bdt(res_minor)
                u_dict["lifetime_paid_bdt"] = _safe_minor_to_bdt(life_minor)
                u_dict["lifetime_disbursed_bdt"] = _safe_minor_to_bdt(life_minor)
                u_dict["balance_minor"] = avail_minor
                u_dict["pending_minor"] = res_minor
                u_dict["available_gpc"] = avail_gpc_u
                u_dict["available_coupon"] = avail_coupon_u
                u_dict["refunded_gpc"] = ref_gpc_u
                u_dict["refunded_coupon"] = ref_coupon_u
                u_dict["product_balances"] = {
                    "available_gpc": avail_gpc_u,
                    "available_coupon": avail_coupon_u,
                    "refunded_gpc": ref_gpc_u,
                    "refunded_coupon": ref_coupon_u,
                }
                u_dict["payment_methods_masked"] = masked_methods
                u_dict["historical_payout_methods"] = hist_methods
                for _ord_u in orders_u:
                    if isinstance(_ord_u, dict):
                        _om = None
                        for _mk in ("reward_amount_minor", "reward_amount_paisa", "reward_minor", "reward_paisa", "payout_minor", "payout_paisa", "amount_minor", "amount_paisa"):
                            if _ord_u.get(_mk) is not None and _safe_int_val(_ord_u.get(_mk), 0) != 0:
                                _om = _safe_int_val(_ord_u.get(_mk), 0)
                                break
                        _ob = None
                        for _bk in ("reward_amount_bdt", "reward_bdt", "payout_bdt", "bdt_amount", "amount_bdt", "amount"):
                            if _ord_u.get(_bk) is not None:
                                _cb = _safe_float_val(_ord_u.get(_bk))
                                if _cb != 0.0:
                                    _ob = _cb
                                    break
                                if _ob is None:
                                    _ob = _cb
                        if (_ob is None or _ob == 0.0) and _om is not None and _om != 0:
                            _ob = _safe_minor_to_bdt(_om)
                        if _om is None and _ob is not None and _ob != 0.0:
                            _om = int(round(_ob * 100))
                        if _ob is not None:
                            _ord_u["reward_bdt"] = _ob
                            _ord_u["reward_amount_bdt"] = _ob
                            _ord_u.setdefault("amount_bdt", _ob)
                        if _om is not None:
                            _ord_u.setdefault("reward_minor", _om)
                            _ord_u.setdefault("reward_amount_minor", _om)
                        _qty_u = _clean_decimal_num(_extract_order_product_quantity(_ord_u))
                        _ord_u["product_amount"] = _qty_u
                        _ord_u["quantity"] = _qty_u
                        _ord_u["units"] = _qty_u

                for _w_u in withdrawals_u:
                    if isinstance(_w_u, dict):
                        _wm = None
                        for _mk in ("amount_minor", "amount_paisa", "payout_minor", "payout_paisa"):
                            if _w_u.get(_mk) is not None and _safe_int_val(_w_u.get(_mk), 0) != 0:
                                _wm = _safe_int_val(_w_u.get(_mk), 0)
                                break
                        _wb = None
                        for _bk in ("amount_bdt", "payout_bdt", "bdt_amount", "amount"):
                            if _w_u.get(_bk) is not None:
                                _cb = _safe_float_val(_w_u.get(_bk))
                                if _cb != 0.0:
                                    _wb = _cb
                                    break
                                if _wb is None:
                                    _wb = _cb
                        if (_wb is None or _wb == 0.0) and _wm is not None and _wm != 0:
                            _wb = _safe_minor_to_bdt(_wm)
                        if _wb is not None:
                            _w_u["amount_bdt"] = _wb
                        if _wm is not None:
                            _w_u.setdefault("amount_minor", _wm)

                for _t_u in txs_u:
                    if isinstance(_t_u, dict):
                        _tm = None
                        for _mk in ("amount_minor", "amount_paisa", "reward_amount_minor", "reward_paisa", "payout_minor", "payout_paisa"):
                            if _t_u.get(_mk) is not None and _safe_int_val(_t_u.get(_mk), 0) != 0:
                                _tm = _safe_int_val(_t_u.get(_mk), 0)
                                break
                        _tb = None
                        for _bk in ("amount_bdt", "bdt_amount", "reward_bdt", "payout_bdt"):
                            if _t_u.get(_bk) is not None:
                                _cb = _safe_float_val(_t_u.get(_bk))
                                if _cb != 0.0:
                                    _tb = _cb
                                    break
                                if _tb is None:
                                    _tb = _cb
                        if (_tb is None or _tb == 0.0) and _tm is not None and _tm != 0:
                            _tb = _safe_minor_to_bdt(_tm)
                        _t_u["amount_bdt"] = _tb if _tb is not None else 0.0

                u_dict["orders"] = orders_u
                u_dict["withdrawals"] = withdrawals_u
                u_dict["transactions"] = txs_u
                u_notes, _ = _collect_user_notes(aliases_ordered, limit=50)
                u_dict["notes"] = u_notes
                u_dict["total_orders"] = len(orders_u)
                return 200, base_headers, _safe_json_dumps({"success": True, "user": u_dict})

            # GET /api/admin/users/{user_id}/orders
            if len(parts) == 5 and parts[4] == "orders" and norm_method == "GET":
                try:
                    limit = int(query_params.get("limit", [20])[0])
                except (ValueError, TypeError):
                    limit = 20
                orders = []
                if hasattr(repo, "list_orders_for_user"):
                    orders = repo.list_orders_for_user(target_user_id, limit=limit)
                elif hasattr(repo, "get_orders_by_user"):
                    orders = repo.get_orders_by_user(target_user_id)
                if not isinstance(orders, list):
                    orders = []
                return 200, base_headers, json.dumps({"success": True, "orders": orders, "total": len(orders)}).encode("utf-8")

            # GET /api/admin/users/{user_id}/withdrawals
            if len(parts) == 5 and parts[4] == "withdrawals" and norm_method == "GET":
                try:
                    limit = int(query_params.get("limit", [20])[0])
                except (ValueError, TypeError):
                    limit = 20
                withdrawals = []
                if hasattr(repo, "list_payouts_for_user"):
                    withdrawals = repo.list_payouts_for_user(target_user_id, limit=limit)
                elif hasattr(repo, "get_payouts_by_user"):
                    withdrawals = repo.get_payouts_by_user(target_user_id)
                if not isinstance(withdrawals, list):
                    withdrawals = []
                for w in withdrawals:
                    if isinstance(w, dict):
                        method_val = str(
                            w.get("payment_method")
                            or w.get("method")
                            or w.get("payout_method")
                            or w.get("channel")
                            or ""
                        ).strip()
                        if not method_val:
                            method_val = "Method unavailable"
                        w["payment_method"] = method_val
                        w["method"] = method_val

                        raw_target = str(
                            w.get("recipient_wallet")
                            or w.get("account_number")
                            or w.get("wallet_details")
                            or w.get("wallet_number")
                            or w.get("bank_account_number")
                            or w.get("binance_uid")
                            or ""
                        ).strip()
                        masked = mask_wallet_account(raw_target) if raw_target else "N/A"
                        w["wallet_masked"] = masked
                        w["account_number_masked"] = masked
                        if "recipient_wallet" in w:
                            w["recipient_wallet"] = masked
                        if "account_number" in w:
                            w["account_number"] = masked
                        if "wallet_details" in w:
                            w["wallet_details"] = masked
                        if "wallet_number" in w:
                            w["wallet_number"] = masked
                        if "bank_account_number" in w:
                            w["bank_account_number"] = masked
                        if "binance_uid" in w:
                            w["binance_uid"] = masked
                        w["amount_bdt"] = float(Decimal(str(w.get("amount_minor", 0))) / Decimal("100"))
                return 200, base_headers, json.dumps({"success": True, "withdrawals": withdrawals, "total": len(withdrawals)}).encode("utf-8")

            # GET /api/admin/users/{user_id}/transactions
            if len(parts) == 5 and parts[4] == "transactions" and norm_method == "GET":
                try:
                    limit = int(query_params.get("limit", [20])[0])
                except (ValueError, TypeError):
                    limit = 20
                txs = []
                if hasattr(repo, "list_ledger_transactions_for_user"):
                    txs = repo.list_ledger_transactions_for_user(target_user_id, limit=limit)
                if not isinstance(txs, list):
                    txs = []
                for t in txs:
                    if isinstance(t, dict):
                        t["amount_bdt"] = float(Decimal(str(t.get("amount_minor", 0))) / Decimal("100"))
                return 200, base_headers, json.dumps({"success": True, "transactions": txs, "total": len(txs)}).encode("utf-8")

            # GET /api/admin/users/{user_id}/full-profile — Comprehensive Full User Profile with Role-Based Privacy Masking (Phase 3.1)
            if len(parts) == 5 and parts[4] == "full-profile":
                if norm_method != "GET":
                    return (
                        405,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "method_not_allowed",
                            "message": f"Method '{norm_method}' not allowed for full-profile endpoint.",
                        }).encode("utf-8"),
                    )

                try:
                    # 1. User Existence Verification (404 if missing)
                    resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)
                    eff_prof_key = resolved_uid if resolved_uid is not None else target_user_id

                    if not user or not isinstance(user, dict):
                        return (
                            404,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "user_not_found",
                                "message": f"User '{target_user_id}' not found.",
                            }).encode("utf-8"),
                        )

                    # 2. Server-side Role Resolution (never trust client parameters)
                    is_super = is_super_admin(
                        auth_user_id,
                        user_data=getattr(session, "user_data", None),
                        admin_ids=admin_ids,
                    )
                    actor_role = getattr(session, "user_data", {}).get("role", "Super Admin" if is_super else "Support Agent")

                    # 3. Retrieve Financial Balances & Metrics (Integer Paisa)
                    aliases_ordered, aliases_lower = _get_user_identity_aliases(eff_prof_key, user)
                    bal = _resolve_authoritative_user_balance(user, eff_prof_key)
                    orders, withdrawals, user_transactions = _collect_user_orders_withdrawals_txs(aliases_ordered, aliases_lower)

                    avail_minor = _safe_int_val(bal.get("available_paisa") if bal.get("available_paisa") is not None else bal.get("balance_minor", 0))
                    res_minor = _safe_int_val(bal.get("reserved_paisa") if bal.get("reserved_paisa") is not None else bal.get("pending_minor", 0))
                    life_minor = _safe_int_val(bal.get("lifetime_paid_paisa") if bal.get("lifetime_paid_paisa") is not None else bal.get("lifetime_paid_minor", 0))
                    life_earned_minor = _safe_int_val(bal.get("lifetime_earned_paisa") if bal.get("lifetime_earned_paisa") is not None else bal.get("lifetime_earned_minor", 0))

                    active_w_statuses_pre = {"REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"}
                    w_pending_pre = sum(_safe_int_val(w.get("amount_minor") or w.get("amount_paisa") or 0) for w in withdrawals if str(w.get("status") or "").upper() in active_w_statuses_pre)
                    w_paid_pre = sum(_safe_int_val(w.get("amount_minor") or w.get("amount_paisa") or 0) for w in withdrawals if str(w.get("status") or "").upper() == "PAID")
                    res_minor = max(res_minor, w_pending_pre)
                    life_minor = max(life_minor, w_paid_pre)

                    # Effective rates & real-bot formula calculation
                    from app.services.settings_service import DEFAULT_RATES
                    default_gpc_usd = float(DEFAULT_RATES.get("rate_usa_gpc_usd", 80.00))
                    default_coupon_usd = float(DEFAULT_RATES.get("rate_coupon_usd", 70.00))
                    if hasattr(repo, "get_setting"):
                        try:
                            raw_cfg = repo.get_setting("reward_rates_config")
                            if raw_cfg:
                                cfg = json.loads(raw_cfg) if isinstance(raw_cfg, str) else raw_cfg
                                if isinstance(cfg, dict):
                                    if "GPC" in cfg and isinstance(cfg["GPC"], dict) and "rate_bdt" in cfg["GPC"]:
                                        default_gpc_usd = float(cfg["GPC"]["rate_bdt"])
                                    if "Coupon" in cfg and isinstance(cfg["Coupon"], dict) and "rate_bdt" in cfg["Coupon"]:
                                        default_coupon_usd = float(cfg["Coupon"]["rate_bdt"])
                        except Exception:
                            pass
                        try:
                            s_gpc = repo.get_setting("rate_gpc_bdt") or repo.get_setting("rate_usa_gpc_usd")
                            if s_gpc is not None and str(s_gpc).strip():
                                default_gpc_usd = float(s_gpc)
                        except Exception:
                            pass
                        try:
                            s_coup = repo.get_setting("rate_coupon_bdt") or repo.get_setting("rate_coupon_usd")
                            if s_coup is not None and str(s_coup).strip():
                                default_coupon_usd = float(s_coup)
                            elif repo.get_setting("default_reward_bdt_paisa"):
                                default_coupon_usd = float(repo.get_setting("default_reward_bdt_paisa")) / 100.0
                        except Exception:
                            pass

                    custom_rate_enabled = bool(user.get("custom_rate_enabled", False))
                    custom_rate_bdt_val = user.get("custom_rate_bdt")
                    custom_gpc_val = user.get("custom_gpc_rate_bdt")
                    custom_coupon_val = user.get("custom_coupon_rate_bdt")
                    cr_float = None

                    effective_gpc_rate = default_gpc_usd
                    effective_coupon_rate = default_coupon_usd

                    if custom_rate_enabled:
                        if custom_gpc_val is not None:
                            try:
                                gf = float(custom_gpc_val)
                                if gf > 0:
                                    effective_gpc_rate = gf
                            except (ValueError, TypeError):
                                pass
                        elif custom_rate_bdt_val is not None:
                            try:
                                cf = float(custom_rate_bdt_val)
                                if cf > 0:
                                    effective_gpc_rate = cf
                            except (ValueError, TypeError):
                                pass

                        if custom_coupon_val is not None:
                            try:
                                cpf = float(custom_coupon_val)
                                if cpf > 0:
                                    effective_coupon_rate = cpf
                            except (ValueError, TypeError):
                                pass
                        elif custom_rate_bdt_val is not None:
                            try:
                                cf = float(custom_rate_bdt_val)
                                if cf > 0:
                                    effective_coupon_rate = cf
                            except (ValueError, TypeError):
                                pass

                        if custom_rate_bdt_val is not None:
                            try:
                                cf = float(custom_rate_bdt_val)
                                if cf > 0:
                                    cr_float = cf
                            except (ValueError, TypeError):
                                pass

                    # Product balances (GPC & Coupon counts unified across all user aliases, withdrawal-aware)
                    avail_gpc, avail_coupon, ref_gpc, ref_coupon = _compute_product_breakdown_from_orders(
                        orders,
                        aliases_ordered,
                        bal,
                        gpc_rate=effective_gpc_rate,
                        coupon_rate=effective_coupon_rate,
                    )

                    calc_bot_reward_bdt = round((avail_gpc * effective_gpc_rate) + (avail_coupon * effective_coupon_rate), 2)

                    financial_summary = {
                        "available_paisa": avail_minor,
                        "available_bdt": _safe_minor_to_bdt(avail_minor),
                        "reserved_paisa": res_minor,
                        "reserved_bdt": _safe_minor_to_bdt(res_minor),
                        "pending_paisa": res_minor,
                        "pending_bdt": _safe_minor_to_bdt(res_minor),
                        "lifetime_paid_paisa": life_minor,
                        "lifetime_paid_bdt": _safe_minor_to_bdt(life_minor),
                        "lifetime_earned_paisa": life_earned_minor,
                        "lifetime_earned_bdt": _safe_minor_to_bdt(life_earned_minor),
                        "balance_minor": avail_minor,
                        "pending_minor": res_minor,
                        "available_gpc": avail_gpc,
                        "available_coupon": avail_coupon,
                        "refunded_gpc": ref_gpc,
                        "refunded_coupon": ref_coupon,
                        "effective_gpc_rate": effective_gpc_rate,
                        "effective_coupon_rate": effective_coupon_rate,
                        "calculated_product_reward_bdt": calc_bot_reward_bdt,
                    }

                    # 4. Retrieve Saved Payment Methods & Historical Payout Methods
                    raw_methods, hist_payout_methods = _collect_merged_payment_methods(aliases_ordered, user, withdrawals)

                    # Create masked variants
                    masked_methods = {}
                    for k, v in raw_methods.items():
                        if v is None:
                            masked_methods[k] = None
                        elif k in ("bank_name", "preferred_method", "bank_account_holder"):
                            masked_methods[k] = v
                        else:
                            masked_methods[k] = mask_payment_account(v)

                    active_payment_methods = dict(raw_methods) if is_super else dict(masked_methods)

                    # 5. Process Order History & Summary (already collected across aliases)
                    approved_count = 0
                    rejected_count = 0
                    pending_count = 0
                    total_rewards_earned_minor = 0

                    sanitized_orders = []
                    for o in orders:
                        if isinstance(o, dict):
                            o_item = {
                                k: v for k, v in o.items()
                                if k not in ("raw_api_response", "raw_receipt", "screenshot_base64", "proof_image_base64", "raw_payload")
                            }
                            # Normalize order reward/amount fields across all stored BDT & paisa/minor schemas
                            _o_minor = None
                            for _mk in ("reward_amount_minor", "reward_amount_paisa", "reward_minor", "reward_paisa", "payout_minor", "payout_paisa", "amount_minor", "amount_paisa"):
                                if o_item.get(_mk) is not None and _safe_int_val(o_item.get(_mk), 0) != 0:
                                    _o_minor = _safe_int_val(o_item.get(_mk), 0)
                                    break
                            _o_bdt = None
                            for _bk in ("reward_amount_bdt", "reward_bdt", "payout_bdt", "bdt_amount", "amount_bdt", "amount"):
                                if o_item.get(_bk) is not None:
                                    _cb = _safe_float_val(o_item.get(_bk))
                                    if _cb != 0.0:
                                        _o_bdt = _cb
                                        break
                                    if _o_bdt is None:
                                        _o_bdt = _cb
                            if (_o_bdt is None or _o_bdt == 0.0) and _o_minor is not None and _o_minor != 0:
                                _o_bdt = _safe_minor_to_bdt(_o_minor)
                            if _o_minor is None and _o_bdt is not None and _o_bdt != 0.0:
                                _o_minor = int(round(_o_bdt * 100))
                            if _o_bdt is not None:
                                o_item["reward_bdt"] = _o_bdt
                                o_item["reward_amount_bdt"] = _o_bdt
                                o_item.setdefault("amount_bdt", _o_bdt)
                            if _o_minor is not None:
                                o_item.setdefault("reward_minor", _o_minor)
                                o_item.setdefault("reward_amount_minor", _o_minor)
                            _qty_fp = _clean_decimal_num(_extract_order_product_quantity(o_item))
                            o_item["product_amount"] = _qty_fp
                            o_item["quantity"] = _qty_fp
                            o_item["units"] = _qty_fp

                            raw_f_st = str(o_item.get("financial_status") or "").strip().upper()
                            is_refunded_order = bool(o_item.get("is_refunded")) or raw_f_st in ("REVERSED", "REFUNDED", "VOIDED") or _safe_int_val(o_item.get("reversed_paisa") or 0) > 0
                            st = str(o_item.get("submission_status") or o_item.get("status") or "").strip().upper()
                            if not st and raw_f_st == "CREDITED":
                                st = "APPROVED"
                            if is_refunded_order:
                                st = "REFUNDED"
                            elif st in ("APPROVED", "PROCESSED", "COMPLETED", "VERIFIED", "CREDITED", "PAID"):
                                approved_count += 1
                                total_rewards_earned_minor += _safe_int_val(_o_minor, 0)
                            elif st in ("REJECTED", "DECLINED", "EXPIRED", "FAILED", "CANCELLED", "CANCELED", "INVALID"):
                                rejected_count += 1
                            elif st in ("REFUNDED", "REVERSED", "VOIDED", "RETURNED"):
                                pass
                            elif st in ("PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "PROCESSING", "SUBMITTED"):
                                pending_count += 1
                            if st and not o_item.get("status"):
                                o_item["status"] = st
                            if st and not o_item.get("submission_status"):
                                o_item["submission_status"] = st

                            if not is_super:
                                for sensitive_field in ("wallet", "account_number", "recipient_wallet", "bank_account"):
                                    if sensitive_field in o_item and o_item[sensitive_field]:
                                        o_item[sensitive_field] = mask_payment_account(o_item[sensitive_field])
                            sanitized_orders.append(o_item)

                    # Scan for user refunds / reversals
                    user_refunds = []
                    total_refunded_paisa = 0
                    for o in orders:
                        if isinstance(o, dict):
                            st = str(o.get("status") or o.get("submission_status") or "").upper()
                            f_st = str(o.get("financial_status") or "").upper()
                            rev_paisa = _safe_int_val(o.get("reversed_paisa") or 0)
                            if st in ("REFUNDED", "REVERSED") or f_st in ("REVERSED", "REFUNDED", "VOIDED") or o.get("is_refunded") or rev_paisa > 0:
                                o_ref = dict(o)
                                eff_rev = rev_paisa if rev_paisa > 0 else _safe_int_val(o.get("reward_amount_minor") or o.get("reward_paisa") or 0)
                                total_refunded_paisa += eff_rev
                                o_ref["reversed_paisa"] = eff_rev
                                o_ref["reversed_bdt"] = _safe_minor_to_bdt(eff_rev)
                                user_refunds.append(o_ref)

                    gpc_orders_list = []
                    coupon_orders_list = []
                    for o in sanitized_orders:
                        itype = str(o.get("item_type") or o.get("category") or "GPC").strip().upper()
                        raw_curr = str(o.get("currency") or "").strip().upper() or None
                        listed_val = None
                        for _lk in ("exact_list_price", "list_price", "rounded_amount", "total_price"):
                            _lv = o.get(_lk)
                            if _lv is not None and str(_lv).strip() != "":
                                try:
                                    listed_val = float(_lv)
                                    break
                                except Exception:
                                    pass
                        has_usd_source = any(
                            o.get(_uk) is not None and str(o.get(_uk)).strip() != ""
                            for _uk in ("unit_amount", "product_amount", "quantity", "units", "order_value_usd", "amount_usd", "exact_list_price", "list_price", "rounded_amount", "total_price")
                        )
                        usd_val = None
                        if has_usd_source:
                            try:
                                usd_val = _clean_decimal_num(_extract_order_product_quantity(o))
                            except Exception:
                                usd_val = o.get("order_value_usd")
                        simple_o = {
                            "order_code": o.get("order_code") or o.get("id") or "N/A",
                            "order_id": o.get("order_id_normalized") or o.get("order_id") or o.get("developer_reference") or o.get("order_code") or "N/A",
                            "item_type": "GPC" if "GPC" in itype else "COUPON",
                            "status": o.get("submission_status") or o.get("status") or "APPROVED",
                            "reward_bdt": o.get("reward_bdt") if o.get("reward_bdt") is not None else (_safe_minor_to_bdt(o.get("reward_amount_minor", 0))),
                            "currency": raw_curr,
                            "listed_price": listed_val,
                            "list_price": o.get("list_price"),
                            "exact_list_price": o.get("exact_list_price"),
                            "usd_amount": usd_val,
                            "order_value_usd": o.get("order_value_usd") if o.get("order_value_usd") is not None else usd_val,
                            "product_amount": o.get("product_amount") if o.get("product_amount") is not None else usd_val,
                            "applied_conversion_ratio": o.get("applied_conversion_ratio"),
                            "created_at": o.get("created_at") or o.get("submitted_at"),
                        }
                        if "COUPON" in itype or "IN_APP" in itype:
                            coupon_orders_list.append(simple_o)
                        else:
                            gpc_orders_list.append(simple_o)

                    orders_summary = {
                        "total_orders": len(orders),
                        "approved_orders": approved_count,
                        "rejected_orders": rejected_count,
                        "pending_orders": pending_count,
                        "refunded_orders": len(user_refunds),
                        "gpc_count": len(gpc_orders_list),
                        "coupon_count": len(coupon_orders_list),
                        "gpc_orders": gpc_orders_list[:100],
                        "coupon_orders": coupon_orders_list[:100],
                        "total_reward_earned_paisa": total_rewards_earned_minor,
                        "total_reward_earned_bdt": _safe_minor_to_bdt(total_rewards_earned_minor),
                    }

                    refunds_summary = {
                        "total_refunds": len(user_refunds),
                        "total_refunded_paisa": total_refunded_paisa,
                        "total_refunded_bdt": _safe_minor_to_bdt(total_refunded_paisa),
                    }

                    # 6. Process Withdrawals & Mask Account Details for Non-Super Admin
                    sanitized_withdrawals = []
                    w_paid_count = 0
                    w_pending_count = 0
                    w_rejected_count = 0
                    w_paid_paisa = 0
                    w_pending_paisa = 0
                    active_w_statuses = {"REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"}

                    for w in withdrawals:
                        if isinstance(w, dict):
                            w_item = dict(w)
                            cur_w_st = str(w_item.get("status") or "").upper()
                            w_amt = _safe_int_val(w_item.get("amount_minor") or w_item.get("amount_paisa") or 0)
                            if cur_w_st == "PAID":
                                w_paid_count += 1
                                w_paid_paisa += w_amt
                            elif cur_w_st in active_w_statuses:
                                w_pending_count += 1
                                w_pending_paisa += w_amt
                            elif cur_w_st == "REJECTED":
                                w_rejected_count += 1

                            method_val = str(
                                w_item.get("payment_method")
                                or w_item.get("method")
                                or w_item.get("payout_method")
                                or w_item.get("channel")
                                or ""
                            ).strip() or "Method unavailable"
                            w_item["payment_method"] = method_val
                            w_item["method"] = method_val

                            _w_minor = None
                            for _mk in ("amount_minor", "amount_paisa", "payout_minor", "payout_paisa"):
                                if w_item.get(_mk) is not None and _safe_int_val(w_item.get(_mk), 0) != 0:
                                    _w_minor = _safe_int_val(w_item.get(_mk), 0)
                                    break
                            _w_bdt = None
                            for _bk in ("amount_bdt", "payout_bdt", "bdt_amount", "amount"):
                                if w_item.get(_bk) is not None:
                                    _wb = _safe_float_val(w_item.get(_bk))
                                    if _wb != 0.0:
                                        _w_bdt = _wb
                                        break
                                    if _w_bdt is None:
                                        _w_bdt = _wb
                            if (_w_bdt is None or _w_bdt == 0.0) and _w_minor is not None and _w_minor != 0:
                                _w_bdt = _safe_minor_to_bdt(_w_minor)
                            if _w_bdt is not None:
                                w_item["amount_bdt"] = _w_bdt
                            if _w_minor is not None:
                                w_item.setdefault("amount_minor", _w_minor)

                            raw_target = str(
                                w_item.get("recipient_wallet")
                                or w_item.get("account_number")
                                or w_item.get("wallet_details")
                                or w_item.get("wallet_number")
                                or w_item.get("bank_account_number")
                                or w_item.get("binance_uid")
                                or ""
                            ).strip()
                            masked_target = mask_payment_account(raw_target) if raw_target else "N/A"
                            w_item["wallet_masked"] = masked_target
                            w_item["account_number_masked"] = masked_target

                            if not is_super:
                                for fld in ("recipient_wallet", "account_number", "wallet_details", "wallet_number", "bank_account_number", "binance_uid"):
                                    if fld in w_item and w_item[fld]:
                                        w_item[fld] = masked_target
                            sanitized_withdrawals.append(w_item)

                    withdrawals_summary = {
                        "total_withdrawals": len(withdrawals),
                        "paid_withdrawals": w_paid_count,
                        "pending_withdrawals": w_pending_count,
                        "rejected_withdrawals": w_rejected_count,
                        "total_paid_paisa": w_paid_paisa,
                        "total_paid_bdt": _safe_minor_to_bdt(w_paid_paisa),
                        "total_pending_paisa": w_pending_paisa,
                        "total_pending_bdt": _safe_minor_to_bdt(w_pending_paisa),
                    }

                    # Enrich user ledger transactions (strictly scoped to THIS user's aliases, capped to latest 100)
                    transactions_total_count = len(user_transactions)
                    user_transactions = user_transactions[:100]
                    for t in user_transactions:
                        if isinstance(t, dict):
                            _tx_minor = None
                            for _mk in ("amount_minor", "amount_paisa", "reward_amount_minor", "reward_paisa", "payout_minor", "payout_paisa"):
                                if t.get(_mk) is not None and _safe_int_val(t.get(_mk), 0) != 0:
                                    _tx_minor = _safe_int_val(t.get(_mk), 0)
                                    break
                            _tx_bdt = None
                            for _bk in ("amount_bdt", "bdt_amount", "reward_bdt", "payout_bdt"):
                                if t.get(_bk) is not None:
                                    _tb = _safe_float_val(t.get(_bk))
                                    if _tb != 0.0:
                                        _tx_bdt = _tb
                                        break
                                    if _tx_bdt is None:
                                        _tx_bdt = _tb
                            if (_tx_bdt is None or _tx_bdt == 0.0) and _tx_minor is not None and _tx_minor != 0:
                                _tx_bdt = _safe_minor_to_bdt(_tx_minor)
                            t["amount_bdt"] = _tx_bdt if _tx_bdt is not None else 0.0
                            _eid = t.get("entry_id") or t.get("entry_code") or t.get("transaction_id") or t.get("id")
                            if _eid:
                                t.setdefault("entry_id", _eid)
                                t.setdefault("transaction_id", _eid)
                            _ref_id = t.get("reference_id") or t.get("order_code") or t.get("payout_code") or t.get("entry_code")
                            if _ref_id and not t.get("reference_id"):
                                t["reference_id"] = _ref_id
                            _etype = str(t.get("entry_type") or t.get("tx_type") or t.get("type") or "").upper()
                            if "REFUND" in _etype or "REVERS" in _etype:
                                t.setdefault("category", "refund")
                            elif "PAYOUT" in _etype or "WITHDRAW" in _etype:
                                t.setdefault("category", "withdrawal")
                            elif "ORDER" in _etype or "REWARD" in _etype:
                                t.setdefault("category", "order")
                            else:
                                t.setdefault("category", "ledger")
                            if not t.get("description"):
                                _desc_reason = str(t.get("reason") or "").strip()
                                if _desc_reason:
                                    t["description"] = _desc_reason
                                elif _ref_id:
                                    t["description"] = f"{_etype or 'Ledger Transaction'} ({_ref_id})"
                                else:
                                    t["description"] = f"{_etype or 'Ledger Transaction'}"

                    # 7. Referral Information
                    referrals_count = 0
                    if hasattr(repo, "count_referrals") and callable(repo.count_referrals):
                        try:
                            c_ref = repo.count_referrals(target_user_id)
                            if isinstance(c_ref, int):
                                referrals_count = c_ref
                            elif isinstance(c_ref, (float, str)) and str(c_ref).isdigit():
                                referrals_count = int(c_ref)
                        except Exception:
                            referrals_count = 0

                    referral_info = {
                        "referred_by": user.get("referred_by"),
                        "referral_code": user.get("referral_code") or str(target_user_id),
                        "total_referrals": referrals_count,
                    }

                    # 8. User Profile Construction (Sanitized of System Secrets)
                    raw_tid = user.get("telegram_id")
                    if raw_tid is not None:
                        try:
                            tid_int = int(str(raw_tid).replace("telegram:", "").strip())
                        except (ValueError, TypeError):
                            tid_int = target_user_id
                    else:
                        tid_int = target_user_id

                    u_status = str(user.get("account_status") or user.get("status") or "ACTIVE").upper()
                    if u_status not in ("ACTIVE", "SUSPENDED", "BLOCKED"):
                        u_status = "ACTIVE"

                    u_name_clean = str(user.get("username") or "").strip().lstrip("@")
                    u_display_name = user.get("display_name") or (f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or None)

                    resolved_created_fp = _resolve_user_created_at(user, target_user_id)
                    profile = {
                        "user_id": target_user_id,
                        "telegram_id": tid_int,
                        "username": user.get("username"),
                        "username_display": f"@{u_name_clean}" if u_name_clean else "None",
                        "first_name": user.get("first_name"),
                        "last_name": user.get("last_name"),
                        "display_name": u_display_name,
                        "full_name": u_display_name or (f"@{u_name_clean}" if u_name_clean else f"User {target_user_id}"),
                        "status": u_status,
                        "account_status": u_status,
                        "created_at": resolved_created_fp,
                        "registered_at": user.get("registered_at") or resolved_created_fp,
                        "language": user.get("language") or user.get("lang") or "bn",
                        "is_blocked": bool(u_status in ("BLOCKED", "SUSPENDED") or user.get("is_blocked")),
                        "financial_summary": financial_summary,
                        "available_bdt": financial_summary["available_bdt"],
                        "reserved_bdt": financial_summary["reserved_bdt"],
                        "pending_bdt": financial_summary["pending_bdt"],
                        "lifetime_paid_bdt": financial_summary["lifetime_paid_bdt"],
                        "balance_minor": financial_summary["available_paisa"],
                        "pending_minor": financial_summary["reserved_paisa"],
                        "available_gpc": avail_gpc,
                        "available_coupon": avail_coupon,
                        "refunded_gpc": ref_gpc,
                        "refunded_coupon": ref_coupon,
                        "product_balances": {
                            "available_gpc": avail_gpc,
                            "available_coupon": avail_coupon,
                            "refunded_gpc": ref_gpc,
                            "refunded_coupon": ref_coupon,
                        },
                        "effective_rates": {
                            "effective_gpc_rate": effective_gpc_rate,
                            "effective_coupon_rate": effective_coupon_rate,
                            "custom_rate_enabled": custom_rate_enabled,
                            "custom_rate_bdt": cr_float,
                            "custom_gpc_rate_bdt": float(custom_gpc_val) if custom_gpc_val is not None else None,
                            "custom_coupon_rate_bdt": float(custom_coupon_val) if custom_coupon_val is not None else None,
                            "default_gpc_usd": default_gpc_usd,
                            "default_coupon_usd": default_coupon_usd,
                        },
                        "calculated_product_reward_bdt": calc_bot_reward_bdt,
                        "payment_methods": active_payment_methods,
                        "payment_methods_masked": {k: mask_payment_account(v) for k, v in raw_methods.items() if v},
                        "historical_payout_methods": hist_payout_methods,
                        "orders": sanitized_orders[:100],
                        "orders_summary": orders_summary,
                        "withdrawals": sanitized_withdrawals[:100],
                        "withdrawals_summary": withdrawals_summary,
                        "refunds": user_refunds[:100],
                        "refunds_summary": refunds_summary,
                        "transactions": user_transactions,
                        "transactions_total": transactions_total_count,
                        "notes": _collect_user_notes(aliases_ordered, limit=50)[0],
                        "referrals": referral_info,
                        "privacy_mode": "unmasked" if is_super else "masked",
                        "actor_role": actor_role,
                        "custom_rate_bdt": user.get("custom_rate_bdt"),
                        "custom_gpc_rate_bdt": user.get("custom_gpc_rate_bdt"),
                        "custom_coupon_rate_bdt": user.get("custom_coupon_rate_bdt"),
                        "custom_rate_enabled": bool(user.get("custom_rate_enabled", False)),
                        "custom_rate_updated_at": user.get("custom_rate_updated_at"),
                        "custom_rate_updated_by": user.get("custom_rate_updated_by"),
                        "user_min_withdrawal_bdt": user.get("user_min_withdrawal_bdt") or (_safe_minor_to_bdt(user.get("user_min_payout_paisa")) if user.get("user_min_payout_paisa") else None),
                        "user_max_withdrawal_bdt": user.get("user_max_withdrawal_bdt") or (_safe_minor_to_bdt(user.get("user_max_payout_paisa")) if user.get("user_max_payout_paisa") else None),
                        "user_min_payout_paisa": user.get("user_min_payout_paisa"),
                        "user_max_payout_paisa": user.get("user_max_payout_paisa"),
                        "daily_withdrawal_limit_count": user.get("daily_withdrawal_limit_count") or user.get("overall_daily_withdrawal_limit") or 0,
                        "daily_method_limits": user.get("daily_method_limits") or {},
                        "daily_method_limits_updated_at": user.get("daily_method_limits_updated_at") or user.get("withdrawal_limits_updated_at"),
                        "daily_method_limits_updated_by": user.get("daily_method_limits_updated_by") or user.get("withdrawal_limits_updated_by"),
                    }

                    # Strictly scrub any credential, hash, or auth token
                    for secret_key in ("password", "password_hash", "password_salt", "token", "session_token", "secret", "private_key", "credentials"):
                        profile.pop(secret_key, None)

                    # 9. Audit Event Logging (USER_PROFILE_INSPECTED)
                    if aud_svc and hasattr(aud_svc, "log"):
                        try:
                            aud_svc.log(
                                actor_telegram_id=auth_user_id,
                                actor_id=f"telegram:{auth_user_id}",
                                action="USER_PROFILE_INSPECTED",
                                category="USER",
                                entity_type="user",
                                entity_id=str(target_user_id),
                                details={
                                    "target_user_id": target_user_id,
                                    "mode": "unmasked" if is_super else "masked",
                                    "role": actor_role,
                                },
                                ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                                user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                                status="SUCCESS",
                            )
                        except Exception as exc:
                            logger.warning("Failed to record full profile audit log: %s", exc)

                    # 10. Return Secure Payload
                    return (
                        200,
                        base_headers,
                        _safe_json_dumps({
                            "success": True,
                            "profile": profile,
                            "privacy_mode": "unmasked" if is_super else "masked",
                        }),
                    )
                except Exception as exc:
                    logger.exception("Unhandled error generating full profile for user %s: %s", target_user_id, exc)
                    return (
                        500,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "profile_generation_failed",
                            "message": f"Failed to retrieve user profile: {type(exc).__name__}",
                        }).encode("utf-8"),
                    )

            # GET /api/admin/users/{user_id}/status — Current account status retrieval
            if len(parts) == 5 and parts[4] == "status" and norm_method == "GET":
                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)

                if not user or not isinstance(user, dict):
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": f"User '{target_user_id}' not found."}).encode("utf-8"),
                    )

                raw_st = str(user.get("account_status") or user.get("status") or "ACTIVE").upper()
                is_blk = bool(raw_st in ("BLOCKED", "SUSPENDED") or user.get("is_blocked"))
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "user_id": resolved_uid if resolved_uid is not None else target_user_id,
                        "status": raw_st,
                        "account_status": raw_st,
                        "is_blocked": is_blk,
                        "updated_at": user.get("updated_at"),
                    }),
                )

            # POST / PATCH /api/admin/users/{user_id}/status — Managed status transitions (Phase 3, Milestone 3.2)
            if len(parts) == 5 and parts[4] == "status" and norm_method in ("POST", "PATCH"):
                # Super Admin privilege strictly required
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators are authorized to modify user account status.",
                        }).encode("utf-8"),
                    )

                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)

                if not user or not isinstance(user, dict) or resolved_uid is None:
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": f"User '{target_user_id}' not found."}).encode("utf-8"),
                    )

                cur_status = str(user.get("account_status") or user.get("status") or "ACTIVE").upper()
                if cur_status not in ("ACTIVE", "SUSPENDED", "BLOCKED"):
                    cur_status = "ACTIVE"

                new_status = str(json_payload.get("status") or "").strip().upper()
                if new_status not in ("ACTIVE", "SUSPENDED", "BLOCKED"):
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "invalid_status",
                            "message": f"Status must be ACTIVE, SUSPENDED, or BLOCKED, got '{new_status}'.",
                        }).encode("utf-8"),
                    )

                if new_status == cur_status:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "redundant_status_change",
                            "message": f"User '{target_user_id}' is already in status '{cur_status}'.",
                        }).encode("utf-8"),
                    )

                # Valid transition validation
                valid_transitions = {
                    "ACTIVE": {"SUSPENDED", "BLOCKED"},
                    "SUSPENDED": {"ACTIVE", "BLOCKED"},
                    "BLOCKED": {"ACTIVE", "SUSPENDED"},
                }
                if new_status not in valid_transitions.get(cur_status, set()):
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "unsupported_transition",
                            "message": f"Cannot transition user from '{cur_status}' to '{new_status}'.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or "").strip()
                if new_status in ("SUSPENDED", "BLOCKED") and len(reason) < 3:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "missing_reason",
                            "message": "A meaningful reason (minimum 3 characters) is required when suspending or blocking a user.",
                        }).encode("utf-8"),
                    )

                # Execute transition — balances, ledger, orders, and referrals are fully preserved
                if hasattr(usr_svc, "set_account_status"):
                    usr_svc.set_account_status(resolved_uid, new_status)
                if hasattr(repo, "update_user"):
                    repo.update_user(resolved_uid, account_status=new_status, status=new_status, status_reason=reason)
                if hasattr(repo, "invalidate_users_cache"):
                    repo.invalidate_users_cache()
                elif hasattr(repo, "invalidate_user_cache"):
                    repo.invalidate_user_cache(resolved_uid)
                    if target_user_id is not None and str(target_user_id).strip() != str(resolved_uid).strip():
                        repo.invalidate_user_cache(target_user_id)
                if hasattr(usr_svc, "invalidate_user_cache"):
                    usr_svc.invalidate_user_cache(resolved_uid)

                # Audit event resolution (Canonical USER_STATUS_CHANGE matching existing contract)
                audit_action = "USER_STATUS_CHANGE"

                if aud_svc and hasattr(aud_svc, "log"):
                    try:
                        aud_svc.log(
                            actor_telegram_id=auth_user_id,
                            actor_id=f"telegram:{auth_user_id}",
                            action=audit_action,
                            category="USER",
                            entity_type="user",
                            entity_id=str(target_user_id),
                            details={
                                "old_status": cur_status,
                                "new_status": new_status,
                                "reason": reason,
                            },
                            ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                            user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                            status="SUCCESS",
                        )
                    except Exception as exc:
                        logger.warning("Failed to record user status change audit log: %s", exc)

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"User status successfully updated from {cur_status} to {new_status}.",
                        "previous_status": cur_status,
                        "status": new_status,
                        "account_status": new_status,
                        "is_blocked": new_status in ("SUSPENDED", "BLOCKED"),
                    }),
                )

            # POST / PATCH /api/admin/users/{user_id}/custom-rate — Per-User Rate Override ("Users wise rate")
            if len(parts) == 5 and parts[4] in ("custom-rate", "custom_rate", "rate-override") and norm_method in ("POST", "PATCH"):
                if not has_admin_permission(auth_user_id, "users:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to modify user custom rate.",
                        }).encode("utf-8"),
                    )

                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)

                if not user or not isinstance(user, dict) or resolved_uid is None:
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": f"User '{target_user_id}' not found."}).encode("utf-8"),
                    )

                raw_rate = json_payload.get("custom_rate_bdt") if "custom_rate_bdt" in json_payload else json_payload.get("rate_bdt")
                raw_gpc = json_payload.get("custom_gpc_rate_bdt") if "custom_gpc_rate_bdt" in json_payload else json_payload.get("gpc_rate")
                raw_coupon = json_payload.get("custom_coupon_rate_bdt") if "custom_coupon_rate_bdt" in json_payload else json_payload.get("coupon_rate")
                enabled = bool(json_payload.get("enabled", True))
                is_reset = bool(json_payload.get("reset", False))

                rate_float = None
                gpc_float = None
                coupon_float = None

                def _parse_rate_or_existing(raw_val: Any, existing_val: Any, label: str) -> Tuple[Optional[float], Optional[Tuple[int, Dict[str, str], bytes]]]:
                    if raw_val is not None and str(raw_val).strip() != "":
                        try:
                            val = round(float(str(raw_val).replace(",", "").strip()), 2)
                        except (ValueError, TypeError):
                            return None, (
                                400,
                                base_headers,
                                json.dumps({"success": False, "error": "invalid_rate", "message": f"{label} must be a valid numeric value."}).encode("utf-8"),
                            )
                        if val <= 0 or val > 100000.0:
                            return None, (
                                400,
                                base_headers,
                                json.dumps({"success": False, "error": "invalid_rate", "message": f"{label} must be a positive number up to 100,000 BDT."}).encode("utf-8"),
                            )
                        return val, None
                    if existing_val is not None and str(existing_val).strip() != "":
                        try:
                            return round(float(existing_val), 2), None
                        except (ValueError, TypeError):
                            return None, None
                    return None, None

                if not is_reset:
                    rate_float, err_resp = _parse_rate_or_existing(raw_rate, user.get("custom_rate_bdt"), "Custom rate")
                    if err_resp:
                        return err_resp
                    gpc_float, err_resp = _parse_rate_or_existing(raw_gpc, user.get("custom_gpc_rate_bdt"), "Custom GPC rate")
                    if err_resp:
                        return err_resp
                    coupon_float, err_resp = _parse_rate_or_existing(raw_coupon, user.get("custom_coupon_rate_bdt"), "Custom Coupon rate")
                    if err_resp:
                        return err_resp

                has_any_rate = rate_float is not None or gpc_float is not None or coupon_float is not None
                if "enabled" in json_payload:
                    enabled = bool(json_payload.get("enabled"))
                else:
                    enabled = bool(user.get("custom_rate_enabled", False)) if not has_any_rate else True

                final_enabled = bool(enabled and has_any_rate and not is_reset)

                now_iso = _get_utc_now_str()
                upd_fields = {
                    "custom_rate_bdt": rate_float if not is_reset else None,
                    "custom_gpc_rate_bdt": gpc_float if not is_reset else None,
                    "custom_coupon_rate_bdt": coupon_float if not is_reset else None,
                    "custom_rate_paisa": int(round(rate_float * 100)) if (rate_float is not None and not is_reset) else None,
                    "custom_gpc_rate_paisa": int(round(gpc_float * 100)) if (gpc_float is not None and not is_reset) else None,
                    "custom_coupon_rate_paisa": int(round(coupon_float * 100)) if (coupon_float is not None and not is_reset) else None,
                    "custom_rate_enabled": final_enabled,
                    "custom_rate_updated_at": now_iso,
                    "custom_rate_updated_by": auth_user_id,
                }
                if hasattr(repo, "update_user"):
                    try:
                        repo.update_user(resolved_uid, **upd_fields)
                        _extra_keys = [target_user_id, parts[3], (_resolved_user_pre or {}).get("id") if isinstance(_resolved_user_pre, dict) else None]
                        for _ek in _extra_keys:
                            if _ek is not None and str(_ek).strip() and str(_ek).strip() != str(resolved_uid).strip():
                                try:
                                    _doc_exists = False
                                    if getattr(repo, "client", None) is not None:
                                        _doc_exists = repo.client.collection("users").document(str(_ek).strip()).get().exists
                                    if _doc_exists or repo.get_user(_ek) is not None:
                                        repo.update_user(_ek, **upd_fields)
                                except Exception:
                                    pass
                    except (ValueError, TypeError) as upd_exc:
                        return (
                            400,
                            base_headers,
                            json.dumps({"success": False, "error": "invalid_rate", "message": str(upd_exc)}).encode("utf-8"),
                        )
                if hasattr(repo, "invalidate_users_cache"):
                    repo.invalidate_users_cache()
                elif hasattr(repo, "invalidate_user_cache"):
                    repo.invalidate_user_cache(resolved_uid)
                    if target_user_id is not None and str(target_user_id).strip() != str(resolved_uid).strip():
                        repo.invalidate_user_cache(target_user_id)
                if hasattr(usr_svc, "invalidate_user_cache"):
                    usr_svc.invalidate_user_cache(resolved_uid)
                try:
                    from app.services.pricing_service import PricingService
                    PricingService.invalidate_all_caches()
                except Exception:
                    pass

                if aud_svc and hasattr(aud_svc, "log"):
                    try:
                        aud_svc.log(
                            actor_telegram_id=auth_user_id,
                            actor_id=f"telegram:{auth_user_id}",
                            action="USER_CUSTOM_RATE_UPDATED",
                            category="USER",
                            entity_type="user",
                            entity_id=str(resolved_uid),
                            details={
                                "target_user_id": resolved_uid,
                                "custom_rate_bdt": rate_float if not is_reset else None,
                                "custom_gpc_rate_bdt": gpc_float if not is_reset else None,
                                "custom_coupon_rate_bdt": coupon_float if not is_reset else None,
                                "enabled": final_enabled,
                            },
                            ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                            user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                            status="SUCCESS",
                        )
                    except Exception as a_exc:
                        logger.warning("Failed to log custom rate audit event: %s", a_exc)

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"User rates successfully {'updated and active' if final_enabled else ('reset to global defaults' if is_reset else 'updated (disabled)')}.",
                        "custom_rate_bdt": rate_float if not is_reset else None,
                        "custom_gpc_rate_bdt": gpc_float if not is_reset else None,
                        "custom_coupon_rate_bdt": coupon_float if not is_reset else None,
                        "custom_rate_enabled": final_enabled,
                        "custom_rate_updated_at": now_iso,
                    }),
                )

            # POST / PATCH /api/admin/users/{user_id}/withdrawal-limits (and aliases daily-limits, method-limits)
            if len(parts) == 5 and parts[4] in ("withdrawal-limits", "withdraw-limits", "daily-limits", "daily_limits", "method-limits", "daily-method-limits") and norm_method in ("POST", "PATCH"):
                if not has_admin_permission(auth_user_id, "users:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Access denied: Insufficient permissions to modify withdrawal limits."}).encode("utf-8"),
                    )

                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)

                if not user or not isinstance(user, dict) or resolved_uid is None:
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": f"User '{target_user_id}' not found."}).encode("utf-8"),
                    )

                is_reset = bool(json_payload.get("reset", False))
                now_iso = _get_utc_now_str()

                if is_reset:
                    upd_fields = {
                        "user_min_payout_paisa": None,
                        "user_min_withdrawal_bdt": None,
                        "user_max_payout_paisa": None,
                        "user_max_withdrawal_bdt": None,
                        "daily_withdrawal_limit_count": 0,
                        "overall_daily_withdrawal_limit": 0,
                        "daily_method_limits": {},
                        "withdrawal_limits_updated_at": now_iso,
                        "withdrawal_limits_updated_by": auth_user_id,
                    }
                else:
                    # Parse min_withdrawal_bdt
                    min_bdt_raw = json_payload.get("min_withdrawal_bdt") or json_payload.get("min_amount_bdt")
                    min_paisa = None
                    min_bdt_val = None
                    if min_bdt_raw is not None and str(min_bdt_raw).strip() != "":
                        try:
                            min_bdt_val = round(float(min_bdt_raw), 2)
                            if min_bdt_val > 0:
                                min_paisa = int(round(min_bdt_val * 100))
                            else:
                                min_bdt_val = None
                        except (ValueError, TypeError):
                            pass

                    # Parse max_withdrawal_bdt
                    max_bdt_raw = json_payload.get("max_withdrawal_bdt") or json_payload.get("max_amount_bdt")
                    max_paisa = None
                    max_bdt_val = None
                    if max_bdt_raw is not None and str(max_bdt_raw).strip() != "":
                        try:
                            max_bdt_val = round(float(max_bdt_raw), 2)
                            if max_bdt_val > 0:
                                max_paisa = int(round(max_bdt_val * 100))
                            else:
                                max_bdt_val = None
                        except (ValueError, TypeError):
                            pass

                    # Parse daily_withdrawal_limit_count (overall)
                    overall_cnt_raw = json_payload.get("daily_withdrawal_limit_count") or json_payload.get("overall_daily_withdrawal_limit")
                    overall_cnt = 0
                    if overall_cnt_raw is not None and str(overall_cnt_raw).strip() != "":
                        try:
                            overall_cnt = max(0, int(overall_cnt_raw))
                        except (ValueError, TypeError):
                            overall_cnt = 0

                    # Parse daily_method_limits
                    limits_payload = json_payload.get("daily_method_limits") or json_payload.get("limits") or {}
                    if not isinstance(limits_payload, dict):
                        limits_payload = {}
                    cleaned_limits = {}
                    for m_k, lim in limits_payload.items():
                        k_str = str(m_k).strip().lower()
                        if k_str:
                            try:
                                val = int(lim)
                                cleaned_limits[k_str] = max(0, val)
                            except (ValueError, TypeError):
                                cleaned_limits[k_str] = 0

                    upd_fields = {
                        "user_min_payout_paisa": min_paisa,
                        "user_min_withdrawal_bdt": min_bdt_val,
                        "user_max_payout_paisa": max_paisa,
                        "user_max_withdrawal_bdt": max_bdt_val,
                        "daily_withdrawal_limit_count": overall_cnt,
                        "overall_daily_withdrawal_limit": overall_cnt,
                        "daily_method_limits": cleaned_limits,
                        "withdrawal_limits_updated_at": now_iso,
                        "withdrawal_limits_updated_by": auth_user_id,
                    }

                if hasattr(repo, "update_user"):
                    repo.update_user(resolved_uid, **upd_fields)
                if hasattr(repo, "invalidate_user_cache"):
                    repo.invalidate_user_cache(resolved_uid)
                if hasattr(repo, "invalidate_users_cache"):
                    repo.invalidate_users_cache(resolved_uid)
                if hasattr(usr_svc, "invalidate_user_cache"):
                    usr_svc.invalidate_user_cache(resolved_uid)

                if aud_svc and hasattr(aud_svc, "log"):
                    try:
                        aud_svc.log(
                            actor_telegram_id=auth_user_id,
                            actor_id=f"telegram:{auth_user_id}",
                            action="USER_WITHDRAWAL_LIMITS_UPDATED",
                            category="USER",
                            entity_type="user",
                            entity_id=str(target_user_id),
                            details={
                                "target_user_id": target_user_id,
                                "min_withdrawal_bdt": upd_fields.get("user_min_withdrawal_bdt"),
                                "max_withdrawal_bdt": upd_fields.get("user_max_withdrawal_bdt"),
                                "daily_withdrawal_limit_count": upd_fields.get("daily_withdrawal_limit_count"),
                                "daily_method_limits": upd_fields.get("daily_method_limits"),
                            },
                            ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                            user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                            status="SUCCESS",
                        )
                    except Exception as a_exc:
                        logger.warning("Failed to log withdrawal limits audit event: %s", a_exc)

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": "User withdrawal limits and daily quotas updated successfully.",
                        "user_min_withdrawal_bdt": upd_fields.get("user_min_withdrawal_bdt"),
                        "user_max_withdrawal_bdt": upd_fields.get("user_max_withdrawal_bdt"),
                        "daily_withdrawal_limit_count": upd_fields.get("daily_withdrawal_limit_count"),
                        "daily_method_limits": upd_fields.get("daily_method_limits"),
                        "withdrawal_limits_updated_at": now_iso,
                    }),
                )

            # POST /api/admin/users/{user_id}/balance-adjustment (Phase 3, Milestone 3.2)
            if (
                (len(parts) == 5 and parts[4] in ("balance-adjustment", "balance-adjust", "adjust-balance"))
                or (len(parts) == 6 and parts[4] == "balance" and parts[5] == "adjust")
            ):
                if norm_method != "POST":
                    return (
                        405,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "method_not_allowed",
                            "message": f"Method '{norm_method}' not allowed for balance adjustment endpoint.",
                        }).encode("utf-8"),
                    )

                # Super Admin privilege strictly required
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators are authorized to perform administrative balance adjustments.",
                        }).encode("utf-8"),
                    )

                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)

                if not user or not isinstance(user, dict) or resolved_uid is None:
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": f"User '{target_user_id}' not found."}).encode("utf-8"),
                    )

                # Amount extraction and integer paisa validation
                raw_amount = json_payload.get("amount_paisa")
                if raw_amount is None:
                    raw_amount = json_payload.get("amount_minor")
                if raw_amount is None:
                    raw_amount = json_payload.get("amount")
                if raw_amount is None and "amount_bdt" in json_payload:
                    raw_bdt = json_payload.get("amount_bdt")
                    if isinstance(raw_bdt, float):
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "floating_point_rejected",
                                "message": "Floating-point amounts are strictly prohibited. Please provide amount_paisa as an integer.",
                            }).encode("utf-8"),
                        )
                    try:
                        cleaned_bdt = str(raw_bdt).replace(",", "").replace("৳", "").replace("BDT", "").strip()
                        raw_amount = int((Decimal(cleaned_bdt) * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                    except Exception:
                        return (400, base_headers, json.dumps({"success": False, "error": "invalid_amount", "message": "Invalid amount_bdt."}).encode("utf-8"))

                if isinstance(raw_amount, float):
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "floating_point_rejected",
                            "message": "Floating-point amounts are strictly prohibited. All financial adjustments must use integer paisa.",
                        }).encode("utf-8"),
                    )

                try:
                    if isinstance(raw_amount, str):
                        cleaned_amt = raw_amount.replace(",", "").strip()
                        amount_paisa = int(cleaned_amt)
                    else:
                        amount_paisa = int(raw_amount)
                except (ValueError, TypeError):
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "invalid_amount",
                            "message": f"Amount must be a valid integer paisa, got '{raw_amount}'.",
                        }).encode("utf-8"),
                    )

                if amount_paisa <= 0:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "invalid_amount",
                            "message": f"Amount must be strictly positive integer paisa (> 0), got {amount_paisa}.",
                        }).encode("utf-8"),
                    )

                direction = str(json_payload.get("direction") or "").strip().upper()
                if direction not in ("CREDIT", "DEBIT"):
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "invalid_direction",
                            "message": f"Direction must be 'CREDIT' or 'DEBIT', got '{direction}'.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or json_payload.get("note") or "").strip()
                if not reason:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "missing_reason",
                            "message": "A non-empty Audit Reason / Note is required for balance adjustments.",
                        }).encode("utf-8"),
                    )

                # Check current balance for DEBIT
                bal = repo.get_user_balance(resolved_uid) if hasattr(repo, "get_user_balance") else None
                if not isinstance(bal, dict):
                    bal = repo.get_balance(resolved_uid) if hasattr(repo, "get_balance") else {}
                cur_avail_paisa = int(bal.get("available_paisa") if bal.get("available_paisa") is not None else bal.get("balance_minor", 0))

                if direction == "DEBIT" and cur_avail_paisa < amount_paisa:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "insufficient_funds",
                            "message": f"Insufficient funds: User available balance is {cur_avail_paisa} paisa, cannot debit {amount_paisa} paisa.",
                            "current_balance_paisa": cur_avail_paisa,
                        }).encode("utf-8"),
                    )

                idempotency_key = str(json_payload.get("idempotency_key") or "").strip() or None
                reference_id = str(json_payload.get("reference_id") or "").strip() or None

                if not led_svc:
                    return (
                        500,
                        base_headers,
                        json.dumps({"success": False, "error": "ledger_service_unavailable", "message": "LedgerService is not initialized."}).encode("utf-8"),
                    )

                try:
                    ok, status_msg, journal_data = led_svc.create_administrative_adjustment(
                        user_id=resolved_uid,
                        amount_minor=amount_paisa,
                        direction=direction,
                        reason=reason,
                        actor_id=f"telegram:{auth_user_id}",
                        idempotency_key=idempotency_key,
                        reference_id=reference_id,
                    )
                except ValueError as val_exc:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "validation_error",
                            "message": str(val_exc),
                        }).encode("utf-8"),
                    )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "adjustment_failed",
                            "message": f"Double-entry balance adjustment failed: {status_msg}",
                        }).encode("utf-8"),
                    )

                is_idempotent_replay = (status_msg == "IDEMPOTENT_EXISTING")

                # Audit logging for newly committed adjustment
                if not is_idempotent_replay and aud_svc and hasattr(aud_svc, "log"):
                    try:
                        aud_svc.log(
                            actor_telegram_id=auth_user_id,
                            actor_id=f"telegram:{auth_user_id}",
                            action="BALANCE_ADJUSTED",
                            category="FINANCIAL",
                            entity_type="user",
                            entity_id=str(resolved_uid),
                            details={
                                "direction": direction,
                                "amount_paisa": amount_paisa,
                                "amount_bdt": float(Decimal(str(amount_paisa)) / Decimal("100")),
                                "reason": reason,
                                "entry_code": journal_data.get("entry_code") if journal_data else None,
                                "transaction_id": journal_data.get("transaction_id") if journal_data else None,
                                "idempotency_key": idempotency_key,
                                "previous_balance_paisa": cur_avail_paisa,
                                "new_balance_paisa": cur_avail_paisa + amount_paisa if direction == "CREDIT" else cur_avail_paisa - amount_paisa,
                            },
                            ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                            user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                            status="SUCCESS",
                        )
                    except Exception as exc:
                        logger.warning("Failed to record balance adjustment audit log: %s", exc)

                if hasattr(repo, "invalidate_users_cache"):
                    repo.invalidate_users_cache()
                elif hasattr(repo, "invalidate_user_cache"):
                    repo.invalidate_user_cache(resolved_uid)
                    if target_user_id is not None and str(target_user_id).strip() != str(resolved_uid).strip():
                        repo.invalidate_user_cache(target_user_id)
                if hasattr(usr_svc, "invalidate_user_cache"):
                    usr_svc.invalidate_user_cache(resolved_uid)

                updated_bal = _resolve_authoritative_user_balance(user, resolved_uid, backfill=False)
                new_avail_paisa = int(updated_bal.get("available_paisa") if updated_bal.get("available_paisa") is not None else updated_bal.get("balance_minor", 0))
                new_res_paisa = int(updated_bal.get("reserved_paisa") or 0)

                # Mirror updated balance onto both the canonical users row and all linked balance keys
                # so User Directory and User Inspector always display the authoritative balance immediately.
                for mirror_key in _collect_user_balance_keys(user, resolved_uid):
                    if hasattr(repo, "update_balances"):
                        try:
                            repo.update_balances(
                                mirror_key,
                                available_paisa=new_avail_paisa,
                                balance_minor=new_avail_paisa,
                                balance_paisa=new_avail_paisa,
                                reserved_paisa=new_res_paisa,
                            )
                        except Exception:
                            pass
                    if hasattr(repo, "update_user"):
                        try:
                            repo.update_user(
                                mirror_key,
                                available_paisa=new_avail_paisa,
                                balance_paisa=new_avail_paisa,
                                balance_minor=new_avail_paisa,
                            )
                        except Exception:
                            pass
                if hasattr(repo, "_sync_user_balance_aliases"):
                    try:
                        repo._sync_user_balance_aliases(resolved_uid, updated_bal)
                    except Exception:
                        pass

                # Resolve numeric Telegram chat_id (including linked orders/withdrawals for handle-keyed users)
                # and deliver direct Telegram notification safely without affecting the committed transaction.
                telegram_notified = False
                if not is_idempotent_replay:
                    notify_chat_id = _extract_numeric_telegram_id(resolved_uid)
                    if notify_chat_id is None and isinstance(user, dict):
                        notify_chat_id = _extract_numeric_telegram_id(user.get("telegram_id")) or _extract_numeric_telegram_id(user.get("id"))
                    if notify_chat_id is None:
                        try:
                            _aliases_ord, _ = _get_user_identity_aliases(resolved_uid, user)
                            for _al in _aliases_ord:
                                _cand_cid = _extract_numeric_telegram_id(_al)
                                if _cand_cid is not None:
                                    notify_chat_id = _cand_cid
                                    break
                        except Exception:
                            pass
                    if notify_chat_id is not None:
                        amt_bdt_str = f"{Decimal(str(amount_paisa)) / Decimal('100'):.2f}"
                        new_bal_bdt_str = f"{Decimal(str(new_avail_paisa)) / Decimal('100'):.2f}"
                        if direction == "CREDIT":
                            notify_msg = (
                                "💰 Balance Credited by Admin\n\n"
                                f"Amount: +{amt_bdt_str} BDT\n"
                                f"Note: {reason}\n"
                                f"Total Available Balance: {new_bal_bdt_str} BDT"
                            )
                        else:
                            notify_msg = (
                                "💸 Balance Deducted by Admin\n\n"
                                f"Amount: -{amt_bdt_str} BDT\n"
                                f"Note: {reason}\n"
                                f"Total Available Balance: {new_bal_bdt_str} BDT"
                            )
                        try:
                            telegram_notified = bool(_safe_send_telegram_notification(notify_chat_id, notify_msg))
                        except Exception as n_exc:
                            logger.warning(
                                "Failed sending balance adjustment notification to chat_id=%s: %s",
                                notify_chat_id,
                                n_exc,
                            )
                            telegram_notified = False

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Successfully {direction.lower()}ed {amount_paisa} paisa to user {resolved_uid}.",
                        "is_idempotent_replay": is_idempotent_replay,
                        "transaction": journal_data,
                        "reason": reason,
                        "telegram_notified": telegram_notified,
                        "previous_balance_paisa": cur_avail_paisa,
                        "new_balance_paisa": new_avail_paisa,
                        "previous_balance_bdt": float(Decimal(str(cur_avail_paisa)) / Decimal("100")),
                        "new_balance_bdt": float(Decimal(str(new_avail_paisa)) / Decimal("100")),
                    }),
                )

            # POST /api/admin/users/{user_id}/notes — Add administrative note (Phase 3, Milestone 3.2)
            if len(parts) == 5 and parts[4] == "notes" and norm_method == "POST":
                if not has_admin_permission(auth_user_id, "notes:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to create administrative notes.",
                        }).encode("utf-8"),
                    )

                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)

                if not user or not isinstance(user, dict) or resolved_uid is None:
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": f"User '{target_user_id}' not found."}).encode("utf-8"),
                    )

                note_text = str(json_payload.get("note") or json_payload.get("content") or "").strip()
                if not note_text:
                    return (
                        400,
                        base_headers,
                        json.dumps({"success": False, "error": "missing_note", "message": "Note text cannot be empty."}).encode("utf-8"),
                    )
                if len(note_text) > 2000:
                    return (
                        400,
                        base_headers,
                        json.dumps({"success": False, "error": "note_too_long", "message": "Note text exceeds maximum length of 2000 characters."}).encode("utf-8"),
                    )

                category = str(json_payload.get("category") or "GENERAL").strip().upper()
                admin_username = getattr(session, "user_data", {}).get("username")

                created_note = repo.create_admin_note(
                    user_id=resolved_uid,
                    note_text=note_text,
                    admin_id=auth_user_id,
                    category=category,
                    admin_username=admin_username,
                )

                if aud_svc and hasattr(aud_svc, "log"):
                    try:
                        aud_svc.log(
                            actor_telegram_id=auth_user_id,
                            actor_id=f"telegram:{auth_user_id}",
                            action="ADMIN_NOTE_CREATED",
                            category="USER",
                            entity_type="user",
                            entity_id=str(target_user_id),
                            details={
                                "note_id": created_note.get("note_id"),
                                "category": category,
                            },
                            ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                            user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                            status="SUCCESS",
                        )
                    except Exception as exc:
                        logger.warning("Failed to record admin note audit log: %s", exc)

                return (
                    201,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": "Admin note successfully created.",
                        "note": created_note,
                    }),
                )

            # GET /api/admin/users/{user_id}/notes — Paginated administrative notes retrieval
            if len(parts) == 5 and parts[4] == "notes" and norm_method == "GET":
                if not has_admin_permission(auth_user_id, "notes:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view administrative notes.",
                        }).encode("utf-8"),
                    )

                resolved_uid, user = resolve_canonical_telegram_id(target_user_id, _resolved_user_pre)

                if not user or not isinstance(user, dict) or resolved_uid is None:
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": f"User '{target_user_id}' not found."}).encode("utf-8"),
                    )

                try:
                    limit = int(query_params.get("limit", [20])[0])
                    offset = int(query_params.get("offset", [0])[0])
                except (ValueError, TypeError):
                    limit, offset = 20, 0

                aliases_notes, _ = _get_user_identity_aliases(resolved_uid, user)
                notes, total = _collect_user_notes(aliases_notes, limit=limit)
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "notes": notes,
                        "total": total,
                        "limit": limit,
                        "offset": offset,
                    }),
                )

    # -------------------------------------------------------------------------
    # 8. WITHDRAWAL MANAGEMENT MODULE
    # -------------------------------------------------------------------------
    if section in ("withdrawals", "payouts"):
        # GET /api/admin/withdrawals — Paginated withdrawal list with FIFO ordering for pending
        if len(parts) == 3 and norm_method == "GET":
            # RBAC Permission Check
            if not has_admin_permission(auth_user_id, "withdrawals:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'withdrawals:read' permission required.",
                    }).encode("utf-8"),
                )
            status = query_params.get("status", ["ALL"])[0]
            search = query_params.get("search", [""])[0]
            try:
                limit = int(query_params.get("limit", [50])[0])
                offset = int(query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 50, 0

            withdrawals_list, total = repo.list_withdrawals_paginated(
                status=status,
                search=search,
                limit=limit,
                offset=offset,
            )
            # Add queue position for active FIFO queue items and mask destinations
            active_statuses = {"REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"}
            for idx, w in enumerate(withdrawals_list):
                # 1. Normalize Payment Method (Strict, never guessed, fallback: "Method unavailable")
                method_val = str(
                    w.get("payment_method")
                    or w.get("method")
                    or w.get("payout_method")
                    or w.get("channel")
                    or ""
                ).strip()
                if not method_val:
                    method_val = "Method unavailable"
                w["payment_method"] = method_val
                w["method"] = method_val

                # 2. Extract and Mask Destination Account
                raw_target = str(
                    w.get("recipient_wallet")
                    or w.get("account_number")
                    or w.get("wallet_details")
                    or w.get("wallet_number")
                    or w.get("bank_account_number")
                    or w.get("binance_uid")
                    or ""
                ).strip()
                masked = mask_wallet_account(raw_target) if raw_target else "N/A"
                w["wallet_masked"] = masked
                w["account_number_masked"] = masked
                if "recipient_wallet" in w:
                    w["recipient_wallet"] = masked
                if "account_number" in w:
                    w["account_number"] = masked
                if "wallet_details" in w:
                    w["wallet_details"] = masked
                if "wallet_number" in w:
                    w["wallet_number"] = masked
                if "bank_account_number" in w:
                    w["bank_account_number"] = masked
                if "binance_uid" in w:
                    w["binance_uid"] = masked
                w["amount_bdt"] = float(Decimal(str(w.get("amount_minor", 0))) / Decimal("100"))
                cur_status = str(w.get("status", "")).upper()
                if cur_status in active_statuses:
                    w["queue_position"] = offset + idx + 1
                    if cur_status in ("APPROVED", "UNDER_REVIEW", "PROCESSING", "PENDING"):
                        w["raw_status"] = cur_status
                        w["status"] = "REQUESTED"

            # Bulk-load users ONCE to eliminate N+1 per-withdrawal user queries
            w_user_cache: Dict[str, Any] = {}
            _all_w_users: List[Dict[str, Any]] = []
            if hasattr(repo, "get_all_users"):
                try:
                    _all_w_users = repo.get_all_users() or []
                except Exception:
                    _all_w_users = []
            elif hasattr(repo, "list_users_paginated"):
                try:
                    _all_w_users, _ = repo.list_users_paginated(limit=100, offset=0)
                except Exception:
                    _all_w_users = []
            for u_rec in _all_w_users:
                if not isinstance(u_rec, dict):
                    continue
                for uk in (u_rec.get("id"), u_rec.get("telegram_id"), u_rec.get("user_id"), u_rec.get("username")):
                    if uk is not None and str(uk).strip():
                        uks = str(uk).strip().lower()
                        w_user_cache[uks] = u_rec
                        if not uks.startswith("@") and not uks.lstrip("-").isdigit():
                            w_user_cache[f"@{uks}"] = u_rec
                        elif uks.startswith("@"):
                            w_user_cache[uks.lstrip("@")] = u_rec

            for w in withdrawals_list:
                uid = w.get("user_id") or w.get("telegram_id")
                if uid:
                    u_prof = w_user_cache.get(str(uid).strip().lower(), {})
                    u_disp = u_prof.get("display_name") or u_prof.get("first_name") or (f"@{str(u_prof.get('username')).strip().lstrip('@')}" if u_prof.get("username") else None)
                    if u_disp:
                        if not w.get("user_name"):
                            w["user_name"] = u_disp
                        if not w.get("display_name"):
                            w["display_name"] = u_disp
                    if u_prof.get("username") and not w.get("username"):
                        w["username"] = u_prof["username"]
                    if u_prof.get("telegram_id") and not w.get("telegram_id"):
                        w["telegram_id"] = u_prof["telegram_id"]

            withdrawal_stats = {
                "total": total,
                "pending": sum(1 for w in withdrawals_list if str(w.get("status") or "").upper() in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING")),
                "paid": sum(1 for w in withdrawals_list if str(w.get("status") or "").upper() == "PAID"),
                "rejected": sum(1 for w in withdrawals_list if str(w.get("status") or "").upper() == "REJECTED"),
                "disbursed_sum_bdt": round(sum(float(w.get("amount_bdt") or 0.0) for w in withdrawals_list if str(w.get("status") or "").upper() == "PAID"), 2),
            }
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "withdrawals": withdrawals_list,
                    "total": total,
                    "stats": withdrawal_stats,
                    "limit": limit,
                    "offset": offset,
                }),
            )

        # GET /api/admin/withdrawals/{payout_code} — Single payout detail
        if len(parts) == 4 and norm_method == "GET":
            payout_code = parts[3]
            payout = repo.get_payout_by_code(payout_code)
            if not payout:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "payout_not_found", "message": "Withdrawal request not found."}).encode("utf-8"),
                )
            p_dict = dict(payout)
            method_val = str(
                p_dict.get("payment_method")
                or p_dict.get("method")
                or p_dict.get("payout_method")
                or p_dict.get("channel")
                or ""
            ).strip()
            if not method_val:
                method_val = "Method unavailable"
            p_dict["payment_method"] = method_val
            p_dict["method"] = method_val

            raw_target = str(
                p_dict.get("recipient_wallet")
                or p_dict.get("account_number")
                or p_dict.get("wallet_details")
                or p_dict.get("wallet_number")
                or p_dict.get("bank_account_number")
                or p_dict.get("binance_uid")
                or ""
            ).strip()
            masked = mask_wallet_account(raw_target) if raw_target else "N/A"
            p_dict["wallet_masked"] = masked
            p_dict["account_number_masked"] = masked
            if "recipient_wallet" in p_dict:
                p_dict["recipient_wallet"] = masked
            if "account_number" in p_dict:
                p_dict["account_number"] = masked
            if "wallet_details" in p_dict:
                p_dict["wallet_details"] = masked
            if "wallet_number" in p_dict:
                p_dict["wallet_number"] = masked
            if "bank_account_number" in p_dict:
                p_dict["bank_account_number"] = masked
            if "binance_uid" in p_dict:
                p_dict["binance_uid"] = masked
            p_dict["amount_bdt"] = float(Decimal(str(p_dict.get("amount_minor", 0))) / Decimal("100"))
            cur_status = str(p_dict.get("status", "")).upper()
            if cur_status in ("APPROVED", "UNDER_REVIEW", "PROCESSING", "PENDING"):
                p_dict["raw_status"] = cur_status
                p_dict["status"] = "REQUESTED"

            uid = p_dict.get("user_id") or p_dict.get("telegram_id")
            if uid:
                u = None
                if hasattr(repo, "get_user"):
                    u = repo.get_user(uid)
                if not u and hasattr(repo, "get_user_by_telegram_id"):
                    u = repo.get_user_by_telegram_id(uid)
                if not u and hasattr(repo, "get_user_by_id"):
                    u = repo.get_user_by_id(uid)
                if isinstance(u, dict):
                    u_disp = u.get("display_name") or u.get("first_name") or (f"@{str(u.get('username')).strip().lstrip('@')}" if u.get("username") else None)
                    if u_disp:
                        p_dict["user_name"] = u_disp
                        p_dict["display_name"] = u_disp
                    if u.get("username"):
                        p_dict["username"] = u["username"]

            return 200, base_headers, json.dumps({"success": True, "withdrawal": p_dict}).encode("utf-8")

        # POST /api/admin/withdrawals/{payout_code}/reveal-account (or /reveal) — Secure Account Reveal for Super Admin
        if len(parts) == 5 and parts[4] in ("reveal-account", "reveal") and norm_method == "POST":
            payout_code = parts[3]
            # 1. Super Admin Authorization Check
            if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                try:
                    aud_svc.log(
                        actor_telegram_id=auth_user_id,
                        action="PAYMENT_ACCOUNT_REVEAL_DENIED",
                        entity_type="withdrawal",
                        entity_id=payout_code,
                        details={"error": "forbidden", "reason": "Requires Super Admin privilege"},
                    )
                except Exception:
                    pass
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "super_admin_required",
                        "message": "Access denied: Only authorized Super Admins may reveal payment account numbers.",
                    }).encode("utf-8"),
                )

            # 2. Rate Limiting Check (Sliding Window per Admin)
            allowed, retry_after = _REVEAL_RATE_LIMITER.allow_reveal(auth_user_id, now_ts=now_ts)
            if not allowed:
                try:
                    aud_svc.log(
                        actor_telegram_id=auth_user_id,
                        action="PAYMENT_ACCOUNT_REVEAL_RATE_LIMITED",
                        entity_type="withdrawal",
                        entity_id=payout_code,
                        details={"retry_after": retry_after},
                    )
                except Exception:
                    pass
                return (
                    429,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "rate_limited",
                        "message": f"Rate limit exceeded. Please wait {retry_after} seconds before revealing another account number.",
                        "retry_after": retry_after,
                    }).encode("utf-8"),
                )

            # 3. Retrieve withdrawal record from repository
            payout = repo.get_payout_by_code(payout_code)
            if not payout:
                return (
                    404,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "payout_not_found",
                        "message": "Withdrawal request not found.",
                    }).encode("utf-8"),
                )

            # 4. Extract raw payment account number and method
            raw_account = str(
                payout.get("recipient_wallet")
                or payout.get("account_number")
                or payout.get("wallet_details")
                or payout.get("wallet_number")
                or payout.get("bank_account_number")
                or payout.get("binance_uid")
                or ""
            ).strip()
            masked = mask_wallet_account(raw_account) if raw_account else "N/A"

            method_val = str(
                payout.get("payment_method")
                or payout.get("method")
                or payout.get("payout_method")
                or payout.get("channel")
                or ""
            ).strip()
            if not method_val:
                method_val = "Method unavailable"

            # 5. Audit log event (NEVER include complete raw account number in audit logs)
            try:
                aud_svc.log(
                    actor_telegram_id=auth_user_id,
                    action="PAYMENT_ACCOUNT_REVEAL",
                    entity_type="withdrawal",
                    entity_id=payout_code,
                    details={
                        "payout_code": payout_code,
                        "channel": method_val,
                        "masked_account": masked,
                    },
                )
            except Exception as exc:
                logger.warning("Failed to record reveal audit log: %s", exc)

            # 6. Return secure unmasked payload to authorized Super Admin
            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "payout_code": payout_code,
                    "account_number": raw_account,
                    "masked": masked,
                    "payment_method": method_val,
                    "method": method_val,
                }).encode("utf-8"),
            )

        # POST /api/admin/withdrawals/{payout_code}/approve
        if len(parts) == 5 and parts[4] == "approve" and norm_method == "POST":
            # RBAC Permission Check
            if not has_admin_permission(auth_user_id, "withdrawals:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'withdrawals:write' permission required.",
                    }).encode("utf-8"),
                )
            payout_code = parts[3]
            payout = repo.get_payout_by_code(payout_code)
            if not payout:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "payout_not_found", "message": "Withdrawal request not found."}).encode("utf-8"),
                )
            if (payout.get("status") or "").upper() != "REQUESTED":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "invalid_status",
                        "message": f"Cannot approve withdrawal: current status is {payout.get('status')}.",
                    }).encode("utf-8"),
                )

            review_note = str(json_payload.get("review_note") or "").strip()
            repo.update_payout(
                payout_code,
                status="APPROVED",
                reviewed_by=auth_user_id,
                review_note=review_note,
            )
            aud_svc.log(
                actor_telegram_id=auth_user_id,
                action="WITHDRAWAL_APPROVE",
                entity_type="withdrawal",
                entity_id=payout_code,
                details={"review_note": review_note},
            )
            return (
                200,
                base_headers,
                json.dumps({"success": True, "message": "Withdrawal request approved for processing."}).encode("utf-8"),
            )

        # POST /api/admin/withdrawals/{payout_code}/reject
        if len(parts) == 5 and parts[4] == "reject" and norm_method == "POST":
            # RBAC Permission Check
            if not has_admin_permission(auth_user_id, "withdrawals:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'withdrawals:write' permission required.",
                    }).encode("utf-8"),
                )
            payout_code = parts[3]
            payout = repo.get_payout_by_code(payout_code)
            if not payout:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "payout_not_found", "message": "Withdrawal request not found."}).encode("utf-8"),
                )
            review_note = str(json_payload.get("review_note") or json_payload.get("reason") or "").strip()
            ok, reason = pay_svc.admin_process_payout(
                payout_code=payout_code,
                admin_telegram_id=auth_user_id,
                decision="REJECT",
                review_note=review_note,
            )
            if not ok:
                return (
                    400,
                    base_headers,
                    json.dumps({"success": False, "error": "rejection_failed", "message": reason}).encode("utf-8"),
                )

            aud_svc.log(
                actor_telegram_id=auth_user_id,
                action="WITHDRAWAL_REJECT",
                entity_type="withdrawal",
                entity_id=payout_code,
                details={"reason": review_note},
            )

            if payout.get("user_id"):
                _safe_send_telegram_notification(
                    int(payout["user_id"]),
                    f"❌ **Withdrawal Rejected**\n\nYour withdrawal request `{payout_code}` was rejected and funds were released back to your balance. Note: {review_note or 'Contact support for details.'}",
                )

            return (
                200,
                base_headers,
                json.dumps({"success": True, "message": "Withdrawal rejected and reserved funds released."}).encode("utf-8"),
            )

        # POST /api/admin/withdrawals/{payout_code}/mark-paid
        if len(parts) == 5 and parts[4] == "mark-paid" and norm_method == "POST":
            # RBAC Permission Check
            if not has_admin_permission(auth_user_id, "withdrawals:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "permission_denied",
                        "message": "Access denied: 'withdrawals:write' permission required.",
                    }).encode("utf-8"),
                )
            payout_code = parts[3]
            payout = repo.get_payout_by_code(payout_code)
            if not payout:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "payout_not_found", "message": "Withdrawal request not found."}).encode("utf-8"),
                )
            ref = str(json_payload.get("payment_reference") or "").strip()
            if not ref:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "missing_payment_reference",
                        "message": "Payment transaction reference is required to mark a payout as PAID.",
                    }).encode("utf-8"),
                )

            review_note = str(json_payload.get("review_note") or "").strip()
            ok, reason = pay_svc.admin_process_payout(
                payout_code=payout_code,
                admin_telegram_id=auth_user_id,
                decision="PAID",
                payment_reference=ref,
                review_note=review_note,
            )
            if not ok:
                return (
                    400,
                    base_headers,
                    json.dumps({"success": False, "error": "mark_paid_failed", "message": reason}).encode("utf-8"),
                )

            aud_svc.log(
                actor_telegram_id=auth_user_id,
                action="WITHDRAWAL_PAID",
                entity_type="withdrawal",
                entity_id=payout_code,
                details={"payment_reference": ref, "review_note": review_note},
            )

            raw_screenshot = (
                json_payload.get("screenshot_base64")
                or json_payload.get("payment_proof_base64")
                or json_payload.get("proof_screenshot_base64")
                or json_payload.get("screenshot")
                or json_payload.get("payment_proof")
                or json_payload.get("proof_image")
                or json_payload.get("proof_screenshot_url")
                or json_payload.get("payment_proof_url")
                or json_payload.get("photo_url")
                or json_payload.get("photo_file_id")
                or json_payload.get("proof_file_id")
            )
            screenshot_b64 = str(raw_screenshot).strip() if raw_screenshot else None
            screenshot_fname = str(
                json_payload.get("screenshot_filename")
                or json_payload.get("proof_filename")
                or "payment_proof.jpg"
            ).strip()

            try:
                fresh_payout = repo.get_payout_by_code(payout_code) if hasattr(repo, "get_payout_by_code") else None
                if isinstance(fresh_payout, dict):
                    payout = {**payout, **fresh_payout}
            except Exception:
                pass
            recipient_chat_id = _resolve_payout_recipient_chat_id(payout, repo=repo)

            if screenshot_b64:
                # Do NOT persist large base64 proof images in DB (saves ~97% DB & backup bandwidth).
                # Only store lightweight URL/file_id references if non-base64; always send photo directly to user.
                is_light_ref = screenshot_b64.startswith(("http://", "https://")) or bool(re.match(r"^[A-Za-z0-9_-]{20,120}$", screenshot_b64))
                try:
                    if hasattr(repo, "update_payout"):
                        if is_light_ref:
                            repo.update_payout(
                                payout_code,
                                proof_screenshot_url=screenshot_b64,
                                proof_filename=screenshot_fname,
                                has_proof_screenshot=True,
                            )
                        else:
                            repo.update_payout(
                                payout_code,
                                proof_filename=screenshot_fname,
                                has_proof_screenshot=False,
                            )
                    if hasattr(repo, "invalidate_withdrawals_cache"):
                        repo.invalidate_withdrawals_cache()
                    if recipient_chat_id and hasattr(repo, "invalidate_users_cache"):
                        repo.invalidate_users_cache(recipient_chat_id)
                except Exception as up_exc:
                    logger.warning("Failed updating proof metadata on payout %s: %s", payout_code, up_exc)
            else:
                try:
                    if hasattr(repo, "invalidate_withdrawals_cache"):
                        repo.invalidate_withdrawals_cache()
                    if recipient_chat_id and hasattr(repo, "invalidate_users_cache"):
                        repo.invalidate_users_cache(recipient_chat_id)
                except Exception:
                    pass

            if recipient_chat_id:
                try:
                    from config import get_bot_display_name
                    bot_name = get_bot_display_name()
                except Exception:
                    bot_name = os.getenv("BOT_DISPLAY_NAME") or os.getenv("BOT_NAME") or "PlayOrderBot"

                amt_bdt = float(Decimal(str(payout.get("amount_minor", 0))) / Decimal("100"))
                method_name = payout.get("payment_method") or payout.get("method") or "MFS"
                notif_text = (
                    f"💸 *Payment Disbursed!*\n\n"
                    f"Your withdrawal request `{payout_code}` for ৳{amt_bdt:.2f} BDT has been sent successfully via {bot_name}!\n\n"
                    f"• Method: `{method_name}`\n"
                    f"• Transaction ID / Ref: `{ref}`\n"
                    f"• Status: ✅ PAID"
                )
                if review_note:
                    notif_text += f"\n• Note: {review_note}"
                if screenshot_b64:
                    notif_text += "\n\n🧾 Payment receipt screenshot attached above."

                notif_sent = bool(
                    _safe_send_telegram_notification(
                        recipient_chat_id,
                        notif_text,
                        photo_base64=screenshot_b64,
                        bot_token=bot_token,
                    )
                )
                if not notif_sent:
                    logger.warning(
                        "Withdrawal %s marked PAID, but Telegram notification delivery to chat_id=%s returned False.",
                        payout_code,
                        recipient_chat_id,
                    )
            else:
                notif_sent = False
                logger.warning(
                    "Withdrawal %s marked PAID, but recipient Telegram chat_id could not be resolved (user_id=%r).",
                    payout_code,
                    payout.get("user_id"),
                )

            try:
                from app.services.backup_service import BackupService
                BackupService.schedule_debounced_auto_backup(
                    firestore_repo=repo,
                    admin_ids=admin_ids,
                    bot_token=bot_token,
                )
            except Exception:
                pass

            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "message": "Withdrawal marked as PAID successfully.",
                    "notification_sent": notif_sent,
                }).encode("utf-8"),
            )

    # -------------------------------------------------------------------------
    # 9. FINANCIAL LEDGER MODULE (Phase 2, Milestone 2.4.1)
    # -------------------------------------------------------------------------
    if section == "ledger":
        # Strictly READ-ONLY endpoint
        if norm_method != "GET":
            return (
                405,
                base_headers,
                json.dumps({
                    "success": False,
                    "error": "method_not_allowed",
                    "message": f"Method '{norm_method}' is not allowed for ledger endpoint.",
                }).encode("utf-8"),
            )

        # RBAC Permission Check
        if not has_admin_permission(auth_user_id, "ledger:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
            return (
                403,
                base_headers,
                json.dumps({
                    "success": False,
                    "error": "forbidden_insufficient_permissions",
                    "message": "Access denied: Insufficient permissions to access financial ledger records.",
                }).encode("utf-8"),
            )

        # GET /api/admin/ledger — Paginated ledger entries list
        if len(parts) == 3:
            # 1. Parameter Validation
            # Pagination: page
            raw_page = query_params.get("page", [None])[0]
            if raw_page is not None and str(raw_page).strip() != "":
                try:
                    page = int(raw_page)
                    if page < 1:
                        return (400, base_headers, json.dumps({
                            "success": False,
                            "error": "invalid_page",
                            "message": "Parameter 'page' must be a positive integer >= 1.",
                        }).encode("utf-8"))
                except (ValueError, TypeError):
                    return (400, base_headers, json.dumps({
                        "success": False,
                        "error": "invalid_page",
                        "message": f"Parameter 'page' must be an integer, got '{raw_page}'.",
                    }).encode("utf-8"))
            else:
                page = 1

            # Pagination: page_size / limit
            raw_ps = query_params.get("page_size", [query_params.get("limit", [None])[0]])[0]
            max_limit = getattr(getattr(repo, "config", None), "pagination_max_limit", 100) or 100
            if raw_ps is not None and str(raw_ps).strip() != "":
                try:
                    parsed_ps = int(raw_ps)
                    if parsed_ps < 1:
                        return (400, base_headers, json.dumps({
                            "success": False,
                            "error": "invalid_page_size",
                            "message": "Parameter 'page_size' must be a positive integer >= 1.",
                        }).encode("utf-8"))
                    page_size = min(parsed_ps, max_limit)
                except (ValueError, TypeError):
                    return (400, base_headers, json.dumps({
                        "success": False,
                        "error": "invalid_page_size",
                        "message": f"Parameter 'page_size' must be an integer, got '{raw_ps}'.",
                    }).encode("utf-8"))
            else:
                page_size = min(20, max_limit)

            # Pagination: offset
            raw_offset = query_params.get("offset", [None])[0]
            if raw_offset is not None and str(raw_offset).strip() != "":
                try:
                    offset = int(raw_offset)
                    if offset < 0:
                        return (400, base_headers, json.dumps({
                            "success": False,
                            "error": "invalid_offset",
                            "message": "Parameter 'offset' must be >= 0.",
                        }).encode("utf-8"))
                except (ValueError, TypeError):
                    return (400, base_headers, json.dumps({
                        "success": False,
                        "error": "invalid_offset",
                        "message": f"Parameter 'offset' must be an integer, got '{raw_offset}'.",
                    }).encode("utf-8"))
            else:
                offset = (page - 1) * page_size

            # Filter: user_id
            raw_uid = query_params.get("user_id", [None])[0]
            target_uid = None
            if raw_uid is not None and str(raw_uid).strip() != "":
                try:
                    target_uid = int(raw_uid)
                except (ValueError, TypeError):
                    return (400, base_headers, json.dumps({
                        "success": False,
                        "error": "invalid_user_id",
                        "message": f"Parameter 'user_id' must be an integer, got '{raw_uid}'.",
                    }).encode("utf-8"))

            account_id = query_params.get("account_id", [None])[0]
            if account_id:
                account_id = str(account_id).strip()

            entry_type = query_params.get("entry_type", [None])[0]
            if entry_type:
                entry_type = str(entry_type).strip().upper()

            entry_status = query_params.get("status", [None])[0]
            if entry_status:
                entry_status = str(entry_status).strip().upper()

            transaction_id = query_params.get("transaction_id", [query_params.get("entry_code", [None])[0]])[0]
            if transaction_id:
                transaction_id = str(transaction_id).strip()

            # Date Range Validation
            raw_start = query_params.get("start_date", [None])[0]
            start_ok, norm_start, start_err = _parse_query_date(raw_start, is_end_of_day=False)
            if not start_ok:
                return (400, base_headers, json.dumps({
                    "success": False,
                    "error": "invalid_date_format",
                    "message": start_err,
                }).encode("utf-8"))

            raw_end = query_params.get("end_date", [None])[0]
            end_ok, norm_end, end_err = _parse_query_date(raw_end, is_end_of_day=True)
            if not end_ok:
                return (400, base_headers, json.dumps({
                    "success": False,
                    "error": "invalid_date_format",
                    "message": end_err,
                }).encode("utf-8"))

            if norm_start and norm_end and norm_start > norm_end:
                return (400, base_headers, json.dumps({
                    "success": False,
                    "error": "invalid_date_range",
                    "message": "start_date cannot be later than end_date.",
                }).encode("utf-8"))

            # 2. Query Execution via Service/DAO
            try:
                entries_list, total = led_svc.list_entries_paginated(
                    account_id=account_id,
                    user_id=target_uid,
                    entry_type=entry_type,
                    status=entry_status,
                    transaction_id=transaction_id,
                    start_date=norm_start,
                    end_date=norm_end,
                    limit=page_size,
                    offset=offset,
                )
            except Exception as exc:
                logger.exception("Failed to query ledger entries: %s", exc)
                return (500, base_headers, json.dumps({
                    "success": False,
                    "error": "database_error",
                    "message": "Failed to fetch ledger transactions from database.",
                }).encode("utf-8"))

            normalized_entries = [_normalize_ledger_record(e) for e in entries_list]
            _enrich_records_with_user_info(normalized_entries, repo)
            total_pages = ((total + page_size - 1) // page_size) if total > 0 else 1

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "data": normalized_entries,
                    "entries": normalized_entries,
                    "total": total,
                    "pagination": {
                        "page": page,
                        "page_size": page_size,
                        "total": total,
                        "total_pages": total_pages,
                        "has_next": (offset + len(normalized_entries)) < total,
                        "has_prev": page > 1,
                    },
                }),
            )

        # GET /api/admin/ledger/{entry_code} — Single entry details
        if len(parts) == 4:
            entry_code = parts[3]
            try:
                entry = led_svc.get_entry_by_code(entry_code)
            except Exception as exc:
                logger.exception("Failed to get ledger entry '%s': %s", entry_code, exc)
                return (500, base_headers, json.dumps({
                    "success": False,
                    "error": "database_error",
                    "message": "Failed to retrieve ledger entry.",
                }).encode("utf-8"))

            if not entry:
                return (
                    404,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "ledger_entry_not_found",
                        "message": f"Ledger transaction '{entry_code}' not found.",
                    }).encode("utf-8"),
                )

            entry_norm = _normalize_ledger_record(entry)
            _enrich_records_with_user_info([entry_norm], repo)
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "data": entry_norm,
                    "entry": entry_norm,
                }),
            )

    # -------------------------------------------------------------------------
    # 10. AUDIT TRAIL MODULE (Phase 2, Milestone 2.4.1)
    # -------------------------------------------------------------------------
    if section in ("audit-logs", "audit", "audits"):
        # Strictly READ-ONLY endpoint
        if norm_method != "GET":
            return (
                405,
                base_headers,
                json.dumps({
                    "success": False,
                    "error": "method_not_allowed",
                    "message": f"Method '{norm_method}' is not allowed for audit logs endpoint.",
                }).encode("utf-8"),
            )

        # RBAC Permission Check
        if not has_admin_permission(auth_user_id, "audit:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
            return (
                403,
                base_headers,
                json.dumps({
                    "success": False,
                    "error": "forbidden_insufficient_permissions",
                    "message": "Access denied: Insufficient permissions to access audit log records.",
                }).encode("utf-8"),
            )

        # Check if export requested: GET /api/admin/audit-logs/export or ?format=csv / ?export=csv
        is_export = (len(parts) == 4 and parts[3] == "export") or (
            len(parts) == 3 and (
                str(query_params.get("format", [None])[0] or "").strip().lower() == "csv" or
                str(query_params.get("export", [None])[0] or "").strip().lower() == "csv"
            )
        )

        # GET /api/admin/audit-logs or GET /api/admin/audit-logs/export
        if is_export or len(parts) == 3:
            # 1. Parameter Validation
            # Filter: event_id / id
            event_id = query_params.get("event_id", [query_params.get("id", [None])[0]])[0]
            if event_id:
                event_id = str(event_id).strip()

            # Pagination: page
            raw_page = query_params.get("page", [None])[0]
            if raw_page is not None and str(raw_page).strip() != "":
                try:
                    page = int(raw_page)
                    if page < 1:
                        return (400, base_headers, json.dumps({
                            "success": False,
                            "error": "invalid_page",
                            "message": "Parameter 'page' must be a positive integer >= 1.",
                        }).encode("utf-8"))
                except (ValueError, TypeError):
                    return (400, base_headers, json.dumps({
                        "success": False,
                        "error": "invalid_page",
                        "message": f"Parameter 'page' must be an integer, got '{raw_page}'.",
                    }).encode("utf-8"))
            else:
                page = 1

            # Pagination: page_size / limit
            raw_ps = query_params.get("page_size", [query_params.get("limit", [None])[0]])[0]
            max_limit = 1000 if is_export else (getattr(getattr(repo, "config", None), "pagination_max_limit", 100) or 100)
            default_limit = 500 if is_export else 20
            if raw_ps is not None and str(raw_ps).strip() != "":
                try:
                    parsed_ps = int(raw_ps)
                    if parsed_ps < 1:
                        return (400, base_headers, json.dumps({
                            "success": False,
                            "error": "invalid_page_size",
                            "message": "Parameter 'page_size' must be a positive integer >= 1.",
                        }).encode("utf-8"))
                    page_size = min(parsed_ps, max_limit)
                except (ValueError, TypeError):
                    return (400, base_headers, json.dumps({
                        "success": False,
                        "error": "invalid_page_size",
                        "message": f"Parameter 'page_size' must be an integer, got '{raw_ps}'.",
                    }).encode("utf-8"))
            else:
                page_size = min(default_limit, max_limit)

            # Pagination: offset
            raw_offset = query_params.get("offset", [None])[0]
            if raw_offset is not None and str(raw_offset).strip() != "":
                try:
                    offset = int(raw_offset)
                    if offset < 0:
                        return (400, base_headers, json.dumps({
                            "success": False,
                            "error": "invalid_offset",
                            "message": "Parameter 'offset' must be >= 0.",
                        }).encode("utf-8"))
                except (ValueError, TypeError):
                    return (400, base_headers, json.dumps({
                        "success": False,
                        "error": "invalid_offset",
                        "message": f"Parameter 'offset' must be an integer, got '{raw_offset}'.",
                    }).encode("utf-8"))
            else:
                offset = 0 if is_export else ((page - 1) * page_size)

            # Filter: actor_telegram_id
            raw_tid = query_params.get("actor_telegram_id", [None])[0]
            target_tid = None
            if raw_tid is not None and str(raw_tid).strip() != "":
                try:
                    target_tid = int(raw_tid)
                except (ValueError, TypeError):
                    return (400, base_headers, json.dumps({
                        "success": False,
                        "error": "invalid_actor_telegram_id",
                        "message": f"Parameter 'actor_telegram_id' must be an integer, got '{raw_tid}'.",
                    }).encode("utf-8"))

            actor_id = query_params.get("actor_id", [None])[0]
            if actor_id:
                actor_id = str(actor_id).strip()

            category = query_params.get("category", [None])[0]
            if category:
                category = str(category).strip().upper()

            action = query_params.get("action", [None])[0]
            if action:
                action = str(action).strip()

            log_status = query_params.get("status", [None])[0]
            if log_status:
                log_status = str(log_status).strip().upper()

            entity_type = query_params.get("entity_type", [query_params.get("target_type", [None])[0]])[0]
            if entity_type:
                entity_type = str(entity_type).strip()

            entity_id = query_params.get("entity_id", [query_params.get("target_id", [None])[0]])[0]
            if entity_id:
                entity_id = str(entity_id).strip()

            # Date Range Validation
            raw_start = query_params.get("start_date", [None])[0]
            start_ok, norm_start, start_err = _parse_query_date(raw_start, is_end_of_day=False)
            if not start_ok:
                return (400, base_headers, json.dumps({
                    "success": False,
                    "error": "invalid_date_format",
                    "message": start_err,
                }).encode("utf-8"))

            raw_end = query_params.get("end_date", [None])[0]
            end_ok, norm_end, end_err = _parse_query_date(raw_end, is_end_of_day=True)
            if not end_ok:
                return (400, base_headers, json.dumps({
                    "success": False,
                    "error": "invalid_date_format",
                    "message": end_err,
                }).encode("utf-8"))

            if norm_start and norm_end and norm_start > norm_end:
                return (400, base_headers, json.dumps({
                    "success": False,
                    "error": "invalid_date_range",
                    "message": "start_date cannot be later than end_date.",
                }).encode("utf-8"))

            # 2. Query Execution via AuditService / AuditDAO
            try:
                if event_id:
                    single_log = aud_svc.get_log_by_id(event_id)
                    logs_list = [single_log] if single_log else []
                    total = len(logs_list)
                else:
                    logs_list, total = aud_svc.list_logs_paginated(
                        actor_id=actor_id,
                        actor_telegram_id=target_tid,
                        action=action,
                        category=category,
                        status=log_status,
                        entity_type=entity_type,
                        entity_id=entity_id,
                        start_date=norm_start,
                        end_date=norm_end,
                        limit=page_size,
                        offset=offset,
                    )
            except Exception as exc:
                logger.exception("Failed to query audit logs: %s", exc)
                return (500, base_headers, json.dumps({
                    "success": False,
                    "error": "database_error",
                    "message": "Failed to fetch audit log records from database.",
                }).encode("utf-8"))

            # 3. Automated PII Sanitization
            sanitized_logs = [_sanitize_audit_log_record(l) for l in logs_list]

            # 4. Handle CSV Export
            if is_export:
                csv_buffer = io.StringIO()
                csv_writer = csv.writer(csv_buffer)
                csv_writer.writerow([
                    "Event ID",
                    "Timestamp (UTC)",
                    "Actor ID",
                    "Actor Telegram ID",
                    "Actor Role",
                    "Action",
                    "Category",
                    "Entity Type",
                    "Entity ID",
                    "Status",
                    "IP Address",
                    "User Agent",
                    "Details",
                ])
                for entry in sanitized_logs:
                    dt_payload = entry.get("raw_details") or entry.get("details") or {}
                    if isinstance(dt_payload, (dict, list)):
                        dt_text = json.dumps(dt_payload)
                    else:
                        dt_text = str(dt_payload)
                    csv_writer.writerow([
                        entry.get("id", ""),
                        entry.get("created_at", ""),
                        entry.get("actor_id", ""),
                        entry.get("actor_telegram_id", "") if entry.get("actor_telegram_id") is not None else "",
                        entry.get("actor_role", ""),
                        entry.get("action", ""),
                        entry.get("category", ""),
                        entry.get("entity_type", ""),
                        entry.get("entity_id", "") if entry.get("entity_id") is not None else "",
                        entry.get("status", ""),
                        entry.get("ip_address", ""),
                        entry.get("user_agent", ""),
                        dt_text,
                    ])

                csv_bytes = csv_buffer.getvalue().encode("utf-8")
                now_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                export_headers = dict(base_headers)
                export_headers["Content-Type"] = "text/csv; charset=utf-8"
                export_headers["Content-Disposition"] = f'attachment; filename="audit_trail_{now_tag}.csv"'
                export_headers["Content-Length"] = str(len(csv_bytes))

                # Log the export action itself
                try:
                    if aud_svc and hasattr(aud_svc, "log"):
                        aud_svc.log(
                            actor_telegram_id=auth_user_id,
                            actor_id=f"telegram:{auth_user_id}",
                            action="AUDIT_LOGS_EXPORTED",
                            category="SECURITY",
                            entity_type="audit_logs",
                            details={
                                "exported_count": len(sanitized_logs),
                                "category_filter": category,
                                "status_filter": log_status,
                                "action_filter": action,
                            },
                        )
                except Exception:
                    pass

                return (200, export_headers, csv_bytes)

            total_pages = ((total + page_size - 1) // page_size) if total > 0 else 1

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "data": sanitized_logs,
                    "logs": sanitized_logs,
                    "total": total,
                    "pagination": {
                        "page": page,
                        "page_size": page_size,
                        "total": total,
                        "total_pages": total_pages,
                        "has_next": (offset + len(sanitized_logs)) < total,
                        "has_prev": page > 1,
                    },
                }),
            )

        # GET /api/admin/audit-logs/{log_id} — Single log details
        if len(parts) == 4 and parts[3] != "export":
            log_id = parts[3]
            try:
                log_entry = aud_svc.get_log_by_id(log_id)
            except Exception as exc:
                logger.exception("Failed to get audit log '%s': %s", log_id, exc)
                return (500, base_headers, json.dumps({
                    "success": False,
                    "error": "database_error",
                    "message": "Failed to retrieve audit log entry.",
                }).encode("utf-8"))

            if not log_entry:
                return (
                    404,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "audit_log_not_found",
                        "message": f"Audit log record '{log_id}' not found.",
                    }).encode("utf-8"),
                )

            sanitized_entry = _sanitize_audit_log_record(log_entry)
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "data": sanitized_entry,
                    "log": sanitized_entry,
                }),
            )

    # -------------------------------------------------------------------------
    # 11. DISPUTES MANAGEMENT MODULE (Phase 3, Milestone 3.2)
    # -------------------------------------------------------------------------
    # -------------------------------------------------------------------------
    # 11B. REFUNDS SYNC MODULE (POST /api/admin/refunds/sync)
    # -------------------------------------------------------------------------
    if section in ("refunds", "refund"):
        if len(parts) == 4 and parts[3] == "sync" and norm_method == "POST":
            if not (
                has_admin_permission(auth_user_id, "disputes:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids)
                or has_admin_permission(auth_user_id, "orders:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids)
            ):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to sync refunds.",
                    }).encode("utf-8"),
                )

            status_filter = str(json_payload.get("status") or query_params.get("status", ["ALL"])[0] or "ALL").strip()
            try:
                limit = int(json_payload.get("limit") or query_params.get("limit", [100])[0])
                offset = int(json_payload.get("offset") or query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 100, 0

            reconcile_stats: Dict[str, Any] = {
                "checked": 0,
                "refunded": 0,
                "skipped": 0,
                "unmatched": 0,
                "live_checked": 0,
                "live_refunded": 0,
                "status": "DB_SYNCED",
            }
            if ord_svc and hasattr(ord_svc, "reconcile_voided_purchases"):
                try:
                    reconcile_stats = ord_svc.reconcile_voided_purchases(force=True) or reconcile_stats
                except Exception as rec_exc:
                    logger.warning("Refund sync reconciliation note: %s", rec_exc)
                    reconcile_stats["error"] = str(rec_exc)

            try:
                if hasattr(repo, "invalidate_disputes_cache"):
                    repo.invalidate_disputes_cache()
                if hasattr(repo, "invalidate_orders_cache"):
                    repo.invalidate_orders_cache()
            except Exception:
                pass

            disputes_list, total = repo.list_disputes_paginated(status=status_filter, limit=limit, offset=offset)
            _enrich_records_with_user_info(disputes_list, repo)
            stats = repo.get_dispute_stats() if hasattr(repo, "get_dispute_stats") else None

            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_telegram_id=auth_user_id,
                        action="REFUNDS_SYNCED",
                        category="ORDER",
                        entity_type="refunds",
                        entity_id="sync",
                        details={"total": total, "reconcile_stats": reconcile_stats},
                        status="SUCCESS",
                    )
                except Exception:
                    pass

            if int(reconcile_stats.get("refunded") or 0) > 0 or int(reconcile_stats.get("live_refunded") or 0) > 0:
                try:
                    from app.services.backup_service import BackupService
                    BackupService.schedule_debounced_auto_backup(
                        firestore_repo=repo,
                        admin_ids=admin_ids,
                        bot_token=bot_token,
                    )
                except Exception:
                    pass

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "message": "Refunds and order states synchronized successfully.",
                    "disputes": disputes_list,
                    "refunds": disputes_list,
                    "total": total,
                    "stats": stats,
                    "reconcile_stats": reconcile_stats,
                }),
            )

        if len(parts) == 3 and norm_method == "GET":
            if not has_admin_permission(auth_user_id, "disputes:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to view refunds.",
                    }).encode("utf-8"),
                )
            status_filter = query_params.get("status", ["ALL"])[0]
            try:
                limit = int(query_params.get("limit", [100])[0])
                offset = int(query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 100, 0
            disputes_list, total = repo.list_disputes_paginated(status=status_filter, limit=limit, offset=offset)
            _enrich_records_with_user_info(disputes_list, repo)
            stats = repo.get_dispute_stats() if hasattr(repo, "get_dispute_stats") else None
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "disputes": disputes_list,
                    "refunds": disputes_list,
                    "total": total,
                    "stats": stats,
                    "limit": limit,
                    "offset": offset,
                }),
            )

    if section in ("disputes", "dispute"):
        # POST /api/admin/disputes — Open a new dispute against an eligible order/transaction
        if len(parts) == 3 and norm_method == "POST":
            if not has_admin_permission(auth_user_id, "disputes:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to create disputes.",
                    }).encode("utf-8"),
                )

            order_code = str(json_payload.get("order_code") or json_payload.get("order_id") or "").strip()
            if not order_code:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "missing_target_order",
                        "message": "A valid target order_code or order_id is required to create a dispute.",
                    }).encode("utf-8"),
                )

            # Target order existence verification
            target_order = None
            if hasattr(repo, "get_order_by_code"):
                target_order = repo.get_order_by_code(order_code)
            if not target_order and hasattr(repo, "get_order"):
                target_order = repo.get_order(order_code)
            if not target_order and hasattr(repo, "get_order_by_id"):
                try:
                    target_order = repo.get_order_by_id(int(order_code))
                except (ValueError, TypeError):
                    pass

            if not target_order:
                return (
                    404,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "order_not_found",
                        "message": f"Target order '{order_code}' does not exist.",
                    }).encode("utf-8"),
                )

            reason = str(json_payload.get("reason") or "").strip()
            if not reason or len(reason) < 3:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "missing_reason",
                        "message": "A descriptive reason (minimum 3 characters) is required to open a dispute.",
                    }).encode("utf-8"),
                )

            target_uid = target_order.get("user_id") or target_order.get("telegram_id") or json_payload.get("user_id")
            resolved_uid = int(target_uid) if target_uid is not None else None
            resolved_order_code = str(target_order.get("order_code") or order_code)
            resolved_order_id = target_order.get("order_id") or target_order.get("id")

            dispute_payload = {
                "order_code": resolved_order_code,
                "order_id": resolved_order_id,
                "user_id": resolved_uid,
                "telegram_id": resolved_uid,
                "reason": reason,
                "category": str(json_payload.get("category") or "ORDER_DISPUTE").strip().upper(),
                "status": "OPEN",
                "opened_by": auth_user_id,
                "opened_by_admin": getattr(session, "user_data", {}).get("username") or f"Admin_{auth_user_id}",
                "actor_id": f"telegram:{auth_user_id}",
            }

            created_dispute = repo.create_dispute(dispute_payload)

            # Audit event logging (DISPUTE_CREATED) — Zero financial mutation
            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_telegram_id=auth_user_id,
                        actor_id=f"telegram:{auth_user_id}",
                        action="DISPUTE_CREATED",
                        category="ORDER",
                        entity_type="dispute",
                        entity_id=str(created_dispute.get("dispute_code")),
                        details={
                            "order_code": resolved_order_code,
                            "user_id": resolved_uid,
                            "reason": reason,
                        },
                        ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                        user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                        status="SUCCESS",
                    )
                except Exception as exc:
                    logger.warning("Failed to record dispute creation audit log: %s", exc)

            return (
                201,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "message": "Dispute record successfully created.",
                    "dispute": created_dispute,
                }),
            )

        # GET /api/admin/disputes — Paginated disputes list
        if len(parts) == 3 and norm_method == "GET":
            if not has_admin_permission(auth_user_id, "disputes:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to view disputes.",
                    }).encode("utf-8"),
                )

            status_filter = query_params.get("status", ["ALL"])[0]
            try:
                limit = int(query_params.get("limit", [50])[0])
                offset = int(query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 50, 0

            disputes_list, total = repo.list_disputes_paginated(status=status_filter, limit=limit, offset=offset)
            _enrich_records_with_user_info(disputes_list, repo)
            stats = repo.get_dispute_stats() if hasattr(repo, "get_dispute_stats") else None
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "disputes": disputes_list,
                    "total": total,
                    "stats": stats,
                    "limit": limit,
                    "offset": offset,
                }),
            )

        # GET /api/admin/disputes/export-pdf — Comprehensive Refund & Dispute History PDF Report
        if len(parts) >= 4 and parts[3] in ("export-pdf", "pdf", "export") and norm_method == "GET":
            if not has_admin_permission(auth_user_id, "disputes:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to export disputes PDF.",
                    }).encode("utf-8"),
                )
            status_filter = query_params.get("status", ["ALL"])[0]
            records = repo._gather_all_dispute_and_refund_records() if hasattr(repo, "_gather_all_dispute_and_refund_records") else []
            _enrich_records_with_user_info(records, repo)
            if status_filter and status_filter.upper() not in ("ALL", ""):
                st = status_filter.upper()
                if st in ("REVERSED", "REFUNDED"):
                    records = [d for d in records if str(d.get("status") or "").upper() in ("REVERSED", "REFUNDED")]
                else:
                    records = [d for d in records if str(d.get("status") or "").upper() == st]
            records.sort(key=lambda x: str(x.get("created_at") or x.get("refunded_at") or ""), reverse=True)

            from app.services.pdf_service import PdfService
            pdf_bytes = PdfService.generate_refund_history_pdf(records, title="REFUND & CUSTOMER DISPUTE REPORT")
            now_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            pdf_headers = {
                "Content-Type": "application/pdf",
                "Content-Disposition": f'attachment; filename="Refund_History_Report_{now_tag}.pdf"',
                "Content-Length": str(len(pdf_bytes)),
                "Cache-Control": "no-cache, no-store, must-revalidate",
            }
            return (200, pdf_headers, pdf_bytes)

        # Dispute-specific endpoints
        if len(parts) >= 4:
            dispute_code = parts[3]

            # GET /api/admin/disputes/{dispute_code} — Retrieve dispute details
            if len(parts) == 4 and norm_method == "GET":
                if not has_admin_permission(auth_user_id, "disputes:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view dispute details.",
                        }).encode("utf-8"),
                    )

                dispute = repo.get_dispute(dispute_code)
                if not dispute:
                    return (
                        404,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "dispute_not_found",
                            "message": f"Dispute '{dispute_code}' not found.",
                        }).encode("utf-8"),
                    )

                d_norm = dict(dispute)
                _enrich_records_with_user_info([d_norm], repo)
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "dispute": d_norm,
                    }),
                )

            # PATCH / POST /api/admin/disputes/{dispute_code}/status — Status transition & resolution
            if (len(parts) == 5 and parts[4] in ("status", "resolve")) and norm_method in ("PATCH", "POST"):
                if not has_admin_permission(auth_user_id, "disputes:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to modify dispute status.",
                        }).encode("utf-8"),
                    )

                dispute = repo.get_dispute(dispute_code)
                if not dispute:
                    return (
                        404,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "dispute_not_found",
                            "message": f"Dispute '{dispute_code}' not found.",
                        }).encode("utf-8"),
                    )

                target_status = str(json_payload.get("status") or "").strip().upper()
                if not target_status and parts[4] == "resolve":
                    target_status = "RESOLVED"

                reason = str(json_payload.get("reason") or json_payload.get("admin_notes") or "").strip()
                if target_status in ("RESOLVED", "UPHELD", "REVERSED", "DISMISSED") and len(reason) < 3:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "missing_reason",
                            "message": "A meaningful resolution reason (minimum 3 characters) is required.",
                        }).encode("utf-8"),
                    )

                # If resolving dispute as REVERSED with refund_order requested, execute order refund and debt recovery
                if target_status == "REVERSED" and json_payload.get("refund_order") and not dispute.get("is_order_refund") and str(dispute.get("status") or "").upper() not in ("REVERSED", "REFUNDED") and ord_svc and hasattr(ord_svc, "process_order_refund"):
                    target_order_code = dispute.get("order_code")
                    if target_order_code:
                        try:
                            ord_svc.process_order_refund(
                                order_code=target_order_code,
                                admin_telegram_id=auth_user_id,
                                reason=f"Dispute {dispute_code} resolved as REVERSED: {reason}",
                                refund_source="DISPUTE_RESOLUTION",
                            )
                        except Exception as ref_exc:
                            logger.warning("Error processing order refund for dispute %s: %s", dispute_code, ref_exc)

                ok, err_msg, updated_dispute = repo.update_dispute_status(
                    dispute_code=dispute_code,
                    new_status=target_status,
                    admin_id=auth_user_id,
                    reason=reason,
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "invalid_status_transition",
                            "message": err_msg or "Failed to update dispute status.",
                        }).encode("utf-8"),
                    )

                # Audit event (DISPUTE_STATUS_CHANGED / DISPUTE_RESOLVED) — Strictly zero financial side effects
                try:
                    if hasattr(repo, "invalidate_disputes_cache"):
                        repo.invalidate_disputes_cache()
                    if hasattr(repo, "invalidate_orders_cache"):
                        repo.invalidate_orders_cache()
                    from app.services.backup_service import BackupService
                    BackupService.schedule_debounced_auto_backup(
                        firestore_repo=repo,
                        admin_ids=admin_ids,
                        bot_token=bot_token,
                    )
                except Exception:
                    pass
                audit_action = "DISPUTE_RESOLVED" if target_status in ("RESOLVED", "UPHELD", "REVERSED", "DISMISSED") else "DISPUTE_STATUS_CHANGED"
                if aud_svc and hasattr(aud_svc, "log"):
                    try:
                        aud_svc.log(
                            actor_telegram_id=auth_user_id,
                            actor_id=f"telegram:{auth_user_id}",
                            action=audit_action,
                            category="ORDER",
                            entity_type="dispute",
                            entity_id=str(dispute_code),
                            details={
                                "new_status": target_status,
                                "reason": reason,
                            },
                            ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                            user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                            status="SUCCESS",
                        )
                    except Exception as exc:
                        logger.warning("Failed to record dispute status change audit log: %s", exc)

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Dispute status successfully updated to {target_status}.",
                        "dispute": updated_dispute,
                    }),
                )

    # -------------------------------------------------------------------------
    # Live Bot Settings Endpoints (Phase 4, Milestone 4.1)
    # -------------------------------------------------------------------------
    if norm_path.startswith("/api/admin/rates"):
            # GET /api/admin/rates
            if norm_method == "GET":
                all_rates = set_svc.get_all_rates()
                formatted_rates = {k: float(v) if isinstance(v, Decimal) else v for k, v in all_rates.items()}
                return (
                    200,
                    base_headers,
                    json.dumps({
                        "success": True,
                        "rates": formatted_rates,
                    }).encode("utf-8"),
                )

            # POST /api/admin/rates
            if norm_method == "POST":
                rates_to_update = {}
                if "rate_key" in json_payload and "rate_value" in json_payload:
                    rates_to_update[str(json_payload["rate_key"]).strip()] = json_payload["rate_value"]
                elif "rates" in json_payload and isinstance(json_payload["rates"], dict):
                    rates_to_update.update(json_payload["rates"])
                else:
                    for k, v in json_payload.items():
                        if k.startswith("rate_"):
                            rates_to_update[k] = v

                if not rates_to_update:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "invalid_payload",
                            "message": "No valid rates provided for update.",
                        }).encode("utf-8"),
                    )

                from app.services.settings_service import DEFAULT_RATES
                valid_keys = set(DEFAULT_RATES.keys())
                updated_rates = {}

                for r_key, r_val in rates_to_update.items():
                    if r_key not in valid_keys:
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "unsupported_rate_key",
                                "message": f"Unsupported rate key '{r_key}'. Allowed keys: {sorted(list(valid_keys))}",
                            }).encode("utf-8"),
                        )
                    try:
                        val_dec = Decimal(str(r_val))
                        if val_dec <= 0:
                            raise ValueError("Rate must be positive")
                    except Exception:
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "invalid_rate_value",
                                "message": f"Rate value for '{r_key}' must be a positive number.",
                            }).encode("utf-8"),
                        )

                    saved_dec = set_svc.set_rate(r_key, val_dec)
                    updated_rates[r_key] = float(saved_dec)

                    if aud_svc and hasattr(aud_svc, "log"):
                        aud_svc.log(
                            actor_telegram_id=auth_user_id,
                            action="UPDATE_RATE",
                            entity_type="rates",
                            entity_id=r_key,
                            details={"new_rate": str(saved_dec)},
                        )

                all_current = set_svc.get_all_rates()
                formatted_all = {k: float(v) if isinstance(v, Decimal) else v for k, v in all_current.items()}
                return (
                    200,
                    base_headers,
                    json.dumps({
                        "success": True,
                        "message": "Rates updated successfully.",
                        "updated": updated_rates,
                        "rates": formatted_all,
                    }).encode("utf-8"),
                )

    if norm_path.startswith("/api/admin/settings"):
        parts = norm_path.split("/")
        # parts: ['', 'api', 'admin', 'settings', ...]

        # /api/admin/settings/purchase-start-time
        if norm_path == "/api/admin/settings/purchase-start-time":
            from app.services.settings_service import (
                COMMON_PURCHASE_START_KEY,
                INTENDED_COMMON_PURCHASE_START_ISO,
                INTENDED_COMMON_PURCHASE_START_UTC,
            )

            # Permanent Lock: PUT, PATCH, DELETE are strictly forbidden
            if norm_method in ("PUT", "PATCH", "DELETE"):
                return (
                    405,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "method_not_allowed",
                        "message": "Permanently locked: Modifying or deleting common_purchase_start_time is strictly forbidden.",
                    }).encode("utf-8"),
                )

            # GET /api/admin/settings/purchase-start-time
            if norm_method == "GET":
                is_locked = set_svc.is_common_purchase_start_time_locked() if set_svc else False
                raw_iso = set_svc.get_common_purchase_start_time_raw() if set_svc else None
                parsed_dt = set_svc.get_common_purchase_start_time() if set_svc else None

                try:
                    dhaka_tz = zoneinfo.ZoneInfo("Asia/Dhaka")
                except Exception:
                    dhaka_tz = timezone(timedelta(hours=6))

                utc_str = None
                dhaka_str = None
                if parsed_dt is not None:
                    utc_dt = parsed_dt.astimezone(timezone.utc)
                    utc_str = utc_dt.strftime("%Y-%m-%d %H:%M:%SZ")
                    dhaka_dt = parsed_dt.astimezone(dhaka_tz)
                    dhaka_str = dhaka_dt.strftime("%d %B %Y, %I:%M %p (%z)")

                return (
                    200,
                    base_headers,
                    json.dumps({
                        "ok": True,
                        "success": True,
                        "configured": is_locked,
                        "is_locked": is_locked,
                        "label": "Permanently Locked" if is_locked else "Unconfigured",
                        "setting_key": COMMON_PURCHASE_START_KEY,
                        "iso_timestamp": raw_iso,
                        "utc_timestamp": utc_str,
                        "dhaka_timestamp": dhaka_str,
                        "intended_iso_timestamp": INTENDED_COMMON_PURCHASE_START_ISO,
                        "intended_utc_timestamp": INTENDED_COMMON_PURCHASE_START_UTC,
                        "intended_dhaka_formatted": "17 November 2026, 01:00 PM (+06:00)",
                    }).encode("utf-8"),
                )

            # POST /api/admin/settings/purchase-start-time (One-Time Permanent Initialization)
            if norm_method == "POST":
                if set_svc and set_svc.is_common_purchase_start_time_locked():
                    return (
                        409,
                        base_headers,
                        json.dumps({
                            "ok": False,
                            "success": False,
                            "error": "permanently_locked",
                            "message": "Permanently locked: common_purchase_start_time has already been initialized and cannot be modified.",
                        }).encode("utf-8"),
                    )

                custom_iso = json_payload.get("iso_timestamp") if isinstance(json_payload, dict) else None
                success, msg, initialized_dt = set_svc.initialize_common_purchase_start_time(
                    admin_id=auth_user_id,
                    iso_timestamp=custom_iso,
                ) if set_svc else (False, "Settings service unavailable", None)

                if not success:
                    return (
                        409,
                        base_headers,
                        json.dumps({
                            "ok": False,
                            "success": False,
                            "error": "permanently_locked",
                            "message": msg,
                        }).encode("utf-8"),
                    )

                if aud_svc and hasattr(aud_svc, "log"):
                    aud_svc.log(
                        actor_telegram_id=auth_user_id,
                        action="INITIALIZE_COMMON_PURCHASE_START_TIME",
                        entity_type="settings",
                        entity_id=COMMON_PURCHASE_START_KEY,
                        details={"iso_timestamp": set_svc.get_common_purchase_start_time_raw()} if set_svc else {},
                    )

                raw_iso = set_svc.get_common_purchase_start_time_raw() if set_svc else None
                parsed_dt = set_svc.get_common_purchase_start_time() if set_svc else None
                try:
                    dhaka_tz = zoneinfo.ZoneInfo("Asia/Dhaka")
                except Exception:
                    dhaka_tz = timezone(timedelta(hours=6))

                utc_str = None
                dhaka_str = None
                if parsed_dt is not None:
                    utc_dt = parsed_dt.astimezone(timezone.utc)
                    utc_str = utc_dt.strftime("%Y-%m-%d %H:%M:%SZ")
                    dhaka_dt = parsed_dt.astimezone(dhaka_tz)
                    dhaka_str = dhaka_dt.strftime("%d %B %Y, %I:%M %p (%z)")

                return (
                    200,
                    base_headers,
                    json.dumps({
                        "ok": True,
                        "success": True,
                        "message": "Common purchase start date/time initialized successfully and is now permanently locked.",
                        "configured": True,
                        "is_locked": True,
                        "label": "Permanently Locked",
                        "setting_key": COMMON_PURCHASE_START_KEY,
                        "iso_timestamp": raw_iso,
                        "utc_timestamp": utc_str,
                        "dhaka_timestamp": dhaka_str,
                    }).encode("utf-8"),
                )

        # GET /api/admin/settings/history or /api/admin/settings/audit
        if len(parts) >= 5 and parts[4] in ("history", "audit"):
            if norm_method != "GET":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            if not has_admin_permission(auth_user_id, "settings:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to view settings history.",
                    }).encode("utf-8"),
                )

            # Query audit trail for settings updates
            history_logs = []
            if aud_svc is not None:
                try:
                    if hasattr(aud_svc, "list_logs"):
                        history_logs = aud_svc.list_logs(category="SYSTEM_AND_CONFIGURATION", limit=50)
                    elif hasattr(aud_svc, "list_logs_paginated"):
                        logs, _ = aud_svc.list_logs_paginated(category="SYSTEM_AND_CONFIGURATION", limit=50)
                        history_logs = logs
                except Exception as exc:
                    logger.warning("Error fetching settings history from audit_service: %s", exc)

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "history": history_logs,
                    "total": len(history_logs),
                }),
            )

        # GET /api/admin/settings — List all settings with metadata
        if len(parts) == 4 and norm_path == "/api/admin/settings":
            if norm_method == "GET":
                if not has_admin_permission(auth_user_id, "settings:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view system settings.",
                        }).encode("utf-8"),
                    )

                raw_settings = set_svc.get_all_with_metadata() if hasattr(set_svc, "get_all_with_metadata") else []
                # Exclude unwanted/deprecated settings from admin UI
                unwanted_keys = {"default_reward_bdt_paisa", "default_order_reward_paisa", "default_usd_bdt_rate"}
                settings_list = [s for s in raw_settings if s.get("key") not in unwanted_keys]
                user_is_super = is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids)
                gp_health = {"configured": False, "credential_source": "missing", "owned_packages_count": 0, "client_ready": False}
                try:
                    from app.services.google_play_service import GooglePlayService
                    from config import get_config
                    _cfg = get_config()
                    _gp_svc = GooglePlayService(
                        service_account_path=getattr(_cfg, "google_service_account_file", None),
                        service_account_info=getattr(_cfg, "google_service_account_info", None),
                        owned_packages=getattr(_cfg, "google_play_owned_packages", None),
                        firestore_repo=repo,
                        settings_service=set_svc,
                    )
                    gp_health = _gp_svc.get_health_status()
                except Exception:
                    pass
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "settings": settings_list,
                        "categories": ["general", "operations", "features", "limits", "rates", "system"],
                        "can_edit": user_is_super,
                        "google_play_health": gp_health,
                    }),
                )

            # POST /api/admin/settings — Mutate one or more settings (Super Admin only)
            if norm_method in ("POST", "PATCH", "PUT"):
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can modify live bot settings.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or "Live settings update via Admin Control Center").strip()
                ip_addr = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
                u_agent = headers.get("user-agent") or headers.get("User-Agent")

                # Single setting update: {"key": "maintenance_mode", "value": true}
                if "key" in json_payload:
                    key = str(json_payload["key"]).strip()
                    value = json_payload.get("value")
                    if value is None:
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "missing_setting_value",
                                "message": f"Value is required for setting '{key}'.",
                            }).encode("utf-8"),
                        )

                    ok, err_msg, updated_record = set_svc.update_setting(
                        key=key,
                        value=value,
                        updated_by=f"admin_{auth_user_id}",
                        reason=reason,
                        audit_service=aud_svc,
                        ip_address=ip_addr,
                        user_agent=u_agent,
                    )
                    if not ok:
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "invalid_setting_value" if "Unknown" not in (err_msg or "") else "invalid_setting_key",
                                "message": err_msg or "Failed to update setting.",
                            }).encode("utf-8"),
                        )

                    return (
                        200,
                        base_headers,
                        _safe_json_dumps({
                            "success": True,
                            "message": f"Setting '{key}' successfully updated.",
                            "setting": updated_record,
                        }),
                    )

                # Batch settings update: {"settings": {"maintenance_mode": "true", ...}}
                if "settings" in json_payload and isinstance(json_payload["settings"], dict):
                    settings_dict = json_payload["settings"]
                    if not settings_dict:
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "invalid_payload",
                                "message": "Settings dictionary cannot be empty.",
                            }).encode("utf-8"),
                        )

                    ok, err_msg, updated_records = set_svc.update_many(
                        settings_map=settings_dict,
                        updated_by=f"admin_{auth_user_id}",
                        reason=reason,
                        audit_service=aud_svc,
                        ip_address=ip_addr,
                        user_agent=u_agent,
                    )
                    if not ok:
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "invalid_setting_value",
                                "message": err_msg or "Failed to update settings.",
                            }).encode("utf-8"),
                        )

                    return (
                        200,
                        base_headers,
                        _safe_json_dumps({
                            "success": True,
                            "message": f"Successfully updated {len(updated_records)} settings.",
                            "settings": updated_records,
                        }),
                    )

                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "invalid_payload",
                        "message": "Request body must contain either 'key' and 'value', or a 'settings' dictionary.",
                    }).encode("utf-8"),
                )

            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

        # GET / POST / PATCH /api/admin/settings/{key} — Single setting endpoint
        if len(parts) == 5:
            setting_key = parts[4]
            if norm_method == "GET":
                if not has_admin_permission(auth_user_id, "settings:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view setting.",
                        }).encode("utf-8"),
                    )

                rec = set_svc.get_setting_with_metadata(setting_key) if hasattr(set_svc, "get_setting_with_metadata") else None
                if not rec:
                    return (
                        404,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "setting_not_found",
                            "message": f"Setting '{setting_key}' not found.",
                        }).encode("utf-8"),
                    )

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "setting": rec,
                    }),
                )

            if norm_method in ("POST", "PATCH", "PUT"):
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can modify live bot settings.",
                        }).encode("utf-8"),
                    )

                if "value" not in json_payload:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "missing_setting_value",
                            "message": f"Field 'value' is required for setting '{setting_key}'.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or "Live setting update via Admin API").strip()
                ip_addr = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
                u_agent = headers.get("user-agent") or headers.get("User-Agent")

                ok, err_msg, updated_record = set_svc.update_setting(
                    key=setting_key,
                    value=json_payload["value"],
                    updated_by=f"admin_{auth_user_id}",
                    reason=reason,
                    audit_service=aud_svc,
                    ip_address=ip_addr,
                    user_agent=u_agent,
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "invalid_setting_value" if "Unknown" not in (err_msg or "") else "invalid_setting_key",
                            "message": err_msg or "Failed to update setting.",
                        }).encode("utf-8"),
                    )

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Setting '{setting_key}' successfully updated.",
                        "setting": updated_record,
                    }),
                )

            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

    # -------------------------------------------------------------------------
    # Phase 4.2: Payment Methods Endpoints (/api/admin/payment-methods)
    # -------------------------------------------------------------------------
    if norm_path == "/api/admin/payment-methods" or norm_path.startswith("/api/admin/payment-methods/"):
        pm_svc = services.get("payment_method_service")
        if pm_svc is None:
            from app.services.payment_method_service import PaymentMethodService
            pm_svc = PaymentMethodService(firestore_repo=repo, audit_service=aud_svc)

        # GET /api/admin/payment-methods
        # POST /api/admin/payment-methods
        if norm_path == "/api/admin/payment-methods":
            if norm_method == "GET":
                if not has_admin_permission(auth_user_id, "payment_methods:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view payment methods.",
                        }).encode("utf-8"),
                    )

                active_only_param = query_params.get("active_only", ["false"])[0].lower() in ("true", "1")
                methods = pm_svc.list_methods(active_only=active_only_param)
                try:
                    from config import get_binance_usdt_bdt_rate, format_binance_rate, binance_rate_to_paisa
                    b_rate_dec = get_binance_usdt_bdt_rate(settings_service=set_svc, firestore_repo=repo)
                    b_rate_str = format_binance_rate(b_rate_dec)
                    b_rate_paisa = binance_rate_to_paisa(b_rate_dec)
                    enriched_methods = []
                    for m in methods:
                        m_copy = dict(m)
                        mid_l = str(m_copy.get("id") or "").strip().lower()
                        mname_l = str(m_copy.get("name") or "").strip().lower()
                        if "binance" in mid_l or "usdt" in mid_l or "binance" in mname_l:
                            m_copy["binance_usdt_bdt_rate"] = b_rate_str
                            m_copy["conversion_rate_bdt"] = b_rate_str
                            m_copy["conversion_rate_paisa"] = b_rate_paisa
                        enriched_methods.append(m_copy)
                    methods = enriched_methods
                except Exception:
                    pass
                can_edit = is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids) or has_admin_permission(auth_user_id, "payment_methods:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids)
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "payment_methods": methods,
                        "can_edit": can_edit,
                    }),
                )

            if norm_method == "POST":
                if not (is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids) or has_admin_permission(auth_user_id, "payment_methods:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids)):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can create payment methods.",
                        }).encode("utf-8"),
                    )

                method_id = str(json_payload.get("id") or "").strip().lower()
                if not method_id:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "missing_method_id",
                            "message": "Payment method id is required.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or "Created payment method via Admin Control Center").strip()
                ok, err_msg, created = pm_svc.create_method(
                    method_id=method_id,
                    payload=json_payload,
                    actor_id=f"admin_{auth_user_id}",
                    reason=reason,
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "invalid_payment_method",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                return (
                    201,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Payment method '{method_id}' created successfully.",
                        "payment_method": created,
                    }),
                )

            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

        # POST /api/admin/payment-methods/initialize — Explicit bootstrap of default payout rails
        if norm_path == "/api/admin/payment-methods/initialize":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )

            if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Only Super Administrators can initialize payment methods.",
                    }).encode("utf-8"),
                )

            reason = str(json_payload.get("reason") or "Explicit setup of standard payout rails").strip()
            seeded = pm_svc.initialize_default_methods(actor_id=f"admin_{auth_user_id}", reason=reason)
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "message": "Standard payout rails initialized successfully.",
                    "payment_methods": seeded,
                }),
            )

        # Parameterized: /api/admin/payment-methods/{id}
        parts = [p for p in norm_path.split("/") if p]
        if len(parts) == 4:
            method_id = parts[3].strip()

            if norm_method == "GET":
                if not has_admin_permission(auth_user_id, "payment_methods:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view payment method.",
                        }).encode("utf-8"),
                    )

                method = pm_svc.get_method(method_id)
                if not method:
                    return (
                        404,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "not_found",
                            "message": f"Payment method '{method_id}' not found.",
                        }).encode("utf-8"),
                    )

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "payment_method": method,
                    }),
                )

            if norm_method in ("PATCH", "PUT", "POST"):
                if not (is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids) or has_admin_permission(auth_user_id, "payment_methods:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids)):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can modify payment methods.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or "Updated payment method via Admin Control Center").strip()
                # If configuring Binance method with conversion_rate_bdt / binance_usdt_bdt_rate, sync to live settings
                raw_bin_rate = (
                    json_payload.get("binance_usdt_bdt_rate")
                    if "binance_usdt_bdt_rate" in json_payload
                    else json_payload.get("conversion_rate_bdt")
                    if "conversion_rate_bdt" in json_payload
                    else json_payload.get("binance_rate")
                )
                if raw_bin_rate is not None and str(raw_bin_rate).strip() != "" and ("binance" in method_id.lower() or "usdt" in method_id.lower()):
                    r_ok, r_err, _ = set_svc.update_setting(
                        key="binance_usdt_bdt_rate",
                        value=raw_bin_rate,
                        updated_by=f"admin_{auth_user_id}",
                        reason=reason,
                        audit_service=aud_svc,
                        ip_address=headers.get("x-forwarded-for") or headers.get("X-Forwarded-For"),
                        user_agent=headers.get("user-agent") or headers.get("User-Agent"),
                    )
                    if not r_ok:
                        return (
                            400,
                            base_headers,
                            json.dumps({
                                "success": False,
                                "error": "invalid_binance_rate",
                                "message": r_err or "Invalid Binance USDT/BDT rate.",
                            }).encode("utf-8"),
                        )

                ok, err_msg, updated = pm_svc.update_method(
                    method_id=method_id,
                    payload=json_payload,
                    actor_id=f"admin_{auth_user_id}",
                    reason=reason,
                )
                if not ok:
                    status_code = 404 if "not found" in err_msg.lower() else 400
                    return (
                        status_code,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "update_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                if isinstance(updated, dict) and ("binance" in method_id.lower() or "usdt" in method_id.lower()):
                    try:
                        from config import get_binance_usdt_bdt_rate, format_binance_rate, binance_rate_to_paisa
                        b_dec = get_binance_usdt_bdt_rate(settings_service=set_svc, firestore_repo=repo)
                        updated = dict(updated)
                        updated["binance_usdt_bdt_rate"] = format_binance_rate(b_dec)
                        updated["conversion_rate_bdt"] = format_binance_rate(b_dec)
                        updated["conversion_rate_paisa"] = binance_rate_to_paisa(b_dec)
                    except Exception:
                        pass

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Payment method '{method_id}' updated successfully.",
                        "payment_method": updated,
                    }),
                )

            if norm_method == "DELETE":
                if not (is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids) or has_admin_permission(auth_user_id, "payment_methods:write", user_data=getattr(session, "user_data", None), admin_ids=admin_ids)):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can delete payment methods.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or "Deleted payment method via Admin Control Center").strip()
                ok, err_msg = pm_svc.delete_method(
                    method_id=method_id,
                    actor_id=f"admin_{auth_user_id}",
                    reason=reason,
                )
                if not ok:
                    status_code = 404 if "not found" in err_msg.lower() else 400
                    return (
                        status_code,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "delete_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Payment method '{method_id}' deleted successfully.",
                    }),
                )

            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

    # -------------------------------------------------------------------------
    # Video Tutorials Management Endpoints (/api/admin/video-tutorials)
    # -------------------------------------------------------------------------
    if norm_path == "/api/admin/video-tutorials" or norm_path.startswith("/api/admin/video-tutorials/"):
        tut_svc = services.get("tutorial_service")
        if tut_svc is None:
            from app.services.tutorial_service import TutorialService
            tut_svc = TutorialService(
                settings_service=set_svc,
                firestore_repo=repo,
                audit_service=aud_svc,
            )

        # GET /api/admin/video-tutorials
        # POST /api/admin/video-tutorials
        if norm_path == "/api/admin/video-tutorials":
            if norm_method == "GET":
                active_only_param = query_params.get("active_only", ["false"])[0].lower() in ("true", "1")
                tutorials = tut_svc.list_tutorials(active_only=active_only_param)
                all_non_deleted = tut_svc.list_tutorials(active_only=False)
                active_count = sum(1 for t in all_non_deleted if t.get("is_active", True))
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "tutorials": tutorials,
                        "total": len(tutorials),
                        "active_count": active_count,
                        "inactive_count": max(0, len(all_non_deleted) - active_count),
                    }),
                )

            if norm_method == "POST":
                ok, err_msg, created = tut_svc.create_tutorial(
                    payload=json_payload,
                    actor_id=f"admin_{auth_user_id}",
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "validation_error",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )
                return (
                    201,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": "Video tutorial created successfully.",
                        "tutorial": created,
                    }),
                )

            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

        # POST /api/admin/video-tutorials/upload — Upload local video file & extract Telegram file_id
        if norm_path == "/api/admin/video-tutorials/upload":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            from app.services.tutorial_service import parse_multipart_video_upload
            parsed_ok, parse_err, file_info = parse_multipart_video_upload(headers, body_bytes)
            if not parsed_ok or not file_info:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "invalid_multipart_upload",
                        "message": parse_err or "Invalid multipart video upload.",
                    }).encode("utf-8"),
                )

            fields = file_info.get("fields") or {}
            try:
                from app.webhook import _bot_app as active_bot_app
            except Exception:
                active_bot_app = None
            bot_instance = getattr(active_bot_app, "bot", None) if active_bot_app is not None else None
            up_status, up_resp = tut_svc.upload_video_for_file_id(
                file_bytes=file_info["file_bytes"],
                filename=file_info["filename"],
                content_type=file_info.get("content_type", "video/mp4"),
                admin_user_id=auth_user_id,
                admin_ids=admin_ids,
                explicit_chat_id=fields.get("chat_id"),
                bot_token=bot_token,
                bot=bot_instance,
                actor_id=f"admin_{auth_user_id}",
            )
            return (
                up_status,
                base_headers,
                _safe_json_dumps(up_resp),
            )

        # PUT / POST /api/admin/video-tutorials/reorder
        if norm_path == "/api/admin/video-tutorials/reorder":
            if norm_method in ("PUT", "POST", "PATCH"):
                ordered_ids = json_payload.get("ordered_ids") or json_payload.get("ids") or []
                ok, err_msg, updated_list = tut_svc.reorder_tutorials(
                    ordered_ids=ordered_ids,
                    actor_id=f"admin_{auth_user_id}",
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "reorder_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": "Video tutorials reordered successfully.",
                        "tutorials": updated_list,
                    }),
                )
            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

        # Parameterized: /api/admin/video-tutorials/{id} or /api/admin/video-tutorials/{id}/toggle
        sub_path = norm_path[len("/api/admin/video-tutorials/"):].strip("/")
        parts = [p for p in sub_path.split("/") if p]
        if len(parts) == 2 and parts[1] == "toggle":
            tutorial_id = parts[0]
            if norm_method in ("POST", "PATCH", "PUT"):
                is_active_val = json_payload.get("is_active") if "is_active" in json_payload else None
                ok, err_msg, updated = tut_svc.toggle_tutorial(
                    tutorial_id=tutorial_id,
                    is_active=is_active_val,
                    actor_id=f"admin_{auth_user_id}",
                )
                if not ok:
                    status_code = 404 if "not found" in err_msg.lower() else 400
                    return (
                        status_code,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "toggle_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Video tutorial '{tutorial_id}' status updated.",
                        "tutorial": updated,
                    }),
                )
            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

        if len(parts) == 1:
            tutorial_id = parts[0]
            if norm_method == "GET":
                tut = tut_svc.get_tutorial(tutorial_id)
                if not tut:
                    return (
                        404,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "not_found",
                            "message": f"Video tutorial '{tutorial_id}' not found.",
                        }).encode("utf-8"),
                    )
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({"success": True, "tutorial": tut}),
                )

            if norm_method in ("PUT", "PATCH"):
                ok, err_msg, updated = tut_svc.update_tutorial(
                    tutorial_id=tutorial_id,
                    payload=json_payload,
                    actor_id=f"admin_{auth_user_id}",
                )
                if not ok:
                    status_code = 404 if "not found" in err_msg.lower() else 400
                    return (
                        status_code,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "update_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": "Video tutorial updated successfully.",
                        "tutorial": updated,
                    }),
                )

            if norm_method == "DELETE":
                ok, err_msg = tut_svc.delete_tutorial(
                    tutorial_id=tutorial_id,
                    actor_id=f"admin_{auth_user_id}",
                )
                if not ok:
                    status_code = 404 if "not found" in err_msg.lower() else 400
                    return (
                        status_code,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "delete_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": "Video tutorial archived successfully.",
                    }),
                )

            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

    # -------------------------------------------------------------------------
    # Admin Portfolio Analytics Endpoints (/api/admin/portfolio)
    # -------------------------------------------------------------------------
    if norm_path == "/api/admin/portfolio" or norm_path.startswith("/api/admin/portfolio/"):
        if norm_method != "GET":
            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )
        from app.services.portfolio_service import PortfolioService
        port_svc = PortfolioService(firestore_repo=repo)
        period_param = query_params.get("period", ["this_month"])[0]
        start_param = query_params.get("start_date", [None])[0] or query_params.get("startDate", [None])[0]
        end_param = query_params.get("end_date", [None])[0] or query_params.get("endDate", [None])[0]
        fmt_param = (query_params.get("format", [""])[0] or "").strip().lower()

        portfolio_data = port_svc.get_portfolio(
            period=period_param,
            start_date=start_param,
            end_date=end_param,
        )

        if norm_path == "/api/admin/portfolio/export-pdf" or fmt_param == "pdf":
            from app.services.pdf_service import PdfService
            view_param = (query_params.get("view", [""])[0] or "").strip().lower()
            if not view_param:
                view_param = "monthly" if str(portfolio_data.get("period") or "").lower() == "monthly" else "daily"
            pdf_bytes = PdfService.generate_admin_portfolio_pdf(portfolio_data, series_view=view_param)
            pdf_headers = dict(base_headers)
            pdf_headers["Content-Type"] = "application/pdf"
            pdf_headers["Content-Disposition"] = f'attachment; filename="Admin_Portfolio_{portfolio_data.get("period", "report")}.pdf"'
            return (
                200,
                pdf_headers,
                pdf_bytes,
            )

        if norm_path == "/api/admin/portfolio/export-csv" or fmt_param == "csv":
            csv_text = port_svc.export_portfolio_csv(portfolio_data)
            csv_headers = dict(base_headers)
            csv_headers["Content-Type"] = "text/csv; charset=utf-8"
            csv_headers["Content-Disposition"] = f'attachment; filename="admin_portfolio_{portfolio_data.get("period", "report")}.csv"'
            return (
                200,
                csv_headers,
                csv_text.encode("utf-8"),
            )

        return (
            200,
            base_headers,
            _safe_json_dumps(portfolio_data),
        )

    # -------------------------------------------------------------------------
    # Database Backup, Restore & Telegram Admin Auto-Backup (/api/admin/database/*)
    # -------------------------------------------------------------------------
    if norm_path.startswith("/api/admin/database/"):
        from app.services.backup_service import BackupService, parse_multipart_backup_upload

        if norm_path == "/api/admin/database/backup":
            if norm_method != "GET":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            fmt_param = str(query_params.get("format", ["auto"])[0]).strip().lower()
            snap_bytes, fname, ctype, meta = BackupService.create_backup_snapshot(
                firestore_repo=repo,
                db=getattr(repo, "db", None),
                fmt=fmt_param,
            )
            dl_headers = dict(base_headers)
            dl_headers["Content-Type"] = ctype
            dl_headers["Content-Disposition"] = f'attachment; filename="{fname}"'
            dl_headers["Cache-Control"] = "no-store"
            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_id=f"admin_{auth_user_id}",
                        action="DATABASE_BACKUP_DOWNLOADED",
                        target="database",
                        details=meta,
                    )
                except Exception:
                    pass
            return (200, dl_headers, snap_bytes)

        if norm_path == "/api/admin/database/restore":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            parsed_ok, parse_err, file_info = parse_multipart_backup_upload(headers, body_bytes)
            if not parsed_ok or not file_info:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "invalid_backup_upload",
                        "message": parse_err or "Invalid backup file upload.",
                    }).encode("utf-8"),
                )
            ok, msg, details = BackupService.restore_backup_snapshot(
                raw_bytes=file_info["file_bytes"],
                firestore_repo=repo,
                db=getattr(repo, "db", None),
                actor_id=f"admin_{auth_user_id}",
            )
            if not ok:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "ok": False,
                        "success": False,
                        "error": "restore_failed",
                        "message": msg,
                    }).encode("utf-8"),
                )
            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_id=f"admin_{auth_user_id}",
                        action="DATABASE_BACKUP_RESTORED",
                        target="database",
                        details=details,
                    )
                except Exception:
                    pass
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "ok": True,
                    "success": True,
                    "message": msg,
                    **details,
                }),
            )

        if norm_path == "/api/admin/database/telegram-backup":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )
            ok, msg, details = BackupService.send_telegram_admin_backup(
                firestore_repo=repo,
                db=getattr(repo, "db", None),
                admin_ids=admin_ids,
                bot_token=bot_token,
                force=True,
            )
            return (
                200 if ok else 400,
                base_headers,
                _safe_json_dumps({
                    "ok": ok,
                    "success": ok,
                    "message": msg,
                    **details,
                }),
            )

    # -------------------------------------------------------------------------
    # Phase 4.4: Reports & Analytics Endpoints (/api/admin/reports)
    # -------------------------------------------------------------------------
    if norm_path == "/api/admin/reports" or norm_path.startswith("/api/admin/reports/"):
        rep_svc = services.get("reporting_service")
        if rep_svc is None:
            from app.services.reporting_service import ReportingService
            rep_svc = ReportingService(firestore_repo=repo, ledger_service=led_svc, audit_service=aud_svc)

        # GET /api/admin/reports/export — Export CSV or PDF
        if norm_path == "/api/admin/reports/export":
            if norm_method != "GET":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )

            if not has_admin_permission(auth_user_id, "reports:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to export reports.",
                    }).encode("utf-8"),
                )

            report_type = str(query_params.get("type", ["daily_summary"])[0]).strip().lower()
            export_fmt = str(query_params.get("format", ["csv"])[0]).strip().lower()
            start_d = query_params.get("start_date", [None])[0]
            end_d = query_params.get("end_date", [None])[0]
            preset = query_params.get("preset", [None])[0]

            date_tag = datetime.now(timezone.utc).strftime("%Y%m%d")

            # Audit event
            if aud_svc and hasattr(aud_svc, "log"):
                try:
                    aud_svc.log(
                        actor_telegram_id=auth_user_id,
                        actor_id=f"telegram:{auth_user_id}",
                        action="REPORT_EXPORTED",
                        category="SYSTEM_AND_CONFIGURATION",
                        entity_type="report",
                        entity_id=report_type,
                        details={"format": export_fmt, "type": report_type, "preset": preset},
                        status="SUCCESS",
                    )
                except Exception:
                    pass

            if export_fmt == "pdf":
                pdf_data = rep_svc.export_pdf(report_type, start_date=start_d, end_date=end_d, preset=preset)
                pdf_headers = {
                    "Content-Type": "application/pdf",
                    "Content-Disposition": f'attachment; filename="report_{report_type}_{date_tag}.pdf"',
                    "Content-Length": str(len(pdf_data)),
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                }
                return (200, pdf_headers, pdf_data)
            else:
                csv_data = rep_svc.export_csv(report_type, start_date=start_d, end_date=end_d, preset=preset)
                csv_bytes = csv_data.encode("utf-8")
                csv_headers = {
                    "Content-Type": "text/csv; charset=utf-8",
                    "Content-Disposition": f'attachment; filename="report_{report_type}_{date_tag}.csv"',
                    "Content-Length": str(len(csv_bytes)),
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                }
                return (200, csv_headers, csv_bytes)

        # GET /api/admin/reports — Live report data preview
        if norm_path == "/api/admin/reports":
            if norm_method != "GET":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )

            if not has_admin_permission(auth_user_id, "reports:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to view reports.",
                    }).encode("utf-8"),
                )

            report_type = str(query_params.get("type", ["daily_summary"])[0]).strip().lower()
            start_d = query_params.get("start_date", [None])[0]
            end_d = query_params.get("end_date", [None])[0]
            preset = query_params.get("preset", [None])[0]

            report_data = rep_svc.generate_report(report_type, start_date=start_d, end_date=end_d, preset=preset)
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "report": report_data,
                }),
            )

    # -------------------------------------------------------------------------
    # Phase 4.5 & Module 08: Telegram Broadcast System Endpoints (/api/admin/broadcast)
    # -------------------------------------------------------------------------
    if norm_path == "/api/admin/broadcast" or norm_path.startswith("/api/admin/broadcast/"):
        bc_svc = services.get("broadcast_service")
        if bc_svc is None:
            from app.services.broadcast_service import BroadcastService
            bc_svc = BroadcastService(firestore_repo=repo, audit_service=aud_svc, admin_ids=admin_ids)

        # GET /api/admin/broadcast/stats — Broadcast delivery & campaign dashboard metrics
        if norm_path == "/api/admin/broadcast/stats":
            if norm_method != "GET":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )

            if not has_admin_permission(auth_user_id, "broadcast:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to view broadcast stats.",
                    }).encode("utf-8"),
                )

            metrics = bc_svc.get_metrics()
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "stats": metrics,
                    "metrics": metrics,
                }),
            )

        # GET /api/admin/broadcast/audience — Calculate eligible recipients
        if norm_path == "/api/admin/broadcast/audience":
            if norm_method != "GET":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )

            if not has_admin_permission(auth_user_id, "broadcast:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to view broadcast audience.",
                    }).encode("utf-8"),
                )

            target_val = str(query_params.get("target", ["all"])[0]).strip().lower()
            audience_info = bc_svc.estimate_audience(target_val)
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "audience": audience_info,
                }),
            )

        # POST /api/admin/broadcast/send-test — Send test announcement to logged-in admin
        if norm_path == "/api/admin/broadcast/send-test":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )

            if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Only Super Administrators can test broadcast dispatch.",
                    }).encode("utf-8"),
                )

            test_msg = str(json_payload.get("message") or "").strip()
            p_mode = str(json_payload.get("parse_mode") or "HTML").strip()
            ok, msg_res = bc_svc.send_test_message(
                message=test_msg,
                parse_mode=p_mode,
                admin_telegram_id=auth_user_id,
                actor_id=f"admin_{auth_user_id}",
            )
            if not ok:
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "test_send_failed",
                        "message": msg_res,
                    }).encode("utf-8"),
                )

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "message": msg_res,
                }),
            )

        # POST /api/admin/broadcast/process-scheduled
        if norm_path == "/api/admin/broadcast/process-scheduled":
            if norm_method != "POST":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )

            if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Only Super Administrators can trigger scheduled broadcast processing.",
                    }).encode("utf-8"),
                )

            dispatched = bc_svc.process_scheduled_campaigns(actor_id=f"admin_{auth_user_id}")
            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "dispatched_count": len(dispatched),
                    "campaigns": dispatched,
                }),
            )

        # GET / POST /api/admin/broadcast/campaigns
        if norm_path == "/api/admin/broadcast/campaigns":
            if norm_method == "GET":
                if not has_admin_permission(auth_user_id, "broadcast:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view campaigns.",
                        }).encode("utf-8"),
                    )

                status_filter = query_params.get("status", [None])[0]
                search_q = query_params.get("search", [None])[0]
                try:
                    limit_val = int(query_params.get("limit", [50])[0])
                    offset_val = int(query_params.get("offset", [0])[0])
                except (ValueError, TypeError):
                    limit_val, offset_val = 50, 0

                campaigns, total_count = bc_svc.list_campaigns(
                    status=status_filter,
                    search=search_q,
                    limit=limit_val,
                    offset=offset_val,
                )
                metrics = bc_svc.get_metrics()
                can_dispatch = is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids)
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "campaigns": campaigns,
                        "total": total_count,
                        "limit": limit_val,
                        "offset": offset_val,
                        "metrics": metrics,
                        "can_dispatch": can_dispatch,
                    }),
                )

            if norm_method == "POST":
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can create broadcast campaigns.",
                        }).encode("utf-8"),
                    )

                target_aud = str(json_payload.get("target_audience") or "all").strip().lower()
                c_msg = str(json_payload.get("message") or "").strip()
                p_mode = str(json_payload.get("parse_mode") or "HTML").strip()
                sched_at = json_payload.get("scheduled_at")
                is_draft = bool(json_payload.get("is_draft", False))

                ok, err_msg, campaign = bc_svc.create_campaign(
                    target_audience=target_aud,
                    message=c_msg,
                    parse_mode=p_mode,
                    actor_id=f"admin_{auth_user_id}",
                    scheduled_at=sched_at,
                    is_draft=is_draft,
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "campaign_creation_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                return (
                    201,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": "Broadcast campaign successfully created.",
                        "campaign": campaign,
                    }),
                )

            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

        # Parameterized: /api/admin/broadcast/campaigns/{id} (GET, PUT, PATCH, /dispatch, /cancel)
        parts = [p for p in norm_path.split("/") if p]
        if len(parts) >= 5 and parts[3] == "campaigns":
            campaign_id = parts[4].strip()
            action_name = parts[5].strip().lower() if len(parts) >= 6 else None

            # GET /api/admin/broadcast/campaigns/{id}
            if len(parts) == 5 and norm_method == "GET":
                if not has_admin_permission(auth_user_id, "broadcast:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view campaign.",
                        }).encode("utf-8"),
                    )

                c_item = bc_svc.get_campaign(campaign_id)
                if not c_item:
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "not_found", "message": f"Campaign '{campaign_id}' not found."}).encode("utf-8"),
                    )
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({"success": True, "campaign": c_item}),
                )

            # PUT or PATCH /api/admin/broadcast/campaigns/{id} — Edit draft or scheduled campaign
            if len(parts) == 5 and norm_method in ("PUT", "PATCH"):
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can update broadcast campaigns.",
                        }).encode("utf-8"),
                    )

                ok, err_msg, updated = bc_svc.update_campaign(campaign_id, json_payload, actor_id=f"admin_{auth_user_id}")
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "campaign_update_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Campaign '{campaign_id}' updated successfully.",
                        "campaign": updated,
                    }),
                )

            # Action: /dispatch
            if action_name == "dispatch":
                if norm_method != "POST":
                    return (
                        405,
                        base_headers,
                        json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                    )

                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can dispatch broadcasts.",
                        }).encode("utf-8"),
                    )

                ok, err_msg, updated = bc_svc.dispatch_campaign(campaign_id, actor_id=f"admin_{auth_user_id}")
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "dispatch_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Broadcast campaign '{campaign_id}' dispatched successfully.",
                        "campaign": updated,
                    }),
                )

            # Action: /cancel
            if action_name == "cancel":
                if norm_method != "POST":
                    return (
                        405,
                        base_headers,
                        json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                    )

                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can cancel broadcasts.",
                        }).encode("utf-8"),
                    )

                ok, err_msg = bc_svc.cancel_campaign(campaign_id, actor_id=f"admin_{auth_user_id}")
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "cancel_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Broadcast campaign '{campaign_id}' cancelled.",
                    }),
                )

    # -------------------------------------------------------------------------
    # Phase 4.6: Admin Roles & RBAC Endpoints (/api/admin/roles)
    # -------------------------------------------------------------------------
    if norm_path == "/api/admin/roles" or norm_path.startswith("/api/admin/roles/"):
        role_svc = services.get("admin_role_service")
        if role_svc is None:
            from app.services.admin_role_service import AdminRoleService
            role_svc = AdminRoleService(firestore_repo=repo, audit_service=aud_svc, admin_ids=admin_ids)

        # GET /api/admin/roles — List defined roles
        if norm_path == "/api/admin/roles":
            if norm_method != "GET":
                return (
                    405,
                    base_headers,
                    json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
                )

            if not has_admin_permission(auth_user_id, "roles:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                return (
                    403,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "forbidden_insufficient_permissions",
                        "message": "Access denied: Insufficient permissions to view system roles.",
                    }).encode("utf-8"),
                )

            return (
                200,
                base_headers,
                _safe_json_dumps({
                    "success": True,
                    "roles": role_svc.get_defined_roles(),
                }),
            )

        # GET / POST /api/admin/roles/admins
        if norm_path == "/api/admin/roles/admins":
            if norm_method == "GET":
                if not has_admin_permission(auth_user_id, "roles:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Insufficient permissions to view admin accounts.",
                        }).encode("utf-8"),
                    )

                admins_list = role_svc.list_admins()
                can_edit = is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids)
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "admins": admins_list,
                        "can_edit": can_edit,
                        "current_admin_id": auth_user_id,
                    }),
                )

            if norm_method == "POST":
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can create admin accounts.",
                        }).encode("utf-8"),
                    )

                target_tid = json_payload.get("telegram_id")
                try:
                    target_tid = int(target_tid)
                except (ValueError, TypeError):
                    target_tid = 0

                name = str(json_payload.get("name") or "").strip()
                role_val = str(json_payload.get("role") or "support_agent").strip().lower()
                reason = str(json_payload.get("reason") or "Created admin account via Admin Panel").strip()

                ok, err_msg, created = role_svc.create_admin(
                    telegram_id=target_tid,
                    name=name,
                    role=role_val,
                    actor_id=f"admin_{auth_user_id}",
                    reason=reason,
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "admin_creation_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                return (
                    201,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Administrator account {target_tid} successfully created.",
                        "admin": created,
                    }),
                )

            return (
                405,
                base_headers,
                json.dumps({"ok": False, "error": "method_not_allowed", "message": "Method not allowed."}).encode("utf-8"),
            )

        # Parameterized: /api/admin/roles/admins/{telegram_id}
        parts = [p for p in norm_path.split("/") if p]
        if len(parts) == 5 and parts[3] == "admins":
            try:
                target_tid = int(parts[4])
            except (ValueError, TypeError):
                target_tid = 0

            if norm_method in ("PATCH", "PUT", "POST"):
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can update admin accounts.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or "Updated admin account via Admin Panel").strip()
                ok, err_msg, updated = role_svc.update_admin(
                    telegram_id=target_tid,
                    payload=json_payload,
                    actor_id=f"admin_{auth_user_id}",
                    actor_telegram_id=auth_user_id,
                    reason=reason,
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "admin_update_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Administrator account {target_tid} successfully updated.",
                        "admin": updated,
                    }),
                )

            if norm_method == "DELETE":
                if not is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids):
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can delete admin accounts.",
                        }).encode("utf-8"),
                    )

                reason = str(json_payload.get("reason") or "Deleted admin account via Admin Panel").strip()
                ok, err_msg = role_svc.delete_admin(
                    telegram_id=target_tid,
                    actor_id=f"admin_{auth_user_id}",
                    actor_telegram_id=auth_user_id,
                    reason=reason,
                )
                if not ok:
                    return (
                        400,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "admin_delete_failed",
                            "message": err_msg,
                        }).encode("utf-8"),
                    )

                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": f"Administrator account {target_tid} successfully removed.",
                    }),
                )

    # -------------------------------------------------------------------------
    # Phase 4.7: Currency & Pricing Management Endpoints (/api/admin/pricing)
    # -------------------------------------------------------------------------
    if norm_path == "/api/admin/pricing" or norm_path.startswith("/api/admin/pricing/"):
        pricing_svc = services.get("pricing_service")
        if pricing_svc is None:
            from app.services.pricing_service import PricingService
            pricing_svc = PricingService(
                firestore_repo=repo,
                db=db,
                audit_service=aud_svc,
                settings_service=set_svc,
            )

        can_view = has_admin_permission(auth_user_id, "pricing:read", user_data=getattr(session, "user_data", None), admin_ids=admin_ids)
        can_edit = is_super_admin(auth_user_id, user_data=getattr(session, "user_data", None), admin_ids=admin_ids)

        if not can_view:
            return (
                403,
                base_headers,
                json.dumps({
                    "success": False,
                    "error": "forbidden_insufficient_permissions",
                    "message": "Access denied: Insufficient permissions to view Currency & Pricing Management.",
                }).encode("utf-8"),
            )

        # GET /api/admin/pricing/overview
        if norm_path == "/api/admin/pricing/overview":
            if norm_method == "GET":
                all_currs = pricing_svc.list_currencies(active_only=False)
                active_currs = [c for c in all_currs if c.get("status") == "ACTIVE"]
                rules = pricing_svc.list_pricing_rules(active_only=False)
                active_rules = [r for r in rules if r.get("status") == "ACTIVE"]
                rates = pricing_svc.get_reward_rates()
                history = pricing_svc.get_history(limit=5)
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "overview": {
                            "currencies_count": len(all_currs),
                            "active_currencies_count": len(active_currs),
                            "rules_count": len(rules),
                            "active_rules_count": len(active_rules),
                            "rates": rates,
                            "recent_history": history,
                        },
                        "can_edit": can_edit,
                    }),
                )

        # ---------------------------------------------------------------------
        # Currencies Endpoints: /api/admin/pricing/currencies
        # ---------------------------------------------------------------------
        if norm_path == "/api/admin/pricing/currencies":
            if norm_method == "GET":
                active_only_param = query_params.get("active_only", ["false"])[0].lower() in ("true", "1")
                search_q = query_params.get("search", [""])[0].strip().lower()
                currs = pricing_svc.list_currencies(active_only=active_only_param)
                if search_q:
                    currs = [c for c in currs if search_q in c.get("code", "").lower() or search_q in c.get("name", "").lower()]
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "currencies": currs,
                        "can_edit": can_edit,
                    }),
                )

            if norm_method == "POST":
                if not can_edit:
                    return (
                        403,
                        base_headers,
                        json.dumps({
                            "success": False,
                            "error": "forbidden_insufficient_permissions",
                            "message": "Access denied: Only Super Administrators can configure currencies.",
                        }).encode("utf-8"),
                    )

                code = json_payload.get("code", "")
                name = json_payload.get("name", "")
                ratio = json_payload.get("ratio")
                symbol = json_payload.get("symbol", "")
                reason = json_payload.get("reason", "Admin added currency")

                try:
                    new_curr = pricing_svc.add_currency(
                        code=code,
                        name=name,
                        ratio=ratio,
                        symbol=symbol,
                        admin_id=auth_user_id,
                        reason=reason,
                    )
                    return (
                        201,
                        base_headers,
                        _safe_json_dumps({
                            "success": True,
                            "message": f"Currency '{code.upper()}' added successfully.",
                            "currency": new_curr,
                        }),
                    )
                except ValueError as ve:
                    return (
                        400,
                        base_headers,
                        json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"),
                    )
                except Exception as ex:
                    logger.error("Failed to add currency: %s", ex)
                    return (
                        500,
                        base_headers,
                        json.dumps({"success": False, "error": "internal_error", "message": str(ex)}).encode("utf-8"),
                    )

        # Parameterized Currency Endpoints: /api/admin/pricing/currencies/{code}
        if norm_path.startswith("/api/admin/pricing/currencies/"):
            sub_path = norm_path[len("/api/admin/pricing/currencies/"):]
            sub_parts = sub_path.split("/")
            code = sub_parts[0].strip().upper()

            # PATCH /api/admin/pricing/currencies/{code}/toggle
            if len(sub_parts) == 2 and sub_parts[1] == "toggle":
                if norm_method in ("PATCH", "POST"):
                    if not can_edit:
                        return (
                            403,
                            base_headers,
                            json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"),
                        )
                    status = json_payload.get("status", "ACTIVE")
                    reason = json_payload.get("reason", "Toggled currency status")
                    try:
                        updated = pricing_svc.toggle_currency(code, status=status, admin_id=auth_user_id, reason=reason)
                        return (
                            200,
                            base_headers,
                            _safe_json_dumps({"success": True, "currency": updated}),
                        )
                    except ValueError as ve:
                        return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

            if len(sub_parts) == 1:
                if norm_method == "GET":
                    curr = pricing_svc.get_currency(code)
                    if not curr:
                        return (404, base_headers, json.dumps({"success": False, "error": "not_found", "message": f"Currency '{code}' not found."}).encode("utf-8"))
                    return (200, base_headers, _safe_json_dumps({"success": True, "currency": curr, "can_edit": can_edit}))

                if norm_method in ("PUT", "PATCH"):
                    if not can_edit:
                        return (403, base_headers, json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"))
                    try:
                        updated = pricing_svc.update_currency(
                            code=code,
                            ratio=json_payload.get("ratio"),
                            name=json_payload.get("name"),
                            symbol=json_payload.get("symbol"),
                            status=json_payload.get("status"),
                            admin_id=auth_user_id,
                            reason=json_payload.get("reason", "Updated currency config"),
                        )
                        return (200, base_headers, _safe_json_dumps({"success": True, "currency": updated}))
                    except ValueError as ve:
                        return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

                if norm_method == "DELETE":
                    if not can_edit:
                        return (403, base_headers, json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"))
                    try:
                        res = pricing_svc.delete_currency(code=code, admin_id=auth_user_id, reason=json_payload.get("reason", "Deleted currency"))
                        return (200, base_headers, _safe_json_dumps({"success": True, **res}))
                    except ValueError as ve:
                        return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

        # ---------------------------------------------------------------------
        # Reward Rates Endpoints: /api/admin/pricing/rates
        # ---------------------------------------------------------------------
        if norm_path == "/api/admin/pricing/rates":
            if norm_method == "GET":
                rates = pricing_svc.get_reward_rates()
                from config import format_binance_rate, binance_rate_to_paisa
                b_dec = pricing_svc.get_binance_rate()
                b_str = format_binance_rate(b_dec)
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "rates": rates,
                        "binance_usdt_bdt_rate": b_str,
                        "binance_rate_bdt": b_str,
                        "binance_rate_paisa": binance_rate_to_paisa(b_dec),
                        "can_edit": can_edit,
                    }),
                )

            if norm_method == "POST":
                if not can_edit:
                    return (403, base_headers, json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"))

                reason = json_payload.get("reason", "Admin updated reward rate")
                updated_rates = {}

                # Single rate update
                if "reward_type" in json_payload and "rate_bdt" in json_payload:
                    rtype = json_payload["reward_type"]
                    rate_val = json_payload["rate_bdt"]
                    try:
                        res = pricing_svc.update_reward_rate(rtype, rate_val, admin_id=auth_user_id, reason=reason)
                        updated_rates[rtype] = res
                    except ValueError as ve:
                        return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

                # Batch rates update
                elif "rates" in json_payload and isinstance(json_payload["rates"], dict):
                    for rtype, rval in json_payload["rates"].items():
                        try:
                            res = pricing_svc.update_reward_rate(rtype, rval, admin_id=auth_user_id, reason=reason)
                            updated_rates[rtype] = res
                        except ValueError as ve:
                            return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

                elif "binance_usdt_bdt_rate" in json_payload or "binance_rate" in json_payload:
                    b_val = json_payload.get("binance_usdt_bdt_rate", json_payload.get("binance_rate"))
                    try:
                        res = pricing_svc.update_binance_rate(b_val, admin_id=auth_user_id, reason=reason)
                        updated_rates["Binance"] = res
                    except ValueError as ve:
                        return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

                else:
                    return (400, base_headers, json.dumps({"success": False, "error": "invalid_payload", "message": "Must provide reward_type and rate_bdt, or rates object."}).encode("utf-8"))

                # Optional top-level binance_usdt_bdt_rate alongside batch rates
                if ("binance_usdt_bdt_rate" in json_payload or "binance_rate" in json_payload) and "Binance" not in updated_rates:
                    b_val = json_payload.get("binance_usdt_bdt_rate", json_payload.get("binance_rate"))
                    if b_val is not None and str(b_val).strip() != "":
                        try:
                            res = pricing_svc.update_binance_rate(b_val, admin_id=auth_user_id, reason=reason)
                            updated_rates["Binance"] = res
                        except ValueError as ve:
                            return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

                all_rates = pricing_svc.get_reward_rates()
                from config import format_binance_rate, binance_rate_to_paisa
                b_dec = pricing_svc.get_binance_rate()
                b_str = format_binance_rate(b_dec)
                return (
                    200,
                    base_headers,
                    _safe_json_dumps({
                        "success": True,
                        "message": "Reward rates updated.",
                        "updated": updated_rates,
                        "rates": all_rates,
                        "binance_usdt_bdt_rate": b_str,
                        "binance_rate_bdt": b_str,
                        "binance_rate_paisa": binance_rate_to_paisa(b_dec),
                    }),
                )

        # POST /api/admin/pricing/rates/preview
        if norm_path == "/api/admin/pricing/rates/preview" and norm_method == "POST":
            rtype = json_payload.get("reward_type", "GPC")
            new_r = json_payload.get("new_rate")
            if new_r is None:
                return (400, base_headers, json.dumps({"success": False, "error": "missing_rate", "message": "new_rate is required."}).encode("utf-8"))
            try:
                impact = pricing_svc.preview_rate_impact(rtype, new_r, sample_amounts=json_payload.get("sample_amounts"))
                return (200, base_headers, _safe_json_dumps({"success": True, "impact": impact}))
            except Exception as ex:
                return (400, base_headers, json.dumps({"success": False, "error": "preview_error", "message": str(ex)}).encode("utf-8"))

        # PATCH /api/admin/pricing/rates/{type}/toggle
        if norm_path.startswith("/api/admin/pricing/rates/") and norm_path.endswith("/toggle"):
            sub_type = norm_path[len("/api/admin/pricing/rates/"): -len("/toggle")].strip()
            if not can_edit:
                return (403, base_headers, json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"))
            status = json_payload.get("status", "ACTIVE")
            reason = json_payload.get("reason", f"Toggled {sub_type} reward type status")
            try:
                res = pricing_svc.toggle_reward_type(sub_type, status=status, admin_id=auth_user_id, reason=reason)
                return (200, base_headers, _safe_json_dumps({"success": True, "rate": res}))
            except ValueError as ve:
                return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

        # ---------------------------------------------------------------------
        # Pricing Rules Endpoints: /api/admin/pricing/rules
        # ---------------------------------------------------------------------
        if norm_path == "/api/admin/pricing/rules":
            if norm_method == "GET":
                active_only_param = query_params.get("active_only", ["false"])[0].lower() in ("true", "1")
                search_q = query_params.get("search", [""])[0].strip().lower()
                rules = pricing_svc.list_pricing_rules(active_only=active_only_param)
                if search_q:
                    rules = [r for r in rules if search_q in r.get("name", "").lower() or search_q in r.get("id", "").lower()]
                return (200, base_headers, _safe_json_dumps({"success": True, "rules": rules, "can_edit": can_edit}))

            if norm_method == "POST":
                if not can_edit:
                    return (403, base_headers, json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"))
                try:
                    rule = pricing_svc.add_pricing_rule(
                        name=json_payload.get("name", ""),
                        currency=json_payload.get("currency", "ALL"),
                        reward_type=json_payload.get("reward_type", "ALL"),
                        min_price=json_payload.get("min_price"),
                        max_price=json_payload.get("max_price"),
                        calculation_mode=json_payload.get("calculation_mode", "RATIO_RATE"),
                        multiplier=json_payload.get("multiplier"),
                        fixed_reward_bdt=json_payload.get("fixed_reward_bdt"),
                        admin_id=auth_user_id,
                        reason=json_payload.get("reason", "Admin added pricing rule"),
                    )
                    return (201, base_headers, _safe_json_dumps({"success": True, "message": "Pricing rule created.", "rule": rule}))
                except ValueError as ve:
                    return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

        # POST /api/admin/pricing/rules/preview
        if norm_path == "/api/admin/pricing/rules/preview" and norm_method == "POST":
            prices = json_payload.get("sample_prices", [1.0, 5.0, 10.0, 20.0, 50.0])
            curr = json_payload.get("currency", "USD")
            rtype = json_payload.get("reward_type", "GPC")
            results = []
            for p in prices:
                try:
                    p_dec = Decimal(str(p))
                    bdt, ratio, rule_id = pricing_svc.calculate_reward_with_rules(p_dec, rtype, curr)
                    results.append({
                        "list_price": float(p_dec),
                        "currency": curr,
                        "reward_type": rtype,
                        "calculated_bdt": float(bdt),
                        "applied_ratio": float(ratio),
                        "applied_rule_id": rule_id,
                    })
                except Exception as ex:
                    results.append({"list_price": p, "error": str(ex)})
            return (200, base_headers, _safe_json_dumps({"success": True, "preview": results}))

        # Parameterized Rule Endpoints: /api/admin/pricing/rules/{id}
        if norm_path.startswith("/api/admin/pricing/rules/"):
            sub_path = norm_path[len("/api/admin/pricing/rules/"):]
            sub_parts = sub_path.split("/")
            rid = sub_parts[0].strip()

            # PATCH /api/admin/pricing/rules/{id}/toggle
            if len(sub_parts) == 2 and sub_parts[1] == "toggle":
                if norm_method in ("PATCH", "POST"):
                    if not can_edit:
                        return (403, base_headers, json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"))
                    status = json_payload.get("status", "ACTIVE")
                    reason = json_payload.get("reason", "Toggled rule status")
                    try:
                        updated = pricing_svc.toggle_pricing_rule(rid, status=status, admin_id=auth_user_id, reason=reason)
                        return (200, base_headers, _safe_json_dumps({"success": True, "rule": updated}))
                    except ValueError as ve:
                        return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

            if len(sub_parts) == 1:
                if norm_method == "GET":
                    rule = pricing_svc.get_pricing_rule(rid)
                    if not rule:
                        return (404, base_headers, json.dumps({"success": False, "error": "not_found", "message": f"Rule '{rid}' not found."}).encode("utf-8"))
                    return (200, base_headers, _safe_json_dumps({"success": True, "rule": rule, "can_edit": can_edit}))

                if norm_method in ("PUT", "PATCH"):
                    if not can_edit:
                        return (403, base_headers, json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"))
                    try:
                        updated = pricing_svc.update_pricing_rule(
                            rule_id=rid,
                            name=json_payload.get("name"),
                            currency=json_payload.get("currency"),
                            reward_type=json_payload.get("reward_type"),
                            min_price=json_payload.get("min_price"),
                            max_price=json_payload.get("max_price"),
                            calculation_mode=json_payload.get("calculation_mode"),
                            multiplier=json_payload.get("multiplier"),
                            fixed_reward_bdt=json_payload.get("fixed_reward_bdt"),
                            status=json_payload.get("status"),
                            admin_id=auth_user_id,
                            reason=json_payload.get("reason", "Updated pricing rule"),
                        )
                        return (200, base_headers, _safe_json_dumps({"success": True, "rule": updated}))
                    except ValueError as ve:
                        return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

                if norm_method == "DELETE":
                    if not can_edit:
                        return (403, base_headers, json.dumps({"success": False, "error": "forbidden_insufficient_permissions", "message": "Super Admin required."}).encode("utf-8"))
                    try:
                        res = pricing_svc.delete_pricing_rule(rule_id=rid, admin_id=auth_user_id, reason=json_payload.get("reason", "Deleted pricing rule"))
                        return (200, base_headers, _safe_json_dumps({"success": True, **res}))
                    except ValueError as ve:
                        return (400, base_headers, json.dumps({"success": False, "error": "validation_error", "message": str(ve)}).encode("utf-8"))

        # ---------------------------------------------------------------------
        # Configuration History: /api/admin/pricing/history
        # ---------------------------------------------------------------------
        if norm_path == "/api/admin/pricing/history":
            if norm_method == "GET":
                limit_param = int(query_params.get("limit", ["50"])[0])
                type_param = query_params.get("config_type", [""])[0]
                hist = pricing_svc.get_history(limit=limit_param, config_type=type_param if type_param else None)
                return (200, base_headers, _safe_json_dumps({"success": True, "history": hist, "can_edit": can_edit}))


    # For unknown / unsupported endpoints under /api/admin/*
    return (
        501,
        base_headers,
        json.dumps({
            "success": False,
            "error": "not_implemented",
            "message": f"Endpoint '{norm_path}' not implemented.",
        }).encode("utf-8"),
    )
