"""
Unit tests for user-wise custom reward rates persistence, Admin API endpoints,
and live rate application in PlayOrderBot Client.
"""

from decimal import Decimal
import json
import unittest

from app.database.sqlite_repo import FirestoreRepository
from app.handlers.admin_api import handle_admin_api_request, AdminSessionManager
from app.services.pricing_service import PricingService
from app.services.order_service import OrderService


class TestUserCustomRatesPersistence(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.session_mgr = AdminSessionManager()
        self.pricing_svc = PricingService(firestore_repo=self.repo)
        self.order_svc = OrderService(firestore_repo=self.repo, pricing_service=self.pricing_svc)

        self.admin_id = 9990001
        self.token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "username": "admin_user", "role": "Super Admin"},
            password_verified=True,
        )
        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

        # Seed target user
        self.target_user_id = 88112233
        self.repo.get_or_create_user(
            telegram_id=self.target_user_id,
            username="rate_tester",
            first_name="Rate",
        )
        self.repo.update_user(self.target_user_id, display_name="Rate Tester", last_name="User")

    def test_save_user_custom_rates_via_admin_api(self):
        """Saving custom rates enables them and updates effective_rates in user profile."""
        payload = {
            "custom_gpc_rate_bdt": 95.50,
            "custom_coupon_rate_bdt": 85.00,
            "enabled": True,
        }
        status, _, body = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{self.target_user_id}/custom-rate",
            headers=self.headers,
            body_bytes=json.dumps(payload).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            pricing_service=self.pricing_svc,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("custom_gpc_rate_bdt"), 95.50)
        self.assertEqual(data.get("custom_coupon_rate_bdt"), 85.00)
        self.assertTrue(data.get("custom_rate_enabled"))

        # Verify profile readout via GET /api/admin/users/{user_id}/full-profile
        status_get, _, body_get = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/{self.target_user_id}/full-profile",
            headers=self.headers,
            body_bytes=b"",
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            pricing_service=self.pricing_svc,
        )
        self.assertEqual(status_get, 200)
        profile_data = json.loads(body_get.decode("utf-8"))
        eff_rates = profile_data.get("profile", {}).get("effective_rates", {})
        self.assertTrue(eff_rates.get("custom_rate_enabled"))
        self.assertEqual(eff_rates.get("effective_gpc_rate"), 95.50)
        self.assertEqual(eff_rates.get("effective_coupon_rate"), 85.00)

    def test_pricing_and_order_service_custom_rate_resolution(self):
        """PricingService and OrderService resolve custom rates when enabled and global when disabled."""
        # 1. Initially disabled / not set -> global defaults (80 GPC, 70 Coupon)
        self.assertEqual(self.pricing_svc.get_effective_user_rate(self.target_user_id, "GPC"), Decimal("80.00"))
        self.assertEqual(self.pricing_svc.get_effective_user_rate(self.target_user_id, "Coupon"), Decimal("70.00"))
        self.assertIsNone(self.order_svc.get_custom_user_rate(self.target_user_id, "GPC"))
        self.assertEqual(self.order_svc.get_effective_user_rate(self.target_user_id, item_type="GPC"), 8000)

        # 2. Enable custom rates for user
        self.repo.update_user(
            self.target_user_id,
            custom_gpc_rate_bdt=92.00,
            custom_coupon_rate_bdt=82.50,
            custom_rate_enabled=True,
        )

        # Immediate resolution without staleness
        self.assertEqual(self.pricing_svc.get_effective_user_rate(self.target_user_id, "GPC"), Decimal("92.00"))
        self.assertEqual(self.pricing_svc.get_effective_user_rate(self.target_user_id, "Coupon"), Decimal("82.50"))
        self.assertEqual(self.order_svc.get_custom_user_rate(self.target_user_id, "GPC"), 9200)
        self.assertEqual(self.order_svc.get_custom_user_rate(self.target_user_id, "Coupon"), 8250)
        self.assertEqual(self.order_svc.get_effective_user_rate(self.target_user_id, item_type="GPC"), 9200)
        self.assertEqual(self.order_svc.get_effective_user_rate(self.target_user_id, item_type="Coupon"), 8250)

        # 3. Submit order and approve it to verify custom rate applies to reward
        ok, msg, order_dict = self.order_svc.submit_order(
            user_id=self.target_user_id,
            application_package="com.example.app",
            developer_reference="REF-CUSTOM-RATE-1",
            raw_order_id="GPA.1234-5678-9012-34567",
            product_description="Test Item",
            purchase_date="2026-11-30",
            auto_verify=False,
            item_type="GPC",
        )
        self.assertTrue(ok, f"Order submission failed: {msg}")

        # Auto-approve order -> applies custom rate (9200 paisa)
        app_res = self.order_svc.auto_approve_all_pending_orders(admin_telegram_id=self.admin_id)
        self.assertTrue(app_res.get("success"))
        self.assertEqual(app_res.get("credited_count"), 1)
        approved_order = self.order_svc.get_order_by_code(order_dict["order_code"])
        self.assertEqual(approved_order.get("reward_amount_minor"), 9200)

    def test_toggle_custom_rate_disables_without_erasing_rates(self):
        """Toggling enabled: False retains configured rates but deactivates custom overrides."""
        # Save custom rates
        self.repo.update_user(
            self.target_user_id,
            custom_gpc_rate_bdt=110.00,
            custom_coupon_rate_bdt=95.00,
            custom_rate_enabled=True,
        )

        # Toggle to disabled via API
        status, _, body = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{self.target_user_id}/custom-rate",
            headers=self.headers,
            body_bytes=json.dumps({"enabled": False}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            pricing_service=self.pricing_svc,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("custom_rate_enabled"))
        self.assertEqual(data.get("custom_gpc_rate_bdt"), 110.00)
        self.assertEqual(data.get("custom_coupon_rate_bdt"), 95.00)

        # Verify effective rate falls back to global default
        user = self.repo.get_user(self.target_user_id)
        self.assertFalse(user.get("custom_rate_enabled"))
        self.assertEqual(self.pricing_svc.get_effective_user_rate(self.target_user_id, "GPC"), Decimal("80.00"))
        self.assertIsNone(self.order_svc.get_custom_user_rate(self.target_user_id, "GPC"))

        # Re-enable via API without re-typing rates
        status_re, _, body_re = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{self.target_user_id}/custom-rate",
            headers=self.headers,
            body_bytes=json.dumps({"enabled": True}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            pricing_service=self.pricing_svc,
        )
        self.assertEqual(status_re, 200)
        data_re = json.loads(body_re.decode("utf-8"))
        self.assertTrue(data_re.get("custom_rate_enabled"))
        self.assertEqual(data_re.get("custom_gpc_rate_bdt"), 110.00)
        self.assertEqual(self.pricing_svc.get_effective_user_rate(self.target_user_id, "GPC"), Decimal("110.00"))

    def test_reset_custom_rate_clears_all_overrides(self):
        """Reset completely clears custom rates for user back to system defaults."""
        self.repo.update_user(
            self.target_user_id,
            custom_gpc_rate_bdt=105.00,
            custom_coupon_rate_bdt=90.00,
            custom_rate_enabled=True,
        )
        status, _, body = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/{self.target_user_id}/custom-rate",
            headers=self.headers,
            body_bytes=json.dumps({"reset": True}).encode("utf-8"),
            session_manager=self.session_mgr,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            pricing_service=self.pricing_svc,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data.get("custom_rate_enabled"))
        self.assertIsNone(data.get("custom_gpc_rate_bdt"))
        self.assertIsNone(data.get("custom_coupon_rate_bdt"))

        user = self.repo.get_user(self.target_user_id)
        self.assertFalse(user.get("custom_rate_enabled"))
        self.assertIsNone(user.get("custom_gpc_rate_bdt"))
        self.assertIsNone(user.get("custom_coupon_rate_bdt"))


if __name__ == "__main__":
    unittest.main()
