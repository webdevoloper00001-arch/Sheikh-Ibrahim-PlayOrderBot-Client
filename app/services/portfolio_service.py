"""
PlayOrderBot Client — Authoritative Admin Portfolio Analytics Service.

Computes exact portfolio aggregations without mutating or deleting any records:
1. GPC & Coupon counts and USD listed price volumes in exact integer USD cents (`1 USD = 100 cents`),
   separating active/verified USD listed volume from refunded/reversed USD listed volume.
2. Paid/disbursed BDT (`PAID` / completed payouts), pending payout obligations, user wallet balances,
   unrecovered negative balances, and net balance standing in exact integer paisa (`1 BDT = 100 paisa`).
3. Per-payment-method disbursed BDT, pending BDT, transaction counts, and volume share across
   `bKash`, `Nagad`, `Rocket`, `Upay`, `CellFin`, `Bank`, `Binance`, and any custom rails.
4. Time-series breakdown supporting `today`, `7d` (`last_7_days`), `this_month`, `monthly`
   (`month_by_month`), and `custom` (`start_date` to `end_date`) in `Asia/Dhaka` (BST, UTC+06:00),
   returning both `daily_rows` and `monthly_rows` for tables, visual bars, and CSV export.

Strictly read-only: never mutates, deletes, or drops any database records or tables.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import io
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.services.reporting_service import get_bd_time_str, parse_iso_or_sql_dt

logger = logging.getLogger("PlayOrderBot.Services.Portfolio")

try:
    BD_TZ = ZoneInfo("Asia/Dhaka")
except Exception:
    BD_TZ = timezone(timedelta(hours=6), name="BST")

CANONICAL_METHODS: List[Tuple[str, str]] = [
    ("bkash", "bKash"),
    ("nagad", "Nagad"),
    ("rocket", "Rocket"),
    ("upay", "Upay"),
    ("cellfin", "CellFin"),
    ("bank", "Bank"),
    ("binance", "Binance"),
]

PAID_WITHDRAWAL_STATUSES = {"PAID", "COMPLETED", "DISBURSED", "SETTLED"}
PENDING_WITHDRAWAL_STATUSES = {
    "REQUESTED",
    "PENDING",
    "PENDING_REVIEW",
    "IN_REVIEW",
    "UNDER_REVIEW",
    "APPROVED",
    "PROCESSING",
}
APPROVED_ORDER_STATUSES = {"VERIFIED", "COMPLETED", "APPROVED"}

USD_LISTED_PRICE_FIELDS: Tuple[str, ...] = (
    "listed_price_usd",
    "list_price",
    "exact_list_price",
    "usd_price",
    "price_usd",
    "product_price_usd",
    "rounded_amount",
    "order_value_usd",
    "amount_usd",
    "total_price",
)

USD_REFUNDED_PRICE_FIELDS: Tuple[str, ...] = (
    "reversed_usd",
    "refunded_usd",
    "listed_price_usd",
    "list_price",
    "exact_list_price",
    "usd_price",
    "price_usd",
    "product_price_usd",
    "rounded_amount",
    "order_value_usd",
    "amount_usd",
    "total_price",
)


def _cents_to_usd_str(cents: int) -> str:
    return f"{Decimal(int(cents)) / Decimal(100):.2f}"


def _cents_to_usd_float(cents: int) -> float:
    return round(int(cents) / 100.0, 2)


def _paisa_to_bdt_str(paisa: int) -> str:
    return f"{Decimal(int(paisa)) / Decimal(100):.2f}"


def _paisa_to_bdt_float(paisa: int) -> float:
    return round(int(paisa) / 100.0, 2)


def _parse_usd_to_cents(raw_val: Any) -> Optional[int]:
    """Parses a numeric or string USD value (e.g. 4.99, '$4.99', '10 USD') into integer cents."""
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float, Decimal)):
        try:
            dec = Decimal(str(raw_val))
            if not dec.is_finite() or dec < 0:
                return None
            return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        except (InvalidOperation, ValueError, TypeError):
            return None
    s = str(raw_val).strip()
    if not s:
        return None
    # Strip currency symbols/codes like '$', 'USD', commas
    cleaned = re.sub(r"(?i)usd|\$|,", "", s).strip()
    if not cleaned:
        return None
    try:
        dec = Decimal(cleaned)
        if not dec.is_finite() or dec < 0:
            return None
        return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        return None


def extract_order_listed_usd_cents(
    ord_dict: Dict[str, Any],
    pricing_catalog: Optional[Dict[str, int]] = None,
) -> int:
    """
    Extracts an order's USD listed price in integer cents (`1 USD = 100 cents`).
    Priority:
    1. Explicit integer cents fields (`listed_price_cents`, `list_price_cents`, `usd_cents`).
    2. Order USD listed price fields (`listed_price_usd`, `list_price`, `exact_list_price`,
       `usd_price`, `price_usd`, `product_price_usd`, `rounded_amount`, `order_value_usd`,
       `amount_usd`, `total_price`).
    3. Optional pricing catalog lookup by `product_id` / `sku`.
    4. Safe fallback `0` if missing, invalid, or zero (never crashes).
    """
    if not isinstance(ord_dict, dict):
        return 0

    for ck in ("listed_price_cents", "list_price_cents", "usd_cents"):
        cv = ord_dict.get(ck)
        if cv is not None and not isinstance(cv, bool):
            try:
                ci = int(cv)
                if ci > 0:
                    return ci
            except (ValueError, TypeError):
                pass

    saw_explicit_zero = False
    for k in USD_LISTED_PRICE_FIELDS:
        if k in ord_dict and ord_dict.get(k) is not None:
            parsed = _parse_usd_to_cents(ord_dict.get(k))
            if parsed is not None:
                if parsed > 0:
                    return parsed
                saw_explicit_zero = True

    # Check nested sanitized_details / calculation_metadata if present
    for nested_key in ("sanitized_details", "calculation_metadata"):
        details = ord_dict.get(nested_key)
        if isinstance(details, dict):
            for k in ("listed_price_usd", "list_price", "total_price"):
                parsed = _parse_usd_to_cents(details.get(k))
                if parsed is not None and parsed > 0:
                    return parsed

    # Optional pricing catalog fallback by product_id / sku
    if pricing_catalog and not saw_explicit_zero:
        prod_id = str(ord_dict.get("product_id") or ord_dict.get("sku") or "").strip().lower()
        if prod_id and prod_id in pricing_catalog:
            return max(0, int(pricing_catalog[prod_id]))

    return 0


def extract_order_refund_usd_cents(
    ord_dict: Dict[str, Any],
    pricing_catalog: Optional[Dict[str, int]] = None,
) -> int:
    """Extracts refunded/reversed USD listed value in integer cents."""
    if not isinstance(ord_dict, dict):
        return 0
    for ck in ("reversed_usd_cents", "refunded_usd_cents"):
        cv = ord_dict.get(ck)
        if cv is not None and not isinstance(cv, bool):
            try:
                ci = int(cv)
                if ci > 0:
                    return ci
            except (ValueError, TypeError):
                pass
    for k in USD_REFUNDED_PRICE_FIELDS:
        if k in ord_dict and ord_dict.get(k) is not None:
            parsed = _parse_usd_to_cents(ord_dict.get(k))
            if parsed is not None and parsed > 0:
                return parsed
    return extract_order_listed_usd_cents(ord_dict, pricing_catalog=pricing_catalog)


def normalize_payment_method(raw_method: Any) -> Tuple[str, str]:
    """Maps any payment method string/ID to `(canonical_key, display_label)`."""
    raw = str(raw_method or "").strip()
    low = raw.lower()
    if not raw or low in ("unknown", "n/a", "none"):
        return ("other", "Other")
    if "bkash" in low:
        return ("bkash", "bKash")
    if "nagad" in low:
        return ("nagad", "Nagad")
    if "rocket" in low:
        return ("rocket", "Rocket")
    if "upay" in low:
        return ("upay", "Upay")
    if "cellfin" in low or "ibbl" in low:
        return ("cellfin", "CellFin")
    if "binance" in low or "usdt" in low:
        return ("binance", "Binance")
    if "bank" in low:
        return ("bank", "Bank")
    return (low, raw)


def extract_withdrawal_paisa(w_dict: Dict[str, Any]) -> int:
    """Extracts withdrawal amount in integer paisa (`1 BDT = 100 paisa`)."""
    for k in ("amount_paisa", "amount_minor", "payout_amount_paisa", "payout_amount_minor"):
        v = w_dict.get(k)
        if v is not None:
            try:
                iv = int(v)
                if iv > 0:
                    return iv
            except (ValueError, TypeError):
                pass
    for k in ("amount_bdt", "payout_amount_bdt", "amount", "payout_amount"):
        v = w_dict.get(k)
        if v is not None:
            try:
                dec = Decimal(str(v).strip())
                iv = int((dec * Decimal("100")).to_integral_value())
                if iv > 0:
                    return iv
            except (InvalidOperation, ValueError, TypeError):
                pass
    return 0


def is_order_refunded(ord_dict: Dict[str, Any]) -> bool:
    if ord_dict.get("is_refunded") is True:
        return True
    sub = str(ord_dict.get("submission_status") or ord_dict.get("status") or "").upper()
    fin = str(ord_dict.get("financial_status") or "").upper()
    if sub in ("REFUNDED", "REVERSED") or fin in ("REVERSED", "REFUNDED"):
        return True
    try:
        if int(ord_dict.get("reversed_paisa") or 0) > 0:
            return True
    except (ValueError, TypeError):
        pass
    return False


def is_order_approved_active(ord_dict: Dict[str, Any]) -> bool:
    if is_order_refunded(ord_dict):
        return False
    sub = str(ord_dict.get("submission_status") or ord_dict.get("status") or "").upper()
    fin = str(ord_dict.get("financial_status") or "").upper()
    return sub in APPROVED_ORDER_STATUSES or fin == "CREDITED"


def classify_item_type(ord_dict: Dict[str, Any]) -> str:
    raw = str(ord_dict.get("item_type") or ord_dict.get("category") or "GPC").strip().upper()
    if "COUPON" in raw:
        return "COUPON"
    return "GPC"


class PortfolioService:
    """Read-only analytical service powering the Admin Portfolio module."""

    def __init__(self, firestore_repo: Optional[Any] = None) -> None:
        self.repo = firestore_repo

    def _fetch_orders(self) -> List[Dict[str, Any]]:
        if self.repo is None:
            return []
        if hasattr(self.repo, "list_all_orders") and callable(self.repo.list_all_orders):
            return list(self.repo.list_all_orders() or [])
        if hasattr(self.repo, "get_all_orders") and callable(self.repo.get_all_orders):
            return list(self.repo.get_all_orders() or [])
        if hasattr(self.repo, "client") and self.repo.client is not None and not getattr(self.repo, "use_mock", False):
            col = self.repo.get_collection_name("orders") if hasattr(self.repo, "get_collection_name") else "orders"
            out = []
            try:
                for doc in self.repo.client.collection(col).stream():
                    rec = doc.to_dict() or {}
                    rec.setdefault("id", doc.id)
                    rec.setdefault("order_code", doc.id)
                    out.append(rec)
            except Exception as exc:
                logger.warning("PortfolioService _fetch_orders error: %s", exc)
            return out
        mock_data = getattr(self.repo, "_mock_data", None)
        if isinstance(mock_data, dict):
            return [dict(v) for v in (mock_data.get("orders") or {}).values() if isinstance(v, dict)]
        return []

    def _fetch_withdrawals(self) -> List[Dict[str, Any]]:
        if self.repo is None:
            return []
        if hasattr(self.repo, "list_all_withdrawals") and callable(self.repo.list_all_withdrawals):
            return list(self.repo.list_all_withdrawals() or [])
        if hasattr(self.repo, "get_all_withdrawals") and callable(self.repo.get_all_withdrawals):
            return list(self.repo.get_all_withdrawals() or [])
        if hasattr(self.repo, "client") and self.repo.client is not None and not getattr(self.repo, "use_mock", False):
            col = self.repo.get_collection_name("withdrawals") if hasattr(self.repo, "get_collection_name") else "withdrawals"
            out = []
            try:
                for doc in self.repo.client.collection(col).stream():
                    rec = doc.to_dict() or {}
                    rec.setdefault("id", doc.id)
                    rec.setdefault("payout_code", doc.id)
                    out.append(rec)
            except Exception as exc:
                logger.warning("PortfolioService _fetch_withdrawals error: %s", exc)
            return out
        mock_data = getattr(self.repo, "_mock_data", None)
        if isinstance(mock_data, dict):
            return [dict(v) for v in (mock_data.get("withdrawals") or {}).values() if isinstance(v, dict)]
        return []

    def _fetch_balances(self) -> List[Dict[str, Any]]:
        if self.repo is None:
            return []
        if hasattr(self.repo, "client") and self.repo.client is not None and not getattr(self.repo, "use_mock", False):
            col = self.repo.get_collection_name("balances") if hasattr(self.repo, "get_collection_name") else "balances"
            out = []
            try:
                for doc in self.repo.client.collection(col).stream():
                    rec = doc.to_dict() or {}
                    rec.setdefault("id", doc.id)
                    out.append(rec)
                return out
            except Exception as exc:
                logger.warning("PortfolioService _fetch_balances error: %s", exc)
        mock_data = getattr(self.repo, "_mock_data", None)
        if isinstance(mock_data, dict):
            return [dict(v) for v in (mock_data.get("balances") or {}).values() if isinstance(v, dict)]
        return []

    def _fetch_pricing_catalog(self) -> Dict[str, int]:
        """Optional SKU/product_id -> listed USD cents fallback map if catalog entries exist."""
        catalog: Dict[str, int] = {}
        if self.repo is None:
            return catalog
        mock_data = getattr(self.repo, "_mock_data", None)
        if isinstance(mock_data, dict):
            raw_cat = mock_data.get("pricing_catalog") or mock_data.get("products") or {}
            if isinstance(raw_cat, dict):
                for k, v in raw_cat.items():
                    if isinstance(v, dict):
                        cents = _parse_usd_to_cents(
                            v.get("listed_price_usd") or v.get("list_price") or v.get("usd_price") or v.get("price_usd")
                        )
                        if cents and cents > 0:
                            catalog[str(k).strip().lower()] = cents
        return catalog

    @staticmethod
    def resolve_period_bounds(
        period: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        now_utc: Optional[datetime] = None,
    ) -> Tuple[str, str, Optional[datetime], Optional[datetime]]:
        """
        Resolves `(normalized_period_key, human_label, start_dt_bd, end_dt_bd)`.
        Supports `today`, `7d` (`last_7_days`), `this_month`, `monthly` (`month_by_month`),
        `custom`, and `all`.
        """
        base_now = (now_utc or datetime.now(timezone.utc)).astimezone(BD_TZ)
        today_start = base_now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = base_now.replace(hour=23, minute=59, second=59, microsecond=999999)

        p = str(period or "this_month").strip().lower()
        if p in ("today",):
            return (
                "today",
                f"Today ({today_start.strftime('%Y-%m-%d')}, Orders from 1:00 PM BST)",
                today_start,
                today_end,
            )
        if p in ("7d", "last_7_days", "7days", "week"):
            s = today_start - timedelta(days=6)
            return ("7d", f"Last 7 Days ({s.strftime('%Y-%m-%d')} to {today_start.strftime('%Y-%m-%d')})", s, today_end)
        if p in ("this_month", "month", "current_month"):
            s = today_start.replace(day=1)
            return ("this_month", f"This Month ({s.strftime('%B %Y')})", s, today_end)
        if p in ("monthly", "month_by_month", "12m", "yearly"):
            year = today_start.year
            month = today_start.month - 11
            while month <= 0:
                month += 12
                year -= 1
            s = today_start.replace(year=year, month=month, day=1)
            return ("monthly", f"Month-by-Month ({s.strftime('%b %Y')} – {today_start.strftime('%b %Y')})", s, today_end)
        if p in ("all", "all_time", "lifetime"):
            return ("all", "All Time", None, None)

        s_dt: Optional[datetime] = None
        e_dt: Optional[datetime] = None
        if start_date:
            try:
                s_dt = datetime.strptime(str(start_date).strip()[:10], "%Y-%m-%d").replace(
                    hour=0, minute=0, second=0, microsecond=0, tzinfo=BD_TZ
                )
            except Exception:
                s_dt = None
        if end_date:
            try:
                e_dt = datetime.strptime(str(end_date).strip()[:10], "%Y-%m-%d").replace(
                    hour=23, minute=59, second=59, microsecond=999999, tzinfo=BD_TZ
                )
            except Exception:
                e_dt = None

        if s_dt and e_dt and s_dt > e_dt:
            s_dt, e_dt = (
                e_dt.replace(hour=0, minute=0, second=0, microsecond=0),
                s_dt.replace(hour=23, minute=59, second=59, microsecond=999999),
            )

        if s_dt or e_dt:
            s_lbl = s_dt.strftime("%Y-%m-%d") if s_dt else "Beginning"
            e_lbl = e_dt.strftime("%Y-%m-%d") if e_dt else today_start.strftime("%Y-%m-%d")
            return ("custom", f"Custom Range ({s_lbl} to {e_lbl})", s_dt, e_dt or today_end)

        s = today_start.replace(day=1)
        return ("this_month", f"This Month ({s.strftime('%B %Y')})", s, today_end)

    @staticmethod
    def _order_bd_dt(ord_dict: Dict[str, Any]) -> Optional[datetime]:
        """
        Resolves the authoritative purchase/order timestamp in Asia/Dhaka (`UTC+06:00`),
        preferring Google Play `purchase_date` / `purchase_time_millis` / `purchased_at`
        before falling back to `created_at` / `submitted_at` / `verified_at` / `timestamp`.
        """
        raw = (
            ord_dict.get("purchase_date")
            or ord_dict.get("purchase_time_millis")
            or ord_dict.get("purchased_at")
            or ord_dict.get("created_at")
            or ord_dict.get("submitted_at")
            or ord_dict.get("verified_at")
            or ord_dict.get("timestamp")
        )
        dt = parse_iso_or_sql_dt(raw)
        return dt.astimezone(BD_TZ) if dt else None

    @staticmethod
    def _is_before_today_1300_cutoff(ord_dict: Dict[str, Any], dt_bd: Optional[datetime], today_cutoff_1300_bd: datetime) -> bool:
        """
        Enforces today's 13:00:00 (1:00 PM Asia/Dhaka) cutoff for today's purchases/orders:
        - Excludes any purchase/order occurring on today's BD date strictly before 13:00:00 BST.
        - Counts purchases/orders occurring at or after 13:00:00 BST today (and historical days).
        """
        today_date = today_cutoff_1300_bd.date()
        if dt_bd is not None and dt_bd.date() == today_date and dt_bd < today_cutoff_1300_bd:
            return True
        # Also verify explicit purchase_date if separate from fallback timestamp
        raw_p = ord_dict.get("purchase_date") or ord_dict.get("purchase_time_millis") or ord_dict.get("purchased_at")
        if raw_p is not None:
            p_utc = parse_iso_or_sql_dt(raw_p)
            if p_utc is not None:
                p_bd = p_utc.astimezone(BD_TZ)
                if p_bd.date() == today_date and p_bd < today_cutoff_1300_bd:
                    return True
        return False

    @staticmethod
    def _withdrawal_bd_dt(w_dict: Dict[str, Any]) -> Optional[datetime]:
        st = str(w_dict.get("status") or "").upper()
        if st in PAID_WITHDRAWAL_STATUSES:
            raw = (
                w_dict.get("paid_at")
                or w_dict.get("completed_at")
                or w_dict.get("reviewed_at")
                or w_dict.get("created_at")
                or w_dict.get("requested_at")
                or w_dict.get("timestamp")
            )
        else:
            raw = (
                w_dict.get("created_at")
                or w_dict.get("requested_at")
                or w_dict.get("timestamp")
            )
        dt = parse_iso_or_sql_dt(raw)
        return dt.astimezone(BD_TZ) if dt else None

    @staticmethod
    def _empty_bucket(key: str, label: str) -> Dict[str, Any]:
        return {
            "key": key,
            "date": key,
            "label": label,
            "gpc_count": 0,
            "gpc_usd_cents": 0,
            "coupon_count": 0,
            "coupon_usd_cents": 0,
            "refunded_count": 0,
            "refunded_usd_cents": 0,
            "net_items_count": 0,
            "net_usd_cents": 0,
            "paid_count": 0,
            "paid_paisa": 0,
            "pending_count": 0,
            "pending_paisa": 0,
        }

    @staticmethod
    def _finalize_bucket(b: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(b)
        out["gpc_usd"] = _cents_to_usd_str(out["gpc_usd_cents"])
        out["gpc_usd_num"] = _cents_to_usd_float(out["gpc_usd_cents"])
        out["coupon_usd"] = _cents_to_usd_str(out["coupon_usd_cents"])
        out["coupon_usd_num"] = _cents_to_usd_float(out["coupon_usd_cents"])
        out["refunded_usd"] = _cents_to_usd_str(out["refunded_usd_cents"])
        out["refunded_usd_num"] = _cents_to_usd_float(out["refunded_usd_cents"])
        out["net_usd"] = _cents_to_usd_str(out["net_usd_cents"])
        out["net_usd_num"] = _cents_to_usd_float(out["net_usd_cents"])
        out["paid_bdt"] = _paisa_to_bdt_str(out["paid_paisa"])
        out["paid_bdt_num"] = _paisa_to_bdt_float(out["paid_paisa"])
        out["pending_bdt"] = _paisa_to_bdt_str(out["pending_paisa"])
        out["pending_bdt_num"] = _paisa_to_bdt_float(out["pending_paisa"])
        return out

    def get_portfolio(
        self,
        period: Optional[str] = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Computes the complete Admin Portfolio payload (GPC/Coupon in USD listed price; payouts/wallets in BDT)."""
        norm_period, period_label, s_dt, e_dt = self.resolve_period_bounds(
            period=period,
            start_date=start_date,
            end_date=end_date,
            now_utc=now_utc,
        )

        all_orders = self._fetch_orders()
        all_withdrawals = self._fetch_withdrawals()
        all_balances = self._fetch_balances()
        pricing_catalog = self._fetch_pricing_catalog()

        # Live platform balance & pending payout standing (exact integer paisa, 1 BDT = 100 paisa)
        avail_user_balance_paisa = 0
        outstanding_recovery_paisa = 0
        for b in all_balances:
            raw_avail = b.get("available_paisa") if b.get("available_paisa") is not None else b.get("balance_paisa", 0)
            raw_rec = (
                b.get("outstanding_recovery_paisa")
                if b.get("outstanding_recovery_paisa") is not None
                else b.get("unrecovered_negative_balance_paisa", 0)
            )
            try:
                avail_user_balance_paisa += max(0, int(raw_avail or 0))
            except (ValueError, TypeError):
                pass
            try:
                outstanding_recovery_paisa += max(0, int(raw_rec or 0))
            except (ValueError, TypeError):
                pass

        live_pending_payout_paisa = 0
        live_pending_payout_count = 0
        lifetime_paid_paisa = 0
        lifetime_paid_count = 0
        for w in all_withdrawals:
            st = str(w.get("status") or "").upper()
            amt = extract_withdrawal_paisa(w)
            if st in PAID_WITHDRAWAL_STATUSES:
                lifetime_paid_paisa += amt
                lifetime_paid_count += 1
            elif st in PENDING_WITHDRAWAL_STATUSES:
                live_pending_payout_paisa += amt
                live_pending_payout_count += 1

        # Pre-seed daily & monthly buckets
        daily_buckets: Dict[str, Dict[str, Any]] = {}
        monthly_buckets: Dict[str, Dict[str, Any]] = {}

        if s_dt and e_dt:
            span_days = (e_dt.date() - s_dt.date()).days
            if 0 <= span_days <= 92:
                cur_d = s_dt.date()
                while cur_d <= e_dt.date():
                    d_key = cur_d.strftime("%Y-%m-%d")
                    daily_buckets[d_key] = self._empty_bucket(d_key, cur_d.strftime("%b %d, %Y"))
                    cur_d += timedelta(days=1)

            cur_y, cur_m = s_dt.year, s_dt.month
            end_y, end_m = e_dt.year, e_dt.month
            while (cur_y, cur_m) <= (end_y, end_m):
                m_dt = datetime(cur_y, cur_m, 1, tzinfo=BD_TZ)
                m_key = m_dt.strftime("%Y-%m")
                monthly_buckets[m_key] = self._empty_bucket(m_key, m_dt.strftime("%B %Y"))
                cur_m += 1
                if cur_m > 12:
                    cur_m = 1
                    cur_y += 1

        base_now = (now_utc or datetime.now(timezone.utc)).astimezone(BD_TZ)
        today_cutoff_1300_bd = base_now.replace(hour=13, minute=0, second=0, microsecond=0)
        if not monthly_buckets:
            y_iter = base_now.year
            m_iter = base_now.month - 11
            while m_iter <= 0:
                m_iter += 12
                y_iter -= 1
            for _ in range(12):
                m_dt = datetime(y_iter, m_iter, 1, tzinfo=BD_TZ)
                m_key = m_dt.strftime("%Y-%m")
                monthly_buckets.setdefault(m_key, self._empty_bucket(m_key, m_dt.strftime("%B %Y")))
                m_iter += 1
                if m_iter > 12:
                    m_iter = 1
                    y_iter += 1

        # Period USD listed price accumulators (integer cents, 1 USD = 100 cents)
        gpc_count = 0
        gpc_usd_cents = 0
        gpc_refunded_count = 0
        gpc_refunded_usd_cents = 0

        coupon_count = 0
        coupon_usd_cents = 0
        coupon_refunded_count = 0
        coupon_refunded_usd_cents = 0

        pending_orders_count = 0
        rejected_orders_count = 0

        for o in all_orders:
            dt_bd = self._order_bd_dt(o)
            if (s_dt or e_dt) and dt_bd is None:
                continue

            # Enforce today's 13:00:00 (1:00 PM Asia/Dhaka) cutoff for today's purchases/orders
            if self._is_before_today_1300_cutoff(o, dt_bd, today_cutoff_1300_bd):
                continue

            in_period = True
            if s_dt and dt_bd and dt_bd < s_dt:
                in_period = False
            if e_dt and dt_bd and dt_bd > e_dt:
                in_period = False

            itype = classify_item_type(o)
            refunded = is_order_refunded(o)
            approved_active = is_order_approved_active(o)
            sub_st = str(o.get("submission_status") or o.get("status") or "").upper()

            if dt_bd:
                m_key = dt_bd.strftime("%Y-%m")
                if norm_period in ("monthly", "all") or in_period:
                    mb = monthly_buckets.setdefault(m_key, self._empty_bucket(m_key, dt_bd.strftime("%B %Y")))
                    if refunded:
                        r_cents = extract_order_refund_usd_cents(o, pricing_catalog=pricing_catalog)
                        mb["refunded_count"] += 1
                        mb["refunded_usd_cents"] += r_cents
                    elif approved_active:
                        lp_cents = extract_order_listed_usd_cents(o, pricing_catalog=pricing_catalog)
                        if itype == "COUPON":
                            mb["coupon_count"] += 1
                            mb["coupon_usd_cents"] += lp_cents
                        else:
                            mb["gpc_count"] += 1
                            mb["gpc_usd_cents"] += lp_cents
                        mb["net_items_count"] += 1
                        mb["net_usd_cents"] += lp_cents

            if not in_period:
                continue

            if dt_bd:
                d_key = dt_bd.strftime("%Y-%m-%d")
                db = daily_buckets.setdefault(d_key, self._empty_bucket(d_key, dt_bd.strftime("%b %d, %Y")))
            else:
                db = None

            if refunded:
                ref_cents = extract_order_refund_usd_cents(o, pricing_catalog=pricing_catalog)
                if itype == "COUPON":
                    coupon_refunded_count += 1
                    coupon_refunded_usd_cents += ref_cents
                else:
                    gpc_refunded_count += 1
                    gpc_refunded_usd_cents += ref_cents
                if db is not None:
                    db["refunded_count"] += 1
                    db["refunded_usd_cents"] += ref_cents
            elif approved_active:
                lp_cents = extract_order_listed_usd_cents(o, pricing_catalog=pricing_catalog)
                if itype == "COUPON":
                    coupon_count += 1
                    coupon_usd_cents += lp_cents
                    if db is not None:
                        db["coupon_count"] += 1
                        db["coupon_usd_cents"] += lp_cents
                else:
                    gpc_count += 1
                    gpc_usd_cents += lp_cents
                    if db is not None:
                        db["gpc_count"] += 1
                        db["gpc_usd_cents"] += lp_cents
                if db is not None:
                    db["net_items_count"] += 1
                    db["net_usd_cents"] += lp_cents
            elif sub_st in ("REJECTED", "ORDER_EXPIRED", "NOT_ELIGIBLE", "CANCELLED", "INVALID"):
                rejected_orders_count += 1
            else:
                pending_orders_count += 1

        # Method breakdown accumulators (exact BDT paisa)
        method_map: Dict[str, Dict[str, Any]] = {}
        for m_key, m_label in CANONICAL_METHODS:
            method_map[m_key] = {
                "key": m_key,
                "method": m_label,
                "paid_count": 0,
                "paid_paisa": 0,
                "pending_count": 0,
                "pending_paisa": 0,
                "total_count": 0,
                "total_paisa": 0,
            }

        period_paid_paisa = 0
        period_paid_count = 0
        period_pending_paisa = 0
        period_pending_count = 0

        for w in all_withdrawals:
            st = str(w.get("status") or "").upper()
            if st not in PAID_WITHDRAWAL_STATUSES and st not in PENDING_WITHDRAWAL_STATUSES:
                continue

            dt_bd = self._withdrawal_bd_dt(w)
            if (s_dt or e_dt) and dt_bd is None:
                continue

            in_period = True
            if s_dt and dt_bd and dt_bd < s_dt:
                in_period = False
            if e_dt and dt_bd and dt_bd > e_dt:
                in_period = False

            amt = extract_withdrawal_paisa(w)
            is_paid = st in PAID_WITHDRAWAL_STATUSES

            if dt_bd:
                m_key = dt_bd.strftime("%Y-%m")
                if norm_period in ("monthly", "all") or in_period:
                    mb = monthly_buckets.setdefault(m_key, self._empty_bucket(m_key, dt_bd.strftime("%B %Y")))
                    if is_paid:
                        mb["paid_count"] += 1
                        mb["paid_paisa"] += amt
                    else:
                        mb["pending_count"] += 1
                        mb["pending_paisa"] += amt

            if not in_period:
                continue

            if dt_bd:
                d_key = dt_bd.strftime("%Y-%m-%d")
                db = daily_buckets.setdefault(d_key, self._empty_bucket(d_key, dt_bd.strftime("%b %d, %Y")))
                if is_paid:
                    db["paid_count"] += 1
                    db["paid_paisa"] += amt
                else:
                    db["pending_count"] += 1
                    db["pending_paisa"] += amt

            m_canon_key, m_label = normalize_payment_method(w.get("payment_method") or w.get("method"))
            m_entry = method_map.setdefault(
                m_canon_key,
                {
                    "key": m_canon_key,
                    "method": m_label,
                    "paid_count": 0,
                    "paid_paisa": 0,
                    "pending_count": 0,
                    "pending_paisa": 0,
                    "total_count": 0,
                    "total_paisa": 0,
                },
            )
            if is_paid:
                period_paid_paisa += amt
                period_paid_count += 1
                m_entry["paid_count"] += 1
                m_entry["paid_paisa"] += amt
            else:
                period_pending_paisa += amt
                period_pending_count += 1
                m_entry["pending_count"] += 1
                m_entry["pending_paisa"] += amt
            m_entry["total_count"] += 1
            m_entry["total_paisa"] += amt

        # Combined USD listed totals
        total_items_count = gpc_count + coupon_count
        total_refunded_count = gpc_refunded_count + coupon_refunded_count
        total_gross_items_count = total_items_count + total_refunded_count

        total_usd_cents = gpc_usd_cents + coupon_usd_cents
        total_refunded_usd_cents = gpc_refunded_usd_cents + coupon_refunded_usd_cents
        total_gross_usd_cents = total_usd_cents + total_refunded_usd_cents

        # BDT obligations & standing
        total_obligations_paisa = avail_user_balance_paisa + live_pending_payout_paisa
        net_standing_paisa = total_obligations_paisa - outstanding_recovery_paisa

        methods_list: List[Dict[str, Any]] = []
        by_method: Dict[str, Dict[str, Any]] = {}
        for m_key, m_entry in method_map.items():
            share_pct = round((m_entry["paid_paisa"] / period_paid_paisa) * 100.0, 2) if period_paid_paisa > 0 else 0.0
            formatted = {
                **m_entry,
                "paid_bdt": _paisa_to_bdt_str(m_entry["paid_paisa"]),
                "paid_bdt_num": _paisa_to_bdt_float(m_entry["paid_paisa"]),
                "pending_bdt": _paisa_to_bdt_str(m_entry["pending_paisa"]),
                "pending_bdt_num": _paisa_to_bdt_float(m_entry["pending_paisa"]),
                "total_bdt": _paisa_to_bdt_str(m_entry["total_paisa"]),
                "total_bdt_num": _paisa_to_bdt_float(m_entry["total_paisa"]),
                "share_pct": share_pct,
            }
            methods_list.append(formatted)
            by_method[m_key] = formatted

        daily_rows = [self._finalize_bucket(daily_buckets[k]) for k in sorted(daily_buckets.keys())]
        monthly_rows = [self._finalize_bucket(monthly_buckets[k]) for k in sorted(monthly_buckets.keys())]

        return {
            "ok": True,
            "success": True,
            "period": norm_period,
            "period_label": period_label,
            "start_date": s_dt.strftime("%Y-%m-%d") if s_dt else None,
            "end_date": e_dt.strftime("%Y-%m-%d") if e_dt else None,
            "today_order_cutoff_bst": today_cutoff_1300_bd.strftime("%Y-%m-%d %H:%M:%S"),
            "timezone": "Asia/Dhaka",
            "generated_at": get_bd_time_str(),
            "summary": {
                # GPC (USD Listed Price)
                "gpc_count": gpc_count,
                "gpc_usd_cents": gpc_usd_cents,
                "gpc_usd": _cents_to_usd_str(gpc_usd_cents),
                "gpc_usd_num": _cents_to_usd_float(gpc_usd_cents),
                "gpc_refunded_count": gpc_refunded_count,
                "gpc_refunded_usd_cents": gpc_refunded_usd_cents,
                "gpc_refunded_usd": _cents_to_usd_str(gpc_refunded_usd_cents),
                "gpc_refunded_usd_num": _cents_to_usd_float(gpc_refunded_usd_cents),
                "gpc_gross_count": gpc_count + gpc_refunded_count,
                "gpc_gross_usd_cents": gpc_usd_cents + gpc_refunded_usd_cents,
                "gpc_gross_usd": _cents_to_usd_str(gpc_usd_cents + gpc_refunded_usd_cents),
                # Coupon (USD Listed Price)
                "coupon_count": coupon_count,
                "coupon_usd_cents": coupon_usd_cents,
                "coupon_usd": _cents_to_usd_str(coupon_usd_cents),
                "coupon_usd_num": _cents_to_usd_float(coupon_usd_cents),
                "coupon_refunded_count": coupon_refunded_count,
                "coupon_refunded_usd_cents": coupon_refunded_usd_cents,
                "coupon_refunded_usd": _cents_to_usd_str(coupon_refunded_usd_cents),
                "coupon_refunded_usd_num": _cents_to_usd_float(coupon_refunded_usd_cents),
                "coupon_gross_count": coupon_count + coupon_refunded_count,
                "coupon_gross_usd_cents": coupon_usd_cents + coupon_refunded_usd_cents,
                "coupon_gross_usd": _cents_to_usd_str(coupon_usd_cents + coupon_refunded_usd_cents),
                # Combined Net & Reversed USD Listed Volume
                "total_items_count": total_items_count,
                "total_gross_items_count": total_gross_items_count,
                "total_refunded_count": total_refunded_count,
                "total_usd_cents": total_usd_cents,
                "total_usd": _cents_to_usd_str(total_usd_cents),
                "total_usd_num": _cents_to_usd_float(total_usd_cents),
                "total_gross_usd_cents": total_gross_usd_cents,
                "total_gross_usd": _cents_to_usd_str(total_gross_usd_cents),
                "total_refunded_usd_cents": total_refunded_usd_cents,
                "total_refunded_usd": _cents_to_usd_str(total_refunded_usd_cents),
                "total_refunded_usd_num": _cents_to_usd_float(total_refunded_usd_cents),
                "pending_orders_count": pending_orders_count,
                "rejected_orders_count": rejected_orders_count,
                # Paid & Pending Payouts (Exact BDT Paisa)
                "paid_count": period_paid_count,
                "paid_paisa": period_paid_paisa,
                "paid_bdt": _paisa_to_bdt_str(period_paid_paisa),
                "paid_bdt_num": _paisa_to_bdt_float(period_paid_paisa),
                "lifetime_paid_count": lifetime_paid_count,
                "lifetime_paid_paisa": lifetime_paid_paisa,
                "lifetime_paid_bdt": _paisa_to_bdt_str(lifetime_paid_paisa),
                "period_pending_payout_count": period_pending_count,
                "period_pending_payout_paisa": period_pending_paisa,
                "period_pending_payout_bdt": _paisa_to_bdt_str(period_pending_paisa),
                "pending_payout_count": live_pending_payout_count,
                "pending_payout_paisa": live_pending_payout_paisa,
                "pending_payout_bdt": _paisa_to_bdt_str(live_pending_payout_paisa),
                "pending_payout_bdt_num": _paisa_to_bdt_float(live_pending_payout_paisa),
                # Live BDT Balance Standing
                "available_user_balance_paisa": avail_user_balance_paisa,
                "available_user_balance_bdt": _paisa_to_bdt_str(avail_user_balance_paisa),
                "outstanding_recovery_paisa": outstanding_recovery_paisa,
                "outstanding_recovery_bdt": _paisa_to_bdt_str(outstanding_recovery_paisa),
                "total_obligations_paisa": total_obligations_paisa,
                "total_obligations_bdt": _paisa_to_bdt_str(total_obligations_paisa),
                "net_standing_paisa": net_standing_paisa,
                "net_standing_bdt": _paisa_to_bdt_str(net_standing_paisa),
            },
            "method_breakdown": methods_list,
            "by_method": by_method,
            "daily_rows": daily_rows,
            "monthly_rows": monthly_rows,
        }

    @staticmethod
    def export_portfolio_csv(portfolio: Dict[str, Any]) -> str:
        """Generates a clean multi-section CSV export (GPC/Coupon in USD listed price; payouts/wallets in BDT)."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        summary = portfolio.get("summary") or {}

        writer.writerow(["Admin Portfolio Statement"])
        writer.writerow(["Period", portfolio.get("period_label", "")])
        writer.writerow(["Generated At (BST)", portfolio.get("generated_at", "")])
        writer.writerow([])

        writer.writerow(["=== Order Listed Volume KPIs (USD) ==="])
        writer.writerow(["Metric", "Count", "Listed Volume (USD)", "USD Cents"])
        writer.writerow(["Active GPC Listed Volume", summary.get("gpc_count", 0), f"${summary.get('gpc_usd', '0.00')}", summary.get("gpc_usd_cents", 0)])
        writer.writerow(["Active Coupon Listed Volume", summary.get("coupon_count", 0), f"${summary.get('coupon_usd', '0.00')}", summary.get("coupon_usd_cents", 0)])
        writer.writerow(["Combined Net Listed Volume", summary.get("total_items_count", 0), f"${summary.get('total_usd', '0.00')}", summary.get("total_usd_cents", 0)])
        writer.writerow(["Reversed / Refunded Listed Volume", summary.get("total_refunded_count", 0), f"${summary.get('total_refunded_usd', '0.00')}", summary.get("total_refunded_usd_cents", 0)])
        writer.writerow([])

        writer.writerow(["=== Payout & Balance Standing KPIs (BDT) ==="])
        writer.writerow(["Metric", "Count", "Amount (BDT)", "Amount (Paisa)"])
        writer.writerow(["Total Paid / Disbursed (Period)", summary.get("paid_count", 0), summary.get("paid_bdt", "0.00"), summary.get("paid_paisa", 0)])
        writer.writerow(["All-Time Paid / Disbursed", summary.get("lifetime_paid_count", 0), summary.get("lifetime_paid_bdt", "0.00"), summary.get("lifetime_paid_paisa", 0)])
        writer.writerow(["Live Pending Payout Obligations", summary.get("pending_payout_count", 0), summary.get("pending_payout_bdt", "0.00"), summary.get("pending_payout_paisa", 0)])
        writer.writerow(["Available User Wallet Balances", "-", summary.get("available_user_balance_bdt", "0.00"), summary.get("available_user_balance_paisa", 0)])
        writer.writerow(["Net Balance Standing", "-", summary.get("net_standing_bdt", "0.00"), summary.get("net_standing_paisa", 0)])
        writer.writerow([])

        writer.writerow(["=== Payment Method Breakdown (BDT) ==="])
        writer.writerow(["Method", "Paid Count", "Paid (BDT)", "Pending Count", "Pending (BDT)", "Paid Share (%)"])
        for m in portfolio.get("method_breakdown") or []:
            writer.writerow([
                m.get("method"),
                m.get("paid_count", 0),
                m.get("paid_bdt", "0.00"),
                m.get("pending_count", 0),
                m.get("pending_bdt", "0.00"),
                f"{m.get('share_pct', 0)}%",
            ])
        writer.writerow([])

        writer.writerow(["=== Month-by-Month Breakdown ==="])
        writer.writerow(["Month", "GPC Count", "GPC Listed (USD)", "Coupon Count", "Coupon Listed (USD)", "Reversed Count", "Reversed (USD)", "Net Listed (USD)", "Paid Count", "Paid (BDT)", "Pending (BDT)"])
        for row in portfolio.get("monthly_rows") or []:
            writer.writerow([
                row.get("label"),
                row.get("gpc_count", 0),
                f"${row.get('gpc_usd', '0.00')}",
                row.get("coupon_count", 0),
                f"${row.get('coupon_usd', '0.00')}",
                row.get("refunded_count", 0),
                f"${row.get('refunded_usd', '0.00')}",
                f"${row.get('net_usd', '0.00')}",
                row.get("paid_count", 0),
                row.get("paid_bdt", "0.00"),
                row.get("pending_bdt", "0.00"),
            ])
        writer.writerow([])

        writer.writerow(["=== Day-by-Day Breakdown ==="])
        writer.writerow(["Date", "GPC Count", "GPC Listed (USD)", "Coupon Count", "Coupon Listed (USD)", "Reversed Count", "Reversed (USD)", "Net Listed (USD)", "Paid Count", "Paid (BDT)", "Pending (BDT)"])
        for row in portfolio.get("daily_rows") or []:
            writer.writerow([
                row.get("date"),
                row.get("gpc_count", 0),
                f"${row.get('gpc_usd', '0.00')}",
                row.get("coupon_count", 0),
                f"${row.get('coupon_usd', '0.00')}",
                row.get("refunded_count", 0),
                f"${row.get('refunded_usd', '0.00')}",
                f"${row.get('net_usd', '0.00')}",
                row.get("paid_count", 0),
                row.get("paid_bdt", "0.00"),
                row.get("pending_bdt", "0.00"),
            ])

        return buf.getvalue()
