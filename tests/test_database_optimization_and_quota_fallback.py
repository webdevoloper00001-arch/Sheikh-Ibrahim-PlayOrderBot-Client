"""
Tests for Firestore read optimization, TTL caching, Abstract Base Repository,
and 429 ResourceExhausted quota fallback handling.
"""

import time
import unittest
from unittest.mock import MagicMock, patch

from app.database.base_repository import BaseRepository, IBaseRepository, is_quota_exceeded_error
from app.database.firestore_repo import FirestoreRepository
from app.database.daos.payment_method_dao import PaymentMethodDAO
from app.database.daos.settings_dao import SettingsDAO
from app.handlers.admin_api import _format_quota_exceeded_response


class MockGrpcRpcError(Exception):
    def __init__(self, code_val, details_str=""):
        super().__init__(f"gRPC error: code={code_val}, details={details_str}")
        self._code = code_val
        self._details = details_str

    def code(self):
        class CodeObj:
            def __init__(self, v):
                self.name = v
                self.value = 8 if v == "RESOURCE_EXHAUSTED" else 1
        return CodeObj(self._code)

    def details(self):
        return self._details


class DatabaseOptimizationAndQuotaFallbackTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.repo.invalidate_all_caches()

    def test_is_quota_exceeded_error_detection(self):
        """Validates detection of ResourceExhausted and 429 variations."""
        # 1. String-based errors
        e1 = Exception("429 Quota exceeded for quota metric 'Read operations' and limit 'Read operations per day'")
        self.assertTrue(is_quota_exceeded_error(e1))

        e2 = Exception("google.api_core.exceptions.ResourceExhausted: 429 Resource has been exhausted (e.g. check quota).")
        self.assertTrue(is_quota_exceeded_error(e2))

        # 2. gRPC RPC error
        grpc_err = MockGrpcRpcError("RESOURCE_EXHAUSTED", "Quota exceeded")
        self.assertTrue(is_quota_exceeded_error(grpc_err))

        # 3. Chained exceptions (__cause__)
        inner = Exception("429 Resource exhausted")
        outer = RuntimeError("Failed to query collection")
        outer.__cause__ = inner
        self.assertTrue(is_quota_exceeded_error(outer))

        # 4. Non-quota errors return False
        normal_err = ValueError("Invalid input")
        self.assertFalse(is_quota_exceeded_error(normal_err))

    def test_base_repository_interface_conformance(self):
        """Validates that FirestoreRepository conforms to BaseRepository abstract base."""
        self.assertIsInstance(self.repo, BaseRepository)

    def test_orders_cache_and_invalidation(self):
        """Validates in-memory caching for paginated orders and cache invalidation on order mutation."""
        FirestoreRepository._orders_cache["docs"] = [{"order_code": "ORD-CACHED-01"}]
        FirestoreRepository._orders_cache["timestamp"] = time.time()
        self.assertIsNotNone(FirestoreRepository._orders_cache.get("docs"))

        # Invalidate via repository method
        self.repo.invalidate_orders_cache()
        self.assertIsNone(FirestoreRepository._orders_cache.get("docs"))

    def test_withdrawals_cache_and_invalidation(self):
        """Validates in-memory caching for paginated withdrawals and cache invalidation."""
        FirestoreRepository._withdrawals_cache["docs"] = [{"payout_code": "PO-CACHED-01"}]
        FirestoreRepository._withdrawals_cache["timestamp"] = time.time()
        self.assertIsNotNone(FirestoreRepository._withdrawals_cache.get("docs"))

        # Invalidate
        self.repo.invalidate_withdrawals_cache()
        self.assertIsNone(FirestoreRepository._withdrawals_cache.get("docs"))

    def test_users_cache_and_profile_cache(self):
        """Validates user directory cache and user profile short TTL cache."""
        u = self.repo.get_or_create_user(telegram_id=999888777, username="cacheuser")
        self.assertIsNotNone(u)

        # Profile cache should be populated
        p = self.repo.get_user_by_telegram_id(999888777)
        self.assertEqual(p.get("username"), "cacheuser")
        self.assertIn(999888777, self.repo._user_profile_cache)

        # Update user should invalidate user's profile cache
        self.repo.update_user(999888777, first_name="UpdatedName")
        self.assertNotIn(999888777, self.repo._user_profile_cache)

    def test_payment_method_dao_cache(self):
        """Validates PaymentMethodDAO TTL caching."""
        self.repo.payment_method_dao.set("bkash_personal", {"name": "bKash", "display_order": 1})
        PaymentMethodDAO.invalidate_cache()
        self.assertIsNone(PaymentMethodDAO._cached_methods)

        methods = self.repo.payment_method_dao.list_all()
        self.assertIsNotNone(PaymentMethodDAO._cached_methods)
        self.assertGreaterEqual(len(methods), 1)

        PaymentMethodDAO.invalidate_cache()
        self.assertIsNone(PaymentMethodDAO._cached_methods)

    def test_settings_dao_cache(self):
        """Validates SettingsDAO TTL caching."""
        SettingsDAO.invalidate_cache()
        self.assertIsNone(SettingsDAO._cached_settings)

        settings = self.repo.settings_dao.get_all()
        self.assertIsNotNone(SettingsDAO._cached_settings)

        SettingsDAO.invalidate_cache()
        self.assertIsNone(SettingsDAO._cached_settings)

    def test_format_quota_exceeded_response(self):
        """Validates HTTP 429 response structure with Retry-After header."""
        base_h = {"Content-Type": "application/json"}
        code, headers, body = _format_quota_exceeded_response(base_h, "System busy")
        self.assertEqual(code, 429)
        self.assertEqual(headers.get("Retry-After"), "5")
        import json
        data = json.loads(body.decode("utf-8"))
        self.assertFalse(data["success"])
        self.assertEqual(data["error"], "rate_limited")
        self.assertEqual(data["message"], "System busy")


if __name__ == "__main__":
    unittest.main()
