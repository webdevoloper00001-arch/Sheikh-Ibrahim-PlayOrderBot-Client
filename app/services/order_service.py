"""
Order submission, duplicate validation, and administrative review service.
Enforces strict separation of submission, verification, and financial statuses.
"""

import calendar
import json
import logging
import re
import threading
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
import uuid
from zoneinfo import ZoneInfo
from app.database.connection import Database
from app.services.ledger_service import LedgerService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.user_service import is_user_suspended
from app.services.google_play_service import (
    GooglePlayService,
    VerificationResult,
    VerificationStatus,
    hash_token,
    mask_token,
)

logger = logging.getLogger("PlayOrderBot.Services.Order")

MAX_SCREENSHOT_BYTES = 20 * 1024 * 1024  # 20 MB
VALID_SCREENSHOT_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".pdf")

try:
    BD_TZ = ZoneInfo("Asia/Dhaka")
except Exception:
    BD_TZ = timezone(timedelta(hours=6), name="BST")

MIN_PURCHASE_CUTOFF_BST: datetime = datetime(2026, 12, 2, 14, 0, 0, tzinfo=BD_TZ)


def check_min_purchase_cutoff_bst(
    purchase_dt: datetime,
    now_dt: Optional[datetime] = None,
) -> Tuple[bool, datetime, datetime]:
    """
    Checks whether `purchase_dt` is before the fixed minimum purchase cutoff:
    2026-12-02 14:00:00 Asia/Dhaka (UTC+06:00).
    Returns: (is_before_cutoff: bool, purchase_bst: datetime, cutoff_bst: datetime)
    """
    if purchase_dt.tzinfo is None:
        purchase_dt = purchase_dt.replace(tzinfo=timezone.utc)
    purchase_bst = purchase_dt.astimezone(BD_TZ)
    return (purchase_bst < MIN_PURCHASE_CUTOFF_BST), purchase_bst, MIN_PURCHASE_CUTOFF_BST


def check_today_2pm_bst_cutoff(
    purchase_dt: datetime,
    now_dt: Optional[datetime] = None,
) -> Tuple[bool, datetime, datetime]:
    """Alias for check_min_purchase_cutoff_bst (fixed 2026-12-02 14:00:00 Asia/Dhaka cutoff)."""
    return check_min_purchase_cutoff_bst(purchase_dt, now_dt)



def add_calendar_months(dt: datetime, months: int = 2) -> datetime:
    """Calculates the date exactly `months` calendar months after `dt`, clamping month-end days."""
    year = dt.year + (dt.month + months - 1) // 12
    month = (dt.month + months - 1) % 12 + 1
    max_day = calendar.monthrange(year, month)[1]
    day = min(dt.day, max_day)
    return dt.replace(year=year, month=month, day=day)


def parse_purchase_datetime(raw_val: Any) -> Optional[datetime]:
    """
    Parses authoritative purchase time from Google Play API response into UTC datetime.
    Supports milliseconds since epoch (int/float/str), ISO 8601, and standard format strings.
    """
    if raw_val is None:
        return None
    if isinstance(raw_val, datetime):
        return raw_val if raw_val.tzinfo else raw_val.replace(tzinfo=timezone.utc)
    raw_str = str(raw_val).strip()
    if not raw_str:
        return None
    try:
        val_num = float(raw_str)
        # Google Play purchaseTimeMillis is milliseconds since epoch (~13 digits)
        if val_num > 1e11:
            return datetime.fromtimestamp(val_num / 1000.0, tz=timezone.utc)
        elif val_num > 1e8:
            return datetime.fromtimestamp(val_num, tz=timezone.utc)
    except (ValueError, OverflowError):
        pass
    try:
        dt = datetime.fromisoformat(raw_str.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw_str, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def check_order_expiration(
    purchase_dt: datetime,
    now_dt: Optional[datetime] = None,
    days: int = 30,
    **kwargs: Any,
) -> Tuple[bool, datetime]:
    """
    Evaluates whether an order is expired based on a 30-day limit.
    Boundary condition: orders up to exactly 30 days old are eligible ((now_dt - purchase_dt) <= timedelta(days=days)).
    Orders older than 30 days are expired ((now_dt - purchase_dt) > timedelta(days=days)).
    Future purchase dates beyond clock skew tolerance are rejected safely as ineligible/expired.
    Returns: (is_expired: bool, expiration_dt: datetime)
    """
    if now_dt is None:
        now_dt = kwargs.get("now")
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    elif now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    if purchase_dt.tzinfo is None:
        purchase_dt = purchase_dt.replace(tzinfo=timezone.utc)

    expiration_dt = purchase_dt + timedelta(days=days)
    clock_skew = timedelta(seconds=kwargs.get("clock_skew_seconds", 60))
    is_expired = ((now_dt - purchase_dt) > timedelta(days=days)) or (purchase_dt > (now_dt + clock_skew))
    return is_expired, expiration_dt


class OrderService:
    _runtime_orders: Dict[str, Dict[str, Any]] = {}

    def __init__(
        self,
        db: Optional[Database] = None,
        ledger_service: Optional[LedgerService] = None,
        google_play_service: Optional[GooglePlayService] = None,
        gpc_coupon_service: Optional[GpcCouponService] = None,
        firestore_repo: Optional[Any] = None,
        now_provider: Optional[Callable[[], datetime]] = None,
        settings_service: Optional[Any] = None,
        pricing_service: Optional[Any] = None,
    ) -> None:
        self.db = db
        self.ledger_service = ledger_service
        self.google_play_service = google_play_service
        self.gpc_coupon_service = gpc_coupon_service if gpc_coupon_service is not None else GpcCouponService()
        self.firestore_repo = firestore_repo
        self.now_provider = now_provider
        self.settings_service = settings_service or getattr(self.gpc_coupon_service, "settings_service", None)
        self.pricing_service = pricing_service
        if self.pricing_service and self.gpc_coupon_service and getattr(self.gpc_coupon_service, "pricing_service", None) is None:
            self.gpc_coupon_service.pricing_service = self.pricing_service

    def get_eligibility_start_timestamp(self) -> datetime:
        if getattr(self, "_custom_start_timestamp", None) is not None:
            return self._custom_start_timestamp
        if self.settings_service and hasattr(self.settings_service, "get_or_init_eligibility_start_timestamp"):
            try:
                return self.settings_service.get_or_init_eligibility_start_timestamp()
            except Exception:
                pass
        return datetime(2020, 1, 1, tzinfo=timezone.utc)

    def set_eligibility_start_timestamp(self, dt: datetime) -> None:
        self._custom_start_timestamp = dt

    def get_common_purchase_start_time(self) -> Optional[datetime]:
        if getattr(self, "_has_custom_common_start", False):
            return self._custom_common_start_timestamp
        if self.settings_service and hasattr(self.settings_service, "get_or_init_common_purchase_start_time"):
            try:
                return self.settings_service.get_or_init_common_purchase_start_time()
            except Exception:
                pass
        if self.settings_service and hasattr(self.settings_service, "get_common_purchase_start_time"):
            try:
                return self.settings_service.get_common_purchase_start_time()
            except Exception:
                pass
            return None
        if self.settings_service is None:
            return datetime(2020, 1, 1, tzinfo=timezone.utc)
        return None

    def set_common_purchase_start_time(self, dt: Optional[datetime]) -> None:
        self._custom_common_start_timestamp = dt
        self._has_custom_common_start = True

    def get_now(self) -> datetime:
        if self.now_provider is not None:
            res = self.now_provider()
            return res if res.tzinfo else res.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc)

    def set_now(self, dt: Optional[datetime]) -> None:
        """Sets a fixed mock timestamp for testing expiration calculations."""
        if dt is None:
            self.now_provider = None
        else:
            fixed_dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            self.now_provider = lambda: fixed_dt

    @staticmethod
    def normalize_order_id(raw_id: str) -> str:
        """Standardizes order ID format (e.g. GPA.1234-5678-9012-34567)."""
        if not raw_id:
            return ""
        return raw_id.strip().upper()

    def check_duplicate(self, normalized_id: str) -> Optional[Dict[str, Any]]:
        """Checks if a normalized order ID has already been submitted and is active/approved. Includes claimant details."""
        if not normalized_id:
            return None
        if self.firestore_repo is not None:
            try:
                dup = self.firestore_repo.check_duplicate_order_id(normalized_id)
                if dup:
                    return dup
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT o.*, u.username, u.telegram_id, u.first_name
                        FROM orders o
                        JOIN users u ON o.user_id = u.id
                        WHERE o.order_id_normalized = ?
                        AND o.submission_status IN ('APPROVED', 'PENDING_REVIEW', 'PENDING_VERIFICATION', 'UNDER_INVESTIGATION');
                        """,
                        (normalized_id,),
                    )
                    row = cursor.fetchone()
                    if row:
                        res = dict(row)
                        if res.get("receipt_screenshots") and isinstance(res["receipt_screenshots"], str):
                            try:
                                res["receipt_screenshots"] = json.loads(res["receipt_screenshots"])
                            except Exception:
                                pass
                        return res
                    return None
            except Exception:
                pass

        for o in self._runtime_orders.values():
            if o.get("order_id_normalized") == normalized_id and o.get("submission_status") in ('APPROVED', 'PENDING_REVIEW', 'PENDING_VERIFICATION', 'UNDER_INVESTIGATION'):
                return dict(o)
        return None

    def check_token_duplicate(self, token_hash: str) -> Optional[Dict[str, Any]]:
        """Checks if a purchase token hash has already been used across any active/approved order."""
        if not token_hash:
            return None
        if self.firestore_repo is not None:
            try:
                dup = self.firestore_repo.check_token_duplicate(token_hash)
                if dup:
                    return dup
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT o.*, u.username, u.telegram_id, u.first_name
                        FROM orders o
                        JOIN users u ON o.user_id = u.id
                        WHERE o.purchase_token_hash = ?
                        AND o.submission_status IN ('APPROVED', 'PENDING_REVIEW', 'PENDING_VERIFICATION', 'UNDER_INVESTIGATION');
                        """,
                        (token_hash,),
                    )
                    row = cursor.fetchone()
                    if row:
                        res = dict(row)
                        if res.get("receipt_screenshots") and isinstance(res["receipt_screenshots"], str):
                            try:
                                res["receipt_screenshots"] = json.loads(res["receipt_screenshots"])
                            except Exception:
                                pass
                        return res
                    return None
            except Exception:
                pass

        for o in self._runtime_orders.values():
            if o.get("purchase_token_hash") == token_hash and o.get("submission_status") in ('APPROVED', 'PENDING_REVIEW', 'PENDING_VERIFICATION', 'UNDER_INVESTIGATION'):
                return dict(o)
        return None

    def _resolve_claimant_username(self, order_doc: Optional[Dict[str, Any]]) -> str:
        """Resolves claimant to @username or clean display name, never raw numeric user ID."""
        if not order_doc or not isinstance(order_doc, dict):
            return "another user"
        uname = order_doc.get("username")
        if uname and str(uname).strip():
            return f"@{str(uname).strip().lstrip('@')}"
        uid = order_doc.get("user_id") or order_doc.get("telegram_id")
        if uid:
            try:
                repo = self.firestore_repo
                if repo:
                    lookup_fn = getattr(repo, "get_user", None) or getattr(repo, "get_user_by_telegram_id", None) or getattr(repo, "get_user_by_id", None)
                    if callable(lookup_fn):
                        u = lookup_fn(int(uid))
                        if isinstance(u, dict):
                            u_uname = u.get("username")
                            if u_uname and str(u_uname).strip():
                                return f"@{str(u_uname).strip().lstrip('@')}"
                            fn = u.get("first_name") or u.get("name")
                            if fn and str(fn).strip():
                                return str(fn).strip()
            except Exception:
                pass
            if self.db is not None:
                try:
                    with self.db.get_connection() as conn:
                        row = conn.execute(
                            "SELECT username, first_name FROM users WHERE id = ? OR telegram_id = ? LIMIT 1;",
                            (int(uid), int(uid)),
                        ).fetchone()
                        if row:
                            if row["username"] and str(row["username"]).strip():
                                return f"@{str(row['username']).strip().lstrip('@')}"
                            if row["first_name"] and str(row["first_name"]).strip():
                                return str(row["first_name"]).strip()
                except Exception:
                    pass
        fn = order_doc.get("first_name")
        if fn and str(fn).strip():
            return str(fn).strip()
        return "another user"

    def get_default_reward_paisa(self, item_type: Optional[str] = None) -> int:
        """Resolves live operational reward amount in paisa from live settings or pricing service."""
        itype = str(item_type or "Coupon").upper()
        norm_type = "GPC" if "GPC" in itype else "Coupon"
        if self.pricing_service and hasattr(self.pricing_service, "get_rate"):
            try:
                r = self.pricing_service.get_rate(norm_type)
                if r > 0:
                    return int((r * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            except Exception:
                pass
        if self.settings_service and hasattr(self.settings_service, "get_int"):
            try:
                rate_key = "rate_gpc_bdt" if norm_type == "GPC" else "rate_coupon_bdt"
                p = self.settings_service.get_int(rate_key, 0)
                if p > 0:
                    return p * 100
            except Exception:
                pass
            try:
                p = self.settings_service.get_int("default_reward_bdt_paisa", 0)
                if p > 0:
                    return p
            except Exception:
                pass
        if self.firestore_repo and hasattr(self.firestore_repo, "get_setting"):
            try:
                rate_key = "rate_gpc_bdt" if norm_type == "GPC" else "rate_coupon_bdt"
                v2 = self.firestore_repo.get_setting(rate_key)
                if v2:
                    return int(Decimal(str(v2).strip()) * 100)
                v = self.firestore_repo.get_setting("default_reward_bdt_paisa")
                if v and str(v).isdigit():
                    return int(v)
            except Exception:
                pass
        return 8000 if norm_type == "GPC" else 7000

    def get_custom_user_rate(self, user_id: Any, item_type: Optional[str] = None) -> Optional[int]:
        """Returns the user-specific custom rate in paisa ONLY IF configured and enabled, else None."""
        if not user_id:
            return None
        try:
            u = None
            repo = self.firestore_repo
            if repo and hasattr(repo, "get_user"):
                u = repo.get_user(user_id)
            if not u and self.db is not None:
                try:
                    with self.db.get_connection() as conn:
                        cur = conn.execute("SELECT * FROM users WHERE telegram_id = ? OR id = ? LIMIT 1;", (user_id, user_id))
                        r = cur.fetchone()
                        if r:
                            u = dict(r)
                except Exception:
                    pass
            if isinstance(u, dict) and u.get("custom_rate_enabled"):
                    if item_type:
                        itype_str = str(item_type).upper()
                        if "COUPON" in itype_str and u.get("custom_coupon_rate_bdt") is not None:
                            try:
                                c_val = float(u["custom_coupon_rate_bdt"])
                                if c_val > 0:
                                    return int(round(c_val * 100))
                            except (ValueError, TypeError):
                                pass
                        elif "GPC" in itype_str and u.get("custom_gpc_rate_bdt") is not None:
                            try:
                                c_val = float(u["custom_gpc_rate_bdt"])
                                if c_val > 0:
                                    return int(round(c_val * 100))
                            except (ValueError, TypeError):
                                pass
                    if u.get("custom_rate_bdt") is not None:
                        try:
                            c_val = float(u["custom_rate_bdt"])
                            if c_val > 0:
                                return int(round(c_val * 100))
                        except (ValueError, TypeError):
                            pass
        except Exception as exc:
            logger.debug("Failed checking user custom rate for user %s: %s", user_id, exc)
        return None

    def get_effective_user_rate(self, user_id: Any, default_paisa: Optional[int] = None, item_type: Optional[str] = None) -> int:
        """Returns the user-specific custom rate in paisa if configured and enabled, else live default_paisa."""
        custom_val = self.get_custom_user_rate(user_id, item_type=item_type)
        if custom_val is not None and custom_val > 0:
            return custom_val
        return default_paisa if default_paisa is not None else self.get_default_reward_paisa(item_type)

    def submit_order(
        self,
        user_id: int,
        application_package: str,
        developer_reference: str,
        raw_order_id: str,
        product_description: str,
        purchase_date: str,
        evidence_file_id: Optional[str] = None,
        product_id: Optional[str] = None,
        purchase_token: Optional[str] = None,
        auto_verify: bool = True,
        reward_amount_paisa: Optional[int] = None,
        receipt_screenshots: Optional[List[Dict[str, Any]]] = None,
        item_type: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Validates and records a new order submission.
        If auto_verify is True and purchase_token is provided for an owned package,
        authoritatively verifies with Google Play and atomically credits the user reward upon success.
        Returns: (success: bool, message: str, order_data: dict | None)
        """
        effective_item_type = item_type if item_type is not None else "OTHER"
        reward_amount_paisa = self.get_effective_user_rate(user_id, default_paisa=reward_amount_paisa, item_type=effective_item_type)
        if is_user_suspended(user_id, db=self.db, firestore_repo=self.firestore_repo):
            logger.warning("Blocked order submission for suspended user_id=%s", user_id)
            return False, "ACCOUNT_SUSPENDED: Account is suspended and cannot submit orders.", None

        normalized_id = self.normalize_order_id(raw_order_id)
        pkg = application_package.strip()
        sku = (product_id or "").strip()
        tok = (purchase_token or "").strip()
        tok_hash = hash_token(tok) if tok else None

        # 1. Purchase Token Replay Detection
        if tok_hash:
            dup_token = self.check_token_duplicate(tok_hash)
            if dup_token:
                logger.warning("Duplicate purchase token submitted. Matched order code: %s", dup_token["order_code"])
                return (
                    False,
                    f"DUPLICATE_TOKEN_FOUND: This purchase token was already submitted under order {dup_token['order_code']}.",
                    None,
                )

        # 2. Order ID Duplicate Detection Check
        if normalized_id:
            dup = self.check_duplicate(normalized_id)
            if dup:
                return (
                    False,
                    f"DUPLICATE_FOUND: Order {normalized_id} was already submitted under {dup['order_code']}.",
                    None,
                )

        order_code = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        effective_item_type = item_type if item_type is not None else "OTHER"

        order_dict = {
            "id": len(self._runtime_orders) + 1,
            "order_code": order_code,
            "user_id": user_id,
            "application_package": pkg,
            "developer_reference": developer_reference.strip(),
            "order_id_normalized": normalized_id,
            "product_id": sku if sku else None,
            "purchase_token_hash": tok_hash,
            "product_description": product_description.strip(),
            "purchase_date": purchase_date.strip(),
            "evidence_file_id": evidence_file_id,
            "item_type": effective_item_type,
            "submission_status": "PENDING_REVIEW",
            "verification_status": "NOT_CHECKED",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 0,
            "reviewed_by": None,
            "reviewed_at": None,
            "review_note": None,
            "verification_data": None,
            "verified_at": None,
            "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        }
        order_db_id = order_dict["id"]
        order_data = dict(order_dict)

        can_auto_verify = bool(
            auto_verify
            and tok
            and self.google_play_service is not None
            and self.google_play_service.is_owned_package(pkg)
        )

        if self.firestore_repo is not None:
            # Avoid persisting an orphan order before Google Play verification & atomic credit complete.
            if not can_auto_verify:
                self._runtime_orders[order_code] = order_dict
                try:
                    self.firestore_repo.create_order(order_dict)
                except Exception as exc:
                    self._runtime_orders.pop(order_code, None)
                    logger.error("Firestore create_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None
        else:
            self._runtime_orders[order_code] = order_dict

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        """
                        INSERT INTO orders (
                            order_code, user_id, application_package, developer_reference,
                            order_id_normalized, product_id, purchase_token_hash,
                            product_description, purchase_date, evidence_file_id,
                            submission_status, verification_status, financial_status,
                            item_type
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING_REVIEW', 'NOT_CHECKED', 'NOT_ELIGIBLE', ?);
                        """,
                        (
                            order_code,
                            user_id,
                            pkg,
                            developer_reference.strip(),
                            normalized_id,
                            sku if sku else None,
                            tok_hash,
                            product_description.strip(),
                            purchase_date.strip(),
                            evidence_file_id,
                            effective_item_type,
                        ),
                    )
                    order_db_id = cursor.lastrowid
                    order_dict["id"] = order_db_id
                    row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                    order_data = dict(row)
            except Exception as exc:
                logger.warning("DB insert order fallback to in-memory: %s", exc)

        # 3. Google Play Authoritative Purchase Verification
        if not can_auto_verify:
            # Fallback cleanly to manual review queue without attempting invalid API calls
            logger.info("Order %s queued for manual review (auto-verify not applicable).", order_code)
            return True, "MANUAL_REVIEW_QUEUED", order_data

        # Invoke Google Play API service
        logger.info("Invoking Google Play verification for order %s (package=%s, sku=%s)", order_code, pkg, sku)
        verify_res: VerificationResult = self.google_play_service.verify_product_purchase(
            package_name=pkg,
            product_id=sku,
            purchase_token=tok,
            expected_order_id=normalized_id if normalized_id else None,
        )

        # 4. Process Verification Outcomes
        if verify_res.status == VerificationStatus.VERIFIED:
            details_dict = verify_res.sanitized_details if isinstance(verify_res.sanitized_details, dict) else {}
            raw_purchase_time = (
                verify_res.purchase_time_millis
                or details_dict.get("purchase_time_millis")
                or details_dict.get("purchased_at")
                or details_dict.get("purchase_date")
            )
            purchase_dt = parse_purchase_datetime(raw_purchase_time)
            v_data = json.dumps(verify_res.sanitized_details) if verify_res.sanitized_details else None

            if purchase_dt is None:
                order_dict["submission_status"] = "PENDING_REVIEW"
                order_dict["verification_status"] = "DATE_UNVERIFIABLE"
                order_dict["financial_status"] = "NOT_ELIGIBLE"
                order_dict["reward_amount_minor"] = 0
                order_dict["review_note"] = "Original purchase date missing or unverifiable from Google Play; queued for manual review"
                order_dict["verification_data"] = v_data
                order_dict["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
                if self.firestore_repo is not None:
                    try:
                        self.firestore_repo.create_order(order_dict)
                        self._runtime_orders[order_code] = order_dict
                    except Exception as exc:
                        self._runtime_orders.pop(order_code, None)
                        logger.error("Firestore create_order failed: %s", exc)
                        return False, f"PERSISTENCE_ERROR: {exc}", None
                return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)

            # Eligibility Rule 0: Common Purchase Start Date/Time Check (Global cutoff)
            common_start_dt = self.get_common_purchase_start_time()
            if common_start_dt is None:
                logger.error("Order %s submission blocked: common_purchase_start_time is unconfigured.", order_code)
                return False, "CONFIGURATION_ERROR: Common purchase start date/time is unconfigured", None

            common_start_utc = common_start_dt.astimezone(timezone.utc) if common_start_dt.tzinfo else common_start_dt.replace(tzinfo=timezone.utc)
            purchase_utc = purchase_dt.astimezone(timezone.utc) if purchase_dt.tzinfo else purchase_dt.replace(tzinfo=timezone.utc)
            p_date_str = purchase_dt.strftime("%Y-%m-%d %H:%M:%S")

            if purchase_utc <= common_start_utc:
                order_dict["purchase_date"] = p_date_str
                order_dict["submission_status"] = "REJECTED"
                order_dict["verification_status"] = "PURCHASE_BEFORE_COMMON_START"
                order_dict["financial_status"] = "NOT_ELIGIBLE"
                order_dict["reward_amount_minor"] = 0
                order_dict["review_note"] = f"Order purchased at or before common purchase start date/time (purchased: {p_date_str}, common_start: {common_start_utc.strftime('%Y-%m-%d %H:%M:%S')})"
                order_dict["verification_data"] = v_data
                order_dict["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
                if self.firestore_repo is not None:
                    try:
                        self.firestore_repo.create_order(order_dict)
                        self._runtime_orders[order_code] = order_dict
                    except Exception as exc:
                        self._runtime_orders.pop(order_code, None)
                        logger.error("Firestore create_order failed: %s", exc)
                        return False, f"PERSISTENCE_ERROR: {exc}", None
                return False, "PURCHASE_BEFORE_COMMON_START", dict(order_dict)

            now_curr = self.get_now()
            is_before_2pm_bst, purchase_bst, today_2pm_bst = check_today_2pm_bst_cutoff(purchase_utc, now_curr)
            if is_before_2pm_bst:
                order_dict["purchase_date"] = p_date_str
                order_dict["purchase_time_bst"] = purchase_bst.strftime("%Y-%m-%d %I:%M:%S %p BST")
                order_dict["submission_status"] = "REJECTED"
                order_dict["verification_status"] = "PURCHASE_BEFORE_TODAY_2PM_BST"
                order_dict["financial_status"] = "NOT_ELIGIBLE"
                order_dict["reward_amount_minor"] = 0
                order_dict["review_note"] = (
                    f"Order purchased before Dec 2, 2026 2:00 PM BST "
                    f"(purchased: {purchase_bst.strftime('%Y-%m-%d %H:%M:%S BST')}, "
                    f"cutoff: {today_2pm_bst.strftime('%Y-%m-%d %H:%M:%S BST')})"
                )
                order_dict["verification_data"] = v_data
                order_dict["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
                if self.firestore_repo is not None:
                    try:
                        self.firestore_repo.create_order(order_dict)
                        self._runtime_orders[order_code] = order_dict
                    except Exception as exc:
                        self._runtime_orders.pop(order_code, None)
                        logger.error("Firestore create_order failed: %s", exc)
                        return False, f"PERSISTENCE_ERROR: {exc}", None
                return False, "PURCHASE_BEFORE_TODAY_2PM_BST", dict(order_dict)

            is_future = purchase_utc > (now_curr + timedelta(seconds=60))
            is_expired, expiration_dt = check_order_expiration(purchase_utc, now_curr, days=30)
            exp_date_str = expiration_dt.strftime("%Y-%m-%d %H:%M:%S")
            order_dict["purchase_date"] = p_date_str
            order_dict["expiration_date"] = exp_date_str
            order_dict["expire_at"] = exp_date_str
            order_dict["is_expired"] = is_expired
            order_dict["is_future"] = is_future

            if is_expired or is_future:
                status_tag = "FUTURE_PURCHASE_DATE" if is_future else "ORDER_EXPIRED"
                note = f"Order purchase date in future: purchased {p_date_str}" if is_future else f"Order expired: purchased {p_date_str}, expired {exp_date_str}"
                order_dict["submission_status"] = "REJECTED"
                order_dict["verification_status"] = status_tag
                order_dict["financial_status"] = "NOT_ELIGIBLE"
                order_dict["reward_amount_minor"] = 0
                order_dict["review_note"] = note
                order_dict["verification_data"] = v_data
                order_dict["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
                if self.firestore_repo is not None:
                    try:
                        self.firestore_repo.create_order(order_dict)
                        self._runtime_orders[order_code] = order_dict
                    except Exception as exc:
                        self._runtime_orders.pop(order_code, None)
                        logger.error("Firestore create_order failed: %s", exc)
                        return False, f"PERSISTENCE_ERROR: {exc}", None
                return False, status_tag, dict(order_dict)

            now_verified_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            approval_fields = {
                "submission_status": "APPROVED",
                "verification_status": "GOOGLE_API_CONFIRMED",
                "financial_status": "CREDITED",
                "reward_amount_minor": reward_amount_paisa,
                "reviewed_by": 0,
                "reviewed_at": now_verified_str,
                "review_note": "Auto-verified by Google Play Developer API",
                "verification_data": v_data,
                "verified_at": now_verified_str,
                "updated_at": now_verified_str,
            }
            if receipt_screenshots:
                approval_fields["receipt_screenshots"] = receipt_screenshots
                approval_fields["evidence_file_id"] = receipt_screenshots[0].get("file_id")

            if self.firestore_repo is not None:
                order_updates_payload = {**order_dict, **approval_fields}
                try:
                    credit_ok = self.firestore_repo.atomic_credit_order(
                        user_id=user_id,
                        order_code=order_code,
                        amount_minor=reward_amount_paisa,
                        item_type="GPC",
                        order_updates=order_updates_payload,
                    )
                    if not credit_ok:
                        self._runtime_orders.pop(order_code, None)
                        return False, "PERSISTENCE_TRANSACTION_FAILED", None
                    order_dict.update(approval_fields)
                    self._runtime_orders[order_code] = order_dict
                    return True, "VERIFIED", dict(order_dict)
                except Exception as exc:
                    self._runtime_orders.pop(order_code, None)
                    logger.error("Firestore atomic_credit_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            order_dict.update(approval_fields)

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE orders
                            SET submission_status = 'APPROVED',
                                verification_status = 'GOOGLE_API_CONFIRMED',
                                financial_status = 'CREDITED',
                                reward_amount_minor = ?,
                                reviewed_by = 0,
                                reviewed_at = CURRENT_TIMESTAMP,
                                review_note = 'Auto-verified by Google Play Developer API',
                                verification_data = ?,
                                verified_at = CURRENT_TIMESTAMP,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (reward_amount_paisa, v_data, order_db_id),
                        )

                        idempotency_key = f"order_credit_{order_db_id}"
                        if self.ledger_service:
                            self.ledger_service.append_entry(
                                user_id=user_id,
                                entry_type="ORDER_CREDIT",
                                amount_minor=reward_amount_paisa,
                                created_by="SYSTEM_GOOGLE_PLAY_API",
                                related_order_id=order_db_id,
                                reason=f"Auto-verified order {order_code}",
                                idempotency_key=idempotency_key,
                                conn=conn,
                            )
                        updated_row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        logger.info("Order %s successfully verified and credited with %s paisa.", order_code, reward_amount_paisa)
                        return True, "VERIFIED", dict(updated_row)
                except Exception as exc:
                    logger.warning("DB order verify fallback to in-memory: %s", exc)

            if self.ledger_service and self.firestore_repo is None:
                self.ledger_service.append_entry(
                    user_id=user_id,
                    entry_type="ORDER_CREDIT",
                    amount_minor=reward_amount_paisa,
                    created_by="SYSTEM_GOOGLE_PLAY_API",
                    related_order_id=order_db_id,
                    reason=f"Auto-verified order {order_code}",
                    idempotency_key=f"order_credit_{order_db_id}",
                )
            return True, "VERIFIED", dict(order_dict)

        elif verify_res.status in (VerificationStatus.INVALID_PURCHASE, VerificationStatus.PURCHASE_CANCELED):
            v_data = json.dumps(verify_res.sanitized_details) if verify_res.sanitized_details else None
            order_dict["submission_status"] = "REJECTED"
            order_dict["verification_status"] = "GOOGLE_API_FAILED"
            order_dict["financial_status"] = "NOT_ELIGIBLE"
            order_dict["review_note"] = f"Auto-verification failed: {verify_res.message}"
            order_dict["verification_data"] = v_data
            order_dict["verified_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            order_dict["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.create_order(order_dict)
                    self._runtime_orders[order_code] = order_dict
                    return True, "REJECTED_BY_API", dict(order_dict)
                except Exception as exc:
                    self._runtime_orders.pop(order_code, None)
                    logger.error("Firestore create_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE orders
                            SET submission_status = 'REJECTED',
                                verification_status = 'GOOGLE_API_FAILED',
                                financial_status = 'NOT_ELIGIBLE',
                                review_note = ?,
                                verification_data = ?,
                                verified_at = CURRENT_TIMESTAMP,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (f"Auto-verification failed: {verify_res.message}", v_data, order_db_id),
                        )
                        updated_row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        return True, "REJECTED_BY_API", dict(updated_row)
                except Exception as exc:
                    logger.warning("DB reject order fallback to in-memory: %s", exc)
            return True, "REJECTED_BY_API", dict(order_dict)

        elif verify_res.status == VerificationStatus.PURCHASE_PENDING:
            v_data = json.dumps(verify_res.sanitized_details) if verify_res.sanitized_details else None
            order_dict["submission_status"] = "PENDING_REVIEW"
            order_dict["verification_status"] = "PURCHASE_PENDING"
            order_dict["financial_status"] = "NOT_ELIGIBLE"
            order_dict["review_note"] = f"Purchase pending on Google Play: {verify_res.message}"
            order_dict["verification_data"] = v_data
            order_dict["verified_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            order_dict["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.create_order(order_dict)
                    self._runtime_orders[order_code] = order_dict
                    return True, "PURCHASE_PENDING", dict(order_dict)
                except Exception as exc:
                    self._runtime_orders.pop(order_code, None)
                    logger.error("Firestore create_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE orders
                            SET submission_status = 'PENDING_REVIEW',
                                verification_status = 'PURCHASE_PENDING',
                                financial_status = 'NOT_ELIGIBLE',
                                review_note = ?,
                                verification_data = ?,
                                verified_at = CURRENT_TIMESTAMP,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (f"Purchase pending on Google Play: {verify_res.message}", v_data, order_db_id),
                        )
                        updated_row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        return True, "PURCHASE_PENDING", dict(updated_row)
                except Exception as exc:
                    logger.warning("DB pending order fallback to in-memory: %s", exc)
            return True, "PURCHASE_PENDING", dict(order_dict)

        else:
            # Temporary errors, configuration issues, or timeouts: retain in PENDING_REVIEW for manual inspection
            order_dict["review_note"] = f"API auto-verification inconclusive: {verify_res.message}"
            order_dict["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.create_order(order_dict)
                    self._runtime_orders[order_code] = order_dict
                    return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)
                except Exception as exc:
                    self._runtime_orders.pop(order_code, None)
                    logger.error("Firestore create_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE orders
                            SET review_note = ?,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (f"API auto-verification inconclusive: {verify_res.message}", order_db_id),
                        )
                        updated_row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        return True, "MANUAL_REVIEW_QUEUED", dict(updated_row)
                except Exception as exc:
                    logger.warning("DB inconclusive order fallback to in-memory: %s", exc)
            return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)

    def _create_manual_review_order(
        self,
        order_code: str,
        user_id: int,
        verify_res: VerificationResult,
        normalized_id: str,
        tok_hash: Optional[str],
        v_data: Optional[str],
        purchase_date_str: Optional[str],
        expiration_date_str: Optional[str],
        expire_at_str: Optional[str],
        review_note: str,
        list_price: Optional[Decimal] = None,
        total_price: Optional[Decimal] = None,
        currency: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        order_dict = {
            "id": len(self._runtime_orders) + 1,
            "order_code": order_code,
            "user_id": user_id,
            "application_package": verify_res.package_name,
            "developer_reference": "GooglePlay",
            "order_id_normalized": normalized_id,
            "product_id": verify_res.product_id,
            "purchase_token_hash": tok_hash,
            "product_description": f"Product: {verify_res.product_id or 'Unknown'}",
            "purchase_date": purchase_date_str,
            "expiration_date": expiration_date_str,
            "expire_at": expire_at_str,
            "is_expired": False,
            "item_type": None,
            "currency": currency,
            "list_price": float(list_price) if list_price is not None else None,
            "total_price": float(total_price) if total_price is not None else None,
            "rounded_amount": None,
            "category_rate": None,
            "submission_status": "PENDING_REVIEW",
            "verification_status": "NOT_CHECKED",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 0,
            "review_note": review_note,
            "verification_data": v_data,
            "verified_at": now_str,
            "created_at": now_str,
            "updated_at": now_str,
        }
        self._runtime_orders[order_code] = order_dict

        if self.firestore_repo is not None:
            try:
                self.firestore_repo.create_order(order_dict)
                logger.info("Order %s (%s) held in PENDING_REVIEW: %s", order_code, normalized_id, review_note)
                return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)
            except Exception as exc:
                logger.error("Firestore create_order fallback: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}", None

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        """
                        INSERT INTO orders (
                            order_code, user_id, application_package, developer_reference,
                            order_id_normalized, product_id, purchase_token_hash,
                            product_description, purchase_date,
                            submission_status, verification_status, financial_status,
                            reward_amount_minor, review_note, verification_data, verified_at
                        ) VALUES (
                            ?, ?, ?, 'GooglePlay',
                            ?, ?, ?,
                            ?, ?,
                            'PENDING_REVIEW', 'NOT_CHECKED', 'NOT_ELIGIBLE',
                            0, ?, ?, CURRENT_TIMESTAMP
                        );
                        """,
                        (
                            order_code,
                            user_id,
                            verify_res.package_name,
                            normalized_id,
                            verify_res.product_id,
                            tok_hash,
                            f"Product: {verify_res.product_id or 'Unknown'}",
                            purchase_date_str,
                            review_note,
                            v_data,
                        ),
                    )
                    order_db_id = cursor.lastrowid
                    order_dict["id"] = order_db_id
                    row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                    logger.info("Order %s (%s) held in PENDING_REVIEW: %s", order_code, normalized_id, review_note)
                    res_dict = {**order_dict, **dict(row)}
                    return True, "MANUAL_REVIEW_QUEUED", res_dict
            except Exception as exc:
                logger.warning("DB manual review order fallback to in-memory: %s", exc)

        logger.info("Order %s (%s) held in PENDING_REVIEW: %s (in-memory)", order_code, normalized_id, review_note)
        return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)

    def submit_order_by_id(
        self,
        user_id: int,
        raw_order_id: str,
        reward_amount_paisa: Optional[int] = None,
        auto_verify: bool = True,
        require_price_info: bool = True,
        receipt_screenshots: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Validates and records an order submission using solely the Google Play Order ID.
        Uses GooglePlayService.verify_order_by_id (orders.get) to look up the order across owned packages.
        If verified and eligible, automatically determines GPC vs Coupon, rounds List Price,
        calculates category reward BDT, and atomically approves and credits user ledger.
        If invalid/canceled/refunded, rejects with 0 credit.
        If pending, saves as PENDING_REVIEW (PURCHASE_PENDING) with 0 credit.
        If price info missing and require_price_info is True, saves as PENDING_REVIEW for manual classification.
        Returns: (success: bool, status_tag: str, order_data: dict | None)
        """
        if is_user_suspended(user_id, db=self.db, firestore_repo=self.firestore_repo):
            logger.warning("Blocked order submission for suspended user_id=%s", user_id)
            return False, "ACCOUNT_SUSPENDED: Account is suspended and cannot submit orders.", None

        normalized_id = self.normalize_order_id(raw_order_id)
        if not normalized_id:
            return False, "INVALID_ORDER_ID", None

        # 1. Order ID Duplicate Detection Check
        dup = self.check_duplicate(normalized_id)
        if dup:
            claimant = self._resolve_claimant_username(dup)
            return (
                False,
                f"DUPLICATE_FOUND: This order ID was already submitted by {claimant}. Each order can only be claimed once.",
                None,
            )

        order_code = f"ORD-{uuid.uuid4().hex[:8].upper()}"

        # 2. Determine if Auto-Verification is possible
        can_auto_verify = (
            auto_verify
            and self.google_play_service is not None
            and self.google_play_service.has_credentials()
        )

        if not can_auto_verify:
            # Fallback cleanly to manual review queue without attempting API calls
            order_dict = {
                "id": len(self._runtime_orders) + 1,
                "order_code": order_code,
                "user_id": user_id,
                "developer_reference": "GooglePlay",
                "order_id_normalized": normalized_id,
                "product_description": "Order submitted for manual review",
                "purchase_date": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "submission_status": "PENDING_REVIEW",
                "verification_status": "NOT_CHECKED",
                "financial_status": "NOT_ELIGIBLE",
                "review_note": "Auto-verification disabled or service unconfigured",
                "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._runtime_orders[order_code] = order_dict

            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.create_order(order_dict)
                    logger.info("Order %s (%s) queued for manual review (auto-verify off).", order_code, normalized_id)
                    return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)
                except Exception as exc:
                    logger.error("Firestore create_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        cursor = conn.execute(
                            """
                            INSERT INTO orders (
                                order_code, user_id, developer_reference,
                                order_id_normalized, product_description, purchase_date,
                                submission_status, verification_status, financial_status,
                                review_note
                            ) VALUES (
                                ?, ?, 'GooglePlay',
                                ?, 'Order submitted for manual review', CURRENT_TIMESTAMP,
                                'PENDING_REVIEW', 'NOT_CHECKED', 'NOT_ELIGIBLE',
                                'Auto-verification disabled or service unconfigured'
                            );
                            """,
                            (order_code, user_id, normalized_id),
                        )
                        order_db_id = cursor.lastrowid
                        order_dict["id"] = order_db_id
                        row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        logger.info("Order %s (%s) queued for manual review (auto-verify off).", order_code, normalized_id)
                        res_dict = {**order_dict, **dict(row)}
                        return True, "MANUAL_REVIEW_QUEUED", res_dict
                except Exception as exc:
                    logger.warning("DB auto-verify disabled order fallback to in-memory: %s", exc)

            logger.info("Order %s (%s) queued for manual review (auto-verify off, in-memory).", order_code, normalized_id)
            return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)

        # Optional Screenshot Validation (if screenshots were provided)
        if receipt_screenshots:
            if not isinstance(receipt_screenshots, list):
                receipt_screenshots = [receipt_screenshots]
            for scr in receipt_screenshots:
                if not isinstance(scr, dict) or not scr.get("file_id") or not str(scr.get("file_id")).strip():
                    return False, "INVALID_SCREENSHOT: Every screenshot must have a valid non-empty 'file_id'", None
                sz = scr.get("file_size")
                if sz is not None and isinstance(sz, (int, float)) and sz > MAX_SCREENSHOT_BYTES:
                    return False, f"INVALID_SCREENSHOT: File size {sz} exceeds 20MB limit", None
                fn = scr.get("file_name", "")
                if fn and "." in fn:
                    ext = f".{fn.rsplit('.', 1)[-1].lower()}"
                    if ext not in VALID_SCREENSHOT_EXTENSIONS:
                        return False, f"INVALID_SCREENSHOT: File '{fn}' has unsupported extension '{ext}'", None
                mime = scr.get("mime_type", "")
                if mime and not (mime.startswith("image/") or mime == "application/pdf"):
                    return False, f"INVALID_SCREENSHOT: Unsupported format '{mime}'", None

        # 3. Authoritative Google Play Lookup via orders.get
        logger.info("Invoking Google Play orders.get for orderId=%s (order_code=%s)", normalized_id, order_code)
        verify_res: VerificationResult = self.google_play_service.verify_order_by_id(normalized_id)

        # 4. Check for Purchase Token replay if API returned a purchase token
        tok_hash = None
        if verify_res.purchase_token:
            tok_hash = hash_token(verify_res.purchase_token)
            dup_token = self.check_token_duplicate(tok_hash)
            if dup_token:
                claimant_tok = self._resolve_claimant_username(dup_token)
                logger.warning(
                    "Replay token detected for order %s via token %s. Matched order: %s",
                    normalized_id, mask_token(verify_res.purchase_token), dup_token["order_code"],
                )
                return (
                    False,
                    f"DUPLICATE_TOKEN_FOUND: The purchase token for {normalized_id} was already redeemed by {claimant_tok}.",
                    None,
                )

        # 5. Process Verification Outcomes
        v_data = json.dumps(verify_res.sanitized_details) if verify_res.sanitized_details else None

        if verify_res.status == VerificationStatus.VERIFIED:
            details_dict = verify_res.sanitized_details if isinstance(verify_res.sanitized_details, dict) else {}
            raw_purchase_time = (
                verify_res.purchase_time_millis
                or details_dict.get("purchase_time_millis")
                or details_dict.get("purchased_at")
                or details_dict.get("purchase_date")
            )
            purchase_dt = parse_purchase_datetime(raw_purchase_time)

            if purchase_dt is None:
                # Missing or unverifiable purchase date: hold in PENDING_REVIEW, 0 credit!
                order_dict = {
                    "id": len(self._runtime_orders) + 1,
                    "order_code": order_code,
                    "user_id": user_id,
                    "application_package": verify_res.package_name,
                    "developer_reference": "GooglePlay",
                    "order_id_normalized": normalized_id,
                    "product_id": verify_res.product_id,
                    "purchase_token_hash": tok_hash,
                    "product_description": f"Product: {verify_res.product_id or 'Unknown'}",
                    "purchase_date": None,
                    "expiration_date": None,
                    "expire_at": None,
                    "is_expired": False,
                    "submission_status": "PENDING_REVIEW",
                    "verification_status": "DATE_UNVERIFIABLE",
                    "financial_status": "NOT_ELIGIBLE",
                    "reward_amount_minor": 0,
                    "review_note": "Original purchase date missing or unverifiable from Google Play; queued for manual review",
                    "verification_data": v_data,
                    "verified_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                    "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                }
                self._runtime_orders[order_code] = order_dict

                if self.firestore_repo is not None:
                    try:
                        self.firestore_repo.create_order(order_dict)
                        logger.info("Order %s held in PENDING_REVIEW: purchase date missing.", order_code)
                        return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)
                    except Exception as exc:
                        logger.error("Firestore create_order failed: %s", exc)
                        return False, f"PERSISTENCE_ERROR: {exc}", None

                if self.db is not None:
                    try:
                        with self.db.transaction() as conn:
                            cursor = conn.execute(
                                """
                                INSERT INTO orders (
                                    order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_id, purchase_token_hash,
                                    product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    review_note, verification_data, verified_at
                                ) VALUES (
                                    ?, ?, ?, 'GooglePlay',
                                    ?, ?, ?,
                                    ?, NULL,
                                    'PENDING_REVIEW', 'DATE_UNVERIFIABLE', 'NOT_ELIGIBLE',
                                    'Original purchase date missing or unverifiable from Google Play; queued for manual review', ?, CURRENT_TIMESTAMP
                                );
                                """,
                                (
                                    order_code,
                                    user_id,
                                    verify_res.package_name,
                                    normalized_id,
                                    verify_res.product_id,
                                    tok_hash,
                                    f"Product: {verify_res.product_id or 'Unknown'}",
                                    v_data,
                                ),
                            )
                            order_db_id = cursor.lastrowid
                            order_dict["id"] = order_db_id
                            row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                            logger.info("Order %s held in PENDING_REVIEW: purchase date missing.", order_code)
                            res_dict = {**order_dict, **dict(row)}
                            return True, "MANUAL_REVIEW_QUEUED", res_dict
                    except Exception as exc:
                        logger.warning("DB date unverifiable order fallback: %s", exc)

                logger.info("Order %s held in PENDING_REVIEW: purchase date missing (in-memory).", order_code)
                return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)

            # Triple Eligibility Check:
            # Condition 0: Must satisfy Common Purchase Start Date/Time (Global cutoff)
            common_start_dt = self.get_common_purchase_start_time()
            if common_start_dt is None:
                logger.error("Order %s submission blocked: common_purchase_start_time is unconfigured.", order_code)
                return False, "CONFIGURATION_ERROR: Common purchase start date/time is unconfigured", None

            common_start_utc = common_start_dt.astimezone(timezone.utc) if common_start_dt.tzinfo else common_start_dt.replace(tzinfo=timezone.utc)
            purchase_utc = purchase_dt.astimezone(timezone.utc) if purchase_dt.tzinfo else purchase_dt.replace(tzinfo=timezone.utc)
            purchase_date_str = purchase_dt.strftime("%Y-%m-%d %H:%M:%S")

            if purchase_utc <= common_start_utc:
                # ORDER PURCHASED BEFORE OR AT COMMON PURCHASE START: Reject immediately with 0 credit!
                order_dict = {
                    "id": len(self._runtime_orders) + 1,
                    "order_code": order_code,
                    "user_id": user_id,
                    "application_package": verify_res.package_name,
                    "developer_reference": "GooglePlay",
                    "order_id_normalized": normalized_id,
                    "product_id": verify_res.product_id,
                    "purchase_token_hash": tok_hash,
                    "product_description": f"Product: {verify_res.product_id or 'Unknown'}",
                    "purchase_date": purchase_date_str,
                    "expiration_date": None,
                    "expire_at": None,
                    "is_expired": True,
                    "submission_status": "REJECTED",
                    "verification_status": "PURCHASE_BEFORE_COMMON_START",
                    "financial_status": "NOT_ELIGIBLE",
                    "reward_amount_minor": 0,
                    "review_note": f"Order purchased at or before common purchase start date/time (purchased: {purchase_date_str}, common_start: {common_start_utc.strftime('%Y-%m-%d %H:%M:%S')})",
                    "verification_data": v_data,
                    "verified_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                    "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                }
                self._runtime_orders[order_code] = order_dict

                if self.firestore_repo is not None:
                    try:
                        self.firestore_repo.create_order(order_dict)
                    except Exception as exc:
                        logger.error("Firestore create_order failed: %s", exc)
                        return False, f"PERSISTENCE_ERROR: {exc}", None

                if self.db is not None:
                    try:
                        with self.db.transaction() as conn:
                            cursor = conn.execute(
                                """
                                INSERT INTO orders (
                                    order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_id, purchase_token_hash,
                                    product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    review_note, verification_data, verified_at
                                ) VALUES (
                                    ?, ?, ?, 'GooglePlay',
                                    ?, ?, ?,
                                    ?, ?,
                                    'REJECTED', 'PURCHASE_BEFORE_COMMON_START', 'NOT_ELIGIBLE',
                                    ?, ?, CURRENT_TIMESTAMP
                                );
                                """,
                                (
                                    order_code,
                                    user_id,
                                    verify_res.package_name,
                                    normalized_id,
                                    verify_res.product_id,
                                    tok_hash,
                                    f"Product: {verify_res.product_id or 'Unknown'}",
                                    purchase_date_str,
                                    "Order purchased at or before common purchase start date/time",
                                    v_data,
                                ),
                            )
                            order_db_id = cursor.lastrowid
                            order_dict["id"] = order_db_id
                    except Exception as exc:
                        logger.warning("DB rejected before common start fallback: %s", exc)

                logger.warning(
                    "Order %s (%s) rejected: PURCHASE_BEFORE_COMMON_START (purchased=%s, common_start=%s)",
                    order_code,
                    normalized_id,
                    purchase_date_str,
                    common_start_utc,
                )
                return False, "PURCHASE_BEFORE_COMMON_START", dict(order_dict)

            # Condition 1b: Must be purchased at or after 2026-12-02 14:00:00 (2:00 PM) Asia/Dhaka
            now_dt = self.get_now()
            is_before_2pm_bst, purchase_bst, today_2pm_bst = check_today_2pm_bst_cutoff(purchase_utc, now_dt)
            if is_before_2pm_bst:
                bst_str = purchase_bst.strftime("%Y-%m-%d %I:%M:%S %p BST")
                cutoff_str = today_2pm_bst.strftime("%Y-%m-%d %H:%M:%S BST")
                note_2pm = f"Order purchased before Dec 2, 2026 2:00 PM BST (purchased: {bst_str}, cutoff: {cutoff_str})"
                order_dict = {
                    "id": len(self._runtime_orders) + 1,
                    "order_code": order_code,
                    "user_id": user_id,
                    "application_package": verify_res.package_name,
                    "developer_reference": "GooglePlay",
                    "order_id_normalized": normalized_id,
                    "product_id": verify_res.product_id,
                    "purchase_token_hash": tok_hash,
                    "product_description": f"Product: {verify_res.product_id or 'Unknown'}",
                    "purchase_date": purchase_date_str,
                    "purchase_time_bst": bst_str,
                    "expiration_date": None,
                    "expire_at": None,
                    "is_expired": False,
                    "submission_status": "REJECTED",
                    "verification_status": "PURCHASE_BEFORE_TODAY_2PM_BST",
                    "financial_status": "NOT_ELIGIBLE",
                    "reward_amount_minor": 0,
                    "review_note": note_2pm,
                    "verification_data": v_data,
                    "verified_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                    "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                }
                self._runtime_orders[order_code] = order_dict

                if self.firestore_repo is not None:
                    try:
                        self.firestore_repo.create_order(order_dict)
                    except Exception as exc:
                        logger.error("Firestore create_order failed: %s", exc)
                        return False, f"PERSISTENCE_ERROR: {exc}", None

                if self.db is not None:
                    try:
                        with self.db.transaction() as conn:
                            cursor = conn.execute(
                                """
                                INSERT INTO orders (
                                    order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_id, purchase_token_hash,
                                    product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    review_note, verification_data, verified_at
                                ) VALUES (
                                    ?, ?, ?, 'GooglePlay',
                                    ?, ?, ?,
                                    ?, ?,
                                    'REJECTED', 'PURCHASE_BEFORE_TODAY_2PM_BST', 'NOT_ELIGIBLE',
                                    ?, ?, CURRENT_TIMESTAMP
                                );
                                """,
                                (
                                    order_code,
                                    user_id,
                                    verify_res.package_name,
                                    normalized_id,
                                    verify_res.product_id,
                                    tok_hash,
                                    f"Product: {verify_res.product_id or 'Unknown'}",
                                    purchase_date_str,
                                    note_2pm,
                                    v_data,
                                ),
                            )
                            order_dict["id"] = cursor.lastrowid
                    except Exception as exc:
                        logger.warning("DB rejected before 2pm BST fallback: %s", exc)

                logger.warning(
                    "Order %s (%s) rejected: PURCHASE_BEFORE_TODAY_2PM_BST (purchased_bst=%s, cutoff_bst=%s)",
                    order_code,
                    normalized_id,
                    bst_str,
                    cutoff_str,
                )
                return False, "PURCHASE_BEFORE_TODAY_2PM_BST", dict(order_dict)

            # Condition 2: Must be purchased within 30 days of submission
            is_future = purchase_utc > (now_dt + timedelta(seconds=60))
            is_expired, expiration_dt = check_order_expiration(purchase_utc, now_dt, days=30)
            expiration_date_str = expiration_dt.strftime("%Y-%m-%d %H:%M:%S")
            expire_at_str = expiration_date_str

            if is_expired or is_future:
                # ORDER EXPIRED / INELIGIBLE: Reject immediately with 0 credit!
                status_tag = "FUTURE_PURCHASE_DATE" if is_future else "ORDER_EXPIRED"
                note = f"Order purchase date in future: purchased {purchase_date_str}" if is_future else f"Order expired: purchased {purchase_date_str}, expired {expiration_date_str}"
                order_dict = {
                    "id": len(self._runtime_orders) + 1,
                    "order_code": order_code,
                    "user_id": user_id,
                    "application_package": verify_res.package_name,
                    "developer_reference": "GooglePlay",
                    "order_id_normalized": normalized_id,
                    "product_id": verify_res.product_id,
                    "purchase_token_hash": tok_hash,
                    "product_description": f"Product: {verify_res.product_id or 'Unknown'}",
                    "purchase_date": purchase_date_str,
                    "expiration_date": expiration_date_str,
                    "expire_at": expire_at_str,
                    "is_expired": True,
                    "is_future": is_future,
                    "submission_status": "REJECTED",
                    "verification_status": status_tag,
                    "financial_status": "NOT_ELIGIBLE",
                    "reward_amount_minor": 0,
                    "review_note": note,
                    "verification_data": v_data,
                    "verified_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                    "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                }
                self._runtime_orders[order_code] = order_dict

                if self.firestore_repo is not None:
                    try:
                        self.firestore_repo.create_order(order_dict)
                    except Exception as exc:
                        logger.error("Firestore create_order failed: %s", exc)
                        return False, f"PERSISTENCE_ERROR: {exc}", None

                if self.db is not None:
                    try:
                        with self.db.transaction() as conn:
                            cursor = conn.execute(
                                """
                                INSERT INTO orders (
                                    order_code, user_id, application_package, developer_reference,
                                    order_id_normalized, product_id, purchase_token_hash,
                                    product_description, purchase_date,
                                    submission_status, verification_status, financial_status,
                                    review_note, verification_data, verified_at
                                ) VALUES (
                                    ?, ?, ?, 'GooglePlay',
                                    ?, ?, ?,
                                    ?, ?,
                                    'REJECTED', ?, 'NOT_ELIGIBLE',
                                    ?, ?, CURRENT_TIMESTAMP
                                );
                                """,
                                (
                                    order_code,
                                    user_id,
                                    verify_res.package_name,
                                    normalized_id,
                                    verify_res.product_id,
                                    tok_hash,
                                    f"Product: {verify_res.product_id or 'Unknown'}",
                                    purchase_date_str,
                                    status_tag,
                                    note,
                                    v_data,
                                ),
                            )
                            order_db_id = cursor.lastrowid
                            order_dict["id"] = order_db_id
                    except Exception as exc:
                        logger.warning("DB expired order fallback: %s", exc)

                logger.warning("Order %s (%s) rejected: %s (purchased=%s, expired=%s)", order_code, normalized_id, status_tag, purchase_date_str, expiration_date_str)
                return False, status_tag, dict(order_dict)

            list_price = verify_res.list_price
            total_price = verify_res.total_price

            order_currency = verify_res.currency
            if not order_currency and verify_res.sanitized_details and isinstance(verify_res.sanitized_details, dict):
                order_currency = verify_res.sanitized_details.get("currency")
            if not order_currency and verify_res.sanitized_details and isinstance(verify_res.sanitized_details, dict):
                try:
                    _, _, det_curr = self.gpc_coupon_service.extract_order_prices(
                        verify_res.sanitized_details, return_currency=True
                    )
                    if det_curr:
                        order_currency = det_curr
                except Exception:
                    pass
            if not order_currency and v_data:
                try:
                    v_dict = json.loads(v_data) if isinstance(v_data, str) else v_data
                    if isinstance(v_dict, dict):
                        order_currency = self.gpc_coupon_service.extract_currency(v_dict)
                except Exception:
                    pass

            # Strict Financial Safety Guard: Authoritative Currency Validation (Unsupported Currency)
            # When an order was purchased in an unsupported currency (e.g. EUR, JPY, AUD, CAD),
            # halt immediately and queue for manual review with 0 credit.
            if order_currency and str(order_currency).strip().upper() not in self.gpc_coupon_service.SUPPORTED_CURRENCIES:
                logger.warning(
                    "Order %s (%s) has unsupported currency '%s'; queued for manual classification",
                    order_code,
                    normalized_id,
                    order_currency,
                )
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note=f"Google Play order currency '{order_currency}' is missing or unsupported; queued for manual classification",
                    list_price=list_price,
                    total_price=total_price,
                    currency=order_currency,
                )

            # Auto-Only Order Processing: If total_price is missing or unprovided by Google Play API,
            # auto-fill from list_price (GPC purchase) to eliminate PENDING_REVIEW queueing.
            if (total_price is None or total_price < Decimal("0")) and list_price is not None and list_price > Decimal("0"):
                total_price = list_price

            # If list_price is missing, auto-fill from total_price
            if (list_price is None or list_price <= Decimal("0")) and total_price is not None and total_price > Decimal("0"):
                list_price = total_price

            # Strict Financial Safety Guard 1: Missing or unparseable List Price
            if list_price is None:
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note="Google Play order missing price details; queued for manual classification",
                    list_price=None,
                    total_price=total_price,
                    currency=order_currency,
                )

            # Strict Financial Safety Guard 2: Zero or negative List Price
            if list_price <= Decimal("0"):
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note="Google Play order list price is zero or non-positive; queued for manual classification",
                    list_price=list_price,
                    total_price=total_price,
                    currency=order_currency,
                )

            # Strict Financial Safety Guard 3: Missing or negative Total Price
            if total_price is None or total_price < Decimal("0"):
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note="Google Play order missing total price; queued for manual classification",
                    list_price=list_price,
                    total_price=None,
                    currency=order_currency,
                )

            # Strict Financial Safety Guard: Missing Currency Validation
            # Never silently default missing or unknown currency to USD.
            if not order_currency:
                logger.warning(
                    "Order %s (%s) has missing currency; queued for manual classification",
                    order_code,
                    normalized_id,
                )
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note="Google Play order currency 'MISSING' is missing or unsupported; queued for manual classification",
                    list_price=list_price,
                    total_price=total_price,
                    currency=None,
                )

            order_currency = str(order_currency).strip().upper()

            # Strict Financial Safety Guard 4: Category Classification
            s_details = verify_res.sanitized_details if isinstance(verify_res.sanitized_details, dict) else {}
            tax_amt = s_details.get("tax_amount")
            explicit_coupon = bool(s_details.get("has_explicit_coupon"))
            detected_category, diff = self.gpc_coupon_service.detect_order_category(
                list_price,
                total_price,
                currency=order_currency,
                tax_amount=tax_amt,
                explicit_coupon=explicit_coupon,
            )
            if not detected_category or detected_category not in ("GPC", "Coupon"):
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note="Google Play order prices unclassifiable; queued for manual classification",
                    list_price=list_price,
                    total_price=total_price,
                )

            # Strict Financial Safety Guard 5: Exact List Price and Reward Calculation
            try:
                exact_list_price = self.gpc_coupon_service.parse_price(list_price)
                if exact_list_price is None or exact_list_price <= Decimal("0"):
                    raise ValueError(f"Invalid list_price: {list_price}")
                rounded_amount = exact_list_price
            except Exception as exc:
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note=f"Failed to parse list price: {exc}; queued for manual review",
                    list_price=list_price,
                    total_price=total_price,
                )

            if exact_list_price <= Decimal("0"):
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note="Order list price is zero; queued for manual review",
                    list_price=list_price,
                    total_price=total_price,
                )

            if hasattr(self.gpc_coupon_service, "is_currency_supported"):
                if not self.gpc_coupon_service.is_currency_supported(order_currency):
                    logger.warning("Order %s has inactive or unsupported currency '%s'; queued for manual classification", order_code, order_currency)
                    return self._create_manual_review_order(
                        order_code=order_code,
                        user_id=user_id,
                        verify_res=verify_res,
                        normalized_id=normalized_id,
                        tok_hash=tok_hash,
                        v_data=v_data,
                        purchase_date_str=purchase_date_str,
                        expiration_date_str=expiration_date_str,
                        expire_at_str=expire_at_str,
                        review_note=f"Currency '{order_currency}' is inactive or unsupported; queued for manual classification",
                        list_price=list_price,
                        total_price=total_price,
                    )

            category_rate = self.gpc_coupon_service.get_rate(detected_category, order_currency)
            user_custom_paisa = self.get_custom_user_rate(user_id, item_type=detected_category)
            if user_custom_paisa is not None and user_custom_paisa > 0:
                category_rate = Decimal(str(user_custom_paisa)) / Decimal("100")
            applied_ratio = self.gpc_coupon_service.get_conversion_ratio(order_currency)
            applied_rule_id = None
            if hasattr(self.gpc_coupon_service, "pricing_service") and self.gpc_coupon_service.pricing_service and (user_custom_paisa is None or user_custom_paisa <= 0):
                reward_bdt, applied_ratio, applied_rule_id = self.gpc_coupon_service.pricing_service.calculate_reward_with_rules(
                    exact_list_price, detected_category, order_currency
                )
            else:
                reward_bdt = self.gpc_coupon_service.calculate_reward_bdt(exact_list_price, detected_category, category_rate, currency=order_currency)
            paisa_to_credit = int((reward_bdt * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

            if paisa_to_credit <= 0:
                return self._create_manual_review_order(
                    order_code=order_code,
                    user_id=user_id,
                    verify_res=verify_res,
                    normalized_id=normalized_id,
                    tok_hash=tok_hash,
                    v_data=v_data,
                    purchase_date_str=purchase_date_str,
                    expiration_date_str=expiration_date_str,
                    expire_at_str=expire_at_str,
                    review_note="Calculated reward is zero; queued for manual review",
                    list_price=list_price,
                    total_price=total_price,
                )

            item_type = detected_category
            now_verified_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

            # Auto-approved directly to available balance for both GPC and Coupon orders
            approval_fields = {
                "submission_status": "APPROVED",
                "verification_status": "GOOGLE_API_CONFIRMED",
                "financial_status": "CREDITED",
                "reward_amount_minor": paisa_to_credit,
                "reviewed_by": 0,
                "reviewed_at": now_verified_str,
                "review_note": f"Auto-verified by Google Play Developer API orders.get ({item_type}: List={list_price}, Total={total_price}, Rounded={rounded_amount})",
                "verification_data": v_data,
                "verified_at": now_verified_str,
                "updated_at": now_verified_str,
            }
            if receipt_screenshots:
                approval_fields["receipt_screenshots"] = receipt_screenshots
                approval_fields["evidence_file_id"] = (
                    receipt_screenshots[0].get("file_id")
                    if isinstance(receipt_screenshots[0], dict)
                    else str(receipt_screenshots[0])
                )
            order_dict = {
                "id": len(self._runtime_orders) + 1,
                "order_code": order_code,
                "user_id": user_id,
                "application_package": verify_res.package_name,
                "developer_reference": "GooglePlay",
                "order_id_normalized": normalized_id,
                "product_id": verify_res.product_id,
                "purchase_token_hash": tok_hash,
                "product_description": f"In-App Product: {verify_res.product_id or 'Auto-Detected'}",
                "purchase_date": purchase_date_str,
                "expiration_date": expiration_date_str,
                "expire_at": expire_at_str,
                "is_expired": False,
                "item_type": item_type,
                "order_type": item_type,
                "category": item_type,
                "currency": order_currency,
                "list_price": float(list_price) if list_price is not None else None,
                "total_price": float(total_price) if total_price is not None else None,
                "rounded_amount": float(rounded_amount) if rounded_amount is not None else None,
                "unit_amount": float((exact_list_price / applied_ratio).quantize(Decimal("0.0001")).normalize()) if (exact_list_price is not None and applied_ratio and applied_ratio > Decimal("0")) else None,
                "product_amount": float((exact_list_price / applied_ratio).quantize(Decimal("0.0001")).normalize()) if (exact_list_price is not None and applied_ratio and applied_ratio > Decimal("0")) else None,
                "category_rate": float(category_rate) if category_rate is not None else None,
                "applied_conversion_ratio": float(applied_ratio) if applied_ratio is not None else None,
                "applied_reward_rate": float(category_rate) if category_rate is not None else None,
                "applied_pricing_rule_id": applied_rule_id,
                "calculation_metadata": {
                    "currency": order_currency,
                    "list_price": float(list_price) if list_price is not None else None,
                    "conversion_ratio": float(applied_ratio) if applied_ratio is not None else None,
                    "reward_rate": float(category_rate) if category_rate is not None else None,
                    "reward_type": item_type,
                    "reward_bdt": float(reward_bdt),
                    "applied_rule_id": applied_rule_id,
                    "calculated_at": now_verified_str,
                },
                "submission_status": "APPROVED",
                "verification_status": "GOOGLE_API_CONFIRMED",
                "financial_status": "CREDITED",
                "reward_amount_minor": paisa_to_credit,
                "reviewed_by": 0,
                "reviewed_at": now_verified_str,
                "review_note": f"Auto-verified by Google Play Developer API orders.get ({item_type}: List={list_price}, Total={total_price}, Rounded={rounded_amount})",
                "verification_data": v_data,
                "verified_at": now_verified_str,
                "created_at": now_verified_str,
                "updated_at": now_verified_str,
            }
            if receipt_screenshots:
                order_dict["receipt_screenshots"] = receipt_screenshots
                order_dict["evidence_file_id"] = approval_fields.get("evidence_file_id")

            order_db_id = order_dict["id"]

            if self.firestore_repo is not None:
                order_updates_payload = {**order_dict, **approval_fields}
                try:
                    credit_ok = self.firestore_repo.atomic_credit_order(
                        user_id=user_id,
                        order_code=order_code,
                        amount_minor=paisa_to_credit,
                        item_type=item_type,
                        order_updates=order_updates_payload,
                    )
                    if not credit_ok:
                        logger.error("Firestore atomic_credit_order returned False for %s", order_code)
                        return False, "PERSISTENCE_TRANSACTION_FAILED", None
                    order_dict.update(approval_fields)
                    self._runtime_orders[order_code] = order_dict
                    logger.info("Order %s (%s) verified as %s and credited with %s paisa in Firestore.", order_code, normalized_id, item_type, paisa_to_credit)
                    return True, "VERIFIED", dict(order_dict)
                except Exception as exc:
                    logger.error("Firestore atomic_credit_order fallback error: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            order_dict.update(approval_fields)
            self._runtime_orders[order_code] = order_dict

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        cursor = conn.execute(
                            """
                            INSERT INTO orders (
                                order_code, user_id, application_package, developer_reference,
                                order_id_normalized, product_id, purchase_token_hash,
                                product_description, purchase_date, item_type,
                                list_price, total_price, rounded_amount, category_rate,
                                submission_status, verification_status, financial_status,
                                reward_amount_minor, reviewed_by, reviewed_at, review_note,
                                verification_data, verified_at
                            ) VALUES (
                                ?, ?, ?, 'GooglePlay',
                                ?, ?, ?,
                                ?, ?, ?,
                                ?, ?, ?, ?,
                                'APPROVED', 'GOOGLE_API_CONFIRMED', 'CREDITED',
                                ?, 0, CURRENT_TIMESTAMP, ?,
                                ?, CURRENT_TIMESTAMP
                            );
                            """,
                            (
                                order_code,
                                user_id,
                                verify_res.package_name,
                                normalized_id,
                                verify_res.product_id,
                                tok_hash,
                                f"In-App Product: {verify_res.product_id or 'Auto-Detected'}",
                                purchase_date_str,
                                item_type,
                                float(list_price) if list_price is not None else None,
                                float(total_price) if total_price is not None else None,
                                float(rounded_amount) if rounded_amount is not None else None,
                                float(category_rate) if category_rate is not None else None,
                                paisa_to_credit,
                                approval_fields["review_note"],
                                v_data,
                            ),
                        )
                        order_db_id = cursor.lastrowid
                        order_dict["id"] = order_db_id

                        # Append credit to immutable ledger with strict idempotency key
                        idempotency_key = f"order_credit_{order_db_id}"
                        if self.ledger_service:
                            self.ledger_service.append_entry(
                                user_id=user_id,
                                entry_type="ORDER_CREDIT",
                                amount_minor=paisa_to_credit,
                                created_by="SYSTEM_GOOGLE_PLAY_API",
                                related_order_id=order_db_id,
                                reason=f"Auto-verified {item_type} order {order_code} ({normalized_id})",
                                idempotency_key=idempotency_key,
                                conn=conn,
                            )
                        row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        logger.info("Order %s (%s) verified as %s and credited with %s paisa.", order_code, normalized_id, item_type, paisa_to_credit)
                        res_dict = {**order_dict, **dict(row)}
                        return True, "VERIFIED", res_dict
                except Exception as exc:
                    logger.warning("DB verified order insert fallback to in-memory: %s", exc)

            if self.ledger_service and self.firestore_repo is None:
                self.ledger_service.append_entry(
                    user_id=user_id,
                    entry_type="ORDER_CREDIT",
                    amount_minor=paisa_to_credit,
                    created_by="SYSTEM_GOOGLE_PLAY_API",
                    related_order_id=order_db_id,
                    reason=f"Auto-verified {item_type} order {order_code} ({normalized_id})",
                    idempotency_key=f"order_credit_{order_db_id}",
                )
            logger.info("Order %s (%s) verified as %s and credited with %s paisa (in-memory).", order_code, normalized_id, item_type, paisa_to_credit)
            return True, "VERIFIED", dict(order_dict)

        elif verify_res.status in (VerificationStatus.INVALID_PURCHASE, VerificationStatus.PURCHASE_CANCELED):
            s_det = verify_res.sanitized_details if isinstance(verify_res.sanitized_details, dict) else {}
            is_explicit_refund = (
                bool(s_det.get("is_refunded"))
                or bool(s_det.get("has_refund_details"))
                or str(verify_res.order_state or "").strip().upper() in ("REFUNDED", "PARTIALLY_REFUNDED", "PENDING_REFUND", "VOIDED")
                or "refund" in str(verify_res.message or "").lower()
            )
            sub_st = "REFUNDED" if is_explicit_refund else "REJECTED"
            ver_st = "GOOGLE_API_REFUNDED" if is_explicit_refund else "GOOGLE_API_FAILED"
            order_dict = {
                "id": len(self._runtime_orders) + 1,
                "order_code": order_code,
                "user_id": user_id,
                "application_package": verify_res.package_name,
                "developer_reference": "GooglePlay",
                "order_id_normalized": normalized_id,
                "product_id": verify_res.product_id,
                "purchase_token_hash": tok_hash,
                "product_description": f"Product: {verify_res.product_id or 'Unknown'}",
                "purchase_date": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "submission_status": sub_st,
                "verification_status": ver_st,
                "financial_status": "NOT_ELIGIBLE",
                "reward_amount_minor": 0,
                "is_refunded": is_explicit_refund,
                "refund_source": "GOOGLE_PLAY_VERIFY" if is_explicit_refund else None,
                "review_note": f"Rejected by Google Play: {verify_res.message}",
                "verification_data": v_data,
                "verified_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._runtime_orders[order_code] = order_dict

            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.create_order(order_dict)
                    logger.warning("Order %s (%s) rejected by Google Play API: %s", order_code, normalized_id, verify_res.message)
                    return True, "REJECTED_BY_API", dict(order_dict)
                except Exception as exc:
                    logger.error("Firestore create_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        cursor = conn.execute(
                            """
                            INSERT INTO orders (
                                order_code, user_id, application_package, developer_reference,
                                order_id_normalized, product_id, purchase_token_hash,
                                product_description, purchase_date,
                                submission_status, verification_status, financial_status,
                                review_note, verification_data, verified_at
                            ) VALUES (
                                ?, ?, ?, 'GooglePlay',
                                ?, ?, ?,
                                ?, CURRENT_TIMESTAMP,
                                'REJECTED', 'GOOGLE_API_FAILED', 'NOT_ELIGIBLE',
                                ?, ?, CURRENT_TIMESTAMP
                            );
                            """,
                            (
                                order_code,
                                user_id,
                                verify_res.package_name,
                                normalized_id,
                                verify_res.product_id,
                                tok_hash,
                                f"Product: {verify_res.product_id or 'Unknown'}",
                                f"Rejected by Google Play: {verify_res.message}",
                                v_data,
                            ),
                        )
                        order_db_id = cursor.lastrowid
                        order_dict["id"] = order_db_id
                        row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        logger.warning("Order %s (%s) rejected by Google Play API: %s", order_code, normalized_id, verify_res.message)
                        res_dict = {**order_dict, **dict(row)}
                        return True, "REJECTED_BY_API", res_dict
                except Exception as exc:
                    logger.warning("DB rejected order fallback to in-memory: %s", exc)

            logger.warning("Order %s (%s) rejected by Google Play API (in-memory): %s", order_code, normalized_id, verify_res.message)
            return True, "REJECTED_BY_API", dict(order_dict)

        elif verify_res.status == VerificationStatus.PURCHASE_PENDING:
            order_dict = {
                "id": len(self._runtime_orders) + 1,
                "order_code": order_code,
                "user_id": user_id,
                "application_package": verify_res.package_name,
                "developer_reference": "GooglePlay",
                "order_id_normalized": normalized_id,
                "product_id": verify_res.product_id,
                "purchase_token_hash": tok_hash,
                "product_description": f"Product: {verify_res.product_id or 'Unknown'}",
                "purchase_date": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "submission_status": "PENDING_REVIEW",
                "verification_status": "PURCHASE_PENDING",
                "financial_status": "NOT_ELIGIBLE",
                "review_note": f"Payment pending on Google Play: {verify_res.message}",
                "verification_data": v_data,
                "verified_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._runtime_orders[order_code] = order_dict

            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.create_order(order_dict)
                    logger.info("Order %s (%s) payment pending on Google Play: %s", order_code, normalized_id, verify_res.message)
                    return True, "PURCHASE_PENDING", dict(order_dict)
                except Exception as exc:
                    logger.error("Firestore create_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        cursor = conn.execute(
                            """
                            INSERT INTO orders (
                                order_code, user_id, application_package, developer_reference,
                                order_id_normalized, product_id, purchase_token_hash,
                                product_description, purchase_date,
                                submission_status, verification_status, financial_status,
                                review_note, verification_data, verified_at
                            ) VALUES (
                                ?, ?, ?, 'GooglePlay',
                                ?, ?, ?,
                                ?, CURRENT_TIMESTAMP,
                                'PENDING_REVIEW', 'PURCHASE_PENDING', 'NOT_ELIGIBLE',
                                ?, ?, CURRENT_TIMESTAMP
                            );
                            """,
                            (
                                order_code,
                                user_id,
                                verify_res.package_name,
                                normalized_id,
                                verify_res.product_id,
                                tok_hash,
                                f"Product: {verify_res.product_id or 'Unknown'}",
                                f"Payment pending on Google Play: {verify_res.message}",
                                v_data,
                            ),
                        )
                        order_db_id = cursor.lastrowid
                        order_dict["id"] = order_db_id
                        row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        logger.info("Order %s (%s) payment pending on Google Play.", order_code, normalized_id)
                        res_dict = {**order_dict, **dict(row)}
                        return True, "PURCHASE_PENDING", res_dict
                except Exception as exc:
                    logger.warning("DB pending order fallback to in-memory: %s", exc)

            logger.info("Order %s (%s) payment pending on Google Play (in-memory).", order_code, normalized_id)
            return True, "PURCHASE_PENDING", dict(order_dict)

        elif verify_res.status == VerificationStatus.RETRYABLE_ERROR:
            logger.warning(
                "Google Play API temporary error for order %s (%s): %s",
                order_code,
                normalized_id,
                verify_res.message,
            )
            return False, "API_UNAVAILABLE: Google Play API is temporarily unavailable. Please retry in a few moments.", None

        elif verify_res.status == VerificationStatus.UNSUPPORTED_PRODUCT:
            logger.warning(
                "Order %s (%s) belongs to unsupported package/product: %s",
                order_code,
                normalized_id,
                verify_res.message,
            )
            return False, f"UNSUPPORTED_PACKAGE: {verify_res.message}", None

        else:
            # Temporary errors, configuration issues, timeouts, or unowned app: retain in PENDING_REVIEW for manual inspection
            order_dict = {
                "id": len(self._runtime_orders) + 1,
                "order_code": order_code,
                "user_id": user_id,
                "application_package": verify_res.package_name,
                "developer_reference": "GooglePlay",
                "order_id_normalized": normalized_id,
                "product_id": verify_res.product_id,
                "purchase_token_hash": tok_hash,
                "product_description": f"Product: {verify_res.product_id or 'Unknown'}",
                "purchase_date": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "submission_status": "PENDING_REVIEW",
                "verification_status": "NOT_CHECKED",
                "financial_status": "NOT_ELIGIBLE",
                "review_note": f"API auto-verification inconclusive: {verify_res.message}",
                "verification_data": v_data,
                "verified_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._runtime_orders[order_code] = order_dict

            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.create_order(order_dict)
                    logger.info("Order %s (%s) retained in PENDING_REVIEW: %s", order_code, normalized_id, verify_res.message)
                    return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)
                except Exception as exc:
                    logger.error("Firestore create_order failed: %s", exc)
                    return False, f"PERSISTENCE_ERROR: {exc}", None

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        cursor = conn.execute(
                            """
                            INSERT INTO orders (
                                order_code, user_id, application_package, developer_reference,
                                order_id_normalized, product_id, purchase_token_hash,
                                product_description, purchase_date,
                                submission_status, verification_status, financial_status,
                                review_note, verification_data, verified_at
                            ) VALUES (
                                ?, ?, ?, 'GooglePlay',
                                ?, ?, ?,
                                ?, CURRENT_TIMESTAMP,
                                'PENDING_REVIEW', 'NOT_CHECKED', 'NOT_ELIGIBLE',
                                ?, ?, CURRENT_TIMESTAMP
                            );
                            """,
                            (
                                order_code,
                                user_id,
                                verify_res.package_name,
                                normalized_id,
                                verify_res.product_id,
                                tok_hash,
                                f"Product: {verify_res.product_id or 'Unknown'}",
                                f"API auto-verification inconclusive: {verify_res.message}",
                                v_data,
                            ),
                        )
                        order_db_id = cursor.lastrowid
                        order_dict["id"] = order_db_id
                        row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_db_id,)).fetchone()
                        logger.info("Order %s (%s) retained in PENDING_REVIEW: %s", order_code, normalized_id, verify_res.message)
                        res_dict = {**order_dict, **dict(row)}
                        return True, "MANUAL_REVIEW_QUEUED", res_dict
                except Exception as exc:
                    logger.warning("DB inconclusive order fallback to in-memory: %s", exc)

            logger.info("Order %s (%s) retained in PENDING_REVIEW (in-memory): %s", order_code, normalized_id, verify_res.message)
            return True, "MANUAL_REVIEW_QUEUED", dict(order_dict)

    def list_user_orders(
        self, user_id: int, limit: int = 10, offset: int = 0
    ) -> List[Dict[str, Any]]:
        if self.firestore_repo is not None:
            try:
                orders = self.firestore_repo.list_orders_for_user(user_id, limit=limit + offset)
                if orders:
                    return orders[offset:offset + limit]
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT * FROM orders
                        WHERE user_id = ?
                        ORDER BY created_at DESC
                        LIMIT ? OFFSET ?;
                        """,
                        (user_id, limit, offset),
                    )
                    return [dict(r) for r in cursor.fetchall()]
            except Exception:
                pass
        orders = [dict(o) for o in self._runtime_orders.values() if o.get("user_id") == user_id]
        orders.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        return orders[offset:offset + limit]

    def count_user_orders(self, user_id: int) -> int:
        if self.firestore_repo is not None:
            try:
                return self.firestore_repo.count_orders_for_user(user_id)
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT COUNT(*) as cnt FROM orders WHERE user_id = ?;",
                        (user_id,),
                    )
                    row = cursor.fetchone()
                    return int(row["cnt"]) if row else 0
            except Exception:
                pass
        return sum(1 for o in self._runtime_orders.values() if o.get("user_id") == user_id)

    def get_order_by_code(self, order_code: str) -> Optional[Dict[str, Any]]:
        if self.firestore_repo is not None:
            try:
                o = self.firestore_repo.get_order_by_code(order_code)
                if o:
                    return o
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT o.*, u.telegram_id, u.username, u.first_name
                        FROM orders o
                        JOIN users u ON o.user_id = u.id
                        WHERE o.order_code = ?;
                        """,
                        (order_code,),
                    )
                    row = cursor.fetchone()
                    if row:
                        res = dict(row)
                        if res.get("receipt_screenshots") and isinstance(res["receipt_screenshots"], str):
                            try:
                                res["receipt_screenshots"] = json.loads(res["receipt_screenshots"])
                            except Exception:
                                pass
                        return res
                    return None
            except Exception:
                pass
        o = self._runtime_orders.get(order_code)
        if not o:
            return None
        res = dict(o)
        from app.services.user_service import UserService
        u = UserService._runtime_users_by_id.get(res.get("user_id"))
        if u:
            res.setdefault("telegram_id", u.get("telegram_id"))
            res.setdefault("username", u.get("username"))
            res.setdefault("first_name", u.get("first_name"))
        return res

    def get_order(self, order_code: str) -> Optional[Dict[str, Any]]:
        return self.get_order_by_code(order_code)

    def get_order_screenshots(
        self,
        order_code: str,
        requesting_user_id: Optional[int] = None,
        is_admin: bool = False,
    ) -> Tuple[bool, str, List[Dict[str, Any]]]:
        """
        Retrieves receipt screenshots for an order with access authorization check.
        - Admins (is_admin=True) can access any order's screenshots.
        - Non-admins can only access screenshots if requesting_user_id matches the order's user_id.
        - Otherwise returns (False, "ACCESS_DENIED", []).
        """
        order = self.get_order_by_code(order_code)
        if not order:
            return False, "ORDER_NOT_FOUND", []

        order_user_id = order.get("user_id")
        if not is_admin:
            if requesting_user_id is None or str(requesting_user_id) != str(order_user_id):
                logger.warning(
                    "Unauthorized attempt to access screenshots for order %s by user %s",
                    order_code, requesting_user_id
                )
                return False, "ACCESS_DENIED: You do not have permission to view these receipt screenshots.", []

        scrs = order.get("receipt_screenshots") or []
        if isinstance(scrs, str):
            try:
                scrs = json.loads(scrs)
            except Exception:
                scrs = []
        return True, "SUCCESS", list(scrs)

    def get_pending_orders(self, limit: int = 20, include_gpc: bool = False) -> List[Dict[str, Any]]:
        """
        Retrieves orders waiting for review.
        By default (include_gpc=False), excludes GPC orders from the normal business manual review queue.
        """
        if self.firestore_repo is not None:
            try:
                orders = self.firestore_repo.get_pending_orders(limit=limit, include_gpc=include_gpc)
                if orders:
                    return orders
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    if include_gpc:
                        query = """
                        SELECT o.*, u.telegram_id, u.username
                        FROM orders o
                        JOIN users u ON o.user_id = u.id
                        WHERE o.submission_status IN ('PENDING_REVIEW', 'PENDING_VERIFICATION')
                        ORDER BY o.created_at ASC
                        LIMIT ?;
                        """
                    else:
                        query = """
                        SELECT o.*, u.telegram_id, u.username
                        FROM orders o
                        JOIN users u ON o.user_id = u.id
                        WHERE o.submission_status = 'PENDING_REVIEW'
                          AND (o.item_type IS NULL OR o.item_type NOT IN ('GPC', 'COUPON', 'Coupon'))
                        ORDER BY o.created_at ASC
                        LIMIT ?;
                        """
                    cursor = conn.execute(query, (limit,))
                    rows = cursor.fetchall()
                    res_rows = []
                    for r in rows:
                        d = dict(r)
                        if d.get("receipt_screenshots") and isinstance(d["receipt_screenshots"], str):
                            try:
                                d["receipt_screenshots"] = json.loads(d["receipt_screenshots"])
                            except Exception:
                                pass
                        res_rows.append(d)
                    return res_rows
            except Exception:
                pass
        if include_gpc:
            pending = [dict(o) for o in self._runtime_orders.values() if o.get("submission_status") in ("PENDING_REVIEW", "PENDING_VERIFICATION")]
        else:
            pending = [
                dict(o) for o in self._runtime_orders.values()
                if o.get("submission_status") == "PENDING_REVIEW" and (o.get("item_type") or "").upper() not in ("GPC", "COUPON")
            ]
        pending.sort(key=lambda x: x.get("created_at") or "")
        from app.services.user_service import UserService
        for p in pending:
            u = UserService._runtime_users_by_id.get(p.get("user_id"))
            if u:
                p.setdefault("telegram_id", u.get("telegram_id"))
                p.setdefault("username", u.get("username"))
        return pending[:limit]

    def count_pending_orders(self, include_gpc: bool = False) -> int:
        """Counts pending orders waiting for manual review."""
        if self.firestore_repo is not None:
            try:
                return self.firestore_repo.count_pending_orders(include_gpc=include_gpc)
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    if include_gpc:
                        query = "SELECT COUNT(*) as cnt FROM orders WHERE submission_status IN ('PENDING_REVIEW', 'PENDING_VERIFICATION');"
                    else:
                        query = "SELECT COUNT(*) as cnt FROM orders WHERE submission_status = 'PENDING_REVIEW' AND (item_type IS NULL OR item_type NOT IN ('GPC', 'COUPON', 'Coupon'));"
                    cursor = conn.execute(query)
                    row = cursor.fetchone()
                    return int(row["cnt"]) if row else 0
            except Exception:
                pass
        if include_gpc:
            return sum(1 for o in self._runtime_orders.values() if o.get("submission_status") in ("PENDING_REVIEW", "PENDING_VERIFICATION"))
        return sum(
            1 for o in self._runtime_orders.values()
            if o.get("submission_status") == "PENDING_REVIEW" and (o.get("item_type") or "").upper() not in ("GPC", "COUPON")
        )

    def reconcile_historical_gpc_orders(self, dry_run: bool = True) -> Dict[str, Any]:
        """
        Executes a safe, non-destructive reconciliation plan for historical pending GPC orders
        using authoritative Google Play Developer API (orders.get) verification.

        Safety Guarantees:
        - Does NOT automatically credit unverified orders.
        - Does NOT delete historical records.
        - Does NOT silently approve or reject orders.
        - Uses authoritative Google Play API verification (package name, order state, total Money, purchase date).
        - Reports any records that cannot be automatically reconciled (e.g. API unavailable, not found).
        - Preserves all historical audit data and ledger integrity.
        """
        historical_orders = self.get_pending_orders(limit=500, include_gpc=True)
        pending_gpc = [
            o for o in historical_orders
            if o.get("submission_status") == "PENDING_VERIFICATION"
            or (o.get("item_type") == "GPC" and o.get("submission_status") in ("PENDING_REVIEW", "PENDING_VERIFICATION"))
        ]

        eligible_records = []
        ineligible_records = []
        unreconciled_records = []

        for ord_data in pending_gpc:
            order_code = ord_data.get("order_code") or ord_data.get("order_id_normalized")
            raw_id = ord_data.get("order_id_normalized") or ord_data.get("order_code") or ""
            norm_id = self.normalize_order_id(raw_id)
            user_id = ord_data.get("user_id")
            stored_pending_paisa = int(ord_data.get("reward_amount_minor") or 0)

            # Exactly once protection: skip if already credited or approved
            if ord_data.get("financial_status") == "CREDITED" or ord_data.get("submission_status") == "APPROVED":
                continue

            # Query authoritative Google Play Developer API
            verify_res = self.google_play_service.verify_order_by_id(norm_id)

            if verify_res.status == VerificationStatus.VERIFIED:
                raw_purchase_time = (
                    verify_res.purchase_time_millis
                    or (verify_res.sanitized_details.get("purchase_time_millis") if verify_res.sanitized_details else None)
                )
                purchase_dt = parse_purchase_datetime(raw_purchase_time)
                if not purchase_dt:
                    unreconciled_records.append({
                        "order_code": order_code,
                        "order_id": norm_id,
                        "user_id": user_id,
                        "reason": "Missing or unparseable purchase timestamp from Google Play API",
                        "status": "HELD_FOR_MANUAL_AUDIT",
                    })
                    continue

                # Expiration check: orders older than 30 days cannot be credited
                is_expired, _ = check_order_expiration(purchase_dt, self.get_now(), days=30)
                if is_expired:
                    record_info = {
                        "order_code": order_code,
                        "order_id": norm_id,
                        "user_id": user_id,
                        "reason": "Order exceeded 30-day eligibility limit",
                        "pending_paisa_to_deduct": stored_pending_paisa,
                        "action": "DEDUCT_PENDING_ZERO_CREDIT" if not dry_run else "PROPOSED_REJECTION",
                    }
                    if not dry_run:
                        if self.firestore_repo is not None:
                            self.firestore_repo.atomic_reject_gpc_order(
                                user_id=int(user_id),
                                order_code=order_code,
                                admin_id=0,
                                review_note="Historical GPC reconciliation rejected: Order exceeded 30-day eligibility limit",
                                pending_amount_minor=stored_pending_paisa,
                            )
                        elif self.db is not None:
                            with self.db.transaction() as conn:
                                conn.execute(
                                    "UPDATE orders SET submission_status = 'REJECTED', verification_status = 'ORDER_EXPIRED', financial_status = 'NOT_ELIGIBLE', updated_at = CURRENT_TIMESTAMP WHERE order_code = ?;",
                                    (order_code,),
                                )
                        if order_code in self._runtime_orders:
                            self._runtime_orders[order_code]["submission_status"] = "REJECTED"
                            self._runtime_orders[order_code]["verification_status"] = "ORDER_EXPIRED"
                            self._runtime_orders[order_code]["financial_status"] = "NOT_ELIGIBLE"
                    ineligible_records.append(record_info)
                    continue

                list_price = verify_res.list_price
                total_price = verify_res.total_price
                order_currency = verify_res.currency
                if not order_currency and verify_res.sanitized_details:
                    order_currency = verify_res.sanitized_details.get("currency")
                if not order_currency:
                    order_currency = ord_data.get("currency") or "USD"

                try:
                    exact_list_price = self.gpc_coupon_service.parse_price(list_price) if list_price else Decimal("1.0")
                    cat_rate = self.gpc_coupon_service.get_rate("GPC", order_currency)
                    reward_bdt = self.gpc_coupon_service.calculate_reward_bdt(exact_list_price, "GPC", cat_rate, currency=order_currency)
                    authoritative_paisa = int((reward_bdt * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                except Exception as exc:
                    unreconciled_records.append({
                        "order_code": order_code,
                        "order_id": norm_id,
                        "user_id": user_id,
                        "reason": f"Rate calculation error: {exc}",
                        "status": "HELD_FOR_MANUAL_AUDIT",
                    })
                    continue

                record_info = {
                    "order_code": order_code,
                    "order_id": norm_id,
                    "user_id": user_id,
                    "order_state": verify_res.order_state,
                    "currency": order_currency,
                    "list_price": float(list_price) if list_price is not None else None,
                    "authoritative_earning_paisa": authoritative_paisa,
                    "pending_paisa_to_deduct": stored_pending_paisa,
                    "action": "CREDIT_AVAILABLE_DEDUCT_PENDING" if not dry_run else "PROPOSED_CREDIT",
                }

                if not dry_run:
                    if self.firestore_repo is not None:
                        self.firestore_repo.atomic_approve_gpc_order(
                            user_id=int(user_id),
                            order_code=order_code,
                            admin_id=0,
                            review_note=f"Reconciled via authoritative Google Play orders.get ({order_currency} @ rate {cat_rate})",
                            amount_minor=authoritative_paisa,
                            pending_amount_minor=stored_pending_paisa,
                        )
                        if order_currency and hasattr(self.firestore_repo, "update_order"):
                            try:
                                self.firestore_repo.update_order(order_code, currency=order_currency)
                            except Exception:
                                pass
                    elif self.db is not None:
                        with self.db.transaction() as conn:
                            conn.execute(
                                """
                                UPDATE orders
                                SET submission_status = 'APPROVED',
                                    verification_status = 'GOOGLE_API_CONFIRMED',
                                    financial_status = 'CREDITED',
                                    reward_amount_minor = ?,
                                    reviewed_at = CURRENT_TIMESTAMP,
                                    review_note = ?,
                                    updated_at = CURRENT_TIMESTAMP
                                WHERE order_code = ?;
                                """,
                                (authoritative_paisa, f"Reconciled via authoritative Google Play orders.get ({order_currency} @ rate {cat_rate})", order_code),
                            )
                            if self.ledger_service:
                                self.ledger_service.append_entry(
                                    user_id=int(user_id),
                                    entry_type="ORDER_CREDIT",
                                    amount_minor=authoritative_paisa,
                                    created_by="SYSTEM_RECONCILIATION",
                                    related_order_id=None,
                                    reason=f"Historical GPC reconciliation for {order_code}",
                                    idempotency_key=f"recon_credit_{order_code}",
                                    conn=conn,
                                )
                    if order_code in self._runtime_orders:
                        self._runtime_orders[order_code]["submission_status"] = "APPROVED"
                        self._runtime_orders[order_code]["verification_status"] = "GOOGLE_API_CONFIRMED"
                        self._runtime_orders[order_code]["financial_status"] = "CREDITED"
                        self._runtime_orders[order_code]["reward_amount_minor"] = authoritative_paisa
                eligible_records.append(record_info)

            elif verify_res.status in (VerificationStatus.PURCHASE_CANCELED, VerificationStatus.INVALID_PURCHASE):
                record_info = {
                    "order_code": order_code,
                    "order_id": norm_id,
                    "user_id": user_id,
                    "reason": verify_res.message,
                    "pending_paisa_to_deduct": stored_pending_paisa,
                    "action": "DEDUCT_PENDING_ZERO_CREDIT" if not dry_run else "PROPOSED_REJECTION",
                }
                if not dry_run:
                    if self.firestore_repo is not None:
                        self.firestore_repo.atomic_reject_gpc_order(
                            user_id=int(user_id),
                            order_code=order_code,
                            admin_id=0,
                            review_note=f"Historical GPC reconciliation rejected: {verify_res.message}",
                            pending_amount_minor=stored_pending_paisa,
                        )
                    elif self.db is not None:
                        with self.db.transaction() as conn:
                            conn.execute(
                                """
                                UPDATE orders
                                SET submission_status = 'REJECTED',
                                    verification_status = 'REJECTED_BY_API',
                                    financial_status = 'NOT_ELIGIBLE',
                                    reviewed_at = CURRENT_TIMESTAMP,
                                    review_note = ?,
                                    updated_at = CURRENT_TIMESTAMP
                                WHERE order_code = ?;
                                """,
                                (f"Historical GPC reconciliation rejected: {verify_res.message}", order_code),
                            )
                    if order_code in self._runtime_orders:
                        self._runtime_orders[order_code]["submission_status"] = "REJECTED"
                        self._runtime_orders[order_code]["verification_status"] = "REJECTED_BY_API"
                        self._runtime_orders[order_code]["financial_status"] = "NOT_ELIGIBLE"
                ineligible_records.append(record_info)

            elif verify_res.status == VerificationStatus.RETRYABLE_ERROR:
                unreconciled_records.append({
                    "order_code": order_code,
                    "order_id": norm_id,
                    "user_id": user_id,
                    "status_code": verify_res.status.value,
                    "reason": f"API unavailable / transient error ({verify_res.message}); held for safe retry",
                    "status": "SAFE_RETRY_HELD_WITHOUT_CHANGE",
                })

            else:
                unreconciled_records.append({
                    "order_code": order_code,
                    "order_id": norm_id,
                    "user_id": user_id,
                    "status_code": verify_res.status.value,
                    "reason": verify_res.message,
                    "status": "UNRECONCILED_PRESERVED_WITHOUT_CHANGE",
                })

        return {
            "dry_run": dry_run,
            "total_pending_gpc": len(pending_gpc),
            "eligible_for_reconciliation_count": len(eligible_records),
            "ineligible_count": len(ineligible_records),
            "unreconciled_count": len(unreconciled_records),
            "eligible_records": eligible_records,
            "ineligible_records": ineligible_records,
            "unreconciled_records": unreconciled_records,
            "generated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
        }

    def search_order(self, query: str) -> Optional[Dict[str, Any]]:
        """Looks up an order by normalized order ID or internal order code, including claimant details."""
        q = (query or "").strip()
        norm_id = self.normalize_order_id(q)
        if self.firestore_repo is not None:
            try:
                fn_norm = getattr(self.firestore_repo, "get_order_by_normalized_id", None)
                o = self.firestore_repo.get_order_by_code(q) or (fn_norm(norm_id) if fn_norm else None) or self.firestore_repo.check_duplicate_order_id(norm_id)
                if o:
                    return o
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT o.*, u.telegram_id, u.username, u.first_name
                        FROM orders o
                        JOIN users u ON o.user_id = u.id
                        WHERE o.order_id_normalized = ? OR o.order_code = ? OR o.order_id_normalized = ?;
                        """,
                        (norm_id, q, q),
                    )
                    row = cursor.fetchone()
                    if row:
                        res = dict(row)
                        if res.get("receipt_screenshots") and isinstance(res["receipt_screenshots"], str):
                            try:
                                res["receipt_screenshots"] = json.loads(res["receipt_screenshots"])
                            except Exception:
                                pass
                        return res
                    return None
            except Exception:
                pass
        for o in self._runtime_orders.values():
            if o.get("order_id_normalized") == norm_id or o.get("order_code") == q or o.get("order_id_normalized") == q:
                res = dict(o)
                from app.services.user_service import UserService
                u = UserService._runtime_users_by_id.get(res.get("user_id"))
                if u:
                    res.setdefault("telegram_id", u.get("telegram_id"))
                    res.setdefault("username", u.get("username"))
                    res.setdefault("first_name", u.get("first_name"))
                return res
        return None

    def get_all_submitted_orders(
        self,
        user_id: Union[int, str],
        telegram_id: Optional[Union[int, str]] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieves all submitted orders for a user ordered newest first without truncation."""
        candidate_ids = set()
        for v in (user_id, telegram_id):
            if v is not None:
                try:
                    candidate_ids.add(int(v))
                except (ValueError, TypeError):
                    pass
                candidate_ids.add(str(v))

        orders_map: Dict[str, Dict[str, Any]] = {}

        if self.firestore_repo is not None:
            try:
                fs_orders = self.firestore_repo.get_lifetime_orders_for_user(user_id=user_id, telegram_id=telegram_id)
                if fs_orders:
                    for o in fs_orders:
                        key = str(o.get("order_code") or o.get("id") or id(o))
                        orders_map[key] = o
            except Exception as exc:
                logger.error("Error retrieving lifetime orders from Firestore: %s", exc)

        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT * FROM orders
                        WHERE user_id = ? OR telegram_id = ? OR user_id = ? OR telegram_id = ?
                        ORDER BY created_at DESC;
                        """,
                        (user_id, telegram_id, telegram_id, user_id),
                    )
                    for r in cursor.fetchall():
                        d = dict(r)
                        key = str(d.get("order_code") or d.get("id") or id(d))
                        if key not in orders_map:
                            orders_map[key] = d
            except Exception:
                pass

        int_candidates = {x for x in candidate_ids if isinstance(x, int)}
        str_candidates = {str(x) for x in candidate_ids}

        for o in self._runtime_orders.values():
            ouid = o.get("user_id")
            otid = o.get("telegram_id")
            match = False
            if ouid in candidate_ids or otid in candidate_ids:
                match = True
            elif str(ouid) in str_candidates or str(otid) in str_candidates:
                match = True
            else:
                try:
                    if int(ouid) in int_candidates or int(otid) in int_candidates:
                        match = True
                except (ValueError, TypeError):
                    pass
            if match:
                key = str(o.get("order_code") or o.get("id") or id(o))
                if key not in orders_map:
                    orders_map[key] = dict(o)

        res = list(orders_map.values())
        res.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        return res

    def get_lifetime_order_stats(
        self,
        user_id: Union[int, str],
        telegram_id: Optional[Union[int, str]] = None,
    ) -> Dict[str, int]:
        """
        Calculates lifetime GPC, Coupon, and Eligible order statistics for a user:
        - Retrieves the user's complete historical order records via shared get_all_submitted_orders
        - Enforces strict user ownership filtering
        - Excludes REJECTED and ORDER_EXPIRED orders
        - Excludes REFUNDED and REVERSED orders
        - Deduplicates by unique normalized order ID / order code
        - Only counts classified GPC and Coupon orders (no invalid or unclassified)
        - Safe aggregation with integer counts; returns 0 if no orders exist
        Returns: {"gpc": int, "coupon": int, "eligible": int}
        """
        candidate_ids = set()
        for v in (user_id, telegram_id):
            if v is not None:
                try:
                    candidate_ids.add(int(v))
                except (ValueError, TypeError):
                    pass
                candidate_ids.add(str(v))
        int_candidates = {x for x in candidate_ids if isinstance(x, int)}
        str_candidates = {str(x) for x in candidate_ids}

        all_orders = self.get_all_submitted_orders(user_id=user_id, telegram_id=telegram_id)

        seen_order_ids = set()
        gpc_count = 0
        coupon_count = 0

        for o in all_orders:
            # 1. Enforce strict user ownership filtering
            ouid = o.get("user_id")
            otid = o.get("telegram_id")
            matched = False
            if ouid in candidate_ids or otid in candidate_ids:
                matched = True
            elif str(ouid) in str_candidates or str(otid) in str_candidates:
                matched = True
            else:
                try:
                    if int(ouid) in int_candidates or int(otid) in int_candidates:
                        matched = True
                except (ValueError, TypeError):
                    pass
            if not matched:
                continue

            # 2. Prevent duplicate counting by unique order ID
            oid = (o.get("order_id_normalized") or o.get("order_code") or "").strip()
            if not oid or oid in seen_order_ids:
                continue
            seen_order_ids.add(oid)

            # 3. Exclude REJECTED and ORDER_EXPIRED orders
            sub_status = (o.get("submission_status") or "").strip().upper()
            verif_status = (o.get("verification_status") or "").strip().upper()
            fin_status = (o.get("financial_status") or "").strip().upper()

            if sub_status in ("REJECTED", "REFUNDED"):
                continue
            if verif_status in ("REJECTED", "ORDER_EXPIRED"):
                continue
            if fin_status in ("REVERSED", "NOT_ELIGIBLE"):
                continue
            if o.get("is_rejected") or o.get("is_expired"):
                continue

            # 4. Strict classification: only count valid GPC or Coupon
            cat_raw = (o.get("item_type") or o.get("category") or "").strip().upper()
            if cat_raw == "GPC":
                gpc_count += 1
            elif cat_raw == "COUPON":
                coupon_count += 1

        return {
            "gpc": gpc_count,
            "coupon": coupon_count,
            "eligible": gpc_count + coupon_count,
        }

    def get_refunded_orders(
        self,
        user_id: Union[int, str],
        telegram_id: Optional[Union[int, str]] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieves all refunded/reversed orders for a user using the shared lifetime source."""
        all_orders = self.get_all_submitted_orders(user_id=user_id, telegram_id=telegram_id)
        refunded = [
            o for o in all_orders
            if (
                str(o.get("submission_status") or "").upper() == "REFUNDED"
                or str(o.get("financial_status") or "").upper() in ("REVERSED", "REFUNDED")
                or bool(o.get("is_refunded"))
            )
        ]
        refunded.sort(key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
        return refunded

    def get_rejected_orders(
        self,
        user_id: Union[int, str],
        telegram_id: Optional[Union[int, str]] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieves all rejected orders for a user using the shared lifetime source."""
        all_orders = self.get_all_submitted_orders(user_id=user_id, telegram_id=telegram_id)
        rejected = [
            o for o in all_orders
            if (
                str(o.get("submission_status") or "").upper() == "REJECTED"
                or str(o.get("verification_status") or "").upper() in ("GOOGLE_API_FAILED", "UNVERIFIABLE", "REJECTED")
                or bool(o.get("is_rejected"))
            )
        ]
        rejected.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        return rejected

    def admin_review_order(
        self,
        order_code: str,
        admin_telegram_id: Optional[int] = None,
        decision: Optional[str] = None,
        review_note: str = "",
        reward_amount_paisa: Optional[int] = None,
        action: Optional[str] = None,
        reviewer_id: Optional[int] = None,
        **kwargs: Any,
    ) -> Tuple[bool, str]:
        """
        Processes an administrative review decision safely within a transaction.
        Applies ORDER_CREDIT to the ledger upon APPROVED.
        """
        if decision is None and action is not None:
            decision = action
        if admin_telegram_id is None and reviewer_id is not None:
            admin_telegram_id = reviewer_id
        if decision is None:
            decision = "APPROVE"
        if admin_telegram_id is None:
            admin_telegram_id = 0
        if self.firestore_repo is not None:
            try:
                order = self.firestore_repo.get_order_by_code(order_code)
                if not order:
                    return False, "ORDER_NOT_FOUND"
                status = order.get("submission_status")
                if status not in ("PENDING_REVIEW", "PENDING_VERIFICATION"):
                    return False, f"ALREADY_REVIEWED: Current status is {status}"
                user_id = int(order.get("user_id") or 1)
                item_type = (order.get("item_type") or "GPC").upper()
                if (item_type in ("GPC", "COUPON") or status == "PENDING_VERIFICATION") and decision in ("APPROVE", "REJECT", "NEEDS_INFO"):
                    return False, "GPC_MANUAL_REVIEW_DISABLED: GPC and Coupon orders are verified automatically via Google Play API and cannot be manually reviewed. Use historical reconciliation."
                if (order.get("verification_status") or "").upper() == "DATE_UNVERIFIABLE" and decision == "APPROVE":
                    return False, "CANNOT_APPROVE_UNVERIFIABLE_DATE: Order with unverifiable Google Play purchase date cannot be approved or credited."
                if decision == "REFUND":
                    refund_ok, refund_msg, _ = self.process_order_refund(order_code, admin_telegram_id, review_note)
                    return refund_ok, refund_msg
                elif decision == "APPROVE":
                    common_start_dt = self.get_common_purchase_start_time()
                    if common_start_dt is None:
                        return False, "CONFIGURATION_ERROR: Common purchase start date/time is unconfigured and orders cannot be approved."
                    common_start_utc = common_start_dt.astimezone(timezone.utc) if common_start_dt.tzinfo else common_start_dt.replace(tzinfo=timezone.utc)

                    p_date_raw = order.get("purchase_date")
                    if not p_date_raw and order.get("developer_reference") == "GooglePlay":
                        return False, "CANNOT_APPROVE_UNVERIFIABLE_DATE: Order cannot be approved without an authoritative Google Play purchase date."
                    if p_date_raw:
                        p_dt = parse_purchase_datetime(p_date_raw)
                        if p_dt:
                            p_utc = p_dt.astimezone(timezone.utc) if p_dt.tzinfo else p_dt.replace(tzinfo=timezone.utc)
                            if p_utc <= common_start_utc:
                                return False, "PURCHASE_BEFORE_COMMON_START: Order was purchased at or before common purchase start date/time and cannot be approved."
                            is_exp, _ = check_order_expiration(p_utc, self.get_now(), days=30)
                            if is_exp:
                                return False, "ORDER_EXPIRED: Order has exceeded the 30-day limit and cannot be approved."
                    stored_paisa = int(order.get("reward_amount_minor") or 0)
                    item_type = order.get("item_type") or "GPC"

                    # Determine authoritative currency:
                    # Prioritize authoritative currency extracted from Google Play verification data,
                    # then fall back to order['currency'].
                    order_currency = None
                    v_data = order.get("verification_data")
                    if v_data and self.gpc_coupon_service is not None:
                        order_currency = self.gpc_coupon_service.extract_currency(v_data)
                    if not order_currency:
                        order_currency = order.get("currency")

                    # Calculate authoritative reward for this currency
                    authoritative_paisa = stored_paisa
                    if item_type in ("GPC", "COUPON") and order_currency and self.gpc_coupon_service is not None:
                        try:
                            raw_lp = order.get("list_price") or order.get("rounded_amount") or 1
                            authoritative_bdt = self.gpc_coupon_service.calculate_reward_bdt(
                                list_price=raw_lp,
                                category=item_type,
                                currency=order_currency,
                            )
                            authoritative_paisa = int((authoritative_bdt * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                        except Exception:
                            pass

                    user_custom_paisa = self.get_custom_user_rate(user_id, item_type=item_type)
                    if reward_amount_paisa is not None and reward_amount_paisa > 0:
                        final_paisa = reward_amount_paisa
                    elif user_custom_paisa is not None and user_custom_paisa > 0:
                        final_paisa = user_custom_paisa
                    elif authoritative_paisa > 0:
                        final_paisa = authoritative_paisa
                    else:
                        final_paisa = stored_paisa if stored_paisa > 0 else (reward_amount_paisa if reward_amount_paisa is not None and reward_amount_paisa > 0 else self.get_default_reward_paisa(item_type))

                    if status == "PENDING_VERIFICATION":
                        credit_ok = self.firestore_repo.atomic_approve_gpc_order(
                            user_id=user_id,
                            order_code=order_code,
                            admin_id=int(admin_telegram_id),
                            review_note=review_note,
                            amount_minor=final_paisa,
                            pending_amount_minor=stored_paisa,
                        )
                    else:
                        credit_ok = self.firestore_repo.atomic_credit_order(
                            user_id=user_id,
                            order_code=order_code,
                            amount_minor=final_paisa,
                            item_type=item_type,
                            order_updates={
                                "verification_status": "MANUAL_REVIEW",
                                "reviewed_by": int(admin_telegram_id),
                                "reviewed_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                                "review_note": review_note,
                            },
                        )
                    if not credit_ok:
                        return False, "PERSISTENCE_TRANSACTION_FAILED"
                    if order_currency and hasattr(self.firestore_repo, "update_order"):
                        try:
                            self.firestore_repo.update_order(order_code, currency=order_currency)
                        except Exception:
                            pass
                    if order_code in self._runtime_orders:
                        self._runtime_orders[order_code]["submission_status"] = "APPROVED"
                        self._runtime_orders[order_code]["verification_status"] = "MANUAL_REVIEW"
                        self._runtime_orders[order_code]["financial_status"] = "CREDITED"
                        self._runtime_orders[order_code]["reward_amount_minor"] = final_paisa
                        if order_currency:
                            self._runtime_orders[order_code]["currency"] = order_currency
                    return True, "APPROVED"
                elif decision == "REJECT":
                    stored_paisa = int(order.get("reward_amount_minor") or 0)
                    if status == "PENDING_VERIFICATION":
                        self.firestore_repo.atomic_reject_gpc_order(
                            user_id=user_id,
                            order_code=order_code,
                            admin_id=int(admin_telegram_id),
                            review_note=review_note,
                            amount_minor=stored_paisa,
                        )
                    else:
                        self.firestore_repo.update_order(
                            order_code,
                            submission_status="REJECTED",
                            verification_status="INSUFFICIENT_EVIDENCE",
                            financial_status="NOT_ELIGIBLE",
                            reviewed_by=int(admin_telegram_id),
                            reviewed_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                            review_note=review_note,
                        )
                    if order_code in self._runtime_orders:
                        self._runtime_orders[order_code]["submission_status"] = "REJECTED"
                        self._runtime_orders[order_code]["verification_status"] = "INSUFFICIENT_EVIDENCE"
                        self._runtime_orders[order_code]["financial_status"] = "NOT_ELIGIBLE"
                    return True, "REJECTED"
                elif decision == "NEEDS_INFO":
                    self.firestore_repo.update_order(
                        order_code,
                        submission_status="NEEDS_INFORMATION",
                        reviewed_by=int(admin_telegram_id),
                        reviewed_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                        review_note=review_note,
                    )
                    if order_code in self._runtime_orders:
                        self._runtime_orders[order_code]["submission_status"] = "NEEDS_INFORMATION"
                    return True, "NEEDS_INFORMATION"
                else:
                    return False, f"UNKNOWN_DECISION: {decision}"
            except Exception as exc:
                logger.error("Firestore admin_review_order failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        "SELECT * FROM orders WHERE order_code = ?;",
                        (order_code,),
                    )
                    order = cursor.fetchone()
                    if not order:
                        return False, "ORDER_NOT_FOUND"

                    if order["submission_status"] not in ("PENDING_REVIEW", "PENDING_VERIFICATION"):
                        return False, f"ALREADY_REVIEWED: Current status is {order['submission_status']}"

                    order_id = int(order["id"])
                    user_id = int(order["user_id"])
                    item_type = (order["item_type"] if "item_type" in order.keys() and order["item_type"] else "GPC").upper()
                    status = order["submission_status"]
                    if (item_type in ("GPC", "COUPON") or status == "PENDING_VERIFICATION") and decision in ("APPROVE", "REJECT", "NEEDS_INFO"):
                        return False, "GPC_MANUAL_REVIEW_DISABLED: GPC and Coupon orders are verified automatically via Google Play API and cannot be manually reviewed. Use historical reconciliation."
                    v_stat = (order["verification_status"] if "verification_status" in order.keys() and order["verification_status"] else "").upper()
                    if v_stat == "DATE_UNVERIFIABLE" and decision == "APPROVE":
                        return False, "CANNOT_APPROVE_UNVERIFIABLE_DATE: Order with unverifiable Google Play purchase date cannot be approved or credited."

                    if decision == "REFUND":
                        refund_ok, refund_msg, _ = self.process_order_refund(order_code, admin_telegram_id, review_note)
                        return refund_ok, refund_msg

                    if decision == "APPROVE":
                        common_start_dt = self.get_common_purchase_start_time()
                        if common_start_dt is None:
                            return False, "CONFIGURATION_ERROR: Common purchase start date/time is unconfigured and orders cannot be approved."
                        common_start_utc = common_start_dt.astimezone(timezone.utc) if common_start_dt.tzinfo else common_start_dt.replace(tzinfo=timezone.utc)

                        p_date_raw = order["purchase_date"] if "purchase_date" in order.keys() else None
                        dev_ref = order["developer_reference"] if "developer_reference" in order.keys() else None
                        if not p_date_raw and dev_ref == "GooglePlay":
                            return False, "CANNOT_APPROVE_UNVERIFIABLE_DATE: Order cannot be approved without an authoritative Google Play purchase date."
                        if p_date_raw:
                            p_dt = parse_purchase_datetime(p_date_raw)
                            if p_dt:
                                p_utc = p_dt.astimezone(timezone.utc) if p_dt.tzinfo else p_dt.replace(tzinfo=timezone.utc)
                                if p_utc <= common_start_utc:
                                    return False, "PURCHASE_BEFORE_COMMON_START: Order was purchased at or before common purchase start date/time and cannot be approved."
                                is_exp, _ = check_order_expiration(p_utc, self.get_now(), days=30)
                                if is_exp:
                                    return False, "ORDER_EXPIRED: Order has exceeded the 30-day limit and cannot be approved."
                        stored_paisa = int(order["reward_amount_minor"] or 0) if "reward_amount_minor" in order.keys() else 0
                        item_type = order["item_type"] if "item_type" in order.keys() and order["item_type"] else "GPC"

                        order_currency = None
                        v_data_raw = order["verification_data"] if "verification_data" in order.keys() else None
                        if v_data_raw and self.gpc_coupon_service is not None:
                            try:
                                v_data = json.loads(v_data_raw) if isinstance(v_data_raw, str) else v_data_raw
                                order_currency = self.gpc_coupon_service.extract_currency(v_data)
                            except Exception:
                                pass
                        if not order_currency and "currency" in order.keys():
                            order_currency = order["currency"]

                        authoritative_paisa = stored_paisa
                        if item_type in ("GPC", "COUPON") and order_currency and self.gpc_coupon_service is not None:
                            try:
                                raw_lp = order.get("list_price") or order.get("rounded_amount") or 1
                                authoritative_bdt = self.gpc_coupon_service.calculate_reward_bdt(
                                    list_price=raw_lp,
                                    category=item_type,
                                    currency=order_currency,
                                )
                                authoritative_paisa = int((authoritative_bdt * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                            except Exception:
                                pass

                        user_custom_paisa = self.get_custom_user_rate(user_id, item_type=item_type)
                        if reward_amount_paisa is not None and reward_amount_paisa > 0:
                            final_paisa = reward_amount_paisa
                        elif user_custom_paisa is not None and user_custom_paisa > 0:
                            final_paisa = user_custom_paisa
                        elif authoritative_paisa > 0:
                            final_paisa = authoritative_paisa
                        else:
                            final_paisa = stored_paisa if stored_paisa > 0 else (reward_amount_paisa if reward_amount_paisa is not None and reward_amount_paisa > 0 else self.get_default_reward_paisa(item_type))

                        conn.execute(
                            """
                            UPDATE orders
                            SET submission_status = 'APPROVED',
                                verification_status = 'MANUAL_REVIEW',
                                financial_status = 'CREDITED',
                                reward_amount_minor = ?,
                                reviewed_by = ?,
                                reviewed_at = CURRENT_TIMESTAMP,
                                review_note = ?,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (final_paisa, admin_telegram_id, review_note, order_id),
                        )

                        idempotency_key = f"order_credit_{order_id}"
                        if self.ledger_service:
                            self.ledger_service.append_entry(
                                user_id=user_id,
                                entry_type="ORDER_CREDIT",
                                amount_minor=final_paisa,
                                created_by=str(admin_telegram_id),
                                related_order_id=order_id,
                                reason=f"Approved order {order_code}",
                                idempotency_key=idempotency_key,
                                conn=conn,
                            )
                        if order_code in self._runtime_orders:
                            self._runtime_orders[order_code]["submission_status"] = "APPROVED"
                            self._runtime_orders[order_code]["verification_status"] = "MANUAL_REVIEW"
                            self._runtime_orders[order_code]["financial_status"] = "CREDITED"
                            self._runtime_orders[order_code]["reward_amount_minor"] = final_paisa
                            if order_currency:
                                self._runtime_orders[order_code]["currency"] = order_currency
                        return True, "APPROVED"

                    elif decision == "REJECT":
                        conn.execute(
                            """
                            UPDATE orders
                            SET submission_status = 'REJECTED',
                                verification_status = 'INSUFFICIENT_EVIDENCE',
                                financial_status = 'NOT_ELIGIBLE',
                                reviewed_by = ?,
                                reviewed_at = CURRENT_TIMESTAMP,
                                review_note = ?,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (admin_telegram_id, review_note, order_id),
                        )
                        if order_code in self._runtime_orders:
                            self._runtime_orders[order_code]["submission_status"] = "REJECTED"
                            self._runtime_orders[order_code]["verification_status"] = "INSUFFICIENT_EVIDENCE"
                            self._runtime_orders[order_code]["financial_status"] = "NOT_ELIGIBLE"
                        return True, "REJECTED"

                    elif decision == "NEEDS_INFO":
                        conn.execute(
                            """
                            UPDATE orders
                            SET submission_status = 'NEEDS_INFORMATION',
                                reviewed_by = ?,
                                reviewed_at = CURRENT_TIMESTAMP,
                                review_note = ?,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (admin_telegram_id, review_note, order_id),
                        )
                        if order_code in self._runtime_orders:
                            self._runtime_orders[order_code]["submission_status"] = "NEEDS_INFORMATION"
                        return True, "NEEDS_INFORMATION"

                    return False, f"UNKNOWN_DECISION: {decision}"
            except Exception as exc:
                logger.warning("DB admin_review_order fallback to in-memory: %s", exc)

        # In-Memory fallback execution
        mem_order = self._runtime_orders.get(order_code)
        if not mem_order:
            return False, "ORDER_NOT_FOUND"

        if mem_order.get("submission_status") not in ("PENDING_REVIEW", "PENDING_VERIFICATION"):
            return False, f"ALREADY_REVIEWED: Current status is {mem_order.get('submission_status')}"

        order_id = int(mem_order.get("id") or 1)
        user_id = int(mem_order.get("user_id") or 1)
        item_type = (mem_order.get("item_type") or "GPC").upper()
        status = mem_order.get("submission_status")
        if (item_type in ("GPC", "COUPON") or status == "PENDING_VERIFICATION") and decision in ("APPROVE", "REJECT", "NEEDS_INFO"):
            return False, "GPC_MANUAL_REVIEW_DISABLED: GPC and Coupon orders are verified automatically via Google Play API and cannot be manually reviewed. Use historical reconciliation."
        if (mem_order.get("verification_status") or "").upper() == "DATE_UNVERIFIABLE" and decision == "APPROVE":
            return False, "CANNOT_APPROVE_UNVERIFIABLE_DATE: Order with unverifiable Google Play purchase date cannot be approved or credited."

        if decision == "REFUND":
            refund_ok, refund_msg, _ = self.process_order_refund(order_code, admin_telegram_id, review_note)
            return refund_ok, refund_msg

        if decision == "APPROVE":
            common_start_dt = self.get_common_purchase_start_time()
            if common_start_dt is None:
                return False, "CONFIGURATION_ERROR: Common purchase start date/time is unconfigured and orders cannot be approved."
            common_start_utc = common_start_dt.astimezone(timezone.utc) if common_start_dt.tzinfo else common_start_dt.replace(tzinfo=timezone.utc)

            p_date_raw = mem_order.get("purchase_date")
            if not p_date_raw and mem_order.get("developer_reference") == "GooglePlay":
                return False, "CANNOT_APPROVE_UNVERIFIABLE_DATE: Order cannot be approved without an authoritative Google Play purchase date."
            if p_date_raw:
                p_dt = parse_purchase_datetime(p_date_raw)
                if p_dt:
                    p_utc = p_dt.astimezone(timezone.utc) if p_dt.tzinfo else p_dt.replace(tzinfo=timezone.utc)
                    if p_utc <= common_start_utc:
                        return False, "PURCHASE_BEFORE_COMMON_START: Order was purchased at or before common purchase start date/time and cannot be approved."
                    is_exp, _ = check_order_expiration(p_utc, self.get_now(), days=30)
                    if is_exp:
                        return False, "ORDER_EXPIRED: Order has exceeded the 30-day limit and cannot be approved."
            stored_paisa = int(mem_order.get("reward_amount_minor") or 0)
            final_paisa = stored_paisa if stored_paisa > 0 else reward_amount_paisa

            mem_order["submission_status"] = "APPROVED"
            mem_order["verification_status"] = "MANUAL_REVIEW"
            mem_order["financial_status"] = "CREDITED"
            mem_order["reward_amount_minor"] = final_paisa
            mem_order["reviewed_by"] = admin_telegram_id
            mem_order["reviewed_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            mem_order["review_note"] = review_note
            mem_order["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

            if self.ledger_service and self.firestore_repo is None:
                self.ledger_service.append_entry(
                    user_id=user_id,
                    entry_type="ORDER_CREDIT",
                    amount_minor=final_paisa,
                    created_by=str(admin_telegram_id),
                    related_order_id=order_id,
                    reason=f"Approved order {order_code}",
                    idempotency_key=f"order_credit_{order_id}",
                )
            return True, "APPROVED"

        elif decision == "REJECT":
            mem_order["submission_status"] = "REJECTED"
            mem_order["verification_status"] = "INSUFFICIENT_EVIDENCE"
            mem_order["financial_status"] = "NOT_ELIGIBLE"
            mem_order["reviewed_by"] = admin_telegram_id
            mem_order["reviewed_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            mem_order["review_note"] = review_note
            mem_order["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            return True, "REJECTED"

        elif decision == "NEEDS_INFO":
            mem_order["submission_status"] = "NEEDS_INFORMATION"
            mem_order["reviewed_by"] = admin_telegram_id
            mem_order["reviewed_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            mem_order["review_note"] = review_note
            mem_order["updated_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            return True, "NEEDS_INFORMATION"

        return False, f"UNKNOWN_DECISION: {decision}"

    def auto_approve_all_pending_orders(self, admin_telegram_id: int = 0) -> Dict[str, Any]:
        """
        Scans all pending orders and safely converts/approves them:
        - submission_status in ('PENDING', 'PENDING_REVIEW', 'PENDING_VERIFICATION', 'SUBMITTED')
        - Calculates reward from list_price / pricing rules, or uses stored reward / default 60 BDT.
        - Calls atomic_credit_order to atomically credit user ledger and available balance.
        - Strictly adheres to idempotency (avoids double credits).
        - Zero data deletion.
        """
        now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        repo = self.firestore_repo
        if repo is None:
            return {"success": False, "error": "no_repository", "credited_count": 0}

        orders = []
        if hasattr(repo, "get_all_orders") and callable(repo.get_all_orders):
            orders = repo.get_all_orders() or []
        elif hasattr(repo, "client") and repo.client is not None and not getattr(repo, "use_mock", False):
            col = repo.get_collection_name if hasattr(repo, "get_collection_name") else (lambda x: x)
            orders = [d.to_dict() for d in repo.client.collection(col("orders")).stream()]
        elif getattr(repo, "use_mock", False):
            orders = list(repo._mock_data.get("orders", {}).values())

        pending_targets = [
            o for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in ("PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "SUBMITTED")
            and not o.get("is_refunded")
            and o.get("financial_status") != "REVERSED"
        ]

        credited_count = 0
        status_updated_count = 0
        total_credited_paisa = 0

        for o in pending_targets:
            order_code = o.get("order_code")
            if not order_code:
                continue

            raw_uid = o.get("user_id") or o.get("telegram_id") or 1
            try:
                user_id = int(raw_uid)
            except (ValueError, TypeError):
                user_id = 1

            stored_paisa = int(o.get("reward_amount_minor") or 0)
            item_type = str(o.get("item_type") or "GPC").upper()

            # Determine reward amount
            final_paisa = stored_paisa
            if final_paisa <= 0:
                raw_lp = o.get("list_price") or o.get("rounded_amount") or 1
                curr = o.get("currency") or "USD"
                if self.gpc_coupon_service is not None:
                    try:
                        bdt = self.gpc_coupon_service.calculate_reward_bdt(list_price=raw_lp, category=item_type, currency=curr)
                        final_paisa = int((bdt * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                    except Exception:
                        final_paisa = self.get_default_reward_paisa(item_type)
                else:
                    final_paisa = self.get_default_reward_paisa(item_type)
            if final_paisa <= 0:
                final_paisa = self.get_default_reward_paisa(item_type)
            final_paisa = self.get_effective_user_rate(user_id, default_paisa=final_paisa, item_type=item_type)

            # If already credited, ensure status is marked APPROVED without double-crediting
            if o.get("financial_status") == "CREDITED":
                if hasattr(repo, "update_order"):
                    repo.update_order(
                        order_code,
                        submission_status="APPROVED",
                        status="APPROVED",
                        verification_status="AUTO_VERIFIED_APPROVED",
                        reviewed_by=int(admin_telegram_id),
                        reviewed_at=now_str,
                        review_note="Auto-verified and approved (already credited)",
                    )
                status_updated_count += 1
            else:
                # Atomically credit ledger and balance
                ok = repo.atomic_credit_order(
                    user_id=user_id,
                    order_code=order_code,
                    amount_minor=final_paisa,
                    item_type=item_type,
                    order_updates={
                        "submission_status": "APPROVED",
                        "status": "APPROVED",
                        "verification_status": "AUTO_VERIFIED_APPROVED",
                        "financial_status": "CREDITED",
                        "reviewed_by": int(admin_telegram_id),
                        "reviewed_at": now_str,
                        "review_note": "Auto-verified and approved: pending order converted to approved",
                        "reward_amount_minor": final_paisa,
                        "verified_at": now_str,
                    },
                )
                if ok:
                    credited_count += 1
                    total_credited_paisa += final_paisa
                else:
                    # Duplicate credit refused or lock present; safely update status to APPROVED
                    if hasattr(repo, "update_order"):
                        repo.update_order(
                            order_code,
                            submission_status="APPROVED",
                            status="APPROVED",
                            verification_status="AUTO_VERIFIED_APPROVED",
                            reviewed_by=int(admin_telegram_id),
                            reviewed_at=now_str,
                        )
                    status_updated_count += 1

            if order_code in self._runtime_orders:
                self._runtime_orders[order_code]["submission_status"] = "APPROVED"
                self._runtime_orders[order_code]["status"] = "APPROVED"
                self._runtime_orders[order_code]["financial_status"] = "CREDITED"
                self._runtime_orders[order_code]["verification_status"] = "AUTO_VERIFIED_APPROVED"
                self._runtime_orders[order_code]["reward_amount_minor"] = final_paisa

        logger.info(
            "Auto-approved %s pending orders (%s credited, %s status updated, %s paisa).",
            len(pending_targets), credited_count, status_updated_count, total_credited_paisa
        )
        return {
            "success": True,
            "total_pending_found": len(pending_targets),
            "credited_count": credited_count,
            "status_updated_count": status_updated_count,
            "total_credited_paisa": total_credited_paisa,
            "total_credited_bdt": f"{total_credited_paisa / 100:.2f}",
        }

    def reverify_pending_orders(
        self,
        admin_telegram_id: int = 0,
        limit: Optional[int] = None,
        order_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Safely re-verifies existing PENDING / PENDING_REVIEW orders with a `GPA.` order ID
        against Google Play Developer API (`verify_order_by_id`), crediting & approving only
        orders confirmed as valid, unrefunded, non-duplicate, and within eligibility rules.
        Orders whose verification fails or is inconclusive remain safely in pending/review.
        """
        if not self.google_play_service or not self.google_play_service.has_credentials():
            return {
                "success": False,
                "error": "google_play_unconfigured",
                "message": "Google Play service account credentials not configured on server.",
                "total_pending_scanned": 0,
                "verified_and_approved_count": 0,
                "already_credited_count": 0,
                "skipped_count": 0,
                "failed_or_pending_count": 0,
                "total_credited_paisa": 0,
                "total_credited_bdt": "0.00",
                "results": [],
            }

        repo = self.firestore_repo
        if repo is None:
            return {
                "success": False,
                "error": "no_repository",
                "message": "No active database repository available.",
                "total_pending_scanned": 0,
                "verified_and_approved_count": 0,
                "already_credited_count": 0,
                "skipped_count": 0,
                "failed_or_pending_count": 0,
                "total_credited_paisa": 0,
                "total_credited_bdt": "0.00",
                "results": [],
            }

        all_orders: List[Dict[str, Any]] = []
        if hasattr(repo, "get_all_orders") and callable(repo.get_all_orders):
            all_orders = repo.get_all_orders() or []
        elif hasattr(repo, "client") and repo.client is not None and not getattr(repo, "use_mock", False):
            col = repo.get_collection_name if hasattr(repo, "get_collection_name") else (lambda x: x)
            all_orders = [d.to_dict() for d in repo.client.collection(col("orders")).stream()]
        elif getattr(repo, "use_mock", False):
            all_orders = list(repo._mock_data.get("orders", {}).values())

        approved_gpa_map: Dict[str, str] = {}
        for o in all_orders:
            if not isinstance(o, dict):
                continue
            st = str(o.get("submission_status") or o.get("status") or "").upper()
            fst = str(o.get("financial_status") or "").upper()
            gpa = str(o.get("order_id_normalized") or o.get("order_id") or "").strip().upper()
            ocode = str(o.get("order_code") or "")
            if gpa.startswith("GPA.") and ocode and (st == "APPROVED" or fst == "CREDITED"):
                approved_gpa_map.setdefault(gpa, ocode)

        pending_statuses = {"PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "SUBMITTED"}
        target_code_filter = str(order_code or "").strip().upper() or None
        candidates: List[Dict[str, Any]] = []
        for o in all_orders:
            if not isinstance(o, dict):
                continue
            ocode = str(o.get("order_code") or "").strip()
            if not ocode:
                continue
            if target_code_filter and ocode.upper() != target_code_filter:
                continue
            st = str(o.get("submission_status") or o.get("status") or "").upper()
            fst = str(o.get("financial_status") or "").upper()
            gpa = str(o.get("order_id_normalized") or o.get("order_id") or "").strip().upper()
            if st not in pending_statuses:
                continue
            if o.get("is_refunded") or fst in ("REVERSED", "CREDITED"):
                continue
            if not gpa.startswith("GPA."):
                continue
            candidates.append(o)

        if limit is not None and limit > 0:
            candidates = candidates[:int(limit)]

        now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        verified_and_approved = 0
        already_credited = 0
        skipped_count = 0
        failed_or_pending = 0
        total_credited_paisa = 0
        results: List[Dict[str, Any]] = []

        common_start_dt = self.get_common_purchase_start_time()

        for o in candidates:
            ocode = str(o["order_code"])
            norm_gpa = str(o.get("order_id_normalized") or o.get("order_id") or "").strip().upper()
            try:
                user_id = int(o.get("user_id") or o.get("telegram_id") or 0)
            except (TypeError, ValueError):
                user_id = 0

            if user_id <= 0:
                skipped_count += 1
                results.append({"order_code": ocode, "order_id": norm_gpa, "outcome": "SKIPPED_INVALID_USER"})
                continue

            existing_holder = approved_gpa_map.get(norm_gpa)
            if existing_holder and existing_holder != ocode:
                skipped_count += 1
                results.append({
                    "order_code": ocode,
                    "order_id": norm_gpa,
                    "outcome": "SKIPPED_DUPLICATE_ORDER_ID",
                    "existing_order_code": existing_holder,
                })
                continue

            try:
                verify_res: VerificationResult = self.google_play_service.verify_order_by_id(norm_gpa, bypass_cache=True)
            except Exception as api_exc:
                failed_or_pending += 1
                logger.warning("Re-verify API error for %s (%s): %s", ocode, norm_gpa, api_exc)
                results.append({"order_code": ocode, "order_id": norm_gpa, "outcome": "API_ERROR", "reason": str(api_exc)})
                continue

            if verify_res.status != VerificationStatus.VERIFIED:
                failed_or_pending += 1
                results.append({
                    "order_code": ocode,
                    "order_id": norm_gpa,
                    "outcome": f"HELD_{verify_res.status.value}",
                    "reason": verify_res.message,
                })
                continue

            tok_hash = o.get("purchase_token_hash")
            if verify_res.purchase_token:
                tok_hash = hash_token(verify_res.purchase_token)
                dup_tok = self.check_token_duplicate(tok_hash)
                if dup_tok and str(dup_tok.get("order_code") or "") != ocode:
                    skipped_count += 1
                    results.append({
                        "order_code": ocode,
                        "order_id": norm_gpa,
                        "outcome": "SKIPPED_DUPLICATE_TOKEN",
                        "existing_order_code": dup_tok.get("order_code"),
                    })
                    continue

            details_dict = verify_res.sanitized_details if isinstance(verify_res.sanitized_details, dict) else {}
            raw_pt = (
                verify_res.purchase_time_millis
                or details_dict.get("purchase_time_millis")
                or details_dict.get("purchased_at")
                or details_dict.get("purchase_date")
                or o.get("purchase_date")
            )
            purchase_dt = parse_purchase_datetime(raw_pt)
            if purchase_dt is None:
                failed_or_pending += 1
                results.append({"order_code": ocode, "order_id": norm_gpa, "outcome": "HELD_DATE_UNVERIFIABLE"})
                continue

            purchase_utc = purchase_dt.astimezone(timezone.utc) if purchase_dt.tzinfo else purchase_dt.replace(tzinfo=timezone.utc)
            if common_start_dt is not None:
                cs_utc = common_start_dt.astimezone(timezone.utc) if common_start_dt.tzinfo else common_start_dt.replace(tzinfo=timezone.utc)
                if purchase_utc <= cs_utc:
                    skipped_count += 1
                    results.append({"order_code": ocode, "order_id": norm_gpa, "outcome": "SKIPPED_BEFORE_COMMON_START"})
                    continue

            is_exp, _ = check_order_expiration(purchase_utc, datetime.now(timezone.utc), days=30)
            if is_exp:
                skipped_count += 1
                results.append({"order_code": ocode, "order_id": norm_gpa, "outcome": "SKIPPED_EXPIRED_30D"})
                continue

            raw_lp = (
                details_dict.get("list_price")
                or details_dict.get("total_price")
                or o.get("list_price")
                or o.get("rounded_amount")
                or o.get("total_price")
                or 1
            )
            raw_tp = details_dict.get("total_price") or o.get("total_price") or raw_lp
            curr = str(details_dict.get("currency") or o.get("currency") or "USD").strip().upper() or "USD"
            item_type = str(o.get("item_type") or "").strip().upper()
            if not item_type and self.gpc_coupon_service is not None:
                try:
                    item_type = self.gpc_coupon_service.detect_order_category(list_price=raw_lp, total_price=raw_tp)
                except Exception:
                    item_type = "GPC"
            item_type = item_type or "GPC"

            final_paisa = int(o.get("reward_amount_minor") or 0)
            if final_paisa <= 0:
                if self.gpc_coupon_service is not None:
                    try:
                        bdt = self.gpc_coupon_service.calculate_reward_bdt(list_price=raw_lp, category=item_type, currency=curr)
                        final_paisa = int((bdt * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                    except Exception:
                        final_paisa = self.get_default_reward_paisa(item_type)
                else:
                    final_paisa = self.get_default_reward_paisa(item_type)
            if final_paisa <= 0:
                final_paisa = self.get_default_reward_paisa(item_type)
            final_paisa = self.get_effective_user_rate(user_id, default_paisa=final_paisa, item_type=item_type)

            purchase_date_str = purchase_dt.strftime("%Y-%m-%d %H:%M:%S")
            v_data = json.dumps(verify_res.sanitized_details) if verify_res.sanitized_details else o.get("verification_data")

            order_updates = {
                "application_package": verify_res.package_name or o.get("application_package"),
                "product_id": verify_res.product_id or o.get("product_id"),
                "purchase_token_hash": tok_hash,
                "purchase_date": purchase_date_str,
                "list_price": float(raw_lp) if raw_lp is not None else o.get("list_price"),
                "total_price": float(raw_tp) if raw_tp is not None else o.get("total_price"),
                "currency": curr,
                "item_type": item_type,
                "submission_status": "APPROVED",
                "status": "APPROVED",
                "verification_status": "AUTO_VERIFIED_APPROVED",
                "financial_status": "CREDITED",
                "reviewed_by": int(admin_telegram_id),
                "reviewed_at": now_str,
                "review_note": "Auto-verified via Google Play API backfill",
                "reward_amount_minor": final_paisa,
                "verification_data": v_data,
                "verified_at": now_str,
            }

            credited = repo.atomic_credit_order(
                user_id=user_id,
                order_code=ocode,
                amount_minor=final_paisa,
                item_type=item_type,
                order_updates=order_updates,
            )
            if credited:
                verified_and_approved += 1
                total_credited_paisa += final_paisa
                approved_gpa_map[norm_gpa] = ocode
                if ocode in self._runtime_orders:
                    self._runtime_orders[ocode].update(order_updates)
                results.append({
                    "order_code": ocode,
                    "order_id": norm_gpa,
                    "outcome": "VERIFIED_AND_APPROVED",
                    "reward_amount_minor": final_paisa,
                })
            else:
                already_credited += 1
                results.append({"order_code": ocode, "order_id": norm_gpa, "outcome": "ALREADY_CREDITED_OR_LOCKED"})

        logger.info(
            "Re-verify pending orders completed: scanned=%d, verified_approved=%d, already_credited=%d, skipped=%d, held=%d, credited_paisa=%d",
            len(candidates),
            verified_and_approved,
            already_credited,
            skipped_count,
            failed_or_pending,
            total_credited_paisa,
        )
        return {
            "success": True,
            "total_pending_scanned": len(candidates),
            "verified_and_approved_count": verified_and_approved,
            "already_credited_count": already_credited,
            "skipped_count": skipped_count,
            "failed_or_pending_count": failed_or_pending,
            "total_credited_paisa": total_credited_paisa,
            "total_credited_bdt": f"{total_credited_paisa / 100:.2f}",
            "results": results,
        }

    _notified_refund_keys: set = set()
    _notified_refund_lock = threading.Lock()

    @staticmethod
    def _is_order_already_refunded_or_notified(order_data: Optional[Dict[str, Any]]) -> bool:
        if not isinstance(order_data, dict):
            return False
        return (
            str(order_data.get("status") or "").strip().lower() in ("refunded", "voided", "reversed")
            or str(order_data.get("refund_status") or "").strip().lower() in ("refunded", "voided", "reversed")
            or str(order_data.get("submission_status") or "").strip().upper() in ("REFUNDED", "VOIDED")
            or str(order_data.get("financial_status") or "").strip().upper() in ("REVERSED", "REFUNDED", "VOIDED")
            or order_data.get("is_refunded") is True
            or order_data.get("refund_notified") is True
            or bool(order_data.get("refund_notified_at"))
        )

    def _notify_refund_to_user(
        self,
        order_data: Dict[str, Any],
        user_balance: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Constructs and safely sends Telegram notification to user when an order is refunded.
        Enforces strict once-only delivery via atomic SQLite claim (`claim_refund_notification`)
        so repeated scans, retries, restarts, or concurrent workers NEVER send duplicates.
        """
        try:
            from app.handlers.admin_api import _safe_send_telegram_notification
            uid = order_data.get("user_id") or order_data.get("telegram_id")
            if not uid:
                return
            if order_data.get("refund_notified") is True or bool(order_data.get("refund_notified_at")):
                return

            order_code = str(order_data.get("order_code") or "").strip()
            gpa_id = (
                order_data.get("order_id_normalized")
                or order_data.get("google_play_order_id")
                or order_code
                or "N/A"
            )
            norm_key = str(gpa_id).strip().upper()

            # Atomic DB claim before sending Telegram message
            if self.firestore_repo is not None and hasattr(self.firestore_repo, "claim_refund_notification"):
                claimed = self.firestore_repo.claim_refund_notification(
                    order_code=order_code,
                    order_id_normalized=norm_key if norm_key != "N/A" else "",
                    user_id=uid,
                )
                if not claimed:
                    logger.info(
                        "Skipping duplicate refund notification for order %s (%s): already claimed/notified.",
                        order_code or "N/A",
                        norm_key,
                    )
                    return
                if order_code and order_code in self._runtime_orders:
                    self._runtime_orders[order_code]["refund_notified"] = True
                    self._runtime_orders[order_code]["status"] = "refunded"
            else:
                claim_token = f"refund_notif:{norm_key or order_code}"
                with self._notified_refund_lock:
                    if claim_token in self._notified_refund_keys:
                        return
                    self._notified_refund_keys.add(claim_token)

            uid_str = str(uid).strip()
            for prefix in ("user_", "telegram:", "tg:"):
                if uid_str.lower().startswith(prefix):
                    uid_str = uid_str[len(prefix):].strip()
            chat_id = int(uid_str)
            rev_paisa = int(order_data.get("reversed_paisa") or 0)
            unrec_paisa = int(order_data.get("unrecovered_paisa") or 0)
            orig_reward = int(order_data.get("reward_amount_minor") or (rev_paisa + unrec_paisa))
            rev_bdt = f"{rev_paisa / 100:.2f}"
            orig_bdt = f"{orig_reward / 100:.2f}"

            avail_bdt = "0.00"
            ref_gpc = 0
            ref_coupon = 0
            if user_balance:
                avail_bdt = f"{int(user_balance.get('available_paisa') or 0) / 100:.2f}"
                ref_gpc = user_balance.get("refunded_gpc") or 0
                ref_coupon = user_balance.get("refunded_coupon") or 0

            debt_section = ""
            if unrec_paisa > 0:
                unrec_bdt = f"{unrec_paisa / 100:.2f}"
                debt_section = f"\n⚠️ Outstanding Negative Balance: {unrec_bdt} BDT (will be automatically offset by future earnings)"

            msg = (
                f"⚠️ Order Refund Notification\n\n"
                f"Order: {gpa_id}\n"
                f"Status: Refunded by Google Play\n"
                f"Original Reward: {orig_bdt} BDT\n"
                f"Deducted from Balance: {rev_bdt} BDT"
                f"{debt_section}\n\n"
                f"💰 Your Current Balance:\n"
                f"• Available: {avail_bdt} BDT\n"
                f"• Refunded: GPC: {ref_gpc} | Coupon: {ref_coupon}"
            )
            _safe_send_telegram_notification(chat_id, msg)
        except Exception as exc:
            logger.warning("Failed to construct or send refund notification: %s", exc)

    def process_order_refund(
        self,
        order_code: str,
        admin_telegram_id: int = 0,
        reason: str = "Order refunded by Google Play or admin reversal",
        refund_source: str = "MANUAL_ADMIN",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Processes an authoritative refund for an order.
        1. Validates order existence and ensures it has not already been refunded.
        2. Atomically transitions submission_status to 'REFUNDED' and financial_status to 'REVERSED'.
        3. Appends an immutable REVERSAL entry to the ledger to deduct previously credited funds.
        4. Balances (Available vs Refunded) for GPC or Coupon automatically update proportionately.
        5. Sends Telegram notification to user with balance breakdown.
        """
        if self.firestore_repo is not None:
            try:
                ok, res_tag = self.firestore_repo.atomic_refund_order(
                    order_code, admin_telegram_id, reason, refund_source=refund_source
                )
                order_data = self.firestore_repo.get_order_by_code(order_code)
                if ok:
                    if order_data:
                        self._runtime_orders[order_code] = dict(order_data)
                        uid = order_data.get("user_id") or order_data.get("telegram_id")
                        if hasattr(self.firestore_repo, "invalidate_orders_cache"):
                            self.firestore_repo.invalidate_orders_cache()
                        if hasattr(self.firestore_repo, "invalidate_disputes_cache"):
                            self.firestore_repo.invalidate_disputes_cache()
                        if uid and hasattr(self.firestore_repo, "invalidate_users_cache"):
                            self.firestore_repo.invalidate_users_cache(int(uid))
                        try:
                            from app.services.user_service import UserService
                            if uid:
                                UserService.invalidate_user_cache(int(uid))
                        except Exception:
                            pass
                        user_balance = self.firestore_repo.get_balance(int(uid)) if uid else None
                        self._notify_refund_to_user(order_data, user_balance)
                        try:
                            from app.services.backup_service import BackupService
                            BackupService.schedule_debounced_auto_backup(firestore_repo=self.firestore_repo, db=self.db)
                        except Exception:
                            pass
                    return True, "ORDER_REFUNDED", order_data
                return False, res_tag, order_data
            except Exception as exc:
                logger.error("Firestore atomic_refund_order failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}", None
        mem_order = self._runtime_orders.get(order_code)
        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        "SELECT * FROM orders WHERE order_code = ?;",
                        (order_code,),
                    )
                    order = cursor.fetchone()
                    if not order:
                        return False, "ORDER_NOT_FOUND", None

                    order_dict = dict(order)
                    if order_dict.get("submission_status") == "REFUNDED" or order_dict.get("financial_status") in ("REVERSED", "REFUNDED") or order_dict.get("is_refunded") is True:
                        return False, "ALREADY_REFUNDED", order_dict

                    order_id = int(order_dict["id"])
                    user_id = int(order_dict["user_id"])
                    prev_financial_status = order_dict.get("financial_status")
                    reward_minor = int(order_dict.get("reward_amount_minor") or 0)

                    conn.execute(
                        """
                        UPDATE orders
                        SET submission_status = 'REFUNDED',
                            financial_status = 'REVERSED',
                            reviewed_by = ?,
                            reviewed_at = CURRENT_TIMESTAMP,
                            review_note = ?,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?;
                        """,
                        (admin_telegram_id, reason, order_id),
                    )

                    # If the order was credited, append a REVERSAL entry to the ledger
                    if prev_financial_status == "CREDITED" and reward_minor > 0 and self.ledger_service:
                        idempotency_key = f"order_refund_reversal_{order_id}"
                        self.ledger_service.append_entry(
                            user_id=user_id,
                            entry_type="REVERSAL",
                            amount_minor=-abs(reward_minor),
                            created_by=str(admin_telegram_id or refund_source),
                            related_order_id=order_id,
                            reason=f"Refund reversal for order {order_code}: {reason}",
                            idempotency_key=idempotency_key,
                            conn=conn,
                        )

                    updated_row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_id,)).fetchone()
                    res = dict(updated_row)
                    res["is_refunded"] = True
                    res["refund_source"] = refund_source
                    res["reversed_paisa"] = reward_minor
                    res["unrecovered_paisa"] = 0
                    if mem_order:
                        mem_order.update(res)
                    else:
                        self._runtime_orders[order_code] = res
                    logger.info("Order %s successfully refunded. Reversal of %s paisa recorded.", order_code, reward_minor)
                    user_balance = self.ledger_service.get_user_balance(user_id) if self.ledger_service and hasattr(self.ledger_service, "get_user_balance") else None
                    self._notify_refund_to_user(res, user_balance)
                    try:
                        from app.services.backup_service import BackupService
                        BackupService.schedule_debounced_auto_backup(firestore_repo=self.firestore_repo, db=self.db)
                    except Exception:
                        pass
                    return True, "REFUNDED", res
            except Exception as exc:
                logger.warning("DB process_order_refund fallback to in-memory: %s", exc)

        # In-Memory fallback execution
        if not mem_order:
            return False, "ORDER_NOT_FOUND", None

        if mem_order.get("submission_status") == "REFUNDED" or mem_order.get("financial_status") in ("REVERSED", "REFUNDED") or mem_order.get("is_refunded") is True:
            return False, "ALREADY_REFUNDED", dict(mem_order)

        order_id = int(mem_order.get("id") or 1)
        user_id = int(mem_order.get("user_id") or 1)
        prev_financial_status = mem_order.get("financial_status")
        reward_minor = int(mem_order.get("reward_amount_minor") or 0)
        now_ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

        mem_order["submission_status"] = "REFUNDED"
        mem_order["financial_status"] = "REVERSED"
        mem_order["is_refunded"] = True
        mem_order["refund_source"] = refund_source
        mem_order["reversed_paisa"] = reward_minor
        mem_order["unrecovered_paisa"] = 0
        mem_order["reviewed_by"] = admin_telegram_id
        mem_order["reviewed_at"] = now_ts
        mem_order["review_note"] = reason
        mem_order["updated_at"] = now_ts

        if prev_financial_status == "CREDITED" and reward_minor > 0 and self.ledger_service:
            idempotency_key = f"order_refund_reversal_{order_id}"
            self.ledger_service.append_entry(
                user_id=user_id,
                entry_type="REVERSAL",
                amount_minor=-abs(reward_minor),
                created_by=str(admin_telegram_id or refund_source),
                related_order_id=order_id,
                reason=f"Refund reversal for order {order_code}: {reason}",
                idempotency_key=idempotency_key,
            )

        logger.info("Order %s successfully refunded (in-memory). Reversal of %s paisa recorded.", order_code, reward_minor)
        self._notify_refund_to_user(mem_order, None)
        return True, "REFUNDED", dict(mem_order)

    def handle_google_play_refund_event(
        self,
        event_data: Dict[str, Any],
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Processes an incoming Google Play Real-Time Developer Notification (RTDN) refund event.
        Identifies order by GPA order ID or purchase token, and triggers automatic refund reversal.
        """
        order_id = str(event_data.get("order_id") or "").strip().upper()
        purchase_token = str(event_data.get("purchase_token") or "").strip()
        event_type = event_data.get("event_type") or "VOIDED_PURCHASE"

        target_order = None

        # 1. Search in Firestore repo if available
        if self.firestore_repo is not None:
            if order_id:
                target_order = self.firestore_repo.get_order_by_normalized_id(order_id)
            if not target_order and purchase_token:
                target_order = self.firestore_repo.get_order_by_purchase_token(purchase_token)
            if not target_order and order_id:
                target_order = self.firestore_repo.get_order_by_code(order_id)

        # 2. Search in runtime / memory
        if not target_order:
            for o in self._runtime_orders.values():
                oid_norm = str(o.get("order_id_normalized") or "").strip().upper()
                ocode = str(o.get("order_code") or "").strip().upper()
                if order_id and (oid_norm == order_id or ocode == order_id):
                    target_order = dict(o)
                    break
                if purchase_token:
                    tok_hash = hashlib.sha256(purchase_token.encode("utf-8")).hexdigest()
                    if o.get("purchase_token_hash") in (tok_hash, purchase_token):
                        target_order = dict(o)
                        break

        # 3. Search in SQLite DB if available
        if not target_order and self.db is not None:
            try:
                with self.db.transaction() as conn:
                    if order_id:
                        row = conn.execute(
                            "SELECT * FROM orders WHERE order_id_normalized = ? OR order_code = ? LIMIT 1;",
                            (order_id, order_id),
                        ).fetchone()
                        if row:
                            target_order = dict(row)
                    if not target_order and purchase_token:
                        tok_hash = hashlib.sha256(purchase_token.encode("utf-8")).hexdigest()
                        row = conn.execute(
                            "SELECT * FROM orders WHERE purchase_token_hash = ? OR purchase_token_hash = ? LIMIT 1;",
                            (tok_hash, purchase_token),
                        ).fetchone()
                        if row:
                            target_order = dict(row)
            except Exception as exc:
                logger.warning("Error querying SQLite for refund order: %s", exc)

        if not target_order:
            logger.warning(
                "Google Play refund event could not find matching order (order_id=%s, token=%s)",
                order_id,
                purchase_token[:10] if purchase_token else "N/A",
            )
            return False, "ORDER_NOT_FOUND", None

        order_code = target_order.get("order_code")
        if not order_code:
            return False, "INVALID_ORDER_CODE", None

        # Check idempotency against fresh SQLite state before executing
        if self.firestore_repo is not None and hasattr(self.firestore_repo, "_read_fresh_doc"):
            fresh_rtdn = self.firestore_repo._read_fresh_doc("orders", str(order_code))
            if isinstance(fresh_rtdn, dict):
                target_order = fresh_rtdn
        if self._is_order_already_refunded_or_notified(target_order):
            logger.info("Order %s already marked REFUNDED/REVERSED; RTDN event ignored idempotently.", order_code)
            return True, "ALREADY_REFUNDED", target_order

        reason_str = f"Google Play automated RTDN event: {event_type}"
        ok, status_msg, updated_order = self.process_order_refund(
            order_code=order_code,
            admin_telegram_id=0,
            reason=reason_str,
            refund_source="RTDN",
        )
        return ok, status_msg, updated_order

    _user_refund_check_ts: Dict[int, float] = {}
    _order_refund_verified_ts: Dict[str, float] = {}
    _last_global_reconcile_at: float = 0.0
    _reconcile_lock = threading.Lock()

    def sync_order_refund_status(
        self,
        order_code_or_id: str,
        order_obj: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Immediately checks a single order directly against Google Play orders.get (verify_order_by_id).
        If Google Play reports the order as refunded, partially refunded, voided, or canceled,
        triggers process_order_refund() immediately with zero delay.
        Returns: (refund_triggered: bool, status_msg: str, updated_order: dict | None)
        """
        if not self.google_play_service or not self.google_play_service.has_credentials():
            return False, "UNCONFIGURED", order_obj

        target_order = dict(order_obj) if isinstance(order_obj, dict) else None
        if self.firestore_repo is not None:
            fresh_code = str((target_order or {}).get("order_code") or order_code_or_id or "").strip()
            if fresh_code and hasattr(self.firestore_repo, "_read_fresh_doc"):
                fresh_doc = self.firestore_repo._read_fresh_doc("orders", fresh_code)
                if isinstance(fresh_doc, dict):
                    target_order = fresh_doc
            if target_order is None:
                target_order = self.firestore_repo.get_order_by_code(order_code_or_id)
                if not target_order:
                    target_order = self.firestore_repo.get_order_by_normalized_id(str(order_code_or_id).strip().upper())
        if target_order is None:
            target_order = self._runtime_orders.get(order_code_or_id)

        if not target_order:
            return False, "ORDER_NOT_FOUND", None

        if self._is_order_already_refunded_or_notified(target_order):
            return False, "ALREADY_REFUNDED", target_order

        gpa_id = str(
            target_order.get("order_id_normalized")
            or target_order.get("google_play_order_id")
            or ""
        ).strip().upper()
        order_code = target_order.get("order_code")
        if not gpa_id or not gpa_id.startswith("GPA.") or not order_code:
            return False, "SKIPPED_NON_GPA", target_order

        try:
            verify_res = self.google_play_service.verify_order_by_id(gpa_id, bypass_cache=True)
        except Exception as exc:
            logger.debug("Live refund check error for order %s (%s): %s", order_code, gpa_id, exc)
            return False, f"CHECK_ERROR: {exc}", target_order

        if not verify_res or not hasattr(verify_res, "status"):
            return False, "NO_RESULT", target_order

        v_status = getattr(verify_res, "status", None)
        v_state = str(getattr(verify_res, "order_state", "") or "").strip().upper()
        s_det = getattr(verify_res, "sanitized_details", None)
        s_det = s_det if isinstance(s_det, dict) else {}
        v_msg = str(getattr(verify_res, "message", "") or "")

        is_refund_detected = (
            v_status == VerificationStatus.PURCHASE_CANCELED
            or bool(s_det.get("is_refunded"))
            or bool(s_det.get("has_refund_details"))
            or v_state in ("REFUNDED", "PARTIALLY_REFUNDED", "PENDING_REFUND", "CANCELED", "CANCELLED", "VOIDED")
            or (v_status == VerificationStatus.INVALID_PURCHASE and ("refund" in v_msg.lower() or "cancel" in v_msg.lower() or "void" in v_msg.lower()))
        )

        if is_refund_detected:
            reason_str = f"Google Play live refund check ({v_state or v_status.value}): {v_msg or 'Order refunded/canceled'}"
            ok, res_msg, updated = self.process_order_refund(
                order_code=order_code,
                admin_telegram_id=0,
                reason=reason_str,
                refund_source="GOOGLE_PLAY_LIVE_CHECK",
            )
            return ok, res_msg, updated

        return False, "STILL_VALID", target_order

    def check_user_orders_for_refunds(
        self,
        user_id: int,
        max_orders: int = 25,
        min_interval_seconds: float = 0.0,
    ) -> Dict[str, Any]:
        """
        Immediately checks a user's recent APPROVED/CREDITED orders directly against Google Play
        so any newly refunded order is detected and deducted BEFORE withdrawals or profile displays.
        """
        import time as _time

        if not self.google_play_service or not self.google_play_service.has_credentials():
            return {"checked": 0, "refunded": 0, "refunded_orders": [], "status": "UNCONFIGURED"}

        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return {"checked": 0, "refunded": 0, "refunded_orders": [], "status": "INVALID_USER"}

        now_ts = _time.time()
        last_ts = self._user_refund_check_ts.get(uid, 0.0)
        if min_interval_seconds > 0 and (now_ts - last_ts) < min_interval_seconds:
            return {"checked": 0, "refunded": 0, "refunded_orders": [], "status": "THROTTLED"}
        self._user_refund_check_ts[uid] = now_ts

        # Gather user's active approved/credited orders (newest first)
        candidate_orders: List[Dict[str, Any]] = []
        try:
            all_u_orders = self.get_all_submitted_orders(user_id=uid, telegram_id=uid)
            for o in all_u_orders:
                if not isinstance(o, dict):
                    continue
                if self._is_order_already_refunded_or_notified(o):
                    continue
                sub_st = str(o.get("submission_status") or "").upper()
                fin_st = str(o.get("financial_status") or "").upper()
                if sub_st == "APPROVED" or fin_st == "CREDITED":
                    candidate_orders.append(o)
        except Exception as exc:
            logger.debug("check_user_orders_for_refunds order fetch error for uid=%s: %s", uid, exc)

        candidate_orders.sort(key=lambda x: str(x.get("created_at") or x.get("updated_at") or ""), reverse=True)
        to_check = candidate_orders[:max(1, max_orders)]

        checked = 0
        refunded = 0
        refunded_orders: List[str] = []
        valid_items = [o for o in to_check if o.get("order_code")]
        if len(valid_items) <= 1:
            for ord_item in valid_items:
                code = ord_item.get("order_code")
                checked += 1
                triggered, _, _ = self.sync_order_refund_status(code, order_obj=ord_item)
                if triggered:
                    refunded += 1
                    refunded_orders.append(str(code))
        else:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            with ThreadPoolExecutor(max_workers=min(8, len(valid_items))) as pool:
                fut_map = {
                    pool.submit(self.sync_order_refund_status, o["order_code"], order_obj=o): o["order_code"]
                    for o in valid_items
                }
                for fut in as_completed(fut_map):
                    code = fut_map[fut]
                    checked += 1
                    try:
                        triggered, _, _ = fut.result()
                        if triggered:
                            refunded += 1
                            refunded_orders.append(str(code))
                    except Exception as sync_exc:
                        logger.debug("Concurrent refund sync error for order %s: %s", code, sync_exc)

        if refunded > 0:
            logger.info(
                "Immediate per-user refund sync caught %d refunded order(s) for user %s: %s",
                refunded,
                uid,
                refunded_orders,
            )

        return {
            "checked": checked,
            "refunded": refunded,
            "refunded_orders": refunded_orders,
            "status": "COMPLETED",
        }

    def reconcile_voided_purchases(
        self,
        start_time_millis: Optional[int] = None,
        also_verify_recent_orders: bool = True,
        max_live_verify: int = 50,
        order_cooldown_seconds: float = 600.0,
        force: bool = False,
        min_interval_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Polls Google Play Voided Purchases API AND optionally live-verifies recent APPROVED/CREDITED
        orders via orders.get in parallel (ThreadPoolExecutor max_workers=8).
        Automatic runs enforce a 1-hour (3600s — once per hour) persistent cooldown in SQLite settings
        (`last_refund_scan_at` / `last_refund_reconcile_at`) unless `force=True` (manual Admin Panel sync).
        """
        if not self.google_play_service or not self.google_play_service.has_credentials():
            logger.info("Google Play service credentials not configured; skipping voided purchases reconciliation.")
            return {
                "checked": 0,
                "refunded": 0,
                "skipped": 0,
                "unmatched": 0,
                "live_checked": 0,
                "live_refunded": 0,
                "status": "UNCONFIGURED",
            }

        import time as _time
        now_ts = _time.time()
        eff_interval = 0.0 if force else (3600.0 if min_interval_seconds is None else float(min_interval_seconds))
        if eff_interval > 0:
            last_ts = float(getattr(self, "_last_global_reconcile_at", 0.0) or 0.0)
            if self.firestore_repo is not None and hasattr(self.firestore_repo, "get_setting"):
                for setting_key in ("last_refund_scan_at", "last_refund_reconcile_at"):
                    try:
                        raw_last = self.firestore_repo.get_setting(setting_key)
                        if raw_last is not None and str(raw_last).strip():
                            last_ts = max(last_ts, float(str(raw_last).strip()))
                    except Exception:
                        pass
            if last_ts > 0 and (now_ts - last_ts) < eff_interval:
                remaining = round(eff_interval - (now_ts - last_ts), 1)
                logger.info(
                    "Skipping automatic reconcile_voided_purchases (24h cooldown active, next_run_in=%.1fs).",
                    remaining,
                )
                return {
                    "checked": 0,
                    "refunded": 0,
                    "skipped": 0,
                    "unmatched": 0,
                    "live_checked": 0,
                    "live_refunded": 0,
                    "status": "COOLDOWN_SKIPPED",
                    "next_run_in_seconds": remaining,
                }

        if not self._reconcile_lock.acquire(blocking=False):
            logger.info("Skipping overlapping reconcile_voided_purchases run (already in progress).")
            return {
                "checked": 0,
                "refunded": 0,
                "skipped": 0,
                "unmatched": 0,
                "live_checked": 0,
                "live_refunded": 0,
                "status": "ALREADY_RUNNING",
            }

        try:
            import os as _os
            from datetime import datetime as _dt, timedelta as _td, timezone as _tz
            try:
                window_days = max(1, int(_os.getenv("REFUND_SCAN_WINDOW_DAYS", "30")))
            except (TypeError, ValueError):
                window_days = 30
            cutoff_dt = _dt.now(_tz.utc) - _td(days=window_days)
            effective_start_millis = (
                start_time_millis
                if start_time_millis is not None
                else int(cutoff_dt.timestamp() * 1000)
            )
            try:
                voided_resp = self.google_play_service.list_voided_purchases(
                    start_time_millis=effective_start_millis
                )
            except Exception as exc:
                logger.error("Failed to query voided purchases API: %s", exc)
                return {
                    "checked": 0,
                    "refunded": 0,
                    "skipped": 0,
                    "unmatched": 0,
                    "live_checked": 0,
                    "live_refunded": 0,
                    "error": str(exc),
                }

            voided_list = voided_resp.get("voidedPurchases") or []
            checked = len(voided_list)
            refunded = 0
            skipped = 0
            unmatched = 0

            for item in voided_list:
                order_id = str(item.get("orderId") or "").strip().upper()
                purchase_token = str(item.get("purchaseToken") or "").strip()
                voided_reason = item.get("voidedReason", 0)
                voided_source = item.get("voidedSource", 0)

                # Match order
                target_order = None
                if self.firestore_repo is not None:
                    if order_id:
                        target_order = self.firestore_repo.get_order_by_normalized_id(order_id)
                    if not target_order and purchase_token:
                        target_order = self.firestore_repo.get_order_by_purchase_token(purchase_token)
                if not target_order:
                    for o in self._runtime_orders.values():
                        oid_norm = str(o.get("order_id_normalized") or "").strip().upper()
                        if order_id and oid_norm == order_id:
                            target_order = dict(o)
                            break

                if not target_order:
                    unmatched += 1
                    continue

                order_code = target_order.get("order_code")
                if order_code and self.firestore_repo is not None and hasattr(self.firestore_repo, "_read_fresh_doc"):
                    fresh_target = self.firestore_repo._read_fresh_doc("orders", str(order_code))
                    if isinstance(fresh_target, dict):
                        target_order = fresh_target
                if self._is_order_already_refunded_or_notified(target_order):
                    skipped += 1
                    continue

                reason_text = f"Google Play Voided Purchases API (reason={voided_reason}, source={voided_source})"
                ok, _, _ = self.process_order_refund(
                    order_code=order_code,
                    admin_telegram_id=0,
                    reason=reason_text,
                    refund_source="VOIDED_PURCHASES_API",
                )
                if ok:
                    refunded += 1
                else:
                    skipped += 1

            # Step 2: Parallel live orders.get check on recent APPROVED/CREDITED orders
            # (skipping orders already verified within order_cooldown_seconds).
            live_checked = 0
            live_refunded = 0
            if also_verify_recent_orders and hasattr(self.google_play_service, "verify_order_by_id"):
                recent_orders: List[Dict[str, Any]] = []
                try:
                    if self.firestore_repo is not None:
                        if hasattr(self.firestore_repo, "list_all_orders"):
                            recent_orders = self.firestore_repo.list_all_orders(limit=max_live_verify * 2) or []
                        elif hasattr(self.firestore_repo, "list_orders"):
                            recent_orders = self.firestore_repo.list_orders(limit=max_live_verify * 2) or []
                        elif hasattr(self.firestore_repo, "list_orders_paginated"):
                            paged = self.firestore_repo.list_orders_paginated(limit=max_live_verify * 2)
                            if isinstance(paged, dict):
                                recent_orders = paged.get("orders") or paged.get("items") or []
                            elif isinstance(paged, tuple):
                                recent_orders = paged[0] or []
                    if not recent_orders and self._runtime_orders:
                        recent_orders = [dict(o) for o in self._runtime_orders.values()]
                except Exception as list_exc:
                    logger.debug("reconcile_voided_purchases recent orders fetch note: %s", list_exc)

                import time as _time
                now_ts = _time.time()

                def _within_refund_window(o_dict: Dict[str, Any]) -> bool:
                    raw_ts = o_dict.get("created_at") or o_dict.get("purchase_date") or o_dict.get("updated_at")
                    if not raw_ts:
                        return True
                    s_ts = str(raw_ts).strip()
                    try:
                        parsed = _dt.fromisoformat(s_ts.replace("Z", "+00:00"))
                        if parsed.tzinfo is None:
                            parsed = parsed.replace(tzinfo=_tz.utc)
                        return parsed >= cutoff_dt
                    except Exception:
                        return True

                active_approved = [
                    o for o in recent_orders
                    if isinstance(o, dict)
                    and not self._is_order_already_refunded_or_notified(o)
                    and str(o.get("submission_status") or "").upper() == "APPROVED"
                    and str(o.get("financial_status") or "").upper() == "CREDITED"
                    and str(o.get("order_id_normalized") or "").strip().upper().startswith("GPA.")
                    and _within_refund_window(o)
                    and (
                        order_cooldown_seconds <= 0
                        or (now_ts - self._order_refund_verified_ts.get(str(o.get("order_code") or ""), 0.0)) >= order_cooldown_seconds
                    )
                ]
                active_approved.sort(key=lambda x: str(x.get("created_at") or x.get("updated_at") or ""), reverse=True)
                to_verify = [o for o in active_approved[:max(1, max_live_verify)] if o.get("order_code")]

                if to_verify:
                    try:
                        pace_sec = max(0.0, float(_os.getenv("REFUND_VERIFY_PACE_SECONDS", "0.3")))
                    except (TypeError, ValueError):
                        pace_sec = 0.3
                    for idx, o_item in enumerate(to_verify):
                        if idx > 0 and pace_sec > 0:
                            _time.sleep(pace_sec)
                        code = str(o_item["order_code"])
                        live_checked += 1
                        self._order_refund_verified_ts[code] = _time.time()
                        try:
                            triggered, _, _ = self.sync_order_refund_status(code, order_obj=o_item)
                            if triggered:
                                live_refunded += 1
                                refunded += 1
                        except Exception as sync_exc:
                            logger.debug("Sequential reconcile sync error for %s: %s", code, sync_exc)

            done_ts = _time.time()
            self._last_global_reconcile_at = done_ts
            if self.firestore_repo is not None and hasattr(self.firestore_repo, "set_setting"):
                for setting_key in ("last_refund_scan_at", "last_refund_reconcile_at"):
                    try:
                        self.firestore_repo.set_setting(setting_key, str(done_ts))
                    except Exception:
                        pass

            logger.info(
                "Voided purchases & live refund reconciliation completed: checked=%d, live_checked=%d, refunded=%d (live=%d), skipped=%d, unmatched=%d",
                checked,
                live_checked,
                refunded,
                live_refunded,
                skipped,
                unmatched,
            )
            return {
                "checked": checked,
                "live_checked": live_checked,
                "live_refunded": live_refunded,
                "refunded": refunded,
                "skipped": skipped,
                "unmatched": unmatched,
                "status": "COMPLETED",
            }
        finally:
            self._reconcile_lock.release()

    def reconcile_misclassified_gpc_coupon_orders(self) -> Dict[str, int]:
        """
        Idempotent one-time historical reconciliation routine.
        Scans approved/credited non-refunded orders with recorded list_price and total_price,
        re-evaluates them with detect_order_category(), and corrects any misclassified
        GPC <-> Coupon orders and user wallet/ledger balances without deleting any records.
        """
        scanned = 0
        corrected = 0
        net_delta_paisa = 0
        repo = self.firestore_repo
        if repo is None or not hasattr(repo, "get_all_orders") or self.gpc_coupon_service is None:
            logger.info("[ORDER_RECONCILE] scanned=0 corrected=0 net_delta_paisa=0")
            return {"scanned": 0, "corrected": 0, "net_delta_paisa": 0}

        try:
            all_orders = list(repo.get_all_orders() or [])
        except Exception as exc:
            logger.warning("[ORDER_RECONCILE] Failed listing orders: %s", exc)
            return {"scanned": 0, "corrected": 0, "net_delta_paisa": 0}

        def _has_reconcile_ledger(uid_int: int, idem_key: str, entry_code: str) -> bool:
            try:
                if not getattr(repo, "use_mock", True) and getattr(repo, "client", None) is not None:
                    l_snap = repo.client.collection("ledger_transactions").document(entry_code).get()
                    if getattr(l_snap, "exists", False):
                        return True
                    q = repo.client.collection("ledger_transactions").where("idempotency_key", "==", idem_key).limit(1).stream()
                    for _ in q:
                        return True
            except Exception:
                pass
            try:
                mock_led = (getattr(repo, "_mock_data", None) or {}).get("ledger_transactions", {})
                if entry_code in mock_led:
                    return True
                for lv in mock_led.values():
                    if isinstance(lv, dict) and lv.get("idempotency_key") == idem_key:
                        return True
            except Exception:
                pass
            try:
                if hasattr(repo, "get_ledger_entries_for_user"):
                    for lv in (repo.get_ledger_entries_for_user(uid_int, limit=500) or []):
                        if isinstance(lv, dict) and (
                            lv.get("idempotency_key") == idem_key or lv.get("entry_code") == entry_code
                        ):
                            return True
            except Exception:
                pass
            if self.ledger_service is not None:
                for lv in getattr(self.ledger_service, "_runtime_entries", []):
                    if isinstance(lv, dict) and (
                        lv.get("idempotency_key") == idem_key or lv.get("entry_code") == entry_code
                    ):
                        return True
            return False

        for o in all_orders:
            if not isinstance(o, dict):
                continue
            sub_st = str(o.get("submission_status") or "").upper()
            fin_st = str(o.get("financial_status") or "").upper()
            if sub_st in ("REFUNDED", "VOIDED", "REJECTED") or fin_st in ("REFUNDED", "REVERSED", "VOIDED"):
                continue
            if o.get("is_refunded") or o.get("refunded_at"):
                continue
            if sub_st != "APPROVED" and fin_st != "CREDITED":
                continue

            order_code = str(o.get("order_code") or o.get("id") or "").strip()
            if not order_code:
                continue
            raw_uid = o.get("user_id") or o.get("telegram_id")
            try:
                uid = int(str(raw_uid).strip())
            except (ValueError, TypeError):
                continue

            scanned += 1
            idem_key = f"reconcile_cat_{order_code}"
            entry_code = f"TX-REC-{order_code}"
            existing_note = str(o.get("review_note") or "").strip()
            if "[RECONCILED_CATEGORY]" in existing_note or _has_reconcile_ledger(uid, idem_key, entry_code):
                continue

            v_data = o.get("verification_data") if isinstance(o.get("verification_data"), dict) else {}
            lp_raw = o.get("list_price") if o.get("list_price") is not None else (
                o.get("exact_list_price") if o.get("exact_list_price") is not None else v_data.get("list_price")
            )
            tp_raw = o.get("total_price") if o.get("total_price") is not None else v_data.get("total_price")
            if lp_raw is None or tp_raw is None:
                continue

            tax_raw = o.get("tax") if o.get("tax") is not None else (
                o.get("tax_amount") if o.get("tax_amount") is not None else (v_data.get("tax") or v_data.get("tax_amount"))
            )
            currency = str(o.get("currency") or o.get("currency_code") or v_data.get("currency") or v_data.get("currency_code") or "USD").strip().upper() or "USD"

            lp_dec = self.gpc_coupon_service.parse_price(lp_raw)
            tp_dec = self.gpc_coupon_service.parse_price(tp_raw)
            if lp_dec is None or tp_dec is None or lp_dec <= Decimal("0") or tp_dec < Decimal("0"):
                continue

            true_category, _ = self.gpc_coupon_service.detect_order_category(
                list_price=lp_dec,
                total_price=tp_dec,
                currency=currency,
                tax_amount=tax_raw,
                allow_any_currency=True,
            )
            if true_category not in ("GPC", "Coupon"):
                continue

            raw_cat = str(o.get("item_type") or o.get("category") or "").upper()
            stored_cat = "GPC" if "GPC" in raw_cat else ("Coupon" if "COUPON" in raw_cat else None)
            if stored_cat == true_category:
                continue

            category_rate = self.gpc_coupon_service.get_rate(true_category, currency)
            user_custom_paisa = self.get_custom_user_rate(uid, item_type=true_category)
            if user_custom_paisa is not None and user_custom_paisa > 0:
                category_rate = Decimal(str(user_custom_paisa)) / Decimal("100")

            if (
                hasattr(self.gpc_coupon_service, "pricing_service")
                and self.gpc_coupon_service.pricing_service
                and (user_custom_paisa is None or user_custom_paisa <= 0)
            ):
                reward_bdt, _, _ = self.gpc_coupon_service.pricing_service.calculate_reward_with_rules(
                    lp_dec, true_category, currency
                )
            else:
                reward_bdt = self.gpc_coupon_service.calculate_reward_bdt(
                    lp_dec, true_category, category_rate, currency=currency
                )
            true_reward_paisa = int((reward_bdt * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            if true_reward_paisa <= 0:
                continue

            stored_reward_paisa = None
            for _mk in ("reward_amount_minor", "reward_amount_paisa", "reward_minor", "reward_paisa", "payout_minor", "payout_paisa", "amount_minor", "amount_paisa"):
                if o.get(_mk) is not None and int(o.get(_mk) or 0) != 0:
                    stored_reward_paisa = int(o.get(_mk))
                    break
            if stored_reward_paisa is None:
                for _bk in ("reward_amount_bdt", "reward_bdt", "payout_bdt", "bdt_amount", "amount_bdt"):
                    if o.get(_bk) is not None and str(o.get(_bk)).strip() != "":
                        stored_reward_paisa = int((Decimal(str(o.get(_bk))) * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                        break
            if stored_reward_paisa is None:
                stored_reward_paisa = 0

            if stored_cat == true_category and stored_reward_paisa == true_reward_paisa:
                continue

            delta_paisa = true_reward_paisa - stored_reward_paisa
            true_bdt_dec = Decimal(true_reward_paisa) / Decimal("100")
            rec_note = (
                f"[RECONCILED_CATEGORY] Corrected {stored_cat or 'Unknown'} -> {true_category} "
                f"(List={lp_dec}, Total={tp_dec}, Reward={true_bdt_dec:.2f} BDT)"
            )
            new_note = f"{existing_note} | {rec_note}" if existing_note else rec_note

            if hasattr(repo, "update_order"):
                repo.update_order(
                    order_code,
                    item_type=true_category,
                    category=true_category,
                    reward_amount_minor=true_reward_paisa,
                    reward_paisa=true_reward_paisa,
                    reward_bdt=float(true_bdt_dec),
                    reward_amount_bdt=float(true_bdt_dec),
                    amount_bdt=float(true_bdt_dec),
                    review_note=new_note,
                )

            ledger_payload = {
                "entry_code": entry_code,
                "user_id": uid,
                "telegram_id": uid,
                "account_id": f"telegram:{uid}",
                "entry_type": "CATEGORY_RECONCILIATION",
                "amount_minor": delta_paisa,
                "related_order_id": o.get("id"),
                "order_code": order_code,
                "idempotency_key": idem_key,
                "created_by": "SYSTEM_RECONCILE",
                "reason": rec_note,
                "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            }
            if hasattr(repo, "append_ledger_entry"):
                repo.append_ledger_entry(ledger_payload)
            elif self.ledger_service is not None:
                self.ledger_service.append_entry(
                    user_id=uid,
                    entry_type="CATEGORY_RECONCILIATION",
                    amount_minor=delta_paisa,
                    created_by="SYSTEM_RECONCILE",
                    related_order_id=o.get("id"),
                    reason=rec_note,
                    idempotency_key=idem_key,
                )

            if delta_paisa != 0 and hasattr(repo, "update_balances"):
                bal = repo.get_user_balance(uid) if hasattr(repo, "get_user_balance") else (repo.get_balance(uid) if hasattr(repo, "get_balance") else {})
                bal = bal if isinstance(bal, dict) else {}
                cur_avail = int(bal.get("available_paisa") if bal.get("available_paisa") is not None else bal.get("balance_minor", 0))
                cur_lifetime = int(bal.get("lifetime_credited_paisa") or 0)
                new_avail = cur_avail + delta_paisa
                new_lifetime = max(0, cur_lifetime + delta_paisa)
                repo.update_balances(
                    uid,
                    available_paisa=new_avail,
                    balance_minor=new_avail,
                    lifetime_credited_paisa=new_lifetime,
                )

            corrected += 1
            net_delta_paisa += delta_paisa

        logger.info(
            "[ORDER_RECONCILE] scanned=%d corrected=%d net_delta_paisa=%d",
            scanned,
            corrected,
            net_delta_paisa,
        )
        return {
            "scanned": scanned,
            "corrected": corrected,
            "net_delta_paisa": net_delta_paisa,
        }

    def reconcile_historical_currency_conversions(self, force: bool = False) -> Dict[str, Any]:
        """
        One-time idempotent startup/migration reconciliation pass over historical verified/approved/refunded
        orders with recorded original currency & list_price:
        recomputes unit_amount = list_price / active_conversion_ratio from Currency & Pricing,
        updates differing orders & corresponding ledger entries, and reconciles affected user balances.
        """
        repo = self.firestore_repo
        if repo is None:
            return {"status": "SKIPPED_NO_REPO", "scanned": 0, "updated": 0}

        if not force and hasattr(repo, "get_setting"):
            try:
                if repo.get_setting("currency_conversion_reconciliation_v1_done"):
                    return {"status": "ALREADY_COMPLETED", "scanned": 0, "updated": 0}
            except Exception:
                pass

        from app.services.pricing_service import PricingService
        p_svc = PricingService(firestore_repo=repo, db=self.db, settings_service=self.settings_service)
        active_ratios = p_svc.get_active_currency_ratios()

        orders: List[Dict[str, Any]] = []
        if hasattr(repo, "get_all_orders"):
            try:
                orders = repo.get_all_orders() or []
            except Exception:
                orders = []

        scanned = 0
        updated = 0
        affected_uids: set = set()
        all_txs: List[Dict[str, Any]] = []
        if hasattr(repo, "list_all_ledger_transactions"):
            try:
                all_txs = repo.list_all_ledger_transactions() or []
            except Exception:
                all_txs = []

        for o in orders:
            if not isinstance(o, dict):
                continue
            st = str(o.get("submission_status") or o.get("status") or "").upper()
            fst = str(o.get("financial_status") or "").upper()
            if st == "REJECTED":
                continue
            is_ver_or_ref = (
                st in ("APPROVED", "PROCESSED", "COMPLETED", "VERIFIED", "CREDITED", "REFUNDED", "REVERSED", "VOIDED")
                or fst in ("CREDITED", "REVERSED", "REFUNDED", "VOIDED")
                or bool(o.get("is_refunded"))
            )
            if not is_ver_or_ref:
                continue

            curr = str(o.get("currency") or "").strip().upper()
            if not curr or curr not in active_ratios:
                continue
            raw_lp = o.get("exact_list_price") if o.get("exact_list_price") is not None else (
                o.get("list_price") if o.get("list_price") is not None else o.get("rounded_amount")
            )
            if raw_lp is None:
                continue
            try:
                lp_dec = Decimal(str(raw_lp).strip())
                if lp_dec <= Decimal("0"):
                    continue
            except Exception:
                continue

            scanned += 1
            active_ratio = active_ratios[curr]
            if active_ratio <= Decimal("0"):
                continue

            true_units_dec = (lp_dec / active_ratio).quantize(Decimal("0.0001"))
            true_units_clean = (
                int(true_units_dec)
                if true_units_dec == true_units_dec.to_integral_value()
                else float(true_units_dec.normalize())
            )

            itype_raw = str(o.get("item_type") or o.get("category") or "GPC").strip().upper()
            cat_norm = "Coupon" if ("COUPON" in itype_raw or "IN_APP" in itype_raw or "PLAY_POINT" in itype_raw) else "GPC"
            uid = o.get("telegram_id") or o.get("user_id")

            # Preserve order's effective rate at order time if recorded, else user's custom rate, else PricingService rate
            rate_dec = None
            for rk in ("applied_reward_rate", "category_rate"):
                rv = o.get(rk)
                if rv is not None:
                    try:
                        rd = Decimal(str(rv))
                        if rd > Decimal("0"):
                            rate_dec = rd
                            break
                    except Exception:
                        pass
            if rate_dec is None and uid is not None and hasattr(repo, "get_user"):
                try:
                    u_rec = repo.get_user(uid)
                    if isinstance(u_rec, dict) and u_rec.get("custom_rate_enabled"):
                        ck = "custom_coupon_rate_bdt" if cat_norm == "Coupon" else "custom_gpc_rate_bdt"
                        cv = u_rec.get(ck) or u_rec.get("custom_rate_bdt")
                        if cv is not None and Decimal(str(cv)) > Decimal("0"):
                            rate_dec = Decimal(str(cv))
                except Exception:
                    pass
            if rate_dec is None:
                rate_dec = p_svc.get_rate(cat_norm, curr)

            true_reward_bdt = (true_units_dec * rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            true_reward_minor = int((true_reward_bdt * Decimal("100")).to_integral_value())

            cur_ratio = o.get("applied_conversion_ratio")
            cur_minor = int(o.get("reward_amount_minor") or o.get("reward_minor") or o.get("reward_paisa") or 0)
            cur_units = o.get("unit_amount") if o.get("unit_amount") is not None else o.get("product_amount")

            ratio_differs = cur_ratio is None or abs(Decimal(str(cur_ratio)) - active_ratio) > Decimal("0.0001")
            minor_differs = cur_minor != true_reward_minor
            units_differs = cur_units is None or abs(Decimal(str(cur_units)) - true_units_dec) > Decimal("0.0001")

            if not (ratio_differs or minor_differs or units_differs):
                continue

            ocode = str(o.get("order_code") or o.get("id") or "").strip()
            noid = str(o.get("order_id_normalized") or o.get("order_id") or "").strip()
            patch_fields: Dict[str, Any] = {
                "applied_conversion_ratio": float(active_ratio),
                "unit_amount": true_units_clean,
                "product_amount": true_units_clean,
                "quantity": true_units_clean,
                "units": true_units_clean,
                "reward_amount_minor": true_reward_minor,
                "reward_amount_bdt": float(true_reward_bdt),
                "reward_bdt": float(true_reward_bdt),
            }
            if bool(o.get("is_refunded")) or st in ("REFUNDED", "REVERSED", "VOIDED") or fst in ("REVERSED", "REFUNDED", "VOIDED"):
                patch_fields["reversed_paisa"] = true_reward_minor

            if ocode and hasattr(repo, "update_order"):
                try:
                    repo.update_order(ocode, **patch_fields)
                except Exception:
                    pass
            elif ocode and getattr(repo, "client", None) is not None:
                try:
                    repo.client.collection("orders").document(ocode).set(patch_fields, merge=True)
                except Exception:
                    pass

            # Sync matching ORDER_CREDIT / REVERSAL ledger entries
            refs_match = {r.upper() for r in (ocode, noid) if r}
            for tx in all_txs:
                if not isinstance(tx, dict):
                    continue
                tx_ref = str(tx.get("related_order_id") or tx.get("reference_id") or "").strip().upper()
                if not tx_ref or tx_ref not in refs_match:
                    continue
                etype = str(tx.get("entry_type") or "").upper()
                if etype not in ("ORDER_CREDIT", "REVERSAL", "REFUND", "ORDER_REVERSAL"):
                    continue
                signed_minor = -true_reward_minor if etype in ("REVERSAL", "REFUND", "ORDER_REVERSAL") else true_reward_minor
                tx_patch = dict(tx)
                tx_patch["amount_minor"] = signed_minor
                if isinstance(tx_patch.get("lines"), list):
                    new_lines = []
                    for ln in tx_patch["lines"]:
                        if isinstance(ln, dict):
                            ln_c = dict(ln)
                            ln_c["amount_minor"] = true_reward_minor
                            new_lines.append(ln_c)
                    tx_patch["lines"] = new_lines
                tx_id = tx.get("entry_code") or tx.get("id")
                if tx_id and getattr(repo, "client", None) is not None:
                    try:
                        repo.client.collection("ledger_transactions").document(str(tx_id)).set(tx_patch, merge=True)
                    except Exception:
                        pass

            if uid is not None:
                affected_uids.add(uid)
            updated += 1

        if affected_uids and self.ledger_service is not None and hasattr(self.ledger_service, "reconcile_user_balance"):
            if hasattr(repo, "invalidate_orders_cache"):
                repo.invalidate_orders_cache()
            for a_uid in affected_uids:
                try:
                    self.ledger_service.reconcile_user_balance(a_uid)
                except Exception:
                    pass

        if hasattr(repo, "set_setting"):
            try:
                repo.set_setting("currency_conversion_reconciliation_v1_done", True)
            except Exception:
                pass

        logger.info(
            "[CURRENCY_RECONCILE] scanned=%d updated=%d affected_users=%d",
            scanned,
            updated,
            len(affected_uids),
        )
        return {
            "status": "COMPLETED",
            "scanned": scanned,
            "updated": updated,
            "affected_users": len(affected_uids),
        }


