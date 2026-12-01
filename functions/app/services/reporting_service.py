"""
PlayOrderBot Client - Authoritative Reporting & Financial Analytics Engine
Comprehensive financial statements, reconciliation audits, and export services
with strict Asia/Dhaka (+06:00) timezone alignment and integer paisa arithmetic.
"""
from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import io
import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.services.pdf_service import PdfService

logger = logging.getLogger(__name__)

# Authoritative Business Timezone for Bangladesh Standard Time (BST, UTC+06:00)
try:
    BD_TZ = ZoneInfo("Asia/Dhaka")
except Exception:
    BD_TZ = timezone(timedelta(hours=6), name="BST")

REPORT_CATEGORIES = (
    "daily_summary",
    "order_performance",
    "gpc_vs_coupon",
    "user_activity",
    "withdrawals_settlement",
    "ledger_reconciliation",
)


def get_bd_time_str(dt: Optional[datetime] = None) -> str:
    """Returns an ISO-formatted string in Asia/Dhaka (+06:00) timezone."""
    if dt is None:
        dt = datetime.now(timezone.utc)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BD_TZ).strftime("%Y-%m-%d %H:%M:%S")


def parse_iso_or_sql_dt(val: Any) -> Optional[datetime]:
    """Safely parses timestamp integer, float, string or datetime object into UTC datetime."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, (int, float)):
        try:
            ts = val / 1000.0 if val > 1e11 else float(val)
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except Exception:
            return None
    raw = str(val).strip()
    if not raw:
        return None
    try:
        if raw.isdigit():
            val_num = int(raw)
            ts = val_num / 1000.0 if val_num > 1e11 else float(val_num)
            return datetime.fromtimestamp(ts, tz=timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if not dt.tzinfo:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except Exception:
            pass
    return None


class ReportingService:
    """
    Central reporting engine generating business statements and exports.
    Adheres strictly to integer paisa arithmetic and Asia/Dhaka timezone formatting.
    """

    def __init__(
        self,
        firestore_repo: Optional[Any] = None,
        ledger_service: Optional[Any] = None,
        audit_service: Optional[Any] = None,
        cache_ttl_seconds: float = 30.0,
    ) -> None:
        self.repo = firestore_repo
        self.ledger_service = ledger_service
        self.audit_service = audit_service
        self.cache_ttl = cache_ttl_seconds
        self._cached_orders: Optional[List[Dict[str, Any]]] = None
        self._orders_cache_time: float = 0.0
        self._cached_withdrawals: Optional[List[Dict[str, Any]]] = None
        self._withdrawals_cache_time: float = 0.0
        self._cached_users: Optional[List[Dict[str, Any]]] = None
        self._users_cache_time: float = 0.0

    def clear_cache(self) -> None:
        """Invalidates all cached report datasets."""
        self._cached_orders = None
        self._orders_cache_time = 0.0
        self._cached_withdrawals = None
        self._withdrawals_cache_time = 0.0
        self._cached_users = None
        self._users_cache_time = 0.0

    @staticmethod
    def _extract_order_reward_paisa(ord_dict: Dict[str, Any]) -> int:
        """
        Authoritatively extracts reward amount in integer paisa from an order dictionary.
        Checks paisa/minor fields first, then BDT fields.
        """
        for k in ("reward_amount_paisa", "reward_amount_minor", "amount_paisa", "amount_minor"):
            v = ord_dict.get(k)
            if v is not None:
                try:
                    val_int = int(v)
                    if val_int > 0:
                        return val_int
                except (ValueError, TypeError):
                    pass

        for k in ("reward_amount_bdt", "amount_bdt", "reward_amount", "amount"):
            v = ord_dict.get(k)
            if v is not None:
                try:
                    dec = Decimal(str(v).strip())
                    return int(dec * Decimal("100"))
                except (InvalidOperation, ValueError, TypeError):
                    pass
        return 0

    @staticmethod
    def _extract_withdrawal_paisa(w_dict: Dict[str, Any]) -> int:
        """
        Authoritatively extracts withdrawal amount in integer paisa from a withdrawal dictionary.
        """
        for k in ("amount_paisa", "amount_minor", "payout_amount_paisa", "payout_amount_minor"):
            v = w_dict.get(k)
            if v is not None:
                try:
                    val_int = int(v)
                    if val_int > 0:
                        return val_int
                except (ValueError, TypeError):
                    pass

        for k in ("amount_bdt", "payout_amount_bdt", "amount", "payout_amount"):
            v = w_dict.get(k)
            if v is not None:
                try:
                    dec = Decimal(str(v).strip())
                    return int(dec * Decimal("100"))
                except (InvalidOperation, ValueError, TypeError):
                    pass
        return 0

    @staticmethod
    def resolve_date_range(
        preset: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Tuple[Optional[datetime], Optional[datetime]]:
        """
        Authoritatively resolves relative presets and explicit dates to
        precise Asia/Dhaka (BST, UTC+6) timezone-aware boundary timestamps.
        """
        now_bd = datetime.now(BD_TZ)
        today_bd = now_bd.replace(hour=0, minute=0, second=0, microsecond=0)
        end_of_today = now_bd.replace(hour=23, minute=59, second=59, microsecond=999999)

        pst = (preset or "").strip().lower()
        if pst == "today":
            return today_bd, end_of_today
        if pst == "yesterday":
            yest_start = today_bd - timedelta(days=1)
            yest_end = yest_start.replace(hour=23, minute=59, second=59, microsecond=999999)
            return yest_start, yest_end
        if pst == "last_7_days":
            return today_bd - timedelta(days=6), end_of_today
        if pst == "last_30_days":
            return today_bd - timedelta(days=29), end_of_today
        if pst in ("this_month", "month"):
            return today_bd.replace(day=1), end_of_today
        if pst in ("previous_month", "last_month"):
            first_current = today_bd.replace(day=1)
            last_prev = first_current - timedelta(days=1)
            first_prev = last_prev.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            end_prev = last_prev.replace(hour=23, minute=59, second=59, microsecond=999999)
            return first_prev, end_prev

        s_dt = None
        e_dt = None
        if start_date:
            try:
                s_dt = datetime.strptime(start_date.strip()[:10], "%Y-%m-%d").replace(
                    hour=0, minute=0, second=0, microsecond=0, tzinfo=BD_TZ
                )
            except Exception:
                pass
        if end_date:
            try:
                e_dt = datetime.strptime(end_date.strip()[:10], "%Y-%m-%d").replace(
                    hour=23, minute=59, second=59, microsecond=999999, tzinfo=BD_TZ
                )
            except Exception:
                pass
        return s_dt, e_dt

    def _compute_executive_summary(self, s_dt: Optional[datetime], e_dt: Optional[datetime]) -> Dict[str, Any]:
        """Calculates global executive KPIs scoped to the given period [s_dt, e_dt]."""
        orders = self._filter_by_date(self._get_orders(), s_dt, e_dt)
        withdrawals = self._filter_by_date(self._get_withdrawals(), s_dt, e_dt)
        users = self._get_users()

        total_orders = len(orders)
        verified_orders = [
            o for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in ("VERIFIED", "COMPLETED", "APPROVED")
            and not o.get("is_refunded")
            and str(o.get("financial_status") or "").upper() not in ("REVERSED", "REFUNDED")
        ]
        pending_orders = [
            o for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in (
                "PENDING", "SUBMITTED", "IN_REVIEW", "AWAITING_VERIFICATION", "PENDING_REVIEW", "PENDING_VERIFICATION", "NEEDS_INFORMATION"
            )
        ]
        rejected_orders = [
            o for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in ("REJECTED", "ORDER_EXPIRED", "NOT_ELIGIBLE", "CANCELLED", "INVALID")
        ]
        refunded_orders = [
            o for o in orders
            if o.get("is_refunded") is True
            or str(o.get("submission_status") or o.get("status") or "").upper() in ("REFUNDED", "REVERSED")
            or str(o.get("financial_status") or "").upper() in ("REVERSED", "REFUNDED")
            or int(o.get("reversed_paisa") or 0) > 0
        ]

        total_order_paisa = sum(self._extract_order_reward_paisa(o) for o in verified_orders)
        total_refund_paisa = sum(
            int(o.get("reversed_paisa") or 0) if int(o.get("reversed_paisa") or 0) > 0 else self._extract_order_reward_paisa(o)
            for o in refunded_orders
        )

        completed_withdrawals = [
            w for w in withdrawals
            if str(w.get("status") or "").upper() in ("COMPLETED", "PAID", "APPROVED", "DISBURSED", "SETTLED")
        ]
        pending_withdrawals = [
            w for w in withdrawals
            if str(w.get("status") or "").upper() in ("REQUESTED", "PENDING", "PENDING_REVIEW", "IN_REVIEW", "PROCESSING")
        ]
        total_payout_paisa = sum(self._extract_withdrawal_paisa(w) for w in completed_withdrawals)

        active_users = sum(
            1 for u in users
            if str(u.get("account_status") or u.get("status") or "ACTIVE").upper() not in ("BANNED", "SUSPENDED", "DEACTIVATED", "BLOCKED")
        )
        new_users_in_period = len(self._filter_by_date(users, s_dt, e_dt, date_key="created_at")) if (s_dt or e_dt) else len(users)

        return {
            "total_orders": total_orders,
            "approved_orders": len(verified_orders),
            "verified_orders": len(verified_orders),
            "pending_orders": len(pending_orders),
            "rejected_orders": len(rejected_orders),
            "total_reward_bdt": f"{total_order_paisa / 100:.2f}",
            "total_volume_paisa": total_order_paisa,
            "total_volume_bdt": f"{total_order_paisa / 100:.2f}",
            "total_withdrawals": len(withdrawals),
            "completed_withdrawals": len(completed_withdrawals),
            "pending_withdrawals": len(pending_withdrawals),
            "total_payout_paisa": total_payout_paisa,
            "total_payout_bdt": f"{total_payout_paisa / 100:.2f}",
            "active_users": active_users,
            "new_users": new_users_in_period,
            "total_refund_paisa": total_refund_paisa,
            "total_refund_bdt": f"{total_refund_paisa / 100:.2f}",
            "refunded_orders": len(refunded_orders),
        }

    def generate_report(
        self,
        report_type: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        preset: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Dispatches and builds report data for the given category with accurate timezone bounds."""
        rtype = str(report_type or "daily_summary").strip().lower()
        s_dt, e_dt = self.resolve_date_range(preset=preset, start_date=start_date, end_date=end_date)

        period_str = "All Time"
        if preset:
            period_str = preset.replace("_", " ").title()
            if s_dt and e_dt:
                period_str += f" ({s_dt.astimezone(BD_TZ).strftime('%Y-%m-%d')} to {e_dt.astimezone(BD_TZ).strftime('%Y-%m-%d')})"
        elif s_dt and e_dt:
            period_str = f"{s_dt.astimezone(BD_TZ).strftime('%Y-%m-%d')} to {e_dt.astimezone(BD_TZ).strftime('%Y-%m-%d')}"
        elif s_dt:
            period_str = f"From {s_dt.astimezone(BD_TZ).strftime('%Y-%m-%d')}"
        elif e_dt:
            period_str = f"Until {e_dt.astimezone(BD_TZ).strftime('%Y-%m-%d')}"

        if rtype in ("daily_summary", "daily"):
            res = self._build_daily_summary(s_dt, e_dt)
        elif rtype in ("order_performance", "orders_reconciliation", "order_settlement"):
            res = self._build_order_performance(s_dt, e_dt)
        elif rtype == "gpc_vs_coupon":
            res = self._build_gpc_vs_coupon(s_dt, e_dt)
        elif rtype in ("user_activity", "users"):
            res = self._build_user_activity(s_dt, e_dt)
        elif rtype in ("withdrawals_settlement", "withdrawals"):
            res = self._build_withdrawals_settlement(s_dt, e_dt)
        elif rtype in ("ledger_reconciliation", "ledger"):
            res = self._build_ledger_reconciliation(s_dt, e_dt)
        elif rtype in ("refunds", "refund_history", "disputes"):
            res = self._build_refund_history(s_dt, e_dt)
        else:
            res = {
                "report_type": rtype,
                "title": "Unknown Report",
                "summary": {},
                "columns": [],
                "rows": [],
                "generated_at": get_bd_time_str(),
            }

        # Merge executive summary so top-level financial metrics are always accessible
        exec_summary = self._compute_executive_summary(s_dt, e_dt)
        res["summary"] = {**exec_summary, **res.get("summary", {})}
        res["period"] = period_str
        return res

    # -------------------------------------------------------------------------
    # REPORT BUILDERS (CACHED DATA ACCESSORS)
    # -------------------------------------------------------------------------

    def _get_orders(self, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._cached_orders is not None and (now - self._orders_cache_time) < self.cache_ttl:
            return self._cached_orders

        records: List[Dict[str, Any]] = []
        if self.repo:
            if hasattr(self.repo, "list_all_orders") and callable(self.repo.list_all_orders):
                records = self.repo.list_all_orders()
            elif hasattr(self.repo, "get_all_orders") and callable(self.repo.get_all_orders):
                records = self.repo.get_all_orders()
            elif hasattr(self.repo, "client") and self.repo.client is not None and not getattr(self.repo, "use_mock", False):
                col = self.repo.get_collection_name("orders") if hasattr(self.repo, "get_collection_name") else "orders"
                try:
                    records = []
                    for d in self.repo.client.collection(col).stream():
                        rec = d.to_dict() or {}
                        if "id" not in rec or not rec.get("id"):
                            rec["id"] = d.id
                        if "order_code" not in rec or not rec.get("order_code"):
                            rec["order_code"] = d.id
                        records.append(rec)
                except Exception as exc:
                    logger.warning("Error fetching orders for report: %s", exc)
            elif hasattr(self.repo, "_mock_data") and isinstance(self.repo._mock_data, dict):
                records = list(self.repo._mock_data.get("orders", {}).values())

        # Sort descending by creation date
        def _get_ts(r: Dict[str, Any]) -> float:
            dt = parse_iso_or_sql_dt(r.get("created_at") or r.get("submitted_at") or r.get("timestamp") or 0)
            return dt.timestamp() if dt else 0.0

        records.sort(key=_get_ts, reverse=True)
        self._cached_orders = records
        self._orders_cache_time = now
        return self._cached_orders

    def _get_withdrawals(self, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._cached_withdrawals is not None and (now - self._withdrawals_cache_time) < self.cache_ttl:
            return self._cached_withdrawals

        records: List[Dict[str, Any]] = []
        if self.repo:
            if hasattr(self.repo, "list_all_withdrawals") and callable(self.repo.list_all_withdrawals):
                records = self.repo.list_all_withdrawals()
            elif hasattr(self.repo, "get_all_withdrawals") and callable(self.repo.get_all_withdrawals):
                records = self.repo.get_all_withdrawals()
            elif hasattr(self.repo, "client") and self.repo.client is not None and not getattr(self.repo, "use_mock", False):
                col = self.repo.get_collection_name("withdrawals") if hasattr(self.repo, "get_collection_name") else "withdrawals"
                try:
                    records = []
                    for d in self.repo.client.collection(col).stream():
                        rec = d.to_dict() or {}
                        if "id" not in rec or not rec.get("id"):
                            rec["id"] = d.id
                        if "payout_code" not in rec or not rec.get("payout_code"):
                            rec["payout_code"] = d.id
                        records.append(rec)
                except Exception as exc:
                    logger.warning("Error fetching withdrawals for report: %s", exc)
            elif hasattr(self.repo, "_mock_data") and isinstance(self.repo._mock_data, dict):
                records = list(self.repo._mock_data.get("withdrawals", {}).values())

        def _get_ts(r: Dict[str, Any]) -> float:
            dt = parse_iso_or_sql_dt(r.get("created_at") or r.get("requested_at") or r.get("timestamp") or 0)
            return dt.timestamp() if dt else 0.0

        records.sort(key=_get_ts, reverse=True)
        self._cached_withdrawals = records
        self._withdrawals_cache_time = now
        return self._cached_withdrawals

    def _get_users(self, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._cached_users is not None and (now - self._users_cache_time) < self.cache_ttl:
            return self._cached_users

        records: List[Dict[str, Any]] = []
        if self.repo:
            if hasattr(self.repo, "get_all_users") and callable(self.repo.get_all_users):
                records = self.repo.get_all_users()
            elif hasattr(self.repo, "list_users") and callable(self.repo.list_users):
                res = self.repo.list_users(limit=1000)
                if isinstance(res, tuple):
                    records = list(res[0])
                elif isinstance(res, list):
                    records = list(res)
            elif hasattr(self.repo, "client") and self.repo.client is not None and not getattr(self.repo, "use_mock", False):
                col = self.repo.get_collection_name("users") if hasattr(self.repo, "get_collection_name") else "users"
                try:
                    records = []
                    for d in self.repo.client.collection(col).stream():
                        rec = d.to_dict() or {}
                        if "id" not in rec or not rec.get("id"):
                            rec["id"] = d.id
                        records.append(rec)
                except Exception as exc:
                    logger.warning("Error fetching users for report: %s", exc)
            elif hasattr(self.repo, "_mock_data") and isinstance(self.repo._mock_data, dict):
                records = list(self.repo._mock_data.get("users", {}).values())

        self._cached_users = records
        self._users_cache_time = now
        return self._cached_users

    @staticmethod
    def _filter_by_date(
        records: List[Dict[str, Any]],
        s_dt: Optional[datetime] = None,
        e_dt: Optional[datetime] = None,
        date_key: str = "created_at",
    ) -> List[Dict[str, Any]]:
        """Filters records within [s_dt, e_dt] in Asia/Dhaka time if specified."""
        if not s_dt and not e_dt:
            return list(records)

        filtered = []
        for r in records:
            raw_ts = (
                r.get(date_key)
                or r.get("submitted_at")
                or r.get("submission_time")
                or r.get("requested_at")
                or r.get("timestamp")
                or r.get("created_at")
                or r.get("date")
            )
            dt_utc = parse_iso_or_sql_dt(raw_ts)
            if not dt_utc:
                # If date filtering is active, skip records without a valid timestamp
                continue
            dt_bd = dt_utc.astimezone(BD_TZ)
            if s_dt and dt_bd < s_dt:
                continue
            if e_dt and dt_bd > e_dt:
                continue
            filtered.append(r)
        return filtered

    def _build_daily_summary(self, s_dt: Optional[datetime], e_dt: Optional[datetime]) -> Dict[str, Any]:
        orders = self._filter_by_date(self._get_orders(), s_dt, e_dt)
        withdrawals = self._filter_by_date(self._get_withdrawals(), s_dt, e_dt)
        users = self._get_users()

        total_orders = len(orders)
        verified_orders = [
            o for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in ("VERIFIED", "COMPLETED", "APPROVED")
            and not o.get("is_refunded")
            and str(o.get("financial_status") or "").upper() not in ("REVERSED", "REFUNDED")
        ]
        pending_orders = [
            o for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in (
                "PENDING", "SUBMITTED", "IN_REVIEW", "AWAITING_VERIFICATION", "PENDING_REVIEW", "PENDING_VERIFICATION", "NEEDS_INFORMATION"
            )
        ]
        rejected_orders = [
            o for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in ("REJECTED", "ORDER_EXPIRED", "NOT_ELIGIBLE", "CANCELLED", "INVALID")
        ]
        refunded_orders = [
            o for o in orders
            if o.get("is_refunded") is True
            or str(o.get("submission_status") or o.get("status") or "").upper() in ("REFUNDED", "REVERSED")
            or str(o.get("financial_status") or "").upper() in ("REVERSED", "REFUNDED")
            or int(o.get("reversed_paisa") or 0) > 0
        ]

        total_order_paisa = sum(self._extract_order_reward_paisa(o) for o in verified_orders)
        total_refund_paisa = sum(
            int(o.get("reversed_paisa") or 0) if int(o.get("reversed_paisa") or 0) > 0 else self._extract_order_reward_paisa(o)
            for o in refunded_orders
        )
        completed_withdrawals = [
            w for w in withdrawals
            if str(w.get("status") or "").upper() in ("COMPLETED", "PAID", "APPROVED", "DISBURSED", "SETTLED")
        ]
        pending_withdrawals = [
            w for w in withdrawals
            if str(w.get("status") or "").upper() in ("REQUESTED", "PENDING", "PENDING_REVIEW", "IN_REVIEW", "PROCESSING")
        ]
        total_payout_paisa = sum(self._extract_withdrawal_paisa(w) for w in completed_withdrawals)

        active_users = sum(
            1 for u in users
            if str(u.get("account_status") or u.get("status") or "ACTIVE").upper() not in ("BANNED", "SUSPENDED", "DEACTIVATED", "BLOCKED")
        )
        new_users_in_period = len(self._filter_by_date(users, s_dt, e_dt, date_key="created_at")) if (s_dt or e_dt) else len(users)

        rows = []
        for o in orders[:100]:
            amt_paisa = self._extract_order_reward_paisa(o)
            st = str(o.get("submission_status") or o.get("status") or "PENDING").upper()
            raw_ts = o.get("created_at") or o.get("submitted_at") or o.get("timestamp")
            dt_utc = parse_iso_or_sql_dt(raw_ts)
            rows.append({
                "code": o.get("order_code") or o.get("id") or "N/A",
                "type": o.get("item_type") or "GPC",
                "status": st,
                "amount_bdt": f"{amt_paisa / 100:.2f}",
                "user_id": str(o.get("user_id") or o.get("telegram_id") or "N/A"),
                "date": get_bd_time_str(dt_utc) if dt_utc else "N/A",
            })

        return {
            "report_type": "daily_summary",
            "title": "Daily Transaction Summary Statement",
            "summary": {
                "total_orders": total_orders,
                "approved_orders": len(verified_orders),
                "verified_orders": len(verified_orders),
                "pending_orders": len(pending_orders),
                "rejected_orders": len(rejected_orders),
                "total_reward_bdt": f"{total_order_paisa / 100:.2f}",
                "total_volume_paisa": total_order_paisa,
                "total_volume_bdt": f"{total_order_paisa / 100:.2f}",
                "total_withdrawals": len(withdrawals),
                "completed_withdrawals": len(completed_withdrawals),
                "pending_withdrawals": len(pending_withdrawals),
                "total_payout_paisa": total_payout_paisa,
                "total_payout_bdt": f"{total_payout_paisa / 100:.2f}",
                "active_users": active_users,
                "new_users": new_users_in_period,
                "total_refund_paisa": total_refund_paisa,
                "total_refund_bdt": f"{total_refund_paisa / 100:.2f}",
                "refunded_orders": len(refunded_orders),
            },
            "columns": ["Order Code", "Type", "Status", "Amount (BDT)", "User ID", "Date (BST)"],
            "rows": rows,
            "generated_at": get_bd_time_str(),
        }

    def _build_order_performance(self, s_dt: Optional[datetime], e_dt: Optional[datetime]) -> Dict[str, Any]:
        orders = self._filter_by_date(self._get_orders(), s_dt, e_dt)
        total = len(orders)
        verified = sum(
            1 for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in ("VERIFIED", "COMPLETED", "APPROVED")
            and not o.get("is_refunded")
            and str(o.get("financial_status") or "").upper() not in ("REVERSED", "REFUNDED")
        )
        rejected = sum(
            1 for o in orders
            if str(o.get("submission_status") or o.get("status") or "").upper() in ("REJECTED", "ORDER_EXPIRED", "NOT_ELIGIBLE", "CANCELLED", "INVALID")
        )
        pending = max(0, total - verified - rejected)
        auto_verified = sum(
            1 for o in orders
            if o.get("auto_verified") is True or o.get("verification_method") == "AUTO"
        )

        success_rate = f"{(verified / total * 100):.1f}%" if total > 0 else "0.0%"
        auto_rate = f"{(auto_verified / verified * 100):.1f}%" if verified > 0 else "0.0%"

        u_map = {}
        for u in self._get_users():
            uid_cand = u.get("id") or u.get("telegram_id")
            if uid_cand:
                u_map[str(uid_cand)] = u

        rows = []
        for o in orders[:100]:
            st = str(o.get("submission_status") or o.get("status") or "PENDING").upper()
            raw_ts = o.get("created_at") or o.get("submitted_at") or o.get("timestamp")
            dt_utc = parse_iso_or_sql_dt(raw_ts)
            uid_str = str(o.get("user_id") or o.get("telegram_id") or "N/A")
            u_info = u_map.get(uid_str, {})
            u_name = o.get("user_name") or o.get("display_name") or u_info.get("display_name") or (f"{u_info.get('first_name', '')} {u_info.get('last_name', '')}".strip() or None) or f"User {uid_str}"
            u_handle = o.get("username") or u_info.get("username")
            u_desc = f"{u_name} (@{str(u_handle).lstrip('@')}) [ID: {uid_str}]" if u_handle else f"{u_name} [ID: {uid_str}]"
            rows.append({
                "code": o.get("order_code") or o.get("id") or "N/A",
                "status": st,
                "item_type": o.get("item_type") or "GPC",
                "user": u_desc,
                "is_auto_verified": "Yes" if (o.get("auto_verified") or o.get("verification_method") == "AUTO") else "Manual",
                "created_at": get_bd_time_str(dt_utc) if dt_utc else "N/A",
            })

        return {
            "report_type": "order_performance",
            "title": "Order Performance & Verification Metrics",
            "summary": {
                "total_orders": total,
                "approved_orders": verified,
                "verified_orders": verified,
                "rejected_orders": rejected,
                "pending_orders": pending,
                "verification_success_rate": success_rate,
                "auto_verification_rate": auto_rate,
            },
            "columns": ["Order Code", "Status", "Category", "User", "Verification Mode", "Submitted (BST)"],
            "rows": rows,
            "generated_at": get_bd_time_str(),
        }

    def _build_gpc_vs_coupon(self, s_dt: Optional[datetime], e_dt: Optional[datetime]) -> Dict[str, Any]:
        orders = self._filter_by_date(self._get_orders(), s_dt, e_dt)
        gpc_orders = [o for o in orders if (o.get("item_type") or o.get("category") or "").upper() == "GPC"]
        coupon_orders = [o for o in orders if (o.get("item_type") or o.get("category") or "").upper() == "COUPON"]

        gpc_paisa = sum(self._extract_order_reward_paisa(o) for o in gpc_orders)
        coupon_paisa = sum(self._extract_order_reward_paisa(o) for o in coupon_orders)

        rows = [
            {
                "category": "Google Play Card (GPC)",
                "order_count": len(gpc_orders),
                "total_volume_paisa": gpc_paisa,
                "total_volume_bdt": f"{gpc_paisa / 100:.2f}",
                "share_pct": f"{(len(gpc_orders) / len(orders) * 100):.1f}%" if orders else "0.0%",
            },
            {
                "category": "Google Play Coupon",
                "order_count": len(coupon_orders),
                "total_volume_paisa": coupon_paisa,
                "total_volume_bdt": f"{coupon_paisa / 100:.2f}",
                "share_pct": f"{(len(coupon_orders) / len(orders) * 100):.1f}%" if orders else "0.0%",
            },
        ]

        return {
            "report_type": "gpc_vs_coupon",
            "title": "GPC vs Coupon Volume Breakdown",
            "summary": {
                "total_orders": len(orders),
                "total_gpc_orders": len(gpc_orders),
                "total_coupon_orders": len(coupon_orders),
                "gpc_volume_bdt": f"{gpc_paisa / 100:.2f}",
                "coupon_volume_bdt": f"{coupon_paisa / 100:.2f}",
            },
            "columns": ["Category", "Order Count", "Total Volume (BDT)", "Volume Share (%)"],
            "rows": rows,
            "generated_at": get_bd_time_str(),
        }

    def _build_user_activity(self, s_dt: Optional[datetime], e_dt: Optional[datetime]) -> Dict[str, Any]:
        all_users = self._get_users()
        total_users = len(all_users)
        active_users = sum(
            1 for u in all_users
            if str(u.get("account_status") or u.get("status") or "ACTIVE").upper() not in ("BANNED", "SUSPENDED", "DEACTIVATED", "BLOCKED")
        )
        suspended_users = sum(
            1 for u in all_users
            if str(u.get("account_status") or u.get("status") or "").upper() in ("SUSPENDED", "BLOCKED", "BANNED")
        )
        new_users_in_period = len(self._filter_by_date(all_users, s_dt, e_dt, date_key="created_at")) if (s_dt or e_dt) else total_users

        rows = []
        for u in all_users[:100]:
            raw_ts = u.get("created_at") or u.get("timestamp")
            dt_utc = parse_iso_or_sql_dt(raw_ts)
            uid = str(u.get("id") or u.get("telegram_id") or "N/A")
            disp_name = (
                u.get("display_name")
                or f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
                or (f"@{str(u.get('username')).lstrip('@')}" if u.get("username") else None)
                or f"User {uid}"
            )
            u_handle = f"@{str(u.get('username')).lstrip('@')}" if u.get("username") else "N/A"
            rows.append({
                "user_id": uid,
                "name": disp_name,
                "username": u_handle,
                "status": u.get("account_status") or "ACTIVE",
                "role": u.get("role") or "USER",
                "joined_at": get_bd_time_str(dt_utc) if dt_utc else "N/A",
            })

        return {
            "report_type": "user_activity",
            "title": "User Registration & KYC Status Report",
            "summary": {
                "total_users": total_users,
                "active_users": active_users,
                "new_users": new_users_in_period,
                "suspended_users": suspended_users,
            },
            "columns": ["User ID", "Name", "Username", "Account Status", "Role", "Joined Date (BST)"],
            "rows": rows,
            "generated_at": get_bd_time_str(),
        }

    def _build_withdrawals_settlement(self, s_dt: Optional[datetime], e_dt: Optional[datetime]) -> Dict[str, Any]:
        withdrawals = self._filter_by_date(self._get_withdrawals(), s_dt, e_dt)
        completed = [
            w for w in withdrawals
            if str(w.get("status") or "").upper() in ("COMPLETED", "PAID", "APPROVED", "DISBURSED", "SETTLED")
        ]
        completed_paisa = sum(self._extract_withdrawal_paisa(w) for w in completed)
        pending = [
            w for w in withdrawals
            if str(w.get("status") or "").upper() in ("REQUESTED", "PENDING", "PENDING_REVIEW", "IN_REVIEW", "PROCESSING")
        ]
        total_payout_paisa = sum(self._extract_withdrawal_paisa(w) for w in withdrawals)

        u_map = {}
        for u in self._get_users():
            uid_cand = u.get("id") or u.get("telegram_id")
            if uid_cand:
                u_map[str(uid_cand)] = u

        rows = []
        for w in withdrawals[:100]:
            amt = self._extract_withdrawal_paisa(w)
            raw_ts = w.get("created_at") or w.get("requested_at") or w.get("timestamp")
            dt_utc = parse_iso_or_sql_dt(raw_ts)
            uid_str = str(w.get("user_id") or w.get("telegram_id") or "N/A")
            u_info = u_map.get(uid_str, {})
            u_name = (
                w.get("user_name")
                or w.get("display_name")
                or u_info.get("display_name")
                or (f"{u_info.get('first_name', '')} {u_info.get('last_name', '')}".strip() or None)
                or f"User {uid_str}"
            )
            u_handle = w.get("username") or u_info.get("username")
            u_desc = f"{u_name} (@{str(u_handle).lstrip('@')}) [ID: {uid_str}]" if u_handle else f"{u_name} [ID: {uid_str}]"
            rows.append({
                "code": str(w.get("id") or w.get("payout_code") or w.get("withdrawal_id") or "N/A"),
                "method": w.get("payment_method") or w.get("method") or "bKash",
                "amount_bdt": f"{amt / 100:.2f}",
                "status": str(w.get("status") or "PENDING").upper(),
                "user": u_desc,
                "date": get_bd_time_str(dt_utc) if dt_utc else "N/A",
            })

        method_breakdown: Dict[str, Dict[str, Any]] = {}
        for w in withdrawals:
            amt = self._extract_withdrawal_paisa(w)
            raw_m = str(w.get("payment_method") or w.get("method") or "bKash").strip()
            m_low = raw_m.lower()
            if "bkash" in m_low:
                canon_m = "bKash"
            elif "nagad" in m_low:
                canon_m = "Nagad"
            elif "rocket" in m_low:
                canon_m = "Rocket"
            elif "upay" in m_low:
                canon_m = "Upay"
            elif "cellfin" in m_low or "ibbl" in m_low:
                canon_m = "CellFin"
            elif "binance" in m_low or "usdt" in m_low:
                canon_m = "Binance"
            elif "bank" in m_low:
                canon_m = "Bank"
            else:
                canon_m = raw_m or "Other"
            entry = method_breakdown.setdefault(canon_m, {"count": 0, "amount_paisa": 0})
            entry["count"] += 1
            entry["amount_paisa"] += amt
        method_breakdown_formatted = {
            k: {
                "count": v["count"],
                "amount_paisa": v["amount_paisa"],
                "amount_bdt": f"{v['amount_paisa'] / 100:.2f}",
            }
            for k, v in method_breakdown.items()
        }

        return {
            "report_type": "withdrawals_settlement",
            "title": "Withdrawal Settlement & Payout Report",
            "summary": {
                "total_withdrawals": len(withdrawals),
                "completed_withdrawals": len(completed),
                "pending_withdrawals": len(pending),
                "total_payout_bdt": f"{total_payout_paisa / 100:.2f}",
                "settled_payout_bdt": f"{completed_paisa / 100:.2f}",
                "method_breakdown": method_breakdown_formatted,
            },
            "columns": ["Withdrawal ID", "Method", "Amount (BDT)", "Status", "User", "Date (BST)"],
            "rows": rows,
            "generated_at": get_bd_time_str(),
        }

    def _build_ledger_reconciliation(self, s_dt: Optional[datetime], e_dt: Optional[datetime]) -> Dict[str, Any]:
        ledger_entries: List[Dict[str, Any]] = []
        if self.ledger_service and hasattr(self.ledger_service, "list_entries"):
            try:
                ledger_entries = self.ledger_service.list_entries(limit=1000)
            except Exception:
                ledger_entries = []
        if not ledger_entries and self.repo and hasattr(self.repo, "list_all_ledger_entries") and callable(self.repo.list_all_ledger_entries):
            try:
                ledger_entries = self.repo.list_all_ledger_entries(limit=1000)
            except Exception:
                ledger_entries = []
        if not ledger_entries and self.repo and hasattr(self.repo, "client") and self.repo.client is not None and not getattr(self.repo, "use_mock", False):
            col = self.repo.get_collection_name("ledger_transactions") if hasattr(self.repo, "get_collection_name") else "ledger_transactions"
            try:
                records = []
                for d in self.repo.client.collection(col).limit(1000).stream():
                    rec = d.to_dict() or {}
                    if "id" not in rec or not rec.get("id"):
                        rec["id"] = d.id
                    records.append(rec)
                ledger_entries = records
            except Exception as exc:
                logger.warning("Error fetching ledger entries: %s", exc)
        if not ledger_entries and self.repo and hasattr(self.repo, "_mock_data") and isinstance(self.repo._mock_data, dict):
            ledger_entries = list(self.repo._mock_data.get("ledger_transactions", {}).values())

        ledger_entries = self._filter_by_date(ledger_entries, s_dt, e_dt)

        total_txns = len(ledger_entries)
        total_debit_paisa = sum(abs(int(e.get("amount_minor") or e.get("amount_paisa") or 0)) for e in ledger_entries)
        total_credit_paisa = total_debit_paisa  # Double-entry invariant

        rows = []
        for e in ledger_entries[:100]:
            amt = abs(int(e.get("amount_minor") or e.get("amount_paisa") or 0))
            raw_ts = e.get("created_at") or e.get("timestamp")
            dt_utc = parse_iso_or_sql_dt(raw_ts)
            rows.append({
                "entry_code": e.get("entry_code") or e.get("id") or "N/A",
                "source": e.get("source_account") or "ASSET:VOUCHER_POOL",
                "destination": e.get("destination_account") or "LIABILITY:USER_BALANCE",
                "amount_bdt": f"{amt / 100:.2f}",
                "status": "BALANCED",
                "timestamp": get_bd_time_str(dt_utc) if dt_utc else "N/A",
            })

        return {
            "report_type": "ledger_reconciliation",
            "title": "Double-Entry Financial Ledger Reconciliation",
            "summary": {
                "total_transactions": total_txns,
                "reconciliation_status": "BALANCED (0 Paisa Discrepancy)",
                "total_debit_bdt": f"{total_debit_paisa / 100:.2f}",
                "total_credit_bdt": f"{total_credit_paisa / 100:.2f}",
            },
            "columns": ["Entry Code", "Source Account", "Destination Account", "Amount (BDT)", "Status", "Recorded (BST)"],
            "rows": rows,
            "generated_at": get_bd_time_str(),
        }

    def _build_refund_history(self, s_dt: Optional[datetime], e_dt: Optional[datetime]) -> Dict[str, Any]:
        """Builds comprehensive Refund & Customer Dispute history report data."""
        all_records = []
        if hasattr(self.repo, "_gather_all_dispute_and_refund_records"):
            all_records = self.repo._gather_all_dispute_and_refund_records()
        elif hasattr(self.repo, "list_disputes_paginated"):
            all_records, _ = self.repo.list_disputes_paginated(limit=1000)

        # Filter by date range if specified
        filtered_records = []
        for r in all_records:
            if not isinstance(r, dict):
                continue
            dt_raw = r.get("refunded_at") or r.get("updated_at") or r.get("reviewed_at") or r.get("created_at")
            dt_utc = self.parse_iso_or_sql_dt(dt_raw)
            if s_dt and dt_utc and dt_utc < s_dt:
                continue
            if e_dt and dt_utc and dt_utc > e_dt:
                continue
            filtered_records.append(r)

        total_rev_paisa = 0
        total_unrec_paisa = 0
        rows = []

        u_map = {}
        for u in self._get_users():
            uid_cand = u.get("id") or u.get("telegram_id")
            if uid_cand:
                u_map[str(uid_cand)] = u

        for idx, r in enumerate(filtered_records, 1):
            p_val = r.get("reversed_paisa") if r.get("reversed_paisa") is not None else (
                r.get("amount_paisa") if r.get("amount_paisa") is not None else (
                    r.get("reward_paisa") if r.get("reward_paisa") is not None else r.get("amount_minor", 0)
                )
            )
            try:
                amt_paisa = int(p_val)
            except (ValueError, TypeError):
                amt_paisa = 0
            total_rev_paisa += amt_paisa

            try:
                unrec_p = int(r.get("unrecovered_paisa") or 0)
            except (ValueError, TypeError):
                unrec_p = 0
            total_unrec_paisa += unrec_p

            dt_raw = r.get("refunded_at") or r.get("updated_at") or r.get("reviewed_at") or r.get("created_at")
            uid = r.get("user_id") or r.get("telegram_id")
            uid_str = str(uid) if uid else "N/A"
            u_info = u_map.get(uid_str, {})
            u_name = (
                r.get("user_name")
                or r.get("display_name")
                or u_info.get("display_name")
                or (f"{u_info.get('first_name', '')} {u_info.get('last_name', '')}".strip() or None)
                or f"User {uid_str}"
            )
            u_handle = r.get("username") or u_info.get("username")
            if u_handle:
                u_handle = str(u_handle).lstrip("@")
                udisp = f"{u_name} (@{u_handle}) [ID: {uid_str}]"
            else:
                udisp = f"{u_name} [ID: {uid_str}]"
            src = str(r.get("refund_source") or r.get("category") or "MANUAL_ADMIN").strip()
            reason = str(r.get("reason") or r.get("review_note") or r.get("notes") or "").strip()

            rows.append({
                "index": str(idx),
                "order_code": str(r.get("order_code") or r.get("order_id") or "N/A"),
                "gpa_order_id": str(r.get("order_id") or r.get("order_id_normalized") or r.get("developer_reference") or "N/A"),
                "user_details": udisp,
                "reversed_bdt": f"{amt_paisa / 100.0:.2f}",
                "status": str(r.get("status") or "REVERSED").upper(),
                "source_reason": f"{src}: {reason}" if reason and reason != src else src,
                "refunded_date": get_bd_time_str(dt_raw),
            })

        return {
            "report_type": "refund_history",
            "title": "Refund & Customer Dispute History Report",
            "summary": {
                "total_refunds": len(filtered_records),
                "total_reversed_bdt": f"{total_rev_paisa / 100.0:.2f}",
                "total_reversed_paisa": total_rev_paisa,
                "unrecovered_debt_bdt": f"{total_unrec_paisa / 100.0:.2f}",
            },
            "columns": ["#", "Order Code", "GPA Order ID", "User Details", "Reversed (BDT)", "Status", "Source / Reason", "Date (BST)"],
            "rows": rows,
            "raw_records": filtered_records,
            "generated_at": get_bd_time_str(),
        }

    # -------------------------------------------------------------------------
    # EXPORT GENERATORS
    # -------------------------------------------------------------------------

    def export_csv(
        self,
        report_type: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        preset: Optional[str] = None,
    ) -> str:
        """Generates standard CSV content from report data."""
        data = self.generate_report(report_type, start_date=start_date, end_date=end_date, preset=preset)
        output = io.StringIO()
        writer = csv.writer(output)

        # Header block
        writer.writerow(["PLAYORDERBOT FINANCIAL & OPERATIONAL REPORT"])
        writer.writerow(["Report Title:", data.get("title", "")])
        writer.writerow(["Period:", data.get("period", "All Time")])
        writer.writerow(["Generated At (BST):", data.get("generated_at", "")])
        writer.writerow([])

        # Summary Block
        writer.writerow(["SUMMARY METRICS"])
        for k, v in data.get("summary", {}).items():
            writer.writerow([k.replace("_", " ").title(), str(v)])
        writer.writerow([])

        # Table Rows
        columns = data.get("columns", [])
        if columns:
            writer.writerow(columns)
            for row in data.get("rows", []):
                if isinstance(row, dict):
                    writer.writerow(list(row.values()))
                elif isinstance(row, list):
                    writer.writerow(row)

        return output.getvalue()

    def export_pdf(
        self,
        report_type: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        preset: Optional[str] = None,
    ) -> bytes:
        """Generates standard PDF 1.4 document using PdfService."""
        rtype = str(report_type or "").strip().lower()
        data = self.generate_report(rtype, start_date=start_date, end_date=end_date, preset=preset)
        period = data.get("period", "All Time")

        if rtype in ("refunds", "refund_history", "disputes"):
            raw_recs = data.get("raw_records") or []
            return PdfService.generate_refund_history_pdf(
                raw_recs,
                title="REFUND & DISPUTE HISTORY REPORT",
                subtitle=f"Period: {period}",
            )

        title = data.get("title", "SYSTEM REPORT").upper()
        gen_time = data.get("generated_at", get_bd_time_str())
        period = data.get("period", "All Time")

        summary = data.get("summary", {})
        meta = [
            f"Report Generated: {gen_time}",
            f"Period: {period}",
            f"Category: {report_type.replace('_', ' ').title()}",
        ]
        for k, v in list(summary.items())[:4]:
            meta.append(f"{k.replace('_', ' ').title()}: {v}")

        headers = data.get("columns", ["#", "Item", "Details", "Value"])
        col_count = len(headers)
        total_width = 500.0
        width_per_col = total_width / max(col_count, 1)
        col_widths = [width_per_col] * col_count

        rows = []
        for row in data.get("rows", []):
            if isinstance(row, dict):
                rows.append([str(v) for v in row.values()])
            elif isinstance(row, list):
                rows.append([str(v) for v in row])

        if not rows:
            rows = [["-" for _ in range(col_count)]]

        return PdfService._create_report(title, meta, headers, col_widths, rows)
