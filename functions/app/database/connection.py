"""
Thread-safe SQLite connection and transaction manager for PlayOrderBot.
"""

from contextlib import contextmanager
import logging
from pathlib import Path
import sqlite3
from typing import Generator

logger = logging.getLogger("PlayOrderBot.Database")


class Database:
    """Manages SQLite connections, transactions, and schema execution."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._ensure_parent_directory()
        self.init_db()

    def _ensure_parent_directory(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def checkpoint_wal(self, mode: str = "PASSIVE") -> None:
        """Safely checkpoints SQLite WAL frames into the primary database file without deleting data."""
        safe_mode = mode.upper() if str(mode).upper() in ("PASSIVE", "FULL", "RESTART", "TRUNCATE") else "PASSIVE"
        try:
            with self.get_connection() as conn:
                conn.execute(f"PRAGMA wal_checkpoint({safe_mode});")
        except Exception as exc:
            logger.debug("SQLite WAL checkpoint (%s) note: %s", safe_mode, exc)

    @contextmanager
    def get_connection(self) -> Generator[sqlite3.Connection, None, None]:
        """Provides an active database connection with row factory and high-concurrency WAL PRAGMAs."""
        conn = sqlite3.connect(
            self.db_path,
            timeout=30.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        for pragma in (
            "PRAGMA foreign_keys = ON;",
            "PRAGMA journal_mode = WAL;",
            "PRAGMA synchronous = NORMAL;",
            "PRAGMA busy_timeout = 30000;",
            "PRAGMA cache_size = -4000;",
            "PRAGMA temp_store = MEMORY;",
            "PRAGMA mmap_size = 0;",
        ):
            try:
                conn.execute(pragma)
            except sqlite3.Error:
                pass
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Provides a transactional database context with commit/rollback and SQLITE_BUSY retry."""
        import random
        import time

        with self.get_connection() as conn:
            try:
                yield conn
                for attempt in range(4):
                    try:
                        conn.commit()
                        break
                    except sqlite3.OperationalError as op_exc:
                        msg = str(op_exc).lower()
                        if ("locked" in msg or "busy" in msg) and attempt < 3:
                            time.sleep(0.02 * (2 ** attempt) + random.uniform(0.005, 0.03))
                            continue
                        raise
            except Exception as exc:
                conn.rollback()
                logger.error("Transaction rolled back due to error: %s", exc)
                raise

    def _snapshot_table_counts(self, conn: sqlite3.Connection) -> dict:
        """Returns current row counts for core tables that already exist."""
        counts = {}
        for tbl in ("users", "orders", "kv_store", "settings"):
            try:
                cur = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?;",
                    (tbl,),
                )
                if cur.fetchone():
                    row = conn.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()
                    counts[tbl] = int(row[0]) if row else 0
            except sqlite3.Error:
                pass
        return counts

    def init_db(self) -> None:
        """Executes the DDL schema and seeds default system settings with startup safety lock."""
        schema_path = Path(__file__).parent / "schema.sql"
        if not schema_path.exists():
            raise FileNotFoundError(f"Schema file not found at {schema_path}")

        with schema_path.open("r", encoding="utf-8") as f:
            schema_sql = f.read()

        with self.get_connection() as conn:
            pre_counts = self._snapshot_table_counts(conn)
            conn.executescript(schema_sql)
            # Safe schema migrations for existing database instances
            migrations = [
                "ALTER TABLE users ADD COLUMN language_selected INTEGER DEFAULT 0;",
                "ALTER TABLE orders ADD COLUMN product_id TEXT;",
                "ALTER TABLE orders ADD COLUMN purchase_token_hash TEXT;",
                "ALTER TABLE orders ADD COLUMN verification_data TEXT;",
                "ALTER TABLE orders ADD COLUMN verified_at TIMESTAMP;",
                "ALTER TABLE users ADD COLUMN binance_uid TEXT;",
                "ALTER TABLE users ADD COLUMN binance_username TEXT;",
                "ALTER TABLE users ADD COLUMN gpc_balance INTEGER DEFAULT 0;",
                "ALTER TABLE users ADD COLUMN coupon_balance INTEGER DEFAULT 0;",
                "ALTER TABLE users ADD COLUMN refunded_gpc INTEGER DEFAULT 0;",
                "ALTER TABLE users ADD COLUMN refunded_coupon INTEGER DEFAULT 0;",
                "ALTER TABLE orders ADD COLUMN item_type TEXT DEFAULT 'GPC';",
                "ALTER TABLE orders ADD COLUMN quantity INTEGER DEFAULT 1;",
                "ALTER TABLE orders ADD COLUMN list_price REAL;",
                "ALTER TABLE orders ADD COLUMN total_price REAL;",
                "ALTER TABLE orders ADD COLUMN rounded_amount REAL;",
                "ALTER TABLE orders ADD COLUMN category_rate REAL;",
                "ALTER TABLE orders ADD COLUMN receipt_screenshots TEXT;",
                "ALTER TABLE users ADD COLUMN preferred_withdrawal_method TEXT;",
                "ALTER TABLE payout_requests ADD COLUMN preferred_method TEXT;",
                "ALTER TABLE payout_requests ADD COLUMN payout_currency TEXT DEFAULT 'BDT';",
                "ALTER TABLE payout_requests ADD COLUMN payout_amount_usdt REAL;",
                "ALTER TABLE payout_requests ADD COLUMN conversion_rate REAL;",
                "ALTER TABLE orders ADD COLUMN is_paid INTEGER DEFAULT 0;",
                "ALTER TABLE orders ADD COLUMN paid_at TIMESTAMP;",
                "ALTER TABLE orders ADD COLUMN payout_code TEXT;",
                "ALTER TABLE users ADD COLUMN payment_method_setup_completed INTEGER DEFAULT 0;",
                "ALTER TABLE users ADD COLUMN custom_rate_bdt REAL;",
                "ALTER TABLE users ADD COLUMN custom_gpc_rate_bdt REAL;",
                "ALTER TABLE users ADD COLUMN custom_coupon_rate_bdt REAL;",
                "ALTER TABLE users ADD COLUMN custom_rate_enabled INTEGER DEFAULT 0;",
            ]
            for mig in migrations:
                try:
                    conn.execute(mig)
                except sqlite3.OperationalError:
                    pass
            # Create partial unique index if it doesn't already exist
            try:
                conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_token_hash ON orders(purchase_token_hash) WHERE purchase_token_hash IS NOT NULL;")
            except sqlite3.OperationalError:
                pass
            try:
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_payout_per_user "
                    "ON payout_requests(user_id) "
                    "WHERE status IN ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING');"
                )
            except sqlite3.OperationalError:
                pass
            hot_indexes = [
                "CREATE INDEX IF NOT EXISTS idx_orders_user_status ON orders(user_id, submission_status);",
                "CREATE INDEX IF NOT EXISTS idx_orders_norm_id ON orders(order_id_normalized);",
                "CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at);",
                "CREATE INDEX IF NOT EXISTS idx_payouts_user_status ON payout_requests(user_id, status);",
                "CREATE INDEX IF NOT EXISTS idx_ledger_user_created ON ledger_transactions(user_id, created_at);",
                "CREATE INDEX IF NOT EXISTS idx_users_telegram_id ON users(telegram_id);",
                "CREATE INDEX IF NOT EXISTS idx_kv_store_col ON kv_store(collection);",
            ]
            for idx_sql in hot_indexes:
                try:
                    conn.execute(idx_sql)
                except sqlite3.OperationalError:
                    pass
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS refund_notifications (
                        order_id TEXT PRIMARY KEY,
                        order_code TEXT,
                        user_id TEXT,
                        sent_at TEXT NOT NULL
                    );
                    """
                )
            except sqlite3.OperationalError:
                pass
            conn.commit()
            post_counts = self._snapshot_table_counts(conn)
            for tbl, before_cnt in pre_counts.items():
                after_cnt = post_counts.get(tbl, 0)
                if after_cnt < before_cnt:
                    raise RuntimeError(
                        f"Startup Safety Lock triggered: table '{tbl}' row count shrank "
                        f"from {before_cnt} to {after_cnt} during initialization."
                    )
            self._startup_safety_verified = True

        # Seed initial settings if absent
        self._seed_default_settings()
        self.checkpoint_wal("PASSIVE")
        logger.debug("Database startup safety lock verified (pre=%s, post=%s).", pre_counts, post_counts)

    def _seed_default_settings(self) -> None:
        defaults = {
            "default_reward_bdt_paisa": "7000",
            "min_payout_bdt_paisa": "5000",
            "default_usd_bdt_rate": "70.0",
            "maintenance_mode": "false",
            "commission_rate_percent": "0",
            "profile_rate_gpc_bdt": "80",
            "profile_rate_coupon_bdt": "70",
            "rate_gpc_bdt": "80",
            "rate_coupon_bdt": "70",
            "rate_usa_gpc_usd": "80.0",
            "rate_coupon_usd": "70.0",
            "rate_uk_gpc_gbp": "80.0",
            "rate_coupon_gbp": "70.0",
            "rate_hk_gpc_hkd": "80.0",
            "rate_coupon_hkd": "70.0",
            "rate_chf_gpc_chf": "80.0",
            "rate_coupon_chf": "70.0",
            "rate_sar_gpc_sar": "80.0",
            "rate_coupon_sar": "70.0",
            "rate_eur_gpc_eur": "80.0",
            "rate_coupon_eur": "70.0",
            "rate_jpy_gpc_jpy": "80.0",
            "rate_coupon_jpy": "70.0",
            "rate_aud_gpc_aud": "80.0",
            "rate_coupon_aud": "70.0",
            "gpc_coupon_threshold_usd": "0.20",
            "binance_usdt_bdt_rate": "129",
        }
        with self.transaction() as conn:
            for key, val in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value, updated_by) VALUES (?, ?, 'SYSTEM');",
                    (key, val),
                )
