"""
Channel membership access guard middleware and verification handler for PlayOrderBot.

Implements centralized, zero-bypass protection across:
- All commands (/start, /help, /menu, /language, /cancel)
- All ReplyKeyboard buttons (Submit Order, Withdraw, My Orders, Search, Profile, Payment, Admin, Help)
- All inline callback queries (except the verification callback itself)
- All conversation handler states (Order submission, Withdrawal)
"""

import logging
from typing import Optional
from telegram import Update
from telegram.ext import ApplicationHandlerStop, ContextTypes
from app.services.channel_service import ChannelService
from app.services.user_service import UserService
from app.localization.messages import get_message
from app.handlers.keyboards import (
    get_channel_join_keyboard,
    get_reference_reply_keyboard,
    get_language_keyboard,
)
from config import DEFAULT_OFFICIAL_CHANNEL_URL

logger = logging.getLogger("PlayOrderBot.Handlers.ChannelGuard")


def get_user_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    """Helper to retrieve user's preferred language safely."""
    cfg = context.bot_data.get("config") if context and context.bot_data else None
    if cfg and getattr(cfg, "enforce_english", False) is True and type(cfg).__name__ == "AppConfig":
        return "en"
    user = update.effective_user if update else None
    if user and context and context.bot_data and "user_service" in context.bot_data:
        us: UserService = context.bot_data["user_service"]
        u = us.get_user_by_telegram_id(user.id)
        if u and u.get("language"):
            return str(u["language"])
    if context and context.user_data and "lang" in context.user_data:
        return str(context.user_data["lang"])
    if cfg and getattr(cfg, "default_language", None):
        return str(cfg.default_language)
    return "en"


async def send_channel_join_prompt(
    target: object = None,
    channel_url: str = DEFAULT_OFFICIAL_CHANNEL_URL,
    lang: str = "en",
    bot: Optional[object] = None,
    chat_id: Optional[int] = None,
) -> object:
    """
    Safely delivers the mandatory official channel join prompt and its two inline buttons:
    1. 📢 Join Official Channel (URL: https://t.me/popshotchannel)
    2. ✅ I've Joined (Callback: verify_channel_join)

    Uses Markdown formatting first; if any entity parsing or Telegram API error occurs,
    automatically falls back to plain text so that prompt delivery NEVER fails.
    """
    keyboard = get_channel_join_keyboard(channel_url=channel_url, lang=lang)
    join_text = get_message("channel_join_required", lang)

    # 1. Try sending via target.reply_text (Message or Update.effective_message)
    if target and hasattr(target, "reply_text"):
        try:
            return await target.reply_text(
                join_text,
                reply_markup=keyboard,
                parse_mode="Markdown",
            )
        except Exception as exc:
            logger.warning("send_channel_join_prompt reply_text Markdown failed (%s); retrying in plain text", exc)
            try:
                plain_text = join_text.replace("**", "").replace("*", "")
                return await target.reply_text(
                    plain_text,
                    reply_markup=keyboard,
                )
            except Exception as inner_exc:
                logger.error("send_channel_join_prompt reply_text plain text fallback failed: %s", inner_exc)

    # 2. Try sending via bot.send_message if target.reply_text unavailable or failed
    if bot and chat_id and hasattr(bot, "send_message"):
        try:
            return await bot.send_message(
                chat_id=chat_id,
                text=join_text,
                reply_markup=keyboard,
                parse_mode="Markdown",
            )
        except Exception as exc:
            logger.warning("send_channel_join_prompt bot.send_message Markdown failed (%s); retrying in plain text", exc)
            try:
                plain_text = join_text.replace("**", "").replace("*", "")
                return await bot.send_message(
                    chat_id=chat_id,
                    text=plain_text,
                    reply_markup=keyboard,
                )
            except Exception as inner_exc:
                logger.error("send_channel_join_prompt bot.send_message plain text fallback failed: %s", inner_exc)
    return None


async def channel_membership_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Global group -1 middleware guard.
    Verifies channel membership before any handler in group 0 is processed.
    Raises ApplicationHandlerStop() if the user is not a verified channel member.
    """
    user = update.effective_user
    if not user:
        return

    chat = update.effective_chat
    if chat and chat.type != "private":
        return

    # Never block the verification callback itself
    if update.callback_query and update.callback_query.data == "verify_channel_join":
        return

    cfg = context.bot_data.get("config")
    if cfg and not getattr(cfg, "enable_channel_guard", True):
        return

    channel_service: Optional[ChannelService] = context.bot_data.get("channel_service")
    if not channel_service:
        return

    # Detect /start command
    is_start = False
    if update.message and update.message.text:
        text = update.message.text.strip()
        if text == "/start" or text.startswith("/start "):
            is_start = True

    # On /start, ensure user is recorded in UserService so referral is preserved
    if is_start:
        us: Optional[UserService] = context.bot_data.get("user_service")
        if us:
            referrer_id = None
            if update.message.text and " " in update.message.text:
                parts = update.message.text.split(maxsplit=1)
                if len(parts) > 1 and parts[1].startswith("ref_"):
                    try:
                        referrer_id = int(parts[1].replace("ref_", ""))
                    except ValueError:
                        pass
            us.get_or_create_user(
                telegram_id=user.id,
                username=user.username,
                first_name=user.first_name,
                referrer_id=referrer_id,
            )

    # For /start, bypass cache so newly joined users pass immediately
    use_cache = not is_start
    is_member, status = await channel_service.check_membership(context.bot, user.id, use_cache=use_cache)
    if is_member:
        return

    # Non-member detected: Halt processing and display mandatory join requirement
    lang = get_user_lang(update, context)
    try:
        if update.callback_query:
            # Unauthorized callback query attempt: show alert popup
            try:
                await update.callback_query.answer(
                    text=get_message(
                        "channel_not_joined_alert",
                        lang,
                        channel_username=channel_service.channel_username,
                    ),
                    show_alert=True,
                )
            except Exception:
                pass
            if update.effective_message:
                await send_channel_join_prompt(
                    target=update.effective_message,
                    channel_url=channel_service.channel_url,
                    lang=lang,
                    bot=context.bot,
                    chat_id=chat.id if chat else None,
                )
        elif update.message or update.effective_message:
            target = update.message or update.effective_message
            await send_channel_join_prompt(
                target=target,
                channel_url=channel_service.channel_url,
                lang=lang,
                bot=context.bot,
                chat_id=chat.id if chat else None,
            )
        elif chat:
            await send_channel_join_prompt(
                target=None,
                channel_url=channel_service.channel_url,
                lang=lang,
                bot=context.bot,
                chat_id=chat.id,
            )
    except Exception as exc:
        logger.error("Failed to send channel join prompt in guard: %s", exc)
    finally:
        # Stop all further handlers for this update — GUARANTEED execution
        raise ApplicationHandlerStop()


async def verify_channel_join_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles the '✅ I've Joined' inline button callback.
    Forces a fresh check via Telegram Bot API (use_cache=False).
    If joined: removes join prompt, displays success message, and shows normal Main Menu.
    If not joined: displays clear alert explaining that joining is required and keeps join prompt visible.
    """
    query = update.callback_query
    user = update.effective_user
    if not query or not user:
        return

    channel_service: Optional[ChannelService] = context.bot_data.get("channel_service")
    if not channel_service:
        await query.answer("Configuration error. Channel service unavailable.", show_alert=True)
        return

    lang = get_user_lang(update, context)

    # Fresh API check directly with Telegram Bot API
    is_member, status = await channel_service.check_membership(context.bot, user.id, use_cache=False)

    if not is_member:
        # Not joined yet - keep user on join screen and show alert
        if status == "config_error":
            alert_text = get_message("channel_config_error", lang)
        elif status == "api_error":
            alert_text = get_message("channel_verify_error", lang)
        else:
            alert_text = get_message(
                "channel_not_joined_alert",
                lang,
                channel_username=channel_service.channel_username,
            )
        await query.answer(text=alert_text, show_alert=True)
        return

    # Membership verified!
    await query.answer(text=get_message("channel_joined_success_alert", lang))

    # Remove join-required message prompt
    try:
        if query.message:
            await query.message.delete()
    except Exception:
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass

    # Ensure profile exists
    us: Optional[UserService] = context.bot_data.get("user_service")
    if us:
        profile = us.get_or_create_user(
            telegram_id=user.id,
            username=user.username,
            first_name=user.first_name,
        )
        lang = str(profile.get("language") or lang)

    context.user_data["lang"] = lang

    chat = update.effective_chat
    if chat:
        # Check if onboarding payment method is completed
        if us and not us.is_payment_method_onboarding_completed(user.id):
            context.user_data["onboarding_payment_method_pending"] = True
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
            try:
                await context.bot.send_message(
                    chat_id=chat.id,
                    text=onboarding_prompt,
                    reply_markup=kb,
                    parse_mode="Markdown",
                )
            except Exception:
                plain_p = onboarding_prompt.replace("**", "").replace("*", "")
                await context.bot.send_message(
                    chat_id=chat.id,
                    text=plain_p,
                    reply_markup=kb,
                )
            return

        # 1. Send Bot Tutorial Video immediately after successful verification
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
            logger.warning("Tutorial video delivery failed in verify_channel_join_callback: %s", exc)

        # 2. Show the existing main menu
        success_text = get_message("channel_joined_success", lang)
        reply_markup = get_reference_reply_keyboard(lang)
        try:
            await context.bot.send_message(
                chat_id=chat.id,
                text=success_text,
                reply_markup=reply_markup,
                parse_mode="Markdown",
            )
        except Exception as exc:
            logger.warning("verify_channel_join_callback success Markdown failed (%s); retrying in plain text", exc)
            plain_success = success_text.replace("**", "").replace("*", "")
            await context.bot.send_message(
                chat_id=chat.id,
                text=plain_success,
                reply_markup=reply_markup,
            )
