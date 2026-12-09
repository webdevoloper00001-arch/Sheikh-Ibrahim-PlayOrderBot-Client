"""
CLI Backfill Script: Re-verify Pending Google Play Orders.

Safely scans SQLite orders in PENDING / PENDING_REVIEW / PENDING_VERIFICATION / SUBMITTED
status that have a `GPA.*` Google Play Order ID, verifies each against the Google Play
Developer API (`verify_order_by_id`), and atomically credits & approves verified orders.
Orders that fail verification or are inconclusive remain safely in pending/review.

Usage in Termux:
    python scripts/reverify_pending_orders.py
    python scripts/reverify_pending_orders.py --order-code ORD-XXXX --limit 50
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

# Add parent directory to sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("ReverifyPendingOrders")


def run_reverify(order_code: str | None = None, limit: int | None = None) -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    from config import load_config
    from app.webhook import get_webhook_repository
    from app.services.gpc_coupon_service import GpcCouponService
    from app.services.settings_service import SettingsService
    from app.services.google_play_service import GooglePlayService
    from app.services.order_service import OrderService

    cfg = load_config()
    repo = get_webhook_repository()
    if repo is None:
        logger.error("Could not initialize repository. Check DATABASE_PATH / SQLite setup.")
        return 1

    gp_svc = GooglePlayService.from_config(cfg)
    if not gp_svc.has_credentials():
        logger.error("Google Play service account credentials not configured (check GOOGLE_SERVICE_ACCOUNT_JSON in .env).")
        return 1

    ss = SettingsService(getattr(repo, "db", None), firestore_repo=repo)
    gpc_svc = GpcCouponService()
    ord_svc = OrderService(
        firestore_repo=repo,
        db=getattr(repo, "db", None),
        google_play_service=gp_svc,
        settings_service=ss,
        gpc_coupon_service=gpc_svc,
    )

    logger.info("Starting Google Play re-verification for pending orders (order_code=%s, limit=%s)...", order_code, limit)
    res = ord_svc.reverify_pending_orders(
        admin_telegram_id=9195266251,
        limit=limit,
        order_code=order_code,
    )
    print(json.dumps(res, indent=2, default=str))
    return 0 if res.get("success") else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Re-verify pending GPA orders via Google Play Developer API.")
    parser.add_argument("--order-code", default=None, help="Optional single order_code to re-verify.")
    parser.add_argument("--limit", type=int, default=None, help="Optional max number of pending orders to scan.")
    args = parser.parse_args()
    sys.exit(run_reverify(order_code=args.order_code, limit=args.limit))
