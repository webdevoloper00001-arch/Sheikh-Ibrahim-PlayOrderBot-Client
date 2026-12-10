"""
User feature handlers for all 16 user buttons and interactive workflows.
Includes Order Submission, Balance Inquiries, Withdrawals, Profiles, and Settings.
"""

import asyncio
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import io
import logging
import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple
import uuid
import telegram.error
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ContextTypes,
    ConversationHandler,
)
from app.database.connection import Database
from app.localization.messages import get_message
from app.handlers.keyboards import (
    get_main_menu_keyboard,
    get_back_to_menu_keyboard,
    get_history_keyboard,
    get_history_back_keyboard,
    get_help_rules_keyboard,
    get_help_rules_back_keyboard,
    get_reference_reply_keyboard,
    get_orders_report_keyboard,
    get_payment_method_keyboard,
    get_withdraw_methods_selection_keyboard,
    get_withdraw_confirmation_keyboard,
    get_payment_history_keyboard,
    get_payment_history_pagination_keyboard,
    get_help_tutorial_keyboard,
    get_file_dispute_keyboard,
    get_bank_account_manage_keyboard,
    get_bank_delete_confirm_keyboard,
    get_bank_confirm_keyboard,
    get_bank_cancel_keyboard,
    get_cellfin_account_manage_keyboard,
    get_cellfin_delete_confirm_keyboard,
    get_cellfin_cancel_keyboard,
    get_gpc_screenshot_keyboard,
)
from app.services.user_service import UserService
from app.services.order_service import OrderService
from app.services.ledger_service import LedgerService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService
from app.services.support_service import SupportService
from app.services.pdf_service import PdfService, get_bd_time_str
from app.services.gpc_coupon_service import CURRENCY_CONVERSION_RATIOS
from app.services.order_summary_service import generate_order_summary

logger = logging.getLogger("PlayOrderBot.Handlers.User")


def _log_handler_perf(handler_name: str, started_ts: float) -> None:
    """Logs [BUTTON_TIMING] diagnostics whenever a bot button/handler exceeds 1000ms."""
    elapsed_ms = (time.perf_counter() - started_ts) * 1000.0
    if elapsed_ms > 1000.0:
        logger.warning("[BUTTON_TIMING] action=%s elapsed_ms=%.1f", handler_name, elapsed_ms)

# Conversation States for Order Submission
ORDER_PACKAGE, ORDER_SKU, ORDER_TOKEN, ORDER_ID, ORDER_DESC, ORDER_CONFIRM = range(1, 7)

# Conversation States for Withdrawal Request
WITHDRAW_METHOD, WITHDRAW_WALLET, WITHDRAW_AMOUNT, WITHDRAW_CONFIRM = range(10, 14)

# State for Payment Method Configuration
WALLET_METHOD, WALLET_INPUT = range(20, 22)


def _resolve_bot_canonical_balance(
    ls: Any,
    repo: Any,
    uid: Any,
    username: Optional[str] = None,
    user_record: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Resolves the canonical balance dict matching My Profile & Admin Panel."""
    if ls is not None and hasattr(ls, "get_authoritative_user_balance"):
        try:
            res = ls.get_authoritative_user_balance(uid, username=username, user_record=user_record)
            if isinstance(res, dict):
                return res
        except Exception:
            pass
    if ls is not None and hasattr(ls, "get_user_balance"):
        try:
            res = ls.get_user_balance(uid)
            if isinstance(res, dict):
                return res
        except Exception:
            pass
    if repo is not None and hasattr(repo, "get_user_balance"):
        try:
            res = repo.get_user_balance(uid)
            if isinstance(res, dict):
                return res
        except Exception:
            pass
    return {"available_paisa": 0, "reserved_paisa": 0, "lifetime_credited_paisa": 0, "lifetime_paid_paisa": 0}


def get_user_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    cfg = context.bot_data.get("config") if context and context.bot_data else None
    if cfg and getattr(cfg, "enforce_english", False) is True and type(cfg).__name__ == "AppConfig":
        return "en"
    user = update.effective_user if update else None
    if user and context and context.bot_data and "user_service" in context.bot_data:
        us: UserService = context.bot_data["user_service"]
        if hasattr(us, "sync_telegram_user"):
            try:
                us.sync_telegram_user(user)
            except Exception:
                pass
        u = us.get_user_by_telegram_id(user.id)
        if u and u.get("language"):
            return str(u["language"])
    if context and context.user_data and "lang" in context.user_data:
        return str(context.user_data["lang"])
    if cfg and getattr(cfg, "default_language", None):
        return str(cfg.default_language)
    return "en"


def _get_live_binance_rate(context: Optional[ContextTypes.DEFAULT_TYPE] = None) -> tuple:
    """Returns (rate_decimal, rate_display_str) for the live configured Binance USDT/BDT rate."""
    from config import get_binance_usdt_bdt_rate, format_binance_rate
    bd = getattr(context, "bot_data", None) if context else None
    ss = bd.get("settings_service") if isinstance(bd, dict) else None
    repo = bd.get("firestore_repo") if isinstance(bd, dict) else None
    db = bd.get("db") if isinstance(bd, dict) else None
    if repo is None and ss is not None:
        repo = getattr(ss, "firestore_repo", None)
    if db is None and ss is not None:
        db = getattr(ss, "db", None)
    rate_dec = get_binance_usdt_bdt_rate(settings_service=ss, firestore_repo=repo, db=db)
    return rate_dec, format_binance_rate(rate_dec)


async def _safe_reply_text(
    message: Any,
    text: str,
    reply_markup: Optional[Any] = None,
    parse_mode: Optional[str] = "Markdown",
    **kwargs: Any,
) -> Any:
    """Sends message with parse_mode, falling back cleanly to plain text if Markdown parsing fails."""
    if not message:
        return None
    try:
        return await message.reply_text(text, reply_markup=reply_markup, parse_mode=parse_mode, **kwargs)
    except Exception as exc:
        if "parse" in str(exc).lower() or "entities" in str(exc).lower() or "markdown" in str(exc).lower():
            logger.warning("Markdown entity parsing failed (%s); falling back to plain text for user response.", exc)
            return await message.reply_text(text, reply_markup=reply_markup, parse_mode=None, **kwargs)
        raise


async def _safe_edit_message_text(
    query: Any,
    text: str,
    reply_markup: Optional[Any] = None,
    parse_mode: Optional[str] = "Markdown",
    **kwargs: Any,
) -> Any:
    """Edits message with parse_mode, falling back cleanly to plain text if Markdown parsing fails."""
    if not query:
        return None
    try:
        return await query.edit_message_text(text, reply_markup=reply_markup, parse_mode=parse_mode, **kwargs)
    except Exception as exc:
        if "parse" in str(exc).lower() or "entities" in str(exc).lower() or "markdown" in str(exc).lower():
            logger.warning("Markdown entity parsing failed in edit_message_text (%s); falling back to plain text.", exc)
            return await query.edit_message_text(text, reply_markup=reply_markup, parse_mode=None, **kwargs)
        raise


def parse_withdrawal_bdt_to_paisa(raw_text: str) -> Optional[int]:
    """
    Strictly parses a user-supplied BDT withdrawal amount into integer paisa using Decimal.
    Rejects invalid strings, NaN/Infinity, zero/negative values, and >2 decimal places.
    """
    if not isinstance(raw_text, str):
        return None
    cleaned = raw_text.strip()
    if not cleaned or not re.fullmatch(r"\d+(?:\.\d{1,2})?", cleaned):
        return None
    try:
        dec = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite() or dec <= Decimal("0"):
        return None
    exp = dec.as_tuple().exponent
    if not isinstance(exp, int) or exp < -2:
        return None
    return int((dec * Decimal("100")).to_integral_exact())


def mask_payment_details(method: str, wallet: str) -> str:
    """
    Masks account / wallet details for confirmation and review screens.
    Examples:
    - bKash/Nagad: 01712345678 -> 017****5678
    - Bank: BankName - 12345678 (Holder) -> BankName - ****5678 (Holder)
    - Binance: UID: 12345678 -> UID: 12****78
    """
    if not wallet:
        return ""
    m = method.strip().lower()
    w = wallet.strip()
    if m in ("bkash", "nagad", "rocket", "upay"):
        if len(w) >= 8:
            return f"{w[:3]}****{w[-4:]}"
        elif len(w) > 4:
            return f"{w[:2]}****{w[-2:]}"
        return "****"
    elif m == "binance":
        raw = w.replace("UID:", "").strip()
        parts = [p.strip() for p in raw.split(",")]
        uid_part = parts[0]
        if len(uid_part) >= 4:
            masked_uid = f"{uid_part[:2]}****{uid_part[-2:]}"
        else:
            masked_uid = "****"
        return f"UID: {masked_uid}"
    elif m == "bank":
        match = re.match(r"^(.*?)\s*-\s*(\S+)\s*\((.*?)\)$", w)
        if match:
            bank_name = match.group(1).strip()
            acc = match.group(2).strip()
            holder = match.group(3).strip()
            acc_masked = f"****{acc[-4:]}" if len(acc) >= 4 else "****"
            return f"{bank_name} - {acc_masked} ({holder})"
        else:
            acc_masked = f"****{w[-4:]}" if len(w) >= 4 else "****"
            return f"Bank - {acc_masked}"
    elif m in ("cellfin", "cellfin (ibbl)"):
        match = re.match(r"^(\S+)\s*\((.*?)\)$", w)
        if match:
            mob = match.group(1).strip()
            name = match.group(2).strip()
            mob_masked = f"{mob[:3]}****{mob[-4:]}" if len(mob) >= 8 else "****"
            return f"{mob_masked} ({name})"
        else:
            mob_masked = f"{w[:3]}****{w[-4:]}" if len(w) >= 8 else "****"
            return mob_masked
    return w


def _get_suspended_notice(lang: str) -> str:
    """Returns suspended-account notice matching PlayOrderBot style."""
    return (
        "🚫 **Account Suspended**\n\n"
        "Your account is currently SUSPENDED. You cannot submit new orders or request withdrawals."
    )


async def _reject_if_suspended(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    lang: str,
    reply_markup: Any = None,
    edit_query: bool = False,
) -> bool:
    """Checks whether the effective user is SUSPENDED and sends a clean rejection if so."""
    user = update.effective_user
    us: Optional[UserService] = context.bot_data.get("user_service") if hasattr(context, "bot_data") else None
    if not user or not us:
        return False
    profile = us.get_user_by_telegram_id(user.id)
    if not UserService.is_account_suspended(profile):
        return False

    notice = _get_suspended_notice(lang)
    markup = reply_markup if reply_markup is not None else get_back_to_menu_keyboard(lang)
    query = getattr(update, "callback_query", None)
    if edit_query and query is not None:
        await query.edit_message_text(notice, reply_markup=markup, parse_mode="Markdown")
    elif getattr(update, "effective_message", None) is not None:
        await update.effective_message.reply_text(notice, reply_markup=markup, parse_mode="Markdown")
    return True


# ==============================================================================
# Read-Only Screens (Profile, Balance, History, Rates, Support)
# ==============================================================================

async def show_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _t0 = time.perf_counter()
    query = update.callback_query
    if query:
        try:
            await query.answer()
        except Exception:
            pass
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    ss: Optional[SettingsService] = context.bot_data.get("settings_service")

    profile = None
    if user and hasattr(us, "sync_telegram_user"):
        profile = await asyncio.to_thread(us.sync_telegram_user, user)
    if not isinstance(profile, dict):
        user_id_val = user.id if (user and isinstance(getattr(user, "id", None), int)) else 0
        username_val = user.username if (user and isinstance(getattr(user, "username", None), str)) else None
        first_name_val = user.first_name if (user and isinstance(getattr(user, "first_name", None), str)) else None
        profile = (
            await asyncio.to_thread(
                us.get_or_create_user,
                user_id_val,
                username_val,
                first_name_val,
            )
            or {}
        )
    user_id = profile.get("id") or profile.get("telegram_id") or (user.id if user else 0)

    # 1. User Information (Actual Telegram account details)
    fn = getattr(user, "full_name", None) if user else None
    if isinstance(fn, str) and fn.strip():
        user_full_name = fn.strip()
    elif user and isinstance(getattr(user, "first_name", None), str) and user.first_name.strip():
        last = user.last_name if isinstance(getattr(user, "last_name", None), str) else ""
        user_full_name = f"{user.first_name} {last}".strip()
    else:
        user_full_name = profile.get("first_name") or "User"

    telegram_id = profile.get("telegram_id") or user_id

    if user is not None:
        raw_uname = getattr(user, "username", None)
        username = raw_uname if (isinstance(raw_uname, str) and raw_uname.strip()) else ""
    else:
        username = profile.get("username")
    if username and isinstance(username, str) and username.strip():
        clean_uname = username.strip().lstrip("@")
        username_display = f"@{clean_uname}"
    else:
        clean_uname = ""
        username_display = "None"

    # 2. Configurable Display Rates (All 8 Country-Specific Rates)
    from app.services.settings_service import DEFAULT_RATES

    def _fmt_rate_val(val: Any) -> str:
        try:
            f = float(val)
            if f.is_integer():
                return str(int(f))
            return f"{f:.2f}"
        except Exception:
            return str(val)

    if ss and hasattr(ss, "get_rate"):
        r_c_usd = ss.get_rate("COUPON", "USD")
        r_c_gbp = ss.get_rate("COUPON", "GBP")
        r_c_hkd = ss.get_rate("COUPON", "HKD")
        r_c_chf = ss.get_rate("COUPON", "CHF")
        r_c_sar = ss.get_rate("COUPON", "SAR")
        r_c_eur = ss.get_rate("COUPON", "EUR")
        r_c_jpy = ss.get_rate("COUPON", "JPY")
        r_c_aud = ss.get_rate("COUPON", "AUD")
        r_g_usd = ss.get_rate("GPC", "USD")
        r_g_gbp = ss.get_rate("GPC", "GBP")
        r_g_hkd = ss.get_rate("GPC", "HKD")
        r_g_chf = ss.get_rate("GPC", "CHF")
        r_g_sar = ss.get_rate("GPC", "SAR")
        r_g_eur = ss.get_rate("GPC", "EUR")
        r_g_jpy = ss.get_rate("GPC", "JPY")
        r_g_aud = ss.get_rate("GPC", "AUD")
    else:
        r_c_usd = DEFAULT_RATES["rate_coupon_usd"]
        r_c_gbp = DEFAULT_RATES["rate_coupon_gbp"]
        r_c_hkd = DEFAULT_RATES["rate_coupon_hkd"]
        r_c_chf = DEFAULT_RATES["rate_coupon_chf"]
        r_c_sar = DEFAULT_RATES["rate_coupon_sar"]
        r_c_eur = DEFAULT_RATES["rate_coupon_eur"]
        r_c_jpy = DEFAULT_RATES["rate_coupon_jpy"]
        r_c_aud = DEFAULT_RATES["rate_coupon_aud"]
        r_g_usd = DEFAULT_RATES["rate_usa_gpc_usd"]
        r_g_gbp = DEFAULT_RATES["rate_uk_gpc_gbp"]
        r_g_hkd = DEFAULT_RATES["rate_hk_gpc_hkd"]
        r_g_chf = DEFAULT_RATES["rate_chf_gpc_chf"]
        r_g_sar = DEFAULT_RATES["rate_sar_gpc_sar"]
        r_g_eur = DEFAULT_RATES["rate_eur_gpc_eur"]
        r_g_jpy = DEFAULT_RATES["rate_jpy_gpc_jpy"]
        r_g_aud = DEFAULT_RATES["rate_aud_gpc_aud"]

    rate_coupon_usd = _fmt_rate_val(r_c_usd)
    rate_coupon_gbp = _fmt_rate_val(r_c_gbp)
    rate_coupon_hkd = _fmt_rate_val(r_c_hkd)
    rate_coupon_chf = _fmt_rate_val(r_c_chf)
    rate_coupon_sar = _fmt_rate_val(r_c_sar)
    rate_coupon_eur = _fmt_rate_val(r_c_eur)
    rate_coupon_jpy = _fmt_rate_val(r_c_jpy)
    rate_coupon_aud = _fmt_rate_val(r_c_aud)
    rate_usa_gpc_usd = _fmt_rate_val(r_g_usd)
    rate_uk_gpc_gbp = _fmt_rate_val(r_g_gbp)
    rate_hk_gpc_hkd = _fmt_rate_val(r_g_hkd)
    rate_chf_gpc_chf = _fmt_rate_val(r_g_chf)
    rate_sar_gpc_sar = _fmt_rate_val(r_g_sar)
    rate_eur_gpc_eur = _fmt_rate_val(r_g_eur)
    rate_jpy_gpc_jpy = _fmt_rate_val(r_g_jpy)
    rate_aud_gpc_aud = _fmt_rate_val(r_g_aud)

    try:
        gpc_f = float(r_g_usd)
        gpc_rate = int(gpc_f) if gpc_f.is_integer() else gpc_f
    except (ValueError, TypeError):
        gpc_rate = 80
    try:
        coupon_f = float(r_c_usd)
        coupon_rate = int(coupon_f) if coupon_f.is_integer() else coupon_f
    except (ValueError, TypeError):
        coupon_rate = 70
    if profile.get("custom_rate_enabled"):
        if profile.get("custom_gpc_rate_bdt") is not None:
            try:
                gr = float(profile["custom_gpc_rate_bdt"])
                if gr > 0:
                    gpc_rate = int(gr) if gr.is_integer() else gr
                    rate_usa_gpc_usd = _fmt_rate_val(Decimal(str(gr)))
            except (ValueError, TypeError):
                pass
        elif profile.get("custom_rate_bdt") is not None:
            try:
                gr = float(profile["custom_rate_bdt"])
                if gr > 0:
                    gpc_rate = int(gr) if gr.is_integer() else gr
                    rate_usa_gpc_usd = _fmt_rate_val(Decimal(str(gr)))
            except (ValueError, TypeError):
                pass

        if profile.get("custom_coupon_rate_bdt") is not None:
            try:
                cr = float(profile["custom_coupon_rate_bdt"])
                if cr > 0:
                    coupon_rate = int(cr) if cr.is_integer() else cr
                    rate_coupon_usd = _fmt_rate_val(Decimal(str(cr)))
            except (ValueError, TypeError):
                pass
        elif profile.get("custom_rate_bdt") is not None:
            try:
                cr = float(profile["custom_rate_bdt"])
                if cr > 0:
                    coupon_rate = int(cr) if cr.is_integer() else cr
                    rate_coupon_usd = _fmt_rate_val(Decimal(str(cr)))
            except (ValueError, TypeError):
                pass
    _, binance_rate = _get_live_binance_rate(context)

    def _fmt_ratio(key: str, default: Any = 1) -> str:
        ps = context.bot_data.get("pricing_service") if hasattr(context, "bot_data") and isinstance(context.bot_data, dict) else None
        val = ps.get_ratio(key) if ps and hasattr(ps, "get_ratio") else CURRENCY_CONVERSION_RATIOS.get(key, default)
        try:
            f = float(val)
            return str(int(f)) if f.is_integer() else str(f)
        except Exception:
            return str(val)

    ratio_usd = _fmt_ratio("USD", 1)
    ratio_hkd = _fmt_ratio("HKD", 8)
    ratio_chf = _fmt_ratio("CHF", 1)
    ratio_sar = _fmt_ratio("SAR", 4)
    ratio_eur = _fmt_ratio("EUR", 1.09)
    ratio_jpy = _fmt_ratio("JPY", 100)
    ratio_aud = _fmt_ratio("AUD", 1.4)

    # Non-blocking background refund sync so My Profile renders immediately (<1s)
    os_svc_prof = context.bot_data.get("order_service")
    if os_svc_prof is not None and hasattr(os_svc_prof, "check_user_orders_for_refunds"):
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(
                asyncio.to_thread(
                    os_svc_prof.check_user_orders_for_refunds,
                    user_id,
                    max_orders=10,
                    min_interval_seconds=60.0,
                )
            )
        except Exception:
            pass

    # 3. Available and Refunded Product Balances
    product_balances = (await asyncio.to_thread(us.get_user_product_balances, user_id)) or {}
    available_gpc_val = product_balances.get("available_gpc", 0) or 0
    available_coupon_val = product_balances.get("available_coupon", 0) or 0
    refunded_gpc_val = product_balances.get("refunded_gpc", 0) or 0
    refunded_coupon_val = product_balances.get("refunded_coupon", 0) or 0

    # 4. Actual Available and Pending Balances from Ledger
    ls = context.bot_data.get("ledger_service")
    bal = {}
    if ls:
        if hasattr(ls, "get_authoritative_user_balance"):
            bal = (
                await asyncio.to_thread(
                    ls.get_authoritative_user_balance,
                    user_id,
                    username=username,
                    user_record=profile,
                )
            ) or {}
        else:
            bal = (await asyncio.to_thread(ls.get_user_balance, user_id)) or {}
        avail_paisa = int(bal.get("available_paisa", 0) or 0)
        pend_paisa = int(bal.get("pending_paisa", 0) or 0)
        if "available_gpc" in bal:
            available_gpc_val = bal.get("available_gpc", 0) or 0
        if "available_coupon" in bal:
            available_coupon_val = bal.get("available_coupon", 0) or 0
        if "refunded_gpc" in bal:
            refunded_gpc_val = bal.get("refunded_gpc", 0) or 0
        if "refunded_coupon" in bal:
            refunded_coupon_val = bal.get("refunded_coupon", 0) or 0
    else:
        avail_paisa = 0
        pend_paisa = 0

    total_calc = (float(available_gpc_val) * float(gpc_rate)) + (float(available_coupon_val) * float(coupon_rate))
    has_ledger_activity = bool(ls) and (
        avail_paisa != 0
        or int(bal.get("reserved_paisa", 0) or 0) != 0
        or int(bal.get("lifetime_credited_paisa", 0) or 0) != 0
        or int(bal.get("lifetime_paid_paisa", 0) or 0) != 0
    )
    if has_ledger_activity:
        effective_total = avail_paisa / 100.0
    else:
        effective_total = total_calc

    if float(effective_total).is_integer():
        total_available_bdt_val = int(effective_total)
    else:
        total_available_bdt_val = round(effective_total, 2)

    def _fmt_amount(val):
        if isinstance(val, int):
            return f"{val}"
        elif isinstance(val, (float, Decimal)):
            f = float(val)
            if f.is_integer():
                return f"{int(f)}"
            return f"{f:.2f}"
        return str(val)

    available_gpc = _fmt_amount(available_gpc_val)
    available_coupon = _fmt_amount(available_coupon_val)
    total_available_bdt = _fmt_amount(total_available_bdt_val)
    refunded_gpc = _fmt_amount(refunded_gpc_val)
    refunded_coupon = _fmt_amount(refunded_coupon_val)

    available_balance_bdt = f"{avail_paisa / 100.0:.2f}"
    pending_balance_bdt = f"{pend_paisa / 100.0:.2f}"

    # 5. Saved Payment Methods (Data-driven from UserService & Firestore)
    methods = await asyncio.to_thread(us.get_user_payment_methods, telegram_id)
    bank_acct = await asyncio.to_thread(us.get_user_bank_account, telegram_id)

    payment_sections = []

    # A. Binance Block (displayed if saved)
    binance_uid = (methods.get("binance_uid") or profile.get("binance_uid") or "").strip()
    if not binance_uid and profile.get("default_payment_method") == "Binance":
        binance_uid = (profile.get("default_wallet_number") or "").strip()
    binance_username = (methods.get("binance_username") or profile.get("binance_username") or "").strip()
    binance_pay_id = (methods.get("binance_pay_id") or methods.get("pay_id") or profile.get("binance_pay_id") or profile.get("pay_id") or "").strip()

    if binance_uid in ("Not set", "Not Added"):
        binance_uid = ""
    if binance_username in ("Not set", "Not Added"):
        binance_username = ""
    if binance_pay_id in ("Not set", "Not Added"):
        binance_pay_id = ""

    binance_uid_display = f"`{binance_uid}`" if binance_uid else ""
    binance_username_display = f"`{binance_username}`" if binance_username else ""

    if binance_uid or binance_username or binance_pay_id:
        binance_lines = ["**Binance**"]
        if binance_uid:
            binance_lines.append(f"UID: `{binance_uid}`")
        if binance_username:
            binance_lines.append(f"Username: `{binance_username}`")
        if binance_pay_id:
            binance_lines.append(f"Pay ID: `{binance_pay_id}`")
        payment_sections.append("\n".join(binance_lines))

    # B. bKash Block (displayed if saved)
    bkash_num = (methods.get("bkash") or "").strip()
    if not bkash_num and profile.get("default_payment_method") in ("Bkash", "bKash"):
        bkash_num = (profile.get("default_wallet_number") or "").strip()
    if bkash_num in ("Not set", "Not Added"):
        bkash_num = ""
    if bkash_num:
        bkash_block = f"**bKash**\nAccount Number: `{bkash_num}`"
        payment_sections.append(bkash_block)

    # C. Nagad Block (displayed if saved)
    nagad_num = (methods.get("nagad") or "").strip()
    if not nagad_num and profile.get("default_payment_method") in ("Nagad", "nagad"):
        nagad_num = (profile.get("default_wallet_number") or "").strip()
    if nagad_num in ("Not set", "Not Added"):
        nagad_num = ""
    if nagad_num:
        nagad_block = f"**Nagad**\nAccount Number: `{nagad_num}`"
        payment_sections.append(nagad_block)

    # C2. Rocket Block (displayed if saved)
    rocket_num = (methods.get("rocket") or "").strip()
    if not rocket_num and profile.get("default_payment_method") in ("Rocket", "rocket"):
        rocket_num = (profile.get("default_wallet_number") or "").strip()
    if rocket_num in ("Not set", "Not Added"):
        rocket_num = ""
    if rocket_num:
        rocket_block = f"**Rocket**\nAccount Number: `{rocket_num}`"
        payment_sections.append(rocket_block)

    # C3. Upay Block (displayed if saved)
    upay_num = (methods.get("upay") or "").strip()
    if not upay_num and profile.get("default_payment_method") in ("Upay", "upay"):
        upay_num = (profile.get("default_wallet_number") or "").strip()
    if upay_num in ("Not set", "Not Added"):
        upay_num = ""
    if upay_num:
        upay_block = f"**Upay**\nAccount Number: `{upay_num}`"
        payment_sections.append(upay_block)

    # D. Bank Block (displayed if saved)
    has_bank = bool(bank_acct or methods.get("bank") or methods.get("bank_account_number"))
    if has_bank:
        bank_info = bank_acct or {}
        holder = (bank_info.get("holder_name") or bank_info.get("bank_account_holder") or methods.get("bank_account_holder") or "").strip()
        b_name = (bank_info.get("bank_name") or methods.get("bank_name") or "").strip()
        acc_no = (bank_info.get("account_number") or bank_info.get("bank_account_number") or methods.get("bank_account_number") or "").strip()
        branch = (bank_info.get("branch") or bank_info.get("bank_branch") or methods.get("branch") or methods.get("bank_branch") or "").strip()
        routing = (bank_info.get("routing_number") or bank_info.get("bank_routing_number") or methods.get("routing_number") or methods.get("bank_routing_number") or "").strip()

        if holder in ("Not set", "Not Added"):
            holder = ""
        if b_name in ("Not set", "Not Added"):
            b_name = ""
        if acc_no in ("Not set", "Not Added"):
            acc_no = ""
        if branch in ("Not set", "Not Added"):
            branch = ""
        if routing in ("Not set", "Not Added"):
            routing = ""

        if any((holder, b_name, acc_no, branch, routing)):
            bank_lines = ["**Bank**"]
            if holder:
                bank_lines.append(f"Account Name: {holder}")
            if b_name:
                bank_lines.append(f"Bank Name: {b_name}")
            if acc_no:
                bank_lines.append(f"Account Number: `{acc_no}`")
            if branch:
                bank_lines.append(f"Branch: {branch}")
            if routing:
                bank_lines.append(f"Routing Number: `{routing}`")
            payment_sections.append("\n".join(bank_lines))

    # E. CellFin (IBBL) Block (displayed if saved)
    cellfin_name = (methods.get("cellfin_account_name") or "").strip()
    cellfin_mobile = (methods.get("cellfin_mobile_number") or methods.get("cellfin") or "").strip()
    if cellfin_name in ("Not set", "Not Added"):
        cellfin_name = ""
    if cellfin_mobile in ("Not set", "Not Added"):
        cellfin_mobile = ""

    if cellfin_name or cellfin_mobile:
        cellfin_lines = ["**CellFin (IBBL)**"]
        if cellfin_name:
            cellfin_lines.append(f"Account Name: {cellfin_name}")
        if cellfin_mobile:
            cellfin_lines.append(f"Mobile Number: `{cellfin_mobile}`")
        payment_sections.append("\n".join(cellfin_lines))

    if payment_sections:
        payment_methods_display = "\n\n".join(payment_sections)
        payment_methods_section = f"\n\n💳 Payment Methods:\n{payment_methods_display}"
    else:
        payment_methods_display = ""
        payment_methods_section = ""

    text = get_message(
        "profile_card",
        lang,
        user_name=user_full_name,
        user_full_name=user_full_name,
        telegram_id=str(telegram_id),
        username=clean_uname if clean_uname else "None",
        username_display=username_display,
        available_balance_bdt=available_balance_bdt,
        pending_balance_bdt=pending_balance_bdt,
        rate_coupon_usd=rate_coupon_usd,
        rate_coupon_gbp=rate_coupon_gbp,
        rate_coupon_hkd=rate_coupon_hkd,
        rate_coupon_chf=rate_coupon_chf,
        rate_coupon_sar=rate_coupon_sar,
        rate_coupon_eur=rate_coupon_eur,
        rate_coupon_jpy=rate_coupon_jpy,
        rate_coupon_aud=rate_coupon_aud,
        rate_usa_gpc_usd=rate_usa_gpc_usd,
        rate_uk_gpc_gbp=rate_uk_gpc_gbp,
        rate_hk_gpc_hkd=rate_hk_gpc_hkd,
        rate_chf_gpc_chf=rate_chf_gpc_chf,
        rate_sar_gpc_sar=rate_sar_gpc_sar,
        rate_eur_gpc_eur=rate_eur_gpc_eur,
        rate_jpy_gpc_jpy=rate_jpy_gpc_jpy,
        rate_aud_gpc_aud=rate_aud_gpc_aud,
        gpc_rate=gpc_rate,
        coupon_rate=coupon_rate,
        ratio_usd=ratio_usd,
        ratio_hkd=ratio_hkd,
        ratio_chf=ratio_chf,
        ratio_sar=ratio_sar,
        ratio_eur=ratio_eur,
        ratio_jpy=ratio_jpy,
        ratio_aud=ratio_aud,
        binance_rate=binance_rate,
        available_gpc=available_gpc,
        gpc_balance=available_gpc,
        available_coupon=available_coupon,
        coupon_balance=available_coupon,
        total_available_bdt=total_available_bdt,
        total_balance=total_available_bdt,
        refunded_gpc=refunded_gpc,
        refunded_coupon=refunded_coupon,
        payment_methods_display=payment_methods_display,
        payment_methods_section=payment_methods_section,
        binance_uid_display=binance_uid_display,
        binance_username_display=binance_username_display,
    )
    if query:
        await _safe_edit_message_text(query, text, reply_markup=None, parse_mode="Markdown")
    elif update.effective_message:
        await _safe_reply_text(
            update.effective_message,
            text,
            reply_markup=get_reference_reply_keyboard(lang),
            parse_mode="Markdown",
        )
    _log_handler_perf("show_profile", _t0)


async def show_balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    ls: LedgerService = context.bot_data["ledger_service"]
    ss: SettingsService = context.bot_data["settings_service"]

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    bal = _resolve_bot_canonical_balance(
        ls,
        context.bot_data.get("firestore_repo"),
        profile["id"],
        username=getattr(user, "username", None),
        user_record=profile,
    )
    min_payout_bdt = ss.get_int("min_payout_bdt_paisa", 5000) / 100.0

    text = get_message(
        "balance_card",
        lang,
        available_bdt=f"{bal['available_paisa'] / 100.0:.2f}",
        reserved_bdt=f"{bal['reserved_paisa'] / 100.0:.2f}",
        lifetime_credited_bdt=f"{bal['lifetime_credited_paisa'] / 100.0:.2f}",
        lifetime_paid_bdt=f"{bal['lifetime_paid_paisa'] / 100.0:.2f}",
        min_payout_bdt=f"{min_payout_bdt:.2f}",
    )
    reply_markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(get_message("btn_withdraw", lang), callback_data="menu:withdraw"),
            InlineKeyboardButton(get_message("btn_transaction_history", lang), callback_data="menu:transaction_history"),
        ],
        [
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ],
    ])
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def show_my_orders(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query:
        try:
            await query.answer()
        except Exception:
            pass
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    os_: OrderService = context.bot_data["order_service"]

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    all_orders = os_.get_all_submitted_orders(profile["id"], telegram_id=user.id)

    # Determine page from callback data if paginated
    page = 0
    if query and query.data and "page:" in query.data:
        try:
            page = int(query.data.split("page:")[1].split(":")[0])
        except (IndexError, ValueError):
            page = 0

    PAGE_SIZE = 8
    if not all_orders:
        msg = f"📋 **{get_message('btn_my_orders', lang)}**\n\n{get_message('empty_list', lang)}"
        reply_markup = get_back_to_menu_keyboard(lang)
    else:
        total = len(all_orders)
        total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = max(0, min(page, total_pages - 1))
        page_orders = all_orders[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]

        status_icons = {
            "PENDING_REVIEW": "⏳",
            "APPROVED": "✅",
            "REJECTED": "❌",
            "NEEDS_INFORMATION": "⚠️",
            "DUPLICATE": "⛔",
            "REFUNDED": "↩️",
            "EXPIRED": "⌛",
            "ORDER_EXPIRED": "⌛",
        }
        header = f"📋 **{get_message('btn_my_orders', lang)} ({total})**"
        if total_pages > 1:
            header += f" — Page {page + 1}/{total_pages}"
        lines = [header + "\n"]
        for o in page_orders:
            icon = status_icons.get(o.get("submission_status") or o.get("verification_status"), "•")
            lines.append(
                f"{icon} `{o.get('order_code') or o.get('order_id_normalized') or 'N/A'}` | **{o.get('submission_status') or 'SUBMITTED'}**\n"
                f"   📦 {o.get('application_package') or 'Google Play'} | ID: `{o.get('order_id_normalized') or 'N/A'}`\n"
                f"   🗓️ {str(o.get('created_at', ''))[:10]}\n"
            )
        msg = "\n".join(lines)

        nav_buttons = []
        if page > 0:
            prev_label = "⬅️ Previous"
            nav_buttons.append(InlineKeyboardButton(prev_label, callback_data=f"menu:my_orders:page:{page - 1}"))
        if page + 1 < total_pages:
            next_label = "Next ➡️"
            nav_buttons.append(InlineKeyboardButton(next_label, callback_data=f"menu:my_orders:page:{page + 1}"))

        if nav_buttons:
            inline_rows = [nav_buttons, [InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main")]]
            reply_markup = InlineKeyboardMarkup(inline_rows)
        else:
            reply_markup = get_back_to_menu_keyboard(lang)

    if query:
        await query.edit_message_text(msg, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(msg, reply_markup=reply_markup, parse_mode="Markdown")


async def show_transaction_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    ls: LedgerService = context.bot_data["ledger_service"]

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    txs = ls.list_user_transactions(profile["id"], limit=8)

    if not txs:
        msg = f"📜 **{get_message('btn_transaction_history', lang)}**\n\n{get_message('empty_list', lang)}"
    else:
        lines = [f"📜 **{get_message('btn_transaction_history', lang)}**\n"]
        for t in txs:
            amt = t["amount_minor"] / 100.0
            sign = "+" if amt > 0 else ""
            lines.append(
                f"• `{t['entry_code']}` | **{sign}{amt:.2f} BDT**\n"
                f"  Type: `{t['entry_type']}` | 🗓️ {str(t['created_at'])[:16]}\n"
            )
        msg = "\n".join(lines)

    reply_markup = get_history_back_keyboard(lang)
    if query:
        await query.edit_message_text(msg, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(msg, reply_markup=reply_markup, parse_mode="Markdown")


async def show_payment_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    ps: PayoutService = context.bot_data["payout_service"]

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    all_payouts = ps.list_user_payouts(profile["id"], limit=100)

    # Determine page from callback data if paginated
    page = 0
    if query and query.data and "page:" in query.data:
        try:
            page = int(query.data.split("page:")[1].split(":")[0])
        except (IndexError, ValueError):
            page = 0

    PAGE_SIZE = 5
    if not all_payouts:
        msg = f"💳 **{get_message('btn_payment_history', lang)}**\n\n{get_message('empty_list', lang)}"
        reply_markup = get_history_back_keyboard(lang)
    else:
        total = len(all_payouts)
        total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = max(0, min(page, total_pages - 1))
        page_payouts = all_payouts[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]

        status_icons = {
            "REQUESTED": "⏳",
            "PENDING": "⏳",
            "UNDER_REVIEW": "🔎",
            "APPROVED": "🔄",
            "PROCESSING": "🔄",
            "PAID": "✅",
            "COMPLETED": "✅",
            "REJECTED": "❌",
            "CANCELLED": "🚫",
        }
        status_labels_en = {
            "REQUESTED": "Requested",
            "PENDING": "Pending",
            "UNDER_REVIEW": "Under Review",
            "APPROVED": "Approved",
            "PROCESSING": "Processing",
            "PAID": "Paid",
            "COMPLETED": "Paid",
            "REJECTED": "Rejected",
            "CANCELLED": "Cancelled",
        }
        header = f"💳 **{get_message('btn_payment_history', lang)} ({total})**"
        if total_pages > 1:
            header += f" — Page {page + 1}/{total_pages}"
        lines = [header + "\n"]

        for idx, p in enumerate(page_payouts, (page * PAGE_SIZE) + 1):
            st_raw = str(p.get("status") or "REQUESTED").upper()
            icon = status_icons.get(st_raw, "•")
            st_label = status_labels_en.get(st_raw, st_raw)
            amt = p.get("amount_minor", 0) / 100.0
            meth = p.get("payment_method") or "bKash"
            trx = p.get("payment_reference") or "N/A"
            date_str = str(p.get("reviewed_at") or p.get("updated_at") or p.get("created_at") or "")[:10]
            code = p.get("payout_code") or f"PAY-{idx}"

            line = (
                f"{icon} `{code}` | **{amt:.2f} BDT** ({st_label})\n"
                f"   • Method: {meth} | TrxID: `{trx}`\n"
                f"   • Date: {date_str}\n"
            )
            lines.append(line)
        msg = "\n".join(lines)

        nav_buttons = []
        if page > 0:
            prev_label = "⬅️ Previous"
            nav_buttons.append(InlineKeyboardButton(prev_label, callback_data=f"menu:payment_history:page:{page - 1}"))
        if page + 1 < total_pages:
            next_label = "Next ➡️"
            nav_buttons.append(InlineKeyboardButton(next_label, callback_data=f"menu:payment_history:page:{page + 1}"))

        back_buttons = [
            InlineKeyboardButton("⬅️ " + get_message("btn_history", lang), callback_data="menu:history"),
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ]
        inline_rows = []
        if nav_buttons:
            inline_rows.append(nav_buttons)
        inline_rows.append(back_buttons)
        reply_markup = InlineKeyboardMarkup(inline_rows)

    if query:
        await query.edit_message_text(msg, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(msg, reply_markup=reply_markup, parse_mode="Markdown")


async def show_withdrawal_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    ps: PayoutService = context.bot_data["payout_service"]

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    payouts = ps.list_user_payouts(profile["id"], limit=10)

    if not payouts:
        msg = f"📑 **{get_message('btn_withdrawal_history', lang)}**\n\n{get_message('empty_list', lang)}"
    else:
        status_icons = {
            "REQUESTED": "⏳",
            "UNDER_REVIEW": "🔎",
            "PAID": "✅",
            "REJECTED": "❌",
            "CANCELLED": "🚫",
        }
        lines = [f"📑 **{get_message('btn_withdrawal_history', lang)}**\n"]
        for p in payouts:
            icon = status_icons.get(p["status"], "•")
            amt = p["amount_minor"] / 100.0
            lines.append(
                f"{icon} `{p['payout_code']}` | **{amt:.2f} BDT** ({p['status']})\n"
                f"   Method: {p['payment_method']} | Wallet: `{p['recipient_wallet']}`\n"
                f"   Date: {str(p['created_at'])[:10]}\n"
            )
        msg = "\n".join(lines)

    reply_markup = get_back_to_menu_keyboard(lang)
    if query:
        await query.edit_message_text(msg, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(msg, reply_markup=reply_markup, parse_mode="Markdown")


async def show_rewards_rates(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    lang = get_user_lang(update, context)
    ss: Optional[SettingsService] = context.bot_data.get("settings_service")

    reward_bdt = (ss.get_int("default_reward_bdt_paisa", 7000) / 100.0) if ss else 70.0
    min_payout_bdt = (ss.get_int("min_payout_bdt_paisa", 5000) / 100.0) if ss else 50.0
    usd_rate = ss.get_float("default_usd_bdt_rate", 70.0) if ss else 70.0
    comm = ss.get("commission_rate_percent", "0") if ss else "0"

    from app.services.settings_service import DEFAULT_RATES
    rates = ss.get_all_rates() if (ss and hasattr(ss, "get_all_rates")) else {}

    rate_coupon_usd = rates.get("rate_coupon_usd", DEFAULT_RATES["rate_coupon_usd"])
    rate_coupon_gbp = rates.get("rate_coupon_gbp", DEFAULT_RATES["rate_coupon_gbp"])
    rate_coupon_hkd = rates.get("rate_coupon_hkd", DEFAULT_RATES["rate_coupon_hkd"])
    rate_coupon_chf = rates.get("rate_coupon_chf", DEFAULT_RATES["rate_coupon_chf"])
    rate_coupon_sar = rates.get("rate_coupon_sar", DEFAULT_RATES["rate_coupon_sar"])
    rate_coupon_eur = rates.get("rate_coupon_eur", DEFAULT_RATES["rate_coupon_eur"])
    rate_coupon_jpy = rates.get("rate_coupon_jpy", DEFAULT_RATES["rate_coupon_jpy"])
    rate_coupon_aud = rates.get("rate_coupon_aud", DEFAULT_RATES["rate_coupon_aud"])
    rate_usa_gpc_usd = rates.get("rate_usa_gpc_usd", DEFAULT_RATES["rate_usa_gpc_usd"])
    rate_uk_gpc_gbp = rates.get("rate_uk_gpc_gbp", DEFAULT_RATES["rate_uk_gpc_gbp"])
    rate_hk_gpc_hkd = rates.get("rate_hk_gpc_hkd", DEFAULT_RATES["rate_hk_gpc_hkd"])
    rate_chf_gpc_chf = rates.get("rate_chf_gpc_chf", DEFAULT_RATES["rate_chf_gpc_chf"])
    rate_sar_gpc_sar = rates.get("rate_sar_gpc_sar", DEFAULT_RATES["rate_sar_gpc_sar"])
    rate_eur_gpc_eur = rates.get("rate_eur_gpc_eur", DEFAULT_RATES["rate_eur_gpc_eur"])
    rate_jpy_gpc_jpy = rates.get("rate_jpy_gpc_jpy", DEFAULT_RATES["rate_jpy_gpc_jpy"])
    rate_aud_gpc_aud = rates.get("rate_aud_gpc_aud", DEFAULT_RATES["rate_aud_gpc_aud"])

    text = get_message(
        "rewards_rates_card",
        lang,
        reward_bdt=f"{reward_bdt:.2f}",
        min_payout_bdt=f"{min_payout_bdt:.2f}",
        usd_rate=f"{usd_rate:.1f}",
        commission=comm,
        rate_coupon_usd=f"{float(rate_coupon_usd):.2f}",
        rate_coupon_gbp=f"{float(rate_coupon_gbp):.2f}",
        rate_coupon_hkd=f"{float(rate_coupon_hkd):.2f}",
        rate_coupon_chf=f"{float(rate_coupon_chf):.2f}",
        rate_coupon_sar=f"{float(rate_coupon_sar):.2f}",
        rate_coupon_eur=f"{float(rate_coupon_eur):.2f}",
        rate_coupon_jpy=f"{float(rate_coupon_jpy):.2f}",
        rate_coupon_aud=f"{float(rate_coupon_aud):.2f}",
        rate_usa_gpc_usd=f"{float(rate_usa_gpc_usd):.2f}",
        rate_uk_gpc_gbp=f"{float(rate_uk_gpc_gbp):.2f}",
        rate_hk_gpc_hkd=f"{float(rate_hk_gpc_hkd):.2f}",
        rate_chf_gpc_chf=f"{float(rate_chf_gpc_chf):.2f}",
        rate_sar_gpc_sar=f"{float(rate_sar_gpc_sar):.2f}",
        rate_eur_gpc_eur=f"{float(rate_eur_gpc_eur):.2f}",
        rate_jpy_gpc_jpy=f"{float(rate_jpy_gpc_jpy):.2f}",
        rate_aud_gpc_aud=f"{float(rate_aud_gpc_aud):.2f}",
    )

    user = update.effective_user
    if user and context and context.bot_data:
        repo = context.bot_data.get("firestore_repo")
        if repo and hasattr(repo, "get_user"):
            try:
                u = repo.get_user(user.id)
                if isinstance(u, dict) and u.get("custom_rate_enabled"):
                    custom_items = []
                    if u.get("custom_gpc_rate_bdt"):
                        custom_items.append(f"• GPC Rate: `{float(u['custom_gpc_rate_bdt']):.2f} BDT`")
                    if u.get("custom_coupon_rate_bdt"):
                        custom_items.append(f"• Coupon Rate: `{float(u['custom_coupon_rate_bdt']):.2f} BDT`")
                    elif u.get("custom_rate_bdt"):
                        custom_items.append(f"• Custom Rate: `{float(u['custom_rate_bdt']):.2f} BDT`")
                    if custom_items:
                        lbl = "⭐️ *Your Exclusive Custom Rates:*\n" + "\n".join(custom_items)
                        text += f"\n\n{lbl}"
            except Exception:
                pass

    reply_markup = get_back_to_menu_keyboard(lang)
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def show_refer_earn(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]

    try:
        from config import get_bot_display_name
        fallback_username = get_bot_display_name().lower().replace(" ", "") + "bot"
    except Exception:
        fallback_username = "playorderbot"
    bot_username = context.bot.username or fallback_username
    ref_link = f"https://t.me/{bot_username}?start=ref_{user.id}"
    ref_count = us.count_referrals(user.id)

    text = get_message(
        "refer_earn_card",
        lang,
        referral_link=ref_link,
        referrals_count=ref_count,
    )
    reply_markup = get_back_to_menu_keyboard(lang)
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def toggle_notifications_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]

    new_state = us.toggle_notifications(user.id)
    status_str = "সক্রিয় (Active ✅)" if new_state else "নিষ্ক্রিয় (Disabled ❌)"

    text = get_message("notification_settings_card", lang, status=status_str)
    reply_markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 " + ("বন্ধ করুন" if new_state else "চালু করুন"), callback_data="action:toggle_notif"),
        ],
        [
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ],
    ])
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def show_history_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Displays the History Submenu (Payment History, Transaction History, Back to Main Menu)."""
    query = update.callback_query
    lang = get_user_lang(update, context)
    text = get_message("history_menu_text", lang)
    reply_markup = get_history_keyboard(lang)
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def show_help_rules_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Displays the Help & Rules Submenu (Help & FAQ, Terms & Rules, Back to Main Menu)."""
    query = update.callback_query
    lang = get_user_lang(update, context)
    text = get_message("help_rules_menu_text", lang)
    reply_markup = get_help_rules_keyboard(lang)
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def show_contact_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Direct communication with admin (@popshotadmin), zero ticket system."""
    await show_contact_support(update, context)


async def show_help_faq(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    lang = get_user_lang(update, context)
    text = get_message("help_faq_text", lang)
    reply_markup = get_help_rules_back_keyboard(lang)
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def show_terms_rules(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    lang = get_user_lang(update, context)
    text = get_message("terms_rules_text", lang)
    reply_markup = get_help_rules_back_keyboard(lang)
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def show_contact_support(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    lang = get_user_lang(update, context)
    text = get_message("support_text", lang)
    if query:
        await query.edit_message_text(text, reply_markup=None, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=None, parse_mode="Markdown")


async def show_payment_method(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    method = profile.get("default_payment_method") or "N/A"
    wallet = profile.get("default_wallet_number") or ("নির্ধারণ করা নেই" if lang == "bn" else "Not set")

    text = get_message(
        "payment_method_card",
        lang,
        method=method,
        wallet_number=wallet,
    )
    reply_markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("bKash 📱", callback_data="w_method:bKash"),
            InlineKeyboardButton("Nagad 📱", callback_data="w_method:Nagad"),
        ],
        [
            InlineKeyboardButton("Rocket 📱", callback_data="w_method:Rocket"),
            InlineKeyboardButton("Upay 📱", callback_data="w_method:Upay"),
        ],
        [
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ],
    ])
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def show_withdraw_methods(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Displays the dedicated informational screen for supported withdrawal methods (bKash, Nagad, Binance UID, USDT BEP20)."""
    query = update.callback_query
    lang = get_user_lang(update, context)
    text = get_message("withdraw_methods_info", lang)
    reply_markup = get_back_to_menu_keyboard(lang)
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")


# ==============================================================================
# Order Submission Conversation Flow (4 Steps)
# ==============================================================================

async def start_order_submission(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    lang = get_user_lang(update, context)
    context.user_data["awaiting_payment_method"] = None
    context.user_data["awaiting_search_order_id"] = False
    context.user_data["awaiting_name_change"] = False
    context.user_data["awaiting_withdraw_amount"] = False
    context.user_data["awaiting_dispute_reason"] = False
    context.user_data.pop("withdraw_method", None)
    context.user_data.pop("withdraw_wallet", None)
    context.user_data.pop("withdraw_amount_paisa", None)
    context.user_data.pop("bank_draft", None)
    ss: SettingsService = context.bot_data["settings_service"]

    if ss.is_maintenance_mode():
        msg = get_message("maintenance_notice", lang)
        if query:
            await query.edit_message_text(msg, reply_markup=get_back_to_menu_keyboard(lang), parse_mode="Markdown")
        return ConversationHandler.END

    if await _reject_if_suspended(update, context, lang, edit_query=bool(query)):
        return ConversationHandler.END

    text = get_message("submit_order_prompt_id", lang)
    reply_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
    ])

    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    return ORDER_ID


async def order_package_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = get_user_lang(update, context)
    package_name = update.effective_message.text.strip()
    if not package_name or len(package_name) < 3:
        await update.effective_message.reply_text("❌ Please enter a valid package name or app title.")
        return ORDER_PACKAGE

    context.user_data["order_package"] = package_name
    gps = context.bot_data.get("google_play_service")

    # If package belongs to our owned Google Play Console apps, offer SKU & Token automated verification
    if gps and gps.is_owned_package(package_name):
        context.user_data["is_owned_package"] = True
        text = get_message("submit_order_prompt_sku", lang)
        reply_markup = InlineKeyboardMarkup([
            [InlineKeyboardButton(get_message("btn_skip", lang), callback_data="skip_sku")],
            [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
        ])
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")
        return ORDER_SKU
    else:
        context.user_data["is_owned_package"] = False
        context.user_data["order_sku"] = None
        context.user_data["order_purchase_token"] = None
        text = get_message("submit_order_prompt_id", lang)
        reply_markup = InlineKeyboardMarkup([
            [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
        ])
        await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")
        return ORDER_ID


async def order_sku_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = get_user_lang(update, context)
    sku = update.effective_message.text.strip()
    context.user_data["order_sku"] = sku

    text = get_message("submit_order_prompt_token", lang)
    reply_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(get_message("btn_skip", lang), callback_data="skip_token")],
        [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
    ])
    await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    return ORDER_TOKEN


async def order_sku_skipped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    lang = get_user_lang(update, context)
    context.user_data["order_sku"] = None
    context.user_data["order_purchase_token"] = None

    text = get_message("submit_order_prompt_id", lang)
    reply_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
    ])
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    return ORDER_ID


async def order_token_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = get_user_lang(update, context)
    token = update.effective_message.text.strip()
    if token.lower() in ("skip", "none"):
        context.user_data["order_purchase_token"] = None
    else:
        context.user_data["order_purchase_token"] = token

    text = get_message("submit_order_prompt_id", lang)
    reply_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
    ])
    await update.effective_message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    return ORDER_ID


async def order_token_skipped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    lang = get_user_lang(update, context)
    context.user_data["order_purchase_token"] = None

    text = get_message("submit_order_prompt_id", lang)
    reply_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
    ])
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    return ORDER_ID


async def order_id_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = get_user_lang(update, context)
    if await _reject_if_suspended(update, context, lang):
        return ConversationHandler.END
    if update.effective_message and update.effective_message.text:
        msg_text = update.effective_message.text.strip()
        if any(msg_text.startswith(icon) for icon in ("🧾", "💰", "📄", "🔎", "👤", "💳", "💸", "✏️", "ℹ️", "📞")):
            return await cancel_conversation(update, context)
    os_: OrderService = context.bot_data["order_service"]
    raw_id = update.effective_message.text.strip()
    norm_id = os_.normalize_order_id(raw_id)
    if not norm_id.startswith("GPA.") and re.match(r"^\d{4}-\d{4}-\d{4}-\d{5}(?:\.\.\d+)?$", norm_id):
        norm_id = f"GPA.{norm_id}"

    # Format validation: e.g. GPA.1234-5678-9012-34567
    if not re.match(r"^GPA\.\d{4}-\d{4}-\d{4}-\d{5}(?:\.\.\d+)?$", norm_id):
        await update.effective_message.reply_text(
            get_message("submit_order_invalid_id", lang),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
            ]),
            parse_mode="Markdown",
        )
        return ORDER_ID

    # Check duplicate early
    dup = os_.check_duplicate(norm_id)
    if dup:
        msg = get_message("order_duplicate_error", lang, order_id=norm_id)
        await update.effective_message.reply_text(msg, reply_markup=get_back_to_menu_keyboard(lang), parse_mode="Markdown")
        return ConversationHandler.END

    context.user_data["order_id_norm"] = norm_id
    summary_text = get_message("submit_order_confirm_prompt", lang, order_id=norm_id)
    reply_markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(get_message("btn_confirm", lang), callback_data="confirm_submit_order"),
            InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv"),
        ],
    ])
    await update.effective_message.reply_text(summary_text, reply_markup=reply_markup, parse_mode="Markdown")
    return ORDER_CONFIRM


async def order_desc_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = get_user_lang(update, context)
    desc = update.effective_message.text.strip()
    context.user_data["order_desc"] = desc
    return ORDER_CONFIRM


async def order_confirmed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    user = update.effective_user
    lang = get_user_lang(update, context)

    try:
        us: UserService = context.bot_data["user_service"]
        os_: OrderService = context.bot_data["order_service"]
        ss: SettingsService = context.bot_data["settings_service"]
        app_config = context.bot_data.get("config")
        if await _reject_if_suspended(update, context, lang, edit_query=True):
            return ConversationHandler.END
        profile = us.get_or_create_user(user.id, user.username, user.first_name)
        uid = profile.get("id") or profile.get("telegram_id") or (user.id if user else 0)

        order_id = context.user_data.get("order_id_norm", "")
        reward_paisa = ss.get_int("default_reward_bdt_paisa", 7000) if ss else None
        auto_verify = bool(app_config.google_play_auto_verify) if app_config else True

        success, msg, order_row = await asyncio.to_thread(
            os_.submit_order_by_id,
            user_id=uid,
            raw_order_id=order_id,
            reward_amount_paisa=reward_paisa,
            auto_verify=auto_verify,
            require_price_info=True,
        )

        if not success:
            if "PURCHASE_BEFORE_TODAY_2PM_BST" in msg:
                p_bst = (
                    (order_row.get("purchase_time_bst") or order_row.get("purchase_date"))
                    if (order_row and isinstance(order_row, dict))
                    else "N/A"
                )
                err_text = get_message("order_before_today_2pm_bst", lang, purchase_time_bst=p_bst)
            elif "ORDER_EXPIRED" in msg:
                p_date = order_row.get("purchase_date") if (order_row and isinstance(order_row, dict)) else "N/A"
                e_date = (order_row.get("expiration_date") or order_row.get("expire_at")) if (order_row and isinstance(order_row, dict)) else "N/A"
                err_text = get_message("order_expired", lang, purchase_date=p_date, expiration_date=e_date)
            elif "DUPLICATE_TOKEN" in msg:
                err_text = get_message("order_duplicate_token_error", lang)
            elif "GPC_RECEIPT_REQUIRED" in msg:
                context.user_data["gpc_submission"] = {
                    "raw_order_id": order_id,
                    "normalized_id": order_row.get("order_id_normalized", order_id) if (order_row and isinstance(order_row, dict)) else order_id,
                    "order_data": order_row if (order_row and isinstance(order_row, dict)) else {},
                    "screenshots": [],
                }
                context.user_data["awaiting_gpc_screenshot"] = True
                context.user_data["awaiting_order_id"] = False

                oid = order_row.get("order_id_normalized", order_id) if (order_row and isinstance(order_row, dict)) else order_id
                amt = f"{float(order_row.get('rounded_amount') or order_row.get('list_price') or 0.0):.2f}" if (order_row and isinstance(order_row, dict)) else "0.00"
                curr = (order_row.get("currency") or "UNKNOWN") if (order_row and isinstance(order_row, dict)) else "UNKNOWN"
                paisa = order_row.get("reward_amount_minor", 0) if (order_row and isinstance(order_row, dict)) else 0
                reward_bdt = f"{paisa / 100.0:.2f}"

                prompt_msg = get_message(
                    "gpc_receipt_prompt",
                    lang,
                    order_id=oid,
                    amount=amt,
                    currency=curr,
                    reward_bdt=reward_bdt,
                )
                reply_markup = get_gpc_screenshot_keyboard(lang, count=0)
                await _safe_edit_message_text(query, prompt_msg, reply_markup=reply_markup, parse_mode="Markdown")
                return ConversationHandler.END
            else:
                err_text = get_message("order_duplicate_error", lang, order_id=order_id)
            await _safe_edit_message_text(query, err_text, reply_markup=get_back_to_menu_keyboard(lang), parse_mode="Markdown")
            return ConversationHandler.END

        order_code = order_row.get("order_code") if (order_row and isinstance(order_row, dict)) else (context.user_data.get("order_id_norm") or "N/A")

        if msg == "VERIFIED":
            cat = order_row.get("item_type") or "Coupon" if (order_row and isinstance(order_row, dict)) else "Coupon"
            curr = order_row.get("currency") or "USD" if (order_row and isinstance(order_row, dict)) else "USD"
            rounded_amt = order_row.get("rounded_amount") or 0.0 if (order_row and isinstance(order_row, dict)) else 0.0
            final_paisa = order_row.get("reward_amount_minor", reward_paisa) if (order_row and isinstance(order_row, dict)) else reward_paisa
            reward_bdt = f"{final_paisa / 100.0:.2f}"
            repo = getattr(os_, "firestore_repo", None) or context.bot_data.get("firestore_repo")
            ls_ord = context.bot_data.get("ledger_service")
            bal = _resolve_bot_canonical_balance(ls_ord, repo, uid, username=getattr(update.effective_user, "username", None))
            ack_text = generate_order_summary(
                order_row if (order_row and isinstance(order_row, dict)) else None,
                order_id=order_code,
                category=cat,
                currency=curr,
                amount=rounded_amt,
                reward_bdt=reward_bdt,
                status="APPROVED",
                lang=lang,
                is_credit_successful=True,
                user_balance=bal,
                repo=repo,
            )
            await _safe_edit_message_text(query, ack_text, reply_markup=get_back_to_menu_keyboard(lang), parse_mode=None)
            return ConversationHandler.END
        elif msg == "GPC_PENDING_VERIFICATION":
            final_paisa = order_row.get("reward_amount_minor", reward_paisa) if (order_row and isinstance(order_row, dict)) else reward_paisa
            reward_bdt = f"{final_paisa / 100.0:.2f}"
            curr = order_row.get("currency") or "USD" if (order_row and isinstance(order_row, dict)) else "USD"
            rounded_amt = order_row.get("rounded_amount") or 0.0 if (order_row and isinstance(order_row, dict)) else 0.0
            ack_text = generate_order_summary(
                order_row if (order_row and isinstance(order_row, dict)) else None,
                order_id=order_code,
                category="GPC",
                currency=curr,
                amount=rounded_amt,
                reward_bdt=reward_bdt,
                status="PENDING_VERIFICATION",
                lang=lang,
            )
        elif msg == "REJECTED_BY_API":
            ack_text = generate_order_summary(
                order_row if (order_row and isinstance(order_row, dict)) else None,
                order_id=order_code,
                status="REJECTED",
                lang=lang,
                rejection_reason=get_message("order_rejected_api", lang),
            )
        elif msg == "PURCHASE_PENDING":
            ack_text = generate_order_summary(
                order_row if (order_row and isinstance(order_row, dict)) else None,
                order_id=order_code,
                status="PENDING_REVIEW",
                lang=lang,
                rejection_reason=get_message("order_pending_api", lang),
            )
        else:
            ack_text = generate_order_summary(
                order_row if (order_row and isinstance(order_row, dict)) else None,
                order_id=order_code,
                status="PENDING_REVIEW",
                lang=lang,
            )

        await _safe_edit_message_text(query, ack_text, reply_markup=get_back_to_menu_keyboard(lang), parse_mode="Markdown")
        return ConversationHandler.END
    except Exception as exc:
        logger.error(
            "Unexpected error in order_confirmed for user_id=%s: %s",
            user.id if user else "unknown",
            exc,
            exc_info=True,
        )
        await _safe_edit_message_text(
            query,
            get_message("error_generic", lang),
            reply_markup=get_back_to_menu_keyboard(lang),
            parse_mode=None,
        )
        return ConversationHandler.END


async def cancel_conversation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = get_user_lang(update, context)
    context.user_data["awaiting_order_id"] = False
    context.user_data["awaiting_gpc_screenshot"] = False
    context.user_data.pop("gpc_submission", None)
    context.user_data["awaiting_search_order_id"] = False
    context.user_data["awaiting_payment_method"] = None
    context.user_data["awaiting_name_change"] = False
    context.user_data["awaiting_withdraw_amount"] = False
    context.user_data["awaiting_dispute_reason"] = False
    context.user_data.pop("withdraw_method", None)
    context.user_data.pop("withdraw_wallet", None)
    context.user_data.pop("withdraw_amount_paisa", None)
    context.user_data.pop("bank_draft", None)
    if update.effective_message and update.effective_message.text:
        msg_text = update.effective_message.text.strip()
        if any(msg_text.startswith(icon) for icon in ("🧾", "💰", "📄", "🔎", "👤", "💳", "💸", "✏️", "ℹ️", "📞")):
            # User tapped a reference menu button while inside a conversation.
            # End conversation and immediately dispatch to reference text message router!
            await ref_handle_menu_text_message(update, context)
            return ConversationHandler.END

    text = get_message("action_cancelled", lang)
    reply_markup = get_reference_reply_keyboard(lang)

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text)
        if update.effective_message:
            await update.effective_message.reply_text(
                get_message("menu_header", lang),
                reply_markup=reply_markup,
            )
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup)
    return ConversationHandler.END


# ==============================================================================
# Withdrawal Request Conversation Flow (bKash & Nagad)
# ==============================================================================

async def start_withdrawal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user = update.effective_user
    lang = get_user_lang(update, context)
    context.user_data["awaiting_order_id"] = False
    context.user_data["awaiting_search_order_id"] = False
    context.user_data["awaiting_payment_method"] = None
    context.user_data["awaiting_name_change"] = False
    context.user_data["awaiting_dispute_reason"] = False
    context.user_data.pop("bank_draft", None)

    cfg = context.bot_data.get("config") if context and context.bot_data else None
    if cfg and not getattr(cfg, "enable_withdrawals", True):
        if query:
            await query.answer("Withdrawals are currently disabled.", show_alert=True)
        elif update.effective_message:
            await update.effective_message.reply_text("Withdrawals are currently disabled.")
        return ConversationHandler.END

    ss: SettingsService = context.bot_data["settings_service"]
    us: UserService = context.bot_data["user_service"]
    ls: LedgerService = context.bot_data["ledger_service"]

    if ss.is_maintenance_mode():
        msg = get_message("maintenance_notice", lang)
        if query:
            await query.edit_message_text(msg, reply_markup=get_back_to_menu_keyboard(lang), parse_mode="Markdown")
        return ConversationHandler.END

    if await _reject_if_suspended(update, context, lang, edit_query=bool(query)):
        return ConversationHandler.END

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    uid = profile.get("id") or profile.get("telegram_id") or user.id

    u_min = profile.get("user_min_payout_paisa")
    if u_min is None and profile.get("user_min_withdrawal_bdt"):
        try:
            u_min = int(round(float(profile["user_min_withdrawal_bdt"]) * 100))
        except (ValueError, TypeError):
            pass
    if u_min is not None and int(u_min) > 0:
        min_payout_paisa = int(u_min)
        min_payout_bdt = min_payout_paisa / 100.0
    bal = _resolve_bot_canonical_balance(
        ls,
        context.bot_data.get("firestore_repo"),
        uid,
        username=getattr(user, "username", None),
        user_record=profile,
    )
    if u_min is None or int(u_min or 0) <= 0:
        min_payout_paisa = ss.get_int("min_payout_bdt_paisa", 5000)
        min_payout_bdt = min_payout_paisa / 100.0

    if bal["available_paisa"] < min_payout_paisa:
        err_msg = (
            f"❌ **{get_message('withdraw_error_amount', lang)}**\n\n"
            f"• বর্তমান ব্যালান্স: {bal['available_paisa'] / 100.0:.2f} BDT\n"
            f"• ন্যূনতম উত্তোলন সীমা: {min_payout_bdt:.2f} BDT"
        )
        if query:
            await query.edit_message_text(err_msg, reply_markup=get_back_to_menu_keyboard(lang), parse_mode="Markdown")
        return ConversationHandler.END

    intro_text = get_message(
        "withdraw_intro",
        lang,
        available_bdt=f"{bal['available_paisa'] / 100.0:.2f}",
        min_payout_bdt=f"{min_payout_bdt:.2f}",
    )
    reply_markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("bKash 📱", callback_data="w_method:bKash"),
            InlineKeyboardButton("Nagad 📱", callback_data="w_method:Nagad"),
        ],
        [
            InlineKeyboardButton("Rocket 📱", callback_data="w_method:Rocket"),
            InlineKeyboardButton("Upay 📱", callback_data="w_method:Upay"),
        ],
        [
            InlineKeyboardButton("CellFin (IBBL) 🏦", callback_data="w_method:CellFin"),
            InlineKeyboardButton("Bank Transfer 🏛️", callback_data="w_method:Bank"),
        ],
        [
            InlineKeyboardButton("Binance (USDT) 🟡", callback_data="w_method:Binance"),
            InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv"),
        ],
    ])
    if query:
        await query.edit_message_text(intro_text, reply_markup=reply_markup, parse_mode="Markdown")
    return WITHDRAW_METHOD


async def withdraw_method_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    lang = get_user_lang(update, context)
    method = query.data.split(":")[-1]
    context.user_data["withdraw_method"] = method

    prompt = get_message("withdraw_prompt_wallet", lang, method=method)
    reply_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv")],
    ])
    await query.edit_message_text(prompt, reply_markup=reply_markup, parse_mode="Markdown")
    return WITHDRAW_WALLET


async def withdraw_wallet_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = get_user_lang(update, context)
    if update.effective_message and update.effective_message.text:
        msg_text = update.effective_message.text.strip()
        if any(msg_text.startswith(icon) for icon in ("🧾", "💰", "📄", "🔎", "👤", "💳", "💸", "✏️", "ℹ️", "📞")):
            return await cancel_conversation(update, context)
    ps: PayoutService = context.bot_data["payout_service"]
    us: UserService = context.bot_data["user_service"]
    ls: LedgerService = context.bot_data["ledger_service"]
    ss: Optional[SettingsService] = context.bot_data.get("settings_service")
    wallet = update.effective_message.text.strip()

    method = str(context.user_data.get("withdraw_method", "bKash")).strip()
    m_lower = method.lower()
    if m_lower == "rocket":
        if not ps.validate_rocket_number(wallet):
            await update.effective_message.reply_text(
                "❌ Please provide a valid 11- or 12-digit Rocket account number."
            )
            return WITHDRAW_WALLET
    elif m_lower in ("bkash", "nagad", "upay"):
        if not ps.validate_wallet_number(wallet):
            await update.effective_message.reply_text(get_message("withdraw_error_wallet", lang))
            return WITHDRAW_WALLET
    elif "cellfin" in m_lower:
        mob = wallet.split("(")[0].strip() if "(" in wallet else wallet.strip()
        if not ps.validate_wallet_number(mob):
            await update.effective_message.reply_text(
                "❌ অনুগ্রহ করে একটি সঠিক ১১ ডিজিটের মোবাইল নম্বর দিন।" if lang == "bn" else "❌ Please provide a valid 11-digit mobile number for CellFin."
            )
            return WITHDRAW_WALLET
    elif "binance" in m_lower:
        cleaned_b = wallet.replace("UID:", "").strip()
        if len(cleaned_b) < 5:
            await update.effective_message.reply_text(
                "❌ অনুগ্রহ করে একটি সঠিক Binance Pay ID / UID দিন।" if lang == "bn" else "❌ Please provide a valid Binance Pay ID / UID."
            )
            return WITHDRAW_WALLET
    elif "bank" in m_lower:
        if len(wallet) < 5:
            await update.effective_message.reply_text(
                "❌ অনুগ্রহ করে সঠিক ব্যাংক অ্যাকাউন্ট বিবরণ দিন।" if lang == "bn" else "❌ Please provide valid bank account details."
            )
            return WITHDRAW_WALLET
    else:
        if not wallet:
            await update.effective_message.reply_text(get_message("withdraw_error_wallet", lang))
            return WITHDRAW_WALLET

    if await _reject_if_suspended(update, context, lang):
        return ConversationHandler.END

    user = update.effective_user
    profile = us.get_or_create_user(user.id)
    uid = profile.get("id") or profile.get("telegram_id") or user.id
    if UserService.is_account_suspended(profile):
        await update.effective_message.reply_text(
            _get_suspended_notice(lang),
            reply_markup=get_back_to_menu_keyboard(lang),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    bal = _resolve_bot_canonical_balance(
        ls,
        context.bot_data.get("firestore_repo"),
        uid,
        username=getattr(update.effective_user, "username", None) if update else None,
    )
    available_paisa = bal.get("available_paisa", 0)
    min_paisa = ss.get_int("min_payout_bdt_paisa", 5000) if ss else 5000

    if available_paisa < min_paisa:
        await update.effective_message.reply_text(
            get_message("withdraw_error_amount", lang),
            reply_markup=get_back_to_menu_keyboard(lang),
        )
        return ConversationHandler.END

    context.user_data["withdraw_wallet"] = wallet
    context.user_data["withdraw_amount_paisa"] = available_paisa

    amount_bdt_dec = Decimal(available_paisa) / Decimal("100")
    is_binance = str(method).strip().lower() in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in str(method).strip().lower()
    if is_binance:
        b_rate_dec, b_rate_disp = _get_live_binance_rate(context)
        usdt_val = (amount_bdt_dec / b_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        summary = (
            f"💸 **Confirmation**\n\n"
            f"• Withdrawal Amount: **{amount_bdt_dec:.2f} BDT**\n"
            f"• Conversion Rate: **{b_rate_disp} BDT = 1 USDT**\n"
            f"• Calculated Payout: **{usdt_val:.2f} USDT**\n"
            f"• Payout Currency: **USDT**\n"
            f"• Method: {method}\n"
            f"• Wallet / Account: `{wallet}`\n\n"
            f"Press Confirm below to submit your withdrawal request:"
        )
    else:
        summary = (
            f"💸 **Confirmation**\n\n"
            f"• Amount: **{amount_bdt_dec:.2f} BDT**\n"
            f"• Method: {method}\n"
            f"• Wallet / Account: `{wallet}`\n\n"
            f"Press Confirm below to submit your withdrawal request:"
        )
    reply_markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(get_message("btn_confirm", lang), callback_data="confirm_withdraw"),
            InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv"),
        ],
    ])
    await update.effective_message.reply_text(summary, reply_markup=reply_markup, parse_mode="Markdown")
    return WITHDRAW_CONFIRM


async def withdraw_amount_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = get_user_lang(update, context)
    if update.effective_message and update.effective_message.text:
        msg_text = update.effective_message.text.strip()
        if any(msg_text.startswith(icon) for icon in ("🧾", "💰", "📄", "🔎", "👤", "💳", "💸", "✏️", "ℹ️", "📞")):
            return await cancel_conversation(update, context)
    user = update.effective_user
    us: UserService = context.bot_data["user_service"]
    ls: LedgerService = context.bot_data["ledger_service"]
    ss: SettingsService = context.bot_data["settings_service"]

    if await _reject_if_suspended(update, context, lang):
        return ConversationHandler.END

    raw_amount = update.effective_message.text if update.effective_message else ""
    amount_paisa = parse_withdrawal_bdt_to_paisa(raw_amount)
    if amount_paisa is None:
        await update.effective_message.reply_text(get_message("withdraw_error_amount", lang))
        return WITHDRAW_AMOUNT

    profile = us.get_or_create_user(user.id)
    uid = profile.get("id") or profile.get("telegram_id") or user.id
    if UserService.is_account_suspended(profile):
        await update.effective_message.reply_text(
            _get_suspended_notice(lang),
            reply_markup=get_back_to_menu_keyboard(lang),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    bal = _resolve_bot_canonical_balance(
        ls,
        context.bot_data.get("firestore_repo"),
        uid,
        username=getattr(update.effective_user, "username", None) if update else None,
    )
    min_paisa = ss.get_int("min_payout_bdt_paisa", 5000)

    if amount_paisa < min_paisa or amount_paisa > bal["available_paisa"]:
        await update.effective_message.reply_text(get_message("withdraw_error_amount", lang))
        return WITHDRAW_AMOUNT

    if amount_paisa != bal["available_paisa"]:
        avail_bdt = bal["available_paisa"] / 100.0
        err_msg = (
            f"❌ **উত্তোলন শুধুমাত্র সম্পূর্ণ ব্যালান্সের জন্য প্রযোজ্য (Full Balance Required)**\n\n"
            f"• আপনার বর্তমান ব্যালান্স: **{avail_bdt:.2f} BDT**\n"
            f"• আংশিক উত্তোলন (Partial withdrawal) অনুমোদিত নয়। আপনাকে আপনার সম্পূর্ণ ব্যালান্স ({avail_bdt:.2f} BDT) উত্তোলন করতে হবে।"
            if lang == "bn" else
            f"❌ **Full Balance Withdrawal Required**\n\n"
            f"• Current Available Balance: **{avail_bdt:.2f} BDT**\n"
            f"• Partial withdrawals are not permitted. You must withdraw your entire available balance ({avail_bdt:.2f} BDT)."
        )
        await update.effective_message.reply_text(err_msg, parse_mode="Markdown")
        return WITHDRAW_AMOUNT

    context.user_data["withdraw_amount_paisa"] = amount_paisa

    amount_bdt_dec = Decimal(amount_paisa) / Decimal("100")
    method_name = context.user_data.get('withdraw_method') or ""
    is_binance = str(method_name).strip().lower() in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in str(method_name).strip().lower()
    if is_binance:
        b_rate_dec, b_rate_disp = _get_live_binance_rate(context)
        usdt_val = (amount_bdt_dec / b_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        summary = (
            f"💸 **Confirmation**\n\n"
            f"• Withdrawal Amount: **{amount_bdt_dec:.2f} BDT**\n"
            f"• Conversion Rate: **{b_rate_disp} BDT = 1 USDT**\n"
            f"• Calculated Payout: **{usdt_val:.2f} USDT**\n"
            f"• Payout Currency: **USDT**\n"
            f"• Method: {method_name}\n"
            f"• Wallet / Account: `{context.user_data.get('withdraw_wallet')}`\n\n"
            f"Press Confirm below to submit your withdrawal request:"
        )
    else:
        summary = (
            f"💸 **Confirmation**\n\n"
            f"• Amount: **{amount_bdt_dec:.2f} BDT**\n"
            f"• Method: {method_name}\n"
            f"• Wallet / Account: `{context.user_data.get('withdraw_wallet')}`\n\n"
            f"Press Confirm below to submit your withdrawal request:"
        )
    reply_markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(get_message("btn_confirm", lang), callback_data="confirm_withdraw"),
            InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="cancel_conv"),
        ],
    ])
    await update.effective_message.reply_text(summary, reply_markup=reply_markup, parse_mode="Markdown")
    return WITHDRAW_CONFIRM


async def withdraw_confirmed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query:
        try:
            await query.answer("Processing withdrawal...")
        except Exception:
            pass
    user = update.effective_user
    lang = get_user_lang(update, context)

    us: UserService = context.bot_data["user_service"]
    ps: PayoutService = context.bot_data["payout_service"]
    ss: SettingsService = context.bot_data["settings_service"]

    if await _reject_if_suspended(update, context, lang, edit_query=True):
        return ConversationHandler.END

    if context.user_data.get("withdraw_in_flight"):
        return ConversationHandler.END
    context.user_data["withdraw_in_flight"] = True
    try:
        try:
            if query:
                await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass

        profile = await asyncio.to_thread(us.get_or_create_user, user.id)
        uid = profile.get("id") or profile.get("telegram_id") or user.id
        method = context.user_data.get("withdraw_method", "bKash")
        wallet = context.user_data.get("withdraw_wallet", "")
        amt_paisa = int(round(float(context.user_data.get("withdraw_amount_paisa", 0) or 0)))
        min_paisa = await asyncio.to_thread(ss.get_int, "min_payout_bdt_paisa", 5000)

        raw_uid = getattr(update, "update_id", None)
        idem_key: Optional[str] = None
        if isinstance(raw_uid, int) and not isinstance(raw_uid, bool):
            idem_key = f"upd_{raw_uid}"
        elif query is not None and getattr(query, "id", None):
            idem_key = f"cbq_{query.id}"

        success, msg, payout_row = await asyncio.to_thread(
            ps.request_payout,
            user_id=uid,
            amount_paisa=amt_paisa,
            payment_method=method,
            recipient_wallet=wallet,
            min_payout_paisa=min_paisa,
            idempotency_key=idem_key,
            skip_live_refund_check=True,
        )

        if not success:
            if "CONCURRENCY" in str(msg).upper():
                busy_msg = get_message("withdraw_server_busy", lang)
                await query.edit_message_text(busy_msg, reply_markup=get_back_to_menu_keyboard(lang))
                return ConversationHandler.END
            if "DAILY_LIMIT_REACHED" in str(msg):
                clean_msg = str(msg).split("DAILY_LIMIT_REACHED:", 1)[-1].strip()
                await query.edit_message_text(f"⚠️ {clean_msg}", reply_markup=get_back_to_menu_keyboard(lang))
                return ConversationHandler.END
            await query.edit_message_text(f"❌ {msg}", reply_markup=get_back_to_menu_keyboard(lang))
            return ConversationHandler.END

        ack_text = get_message(
            "withdraw_submitted_success",
            lang,
            payout_code=payout_row["payout_code"],
            amount_bdt=f"{amt_paisa / 100.0:.2f}",
            method=method,
            wallet=wallet,
        )
        try:
            await query.edit_message_text(ack_text, reply_markup=get_back_to_menu_keyboard(lang), parse_mode="Markdown")
        except Exception:
            await query.edit_message_text(ack_text, reply_markup=get_back_to_menu_keyboard(lang))
        return ConversationHandler.END
    except Exception as wd_exc:
        logger.exception("Unhandled error in withdraw_confirmed: %s", wd_exc)
        if query:
            try:
                await query.edit_message_text(
                    "⚠️ Unable to complete your withdrawal right now. Please tap Withdraw Balance and try again.",
                    reply_markup=get_back_to_menu_keyboard(lang),
                )
            except Exception:
                pass
        return ConversationHandler.END
    finally:
        context.user_data["withdraw_in_flight"] = False


# ==============================================================================
# REFERENCE UI CLONE HANDLERS (Noman006Bot)
# ==============================================================================

async def ref_handle_submit_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """1. Submit Order ID entrypoint: prompts user for Google Play Order ID immediately."""
    lang = get_user_lang(update, context)
    ss: Optional[SettingsService] = context.bot_data.get("settings_service") if context and context.bot_data else None
    if ss:
        is_maint = await asyncio.to_thread(ss.is_maintenance_mode)
        if is_maint:
            if update.effective_message:
                await update.effective_message.reply_text(
                    get_message("maintenance_notice", lang),
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
            context.user_data["awaiting_order_id"] = False
            return
        is_enabled = await asyncio.to_thread(ss.is_order_submission_enabled)
        if not is_enabled:
            if update.effective_message:
                await update.effective_message.reply_text(
                    get_message("order_submissions_paused", lang),
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
            context.user_data["awaiting_order_id"] = False
            return

    if await _reject_if_suspended(update, context, lang, reply_markup=get_reference_reply_keyboard(lang)):
        context.user_data["awaiting_order_id"] = False
        return
    context.user_data["awaiting_order_id"] = True
    context.user_data["awaiting_search_order_id"] = False
    context.user_data["awaiting_payment_method"] = None
    context.user_data["awaiting_name_change"] = False
    context.user_data["awaiting_withdraw_amount"] = False
    context.user_data["awaiting_dispute_reason"] = False
    context.user_data.pop("withdraw_method", None)
    context.user_data.pop("withdraw_wallet", None)
    context.user_data.pop("withdraw_amount_paisa", None)
    context.user_data.pop("bank_draft", None)

    text = get_message("ref_submit_order_prompt", lang)
    reply_markup = get_reference_reply_keyboard(lang)
    if update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup)


async def ref_handle_order_id_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Processes submitted Google Play Order ID with format check, Google API verification, duplicate check, and GPC/Coupon credit."""
    user = update.effective_user
    if not user or not update.effective_message:
        return

    lang = get_user_lang(update, context)
    try:
        raw_text = (update.effective_message.text or "").strip()
        if any(raw_text.startswith(icon) for icon in ("🧾", "💰", "📄", "🔎", "👤", "💳", "💸", "✏️", "ℹ️", "📞")) or raw_text.lower() in ("cancel", "/cancel", "exit", "main menu", "menu", "/menu", "/start", "back"):
            context.user_data["awaiting_order_id"] = False
            await ref_handle_menu_text_message(update, context)
            return

        ss: Optional[SettingsService] = context.bot_data.get("settings_service") if context and context.bot_data else None
        if ss:
            if ss.is_maintenance_mode():
                context.user_data["awaiting_order_id"] = False
                await update.effective_message.reply_text(
                    get_message("maintenance_notice", lang),
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
                return
            if not ss.is_order_submission_enabled():
                context.user_data["awaiting_order_id"] = False
                await update.effective_message.reply_text(
                    get_message("order_submissions_paused", lang),
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
                return

        us: UserService = context.bot_data["user_service"]
        os: OrderService = context.bot_data["order_service"]
        if await _reject_if_suspended(update, context, lang, reply_markup=get_reference_reply_keyboard(lang)):
            context.user_data["awaiting_order_id"] = False
            return
        profile = us.get_or_create_user(user.id, user.username, user.first_name)
        uid = profile.get("id") or profile.get("telegram_id") or user.id

        # Check basic order ID structure & extract all GPA IDs (supports multiple IDs separated by newlines, commas, or spaces)
        import re
        extracted_ids = re.findall(r'GPA\.\d{4}-\d{4}-\d{4}-\d{5}(?:\.\.\d+)?', raw_text, re.IGNORECASE)
        if not extracted_ids:
            chunks = re.split(r'[\r\n,;\s]+', raw_text.strip())
            extracted_ids = [c.strip() for c in chunks if c.strip().upper().startswith("GPA.") or "GPA" in c.strip().upper()]

        if not extracted_ids:
            await _safe_reply_text(
                update.effective_message,
                get_message("ref_submit_order_invalid", lang),
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode=None,
            )
            return

        reward_amount_paisa = ss.get_int("default_reward_bdt_paisa", 7000) if ss else None

        # Multi-Order Submission (2 or more order IDs in a single message)
        if len(extracted_ids) > 1:
            batch_results = []
            total_credited_paisa = 0
            gpc_receipt_pending = None

            for idx, oid_item in enumerate(extracted_ids, 1):
                ok, status_tag, order_data = await asyncio.to_thread(
                    os.submit_order_by_id,
                    user_id=uid,
                    raw_order_id=oid_item,
                    reward_amount_paisa=reward_amount_paisa,
                    require_price_info=True,
                )
                norm_id = (order_data.get("order_id_normalized") if order_data else oid_item) or oid_item
                if ok and status_tag == "VERIFIED":
                    paisa = int(order_data.get("reward_amount_minor", 0) or 0)
                    total_credited_paisa += paisa
                    cat = str(order_data.get("item_type") or order_data.get("order_type") or order_data.get("category") or "GPC").upper()
                    batch_results.append(f"{idx}. `{norm_id}`:\n   ✅ Verified (+৳{paisa / 100:.2f} BDT, {cat})")
                elif not ok and ("DUPLICATE_FOUND" in status_tag or "DUPLICATE_TOKEN_FOUND" in status_tag):
                    claimant = "another user"
                    if order_data and isinstance(order_data, dict) and order_data.get("username"):
                        claimant = f"@{str(order_data['username']).lstrip('@')}"
                    batch_results.append(f"{idx}. `{norm_id}`:\n   ⚠️ Duplicate (Claimed by {claimant})")
                elif not ok and "GPC_RECEIPT_REQUIRED" in status_tag:
                    if not gpc_receipt_pending:
                        gpc_receipt_pending = (oid_item, order_data)
                    batch_results.append(f"{idx}. `{norm_id}`:\n   ⚠️ GPC receipt screenshot required")
                elif not ok and "PURCHASE_BEFORE_TODAY_2PM_BST" in status_tag:
                    batch_results.append(f"{idx}. `{norm_id}`:\n   ❌ Not accepted (Purchased before Dec 2, 2026 2:00 PM BST)")
                elif not ok and "ORDER_EXPIRED" in status_tag:
                    batch_results.append(f"{idx}. `{norm_id}`:\n   ❌ Expired (outside 60-day window)")
                elif not ok and "REJECTED" in status_tag:
                    batch_results.append(f"{idx}. `{norm_id}`:\n   ❌ Canceled or refunded on Google Play")
                else:
                    batch_results.append(f"{idx}. `{norm_id}`:\n   ℹ️ {status_tag}")

            repo = getattr(os, "firestore_repo", None) or context.bot_data.get("firestore_repo")
            ls = context.bot_data.get("ledger_service")
            bal = _resolve_bot_canonical_balance(ls, repo, uid, username=getattr(user, "username", None) if user else None)
            avail_bdt = float(bal.get("available_paisa", 0)) / 100.0

            batch_msg = (
                f"📋 **Batch Order Submission Results ({len(extracted_ids)} Orders)**\n\n"
                + "\n\n".join(batch_results)
                + "\n\n━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                + f"💰 **Total Rewarded:** ৳{total_credited_paisa / 100:.2f} BDT\n"
                + f"🏦 **Available Balance:** ৳{avail_bdt:.2f} BDT\n\n"
                + "💡 *Send more Order IDs anytime, or tap Main Menu to exit.*"
            )
            await _safe_reply_text(
                update.effective_message,
                batch_msg,
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )

            if gpc_receipt_pending:
                pend_id, pend_data = gpc_receipt_pending
                context.user_data["gpc_submission"] = {
                    "raw_order_id": pend_id,
                    "normalized_id": pend_data.get("order_id_normalized", pend_id) if pend_data else pend_id,
                    "order_data": pend_data or {},
                    "screenshots": [],
                }
                context.user_data["awaiting_gpc_screenshot"] = True
                context.user_data["awaiting_order_id"] = False
                oid = pend_data.get("order_id_normalized") if pend_data else pend_id
                amt = f"{float(pend_data.get('rounded_amount') or pend_data.get('list_price') or 0.0):.2f}" if pend_data else "0.00"
                curr = (pend_data.get("currency") or "UNKNOWN") if pend_data else "UNKNOWN"
                paisa = pend_data.get("reward_amount_minor", 0) if pend_data else 0
                reward_bdt = f"{paisa / 100.0:.2f}"
                prompt_msg = get_message(
                    "gpc_receipt_prompt",
                    lang,
                    order_id=oid,
                    amount=amt,
                    currency=curr,
                    reward_bdt=reward_bdt,
                )
                reply_markup = get_gpc_screenshot_keyboard(lang, count=0)
                await _safe_reply_text(update.effective_message, prompt_msg, reply_markup=reply_markup, parse_mode="Markdown")
            else:
                context.user_data["awaiting_order_id"] = True
            return

        # Single Order Submission (len(extracted_ids) == 1)
        raw_text = extracted_ids[0]

        # Authoritative submission and verification (run off event loop)
        ok, status_tag, order_data = await asyncio.to_thread(
            os.submit_order_by_id,
            user_id=uid,
            raw_order_id=raw_text,
            reward_amount_paisa=reward_amount_paisa,
            require_price_info=True,
        )

        if not ok:
            if "GPC_RECEIPT_REQUIRED" in status_tag:
                context.user_data["gpc_submission"] = {
                    "raw_order_id": raw_text,
                    "normalized_id": order_data.get("order_id_normalized", raw_text) if order_data else raw_text,
                    "order_data": order_data or {},
                    "screenshots": [],
                }
                context.user_data["awaiting_gpc_screenshot"] = True
                context.user_data["awaiting_order_id"] = False

                oid = order_data.get("order_id_normalized") if order_data else raw_text
                amt = f"{float(order_data.get('rounded_amount') or order_data.get('list_price') or 0.0):.2f}" if order_data else "0.00"
                curr = (order_data.get("currency") or "UNKNOWN") if order_data else "UNKNOWN"
                paisa = order_data.get("reward_amount_minor", 0) if order_data else 0
                reward_bdt = f"{paisa / 100.0:.2f}"

                prompt_msg = get_message(
                    "gpc_receipt_prompt",
                    lang,
                    order_id=oid,
                    amount=amt,
                    currency=curr,
                    reward_bdt=reward_bdt,
                )
                reply_markup = get_gpc_screenshot_keyboard(lang, count=0)
                await _safe_reply_text(update.effective_message, prompt_msg, reply_markup=reply_markup, parse_mode="Markdown")
                return

            if "PURCHASE_BEFORE_TODAY_2PM_BST" in status_tag:
                p_bst = (
                    (order_data.get("purchase_time_bst") or order_data.get("purchase_date"))
                    if (order_data and isinstance(order_data, dict))
                    else "N/A"
                )
                cutoff_msg = get_message("order_before_today_2pm_bst", lang, purchase_time_bst=p_bst)
                context.user_data["awaiting_order_id"] = True
                await _safe_reply_text(
                    update.effective_message,
                    cutoff_msg + "\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.",
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode=None,
                )
                return

            if "ORDER_EXPIRED" in status_tag:
                p_date = order_data.get("purchase_date") if (order_data and isinstance(order_data, dict)) else "N/A"
                e_date = (order_data.get("expiration_date") or order_data.get("expire_at")) if (order_data and isinstance(order_data, dict)) else "N/A"
                expired_msg = get_message("order_expired", lang, purchase_date=p_date, expiration_date=e_date)
                order_code = order_data.get("order_code") if order_data else None
                reply_markup = get_file_dispute_keyboard(order_code, lang) if order_code else get_reference_reply_keyboard(lang)
                context.user_data["awaiting_order_id"] = True
                await _safe_reply_text(update.effective_message, expired_msg + "\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.", reply_markup=reply_markup, parse_mode=None)
                return

            if "DUPLICATE_FOUND" in status_tag or "DUPLICATE_TOKEN_FOUND" in status_tag:
                claimant = "@username"
                if order_data and isinstance(order_data, dict):
                    if order_data.get("username"):
                        claimant = f"@{str(order_data['username']).strip().lstrip('@')}"
                    elif order_data.get("first_name"):
                        claimant = str(order_data["first_name"]).strip()
                    elif order_data.get("user_id") or order_data.get("telegram_id"):
                        ouid = order_data.get("user_id") or order_data.get("telegram_id")
                        try:
                            ou = us.get_user(int(ouid)) if hasattr(us, "get_user") else None
                            if ou and ou.get("username"):
                                claimant = f"@{str(ou['username']).strip().lstrip('@')}"
                            elif ou and ou.get("first_name"):
                                claimant = str(ou["first_name"]).strip()
                            else:
                                claimant = "another user"
                        except Exception:
                            claimant = "another user"
                elif "by " in status_tag:
                    raw_c = status_tag.split("by ")[1].split(".")[0].strip() if "." in status_tag else status_tag.split("by ")[1].strip()
                    if raw_c.startswith("user (ID:") or "ID:" in raw_c:
                        try:
                            num_id = "".join(filter(str.isdigit, raw_c))
                            if num_id:
                                ou = us.get_user(int(num_id)) if hasattr(us, "get_user") else None
                                if ou and ou.get("username"):
                                    claimant = f"@{str(ou['username']).strip().lstrip('@')}"
                                elif ou and ou.get("first_name"):
                                    claimant = str(ou["first_name"]).strip()
                                else:
                                    claimant = "another user"
                            else:
                                claimant = "another user"
                        except Exception:
                            claimant = "another user"
                    else:
                        claimant = raw_c

                msg = get_message("ref_submit_order_duplicate", lang, claimant=claimant)
                context.user_data["awaiting_order_id"] = True
                await _safe_reply_text(update.effective_message, msg + "\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.", reply_markup=get_reference_reply_keyboard(lang), parse_mode=None)
                return

            context.user_data["awaiting_order_id"] = True
            await _safe_reply_text(update.effective_message, f"❌ {status_tag}\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.", reply_markup=get_reference_reply_keyboard(lang), parse_mode=None)
            return

        # Handle successful verification outcomes
        context.user_data["awaiting_order_id"] = True
        if status_tag == "VERIFIED" and order_data:
            oid = order_data.get("order_id_normalized") or raw_text
            repo = getattr(os, "firestore_repo", None) or context.bot_data.get("firestore_repo")
            ls = context.bot_data.get("ledger_service")
            bal = await asyncio.to_thread(
                _resolve_bot_canonical_balance,
                ls,
                repo,
                uid,
                getattr(user, "username", None) if user else None,
            )
            bal = dict(bal) if isinstance(bal, dict) else {}
            success_msg = generate_order_summary(
                order_data,
                order_id=oid,
                status="APPROVED",
                lang=lang,
                is_credit_successful=True,
                user_balance=bal,
                repo=repo,
            )
            await _safe_reply_text(
                update.effective_message,
                success_msg + "\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.",
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode=None,
            )
        elif status_tag == "GPC_PENDING_VERIFICATION" and order_data:
            oid = order_data.get("order_id_normalized") or raw_text
            gpc_msg = generate_order_summary(
                order_data,
                order_id=oid,
                status="PENDING_VERIFICATION",
                lang=lang,
            )
            await _safe_reply_text(
                update.effective_message,
                gpc_msg + "\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.",
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
        elif status_tag == "MANUAL_REVIEW_QUEUED" and order_data:
            oid = order_data.get("order_id_normalized") or raw_text
            reason = order_data.get("review_note") or "Google Play order queued for manual verification."
            pending_msg = generate_order_summary(
                order_data,
                order_id=oid,
                status="PENDING_REVIEW",
                lang=lang,
                rejection_reason=reason,
            )
            await _safe_reply_text(
                update.effective_message,
                pending_msg + "\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.",
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
        elif status_tag == "REJECTED_BY_API":
            reason = order_data.get("review_note") if order_data else "Order reported canceled or refunded on Google Play."
            rej_msg = generate_order_summary(
                order_data or {"order_id_normalized": raw_text},
                order_id=raw_text,
                status="REJECTED",
                lang=lang,
                rejection_reason=reason,
            )
            order_code = order_data.get("order_code") if order_data else None
            reply_markup = get_file_dispute_keyboard(order_code, lang) if order_code else get_reference_reply_keyboard(lang)
            await _safe_reply_text(
                update.effective_message,
                rej_msg + "\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.",
                reply_markup=reply_markup,
                parse_mode="Markdown",
            )
        else:
            summary_msg = generate_order_summary(
                order_data or {"order_id_normalized": raw_text},
                order_id=raw_text,
                status=status_tag,
                lang=lang,
            )
            await _safe_reply_text(
                update.effective_message,
                summary_msg + "\n\n💡 Send another Order ID to continue, or tap Main Menu to exit.",
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
    except Exception as exc:
        logger.error(
            "Unexpected error in ref_handle_order_id_input for user_id=%s: %s",
            user.id if user else "unknown",
            exc,
            exc_info=True,
        )
        context.user_data["awaiting_order_id"] = False
        await _safe_reply_text(
            update.effective_message,
            get_message("error_generic", lang),
            reply_markup=get_reference_reply_keyboard(lang),
            parse_mode=None,
        )


async def ref_handle_screenshot_upload(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles receipt screenshot uploads (photo or document) for active GPC order submissions."""
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg:
        return
    lang = get_user_lang(update, context)

    gpc_sub = context.user_data.get("gpc_submission")
    if not gpc_sub or not context.user_data.get("awaiting_gpc_screenshot"):
        return

    # 1. Extract file information
    file_id = None
    file_unique_id = None
    file_size = 0
    mime_type = "image/jpeg"
    file_name = f"receipt_{len(gpc_sub.get('screenshots', [])) + 1}.jpg"

    if msg.photo:
        best_photo = msg.photo[-1]
        file_id = best_photo.file_id
        file_unique_id = best_photo.file_unique_id
        file_size = best_photo.file_size or 0
        mime_type = "image/jpeg"
    elif msg.document:
        doc = msg.document
        doc_mime = (doc.mime_type or "").lower()
        doc_name = (doc.file_name or "").lower()
        allowed_exts = (".jpg", ".jpeg", ".png", ".webp", ".pdf")
        if not (doc_mime.startswith("image/") or doc_mime == "application/pdf" or any(doc_name.endswith(ext) for ext in allowed_exts)):
            await _safe_reply_text(
                msg,
                get_message("gpc_receipt_invalid_file", lang),
                reply_markup=get_gpc_screenshot_keyboard(lang, count=len(gpc_sub.get("screenshots", []))),
                parse_mode="Markdown",
            )
            return
        file_id = doc.file_id
        file_unique_id = doc.file_unique_id
        file_size = doc.file_size or 0
        mime_type = doc.mime_type or "image/png"
        file_name = doc.file_name or f"receipt_{len(gpc_sub.get('screenshots', [])) + 1}.png"
    else:
        return

    # 2. File size validation (max 20 MB)
    if file_size > 20 * 1024 * 1024:
        await _safe_reply_text(
            msg,
            get_message("gpc_receipt_file_too_large", lang),
            reply_markup=get_gpc_screenshot_keyboard(lang, count=len(gpc_sub.get("screenshots", []))),
            parse_mode="Markdown",
        )
        return

    # 3. Add to session screenshots list
    scr_obj = {
        "id": f"scr_{uuid.uuid4().hex[:8]}",
        "file_id": file_id,
        "file_unique_id": file_unique_id,
        "file_name": file_name,
        "mime_type": mime_type,
        "file_size": file_size,
        "uploaded_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
    }
    gpc_sub.setdefault("screenshots", []).append(scr_obj)
    count = len(gpc_sub["screenshots"])

    # 4. Format preview summary
    lines = []
    for i, s in enumerate(gpc_sub["screenshots"], 1):
        sz_kb = round(s.get("file_size", 0) / 1024.0, 1)
        lines.append(f"{i}. `{s.get('file_name', 'screenshot')}` ({sz_kb} KB) ✅")
    scrs_text = "\n".join(lines)

    reply_text = get_message(
        "gpc_receipt_added",
        lang,
        count=count,
        screenshots_list=scrs_text,
    )
    reply_markup = get_gpc_screenshot_keyboard(lang, count=count)
    await _safe_reply_text(msg, reply_text, reply_markup=reply_markup, parse_mode="Markdown")


async def gpc_screenshot_action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles inline button actions for GPC receipt screenshot management."""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()
    user = update.effective_user
    if not user:
        return
    lang = get_user_lang(update, context)
    data = query.data

    gpc_sub = context.user_data.get("gpc_submission")
    if not gpc_sub:
        await query.edit_message_text(
            "⚠️ No active GPC order submission found. Please select 'Submit Order ID' from the menu.",
            reply_markup=None,
        )
        return

    screenshots = gpc_sub.get("screenshots", [])

    if data == "gpc_scr:add":
        await query.message.reply_text(
            "📷 Please send your next Google Play receipt email screenshot (photo or image).",
            reply_markup=get_gpc_screenshot_keyboard(lang, count=len(screenshots)),
            parse_mode="Markdown",
        )
        return

    if data == "gpc_scr:remove_last":
        if screenshots:
            removed = screenshots.pop()
            count = len(screenshots)
            rem_text = get_message("gpc_receipt_removed", lang, count=count)
            lines = []
            for i, s in enumerate(screenshots, 1):
                sz_kb = round(s.get("file_size", 0) / 1024.0, 1)
                lines.append(f"{i}. `{s.get('file_name', 'screenshot')}` ({sz_kb} KB) ✅")
            scrs_text = "\n".join(lines) if lines else "None"
            updated_text = f"{rem_text}\n\n{scrs_text}"
            await query.edit_message_text(
                updated_text,
                reply_markup=get_gpc_screenshot_keyboard(lang, count=count),
                parse_mode="Markdown",
            )
        else:
            await query.message.reply_text(
                get_message("gpc_receipt_missing_error", lang),
                reply_markup=get_gpc_screenshot_keyboard(lang, count=0),
                parse_mode="Markdown",
            )
        return

    if data == "gpc_scr:review":
        count = len(screenshots)
        if not screenshots:
            await query.message.reply_text(
                get_message("gpc_receipt_missing_error", lang),
                reply_markup=get_gpc_screenshot_keyboard(lang, count=0),
                parse_mode="Markdown",
            )
            return
        lines = []
        for i, s in enumerate(screenshots, 1):
            sz_kb = round(s.get("file_size", 0) / 1024.0, 1)
            up_time = s.get("uploaded_at", "N/A")
            lines.append(f"{i}. `{s.get('file_name', 'screenshot')}` ({sz_kb} KB) — {up_time}")
        scrs_text = "\n".join(lines)
        rev_text = get_message("gpc_receipt_review", lang, count=count, screenshots_list=scrs_text)
        await query.message.reply_text(
            rev_text,
            reply_markup=get_gpc_screenshot_keyboard(lang, count=count),
            parse_mode="Markdown",
        )
        return

    if data == "gpc_scr:cancel":
        context.user_data.pop("gpc_submission", None)
        context.user_data["awaiting_gpc_screenshot"] = False
        await query.edit_message_text("❌ GPC order submission cancelled.", reply_markup=None)
        await query.message.reply_text(
            get_message("menu_header", lang),
            reply_markup=get_reference_reply_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if data == "gpc_scr:submit":
        if not screenshots or len(screenshots) == 0:
            await query.message.reply_text(
                get_message("gpc_receipt_missing_error", lang),
                reply_markup=get_gpc_screenshot_keyboard(lang, count=0),
                parse_mode="Markdown",
            )
            return

        us: UserService = context.bot_data["user_service"]
        os: OrderService = context.bot_data["order_service"]
        profile = us.get_or_create_user(user.id, user.username, user.first_name)
        uid = profile.get("id") or profile.get("telegram_id") or user.id

        raw_id = gpc_sub.get("raw_order_id")
        ok, status_tag, order_data = os.submit_order_by_id(
            user_id=uid,
            raw_order_id=raw_id,
            require_price_info=True,
            receipt_screenshots=screenshots,
        )

        context.user_data.pop("gpc_submission", None)
        context.user_data["awaiting_gpc_screenshot"] = False

        if ok and status_tag == "GPC_PENDING_VERIFICATION" and order_data:
            oid = order_data.get("order_id_normalized") or raw_id
            curr = order_data.get("currency") or "UNKNOWN"
            rounded_amt = order_data.get("rounded_amount") or 0.0
            reward_minor = order_data.get("reward_amount_minor") or 0
            reward_bdt = f"{reward_minor / 100:.2f}"
            gpc_msg = generate_order_summary(
                order_data,
                order_id=oid,
                category="GPC",
                currency=curr,
                amount=rounded_amt,
                reward_bdt=reward_bdt,
                status="PENDING_VERIFICATION",
                lang=lang,
            )
            scr_info = f"\n\n📸 **Receipt Screenshots Uploaded**: `{len(screenshots)}`"
            await query.edit_message_text(f"{gpc_msg}{scr_info}", reply_markup=None, parse_mode="Markdown")
            await query.message.reply_text(
                get_message("menu_header", lang),
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
        else:
            if "PURCHASE_BEFORE_TODAY_2PM_BST" in status_tag:
                p_bst = (
                    (order_data.get("purchase_time_bst") or order_data.get("purchase_date"))
                    if (order_data and isinstance(order_data, dict))
                    else "N/A"
                )
                fail_msg = get_message("order_before_today_2pm_bst", lang, purchase_time_bst=p_bst)
            elif "ORDER_EXPIRED" in status_tag:
                p_date = order_data.get("purchase_date") if (order_data and isinstance(order_data, dict)) else "N/A"
                e_date = (order_data.get("expiration_date") or order_data.get("expire_at")) if (order_data and isinstance(order_data, dict)) else "N/A"
                fail_msg = get_message("order_expired", lang, purchase_date=p_date, expiration_date=e_date)
            else:
                fail_msg = f"❌ Submission failed: {status_tag}"
            await query.edit_message_text(fail_msg, reply_markup=None)
            await query.message.reply_text(
                get_message("menu_header", lang),
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )


async def admin_order_action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles admin callbacks for reviewing pending orders and viewing receipt screenshots."""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()
    user = update.effective_user
    if not user:
        return
    lang = get_user_lang(update, context)
    cfg = context.bot_data.get("config")
    is_admin = bool(cfg and callable(getattr(cfg, "is_admin", None)) and cfg.is_admin(user.id))
    if not is_admin:
        from config import parse_admin_ids
        env_admin_ids = parse_admin_ids(os.getenv("TELEGRAM_ADMIN_IDS", ""))
        is_admin = int(user.id) in env_admin_ids

    if not is_admin:
        await query.message.reply_text("⛔ Access Denied: Administrator authorization required.")
        return

    os_: OrderService = context.bot_data["order_service"]
    data = query.data

    if data.startswith("admin_ord_view_scr:"):
        order_code = data.split("admin_ord_view_scr:")[1].strip()
        ok, msg_res, screenshots = os_.get_order_screenshots(order_code, is_admin=True)
        if not ok or not screenshots:
            await query.message.reply_text(f"ℹ️ No receipt screenshots found for order `{order_code}`.")
            return

        await query.message.reply_text(f"📸 **Receipt Screenshots for Order `{order_code}` ({len(screenshots)})**:")
        for idx, scr in enumerate(screenshots, 1):
            cap = f"Screenshot #{idx}: {scr.get('file_name', 'receipt.jpg')} ({round(scr.get('file_size', 0)/1024.0, 1)} KB)"
            fid = scr.get("file_id")
            if fid and context.bot:
                try:
                    await context.bot.send_photo(chat_id=user.id, photo=fid, caption=cap)
                except Exception as exc:
                    logger.warning("Could not send photo file_id %s: %s", fid, exc)
                    await query.message.reply_text(f"• {cap}")
            else:
                await query.message.reply_text(f"• {cap}")
        return

    if data.startswith("admin_ord_approve:"):
        order_code = data.split("admin_ord_approve:")[1].strip()
        ok, msg_res = os_.admin_review_order(order_code=order_code, action="APPROVE", reviewer_id=user.id)
        if ok:
            await query.edit_message_text(f"✅ Order `{order_code}` was approved successfully! Funds moved to Available Balance.")
        else:
            await query.edit_message_text(f"❌ Failed to approve order `{order_code}`: {msg_res}")
        return

    if data.startswith("admin_ord_reject:"):
        order_code = data.split("admin_ord_reject:")[1].strip()
        ok, msg_res = os_.admin_review_order(order_code=order_code, action="REJECT", reviewer_id=user.id, review_note="Receipt verification failed")
        if ok:
            await query.edit_message_text(f"❌ Order `{order_code}` was rejected. Funds deducted from Pending Balance.")
        else:
            await query.edit_message_text(f"❌ Failed to reject order `{order_code}`: {msg_res}")
        return


async def ref_dispute_button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles click on '⚖️ File Dispute' button for a rejected or expired order."""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()

    user = update.effective_user
    if not user:
        return

    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    os: OrderService = context.bot_data["order_service"]
    sup: SupportService = context.bot_data["support_service"]

    if await _reject_if_suspended(update, context, lang, reply_markup=get_reference_reply_keyboard(lang)):
        return

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    order_code = query.data.split("dispute:order:")[1].strip()

    order = os.search_order(order_code)
    if not order or order.get("user_id") != profile["id"]:
        if query.message:
            await query.message.reply_text(
                get_message("dispute_not_found", lang),
                reply_markup=get_reference_reply_keyboard(lang),
            )
        return

    # Check for duplicate dispute (Requirement 4: Prevent duplicate disputes for the same order)
    existing = sup.get_dispute_by_order(order_code) or sup.get_dispute_by_order(order.get("id"))
    if existing and existing.get("status") == "OPEN":
        dup_msg = get_message(
            "dispute_already_exists",
            lang,
            order_code=order_code,
            dispute_code=existing.get("dispute_code", "PENDING"),
        )
        if query.message:
            await query.message.reply_text(
                dup_msg,
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
        return

    context.user_data["awaiting_dispute_reason"] = order_code
    context.user_data["awaiting_order_id"] = False
    context.user_data["awaiting_search_order_id"] = False

    oid = order.get("order_id_normalized") or order.get("order_code")
    prompt = get_message("dispute_prompt_reason", lang, order_code=order_code, order_id=oid)
    if query.message:
        await query.message.reply_text(
            prompt,
            reply_markup=get_reference_reply_keyboard(lang),
            parse_mode="Markdown",
        )


async def ref_handle_dispute_reason_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Processes user-submitted explanation for an order dispute."""
    user = update.effective_user
    if not user or not update.effective_message:
        return

    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    os: OrderService = context.bot_data["order_service"]
    sup: SupportService = context.bot_data["support_service"]
    firestore_repo = context.bot_data.get("firestore_repo")

    order_code = context.user_data.pop("awaiting_dispute_reason", None)
    if not order_code:
        return

    reason_text = (update.effective_message.text or "").strip()
    if reason_text == "/cancel" or any(reason_text.startswith(e) for e in ("🧾", "💰", "📄", "🔎", "👤", "💳", "💸", "✏️", "ℹ️", "📞")):
        await update.effective_message.reply_text(
            get_message("action_cancelled", lang),
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    order = os.search_order(order_code)
    if not order or order.get("user_id") != profile["id"]:
        await update.effective_message.reply_text(
            get_message("dispute_not_found", lang),
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    # Check for duplicate dispute again
    existing = sup.get_dispute_by_order(order_code) or sup.get_dispute_by_order(order.get("id"))
    if existing and existing.get("status") == "OPEN":
        dup_msg = get_message(
            "dispute_already_exists",
            lang,
            order_code=order_code,
            dispute_code=existing.get("dispute_code", "PENDING"),
        )
        await update.effective_message.reply_text(
            dup_msg,
            reply_markup=get_reference_reply_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    ok, msg_tag, dispute = sup.create_dispute(
        order_id=order["id"],
        user_id=profile["id"],
        reason=reason_text,
        order_code=order.get("order_code") or order_code,
        order_id_normalized=order.get("order_id_normalized"),
        telegram_id=user.id,
        username=user.username,
    )

    if not ok or not dispute:
        await update.effective_message.reply_text(
            get_message("error_generic", lang),
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    # Persist dispute reference on the order document in Firestore (Requirement 6)
    if firestore_repo:
        try:
            firestore_repo.update_order(
                order_code,
                has_dispute=True,
                dispute_code=dispute["dispute_code"],
                dispute_status="OPEN",
            )
            firestore_repo.log_audit_event(
                action="DISPUTE_FILED",
                actor_id=user.id,
                target_type="ORDER",
                target_id=order_code,
                details={"dispute_code": dispute["dispute_code"], "reason": reason_text[:200]},
            )
        except Exception as exc:
            logger.warning("Firestore update_order dispute link error: %s", exc)

    success_msg = get_message(
        "dispute_submitted_success",
        lang,
        dispute_code=dispute["dispute_code"],
        order_code=order_code,
    )
    await update.effective_message.reply_text(
        success_msg,
        reply_markup=get_reference_reply_keyboard(lang),
        parse_mode="Markdown",
    )


async def ref_handle_withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    2. Withdraw Balance entrypoint (Direct Withdrawal Selection):
    Screen 1: Status & Eligibility Check
    Screen 2: Payment Method Selection
    """
    user = update.effective_user
    if not user or not update.effective_message:
        return

    lang = get_user_lang(update, context)
    ss: Optional[SettingsService] = context.bot_data.get("settings_service") if context and context.bot_data else None
    if ss:
        if ss.is_maintenance_mode():
            await update.effective_message.reply_text(
                get_message("maintenance_notice", lang),
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
            return
        if not ss.is_withdrawals_enabled():
            await update.effective_message.reply_text(
                get_message("withdrawals_paused", lang),
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
            return

    us: UserService = context.bot_data["user_service"]
    ps: PayoutService = context.bot_data["payout_service"]
    ls: LedgerService = context.bot_data["ledger_service"]
    if await _reject_if_suspended(update, context, lang, reply_markup=get_reference_reply_keyboard(lang)):
        return

    _t0 = time.perf_counter()
    try:
        profile = await asyncio.to_thread(us.get_or_create_user, user.id, user.username, user.first_name)
        uid = profile.get("id") or profile.get("telegram_id") or user.id

        # A. Check if user already has an active request in the queue
        active = await asyncio.to_thread(ps.get_user_active_payout, uid)
        if active:
            active_id = active.get("payout_code") or active.get("id")
            pos = await asyncio.to_thread(ps.get_queue_position, active_id)
            msg = get_message("ref_withdraw_in_queue", lang, position=pos)
            await update.effective_message.reply_text(msg, reply_markup=get_reference_reply_keyboard(lang))
            _log_handler_perf("ref_handle_withdraw", _t0)
            return

        # B. Non-blocking background refund sync (600s cooldown) so Withdraw Balance returns immediately (<200ms)
        os_svc_w = context.bot_data.get("order_service")
        if os_svc_w is not None and hasattr(os_svc_w, "check_user_orders_for_refunds"):
            try:
                asyncio.create_task(
                    asyncio.to_thread(os_svc_w.check_user_orders_for_refunds, uid, max_orders=10, min_interval_seconds=600.0)
                )
            except Exception:
                pass

        if hasattr(ls, "get_authoritative_user_balance"):
            bal = await asyncio.to_thread(
                ls.get_authoritative_user_balance,
                uid,
                username=getattr(user, "username", None) if user else None,
                user_record=profile,
            )
        else:
            bal = await asyncio.to_thread(ls.get_user_balance, uid)
        avail_paisa = bal.get("available_paisa", 0)
        ss: Optional[SettingsService] = context.bot_data.get("settings_service")
        min_payout_paisa = ss.get_int("min_payout_bdt_paisa", 5000) if ss else 5000
        u_min = profile.get("user_min_payout_paisa")
        if u_min is None and profile.get("user_min_withdrawal_bdt"):
            try:
                u_min = int(round(float(profile["user_min_withdrawal_bdt"]) * 100))
            except (ValueError, TypeError):
                pass
        if u_min is not None and int(u_min) > 0:
            min_payout_paisa = int(u_min)
        min_payout_bdt = min_payout_paisa / 100.0
        avail_bdt = avail_paisa / 100.0

        if avail_paisa <= 0:
            msg = get_message("ref_withdraw_no_balance", lang)
            await update.effective_message.reply_text(msg, reply_markup=get_reference_reply_keyboard(lang))
            return

        # Screen 1: If balance < minimum, display status and stop
        if avail_paisa < min_payout_paisa:
            needed_bdt = (min_payout_paisa - avail_paisa) / 100.0
            msg = get_message(
                "ref_withdraw_min_error",
                lang,
                min_payout_bdt=f"{min_payout_bdt:.2f}",
                available_bdt=f"{avail_bdt:.2f}",
                needed_bdt=f"{needed_bdt:.2f}",
            )
            await update.effective_message.reply_text(
                msg,
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
            return

        # Screen 2: Check saved active payment methods synchronized with system configuration
        methods = await asyncio.to_thread(us.get_user_payment_methods, user.id)
        bank_acct = us.get_user_bank_account(user.id)
        pm_svc = context.bot_data.get("payment_method_service")
        if pm_svc is None:
            repo = context.bot_data.get("firestore_repo")
            if repo is not None:
                try:
                    from app.services.payment_method_service import PaymentMethodService
                    pm_svc = PaymentMethodService(firestore_repo=repo)
                    context.bot_data["payment_method_service"] = pm_svc
                except Exception:
                    pass

        active_rails = {
            "bkash": pm_svc.is_rail_active("bkash") if pm_svc else True,
            "nagad": pm_svc.is_rail_active("nagad") if pm_svc else True,
            "rocket": pm_svc.is_rail_active("rocket") if pm_svc else True,
            "upay": pm_svc.is_rail_active("upay") if pm_svc else True,
            "cellfin": pm_svc.is_rail_active("cellfin") if pm_svc else True,
            "bank": pm_svc.is_rail_active("bank") if pm_svc else True,
            "binance": pm_svc.is_rail_active("binance") if pm_svc else True,
        }

        raw_saved = {
            "bkash": bool(methods.get("bkash")),
            "nagad": bool(methods.get("nagad")),
            "rocket": bool(methods.get("rocket")),
            "upay": bool(methods.get("upay")),
            "cellfin": bool(methods.get("cellfin_mobile_number") or methods.get("cellfin")),
            "bank": bool(bank_acct or methods.get("bank") or methods.get("bank_account_number")),
            "binance": bool(methods.get("binance_uid")),
        }

        saved_methods = {k: v and active_rails.get(k, True) for k, v in raw_saved.items()}

        if not any(raw_saved.values()):
            no_methods_text = get_message("ref_withdraw_no_saved_methods", lang)
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("💳 Payment Method" if lang == "en" else "💳 পেমেন্ট মাধ্যম", callback_data="pay_method:menu")]
            ])
            await update.effective_message.reply_text(
                no_methods_text,
                reply_markup=kb,
                parse_mode="Markdown",
            )
            return

        if not any(saved_methods.values()):
            no_active_text = (
                "⚠️ Your saved payment method(s) are currently disabled for maintenance by administration.\n\n"
                "Please configure an alternative payment method or try again later."
            ) if lang == "en" else (
                "⚠️ আপনার সংরক্ষিত পেমেন্ট মাধ্যমটি বর্তমানে রক্ষণাবেক্ষণের কারণে নিষ্ক্রিয় রয়েছে।\n\n"
                "অনুগ্রহ করে অন্য একটি পেমেন্ট মাধ্যম যোগ করুন বা পরবর্তীতে চেষ্টা করুন।"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("💳 Payment Method" if lang == "en" else "💳 পেমেন্ট মাধ্যম", callback_data="pay_method:menu")]
            ])
            await update.effective_message.reply_text(
                no_active_text,
                reply_markup=kb,
                parse_mode="Markdown",
            )
            return

        # Compute authoritative minimum threshold across user's active saved rails
        active_min_paisa = min_payout_paisa
        if pm_svc:
            rail_mins = [
                max(min_payout_paisa, int(pm_svc.get_rail_config(k).get("min_amount_paisa") or 0))
                for k, is_active in saved_methods.items() if is_active
            ]
            if rail_mins:
                active_min_paisa = min(rail_mins)
        min_payout_bdt = active_min_paisa / 100.0

        # Clear any stale withdrawal state
        context.user_data["awaiting_withdraw_amount"] = False
        context.user_data.pop("withdraw_method", None)
        context.user_data.pop("withdraw_wallet", None)
        context.user_data.pop("withdraw_amount_paisa", None)

        text = get_message(
            "ref_withdraw_select_method",
            lang,
            available_bdt=f"{avail_bdt:.2f}",
            min_payout_bdt=f"{min_payout_bdt:.2f}",
        )
        reply_markup = get_withdraw_methods_selection_keyboard(saved_methods, lang=lang, active_rails=active_rails)
        await update.effective_message.reply_text(
            text,
            reply_markup=reply_markup,
            parse_mode="Markdown",
        )
    except Exception as exc:
        logger.error("Error in ref_handle_withdraw for user %s: %s", user.id, exc, exc_info=True)
        await update.effective_message.reply_text(
            get_message("error_generic", lang),
            reply_markup=get_reference_reply_keyboard(lang),
            parse_mode="Markdown",
        )


async def ref_withdraw_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles callbacks for direct withdrawal selection, amount cancellation, and confirmation."""
    _t0 = time.perf_counter()
    query = update.callback_query
    if not query or not query.data:
        return
    try:
        await query.answer()
    except Exception:
        pass

    data = query.data
    user = update.effective_user
    if not user:
        return

    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    ps: PayoutService = context.bot_data["payout_service"]
    ls: LedgerService = context.bot_data["ledger_service"]
    ss: Optional[SettingsService] = context.bot_data.get("settings_service")
    min_payout_paisa = ss.get_int("min_payout_bdt_paisa", 5000) if ss else 5000
    min_payout_bdt = min_payout_paisa / 100.0

    profile = await asyncio.to_thread(us.get_or_create_user, user.id, user.username, user.first_name)
    uid = profile.get("id") or profile.get("telegram_id") or user.id

    u_min = profile.get("user_min_payout_paisa")
    if u_min is None and profile.get("user_min_withdrawal_bdt"):
        try:
            u_min = int(round(float(profile["user_min_withdrawal_bdt"]) * 100))
        except (ValueError, TypeError):
            pass
    if u_min is not None and int(u_min) > 0:
        min_payout_paisa = int(u_min)
        min_payout_bdt = min_payout_paisa / 100.0

    if data == "withdraw_cancel":
        context.user_data["awaiting_withdraw_amount"] = False
        context.user_data.pop("withdraw_method", None)
        context.user_data.pop("withdraw_wallet", None)
        context.user_data.pop("withdraw_amount_paisa", None)
        try:
            await query.answer()
        except Exception:
            pass
        await query.edit_message_text(get_message("ref_withdraw_cancelled", lang))
        return

    if data.startswith("withdraw_select:"):
        selected_key = data.split(":")[-1]  # bkash, nagad, bank, binance
        methods = await asyncio.to_thread(us.get_user_payment_methods, user.id)
        bank_acct = us.get_user_bank_account(user.id)

        method_name = ""
        wallet = ""
        if selected_key == "bkash" and methods.get("bkash"):
            method_name = "bKash"
            wallet = methods["bkash"]
        elif selected_key == "nagad" and methods.get("nagad"):
            method_name = "Nagad"
            wallet = methods["nagad"]
        elif selected_key == "rocket" and methods.get("rocket"):
            method_name = "Rocket"
            wallet = methods["rocket"]
        elif selected_key == "upay" and methods.get("upay"):
            method_name = "Upay"
            wallet = methods["upay"]
        elif selected_key == "cellfin" and (methods.get("cellfin_mobile_number") or methods.get("cellfin")):
            method_name = "CellFin (IBBL)"
            mob = methods.get("cellfin_mobile_number") or methods.get("cellfin")
            c_name = methods.get("cellfin_account_name")
            wallet = f"{mob} ({c_name})" if c_name else mob
        elif selected_key == "bank" and (bank_acct or methods.get("bank") or methods.get("bank_account_number")):
            method_name = "Bank"
            if bank_acct and (bank_acct.get("bank_account_number") or bank_acct.get("account_number")):
                bname = bank_acct.get("bank_name") or "Bank"
                acct = bank_acct.get("bank_account_number") or bank_acct.get("account_number")
                holder = bank_acct.get("bank_account_holder") or bank_acct.get("holder_name") or "N/A"
                wallet = f"{bname} - {acct} ({holder})"
            else:
                wallet = methods.get("bank", "")
        elif selected_key == "binance" and methods.get("binance_uid"):
            method_name = "Binance"
            wallet = f"UID: {methods['binance_uid']}"

        if not method_name or not wallet:
            try:
                await query.answer("This payment method is not configured.", show_alert=True)
            except Exception:
                pass
            return

        pm_svc = context.bot_data.get("payment_method_service")
        if pm_svc is None:
            repo = context.bot_data.get("firestore_repo")
            if repo is not None:
                try:
                    from app.services.payment_method_service import PaymentMethodService
                    pm_svc = PaymentMethodService(firestore_repo=repo)
                    context.bot_data["payment_method_service"] = pm_svc
                except Exception:
                    pass

        if pm_svc and not pm_svc.is_rail_active(selected_key):
            try:
                await query.answer("⚠️ This payout rail is currently disabled by administration.", show_alert=True)
            except Exception:
                pass
            return

        rail_cfg = pm_svc.get_rail_config(selected_key) if pm_svc else {}
        rail_min_paisa = max(min_payout_paisa, int(rail_cfg.get("min_amount_paisa") or 0))
        rail_max_paisa = int(rail_cfg.get("max_amount_paisa") or 0)
        fee_pct = float(rail_cfg.get("fee_pct") or 0.0)

        # Check daily withdrawal count limit upfront (Global + User-wise override)
        eff_daily_limit = ps.get_effective_daily_method_limit(uid, method_name)
        if eff_daily_limit > 0:
            today_count = ps.count_user_payouts_today(uid, method_name)
            if today_count >= eff_daily_limit:
                try:
                    await query.answer()
                except Exception:
                    pass
                msg = (
                    f"⚠️ Daily withdrawal limit reached for {method_name}.\n"
                    f"You can submit up to {eff_daily_limit} withdrawal(s) per day. You can try again tomorrow or use another available payment method."
                )
                await query.edit_message_text(msg)
                return

        # Non-blocking background refund sync (600s cooldown) so withdraw callback never stalls
        os_svc_w = context.bot_data.get("order_service")
        if os_svc_w is not None and hasattr(os_svc_w, "check_user_orders_for_refunds"):
            try:
                asyncio.create_task(
                    asyncio.to_thread(os_svc_w.check_user_orders_for_refunds, uid, max_orders=10, min_interval_seconds=600.0)
                )
            except Exception:
                pass

        if hasattr(ls, "get_authoritative_user_balance"):
            bal = await asyncio.to_thread(
                ls.get_authoritative_user_balance,
                uid,
                username=getattr(user, "username", None) if user else None,
                user_record=profile,
            )
        else:
            bal = await asyncio.to_thread(ls.get_user_balance, uid)
        avail_paisa = bal.get("available_paisa", 0)
        avail_bdt = avail_paisa / 100.0

        if avail_paisa < rail_min_paisa:
            try:
                await query.answer()
            except Exception:
                pass
            min_bdt = rail_min_paisa / 100.0
            msg = (
                f"⚠️ Minimum withdrawal amount for {method_name} is ৳{min_bdt:.2f}.\n"
                f"Your available balance: ৳{avail_bdt:.2f}."
            )
            await query.edit_message_text(msg)
            return

        if rail_max_paisa > 0 and avail_paisa > rail_max_paisa:
            try:
                await query.answer()
            except Exception:
                pass
            max_bdt = rail_max_paisa / 100.0
            msg = (
                f"⚠️ Maximum withdrawal limit for {method_name} is ৳{max_bdt:.2f}."
            ) if lang == "en" else (
                f"⚠️ {method_name} এর জন্য সর্বোচ্চ উত্তোলন সীমা ৳{max_bdt:.2f}।"
            )
            await query.edit_message_text(msg)
            return

        # Integer paisa fee calculation
        fee_paisa = 0
        if fee_pct > 0:
            fee_paisa = int((Decimal(avail_paisa) * Decimal(str(fee_pct)) / Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        net_paisa = avail_paisa - fee_paisa

        context.user_data["withdraw_method"] = method_name
        context.user_data["withdraw_wallet"] = wallet
        context.user_data["withdraw_amount_paisa"] = int(avail_paisa)
        context.user_data["withdraw_fee_paisa"] = int(fee_paisa)
        context.user_data["withdraw_net_paisa"] = int(net_paisa)
        context.user_data["withdraw_min_paisa"] = int(rail_min_paisa)
        context.user_data["awaiting_withdraw_amount"] = False
        _wd_repo = context.bot_data.get("firestore_repo") if context and context.bot_data else None
        if _wd_repo is not None and getattr(_wd_repo, "client", None) is not None:
            try:
                _wd_repo.client.collection("withdraw_drafts").document(str(uid)).set({
                    "user_id": int(uid),
                    "withdraw_method": str(method_name),
                    "withdraw_wallet": str(wallet),
                    "withdraw_amount_paisa": int(avail_paisa),
                    "withdraw_min_paisa": int(rail_min_paisa),
                    "active": True,
                })
            except Exception:
                pass

        # Display user's own destination details unmasked so user can verify before confirming
        display_wallet = (wallet or "").strip()
        is_binance = str(method_name).strip().lower() in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in str(method_name).strip().lower()
        effective_min_bdt = rail_min_paisa / 100.0
        if is_binance:
            b_rate_dec, b_rate_disp = _get_live_binance_rate(context)
            usdt_val = (Decimal(str(f"{avail_bdt:.2f}")) / b_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            confirm_text = get_message(
                "ref_withdraw_confirm_summary_binance",
                lang,
                amount_bdt=f"{avail_bdt:.2f}",
                amount_usdt=f"{usdt_val:.2f}",
                binance_rate=b_rate_disp,
                method=method_name,
                masked_wallet=display_wallet,
                available_bdt=f"{avail_bdt:.2f}",
                min_payout_bdt=f"{effective_min_bdt:.2f}",
            )
        else:
            confirm_text = get_message(
                "ref_withdraw_confirm_summary",
                lang,
                amount_bdt=f"{avail_bdt:.2f}",
                method=method_name,
                masked_wallet=display_wallet,
                available_bdt=f"{avail_bdt:.2f}",
                min_payout_bdt=f"{effective_min_bdt:.2f}",
            )
        reply_markup = get_withdraw_confirmation_keyboard(lang=lang)
        try:
            await query.answer()
        except Exception:
            pass
        await query.edit_message_text(confirm_text, reply_markup=reply_markup, parse_mode="Markdown")
        return

    if data == "withdraw_confirm":
        async def _safe_edit_withdraw_msg(text_val: str, use_md: bool = False) -> None:
            try:
                if use_md:
                    await query.edit_message_text(text_val, parse_mode="Markdown")
                else:
                    await query.edit_message_text(text_val)
            except Exception as edit_exc:
                err_l = str(edit_exc).lower()
                if "message is not modified" in err_l:
                    return
                if use_md:
                    try:
                        await query.edit_message_text(text_val)
                        return
                    except Exception:
                        pass
                try:
                    if update.effective_message:
                        await update.effective_message.reply_text(text_val)
                except Exception:
                    pass

        if context.user_data.get("withdraw_in_flight"):
            try:
                await query.answer("Withdrawal is currently being processed. Please wait...", show_alert=False)
            except Exception:
                pass
            return

        # Answer callback immediately so Telegram never shows a stuck spinner or retries the webhook
        try:
            await query.answer("Processing withdrawal...", show_alert=False)
        except Exception:
            pass

        context.user_data["withdraw_in_flight"] = True
        _wd_repo = context.bot_data.get("firestore_repo") if context and context.bot_data else None
        try:
            amt_paisa = context.user_data.get("withdraw_amount_paisa")
            method = context.user_data.get("withdraw_method")
            wallet = context.user_data.get("withdraw_wallet")
            eff_min_paisa = context.user_data.get("withdraw_min_paisa", min_payout_paisa)

            # Recover draft from SQLite if container restarted between confirmation display & tap
            if (not amt_paisa or not method or not wallet) and _wd_repo is not None:
                try:
                    draft_doc = None
                    if hasattr(_wd_repo, "_read_fresh_doc"):
                        draft_doc = await asyncio.to_thread(_wd_repo._read_fresh_doc, "withdraw_drafts", str(uid))
                    if not isinstance(draft_doc, dict) and getattr(_wd_repo, "client", None) is not None:
                        snap = _wd_repo.client.collection("withdraw_drafts").document(str(uid)).get()
                        if getattr(snap, "exists", False):
                            draft_doc = snap.to_dict()
                    if isinstance(draft_doc, dict) and draft_doc.get("active", True):
                        amt_paisa = amt_paisa or draft_doc.get("withdraw_amount_paisa")
                        method = method or draft_doc.get("withdraw_method")
                        wallet = wallet or draft_doc.get("withdraw_wallet")
                        if draft_doc.get("withdraw_min_paisa"):
                            eff_min_paisa = draft_doc.get("withdraw_min_paisa")
                except Exception as draft_exc:
                    logger.warning("withdraw_confirm draft recovery note for uid=%s: %s", uid, draft_exc)

            if not amt_paisa or not method or not wallet:
                # Check if an active payout was already created (e.g. duplicate tap after confirmation)
                active_dup = await asyncio.to_thread(ps.get_user_active_payout, uid)
                if active_dup:
                    active_id = active_dup.get("payout_code") or active_dup.get("id")
                    pos = await asyncio.to_thread(ps.get_queue_position, active_id)
                    await _safe_edit_withdraw_msg(get_message("ref_withdraw_in_queue", lang, position=pos))
                    return
                await _safe_edit_withdraw_msg(
                    "⚠️ Your withdrawal confirmation session has expired. Please tap Withdraw Balance to start again."
                )
                return

            try:
                amt_paisa = int(round(float(amt_paisa)))
            except (TypeError, ValueError):
                await _safe_edit_withdraw_msg("⚠️ Invalid withdrawal amount. Please tap Withdraw Balance to try again.")
                return
            try:
                eff_min_paisa = int(round(float(eff_min_paisa)))
            except (TypeError, ValueError):
                eff_min_paisa = int(min_payout_paisa)

            # Immediately remove inline keyboard to prevent double-taps
            try:
                await query.edit_message_reply_markup(reply_markup=None)
            except Exception:
                pass

            # Check if already has active payout
            active = await asyncio.to_thread(ps.get_user_active_payout, uid)
            if active:
                active_id = active.get("payout_code") or active.get("id")
                pos = await asyncio.to_thread(ps.get_queue_position, active_id)
                context.user_data["awaiting_withdraw_amount"] = False
                context.user_data.pop("withdraw_method", None)
                context.user_data.pop("withdraw_wallet", None)
                context.user_data.pop("withdraw_amount_paisa", None)
                await _safe_edit_withdraw_msg(get_message("ref_withdraw_in_queue", lang, position=pos))
                return

            if hasattr(ls, "get_authoritative_user_balance"):
                bal = await asyncio.to_thread(
                    ls.get_authoritative_user_balance,
                    uid,
                    getattr(user, "username", None),
                    profile,
                )
            else:
                bal = await asyncio.to_thread(ls.get_user_balance, uid)
            avail_paisa = int(bal.get("available_paisa", 0) or 0)
            if amt_paisa > avail_paisa:
                await _safe_edit_withdraw_msg(
                    get_message("ref_withdraw_amount_above_balance", lang, available_bdt=f"{avail_paisa / 100.0:.2f}")
                )
                return

            idem_key = f"cbq_{query.id}" if getattr(query, "id", None) else f"wd_{uid}_{amt_paisa}"
            ok, resp_tag, payout = await asyncio.to_thread(
                ps.request_payout,
                user_id=uid,
                amount_paisa=amt_paisa,
                payment_method=str(method),
                recipient_wallet=str(wallet),
                min_payout_paisa=eff_min_paisa,
                idempotency_key=idem_key,
                skip_live_refund_check=True,
            )

            context.user_data["awaiting_withdraw_amount"] = False
            context.user_data.pop("withdraw_method", None)
            context.user_data.pop("withdraw_wallet", None)
            context.user_data.pop("withdraw_amount_paisa", None)
            if _wd_repo is not None and getattr(_wd_repo, "client", None) is not None:
                try:
                    _wd_repo.client.collection("withdraw_drafts").document(str(uid)).set({"active": False}, merge=True)
                except Exception:
                    pass

            if not ok:
                if "ACTIVE_PAYOUT_EXISTS" in str(resp_tag):
                    active = await asyncio.to_thread(ps.get_user_active_payout, uid)
                    if active:
                        active_id = active.get("payout_code") or active.get("id")
                        pos = await asyncio.to_thread(ps.get_queue_position, active_id)
                        await _safe_edit_withdraw_msg(get_message("ref_withdraw_in_queue", lang, position=pos))
                        return
                if "CONCURRENCY" in str(resp_tag).upper():
                    await _safe_edit_withdraw_msg(get_message("ref_withdraw_server_busy", lang))
                    return
                if "DAILY_LIMIT_REACHED" in str(resp_tag):
                    clean_msg = str(resp_tag).split("DAILY_LIMIT_REACHED:", 1)[-1].strip()
                    await _safe_edit_withdraw_msg(f"⚠️ {clean_msg}")
                    return
                await _safe_edit_withdraw_msg(f"❌ {resp_tag}")
                return

            payout_id = payout.get("payout_code") or payout.get("id") if isinstance(payout, dict) else (payout or "N/A")
            pos = await asyncio.to_thread(ps.get_queue_position, payout_id)
            amt_bdt = f"{amt_paisa / 100:.2f}"
            is_binance = str(method).strip().lower() in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in str(method).strip().lower()
            if is_binance:
                from config import format_binance_rate
                b_rate_dec, b_rate_disp = _get_live_binance_rate(context)
                if isinstance(payout, dict) and payout.get("conversion_rate"):
                    try:
                        p_rate = Decimal(str(payout["conversion_rate"]))
                        if p_rate > Decimal("0"):
                            b_rate_dec = p_rate
                            b_rate_disp = format_binance_rate(p_rate)
                    except Exception:
                        pass
                if isinstance(payout, dict) and payout.get("payout_amount_usdt") is not None:
                    usdt_val = Decimal(str(payout["payout_amount_usdt"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                else:
                    usdt_val = (Decimal(amt_bdt) / b_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                success_msg = get_message(
                    "ref_withdraw_success_binance",
                    lang,
                    position=pos,
                    amount=amt_bdt,
                    amount_usdt=f"{usdt_val:.2f}",
                    binance_rate=b_rate_disp,
                    method=method,
                    wallet=wallet,
                )
            else:
                success_msg = get_message(
                    "ref_withdraw_success",
                    lang,
                    position=pos,
                    amount=amt_bdt,
                    method=method,
                    wallet=wallet,
                )
            await _safe_edit_withdraw_msg(success_msg, use_md=True)
        except Exception as wd_exc:
            logger.exception("Unhandled error in withdraw_confirm for uid=%s: %s", uid, wd_exc)
            await _safe_edit_withdraw_msg(
                "⚠️ Unable to complete your withdrawal right now. Please tap Withdraw Balance and try again."
            )
        finally:
            context.user_data["withdraw_in_flight"] = False
        return


async def ref_handle_withdraw_amount_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Validates user-entered withdrawal amount in BDT and transitions to Confirmation screen."""
    user = update.effective_user
    if not user or not update.effective_message or not update.effective_message.text:
        return

    lang = get_user_lang(update, context)
    ss: Optional[SettingsService] = context.bot_data.get("settings_service") if context and context.bot_data else None
    if ss:
        if ss.is_maintenance_mode():
            context.user_data["awaiting_withdraw_amount"] = False
            await update.effective_message.reply_text(
                get_message("maintenance_notice", lang),
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
            return
        if not ss.is_withdrawals_enabled():
            context.user_data["awaiting_withdraw_amount"] = False
            await update.effective_message.reply_text(
                get_message("withdrawals_paused", lang),
                reply_markup=get_reference_reply_keyboard(lang),
                parse_mode="Markdown",
            )
            return

    us: UserService = context.bot_data["user_service"]
    ls: LedgerService = context.bot_data["ledger_service"]
    min_payout_paisa = ss.get_int("min_payout_bdt_paisa", 5000) if ss else 5000
    min_payout_bdt = min_payout_paisa / 100.0
    max_payout_paisa = ss.get_int("max_payout_bdt_paisa", 2500000) if ss else 2500000
    max_payout_bdt = max_payout_paisa / 100.0

    raw_text = update.effective_message.text.strip()
    amount_paisa = parse_withdrawal_bdt_to_paisa(raw_text)

    if amount_paisa is None or amount_paisa <= 0:
        await update.effective_message.reply_text(
            get_message("ref_withdraw_amount_invalid", lang),
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    uid = profile.get("id") or profile.get("telegram_id") or user.id

    u_min = profile.get("user_min_payout_paisa")
    if u_min is None and profile.get("user_min_withdrawal_bdt"):
        try:
            u_min = int(round(float(profile["user_min_withdrawal_bdt"]) * 100))
        except (ValueError, TypeError):
            pass
    if u_min is not None and int(u_min) > 0:
        min_payout_paisa = int(u_min)
        min_payout_bdt = min_payout_paisa / 100.0
    bal = _resolve_bot_canonical_balance(
        ls,
        context.bot_data.get("firestore_repo"),
        uid,
        username=getattr(update.effective_user, "username", None) if update else None,
        user_record=profile,
    )
    avail_paisa = bal.get("available_paisa", 0)
    avail_bdt = avail_paisa / 100.0

    if amount_paisa < min_payout_paisa:
        await update.effective_message.reply_text(
            get_message("ref_withdraw_amount_below_min", lang, min_payout_bdt=f"{min_payout_bdt:.2f}"),
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    if amount_paisa > max_payout_paisa:
        await update.effective_message.reply_text(
            get_message("ref_withdraw_amount_above_max", lang, max_payout_bdt=f"{max_payout_bdt:.2f}"),
            reply_markup=get_reference_reply_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if amount_paisa != avail_paisa:
        err_msg = (
            f"❌ **উত্তোলন শুধুমাত্র সম্পূর্ণ ব্যালান্সের জন্য প্রযোজ্য (Full Balance Required)**\n\n"
            f"• আপনার বর্তমান ব্যালান্স: **{avail_bdt:.2f} BDT**\n"
            f"• আংশিক উত্তোলন (Partial withdrawal) অনুমোদিত নয়। আপনাকে আপনার সম্পূর্ণ ব্যালান্স ({avail_bdt:.2f} BDT) উত্তোলন করতে হবে।"
            if lang == "bn" else
            f"❌ **Full Balance Withdrawal Required**\n\n"
            f"• Current Available Balance: **{avail_bdt:.2f} BDT**\n"
            f"• Partial withdrawals are not permitted. You must withdraw your entire available balance ({avail_bdt:.2f} BDT)."
        )
        await update.effective_message.reply_text(
            err_msg,
            reply_markup=get_reference_reply_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if amount_paisa > avail_paisa:
        await update.effective_message.reply_text(
            get_message("ref_withdraw_amount_above_balance", lang, available_bdt=f"{avail_bdt:.2f}"),
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    method = context.user_data.get("withdraw_method")
    wallet = context.user_data.get("withdraw_wallet")
    if not method or not wallet:
        context.user_data["awaiting_withdraw_amount"] = False
        await ref_handle_withdraw(update, context)
        return

    pm_svc = context.bot_data.get("payment_method_service") if context and context.bot_data else None
    if pm_svc is None and context and context.bot_data:
        repo = context.bot_data.get("firestore_repo")
        if repo is not None:
            try:
                from app.services.payment_method_service import PaymentMethodService
                pm_svc = PaymentMethodService(firestore_repo=repo)
                context.bot_data["payment_method_service"] = pm_svc
            except Exception:
                pass

    if pm_svc:
        r_key = pm_svc.resolve_rail_key(method)
        if not pm_svc.is_rail_active(r_key):
            context.user_data["awaiting_withdraw_amount"] = False
            msg = (
                f"⚠️ {method} is currently disabled for maintenance by administration."
                if lang == "en" else
                f"⚠️ {method} বর্তমানে রক্ষণাবেক্ষণের কারণে নিষ্ক্রিয় রয়েছে।"
            )
            await update.effective_message.reply_text(
                msg,
                reply_markup=get_reference_reply_keyboard(lang),
            )
            return

        rail_cfg = pm_svc.get_rail_config(r_key)
        if rail_cfg:
            rail_min = max(min_payout_paisa, int(rail_cfg.get("min_amount_paisa") or 0))
            rail_max = int(rail_cfg.get("max_amount_paisa") or 0)
            if amount_paisa < rail_min:
                min_bdt_val = rail_min / 100.0
                await update.effective_message.reply_text(
                    f"⚠️ Minimum withdrawal amount for {method} is ৳{min_bdt_val:.2f}."
                    if lang == "en" else
                    f"⚠️ {method} এর জন্য সর্বনিম্ন উত্তোলন ৳{min_bdt_val:.2f}।",
                    reply_markup=get_reference_reply_keyboard(lang),
                )
                return
            if rail_max > 0 and amount_paisa > rail_max:
                max_bdt_val = rail_max / 100.0
                await update.effective_message.reply_text(
                    f"⚠️ Maximum withdrawal limit for {method} is ৳{max_bdt_val:.2f}."
                    if lang == "en" else
                    f"⚠️ {method} এর জন্য সর্বোচ্চ উত্তোলন সীমা ৳{max_bdt_val:.2f}।",
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
                return

    effective_min_paisa = rail_min if (pm_svc and method and rail_cfg) else min_payout_paisa
    effective_min_bdt = effective_min_paisa / 100.0

    context.user_data["awaiting_withdraw_amount"] = False
    context.user_data["withdraw_amount_paisa"] = int(amount_paisa)
    context.user_data["withdraw_min_paisa"] = int(effective_min_paisa)
    _wd_repo_inp = context.bot_data.get("firestore_repo") if context and context.bot_data else None
    if _wd_repo_inp is not None and getattr(_wd_repo_inp, "client", None) is not None:
        try:
            _wd_repo_inp.client.collection("withdraw_drafts").document(str(uid)).set({
                "user_id": int(uid),
                "withdraw_method": str(method),
                "withdraw_wallet": str(wallet),
                "withdraw_amount_paisa": int(amount_paisa),
                "withdraw_min_paisa": int(effective_min_paisa),
                "active": True,
            })
        except Exception:
            pass

    # Display user's own destination details unmasked so user can verify before confirming
    display_wallet = (wallet or "").strip()
    is_binance = str(method).strip().lower() in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in str(method).strip().lower()
    bdt_amount_str = f"{amount_paisa / 100.0:.2f}"
    if is_binance:
        b_rate_dec, b_rate_disp = _get_live_binance_rate(context)
        usdt_val = (Decimal(bdt_amount_str) / b_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        confirm_text = get_message(
            "ref_withdraw_confirm_summary_binance",
            lang,
            amount_bdt=bdt_amount_str,
            amount_usdt=f"{usdt_val:.2f}",
            binance_rate=b_rate_disp,
            method=method,
            masked_wallet=display_wallet,
            available_bdt=f"{avail_bdt:.2f}",
            min_payout_bdt=f"{effective_min_bdt:.2f}",
        )
    else:
        confirm_text = get_message(
            "ref_withdraw_confirm_summary",
            lang,
            amount_bdt=bdt_amount_str,
            method=method,
            masked_wallet=display_wallet,
            available_bdt=f"{avail_bdt:.2f}",
            min_payout_bdt=f"{effective_min_bdt:.2f}",
        )
    reply_markup = get_withdraw_confirmation_keyboard(lang=lang)
    await update.effective_message.reply_text(
        confirm_text,
        reply_markup=reply_markup,
        parse_mode="Markdown",
    )


async def ref_handle_my_all_orders(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """3. My All Orders entrypoint: presents PDF report options."""
    lang = get_user_lang(update, context)
    text = get_message("ref_my_all_orders_menu", lang)
    reply_markup = get_orders_report_keyboard(lang)
    if update.effective_message:
        await _safe_reply_text(update.effective_message, text, reply_markup=reply_markup, parse_mode="Markdown")


def _get_today_bst_date_str() -> str:
    """Returns today's YYYY-MM-DD date string in Asia/Dhaka (UTC+6)."""
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    return (_dt.now(_tz.utc) + _td(hours=6)).strftime("%Y-%m-%d")


def _is_daily_pdf_limit_reached(context: ContextTypes.DEFAULT_TYPE, telegram_id: int) -> bool:
    """Returns True if a non-admin user has already downloaded a PDF report today."""
    try:
        from config import get_config
        cfg = get_config()
        if cfg and cfg.is_admin(telegram_id):
            return False
    except Exception:
        pass

    today_str = _get_today_bst_date_str()
    key = f"user_pdf_last_date:{telegram_id}"
    repo = context.bot_data.get("firestore_repo") or context.bot_data.get("repository")
    if repo is not None and hasattr(repo, "get_setting"):
        try:
            val = repo.get_setting(key)
            if isinstance(val, str) and val.strip() == today_str:
                return True
        except Exception:
            pass
    mem_map = context.bot_data.setdefault("_daily_pdf_downloads", {})
    return mem_map.get(str(telegram_id)) == today_str


def _record_daily_pdf_download(context: ContextTypes.DEFAULT_TYPE, telegram_id: int) -> None:
    """Records that the user downloaded their 1 allowed PDF report for today."""
    today_str = _get_today_bst_date_str()
    key = f"user_pdf_last_date:{telegram_id}"
    mem_map = context.bot_data.setdefault("_daily_pdf_downloads", {})
    mem_map[str(telegram_id)] = today_str
    repo = context.bot_data.get("firestore_repo") or context.bot_data.get("repository")
    if repo is not None and hasattr(repo, "set_setting"):
        try:
            repo.set_setting(key, today_str, updated_by=f"USER:{telegram_id}")
        except Exception:
            pass


def _daily_pdf_limit_message(lang: str) -> str:
    if lang == "bn":
        return (
            "⏳ **আজকের PDF লিমিট শেষ!**\n\n"
            "প্রতিদিন প্রতি ইউজার সর্বোচ্চ **১ বার** PDF রিপোর্ট ডাউনলোড করতে পারবেন।\n"
            "অনুগ্রহ করে আগামীকাল আবার চেষ্টা করুন।"
        )
    return (
        "⏳ **Daily PDF Limit Reached!**\n\n"
        "You can download up to **1 PDF report per day**.\n"
        "Please try again tomorrow."
    )


async def ref_orders_pdf_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles PDF report generation requests from My All Orders."""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()

    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    os: OrderService = context.bot_data["order_service"]
    if await _reject_if_suspended(update, context, lang, reply_markup=get_reference_reply_keyboard(lang)):
        context.user_data["awaiting_order_id"] = False
        return

    try:
        profile = us.get_or_create_user(user.id, user.username, user.first_name)
        uid = profile["id"]
        tid = profile.get("telegram_id") or user.id
        user_name = profile.get("username") or user.username or profile.get("first_name") or user.first_name or "User"

        data = query.data

        if _is_daily_pdf_limit_reached(context, int(tid)):
            await query.edit_message_text(
                _daily_pdf_limit_message(lang),
                reply_markup=get_back_to_menu_keyboard(lang),
                parse_mode="Markdown",
            )
            return

        if data == "orders_pdf:all":
            orders = await asyncio.to_thread(os.get_all_submitted_orders, user_id=uid, telegram_id=tid)
            if not orders:
                await query.edit_message_text(get_message("ref_orders_none_submitted", lang))
                return
            displayed_orders = PdfService.filter_submitted_orders(orders)
            if not displayed_orders:
                await query.edit_message_text(
                    get_message("ref_orders_none_verified", lang),
                    reply_markup=get_back_to_menu_keyboard(lang),
                )
                return
            lifetime_stats = await asyncio.to_thread(os.get_lifetime_order_stats, user_id=uid, telegram_id=tid)
            repo = context.bot_data.get("firestore_repo") or context.bot_data.get("repository")
            ls = context.bot_data.get("ledger_service")
            paid_paisa = 0
            avail_paisa = None
            reserved_paisa = 0
            bal = None
            bal = await asyncio.to_thread(
                _resolve_bot_canonical_balance,
                ls,
                repo,
                uid,
                getattr(user, "username", None) if user else None,
            )
            if isinstance(bal, dict):
                paid_paisa = int(bal.get("lifetime_paid_paisa", 0) or 0)
                if bal.get("available_paisa") is not None:
                    avail_paisa = int(bal.get("available_paisa", 0) or 0)
                reserved_paisa = int(bal.get("reserved_paisa", 0) or 0)
            if not paid_paisa and lifetime_stats:
                paid_paisa = int(lifetime_stats.get("lifetime_paid_paisa") or lifetime_stats.get("paid_paisa") or 0)

            pdf_bytes = await asyncio.to_thread(
                PdfService.generate_all_orders_pdf,
                user_name,
                user.id,
                displayed_orders,
                lifetime_stats=lifetime_stats,
                lifetime_paid_paisa=paid_paisa,
                available_paisa=avail_paisa,
                reserved_paisa=reserved_paisa,
                username=user.username or profile.get("username"),
            )
            doc_io = io.BytesIO(pdf_bytes)
            doc_io.name = f"All_Orders_{user.id}.pdf"
            caption = f"📄 All Verified Orders ({len(displayed_orders)} total)"
            if update.effective_message:
                await update.effective_message.reply_document(
                    document=doc_io,
                    filename=f"All_Orders_{user.id}.pdf",
                    caption=caption,
                )
            elif update.effective_chat:
                await context.bot.send_document(
                    chat_id=update.effective_chat.id,
                    document=doc_io,
                    filename=f"All_Orders_{user.id}.pdf",
                    caption=caption,
                )
            _record_daily_pdf_download(context, int(tid))

        elif data == "orders_pdf:refunded":
            orders = await asyncio.to_thread(os.get_refunded_orders, user_id=uid, telegram_id=tid)
            if not orders:
                await query.edit_message_text(get_message("ref_orders_none_refunded", lang))
                return
            pdf_bytes = await asyncio.to_thread(PdfService.generate_refunded_orders_pdf, user_name, user.id, orders)
            doc_io = io.BytesIO(pdf_bytes)
            doc_io.name = f"Refunded_Orders_{user.id}.pdf"
            if update.effective_message:
                await update.effective_message.reply_document(
                    document=doc_io,
                    filename=f"Refunded_Orders_{user.id}.pdf",
                    caption=f"↩️ Refunded Orders ({len(orders)} total)",
                )
            elif update.effective_chat:
                await context.bot.send_document(
                    chat_id=update.effective_chat.id,
                    document=doc_io,
                    filename=f"Refunded_Orders_{user.id}.pdf",
                    caption=f"↩️ Refunded Orders ({len(orders)} total)",
                )
            _record_daily_pdf_download(context, int(tid))

        elif data == "orders_pdf:rejected":
            orders = await asyncio.to_thread(os.get_rejected_orders, user_id=uid, telegram_id=tid)
            if not orders:
                await query.edit_message_text(get_message("ref_orders_none_rejected", lang))
                return
            pdf_bytes = await asyncio.to_thread(PdfService.generate_rejected_orders_pdf, user_name, user.id, orders)
            doc_io = io.BytesIO(pdf_bytes)
            doc_io.name = f"Rejected_Orders_{user.id}.pdf"
            if update.effective_message:
                await update.effective_message.reply_document(
                    document=doc_io,
                    filename=f"Rejected_Orders_{user.id}.pdf",
                    caption=f"❌ Rejected Orders ({len(orders)} total)",
                )
            elif update.effective_chat:
                await context.bot.send_document(
                    chat_id=update.effective_chat.id,
                    document=doc_io,
                    filename=f"Rejected_Orders_{user.id}.pdf",
                    caption=f"❌ Rejected Orders ({len(orders)} total)",
                )
            _record_daily_pdf_download(context, int(tid))
    except Exception as exc:
        logger.exception("Failed to generate or deliver PDF report: %s", exc)
        try:
            await query.edit_message_text(f"❌ Failed to generate PDF report: {exc}")
        except Exception:
            pass


async def ref_handle_search_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """4. Search Order ID entrypoint: prompts user to send an order ID."""
    lang = get_user_lang(update, context)
    context.user_data["awaiting_search_order_id"] = True
    context.user_data["awaiting_order_id"] = False
    context.user_data["awaiting_payment_method"] = None
    context.user_data["awaiting_name_change"] = False

    text = get_message("ref_search_order_prompt", lang)
    reply_markup = get_reference_reply_keyboard(lang)
    if update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup)


async def ref_handle_search_order_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Processes Order ID lookup with strict privacy rules."""
    _t0 = time.perf_counter()
    user = update.effective_user
    if not user or not update.effective_message:
        return

    lang = get_user_lang(update, context)
    query_text = (update.effective_message.text or "").strip()
    us: UserService = context.bot_data["user_service"]
    os: OrderService = context.bot_data["order_service"]
    config = context.bot_data.get("config")

    profile = await asyncio.to_thread(us.get_or_create_user, user.id, user.username, user.first_name)
    context.user_data["awaiting_search_order_id"] = False

    order = await asyncio.to_thread(os.search_order, query_text)

    # Privacy Enforcement: ordinary users can only see their own orders
    is_admin = bool(config and callable(getattr(config, "is_admin", None)) and config.is_admin(user.id))
    if order and (order["user_id"] == profile["id"] or is_admin):
        oid = order.get("order_id_normalized") or order.get("order_code")
        uname = order.get("username") or "N/A"
        tid = order.get("telegram_id") or "N/A"
        status = order.get("submission_status") or "PENDING"
        amt = f"{float(order.get('rounded_amount') or order.get('list_price') or 0.0):.2f}"
        cat = order.get("item_type") or "GPC"
        dt_str = get_bd_time_str(order.get("created_at"))

        res_text = get_message(
            "ref_search_order_result",
            lang,
            order_id=oid,
            username=uname,
            telegram_id=tid,
            status=status,
            amount=amt,
            category=cat,
            date_time=dt_str,
        )
        is_rejected_or_expired = (
            str(status).upper() in ("REJECTED", "ORDER_EXPIRED", "EXPIRED")
            or str(order.get("verification_status")).upper() in ("ORDER_EXPIRED", "PURCHASE_CANCELED", "REJECTED_BY_API")
            or str(order.get("financial_status")).upper() == "NOT_ELIGIBLE"
        )
        order_code = order.get("order_code")
        if is_admin:
            scrs = order.get("receipt_screenshots") or []
            if isinstance(scrs, str):
                try:
                    scrs = json.loads(scrs)
                except Exception:
                    scrs = []
            if scrs:
                res_text += f"\n\n📸 **Receipt Screenshots**: `{len(scrs)}` uploaded"
            admin_buttons = []
            if scrs:
                admin_buttons.append([InlineKeyboardButton(f"👁️ View Screenshots ({len(scrs)})", callback_data=f"admin_ord_view_scr:{order_code}")])
            is_gpc = (order.get("item_type") or "").upper() == "GPC" or str(status).upper() == "PENDING_VERIFICATION"
            if str(status).upper() == "PENDING_REVIEW" and not is_gpc:
                admin_buttons.append([
                    InlineKeyboardButton("✅ Approve Order", callback_data=f"admin_ord_approve:{order_code}"),
                    InlineKeyboardButton("❌ Reject Order", callback_data=f"admin_ord_reject:{order_code}"),
                ])
            search_reply_markup = InlineKeyboardMarkup(admin_buttons) if admin_buttons else get_reference_reply_keyboard(lang)
        else:
            search_reply_markup = (
                get_file_dispute_keyboard(order_code, lang)
                if (is_rejected_or_expired and order_code and order.get("user_id") == profile["id"])
                else get_reference_reply_keyboard(lang)
            )
        await _safe_reply_text(
            update.effective_message,
            res_text,
            reply_markup=search_reply_markup,
            parse_mode="Markdown",
        )
    else:
        # Not found or unauthorized access: do not disclose other users' orders
        await update.effective_message.reply_text(
            get_message("ref_search_order_not_found", lang),
            reply_markup=get_reference_reply_keyboard(lang),
        )


async def ref_handle_my_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """5. My Profile entrypoint."""
    await show_profile(update, context)


async def _handle_payment_method_saved_completion(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    target_msg: str = "",
    edit_query: Optional[Any] = None,
) -> None:
    """Helper to finalize payment method setup and seamlessly complete onboarding if pending."""
    user = update.effective_user
    if not user:
        return
    us: Optional[UserService] = context.bot_data.get("user_service")
    if us:
        us.mark_payment_method_setup_completed(user.id)

    was_onboarding = context.user_data.pop("onboarding_payment_method_pending", False)
    lang = get_user_lang(update, context)
    cfg = context.bot_data.get("config") if context and context.bot_data else None
    reply_markup = get_reference_reply_keyboard(lang, cfg, user_id=user.id)

    if was_onboarding:
        success_text = get_message("onboarding_payment_method_success", lang)
        if edit_query:
            try:
                await edit_query.edit_message_text(
                    text=success_text,
                    parse_mode="Markdown",
                )
            except Exception:
                try:
                    await edit_query.edit_message_text(text=success_text.replace("**", ""))
                except Exception:
                    pass
        elif update.effective_message:
            try:
                await update.effective_message.reply_text(
                    text=success_text,
                    reply_markup=reply_markup,
                    parse_mode="Markdown",
                )
            except Exception:
                await update.effective_message.reply_text(
                    text=success_text.replace("**", ""),
                    reply_markup=reply_markup,
                )

        chat = update.effective_chat
        if chat:
            if edit_query:
                try:
                    await context.bot.send_message(
                        chat_id=chat.id,
                        text=get_message("menu_header", lang),
                        reply_markup=reply_markup,
                    )
                except Exception:
                    pass

            from app.services.tutorial_service import send_tutorial_video
            try:
                await send_tutorial_video(
                    bot=context.bot,
                    chat_id=chat.id,
                    lang=lang,
                    is_welcome=True,
                    context=context,
                )
            except Exception as exc:
                logger.warning("Tutorial video delivery failed on onboarding completion: %s", exc)
    else:
        msg_text = target_msg or "✅ **Payment method updated successfully!**"
        if edit_query:
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("🏦 View Bank Account", callback_data="bank:view")],
                [InlineKeyboardButton("⬅️ Back to Payment Methods", callback_data="pay_method:menu")],
            ])
            try:
                await edit_query.edit_message_text(
                    msg_text,
                    reply_markup=keyboard,
                    parse_mode="Markdown",
                )
            except Exception:
                await edit_query.edit_message_text(msg_text.replace("*", ""), reply_markup=keyboard)
        else:
            if update.effective_message:
                await update.effective_message.reply_text(
                    msg_text,
                    reply_markup=reply_markup,
                    parse_mode="Markdown",
                )
            await _render_payment_methods_screen(update, context)


async def _render_payment_methods_screen(update: Update, context: ContextTypes.DEFAULT_TYPE, edit_query=None) -> None:
    """Renders the Payment Method management screen, either editing an existing message or sending a new one."""
    user = update.effective_user
    if not user:
        return

    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    ss: Optional[SettingsService] = context.bot_data.get("settings_service")
    _, binance_rate = _get_live_binance_rate(context)

    methods = await asyncio.to_thread(us.get_user_payment_methods, user.id)
    raw_b_uid = (methods.get("binance_uid") or "").strip()
    raw_b_uname = (methods.get("binance_username") or "").strip()
    has_binance = bool(raw_b_uid and raw_b_uid != "Not set")

    has_bkash = bool(methods.get("bkash"))
    has_nagad = bool(methods.get("nagad"))
    has_rocket = bool(methods.get("rocket"))
    has_upay = bool(methods.get("upay"))
    cellfin_mob = (methods.get("cellfin_mobile_number") or methods.get("cellfin") or "").strip()
    cellfin_name = (methods.get("cellfin_account_name") or "").strip()
    has_cellfin = bool(cellfin_mob and cellfin_mob not in ("Not set", "Not Added"))
    bank_val = methods.get("bank") or methods.get("bank_account_number")
    has_bank = bool(bank_val)

    pm_svc = context.bot_data.get("payment_method_service")
    if pm_svc is None:
        repo = context.bot_data.get("firestore_repo")
        if repo is not None:
            try:
                from app.services.payment_method_service import PaymentMethodService
                pm_svc = PaymentMethodService(firestore_repo=repo)
                context.bot_data["payment_method_service"] = pm_svc
            except Exception:
                pass

    ps: Optional[PayoutService] = context.bot_data.get("payout_service")
    if ps is None:
        repo = context.bot_data.get("firestore_repo")
        db = context.bot_data.get("db")
        if repo is not None or db is not None:
            try:
                ps = PayoutService(db=db, firestore_repo=repo, payment_method_service=pm_svc, settings_service=ss)
                context.bot_data["payout_service"] = ps
            except Exception:
                pass

    def _format_method_daily_allowance(method_key: str) -> str:
        if not ps:
            return ""
        try:
            eff_limit = ps.get_effective_daily_method_limit(user.id, method_key)
            used_today = ps.count_user_payouts_today(user.id, method_key)
            if eff_limit > 0:
                remaining = max(0, eff_limit - used_today)
                return f"• Daily Limit: {eff_limit} per day (Used: {used_today}, Remaining: {remaining})"
            else:
                return f"• Daily Limit: Unlimited (Used today: {used_today})"
        except Exception:
            return ""

    saved_sections = []
    if has_binance:
        b_uname_display = raw_b_uname if raw_b_uname and raw_b_uname != "Not set" else ("Not set" if lang == "en" else "নির্ধারিত নেই")
        b_lines = [
            "Binance",
            f"{binance_rate} BDT per 1 USDT",
            f"UID: `{raw_b_uid}`",
            f"Username: `{b_uname_display}`",
        ]
        allowance_info = _format_method_daily_allowance("binance")
        if allowance_info:
            b_lines.append(allowance_info)
        saved_sections.append("\n".join(b_lines))

    if has_bkash:
        bk_lines = [f"bKash: `{methods['bkash']}`"]
        allowance_info = _format_method_daily_allowance("bkash")
        if allowance_info:
            bk_lines.append(allowance_info)
        saved_sections.append("\n".join(bk_lines))

    if has_nagad:
        ng_lines = [f"Nagad: `{methods['nagad']}`"]
        allowance_info = _format_method_daily_allowance("nagad")
        if allowance_info:
            ng_lines.append(allowance_info)
        saved_sections.append("\n".join(ng_lines))

    if has_rocket:
        rk_lines = [f"Rocket: `{methods['rocket']}`"]
        allowance_info = _format_method_daily_allowance("rocket")
        if allowance_info:
            rk_lines.append(allowance_info)
        saved_sections.append("\n".join(rk_lines))

    if has_upay:
        up_lines = [f"Upay: `{methods['upay']}`"]
        allowance_info = _format_method_daily_allowance("upay")
        if allowance_info:
            up_lines.append(allowance_info)
        saved_sections.append("\n".join(up_lines))

    if has_cellfin:
        if cellfin_name:
            cf_lines = [f"CellFin (IBBL): `{cellfin_mob}` ({cellfin_name})"]
        else:
            cf_lines = [f"CellFin (IBBL): `{cellfin_mob}`"]
        allowance_info = _format_method_daily_allowance("cellfin")
        if allowance_info:
            cf_lines.append(allowance_info)
        saved_sections.append("\n".join(cf_lines))

    if has_bank:
        bnk_lines = [f"Bank: `{bank_val}`"]
        allowance_info = _format_method_daily_allowance("bank")
        if allowance_info:
            bnk_lines.append(allowance_info)
        saved_sections.append("\n".join(bnk_lines))

    if saved_sections:
        methods_content = "\n\n".join(saved_sections)
    else:
        methods_content = get_message("no_saved_payment_methods", lang)

    text = get_message(
        "ref_payment_method_menu",
        lang,
        methods_content=methods_content,
        binance_header="Binance",
        binance_rate=binance_rate,
        binance_uid=raw_b_uid or "Not set",
        binance_username=raw_b_uname or "Not set",
        extra_methods="",
    )

    active_rails = {
        "bkash": pm_svc.is_rail_active("bkash") if pm_svc else True,
        "nagad": pm_svc.is_rail_active("nagad") if pm_svc else True,
        "rocket": pm_svc.is_rail_active("rocket") if pm_svc else True,
        "upay": pm_svc.is_rail_active("upay") if pm_svc else True,
        "cellfin": pm_svc.is_rail_active("cellfin") if pm_svc else True,
        "bank": pm_svc.is_rail_active("bank") if pm_svc else True,
        "binance": pm_svc.is_rail_active("binance") if pm_svc else True,
    }

    reply_markup = get_payment_method_keyboard(
        has_bkash=has_bkash,
        has_nagad=has_nagad,
        has_rocket=has_rocket,
        has_upay=has_upay,
        has_cellfin=has_cellfin,
        has_bank=has_bank,
        has_binance=has_binance,
        lang=lang,
        active_rails=active_rails,
    )

    if edit_query:
        await _safe_edit_message_text(
            edit_query,
            text,
            reply_markup=reply_markup,
            parse_mode="Markdown",
        )
    elif update.effective_message:
        await _safe_reply_text(
            update.effective_message,
            text,
            reply_markup=reply_markup,
            parse_mode="Markdown",
        )


async def ref_handle_payment_method(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """6. Payment Method management screen."""
    await _render_payment_methods_screen(update, context)


async def ref_payment_method_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles button clicks on Payment Method screen."""
    query = update.callback_query
    if not query or not query.data:
        return

    data = query.data
    user = update.effective_user
    if not user:
        return
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]

    try:
        await query.answer()
    except Exception:
        pass

    if data == "pay_method:menu":
        context.user_data.pop("bank_draft", None)
        context.user_data.pop("cellfin_draft", None)
        context.user_data["awaiting_payment_method"] = None
        await _render_payment_methods_screen(update, context, edit_query=query)
        return

    pm_svc = context.bot_data.get("payment_method_service")
    if pm_svc is None:
        repo = context.bot_data.get("firestore_repo")
        if repo is not None:
            try:
                from app.services.payment_method_service import PaymentMethodService
                pm_svc = PaymentMethodService(firestore_repo=repo)
                context.bot_data["payment_method_service"] = pm_svc
            except Exception:
                pass

    rail_keys = {
        "pay_method:bkash": "bkash",
        "pay_method:nagad": "nagad",
        "pay_method:rocket": "rocket",
        "pay_method:upay": "upay",
        "pay_method:cellfin": "cellfin",
        "pay_method:bank": "bank",
        "pay_method:binance": "binance",
    }
    target_rail = rail_keys.get(data)
    if target_rail and pm_svc and not pm_svc.is_rail_active(target_rail):
        r_name = target_rail.capitalize()
        try:
            await query.answer(
                f"⚠️ {r_name} is currently disabled or under maintenance by administration.",
                show_alert=True
            )
        except Exception:
            pass
        return

    if data in ("pay_method:cellfin", "cellfin:view"):
        cellfin_acc = us.get_user_cellfin_account(user.id)
        if cellfin_acc and cellfin_acc.get("mobile_number"):
            name = cellfin_acc.get("account_name") or "N/A"
            mob = cellfin_acc.get("mobile_number")
            text = (
                "📱 *Saved CellFin (IBBL) Details*\n\n"
                f"👤 *Account Name:* {name}\n"
                f"🔢 *Mobile Number:* `{mob}`"
            )
            await query.edit_message_text(
                text,
                reply_markup=get_cellfin_account_manage_keyboard(lang),
                parse_mode="Markdown",
            )
            return
        else:
            context.user_data["cellfin_draft"] = {}
            context.user_data["awaiting_payment_method"] = "cellfin_name"
            context.user_data["awaiting_order_id"] = False
            context.user_data["awaiting_search_order_id"] = False
            context.user_data["awaiting_name_change"] = False
            context.user_data["awaiting_withdraw_amount"] = False
            context.user_data["awaiting_dispute_reason"] = False
            prompt = get_message("cellfin_prompt_name", lang)
            await query.edit_message_text(
                prompt,
                reply_markup=get_cellfin_cancel_keyboard(lang),
                parse_mode="Markdown",
            )
            return

    if data == "cellfin:start_add":
        context.user_data["cellfin_draft"] = {}
        context.user_data["awaiting_payment_method"] = "cellfin_name"
        context.user_data["awaiting_order_id"] = False
        context.user_data["awaiting_search_order_id"] = False
        context.user_data["awaiting_name_change"] = False
        context.user_data["awaiting_withdraw_amount"] = False
        context.user_data["awaiting_dispute_reason"] = False
        prompt = get_message("cellfin_prompt_name", lang)
        await query.edit_message_text(
            prompt,
            reply_markup=get_cellfin_cancel_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if data == "cellfin:delete_prompt":
        prompt = get_message("cellfin_delete_confirm_prompt", lang)
        await query.edit_message_text(
            prompt,
            reply_markup=get_cellfin_delete_confirm_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if data == "cellfin:confirm_delete":
        us.delete_user_cellfin_account(user.id)
        context.user_data.pop("cellfin_draft", None)
        context.user_data["awaiting_payment_method"] = None
        add_lbl = "➕ Add CellFin (IBBL)" if lang == "en" else ("➕ CellFin (IBBL) যোগ করুন" if lang == "bn" else "➕ 添加 CellFin (IBBL)")
        back_lbl = "⬅️ Back to Payment Methods" if lang == "en" else ("⬅️ পেমেন্ট মাধ্যমে ফিরে যান" if lang == "bn" else "⬅️ 返回支付方式")
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton(add_lbl, callback_data="cellfin:start_add")],
            [InlineKeyboardButton(back_lbl, callback_data="pay_method:menu")],
        ])
        success_msg = get_message("cellfin_deleted_success", lang)
        await query.edit_message_text(
            success_msg,
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
        return

    if data == "cellfin:cancel":
        context.user_data.pop("cellfin_draft", None)
        context.user_data["awaiting_payment_method"] = None
        cancel_msg = get_message("cellfin_cancelled", lang)
        back_lbl = "⬅️ Back to Payment Methods" if lang == "en" else ("⬅️ পেমেন্ট মাধ্যমে ফিরে যান" if lang == "bn" else "⬅️ 返回支付方式")
        await query.edit_message_text(
            cancel_msg,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(back_lbl, callback_data="pay_method:menu")]
            ]),
            parse_mode="Markdown",
        )
        return

    if data in ("pay_method:bank", "bank:view"):
        bank_acc = us.get_user_bank_account(user.id)
        if bank_acc and (bank_acc.get("bank_account_number") or bank_acc.get("account_number")):
            holder = bank_acc.get("bank_account_holder") or bank_acc.get("holder_name") or "N/A"
            bank_name = bank_acc.get("bank_name") or "N/A"
            acc_num = bank_acc.get("bank_account_number") or bank_acc.get("account_number") or "N/A"
            text = (
                "🏦 *Saved Bank Account Details*\n\n"
                f"👤 *Account Holder Name:* {holder}\n"
                f"🏛️ *Bank Name:* {bank_name}\n"
                f"🔢 *Bank Account Number:* `{acc_num}`"
            )
            await query.edit_message_text(
                text,
                reply_markup=get_bank_account_manage_keyboard(lang),
                parse_mode="Markdown",
            )
            return
        else:
            context.user_data["bank_draft"] = {}
            context.user_data["awaiting_payment_method"] = "bank_holder"
            context.user_data["awaiting_order_id"] = False
            context.user_data["awaiting_search_order_id"] = False
            context.user_data["awaiting_name_change"] = False
            await query.edit_message_text(
                "Enter Account Holder Name:\n\n*(English letters only, maximum 30 characters)*",
                reply_markup=get_bank_cancel_keyboard(lang),
                parse_mode="Markdown",
            )
            return

    if data == "bank:start_add":
        context.user_data["bank_draft"] = {}
        context.user_data["awaiting_payment_method"] = "bank_holder"
        context.user_data["awaiting_order_id"] = False
        context.user_data["awaiting_search_order_id"] = False
        context.user_data["awaiting_name_change"] = False
        await query.edit_message_text(
            "Enter Account Holder Name:\n\n*(English letters only, maximum 30 characters)*",
            reply_markup=get_bank_cancel_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if data == "bank:delete_prompt":
        await query.edit_message_text(
            "⚠️ *Are you sure you want to delete your saved bank account?*\n\nThis action cannot be undone.",
            reply_markup=get_bank_delete_confirm_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if data == "bank:confirm_delete":
        us.delete_user_bank_account(user.id)
        context.user_data.pop("bank_draft", None)
        context.user_data["awaiting_payment_method"] = None
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ Add New Bank Account", callback_data="bank:start_add")],
            [InlineKeyboardButton("⬅️ Back to Payment Methods", callback_data="pay_method:menu")],
        ])
        await query.edit_message_text(
            "✅ *Bank account deleted successfully.*\n\nYou can add a new bank account at any time.",
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
        return

    if data == "bank:cancel":
        context.user_data.pop("bank_draft", None)
        context.user_data["awaiting_payment_method"] = None
        await query.edit_message_text(
            "❌ *Bank account action cancelled.*",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ Back to Payment Methods", callback_data="pay_method:menu")]
            ]),
            parse_mode="Markdown",
        )
        return

    if data == "bank:confirm_save":
        draft = context.user_data.pop("bank_draft", None)
        context.user_data["awaiting_payment_method"] = None
        if not draft or not draft.get("holder_name") or not draft.get("bank_name") or not draft.get("account_number"):
            await query.edit_message_text(
                "❌ Session expired or incomplete details. Please try adding your bank account again.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ Try Again", callback_data="bank:start_add")],
                    [InlineKeyboardButton("⬅️ Back to Payment Methods", callback_data="pay_method:menu")],
                ]),
                parse_mode="Markdown",
            )
            return

        ok, err = us.save_user_bank_account(
            user.id,
            draft["holder_name"],
            draft["bank_name"],
            draft["account_number"],
        )
        if ok:
            await _handle_payment_method_saved_completion(
                update,
                context,
                target_msg="✅ *Bank account added successfully!*",
                edit_query=query,
            )
        else:
            await query.edit_message_text(
                f"❌ Failed to save bank account: {err}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ Try Again", callback_data="bank:start_add")],
                    [InlineKeyboardButton("⬅️ Back to Payment Methods", callback_data="pay_method:menu")],
                ]),
                parse_mode="Markdown",
            )
        return

    target = data.split(":")[-1]  # bkash, nagad, cellfin, binance
    context.user_data["awaiting_payment_method"] = target
    context.user_data["awaiting_order_id"] = False
    context.user_data["awaiting_search_order_id"] = False
    context.user_data["awaiting_name_change"] = False
    context.user_data["awaiting_withdraw_amount"] = False
    context.user_data["awaiting_dispute_reason"] = False
    context.user_data.pop("withdraw_method", None)
    context.user_data.pop("withdraw_wallet", None)
    context.user_data.pop("withdraw_amount_paisa", None)
    context.user_data.pop("bank_draft", None)

    prompts = {
        "bkash": "Please enter your personal 11-digit bKash mobile number (e.g. `01712345678`).\n\n*Note:* Merchant or Agent accounts are strictly not accepted.",
        "nagad": "Please enter your personal 11-digit Nagad mobile number (e.g. `01812345678`).",
        "rocket": "Please enter your personal 11- or 12-digit Rocket (DBBL) account number (e.g. `01712345678` or `017123456789`).",
        "upay": "Please enter your personal 11-digit Upay mobile number (e.g. `01912345678`).",
        "binance": "Please enter your Binance details in this format:\n`Binance UID, Binance Username`",
    }

    p_text = prompts.get(target, f"Please enter your {target} account information:")
    await query.edit_message_text(p_text, parse_mode="Markdown")


async def ref_handle_payment_method_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Validates and saves user payment method input."""
    user = update.effective_user
    if not user or not update.effective_message:
        return

    lang = get_user_lang(update, context)
    raw_text = (update.effective_message.text or "").strip()
    target = context.user_data.get("awaiting_payment_method")
    us: UserService = context.bot_data["user_service"]

    if raw_text.lower() in ("/cancel", "cancel", "বাতিল"):
        is_cellfin = "cellfin" in str(target)
        context.user_data.pop("bank_draft", None)
        context.user_data.pop("cellfin_draft", None)
        context.user_data["awaiting_payment_method"] = None
        cancel_text = get_message("cellfin_cancelled", lang) if is_cellfin else "❌ Action cancelled."
        await update.effective_message.reply_text(
            cancel_text,
            reply_markup=get_reference_reply_keyboard(lang),
        )
        await _render_payment_methods_screen(update, context)
        return

    if target == "cellfin_name":
        if not raw_text or not re.match(r"^[A-Za-z\s]+$", raw_text) or not raw_text.replace(" ", "") or len(raw_text.strip()) > 30:
            msg = get_message("cellfin_invalid_name", lang)
            await update.effective_message.reply_text(
                msg,
                reply_markup=get_cellfin_cancel_keyboard(lang),
            )
            return

        draft = context.user_data.setdefault("cellfin_draft", {})
        draft["account_name"] = raw_text.strip()
        context.user_data["awaiting_payment_method"] = "cellfin_mobile"
        prompt = get_message("cellfin_prompt_mobile", lang)
        await update.effective_message.reply_text(
            prompt,
            reply_markup=get_cellfin_cancel_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if target == "cellfin_mobile":
        clean_num = re.sub(r"[\s\-]", "", raw_text)
        if not re.match(r"^01[3-9]\d{8}$", clean_num):
            msg = get_message("cellfin_invalid_mobile", lang)
            await update.effective_message.reply_text(
                msg,
                reply_markup=get_cellfin_cancel_keyboard(lang),
            )
            return

        draft = context.user_data.setdefault("cellfin_draft", {})
        acct_name = draft.get("account_name", "").strip()
        ok, err_str = us.save_user_cellfin_account(user.id, acct_name, clean_num)
        context.user_data.pop("cellfin_draft", None)
        context.user_data["awaiting_payment_method"] = None

        if not ok:
            await update.effective_message.reply_text(
                f"❌ Failed to save CellFin (IBBL): {err_str}",
                reply_markup=get_reference_reply_keyboard(lang),
            )
            return

        success_msg = get_message("cellfin_saved_success", lang)
        await _handle_payment_method_saved_completion(update, context, target_msg=success_msg)
        return

    if target == "bank_holder":
        if not raw_text:
            await update.effective_message.reply_text(
                "❌ Account Holder Name cannot be empty. Please enter Account Holder Name (English letters only, max 30 chars):",
                reply_markup=get_bank_cancel_keyboard(lang),
            )
            return
        if len(raw_text) > 30:
            await update.effective_message.reply_text(
                "❌ Account Holder Name must not exceed 30 characters. Please try again:",
                reply_markup=get_bank_cancel_keyboard(lang),
            )
            return
        if not re.match(r"^[A-Za-z\s]+$", raw_text) or not raw_text.replace(" ", ""):
            await update.effective_message.reply_text(
                "❌ Invalid Account Holder Name. Only English letters and spaces are allowed. Please try again:",
                reply_markup=get_bank_cancel_keyboard(lang),
            )
            return

        draft = context.user_data.setdefault("bank_draft", {})
        draft["holder_name"] = raw_text.strip()
        context.user_data["awaiting_payment_method"] = "bank_name"
        await update.effective_message.reply_text(
            "Enter Bank Name:",
            reply_markup=get_bank_cancel_keyboard(lang),
        )
        return

    if target == "bank_name":
        if not raw_text:
            await update.effective_message.reply_text(
                "❌ Bank Name cannot be empty. Please enter Bank Name:",
                reply_markup=get_bank_cancel_keyboard(lang),
            )
            return
        draft = context.user_data.setdefault("bank_draft", {})
        draft["bank_name"] = raw_text.strip()
        context.user_data["awaiting_payment_method"] = "bank_number"
        await update.effective_message.reply_text(
            "Enter Bank Account Number:\n\n*(Numbers only, 6 to 30 digits)*",
            reply_markup=get_bank_cancel_keyboard(lang),
        )
        return

    if target == "bank_number":
        clean_num = re.sub(r"[\s\-]", "", raw_text)
        if not clean_num.isdigit():
            await update.effective_message.reply_text(
                "❌ Invalid Bank Account Number. Numbers only (digits 0-9). Please try again:",
                reply_markup=get_bank_cancel_keyboard(lang),
            )
            return
        if len(clean_num) < 6 or len(clean_num) > 30:
            await update.effective_message.reply_text(
                "❌ Invalid Bank Account Number length. Account number must be between 6 and 30 digits. Please try again:",
                reply_markup=get_bank_cancel_keyboard(lang),
            )
            return

        draft = context.user_data.setdefault("bank_draft", {})
        draft["account_number"] = clean_num
        context.user_data["awaiting_payment_method"] = None

        preview_text = (
            "🏦 *Please confirm your Bank Account details:*\n\n"
            f"👤 *Account Holder Name:* {draft.get('holder_name')}\n"
            f"🏛️ *Bank Name:* {draft.get('bank_name')}\n"
            f"🔢 *Bank Account Number:* `{draft.get('account_number')}`\n\n"
            "Click *Confirm* to save or *Cancel* to discard."
        )
        await update.effective_message.reply_text(
            preview_text,
            reply_markup=get_bank_confirm_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if target == "bank":
        if "," in raw_text:
            parts = [p.strip() for p in raw_text.split(",")]
            if len(parts) >= 3:
                b_name, h_name, a_num = parts[0], parts[1], parts[2]
                clean_num = re.sub(r"[\s\-]", "", a_num)
                if (
                    re.match(r"^[A-Za-z\s]+$", h_name)
                    and 1 <= len(h_name) <= 30
                    and b_name
                    and clean_num.isdigit()
                    and 6 <= len(clean_num) <= 30
                ):
                    draft = context.user_data.setdefault("bank_draft", {})
                    draft["holder_name"] = h_name
                    draft["bank_name"] = b_name
                    draft["account_number"] = clean_num
                    context.user_data["awaiting_payment_method"] = None
                    preview_text = (
                        "🏦 *Please confirm your Bank Account details:*\n\n"
                        f"👤 *Account Holder Name:* {draft.get('holder_name')}\n"
                        f"🏛️ *Bank Name:* {draft.get('bank_name')}\n"
                        f"🔢 *Bank Account Number:* `{draft.get('account_number')}`\n\n"
                        "Click *Confirm* to save or *Cancel* to discard."
                    )
                    await update.effective_message.reply_text(
                        preview_text,
                        reply_markup=get_bank_confirm_keyboard(lang),
                        parse_mode="Markdown",
                    )
                    return
        context.user_data["bank_draft"] = {}
        context.user_data["awaiting_payment_method"] = "bank_holder"
        await update.effective_message.reply_text(
            "Enter Account Holder Name:\n\n*(English letters only, maximum 30 characters)*",
            reply_markup=get_bank_cancel_keyboard(lang),
        )
        return

    ok = True
    err_str = ""
    if target == "rocket":
        cleaned = re.sub(r"[\s\-]", "", raw_text)
        if not re.match(r"^01[3-9]\d{8,9}$", cleaned):
            await update.effective_message.reply_text(
                "❌ Invalid Rocket number. Please enter a valid 11- or 12-digit personal Bangladeshi Rocket number (e.g. `01712345678` or `017123456789`):",
                parse_mode="Markdown",
            )
            return
        ok, err_str = us.set_user_payment_method(user.id, target, cleaned)

    elif target in ("bkash", "nagad", "upay"):
        cleaned = re.sub(r"[\s\-]", "", raw_text)
        if not re.match(r"^01[3-9]\d{8}$", cleaned):
            display_lbl = {"bkash": "bKash", "nagad": "Nagad", "upay": "Upay"}.get(target, target.capitalize())
            await update.effective_message.reply_text(
                f"❌ Invalid {display_lbl} number. Please enter a valid 11-digit personal Bangladeshi mobile number (e.g. `01712345678`):",
                parse_mode="Markdown",
            )
            return
        ok, err_str = us.set_user_payment_method(user.id, target, cleaned)

    elif target == "binance":
        parts = [p.strip() for p in raw_text.split(",")] if "," in raw_text else [raw_text]
        uid = parts[0]
        uname = parts[1] if len(parts) > 1 else ""
        if not uid.isdigit():
            await update.effective_message.reply_text(
                "❌ Invalid Binance UID. UID must be numeric digits. Please try again:\nExample: `12345678, my_binance_name`",
                parse_mode="Markdown",
            )
            return
        ok_b, err_b = us.update_binance_details(user.id, binance_uid=uid, binance_username=uname or None)
        if not ok_b:
            await update.effective_message.reply_text(
                f"❌ পেমেন্ট মেথড সংরক্ষণ করা সম্ভব হয়নি (Failed to save Binance details): {err_b}",
                reply_markup=get_reference_reply_keyboard(lang),
            )
            return
        ok, err_str = us.set_user_payment_method(user.id, "binance", f"UID: {uid}")

    elif target == "cellfin":
        if "," in raw_text:
            parts = [p.strip() for p in raw_text.split(",")]
            if len(parts) >= 2:
                c_name, c_num = parts[0], parts[1]
                clean_num = re.sub(r"[\s\-]", "", c_num)
                if re.match(r"^[A-Za-z\s]+$", c_name) and 1 <= len(c_name) <= 30 and re.match(r"^01[3-9]\d{8}$", clean_num):
                    ok, err_str = us.save_user_cellfin_account(user.id, c_name, clean_num)
                    context.user_data["awaiting_payment_method"] = None
                    if ok:
                        success_msg = get_message("cellfin_saved_success", lang)
                        await _handle_payment_method_saved_completion(update, context, target_msg=success_msg)
                        return
                    else:
                        await update.effective_message.reply_text(
                            f"❌ Failed to save CellFin (IBBL): {err_str}",
                            reply_markup=get_reference_reply_keyboard(lang),
                        )
                        return
        context.user_data["cellfin_draft"] = {}
        context.user_data["awaiting_payment_method"] = "cellfin_name"
        await update.effective_message.reply_text(
            get_message("cellfin_prompt_name", lang),
            reply_markup=get_cellfin_cancel_keyboard(lang),
            parse_mode="Markdown",
        )
        return

    if not ok:
        await update.effective_message.reply_text(
            f"❌ পেমেন্ট মেথড সংরক্ষণ করা সম্ভব হয়নি (Failed to save payment method): {err_str}",
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    context.user_data["awaiting_payment_method"] = None
    await _handle_payment_method_saved_completion(update, context, target_msg="✅ **Payment method updated successfully!**")


async def ref_handle_payment_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """7. Payment History screen: offers PDF report or Last 5 payouts."""
    lang = get_user_lang(update, context)
    text = get_message("ref_payment_history_menu", lang)
    reply_markup = get_payment_history_keyboard(lang)
    if update.effective_message:
        await _safe_reply_text(update.effective_message, text, reply_markup=reply_markup, parse_mode="Markdown")


async def ref_payment_history_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles Payment History sub-actions (PDF report, Last 5, All History, or Back to Menu)."""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()

    user = update.effective_user
    lang = get_user_lang(update, context)
    us: UserService = context.bot_data["user_service"]
    ps: PayoutService = context.bot_data["payout_service"]
    profile = us.get_or_create_user(user.id, user.username, user.first_name)
    uid = profile["id"]
    user_name = profile.get("first_name") or user.first_name or "User"

    data = query.data

    status_icons = {
        "REQUESTED": "⏳",
        "PENDING": "⏳",
        "UNDER_REVIEW": "🔎",
        "APPROVED": "🔄",
        "PROCESSING": "🔄",
        "PAID": "✅",
        "COMPLETED": "✅",
        "REJECTED": "❌",
        "CANCELLED": "🚫",
    }
    status_labels_en = {
        "REQUESTED": "Requested",
        "PENDING": "Pending",
        "UNDER_REVIEW": "Under Review",
        "APPROVED": "Approved",
        "PROCESSING": "Processing",
        "PAID": "Paid",
        "COMPLETED": "Paid",
        "REJECTED": "Rejected",
        "CANCELLED": "Cancelled",
    }
    status_labels_bn = {
        "REQUESTED": "অপেক্ষমান",
        "PENDING": "অপেক্ষমান",
        "UNDER_REVIEW": "পর্যালোচনাধীন",
        "APPROVED": "অনুমোদিত",
        "PROCESSING": "প্রক্রিয়াধীন",
        "PAID": "পরিশোধিত",
        "COMPLETED": "পরিশোধিত",
        "REJECTED": "প্রত্যাখ্যাত",
        "CANCELLED": "বাতিল",
    }

    back_button = InlineKeyboardMarkup([[
        InlineKeyboardButton("🔙 Back" if lang != "bn" else "🔙 ফিরে যান", callback_data="pay_history:menu")
    ]])

    if data.startswith("payout_proof:"):
        payout_code = data.split(":", 1)[1]
        p = None
        if hasattr(ps, "get_payout"):
            p = ps.get_payout(payout_code)
        if not p and context.bot_data.get("firestore_repo") and hasattr(context.bot_data["firestore_repo"], "get_payout_by_code"):
            p = context.bot_data["firestore_repo"].get_payout_by_code(payout_code)

        proof_b64 = (
            (p.get("proof_screenshot_base64") or p.get("screenshot_base64") or p.get("payment_proof_base64"))
            if isinstance(p, dict)
            else None
        )
        if proof_b64:
            try:
                import base64
                clean_b64 = str(proof_b64).split(",", 1)[1] if "," in str(proof_b64) else str(photo_b64 if "photo_b64" in locals() else proof_b64)
                img_bytes = base64.b64decode(clean_b64)
                doc_io = io.BytesIO(img_bytes)
                doc_io.name = f"Payment_Proof_{payout_code}.jpg"
                amt = f"{p.get('amount_minor', 0) / 100:.2f}"
                trx = p.get("payment_reference") or "N/A"
                meth = p.get("payment_method") or "MFS"
                cap = (
                    f"🧾 **Payment Proof Receipt**\n\n"
                    f"• Payout Code: `{payout_code}`\n"
                    f"• Amount: `{amt} BDT`\n"
                    f"• Method: `{meth}`\n"
                    f"• TrxID: `{trx}`\n"
                    f"• Status: ✅ PAID"
                )
                await query.answer()
                if update.effective_message:
                    await update.effective_message.reply_photo(photo=doc_io, caption=cap, parse_mode="Markdown")
                return
            except Exception as e_p:
                logger.warning("Error rendering payout proof image for %s: %s", payout_code, e_p)

        await query.answer("ℹ️ No payment receipt screenshot image is available for this payout.", show_alert=True)
        return

    if data == "pay_history:menu":
        text = get_message("ref_payment_history_menu", lang)
        reply_markup = get_payment_history_keyboard(lang)
        await _safe_edit_message_text(query, text, reply_markup=reply_markup, parse_mode="Markdown")
        return

    if data == "pay_history:pdf":
        if _is_daily_pdf_limit_reached(context, int(tid)):
            await query.edit_message_text(
                _daily_pdf_limit_message(lang),
                reply_markup=back_button,
                parse_mode="Markdown",
            )
            return
        payouts = await asyncio.to_thread(ps.list_user_payouts, uid, limit=100)
        if not payouts:
            await query.edit_message_text(get_message("ref_payment_history_empty", lang), reply_markup=back_button)
            return
        pdf_bytes = await asyncio.to_thread(PdfService.generate_all_payments_pdf, user_name, user.id, payouts)
        doc_io = io.BytesIO(pdf_bytes)
        doc_io.name = f"Payment_History_{user.id}.pdf"
        if update.effective_message:
            await update.effective_message.reply_document(
                document=doc_io,
                filename=f"Payment_History_{user.id}.pdf",
                caption=f"💸 Payment History Report ({len(payouts)} payments)",
            )
            _record_daily_pdf_download(context, int(tid))
        return

    if data == "pay_history:last5":
        payouts = ps.list_user_payouts(uid, limit=5)
        if not payouts:
            await query.edit_message_text(get_message("ref_payment_history_empty", lang), reply_markup=back_button)
            return

        header = "🕒 **Last 5 Payments:**\n" if lang != "bn" else "🕒 **শেষ ৫টি পেমেন্ট:**\n"
        lines = [header]
        for idx, p in enumerate(payouts, 1):
            st_raw = str(p.get("status") or "REQUESTED").upper()
            icon = status_icons.get(st_raw, "•")
            st_label = (status_labels_bn if lang == "bn" else status_labels_en).get(st_raw, st_raw)
            pdate = get_bd_time_str(p.get("reviewed_at") or p.get("updated_at") or p.get("created_at"))
            amt = f"{p.get('amount_minor', 0) / 100:.2f}"
            meth = p.get("payment_method") or "bKash"
            is_binance = str(meth).strip().lower() in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in str(meth).strip().lower()
            if is_binance:
                usdt_val = p.get("payout_amount_usdt")
                if usdt_val is None:
                    raw_conv = p.get("conversion_rate")
                    eff_rate_dec = None
                    if raw_conv is not None:
                        try:
                            c_dec = Decimal(str(raw_conv))
                            if c_dec > Decimal("0"):
                                eff_rate_dec = c_dec
                        except Exception:
                            pass
                    if eff_rate_dec is None:
                        eff_rate_dec, _ = _get_live_binance_rate(context)
                    usdt_val = float((Decimal(amt) / eff_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                amount_str = f"**{amt} BDT ({usdt_val:.2f} USDT)**"
            else:
                amount_str = f"**{amt} BDT**"
            trx = p.get("payment_reference") or ("N/A" if st_raw in ("PAID", "COMPLETED") else "Pending")
            has_proof = bool(p.get("has_proof_screenshot") or p.get("proof_screenshot_base64") or p.get("proof_screenshot_url"))
            lines.append(
                f"{idx}. {amount_str} via {meth}\n"
                f"   • TrxID: `{trx}`\n"
                f"   • Date: {pdate}\n"
                f"   • Status: {icon} {st_label}" + (" (🧾 Receipt Attached)\n" if has_proof else "\n")
            )

        proof_buttons = []
        for p in payouts:
            p_code = p.get("payout_code")
            if p_code and (p.get("has_proof_screenshot") or p.get("proof_screenshot_base64")):
                proof_buttons.append([InlineKeyboardButton(f"🧾 View Receipt ({p_code})", callback_data=f"payout_proof:{p_code}")])

        kb_rows = proof_buttons + [[InlineKeyboardButton("🔙 Back" if lang != "bn" else "🔙 ফিরে যান", callback_data="pay_history:menu")]]
        await query.edit_message_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(kb_rows), parse_mode="Markdown")
        return

    if data.startswith("pay_history:all"):
        page = 0
        parts = data.split(":")
        if len(parts) >= 3 and parts[2].isdigit():
            page = int(parts[2])

        all_payouts = ps.list_user_payouts(uid, limit=100)
        if not all_payouts:
            await query.edit_message_text(get_message("ref_payment_history_empty", lang), reply_markup=back_button)
            return

        PAGE_SIZE = 5
        total = len(all_payouts)
        total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = max(0, min(page, total_pages - 1))
        page_payouts = all_payouts[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]

        title = "📜 **All Payment History**" if lang != "bn" else "📜 **সম্পূর্ণ পেমেন্ট ইতিহাস**"
        header = f"{title} ({total})"
        if total_pages > 1:
            header += f" — Page {page + 1}/{total_pages}"
        lines = [header + "\n"]

        for idx, p in enumerate(page_payouts, (page * PAGE_SIZE) + 1):
            st_raw = str(p.get("status") or "REQUESTED").upper()
            icon = status_icons.get(st_raw, "•")
            st_label = (status_labels_bn if lang == "bn" else status_labels_en).get(st_raw, st_raw)
            pdate = get_bd_time_str(p.get("reviewed_at") or p.get("updated_at") or p.get("created_at"))
            amt = f"{p.get('amount_minor', 0) / 100:.2f}"
            meth = p.get("payment_method") or "bKash"
            is_binance = str(meth).strip().lower() in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in str(meth).strip().lower()
            if is_binance:
                usdt_val = p.get("payout_amount_usdt")
                if usdt_val is None:
                    raw_conv = p.get("conversion_rate")
                    eff_rate_dec = None
                    if raw_conv is not None:
                        try:
                            c_dec = Decimal(str(raw_conv))
                            if c_dec > Decimal("0"):
                                eff_rate_dec = c_dec
                        except Exception:
                            pass
                    if eff_rate_dec is None:
                        eff_rate_dec, _ = _get_live_binance_rate(context)
                    usdt_val = float((Decimal(amt) / eff_rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                amount_str = f"**{amt} BDT ({usdt_val:.2f} USDT)**"
            else:
                amount_str = f"**{amt} BDT**"
            trx = p.get("payment_reference") or ("N/A" if st_raw in ("PAID", "COMPLETED") else "Pending")
            code = p.get("payout_code") or f"PAY-{idx}"
            has_proof = bool(p.get("has_proof_screenshot") or p.get("proof_screenshot_base64") or p.get("proof_screenshot_url"))
            lines.append(
                f"{idx}. `{code}` | {amount_str} via {meth}\n"
                f"   • TrxID: `{trx}`\n"
                f"   • Date: {pdate}\n"
                f"   • Status: {icon} {st_label}" + (" (🧾 Receipt Attached)\n" if has_proof else "\n")
            )

        proof_buttons = []
        for p in page_payouts:
            p_code = p.get("payout_code")
            if p_code and (p.get("has_proof_screenshot") or p.get("proof_screenshot_base64")):
                proof_buttons.append([InlineKeyboardButton(f"🧾 View Receipt ({p_code})", callback_data=f"payout_proof:{p_code}")])

        base_kb = get_payment_history_pagination_keyboard(page, total_pages, lang, prefix="pay_history:all")
        all_rows = proof_buttons + list(base_kb.inline_keyboard if base_kb else [])
        reply_markup = InlineKeyboardMarkup(all_rows)
        await query.edit_message_text("\n".join(lines), reply_markup=reply_markup, parse_mode="Markdown")
        return


async def ref_handle_change_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """8. Change Name entrypoint."""
    lang = get_user_lang(update, context)
    context.user_data["awaiting_name_change"] = True
    context.user_data["awaiting_order_id"] = False
    context.user_data["awaiting_search_order_id"] = False
    context.user_data["awaiting_payment_method"] = None

    text = get_message("ref_change_name_prompt", lang)
    reply_markup = get_reference_reply_keyboard(lang)
    if update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=reply_markup)


async def ref_handle_name_change_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Validates and updates user display name (<= 30 chars, no numbers)."""
    user = update.effective_user
    if not user or not update.effective_message:
        return

    lang = get_user_lang(update, context)
    raw_text = (update.effective_message.text or "").strip()
    if any(raw_text.startswith(icon) for icon in ("🧾", "💰", "📄", "🔎", "👤", "💳", "💸", "✏️", "ℹ️", "📞")):
        context.user_data["awaiting_name_change"] = False
        await ref_handle_menu_text_message(update, context)
        return

    us: UserService = context.bot_data["user_service"]

    # Validation: max 30 chars, no numbers, reject empty
    if not raw_text or len(raw_text) > 30 or any(c.isdigit() for c in raw_text):
        await update.effective_message.reply_text(
            get_message("ref_change_name_invalid", lang),
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    clean_name = raw_text.strip()
    ok, err_msg = us.update_name(user.id, clean_name)
    if not ok:
        await update.effective_message.reply_text(
            f"❌ নাম পরিবর্তন সম্পন্ন করা যায়নি (Failed to change name): {err_msg}",
            reply_markup=get_reference_reply_keyboard(lang),
        )
        return

    context.user_data["awaiting_name_change"] = False

    confirm_msg = get_message("ref_change_name_success", lang, new_name=clean_name)
    await update.effective_message.reply_text(
        confirm_msg,
        reply_markup=get_reference_reply_keyboard(lang),
        parse_mode="Markdown",
    )


async def ref_handle_contact_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """8. Contact Admin entrypoint for reference Reply Keyboard."""
    context.user_data["awaiting_name_change"] = False
    context.user_data["awaiting_order_id"] = False
    context.user_data["awaiting_search_order_id"] = False
    context.user_data["awaiting_payment_method"] = None
    context.user_data["awaiting_dispute_reason"] = False
    context.user_data.pop("bank_draft", None)
    await show_contact_admin(update, context)


def _get_tutorial_service(context: Optional[ContextTypes.DEFAULT_TYPE]) -> Any:
    """Resolves or initializes TutorialService from bot_data."""
    from app.services.tutorial_service import TutorialService
    if context and getattr(context, "bot_data", None):
        ts = context.bot_data.get("tutorial_service")
        if ts is None:
            ss = context.bot_data.get("settings_service")
            fr = context.bot_data.get("firestore_repo")
            cfg = context.bot_data.get("config")
            ts = TutorialService(settings_service=ss, firestore_repo=fr, config=cfg)
            context.bot_data["tutorial_service"] = ts
        return ts
    return TutorialService()


async def ref_handle_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """9. Help screen entrypoint with dynamic Admin-managed video tutorials."""
    _t0 = time.perf_counter()
    lang = get_user_lang(update, context)
    text = get_message("ref_help_text", lang)
    ts = _get_tutorial_service(context)
    active_tutorials = (await asyncio.to_thread(ts.list_tutorials, active_only=True)) if ts else []
    reply_markup = get_help_tutorial_keyboard(lang, tutorials=active_tutorials)
    if update.effective_message:
        await _safe_reply_text(update.effective_message, text, reply_markup=reply_markup, parse_mode="Markdown")
    _log_handler_perf("ref_handle_help", _t0)


async def ref_help_tutorial_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles dynamic & fallback tutorial button clicks under Help."""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()

    lang = get_user_lang(update, context)
    data = query.data
    user = update.effective_user
    chat_id = query.message.chat_id if query.message else (user.id if user else 0)

    back_markup = InlineKeyboardMarkup([[
        InlineKeyboardButton(get_message("btn_back_to_help", lang), callback_data="help:main"),
    ]])

    if data.startswith("help:vid:"):
        tutorial_id = data.split("help:vid:", 1)[1].strip()
        ts = _get_tutorial_service(context)
        ok, _ = await ts.send_specific_tutorial(
            bot=context.bot,
            chat_id=chat_id,
            tutorial_id=tutorial_id,
            lang=lang,
            reply_markup=back_markup,
        )
        if not ok:
            await query.edit_message_text(
                "🎥 **Video Tutorial Unavailable**\n\nThis video tutorial is currently unavailable or disabled. Please choose another tutorial from the Help menu.",
                reply_markup=back_markup,
                parse_mode="Markdown",
            )
        return

    if data == "help:video":
        from app.services.tutorial_service import send_tutorial_video
        ok, _ = await send_tutorial_video(
            bot=context.bot,
            chat_id=chat_id,
            lang=lang,
            is_welcome=False,
            reply_markup=back_markup,
            context=context,
        )
        if not ok:
            try:
                from config import get_bot_display_name
                b_name = get_bot_display_name()
            except Exception:
                b_name = "PlayOrderBot"
            missing_msg = (
                f"🎥 **How to Use {b_name} — Video Tutorial**\n\n"
                "The video tutorial will be available shortly. In the meantime, please review Tutorial #1 and Tutorial #11 below for complete step-by-step instructions."
            )
            await query.edit_message_text(missing_msg, reply_markup=back_markup, parse_mode="Markdown")
        return
    elif data == "help:tut1":
        await query.edit_message_text(
            get_message("ref_tutorial_1_text", lang),
            reply_markup=back_markup,
            parse_mode="Markdown",
        )
    elif data == "help:tut11":
        await query.edit_message_text(
            get_message("ref_tutorial_11_text", lang),
            reply_markup=back_markup,
            parse_mode="Markdown",
        )
    elif data == "help:main":
        ts = _get_tutorial_service(context)
        active_tutorials = ts.list_tutorials(active_only=True) if ts else []
        await query.edit_message_text(
            get_message("ref_help_text", lang),
            reply_markup=get_help_tutorial_keyboard(lang, tutorials=active_tutorials),
            parse_mode="Markdown",
        )


async def ref_handle_menu_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Central text message router for the 9-button reference Reply Keyboard and active text inputs."""
    if not update.effective_message or not update.effective_message.text:
        return

    text = update.effective_message.text.strip()
    t_lower = text.lower()

    user = update.effective_user
    us: Optional[UserService] = context.bot_data.get("user_service") if context and context.bot_data else None
    if us and user and not us.is_payment_method_onboarding_completed(user.id):
        # If user is actively submitting payment method details, route directly to input handler
        if context.user_data.get("awaiting_payment_method"):
            await ref_handle_payment_method_input(update, context)
            return

        # Otherwise, block menu commands/GPA submissions and re-prompt payment method setup
        context.user_data["onboarding_payment_method_pending"] = True
        lang = get_user_lang(update, context)
        from app.handlers.keyboards import get_payment_method_keyboard
        pm_svc = context.bot_data.get("payment_method_service") if context and context.bot_data else None
        active_rails = {
            "bkash": pm_svc.is_rail_active("bkash") if pm_svc else True,
            "nagad": pm_svc.is_rail_active("nagad") if pm_svc else True,
            "rocket": pm_svc.is_rail_active("rocket") if pm_svc else True,
            "upay": pm_svc.is_rail_active("upay") if pm_svc else True,
            "cellfin": pm_svc.is_rail_active("cellfin") if pm_svc else True,
            "bank": pm_svc.is_rail_active("bank") if pm_svc else True,
            "binance": pm_svc.is_rail_active("binance") if pm_svc else True,
        }
        onboarding_prompt = get_message("onboarding_payment_method_required", lang)
        kb = get_payment_method_keyboard(
            has_bkash=False,
            has_nagad=False,
            has_rocket=False,
            has_upay=False,
            has_cellfin=False,
            has_bank=False,
            has_binance=False,
            lang=lang,
            active_rails=active_rails,
            is_onboarding=True,
        )
        await update.effective_message.reply_text(
            onboarding_prompt,
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return

    # Priority 1: Check if text is one of the 9 Main Menu Reply Buttons
    # Any menu button tap cancels any active input state and immediately routes to the tapped screen!
    is_menu_tap = (
        text.startswith(("🧾", "💰", "📄", "🔎", "👤", "💳", "💸", "📞", "✏️", "ℹ️"))
        or any(k in t_lower for k in [
            "submit order", "withdraw balance", "my all orders", "search order",
            "my profile", "payment method", "payment history", "contact admin",
            "change name", "help", "ব্যালেন্স উত্তোলন", "অর্ডার আইডি", "আমার সমস্ত অর্ডার",
            "অর্ডার অনুসন্ধান", "আমার প্রোফাইল", "পেমেন্ট মাধ্যম", "পেমেন্ট ইতিহাস",
            "অ্যাডমিন যোগাযোগ", "নাম পরিবর্তন", "সাহায্য"
        ])
    )
    if is_menu_tap:
        context.user_data["awaiting_order_id"] = False
        context.user_data["awaiting_gpc_screenshot"] = False
        context.user_data.pop("gpc_submission", None)
        context.user_data["awaiting_search_order_id"] = False
        context.user_data["awaiting_payment_method"] = None
        context.user_data["awaiting_name_change"] = False
        context.user_data["awaiting_dispute_reason"] = False
        context.user_data["awaiting_withdraw_amount"] = False
        context.user_data.pop("withdraw_method", None)
        context.user_data.pop("withdraw_wallet", None)
        context.user_data.pop("withdraw_amount_paisa", None)
        context.user_data.pop("bank_draft", None)

    cfg = context.bot_data.get("config") if context and context.bot_data else None
    ss: Optional[SettingsService] = context.bot_data.get("settings_service") if context and context.bot_data else None

    if text.startswith("🧾") or "submit order" in t_lower or "অর্ডার আইডি" in text:
        if ss:
            lang = get_user_lang(update, context)
            if ss.is_maintenance_mode():
                await update.effective_message.reply_text(
                    get_message("maintenance_notice", lang),
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
                return
            if not ss.is_order_submission_enabled():
                await update.effective_message.reply_text(
                    get_message("order_submissions_paused", lang),
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
                return
        await ref_handle_submit_order(update, context)
        return

    if text.startswith("💰") or "withdraw balance" in t_lower or "ব্যালেন্স উত্তোলন" in text:
        lang = get_user_lang(update, context)
        if ss:
            if ss.is_maintenance_mode():
                await update.effective_message.reply_text(
                    get_message("maintenance_notice", lang),
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
                return
            if not ss.is_withdrawals_enabled():
                await update.effective_message.reply_text(
                    get_message("withdrawals_paused", lang),
                    reply_markup=get_reference_reply_keyboard(lang),
                    parse_mode="Markdown",
                )
                return
        elif cfg and not getattr(cfg, "enable_withdrawals", True):
            await update.effective_message.reply_text("Withdrawals are currently disabled.")
            return
        await ref_handle_withdraw(update, context)
        return

    if text.startswith("📄") or "my all orders" in t_lower or "আমার সমস্ত অর্ডার" in text:
        await ref_handle_my_all_orders(update, context)
        return

    if text.startswith("🔎") or "search order" in t_lower or "অর্ডার অনুসন্ধান" in text:
        await ref_handle_search_order(update, context)
        return

    if text.startswith("👤") or "my profile" in t_lower or "আমার প্রোফাইল" in text:
        await ref_handle_my_profile(update, context)
        return

    if text.startswith("💳") or "payment method" in t_lower or "পেমেন্ট মাধ্যম" in text:
        if cfg and not getattr(cfg, "enable_payment_methods", True):
            await update.effective_message.reply_text("Payment method management is currently disabled.")
            return
        await ref_handle_payment_method(update, context)
        return

    if text.startswith("💸") or "payment history" in t_lower or "পেমেন্ট ইতিহাস" in text:
        await ref_handle_payment_history(update, context)
        return

    if text.startswith("📞") or "contact admin" in t_lower or "অ্যাডমিন যোগাযোগ" in text or "contact support" in t_lower or "联系管理员" in text:
        await ref_handle_contact_admin(update, context)
        return

    if text.startswith("✏️") or "change name" in t_lower or "নাম পরিবর্তন" in text:
        await ref_handle_change_name(update, context)
        return

    if text.startswith("ℹ️") or "help" in t_lower or "সাহায্য" in text:
        await ref_handle_help(update, context)
        return

    # Priority 2: Check active input state
    if context.user_data.get("awaiting_withdraw_amount"):
        await ref_handle_withdraw_amount_input(update, context)
        return

    if context.user_data.get("awaiting_dispute_reason"):
        await ref_handle_dispute_reason_input(update, context)
        return

    if context.user_data.get("awaiting_order_id"):
        await ref_handle_order_id_input(update, context)
        return

    if context.user_data.get("awaiting_gpc_screenshot"):
        gpc_sub = context.user_data.get("gpc_submission", {})
        oid = gpc_sub.get("normalized_id", "GPA-...")
        scrs = gpc_sub.get("screenshots", [])
        await update.effective_message.reply_text(
            f"⚠️ Please upload a Google Play purchase receipt email screenshot image (photo or document) for Order ID `{oid}`.\n\n"
            f"Make sure Order ID, purchase date, product name, and amount/currency are visible.\n\n"
            f"Or tap Cancel to abort.",
            reply_markup=get_gpc_screenshot_keyboard(lang, count=len(scrs)),
            parse_mode="Markdown",
        )
        return

    if context.user_data.get("awaiting_search_order_id"):
        await ref_handle_search_order_input(update, context)
        return

    if context.user_data.get("awaiting_payment_method"):
        await ref_handle_payment_method_input(update, context)
        return

    if context.user_data.get("awaiting_name_change"):
        await ref_handle_name_change_input(update, context)
        return

    # Direct order ID or batch detection without pressing Submit Order ID first
    if text and ("GPA." in text.upper() or (text.upper().startswith("GPA") and len(text) > 10)):
        context.user_data["awaiting_order_id"] = True
        await ref_handle_order_id_input(update, context)
        return

    # Default fallback: return reference main menu
    lang = get_user_lang(update, context)
    await update.effective_message.reply_text(
        get_message("menu_header", lang),
        reply_markup=get_reference_reply_keyboard(lang),
    )


