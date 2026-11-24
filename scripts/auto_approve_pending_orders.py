"""
Automated Migration Script: Convert Pending Orders to Approved.
Safely scans Firestore orders with status in (PENDING, PENDING_REVIEW, PENDING_VERIFICATION, SUBMITTED),
credits the user's available balance and writes double-entry ledger entries using atomic_credit_order.
Zero data deletion. Idempotent.
"""

import logging
import sys
import os

# Add parent directory to sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("MigratePendingOrders")


def run_migration() -> None:
    from app.webhook import get_webhook_repository
    from app.services.order_service import OrderService
    from app.services.gpc_coupon_service import GpcCouponService

    repo = get_webhook_repository()
    if repo is None:
        logger.error("Could not initialize repository. Ensure credentials are configured.")
        sys.exit(1)

    gpc_svc = GpcCouponService()
    ord_svc = OrderService(firestore_repo=repo, gpc_coupon_service=gpc_svc)

    logger.info("Starting auto-approval of all pending orders...")
    res = ord_svc.auto_approve_all_pending_orders(admin_telegram_id=0)
    logger.info("Auto-approval results: %s", res)


if __name__ == "__main__":
    run_migration()
