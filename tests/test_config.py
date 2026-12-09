"""
Unit tests for config.py.
"""

import os
import tempfile
import unittest
from pathlib import Path
from config import AppConfig, parse_admin_ids, load_config


class TestConfig(unittest.TestCase):
    """Test suite for configuration loading and validation."""

    def setUp(self):
        self._orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_parse_admin_ids_valid(self):
        raw = "12345, 67890, 99999"
        parsed = parse_admin_ids(raw)
        self.assertEqual(parsed, {12345, 67890, 99999})

    def test_parse_admin_ids_empty(self):
        self.assertEqual(parse_admin_ids(""), set())
        self.assertEqual(parse_admin_ids("   "), set())

    def test_parse_admin_ids_with_invalid_entries(self):
        raw = "12345, invalid_id, 67890, "
        parsed = parse_admin_ids(raw)
        self.assertEqual(parsed, {12345, 67890})

    def test_is_admin(self):
        config = AppConfig(bot_token="dummy_token", admin_ids={111, 222})
        self.assertTrue(config.is_admin(111))
        self.assertTrue(config.is_admin(222))
        self.assertFalse(config.is_admin(333))

    def test_missing_token_uses_fallback_default(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("DEFAULT_LANGUAGE=en\n")
            temp_path = Path(tf.name)

        old_val = os.environ.get("TELEGRAM_BOT_TOKEN")
        try:
            if "TELEGRAM_BOT_TOKEN" in os.environ:
                del os.environ["TELEGRAM_BOT_TOKEN"]
            cfg = load_config(env_path=temp_path)
            self.assertTrue(bool(cfg.bot_token))
        finally:
            if old_val is not None:
                os.environ["TELEGRAM_BOT_TOKEN"] = old_val
            try:
                temp_path.unlink()
            except OSError:
                pass

    def test_valid_custom_config(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token_123\n")
            tf.write("TELEGRAM_ADMIN_IDS=123,456\n")
            tf.write("DEFAULT_REWARD_BDT_PAISA=5000\n")
            tf.write("MIN_PAYOUT_BDT_PAISA=25000\n")
            tf.write("DEFAULT_LANGUAGE=en\n")
            temp_path = Path(tf.name)

        old_val = os.environ.get("TELEGRAM_BOT_TOKEN")
        try:
            cfg = load_config(env_path=temp_path)
            self.assertEqual(cfg.bot_token, "test_token_123")
            self.assertEqual(cfg.admin_ids, {123, 456})
            self.assertEqual(cfg.default_reward_bdt_paisa, 5000)
            self.assertEqual(cfg.min_payout_bdt_paisa, 25000)
            self.assertEqual(cfg.default_language, "en")
            self.assertEqual(cfg.port, 8080)
        finally:
            if old_val is not None:
                os.environ["TELEGRAM_BOT_TOKEN"] = old_val
            try:
                temp_path.unlink()
            except OSError:
                pass

    def test_default_language_defaults_to_english(self):
        """When DEFAULT_LANGUAGE is omitted or invalid, configuration defaults to 'en'."""
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token_default_lang\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertEqual(cfg.default_language, "en")
        finally:
            p.unlink(missing_ok=True)

        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token_invalid_lang\nDEFAULT_LANGUAGE=unsupported_lang\n")
            p2 = Path(tf.name)
        try:
            cfg2 = load_config(env_path=p2)
            self.assertEqual(cfg2.default_language, "en")
        finally:
            p2.unlink(missing_ok=True)

    def test_port_configuration(self):
        old_port = os.environ.get("PORT")
        try:
            # 1. Custom valid port
            with tempfile.NamedTemporaryFile("w", delete=False) as tf:
                tf.write("TELEGRAM_BOT_TOKEN=test_token\nPORT=10000\n")
                p1 = Path(tf.name)
            try:
                cfg = load_config(env_path=p1)
                self.assertEqual(cfg.port, 10000)
            finally:
                p1.unlink(missing_ok=True)

            # 2. Invalid non-numeric port falls back to 8080
            with tempfile.NamedTemporaryFile("w", delete=False) as tf:
                tf.write("TELEGRAM_BOT_TOKEN=test_token\nPORT=not_a_number\n")
                p2 = Path(tf.name)
            try:
                cfg = load_config(env_path=p2)
                self.assertEqual(cfg.port, 8080)
            finally:
                p2.unlink(missing_ok=True)

            # 3. Out-of-range port falls back to 8080
            with tempfile.NamedTemporaryFile("w", delete=False) as tf:
                tf.write("TELEGRAM_BOT_TOKEN=test_token\nPORT=999999\n")
                p3 = Path(tf.name)
            try:
                cfg = load_config(env_path=p3)
                self.assertEqual(cfg.port, 8080)
            finally:
                p3.unlink(missing_ok=True)
        finally:
            if old_port is not None:
                os.environ["PORT"] = old_port
            elif "PORT" in os.environ:
                del os.environ["PORT"]

    def test_google_service_account_path_render_absolute(self):
        """Render secret file path (/etc/secrets/...) must be preserved as absolute path."""
        render_path = "/etc/secrets/google-service-account.json"
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write(f"GOOGLE_SERVICE_ACCOUNT_FILE={render_path}\n")
            tf.write("GOOGLE_PLAY_OWNED_PACKAGES=com.example.app\n")
            tf.write("GOOGLE_PLAY_ALLOWED_SKUS=sku1,sku2\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertEqual(str(cfg.google_service_account_path).replace("\\", "/"), render_path)
            self.assertEqual(cfg.owned_package_names, {"com.example.app"})
            self.assertEqual(cfg.allowed_product_skus, {"sku1", "sku2"})
            self.assertTrue(cfg.google_play_auto_verify)
        finally:
            p.unlink(missing_ok=True)

    def test_google_service_account_path_local_relative(self):
        """Relative path must resolve relative to project base_dir."""
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write("GOOGLE_SERVICE_ACCOUNT_FILE=custom_secrets/my_key.json\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            expected = (Path(__file__).resolve().parent.parent / "custom_secrets/my_key.json").resolve()
            self.assertEqual(cfg.google_service_account_path, expected)
        finally:
            p.unlink(missing_ok=True)

    def test_has_google_credentials_property(self):
        """has_google_credentials must return True when file exists, False otherwise."""
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("{}")
            existing_file = Path(tf.name)

        try:
            cfg_exists = AppConfig(bot_token="tok", google_service_account_path=existing_file)
            self.assertTrue(cfg_exists.has_google_credentials)

            non_existent = Path("non_existent_path_xyz123.json")
            cfg_missing = AppConfig(bot_token="tok", google_service_account_path=non_existent)
            self.assertFalse(cfg_missing.has_google_credentials)

            # With JSON info
            cfg_json = AppConfig(bot_token="tok", google_service_account_info={"client_email": "bot@example.com"})
            self.assertTrue(cfg_json.has_google_credentials)
        finally:
            existing_file.unlink(missing_ok=True)

    def test_google_service_account_json_env_valid(self):
        """GOOGLE_SERVICE_ACCOUNT_JSON must be parsed into google_service_account_info dict."""
        json_str = '{"type": "service_account", "client_email": "verifier@playorderbot.iam.gserviceaccount.com"}'
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write(f"GOOGLE_SERVICE_ACCOUNT_JSON={json_str}\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertIsNotNone(cfg.google_service_account_info)
            self.assertEqual(cfg.google_service_account_info.get("client_email"), "verifier@playorderbot.iam.gserviceaccount.com")
            self.assertTrue(cfg.has_google_credentials)
        finally:
            p.unlink(missing_ok=True)

    def test_google_service_account_json_env_malformed_falls_back_safely(self):
        """Malformed JSON in GOOGLE_SERVICE_ACCOUNT_JSON must log error and fall back without crashing."""
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write("GOOGLE_SERVICE_ACCOUNT_JSON={not valid json\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertIsNone(cfg.google_service_account_info)
        finally:
            p.unlink(missing_ok=True)

    def test_google_service_account_json_precedence_over_file(self):
        """GOOGLE_SERVICE_ACCOUNT_JSON must take precedence over GOOGLE_SERVICE_ACCOUNT_FILE."""
        json_str = '{"type": "service_account", "client_email": "priority@example.com"}'
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write(f"GOOGLE_SERVICE_ACCOUNT_JSON={json_str}\n")
            tf.write("GOOGLE_SERVICE_ACCOUNT_FILE=/some/fallback/file.json\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertIsNotNone(cfg.google_service_account_info)
            self.assertEqual(cfg.google_service_account_info.get("client_email"), "priority@example.com")
            self.assertEqual(cfg.google_service_account_source, "JSON environment variable")
            self.assertEqual(cfg.credential_source, "JSON environment variable")
            self.assertTrue(cfg.has_google_credentials)
        finally:
            p.unlink(missing_ok=True)

    def test_google_service_account_json_works_when_file_does_not_exist(self):
        """GOOGLE_SERVICE_ACCOUNT_JSON must work and provide valid credentials even when no file exists on disk."""
        json_str = '{"type": "service_account", "client_email": "render_verifier@example.iam.gserviceaccount.com", "private_key": "-----BEGIN KEY-----\\nMIIE\\n-----END KEY-----"}'
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write(f"GOOGLE_SERVICE_ACCOUNT_JSON={json_str}\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertIsNotNone(cfg.google_service_account_info)
            self.assertEqual(cfg.google_service_account_info.get("client_email"), "render_verifier@example.iam.gserviceaccount.com")
            self.assertIn("\n", cfg.google_service_account_info.get("private_key"))
            self.assertEqual(cfg.google_service_account_source, "JSON environment variable")
            self.assertEqual(cfg.credential_source, "JSON environment variable")
            self.assertTrue(cfg.has_google_credentials)
        finally:
            p.unlink(missing_ok=True)

    def test_google_service_account_json_quoted_parsing(self):
        """GOOGLE_SERVICE_ACCOUNT_JSON with surrounding single or double quotes must parse cleanly."""
        raw_inner = '{"type": "service_account", "client_email": "quoted@example.com"}'
        # Single-quoted
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write(f"GOOGLE_SERVICE_ACCOUNT_JSON='{raw_inner}'\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertIsNotNone(cfg.google_service_account_info)
            self.assertEqual(cfg.google_service_account_info.get("client_email"), "quoted@example.com")
            self.assertEqual(cfg.credential_source, "JSON environment variable")
        finally:
            p.unlink(missing_ok=True)

    def test_credential_source_diagnostic_reporting(self):
        """credential_source must report exact category: JSON env, configured file, local default, or missing."""
        # 1. Configured file (exists)
        with tempfile.NamedTemporaryFile("w", delete=False) as key_f:
            key_f.write("{}")
            key_path = Path(key_f.name)

        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write(f"GOOGLE_SERVICE_ACCOUNT_FILE={key_path.as_posix()}\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertEqual(cfg.google_service_account_source, "configured file")
            self.assertEqual(cfg.credential_source, "configured file")
            self.assertTrue(cfg.has_google_credentials)
        finally:
            key_path.unlink(missing_ok=True)
            p.unlink(missing_ok=True)

        # 2. Configured file (missing)
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write("GOOGLE_SERVICE_ACCOUNT_FILE=/tmp/non_existent_key_file_98765.json\n")
            p = Path(tf.name)
        try:
            cfg = load_config(env_path=p)
            self.assertEqual(cfg.google_service_account_source, "missing")
            self.assertEqual(cfg.credential_source, "missing")
            self.assertFalse(cfg.has_google_credentials)
        finally:
            p.unlink(missing_ok=True)

    def test_canonical_telegram_admin_ids_and_admin_ids_fallback(self):
        """Canonical TELEGRAM_ADMIN_IDS takes precedence; legacy ADMIN_IDS works as fallback."""
        os.environ.pop("TELEGRAM_ADMIN_IDS", None)
        os.environ.pop("ADMIN_IDS", None)

        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write("ADMIN_IDS=101,202\n")
            p1 = Path(tf.name)
        try:
            cfg1 = load_config(env_path=p1)
            self.assertEqual(cfg1.admin_ids, {101, 202})
        finally:
            p1.unlink(missing_ok=True)

        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write("TELEGRAM_ADMIN_IDS=303\n")
            tf.write("ADMIN_IDS=101,202\n")
            p2 = Path(tf.name)
        try:
            cfg2 = load_config(env_path=p2)
            self.assertEqual(cfg2.admin_ids, {303})
        finally:
            p2.unlink(missing_ok=True)

    def test_canonical_google_service_account_and_legacy_alias_fallback(self):
        """Canonical GOOGLE_SERVICE_ACCOUNT_JSON/_FILE takes precedence over GOOGLE_PLAY_SERVICE_ACCOUNT."""
        for k in ("GOOGLE_SERVICE_ACCOUNT_JSON", "GOOGLE_SERVICE_ACCOUNT_FILE", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_PLAY_SERVICE_ACCOUNT"):
            os.environ.pop(k, None)

        raw_inner = '{"type": "service_account", "client_email": "legacy-sa@example.com"}'
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write(f"GOOGLE_PLAY_SERVICE_ACCOUNT='{raw_inner}'\n")
            p1 = Path(tf.name)
        try:
            cfg1 = load_config(env_path=p1)
            self.assertEqual(cfg1.google_service_account_info.get("client_email"), "legacy-sa@example.com")
            self.assertEqual(cfg1.credential_source, "JSON environment variable")
        finally:
            p1.unlink(missing_ok=True)

        canon_inner = '{"type": "service_account", "client_email": "canon-sa@example.com"}'
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("TELEGRAM_BOT_TOKEN=test_token\n")
            tf.write(f"GOOGLE_SERVICE_ACCOUNT_JSON='{canon_inner}'\n")
            tf.write(f"GOOGLE_PLAY_SERVICE_ACCOUNT='{raw_inner}'\n")
            p2 = Path(tf.name)
        try:
            cfg2 = load_config(env_path=p2)
            self.assertEqual(cfg2.google_service_account_info.get("client_email"), "canon-sa@example.com")
        finally:
            p2.unlink(missing_ok=True)

    def test_webhook_lease_seconds_canonical_and_bounds(self):
        """Both functions.main and app.webhook read validated WEBHOOK_LEASE_SECONDS with 65s default."""
        from app.webhook import get_webhook_lease_seconds as wh_lease
        from functions.main import get_webhook_lease_seconds as fn_lease

        os.environ.pop("WEBHOOK_LEASE_SECONDS", None)
        self.assertEqual(wh_lease(), 65)
        self.assertEqual(fn_lease(), 65)

        os.environ["WEBHOOK_LEASE_SECONDS"] = "90"
        self.assertEqual(wh_lease(), 90)
        self.assertEqual(fn_lease(), 90)

        for bad in ("5", "9999", "not_int"):
            os.environ["WEBHOOK_LEASE_SECONDS"] = bad
            self.assertEqual(wh_lease(), 65)
            self.assertEqual(fn_lease(), 65)


if __name__ == "__main__":
    unittest.main()
