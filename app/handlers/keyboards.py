"""
Inline keyboard builders for PlayOrderBot.
Provides complete bilingual layouts for user features.
"""

from typing import Dict, Any, List, Optional
import logging
from telegram import (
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
        is_persistent=True,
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
) -> InlineKeyboardMarkup:
    """Builds inline keyboard for Payment Method management."""
    buttons = [
        [
            InlineKeyboardButton("✏️ Edit bKash" if has_bkash else "➕ Add bKash", callback_data="pay_method:bkash"),
            InlineKeyboardButton("✏️ Edit Nagad" if has_nagad else "➕ Add Nagad", callback_data="pay_method:nagad"),
        ],
        [
            InlineKeyboardButton("✏️ Edit Bank" if has_bank else "➕ Add Bank", callback_data="pay_method:bank"),
            InlineKeyboardButton("✏️ Edit Binance" if has_binance else "➕ Add Binance", callback_data="pay_method:binance"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_withdraw_methods_selection_keyboard(
    saved_methods: Dict[str, bool],
    lang: str = "en",
) -> InlineKeyboardMarkup:
    """
    Builds keyboard displaying ONLY saved active payment methods for withdrawal.
    CellFin is strictly excluded from active payment methods.
    """
    buttons = []
    active_methods = [
        ("bkash", "bKash"),
        ("nagad", "Nagad"),
        ("bank", "Bank"),
        ("binance", "Binance"),
    ]
    row = []
    for key, label in active_methods:
        if saved_methods.get(key):
            row.append(InlineKeyboardButton(label, callback_data=f"withdraw_select:{key}"))
            if len(row) == 2:
                buttons.append(row)
                row = []
    if row:
        buttons.append(row)

    cancel_label = "❌ Cancel" if lang == "en" else "❌ বাতিল"
    buttons.append([InlineKeyboardButton(cancel_label, callback_data="withdraw_cancel")])
    return InlineKeyboardMarkup(buttons)


def get_withdraw_confirmation_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds keyboard for final withdrawal confirmation."""
    confirm_label = "✅ Confirm Withdrawal" if lang == "en" else "✅ উত্তোলন নিশ্চিত করুন"
    cancel_label = "❌ Cancel" if lang == "en" else "❌ বাতিল"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(confirm_label, callback_data="withdraw_confirm"),
            InlineKeyboardButton(cancel_label, callback_data="withdraw_cancel"),
        ]
    ])


def get_payment_history_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds inline keyboard for Payment History (PDF or last 5)."""
    buttons = [
        [
            InlineKeyboardButton("📄 All Payments (PDF)", callback_data="pay_history:pdf"),
            InlineKeyboardButton("🕒 Last 5 Payments", callback_data="pay_history:last5"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def get_help_tutorial_keyboard(lang: str = "en") -> InlineKeyboardMarkup:
    """Builds inline keyboard for Help tutorials."""
    buttons = [
        [
            InlineKeyboardButton("🎬 Tutorial #1", callback_data="help:tut1"),
            InlineKeyboardButton("🎬 Tutorial #11", callback_data="help:tut11"),
        ],
    ]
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
    - Normal Users / Invalid URL: Configures MenuButtonCommands(), ensuring non-admins never see Admin Panel.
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
                "configure_chat_menu_button: admin_webapp_url is missing or invalid (%r); falling back to MenuButtonCommands",
                admin_url,
            )
            button = MenuButtonCommands()
    else:
        button = MenuButtonCommands()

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
    Sets the global default menu button to MenuButtonCommands() for all users.
    Guarantees that the Admin WebApp is never exposed globally.
    """
    try:
        import inspect
        res = bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        if inspect.isawaitable(res):
            await res
        logger.info("Successfully configured global default menu button (MenuButtonCommands).")
        return True
    except Exception as exc:
        logger.warning("Failed to configure global default menu button: %s", exc)
        return False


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
