"""
Order Summary Service for Client Bot.
Generates clean, native text-based Order Verification and Summary messages.

Following production design standards:
- Short, straightforward Telegram text layout.
- Exact required structure for verified orders:
    ✅ Order verified!
    Order: {google_play_order_id}
    Amount: {reward_quantity} {reward_type}
    Reward: {order_reward_bdt} BDT
    Credited to: Available balance

    💰 Your total balance now:
    • GPC: {current_gpc_balance}
    • Coupon: {current_coupon_balance}
    • Total: {current_total_bdt} BDT
- All financial calculations (currency conversion, ratios, rate application, ledger crediting)
  are performed accurately in backend services and NOT exposed as raw mathematical breakdowns.
- Post-credit user balances (GPC, Coupon, Total BDT) are dynamically fetched from the database.
"""

import json
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Any, Dict, Optional, Tuple

from app.services.gpc_coupon_service import (
    CURRENCY_CONVERSION_RATIOS,
    DEFAULT_COUPON_RATE,
    DEFAULT_GPC_RATE,
)

SECTION_DIVIDER = "━━━━━━━━━━━━━━━━"


def _clean_num(val: Any) -> str:
    """Formats numeric value cleanly without unnecessary trailing zeros or scientific notation."""
    if val is None:
        return "0"
    try:
        d = Decimal(str(val))
    except (InvalidOperation, ValueError, TypeError):
        return str(val)
    if d == d.to_integral():
        return str(d.quantize(Decimal("1")))
    s = str(d.normalize())
    if "E" in s:
        s = f"{d:f}"
    return s


def _format_bdt(val: Any) -> str:
    """Formats BDT currency: integer if whole number (e.g. 80, 340), or 2 decimals if fractional (e.g. 159.20)."""
    if val is None:
        return "0"
    try:
        d = Decimal(str(val))
    except (InvalidOperation, ValueError, TypeError):
        return str(val)
    if d == d.to_integral():
        return str(d.quantize(Decimal("1")))
    return f"{d:.2f}"


def _sanitize_md(text: str) -> str:
    """Escapes underscores in plain text to prevent Markdown parsing errors."""
    if not text:
        return ""
    if "`" not in text:
        return text.replace("_", "\\_")


def _resolve_default_rates_from_repo(repo: Any) -> Tuple[float, float]:
    """Resolves authoritative operational default rates for GPC and Coupon from repository settings."""
    def_gpc = float(DEFAULT_GPC_RATE)
    def_coupon = float(DEFAULT_COUPON_RATE)
    if repo and hasattr(repo, "get_setting"):
        try:
            raw_cfg = repo.get_setting("reward_rates_config")
            if raw_cfg:
                cfg = json.loads(raw_cfg) if isinstance(raw_cfg, str) else raw_cfg
                if isinstance(cfg, dict):
                    if "GPC" in cfg and isinstance(cfg["GPC"], dict) and "rate_bdt" in cfg["GPC"]:
                        def_gpc = float(cfg["GPC"]["rate_bdt"])
                    if "Coupon" in cfg and isinstance(cfg["Coupon"], dict) and "rate_bdt" in cfg["Coupon"]:
                        def_coupon = float(cfg["Coupon"]["rate_bdt"])
            raw_g = repo.get_setting("rate_gpc_bdt") or repo.get_setting("rate_usa_gpc_usd")
            if raw_g:
                def_gpc = float(raw_g)
            raw_c = repo.get_setting("rate_coupon_bdt") or repo.get_setting("rate_coupon_usd")
            if raw_c:
                def_coupon = float(raw_c)
            elif repo.get_setting("default_reward_bdt_paisa"):
                def_coupon = float(repo.get_setting("default_reward_bdt_paisa")) / 100.0
        except Exception:
            pass
    return def_gpc, def_coupon
    return text


def generate_order_summary(
    order_data: Optional[Dict[str, Any]] = None,
    order_id: Optional[str] = None,
    category: Optional[str] = None,
    currency: Optional[str] = None,
    amount: Optional[Any] = None,
    reward_bdt: Optional[Any] = None,
    status: Optional[str] = None,
    lang: str = "en",
    is_credit_successful: bool = False,
    rejection_reason: Optional[str] = None,
    user_balance: Optional[Dict[str, Any]] = None,
    current_gpc_balance: Optional[Any] = None,
    current_coupon_balance: Optional[Any] = None,
    current_total_bdt: Optional[Any] = None,
    repo: Optional[Any] = None,
) -> str:
    """
    Generates the clean text-based Order Submission message.
    
    For verified & credited orders:
    ✅ Order verified!
    Order: {google_play_order_id}
    Amount: {reward_quantity} {reward_type}
    Reward: {order_reward_bdt} BDT
    Credited to: Available balance

    💰 Your total balance now:
    • GPC: {current_gpc_balance}
    • Coupon: {current_coupon_balance}
    • Total: {current_total_bdt} BDT
    """
    if order_data is None:
        order_data = {}

    norm_lang = (lang or "en").strip().lower()
    if norm_lang not in ("en", "bn", "zh"):
        norm_lang = "en"

    # 1. Order ID
    oid = (
        order_id
        or order_data.get("order_id_normalized")
        or order_data.get("order_id")
        or order_data.get("order_code")
        or order_data.get("raw_order_id")
        or "N/A"
    )

    # 2. Category / Reward Type
    raw_cat = (
        category
        or order_data.get("item_type")
        or order_data.get("category")
        or order_data.get("order_type")
        or "Coupon"
    )
    cat_norm = "GPC" if str(raw_cat).strip().upper() == "GPC" else "Coupon"
    reward_type = cat_norm

    # 3. Currency & Ratio
    curr = (currency or order_data.get("currency") or "USD").strip().upper()
    applied_r = order_data.get("applied_conversion_ratio")
    if applied_r is not None:
        try:
            ratio = Decimal(str(applied_r))
        except Exception:
            ratio = CURRENCY_CONVERSION_RATIOS.get(curr, Decimal("1"))
    elif repo and hasattr(repo, "pricing_service") and repo.pricing_service:
        try:
            r_val = repo.pricing_service.get_ratio(curr)
            ratio = Decimal(str(r_val)) if not isinstance(r_val, Decimal) else r_val
        except Exception:
            ratio = CURRENCY_CONVERSION_RATIOS.get(curr, Decimal("1"))
    elif repo is not None:
        try:
            from app.services.pricing_service import PricingService
            _p_svc = PricingService(firestore_repo=repo)
            r_val = _p_svc.get_ratio(curr)
            ratio = Decimal(str(r_val)) if not isinstance(r_val, Decimal) else r_val
        except Exception:
            ratio = CURRENCY_CONVERSION_RATIOS.get(curr, Decimal("1"))
    else:
        ratio = CURRENCY_CONVERSION_RATIOS.get(curr, Decimal("1"))

    if not isinstance(ratio, Decimal):
        try:
            ratio = Decimal(str(ratio))
        except Exception:
            ratio = Decimal("1")
    if ratio <= Decimal("0"):
        ratio = Decimal("1")

    # 4. Listed / Rounded Amount
    raw_amt = (
        amount
        if amount is not None
        else order_data.get("rounded_amount")
        if order_data.get("rounded_amount") is not None
        else order_data.get("list_price")
        if order_data.get("list_price") is not None
        else order_data.get("amount")
    )
    try:
        amt_dec = Decimal(str(raw_amt)) if raw_amt is not None else Decimal("0.0")
    except (InvalidOperation, ValueError, TypeError):
        amt_dec = Decimal("0.0")

    # 5. Quantity Calculation
    quantity_dec = (amt_dec / ratio) if ratio > Decimal("0") else Decimal("0")
    quantity_str = _clean_num(quantity_dec)

    # 6. Status Determination
    raw_status = (
        status
        or order_data.get("submission_status")
        or order_data.get("status")
        or "APPROVED"
    ).strip().upper()

    is_approved = raw_status in ("APPROVED", "VERIFIED", "CREDITED", "AUTO_CREDITED") or is_credit_successful
    is_rejected = raw_status in (
        "REJECTED",
        "REJECTED_BY_API",
        "ORDER_EXPIRED",
        "PURCHASE_BEFORE_COMMON_START",
        "PURCHASE_BEFORE_TODAY_2PM_BST",
        "DATE_UNVERIFIABLE",
    )
    is_review_pending = raw_status in ("PENDING_REVIEW", "UNDER_REVIEW", "MANUAL_REVIEW_QUEUED", "PURCHASE_PENDING", "GPC_PENDING_VERIFICATION", "PENDING_VERIFICATION")
    is_refunded = raw_status in ("REFUNDED", "REFUND_RECONCILED")

    # If is_credit_successful was explicitly passed, treat as verified/approved
    if is_credit_successful:
        is_approved = True
        is_rejected = False
        is_review_pending = False
        is_refunded = False

    # -------------------------------------------------------------------------
    # A. VERIFIED SUCCESS MESSAGE (Clean text format)
    # -------------------------------------------------------------------------
    if is_approved:
        # Dynamic post-credit balance resolution
        gpc_bal = current_gpc_balance
        coupon_bal = current_coupon_balance
        total_bdt = current_total_bdt

        if gpc_bal is None or coupon_bal is None or total_bdt is None:
            ub = user_balance or order_data.get("user_balance")
            if not ub and repo and order_data:
                uid = order_data.get("user_id") or order_data.get("telegram_id")
                if uid and hasattr(repo, "get_user_balance"):
                    try:
                        ub = repo.get_user_balance(int(uid))
                    except Exception:
                        pass

            # Authoritative default rates from repo settings
            def_gpc, def_coupon = _resolve_default_rates_from_repo(repo)

            if ub and isinstance(ub, dict):
                if gpc_bal is None:
                    gpc_bal = ub.get("available_gpc", ub.get("gpc_balance", 0))
                if coupon_bal is None:
                    coupon_bal = ub.get("available_coupon", ub.get("coupon_balance", 0))
                if total_bdt is None:
                    if ub.get("available_paisa") is not None:
                        total_bdt = Decimal(str(ub.get("available_paisa", 0))) / Decimal("100")
                    else:
                        c_rate = def_coupon
                        g_rate = def_gpc
                        uid_val = order_data.get("user_id") or order_data.get("telegram_id")
                        if repo and hasattr(repo, "get_user") and uid_val:
                            try:
                                u_rec = repo.get_user(int(uid_val))
                                if isinstance(u_rec, dict) and u_rec.get("custom_rate_enabled"):
                                    if u_rec.get("custom_coupon_rate_bdt"):
                                        c_rate = float(u_rec["custom_coupon_rate_bdt"])
                                    elif u_rec.get("custom_rate_bdt"):
                                        c_rate = float(u_rec["custom_rate_bdt"])
                                    if u_rec.get("custom_gpc_rate_bdt"):
                                        g_rate = float(u_rec["custom_gpc_rate_bdt"])
                            except Exception:
                                pass
                        try:
                            g_val = float(gpc_bal or 0)
                            c_val = float(coupon_bal or 0)
                            total_bdt = (g_val * g_rate) + (c_val * c_rate)
                        except Exception:
                            total_bdt = Decimal("0")

        # Fallback if no user_balance provided (e.g. isolated unit test)
        if gpc_bal is None:
            gpc_bal = quantity_dec if cat_norm == "GPC" else Decimal("0")
        if coupon_bal is None:
            coupon_bal = quantity_dec if cat_norm == "Coupon" else Decimal("0")
        if total_bdt is None:
            def_gpc, def_coupon = _resolve_default_rates_from_repo(repo)
            c_rate = def_coupon
            g_rate = def_gpc
            uid_val = order_data.get("user_id") or order_data.get("telegram_id")
            if repo and hasattr(repo, "get_user") and uid_val:
                try:
                    u_rec = repo.get_user(int(uid_val))
                    if isinstance(u_rec, dict) and u_rec.get("custom_rate_enabled"):
                        if u_rec.get("custom_coupon_rate_bdt"):
                            c_rate = float(u_rec["custom_coupon_rate_bdt"])
                        elif u_rec.get("custom_rate_bdt"):
                            c_rate = float(u_rec["custom_rate_bdt"])
                        if u_rec.get("custom_gpc_rate_bdt"):
                            g_rate = float(u_rec["custom_gpc_rate_bdt"])
                except Exception:
                    pass
            try:
                g_val = float(gpc_bal or 0)
                c_val = float(coupon_bal or 0)
                total_bdt = (g_val * g_rate) + (c_val * c_rate)
            except Exception:
                total_bdt = Decimal("0")

        gpc_str = _clean_num(gpc_bal)
        coupon_str = _clean_num(coupon_bal)
        total_str = _format_bdt(total_bdt)

        # Exact order reward calculation (in BDT, preserving 1 BDT = 100 paisa)
        order_reward_paisa = None
        if reward_bdt is not None:
            try:
                order_reward_paisa = int(round(Decimal(str(reward_bdt)) * Decimal("100")))
            except Exception:
                order_reward_paisa = None

        if order_reward_paisa is None and order_data:
            raw_paisa = order_data.get("reward_amount_minor")
            if raw_paisa is None:
                raw_paisa = order_data.get("reward_amount_paisa")
            if raw_paisa is not None:
                try:
                    order_reward_paisa = int(raw_paisa)
                except Exception:
                    order_reward_paisa = None

        if order_reward_paisa is None or order_reward_paisa == 0:
            # Determine effective rate based on user custom rate or authoritative default rates
            def_gpc, def_coupon = _resolve_default_rates_from_repo(repo)
            effective_rate = Decimal(str(def_gpc)) if cat_norm == "GPC" else Decimal(str(def_coupon))
            uid_val = order_data.get("user_id") or order_data.get("telegram_id")
            user_rec = None
            if repo and hasattr(repo, "get_user") and uid_val:
                try:
                    user_rec = repo.get_user(int(uid_val))
                except Exception:
                    user_rec = None

            if isinstance(user_rec, dict) and user_rec.get("custom_rate_enabled"):
                if cat_norm == "GPC" and user_rec.get("custom_gpc_rate_bdt"):
                    try:
                        c_val = Decimal(str(user_rec["custom_gpc_rate_bdt"]))
                        if c_val > Decimal("0"):
                            effective_rate = c_val
                    except Exception:
                        pass
                elif cat_norm == "Coupon" and user_rec.get("custom_coupon_rate_bdt"):
                    try:
                        c_val = Decimal(str(user_rec["custom_coupon_rate_bdt"]))
                        if c_val > Decimal("0"):
                            effective_rate = c_val
                    except Exception:
                        pass
                elif user_rec.get("custom_rate_bdt"):
                    try:
                        c_val = Decimal(str(user_rec["custom_rate_bdt"]))
                        if c_val > Decimal("0"):
                            effective_rate = c_val
                    except Exception:
                        pass
            elif order_data.get("custom_rate_enabled") and order_data.get("custom_rate_bdt"):
                try:
                    c_val = Decimal(str(order_data["custom_rate_bdt"]))
                    if c_val > Decimal("0"):
                        effective_rate = c_val
                except Exception:
                    pass
            elif user_balance and user_balance.get("custom_rate_enabled") and user_balance.get("custom_rate_bdt"):
                try:
                    c_val = Decimal(str(user_balance["custom_rate_bdt"]))
                    if c_val > Decimal("0"):
                        effective_rate = c_val
                except Exception:
                    pass

            order_reward_paisa = int(round(quantity_dec * effective_rate * Decimal("100")))

        order_reward_bdt = Decimal(order_reward_paisa) / Decimal("100")
        order_reward_str = _format_bdt(order_reward_bdt)

        return (
            "✅ Order verified!\n"
            f"Order: {oid}\n"
            f"Amount: {quantity_str} {reward_type}\n"
            f"Reward: {order_reward_str} BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            f"• GPC: {gpc_str}\n"
            f"• Coupon: {coupon_str}\n"
            f"• Total: {total_str} BDT"
        )

    def _format_friendly_reason(raw_r: str) -> str:
        if not raw_r:
            return "Verification criteria not met."
        if "PURCHASE_BEFORE_COMMON_START" in raw_r:
            return "This purchase was completed before our system eligibility start date and cannot be accepted for rewards."
        if "ORDER_EXPIRED" in raw_r:
            return "This order has exceeded the maximum submission timeframe (30 days) and has expired."
        return raw_r

    # -------------------------------------------------------------------------
    # B. REJECTED MESSAGE
    # -------------------------------------------------------------------------
    if is_rejected:
        raw_reason = rejection_reason or order_data.get("review_note") or "Verification criteria not met."
        reason = _format_friendly_reason(raw_reason)
        if norm_lang == "bn":
            return (
                "❌ অর্ডার যাচাইকরণ ব্যর্থ হয়েছে\n\n"
                f"{reason}\n\n"
                "এই অর্ডারটিতে রিওয়ার্ড প্রদান করা সম্ভব নয়।"
            )
        elif norm_lang == "zh":
            return (
                "❌ 订单验证失败\n\n"
                f"{reason}\n\n"
                "该订单无法发放奖励。"
            )
        else:
            return (
                "❌ Order Verification Failed\n\n"
                f"{reason}\n\n"
                "This order cannot be credited."
            )

    # -------------------------------------------------------------------------
    # C. REFUNDED MESSAGE
    # -------------------------------------------------------------------------
    if is_refunded:
        if norm_lang == "bn":
            return (
                "🔄 অর্ডার রিফান্ড করা হয়েছে\n\n"
                f"অর্ডার: {oid}\n"
                "স্ট্যাটাস: REFUNDED\n\n"
                "এই অর্ডারটি Google Play-তে রিফান্ড করা হয়েছে।"
            )
        elif norm_lang == "zh":
            return (
                "🔄 订单已退款\n\n"
                f"订单编号：{oid}\n"
                "状态：REFUNDED\n\n"
                "该订单已在 Google Play 退款।"
            )
        else:
            return (
                "🔄 Order Refunded\n\n"
                f"Order: {oid}\n"
                "Status: REFUNDED\n\n"
                "This order was refunded on Google Play."
            )

    # -------------------------------------------------------------------------
    # D. PENDING REVIEW MESSAGE
    # -------------------------------------------------------------------------
    raw_reason = rejection_reason or order_data.get("review_note") or "Order queued for verification."
    reason = _format_friendly_reason(raw_reason)
    if norm_lang == "bn":
        return (
            "⏳ অর্ডার পর্যালোচনার জন্য অপেক্ষারত\n\n"
            f"অর্ডার: {oid}\n"
            "স্ট্যাটাস: PENDING_REVIEW\n\n"
            f"{reason}"
        )
    elif norm_lang == "zh":
        return (
            "⏳ 订单待审核\n\n"
            f"订单编号：{oid}\n"
            "状态：PENDING_REVIEW\n\n"
            f"{reason}"
        )
    else:
        return (
            "⏳ Order Queued for Review\n\n"
            f"Order: {oid}\n"
            "Status: `PENDING_REVIEW`\n\n"
            f"{reason}"
        )
