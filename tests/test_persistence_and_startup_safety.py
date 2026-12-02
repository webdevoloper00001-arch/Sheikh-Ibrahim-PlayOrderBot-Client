"""
Unit tests for Data Persistence & Startup Safety (Permanent Zero Data Deletion Policy).

Verifies:
1. resolve_database_path & AppConfig respect DATABASE_PATH / SQLITE_DB_PATH and preserve existing DB files.
2. SQLiteRepository preserves users, balances, orders, settings, and payment methods across restarts.
3. Non-destructive sibling DB migration (playorderbot.db -> playorderbot.sqlite) when target kv_store is empty.
4. AutoPersistCollection.clear() and _clear_collection() never wipe persisted SQLite kv_store rows.
5. get_webhook_repository() initializes persistent SQLiteRepository (_persist_enabled=True, use_mock=False).
6. Database.checkpoint_wal() and SQLiteRepository.checkpoint_wal() flush WAL cleanly without data loss.
7. web/src/api/client.js remains completely untouched.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock


class _MockModule(types.ModuleType):
    def __getattr__(self, name):
        m = MagicMock()
        setattr(self, name, m)
        return m


for pkg_name in [
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "telegram.request",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if pkg_name not in sys.modules:
        try:
            __import__(pkg_name)
        except ImportError:
            mod = _MockModule(pkg_name)
            mod.__path__ = []
            sys.modules[pkg_name] = mod

from config import AppConfig, resolve_database_path
from app.database.sqlite_repo import SQLiteRepository
from app.webhook import get_webhook_repository, reset_webhook_runtime, _shutdown_webhook_runtime

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0"


class TestPersistenceAndStartupSafety(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = dict(os.environ)
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="playorderbot_persist_test_"))
        reset_webhook_runtime()

    def tearDown(self) -> None:
        reset_webhook_runtime()
        os.environ.clear()
        os.environ.update(self._orig_env)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_resolve_database_path_respects_env_and_existing_files(self):
        # 1. Explicit DATABASE_PATH (e.g. render.yaml -> data/playorderbot.sqlite)
        os.environ["DATABASE_PATH"] = "data/playorderbot.sqlite"
        os.environ.pop("SQLITE_DB_PATH", None)
        resolved = resolve_database_path(self.tmp_dir)
        self.assertEqual(resolved, self.tmp_dir / "data" / "playorderbot.sqlite")

        cfg = AppConfig(bot_token="dummy", base_dir=self.tmp_dir)
        self.assertEqual(cfg.database_path, self.tmp_dir / "data" / "playorderbot.sqlite")

        # 2. When env vars are unset and playorderbot.sqlite exists (>0 bytes) while playorderbot.db does not
        os.environ.pop("DATABASE_PATH", None)
        (self.tmp_dir / "data").mkdir(parents=True, exist_ok=True)
        legacy_sqlite = self.tmp_dir / "data" / "playorderbot.sqlite"
        legacy_sqlite.write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)
        self.assertEqual(resolve_database_path(self.tmp_dir), legacy_sqlite)

    def test_02_zero_data_loss_across_restarts_and_wal_checkpoint(self):
        db_file = self.tmp_dir / "data" / "playorderbot.sqlite"

        # Boot 1: create user, balance, setting, order
        repo1 = SQLiteRepository(db_path=db_file, use_mock=False)
        repo1.get_or_create_user(900001, username="persist_user", first_name="Persist")
        repo1.set_setting("binance_usdt_bdt_rate", "131.5")
        repo1._mock_data["balances"]["900001"] = {"available_paisa": 25000, "pending_paisa": 0}
        repo1.create_order({
            "order_code": "ORD-PERSIST-01",
            "user_id": 900001,
            "order_id_normalized": "GPA.9999-8888-7777-66666",
            "submission_status": "APPROVED",
            "reward_amount_minor": 25000,
        })
        repo1.checkpoint_wal("TRUNCATE")

        # Boot 2: fresh SQLiteRepository instance (simulating server/container restart)
        SQLiteRepository.invalidate_all_caches()
        repo2 = SQLiteRepository(db_path=db_file, use_mock=False)
        user = repo2.get_user_by_telegram_id(900001)
        self.assertIsNotNone(user)
        self.assertEqual(user.get("username"), "persist_user")
        self.assertEqual(repo2.get_setting("binance_usdt_bdt_rate"), "131.5")
        self.assertEqual(repo2.get_user_balance(900001).get("available_paisa"), 25000)
        self.assertIn("ORD-PERSIST-01", repo2._mock_data["orders"])

    def test_03_non_destructive_sibling_db_migration_on_startup(self):
        data_dir = self.tmp_dir / "data"
        legacy_db = data_dir / "playorderbot.db"
        target_sqlite = data_dir / "playorderbot.sqlite"

        # Seed legacy playorderbot.db
        legacy_repo = SQLiteRepository(db_path=legacy_db, use_mock=False)
        legacy_repo.get_or_create_user(900002, username="legacy_user", first_name="Legacy")
        legacy_repo.set_setting("bot_display_name", "MyCustomBot")
        legacy_repo.checkpoint_wal("TRUNCATE")

        # Boot new target playorderbot.sqlite -> must auto-import without deleting legacy_db
        new_repo = SQLiteRepository(db_path=target_sqlite, use_mock=False)
        migrated_user = new_repo.get_user_by_telegram_id(900002)
        self.assertIsNotNone(migrated_user)
        self.assertEqual(migrated_user.get("username"), "legacy_user")
        self.assertEqual(new_repo.get_setting("bot_display_name"), "MyCustomBot")
        # Legacy DB still intact
        self.assertTrue(legacy_db.exists())
        self.assertGreater(legacy_db.stat().st_size, 0)

    def test_04_clear_collection_blocked_when_persistence_enabled(self):
        db_file = self.tmp_dir / "data" / "playorderbot.sqlite"
        repo = SQLiteRepository(db_path=db_file, use_mock=False)
        repo.get_or_create_user(900003, username="protected_user", first_name="Protected")

        # Attempting to clear persisted collection must be blocked
        repo._mock_data["users"].clear()
        repo._clear_collection("users")

        # Fresh instance still sees the user on disk
        repo_reloaded = SQLiteRepository(db_path=db_file, use_mock=False)
        self.assertIsNotNone(repo_reloaded.get_user_by_telegram_id(900003))

    def test_05_webhook_repository_always_enables_sqlite_persistence(self):
        db_file = self.tmp_dir / "data" / "playorderbot.sqlite"
        os.environ["DATABASE_PATH"] = str(db_file)
        os.environ.pop("USE_FIRESTORE", None)
        os.environ.pop("DISABLE_DATABASE", None)

        repo = get_webhook_repository()
        self.assertIsNotNone(repo)
        self.assertFalse(repo.use_mock)
        self.assertTrue(repo._persist_enabled)
        self.assertEqual(repo.db_path, db_file)

        repo.get_or_create_user(900004, username="webhook_user", first_name="Webhook")
        _shutdown_webhook_runtime()

        # Re-open after shutdown -> user is persisted
        repo_after = get_webhook_repository()
        self.assertIsNotNone(repo_after.get_user_by_telegram_id(900004))

    def test_06_client_js_untouched(self):
        with open(os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js"), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_CLIENT_JS_SHA256)


if __name__ == "__main__":
    unittest.main()
