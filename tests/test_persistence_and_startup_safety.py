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
from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
from app.services.backup_service import BackupService, SQLITE_HEADER_MAGIC
from app.webhook import get_webhook_repository, reset_webhook_runtime, _shutdown_webhook_runtime

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "440094522B4F8D9A3031EBC8B6DBF1A8A68EA99B094DA19434F1252922FF1F1D"


class TestPersistenceAndStartupSafety(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = dict(os.environ)
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="playorderbot_persist_test_"))
        reset_webhook_runtime()

    def tearDown(self) -> None:
        reset_webhook_runtime()
        SQLiteRepository.invalidate_all_caches()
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

    def test_06_database_backup_download_restore_roundtrip_and_telegram_dispatch(self):
        db_file = self.tmp_dir / "data" / "playorderbot.sqlite"
        repo = SQLiteRepository(db_path=db_file, use_mock=False)
        self.assertTrue(getattr(repo.db, "_startup_safety_verified", False))

        # Seed user & setting
        repo.get_or_create_user(900010, username="backup_user", first_name="Backup")
        repo.set_setting("binance_usdt_bdt_rate", "133.25")
        repo.checkpoint_wal("TRUNCATE")

        session_mgr = AdminSessionManager(firestore_repo=repo)
        nonce_reg = NonceRegistry()
        admin_id = 889911
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "backup_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 1. GET /api/admin/database/backup -> valid SQLite snapshot
        st_bak, hdrs_bak, bak_bytes = handle_admin_api_request(
            method="GET",
            path="/api/admin/database/backup",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=nonce_reg,
            admin_ids={admin_id},
            firestore_repo=repo,
        )
        self.assertEqual(st_bak, 200)
        self.assertIn(".db", hdrs_bak.get("Content-Disposition", ""))
        self.assertTrue(bak_bytes.startswith(SQLITE_HEADER_MAGIC))

        # 2. Invalid restore payload is rejected cleanly with 400
        st_bad, _, bad_body = handle_admin_api_request(
            method="POST",
            path="/api/admin/database/restore",
            headers=headers,
            body_bytes=b"not a valid sqlite or json backup",
            session_manager=session_mgr,
            nonce_registry=nonce_reg,
            admin_ids={admin_id},
            firestore_repo=repo,
        )
        self.assertEqual(st_bad, 400)

        # 3. Restore valid .db snapshot into a fresh SQLiteRepository
        target_db_file = self.tmp_dir / "data" / "restored.sqlite"
        target_repo = SQLiteRepository(db_path=target_db_file, use_mock=False)
        target_session_mgr = AdminSessionManager(firestore_repo=target_repo)
        target_token, _ = target_session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "backup_admin", "role": "super_admin"},
            password_verified=True,
        )
        st_res, _, res_body = handle_admin_api_request(
            method="POST",
            path="/api/admin/database/restore",
            headers={"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {target_token}"},
            body_bytes=bak_bytes,
            session_manager=target_session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=target_repo,
        )
        self.assertEqual(st_res, 200)
        import json
        res_json = json.loads(res_body.decode("utf-8"))
        self.assertTrue(res_json.get("success"))
        self.assertGreater(res_json.get("restored_rows", 0), 0)
        self.assertIsNotNone(target_repo.get_user_by_telegram_id(900010))
        self.assertEqual(target_repo.get_setting("binance_usdt_bdt_rate"), "133.25")

        # 4. Telegram Admin auto-backup dispatch + throttling
        from unittest.mock import patch
        with patch.object(BackupService, "_post_telegram_document") as mock_post:
            ok1, msg1, det1 = BackupService.send_telegram_admin_backup(
                firestore_repo=repo,
                admin_ids={admin_id},
                bot_token="12345:TEST_TOKEN",
                force=True,
            )
            self.assertTrue(ok1, msg1)
            self.assertEqual(det1.get("sent_to"), [admin_id])
            mock_post.assert_called_once()

            # Second unforced call within 6h must be throttled
            ok2, msg2, _ = BackupService.send_telegram_admin_backup(
                firestore_repo=repo,
                admin_ids={admin_id},
                bot_token="12345:TEST_TOKEN",
                force=False,
                min_interval_seconds=21600.0,
            )
            self.assertFalse(ok2)
            self.assertEqual(msg2, "THROTTLED")

    def test_07_settings_page_has_backup_restore_ui_and_client_js_untouched(self):
        with open(os.path.join(PROJECT_ROOT, "web", "src", "pages", "SettingsPage.jsx"), "r", encoding="utf-8") as fh:
            settings_src = fh.read()
        for snippet in (
            "Database Backup & Restore",
            "Send to Telegram via GitHub",
            "Download from Hugging Face",
            "Restore Backup",
            "/api/admin/database/backup",
            "/api/admin/database/restore",
            "/api/admin/database/telegram-backup",
        ):
            self.assertIn(snippet, settings_src, f"Missing '{snippet}' in SettingsPage.jsx")

        with open(os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js"), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_CLIENT_JS_SHA256)

    def test_08_telegram_pinned_auto_backup_and_startup_auto_restore(self):
        from unittest.mock import patch
        src_db = self.tmp_dir / "data" / "src_pin.sqlite"
        src_repo = SQLiteRepository(db_path=src_db, use_mock=False)
        src_repo.get_or_create_user(900020, username="pinned_user", first_name="Pinned")
        src_repo.set_setting("bot_display_name", "PinnedTestBot")
        src_repo.checkpoint_wal("TRUNCATE")

        snap_bytes, _, _, _ = BackupService.create_backup_snapshot(src_repo, db=src_repo.db)
        os.environ["BACKUP_CHAT_ID"] = "-100999888777"
        os.environ["TELEGRAM_BOT_TOKEN"] = "12345:PIN_TOKEN"

        # 1. flush_pending_auto_backup sends document and pins message in BACKUP_CHAT_ID
        with patch.object(BackupService, "_post_telegram_document", return_value=4242) as mock_send, \
             patch.object(BackupService, "_pin_telegram_message") as mock_pin:
            ok_flush, msg_flush, det_flush = BackupService.flush_pending_auto_backup(src_repo, db=src_repo.db)
            self.assertTrue(ok_flush, msg_flush)
            mock_send.assert_called()
            mock_pin.assert_called_once_with("12345:PIN_TOKEN", -100999888777, 4242)
            self.assertEqual(det_flush.get("pinned_in"), [-100999888777])

        # 2. Zero-touch startup auto-restore on fresh empty DB via getChat -> pinned_message.document -> getFile
        fresh_db = self.tmp_dir / "data" / "fresh_ephemeral.sqlite"
        fresh_repo = SQLiteRepository(db_path=fresh_db, use_mock=False)
        self.assertIsNone(fresh_repo.get_user_by_telegram_id(900020))

        def _fake_get_json(url: str):
            if "getChat" in url:
                return {"ok": True, "result": {"pinned_message": {"document": {"file_id": "DOC_FILE_123"}}}}
            if "getFile" in url:
                return {"ok": True, "result": {"file_path": "documents/backup.db"}}
            return {}

        with patch.object(BackupService, "_telegram_get_json", side_effect=_fake_get_json), \
             patch.object(BackupService, "_telegram_download_bytes", return_value=snap_bytes):
            ok_res, msg_res, det_res = BackupService.auto_restore_from_telegram_if_empty(fresh_repo, db=fresh_repo.db)
            self.assertTrue(ok_res, msg_res)
            self.assertGreater(det_res.get("restored_rows", 0), 0)

        self.assertIsNotNone(fresh_repo.get_user_by_telegram_id(900020))
        self.assertEqual(fresh_repo.get_setting("bot_display_name"), "PinnedTestBot")

        # 3. Non-empty DB must NEVER be overwritten by startup auto-restore
        ok_skip, msg_skip, _ = BackupService.auto_restore_from_telegram_if_empty(fresh_repo, db=fresh_repo.db)
        self.assertFalse(ok_skip)
        self.assertEqual(msg_skip, "LOCAL_DB_NOT_EMPTY")

    def test_09_full_multi_table_restore_and_empty_db_overwrite_protection(self):
        from unittest.mock import patch

        # 1. Empty DB must refuse to overwrite pinned Telegram backup
        empty_db = self.tmp_dir / "data" / "empty_guard.sqlite"
        empty_repo = SQLiteRepository(db_path=empty_db, use_mock=False)
        os.environ["BACKUP_CHAT_ID"] = "-100999888777"
        os.environ["TELEGRAM_BOT_TOKEN"] = "12345:GUARD_TOKEN"
        with patch.object(BackupService, "_post_telegram_document") as mock_send:
            ok_empty, msg_empty, _ = BackupService.send_telegram_admin_backup(
                empty_repo,
                db=empty_repo.db,
                force=True,
            )
            self.assertFalse(ok_empty)
            self.assertIn("REFUSED_EMPTY_DB", msg_empty)
            mock_send.assert_not_called()

        # 2. Multi-table relational + kv_store historical & current rows round-trip
        src_db = self.tmp_dir / "data" / "full_src.sqlite"
        src_repo = SQLiteRepository(db_path=src_db, use_mock=False)
        with src_repo.db.transaction() as conn:
            conn.execute(
                "INSERT INTO users (id, telegram_id, username, first_name) VALUES (1, 910001, 'hist_user', 'Hist');"
            )
            conn.execute(
                "INSERT INTO orders (id, order_code, user_id, application_package, developer_reference, order_id_normalized, product_description, purchase_date, submission_status) "
                "VALUES (1, 'ORD-HIST-1', 1, 'com.example', 'GooglePlay', 'GPA.1111-2222-3333-00001', 'Historical Order', '2026-11-20', 'APPROVED');"
            )
            conn.execute(
                "INSERT INTO orders (id, order_code, user_id, application_package, developer_reference, order_id_normalized, product_description, purchase_date, submission_status) "
                "VALUES (2, 'ORD-CURR-2', 1, 'com.example', 'GooglePlay', 'GPA.1111-2222-3333-00002', 'Current Order', '2026-12-02', 'APPROVED');"
            )
            conn.execute(
                "INSERT INTO ledger_entries (id, entry_code, user_id, entry_type, amount_minor, currency, created_by) "
                "VALUES (1, 'LED-HIST-1', 1, 'ORDER_REWARD', 7000, 'BDT', 'SYSTEM');"
            )
        src_repo.set_setting("binance_usdt_bdt_rate", "134.5")
        src_repo.checkpoint_wal("TRUNCATE")

        snap_bytes, _, _, _ = BackupService.create_backup_snapshot(src_repo, db=src_repo.db)

        dst_db = self.tmp_dir / "data" / "full_dst.sqlite"
        dst_repo = SQLiteRepository(db_path=dst_db, use_mock=False)
        ok_rest, msg_rest, det_rest = BackupService.restore_backup_snapshot(
            snap_bytes,
            dst_repo,
            db=dst_repo.db,
            actor_id="test_full_restore",
        )
        self.assertTrue(ok_rest, msg_rest)
        for tbl in ("users", "orders", "ledger_entries", "settings"):
            self.assertIn(tbl, det_rest.get("restored_tables", []))

        with dst_repo.db.get_connection() as conn:
            u_cnt = conn.execute("SELECT COUNT(*) FROM users WHERE telegram_id = 910001;").fetchone()[0]
            o_cnt = conn.execute("SELECT COUNT(*) FROM orders WHERE order_code IN ('ORD-HIST-1', 'ORD-CURR-2');").fetchone()[0]
            l_cnt = conn.execute("SELECT COUNT(*) FROM ledger_entries WHERE entry_code = 'LED-HIST-1';").fetchone()[0]
            self.assertEqual(u_cnt, 1)
            self.assertEqual(o_cnt, 2)
            self.assertEqual(l_cnt, 1)
        self.assertEqual(dst_repo.get_setting("binance_usdt_bdt_rate"), "134.5")

    def test_10_admin_dashboard_and_repo_queries_succeed_in_persistent_sqlite_mode(self):
        """
        Regression test for:
        `Failed to query repository collections: 'NoneType' object has no attribute 'Query'`
        when SQLiteRepository runs with use_mock=False.
        """
        from app.services.admin_dashboard_service import AdminDashboardService

        db_file = self.tmp_dir / "data" / "dashboard_query.sqlite"
        repo = SQLiteRepository(db_path=db_file, use_mock=False)
        repo.get_or_create_user(920001, username="dash_user", first_name="Dash")
        repo.create_order({
            "order_code": "ORD-DASH-1",
            "user_id": 920001,
            "order_id_normalized": "GPA.2222-3333-4444-55555",
            "submission_status": "APPROVED",
            "reward_amount_minor": 7000,
        })

        # Direct repository collection queries (previously hit firestore.Query on None)
        self.assertEqual(len(repo.get_all_orders()), 1)
        self.assertEqual(len(repo.get_all_users()), 1)
        self.assertIsInstance(repo.get_all_withdrawals(), list)
        claimed, _, _ = repo.claim_webhook_update(987654321)
        self.assertTrue(claimed)

        # AdminDashboardService.get_overview must succeed cleanly
        dash = AdminDashboardService(firestore_repo=repo)
        overview = dash.get_overview(period="all", bypass_cache=True)
        self.assertTrue(overview.get("success"), overview)

        # GET /api/admin/overview endpoint must return 200 OK
        session_mgr = AdminSessionManager(firestore_repo=repo)
        admin_id = 889922
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "dash_admin", "role": "super_admin"},
            password_verified=True,
        )
        st, _, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/overview?period=all",
            headers={"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"},
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=repo,
        )
        self.assertEqual(st, 200)
        import json
        parsed = json.loads(body.decode("utf-8"))
        self.assertTrue(parsed.get("success"), parsed)

    def test_11_seamless_restart_simulation_with_admin_fallback_and_live_cache_hydration(self):
        """
        Full Render sleep/restart simulation:
        1. Instance 1 creates user, balance, approved order, withdrawal, and settings -> snapshot.
        2. Instance 2 boots on empty DB with ADMIN_IDS={111, 222} (111 has no pin, 222 has pinned backup).
        3. auto_restore_from_telegram_if_empty falls back to 222, restores all tables,
           and hydrates live in-memory caches immediately.
        """
        from unittest.mock import patch

        db1 = self.tmp_dir / "data" / "instance1.sqlite"
        repo1 = SQLiteRepository(db_path=db1, use_mock=False)
        repo1.get_or_create_user(930001, username="restart_user", first_name="Restart")
        repo1._mock_data["balances"]["930001"] = {"available_paisa": 42000, "pending_paisa": 5000}
        repo1.create_order({
            "order_code": "ORD-RESTART-1",
            "user_id": 930001,
            "order_id_normalized": "GPA.3333-4444-5555-66666",
            "submission_status": "APPROVED",
            "reward_amount_minor": 42000,
        })
        repo1._mock_data["withdrawals"]["PAY-RESTART-1"] = {
            "payout_code": "PAY-RESTART-1",
            "user_id": 930001,
            "payment_method": "bKash",
            "amount_minor": 5000,
            "status": "REQUESTED",
        }
        repo1.set_setting("binance_usdt_bdt_rate", "135.75")
        repo1.set_setting("bot_display_name", "SeamlessRestartBot")
        repo1.checkpoint_wal("TRUNCATE")

        snap_bytes, _, _, _ = BackupService.create_backup_snapshot(repo1, db=repo1.db)

        # Simulate ephemeral disk wipe on Instance 2
        SQLiteRepository.invalidate_all_caches()
        os.environ.pop("BACKUP_CHAT_ID", None)
        os.environ["TELEGRAM_BOT_TOKEN"] = "12345:RESTART_TOKEN"
        db2 = self.tmp_dir / "data" / "instance2_fresh.sqlite"
        repo2 = SQLiteRepository(db_path=db2, use_mock=False)

        def _fake_get_json(url: str):
            if "getChat" in url:
                if "chat_id=111" in url:
                    return {"ok": True, "result": {}}  # Primary admin has no pinned backup
                if "chat_id=222" in url:
                    return {"ok": True, "result": {"pinned_message": {"document": {"file_id": "FALLBACK_PIN_99"}}}}
            if "getFile" in url and "FALLBACK_PIN_99" in url:
                return {"ok": True, "result": {"file_path": "documents/full_restart.db"}}
            return {}

        with patch.object(BackupService, "_telegram_get_json", side_effect=_fake_get_json), \
             patch.object(BackupService, "_telegram_download_bytes", return_value=snap_bytes):
            ok_r, msg_r, det_r = BackupService.auto_restore_from_telegram_if_empty(
                repo2,
                db=repo2.db,
                admin_ids={111, 222},
            )
            self.assertTrue(ok_r, msg_r)
            self.assertIn("restored_counts", det_r)

        # Live caches must immediately reflect all restored data
        self.assertEqual(repo2.get_user_balance(930001).get("available_paisa"), 42000)
        self.assertEqual(len(repo2.get_all_orders()), 1)
        self.assertEqual(repo2.get_all_orders()[0].get("order_code"), "ORD-RESTART-1")
        self.assertEqual(len(repo2.get_all_withdrawals()), 1)
        self.assertEqual(repo2.get_all_withdrawals()[0].get("payout_code"), "PAY-RESTART-1")
        self.assertEqual(repo2.get_setting("binance_usdt_bdt_rate"), "135.75")
        self.assertEqual(repo2.get_setting("bot_display_name"), "SeamlessRestartBot")

    def test_12_startup_restore_skips_empty_pinned_and_restores_recent_and_blocks_shrinking_backup(self):
        """
        (a) Fresh empty DB skips an empty pinned backup and restores from recent non-empty Telegram backup document.
        (b) Empty or shrunk DB is blocked from overwriting a valid backup via automatic backup.
        """
        from unittest.mock import patch
        from app.services import backup_service as bmod

        # Build a valid non-empty backup snapshot
        src_db = self.tmp_dir / "data" / "src_valid.sqlite"
        src_repo = SQLiteRepository(db_path=src_db, use_mock=False)
        src_repo.get_or_create_user(940001, username="valid_u1", first_name="Valid1")
        src_repo.get_or_create_user(940002, username="valid_u2", first_name="Valid2")
        src_repo.atomic_credit_order(
            user_id=940001,
            order_code="ORD-VALID-1",
            amount_minor=8000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.9400-0001-0001-00001", "submission_status": "APPROVED"},
        )
        src_repo.checkpoint_wal("TRUNCATE")
        valid_snap_bytes, _, _, _ = BackupService.create_backup_snapshot(src_repo, db=src_repo.db)

        # Build an empty snapshot (0 users, 0 orders)
        empty_db = self.tmp_dir / "data" / "src_empty.sqlite"
        empty_repo = SQLiteRepository(db_path=empty_db, use_mock=False)
        empty_snap_bytes, _, _, _ = BackupService.create_backup_snapshot(empty_repo, db=empty_repo.db)

        os.environ["BACKUP_CHAT_ID"] = "-100123456789"
        os.environ["TELEGRAM_BOT_TOKEN"] = "12345:GUARD_TOKEN"
        bmod._LAST_KNOWN_VALID_COUNTS["users"] = 0
        bmod._LAST_KNOWN_VALID_COUNTS["orders"] = 0

        fresh_db = self.tmp_dir / "data" / "fresh_restore_target.sqlite"
        fresh_repo = SQLiteRepository(db_path=fresh_db, use_mock=False)

        def _fake_get_json(url: str):
            if "getChat" in url:
                return {"ok": True, "result": {"pinned_message": {"document": {"file_id": "EMPTY_PIN_FILE", "file_name": "empty.db"}}}}
            if "getUpdates" in url:
                return {
                    "ok": True,
                    "result": [
                        {
                            "update_id": 100,
                            "message": {
                                "message_id": 555,
                                "chat": {"id": -100123456789},
                                "document": {"file_id": "RECENT_VALID_FILE", "file_name": "playorderbot_backup.db"},
                            },
                        }
                    ],
                }
            if "getFile" in url and "EMPTY_PIN_FILE" in url:
                return {"ok": True, "result": {"file_path": "documents/empty.db"}}
            if "getFile" in url and "RECENT_VALID_FILE" in url:
                return {"ok": True, "result": {"file_path": "documents/valid.db"}}
            return {}

        def _fake_download(url: str):
            if "empty.db" in url:
                return empty_snap_bytes
            return valid_snap_bytes

        with patch.object(BackupService, "_telegram_get_json", side_effect=_fake_get_json), \
             patch.object(BackupService, "_telegram_download_bytes", side_effect=_fake_download):
            ok_r, msg_r, det_r = BackupService.auto_restore_from_telegram_if_empty(fresh_repo, db=fresh_repo.db)
            self.assertTrue(ok_r, msg_r)
            self.assertIsNotNone(fresh_repo.get_user_by_telegram_id(940001))
            self.assertEqual(len(fresh_repo.get_all_orders()), 1)

        # (b) Empty or shrunk DB must be blocked from overwriting valid backup
        bmod._LAST_AUTO_BACKUP_TS = 0.0
        shrunk_db = self.tmp_dir / "data" / "shrunk.sqlite"
        shrunk_repo = SQLiteRepository(db_path=shrunk_db, use_mock=False)
        shrunk_repo.get_or_create_user(999999, username="only_one_admin", first_name="One")
        with patch.object(BackupService, "_post_telegram_document") as mock_post:
            ok_b1, msg_b1, _ = BackupService.send_telegram_admin_backup(empty_repo, db=empty_repo.db, force=False)
            self.assertFalse(ok_b1)
            self.assertIn("REFUSED_EMPTY_DB", msg_b1)

            ok_b2, msg_b2, _ = BackupService.send_telegram_admin_backup(shrunk_repo, db=shrunk_repo.db, force=False)
            self.assertFalse(ok_b2)
            self.assertIn("REFUSED_SHRINKING_DB", msg_b2)
            mock_post.assert_not_called()

    def test_13_near_empty_db_refused_auto_backup_and_restores_over_seeded_admin_on_startup(self):
        """
        (a) Near-empty DB (<= 1 user, 0 orders) is refused for automatic backup even with zero prior counts.
        (b) Valid non-empty DB uploads and pins in BACKUP_CHAT_ID.
        (c) Fresh container with 1 seeded user and 0 orders still auto-restores from BACKUP_CHAT_ID pinned backup.
        """
        from unittest.mock import patch
        from app.services import backup_service as bmod

        bmod._LAST_AUTO_BACKUP_TS = 0.0
        bmod._LAST_KNOWN_VALID_COUNTS["users"] = 0
        bmod._LAST_KNOWN_VALID_COUNTS["orders"] = 0
        bmod._RESTORED_REPO_KEYS.clear()

        os.environ["BACKUP_CHAT_ID"] = "-100777666555"
        os.environ["TELEGRAM_BOT_TOKEN"] = "12345:PIN_GUARD"

        # (a) 1 seeded user, 0 orders -> automatic backup refused
        near_empty_db = self.tmp_dir / "data" / "near_empty.sqlite"
        near_empty_repo = SQLiteRepository(db_path=near_empty_db, use_mock=False)
        near_empty_repo.get_or_create_user(100001, username="seeded_admin", first_name="Admin")

        with patch.object(BackupService, "_post_telegram_document") as mock_post:
            ok_ne, msg_ne, _ = BackupService.send_telegram_admin_backup(near_empty_repo, db=near_empty_repo.db, force=False)
            self.assertFalse(ok_ne)
            self.assertIn("REFUSED_NEAR_EMPTY_DB", msg_ne)
            mock_post.assert_not_called()

        # (b) Valid DB (2 users, 1 order) -> uploads and pins in BACKUP_CHAT_ID
        valid_db = self.tmp_dir / "data" / "valid_pin_src.sqlite"
        valid_repo = SQLiteRepository(db_path=valid_db, use_mock=False)
        valid_repo.get_or_create_user(200001, username="u1", first_name="U1")
        valid_repo.get_or_create_user(200002, username="u2", first_name="U2")
        valid_repo.atomic_credit_order(
            user_id=200001,
            order_code="ORD-PIN-1",
            amount_minor=8000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.2000-0001-0001-00001", "submission_status": "APPROVED"},
        )
        valid_repo.checkpoint_wal("TRUNCATE")
        valid_bytes, _, _, _ = BackupService.create_backup_snapshot(valid_repo, db=valid_repo.db)

        with patch.object(BackupService, "_post_telegram_document", return_value=7788) as mock_post, \
             patch.object(BackupService, "_pin_telegram_message") as mock_pin:
            ok_up, msg_up, det_up = BackupService.send_telegram_admin_backup(valid_repo, db=valid_repo.db, force=False)
            self.assertTrue(ok_up, msg_up)
            mock_post.assert_called_once()
            mock_pin.assert_called_once_with("12345:PIN_GUARD", -100777666555, 7788)
            self.assertEqual(det_up.get("pinned_in"), [-100777666555])

        # (c) Fresh container with 1 seeded user & 0 orders auto-restores from pinned backup
        def _fake_get_json(url: str):
            if "getChat" in url:
                return {"ok": True, "result": {"pinned_message": {"document": {"file_id": "PINNED_VALID_7788", "file_name": "backup.db"}}}}
            if "getFile" in url:
                return {"ok": True, "result": {"file_path": "documents/backup.db"}}
            return {}

        with patch.object(BackupService, "_telegram_get_json", side_effect=_fake_get_json), \
             patch.object(BackupService, "_telegram_download_bytes", return_value=valid_bytes):
            ok_r, msg_r, _ = BackupService.auto_restore_from_telegram_if_empty(near_empty_repo, db=near_empty_repo.db)
            self.assertTrue(ok_r, msg_r)
            self.assertIsNotNone(near_empty_repo.get_user_by_telegram_id(200001))
            self.assertIsNotNone(near_empty_repo.get_user_by_telegram_id(200002))
            self.assertEqual(len(near_empty_repo.get_all_orders()), 1)

    def test_14_high_concurrency_sqlite_reads_and_writes_zero_lock_errors(self):
        """Simultaneous multi-user reads & writes complete cleanly with WAL PRAGMAs and zero database-is-locked errors."""
        from concurrent.futures import ThreadPoolExecutor, as_completed
        import time

        conc_db = self.tmp_dir / "data" / "concurrency_stress.sqlite"
        repo = SQLiteRepository(db_path=conc_db, use_mock=False)

        with repo.db.get_connection() as conn:
            jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            bt = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
            self.assertEqual(str(jm).lower(), "wal")
            self.assertGreaterEqual(int(bt), 15000)

        errors = []

        def _worker(idx: int):
            uid = 800000 + idx
            repo.get_or_create_user(uid, username=f"conc_{idx}", first_name=f"User{idx}")
            ok = repo.atomic_credit_order(
                user_id=uid,
                order_code=f"ORD-CONC-{idx}",
                amount_minor=8000,
                item_type="GPC",
                order_updates={
                    "order_id_normalized": f"GPA.8000-0000-0000-{idx:05d}",
                    "submission_status": "APPROVED",
                    "financial_status": "CREDITED",
                },
            )
            if not ok:
                raise AssertionError(f"Credit failed for {idx}")
            bal = repo.get_user_balance(uid)
            if int(bal.get("available_paisa") or 0) != 8000:
                raise AssertionError(f"Unexpected balance for {idx}: {bal}")
            return uid

        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=16) as pool:
            futs = [pool.submit(_worker, i) for i in range(24)]
            for fut in as_completed(futs):
                try:
                    fut.result()
                except Exception as exc:
                    errors.append(str(exc))
        elapsed = time.perf_counter() - t0

        self.assertEqual(errors, [], f"Concurrency errors observed: {errors}")
        self.assertLess(elapsed, 15.0)
        self.assertEqual(len(repo.get_all_orders()), 24)


if __name__ == "__main__":
    unittest.main()
