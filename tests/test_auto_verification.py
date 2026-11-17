"""
Integration test suite for Google Play Auto-Verification and OrderService integration.
Validates end-to-end auto-approval, atomic ledger crediting, replay protection,
and safety fallbacks using isolated temporary SQLite databases.
"""

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from app.database.connection import Database
from app.services.user_service import UserService
from app.services.ledger_service import LedgerService
from app.services.order_service import OrderService
from app.services.google_play_service import (
    GooglePlayService,
    VerificationResult,
    VerificationStatus,
    hash_token,
)


class TestAutoVerification(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_auto_verify.db"
        self.db = Database(self.db_path)
        self.ledger_service = LedgerService(self.db)
        self.user_service = UserService(self.db)

        # Mock Google Play API Client
        self.mock_client = MagicMock()
        self.owned_packages = {"com.imagefiletoolkit.image_file_toolkit"}
        self.allowed_skus = {"toolkit_pro_lifetime"}
        self.google_play_service = GooglePlayService(
            service_account_path=Path("secrets/google-service-account.json"),
            owned_packages=self.owned_packages,
            allowed_skus=self.allowed_skus,
            service_client=self.mock_client,
        )

        self.order_service = OrderService(
            db=self.db,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
        )

        # Create a test user
        self.user = self.user_service.get_or_create_user(telegram_id=8888, username="buyer", first_name="Tarek")
        self.user_id = self.user["id"]

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_full_auto_verification_success_and_ledger_credit(self):
        """Authoritatively verified purchase must be auto-approved and credited exactly once."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.7777-8888-9999-11111",
            "purchaseState": 0,
            "consumptionState": 0,
            "acknowledgementState": 1,
            "purchaseTimeMillis": str(int(time.time() * 1000)),
        }

        tok = "unique_purchase_token_alpha_1"
        success, msg, order = self.order_service.submit_order(
            user_id=self.user_id,
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="GooglePlay",
            raw_order_id="GPA.7777-8888-9999-11111",
            product_description="Toolkit Pro Lifetime",
            purchase_date="2026-10-29",
            product_id="toolkit_pro_lifetime",
            purchase_token=tok,
            auto_verify=True,
            reward_amount_paisa=6000,
        )

        self.assertTrue(success)
        self.assertEqual(msg, "VERIFIED")
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["verification_status"], "GOOGLE_API_CONFIRMED")
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["reward_amount_minor"], 6000)
        self.assertEqual(order["purchase_token_hash"], hash_token(tok))

        # Check ledger balance: user must have 6000 paisa (60.00 BDT)
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 6000)
        self.assertEqual(bal["lifetime_credited_paisa"], 6000)

    def test_token_replay_prevention(self):
        """Submitting an identical purchase token must be rejected with DUPLICATE_TOKEN_FOUND."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.1111-2222-3333-44444",
            "purchaseState": 0,
            "purchaseTimeMillis": str(int(time.time() * 1000)),
        }

        tok = "replayed_token_xyz"
        # First submission: success
        ok1, msg1, _ = self.order_service.submit_order(
            user_id=self.user_id,
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="GooglePlay",
            raw_order_id="GPA.1111-2222-3333-44444",
            product_description="Toolkit Pro",
            purchase_date="2026-10-29",
            product_id="toolkit_pro_lifetime",
            purchase_token=tok,
        )
        self.assertTrue(ok1)
        self.assertEqual(msg1, "VERIFIED")

        # Second submission by a different user with the same token
        user2 = self.user_service.get_or_create_user(telegram_id=9999, username="attacker")
        ok2, msg2, order2 = self.order_service.submit_order(
            user_id=user2["id"],
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="GooglePlay",
            raw_order_id="GPA.5555-6666-7777-88888",  # Different order ID, same token
            product_description="Toolkit Pro",
            purchase_date="2026-10-29",
            product_id="toolkit_pro_lifetime",
            purchase_token=tok,
        )
        self.assertFalse(ok2)
        self.assertIn("DUPLICATE_TOKEN_FOUND", msg2)
        self.assertIsNone(order2)

        # Attacker balance must remain 0
        bal2 = self.ledger_service.get_user_balance(user2["id"])
        self.assertEqual(bal2["available_paisa"], 0)

    def test_canceled_purchase_rejected_without_credit(self):
        """Canceled purchase (purchaseState=1) must be REJECTED with 0 credit."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.3333-4444-5555-66666",
            "purchaseState": 1,  # Canceled
        }

        ok, msg, order = self.order_service.submit_order(
            user_id=self.user_id,
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="GooglePlay",
            raw_order_id="GPA.3333-4444-5555-66666",
            product_description="Toolkit Pro",
            purchase_date="2026-10-29",
            product_id="toolkit_pro_lifetime",
            purchase_token="canceled_tok",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "REJECTED_BY_API")
        self.assertEqual(order["submission_status"], "REJECTED")
        self.assertEqual(order["verification_status"], "GOOGLE_API_FAILED")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")

        # Balance remains 0
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_pending_purchase_retained_in_pending_review_without_credit(self):
        """Pending purchase (purchaseState=2) must be PENDING_REVIEW with 0 credit."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.4444-5555-6666-77777",
            "purchaseState": 2,  # Pending
        }

        ok, msg, order = self.order_service.submit_order(
            user_id=self.user_id,
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="GooglePlay",
            raw_order_id="GPA.4444-5555-6666-77777",
            product_description="Toolkit Pro",
            purchase_date="2026-10-29",
            product_id="toolkit_pro_lifetime",
            purchase_token="pending_tok",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "PURCHASE_PENDING")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["verification_status"], "PURCHASE_PENDING")

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_third_party_package_routes_to_manual_review(self):
        """Third-party package must not call API and must queue for manual review."""
        ok, msg, order = self.order_service.submit_order(
            user_id=self.user_id,
            application_package="com.thirdparty.game",
            developer_reference="GooglePlay",
            raw_order_id="GPA.5555-5555-5555-55555",
            product_description="100 Diamonds",
            purchase_date="2026-10-29",
            product_id="diamonds_100",
            purchase_token="some_third_party_token",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["verification_status"], "NOT_CHECKED")
        self.mock_client.purchases().products().get.assert_not_called()

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_double_approval_blocked_by_idempotency(self):
        """An already approved order cannot be approved again by admin."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.6666-7777-8888-99999",
            "purchaseState": 0,
            "purchaseTimeMillis": str(int(time.time() * 1000)),
        }

        ok, msg, order = self.order_service.submit_order(
            user_id=self.user_id,
            application_package="com.imagefiletoolkit.image_file_toolkit",
            developer_reference="GooglePlay",
            raw_order_id="GPA.6666-7777-8888-99999",
            product_description="Toolkit Pro",
            purchase_date="2026-10-29",
            product_id="toolkit_pro_lifetime",
            purchase_token="tok_double_test",
        )
        self.assertEqual(msg, "VERIFIED")

        # Admin attempts to approve again
        ok_admin, res_admin = self.order_service.admin_review_order(
            order_code=order["order_code"],
            admin_telegram_id=999,
            decision="APPROVE",
            reward_amount_paisa=6000,
        )
        self.assertFalse(ok_admin)
        self.assertIn("ALREADY_REVIEWED", res_admin)

        # Balance must remain exactly 6000 (credited only once)
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 6000)

    # =========================================================================
    # Tests for Order-ID-Only Submission (submit_order_by_id)
    # =========================================================================

    def test_submit_order_by_id_auto_approval_and_credit(self):
        """User enters only GPA Order ID -> auto-verified via orders.get & credited."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.8888-1111-2222-33333",
            "state": "PROCESSED",
            "purchaseToken": "tok_order_id_flow_1",
            "purchaseTimeMillis": str(int((time.time() + 10) * 1000)),
            "lineItems": [{
                "productId": "toolkit_pro_lifetime",
                "productTitle": "Pro",
                "listingPrice": {"currency": "USD", "priceMicros": "2000000"},
                "total": {"currency": "USD", "priceMicros": "1000000"},
            }],
        }
        mock_prod_get = self.mock_client.purchases().products().get
        mock_prod_get.return_value.execute.return_value = {
            "orderId": "GPA.8888-1111-2222-33333",
            "purchaseState": 0,
            "consumptionState": 0,
            "acknowledgementState": 1,
        }

        ok, msg, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.8888-1111-2222-33333",
            auto_verify=True,
        )

        self.assertTrue(ok)
        self.assertEqual(msg, "VERIFIED")
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["verification_status"], "GOOGLE_API_CONFIRMED")
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["reward_amount_minor"], 12000)
        self.assertEqual(order["product_id"], "toolkit_pro_lifetime")
        self.assertEqual(order["application_package"], "com.imagefiletoolkit.image_file_toolkit")
        self.assertEqual(order["purchase_token_hash"], hash_token("tok_order_id_flow_1"))

        # User ledger balance check (2.00 USD Coupon * 60 BDT = 120.00 BDT = 12000 paisa)
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 12000)

    def test_submit_order_by_id_duplicate_prevention(self):
        """Submitting the same Order ID twice must be rejected."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1111-0000-1111-00000",
            "state": "PROCESSED",
            "purchaseToken": "tok_dup_test_1",
            "purchaseTimeMillis": str(int((time.time() + 10) * 1000)),
            "lineItems": [{
                "productId": "toolkit_pro_lifetime",
                "listingPrice": {"currency": "USD", "priceMicros": "1000000"},
                "total": {"currency": "USD", "priceMicros": "1000000"},
            }],
        }
        self.mock_client.purchases().products().get.return_value.execute.return_value = {
            "orderId": "GPA.1111-0000-1111-00000",
            "purchaseState": 0,
        }

        # First submission
        ok1, msg1, _ = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-0000-1111-00000",
            receipt_screenshots=[{"file_id": "scr_dup_test", "file_name": "r.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok1)
        self.assertEqual(msg1, "GPC_PENDING_VERIFICATION")

        # Second submission with same order ID
        ok2, msg2, order2 = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.1111-0000-1111-00000",
        )
        self.assertFalse(ok2)
        self.assertIn("DUPLICATE_FOUND", msg2)
        self.assertIsNone(order2)

        # Balance remains 7500 in pending_paisa (1.00 USD GPC * 75 BDT = 75.00 BDT = 7500 paisa)
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["pending_paisa"], 7500)
        self.assertEqual(bal["available_paisa"], 0)

    def test_submit_order_by_id_token_replay_protection(self):
        """If orders.get returns a purchase token that was already redeemed, reject submission."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.2222-1111-2222-11111",
            "state": "PROCESSED",
            "purchaseToken": "shared_replay_token",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }
        self.mock_client.purchases().products().get.return_value.execute.return_value = {
            "orderId": "GPA.2222-1111-2222-11111",
            "purchaseState": 0,
        }

        # User 1 submits order 1 with this token
        ok1, msg1, _ = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.2222-1111-2222-11111",
        )
        self.assertTrue(ok1)

        # User 2 submits a different order ID, but API returns the same token
        user2 = self.user_service.get_or_create_user(telegram_id=9998, username="replayer")
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.3333-1111-3333-11111",
            "state": "PROCESSED",
            "purchaseToken": "shared_replay_token",
            "purchaseTimeMillis": str(int(time.time() * 1000)),
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }
        self.mock_client.purchases().products().get.return_value.execute.return_value = {
            "orderId": "GPA.3333-1111-3333-11111",
            "purchaseState": 0,
        }

        ok2, msg2, order2 = self.order_service.submit_order_by_id(
            user_id=user2["id"],
            raw_order_id="GPA.3333-1111-3333-11111",
        )
        self.assertFalse(ok2)
        self.assertIn("DUPLICATE_TOKEN_FOUND", msg2)
        self.assertIsNone(order2)

        # User 2 balance remains 0
        bal2 = self.ledger_service.get_user_balance(user2["id"])
        self.assertEqual(bal2["available_paisa"], 0)

    def test_submit_order_by_id_canceled_order(self):
        """Canceled order must be saved as REJECTED with 0 credit."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.4444-0000-4444-00000",
            "state": "CANCELED",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        ok, msg, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.4444-0000-4444-00000",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "REJECTED_BY_API")
        self.assertEqual(order["submission_status"], "REJECTED")
        self.assertEqual(order["verification_status"], "GOOGLE_API_FAILED")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_submit_order_by_id_pending_order(self):
        """Pending order must be saved as PENDING_REVIEW with 0 credit."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.5555-0000-5555-00000",
            "state": "PENDING",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        ok, msg, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.5555-0000-5555-00000",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "PURCHASE_PENDING")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["verification_status"], "PURCHASE_PENDING")

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_submit_order_by_id_refunded_order(self):
        """Refunded order must be saved as REJECTED with 0 credit."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.6666-0000-6666-00000",
            "state": "REFUNDED",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        ok, msg, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.6666-0000-6666-00000",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "REJECTED_BY_API")
        self.assertEqual(order["submission_status"], "REJECTED")
        self.assertEqual(order["verification_status"], "GOOGLE_API_FAILED")

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_submit_order_by_id_api_timeout_manual_review(self):
        """API timeout must queue order for manual review without rejecting or crediting."""
        import socket
        self.mock_client.orders().get.return_value.execute.side_effect = socket.timeout("Timed out")

        ok, msg, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.7777-0000-7777-00000",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["verification_status"], "NOT_CHECKED")

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_submit_order_by_id_permission_denied_manual_review(self):
        """Play Console financial permission missing must queue for manual review with diagnostic note."""
        import httplib2
        from googleapiclient.errors import HttpError
        mock_resp = httplib2.Response({"status": 403, "reason": "Forbidden"})
        self.mock_client.orders().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Permission denied"}}'
        )

        ok, msg, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.8888-0000-8888-00000",
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertIn("Financial permission", order["review_note"])

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)

    def test_submit_order_by_id_auto_verify_disabled(self):
        """When auto_verify is False, order queues for manual review without calling Google Play API."""
        ok, msg, order = self.order_service.submit_order_by_id(
            user_id=self.user_id,
            raw_order_id="GPA.9999-0000-9999-00000",
            auto_verify=False,
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "MANUAL_REVIEW_QUEUED")
        self.assertEqual(order["submission_status"], "PENDING_REVIEW")
        self.assertEqual(order["verification_status"], "NOT_CHECKED")
        self.mock_client.orders().get.assert_not_called()

        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)


if __name__ == "__main__":
    unittest.main()

