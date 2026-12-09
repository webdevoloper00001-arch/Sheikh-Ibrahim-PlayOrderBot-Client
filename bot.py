"""
PlayOrderBot - Telegram Bot Entry Point

This module provides the main entry point for PlayOrderBot using python-telegram-bot (v22+).
Features:
- Thread-safe SQLite persistence with WAL mode & foreign keys
- Services for Users, Orders, Immutable Ledger, and Manual Payouts
- ConversationHandlers for Order Submission and bKash/Nagad Withdrawals
- Centralized bilingual routing for user features
- Secure error handling and secret protection
"""

import logging
import os
import sys
from typing import Any, Dict, Optional
from dotenv import load_dotenv
from telegram import Update
from telegram.request import HTTPXRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)
from config import load_config
from app.database.connection import Database
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.google_play_service import GooglePlayService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService, AuditService
from app.services.support_service import SupportService
from app.services.channel_service import ChannelService
from app.handlers.channel_guard import channel_membership_guard, verify_channel_join_callback
from app.handlers.common import (
    start_handler,
    help_handler,
    menu_handler,
    language_handler,
    cancel_handler,
    callback_router,
    admin_command_handler,
)
from app.health_server import start_health_server, stop_health_server
from app.handlers.user_handlers import (
    ORDER_PACKAGE,
    ORDER_SKU,
    ORDER_TOKEN,
    ORDER_ID,
    ORDER_DESC,
    ORDER_CONFIRM,
    start_order_submission,
    order_package_received,
    order_sku_received,
    order_sku_skipped,
    order_token_received,
    order_token_skipped,
    order_id_received,
    order_desc_received,
    order_confirmed,
    WITHDRAW_METHOD,
    WITHDRAW_WALLET,
    WITHDRAW_AMOUNT,
    WITHDRAW_CONFIRM,
    start_withdrawal,
    withdraw_method_selected,
    withdraw_wallet_received,
    withdraw_amount_received,
    withdraw_confirmed,
    cancel_conversation,
    ref_handle_menu_text_message,
    ref_handle_screenshot_upload,
)
from app.localization.messages import get_message

# Configure structured logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger("PlayOrderBot")


_ERROR_REPLY_DEDUP_TS: Dict[int, float] = {}


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Safely log errors caused by updates without exposing sensitive credentials or spamming duplicate replies."""
    logger.error(
        "Exception encountered while handling update: %s",
        context.error,
        exc_info=context.error,
    )
    if getattr(update, "effective_message", None) is not None and (not isinstance(Update, type) or isinstance(update, Update)):
        try:
            uid = getattr(update.effective_user, "id", None) or getattr(update.effective_chat, "id", None)
            if uid is not None:
                import time as _time
                now_ts = _time.time()
                last_ts = _ERROR_REPLY_DEDUP_TS.get(int(uid), 0.0)
                if last_ts > 0 and (now_ts - last_ts) < 60.0:
                    return
                if len(_ERROR_REPLY_DEDUP_TS) >= 500:
                    _ERROR_REPLY_DEDUP_TS.clear()
                _ERROR_REPLY_DEDUP_TS[int(uid)] = now_ts
            lang = "en"
            if context.user_data and "lang" in context.user_data:
                lang = str(context.user_data["lang"])
            from app.database.base_repository import is_quota_exceeded_error
            if context.error and is_quota_exceeded_error(context.error):
                msg_key = "error_quota_exceeded"
            else:
                msg_key = "error_generic"
            await update.effective_message.reply_text(
                get_message(msg_key, lang)
            )
        except Exception:
            pass


def create_application(
    firestore_repo: Optional[Any] = None,
    is_webhook: bool = False,
    channel_service: Optional[ChannelService] = None,
) -> Application:
    """Build and configure the Application instance with services and handlers."""
    try:
        app_config = load_config()
    except Exception as exc:
        logger.error("Failed to load application configuration: %s", type(exc).__name__)
        raise RuntimeError(f"Application configuration failed: {type(exc).__name__}") from exc

    app_config.ensure_directories()

    # Initialize ChannelService for mandatory subscription checks
    if channel_service is None:
        channel_service = ChannelService(
            channel_username=app_config.official_channel_username,
            channel_url=app_config.official_channel_url,
            channel_id=app_config.official_channel_id,
        )
    logger.info(
        "Official channel subscription requirement active: %s (%s)",
        channel_service.channel_username,
        channel_service.channel_url,
    )

    # Initialize SQLite / In-Memory Repository & Services (100% self-contained, WAL mode)
    if firestore_repo is None:
        from app.database.sqlite_repo import SQLiteRepository

        db_target = getattr(app_config, "database_path", None)
        if db_target:
            try:
                Path(db_target).parent.mkdir(parents=True, exist_ok=True)
            except OSError as dir_exc:
                logger.warning("Could not pre-create SQLite directory for %s: %s", db_target, dir_exc)

        hf_restored = False
        try:
            from app.services.db_backup_sync import restore_db_from_hf_if_needed
            hf_res = restore_db_from_hf_if_needed(db_target)
            hf_restored = bool(isinstance(hf_res, dict) and hf_res.get("restored"))
        except Exception as hf_restore_exc:
            logger.warning("Startup HF SQLite restore check note: %s", hf_restore_exc)

        firestore_repo = SQLiteRepository(db_path=getattr(app_config, "database_path", None), use_mock=False)
        try:
            from app.services.backup_service import BackupService
            BackupService.auto_restore_from_telegram_if_empty(
                firestore_repo,
                db=getattr(firestore_repo, "db", None),
                admin_ids=getattr(app_config, "admin_ids", None),
                bot_token=getattr(app_config, "bot_token", None),
                allow_richer_restore=hf_restored,
            )
        except Exception as restore_exc:
            logger.warning("Startup auto-restore check note: %s", restore_exc)
        try:
            from app.services.db_backup_sync import start_periodic_backup_worker
            start_periodic_backup_worker(getattr(firestore_repo, "db_path", None))
        except Exception as hf_worker_exc:
            logger.warning("HF periodic backup worker note: %s", hf_worker_exc)
        ok, verify_msg = firestore_repo.verify_connection()
        if not ok:
            logger.warning("SQLite repository startup verification note: %s", verify_msg)
        logger.info(
            "Initialized SQLiteRepository for PlayOrderBot (path=%s)",
            getattr(firestore_repo, "db_path", "default"),
        )

    disable_db = os.getenv("DISABLE_DATABASE", "").lower() in ("true", "1", "yes") or not getattr(app_config, "database_path", None)
    db = None if (disable_db or firestore_repo is not None) else Database(app_config.database_path)
    if db is None and firestore_repo is None:
        logger.info("Operating in-memory without database dependency (DISABLE_DATABASE=%s)", disable_db)

    user_service = UserService(db, firestore_repo=firestore_repo)
    ledger_service = LedgerService(db, firestore_repo=firestore_repo)
    if firestore_repo is not None and os.getenv("DISABLE_STARTUP_RECONCILE", "").strip().lower() not in ("1", "true", "yes"):
        try:
            ledger_service.reconcile_user_balances_if_needed()
        except Exception as rec_exc:
            logger.warning("Startup balance reconciliation note: %s", rec_exc)
    google_play_service = GooglePlayService(
        service_account_path=app_config.google_service_account_path,
        service_account_info=app_config.google_service_account_info,
        owned_packages=app_config.owned_package_names,
        allowed_skus=app_config.allowed_product_skus,
        credential_source=app_config.google_service_account_source,
    )
    if google_play_service.has_credentials():
        logger.info(
            "Google Play service account credentials configured (source: %s).",
            google_play_service.credential_source,
        )
    else:
        logger.warning(
            "Google Play service account credentials NOT found (source: %s). "
            "Auto-verification will safely fallback to manual review until credentials are provided.",
            google_play_service.credential_source,
        )
    settings_service = SettingsService(db, firestore_repo=firestore_repo)
    audit_service = AuditService(db, firestore_repo=firestore_repo)
    support_service = SupportService(db, firestore_repo=firestore_repo)

    from app.services.pricing_service import PricingService
    pricing_service = PricingService(
        firestore_repo=firestore_repo,
        db=db,
        audit_service=audit_service,
        settings_service=settings_service,
    )
    gpc_coupon_service = GpcCouponService(settings_service, pricing_service=pricing_service)
    order_service = OrderService(db, ledger_service, google_play_service=google_play_service, gpc_coupon_service=gpc_coupon_service, firestore_repo=firestore_repo, settings_service=settings_service)
    try:
        order_service.reconcile_misclassified_gpc_coupon_orders()
        order_service.reconcile_historical_currency_conversions()
    except Exception as rec_exc:
        logger.warning("Startup order reconciliation note: %s", rec_exc)

    from app.services.payment_method_service import PaymentMethodService
    pm_dao = getattr(firestore_repo, "payment_method_dao", None)
    payment_method_service = PaymentMethodService(
        dao=pm_dao,
        audit_service=audit_service,
        firestore_repo=firestore_repo,
    )
    payout_service = PayoutService(
        db,
        ledger_service,
        firestore_repo=firestore_repo,
        payment_method_service=payment_method_service,
        settings_service=settings_service,
        order_service=order_service,
    )

    # Configure resilient HTTP request timeouts and connection pool for Telegram Bot API
    request = HTTPXRequest(
        connection_pool_size=64,
        connect_timeout=5.0,
        read_timeout=15.0,
        write_timeout=15.0,
        pool_timeout=5.0,
    )

    # Build Application with high-concurrency update processing (webhook mode disables Updater background loop)
    builder = Application.builder().token(app_config.bot_token).request(request).concurrent_updates(64)
    if firestore_repo is not None:
        from app.database.bot_persistence import FirestoreBotPersistence

        builder = builder.persistence(FirestoreBotPersistence(firestore_repo))
    if is_webhook:
        builder = builder.updater(None)

    async def _on_startup_post_init(app: Application) -> None:
        """Configures Telegram menu buttons and safely clears bot commands upon application startup."""
        try:
            from app.handlers.keyboards import (
                configure_global_menu_button,
                configure_chat_menu_button,
                clear_bot_commands,
            )
            cfg = app.bot_data.get("config")
            # 1. Safely clear registered bot commands to eliminate blue 'Menu' text pill
            await clear_bot_commands(app.bot, cfg)
            # 2. Global default: MenuButtonDefault
            await configure_global_menu_button(app.bot)
            # 3. Per-chat admin menu button for all authorized administrators
            if cfg and getattr(cfg, "admin_ids", None):
                for admin_id in cfg.admin_ids:
                    try:
                        await configure_chat_menu_button(
                            bot=app.bot,
                            chat_id=admin_id,
                            user_id=admin_id,
                            config=cfg,
                        )
                        logger.info("Startup admin menu button configured for admin %s", admin_id)
                    except Exception as err:
                        logger.warning("Failed setting startup menu button for admin %s: %s", admin_id, err)
        except Exception as exc:
            logger.warning("Error in post_init startup menu button configuration: %s", exc)

    builder.post_init(_on_startup_post_init)
    application = builder.build()

    # Dependency Injection into bot_data
    application.bot_data["config"] = app_config
    application.bot_data["bot_display_name"] = app_config.bot_display_name
    application.bot_data["db"] = db
    application.bot_data["firestore_repo"] = firestore_repo
    application.bot_data["user_service"] = user_service
    application.bot_data["ledger_service"] = ledger_service
    application.bot_data["gpc_coupon_service"] = gpc_coupon_service
    application.bot_data["order_service"] = order_service
    application.bot_data["google_play_service"] = google_play_service
    application.bot_data["payout_service"] = payout_service
    application.bot_data["settings_service"] = settings_service
    application.bot_data["audit_service"] = audit_service
    application.bot_data["support_service"] = support_service
    application.bot_data["channel_service"] = channel_service
    if channel_service is not None and hasattr(channel_service, "set_settings_service"):
        channel_service.set_settings_service(settings_service)
    application.bot_data["payment_method_service"] = payment_method_service
    application.bot_data["pricing_service"] = pricing_service
    from app.services.tutorial_service import TutorialService
    application.bot_data["tutorial_service"] = TutorialService(
        settings_service=settings_service,
        firestore_repo=firestore_repo,
        config=app_config,
    )

    # 0. Global Channel Subscription Guard (Group -1 Middleware)
    # Intercepts every update before any group 0 handler runs.
    application.add_handler(TypeHandler(Update, channel_membership_guard), group=-1)

    is_persistent = firestore_repo is not None
    MENU_BUTTONS_REGEX = filters.Regex(r"^[🧾💰📄🔎👤💳💸✏️ℹ️📞]")

    # 1. Order Submission ConversationHandler (Order-ID-Only Automated Verification)
    order_conv_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(start_order_submission, pattern="^menu:submit_order$"),
        ],
        states={
            ORDER_ID: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~MENU_BUTTONS_REGEX, order_id_received),
            ],
            ORDER_CONFIRM: [
                CallbackQueryHandler(order_confirmed, pattern="^confirm_submit_order$"),
            ],
        },
        fallbacks=[
            MessageHandler(MENU_BUTTONS_REGEX, cancel_conversation),
            CallbackQueryHandler(cancel_conversation, pattern="^cancel_conv$"),
            CommandHandler("cancel", cancel_conversation),
        ],
        name="order_conv" if is_persistent else None,
        persistent=is_persistent,
        per_message=False,
    )
    application.add_handler(order_conv_handler)

    # 2. Withdrawal ConversationHandler
    withdraw_conv_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(start_withdrawal, pattern="^menu:withdraw$"),
        ],
        states={
            WITHDRAW_METHOD: [
                CallbackQueryHandler(withdraw_method_selected, pattern="^w_method:"),
            ],
            WITHDRAW_WALLET: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~MENU_BUTTONS_REGEX, withdraw_wallet_received),
            ],
            WITHDRAW_AMOUNT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~MENU_BUTTONS_REGEX, withdraw_amount_received),
            ],
            WITHDRAW_CONFIRM: [
                CallbackQueryHandler(withdraw_confirmed, pattern="^confirm_withdraw$"),
            ],
        },
        fallbacks=[
            MessageHandler(MENU_BUTTONS_REGEX, cancel_conversation),
            CallbackQueryHandler(cancel_conversation, pattern="^cancel_conv$"),
            CommandHandler("cancel", cancel_conversation),
        ],
        name="withdraw_conv" if is_persistent else None,
        persistent=is_persistent,
        per_message=False,
    )
    application.add_handler(withdraw_conv_handler)

    # 3. Standard Command Handlers
    application.add_handler(CommandHandler("start", start_handler))
    application.add_handler(CommandHandler("help", help_handler))
    application.add_handler(CommandHandler("menu", menu_handler))
    application.add_handler(CommandHandler("language", language_handler))
    application.add_handler(CommandHandler("admin", admin_command_handler))
    application.add_handler(CommandHandler("cancel", cancel_handler))

    # 4. Central Callback Router & Reference UI Text Message Router
    application.add_handler(CallbackQueryHandler(verify_channel_join_callback, pattern="^verify_channel_join$"))
    application.add_handler(MessageHandler(filters.PHOTO | (filters.Document.ALL & ~filters.COMMAND), ref_handle_screenshot_upload))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, ref_handle_menu_text_message))
    application.add_handler(CallbackQueryHandler(callback_router))

    # 5. Global Error Handler
    application.add_error_handler(error_handler)

    return application


def _install_global_exception_hooks() -> None:
    """Ensure uncaught thread/process exceptions are logged cleanly."""
    import threading as _threading

    def _sys_hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.error("Uncaught exception: %s", exc_value, exc_info=(exc_type, exc_value, exc_tb))

    def _thread_hook(args):
        logger.error(
            "Uncaught background thread exception in %s: %s",
            getattr(args.thread, "name", "unknown"),
            args.exc_value,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _sys_hook
    if hasattr(_threading, "excepthook"):
        _threading.excepthook = _thread_hook


def main() -> None:
    """Main function to launch PlayOrderBot in polling or webhook mode."""
    load_dotenv(override=False)
    _install_global_exception_hooks()
    webhook_env = os.getenv("WEBHOOK_MODE", "").strip().lower()
    if webhook_env in ("true", "1", "yes"):
        webhook_mode = True
    elif webhook_env in ("false", "0", "no"):
        webhook_mode = False
    else:
        webhook_mode = bool((os.getenv("SPACE_HOST") or "").strip())
    if webhook_mode:
        from app.webhook import run_webhook_server

        raw_port = (os.getenv("PORT") or "7860").strip()
        try:
            port = int(raw_port)
            if not (1 <= port <= 65535):
                port = 7860
        except ValueError:
            port = 7860
        logger.info("Initializing PlayOrderBot HTTP webhook runner on port %s...", port)
        run_webhook_server(host="0.0.0.0", port=port)
        return

    try:
        application = create_application()
    except Exception as exc:
        logger.error("Startup aborted: %s", type(exc).__name__)
        sys.exit(1)
    app_config = application.bot_data["config"]
    logger.info("Initializing %s production runner (polling mode)...", app_config.bot_display_name)

    # Start local HTTP API + Admin UI + /health server for polling mode (WEBHOOK_MODE=false)
    from app.webhook import start_local_admin_http_server, stop_local_admin_http_server
    admin_http_server = start_local_admin_http_server(
        application=application,
        firestore_repo=application.bot_data.get("firestore_repo"),
        host="0.0.0.0",
        port=app_config.port,
    )
    health_server = None if admin_http_server is not None else start_health_server(host="0.0.0.0", port=app_config.port)

    tunnel_started = False
    if os.getenv("AUTO_CLOUDFLARE_TUNNEL", "").strip().lower() in ("1", "true", "yes"):
        try:
            from app.tunnel_helper import start_cloudflared_tunnel_in_background
            tunnel_started = start_cloudflared_tunnel_in_background(
                port=app_config.port,
                bot_token=getattr(app_config, "bot_token", None),
                admin_ids=getattr(app_config, "admin_ids", None),
            )
        except Exception as tun_exc:
            logger.warning("Auto Cloudflare tunnel startup note: %s", tun_exc)

    # Start background immediate refund watcher thread for polling mode
    def _polling_refund_watcher() -> None:
        import time as _time
        if os.getenv("DISABLE_BACKGROUND_REFUND_SYNC", "").strip().lower() in ("1", "true", "yes"):
            return
        try:
            interval = max(60.0, float(os.getenv("REFUND_POLL_INTERVAL_SECONDS", "86400")))
        except ValueError:
            interval = 86400.0
        try:
            max_live_verify = max(1, int(os.getenv("REFUND_WATCHER_MAX_LIVE_VERIFY", "200")))
        except ValueError:
            max_live_verify = 200
        try:
            startup_delay = max(0.0, float(os.getenv("REFUND_WATCHER_STARTUP_DELAY_SECONDS", "300")))
        except ValueError:
            startup_delay = 300.0
        _time.sleep(startup_delay)
        logger.info("Polling mode immediate refund watcher started (interval=%ss, startup_delay=%ss).", interval, startup_delay)
        while True:
            try:
                ord_svc = application.bot_data.get("order_service")
                if ord_svc is not None and hasattr(ord_svc, "reconcile_voided_purchases"):
                    gp_svc = getattr(ord_svc, "google_play_service", None)
                    if gp_svc is not None and gp_svc.has_credentials():
                        ord_svc.reconcile_voided_purchases(also_verify_recent_orders=True, max_live_verify=max_live_verify)
                if os.getenv("BACKUP_ON_SHUTDOWN_ONLY", "true").strip().lower() not in ("1", "true", "yes"):
                    try:
                        from app.services.backup_service import BackupService
                        BackupService.send_telegram_admin_backup(
                            firestore_repo=application.bot_data.get("firestore_repo"),
                            db=application.bot_data.get("db"),
                            admin_ids=getattr(app_config, "admin_ids", None),
                            bot_token=getattr(app_config, "bot_token", None),
                            force=False,
                            min_interval_seconds=600.0,
                        )
                    except Exception as bak_exc:
                        logger.debug("Periodic admin auto-backup note: %s", bak_exc)
            except Exception as exc:
                logger.warning("Polling refund watcher error: %s", exc)
            _time.sleep(interval)

    import threading as _threading
    _threading.Thread(target=_polling_refund_watcher, name="polling-refund-watcher", daemon=True).start()

    import atexit as _atexit
    def _graceful_backup_atexit() -> None:
        try:
            repo_ref = application.bot_data.get("firestore_repo") if application else None
            if repo_ref is not None:
                hf_enabled = False
                try:
                    from app.services.db_backup_sync import flush_backup_now, is_hf_backup_enabled
                    hf_enabled = is_hf_backup_enabled()
                    if hf_enabled:
                        flush_backup_now(getattr(repo_ref, "db_path", None), reason="shutdown")
                except Exception:
                    pass
                if not hf_enabled or os.getenv("TELEGRAM_AUTO_BACKUP_WITH_HF", "false").strip().lower() in ("1", "true", "yes"):
                    from app.services.backup_service import BackupService
                    BackupService.flush_pending_auto_backup(
                        repo_ref,
                        db=getattr(repo_ref, "db", None),
                        admin_ids=getattr(app_config, "admin_ids", None),
                        bot_token=getattr(app_config, "bot_token", None),
                    )
        except Exception:
            pass
    _atexit.register(_graceful_backup_atexit)

    logger.info("PlayOrderBot successfully initialized. Starting polling loop...")
    try:
        application.run_polling(allowed_updates=Update.ALL_TYPES, bootstrap_retries=3)
    finally:
        if tunnel_started:
            try:
                from app.tunnel_helper import stop_cloudflared_tunnel
                stop_cloudflared_tunnel()
            except Exception:
                pass
        if admin_http_server:
            stop_local_admin_http_server(admin_http_server)
        if health_server:
            stop_health_server(health_server)
        try:
            _graceful_backup_atexit()
            repo_ref = application.bot_data.get("firestore_repo") if application else None
            if repo_ref is not None and hasattr(repo_ref, "checkpoint_wal"):
                repo_ref.checkpoint_wal("TRUNCATE")
        except Exception as exc:
            logger.warning("WAL checkpoint on polling shutdown note: %s", exc)


if __name__ == "__main__":
    main()
