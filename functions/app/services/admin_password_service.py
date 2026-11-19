"""
PlayOrderBot — Second-Layer Admin Password Authentication Service.

Provides:
- Strong password hashing with Argon2id (and scrypt fallback)
- First-time atomic password setup
- Password strength validation (>= 12 chars, entropy, character classes, pattern rejection)
- Password change with reuse prevention
- Multi-tier brute-force protection with temporary lockouts (never permanent)
- Integration with SettingsService and FirestoreRepository for persistence
"""

import os
import hmac
import hashlib
import json
import secrets
import time
import re
import threading
import urllib.request
import logging
from typing import Optional, Tuple, Dict, Any

logger = logging.getLogger("PlayOrderBot.AdminPasswordService")

# Prefer Argon2id; fallback to standard library hashlib.scrypt
_HAS_ARGON2 = False
try:
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError, VerificationError
    _ARGON2_HASHER = PasswordHasher(
        time_cost=3,
        memory_cost=65536,
        parallelism=4,
        hash_len=32,
        salt_len=16,
    )
    _HAS_ARGON2 = True
except ImportError:
    _ARGON2_HASHER = None


def validate_password_strength(password: str) -> Tuple[bool, Optional[str]]:
    """
    Validates that a password satisfies second-layer admin security requirements:
    - At least 12 characters.
    - At most 128 characters.
    - Sufficient character variety (not repetitive).
    - Not an easily guessable or sequential pattern.
    - Contains characters from at least 3 classes (lowercase, uppercase, digit, symbol).
    """
    if not password or not isinstance(password, str):
        return False, "Password cannot be empty."

    if len(password) < 12:
        return False, "Password must be at least 12 characters long."

    if len(password) > 128:
        return False, "Password cannot exceed 128 characters."

    if len(set(password)) < 4:
        return False, "Password has too few unique characters (too repetitive)."

    norm = password.lower().strip()
    weak_patterns = {
        "password12345",
        "123456789012",
        "admin12345678",
        "adminadminadmin",
        "qwertyuiop12",
        "playorderbot123",
        "administrator123",
    }
    if norm in weak_patterns or norm.startswith("password123") or norm.startswith("adminadmin"):
        return False, "Password contains an easily guessable pattern or common sequence."

    classes = 0
    if re.search(r"[a-z]", password):
        classes += 1
    if re.search(r"[A-Z]", password):
        classes += 1
    if re.search(r"[0-9]", password):
        classes += 1
    if re.search(r"[^a-zA-Z0-9]", password):
        classes += 1

    if classes < 3:
        return False, "Password must include at least 3 of: lowercase, uppercase, numbers, symbols."

    return True, None


class PasswordRateLimiter:
    """
    In-memory rate limiter and brute-force lockout for Admin Password verification.
    Tracks failed attempts per Admin user ID.

    Lockout Schedule:
    - 1-4 failed attempts: Allowed immediately (no lockout).
    - 5 failed attempts: 60-second cooldown lockout.
    - 6 failed attempts: 300-second (5-minute) lockout.
    - 7+ failed attempts: 900-second (15-minute) lockout.

    Lockout is temporary (never permanent) to ensure administrators can recover access.
    Successful verification resets the counter.
    """

    def __init__(self):
        self._failed_attempts: Dict[str, int] = {}
        self._lockout_until: Dict[str, float] = {}
        self._lock = threading.Lock()

    def get_lockout_remaining(self, key: str, now_ts: Optional[float] = None) -> int:
        now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            until = self._lockout_until.get(str(key), 0.0)
            if until > now:
                return int(until - now)
            return 0

    def record_failure(self, key: str, now_ts: Optional[float] = None) -> int:
        """
        Records a failed verification attempt.
        Returns the number of lockout seconds if a threshold was crossed, or 0.
        """
        now = time.time() if now_ts is None else float(now_ts)
        k = str(key)
        with self._lock:
            attempts = self._failed_attempts.get(k, 0) + 1
            self._failed_attempts[k] = attempts

            lockout_sec = 0
            if attempts == 5:
                lockout_sec = 60
            elif attempts == 6:
                lockout_sec = 300
            elif attempts >= 7:
                lockout_sec = 900

            if lockout_sec > 0:
                self._lockout_until[k] = now + lockout_sec
                logger.warning(
                    "Brute-force lockout triggered for key=%s (attempts=%d, lockout=%ds)",
                    k,
                    attempts,
                    lockout_sec,
                )

            return lockout_sec

    def record_success(self, key: str) -> None:
        """Resets failed attempts and lockout on successful password verification."""
        k = str(key)
        with self._lock:
            self._failed_attempts.pop(k, None)
            self._lockout_until.pop(k, None)

    def reset(self) -> None:
        """Clears all rate-limiting state (testing / lifecycle)."""
        with self._lock:
            self._failed_attempts.clear()
            self._lockout_until.clear()


class DeliveryResult(tuple):
    """
    Two-tuple (success: bool, error_reason: Optional[str]) that is also truthy on success
    and falsy on failure for backwards-compatible boolean evaluations.
    """
    def __bool__(self) -> bool:
        return bool(self[0]) if len(self) > 0 else False


def send_telegram_recovery_code(
    admin_id: int,
    code: str,
    bot_token: Optional[str] = None,
) -> DeliveryResult:
    """
    Delivers a one-time password recovery code strictly to the authorized Admin's private Telegram chat.
    Enforces private chat delivery (chat_id > 0); rejects group or channel IDs.
    Returns DeliveryResult((True, None)) or DeliveryResult((False, error_reason)).
    Never logs the plaintext code.
    """
    try:
        aid = int(admin_id)
        if aid <= 0:
            logger.warning("Rejected recovery code delivery: Chat ID %s is not a Telegram private chat.", admin_id)
            return DeliveryResult((False, "invalid_chat_type"))
    except (ValueError, TypeError):
        return DeliveryResult((False, "invalid_chat_id"))

    message_text = (
        "🔐 *Admin Password Recovery*\n\n"
        "Your requested Admin Panel recovery code:\n\n"
        f"`{code}`\n\n"
        "This code expires in 10 minutes and can only be used once.\n\n"
        "If you did not request this code, ignore this message."
    )

    # 1. Try bot application coroutine if running
    try:
        from app.webhook import _bot_app, _run_coro
        if _bot_app is not None and hasattr(_bot_app, "bot") and _bot_app.bot:
            try:
                _run_coro(_bot_app.bot.send_message(chat_id=aid, text=message_text, parse_mode="Markdown"))
                return DeliveryResult((True, None))
            except Exception as exc:
                err_str = str(exc).lower()
                if "chat not found" in err_str or "blocked" in err_str or "not started" in err_str:
                    logger.warning("Telegram private chat not started for admin_id=%s: %s", aid, exc)
                    return DeliveryResult((False, "chat_not_started"))
                logger.debug("Direct bot application notification fallback: %s", exc)
    except Exception as exc:
        logger.debug("Direct bot application notification fallback: %s", exc)

    # 2. Try direct Telegram Bot API HTTPS call
    token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    if token:
        try:
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            payload = json.dumps({
                "chat_id": aid,
                "text": message_text,
                "parse_mode": "Markdown",
            }).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                if resp.status == 200:
                    return DeliveryResult((True, None))
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8").lower()
            except Exception:
                pass
            if exc.code in (400, 403) and ("chat not found" in err_body or "blocked" in err_body or "not started" in err_body):
                logger.warning("Telegram private chat not started for admin_id=%s: %s", aid, err_body)
                return DeliveryResult((False, "chat_not_started"))
            logger.warning("Telegram Bot API HTTP error for admin_id=%s (HTTP %s): %s", aid, exc.code, err_body)
            return DeliveryResult((False, "telegram_api_error"))
        except Exception as exc:
            err_str = str(exc).lower()
            if "chat not found" in err_str or "blocked" in err_str:
                return DeliveryResult((False, "chat_not_started"))
            logger.warning("Telegram Bot API recovery message delivery failed for admin_id=%s: %s", aid, exc)
            return DeliveryResult((False, "network_error"))

    logger.warning("Could not deliver recovery code: No Telegram Bot Token or running bot available.")
    return DeliveryResult((False, "no_bot_token"))


class AdminPasswordManager:
    """
    Manages second-layer Admin Panel password hashing, verification, setup, and changes.
    Persists the hash via FirestoreRepository, SettingsService, or in-memory fallback.
    """

    SETTING_KEY = "admin_password_hash"
    SETTING_UPDATED_AT_KEY = "admin_password_updated_at"

    def __init__(
        self,
        settings_service: Optional[Any] = None,
        firestore_repo: Optional[Any] = None,
    ):
        self.settings_service = settings_service
        self.firestore_repo = firestore_repo
        self._in_memory_hash: Optional[str] = None
        self._in_memory_updated_at: Optional[str] = None
        self.rate_limiter = PasswordRateLimiter()
        self._recovery_records: Dict[int, Dict[str, Any]] = {}
        self._recovery_cooldown: Dict[int, float] = {}
        self._lock = threading.RLock()

    def get_password_hash(self) -> Optional[str]:
        """Retrieves stored password hash without exposing it outside the service."""
        with self._lock:
            if self.firestore_repo is not None:
                try:
                    v = self.firestore_repo.get_setting(self.SETTING_KEY)
                    if v:
                        return str(v)
                except Exception as exc:
                    logger.debug("Firestore get_setting error: %s", exc)
            if self.settings_service is not None:
                try:
                    v = self.settings_service.get(self.SETTING_KEY)
                    if v:
                        return str(v)
                except Exception as exc:
                    logger.debug("SettingsService get error: %s", exc)
            return self._in_memory_hash

    def set_password_hash(self, hash_str: str, updated_by: str = "ADMIN") -> None:
        """Atomically stores password hash in persistence layers."""
        with self._lock:
            self._in_memory_hash = hash_str
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            self._in_memory_updated_at = now_iso
            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.set_setting(self.SETTING_KEY, hash_str, updated_by=updated_by)
                    self.firestore_repo.set_setting(self.SETTING_UPDATED_AT_KEY, now_iso, updated_by=updated_by)
                except Exception as exc:
                    logger.warning("Failed to persist password hash in Firestore: %s", exc)
            if self.settings_service is not None:
                try:
                    self.settings_service.set(self.SETTING_KEY, hash_str, updated_by=updated_by)
                    self.settings_service.set(self.SETTING_UPDATED_AT_KEY, now_iso, updated_by=updated_by)
                except Exception as exc:
                    logger.warning("Failed to persist password hash in SettingsService: %s", exc)

    def is_configured(self) -> bool:
        """Returns True if an admin password hash has been initialized."""
        return bool(self.get_password_hash())

    def hash_password(self, password: str) -> str:
        """Hashes password using Argon2id (or scrypt fallback)."""
        if _HAS_ARGON2 and _ARGON2_HASHER is not None:
            return _ARGON2_HASHER.hash(password)
        # Fallback to standard library scrypt
        salt = os.urandom(16)
        key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
        return f"scrypt$16384$8$1${salt.hex()}${key.hex()}"

    def verify_password(self, password: str) -> bool:
        """Verifies candidate password against stored hash using constant-time comparison."""
        stored = self.get_password_hash()
        if not stored:
            return False

        try:
            if stored.startswith("$argon2"):
                if _HAS_ARGON2 and _ARGON2_HASHER is not None:
                    return _ARGON2_HASHER.verify(stored, password)
                logger.error("Stored password is Argon2id but argon2-cffi is not available.")
                return False
            elif stored.startswith("scrypt$"):
                parts = stored.split("$")
                if len(parts) != 6:
                    return False
                n = int(parts[1])
                r = int(parts[2])
                p = int(parts[3])
                salt = bytes.fromhex(parts[4])
                expected_key = bytes.fromhex(parts[5])
                computed = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p)
                return hmac.compare_digest(computed, expected_key)
            return False
        except Exception:
            return False

    def set_initial_password(
        self,
        password: str,
        confirm_password: str,
        updated_by: str = "ADMIN",
    ) -> Tuple[bool, Optional[str]]:
        """
        Atomically initializes the admin password during first-time setup.
        Fails if password is already configured, passwords do not match, or password is weak.
        """
        if self.is_configured():
            return False, "password_already_configured"

        if password != confirm_password:
            return False, "passwords_do_not_match"

        val_ok, err_msg = validate_password_strength(password)
        if not val_ok:
            return False, err_msg

        hash_str = self.hash_password(password)
        self.set_password_hash(hash_str, updated_by=updated_by)
        logger.info("Admin password initialized successfully by %s.", updated_by)
        return True, None

    def change_password(
        self,
        current_password: str,
        new_password: str,
        confirm_password: str,
        updated_by: str = "ADMIN",
    ) -> Tuple[bool, Optional[str]]:
        """
        Atomically changes the admin password.
        Validates current password, checks that new password != current password,
        and enforces password policy on the new password.
        """
        if not self.is_configured():
            return False, "password_not_configured"

        if not self.verify_password(current_password):
            return False, "incorrect_current_password"

        if new_password != confirm_password:
            return False, "passwords_do_not_match"

        if new_password == current_password:
            return False, "password_reuse_not_allowed"

        val_ok, err_msg = validate_password_strength(new_password)
        if not val_ok:
            return False, err_msg

        hash_str = self.hash_password(new_password)
        self.set_password_hash(hash_str, updated_by=updated_by)
        logger.info("Admin password changed successfully by %s.", updated_by)
        return True, None

    def request_recovery_code(
        self,
        admin_id: int,
        bot_token: Optional[str] = None,
        now_ts: Optional[float] = None,
    ) -> Tuple[bool, Optional[str], int]:
        """
        Generates and delivers a single-use 6-digit recovery code to the admin's Telegram chat.
        Stores ONLY the SHA-256 hash with salt in memory and Firestore.
        Enforces a 60-second cooldown between requests.
        Returns: (success, error_code, retry_after)
        """
        if not admin_id or int(admin_id) <= 0:
            return False, "invalid_admin_id", 0

        now = time.time() if now_ts is None else float(now_ts)
        aid = int(admin_id)

        with self._lock:
            last_req = self._recovery_cooldown.get(aid, 0.0)
            if (now - last_req) < 60.0:
                retry_after = int(60.0 - (now - last_req))
                return False, "rate_limited", retry_after

            code = f"{secrets.randbelow(900000) + 100000:06d}"
            salt = secrets.token_hex(16)
            code_hash = hashlib.sha256(f"recovery:{code}:{salt}".encode("utf-8")).hexdigest()

            rec = {
                "admin_id": aid,
                "code_hash": code_hash,
                "salt": salt,
                "created_at": now,
                "expires_at": now + 600.0,  # 10 minutes
                "attempts": 0,
                "consumed": False,
                "recovery_token": None,
                "token_expires_at": None,
            }

            self._recovery_records[aid] = rec
            self._recovery_cooldown[aid] = now

        if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_recovery_code"):
            try:
                self.firestore_repo.save_admin_recovery_code(aid, rec)
            except Exception as exc:
                logger.warning("Failed to persist recovery record in Firestore: %s", exc)

        # Deliver to Telegram
        send_res = send_telegram_recovery_code(admin_id=aid, code=code, bot_token=bot_token)
        if isinstance(send_res, tuple):
            sent_ok, send_err = send_res
        else:
            sent_ok, send_err = bool(send_res), None

        if not sent_ok and send_err in ("chat_not_started", "invalid_chat_type"):
            with self._lock:
                self._recovery_records.pop(aid, None)
            if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_recovery_code"):
                try:
                    self.firestore_repo.delete_admin_recovery_code(aid)
                except Exception:
                    pass
            return False, send_err, 0

        logger.info("Generated one-time recovery code for admin_id=%s (expires in 10m).", aid)
        return True, None, 0

    def verify_recovery_code(
        self,
        admin_id: int,
        code: str,
        now_ts: Optional[float] = None,
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Verifies candidate recovery code against the stored hash.
        On success, consumes the code and issues a 5-minute single-use recovery token.
        Returns: (success, error_code, recovery_token)
        """
        if not admin_id or int(admin_id) <= 0 or not code:
            return False, "invalid_request", None

        now = time.time() if now_ts is None else float(now_ts)
        aid = int(admin_id)
        clean_code = str(code).strip()

        with self._lock:
            rec = self._recovery_records.get(aid)
            if rec is None and self.firestore_repo and hasattr(self.firestore_repo, "get_admin_recovery_code"):
                try:
                    loaded = self.firestore_repo.get_admin_recovery_code(aid)
                    if loaded and isinstance(loaded, dict):
                        rec = loaded
                        self._recovery_records[aid] = rec
                except Exception as exc:
                    logger.warning("Failed to load recovery record from Firestore: %s", exc)

            if not rec:
                return False, "invalid_or_expired_code", None

            if int(rec.get("attempts", 0)) >= 5:
                rec["consumed"] = True
                if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_recovery_code"):
                    try:
                        self.firestore_repo.save_admin_recovery_code(aid, rec)
                    except Exception:
                        pass
                return False, "too_many_failed_attempts", None

            if rec.get("consumed", False):
                return False, "code_already_used", None

            if now > float(rec.get("expires_at", 0.0)):
                return False, "code_expired", None

            cand_hash = hashlib.sha256(f"recovery:{clean_code}:{rec['salt']}".encode("utf-8")).hexdigest()
            if not hmac.compare_digest(cand_hash, str(rec["code_hash"])):
                new_attempts = int(rec.get("attempts", 0)) + 1
                rec["attempts"] = new_attempts
                if new_attempts >= 5:
                    rec["consumed"] = True
                    if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_recovery_code"):
                        try:
                            self.firestore_repo.save_admin_recovery_code(aid, rec)
                        except Exception:
                            pass
                    return False, "too_many_failed_attempts", None

                if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_recovery_code"):
                    try:
                        self.firestore_repo.save_admin_recovery_code(aid, rec)
                    except Exception:
                        pass
                return False, "invalid_code", None

            # Success! Mark code consumed and generate recovery_token
            recovery_token = secrets.token_urlsafe(32)
            rec["consumed"] = True
            rec["recovery_token"] = recovery_token
            rec["token_expires_at"] = now + 300.0  # 5 minutes to reset password

            if self.firestore_repo and hasattr(self.firestore_repo, "save_admin_recovery_code"):
                try:
                    self.firestore_repo.save_admin_recovery_code(aid, rec)
                except Exception:
                    pass

            logger.info("Recovery code verified for admin_id=%s. Issued reset ticket.", aid)
            return True, None, recovery_token

    def reset_password_with_recovery(
        self,
        admin_id: int,
        recovery_token_or_code: str,
        new_password: str,
        confirm_password: str,
        now_ts: Optional[float] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        Validates recovery token (or valid unconsumed code) and updates password hash.
        Fails if password is weak or passwords do not match.
        """
        if not admin_id or int(admin_id) <= 0 or not recovery_token_or_code:
            return False, "invalid_request"

        now = time.time() if now_ts is None else float(now_ts)
        aid = int(admin_id)
        ticket = str(recovery_token_or_code).strip()

        with self._lock:
            rec = self._recovery_records.get(aid)
            if rec is None and self.firestore_repo and hasattr(self.firestore_repo, "get_admin_recovery_code"):
                try:
                    loaded = self.firestore_repo.get_admin_recovery_code(aid)
                    if loaded and isinstance(loaded, dict):
                        rec = loaded
                        self._recovery_records[aid] = rec
                except Exception as exc:
                    logger.warning("Failed to load recovery record from Firestore: %s", exc)

            if not rec:
                return False, "invalid_recovery_ticket"

            # Check if ticket matches recovery_token
            valid_token = (
                rec.get("recovery_token")
                and hmac.compare_digest(str(rec["recovery_token"]), ticket)
                and now <= float(rec.get("token_expires_at", 0.0))
            )

            # Or check direct code fallback
            valid_code = False
            if not valid_token and len(ticket) == 6 and not rec.get("consumed", False) and now <= float(rec.get("expires_at", 0.0)):
                cand_hash = hashlib.sha256(f"recovery:{ticket}:{rec['salt']}".encode("utf-8")).hexdigest()
                valid_code = hmac.compare_digest(cand_hash, str(rec["code_hash"]))

            if not valid_token and not valid_code:
                return False, "invalid_recovery_ticket"

            if new_password != confirm_password:
                return False, "passwords_do_not_match"

            val_ok, err_msg = validate_password_strength(new_password)
            if not val_ok:
                return False, err_msg

            hash_str = self.hash_password(new_password)
            self.set_password_hash(hash_str, updated_by=f"recovery_{aid}")

            # Clear recovery record
            self._recovery_records.pop(aid, None)
            if self.firestore_repo and hasattr(self.firestore_repo, "delete_admin_recovery_code"):
                try:
                    self.firestore_repo.delete_admin_recovery_code(aid)
                except Exception:
                    pass

            self.rate_limiter.record_success(str(aid))
            logger.info("Admin password reset successfully via recovery for admin_id=%s.", aid)
            return True, None

    def reset_runtime(self) -> None:
        """Resets in-memory state and rate-limiting (for test isolation)."""
        with self._lock:
            self._in_memory_hash = None
            self._in_memory_updated_at = None
            self._recovery_records.clear()
            self._recovery_cooldown.clear()
            self.rate_limiter.reset()
