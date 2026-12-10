"""
Lightweight SQLite persistence sync helper for Hugging Face Spaces (and Docker containers).

Provides:
1. Startup Auto-Restore: Before initializing repositories, if the local SQLite DB
   is missing or empty and HF_TOKEN + HF_BACKUP_REPO are configured, downloads the
   latest backup from the private Hugging Face Dataset repo, verifies it with
   `PRAGMA integrity_check`, and atomically places it at `db_path`.
2. Debounced Background Backup: Whenever state changes (order verified, withdrawal
   requested, payout marked Paid/Rejected, manual adjustment) or every 300s when dirty,
   creates an online SQLite backup via `sqlite3.Connection.backup()` and uploads it
   to `HF_BACKUP_REPO` via `HfApi.upload_file()` in a background thread.

Gracefully no-ops when HF_TOKEN / HF_BACKUP_REPO are unset so local dev and offline
tests run without network calls or errors.
"""

from __future__ import annotations

import gc
import gzip
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import time
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("PlayOrderBot.Services.DbBackupSync")

DEFAULT_BACKUP_FILENAME = "playorderbot_backup.sqlite.gz"
LEGACY_BACKUP_FILENAME = "playorderbot_backup.sqlite"
DEFAULT_DEBOUNCE_SECONDS = 120.0
DEFAULT_PERIODIC_SECONDS = 21600.0

_state_lock = threading.Lock()
_upload_lock = threading.Lock()
_dirty: bool = False
_last_db_path: Optional[Path] = None
_debounce_timer: Optional[threading.Timer] = None
_periodic_thread: Optional[threading.Thread] = None
_periodic_stop = threading.Event()
_last_upload_at: float = 0.0


def _get_hf_config() -> Tuple[str, str, str]:
    """Returns (hf_token, hf_repo_id, backup_filename) from environment."""
    token = (os.getenv("HF_TOKEN") or "").strip()
    repo_id = (os.getenv("HF_BACKUP_REPO") or "").strip()
    filename = (os.getenv("HF_BACKUP_FILENAME") or DEFAULT_BACKUP_FILENAME).strip() or DEFAULT_BACKUP_FILENAME
    return token, repo_id, filename


def is_hf_backup_enabled() -> bool:
    """Returns True when both HF_TOKEN and HF_BACKUP_REPO are configured."""
    if os.getenv("DISABLE_HF_BACKUP_SYNC", "").strip().lower() in ("1", "true", "yes"):
        return False
    token, repo_id, _ = _get_hf_config()
    return bool(token and repo_id)


def _ensure_writable_hf_cache() -> None:
    """Ensures HF_HOME points to a writable directory (default /tmp/hf_cache)."""
    hf_home = (os.getenv("HF_HOME") or "").strip()
    if not hf_home:
        hf_home = str(Path(tempfile.gettempdir()) / "hf_cache")
        os.environ["HF_HOME"] = hf_home
    try:
        Path(hf_home).mkdir(parents=True, exist_ok=True)
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "hf_cache"
        try:
            fallback.mkdir(parents=True, exist_ok=True)
            os.environ["HF_HOME"] = str(fallback)
        except OSError:
            pass


def _get_hf_api(token: str) -> Any:
    """Lazily imports and instantiates huggingface_hub.HfApi."""
    _ensure_writable_hf_cache()
    from huggingface_hub import HfApi
    return HfApi(token=token)


def is_db_dirty() -> bool:
    """Returns True when business data mutations are pending backup upload."""
    with _state_lock:
        return bool(_dirty)


def _gzip_compress_file(src_path: Path, dst_gz_path: Path, chunk_size: int = 1024 * 1024) -> None:
    """Streams `src_path` into `dst_gz_path` using chunked gzip compression (low RAM)."""
    with open(src_path, "rb") as f_in, gzip.open(dst_gz_path, "wb", compresslevel=9) as f_out:
        shutil.copyfileobj(f_in, f_out, length=chunk_size)


def _gzip_decompress_file(src_gz_path: Path, dst_path: Path, chunk_size: int = 1024 * 1024) -> None:
    """Streams `src_gz_path` into `dst_path` using chunked gzip decompression (low RAM)."""
    with gzip.open(src_gz_path, "rb") as f_in, open(dst_path, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out, length=chunk_size)


def verify_sqlite_integrity(db_file: Path) -> bool:
    """Verifies that `db_file` exists, is non-empty, and passes `PRAGMA integrity_check`."""
    try:
        if not db_file.exists() or db_file.stat().st_size <= 0:
            return False
        conn = sqlite3.connect(str(db_file), timeout=10.0)
        try:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            return bool(row and str(row[0]).strip().lower() == "ok")
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("SQLite integrity check failed for %s: %s", db_file, exc)
        return False


def _is_local_db_empty_or_missing(db_file: Path) -> bool:
    """Returns True if `db_file` does not exist, is 0 bytes, or has zero user/order rows."""
    if not db_file.exists() or db_file.stat().st_size == 0:
        return True
    try:
        conn = sqlite3.connect(str(db_file), timeout=5.0)
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if not tables:
                return True
            if "kv_store" in tables:
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM kv_store WHERE collection IN ('users', 'orders', 'withdrawals')"
                ).fetchone()[0]
                if int(cnt or 0) > 0:
                    return False
            for tbl in ("users", "orders", "withdrawals"):
                if tbl in tables:
                    cnt = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                    if int(cnt or 0) > 0:
                        return False
            return True
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("Local DB emptiness check note for %s: %s", db_file, exc)
        return False


def restore_db_from_hf_if_needed(
    db_path: Optional[Path | str],
    hf_api: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    On startup (before initializing repositories), downloads the latest verified
    SQLite backup from `HF_BACKUP_REPO` if the local DB is missing or empty.
    Never overwrites a non-empty local database and never raises on startup.
    """
    if db_path is None:
        return {"status": "SKIPPED_NO_PATH", "restored": False}

    try:
        target = Path(db_path)
        with _state_lock:
            global _last_db_path
            _last_db_path = target

        if not is_hf_backup_enabled() and hf_api is None:
            return {"status": "DISABLED", "restored": False}

        token, repo_id, filename = _get_hf_config()
        if hf_api is None and (not token or not repo_id):
            return {"status": "DISABLED", "restored": False}

        if not _is_local_db_empty_or_missing(target):
            return {"status": "LOCAL_DB_POPULATED", "restored": False}
    except Exception as exc:
        logger.warning("Startup HF SQLite restore pre-check skipped: %s", exc)
        return {"status": "PRECHECK_ERROR", "restored": False, "error": str(exc)}

    tmp_dir = Path(tempfile.mkdtemp(prefix="hf_db_restore_"))
    staged: Optional[Path] = None
    candidates = [filename]
    if filename.endswith(".gz"):
        candidates.append(filename[:-3])
    elif filename == LEGACY_BACKUP_FILENAME:
        candidates = [DEFAULT_BACKUP_FILENAME, LEGACY_BACKUP_FILENAME]

    try:
        api = hf_api or _get_hf_api(token)
        restored_from: Optional[str] = None
        verified_sqlite: Optional[Path] = None
        last_exc: Optional[Exception] = None

        for cand_name in candidates:
            try:
                downloaded_path_str = api.hf_hub_download(
                    repo_id=repo_id,
                    filename=cand_name,
                    repo_type="dataset",
                    local_dir=str(tmp_dir),
                )
            except Exception as dl_exc:
                last_exc = dl_exc
                continue

            downloaded_file = Path(downloaded_path_str)
            sqlite_candidate = downloaded_file
            if cand_name.endswith(".gz"):
                sqlite_candidate = tmp_dir / "decompressed.sqlite"
                try:
                    _gzip_decompress_file(downloaded_file, sqlite_candidate)
                except Exception as gz_exc:
                    logger.error(
                        "Downloaded HF gzip backup (%s/%s) failed decompression: %s",
                        repo_id,
                        cand_name,
                        gz_exc,
                    )
                    return {"status": "INTEGRITY_CHECK_FAILED", "restored": False}

            if not verify_sqlite_integrity(sqlite_candidate):
                logger.error(
                    "Downloaded HF SQLite backup (%s/%s) failed integrity check; skipping restore.",
                    repo_id,
                    cand_name,
                )
                return {"status": "INTEGRITY_CHECK_FAILED", "restored": False}

            restored_from = cand_name
            verified_sqlite = sqlite_candidate
            break

        if verified_sqlite is None or restored_from is None:
            raise last_exc or FileNotFoundError(f"No backup found in {repo_id}: {candidates}")

        target.parent.mkdir(parents=True, exist_ok=True)
        # Clean stale WAL/SHM sidecars before placing restored DB
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{target}{suffix}")
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass

        staged = target.with_suffix(".restore_tmp")
        shutil.copy2(verified_sqlite, staged)
        os.replace(staged, target)
        logger.info(
            "Startup SQLite restore succeeded from HF Dataset %s/%s -> %s (%d bytes).",
            repo_id,
            restored_from,
            target,
            target.stat().st_size,
        )
        return {
            "status": "RESTORED",
            "restored": True,
            "bytes": target.stat().st_size,
            "repo_id": repo_id,
            "filename": restored_from,
        }
    except Exception as exc:
        logger.warning("Startup HF SQLite restore skipped/unavailable (%s/%s): %s", repo_id, filename, exc)
        return {"status": "NOT_FOUND_OR_ERROR", "restored": False, "error": str(exc)}
    finally:
        if staged is not None and staged.exists():
            try:
                staged.unlink()
            except OSError:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)
        gc.collect()


def create_online_sqlite_backup(src_db_path: Path, dest_backup_path: Path) -> bool:
    """Safely creates a consistent online SQLite backup using `sqlite3.Connection.backup()`."""
    if not src_db_path.exists() or src_db_path.stat().st_size <= 0:
        return False
    dest_backup_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src_db_path), timeout=15.0)
    dst_conn = sqlite3.connect(str(dest_backup_path), timeout=15.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
        try:
            cur = dst_conn.execute(
                "DELETE FROM kv_store WHERE collection='webhook_updates' AND updated_at < datetime('now', '-7 days')"
            )
            if cur.rowcount and cur.rowcount > 0:
                dst_conn.commit()
                dst_conn.execute("VACUUM")
        except Exception:
            pass
    finally:
        dst_conn.close()
        src_conn.close()
    return verify_sqlite_integrity(dest_backup_path)


def _trigger_github_backup_dispatch(reason: str) -> None:
    """
    Sends a tiny (~300-byte) repository_dispatch event to GitHub Actions so GitHub
    immediately fetches the updated HF backup and sends the .db file to Telegram
    with zero Render-to-Telegram file bandwidth.
    """
    gh_token = (
        os.getenv("GITHUB_DISPATCH_TOKEN")
        or os.getenv("GH_BACKUP_TOKEN")
        or os.getenv("GITHUB_TOKEN")
        or ""
    ).strip()
    if not gh_token:
        return
    gh_repo = (
        os.getenv("GITHUB_DISPATCH_REPO")
        or "webdevoloper00001-arch/Sheikh-Ibrahim-PlayOrderBot-Client"
    ).strip()
    if not gh_repo or "/" not in gh_repo:
        return
    try:
        import urllib.request
        req = urllib.request.Request(
            url=f"https://api.github.com/repos/{gh_repo}/dispatches",
            data=f'{{"event_type":"hf-backup-updated","client_payload":{{"reason":"{str(reason)[:64]}"}}}}'.encode("utf-8"),
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {gh_token}",
                "User-Agent": "PlayOrderBot-Backup-Sync",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            if resp.status in (200, 201, 202, 204):
                logger.info("Triggered instant GitHub Actions Telegram backup dispatch (%s).", reason)
    except Exception as exc:
        logger.debug("GitHub backup dispatch note (%s): %s", reason, exc)


def upload_backup_to_hf(
    db_path: Optional[Path | str] = None,
    reason: str = "periodic",
    hf_api: Optional[Any] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Creates an online SQLite backup and uploads it to `HF_BACKUP_REPO` via `HfApi.upload_file`.
    Thread-safe and serialized via `_upload_lock`.
    """
    global _dirty, _last_upload_at, _last_db_path

    if not is_hf_backup_enabled() and hf_api is None:
        return {"status": "DISABLED", "uploaded": False}

    token, repo_id, filename = _get_hf_config()
    if hf_api is None and (not token or not repo_id):
        return {"status": "DISABLED", "uploaded": False}

    with _state_lock:
        target = Path(db_path) if db_path is not None else _last_db_path
        if target is not None:
            _last_db_path = target
        is_dirty = _dirty

    if target is None or not target.exists():
        return {"status": "SKIPPED_MISSING_DB", "uploaded": False}

    if not force and not is_dirty:
        return {"status": "SKIPPED_CLEAN", "uploaded": False}

    with _upload_lock:
        tmp_dir = Path(tempfile.mkdtemp(prefix="hf_db_bak_"))
        try:
            raw_bak = tmp_dir / LEGACY_BACKUP_FILENAME
            if not create_online_sqlite_backup(target, raw_bak):
                return {"status": "BACKUP_OR_INTEGRITY_FAILED", "uploaded": False}

            if filename.endswith(".gz"):
                upload_file = tmp_dir / filename
                _gzip_compress_file(raw_bak, upload_file)
                try:
                    raw_bak.unlink()
                except OSError:
                    pass
            else:
                upload_file = raw_bak
                if upload_file.name != filename:
                    renamed = tmp_dir / filename
                    os.replace(upload_file, renamed)
                    upload_file = renamed

            api = hf_api or _get_hf_api(token)
            api.upload_file(
                path_or_fileobj=str(upload_file),
                path_in_repo=filename,
                repo_id=repo_id,
                repo_type="dataset",
                commit_message=f"Auto-backup SQLite DB ({reason})",
            )
            with _state_lock:
                _dirty = False
                _last_upload_at = time.time()
            uploaded_bytes = upload_file.stat().st_size
            logger.info(
                "Uploaded SQLite backup to HF Dataset %s/%s (reason=%s, bytes=%d).",
                repo_id,
                filename,
                reason,
                uploaded_bytes,
            )
            _trigger_github_backup_dispatch(reason)
            return {
                "status": "UPLOADED",
                "uploaded": True,
                "reason": reason,
                "bytes": uploaded_bytes,
                "filename": filename,
            }
        except Exception as exc:
            logger.warning("HF SQLite backup upload failed (%s): %s", reason, exc)
            return {"status": "ERROR", "uploaded": False, "error": str(exc)}
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            gc.collect()


def mark_db_dirty(
    db_path: Optional[Path | str] = None,
    reason: str = "write",
    debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
) -> None:
    """
    Marks the SQLite DB as dirty and schedules a debounced background upload to HF
    if `HF_TOKEN` and `HF_BACKUP_REPO` are configured.
    """
    global _dirty, _last_db_path, _debounce_timer

    with _state_lock:
        _dirty = True
        if db_path is not None:
            _last_db_path = Path(db_path)

        if not is_hf_backup_enabled():
            return

        if os.getenv("HF_BACKUP_ON_SHUTDOWN_ONLY", "false").strip().lower() in ("1", "true", "yes") and float(debounce_seconds) >= 5.0:
            return

        if _debounce_timer is not None:
            try:
                _debounce_timer.cancel()
            except Exception:
                pass

        delay = max(0.05, float(debounce_seconds))

        def _run_debounced() -> None:
            upload_backup_to_hf(db_path=_last_db_path, reason=reason, force=False)

        timer = threading.Timer(delay, _run_debounced)
        timer.daemon = True
        timer.name = "hf-db-debounced-backup"
        _debounce_timer = timer
        timer.start()


def start_periodic_backup_worker(
    db_path: Optional[Path | str] = None,
    interval_seconds: float = DEFAULT_PERIODIC_SECONDS,
) -> None:
    """Starts a background daemon thread that flushes dirty SQLite backups every `interval_seconds`."""
    global _periodic_thread, _last_db_path
    try:
        with _state_lock:
            if db_path is not None:
                _last_db_path = Path(db_path)
            if not is_hf_backup_enabled():
                return
            if os.getenv("BACKUP_ON_SHUTDOWN_ONLY", "true").strip().lower() in ("1", "true", "yes"):
                logger.info("HF SQLite periodic backup worker disabled (BACKUP_ON_SHUTDOWN_ONLY=true; flushing on shutdown).")
                return
            if _periodic_thread is not None and _periodic_thread.is_alive():
                return
            _periodic_stop.clear()
            env_interval = (os.getenv("HF_BACKUP_INTERVAL_SECONDS") or "").strip()
            if env_interval:
                try:
                    interval_seconds = float(env_interval)
                except ValueError:
                    pass
            interval = max(21600.0, float(interval_seconds))

            def _worker() -> None:
                logger.info("Started HF SQLite periodic backup worker (interval=%ss).", interval)
                while not _periodic_stop.wait(interval):
                    try:
                        if is_db_dirty():
                            upload_backup_to_hf(db_path=_last_db_path, reason=f"periodic_{int(interval)}s", force=False)
                    except Exception as exc:
                        logger.debug("Periodic HF SQLite backup note: %s", exc)

            t = threading.Thread(target=_worker, daemon=True, name="hf-db-periodic-backup")
            _periodic_thread = t
            t.start()
    except Exception as exc:
        logger.warning("Failed to start HF SQLite periodic backup worker: %s", exc)


def flush_backup_now(
    db_path: Optional[Path | str] = None,
    reason: str = "shutdown",
) -> Dict[str, Any]:
    """Cancels any pending debounce timer and immediately uploads if dirty."""
    global _debounce_timer
    with _state_lock:
        if _debounce_timer is not None:
            try:
                _debounce_timer.cancel()
            except Exception:
                pass
            _debounce_timer = None
    return upload_backup_to_hf(db_path=db_path, reason=reason, force=False)


def reset_backup_sync_runtime() -> None:
    """Resets in-memory state (for unit tests)."""
    global _dirty, _last_db_path, _debounce_timer, _periodic_thread, _last_upload_at
    with _state_lock:
        _dirty = False
        _last_db_path = None
        _last_upload_at = 0.0
        if _debounce_timer is not None:
            try:
                _debounce_timer.cancel()
            except Exception:
                pass
            _debounce_timer = None
        _periodic_stop.set()
        _periodic_thread = None
