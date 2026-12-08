"""
Database Backup, Restore, and Telegram Admin Auto-Backup Service.

Honors the Permanent Zero Data Deletion Policy:
- Creates atomic, consistent SQLite backups using sqlite3.Connection.backup()
  without locking or corrupting active writes (or JSON snapshots for mock/in-memory stores).
- Validates uploaded backup files (SQLite PRAGMA integrity_check or JSON schema)
  before creating a pre-restore safety snapshot and restoring atomically without dropping schema.
- Dispatches throttled automatic backup documents to configured Telegram ADMIN_IDS.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import default as email_default_policy
import gzip
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple
import urllib.request

from config import get_bot_display_name

logger = logging.getLogger("PlayOrderBot.Services.Backup")

MAX_BACKUP_RESTORE_BYTES = 200 * 1024 * 1024  # 200 MiB
SQLITE_HEADER_MAGIC = b"SQLite format 3\x00"

_AUTO_BACKUP_LOCK = threading.Lock()
_LAST_AUTO_BACKUP_TS: float = 0.0
_DEBOUNCE_TIMER: Optional[threading.Timer] = None
_DEBOUNCE_LOCK = threading.Lock()
_LAST_KNOWN_VALID_COUNTS: Dict[str, int] = {"users": 0, "orders": 0}
_RESTORED_REPO_KEYS: Set[str] = set()

CRITICAL_BACKUP_COLLECTIONS: Set[str] = {
    "users",
    "balances",
    "orders",
    "withdrawals",
    "ledger_transactions",
    "settings",
    "system_payment_methods",
    "video_tutorials",
    "admin_accounts",
}


def resolve_backup_chat_id(admin_ids: Optional[Set[int]] = None) -> Tuple[Optional[int], List[int]]:
    """
    Resolves the authoritative Telegram backup chat ID (BACKUP_CHAT_ID or primary ADMIN_IDS[0]),
    along with the ordered list of all configured admin IDs.
    """
    ordered_admins: List[int] = []
    if admin_ids:
        ordered_admins = sorted(int(a) for a in admin_ids if str(a).strip().lstrip("-").isdigit())
    if not ordered_admins:
        raw_ids = os.getenv("TELEGRAM_ADMIN_IDS") or os.getenv("ADMIN_IDS") or ""
        for part in raw_ids.split(","):
            p = part.strip()
            if p.lstrip("-").isdigit():
                ordered_admins.append(int(p))

    raw_backup_chat = os.getenv("BACKUP_CHAT_ID", "").strip()
    if raw_backup_chat and raw_backup_chat.lstrip("-").isdigit():
        return int(raw_backup_chat), ordered_admins

    if ordered_admins:
        return ordered_admins[0], ordered_admins
    return None, ordered_admins


def parse_multipart_backup_upload(
    headers: Dict[str, Any],
    body_bytes: bytes,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """
    Parses a multipart/form-data HTTP request body for a backup file upload,
    or accepts raw SQLite / JSON payloads directly.
    """
    if not body_bytes:
        return False, "Backup file payload is empty.", None
    if len(body_bytes) > MAX_BACKUP_RESTORE_BYTES:
        return False, "Backup file exceeds the 50 MB maximum upload limit.", None

    if body_bytes.startswith(SQLITE_HEADER_MAGIC):
        return True, "", {"filename": "backup.db", "file_bytes": body_bytes, "content_type": "application/octet-stream"}

    content_type = ""
    for k, v in (headers or {}).items():
        if str(k).lower() == "content-type":
            content_type = str(v)
            break

    if "multipart/form-data" not in content_type.lower():
        # Try raw JSON
        try:
            parsed = json.loads(body_bytes.decode("utf-8"))
            if isinstance(parsed, dict) and "collections" in parsed:
                return True, "", {"filename": "backup.json", "file_bytes": body_bytes, "content_type": "application/json"}
        except Exception:
            pass
        return False, "Expected multipart/form-data upload or valid SQLite/JSON backup file.", None

    raw_msg = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body_bytes
    try:
        msg = BytesParser(policy=email_default_policy).parsebytes(raw_msg)
    except Exception as exc:
        return False, f"Failed to parse multipart backup payload: {exc}", None

    if not msg.is_multipart():
        return False, "Malformed multipart backup payload.", None

    for part in msg.iter_parts():
        disp = part.get("Content-Disposition", "")
        if "form-data" not in disp.lower():
            continue
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename or name in ("file", "backup", "database"):
            if not payload:
                return False, "Uploaded backup file is empty.", None
            return True, "", {
                "filename": filename or "backup.db",
                "file_bytes": payload,
                "content_type": part.get_content_type() or "application/octet-stream",
            }

    return False, "No backup file field found in multipart upload.", None


class BackupService:
    """Handles atomic database backup, validated restore, and Telegram Admin auto-backup."""

    @staticmethod
    def _build_json_snapshot(firestore_repo: Any) -> bytes:
        collections: Dict[str, Dict[str, Any]] = {}
        mock_data = getattr(firestore_repo, "_mock_data", None) or {}
        for col_name, col_docs in mock_data.items():
            if isinstance(col_docs, dict):
                collections[col_name] = {str(k): dict(v) if isinstance(v, dict) else v for k, v in col_docs.items()}
        bundle = {
            "format": "playorderbot_backup_v1",
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "collections": collections,
        }
        return json.dumps(bundle, default=str, indent=2).encode("utf-8")

    @classmethod
    def create_backup_snapshot(
        cls,
        firestore_repo: Any,
        db: Optional[Any] = None,
        fmt: str = "auto",
    ) -> Tuple[bytes, str, str, Dict[str, Any]]:
        """
        Creates an atomic, consistent backup snapshot.
        Returns: (payload_bytes, filename, content_type, metadata)
        """
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target_fmt = (fmt or "auto").strip().lower()

        db_path: Optional[Path] = None
        if firestore_repo is not None and getattr(firestore_repo, "_persist_enabled", False):
            raw_p = getattr(firestore_repo, "db_path", None)
            if raw_p:
                cand = Path(raw_p)
                if cand.exists() and cand.stat().st_size > 0:
                    db_path = cand
        if db_path is None and db is not None:
            raw_p = getattr(db, "db_path", None)
            if raw_p:
                cand = Path(raw_p)
                if cand.exists() and cand.stat().st_size > 0:
                    db_path = cand

        if db_path is not None and target_fmt != "json":
            fd, tmp_name = tempfile.mkstemp(prefix="pob_bak_", suffix=".db")
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                src_conn = sqlite3.connect(db_path, timeout=10.0)
                dst_conn = sqlite3.connect(tmp_path, timeout=10.0)
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()
                data_bytes = tmp_path.read_bytes()
                return (
                    data_bytes,
                    f"playorderbot-backup-{ts}.db",
                    "application/octet-stream",
                    {"format": "sqlite", "size_bytes": len(data_bytes), "source": str(db_path)},
                )
            finally:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

        json_bytes = cls._build_json_snapshot(firestore_repo)
        return (
            json_bytes,
            f"playorderbot-backup-{ts}.json",
            "application/json; charset=utf-8",
            {"format": "json", "size_bytes": len(json_bytes)},
        )

    @classmethod
    def _save_pre_restore_safety_snapshot(
        cls,
        firestore_repo: Any,
        db: Optional[Any] = None,
    ) -> Optional[str]:
        """Saves a pre-restore safety snapshot on disk if a writable data directory exists."""
        try:
            snap_bytes, fname, _, _ = cls.create_backup_snapshot(firestore_repo, db=db)
            base_dir = None
            for obj in (firestore_repo, db):
                p = getattr(obj, "db_path", None) if obj is not None else None
                if p:
                    base_dir = Path(p).parent / "backups"
                    break
            if base_dir is None:
                return None
            base_dir.mkdir(parents=True, exist_ok=True)
            out_path = base_dir / f"pre-restore-{fname}"
            out_path.write_bytes(snap_bytes)
            return str(out_path)
        except Exception as exc:
            logger.warning("Pre-restore safety snapshot note: %s", exc)
            return None

    @classmethod
    def restore_backup_snapshot(
        cls,
        raw_bytes: bytes,
        firestore_repo: Any,
        db: Optional[Any] = None,
        actor_id: str = "admin",
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Validates an uploaded SQLite (.db) or JSON backup snapshot, takes a pre-restore
        safety snapshot, and restores all records atomically without dropping schema.
        """
        if not raw_bytes:
            return False, "Uploaded backup file is empty.", {}
        if len(raw_bytes) > MAX_BACKUP_RESTORE_BYTES:
            return False, "Backup file exceeds 200 MB limit.", {}

        if raw_bytes[:2] == b"\x1f\x8b":
            try:
                raw_bytes = gzip.decompress(raw_bytes)
            except Exception as exc:
                return False, f"Invalid gzip-compressed backup file: {exc}", {}

        # Case 1: SQLite binary backup
        if raw_bytes.startswith(SQLITE_HEADER_MAGIC):
            fd, tmp_name = tempfile.mkstemp(prefix="pob_restore_", suffix=".db")
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                tmp_path.write_bytes(raw_bytes)
                src_conn = sqlite3.connect(tmp_path, timeout=10.0)
                src_conn.row_factory = sqlite3.Row
                try:
                    chk = src_conn.execute("PRAGMA integrity_check;").fetchone()
                    if not chk or str(chk[0]).lower() != "ok":
                        return False, "Backup SQLite integrity_check failed.", {}
                    tables = {
                        str(r[0])
                        for r in src_conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table';"
                        ).fetchall()
                    }
                    if not (tables & {"kv_store", "users", "orders", "settings"}):
                        return False, "Uploaded SQLite file does not contain PlayOrderBot tables.", {}

                    pre_snap = cls._save_pre_restore_safety_snapshot(firestore_repo, db=db)
                    target_db = getattr(firestore_repo, "db", None) or db
                    if target_db is None:
                        return False, "No active SQLite database instance available for SQLite restore.", {}

                    restored_rows = 0
                    restored_tables: List[str] = []
                    restored_counts_by_table: Dict[str, int] = {}
                    if firestore_repo is not None:
                        firestore_repo._suppress_auto_backup = True
                    with target_db.transaction() as dst_conn:
                        dst_tables = {
                            str(r[0])
                            for r in dst_conn.execute(
                                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                            ).fetchall()
                        }
                        common_tables = sorted(t for t in tables if t in dst_tables and not t.startswith("sqlite_"))
                        priority_order = [
                            "kv_store",
                            "settings",
                            "users",
                            "orders",
                            "ledger_entries",
                            "payout_requests",
                            "system_payment_methods",
                            "audit_logs",
                            "support_tickets",
                            "disputes",
                            "announcements",
                            "broadcast_campaigns",
                            "admin_notes",
                            "admin_sessions",
                            "admin_recovery_codes",
                            "bot_state",
                        ]
                        ordered_tables = [t for t in priority_order if t in common_tables] + [
                            t for t in common_tables if t not in priority_order
                        ]

                        dst_conn.execute("PRAGMA foreign_keys = OFF;")
                        try:
                            for tbl in ordered_tables:
                                src_cols = [
                                    str(r[1]) for r in src_conn.execute(f'PRAGMA table_info("{tbl}");').fetchall()
                                ]
                                dst_cols = {
                                    str(r[1]) for r in dst_conn.execute(f'PRAGMA table_info("{tbl}");').fetchall()
                                }
                                shared_cols = [c for c in src_cols if c in dst_cols]
                                if not shared_cols:
                                    continue
                                col_sql = ", ".join(f'"{c}"' for c in shared_cols)
                                placeholders = ", ".join("?" for _ in shared_cols)
                                cur = src_conn.execute(f'SELECT {col_sql} FROM "{tbl}";')
                                insert_sql = f'INSERT OR REPLACE INTO "{tbl}" ({col_sql}) VALUES ({placeholders});'
                                while True:
                                    batch = cur.fetchmany(500)
                                    if not batch:
                                        break
                                    dst_conn.executemany(
                                        insert_sql,
                                        [tuple(r[c] for c in shared_cols) for r in batch],
                                    )
                                    restored_rows += len(batch)
                                    restored_counts_by_table[tbl] = restored_counts_by_table.get(tbl, 0) + len(batch)
                                if restored_counts_by_table.get(tbl, 0) > 0:
                                    restored_tables.append(tbl)
                        finally:
                            dst_conn.execute("PRAGMA foreign_keys = ON;")
                finally:
                    src_conn.close()

                cls._hydrate_live_caches(firestore_repo)

                try:
                    with target_db.get_connection() as wconn:
                        wconn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                except Exception:
                    pass

                try:
                    from app.services.ledger_service import LedgerService
                    LedgerService.invalidate_balance_cache(None)
                except Exception as led_exc:
                    logger.warning("Post-restore ledger cache clear note: %s", led_exc)

                try:
                    from app.services.db_backup_sync import mark_db_dirty, flush_backup_now
                    db_file = getattr(target_db, "db_path", None)
                    mark_db_dirty(db_path=db_file, reason="restore", debounce_seconds=5.0)
                    threading.Thread(
                        target=flush_backup_now,
                        kwargs={"db_path": db_file, "reason": "restore"},
                        name="post-restore-hf-sync",
                        daemon=True,
                    ).start()
                except Exception as sync_exc:
                    logger.warning("Post-restore HF backup sync note: %s", sync_exc)

                logger.info(
                    "SQLite backup restored by %s (rows=%d, table_counts=%s, pre_snap=%s)",
                    actor_id,
                    restored_rows,
                    restored_counts_by_table,
                    pre_snap,
                )
                return True, "Database backup restored successfully.", {
                    "format": "sqlite",
                    "restored_rows": restored_rows,
                    "restored_tables": restored_tables,
                    "restored_counts": restored_counts_by_table,
                    "pre_restore_snapshot": pre_snap,
                }
            except sqlite3.Error as exc:
                return False, f"Invalid or corrupted SQLite backup file: {exc}", {}
            finally:
                if firestore_repo is not None:
                    firestore_repo._suppress_auto_backup = False
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

        # Case 2: JSON backup bundle
        try:
            bundle = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            return False, "Unsupported backup file format. Upload a valid .db or .json backup.", {}

        if not isinstance(bundle, dict) or not isinstance(bundle.get("collections"), dict):
            return False, "Invalid JSON backup structure: missing 'collections' object.", {}

        pre_snap = cls._save_pre_restore_safety_snapshot(firestore_repo, db=db)
        restored_rows = 0
        restored_cols: List[str] = []
        mock_data = getattr(firestore_repo, "_mock_data", None)
        if mock_data is None:
            return False, "Target repository does not support collection restore.", {}

        for col_name, docs in bundle["collections"].items():
            if not isinstance(docs, dict):
                continue
            target_col = mock_data.get(col_name)
            if target_col is None:
                from app.database.sqlite_repo import AutoPersistCollection
                mock_data[col_name] = AutoPersistCollection(firestore_repo, col_name)
                target_col = mock_data[col_name]
            for doc_id, doc_val in docs.items():
                if isinstance(doc_val, dict):
                    target_col[str(doc_id)] = dict(doc_val)
                    restored_rows += 1
            restored_cols.append(col_name)

        if hasattr(firestore_repo, "invalidate_all_caches"):
            firestore_repo.invalidate_all_caches()
        if hasattr(firestore_repo, "checkpoint_wal"):
            firestore_repo.checkpoint_wal("PASSIVE")

        logger.info(
            "JSON backup restored by %s (rows=%d, collections=%s, pre_snap=%s)",
            actor_id,
            restored_rows,
            restored_cols,
            pre_snap,
        )
        return True, "Database backup restored successfully.", {
            "format": "json",
            "restored_rows": restored_rows,
            "restored_collections": restored_cols,
            "pre_restore_snapshot": pre_snap,
        }

    @classmethod
    def send_telegram_admin_backup(
        cls,
        firestore_repo: Any,
        db: Optional[Any] = None,
        admin_ids: Optional[Set[int]] = None,
        bot_token: Optional[str] = None,
        bot: Optional[Any] = None,
        force: bool = False,
        min_interval_seconds: float = 21600.0,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Sends a consistent database backup document to configured Telegram ADMIN_IDS.
        Throttled by `min_interval_seconds` unless `force=True`.
        """
        global _LAST_AUTO_BACKUP_TS
        now_ts = time.time()
        with _AUTO_BACKUP_LOCK:
            if not force and _LAST_AUTO_BACKUP_TS > 0 and (now_ts - _LAST_AUTO_BACKUP_TS) < min_interval_seconds:
                return False, "THROTTLED", {"next_due_in_seconds": int(min_interval_seconds - (now_ts - _LAST_AUTO_BACKUP_TS))}

            token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
            primary_chat_id, all_admins = resolve_backup_chat_id(admin_ids)
            targets: List[int] = []
            if primary_chat_id is not None:
                targets.append(primary_chat_id)
            if force:
                for aid in all_admins:
                    if aid not in targets:
                        targets.append(aid)

            if not targets or (not token and bot is None):
                return False, "Telegram bot token or admin/backup chat ID not configured for backup dispatch.", {}

            cur_users, cur_orders = cls._get_local_db_counts(firestore_repo, db=db)
            if cur_users == 0 and cur_orders == 0:
                return False, "REFUSED_EMPTY_DB: Local database is empty; refusing to overwrite pinned backup.", {}
            if not force:
                known_u = _LAST_KNOWN_VALID_COUNTS.get("users", 0)
                known_o = _LAST_KNOWN_VALID_COUNTS.get("orders", 0)
                if (known_u > 0 and cur_users < known_u) or (known_o > 0 and cur_orders < known_o):
                    return (
                        False,
                        f"REFUSED_SHRINKING_DB: Local DB (users={cur_users}, orders={cur_orders}) has fewer records than last known valid snapshot (users={known_u}, orders={known_o}); refusing automatic overwrite.",
                        {},
                    )
                if cur_users <= 1 and cur_orders == 0:
                    return (
                        False,
                        f"REFUSED_NEAR_EMPTY_DB: Local database is near-empty (users={cur_users}, orders={cur_orders}); refusing automatic backup upload/pin over existing backup.",
                        {},
                    )

            snap_bytes, fname, _, meta = cls.create_backup_snapshot(firestore_repo, db=db)
            upload_bytes = snap_bytes
            upload_fname = fname
            if not fname.lower().endswith(".gz") and snap_bytes[:2] != b"\x1f\x8b":
                gz_bytes = gzip.compress(snap_bytes, compresslevel=9)
                if len(gz_bytes) < len(snap_bytes):
                    upload_bytes = gz_bytes
                    upload_fname = f"{fname}.gz"
            bot_name = get_bot_display_name()
            caption = (
                f"🗄️ {bot_name} Database Backup\n"
                f"• File: {upload_fname}\n"
                f"• Size: {len(upload_bytes)} bytes\n"
                f"• Timestamp: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}"
            )

            sent_to: List[int] = []
            pinned_in: List[int] = []
            errors: List[str] = []
            for chat_id in targets:
                try:
                    if token:
                        msg_id = cls._post_telegram_document(token, chat_id, upload_fname, upload_bytes, caption)
                        sent_to.append(chat_id)
                        if chat_id == primary_chat_id and msg_id:
                            try:
                                cls._pin_telegram_message(token, chat_id, msg_id)
                                pinned_in.append(chat_id)
                            except Exception as pin_exc:
                                logger.warning(
                                    "Failed to pin backup message_id=%s in BACKUP_CHAT_ID=%s (check bot pin permissions): %s",
                                    msg_id,
                                    chat_id,
                                    pin_exc,
                                )
                except Exception as exc:
                    errors.append(f"{chat_id}: {exc}")

            if sent_to:
                _LAST_AUTO_BACKUP_TS = now_ts
                _LAST_KNOWN_VALID_COUNTS["users"] = max(_LAST_KNOWN_VALID_COUNTS.get("users", 0), cur_users)
                _LAST_KNOWN_VALID_COUNTS["orders"] = max(_LAST_KNOWN_VALID_COUNTS.get("orders", 0), cur_orders)
                return True, f"Backup sent to {len(sent_to)} admin(s).", {
                    "filename": upload_fname,
                    "size_bytes": len(upload_bytes),
                    "raw_size_bytes": len(snap_bytes),
                    "sent_to": sent_to,
                    "pinned_in": pinned_in,
                    "errors": errors,
                    "format": meta.get("format"),
                }
            return False, f"Failed to send backup to admins: {'; '.join(errors)}", {"errors": errors}

    @classmethod
    def schedule_debounced_auto_backup(
        cls,
        firestore_repo: Any,
        db: Optional[Any] = None,
        admin_ids: Optional[Set[int]] = None,
        bot_token: Optional[str] = None,
        delay_seconds: float = 30.0,
    ) -> None:
        """
        Debounces automatic Telegram pinned backups on critical state mutations
        so rapid writes coalesce into a single background backup after `delay_seconds`.
        """
        global _DEBOUNCE_TIMER
        if float(delay_seconds) >= 5.0 and os.getenv("BACKUP_ON_SHUTDOWN_ONLY", "true").strip().lower() in ("1", "true", "yes"):
            return
        token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
        primary_chat_id, _ = resolve_backup_chat_id(admin_ids)
        if not token or primary_chat_id is None:
            return

        def _run() -> None:
            try:
                try:
                    default_interval = max(60.0, float(os.getenv("TELEGRAM_AUTO_BACKUP_INTERVAL_SECONDS", "43200")))
                except ValueError:
                    default_interval = 43200.0
                min_interval = default_interval if float(delay_seconds) >= 5.0 else max(0.0, float(delay_seconds) - 1.0)
                cls.send_telegram_admin_backup(
                    firestore_repo=firestore_repo,
                    db=db,
                    admin_ids=admin_ids,
                    bot_token=token,
                    force=False,
                    min_interval_seconds=min_interval,
                )
            except Exception as exc:
                logger.debug("Debounced auto-backup note: %s", exc)

        with _DEBOUNCE_LOCK:
            if _DEBOUNCE_TIMER is not None:
                try:
                    _DEBOUNCE_TIMER.cancel()
                except Exception:
                    pass
            timer = threading.Timer(max(0.05, float(delay_seconds)), _run)
            timer.daemon = True
            timer.start()
            _DEBOUNCE_TIMER = timer

    @classmethod
    def flush_pending_auto_backup(
        cls,
        firestore_repo: Any,
        db: Optional[Any] = None,
        admin_ids: Optional[Set[int]] = None,
        bot_token: Optional[str] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """Cancels any pending debounce timer and immediately dispatches a pinned backup on shutdown."""
        global _DEBOUNCE_TIMER
        with _DEBOUNCE_LOCK:
            if _DEBOUNCE_TIMER is not None:
                try:
                    _DEBOUNCE_TIMER.cancel()
                except Exception:
                    pass
                _DEBOUNCE_TIMER = None
        if cls._is_local_db_empty(firestore_repo, db=db):
            return False, "SKIPPED_EMPTY_DB", {}
        cur_u, cur_o = cls._get_local_db_counts(firestore_repo, db=db)
        known_u = _LAST_KNOWN_VALID_COUNTS.get("users", 0)
        known_o = _LAST_KNOWN_VALID_COUNTS.get("orders", 0)
        if (known_u > 0 and cur_u < known_u) or (known_o > 0 and cur_o < known_o):
            return False, "REFUSED_SHRINKING_DB", {}
        return cls.send_telegram_admin_backup(
            firestore_repo=firestore_repo,
            db=db,
            admin_ids=admin_ids,
            bot_token=bot_token,
            force=True,
        )

    @staticmethod
    def _get_local_db_counts(firestore_repo: Any, db: Optional[Any] = None) -> Tuple[int, int]:
        """Returns (users_count, orders_count) across in-memory mock store and SQLite."""
        u_cnt = 0
        o_cnt = 0
        if firestore_repo is not None:
            mock_data = getattr(firestore_repo, "_mock_data", None) or {}
            u_cnt = max(u_cnt, len(mock_data.get("users") or {}))
            o_cnt = max(o_cnt, len(mock_data.get("orders") or {}))
        target_db = getattr(firestore_repo, "db", None) or db
        if target_db is not None:
            try:
                with target_db.get_connection() as conn:
                    u_row = conn.execute("SELECT COUNT(*) FROM users;").fetchone()
                    o_row = conn.execute("SELECT COUNT(*) FROM orders;").fetchone()
                    if u_row:
                        u_cnt = max(u_cnt, int(u_row[0]))
                    if o_row:
                        o_cnt = max(o_cnt, int(o_row[0]))
            except Exception:
                pass
        return u_cnt, o_cnt

    @staticmethod
    def _is_snapshot_non_empty(raw_bytes: bytes) -> Tuple[bool, int, int]:
        """Validates whether a backup payload (.db or .json) contains at least one user or order."""
        if not raw_bytes:
            return False, 0, 0
        if raw_bytes.startswith(SQLITE_HEADER_MAGIC):
            tmp_path = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
                    tf.write(raw_bytes)
                    tmp_path = tf.name
                conn = sqlite3.connect(tmp_path)
                try:
                    u_cnt = 0
                    o_cnt = 0
                    try:
                        r = conn.execute("SELECT COUNT(*) FROM users;").fetchone()
                        u_cnt = int(r[0]) if r else 0
                    except Exception:
                        pass
                    try:
                        r = conn.execute("SELECT COUNT(*) FROM orders;").fetchone()
                        o_cnt = int(r[0]) if r else 0
                    except Exception:
                        pass
                    # Also check kv_store if SQLiteRepository stored collections there
                    if u_cnt == 0 and o_cnt == 0:
                        try:
                            r_kv_u = conn.execute("SELECT COUNT(*) FROM kv_store WHERE collection = 'users';").fetchone()
                            r_kv_o = conn.execute("SELECT COUNT(*) FROM kv_store WHERE collection = 'orders';").fetchone()
                            u_cnt = int(r_kv_u[0]) if r_kv_u else 0
                            o_cnt = int(r_kv_o[0]) if r_kv_o else 0
                        except Exception:
                            pass
                    return (u_cnt > 0 or o_cnt > 0), u_cnt, o_cnt
                finally:
                    conn.close()
            except Exception:
                return False, 0, 0
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(parsed, dict):
                cols = parsed.get("collections") if isinstance(parsed.get("collections"), dict) else parsed
                u_cnt = len(cols.get("users") or {}) if isinstance(cols.get("users"), dict) else 0
                o_cnt = len(cols.get("orders") or {}) if isinstance(cols.get("orders"), dict) else 0
                return (u_cnt > 0 or o_cnt > 0), u_cnt, o_cnt
        except Exception:
            pass
        return False, 0, 0

    @staticmethod
    def _is_local_db_empty(firestore_repo: Any, db: Optional[Any] = None) -> bool:
        """Returns True only when local database has zero users and zero orders."""
        u_cnt, o_cnt = BackupService._get_local_db_counts(firestore_repo, db=db)
        return u_cnt == 0 and o_cnt == 0

    @staticmethod
    def _hydrate_live_caches(firestore_repo: Any) -> None:
        """Reloads repository caches and clears stale runtime overrides after restore."""
        if firestore_repo is not None:
            if hasattr(firestore_repo, "invalidate_all_caches"):
                firestore_repo.invalidate_all_caches()
            ttl_cache = getattr(firestore_repo, "_ttl_collection_cache", None)
            if isinstance(ttl_cache, dict):
                ttl_cache.clear()
            if hasattr(firestore_repo, "_load_from_sqlite") and getattr(firestore_repo, "_persist_enabled", False):
                firestore_repo._load_from_sqlite()
            if hasattr(firestore_repo, "checkpoint_wal"):
                firestore_repo.checkpoint_wal("PASSIVE")
        try:
            from app.services.order_service import OrderService
            OrderService._runtime_orders.clear()
        except Exception:
            pass
        try:
            from config import set_bot_display_name, set_binance_usdt_bdt_rate
            set_bot_display_name(None)
            set_binance_usdt_bdt_rate(None)
        except Exception:
            pass
        try:
            from app.services.settings_service import SettingsService
            SettingsService._runtime_settings.clear()
        except Exception:
            pass

    @classmethod
    def auto_restore_from_telegram_if_empty(
        cls,
        firestore_repo: Any,
        db: Optional[Any] = None,
        admin_ids: Optional[Set[int]] = None,
        bot_token: Optional[str] = None,
        allow_richer_restore: bool = False,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Zero-Touch Startup Auto-Restore:
        If local database is empty (or `allow_richer_restore=True` to upgrade from a sparser
        snapshot), checks BACKUP_CHAT_ID / configured ADMIN_IDS via `getChat` (pinned message)
        and recent Telegram backup documents, ranks valid snapshots by (orders, users, recency),
        and restores the richest and latest valid snapshot.
        """
        cur_u, cur_o = cls._get_local_db_counts(firestore_repo, db=db)
        repo_key = str(getattr(firestore_repo, "db_path", None) or id(firestore_repo or db))
        if not allow_richer_restore and (cur_u > 1 or cur_o > 0 or (cur_u > 0 and repo_key in _RESTORED_REPO_KEYS)):
            _LAST_KNOWN_VALID_COUNTS["users"] = max(_LAST_KNOWN_VALID_COUNTS.get("users", 0), cur_u)
            _LAST_KNOWN_VALID_COUNTS["orders"] = max(_LAST_KNOWN_VALID_COUNTS.get("orders", 0), cur_o)
            logger.info(
                "[STARTUP_RESTORE] status=LOCAL_DB_NOT_EMPTY users=%d orders=%d file_id=none",
                cur_u,
                cur_o,
            )
            return False, "LOCAL_DB_NOT_EMPTY", {}

        token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
        primary_chat_id, all_admins = resolve_backup_chat_id(admin_ids)
        candidate_chats: List[int] = []
        if primary_chat_id is not None:
            candidate_chats.append(primary_chat_id)
        for aid in all_admins:
            if aid not in candidate_chats:
                candidate_chats.append(aid)

        logger.info(
            "[STARTUP_RESTORE] Local DB is empty (users=0, orders=0); scanning Telegram backup sources (candidates=%s).",
            candidate_chats,
        )

        last_err = "NO_PINNED_BACKUP_DOCUMENT"
        seen_file_ids: Set[str] = set()
        candidate_docs: List[Tuple[int, str, str, str, int]] = []  # (chat_id, file_id, filename, source_label, recency)

        if token and candidate_chats:
            # 1. Check pinned_message.document on BACKUP_CHAT_ID and all ADMIN_IDS
            for chat_id in candidate_chats:
                try:
                    chat_info = cls._telegram_get_json(f"https://api.telegram.org/bot{token}/getChat?chat_id={chat_id}")
                    pinned = (chat_info.get("result") or {}).get("pinned_message") or {}
                    doc = pinned.get("document") or {}
                    file_id = doc.get("file_id")
                    fname = str(doc.get("file_name") or "pinned_backup")
                    recency = int(pinned.get("date") or pinned.get("message_id") or 0)
                    if file_id and file_id not in seen_file_ids:
                        seen_file_ids.add(file_id)
                        candidate_docs.append((chat_id, file_id, fname, "pinned_message", recency))
                except Exception as exc:
                    last_err = f"AUTO_RESTORE_ERROR: {exc}"
                    logger.warning("[STARTUP_RESTORE] getChat failed for chat_id=%s: %s", chat_id, exc)

            # 2. Scan recent updates/messages for backup documents in candidate_chats (non-webhook mode only)
            is_webhook_mode = os.getenv("WEBHOOK_MODE", "").strip().lower() in ("1", "true", "yes")
            if not is_webhook_mode:
                try:
                    updates_resp = cls._telegram_get_json(
                        f"https://api.telegram.org/bot{token}/getUpdates?limit=50&allowed_updates=%5B%22message%22%2C%22channel_post%22%5D"
                    )
                    results = updates_resp.get("result") or []
                    if isinstance(results, list):
                        recent_matches: List[Tuple[int, int, str, str, int]] = []
                        candidate_set = set(candidate_chats)
                        for upd in results:
                            msg_obj = upd.get("message") or upd.get("channel_post") or {}
                            c_id = (msg_obj.get("chat") or {}).get("id")
                            doc = msg_obj.get("document") or {}
                            f_id = doc.get("file_id")
                            fname = str(doc.get("file_name") or "")
                            if (
                                c_id in candidate_set
                                and f_id
                                and f_id not in seen_file_ids
                                and fname.lower().endswith((".db", ".sqlite", ".sqlite3", ".json", ".db.gz", ".sqlite.gz", ".sqlite3.gz", ".json.gz"))
                            ):
                                m_id = int(msg_obj.get("message_id") or 0)
                                m_date = int(msg_obj.get("date") or m_id or 0)
                                recent_matches.append((m_id, int(c_id), f_id, fname, m_date))
                        recent_matches.sort(key=lambda item: (item[4], item[0]), reverse=True)
                        for _, c_id, f_id, fname, m_date in recent_matches:
                            seen_file_ids.add(f_id)
                            candidate_docs.append((c_id, f_id, fname, "recent_message", m_date))
                except Exception as upd_exc:
                    logger.debug("[STARTUP_RESTORE] getUpdates scan skipped/unavailable: %s", upd_exc)

            # 3. Evaluate top candidate documents (capped to 2 to minimize startup bandwidth) and choose richest & latest
            best_candidate: Optional[Tuple[Tuple[int, int, int], int, str, str, str, int, int, bytes]] = None
            for chat_id, file_id, fname, source_label, recency in candidate_docs[:2]:
                try:
                    file_info = cls._telegram_get_json(f"https://api.telegram.org/bot{token}/getFile?file_id={file_id}")
                    file_path = (file_info.get("result") or {}).get("file_path")
                    if not file_path:
                        last_err = "BACKUP_FILE_PATH_MISSING"
                        continue

                    dl_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
                    file_bytes = cls._telegram_download_bytes(dl_url)
                    is_valid_non_empty, snap_u, snap_o = cls._is_snapshot_non_empty(file_bytes)
                    logger.info(
                        "[STARTUP_RESTORE] Candidate %s file=%s (chat_id=%s, bytes=%d, users=%d, orders=%d)",
                        source_label,
                        fname,
                        chat_id,
                        len(file_bytes),
                        snap_u,
                        snap_o,
                    )
                    if not is_valid_non_empty or (snap_o <= cur_o and snap_u <= cur_u):
                        logger.warning(
                            "[STARTUP_RESTORE] status=SKIPPED_CANDIDATE users=%d orders=%d file_id=%s",
                            snap_u,
                            snap_o,
                            file_id,
                        )
                        last_err = "EMPTY_BACKUP_SNAPSHOT" if not is_valid_non_empty else "LOCAL_DB_ALREADY_UP_TO_DATE"
                        continue

                    score = (snap_o, snap_u, recency)
                    if best_candidate is None or score > best_candidate[0]:
                        best_candidate = (score, chat_id, file_id, fname, source_label, snap_u, snap_o, file_bytes)
                except Exception as exc:
                    last_err = f"AUTO_RESTORE_ERROR: {exc}"
                    logger.warning("[STARTUP_RESTORE] Candidate chat_id=%s file=%s error: %s", chat_id, fname, exc)

            if best_candidate is not None:
                _, chat_id, file_id, fname, source_label, snap_u, snap_o, file_bytes = best_candidate
                try:
                    ok, msg, details = cls.restore_backup_snapshot(
                        raw_bytes=file_bytes,
                        firestore_repo=firestore_repo,
                        db=db,
                        actor_id="startup_auto_restore",
                    )
                    if ok:
                        _RESTORED_REPO_KEYS.add(repo_key)
                        _LAST_KNOWN_VALID_COUNTS["users"] = max(_LAST_KNOWN_VALID_COUNTS.get("users", 0), snap_u)
                        _LAST_KNOWN_VALID_COUNTS["orders"] = max(_LAST_KNOWN_VALID_COUNTS.get("orders", 0), snap_o)
                        logger.info(
                            "[STARTUP_RESTORE] status=RESTORED users=%d orders=%d file_id=%s rows=%s source=%s chat_id=%s",
                            snap_u,
                            snap_o,
                            file_id,
                            details.get("restored_rows"),
                            source_label,
                            chat_id,
                        )
                        return ok, msg, details
                    last_err = msg
                except Exception as exc:
                    last_err = f"AUTO_RESTORE_ERROR: {exc}"
                    logger.warning("[STARTUP_RESTORE] Best candidate chat_id=%s file=%s error: %s", chat_id, fname, exc)
        elif not token or not candidate_chats:
            last_err = "TELEGRAM_BACKUP_UNCONFIGURED"

        logger.warning(
            "[STARTUP_RESTORE] status=%s users=%d orders=%d file_id=none",
            last_err,
            cur_u,
            cur_o,
        )
        return False, last_err, {}

    @staticmethod
    def _telegram_get_json(url: str) -> Dict[str, Any]:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))

    @staticmethod
    def _telegram_download_bytes(url: str) -> bytes:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()

    @staticmethod
    def _pin_telegram_message(bot_token: str, chat_id: int, message_id: int) -> None:
        payload = json.dumps({
            "chat_id": chat_id,
            "message_id": int(message_id),
            "disable_notification": True,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{bot_token}/pinChatMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()

    @staticmethod
    def _post_telegram_document(
        bot_token: str,
        chat_id: int,
        filename: str,
        file_bytes: bytes,
        caption: str,
    ) -> Optional[int]:
        boundary = f"----PlayOrderBotBackup{int(time.time() * 1000)}"
        parts: List[bytes] = []
        for field_name, field_val in (("chat_id", str(chat_id)), ("caption", caption)):
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{field_name}"\r\n\r\n'
                    f"{field_val}\r\n"
                ).encode("utf-8")
            )
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="document"; filename="{filename}"\r\n'
                f"Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8")
            + file_bytes
            + f"\r\n--{boundary}--\r\n".encode("utf-8")
        )
        body = b"".join(parts)
        url = f"https://api.telegram.org/bot{bot_token}/sendDocument"
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
            if not resp_data.get("ok"):
                raise RuntimeError(resp_data.get("description") or "Telegram sendDocument failed")
            return (resp_data.get("result") or {}).get("message_id")
