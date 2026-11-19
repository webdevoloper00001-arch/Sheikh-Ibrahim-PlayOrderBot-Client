"""
PlayOrderBot — Automated PII & Secret Sanitization Engine.

Recursively scrubs passwords, tokens, API keys, private keys, session secrets,
recovery codes, OTPs, and full financial/payment account identifiers from
audit logs, error payloads, and diagnostic traces before persistence.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - Zero external runtime dependencies.
    - Reusable across any microservice, bot harness, or cloud function.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Set, Union

REDACTED_MARKER = "[REDACTED]"

# Normalized (stripped of underscores, hyphens, and whitespace; lowercase) keys that must be completely redacted
SENSITIVE_KEY_PATTERNS: Set[str] = {
    # Passwords & Hashes
    "password",
    "pass",
    "pwd",
    "passwordhash",
    "passwd",
    "newpassword",
    "confirmpassword",
    "currentpassword",
    "oldpassword",
    "adminpassword",
    "userpassword",
    "passwordconfirmation",
    # Tokens & Secrets
    "token",
    "accesstoken",
    "refreshtoken",
    "authtoken",
    "bearertoken",
    "bottoken",
    "telegramtoken",
    "telegrambottoken",
    "secret",
    "sessionsecret",
    "cookiesecret",
    "secretkey",
    "apikey",
    "appsecret",
    "clientsecret",
    "jwt",
    "jwttoken",
    # Recovery & OTPs
    "recoverycode",
    "recoverytoken",
    "recoveryhash",
    "otp",
    "pin",
    "mfacode",
    "totp",
    "securitycode",
    "verificationcode",
    # Credentials & Private Keys
    "privatekey",
    "privatekeyid",
    "credentials",
    "credential",
    "serviceaccount",
    "authorization",
    "proxyauthorization",
    "xapikey",
}

# Financial keys requiring safe reference masking (retaining only last 4 characters)
FINANCIAL_ACCOUNT_KEYS: Set[str] = {
    "accountnumber",
    "bankaccountnumber",
    "bankaccount",
    "walletnumber",
    "defaultwalletnumber",
    "recipientwallet",
    "recipientwalletnumber",
    "recipientaccount",
    "recipientaccountnumber",
    "cardnumber",
    "phonenumber",
    "mobilenumber",
    "bkashaccount",
    "bkashnumber",
    "nagadaccount",
    "nagadnumber",
    "rocketaccount",
    "rocketnumber",
    "upayaccount",
    "upaynumber",
    "cryptowallet",
    "walletaddress",
    "paymentaccount",
    "paymentaccountnumber",
}

# Regex for detecting raw credentials embedded inside freeform strings
BEARER_REGEX = re.compile(r"(Bearer\s+)[A-Za-z0-9\-_.]+", re.IGNORECASE)
PRIVATE_KEY_REGEX = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")
TELEGRAM_BOT_TOKEN_REGEX = re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{35}\b")


def _normalize_key(key: Any) -> str:
    """Normalizes key string for uniform matching against sensitive patterns."""
    s = str(key or "").strip().lower()
    return re.sub(r"[_\-\s]+", "", s)


def is_financial_account_key(norm_k: str) -> bool:
    """
    Determines whether a normalized key represents a sensitive financial/payment account identifier.
    Excludes non-sensitive operational metadata like amount, status, method, reference, and channel.
    """
    if not norm_k:
        return False

    # 1. Direct fast set check
    if norm_k in FINANCIAL_ACCOUNT_KEYS:
        return True

    # 2. Exclude safe metadata keywords
    if any(s in norm_k for s in ("amount", "method", "channel", "provider", "reference", "status", "currency", "type")):
        return False
    if norm_k.endswith(("summary", "note", "date", "count", "counts")) and not norm_k.endswith(("account", "accountnumber")):
        return False

    # 3. Provider-specific payment identifiers (bKash, Nagad, Rocket, Upay, etc.)
    if any(p in norm_k for p in ("bkash", "nagad", "rocket", "upay")):
        if any(term in norm_k for term in ("account", "number", "wallet", "no", "phone")):
            return True
        return False

    # 4. General account / wallet number suffixes
    if any(norm_k.endswith(suffix) for suffix in (
        "accountnumber", "walletnumber", "bankaccount", "cardnumber",
        "phonenumber", "mobilenumber", "walletaddress", "cryptowallet",
        "account", "recipientwallet", "recipientaccount",
    )):
        return True

    return False


def mask_payment_account(account_str: Any) -> str:
    """
    Masks payment or wallet account string, revealing only the last 4 characters.
    e.g. '01712345678' -> '***5678', '12345' -> '***2345', '1234' -> '****'.
    Preserves already-masked values.
    """
    if account_str is None:
        return ""
    s = str(account_str).strip()
    if not s:
        return ""
    if "*" in s:
        return s
    if len(s) <= 4:
        return "****"
    return f"***{s[-4:]}"


def sanitize_audit_data(data: Any, max_depth: int = 10) -> Any:
    """
    Recursively scrubs PII and sensitive credentials from nested structures.
    Preserves non-sensitive data, amounts, entity IDs, timestamps, and status flags.
    """
    if max_depth <= 0:
        return REDACTED_MARKER

    if isinstance(data, dict):
        sanitized_dict: Dict[str, Any] = {}
        for k, v in data.items():
            norm_k = _normalize_key(k)

            # 1. Complete redaction for credentials, passwords, and tokens
            if norm_k in SENSITIVE_KEY_PATTERNS or any(p in norm_k for p in ("password", "secret", "token", "recoverycode")):
                sanitized_dict[k] = REDACTED_MARKER

            # 2. Financial account masking
            elif is_financial_account_key(norm_k):
                if isinstance(v, (str, int)):
                    sanitized_dict[k] = mask_payment_account(v)
                else:
                    sanitized_dict[k] = sanitize_audit_data(v, max_depth - 1)

            # 3. Recursive inspection of nested values
            else:
                sanitized_dict[k] = sanitize_audit_data(v, max_depth - 1)

        return sanitized_dict

    elif isinstance(data, (list, tuple, set)):
        res = [sanitize_audit_data(item, max_depth - 1) for item in data]
        if isinstance(data, tuple):
            return tuple(res)
        if isinstance(data, set):
            return set(res)
        return res

    elif isinstance(data, str):
        s = data.strip()
        # If string contains serialized JSON, recursively parse and sanitize
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                parsed = json.loads(s)
                sanitized_parsed = sanitize_audit_data(parsed, max_depth - 1)
                return json.dumps(sanitized_parsed)
            except Exception:
                pass

        # String-level scrubbing of known pattern leaks
        cleaned = BEARER_REGEX.sub(r"\1" + REDACTED_MARKER, data)
        cleaned = PRIVATE_KEY_REGEX.sub(REDACTED_MARKER, cleaned)
        cleaned = TELEGRAM_BOT_TOKEN_REGEX.sub(REDACTED_MARKER, cleaned)
        return cleaned

    # Return safe primitives (int, float, bool, None) directly
    return data
