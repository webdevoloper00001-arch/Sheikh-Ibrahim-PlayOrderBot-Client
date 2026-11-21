"""
Order Summary Service for Client Bot.
Generates comprehensive, authoritative Order Summary messages following order submission
and status transitions (Approved, Pending, Rejected, Refunded).

Enforces:
1. Reusable Order Summary format across Telegram bot handlers and admin notifications.
2. Generic ratio-based currency conversion display:
   - Hidden automatically when conversion ratio is 1:1 (e.g. USD, CHF, GBP).
   - Displayed dynamically when conversion ratio is NOT 1:1 (e.g. HKD, SAR, EUR, JPY, AUD).
3. Authoritative reward calculation:
   - GPC = ৳80 per unit
   - Coupon = ৳60 per unit
4. Accurate status presentation (Approved & Credited, Pending Verification, Under Review, Rejected, Refunded).
5. Clean Telegram Markdown formatting with horizontal dividers (━━━━━━━━━━━━━━━━).
6. Full localization across English (en), Bengali (bn), and Chinese (zh).
"""

from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Any, Dict, Optional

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


def _sanitize_md(text: str) -> str:
    """Escapes underscores in plain text to prevent Markdown parsing errors."""
    if not text:
        return ""
    if "`" not in text:
        return text.replace("_", "\\_")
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
) -> str:
    """
    Generates a detailed, separate Order Summary Message.
    
    Layout structure:
    🧾 ORDER SUMMARY
    🆔 Order ID: [Actual Order ID]
    ━━━━━━━━━━━━━━━━
    📦 ORDER DETAILS
    • Category: [GPC / Coupon]
    • Currency: [Actual Currency]
    • Listed / Rounded Amount: [Actual Amount] [Currency]
    [💱 CURRENCY CONVERSION] (omitted if ratio == 1)
    ━━━━━━━━━━━━━━━━
    🎁 REWARD CALCULATION
    • Reward Quantity: [Calculated GPC / Coupon]
    • Reward Rate: [৳80 per GPC / ৳60 per Coupon]
    • Total Reward: [Calculated BDT] BDT
    ━━━━━━━━━━━━━━━━
    📊 ORDER STATUS
    • Status: [Actual Order Status]
    ━━━━━━━━━━━━━━━━
    💰 BALANCE UPDATE
    [Accurate balance status message]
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

    # 2. Category
    raw_cat = (
        category
        or order_data.get("item_type")
        or order_data.get("category")
        or order_data.get("order_type")
        or "Coupon"
    )
    cat_norm = "GPC" if str(raw_cat).strip().upper() == "GPC" else "Coupon"

    # 3. Currency
    curr = (currency or order_data.get("currency") or "USD").strip().upper()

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

    amt_str = f"{amt_dec:.2f}"

    # 5. Conversion Ratio & Generic Display Rule
    ratio = CURRENCY_CONVERSION_RATIOS.get(curr, Decimal("1"))
    show_conversion = (ratio != Decimal("1"))

    # 6. Status Determination
    raw_status = (
        status
        or order_data.get("submission_status")
        or order_data.get("status")
        or "APPROVED"
    ).strip().upper()

    is_approved = raw_status in ("APPROVED", "VERIFIED", "CREDITED", "AUTO_CREDITED")
    is_gpc_pending = raw_status in ("GPC_PENDING_VERIFICATION", "PENDING_VERIFICATION")
    is_review_pending = raw_status in ("PENDING_REVIEW", "UNDER_REVIEW", "MANUAL_REVIEW_QUEUED", "PURCHASE_PENDING")
    is_rejected = raw_status in ("REJECTED", "REJECTED_BY_API", "ORDER_EXPIRED", "PURCHASE_BEFORE_COMMON_START", "PURCHASE_BEFORE_SYSTEM_START", "DATE_UNVERIFIABLE")
    is_refunded = raw_status in ("REFUNDED", "REFUND_RECONCILED")

    # If is_credit_successful was explicitly passed as True, treat as approved and credited
    if is_credit_successful:
        is_approved = True
        is_gpc_pending = False
        is_review_pending = False
        is_rejected = False
        is_refunded = False

    # 7. Quantity and Reward Calculation
    if is_approved:
        credit_confirmed = True
    else:
        credit_confirmed = False

    # Reward rate (BDT)
    configured_rate = order_data.get("category_rate")
    if configured_rate is not None:
        try:
            rate_dec = Decimal(str(configured_rate))
        except (InvalidOperation, ValueError):
            rate_dec = DEFAULT_GPC_RATE if cat_norm == "GPC" else DEFAULT_COUPON_RATE
    else:
        rate_dec = DEFAULT_GPC_RATE if cat_norm == "GPC" else DEFAULT_COUPON_RATE

    rate_str = _clean_num(rate_dec)

    if is_rejected:
        quantity_dec = Decimal("0")
        total_bdt_dec = Decimal("0.00")
    else:
        quantity_dec = (amt_dec / ratio) if ratio > Decimal("0") else Decimal("0")
        if order_data.get("reward_amount_minor") is not None:
            try:
                total_bdt_dec = Decimal(str(order_data["reward_amount_minor"])) / Decimal("100")
            except Exception:
                total_bdt_dec = (quantity_dec * rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif reward_bdt is not None:
            try:
                total_bdt_dec = Decimal(str(reward_bdt))
            except Exception:
                total_bdt_dec = (quantity_dec * rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            total_bdt_dec = (quantity_dec * rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    quantity_str = _clean_num(quantity_dec)
    reward_bdt_str = f"{total_bdt_dec:.2f}"

    # Category singular & unit
    if cat_norm == "Coupon":
        cat_singular = "Coupon"
        cat_unit = "Coupon" if quantity_dec == Decimal("1") else "Coupons"
    else:
        cat_singular = "GPC"
        cat_unit = "GPC"

    # 8. Build Localized Strings
    if norm_lang == "bn":
        title_hdr = "🧾 **অর্ডার সারাংশ (ORDER SUMMARY)**"
        oid_line = f"🆔 **অর্ডার আইডি (Order ID):** `{oid}`"
        details_hdr = "📦 **অর্ডার বিবরণ (ORDER DETAILS)**"
        cat_label = f"• ক্যাটাগরি (Category): **{cat_norm}**"
        curr_label = f"• কারেন্সি (Currency): **{curr}**"
        amt_label = f"• তালিকাভুক্ত / রাউন্ডেড পরিমাণ (Amount): **{amt_str} {curr}**"

        conv_hdr = "💱 **কারেন্সি রূপান্তর (CURRENCY CONVERSION)**"
        conv_rate_label = f"• রূপান্তর হার: {_clean_num(ratio)} {curr} = 1 {cat_singular}"
        conv_calc_label = f"• গণনা: {_clean_num(amt_dec)} ÷ {_clean_num(ratio)} = {quantity_str} {cat_unit}"

        reward_hdr = "🎁 **রিওয়ার্ড গণনা (REWARD CALCULATION)**"
        reward_qty_label = f"• রিওয়ার্ড পরিমাণ (Reward Quantity): **{quantity_str} {cat_unit}**"
        reward_rate_label = f"• রিওয়ার্ড রেট (Reward Rate): **৳{rate_str} per {cat_norm}**"
        reward_total_label = f"• মোট রিওয়ার্ড (Total Reward): **৳{reward_bdt_str} BDT**"

        status_hdr = "📊 **অর্ডার স্ট্যাটাস (ORDER STATUS)**"
        if is_approved:
            status_val = "✅ অনুমোদিত (Approved)"
        elif is_gpc_pending:
            status_val = "⏳ যাচাইকরণের জন্য অপেক্ষারত (`PENDING_VERIFICATION`)"
        elif is_review_pending:
            status_val = "⏳ পর্যালোচনার জন্য অপেক্ষারত (`PENDING_REVIEW`)"
        elif is_rejected:
            status_val = "❌ প্রত্যাখ্যাত (Rejected)"
        elif is_refunded:
            status_val = "🔄 রিফান্ড করা হয়েছে (Refunded)"
        else:
            status_val = f"ℹ️ {raw_status}"

        balance_hdr = "💰 **ব্যালেন্স আপডেট (BALANCE UPDATE)**"
        if is_approved and credit_confirmed:
            balance_msg = "✅ অর্ডার অনুমোদিত এবং রিওয়ার্ড সফলভাবে ক্রেডিট করা হয়েছে!\nআপনার উপলব্ধ ব্যালেন্স (Available Balance) আপডেট করা হয়েছে।"
        elif is_gpc_pending or is_review_pending:
            balance_msg = "⏳ আপনার অর্ডারটি অ্যাডমিন যাচাইকরণের জন্য অপেক্ষারত রয়েছে।\nআপনার সম্ভাব্য রিওয়ার্ড এখনও উপলব্ধ ব্যালেন্সে যোগ করা হয়নি।"
        elif is_rejected:
            reason = rejection_reason or order_data.get("review_note") or "যাচাইকরণ শর্ত পূরণ হয়নি।"
            balance_msg = f"❌ অর্ডার যাচাইকরণ ব্যর্থ হয়েছে\n{_sanitize_md(reason)}\nএই অর্ডারটিতে রিওয়ার্ড প্রদান করা সম্ভব নয়।"
        elif is_refunded:
            balance_msg = "🔄 এই অর্ডারটি রিফান্ড করা হয়েছে।\nরিফান্ড নীতিমালা অনুযায়ী অর্জিত রিওয়ার্ড সমন্বয় করা হয়েছে।"
        else:
            balance_msg = f"স্ট্যাটাস: {raw_status}"

        status_prefix = "• স্ট্যাটাস (Status):"

    elif norm_lang == "zh":
        title_hdr = "🧾 **订单摘要 (ORDER SUMMARY)**"
        oid_line = f"🆔 **订单编号 (Order ID)：**`{oid}`"
        details_hdr = "📦 **订单详情 (ORDER DETAILS)**"
        cat_label = f"• 类别 (Category)：**{cat_norm}**"
        curr_label = f"• 货币 (Currency)：**{curr}**"
        amt_label = f"• 标价 / 舍入金额 (Amount)：**{amt_str} {curr}**"

        conv_hdr = "💱 **货币换算 (CURRENCY CONVERSION)**"
        conv_rate_label = f"• 换算比例：{_clean_num(ratio)} {curr} = 1 {cat_singular}"
        conv_calc_label = f"• 计算过程：{_clean_num(amt_dec)} ÷ {_clean_num(ratio)} = {quantity_str} {cat_unit}"

        reward_hdr = "🎁 **奖励计算 (REWARD CALCULATION)**"
        reward_qty_label = f"• 奖励数量 (Reward Quantity)：**{quantity_str} {cat_unit}**"
        reward_rate_label = f"• 奖励费率 (Reward Rate)：**৳{rate_str} / {cat_norm}**"
        reward_total_label = f"• 总计奖励 (Total Reward)：**৳{reward_bdt_str} BDT**"

        status_hdr = "📊 **订单状态 (ORDER STATUS)**"
        if is_approved:
            status_val = "✅ 已批准 (Approved)"
        elif is_gpc_pending:
            status_val = "⏳ 等待验证 (`PENDING_VERIFICATION`)"
        elif is_review_pending:
            status_val = "⏳ 审核中 (`PENDING_REVIEW`)"
        elif is_rejected:
            status_val = "❌ 已拒绝 (Rejected)"
        elif is_refunded:
            status_val = "🔄 已退款 (Refunded)"
        else:
            status_val = f"ℹ️ {raw_status}"

        balance_hdr = "💰 **余额更新 (BALANCE UPDATE)**"
        if is_approved and credit_confirmed:
            balance_msg = "✅ 订单已批准，奖励已成功入账！\n您的可用余额已更新。"
        elif is_gpc_pending or is_review_pending:
            balance_msg = "⏳ 您的订单正在等待管理员验证。\n您的预计奖励尚未计入可用余额。"
        elif is_rejected:
            reason = rejection_reason or order_data.get("review_note") or "未满足验证标准。"
            balance_msg = f"❌ 订单验证失败\n{_sanitize_md(reason)}\n该订单无法发放奖励。"
        elif is_refunded:
            balance_msg = "🔄 该订单已退款。\n已根据退款政策完成奖励账目核销。"
        else:
            balance_msg = f"状态：{raw_status}"

        status_prefix = "• 状态 (Status)："

    else:  # English default ("en")
        title_hdr = "🧾 **ORDER SUMMARY**"
        oid_line = f"🆔 **Order ID:** `{oid}`"
        details_hdr = "📦 **ORDER DETAILS**"
        cat_label = f"• Category: **{cat_norm}**"
        curr_label = f"• Currency: **{curr}**"
        amt_label = f"• Listed / Rounded Amount: **{amt_str} {curr}**"

        conv_hdr = "💱 **CURRENCY CONVERSION**"
        conv_rate_label = f"• Conversion Rate: {_clean_num(ratio)} {curr} = 1 {cat_singular}"
        conv_calc_label = f"• Calculation: {_clean_num(amt_dec)} ÷ {_clean_num(ratio)} = {quantity_str} {cat_unit}"

        reward_hdr = "🎁 **REWARD CALCULATION**"
        reward_qty_label = f"• Reward Quantity: **{quantity_str} {cat_unit}**"
        reward_rate_label = f"• Reward Rate: **৳{rate_str} per {cat_norm}**"
        reward_total_label = f"• Total Reward: **৳{reward_bdt_str} BDT**"

        status_hdr = "📊 **ORDER STATUS**"
        if is_approved:
            status_val = "✅ Approved"
        elif is_gpc_pending:
            status_val = "⏳ Pending Verification (`PENDING_VERIFICATION`)"
        elif is_review_pending:
            status_val = "⏳ Under Review (`PENDING_REVIEW`)"
        elif is_rejected:
            status_val = "❌ Rejected"
        elif is_refunded:
            status_val = "🔄 Refunded"
        else:
            status_val = f"ℹ️ {raw_status}"

        balance_hdr = "💰 **BALANCE UPDATE**"
        if is_approved and credit_confirmed:
            balance_msg = "✅ Order Approved & Reward Credited Successfully!\nYour available balance has been updated."
        elif is_gpc_pending or is_review_pending:
            balance_msg = "⏳ Your order is pending admin verification.\nYour estimated reward has not been credited yet."
        elif is_rejected:
            reason = rejection_reason or order_data.get("review_note") or "Verification criteria not met."
            balance_msg = f"❌ Order Verification Failed\n{_sanitize_md(reason)}\nThis order cannot be credited."
        elif is_refunded:
            balance_msg = "🔄 This order has been refunded.\nThe credited reward has been reconciled in accordance with refund policy."
        else:
            balance_msg = f"Status: {raw_status}"

        status_prefix = "• Status:"

    # 9. Assemble Message with Dividers
    parts = [
        f"{title_hdr}\n\n{oid_line}",
        SECTION_DIVIDER,
        f"{details_hdr}\n{cat_label}\n{curr_label}\n{amt_label}",
    ]

    if show_conversion:
        parts.append(SECTION_DIVIDER)
        parts.append(f"{conv_hdr}\n{conv_rate_label}\n{conv_calc_label}")

    parts.append(SECTION_DIVIDER)
    parts.append(f"{reward_hdr}\n{reward_qty_label}\n{reward_rate_label}\n{reward_total_label}")

    parts.append(SECTION_DIVIDER)
    parts.append(f"{status_hdr}\n{status_prefix} **{status_val}**")

    parts.append(SECTION_DIVIDER)
    parts.append(f"{balance_hdr}\n{balance_msg}")

    return "\n\n".join(parts)
