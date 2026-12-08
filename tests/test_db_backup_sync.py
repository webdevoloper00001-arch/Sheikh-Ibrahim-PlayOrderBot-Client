"""Unit tests for Hugging Face Spaces SQLite backup & startup restore (app.services.db_backup_sync)."""

import gzip
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from app.services.db_backup_sync import (
    DEFAULT_BACKUP_FILENAME,
    DEFAULT_PERIODIC_SECONDS,
    create_online_sqlite_backup,
    flush_backup_now,
    is_db_dirty,
    is_hf_backup_enabled,
    mark_db_dirty,
    reset_backup_sync_runtime,
    restore_db_from_hf_if_needed,
    upload_backup_to_hf,
    verify_sqlite_integrity,
)


def _create_sample_sqlite_db(path: Path, with_user_row: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS kv_store (collection TEXT, doc_id TEXT, data_json TEXT, updated_at TEXT, PRIMARY KEY (collection, doc_id))"
        )
        if with_user_row:
            conn.execute(
                "INSERT OR REPLACE INTO kv_store VALUES (?, ?, ?, ?)",
                ("users", "12345", '{"telegram_id": 12345, "balance_paisa": 50000}', "2026-12-06 00:00:00"),
            )
        conn.commit()
    finally:
        conn.close()


class TestDbBackupSync(unittest.TestCase):
    def setUp(self):
        reset_backup_sync_runtime()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="test_hf_db_sync_"))
        self._orig_env = {
            k: os.environ.get(k)
            for k in ("HF_TOKEN", "HF_BACKUP_REPO", "HF_BACKUP_FILENAME", "DISABLE_HF_BACKUP_SYNC")
        }

    def tearDown(self):
        reset_backup_sync_runtime()
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_graceful_noop_when_hf_env_unset(self):
        os.environ.pop("HF_TOKEN", None)
        os.environ.pop("HF_BACKUP_REPO", None)
        os.environ.pop("DISABLE_HF_BACKUP_SYNC", None)
        self.assertFalse(is_hf_backup_enabled())

        db_path = self.tmp_dir / "missing.sqlite"
        res_restore = restore_db_from_hf_if_needed(db_path)
        self.assertEqual(res_restore["status"], "DISABLED")
        self.assertFalse(res_restore["restored"])

        mark_db_dirty(db_path=db_path, reason="test_offline", debounce_seconds=0.05)
        res_upload = upload_backup_to_hf(db_path=db_path, reason="test_offline")
        self.assertEqual(res_upload["status"], "DISABLED")
        self.assertFalse(res_upload["uploaded"])

    def test_02_startup_restore_with_integrity_check(self):
        os.environ["HF_TOKEN"] = "hf_test_token"
        os.environ["HF_BACKUP_REPO"] = "user/playorderbot-db-backup"
        os.environ.pop("DISABLE_HF_BACKUP_SYNC", None)

        # Create a valid remote backup file
        remote_src = self.tmp_dir / "remote_valid.sqlite"
        _create_sample_sqlite_db(remote_src, with_user_row=True)

        # Mock HfApi.hf_hub_download to copy remote_src into local_dir
        mock_api = MagicMock()

        def _fake_download(repo_id, filename, repo_type, local_dir):
            dst = Path(local_dir) / filename
            if filename.endswith(".gz"):
                with open(remote_src, "rb") as f_in, gzip.open(dst, "wb") as f_out:
                    shutil.copyfileobj(f_in, f_out)
            else:
                shutil.copy2(remote_src, dst)
            return str(dst)

        mock_api.hf_hub_download.side_effect = _fake_download

        target_db = self.tmp_dir / "data" / "playorderbot.sqlite"
        res = restore_db_from_hf_if_needed(target_db, hf_api=mock_api)
        self.assertTrue(res["restored"])
        self.assertEqual(res["status"], "RESTORED")
        self.assertTrue(verify_sqlite_integrity(target_db))

        # Verify restored data is intact
        conn = sqlite3.connect(str(target_db))
        try:
            cnt = conn.execute("SELECT COUNT(*) FROM kv_store WHERE collection='users'").fetchone()[0]
            self.assertEqual(cnt, 1)
        finally:
            conn.close()

        # Calling again when local DB is already populated must NOT overwrite
        mock_api.hf_hub_download.reset_mock()
        res2 = restore_db_from_hf_if_needed(target_db, hf_api=mock_api)
        self.assertFalse(res2["restored"])
        self.assertEqual(res2["status"], "LOCAL_DB_POPULATED")
        mock_api.hf_hub_download.assert_not_called()

    def test_03_startup_restore_rejects_corrupted_backup(self):
        os.environ["HF_TOKEN"] = "hf_test_token"
        os.environ["HF_BACKUP_REPO"] = "user/playorderbot-db-backup"
        os.environ.pop("DISABLE_HF_BACKUP_SYNC", None)

        corrupt_src = self.tmp_dir / "corrupt.sqlite"
        corrupt_src.write_bytes(b"NOT_A_VALID_SQLITE_FILE_1234567890")

        mock_api = MagicMock()

        def _fake_download(repo_id, filename, repo_type, local_dir):
            dst = Path(local_dir) / filename
            shutil.copy2(corrupt_src, dst)
            return str(dst)

        mock_api.hf_hub_download.side_effect = _fake_download

        target_db = self.tmp_dir / "data" / "playorderbot.sqlite"
        res = restore_db_from_hf_if_needed(target_db, hf_api=mock_api)
        self.assertFalse(res["restored"])
        self.assertEqual(res["status"], "INTEGRITY_CHECK_FAILED")
        self.assertFalse(target_db.exists())

    def test_04_debounced_backup_and_online_sqlite_backup_upload(self):
        os.environ["HF_TOKEN"] = "hf_test_token"
        os.environ["HF_BACKUP_REPO"] = "user/playorderbot-db-backup"
        os.environ.pop("DISABLE_HF_BACKUP_SYNC", None)

        local_db = self.tmp_dir / "data" / "playorderbot.sqlite"
        _create_sample_sqlite_db(local_db, with_user_row=True)

        # Direct online backup check
        bak_out = self.tmp_dir / "bak_test.sqlite"
        self.assertTrue(create_online_sqlite_backup(local_db, bak_out))
        self.assertTrue(verify_sqlite_integrity(bak_out))

        mock_api = MagicMock()
        with patch("app.services.db_backup_sync._get_hf_api", return_value=mock_api):
            # Trigger multiple rapid dirty marks; debounced timer should coalesce into 1 upload
            mark_db_dirty(db_path=local_db, reason="order_verified", debounce_seconds=0.15)
            mark_db_dirty(db_path=local_db, reason="withdrawal_requested", debounce_seconds=0.15)
            mark_db_dirty(db_path=local_db, reason="payout_paid", debounce_seconds=0.15)
            time.sleep(0.45)

        self.assertEqual(mock_api.upload_file.call_count, 1)
        call_kwargs = mock_api.upload_file.call_args.kwargs
        self.assertEqual(call_kwargs["repo_id"], "user/playorderbot-db-backup")
        self.assertEqual(call_kwargs["repo_type"], "dataset")
        self.assertEqual(call_kwargs["path_in_repo"], DEFAULT_BACKUP_FILENAME)
        self.assertEqual(DEFAULT_BACKUP_FILENAME, "playorderbot_backup.sqlite.gz")
        self.assertFalse(is_db_dirty())

        # Subsequent flush when clean should not re-upload
        with patch("app.services.db_backup_sync._get_hf_api", return_value=mock_api):
            res_clean = flush_backup_now(db_path=local_db, reason="shutdown")
        self.assertEqual(res_clean["status"], "SKIPPED_CLEAN")
        self.assertEqual(mock_api.upload_file.call_count, 1)

    def test_05_gzip_upload_and_restore_with_legacy_fallback_and_21600s_policy(self):
        self.assertGreaterEqual(DEFAULT_PERIODIC_SECONDS, 21600.0)
        os.environ["HF_TOKEN"] = "hf_test_token"
        os.environ["HF_BACKUP_REPO"] = "user/playorderbot-db-backup"
        os.environ.pop("DISABLE_HF_BACKUP_SYNC", None)

        local_db = self.tmp_dir / "data" / "playorderbot.sqlite"
        _create_sample_sqlite_db(local_db, with_user_row=True)

        # Clean DB must skip periodic/shutdown uploads
        self.assertFalse(is_db_dirty())
        mock_api = MagicMock()
        res_skip = upload_backup_to_hf(db_path=local_db, reason="periodic_3600s", hf_api=mock_api, force=False)
        self.assertEqual(res_skip["status"], "SKIPPED_CLEAN")
        mock_api.upload_file.assert_not_called()

        # Dirty DB uploads gzip-compressed backup and clears dirty flag
        captured_gz = self.tmp_dir / "captured.sqlite.gz"

        def _capture_upload(path_or_fileobj, path_in_repo, repo_id, repo_type, commit_message):
            shutil.copy2(path_or_fileobj, captured_gz)

        mock_api.upload_file.side_effect = _capture_upload
        mark_db_dirty(db_path=local_db, reason="write:orders", debounce_seconds=60.0)
        self.assertTrue(is_db_dirty())
        res_up = flush_backup_now(db_path=local_db, reason="shutdown") if False else upload_backup_to_hf(
            db_path=local_db, reason="shutdown", hf_api=mock_api, force=False
        )
        self.assertTrue(res_up["uploaded"])
        self.assertEqual(res_up["filename"], "playorderbot_backup.sqlite.gz")
        self.assertFalse(is_db_dirty())
        with gzip.open(captured_gz, "rb") as gf:
            header = gf.read(16)
        self.assertTrue(header.startswith(b"SQLite format 3"))

        # Startup restore prefers .gz
        restore_target = self.tmp_dir / "restored_gz" / "playorderbot.sqlite"
        mock_dl_api = MagicMock()

        def _dl_gz(repo_id, filename, repo_type, local_dir):
            if filename == "playorderbot_backup.sqlite.gz":
                dst = Path(local_dir) / filename
                shutil.copy2(captured_gz, dst)
                return str(dst)
            raise FileNotFoundError(filename)

        mock_dl_api.hf_hub_download.side_effect = _dl_gz
        res_gz = restore_db_from_hf_if_needed(restore_target, hf_api=mock_dl_api)
        self.assertTrue(res_gz["restored"])
        self.assertEqual(res_gz["filename"], "playorderbot_backup.sqlite.gz")
        self.assertTrue(verify_sqlite_integrity(restore_target))

        # Startup restore falls back to legacy uncompressed playorderbot_backup.sqlite if .gz missing
        restore_legacy = self.tmp_dir / "restored_legacy" / "playorderbot.sqlite"
        mock_legacy_api = MagicMock()

        def _dl_legacy(repo_id, filename, repo_type, local_dir):
            if filename == "playorderbot_backup.sqlite.gz":
                raise FileNotFoundError("not found")
            dst = Path(local_dir) / filename
            shutil.copy2(local_db, dst)
            return str(dst)

        mock_legacy_api.hf_hub_download.side_effect = _dl_legacy
        res_leg = restore_db_from_hf_if_needed(restore_legacy, hf_api=mock_legacy_api)
        self.assertTrue(res_leg["restored"])
        self.assertEqual(res_leg["filename"], "playorderbot_backup.sqlite")
        self.assertTrue(verify_sqlite_integrity(restore_legacy))

    def test_06_hf_spaces_space_host_and_port_7860(self):
        from app.webhook import resolve_webhook_url
        saved = {k: os.environ.get(k) for k in ("WEBHOOK_URL", "WEBHOOK_BASE_URL", "SPACE_HOST", "RENDER_EXTERNAL_URL", "RENDER", "RENDER_SERVICE_ID")}
        try:
            for k in saved:
                os.environ.pop(k, None)
            os.environ["SPACE_HOST"] = "hujkgfujg-playorderbot.hf.space"
            self.assertEqual(resolve_webhook_url(), "https://hujkgfujg-playorderbot.hf.space/webhook")

            os.environ["WEBHOOK_BASE_URL"] = "https://custom.hf.space"
            self.assertEqual(resolve_webhook_url(), "https://custom.hf.space/webhook")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_07_api_gzip_compression_and_hf_cors_headers(self):
        from app.webhook import dispatch_admin_api_request, _maybe_gzip_response

        origin = "https://user-admin-panel.hf.space"
        status, cors_headers, body = dispatch_admin_api_request(
            method="OPTIONS",
            path="/api/admin/dashboard",
            headers={"Origin": origin},
            body_bytes=b"",
        )
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")
        self.assertEqual(cors_headers.get("Access-Control-Allow-Origin"), origin)
        self.assertEqual(cors_headers.get("Access-Control-Allow-Credentials"), "true")
        self.assertIn("X-Admin-Token", cors_headers.get("Access-Control-Allow-Headers", ""))
        self.assertIn("X-CSRF-Token", cors_headers.get("Access-Control-Allow-Headers", ""))
        self.assertIn("Content-Disposition", cors_headers.get("Access-Control-Expose-Headers", ""))

        # Large JSON payload should be gzip-compressed when Accept-Encoding includes gzip
        raw_payload = b'{"ok": true, "rows": [' + b','.join([b'{"id": 1, "name": "alpha"}'] * 40) + b']}'
        comp_headers, comp_body = _maybe_gzip_response(
            method="GET",
            path="/api/admin/users",
            request_headers={"Accept-Encoding": "gzip, deflate, br"},
            resp_headers={"Content-Type": "application/json; charset=utf-8", "Vary": "Origin"},
            resp_body=raw_payload,
        )
        self.assertEqual(comp_headers.get("Content-Encoding"), "gzip")
        self.assertIn("Origin", comp_headers.get("Vary", ""))
        self.assertIn("Accept-Encoding", comp_headers.get("Vary", ""))
        self.assertLess(len(comp_body), len(raw_payload))
        self.assertEqual(gzip.decompress(comp_body), raw_payload)

        # Small payload (<= 512 bytes) or missing Accept-Encoding must remain uncompressed
        small_headers, small_body = _maybe_gzip_response(
            method="GET",
            path="/api/admin/health",
            request_headers={"Accept-Encoding": "gzip"},
            resp_headers={"Content-Type": "application/json; charset=utf-8"},
            resp_body=b'{"ok": true}',
        )
        self.assertNotIn("Content-Encoding", small_headers)
        self.assertEqual(small_body, b'{"ok": true}')

    def test_08_hf_space_cross_origin_admin_login_succeeds(self):
        import json
        from unittest.mock import patch
        from app.database.sqlite_repo import SQLiteRepository
        from app.handlers.admin_api import (
            AdminSessionManager,
            NonceRegistry,
            validate_origin_header,
        )
        from app.services.admin_password_service import AdminPasswordManager
        from app.services.settings_service import SettingsService
        from app.webhook import dispatch_admin_api_request

        origin = "https://hujkgfujg-playorderbot-admin.hf.space"
        static_origin = "https://hujkgfujg-playorderbot-admin.static.hf.space"
        self.assertTrue(validate_origin_header({"Origin": origin, "Host": "sheikh-ibrahim-playorderbot-client-dtku.onrender.com"}))
        self.assertTrue(validate_origin_header({"Origin": static_origin, "Host": "sheikh-ibrahim-playorderbot-client-dtku.onrender.com"}))
        self.assertTrue(validate_origin_header({"Origin": "https://huggingface.co", "Host": "sheikh-ibrahim-playorderbot-client-dtku.onrender.com"}))

        status_rec_opt, rec_opt_headers, _ = dispatch_admin_api_request(
            method="OPTIONS",
            path="/api/admin/auth/recovery/request",
            headers={"Origin": static_origin},
            body_bytes=b"",
        )
        self.assertEqual(status_rec_opt, 204)
        self.assertEqual(rec_opt_headers.get("Access-Control-Allow-Origin"), static_origin)
        self.assertEqual(rec_opt_headers.get("Access-Control-Allow-Credentials"), "true")

        status_opt, opt_headers, _ = dispatch_admin_api_request(
            method="OPTIONS",
            path="/api/admin/auth/login",
            headers={"Origin": origin},
            body_bytes=b"",
        )
        self.assertEqual(status_opt, 204)
        self.assertEqual(opt_headers.get("Access-Control-Allow-Origin"), origin)
        self.assertEqual(opt_headers.get("Access-Control-Allow-Credentials"), "true")

        repo = SQLiteRepository(db_path=self.tmp_dir / "hf_login.sqlite", use_mock=False)
        settings_svc = SettingsService(firestore_repo=repo)
        pwd_mgr = AdminPasswordManager(settings_service=settings_svc, firestore_repo=repo)
        pwd_mgr.set_password_hash(pwd_mgr.hash_password("TestPass123!"))

        with patch("app.handlers.admin_api.resolve_admin_id", return_value=(True, 9195266251, "9195266251")), \
             patch("app.handlers.admin_api.is_authorized_admin", return_value=True), \
             patch("app.handlers.admin_api.get_password_manager", return_value=pwd_mgr), \
             patch("app.handlers.admin_api._SESSION_MANAGER", AdminSessionManager(firestore_repo=repo)):
            status, resp_headers, resp_body = dispatch_admin_api_request(
                method="POST",
                path="/api/admin/auth/login",
                headers={
                    "Origin": origin,
                    "Host": "sheikh-ibrahim-playorderbot-client-dtku.onrender.com",
                    "Content-Type": "application/json",
                },
                body_bytes=json.dumps({"username": "9195266251", "password": "TestPass123!"}).encode("utf-8"),
            )

        self.assertEqual(status, 200)
        self.assertEqual(resp_headers.get("Access-Control-Allow-Origin"), origin)
        self.assertEqual(resp_headers.get("Access-Control-Allow-Credentials"), "true")
        data = json.loads(resp_body.decode("utf-8"))
        self.assertTrue(data.get("ok"))
        self.assertTrue(data.get("session_token"))
        self.assertTrue(data.get("csrf_token"))
        user_obj = data.get("user") or {}
        self.assertEqual(int(user_obj.get("telegram_id") or user_obj.get("id") or user_obj.get("user_id") or 0), 9195266251)

    def test_09_user_full_profile_order_status_counts_and_listed_prices(self):
        import json
        from unittest.mock import patch
        from app.database.sqlite_repo import SQLiteRepository
        from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request
        from app.services.settings_service import SettingsService

        repo = SQLiteRepository(db_path=self.tmp_dir / "full_profile_counts.sqlite", use_mock=False)
        settings_svc = SettingsService(firestore_repo=repo)
        repo.get_or_create_user(44556677, username="siddoghosh", first_name="Siddo")

        # 3 approved/verified orders + 1 declined order across GPC & Coupon
        repo.create_order({
            "order_code": "ORD-GPC-1",
            "order_id": "GPA.1000-0000-0000-00001",
            "user_id": 44556677,
            "telegram_id": 44556677,
            "item_type": "GPC",
            "status": "VERIFIED",
            "currency": "USD",
            "list_price": 2.01,
            "product_amount": 2.01,
            "reward_bdt": 180.90,
            "reward_amount_minor": 18090,
        })
        repo.create_order({
            "order_code": "ORD-CPN-1",
            "order_id": "GPA.1000-0000-0000-00002",
            "user_id": 44556677,
            "telegram_id": 44556677,
            "item_type": "COUPON",
            "submission_status": "approved",
            "financial_status": "CREDITED",
            "currency": "HKD",
            "exact_list_price": 131.25,
            "product_amount": 13.125,
            "reward_bdt": 1181.25,
            "reward_amount_minor": 118125,
        })
        repo.create_order({
            "order_code": "ORD-CPN-2",
            "order_id": "GPA.1000-0000-0000-00003",
            "user_id": 44556677,
            "telegram_id": 44556677,
            "item_type": "COUPON",
            "status": "",
            "financial_status": "CREDITED",
            "currency": "USD",
            "list_price": 5.00,
            "product_amount": 5,
            "reward_bdt": 450.0,
            "reward_amount_minor": 45000,
        })
        repo.create_order({
            "order_code": "ORD-REJ-1",
            "order_id": "GPA.1000-0000-0000-00004",
            "user_id": 44556677,
            "telegram_id": 44556677,
            "item_type": "GPC",
            "status": "declined",
            "currency": "USD",
            "list_price": 1.00,
            "product_amount": 1,
            "reward_bdt": 0.0,
            "reward_amount_minor": 0,
        })

        sess_mgr = AdminSessionManager(firestore_repo=repo)
        tok, _sess = sess_mgr.create_session(9195266251, {"telegram_id": 9195266251, "role": "super_admin"})
        _sess.password_verified = True

        with patch("app.handlers.admin_api.is_authorized_admin", return_value=True):
            status, _, body = handle_admin_api_request(
                method="GET",
                path="/api/admin/users/44556677/full-profile",
                headers={"Authorization": f"Bearer {tok}"},
                body_bytes=b"",
                firestore_repo=repo,
                settings_service=settings_svc,
                session_manager=sess_mgr,
                admin_ids={9195266251},
            )

        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        summary = data.get("orders_summary") or (data.get("profile") or {}).get("orders_summary") or {}
        self.assertEqual(summary.get("total_orders"), 4)
        self.assertEqual(summary.get("approved_orders"), 3)
        self.assertEqual(summary.get("rejected_orders"), 1)
        gpc_list = summary.get("gpc_orders") or []
        cpn_list = summary.get("coupon_orders") or []
        self.assertEqual(len(gpc_list), 2)
        self.assertEqual(len(cpn_list), 2)
        hkd_cpn = next(o for o in cpn_list if o.get("order_code") == "ORD-CPN-1")
        self.assertEqual(hkd_cpn.get("currency"), "HKD")
        self.assertEqual(hkd_cpn.get("listed_price"), 131.25)
        self.assertEqual(hkd_cpn.get("usd_amount"), 13.125)
        self.assertEqual(hkd_cpn.get("reward_bdt"), 1181.25)

    def test_10_hkd_order_without_withdrawals_does_not_inflate_available_coupon(self):
        import json
        from unittest.mock import patch
        from app.database.sqlite_repo import SQLiteRepository
        from app.handlers.admin_api import AdminSessionManager, handle_admin_api_request
        from app.services.settings_service import SettingsService

        repo = SQLiteRepository(db_path=self.tmp_dir / "hkd_no_withdraw.sqlite", use_mock=False)
        settings_svc = SettingsService(firestore_repo=repo)
        uid = 77889900
        repo.get_or_create_user(uid, username="no_withdraw_user", first_name="Test")

        # User has ZERO withdrawals, 1 HKD 105.0 Coupon order (= 10.5 units, 945 BDT) + 1 USD 12.02 Coupon order (= 12.02 units, 1081.80 BDT)
        repo.atomic_credit_order(
            order_code="ORD-9CF59C5F",
            user_id=uid,
            amount_minor=94500,
            item_type="Coupon",
            order_updates={
                "currency": "HKD",
                "list_price": 105.0,
                "total_price": 5.25,
                "applied_conversion_ratio": 10.0,
                "unit_amount": 10.5,
                "product_amount": 10.5,
                "reward_bdt": 945.0,
            },
        )
        repo.atomic_credit_order(
            order_code="ORD-USD-1202",
            user_id=uid,
            amount_minor=108180,
            item_type="Coupon",
            order_updates={
                "currency": "USD",
                "list_price": 12.02,
                "total_price": 1.0,
                "applied_conversion_ratio": 1.0,
                "unit_amount": 12.02,
                "product_amount": 12.02,
                "reward_bdt": 1081.80,
            },
        )
        # Verify credit_order_reward did NOT store 105 + 12.02 = 117.02 in balances
        pb = repo.get_user_product_balances(uid)
        self.assertAlmostEqual(float(pb.get("available_coupon", 0)), 22.52, places=2)

        # Even if balances table had legacy stale 117.02, /full-profile must NOT return 117.02!
        repo.update_balances(uid, available_coupon=117.02)
        sess_mgr = AdminSessionManager(firestore_repo=repo)
        tok, _sess = sess_mgr.create_session(9195266251, {"telegram_id": 9195266251, "role": "super_admin"})
        _sess.password_verified = True

        with patch("app.handlers.admin_api.is_authorized_admin", return_value=True):
            status, _, body = handle_admin_api_request(
                method="GET",
                path=f"/api/admin/users/{uid}/full-profile",
                headers={"Authorization": f"Bearer {tok}"},
                body_bytes=b"",
                firestore_repo=repo,
                settings_service=settings_svc,
                session_manager=sess_mgr,
                admin_ids={9195266251},
            )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        prof = data.get("profile") or data
        self.assertAlmostEqual(float(prof.get("available_coupon", 0)), 22.52, places=2)

        # Startup/on-demand reconciliation must heal stale 117.02 in balances table back to 22.52
        from app.services.ledger_service import LedgerService
        ls = LedgerService(firestore_repo=repo)
        ls.reconcile_user_balance(uid)
        healed_pb = repo.get_user_product_balances(uid)
        self.assertAlmostEqual(float(healed_pb.get("available_coupon", 0)), 22.52, places=2)

        # Refunding the HKD 105.0 order must deduct 10.5 units (leaving 12.02), NOT 105.0 units!
        ok_rev, _ = repo.atomic_refund_order("ORD-9CF59C5F", 94500, 9195266251)
        self.assertTrue(ok_rev)
        after_rev_pb = repo.get_user_product_balances(uid)
        self.assertAlmostEqual(float(after_rev_pb.get("available_coupon", 0)), 12.02, places=2)
        self.assertAlmostEqual(float(after_rev_pb.get("refunded_coupon", 0)), 10.5, places=2)

    def test_11_user_name_and_username_change_persists_to_bot_and_admin(self):
        from types import SimpleNamespace
        from app.database.sqlite_repo import SQLiteRepository
        from app.services.user_service import UserService

        db_path = self.tmp_dir / "user_identity_sync.sqlite"
        repo = SQLiteRepository(db_path=db_path, use_mock=False)
        us = UserService(firestore_repo=repo)
        uid = 6566915317

        # 1. Initial registration
        u1 = SimpleNamespace(id=uid, username="old_handle", first_name="Old", last_name="Name", full_name="Old Name")
        prof1 = us.sync_telegram_user(u1)
        self.assertEqual(prof1.get("username"), "old_handle")
        self.assertEqual(prof1.get("first_name"), "Old Name")

        # 2. User changes Telegram name and @username
        u2 = SimpleNamespace(id=uid, username="new_handle", first_name="New", last_name="Display", full_name="New Display")
        prof2 = us.sync_telegram_user(u2)
        self.assertEqual(prof2.get("username"), "new_handle")
        self.assertEqual(prof2.get("first_name"), "New Display")

        # Verify persisted in SQLite across fresh repo read (Admin Panel / restart)
        SQLiteRepository.invalidate_all_caches()
        repo2 = SQLiteRepository(db_path=db_path, use_mock=False)
        stored = repo2.get_user(uid)
        self.assertEqual(stored.get("username"), "new_handle")
        self.assertEqual(stored.get("first_name"), "New Display")
        self.assertEqual(stored.get("display_name") or stored.get("first_name"), "New Display")

        # 3. User removes Telegram username
        us2 = UserService(firestore_repo=repo2)
        u3 = SimpleNamespace(id=uid, username=None, first_name="New", last_name="Display", full_name="New Display")
        prof3 = us2.sync_telegram_user(u3)
        self.assertIsNone(prof3.get("username"))
        SQLiteRepository.invalidate_all_caches()
        repo3 = SQLiteRepository(db_path=db_path, use_mock=False)
        self.assertIsNone((repo3.get_user(uid) or {}).get("username"))


if __name__ == "__main__":
    unittest.main()
