"""
Comprehensive Unit & Integration Tests for:
1. Immediate Google Play Refund Detection & State/Balance Handling:
   - GooglePlayService.detect_refund_in_order_response() catches orderHistory.refundEvents,
     orderHistory.cancellationEvent, totalRefundedAmount, lineItems[].refundDetails, and REFUNDED states.
   - OrderService.sync_order_refund_status() catches fresh refunds via orders.get immediately.
   - OrderService.check_user_orders_for_refunds() + PayoutService pre-withdrawal guard blocks
     withdrawal of just-refunded balance, reverses integer paisa balance & counts, posts REVERSAL ledger
     entry, and invalidates caches immediately.
   - OrderService.reconcile_voided_purchases(also_verify_recent_orders=True) catches both voided
     purchases list items AND live orders.get refunds.
   - Submitting an already-refunded order marks it REFUNDED with 0 credit.
   - Uncredited/pending order refund clears pending_paisa and invalidates caches.
2. Admin Panel Audit Trail Removal:
   - Audit Trail removed from Sidebar navigation, App.jsx routes, and DashboardPage quick links.
   - web/src/api/client.js remains completely untouched.
"""

from decimal import Decimal
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch


class MockModule(types.ModuleType):
    def __getattr__(self, name):
        mock_obj = MagicMock()
        setattr(self, name, mock_obj)
        return mock_obj


for pkg_name in [
    "dotenv",
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if pkg_name not in sys.modules:
        mod = MockModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from app.database.sqlite_repo import FirestoreRepository
from app.services.google_play_service import GooglePlayService, VerificationResult, VerificationStatus
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


class TestImmediateRefundDetection(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.repo.invalidate_all_caches()
        UserService.invalidate_user_cache()

        self.gp = MagicMock(spec=GooglePlayService)
        self.gp.has_credentials.return_value = True
        self.gp.owned_packages = {"com.example.app"}

        self.settings_service = SettingsService(firestore_repo=self.repo)
        self.ledger_service = LedgerService(firestore_repo=self.repo)
        self.user_service = UserService(firestore_repo=self.repo)
        self.order_service = OrderService(
            firestore_repo=self.repo,
            ledger_service=self.ledger_service,
            google_play_service=self.gp,
            settings_service=self.settings_service,
        )
        self.payout_service = PayoutService(
            firestore_repo=self.repo,
            ledger_service=self.ledger_service,
            settings_service=self.settings_service,
            order_service=self.order_service,
        )
        self.order_service._user_refund_check_ts.clear()

        self.uid = 554433
        self.user_service.get_or_create_user(self.uid, "refund_tester", "Refund Tester")

    def test_01_detect_refund_in_google_play_order_response_variants(self):
        """Detects all Google Play v3 Monetization Orders refund signals."""
        # 1. orderHistory.refundEvents
        is_ref, reason = GooglePlayService.detect_refund_in_order_response({
            "orderId": "GPA.1111-2222-3333-44441",
            "state": "PROCESSED",
            "orderHistory": {"refundEvents": [{"eventTime": "2026-12-01T10:00:00Z"}]},
        })
        self.assertTrue(is_ref)
        self.assertIn("refundEvents", reason)

        # 2. orderHistory.cancellationEvent
        is_ref, reason = GooglePlayService.detect_refund_in_order_response({
            "orderId": "GPA.1111-2222-3333-44442",
            "state": "PROCESSED",
            "orderHistory": {"cancellationEvent": {"eventTime": "2026-12-01T10:00:00Z"}},
        })
        self.assertTrue(is_ref)
        self.assertIn("cancellationEvent", reason)

        # 3. totalRefundedAmount positive
        is_ref, reason = GooglePlayService.detect_refund_in_order_response({
            "orderId": "GPA.1111-2222-3333-44443",
            "state": "PROCESSED",
            "totalRefundedAmount": {"currencyCode": "USD", "units": "1", "nanos": 0},
        })
        self.assertTrue(is_ref)
        self.assertIn("totalRefundedAmount", reason)

        # 4. lineItems[].refundDetails
        is_ref, reason = GooglePlayService.detect_refund_in_order_response({
            "orderId": "GPA.1111-2222-3333-44444",
            "state": "PROCESSED",
            "lineItems": [{"productId": "sku_1", "refundDetails": {"refundType": "FULL"}}],
        })
        self.assertTrue(is_ref)
        self.assertIn("lineItem", reason)

        # 5. Clean non-refunded PROCESSED order
        is_ref, _ = GooglePlayService.detect_refund_in_order_response({
            "orderId": "GPA.1111-2222-3333-44445",
            "state": "PROCESSED",
            "lineItems": [{"productId": "sku_1", "state": "PROCESSED"}],
        })
        self.assertFalse(is_ref)

    @patch("app.handlers.admin_api._safe_send_telegram_notification")
    def test_02_pre_withdrawal_guard_catches_fresh_refund_immediately(self, mock_notify):
        """User cannot withdraw balance from an order just refunded on Google Play; refund is deducted immediately."""
        order_code = "ORD-LIVE-REF-01"
        gpa_id = "GPA.9000-1111-2222-33331"
        self.repo.atomic_credit_order(
            user_id=self.uid,
            order_code=order_code,
            amount_minor=8000,  # 80.00 BDT (1 GPC)
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )
        self.assertEqual(self.repo.get_balance(self.uid)["available_paisa"], 8000)

        # Google Play orders.get now reports REFUNDED (even though Voided Purchases API hasn't caught up yet)
        self.gp.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.INVALID_PURCHASE,
            message="Google Play reported this order as refunded.",
            order_id=gpa_id,
            order_state="REFUNDED",
            sanitized_details={"is_refunded": True, "has_refund_details": True},
        )

        # User immediately tries to withdraw 80.00 BDT via bKash
        ok, msg, payout = self.payout_service.request_payout(
            user_id=self.uid,
            amount_paisa=8000,
            payment_method="bKash",
            recipient_wallet="01711223344",
        )
        self.assertFalse(ok, "Withdrawal MUST be blocked after immediate refund detection")
        self.assertIsNone(payout)

        # Order is immediately REFUNDED/REVERSED, balance is 0, GPC count moved from available -> refunded
        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["submission_status"], "REFUNDED")
        self.assertEqual(order["financial_status"], "REVERSED")
        self.assertEqual(order["refund_source"], "GOOGLE_PLAY_LIVE_CHECK")
        self.assertEqual(order["reversed_paisa"], 8000)

        bal = self.repo.get_balance(self.uid)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["available_gpc"], 0)
        self.assertEqual(bal["refunded_gpc"], 1)
        self.assertEqual(bal["refunded_balance_paisa"], 8000)

        # Double-entry REVERSAL transaction recorded in ledger
        txs = [
            tx for tx in self.repo._mock_data["ledger_transactions"].values()
            if tx.get("related_order_id") == order_code and tx.get("entry_type") == "REVERSAL"
        ]
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0]["amount_minor"], -8000)

        # Telegram refund notification was sent to user
        self.assertTrue(mock_notify.called)

    @patch("app.handlers.admin_api._safe_send_telegram_notification")
    def test_03_reconcile_catches_live_refund_even_when_voided_list_empty(self, mock_notify):
        """reconcile_voided_purchases catches fresh refunds via live orders.get even if voidedPurchases list is empty."""
        order_code = "ORD-LIVE-REC-02"
        gpa_id = "GPA.9000-1111-2222-33332"
        self.repo.atomic_credit_order(
            user_id=self.uid,
            order_code=order_code,
            amount_minor=7000,  # 70.00 BDT (1 Coupon)
            item_type="COUPON",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )

        # Voided purchases API returns empty (simulating Google Play propagation lag)
        self.gp.list_voided_purchases.return_value = {"voidedPurchases": []}
        # Live orders.get immediately reports PARTIALLY_REFUNDED / REFUNDED
        self.gp.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.INVALID_PURCHASE,
            message="Google Play reported this order as refunded.",
            order_id=gpa_id,
            order_state="REFUNDED",
            sanitized_details={"is_refunded": True},
        )

        stats = self.order_service.reconcile_voided_purchases(also_verify_recent_orders=True)
        self.assertEqual(stats["status"], "COMPLETED")
        self.assertEqual(stats["live_refunded"], 1)
        self.assertEqual(stats["refunded"], 1)

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["submission_status"], "REFUNDED")
        self.assertEqual(self.repo.get_balance(self.uid)["available_paisa"], 0)
        self.assertEqual(self.repo.get_balance(self.uid)["refunded_coupon"], 1)

    def test_04_submitting_already_refunded_order_records_refunded_zero_credit(self):
        """Submitting an order already refunded on Google Play marks it REFUNDED with 0 credit."""
        gpa_id = "GPA.9000-1111-2222-33333"
        self.gp.verify_order_by_id.return_value = VerificationResult(
            status=VerificationStatus.INVALID_PURCHASE,
            message="Google Play reported this order as refunded.",
            order_id=gpa_id,
            package_name="com.example.app",
            product_id="item_1",
            order_state="REFUNDED",
            sanitized_details={"is_refunded": True, "has_refund_details": True},
        )

        ok, tag, order = self.order_service.submit_order_by_id(
            user_id=self.uid,
            raw_order_id=gpa_id,
            auto_verify=True,
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "REJECTED_BY_API")
        self.assertEqual(order["submission_status"], "REFUNDED")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertTrue(order["is_refunded"])
        self.assertEqual(order["reward_amount_minor"], 0)
        self.assertEqual(self.repo.get_balance(self.uid)["available_paisa"], 0)

    def test_05_uncredited_pending_order_refund_clears_pending_paisa(self):
        """Refunding an uncredited PENDING_VERIFICATION order clears pending_paisa cleanly."""
        order_code = "ORD-PEND-REF-01"
        self.repo.atomic_add_pending_balance(
            user_id=self.uid,
            order_code=order_code,
            amount_minor=8000,
            order_updates={"order_id_normalized": "GPA.9000-1111-2222-33334", "item_type": "GPC"},
        )
        self.assertEqual(self.repo.get_balance(self.uid)["pending_paisa"], 8000)

        ok, tag = self.repo.atomic_refund_order(order_code, admin_telegram_id=1, review_note="Refunded while pending")
        self.assertTrue(ok)
        self.assertEqual(tag, "REFUNDED_UNCREDITED")
        self.assertEqual(self.repo.get_balance(self.uid)["pending_paisa"], 0)
        self.assertEqual(self.repo.get_order_by_code(order_code)["submission_status"], "REFUNDED")

    def test_06_immediate_admin_order_refund_updates_balance_and_triggers_backup_and_notification(self):
        """POST /api/admin/orders/{order_code}/refund applies reversal, notifies user, and schedules backup immediately."""
        import json
        from unittest.mock import patch
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request, reset_session_runtime

        reset_session_runtime()
        admin_id = 999000111
        mgr = AdminSessionManager()
        raw_tok, _ = mgr.create_session(
            user_id=admin_id,
            user_data={"id": admin_id, "username": "refund_admin", "roles": ["super_admin"]},
            password_verified=True,
        )

        order_code = "ORD-IMM-REF-06"
        self.repo.atomic_credit_order(
            user_id=self.uid,
            order_code=order_code,
            amount_minor=7000,
            item_type="Coupon",
            order_updates={
                "order_id_normalized": "GPA.9000-1111-2222-33335",
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 7000,
            },
        )
        self.assertEqual(self.repo.get_balance(self.uid)["available_paisa"], 7000)

        with patch("app.handlers.admin_api._safe_send_telegram_notification") as mock_notif, \
             patch("app.services.backup_service.BackupService.schedule_debounced_auto_backup") as mock_backup:
            status, _, body = handle_admin_api_request(
                method="POST",
                path=f"/api/admin/orders/{order_code}/refund",
                headers={"Authorization": f"Bearer {raw_tok}", "Content-Type": "application/json"},
                body_bytes=json.dumps({"reason": "Immediate refund test"}).encode("utf-8"),
                bot_token="fake:token",
                admin_ids={admin_id},
                session_manager=mgr,
                nonce_registry=NonceRegistry(),
                firestore_repo=self.repo,
                order_service=self.order_service,
            )

        self.assertEqual(status, 200)
        payload = json.loads(body.decode("utf-8"))
        self.assertTrue(payload["success"])
        self.assertEqual(self.repo.get_balance(self.uid)["available_paisa"], 0)
        self.assertEqual(self.repo.get_order_by_code(order_code)["submission_status"], "REFUNDED")
        mock_notif.assert_called_once()
        self.assertGreaterEqual(mock_backup.call_count, 1)

    def test_07_admin_refunds_sync_endpoint_reconciles_and_returns_refreshed_list(self):
        """POST /api/admin/refunds/sync reconciles refunds, refreshes caches, and returns updated refunds & stats."""
        import json
        from unittest.mock import patch
        from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request, reset_session_runtime

        reset_session_runtime()
        admin_id = 999000111
        mgr = AdminSessionManager()
        raw_tok, _ = mgr.create_session(
            user_id=admin_id,
            user_data={"id": admin_id, "username": "refund_admin", "roles": ["super_admin"]},
            password_verified=True,
        )

        order_code = "ORD-SYNC-REF-07"
        gpa_id = "GPA.9000-1111-2222-33336"
        self.repo.atomic_credit_order(
            user_id=self.uid,
            order_code=order_code,
            amount_minor=8000,
            item_type="GPC",
            order_updates={
                "order_id_normalized": gpa_id,
                "submission_status": "APPROVED",
                "financial_status": "CREDITED",
                "reward_amount_minor": 8000,
                "created_at": "2026-12-02T10:00:00Z",
            },
        )
        self.gp.list_voided_purchases.return_value = {"voidedPurchases": [{"orderId": gpa_id, "voidedReason": 1}]}

        with patch("app.handlers.admin_api._safe_send_telegram_notification"):
            status, _, body = handle_admin_api_request(
                method="POST",
                path="/api/admin/refunds/sync",
                headers={"Authorization": f"Bearer {raw_tok}", "Content-Type": "application/json"},
                body_bytes=json.dumps({"status": "ALL", "limit": 50, "offset": 0}).encode("utf-8"),
                bot_token="fake:token",
                admin_ids={admin_id},
                session_manager=mgr,
                nonce_registry=NonceRegistry(),
                firestore_repo=self.repo,
                order_service=self.order_service,
            )

        self.assertEqual(status, 200)
        payload = json.loads(body.decode("utf-8"))
        self.assertTrue(payload["success"])
        self.assertIn("refunds", payload)
        self.assertIn("disputes", payload)
        self.assertIn("stats", payload)
        self.assertIn("reconcile_stats", payload)
        self.assertEqual(payload["reconcile_stats"]["refunded"], 1)
        self.assertEqual(self.repo.get_order_by_code(order_code)["submission_status"], "REFUNDED")
        self.assertEqual(self.repo.get_balance(self.uid)["available_paisa"], 0)


class TestAuditTrailRemovalFromAdminUI(unittest.TestCase):
    def setUp(self):
        self.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_sidebar_has_no_audit_trail_item(self):
        """Sidebar.jsx must not list Audit Trail in MODULES."""
        sidebar_path = os.path.join(self.root, "web", "src", "components", "layout", "Sidebar.jsx")
        with open(sidebar_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertNotIn("audit-trail", content)
        self.assertNotIn("Audit Trail", content)

    def test_app_jsx_has_no_audit_trail_route_or_import(self):
        """App.jsx must not import AuditTrailPage or route to audit-trail."""
        app_path = os.path.join(self.root, "web", "src", "App.jsx")
        with open(app_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertNotIn("AuditTrailPage", content)
        self.assertNotIn("'audit-trail'", content)

    def test_dashboard_has_no_audit_trail_link(self):
        """DashboardPage.jsx must not navigate to audit-trail."""
        dash_path = os.path.join(self.root, "web", "src", "pages", "DashboardPage.jsx")
        with open(dash_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertNotIn("audit-trail", content)

    def test_refunds_page_has_sync_refunds_button(self):
        """RefundsPage.jsx must expose the Sync Refunds button wired to /api/admin/refunds/sync."""
        refunds_path = os.path.join(self.root, "web", "src", "pages", "RefundsPage.jsx")
        with open(refunds_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("Sync Refunds", content)
        self.assertIn("/api/admin/refunds/sync", content)


if __name__ == "__main__":
    unittest.main()
