"""
Common Telegram bot handlers for PlayOrderBot.
Integrates user auto-registration, language persistence, referral capture,
and centralized callback routing for user operations.
"""

import logging
from typing import Optional
from telegram import Update
from telegram.ext import ContextTypes
from config import AppConfig
from app.localization.messages import SUPPORTED_LANGUAGES, get_message
from app.handlers.keyboards import (
    get_main_menu_keyboard,
    get_reference_reply_keyboard,
    get_language_keyboard,
    get_back_to_menu_keyboard,
)
from app.services.user_service import UserService
from app.handlers.user_handlers import (
    show_profile,
    show_balance,
    show_my_orders,
    show_transaction_history,
    show_payment_history,
    show_withdrawal_history,
    show_rewards_rates,
    show_refer_earn,
    show_payment_method,
    show_help_faq,
    show_terms_rules,
    show_contact_support,
    toggle_notifications_handler,
    show_history_menu,
    show_help_rules_menu,
    show_contact_admin,
    show_withdraw_methods,
    ref_handle_help,
    ref_orders_pdf_callback,
    ref_payment_method_callback,
    ref_withdraw_callback,
    ref_payment_history_callback,
    ref_help_tutorial_callback,
    ref_dispute_button_callback,
)

logger = logging.getLogger("PlayOrderBot.Handlers.Common")


def get_user_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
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


async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles /start command, registers the user, and records referral source if provided."""
    user = update.effective_user
    if not user:
        return

    us: UserService = context.bot_data.get("user_service")
    referrer_id = None

    # Check deep linking for referrals: /start ref_12345
    if context.args and len(context.args) > 0:
        arg = context.args[0]
        if arg.startswith("ref_"):
            try:
                referrer_id = int(arg.replace("ref_", ""))
            except ValueError:
                pass

    if us:
        if hasattr(us, "sync_telegram_user"):
            profile = us.sync_telegram_user(user, referrer_id=referrer_id)
        else:
            profile = us.get_or_create_user(
                telegram_id=user.id,
                username=user.username,
                first_name=user.first_name,
                referrer_id=referrer_id,
            )
        is_new = profile.get("is_new", False)
        language_selected = bool(profile.get("language_selected", 0))
        lang = profile.get("language") or "en"
    else:
        is_new = True
        language_selected = False
        lang = "en"

    context.user_data["lang"] = lang
    context.user_data["awaiting_order_id"] = False
    context.user_data["awaiting_search_order_id"] = False
    context.user_data["awaiting_payment_method"] = None
    context.user_data["awaiting_name_change"] = False
    context.user_data["awaiting_withdraw_amount"] = False
    context.user_data["awaiting_dispute_reason"] = False
    context.user_data.pop("withdraw_method", None)
    context.user_data.pop("withdraw_wallet", None)
    context.user_data.pop("withdraw_amount_paisa", None)
    context.user_data.pop("bank_draft", None)
    cfg = context.bot_data.get("config") if context and context.bot_data else None

    # Configure persistent Telegram Bot Menu Button immediately (Admin gets MenuButtonWebApp, normal users get MenuButtonDefault)
    # Executed prior to channel guard checks so admin menu is configured even if channel membership prompt appears.
    chat_id = update.effective_chat.id if update and update.effective_chat else (user.id if user else None)
    if chat_id and context and context.bot:
        from app.handlers.keyboards import configure_chat_menu_button
        await configure_chat_menu_button(
            bot=context.bot,
            chat_id=chat_id,
            user_id=user.id if user else None,
            config=cfg,
        )

    # Channel membership check (defense-in-depth)
    channel_service = context.bot_data.get("channel_service")
    if channel_service:
        is_member, _ = await channel_service.check_membership(context.bot, user.id, use_cache=False)
        if not is_member:
            from app.handlers.channel_guard import send_channel_join_prompt
            if update.effective_message:
                await send_channel_join_prompt(
                    target=update.effective_message,
                    channel_url=channel_service.channel_url,
                    lang=lang,
                    bot=context.bot,
                    chat_id=update.effective_chat.id if update.effective_chat else None,
                )
            return

    # If first time user OR user has not selected a language yet:
    if is_new or not language_selected:
        welcome_text = get_message("onboarding_welcome", "en")
        reply_markup = get_language_keyboard(current_lang=lang, is_onboarding=True)
    elif us and not us.is_payment_method_onboarding_completed(user.id):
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
        welcome_text = get_message("onboarding_payment_method_required", lang)
        reply_markup = get_payment_method_keyboard(
            has_bkash=False,
            has_nagad=False,
            has_cellfin=False,
            has_bank=False,
            has_binance=False,
            lang=lang,
            active_rails=active_rails,
            is_onboarding=True,
        )
    else:
        welcome_text = get_message("welcome", lang, name=user.first_name or "Friend")
        reply_markup = get_reference_reply_keyboard(lang, cfg, user_id=user.id if user else None)

    if update.effective_message:
        try:
            await update.effective_message.reply_text(
                welcome_text,
                reply_markup=reply_markup,
                parse_mode="Markdown",
            )
        except Exception as exc:
            logger.warning("start_handler welcome Markdown failed (%s); retrying in plain text", exc)
            await update.effective_message.reply_text(
                welcome_text.replace("**", "").replace("*", ""),
                reply_markup=reply_markup,
            )


async def help_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles /help command."""
    await ref_handle_help(update, context)


async def menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles /menu command to present the reference Reply Keyboard."""
    if context.user_data is not None:
        context.user_data["awaiting_order_id"] = False
        context.user_data["awaiting_search_order_id"] = False
        context.user_data["awaiting_payment_method"] = None
        context.user_data["awaiting_name_change"] = False
        context.user_data["awaiting_withdraw_amount"] = False
        context.user_data["awaiting_dispute_reason"] = False
        context.user_data.pop("withdraw_method", None)
        context.user_data.pop("withdraw_wallet", None)
        context.user_data.pop("withdraw_amount_paisa", None)
        context.user_data.pop("bank_draft", None)
    lang = get_user_lang(update, context)
    menu_text = get_message("menu_header", lang)
    cfg = context.bot_data.get("config") if context and context.bot_data else None
    user = update.effective_user
    reply_markup = get_reference_reply_keyboard(lang, cfg, user_id=user.id if user else None)

    # Configure persistent Telegram Bot Menu Button (Admin gets MenuButtonWebApp, normal users get MenuButtonDefault)
    chat_id = update.effective_chat.id if update and update.effective_chat else (user.id if user else None)
    if chat_id and context and context.bot:
        from app.handlers.keyboards import configure_chat_menu_button
        await configure_chat_menu_button(
            bot=context.bot,
            chat_id=chat_id,
            user_id=user.id if user else None,
            config=cfg,
        )

    us: Optional[UserService] = context.bot_data.get("user_service") if context and context.bot_data else None
    if us and user and not us.is_payment_method_onboarding_completed(user.id):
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
            has_cellfin=False,
            has_bank=False,
            has_binance=False,
            lang=lang,
            active_rails=active_rails,
            is_onboarding=True,
        )
        if update.effective_message:
            await update.effective_message.reply_text(
                onboarding_prompt,
                reply_markup=kb,
                parse_mode="Markdown",
            )
        return

    if update.effective_message:
        await update.effective_message.reply_text(
            menu_text,
            reply_markup=reply_markup,
            parse_mode="Markdown",
        )


async def admin_command_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles /admin command.
    - If user is an authorized administrator:
      1. Reconfigures persistent chat menu button to MenuButtonWebApp.
      2. Sends message with inline WebApp button [ 📊 Admin Control Center ] for instant 1-click access
         (essential for clients like Unigram / Telegram Desktop where composer menu buttons may be cached).
    - If user is NOT an authorized administrator:
      1. Configures chat menu button to MenuButtonDefault.
      2. Sends standard permission denied message without revealing admin routes.
    """
    user = update.effective_user
    chat_id = update.effective_chat.id if update and update.effective_chat else (user.id if user else None)
    cfg = context.bot_data.get("config") if context and context.bot_data else None
    lang = get_user_lang(update, context)

    is_admin = False
    if cfg is not None and user is not None and hasattr(cfg, "is_admin"):
        is_admin = cfg.is_admin(user.id)
    elif user is not None:
        import os
        from config import parse_admin_ids
        env_admin_ids = parse_admin_ids(os.getenv("TELEGRAM_ADMIN_IDS", ""))
        try:
            is_admin = int(user.id) in env_admin_ids
        except (ValueError, TypeError):
            is_admin = False

    from app.handlers.keyboards import (
        configure_chat_menu_button,
        get_admin_control_center_inline_keyboard,
    )

    if chat_id and context and context.bot:
        await configure_chat_menu_button(
            bot=context.bot,
            chat_id=chat_id,
            user_id=user.id if user else None,
            config=cfg,
        )

    if not is_admin:
        if update.effective_message:
            await update.effective_message.reply_text(
                "⛔ Access Denied: You are not authorized to access the Admin Control Center."
            )
        return

    admin_url = None
    if cfg is not None:
        admin_url = getattr(cfg, "admin_webapp_url", None)
    if not admin_url:
        import os
        admin_url = (os.getenv("ADMIN_WEBAPP_URL") or os.getenv("ADMIN_MINI_APP_URL") or "").strip()

    from config import validate_admin_webapp_url
    val_url = validate_admin_webapp_url(admin_url)
    if not val_url:
        if update.effective_message:
            await update.effective_message.reply_text(
                "⚠️ Admin Control Center URL is not configured or invalid on the server.\n"
                "Please check the `ADMIN_WEBAPP_URL` environment setting."
            )
        return

    inline_kb = get_admin_control_center_inline_keyboard(val_url, lang=lang)
    try:
        from config import get_bot_display_name
        bname = get_bot_display_name()
    except Exception:
        bname = "PlayOrderBot"
    admin_msg = (
        f"👑 *{bname} Admin Control Center*\n\n"
        "• Your persistent *Admin Panel* menu button has been configured.\n"
        "• If your Telegram client (e.g. Unigram / Telegram Desktop) does not show the button beside the message composer immediately, please restart the app or tap the button below:"
    )
    if update.effective_message:
        await update.effective_message.reply_text(
            admin_msg,
            reply_markup=inline_kb,
            parse_mode="Markdown",
        )


async def language_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles /language command."""
    lang = get_user_lang(update, context)
    prompt_text = get_message("select_language", lang)
    reply_markup = get_language_keyboard(lang)

    if update.effective_message:
        await update.effective_message.reply_text(
            prompt_text,
            reply_markup=reply_markup,
        )


async def cancel_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles /cancel command."""
    if context.user_data is not None:
        context.user_data["awaiting_order_id"] = False
        context.user_data["awaiting_search_order_id"] = False
        context.user_data["awaiting_payment_method"] = None
        context.user_data["awaiting_name_change"] = False
        context.user_data["awaiting_withdraw_amount"] = False
        context.user_data["awaiting_dispute_reason"] = False
        context.user_data.pop("withdraw_method", None)
        context.user_data.pop("withdraw_wallet", None)
        context.user_data.pop("withdraw_amount_paisa", None)
        context.user_data.pop("bank_draft", None)
    lang = get_user_lang(update, context)
    cancel_text = get_message("action_cancelled", lang)
    cfg = context.bot_data.get("config") if context and context.bot_data else None
    reply_markup = get_reference_reply_keyboard(lang, cfg)

    if update.effective_message:
        await update.effective_message.reply_text(
            cancel_text,
            reply_markup=reply_markup,
        )


async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Central router for user inline keyboard callbacks."""
    query = update.callback_query
    if not query or not query.data:
        return

    data = query.data
    user = update.effective_user
    lang = get_user_lang(update, context)
    cfg = context.bot_data.get("config") if context and context.bot_data else None

    # 1. Channel Membership Verification Callback
    if data == "verify_channel_join":
        from app.handlers.channel_guard import verify_channel_join_callback
        await verify_channel_join_callback(update, context)
        return

    # 1. Language Switching
    if data.startswith("lang:set:"):
        await query.answer()
        new_lang = data.split(":")[-1]
        if new_lang in SUPPORTED_LANGUAGES:
            context.user_data["lang"] = new_lang
            us: UserService = context.bot_data.get("user_service")
            if us and user:
                us.update_language(user.id, new_lang)
            lang = new_lang
            ack_text = get_message("language_changed", lang)
            if us and user and not us.is_payment_method_onboarding_completed(user.id):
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
                    has_cellfin=False,
                    has_bank=False,
                    has_binance=False,
                    lang=lang,
                    active_rails=active_rails,
                    is_onboarding=True,
                )
                await query.edit_message_text(
                    text=f"{ack_text}\n\n{onboarding_prompt}",
                    reply_markup=kb,
                    parse_mode="Markdown",
                )
                return
            await query.edit_message_text(
                text=f"{ack_text}\n\n{get_message('menu_header', lang)}",
                parse_mode="Markdown",
            )
            msg = query.message if getattr(query, "message", None) else update.effective_message
            if msg:
                await msg.reply_text(
                    text=get_message("welcome", lang, name=user.first_name or "Friend"),
                    reply_markup=get_reference_reply_keyboard(lang, cfg, user_id=user.id if user else None),
                    parse_mode="Markdown",
                )
        return

    # 2. Main Navigation
    if data == "menu:main":
        await query.answer()
        us: Optional[UserService] = context.bot_data.get("user_service") if context and context.bot_data else None
        if us and user and not us.is_payment_method_onboarding_completed(user.id):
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
                has_cellfin=False,
                has_bank=False,
                has_binance=False,
                lang=lang,
                active_rails=active_rails,
                is_onboarding=True,
            )
            await query.edit_message_text(
                text=onboarding_prompt,
                reply_markup=kb,
                parse_mode="Markdown",
            )
            return
        await query.edit_message_text(
            text=get_message("menu_header", lang),
            reply_markup=get_main_menu_keyboard(lang, cfg, user_id=user.id if user else None),
            parse_mode="Markdown",
        )
        msg = query.message if getattr(query, "message", None) else update.effective_message
        if msg:
            await msg.reply_text(
                text=get_message("welcome", lang, name=user.first_name or "Friend"),
                reply_markup=get_reference_reply_keyboard(lang, cfg, user_id=user.id if user else None),
                parse_mode="Markdown",
            )
        return

    if data == "menu:change_language":
        await query.answer()
        await query.edit_message_text(
            text=get_message("select_language", lang),
            reply_markup=get_language_keyboard(lang),
        )
        return

    # Reference UI PDF Reports & Callbacks
    if data.startswith("orders_pdf:"):
        await ref_orders_pdf_callback(update, context)
        return

    if data.startswith("pay_method:") or data.startswith("bank:"):
        if cfg and not getattr(cfg, "enable_payment_methods", True):
            await query.answer("Payment method management is currently disabled.", show_alert=True)
            return
        await ref_payment_method_callback(update, context)
        return

    if data == "menu:withdraw" or data.startswith("withdraw_select:") or data in ("withdraw_confirm", "withdraw_cancel"):
        ss = context.bot_data.get("settings_service") if context and context.bot_data else None
        if ss:
            if ss.is_maintenance_mode():
                await query.answer("System maintenance in progress. Withdrawals are temporarily paused.", show_alert=True)
                return
            if not ss.is_withdrawals_enabled():
                await query.answer("Withdrawals are currently paused by administration.", show_alert=True)
                return
        elif cfg and not getattr(cfg, "enable_withdrawals", True):
            await query.answer("Withdrawals are currently disabled.", show_alert=True)
            return
        if data == "menu:withdraw":
            from app.handlers.user_handlers import start_withdrawal
            await start_withdrawal(update, context)
            return
        await ref_withdraw_callback(update, context)
        return

    if data.startswith("pay_history:") or data.startswith("payout_proof:"):
        await ref_payment_history_callback(update, context)
        return

    if data.startswith("help:"):
        await ref_help_tutorial_callback(update, context)
        return

    if data.startswith("gpc_scr:"):
        from app.handlers.user_handlers import gpc_screenshot_action_callback
        await gpc_screenshot_action_callback(update, context)
        return

    if data.startswith("admin_ord_"):
        from app.handlers.user_handlers import admin_order_action_callback
        await admin_order_action_callback(update, context)
        return

    if data.startswith("menu:payment_history"):
        await show_payment_history(update, context)
        return

    if data.startswith("menu:my_orders"):
        await show_my_orders(update, context)
        return

    # 3. User Feature Screens (All User features mapped with feature-flag gates)
    user_screen_map = {
        "menu:my_profile": show_profile,
        "menu:my_balance": show_balance,
        "menu:my_orders": show_my_orders,
        "menu:history": show_history_menu,
        "menu:help_rules": show_help_rules_menu,
        "menu:contact_admin": show_contact_admin,
        "menu:withdraw_methods": show_withdraw_methods,
        "menu:transaction_history": show_transaction_history,
        "menu:payment_history": show_payment_history,
        "menu:withdrawal_history": show_withdrawal_history,
        "menu:rewards_rates": show_rewards_rates,
        "menu:refer_earn": show_refer_earn,
        "menu:payment_method": show_payment_method,
        "menu:help_faq": show_help_faq,
        "menu:terms_rules": show_terms_rules,
        "menu:contact_support": show_contact_support,
        "menu:notification_settings": toggle_notifications_handler,
        "action:toggle_notif": toggle_notifications_handler,
    }

    if data in user_screen_map:
        ss = context.bot_data.get("settings_service") if context and context.bot_data else None
        if data in ("menu:withdraw", "menu:withdraw_methods", "menu:withdrawal_history"):
            if ss and not ss.is_withdrawals_enabled():
                await query.answer("Withdrawals are currently paused by administration.", show_alert=True)
                return
            elif cfg and not getattr(cfg, "enable_withdrawals", True):
                await query.answer("Withdrawals are currently disabled.", show_alert=True)
                return
        if data == "menu:refer_earn" and cfg and not getattr(cfg, "enable_referral", True):
            await query.answer("Referral system is currently disabled.", show_alert=True)
            return
        if data == "menu:rewards_rates" and cfg and not getattr(cfg, "enable_rewards", True):
            await query.answer("Rewards & rates are currently disabled.", show_alert=True)
            return
        if data == "menu:payment_method" and cfg and not getattr(cfg, "enable_payment_methods", True):
            await query.answer("Payment method management is currently disabled.", show_alert=True)
            return

        await query.answer()
        await user_screen_map[data](update, context)
        return

    if data.startswith("dispute:order:"):
        await ref_dispute_button_callback(update, context)
        return

    logger.warning("Unrouted callback query: %s", data)
    await query.answer()
