"""
Admin Dashboard & Analytics Service for PlayOrderBot.

Implements:
1. Asia/Dhaka (UTC+6) calendar boundary calculations.
2. In-memory 30-second TTL aggregate caching.
3. KPI aggregation across users, orders, balances, and payouts.
4. Operational DAU / WAU calculation (distinct users who submitted >= 1 order).
5. Chart.js multi-series analytics buckets (orders, DAU, disbursements, status).
6. Recent activity timeline stream with payment destination masking.
7. Future-dated record exclusion and safe null division handling.
"""

from datetime import datetime, timezone, timedelta
from decimal import Decimal
import logging
import re
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("PlayOrderBot.Services.AdminDashboard")

DHAKA_TZ = timezone(timedelta(hours=6))
CACHE_TTL_SECONDS = 30.0

_DASHBOARD_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


def get_dhaka_now() -> datetime:
    """Returns current datetime in Asia/Dhaka (UTC+6)."""
    return datetime.now(timezone.utc).astimezone(DHAKA_TZ)


def parse_iso_or_sql_dt(val: Any) -> Optional[datetime]:
    """Safely parses timestamp string or datetime object into UTC datetime."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    raw = str(val).strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if not dt.tzinfo:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        # Check if float/int timestamp in milliseconds or seconds
        num = float(raw)
        if num > 1e11:
            return datetime.fromtimestamp(num / 1000.0, tz=timezone.utc)
        elif num > 1e8:
            return datetime.fromtimestamp(num, tz=timezone.utc)
    except (ValueError, OverflowError):
        pass
    return None


def get_period_boundaries(
    period: str = "today",
    start_date_str: Optional[str] = None,
    end_date_str: Optional[str] = None,
    now_dt: Optional[datetime] = None,
) -> Tuple[datetime, datetime, str]:
    """
    Computes (start_utc, end_utc, period_name) based on Asia/Dhaka calendar days.
    """
    ref_dhaka = (now_dt.astimezone(DHAKA_TZ) if now_dt else get_dhaka_now())
    today_start = ref_dhaka.replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = today_start + timedelta(days=1) - timedelta(microseconds=1)

    norm_period = (period or "today").strip().lower()

    if norm_period == "today":
        start_dhaka = today_start
        end_dhaka = today_end
    elif norm_period == "yesterday":
        start_dhaka = today_start - timedelta(days=1)
        end_dhaka = today_start - timedelta(microseconds=1)
    elif norm_period in ("7d", "last_7_days", "last7days"):
        start_dhaka = today_start - timedelta(days=6)
        end_dhaka = today_end
    elif norm_period in ("30d", "last_30_days", "last30days"):
        start_dhaka = today_start - timedelta(days=29)
        end_dhaka = today_end
    elif norm_period in ("this_month", "thismonth"):
        start_dhaka = today_start.replace(day=1)
        end_dhaka = today_end
    elif norm_period in ("last_month", "lastmonth"):
        first_of_this_month = today_start.replace(day=1)
        last_month_end = first_of_this_month - timedelta(microseconds=1)
        start_dhaka = last_month_end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end_dhaka = last_month_end
    elif norm_period == "custom" and start_date_str and end_date_str:
        try:
            s_dt = datetime.strptime(start_date_str.strip(), "%Y-%m-%d").replace(tzinfo=DHAKA_TZ)
            e_dt = datetime.strptime(end_date_str.strip(), "%Y-%m-%d").replace(
                hour=23, minute=59, second=59, microsecond=999999, tzinfo=DHAKA_TZ
            )
            if s_dt > e_dt:
                s_dt, e_dt = e_dt, s_dt
            # Cap maximum window to 90 days
            if (e_dt - s_dt).days > 90:
                s_dt = e_dt - timedelta(days=90)
            start_dhaka = s_dt
            end_dhaka = e_dt
        except Exception:
            start_dhaka = today_start
            end_dhaka = today_end
    else:
        start_dhaka = today_start
        end_dhaka = today_end

    start_utc = start_dhaka.astimezone(timezone.utc)
    end_utc = end_dhaka.astimezone(timezone.utc)
    return start_utc, end_utc, norm_period


def mask_wallet_account(raw: Optional[str]) -> str:
    """Masks payment destination numbers (e.g. 01712345678 -> 017***5678)."""
    if not raw:
        return "N/A"
    clean = re.sub(r"[\s\-]", "", str(raw).strip())
    if len(clean) >= 8:
        return f"{clean[:3]}***{clean[-4:]}"
    elif len(clean) > 4:
        return f"{clean[:2]}***{clean[-2:]}"
    return "***"


def _extract_order_reward_bdt(ord_dict: Dict[str, Any]) -> Decimal:
    """Safely extracts confirmed reward amount in BDT from an order dictionary."""
    try:
        if ord_dict.get("reward_amount_bdt") is not None:
            return Decimal(str(ord_dict["reward_amount_bdt"]))
        if ord_dict.get("amount_bdt") is not None:
            return Decimal(str(ord_dict["amount_bdt"]))
        if ord_dict.get("reward_amount_minor") is not None:
            return Decimal(str(ord_dict["reward_amount_minor"])) / Decimal("100")
        if ord_dict.get("reward_amount_paisa") is not None:
            return Decimal(str(ord_dict["reward_amount_paisa"])) / Decimal("100")
        if ord_dict.get("amount_minor") is not None:
            return Decimal(str(ord_dict["amount_minor"])) / Decimal("100")
        if ord_dict.get("amount_paisa") is not None:
            return Decimal(str(ord_dict["amount_paisa"])) / Decimal("100")
    except Exception:
        pass
    return Decimal("0.0")


def clear_dashboard_cache() -> None:
    """Clears in-memory dashboard aggregate cache."""
    with _CACHE_LOCK:
        _DASHBOARD_CACHE.clear()


class AdminDashboardService:
    """Service providing aggregate analytics, charts, and recent activity for the Admin Control Center."""

    def __init__(self, firestore_repo: Optional[Any] = None) -> None:
        self.firestore_repo = firestore_repo

    def _get_repo(self) -> Any:
        if self.firestore_repo is not None:
            return self.firestore_repo
        from app.webhook import get_webhook_repository
        return get_webhook_repository()

    def get_overview(
        self,
        period: str = "today",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        bypass_cache: bool = False,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Calculates KPIs for dashboard overview with in-memory caching.
        """
        cache_key = f"overview_{period}_{start_date}_{end_date}"
        current_time = now_ts or datetime.now(timezone.utc).timestamp()

        if not bypass_cache:
            with _CACHE_LOCK:
                cached = _DASHBOARD_CACHE.get(cache_key)
                if cached:
                    ts, data = cached
                    if current_time - ts < CACHE_TTL_SECONDS:
                        return dict(data)

        ref_now = datetime.fromtimestamp(current_time, tz=timezone.utc)
        start_utc, end_utc, norm_period = get_period_boundaries(
            period=period,
            start_date_str=start_date,
            end_date_str=end_date,
            now_dt=ref_now,
        )

        repo = self._get_repo()

        def _safe_fetch_list(fetch_fn, label: str) -> List[Dict[str, Any]]:
            import time as _time
            for attempt in range(3):
                try:
                    res = fetch_fn()
                    return list(res) if res else []
                except Exception as exc:
                    if attempt < 2:
                        _time.sleep(0.05 * (attempt + 1))
                        continue
                    logger.warning("Dashboard overview %s query fallback to empty after retries: %s", label, exc)
                    return []
            return []

        # Query and aggregate data
        # For mock / in-memory or Firestore, fetch raw docs safely with retry
        orders: List[Dict[str, Any]] = []
        withdrawals: List[Dict[str, Any]] = []
        balances: List[Dict[str, Any]] = []
        users: List[Dict[str, Any]] = []

        if repo is None:
            logger.warning("Dashboard overview requested while repository is initializing; returning safe zero defaults.")
        elif hasattr(repo, "get_all_orders") and callable(repo.get_all_orders):
            orders = _safe_fetch_list(repo.get_all_orders, "orders")
            if hasattr(repo, "get_all_withdrawals"):
                withdrawals = _safe_fetch_list(repo.get_all_withdrawals, "withdrawals")
            if hasattr(repo, "get_all_balances"):
                balances = _safe_fetch_list(repo.get_all_balances, "balances")
            if hasattr(repo, "get_all_users"):
                users = _safe_fetch_list(repo.get_all_users, "users")
        elif hasattr(repo, "client") and repo.client is not None and not getattr(repo, "use_mock", False):
            col = repo.get_collection_name if hasattr(repo, "get_collection_name") else (lambda x: x)
            orders = _safe_fetch_list(lambda: [d.to_dict() for d in repo.client.collection(col("orders")).stream()], "orders")
            withdrawals = _safe_fetch_list(lambda: [d.to_dict() for d in repo.client.collection(col("withdrawals")).stream()], "withdrawals")
            balances = _safe_fetch_list(lambda: [d.to_dict() for d in repo.client.collection(col("balances")).stream()], "balances")
            users = _safe_fetch_list(lambda: [d.to_dict() for d in repo.client.collection(col("users")).stream()], "users")
        elif hasattr(repo, "_mock_data") and isinstance(repo._mock_data, dict):
            mock_data = repo._mock_data
            orders = list(mock_data.get("orders", {}).values())
            withdrawals = list(mock_data.get("withdrawals", {}).values())
            balances = list(mock_data.get("balances", {}).values())
            users = list(mock_data.get("users", {}).values())

        # Auto-trigger background pending order conversion if unmigrated pending records exist
        has_raw_pending = any(
            str(o.get("submission_status") or o.get("status") or "").upper() in ("PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "SUBMITTED")
            and not o.get("is_refunded") and o.get("financial_status") != "REVERSED"
            for o in orders
        )
        if has_raw_pending and not getattr(repo, "use_mock", False):
            try:
                import threading
                from app.services.order_service import OrderService
                from app.services.gpc_coupon_service import GpcCouponService
                def _bg_convert():
                    try:
                        gpc = GpcCouponService()
                        os_svc = OrderService(firestore_repo=repo, gpc_coupon_service=gpc)
                        os_svc.auto_approve_all_pending_orders()
                    except Exception as exc:
                        logger.warning("Background auto_approve_all_pending_orders error: %s", exc)
                threading.Thread(target=_bg_convert, name="dash-auto-approve-pending", daemon=True).start()
            except Exception:
                pass

        # 1. User aggregations
        seen_user_ids: Set[int] = set()
        deduped_users: List[Dict[str, Any]] = []
        for u in users:
            uid = u.get("id") or u.get("telegram_id")
            if uid is not None:
                try:
                    uid_int = int(uid)
                    if uid_int in seen_user_ids:
                        continue
                    seen_user_ids.add(uid_int)
                except (ValueError, TypeError):
                    pass
            deduped_users.append(u)

        total_registered_users = len(deduped_users)
        new_users_in_period = 0
        for u in deduped_users:
            raw_ts = u.get("created_at") or u.get("registered_at")
            u_created = parse_iso_or_sql_dt(raw_ts)
            if u_created and start_utc <= u_created <= end_utc and u_created <= ref_now:
                new_users_in_period += 1

        # 2. Orders & DAU/WAU aggregations
        total_orders = len(orders)
        period_orders = 0
        pending_orders = 0
        raw_pending_orders = 0
        approved_orders = 0
        period_approved_orders = 0
        rejected_orders = 0
        period_rejected_orders = 0
        period_confirmed_order_volume_bdt = Decimal("0.0")
        total_confirmed_order_volume_bdt = Decimal("0.0")
        period_distinct_users: Set[int] = set()
        dau_distinct_users: Set[int] = set()
        wau_distinct_users: Set[int] = set()
        oldest_pending_order_dt: Optional[datetime] = None

        dau_cutoff = ref_now - timedelta(hours=24)
        wau_cutoff = ref_now - timedelta(days=7)
        dhaka_today_start = ref_now.astimezone(DHAKA_TZ).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

        for o in orders:
            o_created = parse_iso_or_sql_dt(o.get("created_at"))
            # Exclude future-dated records (clock drift/malformed)
            if o_created and o_created > ref_now + timedelta(seconds=60):
                continue

            status = str(o.get("submission_status") or o.get("status") or "").upper()
            amt_bdt = _extract_order_reward_bdt(o)

            # Under zero-pending policy: pure "PENDING" orders are auto-credited / auto-approved
            is_pending_status = status in ("PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "SUBMITTED")
            if is_pending_status and (o.get("is_refunded") is True or o.get("financial_status") == "REVERSED"):
                is_pending_status = False

            if is_pending_status:
                raw_pending_orders += 1
                if o_created and (oldest_pending_order_dt is None or o_created < oldest_pending_order_dt):
                    oldest_pending_order_dt = o_created

            if status == "PENDING":
                approved_orders += 1
                total_confirmed_order_volume_bdt += amt_bdt
                o_decision_dt = (
                    parse_iso_or_sql_dt(o.get("reviewed_at"))
                    or parse_iso_or_sql_dt(o.get("approved_at"))
                    or o_created
                )
                if o_decision_dt and start_utc <= o_decision_dt <= end_utc:
                    period_confirmed_order_volume_bdt += amt_bdt
                    period_approved_orders += 1
            elif status in ("PENDING_REVIEW", "PENDING_VERIFICATION", "SUBMITTED"):
                pending_orders += 1
            elif status in ("APPROVED", "COMPLETED"):
                approved_orders += 1
                total_confirmed_order_volume_bdt += amt_bdt
                o_decision_dt = (
                    parse_iso_or_sql_dt(o.get("reviewed_at"))
                    or parse_iso_or_sql_dt(o.get("approved_at"))
                    or o_created
                )
                if o_decision_dt and start_utc <= o_decision_dt <= end_utc:
                    period_confirmed_order_volume_bdt += amt_bdt
                    period_approved_orders += 1
            elif status in ("REJECTED", "CANCELLED"):
                rejected_orders += 1
                o_decision_dt = (
                    parse_iso_or_sql_dt(o.get("reviewed_at"))
                    or o_created
                )
                if o_decision_dt and start_utc <= o_decision_dt <= end_utc:
                    period_rejected_orders += 1

            if o_created and start_utc <= o_created <= end_utc:
                period_orders += 1
                uid = o.get("user_id")
                if uid is not None:
                    try:
                        period_distinct_users.add(int(uid))
                    except (ValueError, TypeError):
                        pass

            if o_created and o_created <= ref_now:
                uid = o.get("user_id")
                if uid is not None:
                    try:
                        uid_int = int(uid)
                        if o_created > dau_cutoff or o_created >= dhaka_today_start:
                            dau_distinct_users.add(uid_int)
                        if o_created >= wau_cutoff:
                            wau_distinct_users.add(uid_int)
                    except (ValueError, TypeError):
                        pass

        resolved_orders = approved_orders + rejected_orders
        approval_rate = (
            round((approved_orders / resolved_orders) * 100.0, 1)
            if resolved_orders > 0
            else None
        )
        rejection_rate = (
            round((rejected_orders / resolved_orders) * 100.0, 1)
            if resolved_orders > 0
            else None
        )

        # 3. Withdrawal aggregations
        total_withdrawals = len(withdrawals)
        pending_withdrawals = 0
        pending_withdrawals_bdt = Decimal("0.0")
        paid_withdrawals = 0
        total_paid_bdt = Decimal("0.0")
        period_paid_bdt = Decimal("0.0")
        period_paid_count = 0
        oldest_pending_payout_dt: Optional[datetime] = None

        active_statuses = {"REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"}

        for w in withdrawals:
            w_created = parse_iso_or_sql_dt(w.get("created_at"))
            w_reviewed = parse_iso_or_sql_dt(w.get("reviewed_at")) or w_created
            if w_created and w_created > ref_now + timedelta(seconds=60):
                continue

            status = (w.get("status") or "").upper()
            amt_minor = int(w.get("amount_minor") or 0)
            amt_bdt = Decimal(str(amt_minor)) / Decimal("100")

            if status in active_statuses:
                pending_withdrawals += 1
                pending_withdrawals_bdt += amt_bdt
                if w_created:
                    if oldest_pending_payout_dt is None or w_created < oldest_pending_payout_dt:
                        oldest_pending_payout_dt = w_created
            elif status == "PAID":
                paid_withdrawals += 1
                total_paid_bdt += amt_bdt
                if w_reviewed and start_utc <= w_reviewed <= end_utc:
                    period_paid_bdt += amt_bdt
                    period_paid_count += 1

        # 4. Financial balance aggregations (single authoritative Double-Entry Financial Ledger)
        try:
            from app.services.ledger_service import LedgerService
            _ls_dash = LedgerService(firestore_repo=repo)
            _bulk_bals = _ls_dash.compute_all_users_authoritative_balances(users_list=users)
            _seen_bal_objs = set()
            total_available_paisa = 0
            total_reserved_paisa = 0
            for u in users:
                if not isinstance(u, dict):
                    continue
                for k in ("telegram_id", "user_id", "uid", "id", "username"):
                    v = u.get(k)
                    if v is not None and str(v).strip():
                        b_obj = _bulk_bals.get(str(v).strip().lower())
                        if isinstance(b_obj, dict):
                            if id(b_obj) not in _seen_bal_objs:
                                _seen_bal_objs.add(id(b_obj))
                                total_available_paisa += int(b_obj.get("available_paisa", 0) or 0)
                                total_reserved_paisa += int(b_obj.get("reserved_paisa", 0) or 0)
                            break
        except Exception:
            total_available_paisa = sum(int(b.get("available_paisa") or b.get("balance_minor") or 0) for b in balances)
            total_reserved_paisa = sum(int(b.get("reserved_paisa") or b.get("pending_minor") or 0) for b in balances)
        total_available_bdt = float(Decimal(str(total_available_paisa)) / Decimal("100"))
        total_reserved_bdt = float(Decimal(str(total_reserved_paisa)) / Decimal("100"))

        # 5. Queue health & Server status
        oldest_order_age_minutes = 0
        if oldest_pending_order_dt:
            delta = ref_now - oldest_pending_order_dt
            oldest_order_age_minutes = max(0, int(delta.total_seconds() / 60))

        oldest_payout_age_minutes = 0
        if oldest_pending_payout_dt:
            delta = ref_now - oldest_pending_payout_dt
            oldest_payout_age_minutes = max(0, int(delta.total_seconds() / 60))

        # Strictly decoupled Server Health and Queue Status
        # Since pending orders are auto-approved, queue health is driven by FIFO withdrawals
        server_status = "Online"
        if pending_withdrawals <= 5:
            queue_status = "Normal"
        elif pending_withdrawals <= 15:
            queue_status = "Busy"
        else:
            queue_status = "Backlogged"

        result = {
            "success": True,
            "timestamp": ref_now.isoformat(),
            "timezone": "Asia/Dhaka",
            "period": norm_period,
            "server_status": server_status,
            "period_boundaries": {
                "start_utc": start_utc.isoformat(),
                "end_utc": end_utc.isoformat(),
                "start_dhaka": start_utc.astimezone(DHAKA_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "end_dhaka": end_utc.astimezone(DHAKA_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            },
            "kpis": {
                "total_users": total_registered_users,
                "new_users_today": new_users_in_period,
                "active_users_dau": len(dau_distinct_users),
                "active_users_wau": len(wau_distinct_users),
                "active_users_period": len(period_distinct_users),
                "total_orders": total_orders,
                "orders_count": period_orders,
                "pending_orders": pending_orders,
                "approved_orders": period_approved_orders if norm_period != "all" else approved_orders,
                "total_approved_orders": approved_orders,
                "period_approved_orders": period_approved_orders,
                "rejected_orders": period_rejected_orders if norm_period != "all" else rejected_orders,
                "total_rejected_orders": rejected_orders,
                "period_rejected_orders": period_rejected_orders,
                "approval_rate_pct": approval_rate,
                "rejection_rate_pct": rejection_rate,
                "confirmed_order_volume_bdt": float(period_confirmed_order_volume_bdt),
                "total_confirmed_order_volume_bdt": float(total_confirmed_order_volume_bdt),
                "total_withdrawals": total_withdrawals,
                "pending_withdrawals": pending_withdrawals,
                "pending_withdrawals_bdt": float(pending_withdrawals_bdt),
                "paid_withdrawals": paid_withdrawals,
                "total_paid_bdt": float(total_paid_bdt),
                "payouts_disbursed_bdt": float(period_paid_bdt),
                "payouts_count": period_paid_count,
                "total_available_bdt": total_available_bdt,
                "total_reserved_bdt": total_reserved_bdt,
                "total_user_balance_bdt": total_available_bdt + total_reserved_bdt,
            },
            "queue_health": {
                "pending_orders": raw_pending_orders,
                "pending_payouts": pending_withdrawals,
                "oldest_order_age_minutes": oldest_order_age_minutes,
                "oldest_payout_age_minutes": oldest_payout_age_minutes,
                "status": queue_status,
            },
        }

        # Cache result
        with _CACHE_LOCK:
            _DASHBOARD_CACHE[cache_key] = (current_time, result)

        return result

    def get_charts(
        self,
        period: str = "7d",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Generates daily aggregated series data for Chart.js.
        """
        ref_now = datetime.fromtimestamp(now_ts or datetime.now(timezone.utc).timestamp(), tz=timezone.utc)
        start_utc, end_utc, norm_period = get_period_boundaries(
            period=period,
            start_date_str=start_date,
            end_date_str=end_date,
            now_dt=ref_now,
        )

        repo = self._get_repo()

        def _safe_fetch_chart_list(fetch_fn, label: str) -> List[Dict[str, Any]]:
            import time as _time
            for attempt in range(3):
                try:
                    res = fetch_fn()
                    return list(res) if res else []
                except Exception as exc:
                    if attempt < 2:
                        _time.sleep(0.05 * (attempt + 1))
                        continue
                    logger.warning("Dashboard charts %s query fallback to empty after retries: %s", label, exc)
                    return []
            return []

        orders: List[Dict[str, Any]] = []
        withdrawals: List[Dict[str, Any]] = []

        if repo is None:
            logger.warning("Dashboard charts requested while repository is initializing; returning safe zero series.")
        elif hasattr(repo, "get_all_orders") and callable(repo.get_all_orders):
            orders = _safe_fetch_chart_list(repo.get_all_orders, "orders")
            if hasattr(repo, "get_all_withdrawals"):
                withdrawals = _safe_fetch_chart_list(repo.get_all_withdrawals, "withdrawals")
        elif hasattr(repo, "client") and repo.client is not None and not getattr(repo, "use_mock", False):
            col = repo.get_collection_name if hasattr(repo, "get_collection_name") else (lambda x: x)
            orders = _safe_fetch_chart_list(lambda: [d.to_dict() for d in repo.client.collection(col("orders")).stream()], "orders")
            withdrawals = _safe_fetch_chart_list(lambda: [d.to_dict() for d in repo.client.collection(col("withdrawals")).stream()], "withdrawals")
        elif hasattr(repo, "_mock_data") and isinstance(repo._mock_data, dict):
            mock_data = repo._mock_data
            orders = list(mock_data.get("orders", {}).values())
            withdrawals = list(mock_data.get("withdrawals", {}).values())

        # Build list of days in Asia/Dhaka
        cur_day = start_utc.astimezone(DHAKA_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        end_day = end_utc.astimezone(DHAKA_TZ).replace(hour=0, minute=0, second=0, microsecond=0)

        day_labels: List[str] = []
        while cur_day <= end_day:
            day_labels.append(cur_day.strftime("%Y-%m-%d"))
            cur_day += timedelta(days=1)

        daily_orders: Dict[str, int] = {d: 0 for d in day_labels}
        daily_order_volume_bdt: Dict[str, float] = {d: 0.0 for d in day_labels}
        daily_dau_sets: Dict[str, Set[int]] = {d: set() for d in day_labels}
        daily_payouts_bdt: Dict[str, float] = {d: 0.0 for d in day_labels}
        daily_gpc: Dict[str, int] = {d: 0 for d in day_labels}
        daily_coupon: Dict[str, int] = {d: 0 for d in day_labels}
        daily_approved: Dict[str, int] = {d: 0 for d in day_labels}
        daily_rejected: Dict[str, int] = {d: 0 for d in day_labels}

        seen_order_ids: Set[str] = set()
        for o in orders:
            oid = str(o.get("order_code") or o.get("order_id") or o.get("id") or "")
            if oid:
                if oid in seen_order_ids:
                    continue
                seen_order_ids.add(oid)

            o_dt = parse_iso_or_sql_dt(o.get("created_at"))
            if not o_dt or o_dt > ref_now or not (start_utc <= o_dt <= end_utc):
                continue
            d_str = o_dt.astimezone(DHAKA_TZ).strftime("%Y-%m-%d")
            if d_str in daily_orders:
                daily_orders[d_str] += 1
                uid = o.get("user_id")
                if uid is not None:
                    try:
                        daily_dau_sets[d_str].add(int(uid))
                    except (ValueError, TypeError):
                        pass

                item_type = str(o.get("item_type") or "").upper()
                if item_type == "GPC":
                    daily_gpc[d_str] += 1
                elif item_type == "COUPON":
                    daily_coupon[d_str] += 1

                status = str(o.get("submission_status") or o.get("status") or "").upper()
                if status in ("APPROVED", "COMPLETED"):
                    daily_approved[d_str] += 1
                    amt_bdt = _extract_order_reward_bdt(o)
                    daily_order_volume_bdt[d_str] = round(float(Decimal(str(daily_order_volume_bdt[d_str])) + amt_bdt), 2)
                elif status in ("REJECTED", "CANCELLED"):
                    daily_rejected[d_str] += 1

        seen_withdrawal_ids: Set[str] = set()
        for w in withdrawals:
            wid = str(w.get("withdrawal_id") or w.get("payout_id") or w.get("id") or "")
            if wid:
                if wid in seen_withdrawal_ids:
                    continue
                seen_withdrawal_ids.add(wid)

            if (w.get("status") or "").upper() != "PAID":
                continue
            w_dt = parse_iso_or_sql_dt(w.get("reviewed_at")) or parse_iso_or_sql_dt(w.get("created_at"))
            if not w_dt or w_dt > ref_now or not (start_utc <= w_dt <= end_utc):
                continue
            d_str = w_dt.astimezone(DHAKA_TZ).strftime("%Y-%m-%d")
            if d_str in daily_payouts_bdt:
                amt_bdt = float(Decimal(str(w.get("amount_minor") or 0)) / Decimal("100"))
                daily_payouts_bdt[d_str] = round(daily_payouts_bdt[d_str] + amt_bdt, 2)

        return {
            "success": True,
            "period": norm_period,
            "labels": day_labels,
            "datasets": {
                "order_volume_bdt": [daily_order_volume_bdt[d] for d in day_labels],
                "orders_count": [daily_orders[d] for d in day_labels],
                "dau_count": [len(daily_dau_sets[d]) for d in day_labels],
                "disbursements_bdt": [daily_payouts_bdt[d] for d in day_labels],
                "gpc_count": [daily_gpc[d] for d in day_labels],
                "coupon_count": [daily_coupon[d] for d in day_labels],
                "approved_count": [daily_approved[d] for d in day_labels],
                "rejected_count": [daily_rejected[d] for d in day_labels],
            },
        }

    def get_recent_activity(self, limit: int = 15) -> List[Dict[str, Any]]:
        """
        Returns recent timeline events from orders, withdrawals, and audit logs.
        """
        repo = self._get_repo()
        if repo is None:
            return []

        events: List[Dict[str, Any]] = []

        mock_orders: List[Dict[str, Any]] = []
        mock_withdrawals: List[Dict[str, Any]] = []
        mock_audits: List[Dict[str, Any]] = []
        mock_users: List[Dict[str, Any]] = []

        if hasattr(repo, "get_all_orders") and callable(repo.get_all_orders):
            try:
                res = repo.get_all_orders(limit=limit)
                if isinstance(res, list):
                    mock_orders = res[:limit]
            except Exception:
                pass
            if hasattr(repo, "get_all_withdrawals") and callable(repo.get_all_withdrawals):
                try:
                    res = repo.get_all_withdrawals(limit=limit)
                    if isinstance(res, list):
                        mock_withdrawals = res[:limit]
                except Exception:
                    pass
            if hasattr(repo, "get_recent_audit_logs") and callable(repo.get_recent_audit_logs):
                try:
                    res = repo.get_recent_audit_logs(limit=limit)
                    if isinstance(res, list):
                        mock_audits = res[:limit]
                except Exception:
                    pass
            if hasattr(repo, "get_all_users") and callable(repo.get_all_users):
                try:
                    res = repo.get_all_users(limit=limit)
                    if isinstance(res, list):
                        mock_users = res[:limit]
                except Exception:
                    pass
        elif hasattr(repo, "client") and repo.client is not None and not getattr(repo, "use_mock", False):
            try:
                col = repo.get_collection_name if hasattr(repo, "get_collection_name") else (lambda x: x)
                mock_orders = [d.to_dict() for d in repo.client.collection(col("orders")).order_by("created_at", direction="DESCENDING").limit(limit).stream()]
                mock_withdrawals = [d.to_dict() for d in repo.client.collection(col("withdrawals")).order_by("created_at", direction="DESCENDING").limit(limit).stream()]
                mock_audits = [d.to_dict() for d in repo.client.collection(col("audit_logs")).order_by("created_at", direction="DESCENDING").limit(limit).stream()]
                try:
                    mock_users = [d.to_dict() for d in repo.client.collection(col("users")).order_by("created_at", direction="DESCENDING").limit(limit).stream()]
                except Exception:
                    mock_users = [d.to_dict() for d in repo.client.collection(col("users")).limit(limit).stream()]
            except Exception as exc:
                logger.error("Error fetching recent activity: %s", exc)
        elif hasattr(repo, "_mock_data") and isinstance(repo._mock_data, dict):
            mock_orders = list(repo._mock_data.get("orders", {}).values())[:limit]
            mock_withdrawals = list(repo._mock_data.get("withdrawals", {}).values())[:limit]
            mock_audits = list(repo._mock_data.get("audit_logs", {}).values())[:limit]
            mock_users = list(repo._mock_data.get("users", {}).values())[:limit]

        for o in mock_orders:
            code = o.get("order_code") or f"ORD-{str(o.get('id', ''))}"
            status_val = (o.get("submission_status") or "PENDING").upper()
            ts_str = str(o.get("created_at") or "")
            events.append({
                "id": f"evt_order_{code}",
                "type": "order",
                "title": f"Order #{code} submitted ({o.get('item_type') or 'Product'})",
                "status": status_val,
                "user_id": o.get("user_id"),
                "timestamp": ts_str,
                "time": ts_str,
                "details": f"Reward: ৳{float(Decimal(str(o.get('reward_amount_minor') or 0)) / Decimal('100')):.2f} BDT",
            })

        for w in mock_withdrawals:
            code = w.get("payout_code") or f"PAY-{str(w.get('id', ''))}"
            masked = mask_wallet_account(w.get("wallet_details") or w.get("recipient_wallet"))
            status_val = (w.get("status") or "REQUESTED").upper()
            ts_str = str(w.get("created_at") or "")
            events.append({
                "id": f"evt_payout_{code}",
                "type": "withdrawal",
                "title": f"Withdrawal #{code} ({w.get('payment_method') or w.get('method') or 'Wallet'})",
                "status": status_val,
                "user_id": w.get("user_id"),
                "timestamp": ts_str,
                "time": ts_str,
                "details": f"Amount: ৳{float(Decimal(str(w.get('amount_minor') or 0)) / Decimal('100')):.2f} BDT to {masked}",
            })

        for a in mock_audits:
            ts_str = str(a.get("created_at") or "")
            events.append({
                "id": f"evt_audit_{a.get('id') or str(a.get('created_at'))}",
                "type": "audit",
                "title": f"Admin Action: {a.get('action')}",
                "status": "INFO",
                "user_id": a.get("actor_telegram_id"),
                "timestamp": ts_str,
                "time": ts_str,
                "details": f"{a.get('entity_type', '')} {a.get('entity_id', '')} {a.get('details', '')}".strip(),
            })

        seen_user_ids: Set[str] = set()
        for u in mock_users:
            raw_uid = u.get("id") or u.get("telegram_id")
            uid_str = str(raw_uid) if raw_uid is not None else ""
            if not uid_str or uid_str in seen_user_ids:
                continue
            seen_user_ids.add(uid_str)
            raw_ts = u.get("created_at") or u.get("registered_at") or ""
            ts_str = str(raw_ts)
            username = u.get("username")
            masked_user = f"@{username[:2]}***" if username and len(username) > 2 else f"User {uid_str}"
            events.append({
                "id": f"evt_user_{uid_str}",
                "type": "user",
                "title": f"New User Registered ({masked_user})",
                "status": "ACTIVE",
                "user_id": raw_uid,
                "timestamp": ts_str,
                "time": ts_str,
                "details": f"Account Status: {(u.get('account_status') or 'ACTIVE').upper()}",
            })

        # Sort reverse chronologically
        events.sort(key=lambda x: str(x.get("timestamp", "")), reverse=True)
        return events[:limit]


_dashboard_service_instance: Optional[AdminDashboardService] = None


def get_dashboard_service(firestore_repo: Optional[Any] = None) -> AdminDashboardService:
    """Returns singleton/factory instance of AdminDashboardService."""
    global _dashboard_service_instance
    if _dashboard_service_instance is None or firestore_repo is not None:
        _dashboard_service_instance = AdminDashboardService(firestore_repo=firestore_repo)
    return _dashboard_service_instance
