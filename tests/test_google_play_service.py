"""
Unit test suite for GooglePlayService.
Validates authoritative purchase verification, package allowlisting,
typed error classification, token hashing, and error recovery using mocks.
"""

from pathlib import Path
import socket
import unittest
from unittest.mock import MagicMock, patch
from googleapiclient.errors import HttpError
import httplib2

from app.services.google_play_service import (
    GooglePlayService,
    VerificationResult,
    VerificationStatus,
    hash_token,
    mask_token,
)


class TestGooglePlayService(unittest.TestCase):
    def setUp(self):
        self.owned_packages = {"com.imagefiletoolkit.image_file_toolkit"}
        self.allowed_skus = {"toolkit_pro_lifetime", "toolkit_pro_monthly"}
        self.dummy_key_path = Path("secrets/google-service-account.json")
        self.mock_client = MagicMock()
        self.service = GooglePlayService(
            service_account_path=self.dummy_key_path,
            owned_packages=self.owned_packages,
            allowed_skus=self.allowed_skus,
            service_client=self.mock_client,
        )

    def test_token_hashing_and_masking(self):
        tok = "inapp:com.imagefiletoolkit:purchase_token_1234567890_abcdef"
        h1 = hash_token(tok)
        h2 = hash_token(tok)
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)  # SHA-256 hex length
        self.assertEqual(hash_token(""), "")

        masked = mask_token(tok)
        self.assertTrue(masked.startswith("inapp:"))
        self.assertTrue(masked.endswith("cdef"))
        self.assertNotIn("purchase_token_1234567890", masked)

    def test_package_not_in_owned_allowlist_fails_closed(self):
        """Third-party or unowned packages must be rejected with UNSUPPORTED_PRODUCT."""
        res = self.service.verify_product_purchase(
            package_name="com.otherdeveloper.game",
            product_id="gems_100",
            purchase_token="some_token",
        )
        self.assertEqual(res.status, VerificationStatus.UNSUPPORTED_PRODUCT)
        self.assertIn("not registered in the owner's Google Play Console allowlist", res.message)
        # Verify no external API call was made
        self.mock_client.purchases().products().get.assert_not_called()

    def test_sku_not_in_allowed_list_fails_closed(self):
        """Unapproved SKUs under an owned package must return UNSUPPORTED_PRODUCT."""
        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="unauthorized_sku_xyz",
            purchase_token="some_token",
        )
        self.assertEqual(res.status, VerificationStatus.UNSUPPORTED_PRODUCT)
        self.assertIn("not authorized for automatic verification", res.message)
        self.mock_client.purchases().products().get.assert_not_called()

    def test_missing_purchase_token(self):
        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="",
        )
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)

    def test_successful_purchase_verification(self):
        """purchaseState=0 must return VERIFIED with authoritative metadata."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "purchaseState": 0,
            "consumptionState": 0,
            "acknowledgementState": 1,
            "purchaseTimeMillis": "1729000000000",
            "regionCode": "BD",
        }

        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="valid_token_xyz",
            expected_order_id="GPA.1234-5678-9012-34567",
        )

        self.assertEqual(res.status, VerificationStatus.VERIFIED)
        self.assertEqual(res.order_id, "GPA.1234-5678-9012-34567")
        self.assertEqual(res.purchase_state, 0)
        self.assertIsNotNone(res.sanitized_details)

    def test_order_id_mismatch_fails_verification(self):
        """If user enters GPA-A but token belongs to GPA-B, must return INVALID_PURCHASE."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.9999-9999-9999-99999",  # Real token belongs to this
            "purchaseState": 0,
        }

        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="valid_token_xyz",
            expected_order_id="GPA.1111-2222-3333-44444",  # User claimed this
        )

        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)
        self.assertIn("mismatch", res.message.lower())

    def test_canceled_purchase_state(self):
        """purchaseState=1 must return PURCHASE_CANCELED."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "purchaseState": 1,
        }

        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="canceled_token",
        )
        self.assertEqual(res.status, VerificationStatus.PURCHASE_CANCELED)

    def test_pending_purchase_state(self):
        """purchaseState=2 must return PURCHASE_PENDING."""
        mock_get = self.mock_client.purchases().products().get
        mock_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "purchaseState": 2,
        }

        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="pending_token",
        )
        self.assertEqual(res.status, VerificationStatus.PURCHASE_PENDING)

    def test_invalid_token_http_404_or_400(self):
        """HttpError 404/400 indicates invalid/expired token -> INVALID_PURCHASE."""
        for code in (400, 404):
            mock_resp = httplib2.Response({"status": code, "reason": "Not Found / Bad Request"})
            self.mock_client.purchases().products().get.return_value.execute.side_effect = HttpError(
                resp=mock_resp, content=b'{"error": {"message": "Invalid token"}}'
            )

            res = self.service.verify_product_purchase(
                package_name="com.imagefiletoolkit.image_file_toolkit",
                product_id="toolkit_pro_lifetime",
                purchase_token="invalid_token",
            )
            self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)

    def test_api_permission_denied_http_403(self):
        """HttpError 401/403 must return CONFIGURATION_ERROR (not false fraud accusation)."""
        mock_resp = httplib2.Response({"status": 403, "reason": "Forbidden"})
        self.mock_client.purchases().products().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Permission denied"}}'
        )

        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="some_token",
        )
        self.assertEqual(res.status, VerificationStatus.CONFIGURATION_ERROR)

    # =========================================================================
    # Tests for verify_order_by_id (Google Play orders.get)
    # =========================================================================

    def test_verify_order_by_id_missing_id(self):
        res = self.service.verify_order_by_id("")
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)

    def test_verify_order_by_id_success_processed(self):
        """Authoritative orders.get returning PROCESSED must return VERIFIED."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PROCESSED",
            "purchaseToken": "token_abc123",
            "purchaseTimeMillis": "1729000000000",
            "lineItems": [{"productId": "toolkit_pro_lifetime", "productTitle": "Pro Lifetime"}],
        }
        # Mock cross-check verify_product_purchase
        mock_prod_get = self.mock_client.purchases().products().get
        mock_prod_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "purchaseState": 0,
            "consumptionState": 0,
            "acknowledgementState": 1,
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.VERIFIED)
        self.assertEqual(res.order_id, "GPA.1234-5678-9012-34567")
        self.assertEqual(res.product_id, "toolkit_pro_lifetime")
        self.assertEqual(res.package_name, "com.imagefiletoolkit.image_file_toolkit")
        self.assertEqual(res.purchase_token, "token_abc123")

    def test_verify_order_by_id_canceled(self):
        """orders.get returning CANCELED must return PURCHASE_CANCELED."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "CANCELED",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.PURCHASE_CANCELED)

    def test_verify_order_by_id_pending(self):
        """orders.get returning PENDING must return PURCHASE_PENDING."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PENDING",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.PURCHASE_PENDING)

    def test_verify_order_by_id_refunded(self):
        """orders.get returning REFUNDED or PARTIALLY_REFUNDED must return INVALID_PURCHASE."""
        for ref_state in ("REFUNDED", "PARTIALLY_REFUNDED", "PENDING_REFUND"):
            mock_orders_get = self.mock_client.orders().get
            mock_orders_get.return_value.execute.return_value = {
                "orderId": "GPA.1234-5678-9012-34567",
                "state": ref_state,
                "lineItems": [{"productId": "toolkit_pro_lifetime"}],
            }

            res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
            self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)

    def test_verify_order_by_id_refund_details_present(self):
        """orders.get with refundDetails present must return INVALID_PURCHASE even if state is PROCESSED."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PROCESSED",
            "refundDetails": {"refundReason": 1},
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)
        self.assertIn("refunded", res.message.lower())

    def test_verify_order_by_id_not_found_404(self):
        """orders.get returning 404 indicates order ID not found in owned packages -> INVALID_PURCHASE."""
        mock_resp = httplib2.Response({"status": 404, "reason": "Order not found"})
        self.mock_client.orders().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Order not found"}}'
        )

        res = self.service.verify_order_by_id("GPA.9999-9999-9999-99999")
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)

    def test_verify_order_by_id_permission_denied_403(self):
        """orders.get returning 401/403 indicates missing Play Console financial permissions."""
        mock_resp = httplib2.Response({"status": 403, "reason": "Forbidden"})
        self.mock_client.orders().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Permission denied: View financial data required"}}'
        )

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("Financial permission", res.message)

    def test_verify_order_by_id_timeout_returns_retryable_error(self):
        """orders.get timing out must return RETRYABLE_ERROR without falsely rejecting."""
        self.mock_client.orders().get.return_value.execute.side_effect = socket.timeout("Timed out")

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.RETRYABLE_ERROR)

    def test_verify_order_by_id_http_500_returns_retryable_error(self):
        """Google HTTP 500/503 on orders.get must return RETRYABLE_ERROR."""
        mock_resp = httplib2.Response({"status": 500, "reason": "Internal Server Error"})
        self.mock_client.orders().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Internal error"}}'
        )

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.RETRYABLE_ERROR)

    def test_verify_order_by_id_unauthorized_sku(self):
        """orders.get returning an SKU not in allowed_skus must return UNSUPPORTED_PRODUCT."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PROCESSED",
            "lineItems": [{"productId": "unauthorized_item_sku"}],
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.UNSUPPORTED_PRODUCT)
        self.assertIn("not authorized", res.message.lower())

    def test_verify_order_by_id_optional_sku_allowlist(self):
        """When allowed_skus is empty, any SKU under the owned package qualifies."""
        service_no_skus = GooglePlayService(
            service_account_path=self.dummy_key_path,
            owned_packages=self.owned_packages,
            allowed_skus=None,  # Optional SKU allowlist
            service_client=self.mock_client,
        )
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PROCESSED",
            "lineItems": [{"productId": "any_dynamic_sku"}],
        }

        res = service_no_skus.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.VERIFIED)
        self.assertEqual(res.product_id, "any_dynamic_sku")

    def test_verify_order_by_id_order_id_mismatch(self):
        """If orders.get returns a different orderId than queried, reject with INVALID_PURCHASE."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.9999-8888-7777-66666",
            "state": "PROCESSED",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        res = self.service.verify_order_by_id("GPA.1111-2222-3333-44444")
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)
        self.assertIn("mismatch", res.message.lower())

    def test_has_credentials_behavior(self):
        """has_credentials returns True if injected client or real file exists; False if missing."""
        # 1. With injected client -> True
        self.assertTrue(self.service.has_credentials())

        # 2. Without injected client and non-existent path -> False
        service_missing = GooglePlayService(
            service_account_path=Path("non_existent_key_xyz123.json"),
            owned_packages=self.owned_packages,
            service_client=None,
        )
        self.assertFalse(service_missing.has_credentials())

        # 3. With service_account_info dictionary -> True
        service_info = GooglePlayService(
            service_account_info={"client_email": "bot@example.iam.gserviceaccount.com", "private_key": "dummy"},
            owned_packages=self.owned_packages,
            service_client=None,
        )
        self.assertTrue(service_info.has_credentials())

    def test_service_account_info_invalid_fails_safely_without_leakage(self):
        """When service_account_info has invalid format, verify fails safely with CONFIGURATION_ERROR."""
        service_bad_info = GooglePlayService(
            service_account_info={"client_email": "bot@example.com"},  # missing private_key
            owned_packages=self.owned_packages,
            service_client=None,
        )

        res_order = service_bad_info.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res_order.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("not configured on server", res_order.message)
        self.assertNotIn("private_key", res_order.message.lower())

        res_prod = service_bad_info.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="tok_test",
        )
        self.assertEqual(res_prod.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("not configured on server", res_prod.message)

    def test_missing_credentials_fails_safely_without_leakage(self):
        """When credentials file is missing, verify_order_by_id & verify_product_purchase fail safely."""
        service_missing = GooglePlayService(
            service_account_path=Path("non_existent_key_xyz123.json"),
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
            service_client=None,
        )

        # 1. verify_order_by_id fails safely
        res_order = service_missing.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res_order.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("not configured on server", res_order.message)
        # Ensure non-sensitive message
        self.assertNotIn("private_key", res_order.message.lower())

        # 2. verify_product_purchase fails safely
        res_prod = service_missing.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="tok_test",
        )
        self.assertEqual(res_prod.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("not configured on server", res_prod.message)
        self.assertNotIn("private_key", res_prod.message.lower())
        self.assertIn("lacks Google Play Console permissions", res.message)

    def test_api_timeout_returns_retryable_error(self):
        """Socket timeout must return RETRYABLE_ERROR without rejecting the purchase."""
        self.mock_client.purchases().products().get.return_value.execute.side_effect = socket.timeout("Timed out")

        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="some_token",
        )
        self.assertEqual(res.status, VerificationStatus.RETRYABLE_ERROR)

    def test_api_http_500_returns_retryable_error(self):
        """Google HTTP 500/503 must return RETRYABLE_ERROR."""
        mock_resp = httplib2.Response({"status": 503, "reason": "Service Unavailable"})
        self.mock_client.purchases().products().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Internal error"}}'
        )

        res = self.service.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="some_token",
        )
        self.assertEqual(res.status, VerificationStatus.RETRYABLE_ERROR)

    def test_missing_credentials_file(self):
        """If service account JSON does not exist, return CONFIGURATION_ERROR."""
        svc = GooglePlayService(
            service_account_path=Path("non_existent_secrets_file.json"),
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
            service_client=None,  # Force client creation
        )
        res = svc.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="some_token",
        )
        self.assertEqual(res.status, VerificationStatus.CONFIGURATION_ERROR)

    # =========================================================================
    # Tests for verify_order_by_id (Google Play orders.get)
    # =========================================================================

    def test_verify_order_by_id_missing_id(self):
        res = self.service.verify_order_by_id("")
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)

    def test_verify_order_by_id_success_processed(self):
        """Authoritative orders.get returning PROCESSED must return VERIFIED."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PROCESSED",
            "purchaseToken": "token_abc123",
            "purchaseTimeMillis": "1729000000000",
            "lineItems": [{"productId": "toolkit_pro_lifetime", "productTitle": "Pro Lifetime"}],
        }
        # Mock cross-check verify_product_purchase
        mock_prod_get = self.mock_client.purchases().products().get
        mock_prod_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "purchaseState": 0,
            "consumptionState": 0,
            "acknowledgementState": 1,
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.VERIFIED)
        self.assertEqual(res.order_id, "GPA.1234-5678-9012-34567")
        self.assertEqual(res.product_id, "toolkit_pro_lifetime")
        self.assertEqual(res.package_name, "com.imagefiletoolkit.image_file_toolkit")
        self.assertEqual(res.purchase_token, "token_abc123")

    def test_verify_order_by_id_canceled(self):
        """orders.get returning CANCELED must return PURCHASE_CANCELED."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "CANCELED",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.PURCHASE_CANCELED)

    def test_verify_order_by_id_pending(self):
        """orders.get returning PENDING must return PURCHASE_PENDING."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PENDING",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.PURCHASE_PENDING)

    def test_verify_order_by_id_refunded(self):
        """orders.get returning REFUNDED or PARTIALLY_REFUNDED must return INVALID_PURCHASE."""
        for ref_state in ("REFUNDED", "PARTIALLY_REFUNDED", "PENDING_REFUND"):
            mock_orders_get = self.mock_client.orders().get
            mock_orders_get.return_value.execute.return_value = {
                "orderId": "GPA.1234-5678-9012-34567",
                "state": ref_state,
                "lineItems": [{"productId": "toolkit_pro_lifetime"}],
            }

            res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
            self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)

    def test_verify_order_by_id_refund_details_present(self):
        """orders.get with refundDetails present must return INVALID_PURCHASE even if state is PROCESSED."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PROCESSED",
            "refundDetails": {"refundReason": 1},
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)
        self.assertIn("refunded", res.message.lower())

    def test_verify_order_by_id_not_found_404(self):
        """orders.get returning 404 indicates order ID not found in owned packages -> INVALID_PURCHASE."""
        mock_resp = httplib2.Response({"status": 404, "reason": "Order not found"})
        self.mock_client.orders().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Order not found"}}'
        )

        res = self.service.verify_order_by_id("GPA.9999-9999-9999-99999")
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)

    def test_verify_order_by_id_permission_denied_403(self):
        """orders.get returning 401/403 indicates missing Play Console financial permissions."""
        mock_resp = httplib2.Response({"status": 403, "reason": "Forbidden"})
        self.mock_client.orders().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Permission denied: View financial data required"}}'
        )

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("Financial permission", res.message)

    def test_verify_order_by_id_timeout_returns_retryable_error(self):
        """orders.get timing out must return RETRYABLE_ERROR without falsely rejecting."""
        self.mock_client.orders().get.return_value.execute.side_effect = socket.timeout("Timed out")

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.RETRYABLE_ERROR)

    def test_verify_order_by_id_http_500_returns_retryable_error(self):
        """Google HTTP 500/503 on orders.get must return RETRYABLE_ERROR."""
        mock_resp = httplib2.Response({"status": 500, "reason": "Internal Server Error"})
        self.mock_client.orders().get.return_value.execute.side_effect = HttpError(
            resp=mock_resp, content=b'{"error": {"message": "Internal error"}}'
        )

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.RETRYABLE_ERROR)

    def test_verify_order_by_id_unauthorized_sku(self):
        """orders.get returning an SKU not in allowed_skus must return UNSUPPORTED_PRODUCT."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PROCESSED",
            "lineItems": [{"productId": "unauthorized_item_sku"}],
        }

        res = self.service.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.UNSUPPORTED_PRODUCT)
        self.assertIn("not authorized", res.message.lower())

    def test_verify_order_by_id_optional_sku_allowlist(self):
        """When allowed_skus is empty, any SKU under the owned package qualifies."""
        service_no_skus = GooglePlayService(
            service_account_path=self.dummy_key_path,
            owned_packages=self.owned_packages,
            allowed_skus=None,  # Optional SKU allowlist
            service_client=self.mock_client,
        )
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.1234-5678-9012-34567",
            "state": "PROCESSED",
            "lineItems": [{"productId": "any_dynamic_sku"}],
        }

        res = service_no_skus.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res.status, VerificationStatus.VERIFIED)
        self.assertEqual(res.product_id, "any_dynamic_sku")

    def test_verify_order_by_id_order_id_mismatch(self):
        """If orders.get returns a different orderId than queried, reject with INVALID_PURCHASE."""
        mock_orders_get = self.mock_client.orders().get
        mock_orders_get.return_value.execute.return_value = {
            "orderId": "GPA.9999-8888-7777-66666",
            "state": "PROCESSED",
            "lineItems": [{"productId": "toolkit_pro_lifetime"}],
        }

        res = self.service.verify_order_by_id("GPA.1111-2222-3333-44444")
        self.assertEqual(res.status, VerificationStatus.INVALID_PURCHASE)
        self.assertIn("mismatch", res.message.lower())

    def test_has_credentials_behavior(self):
        """has_credentials returns True if injected client or real file exists; False if missing."""
        # 1. With injected client -> True
        self.assertTrue(self.service.has_credentials())

        # 2. Without injected client and non-existent path -> False
        service_missing = GooglePlayService(
            service_account_path=Path("non_existent_key_xyz123.json"),
            owned_packages=self.owned_packages,
            service_client=None,
        )
        self.assertFalse(service_missing.has_credentials())

        # 3. With service_account_info dictionary -> True
        service_info = GooglePlayService(
            service_account_info={"client_email": "bot@example.iam.gserviceaccount.com", "private_key": "dummy"},
            owned_packages=self.owned_packages,
            service_client=None,
        )
        self.assertTrue(service_info.has_credentials())

    def test_service_account_info_invalid_fails_safely_without_leakage(self):
        """When service_account_info has invalid format, verify fails safely with CONFIGURATION_ERROR."""
        service_bad_info = GooglePlayService(
            service_account_info={"client_email": "bot@example.com"},  # missing private_key
            owned_packages=self.owned_packages,
            service_client=None,
        )

        res_order = service_bad_info.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res_order.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("not configured on server", res_order.message)
        self.assertNotIn("private_key", res_order.message.lower())

        res_prod = service_bad_info.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="tok_test",
        )
        self.assertEqual(res_prod.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("not configured on server", res_prod.message)

    def test_missing_credentials_fails_safely_without_leakage(self):
        """When credentials file is missing, verify_order_by_id & verify_product_purchase fail safely."""
        service_missing = GooglePlayService(
            service_account_path=Path("non_existent_key_xyz123.json"),
            owned_packages={"com.imagefiletoolkit.image_file_toolkit"},
            service_client=None,
        )

        # 1. verify_order_by_id fails safely
        res_order = service_missing.verify_order_by_id("GPA.1234-5678-9012-34567")
        self.assertEqual(res_order.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("not configured on server", res_order.message)
        # Ensure non-sensitive message
        self.assertNotIn("private_key", res_order.message.lower())

        # 2. verify_product_purchase fails safely
        res_prod = service_missing.verify_product_purchase(
            package_name="com.imagefiletoolkit.image_file_toolkit",
            product_id="toolkit_pro_lifetime",
            purchase_token="tok_test",
        )
        self.assertEqual(res_prod.status, VerificationStatus.CONFIGURATION_ERROR)
        self.assertIn("not configured on server", res_prod.message)
        self.assertNotIn("private_key", res_prod.message.lower())

    @patch("app.services.google_play_service.build")
    @patch("app.services.google_play_service.service_account.Credentials.from_service_account_info")
    def test_google_service_account_json_works_without_file_on_disk(self, mock_from_info, mock_build):
        """GOOGLE_SERVICE_ACCOUNT_JSON client instantiation succeeds even when service_account_path is non-existent."""
        mock_creds = MagicMock()
        mock_from_info.return_value = mock_creds
        mock_resource = MagicMock()
        mock_build.return_value = mock_resource

        non_existent_file = Path("secrets/non_existent_fake_key_9999.json")
        self.assertFalse(non_existent_file.exists())

        raw_info = {
            "type": "service_account",
            "client_email": "render_svc@example.iam.gserviceaccount.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\\nMIIEvgIBADANBg\\n-----END PRIVATE KEY-----",
        }

        service = GooglePlayService(
            service_account_path=non_existent_file,
            service_account_info=raw_info,
            owned_packages=self.owned_packages,
        )

        self.assertTrue(service.has_credentials())
        self.assertEqual(service.credential_source, "JSON environment variable")

        client = service._get_client()
        self.assertEqual(client, mock_resource)
        mock_from_info.assert_called_once()
        passed_info = mock_from_info.call_args[0][0]
        self.assertEqual(passed_info["client_email"], "render_svc@example.iam.gserviceaccount.com")
        self.assertIn("\n", passed_info["private_key"])
        self.assertNotIn("\\n", passed_info["private_key"])
        mock_build.assert_called_once_with("androidpublisher", "v3", credentials=mock_creds, cache_discovery=False)

    @patch("app.services.google_play_service.build")
    @patch("app.services.google_play_service.service_account.Credentials.from_service_account_file")
    @patch("app.services.google_play_service.service_account.Credentials.from_service_account_info")
    def test_google_service_account_json_takes_precedence_over_file(self, mock_from_info, mock_from_file, mock_build):
        """When both service_account_info and service_account_path are provided, JSON info is preferred."""
        mock_from_info.return_value = MagicMock()
        mock_build.return_value = MagicMock()

        dummy_path = Path("secrets/google-service-account.json")
        info = {"type": "service_account", "client_email": "priority@example.com"}

        service = GooglePlayService(
            service_account_path=dummy_path,
            service_account_info=info,
            owned_packages=self.owned_packages,
        )

        service._get_client()
        mock_from_info.assert_called_once()
        mock_from_file.assert_not_called()

    @patch("app.services.google_play_service.build")
    @patch("app.services.google_play_service.service_account.Credentials.from_service_account_info")
    def test_google_play_client_cached_and_bounded_timeout(self, mock_from_info, mock_build):
        """GooglePlayService caches its API client across calls and enforces bounded request_timeout."""
        mock_from_info.return_value = MagicMock()
        mock_build.return_value = MagicMock()

        service = GooglePlayService(
            service_account_info={"type": "service_account", "client_email": "fast@example.com"},
            owned_packages=self.owned_packages,
            request_timeout=5.0,
        )
        self.assertEqual(service.request_timeout, 5.0)
        c1 = service._get_client()
        c2 = service._get_client()
        self.assertIs(c1, c2)
        mock_build.assert_called_once()


if __name__ == "__main__":
    unittest.main()

