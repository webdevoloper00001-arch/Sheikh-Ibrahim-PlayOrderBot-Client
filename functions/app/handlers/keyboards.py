"""
Inline keyboard builders for PlayOrderBot.
Provides complete bilingual layouts for user features.
"""

from typing import Dict, Any, List, Optional
import logging
from telegram import (
    BotCommand,
    BotCommandScopeDefault,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
    MenuButtonWebApp,
    MenuButtonCommands,
    MenuButtonDefault,
)
from app.localization.messages import get_message
from config import validate_admin_webapp_url, DEFAULT_OFFICIAL_CHANNEL_URL

logger = logging.getLogger("PlayOrderBot.Keyboards")


def get_reference_reply_keyboard(
    lang: str = "en",
    config: Optional[Any] = None,
    user_id: Optional[int] = None,
) -> ReplyKeyboardMarkup:
    """
    Builds the Reply Keyboard matching the reference bot (Noman006Bot) with feature-flag support:
    Row 1: [ 🧾 Submit Order ID ] (full width)
    Row 2: [ 💰 Withdraw Balance ] [ 📄 My All Orders ] (Withdraw Balance omitted if disabled)
    Row 3: [ 🔎 Search Order ID ] [ 👤 My Profile ]
    Row 4: [ 💳 Payment Method ] [ 💸 Payment History ] (Payment Method omitted if disabled)
    Row 5: [ 📞 Contact Admin ] [ ℹ️ Help ]
    (Admin Control Center is accessed exclusively via the persistent Telegram Menu Button)
    """
    row1 = [KeyboardButton(get_message("btn_ref_submit_order", lang))]

    row2 = []
    if config is None or getattr(config, "enable_withdrawals", True):
        row2.append(KeyboardButton(get_message("btn_ref_withdraw", lang)))
    row2.append(KeyboardButton(get_message("btn_ref_my_all_orders", lang)))

    row3 = [
        KeyboardButton(get_message("btn_ref_search_order", lang)),
        KeyboardButton(get_message("btn_ref_my_profile", lang)),
    ]

    row4 = []
    if config is None or getattr(config, "enable_payment_methods", True):
        row4.append(KeyboardButton(get_message("btn_ref_payment_method", lang)))
    row4.append(KeyboardButton(get_message("btn_ref_payment_history", lang)))

    row5 = [
        KeyboardButton(get_message("btn_ref_contact_admin", lang)),
        KeyboardButton(get_message("btn_ref_help", lang)),
    ]

    keyboard = [row1, row2, row3, row4, row5]

    return ReplyKeyboardMarkup(
        keyboard,
        resize_keyboard=True,
        is_persistent=False,
        one_time_keyboard=False,
        selective=False,
    )


def get_orders_report_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds inline keyboard for My All Orders report selection (PDF)."""
    buttons = [
        [
            InlineKeyboardButton("📄 All Submitted Orders", callback_data="orders_pdf:all"),
            InlineKeyboardButton("↩️ Refunded Orders", callback_data="orders_pdf:refunded"),
        ],
        [
            InlineKeyboardButton("❌ Rejected Orders", callback_data="orders_pdf:rejected"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_payment_method_keyboard(
    has_bkash: bool = False,
    has_nagad: bool = False,
    has_cellfin: bool = False,
    has_bank: bool = False,
    has_binance: bool = False,
    lang: str = "en",
    active_rails: Optional[Dict[str, bool]] = None,
    is_onboarding: bool = False,
    has_rocket: bool = False,
    has_upay: bool = False,
) -> InlineKeyboardMarkup:
    """Builds inline keyboard for Payment Method management with live active/disabled rail indicators."""
    def _lbl(base_name: str, key: str, has_val: bool) -> str:
        is_active = active_rails.get(key, True) if active_rails else True
        if not is_active:
            return f"⛔ {base_name} (Disabled)"
        if is_onboarding:
            return f"➕ Add {base_name}"
        if lang == "zh":
            return f"✏️ 修改 {base_name}" if has_val else f"➕ 添加 {base_name}"
        return f"✏️ Edit {base_name}" if has_val else f"➕ Add {base_name}"

    cellfin_label = _lbl("CellFin (IBBL)", "cellfin", has_cellfin)
    bkash_label = _lbl("bKash", "bkash", has_bkash)
    nagad_label = _lbl("Nagad", "nagad", has_nagad)
    rocket_label = _lbl("Rocket", "rocket", has_rocket)
    upay_label = _lbl("Upay", "upay", has_upay)
    bank_label = _lbl("Bank", "bank", has_bank)
    binance_label = _lbl("Binance", "binance", has_binance)

    buttons = [
        [
            InlineKeyboardButton(bkash_label, callback_data="pay_method:bkash"),
            InlineKeyboardButton(nagad_label, callback_data="pay_method:nagad"),
        ],
        [
            InlineKeyboardButton(rocket_label, callback_data="pay_method:rocket"),
            InlineKeyboardButton(upay_label, callback_data="pay_method:upay"),
        ],
        [
            InlineKeyboardButton(cellfin_label, callback_data="pay_method:cellfin"),
            InlineKeyboardButton(bank_label, callback_data="pay_method:bank"),
        ],
        [
            InlineKeyboardButton(binance_label, callback_data="pay_method:binance"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_withdraw_methods_selection_keyboard(
    saved_methods: Dict[str, bool],
    lang: str = "en",
    active_rails: Optional[Dict[str, bool]] = None,
) -> InlineKeyboardMarkup:
    """
    Builds keyboard displaying ONLY saved active payment methods for withdrawal.
    Excludes payout rails that are currently disabled in system configuration.
    """
    buttons = []
    active_methods = [
        ("bkash", "bKash"),
        ("nagad", "Nagad"),
        ("rocket", "Rocket"),
        ("upay", "Upay"),
        ("cellfin", "CellFin (IBBL)"),
        ("bank", "Bank"),
        ("binance", "Binance"),
    ]
    row = []
    for key, label in active_methods:
        is_rail_enabled = active_rails.get(key, True) if active_rails else True
        if saved_methods.get(key) and is_rail_enabled:
            row.append(InlineKeyboardButton(label, callback_data=f"withdraw_select:{key}"))
            if len(row) == 2:
                buttons.append(row)
                row = []
    if row:
        buttons.append(row)

    cancel_label = "❌ Cancel"
    buttons.append([InlineKeyboardButton(cancel_label, callback_data="withdraw_cancel")])
    return InlineKeyboardMarkup(buttons)


def get_withdraw_confirmation_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds keyboard for final withdrawal confirmation."""
    confirm_label = "✅ Confirm Withdrawal"
    cancel_label = "❌ Cancel"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(confirm_label, callback_data="withdraw_confirm"),
            InlineKeyboardButton(cancel_label, callback_data="withdraw_cancel"),
        ]
    ])


def get_payment_history_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds inline keyboard for Payment History (Last 5, All History, PDF)."""
    last5_label = "🕒 Last 5 Payments"
    all_label = "📜 All Payment History"
    pdf_label = "📄 All Payments (PDF)"
    buttons = [
        [
            InlineKeyboardButton(last5_label, callback_data="pay_history:last5"),
            InlineKeyboardButton(all_label, callback_data="pay_history:all:0"),
        ],
        [
            InlineKeyboardButton(pdf_label, callback_data="pay_history:pdf"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_payment_history_pagination_keyboard(
    page: int, total_pages: int, lang: str = "en", prefix: str = "pay_history:all"
) -> InlineKeyboardMarkup:
    """Builds pagination keyboard for Payment History."""
    nav_row = []
    if page > 0:
        prev_label = "⬅️ Previous"
        nav_row.append(InlineKeyboardButton(prev_label, callback_data=f"{prefix}:{page - 1}"))
    if page + 1 < total_pages:
        next_label = "Next ➡️"
        nav_row.append(InlineKeyboardButton(next_label, callback_data=f"{prefix}:{page + 1}"))

    back_label = "🔙 Back"
    buttons = []
    if nav_row:
        buttons.append(nav_row)
    buttons.append([InlineKeyboardButton(back_label, callback_data="pay_history:menu")])
    return InlineKeyboardMarkup(buttons)


def get_help_tutorial_keyboard(
    lang: str = "en",
    tutorials: Optional[List[Dict[str, Any]]] = None,
) -> InlineKeyboardMarkup:
    """
    Builds inline keyboard for Help tutorials.
    - When Admin-managed active video tutorials exist, renders a dynamic button for each active
      tutorial in display_order (`help:vid:<id>`).
    - Falls back to the default static Video Tutorial + Tutorial #1 / #11 buttons when none are configured.
    """
    buttons: List[List[InlineKeyboardButton]] = []
    active_list = [
        t for t in (tutorials or [])
        if isinstance(t, dict) and t.get("id") and t.get("title") and t.get("is_active", True) and not t.get("is_deleted", False)
    ]
    if active_list:
        for tut in active_list:
            t_title = str(tut["title"]).strip()
            if len(t_title) > 54:
                t_title = t_title[:51] + "..."
            buttons.append([
                InlineKeyboardButton(f"🎥 {t_title}", callback_data=f"help:vid:{tut['id']}"),
            ])
    else:
        video_label = get_message("btn_video_tutorial", lang)
        if not video_label or video_label == "btn_video_tutorial":
            video_label = "🎥 Video Tutorial"
        buttons.append([
            InlineKeyboardButton(video_label, callback_data="help:video"),
        ])

    tut1_label = "🎬 Tutorial #1"
    tut11_label = "🎬 Tutorial #11"
    buttons.append([
        InlineKeyboardButton(tut1_label, callback_data="help:tut1"),
        InlineKeyboardButton(tut11_label, callback_data="help:tut11"),
    ])
    return InlineKeyboardMarkup(buttons)


def get_main_menu_keyboard(
    lang: str = "bn",
    config: Optional[Any] = None,
    user_id: Optional[int] = None,
) -> InlineKeyboardMarkup:
    """
    Builds the approved User Main Menu with feature-flag-aware visibility:
    Row 1 (full-width): Submit Order
    Row 2: My Orders | My Balance
    Row 3: Withdraw | Withdraw Methods | History (Withdraw buttons omitted if withdrawals disabled)
    Row 4: Rewards & Rates | Refer & Earn (Omitted if corresponding features disabled)
    Row 5: My Profile | Language
    Row 6: Contact Admin | Help & Rules
    Top Row (Admin only): Admin Control Center WebApp button (omitted for regular users)
    """
    row1 = [
        InlineKeyboardButton(get_message("btn_submit_order", lang), callback_data="menu:submit_order"),
    ]
    row2 = [
        InlineKeyboardButton(get_message("btn_my_orders", lang), callback_data="menu:my_orders"),
        InlineKeyboardButton(get_message("btn_my_balance", lang), callback_data="menu:my_balance"),
    ]

    row3 = []
    if config is None or getattr(config, "enable_withdrawals", True):
        row3.append(InlineKeyboardButton(get_message("btn_withdraw", lang), callback_data="menu:withdraw"))
        row3.append(InlineKeyboardButton(get_message("btn_withdraw_methods", lang), callback_data="menu:withdraw_methods"))
    row3.append(InlineKeyboardButton(get_message("btn_history", lang), callback_data="menu:history"))

    row4 = []
    if config is None or getattr(config, "enable_rewards", True):
        row4.append(InlineKeyboardButton(get_message("btn_rewards_rates", lang), callback_data="menu:rewards_rates"))
    if config is None or getattr(config, "enable_referral", True):
        row4.append(InlineKeyboardButton(get_message("btn_refer_earn", lang), callback_data="menu:refer_earn"))

    row5 = [
        InlineKeyboardButton(get_message("btn_my_profile", lang), callback_data="menu:my_profile"),
        InlineKeyboardButton(get_message("btn_change_language", lang), callback_data="menu:change_language"),
    ]

    row6 = [
        InlineKeyboardButton(get_message("btn_contact_admin", lang), callback_data="menu:contact_admin"),
        InlineKeyboardButton(get_message("btn_help_rules", lang), callback_data="menu:help_rules"),
    ]

    buttons = [row1, row2, row3]
    if row4:
        buttons.append(row4)
    buttons.append(row5)
    buttons.append(row6)

    return InlineKeyboardMarkup(buttons)


async def configure_chat_menu_button(
    bot: Any,
    chat_id: int,
    user_id: Optional[int],
    config: Optional[Any],
) -> bool:
    """
    Configures the persistent Telegram Bot Menu Button for a specific private chat.
    - Authorized Admins: Configures MenuButtonWebApp(text="Admin Panel", web_app=WebAppInfo(url=admin_webapp_url)).
    - Normal Users / Invalid URL: Configures MenuButtonDefault(), ensuring non-admins never see Admin Panel
      and restoring Telegram's native compact four-square grid icon (avoiding the blue 'Menu' text pill).
    """
    is_admin = False
    if config is not None and user_id is not None and hasattr(config, "is_admin"):
        is_admin = config.is_admin(user_id)
    elif user_id is not None:
        import os
        from config import parse_admin_ids
        env_admin_ids = parse_admin_ids(os.getenv("TELEGRAM_ADMIN_IDS", ""))
        try:
            is_admin = int(user_id) in env_admin_ids
        except (ValueError, TypeError):
            is_admin = False

    enable_admin = getattr(config, "enable_admin_panel", True) if config else True

    if is_admin and enable_admin:
        admin_url = None
        if config is not None:
            admin_url = getattr(config, "admin_webapp_url", None)
        if not admin_url:
            import os
            admin_url = (os.getenv("ADMIN_WEBAPP_URL") or os.getenv("ADMIN_MINI_APP_URL") or "").strip()
        validated_url = validate_admin_webapp_url(admin_url)
        if validated_url:
            button = MenuButtonWebApp(text="Admin Panel", web_app=WebAppInfo(url=validated_url))
        else:
            logger.warning(
                "configure_chat_menu_button: admin_webapp_url is missing or invalid (%r); falling back to MenuButtonDefault",
                admin_url,
            )
            button = MenuButtonDefault()
    else:
        button = MenuButtonDefault()

    try:
        import inspect
        res = bot.set_chat_menu_button(chat_id=chat_id, menu_button=button)
        if inspect.isawaitable(res):
            await res
        logger.info(
            "Configured chat menu button for chat %s (user=%s, is_admin=%s, button=%s)",
            chat_id,
            user_id,
            is_admin,
            type(button).__name__,
        )
        return True
    except Exception as exc:
        logger.warning("Failed to configure chat menu button for chat %s: %s", chat_id, exc)
        return False


async def configure_global_menu_button(bot: Any) -> bool:
    """
    Sets the global default menu button to MenuButtonDefault() for all users.
    Restores Telegram's native compact four-square menu button appearance (no 'Menu' text pill)
    while guaranteeing that the Admin WebApp is never exposed globally.
    """
    try:
        import inspect
        res = bot.set_chat_menu_button(menu_button=MenuButtonDefault())
        if inspect.isawaitable(res):
            await res
        logger.info("Successfully configured global default menu button (MenuButtonDefault).")
        return True
    except Exception as exc:
        logger.warning("Failed to configure global default menu button: %s", exc)
        return False


# Standard functional commands available to regular users
USER_BOT_COMMANDS: Dict[str, List[BotCommand]] = {
    "default": [
        BotCommand("start", "Start bot and view main menu"),
        BotCommand("menu", "Display main menu keyboard"),
        BotCommand("help", "User guide, tutorials & FAQ"),
        BotCommand("language", "Change language"),
        BotCommand("cancel", "Cancel current operation"),
    ],
    "en": [
        BotCommand("start", "Start bot and view main menu"),
        BotCommand("menu", "Display main menu keyboard"),
        BotCommand("help", "User guide, tutorials & FAQ"),
        BotCommand("language", "Change language"),
        BotCommand("cancel", "Cancel current operation"),
    ],
    "bn": [
        BotCommand("start", "বট চালু করুন ও প্রধান মেনু দেখুন"),
        BotCommand("menu", "প্রধান মেনু কিবোর্ড প্রদর্শন করুন"),
        BotCommand("help", "ব্যবহার নির্দেশিকা ও সাহায্য"),
        BotCommand("language", "ভাষা পরিবর্তন করুন"),
        BotCommand("cancel", "চলমান প্রক্রিয়া বাতিল করুন"),
    ],
    "zh": [
        BotCommand("start", "启动机器人并查看主菜单"),
        BotCommand("menu", "显示主菜单键盘"),
        BotCommand("help", "使用指南与帮助"),
        BotCommand("language", "更改语言设置"),
        BotCommand("cancel", "取消当前操作"),
    ],
}

ADMIN_ADDITIONAL_COMMANDS: Dict[str, BotCommand] = {
    "default": BotCommand("admin", "Admin Control Center"),
    "en": BotCommand("admin", "Admin Control Center"),
    "bn": BotCommand("admin", "অ্যাডমিন কন্ট্রোল সেন্টার"),
    "zh": BotCommand("admin", "管理员控制中心"),
}


def get_bot_commands(lang: str = "default", is_admin: bool = False) -> List[BotCommand]:
    """
    Returns the list of BotCommand instances for the given language and admin status.
    - Standard commands: /start, /menu, /help, /language, /cancel
    - Admin extra: /admin
    """
    key = lang if lang in USER_BOT_COMMANDS else "default"
    commands = list(USER_BOT_COMMANDS[key])
    if is_admin:
        admin_cmd = ADMIN_ADDITIONAL_COMMANDS.get(key, ADMIN_ADDITIONAL_COMMANDS["default"])
        commands.append(admin_cmd)
    return commands


async def register_bot_commands(bot: Any, config: Optional[Any] = None) -> bool:
    """
    Registers official bot commands with Telegram Bot API (setMyCommands).
    Configures:
    1. BotCommandScopeAllPrivateChats for default (None), en, bn, zh.
    2. BotCommandScopeDefault for default (None), en, bn, zh.
    3. BotCommandScopeChat(chat_id=admin_id) including /admin command for configured administrators.
    This guarantees that the native four-square Menu Button (⊞) appears on all Telegram clients
    (Android, iOS, Telegram Desktop, Telegram Web).
    """
    import inspect

    languages = [
        (None, "default"),
        ("en", "en"),
        ("bn", "bn"),
        ("zh", "zh"),
    ]

    all_success = True

    # 1. Register for All Private Chats
    for lang_code, lang_key in languages:
        cmds = get_bot_commands(lang=lang_key, is_admin=False)
        try:
            res = bot.set_my_commands(
                commands=cmds,
                scope=BotCommandScopeAllPrivateChats(),
                language_code=lang_code,
            )
            if inspect.isawaitable(res):
                await res
            logger.info("Registered bot commands for AllPrivateChats (lang=%s)", lang_code or "default")
        except Exception as exc:
            logger.warning("Failed to register commands for AllPrivateChats (lang=%s): %s", lang_code, exc)
            all_success = False

    # 2. Register for Default Scope (fallback for clients not distinguishing private scope)
    for lang_code, lang_key in languages:
        cmds = get_bot_commands(lang=lang_key, is_admin=False)
        try:
            res = bot.set_my_commands(
                commands=cmds,
                scope=BotCommandScopeDefault(),
                language_code=lang_code,
            )
            if inspect.isawaitable(res):
                await res
            logger.info("Registered bot commands for Default scope (lang=%s)", lang_code or "default")
        except Exception as exc:
            logger.warning("Failed to register commands for Default scope (lang=%s): %s", lang_code, exc)
            all_success = False

    # 3. Register for Admin users (includes /admin command)
    admin_ids = []
    if config and getattr(config, "admin_ids", None):
        admin_ids = list(config.admin_ids)
    else:
        import os
        from config import parse_admin_ids
        admin_ids = list(parse_admin_ids(os.getenv("TELEGRAM_ADMIN_IDS", "")))

    for admin_id in admin_ids:
        try:
            admin_chat_id = int(admin_id)
            for lang_code, lang_key in languages:
                admin_cmds = get_bot_commands(lang=lang_key, is_admin=True)
                res = bot.set_my_commands(
                    commands=admin_cmds,
                    scope=BotCommandScopeChat(chat_id=admin_chat_id),
                    language_code=lang_code,
                )
                if inspect.isawaitable(res):
                    await res
            logger.info("Registered admin bot commands for admin_id=%s", admin_chat_id)
        except Exception as exc:
            logger.warning("Failed to register admin bot commands for admin %s: %s", admin_id, exc)

    return all_success


async def clear_bot_commands(bot: Any, config: Optional[Any] = None) -> bool:
    """
    Safely clears all registered bot commands across all scopes and language codes
    using Telegram Bot API's deleteMyCommands.

    Removing registered commands ensures that Telegram clients (especially Android v8.7+)
    suppress the blue 'Menu' text pill button on the message composer, and instead
    render the compact four-square Reply Keyboard toggle icon (⊞) for the persistent
    9-button ReplyKeyboardMarkup.

    Command handlers (/start, /menu, /help, /language, /cancel, /admin) remain registered
    and fully functional in Python application code.
    """
    import inspect

    languages = [None, "en", "bn", "zh"]
    all_success = True

    # 1. Clear for All Private Chats scope
    for lang_code in languages:
        try:
            res = bot.delete_my_commands(
                scope=BotCommandScopeAllPrivateChats(),
                language_code=lang_code,
            )
            if inspect.isawaitable(res):
                await res
            logger.info("Cleared bot commands for AllPrivateChats (lang=%s)", lang_code or "default")
        except Exception as exc:
            logger.warning("Failed to clear commands for AllPrivateChats (lang=%s): %s", lang_code, exc)
            all_success = False

    # 2. Clear for Default scope
    for lang_code in languages:
        try:
            res = bot.delete_my_commands(
                scope=BotCommandScopeDefault(),
                language_code=lang_code,
            )
            if inspect.isawaitable(res):
                await res
            logger.info("Cleared bot commands for Default scope (lang=%s)", lang_code or "default")
        except Exception as exc:
            logger.warning("Failed to clear commands for Default scope (lang=%s): %s", lang_code, exc)
            all_success = False

    # 3. Clear for Admin Chats (if any admin-specific scope was previously set)
    admin_ids = []
    if config and getattr(config, "admin_ids", None):
        admin_ids = list(config.admin_ids)
    else:
        import os
        from config import parse_admin_ids
        admin_ids = list(parse_admin_ids(os.getenv("TELEGRAM_ADMIN_IDS", "")))

    for admin_id in admin_ids:
        try:
            admin_chat_id = int(admin_id)
            for lang_code in languages:
                try:
                    res = bot.delete_my_commands(
                        scope=BotCommandScopeChat(chat_id=admin_chat_id),
                        language_code=lang_code,
                    )
                    if inspect.isawaitable(res):
                        await res
                except Exception as exc:
                    logger.warning(
                        "Failed to clear admin bot commands for admin %s (lang=%s): %s",
                        admin_id,
                        lang_code,
                        exc,
                    )
                    all_success = False
            logger.info("Cleared admin bot commands for admin_id=%s", admin_chat_id)
        except Exception as exc:
            logger.warning("Failed to clear admin bot commands for admin %s: %s", admin_id, exc)
            all_success = False

    return all_success


def get_admin_webapp_button(url: str, lang: str = "en") -> InlineKeyboardButton:
    """
    Builds the Telegram Mini App inline button for the Admin Control Center.
    Validates URL before constructing WebAppInfo.
    """
    val_url = validate_admin_webapp_url(url)
    if not val_url:
        raise ValueError(f"Invalid Admin WebApp URL: {url}")
    label = get_message("btn_admin_control_center", lang)
    if not label or label.startswith("[Missing"):
        label = "📊 Admin Control Center"
    return InlineKeyboardButton(label, web_app=WebAppInfo(url=val_url))


def get_admin_control_center_inline_keyboard(
    url: Optional[str],
    lang: str = "en",
) -> Optional[InlineKeyboardMarkup]:
    """
    Builds a standalone inline keyboard containing only the Admin Control Center WebApp button.
    Returns None if URL is invalid or missing.
    """
    val_url = validate_admin_webapp_url(url)
    if not val_url:
        return None
    return InlineKeyboardMarkup([[get_admin_webapp_button(val_url, lang)]])


def get_history_keyboard(lang: str = "bn") -> InlineKeyboardMarkup:
    """Builds inline keyboard for the History submenu (Payment History, Transaction History, Back to Main Menu)."""
    buttons = [
        [
            InlineKeyboardButton(get_message("btn_payment_history", lang), callback_data="menu:payment_history"),
            InlineKeyboardButton(get_message("btn_transaction_history", lang), callback_data="menu:transaction_history"),
        ],
        [
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_history_back_keyboard(lang: str = "bn") -> InlineKeyboardMarkup:
    """Navigation keyboard from history screens back to History hub or Main Menu."""
    buttons = [
        [
            InlineKeyboardButton("⬅️ " + get_message("btn_history", lang), callback_data="menu:history"),
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_help_rules_keyboard(lang: str = "bn") -> InlineKeyboardMarkup:
    """Builds inline keyboard for the Help & Rules submenu (Help & FAQ, Terms & Rules, Back to Main Menu)."""
    buttons = [
        [
            InlineKeyboardButton(get_message("btn_help_faq", lang), callback_data="menu:help_faq"),
            InlineKeyboardButton(get_message("btn_terms_rules", lang), callback_data="menu:terms_rules"),
        ],
        [
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_help_rules_back_keyboard(lang: str = "bn") -> InlineKeyboardMarkup:
    """Navigation keyboard from help/terms screens back to Help & Rules hub or Main Menu."""
    buttons = [
        [
            InlineKeyboardButton("⬅️ " + get_message("btn_help_rules", lang), callback_data="menu:help_rules"),
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


LANGUAGE_OPTIONS = [
    ("bn", "বাংলা 🇧🇩"),
    ("en", "English 🇺🇸"),
    ("hi", "हिन्दी 🇮🇳"),
    ("ar", "العربية 🇸🇦"),
    ("ur", "اردو 🇵🇰"),
    ("es", "Español 🇪🇸"),
    ("fr", "Français 🇫🇷"),
    ("pt", "Português 🇵🇹"),
    ("ru", "Русский 🇷🇺"),
    ("zh", "简体中文 🇨🇳"),
]


def get_language_keyboard(current_lang: str = "bn", is_onboarding: bool = False) -> InlineKeyboardMarkup:
    """Builds inline keyboard for language switching supporting 10 languages."""
    buttons = []
    for i in range(0, len(LANGUAGE_OPTIONS), 2):
        row = []
        code1, label1 = LANGUAGE_OPTIONS[i]
        tag1 = f"{label1} ✓" if (code1 == current_lang and not is_onboarding) else label1
        row.append(InlineKeyboardButton(tag1, callback_data=f"lang:set:{code1}"))

        if i + 1 < len(LANGUAGE_OPTIONS):
            code2, label2 = LANGUAGE_OPTIONS[i + 1]
            tag2 = f"{label2} ✓" if (code2 == current_lang and not is_onboarding) else label2
            row.append(InlineKeyboardButton(tag2, callback_data=f"lang:set:{code2}"))
        buttons.append(row)

    if not is_onboarding:
        buttons.append([
            InlineKeyboardButton(get_message("btn_main_menu", current_lang), callback_data="menu:main"),
        ])

    return InlineKeyboardMarkup(buttons)


def get_back_to_menu_keyboard(lang: str = "bn") -> InlineKeyboardMarkup:
    """Single 'Back to Main Menu' button."""
    buttons = [
        [
            InlineKeyboardButton(get_message("btn_main_menu", lang), callback_data="menu:main"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_file_dispute_keyboard(order_code: str, lang: str = "en") -> InlineKeyboardMarkup:
    """Builds inline keyboard allowing a user to file a dispute on a rejected or expired order."""
    btn_text = get_message("btn_file_dispute", lang)
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(btn_text, callback_data=f"dispute:order:{order_code}")],
    ])


def get_bank_account_manage_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds inline keyboard for managing an existing saved bank account."""
    buttons = [
        [
            InlineKeyboardButton("🗑️ Delete Bank Account", callback_data="bank:delete_prompt"),
        ],
        [
            InlineKeyboardButton("⬅️ Back to Payment Methods", callback_data="pay_method:menu"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_bank_delete_confirm_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds confirmation inline keyboard for deleting bank account."""
    buttons = [
        [
            InlineKeyboardButton("🗑️ Yes, Delete", callback_data="bank:confirm_delete"),
            InlineKeyboardButton("❌ No, Cancel", callback_data="bank:view"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_bank_confirm_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds confirmation inline keyboard for saving new bank account."""
    buttons = [
        [
            InlineKeyboardButton("✅ Confirm", callback_data="bank:confirm_save"),
            InlineKeyboardButton("❌ Cancel", callback_data="bank:cancel"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_bank_cancel_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds single Cancel button for multi-step bank registration."""
    buttons = [
        [
            InlineKeyboardButton("❌ Cancel", callback_data="bank:cancel"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_cellfin_account_manage_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds inline keyboard for managing an existing saved CellFin account."""
    del_label = "🗑️ Delete CellFin (IBBL)"
    edit_label = "✏️ Update CellFin (IBBL)"
    back_label = "⬅️ Back to Payment Methods"
    buttons = [
        [
            InlineKeyboardButton(edit_label, callback_data="cellfin:start_add"),
            InlineKeyboardButton(del_label, callback_data="cellfin:delete_prompt"),
        ],
        [
            InlineKeyboardButton(back_label, callback_data="pay_method:menu"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_cellfin_delete_confirm_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds confirmation inline keyboard for deleting CellFin account."""
    yes_label = "🗑️ Yes, Delete"
    no_label = "❌ No, Cancel"
    buttons = [
        [
            InlineKeyboardButton(yes_label, callback_data="cellfin:confirm_delete"),
            InlineKeyboardButton(no_label, callback_data="cellfin:view"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_cellfin_cancel_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds single Cancel button for CellFin registration."""
    cancel_label = "❌ Cancel"
    buttons = [
        [
            InlineKeyboardButton(cancel_label, callback_data="cellfin:cancel"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_channel_join_keyboard(
    channel_url: str = DEFAULT_OFFICIAL_CHANNEL_URL,
    lang: str = "en",
) -> InlineKeyboardMarkup:
    """
    Builds the 2-button inline keyboard for mandatory official channel join:
    1. 📢 Join Official Channel (URL button)
    2. ✅ I've Joined (Callback button: verify_channel_join)
    """
    buttons = [
        [
            InlineKeyboardButton(get_message("btn_join_channel", lang), url=channel_url),
        ],
        [
            InlineKeyboardButton(get_message("btn_joined_verify", lang), callback_data="verify_channel_join"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_gpc_screenshot_keyboard(lang: str = "en", count: int = 0) -> InlineKeyboardMarkup:
    """
    Builds the inline keyboard for GPC receipt screenshot management:
    - ➕ Add Another Screenshot
    - 🗑️ Remove Last Screenshot & 📋 Review Screenshots (when count > 0)
    - ✅ Submit for Verification
    - ❌ Cancel
    """
    buttons = [
        [
            InlineKeyboardButton(get_message("btn_add_another_screenshot", lang), callback_data="gpc_scr:add"),
        ],
    ]
    if count > 0:
        buttons.append([
            InlineKeyboardButton(get_message("btn_remove_last_screenshot", lang), callback_data="gpc_scr:remove_last"),
            InlineKeyboardButton(get_message("btn_review_screenshots", lang), callback_data="gpc_scr:review"),
        ])
    buttons.append([
        InlineKeyboardButton(get_message("btn_submit_for_verification", lang), callback_data="gpc_scr:submit"),
    ])
    buttons.append([
        InlineKeyboardButton(get_message("btn_cancel", lang), callback_data="gpc_scr:cancel"),
    ])
    return InlineKeyboardMarkup(buttons)
