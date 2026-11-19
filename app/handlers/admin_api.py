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
from app.services.order_service import parse_purchase_datetime, check_order_expiration

logger = logging.getLogger("PlayOrderBot.AdminAPI")

# Freshness window constraints (in seconds)
MAX_INIT_DATA_AGE_SECONDS = 300       # 5 minutes
MAX_FUTURE_CLOCK_SKEW_SECONDS = 30    # 30 seconds NTP tolerance

# Phase 3 Session and Nonce limits
IDLE_SESSION_TIMEOUT_SECONDS = 1800.0        # 30 minutes idle timeout
ABSOLUTE_SESSION_LIFETIME_SECONDS = 28800.0  # 8 hours absolute maximum lifetime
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
    """Represents an active authenticated Admin session stored in memory."""
    token_digest: str
    user_id: int
    user_data: Dict[str, Any]
    created_at: float
    last_activity: float
    password_verified: bool = False
    password_verified_at: Optional[float] = None

    @property
    def session_id(self) -> str:
        return self.token_digest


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

    if admin_ids is not None:
        return telegram_id in admin_ids

    try:
        from config import parse_admin_ids
        raw_admins = (os.getenv("TELEGRAM_ADMIN_IDS") or os.getenv("ADMIN_IDS") or "").strip()
        parsed = parse_admin_ids(raw_admins)
        return telegram_id in parsed
    except Exception:
        return False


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
    In-memory session manager for Admin Control Center.

    Security properties:
    - Generates 32-byte cryptographically secure random session tokens (secrets.token_urlsafe).
    - Server-side storage stores ONLY SHA-256 token digests, never plaintext tokens.
    - Bound to canonical Telegram Admin numeric ID.
    - Single active session per Admin ID (new login revokes previous active session).
    - Enforces 30-minute idle expiration and 8-hour absolute maximum lifetime.
    - Provides session refresh (extending idle timeout up to the 8h absolute cap).
    - Provides secure session revocation (logout).
    - Fully thread-safe via threading.Lock.
    - Never logs plaintext tokens.
    """

    def __init__(
        self,
        idle_timeout: float = IDLE_SESSION_TIMEOUT_SECONDS,
        absolute_lifetime: float = ABSOLUTE_SESSION_LIFETIME_SECONDS,
    ):
        self._idle_timeout = float(idle_timeout)
        self._absolute_lifetime = float(absolute_lifetime)
        self._sessions: Dict[str, AdminSession] = {}  # token_digest -> AdminSession
        self._active_admin_sessions: Dict[int, str] = {}  # user_id -> token_digest
        self._lock = threading.Lock()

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
        Atomically revokes any existing active session for this Admin ID.
        Returns (raw_plaintext_token, session_object).
        Plaintext token is never stored in self._sessions.
        """
        if user_id <= 0:
            raise ValueError("user_id must be a positive integer")

        raw_token = secrets.token_urlsafe(32)
        token_digest = self.hash_token(raw_token)
        now = time.time() if now_ts is None else float(now_ts)

        new_session = AdminSession(
            token_digest=token_digest,
            user_id=user_id,
            user_data=dict(user_data or {}),
            created_at=now,
            last_activity=now,
            password_verified=password_verified,
            password_verified_at=now if password_verified else None,
        )

        with self._lock:
            # Single active session safeguard: revoke prior active session for this admin
            old_token_digest = self._active_admin_sessions.get(user_id)
            if old_token_digest:
                self._sessions.pop(old_token_digest, None)
                logger.info("Revoked previous session for admin user_id=%s upon new login.", user_id)

            self._sessions[token_digest] = new_session
            self._active_admin_sessions[user_id] = token_digest

        return raw_token, new_session

    def validate_session(
        self,
        raw_token: str,
        now_ts: Optional[float] = None,
        update_activity: bool = True,
    ) -> Optional[AdminSession]:
        """
        Validates a session token.
        Checks idle expiry and absolute lifetime.
        If valid and update_activity is True, updates last_activity.
        If expired, cleans up session and returns None.
        """
        if not raw_token or not isinstance(raw_token, str):
            return None

        clean_token = raw_token.strip()
        if not clean_token:
            return None

        token_digest = self.hash_token(clean_token)
        now = time.time() if now_ts is None else float(now_ts)

        with self._lock:
            session = self._sessions.get(token_digest)
            if session is None:
                return None

            # Check idle timeout (30m)
            if (now - session.last_activity) > self._idle_timeout:
                logger.info("Session for user_id=%s expired due to idle timeout.", session.user_id)
                self._cleanup_session_locked(token_digest, session.user_id)
                return None

            # Check absolute lifetime (8h)
            if (now - session.created_at) > self._absolute_lifetime:
                logger.info("Session for user_id=%s expired due to absolute 8h cap.", session.user_id)
                self._cleanup_session_locked(token_digest, session.user_id)
                return None

            if update_activity:
                session.last_activity = now

            return session

    def refresh_session(
        self,
        raw_token: str,
        now_ts: Optional[float] = None,
    ) -> Tuple[bool, Optional[AdminSession], int, int, str]:
        """
        Refreshes a session by extending idle activity timeout.
        Ensures the absolute 8-hour cap is strictly respected and never extended.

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
            if session is None:
                return False, None, 0, 0, "session_not_found"

            # Check if idle expired
            if (now - session.last_activity) > self._idle_timeout:
                self._cleanup_session_locked(token_digest, session.user_id)
                return False, None, 0, 0, "session_idle_expired"

            # Check if absolute cap reached or exceeded
            if now >= (session.created_at + self._absolute_lifetime):
                self._cleanup_session_locked(token_digest, session.user_id)
                return False, None, 0, 0, "absolute_lifetime_exceeded"

            # Calculate remaining lifetimes
            remaining_absolute = max(0, int((session.created_at + self._absolute_lifetime) - now))
            # Idle timeout is capped at remaining absolute time
            remaining_idle = min(int(self._idle_timeout), remaining_absolute)

            # Update last activity
            session.last_activity = now

            return True, session, remaining_idle, remaining_absolute, "refreshed"

    def revoke_session(self, raw_token: str) -> bool:
        """
        Revokes the session corresponding to raw_token.
        Returns True if session was present and removed, False otherwise.
        """
        if not raw_token or not isinstance(raw_token, str):
            return False

        clean_token = raw_token.strip()
        if not clean_token:
            return False

        token_digest = self.hash_token(clean_token)

        with self._lock:
            session = self._sessions.pop(token_digest, None)
            if session is not None:
                if self._active_admin_sessions.get(session.user_id) == token_digest:
                    self._active_admin_sessions.pop(session.user_id, None)
                logger.info("Session revoked successfully for user_id=%s.", session.user_id)
                return True
            return False

    def mark_password_verified(self, token_digest: str, now_ts: Optional[float] = None) -> bool:
        """Marks a session as second-layer password verified."""
        now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            s = self._sessions.get(token_digest)
            if s is not None:
                s.password_verified = True
                s.password_verified_at = now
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
                count += 1
            logger.info("Deverified password status for %d active session(s).", count)
            return count

    def revoke_all_sessions_except(self, keep_token_digest: Optional[str] = None) -> int:
        """Revokes all active sessions except optionally keeping one specific session."""
        with self._lock:
            to_remove = [d for d in list(self._sessions.keys()) if d != keep_token_digest]
            for d in to_remove:
                sess = self._sessions.get(d)
                if sess:
                    self._cleanup_session_locked(d, sess.user_id)
            logger.info("Revoked %d other session(s) following security update.", len(to_remove))
            return len(to_remove)

    def _cleanup_session_locked(self, token_digest: str, user_id: int) -> None:
        """Internal helper to clean up expired session under self._lock."""
        self._sessions.pop(token_digest, None)
        if self._active_admin_sessions.get(user_id) == token_digest:
            self._active_admin_sessions.pop(user_id, None)

    def reset(self) -> None:
        """Resets all session state (testing and lifecycle resets)."""
        with self._lock:
            self._sessions.clear()
            self._active_admin_sessions.clear()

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


def get_session_manager() -> AdminSessionManager:
    """Returns the singleton AdminSessionManager instance."""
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


def reset_password_manager_runtime() -> None:
    """Resets the singleton AdminPasswordManager instance and in-memory rate-limiter."""
    global _PASSWORD_MANAGER
    if _PASSWORD_MANAGER is not None:
        _PASSWORD_MANAGER.reset_runtime()
    _PASSWORD_MANAGER = None


def reset_session_runtime() -> None:
    """Resets all in-memory nonce, session, and password state (for tests and clean lifecycle reset)."""
    _NONCE_REGISTRY.reset()
    _SESSION_MANAGER.reset()
    reset_password_manager_runtime()


# -----------------------------------------------------------------------------
# Phase 3: Centralized Bearer Token Authentication Middleware
# -----------------------------------------------------------------------------

def extract_bearer_token(headers: Mapping[str, str]) -> Optional[str]:
    """Safely extracts Bearer token from request headers (case-insensitive)."""
    auth_header = None
    for k, v in headers.items():
        if str(k).lower() == "authorization":
            auth_header = str(v).strip()
            break

    if not auth_header:
        return None

    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None

    token = parts[1].strip()
    return token or None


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

def _safe_send_telegram_notification(chat_id: int, message_text: str) -> None:
    """Attempts to deliver a Telegram notification safely without failing the calling transaction."""
    try:
        from app.webhook import _bot_app, _run_coro
        if _bot_app is not None and hasattr(_bot_app, "bot") and _bot_app.bot:
            _run_coro(_bot_app.bot.send_message(chat_id=chat_id, text=message_text, parse_mode="Markdown"))
    except Exception as exc:
        logger.warning(
            "Telegram notification to chat_id=%s failed: %s (financial transaction remains committed)",
            chat_id,
            exc,
        )


def _resolve_admin_services(
    firestore_repo: Optional[Any] = None,
    order_service: Optional[Any] = None,
    payout_service: Optional[Any] = None,
    user_service: Optional[Any] = None,
    audit_service: Optional[Any] = None,
    settings_service: Optional[Any] = None,
) -> Dict[str, Any]:
    """Resolves backend services, reusing bot_data instances or creating lightweight service wrappers."""
    repo = firestore_repo
    ord_svc = order_service
    pay_svc = payout_service
    usr_svc = user_service
    aud_svc = audit_service
    set_svc = settings_service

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
        if repo is None:
            repo = get_webhook_repository()
    except Exception:
        pass

    from app.services.order_service import OrderService
    from app.services.payout_service import PayoutService
    from app.services.user_service import UserService
    from app.services.settings_service import AuditService, SettingsService

    if ord_svc is None:
        ord_svc = OrderService(firestore_repo=repo)
    if pay_svc is None:
        pay_svc = PayoutService(firestore_repo=repo)
    if usr_svc is None:
        usr_svc = UserService(firestore_repo=repo)
    if aud_svc is None:
        aud_svc = AuditService(firestore_repo=repo)
    if set_svc is None:
        set_svc = SettingsService(firestore_repo=repo)

    return {
        "repo": repo,
        "order_service": ord_svc,
        "payout_service": pay_svc,
        "user_service": usr_svc,
        "audit_service": aud_svc,
        "settings_service": set_svc,
    }


# -----------------------------------------------------------------------------
# Admin API Request Dispatcher (Phases 2 - 6)
# -----------------------------------------------------------------------------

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
    }

    mgr = session_manager or _SESSION_MANAGER
    registry = nonce_registry or _NONCE_REGISTRY

    # Fast-path: Preflight OPTIONS requests return 501 until dedicated CORS/preflight policy is added
    if norm_method == "OPTIONS":
        return (
            501,
            base_headers,
            json.dumps({"ok": False, "error": "not_implemented", "message": "OPTIONS preflight not implemented."}).encode("utf-8"),
        )

    # Fast-path: Root Admin API placeholder
    if norm_path in ("/api/admin", "/api/admin/"):
        return (
            501,
            base_headers,
            json.dumps({"error": "not_implemented", "message": "Admin API root endpoint not implemented."}).encode("utf-8"),
        )

    # Fast-path: Non-POST method on session creation endpoint is not implemented
    if norm_path == "/api/admin/auth/session" and norm_method != "POST":
        return (
            501,
            base_headers,
            json.dumps({"error": "not_implemented", "message": f"Method '{norm_method}' not implemented for session endpoint."}).encode("utf-8"),
        )

    # Route recognition: unmapped /api/admin/* paths return 501 Not Implemented
    known_route_prefixes = (
        "/api/admin/auth/session",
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
        "/api/admin/settings",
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
        raw_token, session = mgr.create_session(
            user_id=verified.user_id,
            user_data=verified.user,
            now_ts=now_ts,
        )

        # Step 8: Return token and session metadata
        return (
            200,
            base_headers,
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
                        "message": "Maximum session duration (8h) exceeded. Please re-authenticate.",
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

        return (
            200,
            base_headers,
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
        return (
            200,
            base_headers,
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
        order_service=order_service,
        payout_service=payout_service,
        user_service=user_service,
        audit_service=audit_service,
        settings_service=settings_service,
    )
    repo = services["repo"]
    ord_svc = services["order_service"]
    pay_svc = services["payout_service"]
    usr_svc = services["user_service"]
    aud_svc = services["audit_service"]
    set_svc = services["settings_service"]

    # 3. Parse query parameters and JSON payload
    query_params = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
    json_payload: Dict[str, Any] = {}
    if body_bytes:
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
            mgr.revoke_all_sessions_except(keep_token_digest=current_digest)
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
            return (
                200,
                base_headers,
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
        period = query_params.get("period", ["today"])[0]
        start_date = query_params.get("start_date", [None])[0] or query_params.get("startDate", [None])[0]
        end_date = query_params.get("end_date", [None])[0] or query_params.get("endDate", [None])[0]
        bypass_cache = query_params.get("bypass_cache", ["false"])[0].lower() in ("true", "1")
        dash_svc = get_dashboard_service(repo)
        overview_data = dash_svc.get_overview(
            period=period,
            start_date=start_date,
            end_date=end_date,
            bypass_cache=bypass_cache,
            now_ts=now_ts,
        )
        kpis = overview_data.get("kpis", {})
        norm_overview = {
            "dau": kpis.get("active_users_dau", 0),
            "wau": kpis.get("active_users_dau", 0),
            "total_users": kpis.get("total_users", 0),
            "active_users": kpis.get("active_users_dau", 0),
            "pending_orders": kpis.get("pending_orders", 0),
            "orders_approved": kpis.get("approved_orders", 0),
            "orders_rejected": kpis.get("rejected_orders", 0),
            "total_orders": kpis.get("total_orders", 0),
            "approval_rate": kpis.get("approval_rate_pct", 0.0) or 0.0,
            "total_volume_bdt": kpis.get("total_paid_bdt", 0.0),
            "confirmed_volume_bdt": kpis.get("total_paid_bdt", 0.0),
            "pending_payouts_count": kpis.get("pending_withdrawals", 0),
            "pending_payouts_bdt": kpis.get("total_reserved_bdt", 0.0),
            "total_withdrawn_bdt": kpis.get("total_paid_bdt", 0.0),
            "total_user_balances_bdt": kpis.get("total_user_balance_bdt", 0.0),
            "system_status": overview_data.get("queue_health", {}).get("status", "healthy"),
            **kpis,
        }
        resp = {
            "success": True,
            "overview": norm_overview,
            **overview_data,
        }
        return 200, base_headers, json.dumps(resp).encode("utf-8")

    if section == "charts" and norm_method == "GET":
        period = query_params.get("period", ["7d"])[0]
        start_date = query_params.get("start_date", [None])[0] or query_params.get("startDate", [None])[0]
        end_date = query_params.get("end_date", [None])[0] or query_params.get("endDate", [None])[0]
        dash_svc = get_dashboard_service(repo)
        charts_data = dash_svc.get_charts(
            period=period,
            start_date=start_date,
            end_date=end_date,
            now_ts=now_ts,
        )
        resp = {
            "success": True,
            "charts": charts_data,
            **charts_data,
        }
        return 200, base_headers, json.dumps(resp).encode("utf-8")

    if section == "recent-activity" and norm_method == "GET":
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
    if section == "orders":
        # GET /api/admin/orders — Paginated order list
        if len(parts) == 3 and norm_method == "GET":
            status = query_params.get("status", ["ALL"])[0]
            item_type = query_params.get("item_type", ["ALL"])[0]
            search = query_params.get("search", [""])[0]
            try:
                limit = int(query_params.get("limit", [20])[0])
                offset = int(query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 20, 0

            orders_list, total = repo.list_orders_paginated(
                status=status,
                item_type=item_type,
                search=search,
                limit=limit,
                offset=offset,
            )
            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "orders": orders_list,
                    "total": total,
                    "limit": limit,
                    "offset": offset,
                }).encode("utf-8"),
            )

        # GET /api/admin/orders/{order_code} — Order details
        if len(parts) == 4 and norm_method == "GET":
            order_code = parts[3]
            order = repo.get_order_by_code(order_code)
            if not order:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "order_not_found", "message": "Order not found."}).encode("utf-8"),
                )
            uid = order.get("user_id")
            user_profile = None
            if uid:
                u_cand = repo.get_user_by_telegram_id(int(uid)) if hasattr(repo, "get_user_by_telegram_id") else None
                if not isinstance(u_cand, dict):
                    u_cand = repo.get_user(int(uid)) if hasattr(repo, "get_user") else None
                if isinstance(u_cand, dict):
                    user_profile = u_cand

            if order.get("receipt_screenshots") and isinstance(order["receipt_screenshots"], str):
                try:
                    order["receipt_screenshots"] = json.loads(order["receipt_screenshots"])
                except Exception:
                    pass

            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "order": order,
                    "user": user_profile,
                }).encode("utf-8"),
            )

        # GET /api/admin/orders/{order_code}/screenshots — Order receipt screenshots
        if len(parts) == 5 and parts[4] == "screenshots" and norm_method == "GET":
            order_code = parts[3]
            order = (order_service.get_order_by_code(order_code) if order_service else None) or (repo.get_order_by_code(order_code) if repo else None)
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
                    "order_id": order.get("order_id_normalized"),
                    "count": len(screenshots),
                    "screenshots": screenshots,
                }).encode("utf-8"),
            )

        # POST /api/admin/orders/{order_code}/approve — Order approval
        if len(parts) == 5 and parts[4] == "approve" and norm_method == "POST":
            order_code = parts[3]
            order = repo.get_order_by_code(order_code)
            if not order:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "order_not_found", "message": "Order not found."}).encode("utf-8"),
                )
            if (order.get("submission_status") or "").upper() not in ("PENDING_REVIEW", "PENDING_VERIFICATION"):
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "invalid_status",
                        "message": f"Order cannot be approved: current status is {order.get('submission_status')}.",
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
            reward_paisa = int(Decimal(str(reward_bdt)) * 100) if reward_bdt is not None else 6000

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
            if order.get("user_id"):
                _safe_send_telegram_notification(
                    int(order["user_id"]),
                    f"✅ **Order Approved!**\n\nYour order `{order_code}` has been verified and credited with ৳{reward_paisa / 100:.2f} BDT.",
                )

            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "order": updated,
                    "message": "Order approved successfully.",
                }).encode("utf-8"),
            )

        # POST /api/admin/orders/{order_code}/reject — Order rejection
        if len(parts) == 5 and parts[4] == "reject" and norm_method == "POST":
            order_code = parts[3]
            order = repo.get_order_by_code(order_code)
            if not order:
                return (
                    404,
                    base_headers,
                    json.dumps({"success": False, "error": "order_not_found", "message": "Order not found."}).encode("utf-8"),
                )
            if (order.get("submission_status") or "").upper() not in ("PENDING_REVIEW", "PENDING_VERIFICATION"):
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "invalid_status",
                        "message": f"Order cannot be rejected: current status is {order.get('submission_status')}.",
                    }).encode("utf-8"),
                )

            if (order.get("item_type") or "").upper() == "GPC" or (order.get("submission_status") or "").upper() == "PENDING_VERIFICATION":
                return (
                    400,
                    base_headers,
                    json.dumps({
                        "success": False,
                        "error": "gpc_manual_review_disabled",
                        "message": "GPC orders cannot be manually rejected. They must be verified automatically or reconciled via authoritative Google Play API.",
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
            if order.get("user_id"):
                _safe_send_telegram_notification(
                    int(order["user_id"]),
                    f"❌ **Order Rejected**\n\nYour order `{order_code}` was rejected. Reason: {review_note or 'Verification criteria not met.'}",
                )

            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "order": updated,
                    "message": "Order rejected successfully.",
                }).encode("utf-8"),
            )

    # -------------------------------------------------------------------------
    # 7. USER MANAGEMENT MODULE
    # -------------------------------------------------------------------------
    if section == "users":
        # GET /api/admin/users — Paginated user directory
        if len(parts) == 3 and norm_method == "GET":
            status = query_params.get("status", ["ALL"])[0]
            search = query_params.get("search", [""])[0]
            try:
                limit = int(query_params.get("limit", [20])[0])
                offset = int(query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 20, 0

            users_list, total = repo.list_users_paginated(
                status=status,
                search=search,
                limit=limit,
                offset=offset,
            )
            # Augment each user in list with balance info
            augmented_users = []
            for u in users_list:
                u_item = dict(u) if isinstance(u, dict) else {}
                uid = u_item.get("user_id") or u_item.get("id") or u_item.get("telegram_id")
                if uid and "balance_minor" not in u_item:
                    b = repo.get_balance(int(uid)) if hasattr(repo, "get_balance") else None
                    if not isinstance(b, dict) and hasattr(repo, "get_user_balance"):
                        b = repo.get_user_balance(int(uid))
                    if isinstance(b, dict):
                        u_item["balance_minor"] = b.get("balance_minor") if b.get("balance_minor") is not None else b.get("available_paisa", 0)
                        u_item["pending_minor"] = b.get("pending_minor") if b.get("pending_minor") is not None else b.get("reserved_paisa", 0)
                    else:
                        u_item["balance_minor"] = 0
                        u_item["pending_minor"] = 0
                augmented_users.append(u_item)

            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "users": augmented_users,
                    "total": total,
                    "limit": limit,
                    "offset": offset,
                }).encode("utf-8"),
            )

        # User-specific endpoints
        if len(parts) >= 4:
            try:
                target_user_id = int(parts[3])
            except (ValueError, TypeError):
                return (
                    400,
                    base_headers,
                    json.dumps({"success": False, "error": "invalid_user_id", "message": "User ID must be an integer."}).encode("utf-8"),
                )

            # GET /api/admin/users/{user_id} — User profile
            if len(parts) == 4 and norm_method == "GET":
                user = None
                if hasattr(repo, "get_user_by_telegram_id"):
                    user = repo.get_user_by_telegram_id(target_user_id)
                if not isinstance(user, dict) and hasattr(repo, "get_user_by_id"):
                    user = repo.get_user_by_id(target_user_id)
                if not isinstance(user, dict) and hasattr(repo, "get_user"):
                    user = repo.get_user(target_user_id)

                if not user or not isinstance(user, dict):
                    return (
                        404,
                        base_headers,
                        json.dumps({"success": False, "error": "user_not_found", "message": "User not found."}).encode("utf-8"),
                    )

                bal = repo.get_user_balance(target_user_id) if hasattr(repo, "get_user_balance") else None
                if not isinstance(bal, dict):
                    bal = repo.get_balance(target_user_id) if hasattr(repo, "get_balance") else {}
                if not isinstance(bal, dict):
                    bal = {}

                p_methods = repo.get_user_payment_methods(target_user_id) if hasattr(repo, "get_user_payment_methods") else None
                if not isinstance(p_methods, dict):
                    p_methods = {}
                masked_methods = {k: mask_wallet_account(v) for k, v in p_methods.items() if v}

                u_dict = dict(user)
                avail_minor = bal.get("available_paisa") if bal.get("available_paisa") is not None else bal.get("balance_minor", 0)
                res_minor = bal.get("reserved_paisa") if bal.get("reserved_paisa") is not None else bal.get("pending_minor", 0)
                life_minor = bal.get("lifetime_paid_paisa") if bal.get("lifetime_paid_paisa") is not None else bal.get("lifetime_paid_minor", 0)

                u_dict["available_bdt"] = float(Decimal(str(avail_minor)) / Decimal("100"))
                u_dict["reserved_bdt"] = float(Decimal(str(res_minor)) / Decimal("100"))
                u_dict["lifetime_paid_bdt"] = float(Decimal(str(life_minor)) / Decimal("100"))
                u_dict["balance_minor"] = avail_minor
                u_dict["pending_minor"] = res_minor
                u_dict["payment_methods_masked"] = masked_methods

                cnt = 0
                if hasattr(repo, "count_orders_for_user") and callable(repo.count_orders_for_user):
                    try:
                        c_res = repo.count_orders_for_user(target_user_id)
                        if isinstance(c_res, int):
                            cnt = c_res
                    except Exception:
                        pass
                u_dict["total_orders"] = cnt
                return 200, base_headers, json.dumps({"success": True, "user": u_dict}).encode("utf-8")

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
                        w["wallet_masked"] = mask_wallet_account(w.get("wallet_details") or w.get("recipient_wallet") or w.get("account_number"))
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

            # POST /api/admin/users/{user_id}/status — Suspend / Activate user
            if len(parts) == 5 and parts[4] == "status" and norm_method == "POST":
                new_status = str(json_payload.get("status") or "").strip().upper()
                if new_status not in ("ACTIVE", "SUSPENDED", "BLOCKED"):
                    return (
                        400,
                        base_headers,
                        json.dumps({"success": False, "error": "invalid_status", "message": "Status must be ACTIVE, SUSPENDED, or BLOCKED."}).encode("utf-8"),
                    )

                if hasattr(usr_svc, "set_account_status"):
                    usr_svc.set_account_status(target_user_id, new_status)
                if hasattr(repo, "update_user"):
                    repo.update_user(target_user_id, status=new_status)
                reason = str(json_payload.get("reason") or "").strip()
                aud_svc.log(
                    actor_telegram_id=auth_user_id,
                    action="USER_STATUS_CHANGE",
                    entity_type="user",
                    entity_id=str(target_user_id),
                    details={"new_status": new_status, "reason": reason},
                )
                return (
                    200,
                    base_headers,
                    json.dumps({"success": True, "message": f"User status successfully updated to {new_status}."}).encode("utf-8"),
                )

    # -------------------------------------------------------------------------
    # 8. WITHDRAWAL MANAGEMENT MODULE
    # -------------------------------------------------------------------------
    if section == "withdrawals":
        # GET /api/admin/withdrawals — Paginated withdrawal list with FIFO ordering for pending
        if len(parts) == 3 and norm_method == "GET":
            status = query_params.get("status", ["ALL"])[0]
            search = query_params.get("search", [""])[0]
            try:
                limit = int(query_params.get("limit", [20])[0])
                offset = int(query_params.get("offset", [0])[0])
            except (ValueError, TypeError):
                limit, offset = 20, 0

            withdrawals_list, total = repo.list_withdrawals_paginated(
                status=status,
                search=search,
                limit=limit,
                offset=offset,
            )
            # Add queue position for active FIFO queue items and mask destinations
            active_statuses = {"REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"}
            for idx, w in enumerate(withdrawals_list):
                masked = mask_wallet_account(w.get("wallet_details") or w.get("recipient_wallet") or w.get("account_number"))
                w["wallet_masked"] = masked
                w["account_number_masked"] = masked
                w["amount_bdt"] = float(Decimal(str(w.get("amount_minor", 0))) / Decimal("100"))
                if str(w.get("status", "")).upper() in active_statuses:
                    w["queue_position"] = offset + idx + 1

            return (
                200,
                base_headers,
                json.dumps({
                    "success": True,
                    "withdrawals": withdrawals_list,
                    "total": total,
                    "limit": limit,
                    "offset": offset,
                }).encode("utf-8"),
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
            p_dict["wallet_masked"] = mask_wallet_account(p_dict.get("wallet_details") or p_dict.get("recipient_wallet"))
            p_dict["amount_bdt"] = float(Decimal(str(p_dict.get("amount_minor", 0))) / Decimal("100"))
            return 200, base_headers, json.dumps({"success": True, "withdrawal": p_dict}).encode("utf-8")

        # POST /api/admin/withdrawals/{payout_code}/approve
        if len(parts) == 5 and parts[4] == "approve" and norm_method == "POST":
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

            if payout.get("user_id"):
                amt_bdt = float(Decimal(str(payout.get("amount_minor", 0))) / Decimal("100"))
                _safe_send_telegram_notification(
                    int(payout["user_id"]),
                    f"💸 **Payment Disbursed!**\n\nYour withdrawal request `{payout_code}` for ৳{amt_bdt:.2f} BDT has been sent! Ref: `{ref}`.",
                )

            return (
                200,
                base_headers,
                json.dumps({"success": True, "message": "Withdrawal marked as PAID successfully."}).encode("utf-8"),
            )

    # -------------------------------------------------------------------------
    # 9. RATES CONFIGURATION MODULE
    # -------------------------------------------------------------------------
    if section == "rates":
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

    # -------------------------------------------------------------------------
    # 10. SYSTEM SETTINGS MODULE
    # -------------------------------------------------------------------------
    if section == "settings":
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
                is_locked = set_svc.is_common_purchase_start_time_locked()
                raw_iso = set_svc.get_common_purchase_start_time_raw()
                parsed_dt = set_svc.get_common_purchase_start_time()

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
                if set_svc.is_common_purchase_start_time_locked():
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
                )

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
                        details={"iso_timestamp": set_svc.get_common_purchase_start_time_raw()},
                    )

                raw_iso = set_svc.get_common_purchase_start_time_raw()
                parsed_dt = set_svc.get_common_purchase_start_time()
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

            return (
                405,
                base_headers,
                json.dumps({
                    "ok": False,
                    "success": False,
                    "error": "method_not_allowed",
                    "message": f"Method '{norm_method}' not allowed on '{norm_path}'.",
                }).encode("utf-8"),
            )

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
