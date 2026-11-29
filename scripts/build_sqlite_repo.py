"""
Script to build app/database/sqlite_repo.py from app/database/firestore_repo.py
with 100% self-contained SQLite + in-memory auto-persistence, zero Firebase imports.
"""
from pathlib import Path

def main():
    source_path = Path("app/database/firestore_repo.py")
    target_path = Path("app/database/sqlite_repo.py")
    source_text = source_path.read_text(encoding="utf-8")

    # Find where domain methods start (around line 560: def get_collection_name)
    pos_col_name = source_text.find("    def get_collection_name(")
    if pos_col_name == -1:
        raise ValueError("Could not find get_collection_name")

    domain_methods = source_text[pos_col_name:]

    # Replace verify_connection in domain_methods
    verify_conn_old = """    def verify_connection(self) -> Tuple[bool, str]:
        \"\"\"Executes a non-destructive lightweight read to verify live Firestore connectivity.\"\"\"
        if self.use_mock or self.client is None:
            return False, "Firestore client is running in mock mode (not connected to Cloud Firestore)."
        try:
            list(self.client.collection("settings").limit(1).stream())
            return True, f"Connected to Cloud Firestore (project={self.project_id}, auth={self.auth_source})"
        except Exception as exc:
            return False, f"Firestore connectivity check failed ({type(exc).__name__}): {exc}\""""

    verify_conn_new = """    def verify_connection(self) -> Tuple[bool, str]:
        \"\"\"Executes a lightweight read to verify live SQLite connectivity.\"\"\"
        try:
            with self.db.get_connection() as conn:
                row = conn.execute("SELECT 1;").fetchone()
                if row and row[0] == 1:
                    return True, "SQLite database active (WAL mode). In-memory cache synchronized."
            return False, "SQLite read query returned invalid response."
        except Exception as exc:
            return False, f"SQLite connectivity check failed ({type(exc).__name__}): {exc}\""""

    if verify_conn_old in domain_methods:
        domain_methods = domain_methods.replace(verify_conn_old, verify_conn_new)
    else:
        print("Note: verify_conn_old exact match not found, looking for substring...")
        pos_v = domain_methods.find("def verify_connection(self)")
        pos_v_end = domain_methods.find("\n    @staticmethod\n    def _evaluate_webhook_claim", pos_v)
        domain_methods = domain_methods[:pos_v] + verify_conn_new.strip() + "\n\n" + domain_methods[pos_v_end:]

    sqlite_header = '''"""
PlayOrderBot SQLite Repository & In-Memory Persistence Layer.
100% Self-Contained, Zero Firebase Dependencies, WAL Mode Persistence.

Provides transactional and idempotent data access for:
- Users (telegram_id, profile, language, preferences)
- Balances (available_paisa, reserved_paisa, lifetime stats, GPC/Coupon counts)
- Orders (normalized order IDs, tokens, verification metadata, financial status)
- Ledger Transactions (append-only immutable accounting entries)
- Withdrawals (FIFO queue, payout reservations, payment references)
- Payment Methods (bKash, Nagad, Cellfin, Bank, Binance)
- Settings (configurable thresholds, rates, system flags)
- Support Records & Disputes
- Audit Logs
"""

import base64
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
import logging
import os
from pathlib import Path
import random
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
import uuid
import sqlite3

from app.database.daos.ledger_dao import LedgerDAO
from app.database.daos.audit_dao import AuditDAO
from app.database.daos.balance_dao import BalanceDAO
from app.database.daos.settings_dao import SettingsDAO
from app.database.daos.payment_method_dao import PaymentMethodDAO
from app.database.daos.broadcast_dao import BroadcastDAO
from app.database.daos.admin_dao import AdminDAO
from app.database.base_repository import BaseRepository, is_quota_exceeded_error
from app.database.connection import Database

logger = logging.getLogger("PlayOrderBot.SQLite")

firestore = None
Client = Any
Transaction = Any
transactional = lambda f: f
HAS_FIRESTORE = False
HAS_FIREBASE_ADMIN = False


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _to_utc_datetime(val: Any) -> Optional[datetime]:
    """Converts string or datetime into timezone-aware UTC datetime."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    s = str(val).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _add_price(cur_val: Any, add_val: Any) -> Any:
    try:
        d_cur = Decimal(str(cur_val if cur_val is not None else 0))
        d_add = Decimal(str(add_val if add_val is not None else 0))
        res = d_cur + d_add
        if res == res.to_integral():
            return int(res)
        return float(res)
    except Exception:
        return 0


def _to_safe_float(val: Any, default: float = 0.0) -> float:
    """Safely converts arbitrary values to float."""
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        cleaned = val.strip().replace("$", "").replace("৳", "").replace(",", "").strip()
        try:
            return float(cleaned)
        except (ValueError, TypeError):
            return default
    if isinstance(val, dict):
        for subk in ("amount", "value", "price", "micros", "priceAmountMicros"):
            if subk in val:
                sub_val = _to_safe_float(val[subk], default)
                if "micros" in subk.lower():
                    return sub_val / 1_000_000.0
                return sub_val
    return default


def _sub_price(cur_val: Any, sub_val: Any) -> Any:
    try:
        d_cur = Decimal(str(cur_val if cur_val is not None else 0))
        d_sub = Decimal(str(sub_val if sub_val is not None else 0))
        res = max(Decimal(0), d_cur - d_sub)
        if res == res.to_integral():
            return int(res)
        return float(res)
    except Exception:
        return cur_val


class AutoPersistDoc(dict):
    """
    Transparent dictionary proxy for document-level data.
    Any assignment or in-place update automatically writes to the SQLite kv_store.
    """

    def __init__(self, repo: Any, collection: str, doc_id: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._repo = repo
        self._collection = collection
        self._doc_id = str(doc_id)
        for k, v in list(self.items()):
            if isinstance(v, dict) and not isinstance(v, _AutoPersistSubDict):
                super().__setitem__(k, _AutoPersistSubDict(self, v))

    def _persist(self) -> None:
        if self._repo is not None and hasattr(self._repo, "_persist_doc"):
            self._repo._persist_doc(self._collection, self._doc_id, dict(self))

    def __setitem__(self, key: Any, value: Any) -> None:
        if isinstance(value, dict) and not isinstance(value, _AutoPersistSubDict):
            value = _AutoPersistSubDict(self, value)
        super().__setitem__(key, value)
        self._persist()

    def __delitem__(self, key: Any) -> None:
        super().__delitem__(key)
        self._persist()

    def update(self, *args, **kwargs) -> None:
        for k, v in dict(*args, **kwargs).items():
            if isinstance(v, dict) and not isinstance(v, _AutoPersistSubDict):
                v = _AutoPersistSubDict(self, v)
            super().__setitem__(k, v)
        self._persist()

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key not in self:
            if isinstance(default, dict) and not isinstance(default, _AutoPersistSubDict):
                default = _AutoPersistSubDict(self, default)
            res = super().setdefault(key, default)
            self._persist()
            return res
        return super().setdefault(key, default)

    def pop(self, key: Any, *args) -> Any:
        res = super().pop(key, *args)
        self._persist()
        return res


class _AutoPersistSubDict(dict):
    """Nested sub-dictionary that forwards mutation events to the parent document."""

    def __init__(self, parent_doc: Any, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._parent_doc = parent_doc
        for k, v in list(self.items()):
            if isinstance(v, dict) and not isinstance(v, _AutoPersistSubDict):
                super().__setitem__(k, _AutoPersistSubDict(self._parent_doc, v))

    def _persist(self) -> None:
        if self._parent_doc is not None:
            self._parent_doc._persist()

    def __setitem__(self, key: Any, value: Any) -> None:
        if isinstance(value, dict) and not isinstance(value, _AutoPersistSubDict):
            value = _AutoPersistSubDict(self._parent_doc, value)
        super().__setitem__(key, value)
        self._persist()

    def __delitem__(self, key: Any) -> None:
        super().__delitem__(key)
        self._persist()

    def update(self, *args, **kwargs) -> None:
        for k, v in dict(*args, **kwargs).items():
            if isinstance(v, dict) and not isinstance(v, _AutoPersistSubDict):
                v = _AutoPersistSubDict(self._parent_doc, v)
            super().__setitem__(k, v)
        self._persist()

    def pop(self, key: Any, *args) -> Any:
        res = super().pop(key, *args)
        self._persist()
        return res


class AutoPersistCollection(dict):
    """
    Transparent dictionary proxy for a collection of documents.
    Mutations and additions automatically persist to SQLite kv_store.
    """

    def __init__(self, repo: Any, collection: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._repo = repo
        self._collection = collection

    def __setitem__(self, doc_id: Any, doc_data: Any) -> None:
        doc_id_str = str(doc_id)
        if isinstance(doc_data, dict) and not isinstance(doc_data, AutoPersistDoc):
            doc_data = AutoPersistDoc(self._repo, self._collection, doc_id_str, doc_data)
        super().__setitem__(doc_id_str, doc_data)
        if self._repo is not None and hasattr(self._repo, "_persist_doc"):
            self._repo._persist_doc(self._collection, doc_id_str, dict(doc_data))

    def __delitem__(self, doc_id: Any) -> None:
        doc_id_str = str(doc_id)
        super().__delitem__(doc_id_str)
        if self._repo is not None and hasattr(self._repo, "_delete_doc"):
            self._repo._delete_doc(self._collection, doc_id_str)

    def pop(self, doc_id: Any, *args) -> Any:
        doc_id_str = str(doc_id)
        res = super().pop(doc_id_str, *args)
        if self._repo is not None and hasattr(self._repo, "_delete_doc"):
            self._repo._delete_doc(self._collection, doc_id_str)
        return res

    def clear(self) -> None:
        super().clear()
        if self._repo is not None and hasattr(self._repo, "_clear_collection"):
            self._repo._clear_collection(self._collection)


class _MockDocSnapshot:
    def __init__(self, doc_id: str, data: Optional[Dict[str, Any]]):
        self.id = str(doc_id)
        self._data = dict(data) if data is not None else None
        self.exists = data is not None

    def to_dict(self) -> Optional[Dict[str, Any]]:
        return dict(self._data) if self._data is not None else None

    def get(self, field: str, default: Any = None) -> Any:
        if not self._data:
            return default
        return self._data.get(field, default)


class _MockDocRef:
    def __init__(self, repo: Any, col: str, doc_id: str):
        self._repo = repo
        self._col = col
        self.id = str(doc_id)

    def get(self) -> _MockDocSnapshot:
        col_data = self._repo._mock_data.get(self._col, {})
        data = col_data.get(self.id)
        return _MockDocSnapshot(self.id, data)

    def set(self, data: Dict[str, Any], merge: bool = False) -> None:
        col_data = self._repo._mock_data.setdefault(self._col, AutoPersistCollection(self._repo, self._col))
        if merge and self.id in col_data:
            col_data[self.id].update(data)
        else:
            col_data[self.id] = data

    def update(self, data: Dict[str, Any]) -> None:
        col_data = self._repo._mock_data.setdefault(self._col, AutoPersistCollection(self._repo, self._col))
        if self.id in col_data:
            col_data[self.id].update(data)
        else:
            col_data[self.id] = data

    def delete(self) -> None:
        col_data = self._repo._mock_data.get(self._col)
        if col_data and self.id in col_data:
            del col_data[self.id]


class _MockQuery:
    def __init__(self, repo: Any, col: str, filters=None, order_by_fields=None, limit_val=None):
        self._repo = repo
        self._col = col
        self._filters = list(filters) if filters else []
        self._order_by = list(order_by_fields) if order_by_fields else []
        self._limit = limit_val

    def where(self, field: str, op: str, val: Any) -> "_MockQuery":
        new_filters = self._filters + [(field, op, val)]
        return _MockQuery(self._repo, self._col, new_filters, self._order_by, self._limit)

    def order_by(self, field: str, direction: str = "ASCENDING") -> "_MockQuery":
        new_order = self._order_by + [(field, direction)]
        return _MockQuery(self._repo, self._col, self._filters, new_order, self._limit)

    def limit(self, n: int) -> "_MockQuery":
        return _MockQuery(self._repo, self._col, self._filters, self._order_by, n)

    def stream(self):
        col_data = self._repo._mock_data.get(self._col, {})
        results = []
        for doc_id, doc in col_data.items():
            match = True
            for field, op, val in self._filters:
                doc_val = doc.get(field)
                if op == "==":
                    if str(doc_val) != str(val) and doc_val != val:
                        match = False
                        break
                elif op == "!=":
                    if doc_val == val:
                        match = False
                        break
                elif op == "in":
                    if doc_val not in val:
                        match = False
                        break
                elif op == ">":
                    if not (doc_val is not None and doc_val > val):
                        match = False
                        break
                elif op == ">=":
                    if not (doc_val is not None and doc_val >= val):
                        match = False
                        break
                elif op == "<":
                    if not (doc_val is not None and doc_val < val):
                        match = False
                        break
                elif op == "<=":
                    if not (doc_val is not None and doc_val <= val):
                        match = False
                        break
            if match:
                results.append(_MockDocSnapshot(doc_id, doc))

        for field, direction in self._order_by:
            rev = direction in ("DESCENDING", "desc")
            results.sort(key=lambda s: s._data.get(field) or "", reverse=rev)

        if self._limit is not None:
            results = results[:self._limit]
        return iter(results)

    def get(self):
        return list(self.stream())

    def count(self):
        class _CountResult:
            def __init__(self, n):
                self.value = n

        class _CountQuery:
            def __init__(self, q):
                self.q = q

            def get(self):
                return [[_CountResult(len(list(self.q.stream())))]]

        return _CountQuery(self)


class _MockCollectionProxy:
    def __init__(self, repo: Any, col: str):
        self._repo = repo
        self._col = col

    def document(self, doc_id: str) -> _MockDocRef:
        return _MockDocRef(self._repo, self._col, str(doc_id))

    def stream(self):
        return _MockQuery(self._repo, self._col).stream()

    def where(self, field: str, op: str, val: Any) -> _MockQuery:
        return _MockQuery(self._repo, self._col).where(field, op, val)

    def order_by(self, field: str, direction: str = "ASCENDING") -> _MockQuery:
        return _MockQuery(self._repo, self._col).order_by(field, direction)

    def limit(self, n: int) -> _MockQuery:
        return _MockQuery(self._repo, self._col).limit(n)

    def count(self):
        return _MockQuery(self._repo, self._col).count()

    def add(self, data: Dict[str, Any]) -> Tuple[Any, _MockDocRef]:
        doc_id = str(uuid.uuid4())
        ref = self.document(doc_id)
        ref.set(data)
        return None, ref


class _MockFirestoreClient:
    """Mock Firestore client providing .collection() access against SQLite/in-memory cache."""

    def __init__(self, repo: Any):
        self._repo = repo

    def collection(self, name: str, *args, **kwargs) -> _MockCollectionProxy:
        resolved = self._repo.get_collection_name(name) if hasattr(self._repo, "get_collection_name") else name
        return _MockCollectionProxy(self._repo, resolved)

    def batch(self):
        class _MockBatch:
            def __init__(self):
                self.ops = []

            def set(self, ref, data, **kw):
                self.ops.append(lambda: ref.set(data, **kw))

            def update(self, ref, data, **kw):
                self.ops.append(lambda: ref.update(data, **kw))

            def delete(self, ref):
                self.ops.append(lambda: ref.delete())

            def commit(self):
                for op in self.ops:
                    op()

        return _MockBatch()


class SQLiteRepository(BaseRepository):
    """
    Production SQLite & In-Memory Repository with WAL mode persistence,
    idempotency protection, and zero external Firebase cloud dependencies.
    """

    ORDERS_CACHE_TTL: float = 30.0
    WITHDRAWALS_CACHE_TTL: float = 30.0
    USERS_CACHE_TTL: float = 30.0
    DISPUTES_CACHE_TTL: float = 30.0
    USER_PROFILE_CACHE_TTL: float = 30.0

    _orders_cache: Dict[str, Any] = {"docs": None, "timestamp": 0.0}
    _withdrawals_cache: Dict[str, Any] = {"docs": None, "timestamp": 0.0}
    _users_cache: Dict[str, Any] = {"docs": None, "timestamp": 0.0}
    _disputes_cache: Dict[str, Any] = {"docs": None, "timestamp": 0.0}
    _user_profile_cache: Dict[int, Dict[str, Any]] = {}
    _repo_cache_lock = threading.Lock()

    @classmethod
    def invalidate_orders_cache(cls) -> None:
        with cls._repo_cache_lock:
            cls._orders_cache["docs"] = None
            cls._orders_cache["timestamp"] = 0.0
            cls._disputes_cache["docs"] = None
            cls._disputes_cache["timestamp"] = 0.0

    @classmethod
    def invalidate_withdrawals_cache(cls) -> None:
        with cls._repo_cache_lock:
            cls._withdrawals_cache["docs"] = None
            cls._withdrawals_cache["timestamp"] = 0.0

    @classmethod
    def invalidate_users_cache(cls, telegram_id: Optional[int] = None) -> None:
        with cls._repo_cache_lock:
            cls._users_cache["docs"] = None
            cls._users_cache["timestamp"] = 0.0
            if telegram_id is not None:
                try:
                    cls._user_profile_cache.pop(int(telegram_id), None)
                except Exception:
                    pass
            else:
                cls._user_profile_cache.clear()

    @classmethod
    def invalidate_disputes_cache(cls) -> None:
        with cls._repo_cache_lock:
            cls._disputes_cache["docs"] = None
            cls._disputes_cache["timestamp"] = 0.0

    @classmethod
    def invalidate_all_caches(cls) -> None:
        with cls._repo_cache_lock:
            cls._orders_cache["docs"] = None
            cls._orders_cache["timestamp"] = 0.0
            cls._withdrawals_cache["docs"] = None
            cls._withdrawals_cache["timestamp"] = 0.0
            cls._users_cache["docs"] = None
            cls._users_cache["timestamp"] = 0.0
            cls._disputes_cache["docs"] = None
            cls._disputes_cache["timestamp"] = 0.0
            cls._user_profile_cache.clear()
            PaymentMethodDAO.invalidate_cache()
            SettingsDAO.invalidate_cache()

    def invalidate_cache(self, entity: Optional[str] = None) -> None:
        if entity == "orders":
            self.invalidate_orders_cache()
        elif entity == "withdrawals":
            self.invalidate_withdrawals_cache()
        elif entity == "users":
            self.invalidate_users_cache()
        elif entity == "disputes":
            self.invalidate_disputes_cache()
        else:
            self.invalidate_all_caches()

    def __init__(
        self,
        db_path: Optional[Union[str, Path]] = None,
        config: Optional[Any] = None,
        collection_prefix: Optional[str] = None,
        collection_resolver: Optional[Callable[[str], str]] = None,
        custom_collection_names: Optional[Dict[str, str]] = None,
        project_id: Optional[str] = None,
        emulator_host: Optional[str] = None,
        use_mock: bool = False,
        credentials: Optional[Any] = None,
        strict: Optional[bool] = None,
        **kwargs: Any,
    ) -> None:
        self.use_mock = use_mock
        if db_path is not None:
            self.db_path = Path(db_path)
            self.db = Database(self.db_path)
            self._persist_enabled = True
        elif not use_mock:
            explicit_path = (
                (getattr(config, "database_path", None) if config else None)
                or os.getenv("DATABASE_PATH")
                or "data/playorderbot.sqlite"
            )
            self.db_path = Path(explicit_path)
            self.db = Database(self.db_path)
            self._persist_enabled = True
        else:
            self.db_path = Path("data/playorderbot.sqlite")
            self.db = Database(self.db_path)
            self._persist_enabled = False

        self.project_id = project_id or "sqlite-local"
        self.emulator_host = None
        self.auth_source = "mock" if use_mock else "sqlite_wal"
        self.config = config
        self._custom_collection_names = custom_collection_names or {}
        self._collection_prefix = (
            collection_prefix
            if collection_prefix is not None
            else (
                getattr(self.config, "collection_prefix", None)
                or os.getenv("FIRESTORE_COLLECTION_PREFIX", "").strip()
            )
        )
        self.collection_resolver = collection_resolver

        base_collections = [
            "users",
            "balances",
            "orders",
            "ledger_transactions",
            "withdrawals",
            "payment_methods",
            "settings",
            "system_payment_methods",
            "broadcast_campaigns",
            "admin_accounts",
            "support_records",
            "disputes",
            "admin_notes",
            "audit_logs",
            "bot_state",
            "webhook_updates",
            "admin_sessions",
            "admin_recovery_codes",
        ]
        self._mock_data: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for col in base_collections:
            self._mock_data[col] = AutoPersistCollection(self, col)
            resolved = self.get_collection_name(col)
            if resolved != col:
                self._mock_data[resolved] = self._mock_data[col]

        self._mock_transactions_lock = False
        self._mock_lock = threading.RLock()

        # Hydrate from SQLite kv_store if persistence is active
        if self._persist_enabled:
            self._load_from_sqlite()

        self.client = _MockFirestoreClient(self)
        self.firebase_app = None

        self.ledger_dao = LedgerDAO(
            client=self.client,
            collection_resolver=self.get_collection_name,
            mock_storage=self._mock_data.get("ledger_transactions"),
            config=self.config,
        )
        self.audit_dao = AuditDAO(
            client=self.client,
            collection_resolver=self.get_collection_name,
            mock_storage=self._mock_data.get("audit_logs"),
            config=self.config,
        )
        self.balance_dao = BalanceDAO(
            client=self.client,
            collection_resolver=self.get_collection_name,
            mock_storage=self._mock_data.get("balances"),
            config=self.config,
        )
        self.settings_dao = SettingsDAO(
            client=self.client,
            collection_resolver=self.get_collection_name,
            mock_storage=self._mock_data.get("settings"),
            config=self.config,
        )
        self.payment_method_dao = PaymentMethodDAO(
            client=self.client,
            collection_resolver=self.get_collection_name,
            mock_storage=self._mock_data.get("system_payment_methods"),
            config=self.config,
        )
        self.broadcast_dao = BroadcastDAO(
            client=self.client,
            collection_resolver=self.get_collection_name,
            mock_storage=self._mock_data.get("broadcast_campaigns"),
        )
        self.admin_dao = AdminDAO(
            client=self.client,
            collection_resolver=self.get_collection_name,
            mock_storage=self._mock_data.get("admin_accounts"),
        )
        logger.info(
            "Initialized SQLiteRepository for PlayOrderBot (path=%s, WAL mode active)",
            self.db_path,
        )

    def _persist_doc(self, collection: str, doc_id: str, data: Dict[str, Any]) -> None:
        """Persists a document to the SQLite kv_store table safely."""
        if not self._persist_enabled:
            return
        try:
            now_str = _get_utc_now_str()
            serialized = json.dumps(data, default=str)
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO kv_store (collection, doc_id, data_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(collection, doc_id) DO UPDATE SET
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (collection, str(doc_id), serialized, now_str),
                )
        except Exception as exc:
            logger.error("Failed to persist doc [%s/%s] to SQLite kv_store: %s", collection, doc_id, exc)

    def _delete_doc(self, collection: str, doc_id: str) -> None:
        """Deletes a document from the SQLite kv_store table."""
        if not self._persist_enabled:
            return
        try:
            with self.db.transaction() as conn:
                conn.execute(
                    "DELETE FROM kv_store WHERE collection = ? AND doc_id = ?",
                    (collection, str(doc_id)),
                )
        except Exception as exc:
            logger.error("Failed to delete doc [%s/%s] from SQLite kv_store: %s", collection, doc_id, exc)

    def _clear_collection(self, collection: str) -> None:
        """Deletes all documents for a collection from SQLite kv_store."""
        if not self._persist_enabled:
            return
        try:
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM kv_store WHERE collection = ?", (collection,))
        except Exception as exc:
            logger.error("Failed to clear collection [%s] from SQLite kv_store: %s", collection, exc)

    def _load_from_sqlite(self) -> None:
        """Loads all documents from SQLite kv_store into in-memory collections."""
        try:
            with self.db.get_connection() as conn:
                cursor = conn.execute("SELECT collection, doc_id, data_json FROM kv_store")
                for row in cursor.fetchall():
                    col = row["collection"]
                    doc_id = str(row["doc_id"])
                    try:
                        data = json.loads(row["data_json"])
                    except Exception:
                        data = {}
                    if col not in self._mock_data:
                        self._mock_data[col] = AutoPersistCollection(self, col)
                    self._mock_data[col][doc_id] = AutoPersistDoc(self, col, doc_id, data)
        except Exception as exc:
            logger.warning("Failed to hydrate kv_store from SQLite: %s", exc)

'''

    full_text = sqlite_header + domain_methods + "\n\nFirestoreRepository = SQLiteRepository\n"
    target_path.write_text(full_text, encoding="utf-8")
    print(f"Successfully generated {target_path} ({len(full_text.splitlines())} lines)")

if __name__ == "__main__":
    main()
