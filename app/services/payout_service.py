"""
Payout and withdrawal management service for bKash and Nagad.
Enforces transactional balance reservation, double-spend prevention, and auditable releases.
"""

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid
from app.database.connection import Database
from app.services.ledger_service import LedgerService
from app.services.user_service import is_user_suspended

logger = logging.getLogger("PlayOrderBot.Services.Payout")

BINANCE_USDT_CONVERSION_RATE = Decimal("129")


def _is_binance_payment_method(payment_method: Any) -> bool:
    """Returns True when payment method refers to Binance / USDT rail."""
    m = str(payment_method or "").strip().lower()
    return m in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in m


def calculate_binance_usdt(amount_bdt: Any, rate_bdt: Optional[Any] = None) -> Decimal:
    """
    Calculates USDT payout amount from BDT using the active Binance rate (defaults to 129 BDT = 1 USDT).
    Formula: USDT Amount = Eligible BDT Amount / Rate
    Rounds to 2 decimal places using ROUND_HALF_UP.
    """
    dec_bdt = Decimal(str(amount_bdt))
    eff_rate = BINANCE_USDT_CONVERSION_RATE
    if rate_bdt is not None:
        try:
            r_dec = Decimal(str(rate_bdt).strip())
            if r_dec > Decimal("0"):
                eff_rate = r_dec
        except Exception:
            pass
    return (dec_bdt / eff_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class PayoutService:
    _runtime_payouts: List[Dict[str, Any]] = []

    def __init__(
        self,
        db: Optional[Database] = None,
        ledger_service: Optional[LedgerService] = None,
        firestore_repo: Optional[Any] = None,
        payment_method_service: Optional[Any] = None,
        settings_service: Optional[Any] = None,
        order_service: Optional[Any] = None,
    ) -> None:
        self.db = db
        self.ledger_service = ledger_service
        self.firestore_repo = firestore_repo
        self._payment_method_service = payment_method_service
        self.settings_service = settings_service
        self.order_service = order_service

    def get_binance_usdt_rate(self) -> Decimal:
        """Resolves the live configured Binance USDT/BDT conversion rate dynamically."""
        from config import get_binance_usdt_bdt_rate
        return get_binance_usdt_bdt_rate(
            settings_service=self.settings_service,
            firestore_repo=self.firestore_repo,
            db=self.db,
        )

    def get_binance_usdt_rate_display(self) -> str:
        """Returns clean display string for the live Binance USDT/BDT rate."""
        from config import format_binance_rate
        return format_binance_rate(self.get_binance_usdt_rate())

    @property
    def payment_method_service(self) -> Any:
        if self._payment_method_service is None and self.firestore_repo is not None:
            try:
                from app.services.payment_method_service import PaymentMethodService
                self._payment_method_service = PaymentMethodService(firestore_repo=self.firestore_repo)
            except Exception:
                pass
        return self._payment_method_service

    @payment_method_service.setter
    def payment_method_service(self, value: Any) -> None:
        self._payment_method_service = value

    @staticmethod
    def validate_wallet_number(wallet: str) -> bool:
        """Validates standard 11-digit Bangladeshi mobile wallet numbers (e.g. 017xxxxxxxx)."""
        cleaned = re.sub(r"[\s\-]", "", wallet.strip())
        return bool(re.match(r"^01[3-9]\d{8}$", cleaned))

    @staticmethod
    def validate_rocket_number(wallet: str) -> bool:
        """Validates 11- or 12-digit Bangladeshi Rocket (DBBL) mobile/account numbers (e.g. 017xxxxxxxx or 017xxxxxxxxx)."""
        cleaned = re.sub(r"[\s\-]", "", wallet.strip())
        return bool(re.match(r"^01[3-9]\d{8,9}$", cleaned))

    def count_user_payouts_today(self, user_id: int, payment_method: Optional[str] = None) -> int:
        """
        Counts the number of withdrawal payouts requested by a user today (UTC date)
        for a specific payment method / rail, or across all rails if payment_method is None.
        Excludes rejected and cancelled payouts.
        """
        r_key = payment_method.strip().lower() if payment_method else None
        if r_key and self.payment_method_service:
            r_key = self.payment_method_service.resolve_rail_key(payment_method)

        payouts = self.list_user_payouts(user_id, limit=100)
        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        count = 0
        for p in payouts:
            if not isinstance(p, dict):
                continue
            st = str(p.get("status") or "").upper()
            if st in ("REJECTED", "CANCELLED", "FAILED"):
                continue

            created = str(p.get("created_at") or p.get("requested_at") or "")
            if not created.startswith(today_prefix):
                if "T" in created:
                    date_part = created.split("T")[0]
                    if date_part != today_prefix:
                        continue
                else:
                    date_part = created.split(" ")[0] if " " in created else created
                    if date_part != today_prefix:
                        continue

            if r_key:
                m_val = str(p.get("payment_method") or p.get("method") or p.get("payout_method") or "").strip().lower()
                if self.payment_method_service:
                    m_key = self.payment_method_service.resolve_rail_key(m_val)
                else:
                    m_key = m_val

                if m_key == r_key or r_key in m_val:
                    count += 1
            else:
                count += 1

        return count

    def get_effective_user_overall_daily_limit(self, user_id: int) -> int:
        """Resolves user-specific overall daily withdrawal limit (count). 0 means unlimited."""
        user = None
        if self.firestore_repo is not None:
            if hasattr(self.firestore_repo, "get_user_by_telegram_id"):
                user = self.firestore_repo.get_user_by_telegram_id(user_id)
            if not isinstance(user, dict) and hasattr(self.firestore_repo, "get_user"):
                user = self.firestore_repo.get_user(user_id)
        if user is None and self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cur = conn.execute("SELECT * FROM users WHERE telegram_id = ? OR id = ?;", (user_id, user_id))
                    r = cur.fetchone()
                    if r:
                        user = dict(r)
            except Exception:
                pass
        if isinstance(user, dict):
            val = user.get("daily_withdrawal_limit_count") or user.get("overall_daily_withdrawal_limit")
            if val is not None and str(val).strip() != "":
                try:
                    return max(0, int(val))
                except (ValueError, TypeError):
                    pass
        return 0

    def get_effective_daily_method_limit(self, user_id: int, payment_method: str) -> int:
        """
        Resolves effective per-user daily withdrawal count limit for a specific user and method.
        Hierarchy:
        1. User-wise method override (daily_method_limits[rail_key]).
           If configured (int > 0), it takes precedence over the method's per-user default limit.
        2. Payment method per-user configuration (daily_user_withdrawal_count_limit / daily_limit_count).
           If configured (int > 0), each individual user may withdraw up to this count per day on this method.
        3. Default: 0 (unlimited per user).
        """
        r_key = payment_method.strip().lower()
        if self.payment_method_service:
            r_key = self.payment_method_service.resolve_rail_key(payment_method)

        # 1. Check user profile for override
        user = None
        if self.firestore_repo is not None:
            if hasattr(self.firestore_repo, "get_user_by_telegram_id"):
                user = self.firestore_repo.get_user_by_telegram_id(user_id)
            if not isinstance(user, dict) and hasattr(self.firestore_repo, "get_user"):
                user = self.firestore_repo.get_user(user_id)

        if user is None and self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cur = conn.execute("SELECT * FROM users WHERE telegram_id = ? OR id = ?;", (user_id, user_id))
                    r = cur.fetchone()
                    if r:
                        user = dict(r)
            except Exception:
                pass

        if isinstance(user, dict):
            u_limits = user.get("daily_method_limits") or user.get("method_daily_limits")
            if isinstance(u_limits, str):
                try:
                    import json
                    u_limits = json.loads(u_limits)
                except Exception:
                    u_limits = None
            if isinstance(u_limits, dict):
                val = u_limits.get(r_key)
                if val is None or str(val).strip() == "":
                    for k, v in u_limits.items():
                        if k:
                            norm_k = self.payment_method_service.resolve_rail_key(k) if self.payment_method_service else str(k).strip().lower()
                            if norm_k == r_key:
                                val = v
                                break
                if val is not None and str(val).strip() != "":
                    try:
                        parsed_val = int(val)
                        if parsed_val > 0:
                            return parsed_val
                    except (ValueError, TypeError):
                        pass

        # 2. Check payment method per-user daily withdrawal count limit
        if self.payment_method_service:
            cfg = self.payment_method_service.get_rail_config(r_key)
            if cfg:
                dl = None
                for k in (
                    "daily_user_withdrawal_count_limit",
                    "daily_limit_count",
                    "daily_withdrawal_limit",
                    "max_daily_withdrawals",
                ):
                    if cfg.get(k) is not None and str(cfg.get(k)).strip() != "":
                        dl = cfg.get(k)
                        break
                if dl is not None and str(dl).strip() != "":
                    try:
                        parsed_dl = int(dl)
                        if parsed_dl > 0:
                            return parsed_dl
                    except (ValueError, TypeError):
                        pass

        return 0

    def request_payout(
        self,
        user_id: int,
        amount_paisa: int,
        payment_method: str,
        recipient_wallet: str,
        min_payout_paisa: int = 5000,
        idempotency_key: Optional[str] = None,
        preferred_method: Optional[str] = None,
        skip_live_refund_check: bool = False,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Creates a payout request and reserves the amount transactionally in the ledger.
        Supports idempotent retries via `idempotency_key` without reserving funds twice.
        """
        try:
            amount_paisa = int(round(float(amount_paisa)))
        except (TypeError, ValueError):
            return False, "INVALID_AMOUNT: Invalid withdrawal amount.", None
        try:
            min_payout_paisa = int(round(float(min_payout_paisa)))
        except (TypeError, ValueError):
            min_payout_paisa = 5000

        if is_user_suspended(user_id, db=self.db, firestore_repo=self.firestore_repo):
            logger.warning("Blocked payout request for suspended user_id=%s", user_id)
            return (
                False,
                "ACCOUNT_SUSPENDED: Account is suspended and cannot request withdrawals.",
                None,
            )

        # Pre-withdrawal Google Play refund check (skipped on interactive Telegram confirm callback
        # which relies on SQLite balance + 12-hour background schedule to stay <200ms).
        if not skip_live_refund_check and self.order_service is not None and hasattr(self.order_service, "check_user_orders_for_refunds"):
            try:
                self.order_service.check_user_orders_for_refunds(user_id, max_orders=25, min_interval_seconds=0.0)
            except Exception as ref_exc:
                logger.debug("Pre-withdrawal refund check skipped/error for user %s: %s", user_id, ref_exc)

        if self.payment_method_service:
            r_key = self.payment_method_service.resolve_rail_key(payment_method)
            if not self.payment_method_service.is_rail_active(r_key):
                return (
                    False,
                    f"PAYMENT_METHOD_DISABLED: Payout rail '{payment_method}' is currently disabled for maintenance.",
                    None,
                )

        # Check overall daily withdrawal count limit (User-wise override)
        overall_limit = self.get_effective_user_overall_daily_limit(user_id)
        if overall_limit > 0:
            today_total = self.count_user_payouts_today(user_id, payment_method=None)
            if today_total >= overall_limit:
                logger.warning(
                    "User %s exceeded overall daily withdrawal limit: count=%d, limit=%d",
                    user_id, today_total, overall_limit,
                )
                return (
                    False,
                    f"DAILY_LIMIT_REACHED: Daily withdrawal limit reached. You can submit up to {overall_limit} withdrawal(s) per day. You can try again tomorrow or use another available payment method.",
                    None,
                )

        # Check per-method daily withdrawal count limit (Global + User-wise override)
        effective_limit = self.get_effective_daily_method_limit(user_id, payment_method)
        if effective_limit > 0:
            today_count = self.count_user_payouts_today(user_id, payment_method)
            if today_count >= effective_limit:
                logger.warning(
                    "User %s exceeded daily withdrawal limit for %s: count=%d, limit=%d",
                    user_id, payment_method, today_count, effective_limit,
                )
                return (
                    False,
                    f"DAILY_LIMIT_REACHED: Daily withdrawal limit reached for {payment_method}. You can submit up to {effective_limit} withdrawal(s) per day. You can try again tomorrow or use another available payment method.",
                    None,
                )

        # Check for global or user-specific min/max withdrawal amount bounds
        global_max_paisa: int = 0
        if self.firestore_repo is not None and hasattr(self.firestore_repo, "get_setting"):
            try:
                raw_max = self.firestore_repo.get_setting("max_payout_bdt_paisa")
                if raw_max is not None and str(raw_max).strip():
                    global_max_paisa = int(str(raw_max).strip())
            except (ValueError, TypeError):
                pass
        if global_max_paisa == 0 and self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cur = conn.execute("SELECT value FROM settings WHERE key = 'max_payout_bdt_paisa';")
                    r = cur.fetchone()
                    if r and r["value"]:
                        global_max_paisa = int(str(r["value"]).strip())
            except Exception:
                pass

        user_obj = None
        if self.firestore_repo is not None:
            if hasattr(self.firestore_repo, "get_user_by_telegram_id"):
                user_obj = self.firestore_repo.get_user_by_telegram_id(user_id)
            if not isinstance(user_obj, dict) and hasattr(self.firestore_repo, "get_user"):
                user_obj = self.firestore_repo.get_user(user_id)
        if isinstance(user_obj, dict):
            u_min = user_obj.get("user_min_payout_paisa")
            if u_min is None and user_obj.get("user_min_withdrawal_bdt"):
                try:
                    u_min = int(round(float(user_obj["user_min_withdrawal_bdt"]) * 100))
                except (ValueError, TypeError):
                    pass
            if u_min is not None and int(u_min) > 0:
                min_payout_paisa = int(u_min)

            u_max = user_obj.get("user_max_payout_paisa")
            if u_max is None and user_obj.get("user_max_withdrawal_bdt"):
                try:
                    u_max = int(round(float(user_obj["user_max_withdrawal_bdt"]) * 100))
                except (ValueError, TypeError):
                    pass
            if u_max is not None and int(u_max) > 0:
                global_max_paisa = int(u_max)

        # Global / User maximum withdrawal threshold check
        if global_max_paisa > 0 and amount_paisa > global_max_paisa:
            return (
                False,
                f"MAX_PAYOUT_ERROR: Maximum single withdrawal limit is {global_max_paisa / 100:.2f} BDT.",
                None,
            )

        if self.payment_method_service:
            r_key = self.payment_method_service.resolve_rail_key(payment_method)
            cfg = self.payment_method_service.get_rail_config(r_key)
            if cfg:
                effective_min = max(min_payout_paisa, int(cfg.get("min_amount_paisa") or 0))
                if amount_paisa < effective_min:
                    return (
                        False,
                        f"MIN_PAYOUT_ERROR: Minimum payout for {payment_method} is {effective_min / 100:.2f} BDT.",
                        None,
                    )
                effective_max = int(cfg.get("max_amount_paisa") or 0)
                if effective_max > 0 and amount_paisa > effective_max:
                    return (
                        False,
                        f"MAX_PAYOUT_ERROR: Maximum payout for {payment_method} is {effective_max / 100:.2f} BDT.",
                        None,
                    )

        if amount_paisa < min_payout_paisa:
            return (
                False,
                f"MIN_PAYOUT_ERROR: Minimum payout is {min_payout_paisa / 100:.2f} BDT.",
                None,
            )

        clean_idem = str(idempotency_key).strip() if idempotency_key else None
        active = self.get_user_active_payout(user_id)
        if active:
            if clean_idem and active.get("idempotency_key") == clean_idem:
                allow_replay = os.getenv("ALLOW_PAYOUT_IDEMPOTENT_REPLAY", "false").lower() in ("true", "1", "yes")
                if allow_replay:
                    return True, "SUCCESS", active
            return (
                False,
                "ACTIVE_PAYOUT_EXISTS: You already have an active withdrawal request in the queue.",
                None,
            )

        bal = None
        if self.firestore_repo is not None:
            bal = self.firestore_repo.get_user_balance(user_id)
        elif self.ledger_service is not None:
            bal = self.ledger_service.get_user_balance(user_id)

        if bal:
            avail_paisa = int(bal.get("available_paisa", 0))
            if avail_paisa < amount_paisa:
                return (
                    False,
                    f"INSUFFICIENT_BALANCE: Available balance is {avail_paisa / 100:.2f} BDT.",
                    None,
                )
            require_full = os.getenv("REQUIRE_FULL_BALANCE_WITHDRAWAL", "true").lower() not in ("false", "0", "no")
            if require_full and amount_paisa != avail_paisa:
                return (
                    False,
                    f"FULL_BALANCE_REQUIRED: Withdrawals must be for your entire available balance ({avail_paisa / 100:.2f} BDT). Partial withdrawals are not permitted.",
                    None,
                )

        pm_lower = str(payment_method or "").strip().lower()
        if pm_lower == "rocket" or "rocket" in pm_lower:
            mob = recipient_wallet.split("(")[0].strip() if "(" in recipient_wallet else recipient_wallet.strip()
            if not self.validate_rocket_number(mob):
                return (
                    False,
                    "INVALID_WALLET: Please provide a valid 11- or 12-digit Bangladeshi Rocket number.",
                    None,
                )
        elif pm_lower in ("bkash", "nagad", "upay", "cellfin", "cellfin (ibbl)") or payment_method in ("bKash", "Nagad", "Upay"):
            mob = recipient_wallet.split("(")[0].strip() if "(" in recipient_wallet else recipient_wallet.strip()
            if not self.validate_wallet_number(mob):
                return (
                    False,
                    "INVALID_WALLET: Please provide a valid 11-digit Bangladeshi mobile number.",
                    None,
                )
        elif not recipient_wallet or not str(recipient_wallet).strip():
            return (
                False,
                "INVALID_WALLET: Please provide a valid recipient account or UID.",
                None,
            )

        clean_idem = str(idempotency_key).strip() if idempotency_key else None
        if clean_idem:
            digest = hashlib.sha256(f"{int(user_id)}:{clean_idem}".encode("utf-8")).hexdigest()[:10].upper()
            payout_code = f"PAY-{digest}"
        else:
            payout_code = f"PAY-{uuid.uuid4().hex[:8].upper()}"

        is_binance = _is_binance_payment_method(payment_method)
        payout_currency = "USDT" if is_binance else "BDT"
        amount_bdt = Decimal(amount_paisa) / Decimal("100")
        binance_rate_dec = self.get_binance_usdt_rate() if is_binance else None
        conversion_rate = float(binance_rate_dec) if is_binance and binance_rate_dec is not None else None
        payout_amount_usdt = float(calculate_binance_usdt(amount_bdt, rate_bdt=binance_rate_dec)) if is_binance else None

        if self.firestore_repo is not None:
            try:
                ok, reason = self.firestore_repo.atomic_reserve_payout(
                    user_id=user_id,
                    payout_code=payout_code,
                    amount_minor=amount_paisa,
                    payment_method=payment_method,
                    recipient_wallet=recipient_wallet.strip(),
                    idempotency_key=clean_idem,
                    preferred_method=preferred_method,
                    payout_currency=payout_currency,
                    payout_amount_usdt=payout_amount_usdt,
                    conversion_rate=conversion_rate,
                )
                if ok:
                    target_code = (
                        reason.split(":", 1)[1]
                        if isinstance(reason, str) and reason.startswith("IDEMPOTENT_EXISTING:")
                        else payout_code
                    )
                    p = self.firestore_repo.get_payout_by_code(target_code)
                    if p and isinstance(p, dict) and "id" not in p:
                        p["id"] = p.get("payout_code", target_code)
                    return True, "SUCCESS", p
                elif reason == "INSUFFICIENT_FUNDS":
                    b = self.firestore_repo.get_user_balance(user_id)
                    return (
                        False,
                        f"INSUFFICIENT_BALANCE: Available balance is {b.get('available_paisa', 0) / 100:.2f} BDT.",
                        None,
                    )
                elif reason == "FULL_BALANCE_REQUIRED":
                    b = self.firestore_repo.get_user_balance(user_id)
                    return (
                        False,
                        f"FULL_BALANCE_REQUIRED: Withdrawals must be for your entire available balance ({b.get('available_paisa', 0) / 100:.2f} BDT). Partial withdrawals are not permitted.",
                        None,
                    )
                elif reason == "ACTIVE_PAYOUT_EXISTS":
                    return (
                        False,
                        "ACTIVE_PAYOUT_EXISTS: You already have an active withdrawal request in the queue.",
                        None,
                    )
                else:
                    return False, reason, None
            except Exception as exc:
                logger.error("Firestore atomic_reserve_payout failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}", None

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    # Check if user already has an active payout request under transaction lock
                    active_row = conn.execute(
                        """
                        SELECT id, payout_code FROM payout_requests
                        WHERE user_id = ? AND status IN ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING')
                        LIMIT 1;
                        """,
                        (user_id,),
                    ).fetchone()
                    if active_row:
                        return (
                            False,
                            "ACTIVE_PAYOUT_EXISTS: You already have an active withdrawal request in the queue.",
                            None,
                        )

                    # Check available balance under active transaction lock
                    balance = self.ledger_service.get_user_balance(user_id) if self.ledger_service else {"available_paisa": 0}
                    if balance["available_paisa"] < amount_paisa:
                        return (
                            False,
                            f"INSUFFICIENT_BALANCE: Available balance is {balance['available_paisa'] / 100:.2f} BDT.",
                            None,
                        )
                    if balance["available_paisa"] != amount_paisa:
                        return (
                            False,
                            f"FULL_BALANCE_REQUIRED: Withdrawals must be for your entire available balance ({balance['available_paisa'] / 100:.2f} BDT). Partial withdrawals are not permitted.",
                            None,
                        )

                    # Insert payout request
                    pref_val = str(preferred_method).strip() if preferred_method else "Not selected"
                    cursor = conn.execute(
                        """
                        INSERT INTO payout_requests (
                            payout_code, user_id, amount_minor, payment_method,
                            recipient_wallet, status, preferred_method,
                            payout_currency, payout_amount_usdt, conversion_rate
                        ) VALUES (?, ?, ?, ?, ?, 'REQUESTED', ?, ?, ?, ?);
                        """,
                        (
                            payout_code,
                            user_id,
                            amount_paisa,
                            payment_method,
                            recipient_wallet.strip(),
                            pref_val,
                            payout_currency,
                            payout_amount_usdt,
                            conversion_rate,
                        ),
                    )
                    payout_id = cursor.lastrowid

                    # Immediately reserve balance in ledger (negative amount locks funds)
                    idempotency_key = f"payout_reservation_{payout_id}"
                    if self.ledger_service:
                        self.ledger_service.append_entry(
                            user_id=user_id,
                            entry_type="PAYOUT_RESERVATION",
                            amount_minor=-amount_paisa,
                            created_by="SYSTEM",
                            related_payout_id=payout_id,
                            reason=f"Reservation for withdrawal {payout_code}",
                            idempotency_key=idempotency_key,
                            conn=conn,
                        )

                    row = conn.execute("SELECT * FROM payout_requests WHERE id = ?;", (payout_id,)).fetchone()
                    res = dict(row)
                    return True, "SUCCESS", res
            except sqlite3.IntegrityError as exc:
                logger.warning("DB IntegrityError in request_payout for user %s: %s", user_id, exc)
                return (
                    False,
                    "ACTIVE_PAYOUT_EXISTS: You already have an active withdrawal request in the queue.",
                    None,
                )
            except Exception as exc:
                logger.warning("DB request_payout fallback to in-memory: %s", exc)

        # In-Memory execution
        for p in self._runtime_payouts:
            if p["user_id"] == user_id and p["status"] in ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING'):
                return (
                    False,
                    "ACTIVE_PAYOUT_EXISTS: You already have an active withdrawal request in the queue.",
                    None,
                )

        balance = self.ledger_service.get_user_balance(user_id) if self.ledger_service else {"available_paisa": 0}
        if balance["available_paisa"] < amount_paisa:
            return (
                False,
                f"INSUFFICIENT_BALANCE: Available balance is {balance['available_paisa'] / 100:.2f} BDT.",
                None,
            )

        pref_val = str(preferred_method).strip() if preferred_method else "Not selected"
        payout_dict = {
            "id": len(self._runtime_payouts) + 1,
            "payout_code": payout_code,
            "user_id": user_id,
            "amount_minor": amount_paisa,
            "currency": "BDT",
            "payout_currency": payout_currency,
            "payout_amount_usdt": payout_amount_usdt,
            "conversion_rate": conversion_rate,
            "payment_method": payment_method,
            "recipient_wallet": recipient_wallet.strip(),
            "status": "REQUESTED",
            "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            "payment_reference": None,
            "reviewed_by": None,
            "reviewed_at": None,
            "review_note": None,
            "preferred_method": pref_val,
        }
        self._runtime_payouts.append(payout_dict)

        if self.ledger_service:
            self.ledger_service.append_entry(
                user_id=user_id,
                entry_type="PAYOUT_RESERVATION",
                amount_minor=-amount_paisa,
                created_by="SYSTEM",
                related_payout_id=payout_dict["id"],
                reason=f"Reservation for withdrawal {payout_code}",
                idempotency_key=f"payout_reservation_{payout_dict['id']}",
            )
        return True, "SUCCESS", payout_dict

    def format_admin_payout_details(self, payout: Dict[str, Any]) -> str:
        """
        Formats withdrawal details for admin review.
        """
        payout_code = str(payout.get("payout_code") or payout.get("id") or "")
        amt = f"{payout.get('amount_minor', 0) / 100:.2f}"
        status = payout.get("status", "REQUESTED")
        user_name = payout.get("user_name") or payout.get("first_name") or "N/A"
        tg_id = payout.get("telegram_id") or payout.get("user_id") or ""
        created_at = payout.get("created_at") or "N/A"

        is_binance = _is_binance_payment_method(payout.get("payment_method"))
        lines = [
            f"📋 **Withdrawal Request {payout_code}**",
            f"• **User Name:** {user_name}",
            f"• **Telegram ID:** `{tg_id}`",
            f"• **Amount:** {amt} BDT",
        ]
        if is_binance:
            from config import format_binance_rate
            raw_conv = payout.get("conversion_rate")
            rate_dec = None
            if raw_conv is not None:
                try:
                    c_dec = Decimal(str(raw_conv))
                    if c_dec > Decimal("0"):
                        rate_dec = c_dec
                except Exception:
                    pass
            if rate_dec is None:
                rate_dec = self.get_binance_usdt_rate()
            usdt_val = payout.get("payout_amount_usdt")
            if usdt_val is None:
                amt_dec = Decimal(payout.get("amount_minor", 0)) / Decimal("100")
                usdt_val = float(calculate_binance_usdt(amt_dec, rate_bdt=rate_dec))
            rate_disp = format_binance_rate(rate_dec)
            lines.append("• **Payout Currency:** USDT")
            lines.append(f"• **Calculated Payout:** {usdt_val:.2f} USDT (Rate: {rate_disp} BDT = 1 USDT)")
        lines.extend([
            f"• **Payment Method:** {payout.get('payment_method', '')}",
            f"• **Wallet/Account:** `{payout.get('recipient_wallet', '')}`",
            f"• **Request Date:** {created_at}",
            f"• **Status:** {status}",
        ])
        if status in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"):
            try:
                pos = self.get_queue_position(payout_code)
                lines.append(f"• **Queue Position:** #{pos}")
            except Exception:
                pass

        return "\n".join(lines)

    def list_user_payouts(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        """Lists payouts for a given user ordered newest first, supporting multiple storage backends."""
        uid = int(user_id)
        limit = max(1, limit)
        if self.firestore_repo is not None:
            try:
                payouts = self.firestore_repo.list_payouts_for_user(uid, limit=limit)
                if payouts is not None and len(payouts) > 0:
                    return payouts
            except Exception as exc:
                logger.error("PayoutService list_user_payouts firestore error: %s", exc)
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT * FROM payout_requests
                        WHERE user_id = ?
                        ORDER BY created_at DESC
                        LIMIT ?;
                        """,
                        (uid, limit),
                    )
                    rows = [dict(r) for r in cursor.fetchall()]
                    if rows:
                        return rows
            except Exception as exc:
                logger.error("PayoutService list_user_payouts db error: %s", exc)
        payouts = [
            dict(p) for p in self._runtime_payouts
            if p.get("user_id") == uid or p.get("telegram_id") == uid
            or str(p.get("user_id")) == str(uid) or str(p.get("telegram_id")) == str(uid)
        ]
        payouts.sort(key=lambda x: str(x.get("created_at") or x.get("updated_at") or ""), reverse=True)
        return payouts[:limit]

    def get_latest_user_payouts(self, user_id: int, count: int = 5) -> List[Dict[str, Any]]:
        """Returns the latest N payment/withdrawal records for the user regardless of status."""
        return self.list_user_payouts(user_id=user_id, limit=count)

    def get_user_active_payout(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Checks if the user currently has an active withdrawal request in the queue."""
        if self.firestore_repo is not None:
            try:
                active = self.firestore_repo.get_user_active_payout(user_id)
                if active:
                    if isinstance(active, dict) and "id" not in active:
                        active["id"] = active.get("payout_code")
                    return active
            except Exception:
                pass
            return None
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT * FROM payout_requests
                        WHERE user_id = ? AND status IN ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING')
                        ORDER BY created_at ASC
                        LIMIT 1;
                        """,
                        (user_id,),
                    )
                    row = cursor.fetchone()
                    if row:
                        return dict(row)
            except Exception:
                pass
            return None
        for p in self._runtime_payouts:
            if p["user_id"] == user_id and p["status"] in ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING'):
                return dict(p)
        return None

    def get_queue_position(self, payout_id: Any) -> int:
        """Calculates the 1-based sequential FIFO position of an active payout among all pending requests."""
        if self.firestore_repo is not None:
            try:
                return self.firestore_repo.get_payout_queue_position(payout_id)
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT id, created_at FROM payout_requests WHERE id = ? OR payout_code = ?;",
                        (payout_id, str(payout_id)),
                    )
                    target = cursor.fetchone()
                    if target:
                        target_id = target["id"]
                        target_time = target["created_at"]
                        cursor = conn.execute(
                            """
                            SELECT COUNT(*) as pos FROM payout_requests
                            WHERE status IN ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING')
                              AND (created_at < ? OR (created_at = ? AND id <= ?));
                            """,
                            (target_time, target_time, target_id),
                        )
                        row = cursor.fetchone()
                        return int(row["pos"]) if row else 1
            except Exception:
                pass

        # In-Memory position calculation
        pos = 0
        for p in self._runtime_payouts:
            if p["status"] in ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING'):
                pos += 1
                if p.get("id") == payout_id or str(p.get("payout_code")) == str(payout_id):
                    return pos
        return max(1, pos)

    def list_completed_payouts(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        """Lists all completed payouts for the user (status in 'PAID', 'COMPLETED')."""
        all_p = self.list_user_payouts(user_id=user_id, limit=limit * 2)
        completed = [p for p in all_p if str(p.get("status", "")).upper() in ("PAID", "COMPLETED")]
        return completed[:limit]

    def get_latest_completed_payouts(self, user_id: int, count: int = 5) -> List[Dict[str, Any]]:
        """Returns the latest N completed payouts for quick display."""
        return self.list_completed_payouts(user_id=user_id, limit=count)

    def get_payout_by_code(self, payout_code: str) -> Optional[Dict[str, Any]]:
        if self.firestore_repo is not None:
            try:
                p = self.firestore_repo.get_payout_by_code(payout_code)
                if p:
                    return p
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT p.*, u.telegram_id, u.username, u.first_name
                        FROM payout_requests p
                        JOIN users u ON p.user_id = u.id
                        WHERE p.payout_code = ?;
                        """,
                        (payout_code,),
                    )
                    row = cursor.fetchone()
                    if row:
                        return dict(row)
            except Exception:
                pass
        for p in self._runtime_payouts:
            if p["payout_code"] == payout_code:
                return dict(p)
        return None

    def get_pending_payouts(self, limit: int = 20) -> List[Dict[str, Any]]:
        if self.firestore_repo is not None:
            try:
                queue = self.firestore_repo.list_payout_queue(status="REQUESTED")
                return queue[:limit]
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT p.*, u.telegram_id, u.username
                        FROM payout_requests p
                        JOIN users u ON p.user_id = u.id
                        WHERE p.status IN ('REQUESTED', 'UNDER_REVIEW')
                        ORDER BY p.created_at ASC
                        LIMIT ?;
                        """,
                        (limit,),
                    )
                    return [dict(r) for r in cursor.fetchall()]
            except Exception:
                pass
        pending = [p for p in self._runtime_payouts if p["status"] in ('REQUESTED', 'UNDER_REVIEW')]
        return pending[:limit]

    def count_pending_payouts(self) -> int:
        if self.firestore_repo is not None:
            try:
                return self.firestore_repo.count_pending_payouts()
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT COUNT(*) as cnt FROM payout_requests WHERE status IN ('REQUESTED', 'UNDER_REVIEW');"
                    )
                    row = cursor.fetchone()
                    return int(row["cnt"]) if row else 0
            except Exception:
                pass
        return sum(1 for p in self._runtime_payouts if p["status"] in ('REQUESTED', 'UNDER_REVIEW'))

    def admin_process_payout(
        self,
        payout_code: str,
        admin_telegram_id: int,
        decision: str,
        payment_reference: str = "",
        review_note: str = "",
    ) -> Tuple[bool, str]:
        """
        Processes administrative payout decision.
        If PAID: records completion reference.
        If REJECTED: releases reserved funds back to user ledger via PAYOUT_RELEASE.
        """
        # In-Memory sync
        mem_target = None
        for p in self._runtime_payouts:
            if p["payout_code"] == payout_code:
                mem_target = p
                break

        if self.firestore_repo is not None:
            try:
                if decision == "PAID":
                    if not payment_reference or not payment_reference.strip():
                        return False, "TRANSACTION_REFERENCE_REQUIRED"
                    ok, reason = self.firestore_repo.atomic_complete_payout(
                        payout_code=payout_code,
                        admin_telegram_id=admin_telegram_id,
                        payment_reference=payment_reference.strip(),
                        review_note=review_note,
                    )
                    return ok, "PAID" if ok else reason
                elif decision in ("REJECT", "REJECTED"):
                    ok, reason = self.firestore_repo.atomic_reject_payout(
                        payout_code=payout_code,
                        admin_telegram_id=admin_telegram_id,
                        review_note=review_note,
                    )
                    return ok, "REJECTED" if ok else reason
                else:
                    return False, f"INVALID_DECISION: {decision}"
            except Exception as exc:
                logger.error("Firestore admin_process_payout failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        "SELECT * FROM payout_requests WHERE payout_code = ?;",
                        (payout_code,),
                    )
                    payout = cursor.fetchone()
                    if not payout:
                        return False, "PAYOUT_NOT_FOUND"

                    if payout["status"] not in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING"):
                        return False, f"ALREADY_PROCESSED: Current status is {payout['status']}"

                    payout_id = int(payout["id"])
                    user_id = int(payout["user_id"])
                    amount_paisa = int(payout["amount_minor"])

                    if decision == "PAID":
                        if not payment_reference or not payment_reference.strip():
                            return False, "TRANSACTION_REFERENCE_REQUIRED"

                        conn.execute(
                            """
                            UPDATE payout_requests
                            SET status = 'PAID',
                                payment_reference = ?,
                                reviewed_by = ?,
                                reviewed_at = CURRENT_TIMESTAMP,
                                review_note = ?,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (payment_reference.strip(), admin_telegram_id, review_note, payout_id),
                        )

                        # Update verified orders to PAID via FIFO in SQLite
                        try:
                            ord_cursor = conn.execute(
                                """
                                SELECT id, reward_amount_minor FROM orders
                                WHERE user_id = ?
                                  AND submission_status = 'APPROVED'
                                  AND (financial_status != 'PAID' OR financial_status IS NULL)
                                ORDER BY created_at ASC, id ASC;
                                """,
                                (user_id,),
                            )
                            ord_rows = ord_cursor.fetchall()
                            rem_paisa = amount_paisa
                            for orow in ord_rows:
                                if rem_paisa <= 0:
                                    break
                                oid_pk = orow["id"]
                                r_min = int(orow["reward_amount_minor"] or 0)
                                conn.execute(
                                    """
                                    UPDATE orders
                                    SET financial_status = 'PAID', updated_at = CURRENT_TIMESTAMP
                                    WHERE id = ?;
                                    """,
                                    (oid_pk,),
                                )
                                rem_paisa -= r_min
                        except Exception as ord_up_exc:
                            logger.warning("Error updating orders to PAID in SQLite: %s", ord_up_exc)

                        if self.ledger_service:
                            self.ledger_service.append_entry(
                                user_id=user_id,
                                entry_type="PAYOUT_COMPLETED",
                                amount_minor=0,
                                created_by=str(admin_telegram_id),
                                related_payout_id=payout_id,
                                reason=f"Disbursed via {payout['payment_method']} TrxID: {payment_reference.strip()}",
                                idempotency_key=f"payout_completed_{payout_id}",
                                conn=conn,
                            )
                        if mem_target:
                            mem_target["status"] = "PAID"
                            mem_target["payment_reference"] = payment_reference.strip()
                        return True, "PAID"

                    elif decision == "REJECT":
                        conn.execute(
                            """
                            UPDATE payout_requests
                            SET status = 'REJECTED',
                                reviewed_by = ?,
                                reviewed_at = CURRENT_TIMESTAMP,
                                review_note = ?,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?;
                            """,
                            (admin_telegram_id, review_note, payout_id),
                        )

                        if self.ledger_service:
                            self.ledger_service.append_entry(
                                user_id=user_id,
                                entry_type="PAYOUT_RELEASE",
                                amount_minor=amount_paisa,
                                created_by=str(admin_telegram_id),
                                related_payout_id=payout_id,
                                reason=f"Rejected payout released: {review_note}",
                                idempotency_key=f"payout_release_{payout_id}",
                                conn=conn,
                            )
                        if mem_target:
                            mem_target["status"] = "REJECTED"
                        return True, "REJECTED"
            except Exception as exc:
                logger.warning("DB admin_process_payout fallback to in-memory: %s", exc)

        # In-Memory fallback execution
        if not mem_target:
            return False, "PAYOUT_NOT_FOUND"
        if mem_target["status"] not in ("REQUESTED", "UNDER_REVIEW"):
            return False, f"ALREADY_PROCESSED: Current status is {mem_target['status']}"

        user_id = mem_target["user_id"]
        amount_paisa = mem_target["amount_minor"]

        if decision == "PAID":
            if not payment_reference or not payment_reference.strip():
                return False, "TRANSACTION_REFERENCE_REQUIRED"
            mem_target["status"] = "PAID"
            mem_target["payment_reference"] = payment_reference.strip()
            mem_target["reviewed_by"] = admin_telegram_id
            mem_target["reviewed_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            mem_target["review_note"] = review_note
            if self.ledger_service:
                self.ledger_service.append_entry(
                    user_id=user_id,
                    entry_type="PAYOUT_COMPLETED",
                    amount_minor=0,
                    created_by=str(admin_telegram_id),
                    related_payout_id=mem_target["id"],
                    reason=f"Disbursed via {mem_target['payment_method']} TrxID: {payment_reference.strip()}",
                    idempotency_key=f"payout_completed_{mem_target['id']}",
                )
            return True, "PAID"
        elif decision == "REJECT":
            mem_target["status"] = "REJECTED"
            mem_target["reviewed_by"] = admin_telegram_id
            mem_target["reviewed_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            mem_target["review_note"] = review_note
            if self.ledger_service:
                self.ledger_service.append_entry(
                    user_id=user_id,
                    entry_type="PAYOUT_RELEASE",
                    amount_minor=amount_paisa,
                    created_by=str(admin_telegram_id),
                    related_payout_id=mem_target["id"],
                    reason=f"Rejected payout released: {review_note}",
                    idempotency_key=f"payout_release_{mem_target['id']}",
                )
            return True, "REJECTED"
        return False, "INVALID_DECISION"

