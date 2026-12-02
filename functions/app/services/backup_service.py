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

MAX_BACKUP_RESTORE_BYTES = 50 * 1024 * 1024  # 50 MiB
SQLITE_HEADER_MAGIC = b"SQLite format 3\x00"

_AUTO_BACKUP_LOCK = threading.Lock()
_LAST_AUTO_BACKUP_TS: float = 0.0
_DEBOUNCE_TIMER: Optional[threading.Timer] = None
_DEBOUNCE_LOCK = threading.Lock()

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
            return False, "Backup file exceeds 50 MB limit.", {}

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
                                rows = src_conn.execute(f'SELECT {col_sql} FROM "{tbl}";').fetchall()
                                if not rows:
                                    continue
                                dst_conn.executemany(
                                    f'INSERT OR REPLACE INTO "{tbl}" ({col_sql}) VALUES ({placeholders});',
                                    [tuple(r[c] for c in shared_cols) for r in rows],
                                )
                                restored_rows += len(rows)
                                restored_tables.append(tbl)
                                restored_counts_by_table[tbl] = len(rows)
                        finally:
                            dst_conn.execute("PRAGMA foreign_keys = ON;")
                finally:
                    src_conn.close()

                cls._hydrate_live_caches(firestore_repo)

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

            if cls._is_local_db_empty(firestore_repo, db=db):
                return False, "REFUSED_EMPTY_DB: Local database is empty; refusing to overwrite pinned backup.", {}

            snap_bytes, fname, _, meta = cls.create_backup_snapshot(firestore_repo, db=db)
            bot_name = get_bot_display_name()
            caption = (
                f"🗄️ {bot_name} Database Backup\n"
                f"• File: {fname}\n"
                f"• Size: {len(snap_bytes)} bytes\n"
                f"• Timestamp: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}"
            )

            sent_to: List[int] = []
            pinned_in: List[int] = []
            errors: List[str] = []
            for chat_id in targets:
                try:
                    if token:
                        msg_id = cls._post_telegram_document(token, chat_id, fname, snap_bytes, caption)
                        sent_to.append(chat_id)
                        if chat_id == primary_chat_id and msg_id:
                            try:
                                cls._pin_telegram_message(token, chat_id, msg_id)
                                pinned_in.append(chat_id)
                            except Exception as pin_exc:
                                logger.debug("pinChatMessage note for chat %s: %s", chat_id, pin_exc)
                except Exception as exc:
                    errors.append(f"{chat_id}: {exc}")

            if sent_to:
                _LAST_AUTO_BACKUP_TS = now_ts
                return True, f"Backup sent to {len(sent_to)} admin(s).", {
                    "filename": fname,
                    "size_bytes": len(snap_bytes),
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
        token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
        primary_chat_id, _ = resolve_backup_chat_id(admin_ids)
        if not token or primary_chat_id is None:
            return

        def _run() -> None:
            try:
                cls.send_telegram_admin_backup(
                    firestore_repo=firestore_repo,
                    db=db,
                    admin_ids=admin_ids,
                    bot_token=token,
                    force=False,
                    min_interval_seconds=max(0.0, delay_seconds - 1.0),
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
        return cls.send_telegram_admin_backup(
            firestore_repo=firestore_repo,
            db=db,
            admin_ids=admin_ids,
            bot_token=bot_token,
            force=True,
        )

    @staticmethod
    def _is_local_db_empty(firestore_repo: Any, db: Optional[Any] = None) -> bool:
        """Returns True only when local database has zero users and zero orders."""
        if firestore_repo is not None:
            mock_data = getattr(firestore_repo, "_mock_data", None) or {}
            if len(mock_data.get("users") or {}) > 0 or len(mock_data.get("orders") or {}) > 0:
                return False
        target_db = getattr(firestore_repo, "db", None) or db
        if target_db is not None:
            try:
                with target_db.get_connection() as conn:
                    for tbl in ("users", "orders"):
                        row = conn.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()
                        if row and int(row[0]) > 0:
                            return False
            except Exception:
                pass
        return True

    @staticmethod
    def _hydrate_live_caches(firestore_repo: Any) -> None:
        """Reloads repository caches and clears stale runtime overrides after restore."""
        if firestore_repo is not None:
            if hasattr(firestore_repo, "invalidate_all_caches"):
                firestore_repo.invalidate_all_caches()
            if hasattr(firestore_repo, "_load_from_sqlite") and getattr(firestore_repo, "_persist_enabled", False):
                firestore_repo._load_from_sqlite()
            if hasattr(firestore_repo, "checkpoint_wal"):
                firestore_repo.checkpoint_wal("PASSIVE")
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
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Zero-Touch Startup Auto-Restore:
        If local database is empty (zero users & zero orders), checks BACKUP_CHAT_ID /
        configured ADMIN_IDS via `getChat`, downloads `pinned_message.document` via `getFile`,
        validates integrity, and restores all tables + live caches before serving traffic.
        """
        if not cls._is_local_db_empty(firestore_repo, db=db):
            logger.info("Startup safety check: LOCAL_DB_NOT_EMPTY (preserving existing local database).")
            return False, "LOCAL_DB_NOT_EMPTY", {}

        token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
        primary_chat_id, all_admins = resolve_backup_chat_id(admin_ids)
        candidate_chats: List[int] = []
        if primary_chat_id is not None:
            candidate_chats.append(primary_chat_id)
        for aid in all_admins:
            if aid not in candidate_chats:
                candidate_chats.append(aid)

        if not token or not candidate_chats:
            return False, "TELEGRAM_BACKUP_UNCONFIGURED", {}

        last_err = "NO_PINNED_BACKUP_DOCUMENT"
        for chat_id in candidate_chats:
            try:
                chat_info = cls._telegram_get_json(f"https://api.telegram.org/bot{token}/getChat?chat_id={chat_id}")
                pinned = (chat_info.get("result") or {}).get("pinned_message") or {}
                doc = pinned.get("document") or {}
                file_id = doc.get("file_id")
                if not file_id:
                    continue

                file_info = cls._telegram_get_json(f"https://api.telegram.org/bot{token}/getFile?file_id={file_id}")
                file_path = (file_info.get("result") or {}).get("file_path")
                if not file_path:
                    last_err = "BACKUP_FILE_PATH_MISSING"
                    continue

                dl_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
                file_bytes = cls._telegram_download_bytes(dl_url)
                ok, msg, details = cls.restore_backup_snapshot(
                    raw_bytes=file_bytes,
                    firestore_repo=firestore_repo,
                    db=db,
                    actor_id="startup_auto_restore",
                )
                if ok:
                    logger.info(
                        "Zero-touch startup auto-restore completed from pinned Telegram backup "
                        "(chat_id=%s, rows=%s, counts=%s).",
                        chat_id,
                        details.get("restored_rows"),
                        details.get("restored_counts"),
                    )
                    return ok, msg, details
                last_err = msg
            except Exception as exc:
                last_err = f"AUTO_RESTORE_ERROR: {exc}"
                logger.warning("Startup auto-restore candidate chat_id=%s note: %s", chat_id, exc)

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
