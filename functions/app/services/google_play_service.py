"""
Google Play Developer API Purchase Verification Service.
Enforces strict package allowlisting, official Android Publisher API v3 purchase verification,
typed error classification, token hashing, and secret protection.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import socket
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple, Union

try:
    from google.oauth2 import service_account
    from googleapiclient.discovery import Resource, build
    from googleapiclient.errors import HttpError
except ImportError:
    service_account = None
    Resource = None
    build = None
    HttpError = Exception

logger = logging.getLogger("PlayOrderBot.Services.GooglePlay")

SCOPES = ["https://www.googleapis.com/auth/androidpublisher"]

# Global lock & pacing timestamp to serialize all googleapiclient / httplib2 / OpenSSL calls
# across threads and prevent C-level heap corruption (_ssl.c / free(): corrupted unsorted chunks).
_GLOBAL_GP_API_LOCK = threading.RLock()
_LAST_GP_API_CALL_TS: float = 0.0


class VerificationStatus(str, Enum):
    VERIFIED = "VERIFIED"
    INVALID_PURCHASE = "INVALID_PURCHASE"
    PURCHASE_PENDING = "PURCHASE_PENDING"
    PURCHASE_CANCELED = "PURCHASE_CANCELED"
    RETRYABLE_ERROR = "RETRYABLE_ERROR"
    UNSUPPORTED_PRODUCT = "UNSUPPORTED_PRODUCT"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"


@dataclass(frozen=True)
class VerificationResult:
    """Strongly typed result from Google Play purchase verification."""
    status: VerificationStatus
    message: str
    order_id: Optional[str] = None
    purchase_time_millis: Optional[str] = None
    purchase_state: Optional[int] = None
    consumption_state: Optional[int] = None
    acknowledgement_state: Optional[int] = None
    sanitized_details: Optional[Dict[str, Any]] = None
    package_name: Optional[str] = None
    product_id: Optional[str] = None
    purchase_token: Optional[str] = None
    order_state: Optional[str] = None
    list_price: Optional[Decimal] = None
    total_price: Optional[Decimal] = None
    currency: Optional[str] = None


def hash_token(token: str) -> str:
    """Computes a SHA-256 hash of the purchase token for safe storage and replay protection."""
    if not token:
        return ""
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


def mask_token(token: str) -> str:
    """Masks purchase token to prevent credential leakage in logs."""
    cleaned = token.strip()
    if len(cleaned) <= 10:
        return "***"
    return f"{cleaned[:6]}...{cleaned[-4:]}"


def _parse_service_account_json(raw_value: Any) -> Optional[Dict[str, Any]]:
    """
    Parses Google Service Account JSON from a dict, raw JSON string, or base64-encoded JSON string.
    Normalizes escaped newlines in private_key. Returns None if invalid or empty.
    """
    if raw_value is None:
        return None
    parsed: Any = None
    if isinstance(raw_value, dict):
        parsed = dict(raw_value)
    elif isinstance(raw_value, (bytes, bytearray)):
        raw_value = raw_value.decode("utf-8", errors="ignore")
    if isinstance(raw_value, str):
        s = raw_value.strip()
        if not s:
            return None
        try:
            parsed = json.loads(s)
        except Exception:
            try:
                decoded = base64.b64decode(s).decode("utf-8", errors="strict").strip()
                parsed = json.loads(decoded)
            except Exception:
                return None
    if not isinstance(parsed, dict):
        return None
    if not (parsed.get("client_email") or parsed.get("private_key") or parsed.get("type")):
        return None
    if isinstance(parsed.get("private_key"), str):
        parsed["private_key"] = parsed["private_key"].replace("\\n", "\n")
    return parsed


class GooglePlayService:
    """Service wrapper for Google Play Developer API (Android Publisher v3)."""

    def __init__(
        self,
        service_account_path: Optional[Path] = None,
        service_account_info: Optional[Dict[str, Any]] = None,
        owned_packages: Optional[Set[str]] = None,
        allowed_skus: Optional[Set[str]] = None,
        service_client: Optional[Resource] = None,
        credential_source: Optional[str] = None,
        request_timeout: float = 5.0,
        firestore_repo: Optional[Any] = None,
        settings_service: Optional[Any] = None,
        retry_delays: Tuple[float, ...] = (0.4, 1.0),
    ) -> None:
        self.service_account_path = Path(service_account_path) if service_account_path else None
        self.service_account_info = _parse_service_account_json(service_account_info) if service_account_info is not None else None
        self.owned_packages = {p.strip() for p in owned_packages if p.strip()} if owned_packages else set()
        self.allowed_skus = {s.strip() for s in allowed_skus if s.strip()} if allowed_skus else set()
        self._client: Optional[Resource] = service_client
        self._injected_client: bool = service_client is not None
        self._credential_source = credential_source
        self.request_timeout = max(1.0, float(request_timeout))
        self.firestore_repo = firestore_repo
        self.settings_service = settings_service
        self.retry_delays = tuple(float(d) for d in retry_delays) if retry_delays is not None else (0.4, 1.0)
        self._client_lock = threading.Lock()
        self._api_semaphore = threading.BoundedSemaphore(1)

    def _execute_serialized(self, request_builder: Any) -> Any:
        """Executes a Google Play API request strictly serialized across all threads."""
        global _LAST_GP_API_CALL_TS
        with _GLOBAL_GP_API_LOCK:
            with self._api_semaphore:
                if not getattr(self, "_injected_client", False):
                    now = time.monotonic()
                    gap = 0.3 - (now - _LAST_GP_API_CALL_TS)
                    if gap > 0:
                        time.sleep(gap)
                try:
                    return request_builder().execute()
                finally:
                    if not getattr(self, "_injected_client", False):
                        _LAST_GP_API_CALL_TS = time.monotonic()

    def _resolve_effective_credentials(self) -> Tuple[Optional[Dict[str, Any]], Optional[Path], str]:
        """
        Resolves Google Service Account credentials in priority order:
        1. In-memory self.service_account_info or env GOOGLE_SERVICE_ACCOUNT_JSON (raw JSON or base64),
        2. File path in self.service_account_path, env GOOGLE_APPLICATION_CREDENTIALS, or local service_account.json / credentials.json,
        3. Stored JSON in SQLite settings / Bot Settings (google_service_account_json / google_play_service_account_json).
        """
        if self.service_account_info is not None:
            return dict(self.service_account_info), None, "JSON environment variable"

        env_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        if env_json:
            parsed_env = _parse_service_account_json(env_json)
            if parsed_env is not None:
                return parsed_env, None, "GOOGLE_SERVICE_ACCOUNT_JSON"

        candidate_paths: List[Path] = []
        if self.service_account_path is not None:
            candidate_paths.append(self.service_account_path)
        env_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        if env_path and env_path.strip():
            candidate_paths.append(Path(env_path.strip()))
        for local_name in ("service_account.json", "credentials.json"):
            candidate_paths.append(Path(local_name))

        for p in candidate_paths:
            try:
                if p.is_file():
                    return None, p, "file"
            except OSError:
                continue

        # 3. SQLite settings / Admin Panel Bot Settings fallback
        for key_name in ("google_service_account_json", "google_play_service_account_json"):
            raw_setting = None
            if self.settings_service is not None and hasattr(self.settings_service, "get"):
                try:
                    raw_setting = self.settings_service.get(key_name)
                except Exception:
                    raw_setting = None
            if not raw_setting and self.firestore_repo is not None and hasattr(self.firestore_repo, "get_setting"):
                try:
                    raw_setting = self.firestore_repo.get_setting(key_name)
                except Exception:
                    raw_setting = None
            if raw_setting:
                parsed_set = _parse_service_account_json(raw_setting)
                if parsed_set is not None:
                    return parsed_set, None, "settings"

        return None, None, "missing"

    @property
    def credential_source(self) -> str:
        """Safe diagnostic identifying which credential source is selected."""
        if self._credential_source:
            return self._credential_source
        if self._client is not None:
            return "injected_client"
        _, _, src = self._resolve_effective_credentials()
        return src

    def get_health_status(self) -> Dict[str, Any]:
        """Safe non-secret diagnostic report for Admin Panel Bot Settings."""
        src = self.credential_source
        return {
            "configured": src != "missing",
            "credential_source": src,
            "owned_packages_count": len(self.owned_packages),
            "client_ready": self._client is not None or src != "missing",
        }

    def _reset_client(self) -> None:
        """Clears cached HTTP/API client so subsequent retry builds a fresh TLS transport and OAuth token."""
        if self._injected_client:
            return
        with self._client_lock:
            self._client = None

    def is_owned_package(self, package_name: str) -> bool:
        """Checks if a given package belongs to the verified owned-app allowlist."""
        if not package_name:
            return False
        return package_name.strip() in self.owned_packages

    def is_allowed_sku(self, sku: str) -> bool:
        """Checks if SKU is in the allowed SKU allowlist (if configured)."""
        if not self.allowed_skus:
            return True  # If no specific SKU list configured, any SKU under owned package is acceptable
        return sku.strip() in self.allowed_skus

    def has_credentials(self) -> bool:
        """Checks if service account credentials file exists, JSON info provided, or client is already injected."""
        return self.credential_source != "missing"

    def _get_client(self) -> Resource:
        """Instantiates and caches the Google Play API client safely with bounded request timeouts."""
        if self._client is not None:
            return self._client

        with self._client_lock:
            if self._client is not None:
                return self._client

            credentials = None
            eff_info, eff_path, eff_src = self._resolve_effective_credentials()

            if eff_info is not None:
                try:
                    info_copy = dict(eff_info)
                    if "private_key" in info_copy and isinstance(info_copy["private_key"], str):
                        info_copy["private_key"] = info_copy["private_key"].replace("\\n", "\n")
                    credentials = service_account.Credentials.from_service_account_info(
                        info_copy, scopes=SCOPES
                    )
                    logger.info("Initializing Google Play API client from %s.", eff_src)
                except Exception as exc:
                    logger.error("Configuration Error: Failed to initialize credentials from %s: %s", eff_src, type(exc).__name__)
                    raise ValueError("Invalid Google service account JSON credential data.") from exc
            elif eff_path is not None:
                if not eff_path.exists():
                    raise FileNotFoundError(
                        f"Google service account key file not found at: {eff_path}"
                    )
                try:
                    credentials = service_account.Credentials.from_service_account_file(
                        str(eff_path), scopes=SCOPES
                    )
                    logger.info("Initializing Google Play API client from file at: %s", eff_path.name)
                except Exception as exc:
                    logger.error("Configuration Error: Failed to read Google service account file: %s", type(exc).__name__)
                    raise ValueError("Invalid Google service account credential file.") from exc
            else:
                raise FileNotFoundError("No Google service account credential file or JSON info provided.")

            build_kwargs: Dict[str, Any] = {"cache_discovery": False}
            cred_cls = getattr(service_account, "Credentials", None) if service_account is not None else None
            if isinstance(cred_cls, type) and isinstance(credentials, cred_cls):
                try:
                    import httplib2
                    import google_auth_httplib2
                    authed_http = google_auth_httplib2.AuthorizedHttp(
                        credentials,
                        http=httplib2.Http(timeout=self.request_timeout),
                    )
                    build_kwargs["http"] = authed_http
                except Exception:
                    build_kwargs["credentials"] = credentials
            else:
                build_kwargs["credentials"] = credentials

            self._client = build("androidpublisher", "v3", **build_kwargs)
            return self._client

    def verify_product_purchase(
        self,
        package_name: str,
        product_id: str,
        purchase_token: str,
        expected_order_id: Optional[str] = None,
    ) -> VerificationResult:
        """
        Authoritatively verifies an in-app product purchase using Google Play Developer API.
        Enforces package ownership, valid purchase tokens, and state checking.
        """
        pkg = package_name.strip()
        sku = product_id.strip()
        tok = purchase_token.strip()

        # 1. Package Ownership Guard (Fail Closed)
        if not self.is_owned_package(pkg):
            logger.info("Package '%s' is not in the owned-app allowlist. Rejecting auto-verification.", pkg)
            return VerificationResult(
                status=VerificationStatus.UNSUPPORTED_PRODUCT,
                message=f"Package '{pkg}' is not registered in the owner's Google Play Console allowlist.",
            )

        # 2. SKU Guard (Fail Closed if allowlist active)
        if not self.is_allowed_sku(sku):
            logger.info("SKU '%s' is not in the approved SKU allowlist for package '%s'.", sku, pkg)
            return VerificationResult(
                status=VerificationStatus.UNSUPPORTED_PRODUCT,
                message=f"Product SKU '{sku}' is not authorized for automatic verification.",
            )

        # 3. Parameter Validation
        if not tok:
            return VerificationResult(
                status=VerificationStatus.INVALID_PURCHASE,
                message="Purchase token is missing or empty.",
            )

        # 4. Invoke Google Play API Client
        if not self.has_credentials():
            logger.info("Google Play service account credentials not configured (source: %s). Auto-verification unavailable.", self.credential_source)
            return VerificationResult(
                status=VerificationStatus.CONFIGURATION_ERROR,
                message="Google Play service account credentials not configured on server.",
            )

        try:
            client = self._get_client()
        except (FileNotFoundError, ValueError) as exc:
            logger.error("Configuration Error: Service account credentials missing or invalid: %s", exc)
            return VerificationResult(
                status=VerificationStatus.CONFIGURATION_ERROR,
                message="Google Play service account credentials not configured on server.",
            )
        except Exception as exc:
            logger.error("Configuration Error: Failed to initialize Google Play API client: %s", exc)
            return VerificationResult(
                status=VerificationStatus.CONFIGURATION_ERROR,
                message="Failed to initialize Google Play client.",
            )

        masked_tok = mask_token(tok)
        logger.info(
            "Calling Google Play purchases.products.get for package=%s, sku=%s, token=%s",
            pkg, sku, masked_tok,
        )

        try:
            response = self._execute_serialized(
                lambda: client.purchases().products().get(
                    packageName=pkg,
                    productId=sku,
                    token=tok,
                )
            )
        except HttpError as err:
            status_code = err.resp.status
            logger.warning(
                "Google Play API HttpError [%s] for package=%s, sku=%s: %s",
                status_code, pkg, sku, err._get_reason(),
            )
            # 400 or 404: The token is not found or malformed for this package/SKU
            if status_code in (400, 404):
                return VerificationResult(
                    status=VerificationStatus.INVALID_PURCHASE,
                    message="Google Play reported this purchase token as invalid or not found.",
                )
            # 401 or 403: Service account permission denied (e.g. not linked in console or lacks financial access)
            elif status_code in (401, 403):
                return VerificationResult(
                    status=VerificationStatus.CONFIGURATION_ERROR,
                    message="Service account lacks Google Play Console permissions for this application.",
                )
            # 429 or 5xx: Rate limits or temporary Google outage
            elif status_code == 429 or status_code >= 500:
                return VerificationResult(
                    status=VerificationStatus.RETRYABLE_ERROR,
                    message=f"Temporary Google API issue (HTTP {status_code}). Please retry or await manual review.",
                )
            else:
                return VerificationResult(
                    status=VerificationStatus.RETRYABLE_ERROR,
                    message=f"Unexpected Google API response (HTTP {status_code}).",
                )
        except (socket.timeout, TimeoutError) as err:
            logger.warning("Google Play API timeout for package=%s, sku=%s: %s", pkg, sku, err)
            return VerificationResult(
                status=VerificationStatus.RETRYABLE_ERROR,
                message="Google Play API timed out. Purchase safely retained for retry.",
            )
        except Exception as err:
            logger.error("Unexpected error during Google Play verification: %s", err, exc_info=True)
            return VerificationResult(
                status=VerificationStatus.RETRYABLE_ERROR,
                message=f"Network or connection error connecting to Google Play: {type(err).__name__}",
            )

        # 5. Authoritative Response Evaluation
        api_order_id = response.get("orderId")
        purchase_state = response.get("purchaseState")  # 0: Purchased, 1: Canceled, 2: Pending
        consumption_state = response.get("consumptionState")  # 0: Yet to consume, 1: Consumed
        ack_state = response.get("acknowledgementState")  # 0: Yet to ack, 1: Acknowledged
        purchase_time = response.get("purchaseTimeMillis")

        sanitized_details = {
            "order_id": api_order_id,
            "purchase_state": purchase_state,
            "consumption_state": consumption_state,
            "acknowledgement_state": ack_state,
            "purchase_time_millis": purchase_time,
            "region_code": response.get("regionCode"),
            "purchase_type": response.get("purchaseType"),
        }

        # Check Order ID match if caller supplied expected GPA ID
        if expected_order_id and api_order_id:
            norm_expected = expected_order_id.strip().upper()
            norm_actual = api_order_id.strip().upper()
            if norm_expected != norm_actual:
                logger.warning(
                    "Order ID mismatch: expected=%s, authoritative=%s",
                    norm_expected, norm_actual,
                )
                return VerificationResult(
                    status=VerificationStatus.INVALID_PURCHASE,
                    message=f"Order ID mismatch: expected '{norm_expected}', but token belongs to '{norm_actual}'.",
                    order_id=api_order_id,
                    purchase_state=purchase_state,
                    sanitized_details=sanitized_details,
                )

        # Evaluate Purchase State
        if purchase_state == 0:
            logger.info("Purchase VERIFIED successfully: orderId=%s, state=%s", api_order_id, purchase_state)
            return VerificationResult(
                status=VerificationStatus.VERIFIED,
                message="Purchase successfully verified by Google Play Developer API.",
                order_id=api_order_id,
                purchase_time_millis=purchase_time,
                purchase_state=purchase_state,
                consumption_state=consumption_state,
                acknowledgement_state=ack_state,
                sanitized_details=sanitized_details,
            )
        elif purchase_state == 1:
            logger.warning("Purchase CANCELED on Google Play: orderId=%s", api_order_id)
            return VerificationResult(
                status=VerificationStatus.PURCHASE_CANCELED,
                message="Google Play reported this purchase as canceled.",
                order_id=api_order_id,
                purchase_state=purchase_state,
                sanitized_details=sanitized_details,
            )
        elif purchase_state == 2:
            logger.info("Purchase PENDING on Google Play: orderId=%s", api_order_id)
            return VerificationResult(
                status=VerificationStatus.PURCHASE_PENDING,
                message="Purchase is currently pending in Google Play (payment not finalized).",
                order_id=api_order_id,
                purchase_state=purchase_state,
                sanitized_details=sanitized_details,
            )
        else:
            logger.warning("Unknown purchase state '%s' from Google Play", purchase_state)
            return VerificationResult(
                status=VerificationStatus.INVALID_PURCHASE,
                message=f"Unknown purchase state '{purchase_state}' reported by Google Play.",
                order_id=api_order_id,
                purchase_state=purchase_state,
                sanitized_details=sanitized_details,
            )

    def acknowledge_purchase(
        self,
        package_name: str,
        product_id: str,
        purchase_token: str,
        developer_payload: Optional[str] = None,
    ) -> bool:
        """
        Explicit acknowledgement for non-consumable in-app products.
        Kept separate from auto-verification to avoid interfering with client app fulfillment.
        """
        if not self.is_owned_package(package_name):
            return False

        try:
            client = self._get_client()
            body: Dict[str, Any] = {}
            if developer_payload:
                body["developerPayload"] = developer_payload
            self._execute_serialized(
                lambda: client.purchases().products().acknowledge(
                    packageName=package_name.strip(),
                    productId=product_id.strip(),
                    token=purchase_token.strip(),
                    body=body,
                )
            )
            logger.info("Successfully acknowledged purchase for package=%s, sku=%s", package_name, product_id)
            return True
        except Exception as exc:
            logger.error("Failed to acknowledge purchase for package=%s, sku=%s: %s", package_name, product_id, exc)
            return False

    def consume_purchase(
        self,
        package_name: str,
        product_id: str,
        purchase_token: str,
    ) -> bool:
        """
        Explicit consumption for consumable in-app products.
        Kept separate from auto-verification to avoid premature consumption.
        """
        if not self.is_owned_package(package_name):
            return False

        try:
            client = self._get_client()
            self._execute_serialized(
                lambda: client.purchases().products().consume(
                    packageName=package_name.strip(),
                    productId=product_id.strip(),
                    token=purchase_token.strip(),
                )
            )
            logger.info("Successfully consumed purchase for package=%s, sku=%s", package_name, product_id)
            return True
        except Exception as exc:
            logger.error("Failed to consume purchase for package=%s, sku=%s: %s", package_name, product_id, exc)
            return False

    @staticmethod
    def detect_refund_in_order_response(response: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
        """
        Inspects a Google Play Monetization Orders API (orders.get) response for any refund or
        cancellation/voided indicator across top-level state, refundDetails, orderHistory events,
        totalRefundedAmount, and per-line-item refund details.
        Returns: (is_refunded: bool, reason: str)
        """
        if not isinstance(response, dict):
            return False, ""

        state_upper = str(response.get("state") or "").strip().upper()
        if state_upper in ("REFUNDED", "PARTIALLY_REFUNDED", "PENDING_REFUND", "VOIDED"):
            return True, f"Google Play order state is {state_upper}"

        if response.get("refundDetails"):
            return True, "Google Play order contains refundDetails"

        order_history = response.get("orderHistory")
        if isinstance(order_history, dict):
            if order_history.get("refundEvents"):
                return True, "Google Play orderHistory contains refundEvents"
            if order_history.get("partialRefundEvents"):
                return True, "Google Play orderHistory contains partialRefundEvents"
            if order_history.get("cancellationEvent"):
                return True, "Google Play orderHistory contains cancellationEvent"

        for amt_key in ("totalRefundedAmount", "refundedAmount"):
            amt_obj = response.get(amt_key)
            if isinstance(amt_obj, dict):
                try:
                    units = int(amt_obj.get("units") or 0)
                    nanos = int(amt_obj.get("nanos") or 0)
                    if units > 0 or nanos > 0:
                        return True, f"Google Play order has positive {amt_key}"
                except (ValueError, TypeError):
                    pass

        line_items = response.get("lineItems") or []
        if isinstance(line_items, list):
            for idx, item in enumerate(line_items):
                if not isinstance(item, dict):
                    continue
                if item.get("refundDetails"):
                    return True, f"Google Play lineItem[{idx}] contains refundDetails"
                li_state = str(item.get("state") or "").strip().upper()
                if li_state in ("REFUNDED", "PARTIALLY_REFUNDED", "PENDING_REFUND", "VOIDED"):
                    return True, f"Google Play lineItem[{idx}] state is {li_state}"

        return False, ""

    _order_lookup_cache: Dict[str, Tuple[float, VerificationResult]] = {}

    def verify_order_by_id(
        self,
        order_id: str,
        package_name: Optional[str] = None,
        bypass_cache: bool = False,
        cache_ttl_seconds: float = 300.0,
    ) -> VerificationResult:
        """
        Authoritatively looks up and verifies an order using Google Play Developer API orders.get.
        Iterates through configured owned packages if package_name is not explicitly provided.
        Validates order existence, state (settled PROCESSED vs CANCELED/PENDING/REFUNDED),
        package ownership, SKU allowlist (if configured), and verifies purchase token when present.
        """
        if not order_id:
            return VerificationResult(
                status=VerificationStatus.INVALID_PURCHASE,
                message="Google Play Order ID is missing or empty.",
            )

        norm_id = order_id.strip().upper()
        if not norm_id.startswith("GPA.") and re.match(r"^\d{4}-\d{4}-\d{4}-\d{5}(?:\.\.\d+)?$", norm_id):
            norm_id = f"GPA.{norm_id}"

        import time as _time
        cache_key = f"{norm_id}:{(package_name or '').strip()}"
        if not bypass_cache and cache_ttl_seconds > 0:
            cached_entry = self._order_lookup_cache.get(cache_key)
            if cached_entry is not None:
                c_ts, c_res = cached_entry
                if (_time.time() - c_ts) < float(cache_ttl_seconds):
                    return c_res

        # 1. Determine candidate packages to query
        if package_name:
            pkg = package_name.strip()
            if not self.is_owned_package(pkg):
                logger.info("Package '%s' is not in owned allowlist.", pkg)
                return VerificationResult(
                    status=VerificationStatus.UNSUPPORTED_PRODUCT,
                    message=f"Package '{pkg}' is not registered in the owner's Google Play Console allowlist.",
                    order_id=norm_id,
                )
            candidates = [pkg]
        else:
            candidates = list(self.owned_packages)
            if not candidates:
                logger.error("No owned packages configured in GOOGLE_PLAY_OWNED_PACKAGES.")
                return VerificationResult(
                    status=VerificationStatus.CONFIGURATION_ERROR,
                    message="Server configuration error: No owned Google Play packages configured.",
                    order_id=norm_id,
                )

        # 2. Initialize Google Play API client
        if not self.has_credentials():
            logger.info("Google Play service account credentials not configured (source: %s). Auto-verification unavailable.", self.credential_source)
            return VerificationResult(
                status=VerificationStatus.CONFIGURATION_ERROR,
                message="Google Play service account credentials not configured on server.",
                order_id=norm_id,
            )

        try:
            client = self._get_client()
        except (FileNotFoundError, ValueError) as exc:
            logger.error("Configuration Error: Service account credentials missing or invalid: %s", exc)
            return VerificationResult(
                status=VerificationStatus.CONFIGURATION_ERROR,
                message="Google Play service account credentials not configured on server.",
                order_id=norm_id,
            )
        except Exception as exc:
            logger.error("Configuration Error: Failed to initialize Google Play API client: %s", exc)
            return VerificationResult(
                status=VerificationStatus.CONFIGURATION_ERROR,
                message="Failed to initialize Google Play client.",
                order_id=norm_id,
            )

        # 3. Query orders.get across candidate packages with automatic retry + transport re-init
        response = None
        matched_pkg = None
        last_error_code = None
        max_attempts = len(self.retry_delays) + 1

        for candidate_pkg in candidates:
            logger.info("Calling Google Play orders.get for package=%s, orderId=%s", candidate_pkg, norm_id)
            not_found_in_pkg = False
            for attempt in range(1, max_attempts + 1):
                try:
                    active_client = self._get_client()
                    res = self._execute_serialized(
                        lambda: active_client.orders().get(
                            packageName=candidate_pkg,
                            orderId=norm_id,
                        )
                    )
                    response = res
                    matched_pkg = candidate_pkg
                    break
                except HttpError as err:
                    status_code = getattr(getattr(err, "resp", None), "status", None) or 500
                    last_error_code = status_code
                    err_reason = err._get_reason() if hasattr(err, "_get_reason") else str(err)
                    logger.warning(
                        "Google Play orders.get HttpError [%s] (attempt %d/%d) for package=%s, orderId=%s: %s",
                        status_code, attempt, max_attempts, candidate_pkg, norm_id, err_reason,
                    )
                    if status_code in (400, 404):
                        not_found_in_pkg = True
                        break
                    elif status_code == 401 and attempt < max_attempts:
                        # OAuth token refresh retry
                        self._reset_client()
                        delay = self.retry_delays[attempt - 1]
                        if delay > 0:
                            time.sleep(delay)
                        continue
                    elif status_code in (401, 403):
                        logger.error(
                            "Google Play permission error [HTTP %s] for package=%s, orderId=%s: %s",
                            status_code, candidate_pkg, norm_id, err_reason,
                        )
                        return VerificationResult(
                            status=VerificationStatus.CONFIGURATION_ERROR,
                            message="Service account lacks Google Play Console permissions to query orders. Financial permission ('View financial data') is required.",
                            order_id=norm_id,
                            package_name=candidate_pkg,
                        )
                    elif status_code == 429 or status_code >= 500:
                        if attempt < max_attempts:
                            self._reset_client()
                            delay = self.retry_delays[attempt - 1]
                            if delay > 0:
                                time.sleep(delay)
                            continue
                        return VerificationResult(
                            status=VerificationStatus.RETRYABLE_ERROR,
                            message=f"Temporary Google API issue (HTTP {status_code}). Please retry or await manual review.",
                            order_id=norm_id,
                            package_name=candidate_pkg,
                        )
                    else:
                        return VerificationResult(
                            status=VerificationStatus.RETRYABLE_ERROR,
                            message=f"Unexpected Google API response (HTTP {status_code}).",
                            order_id=norm_id,
                            package_name=candidate_pkg,
                        )
                except (socket.timeout, TimeoutError) as err:
                    logger.warning(
                        "Google Play orders.get timeout (attempt %d/%d) for package=%s, orderId=%s: %s",
                        attempt, max_attempts, candidate_pkg, norm_id, err,
                    )
                    if attempt < max_attempts:
                        self._reset_client()
                        delay = self.retry_delays[attempt - 1]
                        if delay > 0:
                            time.sleep(delay)
                        continue
                    return VerificationResult(
                        status=VerificationStatus.RETRYABLE_ERROR,
                        message="Google Play API timed out while querying order.",
                        order_id=norm_id,
                        package_name=candidate_pkg,
                    )
                except Exception as err:
                    logger.warning(
                        "Transient error during Google Play orders.get (attempt %d/%d) for package=%s, orderId=%s: %s",
                        attempt, max_attempts, candidate_pkg, norm_id, err,
                    )
                    if attempt < max_attempts:
                        self._reset_client()
                        delay = self.retry_delays[attempt - 1]
                        if delay > 0:
                            time.sleep(delay)
                        continue
                    logger.error("Google Play orders.get failed after %d attempts: %s", max_attempts, err, exc_info=True)
                    return VerificationResult(
                        status=VerificationStatus.RETRYABLE_ERROR,
                        message=f"Network or connection error connecting to Google Play: {type(err).__name__}",
                        order_id=norm_id,
                        package_name=candidate_pkg,
                    )
            if response is not None:
                break
            if not_found_in_pkg:
                continue

        if response is None:
            logger.info("Order %s was not found in any owned package (last HTTP status: %s)", norm_id, last_error_code)
            return VerificationResult(
                status=VerificationStatus.INVALID_PURCHASE,
                message="ORDER_NOT_FOUND: Order ID was not found in any owned Google Play application.",
                order_id=norm_id,
                sanitized_details={"error_code": "ORDER_NOT_FOUND", "http_status": last_error_code},
            )

        # 4. Authoritative Response Evaluation
        api_order_id = response.get("orderId")
        order_state = response.get("state")  # 'PROCESSED', 'CANCELED', 'PENDING', 'REFUNDED', etc.
        purchase_token = response.get("purchaseToken")
        purchase_time = response.get("purchaseTimeMillis")
        refund_details = response.get("refundDetails")
        line_items = response.get("lineItems") or []

        product_id = None
        if line_items and isinstance(line_items, list):
            product_id = line_items[0].get("productId")

        from app.services.gpc_coupon_service import GpcCouponService
        gpc_svc = GpcCouponService()
        list_price, total_price, order_currency = (
            gpc_svc.extract_order_prices(response, return_currency=True)
            if response else (None, None, None)
        )
        if not order_currency and response:
            order_currency = gpc_svc.extract_currency(response)
        tax_amount = gpc_svc.extract_tax_amount(response) if response else None
        has_explicit_coupon = gpc_svc.has_explicit_coupon_signal(response) if response else False

        sanitized_details = {
            "order_id": api_order_id,
            "package_name": matched_pkg,
            "state": order_state,
            "product_id": product_id,
            "has_refund_details": bool(refund_details),
            "purchase_time_millis": purchase_time,
            "line_items_count": len(line_items),
            "list_price": str(list_price) if list_price is not None else None,
            "total_price": str(total_price) if total_price is not None else None,
            "tax_amount": str(tax_amount) if tax_amount is not None else None,
            "has_explicit_coupon": has_explicit_coupon,
            "currency": order_currency,
        }

        # Check Order ID match
        if api_order_id:
            api_norm = api_order_id.strip().upper()
            if api_norm != norm_id:
                logger.warning("Order ID mismatch: requested=%s, authoritative=%s", norm_id, api_norm)
                return VerificationResult(
                    status=VerificationStatus.INVALID_PURCHASE,
                    message=f"Order ID mismatch: requested '{norm_id}', authoritative '{api_norm}'.",
                    order_id=api_order_id,
                    package_name=matched_pkg,
                    product_id=product_id,
                    purchase_token=purchase_token,
                    order_state=order_state,
                    sanitized_details=sanitized_details,
                )

        # Check SKU allowlist if configured
        if product_id and not self.is_allowed_sku(product_id):
            logger.info("Product SKU '%s' is not in the allowed SKU allowlist.", product_id)
            return VerificationResult(
                status=VerificationStatus.UNSUPPORTED_PRODUCT,
                message=f"Product SKU '{product_id}' is not authorized for rewards.",
                order_id=api_order_id or norm_id,
                package_name=matched_pkg,
                product_id=product_id,
                purchase_token=purchase_token,
                order_state=order_state,
                sanitized_details=sanitized_details,
            )

        # Check all refund indicators (top-level state, refundDetails, orderHistory events, lineItems, totalRefundedAmount)
        is_refunded_resp, refund_reason_str = self.detect_refund_in_order_response(response)
        if is_refunded_resp:
            sanitized_details["is_refunded"] = True
            sanitized_details["refund_reason"] = refund_reason_str
            logger.warning("Order %s detected as refunded on Google Play: %s", norm_id, refund_reason_str)
            return VerificationResult(
                status=VerificationStatus.INVALID_PURCHASE,
                message=f"Google Play reported this order as refunded ({refund_reason_str}).",
                order_id=api_order_id or norm_id,
                package_name=matched_pkg,
                product_id=product_id,
                purchase_token=purchase_token,
                order_state=order_state or "REFUNDED",
                sanitized_details=sanitized_details,
            )

        # Evaluate Order State
        if order_state == "PROCESSED":
            # If purchase_token and product_id are returned, cross-verify with verify_product_purchase
            if purchase_token and product_id:
                product_res = self.verify_product_purchase(
                    package_name=matched_pkg,
                    product_id=product_id,
                    purchase_token=purchase_token,
                    expected_order_id=norm_id,
                )
                if not order_currency and product_res.sanitized_details:
                    order_currency = gpc_svc.extract_currency(product_res.sanitized_details)
                    sanitized_details["currency"] = order_currency
                if product_res.status in (VerificationStatus.PURCHASE_CANCELED, VerificationStatus.PURCHASE_PENDING, VerificationStatus.INVALID_PURCHASE):
                    logger.warning("orders.get was PROCESSED but purchases.products.get returned %s", product_res.status)
                    return VerificationResult(
                        status=product_res.status,
                        message=product_res.message,
                        order_id=api_order_id or norm_id,
                        package_name=matched_pkg,
                        product_id=product_id,
                        purchase_token=purchase_token,
                        order_state=order_state,
                        purchase_time_millis=product_res.purchase_time_millis or purchase_time,
                        purchase_state=product_res.purchase_state,
                        consumption_state=product_res.consumption_state,
                        acknowledgement_state=product_res.acknowledgement_state,
                        sanitized_details=sanitized_details,
                        currency=order_currency,
                    )
                res_obj = VerificationResult(
                    status=VerificationStatus.VERIFIED,
                    message="Order successfully verified by Google Play Developer API.",
                    order_id=api_order_id or norm_id,
                    package_name=matched_pkg,
                    product_id=product_id,
                    purchase_token=purchase_token,
                    order_state=order_state,
                    purchase_time_millis=product_res.purchase_time_millis or purchase_time,
                    purchase_state=product_res.purchase_state,
                    consumption_state=product_res.consumption_state,
                    acknowledgement_state=product_res.acknowledgement_state,
                    sanitized_details=sanitized_details,
                    list_price=list_price,
                    total_price=total_price,
                    currency=order_currency,
                )
                if len(self._order_lookup_cache) >= 500:
                    self._order_lookup_cache.clear()
                self._order_lookup_cache[cache_key] = (_time.time(), res_obj)
                return res_obj

            # If no purchase_token returned, orders.get state PROCESSED confirms the order authoritatively
            logger.info("Order %s verified as PROCESSED via Google Play orders.get.", norm_id)
            res_obj = VerificationResult(
                status=VerificationStatus.VERIFIED,
                message="Order successfully verified by Google Play Developer API.",
                order_id=api_order_id or norm_id,
                package_name=matched_pkg,
                product_id=product_id,
                purchase_token=purchase_token,
                order_state=order_state,
                purchase_time_millis=purchase_time,
                sanitized_details=sanitized_details,
                list_price=list_price,
                total_price=total_price,
                currency=order_currency,
            )
            if len(self._order_lookup_cache) >= 500:
                self._order_lookup_cache.clear()
            self._order_lookup_cache[cache_key] = (_time.time(), res_obj)
            return res_obj

        elif order_state == "CANCELED":
            logger.warning("Order %s reported as CANCELED by Google Play.", norm_id)
            return VerificationResult(
                status=VerificationStatus.PURCHASE_CANCELED,
                message="Google Play reported this order as canceled.",
                order_id=api_order_id or norm_id,
                package_name=matched_pkg,
                product_id=product_id,
                purchase_token=purchase_token,
                order_state=order_state,
                sanitized_details=sanitized_details,
            )

        elif order_state == "PENDING":
            logger.info("Order %s reported as PENDING by Google Play.", norm_id)
            return VerificationResult(
                status=VerificationStatus.PURCHASE_PENDING,
                message="Google Play reported this order as pending payment.",
                order_id=api_order_id or norm_id,
                package_name=matched_pkg,
                product_id=product_id,
                purchase_token=purchase_token,
                order_state=order_state,
                sanitized_details=sanitized_details,
            )

        elif order_state in ("REFUNDED", "PARTIALLY_REFUNDED", "PENDING_REFUND"):
            logger.warning("Order %s reported as %s by Google Play.", norm_id, order_state)
            return VerificationResult(
                status=VerificationStatus.INVALID_PURCHASE,
                message=f"Google Play reported this order as {order_state.lower().replace('_', ' ')}.",
                order_id=api_order_id or norm_id,
                package_name=matched_pkg,
                product_id=product_id,
                purchase_token=purchase_token,
                order_state=order_state,
                sanitized_details=sanitized_details,
            )

        else:
            logger.warning("Order %s returned unrecognized state '%s'", norm_id, order_state)
            return VerificationResult(
                status=VerificationStatus.INVALID_PURCHASE,
                message=f"Unrecognized order state '{order_state}' reported by Google Play.",
                order_id=api_order_id or norm_id,
                package_name=matched_pkg,
                product_id=product_id,
                purchase_token=purchase_token,
                order_state=order_state,
                sanitized_details=sanitized_details,
            )

    def list_voided_purchases(
        self,
        package_name: Optional[str] = None,
        start_time_millis: Optional[int] = None,
        end_time_millis: Optional[int] = None,
        max_results: int = 1000,
        token: Optional[str] = None,
        type_: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Queries Google Play Developer API (purchases.voidedpurchases.list)
        for purchases that have been voided (refunded, canceled, or chargebacked).
        Returns a dict with 'voidedPurchases' list and pagination tokens.
        """
        packages_to_check = [package_name.strip()] if package_name else list(self.owned_packages)
        if not packages_to_check:
            logger.warning("list_voided_purchases called without target package_name or owned_packages.")
            return {"voidedPurchases": []}

        if not self.has_credentials():
            logger.warning("Google Play credentials missing; cannot query voided purchases.")
            return {"voidedPurchases": []}

        client = self._get_client()
        all_voided: List[Dict[str, Any]] = []
        next_page_token: Optional[str] = None

        for pkg in packages_to_check:
            try:
                page_token = token
                pages_fetched = 0
                max_pages = 10
                while pages_fetched < max_pages:
                    request_params: Dict[str, Any] = {
                        "packageName": pkg,
                        "maxResults": min(max_results, 1000),
                    }
                    if start_time_millis is not None:
                        request_params["startTime"] = str(start_time_millis)
                    if end_time_millis is not None:
                        request_params["endTime"] = str(end_time_millis)
                    if page_token:
                        request_params["token"] = page_token
                    if type_ is not None:
                        request_params["type"] = type_

                    voided_resource = client.purchases().voidedpurchases()
                    response = self._execute_serialized(
                        lambda: voided_resource.list(**request_params)
                    )

                    items = response.get("voidedPurchases") or []
                    for item in items:
                        item_copy = dict(item)
                        item_copy.setdefault("packageName", pkg)
                        all_voided.append(item_copy)

                    token_pag = response.get("tokenPagination") or {}
                    next_tok = token_pag.get("nextPageToken")
                    pages_fetched += 1
                    if next_tok and next_tok != page_token:
                        page_token = next_tok
                        next_page_token = next_tok
                    else:
                        next_page_token = next_tok
                        break

            except HttpError as http_err:
                logger.error(
                    "Google Play API HttpError while listing voided purchases for %s: %s (status %s)",
                    pkg,
                    http_err._get_reason(),
                    http_err.resp.status,
                )
            except Exception as exc:
                logger.exception(
                    "Unexpected error querying voided purchases for %s: %s",
                    pkg,
                    type(exc).__name__,
                )

        return {
            "voidedPurchases": all_voided,
            "nextPageToken": next_page_token,
            "totalCount": len(all_voided),
        }

    @staticmethod
    def parse_rtdn_payload(body: Union[bytes, str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Parses and normalizes a Cloud Pub/Sub Real-Time Developer Notification (RTDN) payload.
        Handles base64 decoding of message.data and standardizes event types:
        - VOIDED_PURCHASE: voidedPurchaseNotification present
        - ONE_TIME_PRODUCT_CANCELED: oneTimeProductNotification with notificationType == 2
        - ONE_TIME_PRODUCT_PURCHASED: oneTimeProductNotification with notificationType == 1
        - TEST: testNotification present
        """
        raw_json: Optional[Dict[str, Any]] = None
        if isinstance(body, dict):
            raw_json = body
        elif isinstance(body, (bytes, bytearray)):
            try:
                raw_json = json.loads(body.decode("utf-8"))
            except Exception:
                logger.warning("Failed to decode RTDN payload as utf-8 JSON.")
                return None
        elif isinstance(body, str):
            try:
                raw_json = json.loads(body)
            except Exception:
                logger.warning("Failed to parse RTDN string payload as JSON.")
                return None

        if not raw_json or not isinstance(raw_json, dict):
            return None

        # If wrapped in Google Cloud Pub/Sub message structure:
        # {"message": {"data": "<base64>", "messageId": "...", "publishTime": "..."}}
        data_json = raw_json
        if "message" in raw_json and isinstance(raw_json["message"], dict):
            msg_obj = raw_json["message"]
            raw_b64 = msg_obj.get("data")
            if raw_b64 and isinstance(raw_b64, str):
                try:
                    decoded_bytes = base64.b64decode(raw_b64)
                    data_json = json.loads(decoded_bytes.decode("utf-8"))
                except Exception as exc:
                    logger.warning("Failed to base64 decode Pub/Sub message.data: %s", exc)
                    return None

        if not isinstance(data_json, dict):
            return None

        version = data_json.get("version")
        package_name = data_json.get("packageName")
        event_time_millis = data_json.get("eventTimeMillis")

        # 1. Test notification
        if "testNotification" in data_json:
            return {
                "event_type": "TEST",
                "is_test": True,
                "is_refund": False,
                "package_name": package_name,
                "version": version,
                "raw": data_json,
            }

        # 2. Voided purchase notification (explicit refund/cancellation/chargeback)
        if "voidedPurchaseNotification" in data_json:
            voided = data_json["voidedPurchaseNotification"]
            order_id = voided.get("orderId")
            purchase_token = voided.get("purchaseToken")
            product_type = voided.get("productType")
            refund_type = voided.get("refundType")
            return {
                "event_type": "VOIDED_PURCHASE",
                "is_test": False,
                "is_refund": True,
                "order_id": order_id,
                "purchase_token": purchase_token,
                "package_name": package_name,
                "event_time_millis": event_time_millis,
                "product_type": product_type,
                "refund_type": refund_type,
                "raw": data_json,
            }

        # 3. One-time product notification (notificationType: 1 = PURCHASED, 2 = CANCELED)
        if "oneTimeProductNotification" in data_json:
            otp = data_json["oneTimeProductNotification"]
            notification_type = otp.get("notificationType")
            purchase_token = otp.get("purchaseToken")
            sku = otp.get("sku")
            order_id = otp.get("orderId")
            is_canceled = notification_type == 2
            return {
                "event_type": "ONE_TIME_PRODUCT_CANCELED" if is_canceled else "ONE_TIME_PRODUCT_PURCHASED",
                "is_test": False,
                "is_refund": is_canceled,
                "notification_type": notification_type,
                "order_id": order_id,
                "purchase_token": purchase_token,
                "sku": sku,
                "package_name": package_name,
                "event_time_millis": event_time_millis,
                "raw": data_json,
            }

        # 4. Subscription revocation notification (notificationType: 12 = SUBSCRIPTION_REVOKED)
        if "subscriptionNotification" in data_json:
            sub = data_json["subscriptionNotification"]
            notification_type = sub.get("notificationType")
            purchase_token = sub.get("purchaseToken")
            subscription_id = sub.get("subscriptionId")
            order_id = sub.get("orderId")
            is_revoked = notification_type == 12
            return {
                "event_type": "SUBSCRIPTION_REVOKED" if is_revoked else f"SUBSCRIPTION_EVENT_{notification_type}",
                "is_test": False,
                "is_refund": is_revoked,
                "notification_type": notification_type,
                "order_id": order_id,
                "purchase_token": purchase_token,
                "sku": subscription_id,
                "package_name": package_name,
                "event_time_millis": event_time_millis,
                "raw": data_json,
            }

        # 5. Generic or unrecognized notification
        return {
            "event_type": "UNKNOWN",
            "is_test": False,
            "is_refund": False,
            "package_name": package_name,
            "event_time_millis": event_time_millis,
            "raw": data_json,
        }


