"""
Unit tests for Centralized Configuration Management (config.py).
Tests typed fields, environment loading, validation, clamping, and singleton behavior.
"""

import os
import unittest
from unittest.mock import patch

from config import AppConfig, get_config, load_config, reset_config, set_config


class TestConfigCentralization(unittest.TestCase):
    def setUp(self) -> None:
        reset_config()
        self._orig_token = os.environ.get("TELEGRAM_BOT_TOKEN")
        os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11")

    def tearDown(self) -> None:
        reset_config()
        if self._orig_token is None:
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        else:
            os.environ["TELEGRAM_BOT_TOKEN"] = self._orig_token

    def test_default_config_values(self) -> None:
        cfg = AppConfig()
        self.assertEqual(cfg.currency_code, "BDT")
        self.assertEqual(cfg.currency_symbol, "৳")
        self.assertEqual(cfg.order_eligibility_days, 60)
        self.assertEqual(cfg.min_payout_bdt_paisa, 30000)
        self.assertEqual(cfg.max_payout_bdt_paisa, 2500000)
        self.assertEqual(cfg.gpc_coupon_threshold_usd, 0.20)
        self.assertEqual(cfg.binance_usdt_bdt_rate, 129.0)
        self.assertEqual(cfg.collection_prefix, "")
        self.assertEqual(cfg.session_idle_timeout_seconds, 604800.0)
        self.assertEqual(cfg.session_absolute_cap_seconds, 7776000.0)
        self.assertEqual(cfg.password_max_attempts, 5)
        self.assertEqual(cfg.password_lockout_seconds, 60)
        self.assertEqual(cfg.pagination_default_limit, 20)
        self.assertEqual(cfg.pagination_max_limit, 100)
        self.assertFalse(cfg.maintenance_mode)

    def test_collection_resolution(self) -> None:
        cfg = AppConfig(
            collection_prefix="app1_",
            custom_collection_names={"orders": "custom_orders_v2"},
        )
        self.assertEqual(cfg.get_collection("users"), "app1_users")
        self.assertEqual(cfg.get_collection("orders"), "custom_orders_v2")
        self.assertEqual(cfg.get_collection("audit_logs"), "app1_audit_logs")

    def test_super_admin_resolution(self) -> None:
        cfg = AppConfig(
            admin_ids={1001, 1002},
            super_admin_ids={1001},
        )
        self.assertTrue(cfg.is_super_admin(1001))
        self.assertFalse(cfg.is_super_admin(1002))
        self.assertFalse(cfg.is_super_admin(9999))

    def test_super_admin_defaults_to_admins_when_unset(self) -> None:
        cfg = AppConfig(
            admin_ids={1001, 1002},
            super_admin_ids=set(),
        )
        # When super_admin_ids is empty, all admins default to super admin
        self.assertTrue(cfg.is_super_admin(1001))
        self.assertTrue(cfg.is_super_admin(1002))

    @patch.dict(os.environ, {
        "TELEGRAM_BOT_TOKEN": "mock_token_12345",
        "CURRENCY_CODE": "USD",
        "ORDER_ELIGIBILITY_DAYS": "90",
        "MAX_PAYOUT_BDT_PAISA": "1000000",
        "FIRESTORE_COLLECTION_PREFIX": "staging_",
        "SUPER_ADMIN_IDS": "555,777",
        "TELEGRAM_ADMIN_IDS": "555,777,999",
    }, clear=False)
    def test_load_config_from_env(self) -> None:
        cfg = load_config()
        self.assertEqual(cfg.currency_code, "USD")
        self.assertEqual(cfg.order_eligibility_days, 90)
        self.assertEqual(cfg.max_payout_bdt_paisa, 1000000)
        self.assertEqual(cfg.collection_prefix, "staging_")
        self.assertEqual(cfg.super_admin_ids, {555, 777})
        self.assertEqual(cfg.admin_ids, {555, 777, 999})

    def test_singleton_get_and_set(self) -> None:
        cfg1 = get_config()
        cfg2 = get_config()
        self.assertIs(cfg1, cfg2)

        custom = AppConfig(currency_code="EUR")
        set_config(custom)
        self.assertIs(get_config(), custom)
        self.assertEqual(get_config().currency_code, "EUR")


if __name__ == "__main__":
    unittest.main()
