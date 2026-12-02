"""
Multilingual (10 Languages) localization strings.

Supported languages:
- bn: Bengali (বাংলা)
- en: English
- hi: Hindi (हिन्दी)
- ar: Arabic (العربية)
- ur: Urdu (اردو)
- es: Spanish (Español)
- fr: French (Français)
- pt: Portuguese (Português)
- ru: Russian (Русский)
- zh: Simplified Chinese (简体中文)
"""

from typing import Any, Dict

SUPPORTED_LANGUAGES = ["bn", "en", "hi", "ar", "ur", "es", "fr", "pt", "ru", "zh"]

MESSAGES: Dict[str, Dict[str, str]] = {
    # =========================================================================
    # BENGALI (বাংলা)
    # =========================================================================
    "bn": {
        "btn_main_menu": "🏠 প্রধান মেনু",
        "btn_back": "⬅️ পেছনে যান",
        "btn_cancel": "❌ বাতিল করুন",
        "btn_confirm": "✅ নিশ্চিত করুন",
        "btn_refresh": "🔄 রিফ্রেশ",

        "btn_submit_order": "📤 অর্ডার জমা দিন",
        "btn_my_orders": "📋 আমার অর্ডার",
        "btn_my_balance": "💰 আমার ব্যালান্স",
        "btn_withdraw": "💸 টাকা উত্তোলন",
        "btn_payment_history": "💳 পেমেন্ট ইতিহাস",
        "btn_transaction_history": "📜 লেনদেনের ইতিহাস",
        "btn_my_profile": "👤 আমার প্রোফাইল",
        "btn_rewards_rates": "🏷️ রিওয়ার্ড ও রেট",
        "btn_change_language": "🌐 ভাষা পরিবর্তন",
        "btn_help_faq": "❓ সাহায্য ও FAQ",
        "btn_terms_rules": "📜 নিয়মাবলি ও শর্ত",
        "btn_contact_support": "📞 সাপোর্ট",
        "btn_payment_method": "📱 পেমেন্ট মাধ্যম",
        "btn_notification_settings": "🔔 নোটিফিকেশন সেটিংস",
        "btn_withdrawal_history": "📑 উত্তোলন ইতিহাস",
        "btn_refer_earn": "🎁 রেফার ও ইনকাম",
        "btn_history": "📜 ইতিহাস",
        "btn_contact_admin": "📞 অ্যাডমিন যোগাযোগ",
        "btn_help_rules": "ℹ️ সাহায্য ও নিয়মাবলি",
        "btn_withdraw_methods": "💳 উত্তোলন মাধ্যম",
        "btn_join_channel": "📢 Join Official Channel",
        "btn_joined_verify": "✅ I've Joined",
        "btn_add_another_screenshot": "➕ আরও স্ক্রিনশট যুক্ত করুন",
        "btn_remove_last_screenshot": "🗑️ শেষটি মুছুন",
        "btn_review_screenshots": "📋 স্ক্রিনশট দেখুন",
        "btn_submit_for_verification": "✅ ভেরিফিকেশনের জন্য জমা দিন",

        "channel_join_required": (
            "📢 **Join Our Official Channel**\n\n"
            "Please join our official Telegram channel to use this bot.\n\n"
            "(বটটি ব্যবহার করতে অনুগ্রহ করে আমাদের অফিসিয়াল টেলিগ্রাম চ্যানেলে যুক্ত হোন।)"
        ),
        "channel_not_joined_alert": "❌ You have not joined {channel_username} yet!\n\nPlease join the official channel first, then tap '✅ I\'ve Joined'.",
        "channel_joined_success_alert": "✅ Channel membership verified! Welcome to {bot_name}.",
        "channel_joined_success": "✅ **Channel Membership Verified!**\n\nWelcome to {bot_name}. You now have full access.",
        "channel_verify_error": "⚠️ Network error while verifying membership. Please try again shortly.",
        "channel_config_error": "⚠️ Channel configuration error. Please contact the administrator.",

        "onboarding_payment_method_required": (
            "⚙️ **Payment Method Setup Required**\n\n"
            "Welcome to **{bot_name}**! Channel membership has been verified.\n\n"
            "Before accessing the main menu and submitting orders, please set up at least one withdrawal payment method so your rewards can be disbursed securely.\n\n"
            "👇 **Select a payment method below to configure:**"
        ),
        "onboarding_payment_method_success": (
            "🎉 **Payment Method Configured Successfully!**\n\n"
            "Your payout information has been securely saved.\n\n"
            "Welcome aboard to **{bot_name}**! You now have full access to submit orders and manage your account."
        ),

        "onboarding_welcome": (
            "👋 **{bot_name}-এ আপনাকে স্বাগতম!**\n\n"
            "অনুগ্রহ করে এগিয়ে যেতে আপনার পছন্দের ভাষা নির্বাচন করুন:\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 অনুগ্রহ করে আপনার পছন্দের ভাষা নির্বাচন করুন:\nPlease select your preferred language:",
        "language_changed": "✅ ভাষা সফলভাবে বাংলায় পরিবর্তন করা হয়েছে।",

        "btn_admin_control_center": "📊 অ্যাডমিন কন্ট্রোল সেন্টার",
        "btn_admin_dashboard": "📊 ড্যাশবোর্ড",
        "btn_admin_review_orders": "🔎 অর্ডার রিভিউ",
        "btn_admin_manage_users": "👥 ইউজার ব্যবস্থাপনা",
        "btn_admin_manage_payouts": "💸 পে-আউট ব্যবস্থাপনা",
        "btn_admin_rates_rewards": "⚙️ রেট ও রিওয়ার্ড",
        "btn_admin_reports": "📈 রিপোর্ট ও পরিসংখ্যান",
        "btn_admin_audit_logs": "📜 অডিট লগস",
        "btn_admin_bot_settings": "🛠️ বট সেটিংস",
        "btn_admin_pending_queue": "⏳ পেন্ডিং কিউ",
        "btn_admin_block_user": "🚫 ইউজার ব্লক/আনব্লক",
        "btn_admin_maintenance_mode": "🚧 মেইনটেন্যান্স মোড",
        "btn_admin_announcements": "📢 নোটিশ তৈরি",
        "btn_admin_seller_stats": "📊 সেলার পরিসংখ্যান",
        "btn_admin_export_reports": "📥 রিপোর্ট এক্সপোর্ট",
        "btn_admin_broadcast": "📨 সার্বজনীন বার্তা",
        "btn_admin_support_tickets": "🎫 সাপোর্ট টিকিট",
        "btn_admin_disputes": "⚖️ বিরোধ নিষ্পত্তি",
        "btn_admin_verify_user": "🛡️ ইউজার ভেরিফাই",
        "btn_admin_commissions": "💰 কমিশন ও ফি",
        "btn_admin_system_health": "🩺 সিস্টেম স্বাস্থ্য",
        "btn_admin_exit": "🚪 অ্যাডমিন প্যানেল বন্ধ",
        "btn_admin_broadcast_compose": "✍️ নতুন বার্তা লিখুন",
        "btn_admin_broadcast_confirm": "✅ নিশ্চিত করে পাঠান",
        "btn_admin_broadcast_cancel": "❌ বাতিল করুন",
        "admin_dashboard_text": (
            "🛡️ **অ্যাডমিন কন্ট্রোল সেন্টার (Admin Dashboard)**\n\n"
            "• মোট নিবন্ধিত ইউজার: **{total_users}**\n"
            "• রিভিউয়ের জন্য পেন্ডিং অর্ডার: **{pending_orders}** টি\n"
            "• পেন্ডিং পে-আউট রিকোয়েস্ট: **{pending_payouts}** টি\n"
            "• সিস্টেম মোট প্রদত্ত রিওয়ার্ড: {total_credited_bdt} টাকা\n"
            "• সিস্টেম মোট পরিশোধিত ক্যাশ: {total_paid_bdt} টাকা\n"
            "• মেইনটেন্যান্স মোড: **{maintenance}**"
        ),
        "admin_access_denied": "⛔ দুঃখিত, এই প্যানেলটি শুধুমাত্র অনুমোদিত অ্যাডমিনিস্ট্রেটরদের জন্য সংরক্ষিত।",
        "admin_broadcast_prompt": "📢 **অ্যাডমিন ব্রডকাস্ট কম্পোজ**\n\nসব নিবন্ধিত ব্যবহারকারীদের কাছে যে বার্তা পাঠাতে চান তা লিখুন।\n\nবাতিল করতে /cancel লিখুন।",
        "admin_broadcast_preview": "📢 **ব্রডকাস্ট বার্তার প্রিভিউ:**\n\n---\n{text}\n---\n\n👥 **প্রাপক:** সকল সক্রিয় ব্যবহারকারী\n⚠️ **নিশ্চিতকরণ:** আপনি কি এই বার্তাটি সবাইকে পাঠাতে চান?",
        "admin_broadcast_sent": "✅ **ব্রডকাস্ট সফলভাবে সম্পন্ন হয়েছে!**\n\n📤 পাঠানো হয়েছে: `{sent_count}`\n❌ ব্যর্থ: `{failed_count}`\n👥 মোট টার্গেট: `{total_count}`",
        "admin_broadcast_cancelled": "❌ ব্রডকাস্ট বাতিল করা হয়েছে।",


        "welcome": (
            "স্বাগতম, {name}! 👋\n\n"
            "**{bot_name}**-এ আপনাকে স্বাগতম। এখানে আপনি গুগল প্লে অর্ডারের তথ্য পর্যালোচনার জন্য "
            "নিরাপদে জমা দিতে পারেন এবং অনুমোদিত রিওয়ার্ড বিকাশ বা নগদে উত্তোলন করতে পারেন।\n\n"
            "নিচের মেনু থেকে আপনার কাঙ্ক্ষিত অপশন বেছে নিন:"
        ),
        "menu_header": "📋 **প্রধান মেনু (Main Menu)**\n\nদয়া করে একটি অপশন নির্বাচন করুন:",

        "profile_no_payment_methods": "💳 এখনও কোনো পেমেন্ট মাধ্যম যুক্ত করা হয়নি।\n\n➕ প্রোফাইল সেটিংস থেকে পেমেন্ট মাধ্যম যুক্ত করুন।",
        "profile_card": (
            "👤 Name: {user_name}\n"
            "🆔 Telegram ID: {telegram_id}\n"
            "💱 Rates: GPC {gpc_rate} BDT / Coupon {coupon_rate} BDT (per 1)\n"
            "Username: {username_display}\n\n"
            "✅ Available:\n"
            "• GPC: {gpc_balance}\n"
            "• Coupon: {coupon_balance}\n"
            "• Total: {total_balance} BDT\n\n"
            "Use Withdraw Balance option from menu to get payment.\n\n"
            "↩️ Refunded (deducted after a refund):\n"
            "• GPC: {refunded_gpc}\n"
            "• Coupon: {refunded_coupon}"
            "{payment_methods_section}"
        ),
        "balance_card": (
            "💰 **আমার অ্যাকাউন্টের ব্যালান্স**\n\n"
            "• বর্তমান উপলব্ধ ব্যালান্স: **{available_bdt} টাকা**\n"
            "• পর্যালোচনায় সংরক্ষিত: {reserved_bdt} টাকা\n"
            "• সর্বমোট অর্জিত রিওয়ার্ড: {lifetime_credited_bdt} টাকা\n"
            "• সর্বমোট গৃহীত পে-আউট: {lifetime_paid_bdt} টাকা\n\n"
            "ℹ️ *ন্যূনতম উত্তোলন সীমা:* {min_payout_bdt} টাকা"
        ),
        "rewards_rates_card": (
            "🏷️ **রিওয়ার্ড ও এক্সচেঞ্জ রেট নীতি**\n\n"
            "📋 **বর্তমান রেট সমূহ (Current Rates):**\n\n"
            "**🎫 কুপন রেট (Coupon Rates):**\n"
            "• USD কুপন: প্রতি ১ USD তে **{rate_coupon_usd} টাকা**\n"
            "• HKD কুপন: প্রতি ৮ HKD তে **{rate_coupon_hkd} টাকা**\n"
            "• CHF কুপন: প্রতি ১ CHF তে **{rate_coupon_chf} টাকা**\n"
            "• SAR কুপন: প্রতি ৪ SAR তে **{rate_coupon_sar} টাকা**\n"
            "• EUR কুপন: প্রতি ১.০৯ EUR তে **{rate_coupon_eur} টাকা**\n"
            "• JPY কুপন: প্রতি ১০০ JPY তে **{rate_coupon_jpy} টাকা**\n"
            "• AUD কুপন: প্রতি ১.৪ AUD তে **{rate_coupon_aud} টাকা**\n"
            "• GBP কুপন: প্রতি ১ GBP তে **{rate_coupon_gbp} টাকা**\n\n"
            "**🎮 GPC রেট (ম্যানুয়াল ভেরিফিকেশন):**\n"
            "• USA GPC (USD): প্রতি ১ USD তে **{rate_usa_gpc_usd} টাকা**\n"
            "• HK GPC (HKD): প্রতি ৮ HKD তে **{rate_hk_gpc_hkd} টাকা**\n"
            "• CHF GPC (CHF): প্রতি ১ CHF তে **{rate_chf_gpc_chf} টাকা**\n"
            "• Saudi GPC (SAR): প্রতি ৪ SAR তে **{rate_sar_gpc_sar} টাকা**\n"
            "• Euro GPC (EUR): প্রতি ১.০৯ EUR তে **{rate_eur_gpc_eur} টাকা**\n"
            "• Japan GPC (JPY): প্রতি ১০০ JPY তে **{rate_jpy_gpc_jpy} টাকা**\n"
            "• Australia GPC (AUD): প্রতি ১.৪ AUD তে **{rate_aud_gpc_aud} টাকা**\n"
            "• UK GPC (GBP): প্রতি ১ GBP তে **{rate_uk_gpc_gbp} টাকা**\n\n"
            "• ন্যূনতম উত্তোলনযোগ্য পরিমাণ: **{min_payout_bdt} টাকা**\n"
            "• প্রসেসিং ফি: {commission}%\n\n"
            "⚠️ *সতর্কতা:* শুধুমাত্র প্রকৃত অর্ডারের জন্য রিওয়ার্ড প্রযোজ্য। "
            "GPC অর্ডারগুলো অ্যাডমিন দ্বারা ম্যানুয়াল ভেরিফিকেশনের পর অনুমোদিত হয়।"
        ),
        "refer_earn_card": (
            "🎁 **রেফারেল প্রোগ্রাম (Refer & Earn)**\n\n"
            "আপনার বন্ধুদের আমাদের বট ব্যবহারে আমন্ত্রণ জানান এবং অতিরিক্ত আয় করুন!\n\n"
            "🔗 **আপনার ইউনিক রেফারেল লিংক:**\n`{referral_link}`\n\n"
            "• আপনার রেফারেলে যুক্ত হয়েছেন: **{referrals_count} জন**\n"
            "• প্রতিটি সক্রিয় বন্ধুর প্রথম সফল অর্ডারে বোনাস যোগ হবে।"
        ),
        "payment_method_card": (
            "📱 **পেমেন্ট মাধ্যম কনফিগারেশন**\n\n"
            "উত্তোলনের জন্য আপনার ব্যক্তিগত মোবাইল ওয়ালেট যুক্ত করুন:\n\n"
            "• বর্তমান মাধ্যম: **{method}**\n"
            "• ওয়ালেট নম্বর: `{wallet_number}`\n\n"
            "পরিবর্তন করতে নিচের বোতামে চাপুন:"
        ),
        "notification_settings_card": (
            "🔔 **নোটিফিকেশন সেটিংস**\n\n"
            "অর্ডার রিভিউ, পেমেন্ট স্ট্যাটাস এবং সিস্টেম আপডেটের অ্যালার্ট পরিচালনা করুন:\n\n"
            "• বর্তমান অবস্থা: **{status}**"
        ),
        "help_faq_text": (
            "❓ **সহায়তা ও সাধারণ জিজ্ঞাসা (FAQ)**\n\n"
            "**১. অর্ডার কিভাবে জমা দেব?**\n"
            "প্রধান মেনু থেকে 'অর্ডার জমা দিন' চাপুন এবং নির্দেশ অনুযায়ী অ্যাপের নাম, গুগল প্লে অর্ডার আইডি ও বিবরণ দিন।\n\n"
            "**২. অর্ডারের রিওয়ার্ড কখন পাব?**\n"
            "অ্যাডমিন ম্যানুয়ালি তথ্য যাচাই করার পর অর্ডার অ্যাপ্রুভ হলে সাথে সাথে আপনার ব্যালেন্সে টাকা যুক্ত হবে।\n\n"
            "**৩. টাকা কিভাবে তুলব?**\n"
            "আপনার ব্যালেন্স ন্যূনতম সীমার বেশি হলে 'টাকা উত্তোলন' চেপে বিকাশ বা নগদে রিকোয়েস্ট পাঠান।"
        ),
        "terms_rules_text": (
            "📜 **ব্যবহারের নিয়মাবলি ও শর্তাবলি (Terms & Rules)**\n\n"
            "১. **গোপনীয়তা:** পাসওয়ার্ড, ওটিপি, ক্রেডিট কার্ড বা ব্যক্তিগত পিন কখনো শেয়ার করবেন না।\n"
            "২. **সততা:** একটি অর্ডার কেবল একবারই জমা দেওয়া যাবে। ডুপ্লিকেট বা ভুয়া আইডি জমা দেওয়া শাস্তিযোগ্য অপরাধ।\n"
            "৩. **যাচাইয়ের প্রকৃতি:** সমস্ত অর্ডার ম্যানুয়াল রিভিউ অনুযায়ী অনুমোদিত হয়; গুগল সরাসরি থার্ড-পার্টি অর্ডার ভেরিফাই করে না।\n"
            "৪. **অর্থপ্রদান:** অনুমোদন সাপেক্ষে ২৪-৭২ ঘণ্টার মধ্যে বিকাশ/নগদে ম্যানুয়ালি অর্থ পাঠানো হয়।"
        ),
        "support_text": (
            "📞 **সহায়তা ও যোগাযোগ (Contact Support)**\n\n"
            "যেকোনো প্রশ্ন, অভিযোগ বা তদন্তের জন্য অ্যাডমিন টিমের সাথে যোগাযোগ করুন:\n\n"
            "• টেলিগ্রাম সাপোর্ট: [@popshotadmin](https://t.me/popshotadmin)\n"
            "• হেল্পডেস্ক সময়: প্রতিদিন সকাল ১০টা থেকে রাত ১০টা পর্যন্ত"
        ),
        "history_menu_text": (
            "📜 **ইতিহাস হাব (History)**\n\n"
            "আপনি কোন হিস্ট্রি দেখতে চান তা নিচের অপশন থেকে নির্বাচন করুন:"
        ),
        "help_rules_menu_text": (
            "ℹ️ **সাহায্য ও প্ল্যাটফর্ম নিয়মাবলি (Help & Rules)**\n\n"
            "সহায়তা পেতে বা প্ল্যাটফর্মের নিয়মাবলি জানতে নিচের অপশনটি বেছে নিন:"
        ),
        "withdraw_methods_info": (
            "💳 **সমর্থিত উত্তোলন মাধ্যম সমূহ (Withdrawal Methods)**\n\n"
            "{bot_name}-এ অনুমোদিত ব্যালান্স উত্তোলনের জন্য নিচের ৪টি মাধ্যম সমর্থিত:\n\n"
            "১. **বিকাশ (bKash) 📱**\n"
            "• প্রয়োজনীয় তথ্য: ১১ ডিজিটের পার্সোনাল বিকাশ মোবাইল নম্বর (যেমন: `01XXXXXXXXX`)।\n"
            "• অ্যাকাউন্টের ধরন: শুধুমাত্র পার্সোনাল অ্যাকাউন্ট (এজেন্ট বা মার্চেন্ট নম্বর সমর্থিত নয়)।\n"
            "• মুদ্রা: BDT (বাংলাদেশি টাকা)।\n\n"
            "২. **নগদ (Nagad) 📱**\n"
            "• প্রয়োজনীয় তথ্য: ১১ ডিজিটের পার্সোনাল নগদ মোবাইল নম্বর (যেমন: `01XXXXXXXXX`)।\n"
            "• অ্যাকাউন্টের ধরন: শুধুমাত্র পার্সোনাল অ্যাকাউন্ট (এজেন্ট বা মার্চেন্ট নম্বর সমর্থিত নয়)।\n"
            "• মুদ্রা: BDT (বাংলাদেশি টাকা)।\n\n"
            "৩. **Binance UID ⭐ প্রিফার্ড**\n"
            "• প্রয়োজনীয় তথ্য: বাইন্যান্সের নিউমেরিক ইউজার আইডি (UID) এবং বাইন্যান্স ইউজারনেম।\n"
            "• উত্তোলনের নিয়ম: পেন্ডিং পেমেন্ট থেকে প্রতি ১ USDT এর জন্য {binance_rate} BDT হিসাবে প্রদান।\n"
            "• সুবিধা: বাইন্যান্স পে-এর মাধ্যমে দ্রুত ও জিরো ফি-তে সরাসরি ট্রান্সফার।\n\n"
            "৪. **USDT BEP20 💎 (BNB Smart Chain)**\n"
            "• প্রয়োজনীয় তথ্য: BEP20 সাপোর্টেড USDT ডিপোজিট ওয়ালেট অ্যাড্রেস (`0x...` দিয়ে শুরু)।\n"
            "• ⚠️ **জরুরি নেটওয়ার্ক সতর্কতা (STRICT NETWORK REQUIREMENT):**\n"
            "  - নেটওয়ার্ক: **শুধুমাত্র BEP20 (BNB Smart Chain / BSC)** সমর্থিত।\n"
            "  - **TRC20 (Tron) বা ERC20 (Ethereum) কোনোভাবেই সমর্থিত নয়।**\n"
            "  - ভুল নেটওয়ার্কের (TRC20 বা ERC20) অ্যাড্রেস প্রদান করলে তহবিল স্থায়ীভাবে নষ্ট হয়ে যাবে এবং কোনোভাবেই উদ্ধার করা সম্ভব হবে না।\n\n"
            "ℹ️ *বিশেষ দ্রষ্টব্য: এটি শুধুমাত্র তথ্য প্রদর্শনের জন্য। ব্যালান্স উত্তোলনের জন্য প্রধান মেনু থেকে **টাকা উত্তোলন (Withdraw)** বাটন ব্যবহার করুন।*"
        ),

        "submit_order_intro": (
            "📤 **নতুন অর্ডার জমা দিন (Step 1/4)**\n\n"
            "দয়া করে টার্গেট অ্যাপ্লিকেশনের নাম অথবা প্যাকেজ নাম লিখুন (যেমন: `com.example.app`):"
        ),
        "submit_order_prompt_id": (
            "📝 **Submit Google Play Order ID**\n\n"
            "Please enter your Google Play Order ID (e.g. `GPA.1234-5678-9012-34567`):"
        ),
        "submit_order_invalid_id": (
            "❌ **অকার্যকর অর্ডার আইডি ফরম্যাট!**\n\n"
            "অনুগ্রহ করে সঠিক গুগল প্লে অর্ডার আইডি ফরম্যাটে লিখুন (যেমন: `GPA.1234-5678-9012-34567`):"
        ),
        "submit_order_confirm_prompt": (
            "📋 **অর্ডার জমা দেওয়ার পূর্বরূপ**\n\n"
            "• অর্ডার আইডি: `{order_id}`\n\n"
            "স্বয়ংক্রিয়ভাবে গুগল প্লে থেকে যাচাই ও জমা দিতে নিচের **নিশ্চিত করুন** বোতামে চাপুন:"
        ),
        "submit_order_prompt_desc": (
            "🛍️ **প্রোডাক্ট বিবরণ ও আনুমানিক ক্রয়ের তারিখ (Step 3/4)**\n\n"
            "প্রোডাক্টের নাম বা ইন-অ্যাপ পারচেজের বিবরণ এবং তারিখ লিখুন:"
        ),
        "submit_order_prompt_confirm": (
            "📋 **জমা দেওয়ার পূর্বরূপ (Step 4/4)**\n\n"
            "• প্যাকেজ: `{package}`\n"
            "• অর্ডার আইডি: `{order_id}`\n"
            "• বিবরণ: {desc}\n\n"
            "⚠️ *ঘোষণা:* আমি ঘোষণা করছি যে আমি এই তথ্য জমা দিতে সম্পূর্ণ অনুমোদিত।\n\n"
            "তথ্য নিশ্চিত করে জমা দিতে নিচের বাটনে চাপুন:"
        ),
        "btn_skip": "⏭️ Skip",
        "submit_order_prompt_sku": (
            "🏷️ **Product SKU / Product ID**\n\n"
            "Enter the in-app product SKU/ID configured in Google Play Console (e.g. `toolkit_pro_lifetime`):"
        ),
        "submit_order_prompt_token": (
            "🔑 **Google Play Purchase Token**\n\n"
            "Enter the Google Play Purchase Token for instant automated verification.\n"
            "To submit for manual administrative review, tap the **Skip** button below:"
        ),
        "order_verified_success": (
            "🎉 **Purchase Successfully Verified & Approved!**\n\n"
            "• Order Tracking Code: `{order_code}`\n"
            "• Verification: ✅ `GOOGLE_API_CONFIRMED`\n"
            "• Reward Credited: **{reward_bdt} BDT** (Added to your balance)\n\n"
            "Purchase was authoritatively confirmed by official Google Play Developer API."
        ),
        "order_rejected_api": (
            "❌ **Verification Failed**\n\n"
            "Google Play Developer API reported this purchase token as invalid or canceled. "
            "The submission has been rejected and no reward was credited."
        ),
        "order_expired": (
            "❌ Order Expired\n\n"
            "Purchase Date: {purchase_date}\n"
            "Expiration Date: {expiration_date}\n\n"
            "This Google Play order is older than the allowed 30-day period and cannot be accepted."
        ),
        "order_before_today_2pm_bst": (
            "❌ Order Not Accepted (Before Dec 2, 2026 2:00 PM BST Cutoff)\n\n"
            "• Purchase Time: {purchase_time_bst}\n"
            "• Required Cutoff: Dec 2, 2026 at 2:00 PM BST (2026-12-02 14:00:00 Asia/Dhaka)\n\n"
            "Orders purchased before December 2, 2026 at 2:00 PM BST are not accepted. "
            "Only orders purchased from December 2, 2026 at 2:00 PM BST onward are accepted."
        ),
        "order_pending_api": (
            "⏳ **Purchase is Pending**\n\n"
            "Google Play reported that this purchase payment has not finalized yet. "
            "Your order is securely saved and will be processed once finalized."
        ),
        "order_duplicate_token_error": (
            "⛔ **Used Purchase Token Detected!**\n\n"
            "This Google Play Purchase Token has already been redeemed in our system. "
            "Replaying or reusing tokens is strictly prohibited."
        ),
        "order_submitted_success": (
            "✅ **অর্ডার সফলভাবে জমা হয়েছে!**\n\n"
            "• রেফারেন্স ট্র্যাকিং কোড: `{order_code}`\n"
            "• বর্তমান অবস্থা: ⏳ `PENDING_REVIEW` (পর্যালোচনায় রয়েছে)\n\n"
            "অ্যাডমিন টিম অর্ডারটি যাচাই করার পর আপনাকে ফলাফল জানিয়ে দেওয়া হবে।"
        ),
        "order_duplicate_error": (
            "⛔ **ডুপ্লিকেট অর্ডার শনাক্ত হয়েছে!**\n\n"
            "অর্ডার আইডি `{order_id}` ইতোমধ্যে আমাদের সিস্টেমে পূর্বে জমা দেওয়া হয়েছে। "
            "একই অর্ডার বারবার জমা দেওয়া অনুমোদিত নয়।"
        ),

        "withdraw_intro": (
            "💸 **টাকা উত্তোলন ফরম**\n\n"
            "• বর্তমান উপলব্ধ ব্যালান্স: **{available_bdt} টাকা**\n"
            "• ন্যূনতম উত্তোলন সীমা: {min_payout_bdt} টাকা\n\n"
            "দয়া করে আপনার পেমেন্ট মাধ্যম বেছে নিন:"
        ),
        "withdraw_prompt_wallet": (
            "📱 **ওয়ালেট নম্বর প্রবেশ করান**\n\n"
            "আপনার {method} ব্যক্তিগত ওয়ালেট নম্বরটি লিখুন (১১ ডিজিট, যেমন: `01712345678`):"
        ),
        "withdraw_prompt_amount": (
            "💵 **উত্তোলনের পরিমাণ**\n\n"
            "আপনি কত টাকা উত্তোলন করতে চান? (পূর্ণসংখ্যায় লিখুন, যেমন: `50`):"
        ),
        "withdraw_submitted_success": (
            "✅ **উত্তোলনের অনুরোধ সফলভাবে গ্রহণ করা হয়েছে!**\n\n"
            "• পে-আউট কোড: `{payout_code}`\n"
            "• পরিমাণ: **{amount_bdt} টাকা**\n"
            "• মাধ্যম: {method} ({wallet})\n"
            "• অবস্থা: ⏳ `REQUESTED`\n\n"
            "এই পরিমাণ টাকা আপনার ব্যালান্স থেকে নিরাপদে রিজার্ভ করা হয়েছে। "
            "ম্যানুয়ালি টাকা পাঠানোর পর আপনাকে ট্রানজাকশন রেফারেন্স পাঠানো হবে।"
        ),
        "withdraw_error_amount": "❌ উত্তোলনের পরিমাণ ন্যূনতম সীমার কম অথবা উপলব্ধ ব্যালান্সের বেশি।",
        "withdraw_error_wallet": "❌ সঠিক ১১ ডিজিটের বাংলাদেশি মোবাইল নম্বর প্রদান করুন।",

        "maintenance_notice": "🚧 **সিস্টেম রক্ষণাবেক্ষণ চলছে**\n\nসাময়িক সময়ের জন্য নতুন অর্ডার জমা ও উত্তোলন বন্ধ রয়েছে। অনুগ্রহ করে কিছুক্ষণ পর আবার চেষ্টা করুন।",
        "order_submissions_paused": "⏸️ **অর্ডার সাবমিশন স্থগিত**\n\nঅর্ডার সাবমিশন বর্তমানে অ্যাডমিন দ্বারা স্থগিত রাখা হয়েছে। অনুগ্রহ করে কিছুক্ষণ পর আবার চেষ্টা করুন।",
        "withdrawals_paused": "⏸️ **ব্যালেন্স উত্তোলন স্থগিত**\n\nব্যালেন্স উত্তোলন বর্তমানে অ্যাডমিন দ্বারা স্থগিত রাখা হয়েছে। অনুগ্রহ করে কিছুক্ষণ পর আবার চেষ্টা করুন।",
        "ref_withdraw_amount_above_max": (
            "⚠️ **সর্বোচ্চ উত্তোলন সীমা অতিক্রম করেছে!**\n\n"
            "• একবারে সর্বোচ্চ উত্তোলন সীমা: `{max_payout_bdt}` BDT\n\n"
            "অনুগ্রহ করে সর্বোচ্চ সীমার মধ্যে উত্তোলনের আবেদন করুন।"
        ),

        # Reference UI Clone Strings (Noman006Bot) - Bengali
        "btn_ref_submit_order": "🧾 Submit Order ID",
        "btn_ref_withdraw": "💰 Withdraw Balance",
        "btn_ref_my_all_orders": "📄 My All Orders",
        "btn_ref_search_order": "🔎 Search Order ID",
        "btn_ref_my_profile": "👤 My Profile",
        "btn_ref_payment_method": "💳 Payment Method",
        "btn_ref_payment_history": "💸 Payment History",
        "btn_ref_change_name": "✏️ Change Name",
        "btn_ref_contact_admin": "📞 অ্যাডমিন যোগাযোগ",
        "btn_ref_help": "ℹ️ সাহায্য",

        "ref_submit_order_prompt": "🧾 Please enter your Google Play Order ID.\n\nExample:\nGPA.1234-5678-9012-34567",
        "ref_submit_order_duplicate": "❌ This order ID was already submitted by {claimant}. Each order can only be claimed once.",
        "ref_submit_order_invalid": "❌ Invalid Google Play Order ID format.\n\nPlease enter a valid order ID (e.g. GPA.1234-5678-9012-34567).",
        "ref_submit_order_success": (
            "✅ Order verified!\n"
            "Order: {google_play_order_id}\n"
            "Amount: {reward_quantity} {reward_type}\n"
            "Reward: {reward_bdt} BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            "• GPC: {current_gpc_balance}\n"
            "• Coupon: {current_coupon_balance}\n"
            "• Total: {current_total_bdt} BDT"
        ),
        "ref_submit_order_rejected": "❌ **Order Verification Failed**\n\n{reason}\n\nThis order cannot be credited.",
        "ref_submit_order_pending": "⏳ **Order Queued for Review**\n\nOrder ID: `{order_id}`\nStatus: `PENDING_REVIEW`\n\n{reason}",
        "ref_submit_order_gpc_pending": (
            "⏳ **GPC Order Submitted for Verification**\n\n"
            "🧾 Order ID: `{order_id}`\n"
            "📦 Category: **GPC**\n"
            "💲 Rounded Amount: `{rounded_amount}` {currency}\n"
            "💰 Estimated Reward: `{reward_bdt}` BDT\n"
            "Status: `PENDING_VERIFICATION`\n\n"
            "Once admin verification is complete, the reward will be added directly to your Available Balance."
        ),

        "gpc_receipt_prompt": (
            "📧 **Google Play Purchase Receipt Required**\n\n"
            "Please upload the Google Play purchase receipt email screenshot for this Order ID. Make sure the Order ID, purchase date, product name, and purchase amount/currency are visible.\n\n"
            "🧾 Order ID: `{order_id}`\n"
            "📦 Type: **GPC**\n"
            "💲 Amount: **{amount} {currency}**\n"
            "💰 Estimated Earnings: **{reward_bdt} BDT** (credited to Available balance upon approval)\n\n"
            "📷 Please upload the screenshot of the Google Play purchase receipt from your email."
        ),
        "gpc_receipt_added": (
            "📸 **Receipt Screenshot Added!** (Total: {count})\n\n"
            "{screenshots_list}\n\n"
            "• Tap **➕ Add Another Screenshot** to attach more.\n"
            "• Tap **🗑️ Remove Last** to delete the last screenshot.\n"
            "• Tap **✅ Submit for Verification** when finished."
        ),
        "gpc_receipt_missing_error": "⚠️ Receipt screenshot required. Please upload at least one Google Play purchase receipt screenshot before submitting.",
        "gpc_receipt_invalid_file": "❌ Unsupported file format. Please upload an image screenshot (JPG, PNG, WEBP).",
        "gpc_receipt_file_too_large": "❌ Screenshot file is too large (maximum 20 MB allowed).",
        "gpc_receipt_removed": "🗑️ Last screenshot removed. Remaining: {count} screenshots.",
        "gpc_receipt_review": "📋 **Uploaded Receipt Screenshots ({count})**:\n\n{screenshots_list}",

        "ref_withdraw_no_balance": "ℹ️ You currently do not have any available balance to withdraw.",
        "ref_withdraw_min_error": (
            "⚠️ **Minimum Withdrawal Limit Not Met!**\n\n"
            "• Minimum withdrawal limit: `{min_payout_bdt}` BDT\n"
            "• Your current balance: `{available_bdt}` BDT\n"
            "• Additional amount needed: `{needed_bdt}` BDT\n\n"
            "Please submit eligible orders to increase your balance."
        ),
        "ref_withdraw_in_queue": "⏳ You already have an active payout in the FIFO queue.\n\nYour queue position: #{position}\n\nPlease wait, payouts are processed strictly in FIFO sequence.",
        "ref_withdraw_success": "✅ **Withdrawal Request Submitted!**\n\n⏳ You have been added to the payment queue.\nYour position: **#{position}**\nAmount: `{amount}` BDT\nMethod: **{method}** ({wallet})\n\nPlease wait, payouts are processed strictly in FIFO sequence.",
        "ref_withdraw_success_binance": (
            "✅ **উত্তোলনের আবেদন জমা হয়েছে!**\n\n"
            "⏳ আপনি পেমেন্ট কিউতে যুক্ত হয়েছেন।\n"
            "আপনার অবস্থান: **#{position}**\n"
            "মূল পরিমাণ: `{amount}` BDT\n"
            "কনভার্সন রেট: `{binance_rate} BDT = 1 USDT`\n"
            "প্রদেয় পরিমাণ: **{amount_usdt} USDT**\n"
            "পেমেন্ট কারেন্সি: **USDT**\n"
            "পদ্ধতি: **{method}** ({wallet})\n\n"
            "দয়া করে অপেক্ষা করুন, অ্যাডমিন এই ক্রমানুসারেই পরিশোধ করছেন।"
        ),
        "ref_withdraw_need_method": "⚠️ দয়া করে প্রথমে প্রধান মেনুর 💳 **পেমেন্ট মাধ্যম** অপশন থেকে আপনার অ্যাকাউন্ট সেট করুন।",
        "ref_withdraw_server_busy": "⚠️ পেমেন্ট সার্ভার বর্তমানে ব্যস্ত রয়েছে। অনুগ্রহ করে কয়েক মুহূর্ত পর আবার চেষ্টা করুন।",
        "withdraw_server_busy": "⚠️ পেমেন্ট সার্ভার বর্তমানে ব্যস্ত রয়েছে। অনুগ্রহ করে কয়েক মুহূর্ত পর আবার চেষ্টা করুন।",

        "ref_my_all_orders_menu": "📄 **আমার সমস্ত অর্ডার**\n\nএকটি রিপোর্ট নির্বাচন করুন (PDF আকারে পাঠানো হবে):",
        "ref_orders_none_submitted": "ℹ️ আপনি এখনো কোনো অর্ডার জমা দেননি।",
        "ref_orders_none_verified": "ℹ️ আপনার কোনো সফলভাবে যাচাইকৃত (Verified) অর্ডার পাওয়া যায়নি। অপেক্ষমান অর্ডারগুলো যাচাই সম্পন্ন হলে এখানে দেখা যাবে।",
        "ref_orders_none_refunded": "✅ আপনার কোনো অর্ডার রিফান্ড করা হয়নি।",
        "ref_orders_none_rejected": "✅ আপনার কোনো বাতিল অর্ডার নেই।",

        "ref_search_order_prompt": "আপনি যে অর্ডার আইডিটি অনুসন্ধান করতে চান তা পাঠান।",
        "ref_search_order_result": "🔎 **অর্ডার বিবরণ**\n\nঅর্ডার আইডি: `{order_id}`\nনাম: {username}\nইউজার আইডি: `{telegram_id}`\nস্ট্যাটাস: **{status}**\nপরিমাণ: `{amount}` {category}\nজমার সময়: {date_time} (বিডি সময়)",
        "ref_search_order_not_found": "❌ কোনো অর্ডার পাওয়া যায়নি।\nআপনি কেবল আপনার নিজের জমা দেওয়া অর্ডার অনুসন্ধান করতে পারবেন।",

        "ref_profile_card": (
            "👤 Name: {user_name}\n"
            "🆔 Telegram ID: {telegram_id}\n"
            "💱 Rates: GPC {gpc_rate} BDT / Coupon {coupon_rate} BDT (per 1)\n"
            "Username: {username_display}\n\n"
            "✅ Available:\n"
            "• GPC: {gpc_balance}\n"
            "• Coupon: {coupon_balance}\n"
            "• Total: {total_balance} BDT\n\n"
            "Use Withdraw Balance option from menu to get payment.\n\n"
            "↩️ Refunded (deducted after a refund):\n"
            "• GPC: {refunded_gpc}\n"
            "• Coupon: {refunded_coupon}"
            "{payment_methods_section}"
        ),

        "ref_payment_method_menu": (
            "💳 **আপনার পেমেন্ট মাধ্যম সমূহ:**\n\n"
            "{methods_content}"
        ),

        "no_saved_payment_methods": "⚠️ আপনার কোনো পেমেন্ট মাধ্যম যুক্ত করা নেই। অনুগ্রহ করে প্রথমে একটি পেমেন্ট মাধ্যম যুক্ত করুন।",
        "cellfin_prompt_name": "Send your CellFin account name (English letters only, maximum 30 characters).",
        "cellfin_prompt_mobile": "Send your CellFin mobile number (11 digits, e.g. 01712345678).",
        "cellfin_saved_success": "✅ CellFin (IBBL) saved successfully!",
        "cellfin_invalid_name": "❌ ভুল CellFin অ্যাকাউন্ট নাম। শুধুমাত্র ইংরেজি অক্ষর এবং সর্বোচ্চ ৩০ অক্ষর গ্রহণযোগ্য। অনুগ্রহ করে আবার চেষ্টা করুন:\n(English letters only, max 30 characters)",
        "cellfin_invalid_mobile": "❌ ভুল CellFin মোবাইল নম্বর। নম্বরটি অবশ্যই 01 দিয়ে শুরু হওয়া ১১ ডিজিটের বাংলাদেশি মোবাইল নম্বর হতে হবে (যেমন: 01712345678)। অনুগ্রহ করে আবার চেষ্টা করুন:",
        "cellfin_cancelled": "❌ CellFin সেটআপ বাতিল করা হয়েছে।",
        "cellfin_delete_confirm_prompt": "⚠️ আপনি কি নিশ্চিত যে আপনি আপনার সংরক্ষিত CellFin (IBBL) তথ্য মুছে ফেলতে চান?",
        "cellfin_deleted_success": "✅ CellFin (IBBL) সফলভাবে মুছে ফেলা হয়েছে।",
        "ref_withdraw_select_method": (
            "💰 **ব্যালেন্স উত্তোলন (উত্তোলনের মাধ্যম নির্বাচন করুন)**\n\n"
            "• আপনার উপলব্ধ ব্যালেন্স: `{available_bdt}` BDT\n"
            "• ন্যূনতম উত্তোলন সীমা: `{min_payout_bdt}` BDT\n\n"
            "কোন মাধ্যমে টাকা তুলতে চান তা নিচের তালিকা থেকে নির্বাচন করুন:"
        ),
        "ref_withdraw_no_saved_methods": (
            "⚠️ **কোনো সংরক্ষিত পেমেন্ট মাধ্যম পাওয়া যায়নি!**\n\n"
            "টাকা উত্তোলনের জন্য আপনার অন্তত একটি সক্রিয় পেমেন্ট মাধ্যম (বিকাশ, নগদ, ব্যাংক বা বাইন্যান্স) যুক্ত থাকতে হবে।\n\n"
            "অনুগ্রহ করে প্রধান মেনুর 💳 **পেমেন্ট মাধ্যম** অপশন থেকে আপনার অ্যাকাউন্ট যোগ করুন।"
        ),
        "ref_withdraw_prompt_amount": (
            "💵 **উত্তোলনের পরিমাণ লিখুন**\n\n"
            "• নির্বাচিত মাধ্যম: **{method}** ({wallet})\n"
            "• উপলব্ধ ব্যালেন্স: `{available_bdt}` BDT\n"
            "• ন্যূনতম উত্তোলন: `{min_payout_bdt}` BDT\n\n"
            "আপনি কত টাকা উত্তোলন করতে চান তা BDT-তে লিখে পাঠান (যেমন: `500`):"
        ),
        "ref_withdraw_confirm_summary": (
            "📋 **উত্তোলন নিশ্চিতকরণ (Withdrawal Confirmation)**\n\n"
            "• উত্তোলনের পরিমাণ: **{amount_bdt} BDT**\n"
            "• নির্বাচিত মাধ্যম: **{method}**\n"
            "• অ্যাকাউন্ট / ওয়ালেট: `{masked_wallet}`\n"
            "• বর্তমান ব্যালেন্স: `{available_bdt}` BDT\n"
            "• ন্যূনতম সীমা: `{min_payout_bdt}` BDT\n\n"
            "আপনি কি এই উত্তোলনের আবেদনটি নিশ্চিত করতে চান?"
        ),
        "ref_withdraw_confirm_summary_binance": (
            "📋 **উত্তোলন নিশ্চিতকরণ (Withdrawal Confirmation)**\n\n"
            "• উত্তোলনের পরিমাণ: **{amount_bdt} BDT**\n"
            "• কনভার্সন রেট: **{binance_rate} BDT = 1 USDT**\n"
            "• প্রদেয় পরিমাণ: **{amount_usdt} USDT**\n"
            "• পেমেন্ট কারেন্সি: **USDT**\n"
            "• নির্বাচিত মাধ্যম: **{method}**\n"
            "• অ্যাকাউন্ট / ওয়ালেট: `{masked_wallet}`\n"
            "• বর্তমান ব্যালেন্স: `{available_bdt}` BDT\n"
            "• ন্যূনতম সীমা: `{min_payout_bdt}` BDT\n\n"
            "আপনি কি এই উত্তোলনের আবেদনটি নিশ্চিত করতে চান?"
        ),
        "ref_withdraw_amount_invalid": "❌ অনুগ্রহ করে শুধুমাত্র সঠিক সংখ্যা লিখুন (যেমন: `50` বা `500.50`)।",
        "ref_withdraw_amount_below_min": "❌ উত্তোলনের পরিমাণ ন্যূনতম সীমা `{min_payout_bdt}` BDT-এর কম হতে পারবে না।",
        "ref_withdraw_amount_above_balance": "❌ উত্তোলনের পরিমাণ আপনার উপলব্ধ ব্যালেন্স `{available_bdt}` BDT-এর বেশি হতে পারবে না।",
        "ref_withdraw_cancelled": "❌ উত্তোলনের আবেদন বাতিল করা হয়েছে।",

        "ref_payment_history_menu": "💸 **পেমেন্ট ইতিহাস**",
        "ref_payment_history_empty": "আপনি এখনো কোনো পেমেন্ট পাননি।",

        "ref_change_name_prompt": "আপনার নতুন নাম পাঠান (সর্বোচ্চ ৩০ অক্ষর, কোনো সংখ্যা ছাড়া)।",
        "ref_change_name_invalid": "❌ ভুল নাম। নামটি ৩০ অক্ষরের মধ্যে হতে হবে এবং কোনো সংখ্যা থাকা যাবে না। আবার চেষ্টা করুন:",
        "ref_change_name_success": "✅ আপনার নাম সফলভাবে পরিবর্তন করা হয়েছে: **{new_name}**",

        "ref_help_text": (
            "ℹ️ **How Play Earning works**\n\n"
            "1. 🧾 **Submit Order ID** চাপুন এবং আপনার গুগল প্লে অর্ডার আইডি পাঠান।\n"
            "2. অনুমোদিত GPC/Coupon নিয়ম অনুযায়ী ভ্যালিড অর্ডার আপনার ব্যালেন্সে যোগ হবে।\n"
            "3. গুগল প্লেতে কোনো অর্ডার রিফান্ড হলে সংশ্লিষ্ট ব্যালেন্স রিভার্স হয়ে রিফান্ডে যুক্ত হবে।\n"
            "4. 💰 **Withdraw Balance** চেপে FIFO পেমেন্ট কিউতে যোগ দিন।\n"
            "5. অ্যাডমিন কিউয়ের সিরিয়াল অনুযায়ী টাকা পরিশোধ করেন।\n"
            "6. 👤 **My Profile**-এ রেট ও ব্যালান্স দেখতে পাবেন।\n"
            "7. 📄 **My All Orders** থেকে PDF রিপোর্ট ডাউনলোড করতে পারবেন।\n"
            "8. কোনো প্রশ্ন থাকলে অ্যাডমিনের সাথে যোগাযোগ করুন।"
        ),
        "tutorial_video_welcome_caption": "🎥 **{bot_name} ভিডিও টিউটোরিয়াল**\n\n{bot_name}-এ স্বাগতম! কীভাবে সহজে গুগল প্লে অর্ডার জমা দেবেন, আয় ট্র্যাক করবেন এবং ব্যালান্স উত্তোলন করবেন তা জানতে এই সংক্ষিপ্ত ভিডিওটি দেখুন।",
        "tutorial_video_help_caption": "🎥 **How to Use Bot — ভিডিও টিউটোরিয়াল**\n\nবটের সমস্ত ফিচার ও ব্যবহারের নিয়মাবলী জানতে এই ভিডিওটি দেখুন।",
        "btn_video_tutorial": "🎥 Video Tutorial",
        "btn_back_to_help": "⬅️ Back to Help",
        "ref_tutorial_1_text": (
            "🎬 **Tutorial #1: How to Submit Google Play Orders**\n\n"
            "১. গুগল প্লে থেকে বৈধ ইন-অ্যাপ পারচেজ সম্পন্ন করুন।\n"
            "২. রসিদ থেকে আপনার অর্ডার আইডি (যেমন: `GPA.1234-5678-9012-34567`) কপি করুন।\n"
            "৩. প্রধান মেনু থেকে **🧾 Submit Order ID** চাপুন।\n"
            "৪. আপনার অর্ডার আইডিটি পাঠান।\n"
            "৫. স্বয়ংক্রিয়ভাবে গুগল প্লে এপিআই দ্বারা অর্ডার ভেরিফাই হবে।\n"
            "৬. অনুমোদিত অর্ডার সরাসরি ০.২০ USD থ্রেশহোল্ড নিয়ম অনুযায়ী GPC বা Coupon ব্যালেন্সে যুক্ত হবে।"
        ),
        "ref_tutorial_11_text": (
            "🎬 **Tutorial #11: How to Withdraw Your Balance**\n\n"
            "১. **💳 Payment Method** অপশন থেকে আপনার পছন্দের ওয়ালেট (Binance, বিকাশ, নগদ, CellFin, Bank) সংরক্ষণ করুন।\n"
            "২. ব্যালান্স থাকলে **💰 Withdraw Balance** চাপুন।\n"
            "৩. আপনি রিয়েল FIFO সিরিয়াল নম্বর (#N) সহ পেমেন্ট কিউতে যুক্ত হবেন।\n"
            "৪. অ্যাডমিন সিরিয়াল অনুযায়ী টাকা পাঠাবেন।\n"
            "৫. টাকা পাঠানো হলে স্ট্যাটাস PAID হবে এবং ট্রানজাকশন আইডি যুক্ত হবে।"
        ),

        "btn_file_dispute": "⚖️ বিরোধ নিষ্পত্তি আবেদন",
        "dispute_prompt_reason": "⚖️ **অর্ডার বিরোধ নিষ্পত্তি (File Dispute)**\n\n🧾 অর্ডার: `{order_code}` ({order_id})\n\nদয়া করে আপনার বিরোধের কারণ বা বিস্তারিত তথ্য লিখে পাঠান (যেমন: পেমেন্ট সফল হওয়া সত্ত্বেও রিজেক্ট হয়েছে, ইত্যাদি)।\n\nবাতিল করতে /cancel লিখুন।",
        "dispute_already_exists": "⚠️ **ইতিমধ্যে আবেদন করা হয়েছে**\n\nএই অর্ডারটির (`{order_code}`) জন্য ইতিমধ্যে একটি বিরোধ আবেদন নিষ্পত্তির অপেক্ষায় রয়েছে (কোড: `{dispute_code}`)। অনুগ্রহ করে আমাদের অ্যাডমিন টিমের সিদ্ধান্তের জন্য অপেক্ষা করুন।",
        "dispute_submitted_success": "✅ **বিরোধ নিষ্পত্তি আবেদন সফলভাবে জমা দেওয়া হয়েছে!**\n\n📌 বিরোধ কোড: `{dispute_code}`\n🧾 অর্ডার: `{order_code}`\n\nআমাদের অ্যাডমিন টিম এটি পর্যালোচনা করে উপযুক্ত ব্যবস্থা গ্রহণ করবে।",
        "dispute_not_eligible": "❌ এই অর্ডারটির জন্য বিরোধ নিষ্পত্তি আবেদন প্রযোজ্য নয়। কেবল রিজেক্টেড বা বাতিলকৃত অর্ডারের ক্ষেত্রেই বিরোধ আবেদন করা যায়।",
        "dispute_not_found": "❌ সংশ্লিষ্ট অর্ডারটি খুঁজে পাওয়া যায়নি।",


        "empty_list": "📭 Nothing to display here.",
        "action_cancelled": "❌ The ongoing action was cancelled.",
        "error_generic": "⚠️ An unexpected error occurred. Please try again shortly.",
        "error_quota_exceeded": "⚠️ The server is temporarily busy. Please try again in a few moments.",
    },

    # =========================================================================
    # ENGLISH
    # =========================================================================
    "en": {
        "btn_main_menu": "🏠 Main Menu",
        "btn_back": "⬅️ Back",
        "btn_cancel": "❌ Cancel",
        "btn_confirm": "✅ Confirm",
        "btn_refresh": "🔄 Refresh",

        "btn_submit_order": "📤 Submit Order",
        "btn_my_orders": "📋 My Orders",
        "btn_my_balance": "💰 My Balance",
        "btn_withdraw": "💸 Withdraw",
        "btn_payment_history": "💳 Payment History",
        "btn_transaction_history": "📜 Transaction History",
        "btn_my_profile": "👤 My Profile",
        "btn_rewards_rates": "🏷️ Rewards & Rates",
        "btn_change_language": "🌐 Language / ভাষা",
        "btn_help_faq": "❓ Help & FAQ",
        "btn_terms_rules": "📜 Terms & Rules",
        "btn_contact_support": "📞 Contact Support",
        "btn_payment_method": "📱 Payment Method",
        "btn_notification_settings": "🔔 Notification Settings",
        "btn_withdrawal_history": "📑 Withdrawal History",
        "btn_refer_earn": "🎁 Refer & Earn",
        "btn_history": "📜 History",
        "btn_contact_admin": "📞 Contact Admin",
        "btn_help_rules": "ℹ️ Help & Rules",
        "btn_withdraw_methods": "💳 Withdraw Methods",
        "btn_join_channel": "📢 Join Official Channel",
        "btn_joined_verify": "✅ I've Joined",
        "btn_add_another_screenshot": "➕ Add Another Screenshot",
        "btn_remove_last_screenshot": "🗑️ Remove Last",
        "btn_review_screenshots": "📋 Review Screenshots",
        "btn_submit_for_verification": "✅ Submit for Verification",

        "channel_join_required": (
            "📢 **Join Our Official Channel**\n\n"
            "Please join our official Telegram channel to use this bot."
        ),
        "channel_not_joined_alert": "❌ You have not joined {channel_username} yet!\n\nPlease join the official channel first, then press '✅ I\'ve Joined'.",
        "channel_joined_success_alert": "✅ Membership verified! Welcome to {bot_name}.",
        "channel_joined_success": "✅ **Channel Membership Verified!**\n\nWelcome to {bot_name}. You now have full access.",
        "channel_verify_error": "⚠️ Unable to verify membership due to a network error. Please try again shortly.",
        "channel_config_error": "⚠️ Channel configuration issue. Please contact support.",

        "onboarding_payment_method_required": (
            "⚙️ **Payment Method Setup Required**\n\n"
            "Welcome to **{bot_name}**! Channel membership has been verified.\n\n"
            "Before accessing the main menu and submitting orders, please set up at least one withdrawal payment method so your rewards can be disbursed securely.\n\n"
            "👇 **Select a payment method below to configure:**"
        ),
        "onboarding_payment_method_success": (
            "🎉 **Payment Method Configured Successfully!**\n\n"
            "Your payout information has been securely saved.\n\n"
            "Welcome aboard to **{bot_name}**! You now have full access to submit orders and manage your account."
        ),

        "onboarding_welcome": (
            "👋 **Welcome to {bot_name}!**\n\n"
            "Please select your preferred language to continue:\n"
            "অনুগ্রহ করে এগিয়ে যেতে আপনার পছন্দের ভাষা নির্বাচন করুন:"
        ),
        "select_language": "🌐 Please select your preferred language:\nঅনুগ্রহ করে আপনার পছন্দের ভাষা নির্বাচন করুন:",
        "language_changed": "✅ Language has been successfully set to English.",

        "btn_admin_control_center": "📊 Admin Control Center",
        "btn_admin_dashboard": "📊 Dashboard",
        "btn_admin_review_orders": "🔎 Review Orders",
        "btn_admin_manage_users": "👥 Manage Users",
        "btn_admin_manage_payouts": "💸 Manage Payouts",
        "btn_admin_rates_rewards": "⚙️ Rates & Rewards",
        "btn_admin_reports": "📈 Reports & Analytics",
        "btn_admin_audit_logs": "📜 Audit Logs",
        "btn_admin_bot_settings": "🛠️ Bot Settings",
        "btn_admin_pending_queue": "⏳ Pending Queue",
        "btn_admin_block_user": "🚫 Block/Unblock User",
        "btn_admin_maintenance_mode": "🚧 Maintenance Mode",
        "btn_admin_announcements": "📢 Post Announcement",
        "btn_admin_seller_stats": "📊 Seller Statistics",
        "btn_admin_export_reports": "📥 Export Reports",
        "btn_admin_broadcast": "📨 Broadcast Message",
        "btn_admin_support_tickets": "🎫 Support Tickets",
        "btn_admin_disputes": "⚖️ Resolve Disputes",
        "btn_admin_verify_user": "🛡️ Verify User",
        "btn_admin_commissions": "💰 Commission Rates",
        "btn_admin_system_health": "🩺 System Health",
        "btn_admin_exit": "🚪 Exit Admin Panel",
        "btn_admin_broadcast_compose": "✍️ Compose New Broadcast",
        "btn_admin_broadcast_confirm": "✅ Confirm & Send",
        "btn_admin_broadcast_cancel": "❌ Cancel",
        "admin_dashboard_text": (
            "🛡️ **Admin Control Center**\n\n"
            "• Total Registered Users: **{total_users}**\n"
            "• Pending Order Reviews: **{pending_orders}**\n"
            "• Pending Payout Requests: **{pending_payouts}**\n"
            "• Total Lifetime Rewards Credited: {total_credited_bdt} BDT\n"
            "• Total Payouts Disbursed: {total_paid_bdt} BDT\n"
            "• Maintenance Mode: **{maintenance}**"
        ),
        "admin_access_denied": "⛔ Access denied. This panel is strictly restricted to authorized administrators.",
        "admin_broadcast_prompt": "📢 **Compose Admin Broadcast**\n\nPlease type the announcement message you wish to broadcast to all registered users.\n\nType /cancel to abort.",
        "admin_broadcast_preview": "📢 **Broadcast Message Preview:**\n\n---\n{text}\n---\n\n👥 **Recipients:** All registered active users\n⚠️ **Confirmation:** Are you sure you want to broadcast this message to everyone?",
        "admin_broadcast_sent": "✅ **Broadcast Completed Successfully!**\n\n📤 Sent: `{sent_count}`\n❌ Failed: `{failed_count}`\n👥 Total Target: `{total_count}`",
        "admin_broadcast_cancelled": "❌ Broadcast cancelled.",


        "welcome": (
            "Welcome, {name}! 👋\n\n"
            "Welcome to **{bot_name}**. Submit Google Play order information for manual review "
            "and withdraw eligible rewards safely via bKash or Nagad.\n\n"
            "Please select an option from the menu below:"
        ),
        "menu_header": "📋 **Main Menu**\n\nPlease select an option:",

        "profile_no_payment_methods": "💳 No payment method added yet.\n\n➕ Add a payment method from your profile settings.",
        "profile_card": (
            "👤 Name: {user_name}\n"
            "🆔 Telegram ID: {telegram_id}\n"
            "💱 Rates: GPC {gpc_rate} BDT / Coupon {coupon_rate} BDT (per 1)\n"
            "Username: {username_display}\n\n"
            "✅ Available:\n"
            "• GPC: {gpc_balance}\n"
            "• Coupon: {coupon_balance}\n"
            "• Total: {total_balance} BDT\n\n"
            "Use Withdraw Balance option from menu to get payment.\n\n"
            "↩️ Refunded (deducted after a refund):\n"
            "• GPC: {refunded_gpc}\n"
            "• Coupon: {refunded_coupon}"
            "{payment_methods_section}"
        ),
        "balance_card": (
            "💰 **Account Financial Balance**\n\n"
            "• Available Balance: **{available_bdt} BDT**\n"
            "• Under Review / Reserved: {reserved_bdt} BDT\n"
            "• Lifetime Credited: {lifetime_credited_bdt} BDT\n"
            "• Lifetime Paid: {lifetime_paid_bdt} BDT\n\n"
            "ℹ️ *Minimum Withdrawal Threshold:* {min_payout_bdt} BDT"
        ),
        "rewards_rates_card": (
            "🏷️ **Reward & Exchange Rate Policy**\n\n"
            "📋 **Current Rates:**\n\n"
            "**🎫 Coupon Rates:**\n"
            "• USD Coupon: **{rate_coupon_usd} BDT** per 1 USD\n"
            "• HKD Coupon: **{rate_coupon_hkd} BDT** per 8 HKD\n"
            "• CHF Coupon: **{rate_coupon_chf} BDT** per 1 CHF\n"
            "• SAR Coupon: **{rate_coupon_sar} BDT** per 4 SAR\n"
            "• EUR Coupon: **{rate_coupon_eur} BDT** per 1.09 EUR\n"
            "• JPY Coupon: **{rate_coupon_jpy} BDT** per 100 JPY\n"
            "• AUD Coupon: **{rate_coupon_aud} BDT** per 1.4 AUD\n"
            "• GBP Coupon: **{rate_coupon_gbp} BDT** per 1 GBP\n\n"
            "**🎮 GPC Rates (Manual Verification):**\n"
            "• USA GPC (USD): **{rate_usa_gpc_usd} BDT** per 1 USD\n"
            "• HK GPC (HKD): **{rate_hk_gpc_hkd} BDT** per 8 HKD\n"
            "• CHF GPC (CHF): **{rate_chf_gpc_chf} BDT** per 1 CHF\n"
            "• Saudi GPC (SAR): **{rate_sar_gpc_sar} BDT** per 4 SAR\n"
            "• Euro GPC (EUR): **{rate_eur_gpc_eur} BDT** per 1.09 EUR\n"
            "• Japan GPC (JPY): **{rate_jpy_gpc_jpy} BDT** per 100 JPY\n"
            "• Australia GPC (AUD): **{rate_aud_gpc_aud} BDT** per 1.4 AUD\n"
            "• UK GPC (GBP): **{rate_uk_gpc_gbp} BDT** per 1 GBP\n\n"
            "• Minimum Payout Amount: **{min_payout_bdt} BDT**\n"
            "• Processing Fee: {commission}%\n\n"
            "⚠️ *Notice:* Rewards apply strictly to legitimate submissions. "
            "GPC orders require manual admin verification before approval."
        ),
        "refer_earn_card": (
            "🎁 **Refer & Earn Program**\n\n"
            "Invite friends to use {bot_name} and earn extra rewards!\n\n"
            "🔗 **Your Unique Referral Link:**\n`{referral_link}`\n\n"
            "• Friends Invited: **{referrals_count}**\n"
            "• Referral rewards are awarded after your referral's first approved order."
        ),
        "payment_method_card": (
            "📱 **Payment Method Settings**\n\n"
            "Configure your primary mobile wallet for manual payout disbursements:\n\n"
            "• Provider: **{method}**\n"
            "• Wallet Number: `{wallet_number}`\n\n"
            "Click below to change your saved details:"
        ),
        "notification_settings_card": (
            "🔔 **Notification Preferences**\n\n"
            "Manage your alerts for order review decisions and payment disbursements:\n\n"
            "• Current Status: **{status}**"
        ),
        "help_faq_text": (
            "❓ **Help & Frequently Asked Questions (FAQ)**\n\n"
            "**1. How do I submit an order?**\n"
            "Tap 'Submit Order' from the Main Menu, provide the application package, Google Play Order ID, and description.\n\n"
            "**2. When is my reward credited?**\n"
            "After manual administrative inspection, approved orders immediately credit your ledger balance.\n\n"
            "**3. How do I receive my payment?**\n"
            "Once your balance reaches the minimum threshold, tap 'Withdraw' to request a payout via bKash or Nagad."
        ),
        "terms_rules_text": (
            "📜 **Terms, Privacy & Operating Rules**\n\n"
            "1. **Privacy:** Never share Google account passwords, OTPs, or payment card details.\n"
            "2. **Integrity:** Duplicate orders across any user are strictly rejected. Submitting fake orders leads to bans.\n"
            "3. **Verification Scope:** All submissions undergo manual review; Google does not provide universal third-party verification.\n"
            "4. **Disbursements:** Approved payouts are sent manually within 24 to 72 business hours."
        ),
        "support_text": (
            "📞 **Contact Support & Assistance**\n\n"
            "For inquiries, order investigations, or dispute assistance, contact the support team:\n\n"
            "• Telegram Support: [@popshotadmin](https://t.me/popshotadmin)\n"
            "• Operating Hours: 10:00 AM - 10:00 PM (Daily)"
        ),
        "history_menu_text": (
            "📜 **History Hub**\n\n"
            "Please select which history you would like to view:"
        ),
        "help_rules_menu_text": (
            "ℹ️ **Help & Operating Rules**\n\n"
            "Please select an option below to view FAQs or operational terms:"
        ),
        "withdraw_methods_info": (
            "💳 **Supported Withdrawal Methods**\n\n"
            "{bot_name} supports the following payout methods for disbursing approved user earnings:\n\n"
            "1. **bKash 📱**\n"
            "• Required Information: 11-digit Personal bKash mobile number (e.g., `01XXXXXXXXX`).\n"
            "• Account Type: Personal account only (Agent or Merchant numbers are not supported).\n"
            "• Currency: BDT.\n\n"
            "2. **Nagad 📱**\n"
            "• Required Information: 11-digit Personal Nagad mobile number (e.g., `01XXXXXXXXX`).\n"
            "• Account Type: Personal account only (Agent or Merchant numbers are not supported).\n"
            "• Currency: BDT.\n\n"
            "3. **Rocket (DBBL) 📱**\n"
            "• Required Information: 11- or 12-digit Personal Rocket account number (e.g., `01XXXXXXXXX` or `01XXXXXXXXXX`).\n"
            "• Account Type: Personal account only.\n"
            "• Currency: BDT.\n\n"
            "4. **Upay 📱**\n"
            "• Required Information: 11-digit Personal Upay mobile number (e.g., `01XXXXXXXXX`).\n"
            "• Account Type: Personal account only.\n"
            "• Currency: BDT.\n\n"
            "5. **CellFin (IBBL) & Bank Transfer 🏦**\n"
            "• Required Information: Verified CellFin mobile + account name or Bank account details.\n"
            "• Currency: BDT.\n\n"
            "6. **Binance UID ⭐ (USDT)**\n"
            "• Required Information: Binance Numeric User ID (UID) and Binance account username.\n"
            "• Payout Rule: Disbursed at {binance_rate} BDT per 1 USDT from pending payment balance.\n"
            "• Advantage: Instant, zero-fee direct internal Binance transfer.\n\n"
            "ℹ️ *Note: This screen is for informational purposes only. To submit a withdrawal request, please use the **Withdraw** option from the Main Menu.*"
        ),

        "submit_order_intro": (
            "📤 **Submit Order for Review (Step 1/4)**\n\n"
            "Please enter the target application name or package ID (e.g., `com.example.app`):"
        ),
        "submit_order_prompt_id": (
            "📝 **Enter Google Play Order ID**\n\n"
            "Please enter your Google Play Order ID (e.g., `GPA.1234-5678-9012-34567`):"
        ),
        "submit_order_invalid_id": (
            "❌ **Invalid Order ID Format!**\n\n"
            "Please enter a valid Google Play Order ID (e.g., `GPA.1234-5678-9012-34567`):"
        ),
        "submit_order_confirm_prompt": (
            "📋 **Order Submission Summary**\n\n"
            "• Order ID: `{order_id}`\n\n"
            "Click **Confirm** below to auto-verify and submit your order:"
        ),
        "submit_order_prompt_desc": (
            "🛍️ **Product Description & Purchase Date (Step 3/4)**\n\n"
            "Enter the product name, in-app item description, and approximate purchase date:"
        ),
        "submit_order_prompt_confirm": (
            "📋 **Submission Summary (Step 4/4)**\n\n"
            "• Package: `{package}`\n"
            "• Order ID: `{order_id}`\n"
            "• Details: {desc}\n\n"
            "⚠️ *Declaration:* I declare that I am authorized to submit this order information for review.\n\n"
            "Click below to confirm and submit:"
        ),
        "btn_skip": "⏭️ Skip",
        "submit_order_prompt_sku": (
            "🏷️ **Product SKU / Product ID**\n\n"
            "Enter the in-app product SKU/ID configured in Google Play Console (e.g. `toolkit_pro_lifetime`):"
        ),
        "submit_order_prompt_token": (
            "🔑 **Google Play Purchase Token**\n\n"
            "Enter the Google Play Purchase Token for instant automated verification.\n"
            "To submit for manual administrative review, tap the **Skip** button below:"
        ),
        "order_verified_success": (
            "🎉 **Purchase Successfully Verified & Approved!**\n\n"
            "• Order Tracking Code: `{order_code}`\n"
            "• Verification: ✅ `GOOGLE_API_CONFIRMED`\n"
            "• Reward Credited: **{reward_bdt} BDT** (Added to your balance)\n\n"
            "Purchase was authoritatively confirmed by official Google Play Developer API."
        ),
        "order_rejected_api": (
            "❌ **Verification Failed**\n\n"
            "Google Play Developer API reported this purchase token as invalid or canceled. "
            "The submission has been rejected and no reward was credited."
        ),
        "order_expired": (
            "❌ Order Expired\n\n"
            "Purchase Date: {purchase_date}\n"
            "Expiration Date: {expiration_date}\n\n"
            "This Google Play order is older than the allowed 30-day period and cannot be accepted."
        ),
        "order_before_today_2pm_bst": (
            "❌ Order Not Accepted (Before Dec 2, 2026 2:00 PM BST Cutoff)\n\n"
            "• Purchase Time: {purchase_time_bst}\n"
            "• Required Cutoff: Dec 2, 2026 at 2:00 PM BST (2026-12-02 14:00:00 Asia/Dhaka)\n\n"
            "Orders purchased before December 2, 2026 at 2:00 PM BST are not accepted. "
            "Only orders purchased from December 2, 2026 at 2:00 PM BST onward are accepted."
        ),
        "order_pending_api": (
            "⏳ **Purchase is Pending**\n\n"
            "Google Play reported that this purchase payment has not finalized yet. "
            "Your order is securely saved and will be processed once finalized."
        ),
        "order_duplicate_token_error": (
            "⛔ **Used Purchase Token Detected!**\n\n"
            "This Google Play Purchase Token has already been redeemed in our system. "
            "Replaying or reusing tokens is strictly prohibited."
        ),
        "order_submitted_success": (
            "✅ **Order Submitted Successfully!**\n\n"
            "• Tracking Code: `{order_code}`\n"
            "• Current Status: ⏳ `PENDING_REVIEW`\n\n"
            "Our administrative team will review your submission shortly."
        ),
        "order_duplicate_error": (
            "⛔ **Duplicate Order Detected!**\n\n"
            "Order ID `{order_id}` has already been submitted in the system. "
            "Duplicate submissions are strictly prohibited."
        ),

        "withdraw_intro": (
            "💸 **Withdrawal Request Form**\n\n"
            "• Available Balance: **{available_bdt} BDT**\n"
            "• Minimum Threshold: {min_payout_bdt} BDT\n\n"
            "Please select your withdrawal payout method:"
        ),
        "withdraw_prompt_wallet": (
            "📱 **Enter Wallet Number**\n\n"
            "Enter your {method} personal mobile wallet number (11 digits, e.g., `01712345678`):"
        ),
        "withdraw_prompt_amount": (
            "💵 **Withdrawal Amount**\n\n"
            "Enter the amount in BDT you wish to withdraw (whole integer, e.g., `50`):"
        ),
        "withdraw_submitted_success": (
            "✅ **Withdrawal Request Received!**\n\n"
            "• Payout Code: `{payout_code}`\n"
            "• Amount: **{amount_bdt} BDT**\n"
            "• Method: {method} ({wallet})\n"
            "• Status: ⏳ `REQUESTED`\n\n"
            "This amount has been reserved from your available balance. "
            "You will receive a notification once the manual payment is disbursed."
        ),
        "withdraw_error_amount": "❌ The withdrawal amount is below the minimum threshold or exceeds your available balance.",
        "withdraw_error_wallet": "❌ Please enter a valid 11-digit Bangladeshi mobile number.",

        "maintenance_notice": "🚧 **System Maintenance in Progress**\n\nNew order submissions and withdrawal requests are temporarily paused. Please try again shortly.",
        "order_submissions_paused": "⏸️ **Order Submissions Paused**\n\nOrder submissions are currently paused by administration. Please try again shortly.",
        "withdrawals_paused": "⏸️ **Withdrawals Paused**\n\nWithdrawal requests are currently paused by administration. Please try again shortly.",
        "ref_withdraw_amount_above_max": (
            "⚠️ **Maximum Withdrawal Limit Exceeded!**\n\n"
            "• Maximum single withdrawal limit: `{max_payout_bdt}` BDT\n\n"
            "Please enter an amount within the allowed limit."
        ),

        # Reference UI Clone Strings (Noman006Bot)
        "btn_ref_submit_order": "🧾 Submit Order ID",
        "btn_ref_withdraw": "💰 Withdraw Balance",
        "btn_ref_my_all_orders": "📄 My All Orders",
        "btn_ref_search_order": "🔎 Search Order ID",
        "btn_ref_my_profile": "👤 My Profile",
        "btn_ref_payment_method": "💳 Payment Method",
        "btn_ref_payment_history": "💸 Payment History",
        "btn_ref_change_name": "✏️ Change Name",
        "btn_ref_contact_admin": "📞 Contact Admin",
        "btn_ref_help": "ℹ️ Help",

        "ref_submit_order_prompt": "🧾 Please enter your Google Play Order ID.\n\nExample:\nGPA.1234-1234-1234-12345",
        "ref_submit_order_duplicate": "❌ This order ID was already submitted by {claimant}. Each order can only be claimed once.",
        "ref_submit_order_invalid": "❌ Invalid Google Play Order ID format.\n\nPlease enter a valid Order ID (e.g. GPA.1234-1234-1234-12345):",
        "ref_submit_order_success": (
            "✅ Order verified!\n"
            "Order: {google_play_order_id}\n"
            "Amount: {reward_quantity} {reward_type}\n"
            "Reward: {reward_bdt} BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            "• GPC: {current_gpc_balance}\n"
            "• Coupon: {current_coupon_balance}\n"
            "• Total: {current_total_bdt} BDT"
        ),
        "ref_submit_order_rejected": "❌ **Order Verification Failed**\n\n{reason}\n\nThis order cannot be credited.",
        "ref_submit_order_pending": "⏳ **Order Queued for Review**\n\nOrder ID: `{order_id}`\nStatus: `PENDING_REVIEW`\n\n{reason}",
        "ref_submit_order_gpc_pending": (
            "⏳ **GPC Order Queued for Verification**\n\n"
            "🧾 Order ID: `{order_id}`\n"
            "📦 Category: **GPC**\n"
            "💲 Rounded Amount: `{rounded_amount}` {currency}\n"
            "💰 Expected Reward: `{reward_bdt}` BDT\n"
            "Status: `PENDING_VERIFICATION`\n\n"
            "Once approved by an admin, the reward will be credited directly to your Available Balance."
        ),

        "gpc_receipt_prompt": (
            "📧 **Google Play Purchase Receipt Email Required**\n\n"
            "Please upload the Google Play purchase receipt email screenshot for this Order ID. Make sure the Order ID, purchase date, product name, and purchase amount/currency are visible.\n\n"
            "🧾 Order ID: `{order_id}`\n"
            "📦 Type: **GPC**\n"
            "💲 Amount: **{amount} {currency}**\n"
            "💰 Expected Earning: **{reward_bdt} BDT** (Credited to Available Balance upon approval)\n\n"
            "📷 Please send your screenshot now (as a photo or image file)."
        ),
        "gpc_receipt_added": (
            "📸 **Receipt Screenshot Added!** (Total: {count})\n\n"
            "{screenshots_list}\n\n"
            "• Tap **➕ Add Another Screenshot** to upload additional receipts.\n"
            "• Tap **🗑️ Remove Last** to delete the last screenshot.\n"
            "• Tap **✅ Submit for Verification** when all screenshots are attached."
        ),
        "gpc_receipt_missing_error": "⚠️ A receipt screenshot is required. Please upload at least one Google Play purchase receipt email screenshot before submitting.",
        "gpc_receipt_invalid_file": "❌ Unsupported file format. Please upload an image screenshot (JPG, PNG, WEBP).",
        "gpc_receipt_file_too_large": "❌ Screenshot file is too large (maximum 20 MB allowed).",
        "gpc_receipt_removed": "🗑️ Last screenshot removed. Remaining: {count} screenshot(s).",
        "gpc_receipt_review": "📋 **Uploaded Receipt Screenshots ({count})**:\n\n{screenshots_list}",

        "ref_withdraw_no_balance": "ℹ️ You have nothing to be paid right now.",
        "ref_withdraw_min_error": (
            "⚠️ **Minimum Withdrawal Threshold Not Met!**\n\n"
            "• Minimum Withdrawal: `{min_payout_bdt}` BDT\n"
            "• Your Available Balance: `{available_bdt}` BDT\n"
            "• Additional Needed: `{needed_bdt}` BDT\n\n"
            "Please submit more orders to reach the minimum payout threshold."
        ),
        "ref_withdraw_in_queue": "⏳ You're already in the payment queue.\n\nYour position: #{position}\n\nPlease wait, the admin pays in this order.",
        "ref_withdraw_success": "✅ **Withdrawal Request Placed!**\n\n⏳ You have joined the payment queue.\nYour position: **#{position}**\nAmount: `{amount}` BDT\nPayment Method: **{method}** ({wallet})\n\nPlease wait, the admin pays in this order.",
        "ref_withdraw_success_binance": (
            "✅ **Withdrawal Request Placed!**\n\n"
            "⏳ You have joined the payment queue.\n"
            "Your position: **#{position}**\n"
            "Original Amount: `{amount}` BDT\n"
            "Conversion Rate: `{binance_rate} BDT = 1 USDT`\n"
            "Calculated Payout: **{amount_usdt} USDT**\n"
            "Payout Currency: **USDT**\n"
            "Payment Method: **{method}** ({wallet})\n\n"
            "Please wait, the admin pays in this order."
        ),
        "ref_withdraw_need_method": "⚠️ Please set up a payment method first using the 💳 **Payment Method** option in the main menu.",

        "ref_my_all_orders_menu": "📄 **My All Orders**\n\nChoose a report (sent as a PDF):",
        "ref_orders_none_submitted": "ℹ️ You haven't submitted any orders yet.",
        "ref_orders_none_verified": "ℹ️ You do not have any successfully verified orders yet. Orders currently pending or under review will appear once verified.",
        "ref_orders_none_refunded": "✅ None of your orders were refunded.",
        "ref_orders_none_rejected": "✅ You have no rejected orders.",

        "ref_search_order_prompt": "Send the order ID you want to look up.",
        "ref_search_order_result": "🔎 **Order**\n\nOrder ID: `{order_id}`\nName: {username}\nUser ID: `{telegram_id}`\nStatus: **{status}**\nAmount: `{amount}` {category}\nSubmitted: {date_time} (BD time)",
        "ref_search_order_not_found": "❌ Order not found.\nYou can only search your own submitted orders.",

        "ref_profile_card": (
            "👤 Name: {user_name}\n"
            "🆔 Telegram ID: {telegram_id}\n"
            "💱 Rates: GPC {gpc_rate} BDT / Coupon {coupon_rate} BDT (per 1)\n"
            "Username: {username_display}\n\n"
            "✅ Available:\n"
            "• GPC: {gpc_balance}\n"
            "• Coupon: {coupon_balance}\n"
            "• Total: {total_balance} BDT\n\n"
            "Use Withdraw Balance option from menu to get payment.\n\n"
            "↩️ Refunded (deducted after a refund):\n"
            "• GPC: {refunded_gpc}\n"
            "• Coupon: {refunded_coupon}"
            "{payment_methods_section}"
        ),

        "ref_payment_method_menu": (
            "💳 **Your payment methods:**\n\n"
            "{methods_content}"
        ),

        "no_saved_payment_methods": "⚠️ You have not saved any payment methods yet. Please add a payment method first.",
        "cellfin_prompt_name": "Send your CellFin account name (English letters only, maximum 30 characters).",
        "cellfin_prompt_mobile": "Send your CellFin mobile number (11 digits, e.g. 01712345678).",
        "cellfin_saved_success": "✅ CellFin (IBBL) saved successfully!",
        "cellfin_invalid_name": "❌ Invalid CellFin account name. English letters only, maximum 30 characters. Please try again:",
        "cellfin_invalid_mobile": "❌ Invalid CellFin mobile number. Must be an 11-digit Bangladeshi mobile number starting with 01 (e.g. 01712345678). Please try again:",
        "cellfin_cancelled": "❌ CellFin setup cancelled.",
        "cellfin_delete_confirm_prompt": "⚠️ Are you sure you want to delete your saved CellFin (IBBL) details?",
        "cellfin_deleted_success": "✅ CellFin (IBBL) deleted successfully.",
        "ref_withdraw_select_method": (
            "💰 **Withdraw Balance (Select Payment Method)**\n\n"
            "• Your Available Balance: `{available_bdt}` BDT\n"
            "• Minimum Withdrawal: `{min_payout_bdt}` BDT\n\n"
            "Please select a payment method for this withdrawal from the options below:"
        ),
        "ref_withdraw_no_saved_methods": (
            "⚠️ **No Saved Payment Method Found!**\n\n"
            "To withdraw funds, you must have at least one active payment method (bKash, Nagad, Rocket, Upay, CellFin, Bank, or Binance) saved.\n\n"
            "Please use the 💳 **Payment Method** option in the main menu to add your payment method."
        ),
        "ref_withdraw_prompt_amount": (
            "💵 **Enter Withdrawal Amount**\n\n"
            "• Selected Method: **{method}** ({wallet})\n"
            "• Available Balance: `{available_bdt}` BDT\n"
            "• Minimum Withdrawal: `{min_payout_bdt}` BDT\n\n"
            "Please send the amount you wish to withdraw in BDT (e.g. `500`):"
        ),
        "ref_withdraw_confirm_summary": (
            "📋 **Withdrawal Confirmation**\n\n"
            "• Withdrawal Amount: **{amount_bdt} BDT**\n"
            "• Selected Method: **{method}**\n"
            "• Account / Details: `{masked_wallet}`\n"
            "• Available Balance: `{available_bdt}` BDT\n"
            "• Minimum Requirement: `{min_payout_bdt}` BDT\n\n"
            "Are you sure you want to confirm this withdrawal request?"
        ),
        "ref_withdraw_confirm_summary_binance": (
            "📋 **Withdrawal Confirmation**\n\n"
            "• Withdrawal Amount: **{amount_bdt} BDT**\n"
            "• Conversion Rate: **{binance_rate} BDT = 1 USDT**\n"
            "• Calculated Payout Amount: **{amount_usdt} USDT**\n"
            "• Payout Currency: **USDT**\n"
            "• Selected Method: **{method}**\n"
            "• Account / Details: `{masked_wallet}`\n"
            "• Available Balance: `{available_bdt}` BDT\n"
            "• Minimum Requirement: `{min_payout_bdt}` BDT\n\n"
            "Are you sure you want to confirm this withdrawal request?"
        ),
        "ref_withdraw_amount_invalid": "❌ Please enter a valid numeric amount (e.g. `50` or `500.50`).",
        "ref_withdraw_amount_below_min": "❌ Withdrawal amount cannot be less than the minimum of `{min_payout_bdt}` BDT.",
        "ref_withdraw_amount_above_balance": "❌ Withdrawal amount cannot exceed your available balance of `{available_bdt}` BDT.",
        "ref_withdraw_cancelled": "❌ Withdrawal cancelled.",
        "ref_withdraw_server_busy": "⚠️ The payment server is currently busy processing requests. Please try again in a few moments.",
        "withdraw_server_busy": "⚠️ The payment server is currently busy processing requests. Please try again in a few moments.",

        "ref_payment_history_menu": "💸 **Payment History**",
        "ref_payment_history_empty": "You haven't received any payments yet.",

        "ref_change_name_prompt": "Send your new name (up to 30 characters, no numbers).",
        "ref_change_name_invalid": "❌ Invalid name. Name must be up to 30 characters and cannot contain numbers. Please try again:",
        "ref_change_name_success": "✅ Your name has been updated to: **{new_name}**",

        "ref_help_text": (
            "ℹ️ **How Play Earning works**\n\n"
            "1. Tap 🧾 **Submit Order ID** and send your Google Play Order ID.\n"
            "2. Valid orders are credited to Available balance according to the approved GPC/Coupon rules.\n"
            "3. If an order is refunded on Google Play, the corresponding balance is reversed and marked as refunded.\n"
            "4. Tap 💰 **Withdraw Balance** to join the FIFO payment queue.\n"
            "5. Admin processes payouts in strict queue order.\n"
            "6. 👤 **My Profile** displays your current rates, balances, and payment details.\n"
            "7. 📄 **My All Orders** provides downloadable PDF order reports.\n"
            "8. Questions? Contact the admin."
        ),
        "tutorial_video_welcome_caption": "🎥 **{bot_name} Video Tutorial**\n\nWelcome to {bot_name}! Watch this short video tutorial to learn how to submit Google Play orders, track your earnings, and withdraw your funds.",
        "tutorial_video_help_caption": "🎥 **How to Use {bot_name} — Video Tutorial**\n\nHere is the step-by-step video guide explaining all features of the bot.",
        "btn_video_tutorial": "🎥 Video Tutorial",
        "btn_back_to_help": "⬅️ Back to Help",
        "ref_tutorial_1_text": (
            "🎬 **Tutorial #1: How to Submit Google Play Orders**\n\n"
            "1. Complete a legitimate in-app purchase on Google Play.\n"
            "2. Find your Order ID in your Google Play receipt (e.g. `GPA.1234-5678-9012-34567`).\n"
            "3. Tap **🧾 Submit Order ID** on the main menu.\n"
            "4. Send your Google Play Order ID.\n"
            "5. {bot_name} verifies your purchase authoritatively with Google Play.\n"
            "6. Eligible orders are immediately credited to your GPC or Coupon balance based on the approved 0.20 USD detection threshold."
        ),
        "ref_tutorial_11_text": (
            "🎬 **Tutorial #11: How to Withdraw Your Balance**\n\n"
            "1. Save your preferred payment method under **💳 Payment Method** (Binance UID, bKash, Nagad, Rocket, Upay, CellFin, Bank).\n"
            "2. Tap **💰 Withdraw Balance**.\n"
            "3. You will join the payment queue with a real FIFO position number (#N).\n"
            "4. The admin pays out requests sequentially in queue order.\n"
            "5. Once disbursed, your payment status is marked PAID with a transaction reference."
        ),

        "btn_file_dispute": "⚖️ File Dispute",
        "dispute_prompt_reason": "⚖️ **File Order Dispute**\n\n🧾 Order: `{order_code}` ({order_id})\n\nPlease provide the reason or explanation for your dispute:\n\nType /cancel to abort.",
        "dispute_already_exists": "⚠️ **Dispute Already Exists**\n\nA dispute has already been submitted for order `{order_code}` and is currently under review (Code: `{dispute_code}`). Please await admin review.",
        "dispute_submitted_success": "✅ **Dispute Submitted Successfully!**\n\n📌 Dispute Code: `{dispute_code}`\n🧾 Order: `{order_code}`\n\nOur administrative team will review your claim shortly.",
        "dispute_not_eligible": "❌ A dispute can only be filed for rejected or expired orders.",
        "dispute_not_found": "❌ The specified order was not found.",


        "empty_list": "📭 No records found.",
        "action_cancelled": "❌ The active action has been cancelled.",
        "error_generic": "⚠️ An unexpected error occurred. Please try again shortly.",
        "error_quota_exceeded": "⚠️ System is temporarily busy due to database rate limits. Please try again in a few moments.",
    },

    # =========================================================================
    # SIMPLIFIED CHINESE (简体中文) - Fully Translated
    # =========================================================================
    "zh": {
        "btn_main_menu": "🏠 主菜单",
        "btn_back": "⬅️ 返回",
        "btn_cancel": "❌ 取消",
        "btn_confirm": "✅ 确认",
        "btn_refresh": "🔄 刷新",

        "btn_submit_order": "📤 提交订单",
        "btn_my_orders": "📋 我的订单",
        "btn_my_balance": "💰 我的余额",
        "btn_withdraw": "💸 申请提现",
        "btn_payment_history": "💳 付款历史",
        "btn_transaction_history": "📜 交易明细",
        "btn_my_profile": "👤 个人资料",
        "btn_rewards_rates": "🏷️ 奖励与汇率",
        "btn_change_language": "🌐 切换语言",
        "btn_help_faq": "❓ 帮助与问答",
        "btn_terms_rules": "📜 条款与规则",
        "btn_contact_support": "📞 联系客服",
        "btn_payment_method": "📱 收款方式",
        "btn_notification_settings": "🔔 通知设置",
        "btn_withdrawal_history": "📑 提现记录",
        "btn_refer_earn": "🎁 邀请返利",
        "btn_history": "📜 历史记录",
        "btn_contact_admin": "📞 联系管理员",
        "btn_help_rules": "ℹ️ 帮助与规则",
        "btn_withdraw_methods": "💳 提现方式",
        "btn_ref_contact_admin": "📞 联系管理员",

        "onboarding_welcome": (
            "👋 **欢迎使用 {bot_name}！**\n\n"
            "请选择您的首选语言以继续：\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 请选择您的首选语言 / Please select your preferred language:",
        "language_changed": "✅ 语言已成功设置为简体中文。",

        "btn_admin_control_center": "📊 管理控制中心",
        "btn_admin_dashboard": "📊 控制面板",
        "btn_admin_review_orders": "🔎 审核订单",
        "btn_admin_manage_users": "👥 用户管理",
        "btn_admin_manage_payouts": "💸 提现管理",
        "btn_admin_rates_rewards": "⚙️ 费率与奖励",
        "btn_admin_reports": "📈 数据报表",
        "btn_admin_audit_logs": "📜 审计日志",
        "btn_admin_bot_settings": "🛠️ 系统设置",
        "btn_admin_pending_queue": "⏳ 待办队列",
        "btn_admin_block_user": "🚫 封禁/解封",
        "btn_admin_maintenance_mode": "🚧 维护模式",
        "btn_admin_announcements": "📢 发布公告",
        "btn_admin_seller_stats": "📊 卖家统计",
        "btn_admin_export_reports": "📥 导出报表",
        "btn_admin_broadcast": "📨 全员广播",
        "btn_admin_support_tickets": "🎫 客服工单",
        "btn_admin_disputes": "⚖️ 申诉处理",
        "btn_admin_verify_user": "🛡️ 认证用户",
        "btn_admin_commissions": "💰 手续费管理",
        "btn_admin_system_health": "🩺 系统健康",
        "btn_admin_exit": "🚪 退出管理后台",
        "btn_admin_broadcast_compose": "✍️ 撰写广播",
        "btn_admin_broadcast_confirm": "✅ 确认发送",
        "btn_admin_broadcast_cancel": "❌ 取消",
        "admin_dashboard_text": (
            "🛡️ **管理员控制中心**\n\n"
            "• 注册用户总数：**{total_users}**\n"
            "• 待审核订单：**{pending_orders}** 笔\n"
            "• 待处理提现：**{pending_payouts}** 笔\n"
            "• 平台累计已发奖励：{total_credited_bdt} BDT\n"
            "• 平台累计已付现金：{total_paid_bdt} BDT\n"
            "• 维护模式状态：**{maintenance}**"
        ),
        "admin_access_denied": "⛔ 权限不足。此控制面板仅限授权管理员访问。",
        "admin_broadcast_prompt": "📢 **撰写管理员全员广播**\n\n请输入要向所有已注册用户广播的公告内容。\n\n输入 /cancel 可取消操作。",
        "admin_broadcast_preview": "📢 **广播消息预览：**\n\n---\n{text}\n---\n\n👥 **接收人：** 所有已注册有效用户\n⚠️ **确认：** 您确定要向所有人发送此消息吗？",
        "admin_broadcast_sent": "✅ **广播发送成功！**\n\n📤 发送成功：`{sent_count}`\n❌ 发送失败：`{failed_count}`\n👥 目标总数：`{total_count}`",
        "admin_broadcast_cancelled": "❌ 广播已取消。",


        "welcome": (
            "欢迎，{name}！👋\n\n"
            "欢迎使用 **{bot_name}**。您可以在此安全提交 Google Play 订单以供人工审核，"
            "并通过 bKash 或 Nagad 安全提取已批准的奖励。\n\n"
            "请从下方菜单中选择所需选项："
        ),
        "menu_header": "📋 **主菜单 (Main Menu)**\n\n请选择一个选项：",

        "profile_no_payment_methods": "💳 尚未添加任何支付方式。\n\n➕ 请在个人设置中添加支付方式。",
        "profile_card": (
            "👤 Name: {user_name}\n"
            "🆔 Telegram ID: {telegram_id}\n"
            "💱 Rates: GPC {gpc_rate} BDT / Coupon {coupon_rate} BDT (per 1)\n"
            "Username: {username_display}\n\n"
            "✅ Available:\n"
            "• GPC: {gpc_balance}\n"
            "• Coupon: {coupon_balance}\n"
            "• Total: {total_balance} BDT\n\n"
            "Use Withdraw Balance option from menu to get payment.\n\n"
            "↩️ Refunded (deducted after a refund):\n"
            "• GPC: {refunded_gpc}\n"
            "• Coupon: {refunded_coupon}"
            "{payment_methods_section}"
        ),
        "balance_card": (
            "💰 **账户资金余额**\n\n"
            "• 可用余额：**{available_bdt} BDT**\n"
            "• 审核中冻结：{reserved_bdt} BDT\n"
            "• 累计已获奖励：{lifetime_credited_bdt} BDT\n"
            "• 累计已提取金额：{lifetime_paid_bdt} BDT\n\n"
            "ℹ️ *最低提现门槛：* {min_payout_bdt} BDT"
        ),
        "rewards_rates_card": (
            "🏷️ **奖励与汇率政策**\n\n"
            "📋 **当前汇率 (Current Rates):**\n\n"
            "**🎫 Coupon 费率:**\n"
            "• USD Coupon: 每 1 USD 奖励 **{rate_coupon_usd} BDT**\n"
            "• HKD Coupon: 每 8 HKD 奖励 **{rate_coupon_hkd} BDT**\n"
            "• CHF Coupon: 每 1 CHF 奖励 **{rate_coupon_chf} BDT**\n"
            "• SAR Coupon: 每 4 SAR 奖励 **{rate_coupon_sar} BDT**\n"
            "• EUR Coupon: 每 1.09 EUR 奖励 **{rate_coupon_eur} BDT**\n"
            "• JPY Coupon: 每 100 JPY 奖励 **{rate_coupon_jpy} BDT**\n"
            "• AUD Coupon: 每 1.4 AUD 奖励 **{rate_coupon_aud} BDT**\n"
            "• GBP Coupon: 每 1 GBP 奖励 **{rate_coupon_gbp} BDT**\n\n"
            "**🎮 GPC 费率 (人工审核):**\n"
            "• USA GPC (USD): 每 1 USD 奖励 **{rate_usa_gpc_usd} BDT**\n"
            "• HK GPC (HKD): 每 8 HKD 奖励 **{rate_hk_gpc_hkd} BDT**\n"
            "• CHF GPC (CHF): 每 1 CHF 奖励 **{rate_chf_gpc_chf} BDT**\n"
            "• Saudi GPC (SAR): 每 4 SAR 奖励 **{rate_sar_gpc_sar} BDT**\n"
            "• Euro GPC (EUR): 每 1.09 EUR 奖励 **{rate_eur_gpc_eur} BDT**\n"
            "• Japan GPC (JPY): 每 100 JPY 奖励 **{rate_jpy_gpc_jpy} BDT**\n"
            "• Australia GPC (AUD): 每 1.4 AUD 奖励 **{rate_aud_gpc_aud} BDT**\n"
            "• UK GPC (GBP): 每 1 GBP 奖励 **{rate_uk_gpc_gbp} BDT**\n\n"
            "• 最低提现金额：**{min_payout_bdt} BDT**\n"
            "• 手续费率：{commission}%\n\n"
            "⚠️ *声明：* 奖励仅适用于合法且人工审核通过的订单。GPC 订单需经管理员人工审核后发放。"
        ),
        "refer_earn_card": (
            "🎁 **邀请与返利计划 (Refer & Earn)**\n\n"
            "邀请好友使用 {bot_name}，赚取丰厚奖励！\n\n"
            "🔗 **您的专属邀请链接：**\n`{referral_link}`\n\n"
            "• 已邀请好友数：**{referrals_count} 人**\n"
            "• 好友首笔订单审核通过后，返利将自动计入账户。"
        ),
        "payment_method_card": (
            "📱 **收款钱包设置**\n\n"
            "配置用于提现打款的个人移动钱包：\n\n"
            "• 当前钱包渠道：**{method}**\n"
            "• 钱包账号：`{wallet_number}`\n\n"
            "点击下方按钮进行修改："
        ),
        "notification_settings_card": (
            "🔔 **通知偏好设置**\n\n"
            "管理您的订单审核状态与打款通知提醒：\n\n"
            "• 当前状态：**{status}**"
        ),
        "help_faq_text": (
            "❓ **帮助与常见问题 (FAQ)**\n\n"
            "**1. 如何提交订单？**\n"
            "在主菜单中点击“提交订单”，输入应用包名、Google Play 订单号及购买说明。\n\n"
            "**2. 奖励何时到账？**\n"
            "管理员将在工作时间内人工审核订单，审核通过后奖励立即计入您的余额。\n\n"
            "**3. 如何提现？**\n"
            "当可用余额达到最低提现门槛后，点击“申请提现”选择 bKash 或 Nagad 申请打款。"
        ),
        "terms_rules_text": (
            "📜 **服务条款与操作规则**\n\n"
            "1. **隐私安全：** 切勿透露您的 Google 密码、验证码或银行卡信息。\n"
            "2. **真实诚信：** 每笔订单仅限提交一次。严禁提交虚假或重复订单号。\n"
            "3. **核验性质：** 所有订单均由管理员根据政策人工核验；不代表 Google 官方确认。\n"
            "4. **款项发放：** 提现申请通过后，将在 24 至 72 小时内转账。"
        ),
        "support_text": (
            "📞 **客服支持与咨询**\n\n"
            "如有任何问题或需要协助，请联系官方客服团队：\n\n"
            "• Telegram 客服：[@popshotadmin](https://t.me/popshotadmin)\n"
            "• 工作时间：每日 10:00 - 22:00"
        ),

        "submit_order_intro": (
            "📤 **提交订单审核 (第 1/4 步)**\n\n"
            "请输入目标应用名称或包名（例如：`com.example.app`）："
        ),
        "submit_order_prompt_id": (
            "📝 **Google Play 订单号 (第 2/4 步)**\n\n"
            "请输入您的 Google Play 订单号（例如：`GPA.1234-5678-9012-34567`）："
        ),
        "submit_order_prompt_desc": (
            "🛍️ **商品说明与购买日期 (第 3/4 步)**\n\n"
            "请输入商品名称、内购道具说明及大致购买日期："
        ),
        "submit_order_prompt_confirm": (
            "📋 **提交确认 (第 4/4 步)**\n\n"
            "• 应用包名：`{package}`\n"
            "• 订单号：`{order_id}`\n"
            "• 详情：{desc}\n\n"
            "⚠️ *声明：* 本人保证具备提交此订单信息之合法授权。\n\n"
            "请点击下方按钮确认提交："
        ),
        "btn_skip": "⏭️ Skip",
        "submit_order_prompt_sku": (
            "🏷️ **Product SKU / Product ID**\n\n"
            "Enter the in-app product SKU/ID configured in Google Play Console (e.g. `toolkit_pro_lifetime`):"
        ),
        "submit_order_prompt_token": (
            "🔑 **Google Play Purchase Token**\n\n"
            "Enter the Google Play Purchase Token for instant automated verification.\n"
            "To submit for manual administrative review, tap the **Skip** button below:"
        ),
        "order_verified_success": (
            "🎉 **Purchase Successfully Verified & Approved!**\n\n"
            "• Order Tracking Code: `{order_code}`\n"
            "• Verification: ✅ `GOOGLE_API_CONFIRMED`\n"
            "• Reward Credited: **{reward_bdt} BDT** (Added to your balance)\n\n"
            "Purchase was authoritatively confirmed by official Google Play Developer API."
        ),
        "order_rejected_api": (
            "❌ **Verification Failed**\n\n"
            "Google Play Developer API reported this purchase token as invalid or canceled. "
            "The submission has been rejected and no reward was credited."
        ),
        "order_expired": (
            "❌ Order Expired\n\n"
            "Purchase Date: {purchase_date}\n"
            "Expiration Date: {expiration_date}\n\n"
            "This Google Play order is older than the allowed 30-day period and cannot be accepted."
        ),
        "order_before_today_2pm_bst": (
            "❌ Order Not Accepted (Before Dec 2, 2026 2:00 PM BST Cutoff)\n\n"
            "• Purchase Time: {purchase_time_bst}\n"
            "• Required Cutoff: Dec 2, 2026 at 2:00 PM BST (2026-12-02 14:00:00 Asia/Dhaka)\n\n"
            "Orders purchased before December 2, 2026 at 2:00 PM BST are not accepted. "
            "Only orders purchased from December 2, 2026 at 2:00 PM BST onward are accepted."
        ),
        "order_pending_api": (
            "⏳ **Purchase is Pending**\n\n"
            "Google Play reported that this purchase payment has not finalized yet. "
            "Your order is securely saved and will be processed once finalized."
        ),
        "order_duplicate_token_error": (
            "⛔ **Used Purchase Token Detected!**\n\n"
            "This Google Play Purchase Token has already been redeemed in our system. "
            "Replaying or reusing tokens is strictly prohibited."
        ),
        "order_submitted_success": (
            "✅ **订单提交成功！**\n\n"
            "• 追踪编号：`{order_code}`\n"
            "• 当前状态：⏳ `PENDING_REVIEW`（审核中）\n\n"
            "管理员审核完成后将向您发送通知。"
        ),
        "order_duplicate_error": (
            "⛔ **检测到重复订单！**\n\n"
            "订单号 `{order_id}` 已在系统中存在，请勿重复提交。"
        ),

        "btn_add_another_screenshot": "➕ 添加其他截图",
        "btn_remove_last_screenshot": "🗑️ 删除最后一张截图",
        "btn_review_screenshots": "📋 查看已上传截图",
        "btn_submit_for_verification": "✅ 提交以进行验证",

        "gpc_receipt_prompt": (
            "🧾 **Google Play GPC 订单提交**\n\n"
            "• 订单编号: `{order_id}`\n"
            "• 金额: `{amount} {currency}`\n"
            "• 预计收益: **৳{reward_bdt} BDT**\n"
            "• 类型: **GPC 订单 (待审核)**\n\n"
            "📸 **需要操作: 请附上购买收据截图**\n\n"
            "请发送/上传此订单的 **Google Play 购买收据电子邮件截图**。\n"
            "请确保截图清晰显示:\n"
            "  1. 订单编号 (匹配 `{order_id}`)\n"
            "  2. 购买日期和时间\n"
            "  3. 应用内商品名称\n"
            "  4. 支付金额和币种\n\n"
            "请立即以图片或文件形式发送截图。"
        ),
        "gpc_receipt_added": (
            "✅ **截图 {count}/3 已添加！**\n\n"
            "已上传收据截图:\n{screenshots_list}\n\n"
            "您最多可上传 3 张截图，或点击 **提交以进行验证** 继续。"
        ),
        "gpc_receipt_missing_error": "⚠️ 必须上传收据截图。请在提交前至少上传一张 Google Play 购买收据电子邮件截图。",
        "gpc_receipt_invalid_file": "❌ 不支持的文件格式。请上传图片截图 (JPG, PNG, WEBP)。",
        "gpc_receipt_file_too_large": "❌ 截图文件过大 (最大允许 20 MB)。",
        "gpc_receipt_removed": "🗑️ 已删除最后一张截图。剩余: {count} 张截图。",
        "gpc_receipt_review": "📋 **已上传收据截图 ({count})**:\n\n{screenshots_list}",

        "btn_ref_submit_order": "🧾 提交订单编号",
        "btn_ref_my_orders": "📋 我的订单",
        "btn_ref_balance": "💰 我的余额",
        "btn_ref_withdraw": "💰 申请提现",
        "btn_ref_contact_admin": "📞 联系管理员",
        "btn_ref_help": "ℹ️ 帮助与规则",

        "ref_submit_order_prompt": "🧾 请输入您的 Google Play 订单编号。\n\n例如：\nGPA.1234-1234-1234-12345",
        "ref_submit_order_duplicate": "❌ 该订单编号已被 {claimant} 提交。每个订单只能认领一次。",
        "ref_submit_order_invalid": "❌ 错误的 Google Play 订单编号格式。\n\n请输入有效的订单编号（例如：GPA.1234-1234-1234-12345）：",
        "ref_submit_order_success": (
            "✅ Order verified!\n"
            "Order: {google_play_order_id}\n"
            "Amount: {reward_quantity} {reward_type}\n"
            "Reward: {reward_bdt} BDT\n"
            "Credited to: Available balance\n\n"
            "💰 Your total balance now:\n"
            "• GPC: {current_gpc_balance}\n"
            "• Coupon: {current_coupon_balance}\n"
            "• Total: {current_total_bdt} BDT"
        ),
        "ref_submit_order_rejected": "❌ **订单验证失败**\n\n{reason}\n\n该订单无法发放奖励。",
        "ref_submit_order_pending": "⏳ **订单已加入审核队列**\n\n订单编号：`{order_id}`\n状态：`PENDING_REVIEW`\n\n{reason}",
        "ref_submit_order_gpc_pending": (
            "⏳ **GPC 订单已提交验证**\n\n"
            "🧾 订单编号：`{order_id}`\n"
            "📦 类别：**GPC**\n"
            "💲 舍入金额：`{rounded_amount}` {currency}\n"
            "💰 预计奖励：`{reward_bdt}` BDT\n"
            "状态：`PENDING_VERIFICATION`\n\n"
            "管理员审核通过后将直接转入您的可用余额。"
        ),

        "withdraw_intro": (
            "💸 **提现申请表**\n\n"
            "• 可用余额：**{available_bdt} BDT**\n"
            "• 最低提现金额：{min_payout_bdt} BDT\n\n"
            "请选择您的提现收款渠道："
        ),
        "withdraw_prompt_wallet": (
            "📱 **输入收款账号**\n\n"
            "请输入您的 {method} 钱包手机号（11位数字，例如：`01712345678`）："
        ),
        "withdraw_prompt_amount": (
            "💵 **提现金额**\n\n"
            "请输入您要提现的整数金额（例如：`50`）："
        ),
        "withdraw_submitted_success": (
            "✅ **提现申请已受理！**\n\n"
            "• 提现单号：`{payout_code}`\n"
            "• 金额：**{amount_bdt} BDT**\n"
            "• 渠道：{method}（{wallet}）\n"
            "• 状态：⏳ `REQUESTED`（待打款）\n\n"
            "该金额已安全冻结。人工转账完成后将向您发送流水号。"
        ),
        "withdraw_error_amount": "❌ 提现金额低于最低限制或超过可用余额。",
        "withdraw_error_wallet": "❌ 请输入有效的 11 位孟加拉手机号码。",

        "ref_withdraw_confirm_summary": (
            "📋 **提现确认 (Withdrawal Confirmation)**\n\n"
            "• 提现金额: **{amount_bdt} BDT**\n"
            "• 收款渠道: **{method}**\n"
            "• 账号 / 详情: `{masked_wallet}`\n"
            "• 可用余额: `{available_bdt}` BDT\n"
            "• 最低限额: `{min_payout_bdt}` BDT\n\n"
            "您确定要提交这笔提现申请吗？"
        ),
        "ref_withdraw_confirm_summary_binance": (
            "📋 **提现确认 (Withdrawal Confirmation)**\n\n"
            "• 提现金额: **{amount_bdt} BDT**\n"
            "• 汇率: **{binance_rate} BDT = 1 USDT**\n"
            "• 实际到账金额: **{amount_usdt} USDT**\n"
            "• 结算币种: **USDT**\n"
            "• 收款渠道: **{method}**\n"
            "• 账号 / 详情: `{masked_wallet}`\n"
            "• 可用余额: `{available_bdt}` BDT\n"
            "• 最低限额: `{min_payout_bdt}` BDT\n\n"
            "您确定要提交这笔提现申请吗？"
        ),
        "ref_withdraw_success": (
            "✅ **提现申请已提交！**\n\n"
            "⏳ 您已加入打款队列。\n"
            "当前排队位次: **#{position}**\n"
            "金额: `{amount}` BDT\n"
            "渠道: **{method}** ({wallet})\n\n"
            "请耐心等待，管理员将按顺序进行打款。"
        ),
        "ref_withdraw_success_binance": (
            "✅ **提现申请已提交！**\n\n"
            "⏳ 您已加入打款队列。\n"
            "当前排队位次: **#{position}**\n"
            "原扣减金额: `{amount}` BDT\n"
            "兑换汇率: `{binance_rate} BDT = 1 USDT`\n"
            "到账金额: **{amount_usdt} USDT**\n"
            "结算币种: **USDT**\n"
            "收款渠道: **{method}** ({wallet})\n\n"
            "请耐心等待，管理员将按顺序进行打款。"
        ),

        "cellfin_prompt_name": "Send your CellFin account name (English letters only, maximum 30 characters).",
        "cellfin_prompt_mobile": "Send your CellFin mobile number (11 digits, e.g. 01712345678).",
        "cellfin_saved_success": "✅ CellFin (IBBL) saved successfully!",
        "cellfin_invalid_name": "❌ 无效的 CellFin 账户名称。仅限英文字母，最多 30 个字符。请重试：",
        "cellfin_invalid_mobile": "❌ 无效的 CellFin 手机号码。必须是以 01 开头的 11 位孟加拉国手机号码（例如 01712345678）。请重试：",
        "cellfin_cancelled": "❌ CellFin 设置已取消。",
        "cellfin_delete_confirm_prompt": "⚠️ 您确定要删除已保存的 CellFin (IBBL) 信息吗？",
        "cellfin_deleted_success": "✅ CellFin (IBBL) 已成功删除。",

        "maintenance_notice": "🚧 **系统维护中**\n\n系统正在维护升级，新订单提交与提现功能暂时关闭，请稍后再试。",
        "order_submissions_paused": "⏸️ **订单提交暂停**\n\n管理员已暂时关闭订单提交功能，请稍后再试。",
        "withdrawals_paused": "⏸️ **提现功能暂停**\n\n管理员已暂时关闭提现功能，请稍后再试。",
        "ref_withdraw_amount_above_max": "⚠️ **超过单次最大提现限额！**\n\n• 单次最大提现限额：`{max_payout_bdt}` BDT\n\n请输入限额内的提现金额。",

        "empty_list": "📭 暂无记录。",
        "action_cancelled": "❌ 当前操作已取消。",
        "error_generic": "⚠️ 发生意外错误，请稍后重试。",
        "error_quota_exceeded": "⚠️ 系统当前繁忙或达到速率限制，请稍后重试。",
    },

    # =========================================================================
    # RUSSIAN (Русский)
    # =========================================================================
    "ru": {
        "btn_main_menu": "🏠 Главное меню",
        "btn_back": "⬅️ Назад",
        "btn_cancel": "❌ Отмена",
        "btn_confirm": "✅ Подтвердить",
        "btn_refresh": "🔄 Обновить",

        "btn_submit_order": "📤 Отправить заказ",
        "btn_my_orders": "📋 Мои заказы",
        "btn_my_balance": "💰 Мой баланс",
        "btn_withdraw": "💸 Вывести средства",
        "btn_payment_history": "💳 История выплат",
        "btn_transaction_history": "📜 История операций",
        "btn_my_profile": "👤 Мой профиль",
        "btn_rewards_rates": "🏷️ Награды и курсы",
        "btn_change_language": "🌐 Сменить язык",
        "btn_help_faq": "❓ Помощь и FAQ",
        "btn_terms_rules": "📜 Правила сервиса",
        "btn_contact_support": "📞 Поддержка",
        "btn_payment_method": "📱 Способ оплаты",
        "btn_notification_settings": "🔔 Уведомления",
        "btn_withdrawal_history": "📑 Заявки на вывод",
        "btn_refer_earn": "🎁 Рефералы",

        "onboarding_welcome": (
            "👋 **Добро пожаловать в {bot_name}!**\n\n"
            "Пожалуйста, выберите предпочитаемый язык:\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 Пожалуйста, выберите язык / Please select your preferred language:",
        "language_changed": "✅ Язык успешно изменен на Русский.",

        "welcome": (
            "Добро пожаловать, {name}! 👋\n\n"
            "Добро пожаловать в **{bot_name}**. Отправляйте данные заказов Google Play на ручную проверку "
            "и безопасно выводите награды через bKash или Nagad.\n\n"
            "Пожалуйста, выберите действие в меню ниже:"
        ),
        "menu_header": "📋 **Главное меню (Main Menu)**\n\nПожалуйста, выберите действие:",
    },

    # =========================================================================
    # HINDI (हिन्दी)
    # =========================================================================
    "hi": {
        "btn_main_menu": "🏠 मुख्य मेनू",
        "btn_back": "⬅️ पीछे जाएं",
        "btn_cancel": "❌ रद्द करें",
        "btn_confirm": "✅ पुष्टि करें",
        "btn_refresh": "🔄 रीफ्रेश करें",

        "btn_submit_order": "📤 ऑर्डर सबमिट करें",
        "btn_my_orders": "📋 मेरे ऑर्डर्स",
        "btn_my_balance": "💰 मेरा बैलेंस",
        "btn_withdraw": "💸 निकासी करें",
        "btn_payment_history": "💳 भुगतान इतिहास",
        "btn_transaction_history": "📜 लेन-देन विवरण",
        "btn_my_profile": "👤 मेरी प्रोफ़ाइल",
        "btn_rewards_rates": "🏷️ रिवॉर्ड और दरें",
        "btn_change_language": "🌐 भाषा बदलें",
        "btn_help_faq": "❓ सहायता और FAQ",
        "btn_terms_rules": "📜 नियम और शर्तें",
        "btn_contact_support": "📞 सहायता संपर्क",
        "btn_payment_method": "📱 भुगतान विधि",
        "btn_notification_settings": "🔔 सूचना सेटिंग्स",
        "btn_withdrawal_history": "📑 निकासी इतिहास",
        "btn_refer_earn": "🎁 रेफर करें और कमाएं",

        "onboarding_welcome": (
            "👋 **{bot_name} में आपका स्वागत है!**\n\n"
            "कृपया जारी रखने के लिए अपनी पसंदीदा भाषा चुनें:\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 कृपया अपनी भाषा चुनें / Please select your preferred language:",
        "language_changed": "✅ भाषा सफलतापूर्वक हिन्दी में बदल दी गई है।",

        "welcome": (
            "स्वागत है, {name}! 👋\n\n"
            "**{bot_name}** में आपका स्वागत है। यहां आप Google Play ऑर्डर की जानकारी सत्यापन के लिए "
            "सबमिट कर सकते हैं और bKash या Nagad के माध्यम से पुरस्कार निकाल सकते हैं।\n\n"
            "कृपया नीचे दिए गए मेनू से एक विकल्प चुनें:"
        ),
        "menu_header": "📋 **मुख्य मेनू (Main Menu)**\n\nकृपया एक विकल्प चुनें:",
    },

    # =========================================================================
    # ARABIC (العربية)
    # =========================================================================
    "ar": {
        "btn_main_menu": "🏠 القائمة الرئيسية",
        "btn_back": "⬅️ رجوع",
        "btn_cancel": "❌ إلغاء",
        "btn_confirm": "✅ تأكيد",
        "btn_refresh": "🔄 تحديث",

        "btn_submit_order": "📤 إرسال طلب",
        "btn_my_orders": "📋 طلباتي",
        "btn_my_balance": "💰 رصيدي",
        "btn_withdraw": "💸 سحب الأرباح",
        "btn_payment_history": "💳 سجل المدفوعات",
        "btn_transaction_history": "📜 سجل المعاملات",
        "btn_my_profile": "👤 ملفي الشخصي",
        "btn_rewards_rates": "🏷️ المكافآت والأسعار",
        "btn_change_language": "🌐 تغيير اللغة",
        "btn_help_faq": "❓ المساعدة والأسئلة",
        "btn_terms_rules": "📜 الشروط والقواعد",
        "btn_contact_support": "📞 الدعم الفني",
        "btn_payment_method": "📱 وسيلة الدفع",
        "btn_notification_settings": "🔔 إعدادات الإشعارات",
        "btn_withdrawal_history": "📑 سجل السحوبات",
        "btn_refer_earn": "🎁 الإحالة والربح",

        "onboarding_welcome": (
            "👋 **مرحباً بك في {bot_name}!**\n\n"
            "يرجى تحديد لغتك المفضلة للمتابعة:\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 يرجى اختيار اللغة / Please select your preferred language:",
        "language_changed": "✅ تم تغيير اللغة إلى العربية بنجاح.",

        "welcome": (
            "مرحباً، {name}! 👋\n\n"
            "أهلاً بك في **{bot_name}**. يمكنك تقديم تفاصيل طلبات Google Play للمراجعة اليدوية "
            "وسحب المكافآت المؤهلة بكل أمان.\n\n"
            "يرجى اختيار أحد الخيارات من القائمة أدناه:"
        ),
        "menu_header": "📋 **القائمة الرئيسية (Main Menu)**\n\nيرجى تحديد اختيارك:",
    },

    # =========================================================================
    # URDU (اردو)
    # =========================================================================
    "ur": {
        "btn_main_menu": "🏠 مرکزی مینو",
        "btn_back": "⬅️ واپس",
        "btn_cancel": "❌ منسوخ کریں",
        "btn_confirm": "✅ تصدیق کریں",
        "btn_refresh": "🔄 ریفریش",

        "btn_submit_order": "📤 آرڈر جمع کریں",
        "btn_my_orders": "📋 میرے آرڈرز",
        "btn_my_balance": "💰 میرا بیلنس",
        "btn_withdraw": "💸 رقم نکالیں",
        "btn_payment_history": "💳 ادائیگی کی تاریخ",
        "btn_transaction_history": "📜 ٹرانزیکشن ہسٹری",
        "btn_my_profile": "👤 میری پروفائل",
        "btn_rewards_rates": "🏷️ انعامات اور ریٹ",
        "btn_change_language": "🌐 زبان تبدیل کریں",
        "btn_help_faq": "❓ مدد اور عمومی سوالات",
        "btn_terms_rules": "📜 شرائط و قواعد",
        "btn_contact_support": "📞 سپورٹ",
        "btn_payment_method": "📱 ادائیگی کا طریقہ",
        "btn_notification_settings": "🔔 نوٹیفکیشن سیٹنگز",
        "btn_withdrawal_history": "📑 نکلوانے کی ہسٹری",
        "btn_refer_earn": "🎁 ریفرل اور کمائیں",

        "onboarding_welcome": (
            "👋 **{bot_name} میں خوش آمدید!**\n\n"
            "براہ کرم جاری رکھنے کے لیے اپنی پسندیدہ زبان منتخب کریں:\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 براہ کرم زبان منتخب کریں / Please select your preferred language:",
        "language_changed": "✅ زبان کامیابی کے ساتھ اردو میں تبدیل کر دی گئی ہے۔",

        "welcome": (
            "خوش آمدید، {name}! 👋\n\n"
            "**{bot_name}** میں خوش آمدید۔ آپ جائزے کے لیے گوگل پلے آرڈر کی معلومات جمع کروا سکتے ہیں "
            "اور اپنے انعامات بآسانی نکال سکتے ہیں۔\n\n"
            "براہ کرم نیچے دیے گئے مینو سے مطلوبہ آپشن منتخب کریں:"
        ),
        "menu_header": "📋 **مرکزی مینو (Main Menu)**\n\nبراہ کرم ایک آپشن منتخب کریں:",
    },

    # =========================================================================
    # SPANISH (Español)
    # =========================================================================
    "es": {
        "btn_main_menu": "🏠 Menú Principal",
        "btn_back": "⬅️ Volver",
        "btn_cancel": "❌ Cancelar",
        "btn_confirm": "✅ Confirmar",
        "btn_refresh": "🔄 Actualizar",

        "btn_submit_order": "📤 Enviar Pedido",
        "btn_my_orders": "📋 Mis Pedidos",
        "btn_my_balance": "💰 Mi Saldo",
        "btn_withdraw": "💸 Retirar Fondos",
        "btn_payment_history": "💳 Historial de Pagos",
        "btn_transaction_history": "📜 Historial de Transacciones",
        "btn_my_profile": "👤 Mi Perfil",
        "btn_rewards_rates": "🏷️ Recompensas y Tarifas",
        "btn_change_language": "🌐 Cambiar Idioma",
        "btn_help_faq": "❓ Ayuda y FAQ",
        "btn_terms_rules": "📜 Términos y Reglas",
        "btn_contact_support": "📞 Soporte Técnico",
        "btn_payment_method": "📱 Método de Pago",
        "btn_notification_settings": "🔔 Notificaciones",
        "btn_withdrawal_history": "📑 Historial de Retiros",
        "btn_refer_earn": "🎁 Recomendar y Ganar",

        "onboarding_welcome": (
            "👋 **¡Bienvenido a {bot_name}!**\n\n"
            "Por favor seleccione su idioma preferido para continuar:\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 Por favor seleccione su idioma / Please select your preferred language:",
        "language_changed": "✅ El idioma se ha cambiado correctamente a Español.",

        "welcome": (
            "¡Bienvenido, {name}! 👋\n\n"
            "Bienvenido a **{bot_name}**. Envíe la información de sus pedidos de Google Play para revisión manual "
            "y retire sus recompensas de forma segura.\n\n"
            "Seleccione una opción del menú siguiente:"
        ),
        "menu_header": "📋 **Menú Principal (Main Menu)**\n\nPor favor seleccione una opción:",
    },

    # =========================================================================
    # FRENCH (Français)
    # =========================================================================
    "fr": {
        "btn_main_menu": "🏠 Menu Principal",
        "btn_back": "⬅️ Retour",
        "btn_cancel": "❌ Annuler",
        "btn_confirm": "✅ Confirmer",
        "btn_refresh": "🔄 Actualiser",

        "btn_submit_order": "📤 Soumettre Commande",
        "btn_my_orders": "📋 Mes Commandes",
        "btn_my_balance": "💰 Mon Solde",
        "btn_withdraw": "💸 Retirer des Fonds",
        "btn_payment_history": "💳 Historique des Paiements",
        "btn_transaction_history": "📜 Historique des Transactions",
        "btn_my_profile": "👤 Mon Profil",
        "btn_rewards_rates": "🏷️ Récompenses et Tarifs",
        "btn_change_language": "🌐 Changer de Langue",
        "btn_help_faq": "❓ Aide & FAQ",
        "btn_terms_rules": "📜 Règles et Conditions",
        "btn_contact_support": "📞 Support Client",
        "btn_payment_method": "📱 Mode de Paiement",
        "btn_notification_settings": "🔔 Notifications",
        "btn_withdrawal_history": "📑 Historique des Retraits",
        "btn_refer_earn": "🎁 Parrainer et Gagner",

        "onboarding_welcome": (
            "👋 **Bienvenue sur {bot_name} !**\n\n"
            "Veuillez choisir votre langue préférée pour continuer :\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 Veuillez choisir votre langue / Please select your preferred language:",
        "language_changed": "✅ La langue a été changée avec succès en Français.",

        "welcome": (
            "Bienvenue, {name} ! 👋\n\n"
            "Bienvenue sur **{bot_name}**. Soumettez les détails de vos commandes Google Play pour vérification manuelle "
            "et retirez vos récompenses en toute sécurité.\n\n"
            "Veuillez sélectionner une option dans le menu ci-dessous :"
        ),
        "menu_header": "📋 **Menu Principal (Main Menu)**\n\nVeuillez sélectionner une option :",
    },

    # =========================================================================
    # PORTUGUESE (Português)
    # =========================================================================
    "pt": {
        "btn_main_menu": "🏠 Menu Principal",
        "btn_back": "⬅️ Voltar",
        "btn_cancel": "❌ Cancelar",
        "btn_confirm": "✅ Confirmar",
        "btn_refresh": "🔄 Atualizar",

        "btn_submit_order": "📤 Enviar Pedido",
        "btn_my_orders": "📋 Meus Pedidos",
        "btn_my_balance": "💰 Meu Saldo",
        "btn_withdraw": "💸 Sacar Fundos",
        "btn_payment_history": "💳 Histórico de Pagamentos",
        "btn_transaction_history": "📜 Histórico de Transações",
        "btn_my_profile": "👤 Meu Perfil",
        "btn_rewards_rates": "🏷️ Recompensas e Taxas",
        "btn_change_language": "🌐 Mudar Idioma",
        "btn_help_faq": "❓ Ajuda e FAQ",
        "btn_terms_rules": "📜 Termos e Regras",
        "btn_contact_support": "📞 Suporte",
        "btn_payment_method": "📱 Método de Pagamento",
        "btn_notification_settings": "🔔 Notificações",
        "btn_withdrawal_history": "📑 Histórico de Saques",
        "btn_refer_earn": "🎁 Indicar e Ganhar",

        "onboarding_welcome": (
            "👋 **Bem-vindo ao {bot_name}!**\n\n"
            "Por favor, selecione seu idioma preferido para continuar:\n"
            "Please select your preferred language to continue:"
        ),
        "select_language": "🌐 Por favor selecione seu idioma / Please select your preferred language:",
        "language_changed": "✅ O idioma foi alterado com sucesso para Português.",

        "welcome": (
            "Bem-vindo, {name}! 👋\n\n"
            "Bem-vindo ao **{bot_name}**. Envie informações de pedidos do Google Play para revisão manual "
            "e retire suas recompensas com segurança.\n\n"
            "Selecione uma opção no menu abaixo:"
        ),
        "menu_header": "📋 **Menu Principal (Main Menu)**\n\nPor favor, selecione uma opção:",
    },
}


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        if key in ("bot_name", "bot_display_name"):
            try:
                from config import get_bot_display_name
                return get_bot_display_name()
            except Exception:
                import os
                return os.getenv("BOT_DISPLAY_NAME", "").strip() or os.getenv("BOT_NAME", "").strip() or "PlayOrderBot"
        if key in ("binance_rate", "binance_usdt_bdt_rate"):
            try:
                from config import get_binance_usdt_bdt_rate, format_binance_rate
                return format_binance_rate(get_binance_usdt_bdt_rate())
            except Exception:
                return "129"
        return f"{{{key}}}"


def get_message(key: str, lang: str = "bn", **kwargs: Any) -> str:
    """Retrieve localized message string with safe fallback and interpolation."""
    lang_code = lang if lang in MESSAGES else "bn"
    lang_dict = MESSAGES.get(lang_code, MESSAGES.get("bn", {}))

    template = lang_dict.get(key)
    if template is None:
        # Fallback to English, then Bengali
        template = MESSAGES.get("en", {}).get(key)
        if template is None:
            template = MESSAGES.get("bn", {}).get(key, f"[{key}]")

    if key in ("profile_card", "ref_profile_card"):
        kwargs.setdefault("gpc_rate", 80)
        kwargs.setdefault("coupon_rate", 70)
        if "binance_rate" not in kwargs:
            try:
                from config import get_binance_usdt_bdt_rate, format_binance_rate
                kwargs["binance_rate"] = format_binance_rate(get_binance_usdt_bdt_rate())
            except Exception:
                kwargs["binance_rate"] = "129"
        kwargs.setdefault("ratio_usd", "1")
        kwargs.setdefault("ratio_hkd", "8")
        kwargs.setdefault("ratio_chf", "1")
        kwargs.setdefault("ratio_sar", "4")
        kwargs.setdefault("ratio_eur", "1.09")
        kwargs.setdefault("ratio_jpy", "100")
        kwargs.setdefault("ratio_aud", "1.4")

        u_name = kwargs.get("user_name") or kwargs.get("user_full_name") or kwargs.get("display_name") or "User"
        kwargs.setdefault("user_name", u_name)
        kwargs.setdefault("user_full_name", u_name)
        kwargs.setdefault("display_name", u_name)
        if "telegram_id" in kwargs:
            kwargs["telegram_id"] = str(kwargs["telegram_id"]).replace("`", "").strip()
        else:
            kwargs.setdefault("telegram_id", "0")

        # username handling
        uname = kwargs.get("username")
        uname_disp = kwargs.get("username_display")
        if uname_disp:
            clean_disp = str(uname_disp).replace("`", "").strip()
            kwargs["username_display"] = clean_disp
        elif uname and str(uname).strip() and str(uname).strip().lower() != "none":
            clean_u = str(uname).strip().lstrip("@")
            kwargs["username_display"] = f"@{clean_u}"
        else:
            kwargs["username_display"] = "None"

        # balances
        gpc_bal = kwargs.get("gpc_balance") or kwargs.get("available_gpc") or "0"
        kwargs.setdefault("gpc_balance", gpc_bal)
        kwargs.setdefault("available_gpc", gpc_bal)

        cpn_bal = kwargs.get("coupon_balance") or kwargs.get("available_coupon") or "0"
        kwargs.setdefault("coupon_balance", cpn_bal)
        kwargs.setdefault("available_coupon", cpn_bal)

        tot_bal = kwargs.get("total_balance") or kwargs.get("total_available_bdt") or "0"
        kwargs.setdefault("total_balance", tot_bal)
        kwargs.setdefault("total_available_bdt", tot_bal)

        ref_gpc = kwargs.get("refunded_gpc") or "0"
        kwargs.setdefault("refunded_gpc", ref_gpc)

        ref_cpn = kwargs.get("refunded_coupon") or "0"
        kwargs.setdefault("refunded_coupon", ref_cpn)

        # payment methods section handling
        if "payment_methods_section" not in kwargs:
            pm_disp = kwargs.get("payment_methods_display")
            no_pm = get_message("profile_no_payment_methods", lang)
            if pm_disp and pm_disp.strip() and pm_disp.strip() != no_pm.strip() and "No payment method" not in pm_disp and "কোনো পেমেন্ট মাধ্যম" not in pm_disp and "尚未添加任何支付方式" not in pm_disp:
                kwargs["payment_methods_section"] = f"\n\n💳 Payment Methods:\n{pm_disp.strip()}"
            else:
                kwargs["payment_methods_section"] = ""
        kwargs.setdefault("payment_methods_display", "")

    if key in ("ref_submit_order_success", "order_verified_success"):
        oid = kwargs.get("google_play_order_id") or kwargs.get("order_id") or kwargs.get("raw_order_id") or "N/A"
        kwargs.setdefault("google_play_order_id", oid)
        kwargs.setdefault("order_id", oid)

        qty = kwargs.get("reward_quantity") or kwargs.get("amount") or kwargs.get("rounded_amount") or "0"
        kwargs.setdefault("reward_quantity", qty)
        kwargs.setdefault("amount", qty)

        rtype = kwargs.get("reward_type") or kwargs.get("category") or "GPC"
        kwargs.setdefault("reward_type", rtype)
        kwargs.setdefault("category", rtype)

        gpc_b = kwargs.get("current_gpc_balance") or kwargs.get("gpc_balance") or kwargs.get("available_gpc") or "0"
        kwargs.setdefault("current_gpc_balance", gpc_b)
        kwargs.setdefault("gpc_balance", gpc_b)

        cpn_b = kwargs.get("current_coupon_balance") or kwargs.get("coupon_balance") or kwargs.get("available_coupon") or "0"
        kwargs.setdefault("current_coupon_balance", cpn_b)
        kwargs.setdefault("coupon_balance", cpn_b)

        # reward_bdt
        rew_bdt = kwargs.get("reward_bdt") or kwargs.get("reward_amount_bdt") or kwargs.get("order_reward_bdt")
        if rew_bdt is None and kwargs.get("reward_amount_minor"):
            try:
                min_val = int(kwargs["reward_amount_minor"])
                rew_bdt = f"{min_val / 100.0:.2f}" if (min_val % 100) != 0 else str(min_val // 100)
            except Exception:
                pass
        if rew_bdt is None:
            try:
                q_val = float(qty)
                rate = 80.0 if str(rtype).upper() == "GPC" else 70.0
                calc_rew = q_val * rate
                rew_bdt = f"{calc_rew:.2f}" if calc_rew % 1 != 0 else str(int(calc_rew))
            except Exception:
                rew_bdt = "0"
        kwargs.setdefault("reward_bdt", rew_bdt)
        kwargs.setdefault("order_reward_bdt", rew_bdt)

        tot_b = kwargs.get("current_total_bdt") or kwargs.get("total_balance") or kwargs.get("total_available_bdt") or kwargs.get("reward_bdt") or "0"
        kwargs.setdefault("current_total_bdt", tot_b)
        kwargs.setdefault("total_balance", tot_b)

    if "{bot_name}" in template or "{bot_display_name}" in template or "{binance_rate}" in template or kwargs:
        try:
            return template.format_map(_SafeDict(kwargs))
        except Exception:
            return template

    return template
