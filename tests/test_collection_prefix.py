"""
Unit tests for Dynamic Collection Resolver and Proxy (app/database/firestore_repo.py).
Tests prefixing, custom collection mapping, and mock data synchronization.
"""

import unittest

from app.database.firestore_repo import FirestoreRepository, _PrefixedFirestoreClient
from config import AppConfig, reset_config, set_config


class TestCollectionPrefix(unittest.TestCase):
    def setUp(self) -> None:
        reset_config()

    def tearDown(self) -> None:
        reset_config()

    def test_default_collection_names(self) -> None:
        repo = FirestoreRepository(use_mock=True)
        self.assertEqual(repo.get_collection_name("orders"), "orders")
        self.assertEqual(repo.get_collection_name("users"), "users")
        self.assertEqual(repo.get_collection_name("withdrawals"), "withdrawals")
        self.assertEqual(repo.get_collection_name("audit_logs"), "audit_logs")
        self.assertEqual(repo.get_collection_name("ledger_transactions"), "ledger_transactions")

    def test_prefixed_collection_names(self) -> None:
        cfg = AppConfig(collection_prefix="staging_")
        set_config(cfg)

        repo = FirestoreRepository(use_mock=True, collection_prefix="staging_")
        self.assertEqual(repo.get_collection_name("orders"), "staging_orders")
        self.assertEqual(repo.get_collection_name("users"), "staging_users")
        self.assertEqual(repo.get_collection_name("withdrawals"), "staging_withdrawals")

    def test_custom_collection_mapping(self) -> None:
        cfg = AppConfig(
            collection_prefix="tenant1_",
            custom_collection_names={"orders": "tenant1_purchase_records_v2"},
        )
        set_config(cfg)

        repo = FirestoreRepository(
            use_mock=True,
            collection_prefix="tenant1_",
            custom_collection_names={"orders": "tenant1_purchase_records_v2"},
        )
        # Custom mapping takes precedence over default prefixing
        self.assertEqual(repo.get_collection_name("orders"), "tenant1_purchase_records_v2")
        # Other collections use prefix
        self.assertEqual(repo.get_collection_name("users"), "tenant1_users")

    def test_prefixed_client_proxy_resolves_collection_names(self) -> None:
        class DummyClient:
            def __init__(self) -> None:
                self.calls = []

            def collection(self, name: str) -> str:
                self.calls.append(name)
                return f"COLLECTION:{name}"

        raw_client = DummyClient()
        resolver = lambda name: f"prefix_{name}"
        proxy = _PrefixedFirestoreClient(raw_client, resolver)

        res = proxy.collection("orders")
        self.assertEqual(res, "COLLECTION:prefix_orders")
        self.assertEqual(raw_client.calls, ["prefix_orders"])

    def test_mock_data_dual_keying(self) -> None:
        repo = FirestoreRepository(use_mock=True, collection_prefix="test_")
        # Both base and prefixed keys should point to the exact same dictionary in memory
        self.assertIn("orders", repo._mock_data)
        self.assertIn("test_orders", repo._mock_data)
        self.assertIs(repo._mock_data["orders"], repo._mock_data["test_orders"])

        # Inserting into base should reflect in prefixed
        repo._mock_data["orders"]["item1"] = {"val": 42}
        self.assertEqual(repo._mock_data["test_orders"]["item1"]["val"], 42)


if __name__ == "__main__":
    unittest.main()
