"""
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

class _LocalFirestoreQuery:
    ASCENDING = "ASCENDING"
    DESCENDING = "DESCENDING"


class _LocalFirestoreModule:
    Query = _LocalFirestoreQuery
    SERVER_TIMESTAMP = "SERVER_TIMESTAMP"
    transactional = staticmethod(lambda f: f)


firestore = _LocalFirestoreModule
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


def _parse_service_account_json_env(raw_val: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Parses inline JSON or base64-encoded service account JSON safely."""
    cleaned = raw_val.strip()
    if not cleaned:
        return None, ""
    if not cleaned.startswith("{"):
        try:
            decoded = base64.b64decode(cleaned).decode("utf-8").strip()
            if decoded.startswith("{"):
                cleaned = decoded
        except Exception:
            pass
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict) and (parsed.get("type") == "service_account" or "private_key" in parsed):
            if isinstance(parsed.get("private_key"), str):
                parsed["private_key"] = parsed["private_key"].replace("\\n", "\n")
            return parsed, "json_env"
    except Exception:
        pass
    return None, ""


def _resolve_firestore_credentials() -> Tuple[Optional[Any], Optional[str], str]:
    """Resolves credentials safely delegating to firestore_repo compatibility layer."""
    from app.database import firestore_repo
    return firestore_repo._resolve_firestore_credentials()


class _PrefixedFirestoreClient:
    """Transparent proxy around Firestore client applying collection prefixing."""

    def __init__(self, real_client: Any, resolver: Callable[[str], str]) -> None:
        object.__setattr__(self, "_real_client", real_client)
        object.__setattr__(self, "_resolver", resolver)

    def collection(self, name: str, *args: Any, **kwargs: Any) -> Any:
        resolved = self._resolver(name)
        return self._real_client.collection(resolved, *args, **kwargs)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._real_client, item)

    def __setattr__(self, key: str, value: Any) -> None:
        setattr(self._real_client, key, value)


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
        if self._repo is not None and getattr(self._repo, "_persist_enabled", False):
            logger.warning(
                "Blocked AutoPersistCollection.clear(%s) under Permanent Zero Data Deletion Policy.",
                self._collection,
            )
            return
        super().clear()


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

    def get(self, **kwargs: Any) -> _MockDocSnapshot:
        if (
            self._col in ("balances", "orders", "ledger_transactions", "withdrawals", "users")
            and hasattr(self._repo, "_read_fresh_doc")
        ):
            fresh = self._repo._read_fresh_doc(self._col, self.id)
            if fresh is not None:
                return _MockDocSnapshot(self.id, fresh)
        col_data = self._repo._mock_data.get(self._col, {})
        data = col_data.get(self.id)
        return _MockDocSnapshot(self.id, data)

    def set(self, data: Dict[str, Any], merge: bool = False, **kwargs: Any) -> None:
        col_data = self._repo._mock_data.setdefault(self._col, AutoPersistCollection(self._repo, self._col))
        if merge and self.id in col_data:
            col_data[self.id].update(data)
        else:
            col_data[self.id] = data

    def update(self, data: Dict[str, Any], **kwargs: Any) -> None:
        col_data = self._repo._mock_data.setdefault(self._col, AutoPersistCollection(self._repo, self._col))
        if self.id in col_data:
            col_data[self.id].update(data)
        else:
            col_data[self.id] = data

    def delete(self, **kwargs: Any) -> None:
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

    def transaction(self):
        class _MockTransaction:
            def get(self, ref):
                return ref.get()

            def set(self, ref, data, **kw):
                return ref.set(data, **kw)

            def update(self, ref, data, **kw):
                return ref.update(data, **kw)

            def delete(self, ref):
                return ref.delete()

        return _MockTransaction()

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

    ORDERS_CACHE_TTL: float = 2.0
    WITHDRAWALS_CACHE_TTL: float = 2.0
    USERS_CACHE_TTL: float = 2.0
    DISPUTES_CACHE_TTL: float = 2.0
    USER_PROFILE_CACHE_TTL: float = 1.0

    _orders_cache: Dict[str, Any] = {"docs": None, "timestamp": 0.0}
    _withdrawals_cache: Dict[str, Any] = {"docs": None, "timestamp": 0.0}
    _ttl_cache_epoch: int = 0
    _users_cache: Dict[str, Any] = {"docs": None, "timestamp": 0.0}
    _disputes_cache: Dict[str, Any] = {"docs": None, "timestamp": 0.0}
    _user_profile_cache: Dict[int, Dict[str, Any]] = {}
    _repo_cache_lock = threading.Lock()

    @staticmethod
    def _clear_all_read_caches() -> None:
        try:
            from app.services.admin_dashboard_service import clear_dashboard_cache
            clear_dashboard_cache()
        except Exception:
            pass

    @classmethod
    def invalidate_orders_cache(cls) -> None:
        with cls._repo_cache_lock:
            cls._orders_cache["docs"] = None
            cls._orders_cache["timestamp"] = 0.0
            cls._disputes_cache["docs"] = None
            cls._disputes_cache["timestamp"] = 0.0
        cls._clear_all_read_caches()
        cls._ttl_cache_epoch += 1
        try:
            from app.services.ledger_service import LedgerService
            LedgerService.invalidate_balance_cache()
        except Exception:
            pass

    @classmethod
    def invalidate_order_cache(cls) -> None:
        cls.invalidate_orders_cache()

    @classmethod
    def invalidate_withdrawals_cache(cls) -> None:
        with cls._repo_cache_lock:
            cls._withdrawals_cache["docs"] = None
            cls._withdrawals_cache["timestamp"] = 0.0
        cls._clear_all_read_caches()
        cls._ttl_cache_epoch += 1
        try:
            from app.services.ledger_service import LedgerService
            LedgerService.invalidate_balance_cache()
        except Exception:
            pass

    @classmethod
    def invalidate_withdrawal_cache(cls) -> None:
        cls.invalidate_withdrawals_cache()

    @classmethod
    def invalidate_users_cache(cls, telegram_id: Optional[Any] = None) -> None:
        with cls._repo_cache_lock:
            cls._users_cache["docs"] = None
            cls._users_cache["timestamp"] = 0.0
            if telegram_id is not None:
                cls._user_profile_cache.pop(str(telegram_id), None)
                try:
                    cls._user_profile_cache.pop(int(str(telegram_id).strip()), None)
                except (ValueError, TypeError):
                    pass
            else:
                cls._user_profile_cache.clear()
        cls._clear_all_read_caches()
        cls._ttl_cache_epoch += 1
        try:
            from app.services.ledger_service import LedgerService
            LedgerService.invalidate_balance_cache()
        except Exception:
            pass

    @classmethod
    def invalidate_user_cache(cls, telegram_id: Optional[int] = None) -> None:
        cls.invalidate_users_cache(telegram_id)

    @classmethod
    def invalidate_disputes_cache(cls) -> None:
        with cls._repo_cache_lock:
            cls._disputes_cache["docs"] = None
            cls._disputes_cache["timestamp"] = 0.0

    @classmethod
    def invalidate_dispute_cache(cls) -> None:
        cls.invalidate_disputes_cache()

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
        use_mock: bool = True,
        credentials: Optional[Any] = None,
        strict: Optional[bool] = None,
        **kwargs: Any,
    ) -> None:
        env_use_firestore = os.getenv("USE_FIRESTORE", "").lower() in ("true", "1", "yes")
        env_allow_mock = os.getenv("FIRESTORE_ALLOW_MOCK", "").lower() in ("true", "1", "yes")
        if env_use_firestore and not env_allow_mock and use_mock:
            use_mock = False

        self.use_mock = use_mock
        if db_path is not None:
            self.db_path = Path(db_path)
            self._persist_enabled = True
        elif not use_mock:
            explicit_path = (
                (getattr(config, "database_path", None) if config else None)
                or os.getenv("DATABASE_PATH", "").strip()
                or os.getenv("SQLITE_DB_PATH", "").strip()
            )
            if not explicit_path:
                db_cand = Path("data/playorderbot.db")
                sq_cand = Path("data/playorderbot.sqlite")
                if db_cand.exists() and db_cand.stat().st_size > 0:
                    explicit_path = str(db_cand)
                else:
                    explicit_path = str(sq_cand)
            self.db_path = Path(explicit_path)
            self._persist_enabled = True
        else:
            self.db_path = Path("data/playorderbot.sqlite")
            self._persist_enabled = False

        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            if not os.access(self.db_path.parent, os.W_OK):
                raise PermissionError(f"Directory not writable: {self.db_path.parent}")
            self.db = Database(self.db_path)
        except OSError as db_perm_exc:
            import tempfile
            fallback_dir = Path(tempfile.gettempdir()) / "playorderbot_data"
            fallback_dir.mkdir(parents=True, exist_ok=True)
            fallback_path = fallback_dir / self.db_path.name
            logger.warning(
                "SQLite path %s not writable (%s); falling back to %s",
                self.db_path,
                db_perm_exc,
                fallback_path,
            )
            self.db_path = fallback_path
            self.db = Database(self.db_path)

        explicit_project = project_id or os.getenv("FIREBASE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT") or "sqlite-local"
        self.project_id = explicit_project
        if os.getenv("USE_FIRESTORE", "").lower() in ("true", "1", "yes") and os.getenv("FIRESTORE_ALLOW_MOCK", "").lower() not in ("true", "1", "yes") and not self.use_mock:
            try:
                _resolve_firestore_credentials()
            except Exception as exc:
                raise RuntimeError(f"Strict connection failed for project '{self.project_id}': {exc}") from exc
        if strict and not self.use_mock and os.getenv("USE_FIRESTORE", "").lower() in ("true", "1", "yes") and os.getenv("FIRESTORE_ALLOW_MOCK", "").lower() not in ("true", "1", "yes"):
            raise RuntimeError(f"Strict connection failed for project '{self.project_id}'")
        self.emulator_host = emulator_host
        if emulator_host:
            self.use_mock = False
            self.auth_source = "emulator"
            class _DummyFirebaseApp:
                pass
            self.firebase_app = _DummyFirebaseApp()
        else:
            self.auth_source = "mock" if self.use_mock else "sqlite_wal"
            self.firebase_app = None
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
            "ledger_balances",
            "orders",
            "ledger_transactions",
            "withdrawals",
            "payment_methods",
            "settings",
            "system_payment_methods",
            "video_tutorials",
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

        # Hydrate from SQLite kv_store if persistence enabled
        if self._persist_enabled:
            self._migrate_from_sibling_db_if_empty()
            self._load_from_sqlite()

        self.client = _MockFirestoreClient(self)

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

    def _read_fresh_doc(self, collection: str, doc_id: str) -> Optional[Dict[str, Any]]:
        """Reads the latest committed document directly from SQLite kv_store to prevent cross-worker/instance RAM staleness."""
        if not self._persist_enabled or getattr(self, "db", None) is None:
            return None
        for attempt in range(3):
            try:
                with self.db.get_connection() as conn:
                    row = conn.execute(
                        "SELECT data_json FROM kv_store WHERE collection = ? AND doc_id = ? LIMIT 1;",
                        (collection, str(doc_id)),
                    ).fetchone()
                if not row:
                    return None
                raw_json = row["data_json"] if hasattr(row, "keys") else row[0]
                parsed = json.loads(raw_json)
                if isinstance(parsed, dict):
                    col_map = self._mock_data.get(collection)
                    if isinstance(col_map, AutoPersistCollection):
                        dict.__setitem__(col_map, str(doc_id), AutoPersistDoc(self, collection, str(doc_id), parsed))
                    elif isinstance(col_map, dict):
                        col_map[str(doc_id)] = dict(parsed)
                    return dict(parsed)
                return None
            except sqlite3.OperationalError as op_exc:
                msg = str(op_exc).lower()
                if ("locked" in msg or "busy" in msg) and attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                return None
            except Exception:
                return None
        return None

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
            return
        # Invalidate 5s TTL collection cache immediately on any write
        try:
            ttl_cache = getattr(self, "_ttl_collection_cache", None)
            if isinstance(ttl_cache, dict):
                ttl_cache.pop(collection, None)
                ttl_cache.pop(f"user_q:{collection}", None)
        except Exception:
            pass
        if not getattr(self, "_suppress_auto_backup", False):
            try:
                from app.services.backup_service import BackupService, CRITICAL_BACKUP_COLLECTIONS
                if collection in CRITICAL_BACKUP_COLLECTIONS:
                    BackupService.schedule_debounced_auto_backup(self, db=getattr(self, "db", None), delay_seconds=10.0)
                _backup_cols = set(CRITICAL_BACKUP_COLLECTIONS) | {
                    "payment_methods",
                    "broadcast_campaigns",
                    "disputes",
                    "refund_notifications",
                    "ledger_balances",
                }
                _doc_str = str(doc_id)
                _is_noisy_setting = collection == "settings" and (
                    _doc_str in {"last_refund_scan_at", "last_refund_reconcile_at"}
                    or _doc_str.startswith("user_pdf_last_date:")
                )
                if collection in _backup_cols and not _is_noisy_setting:
                    try:
                        from app.services.db_backup_sync import mark_db_dirty
                        mark_db_dirty(db_path=getattr(self, "db_path", None), reason=f"write:{collection}")
                    except Exception:
                        pass
            except Exception:
                pass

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
            if not getattr(self, "_suppress_auto_backup", False):
                try:
                    from app.services.backup_service import CRITICAL_BACKUP_COLLECTIONS
                    _backup_cols = set(CRITICAL_BACKUP_COLLECTIONS) | {
                        "payment_methods",
                        "broadcast_campaigns",
                        "disputes",
                        "refund_notifications",
                        "ledger_balances",
                    }
                    if collection in _backup_cols:
                        from app.services.db_backup_sync import mark_db_dirty
                        mark_db_dirty(db_path=getattr(self, "db_path", None), reason=f"delete:{collection}")
                except Exception:
                    pass
        except Exception as exc:
            logger.error("Failed to delete doc [%s/%s] from SQLite kv_store: %s", collection, doc_id, exc)

    def checkpoint_wal(self, mode: str = "TRUNCATE") -> None:
        """Flushes pending WAL frames safely to the primary SQLite database file."""
        if getattr(self, "db", None) is not None and hasattr(self.db, "checkpoint_wal"):
            self.db.checkpoint_wal(mode)

    def _migrate_from_sibling_db_if_empty(self) -> None:
        """
        Non-destructively imports kv_store and settings from a sibling legacy database file
        (playorderbot.db <-> playorderbot.sqlite) if the active kv_store is empty.
        Never deletes, clears, or modifies the sibling source file.
        """
        if not self._persist_enabled or self.db is None:
            return
        try:
            with self.db.get_connection() as conn:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM kv_store").fetchone()
                if row and int(row["cnt"]) > 0:
                    return
        except Exception:
            return

        sibling_name = (
            "playorderbot.db"
            if self.db_path.name == "playorderbot.sqlite"
            else ("playorderbot.sqlite" if self.db_path.name == "playorderbot.db" else None)
        )
        if not sibling_name:
            return
        sibling_path = self.db_path.parent / sibling_name
        try:
            if not sibling_path.exists() or sibling_path.stat().st_size == 0:
                return
            src_conn = sqlite3.connect(sibling_path, timeout=5.0)
            src_conn.row_factory = sqlite3.Row
            try:
                kv_rows = src_conn.execute(
                    "SELECT collection, doc_id, data_json, updated_at FROM kv_store"
                ).fetchall()
                settings_rows = []
                try:
                    settings_rows = src_conn.execute(
                        "SELECT key, value, updated_by, updated_at FROM settings"
                    ).fetchall()
                except sqlite3.Error:
                    pass
                if kv_rows or settings_rows:
                    with self.db.transaction() as dst_conn:
                        for r in kv_rows:
                            dst_conn.execute(
                                "INSERT OR IGNORE INTO kv_store (collection, doc_id, data_json, updated_at) VALUES (?, ?, ?, ?)",
                                (r["collection"], r["doc_id"], r["data_json"], r["updated_at"]),
                            )
                        for s in settings_rows:
                            dst_conn.execute(
                                "INSERT OR IGNORE INTO settings (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?)",
                                (s["key"], s["value"], s["updated_by"], s["updated_at"]),
                            )
                    logger.info(
                        "Non-destructively migrated %d kv_store rows and %d settings from %s to %s",
                        len(kv_rows),
                        len(settings_rows),
                        sibling_path,
                        self.db_path,
                    )
            finally:
                src_conn.close()
        except Exception as exc:
            logger.warning("Sibling DB non-destructive migration note: %s", exc)

    def _clear_collection(self, collection: str) -> None:
        """
        Blocked under Permanent Zero Data Deletion Policy when persistence is enabled.
        Persisted SQLite kv_store rows must never be bulk-deleted.
        """
        if self._persist_enabled:
            logger.warning(
                "Blocked _clear_collection(%s) under Permanent Zero Data Deletion Policy.",
                collection,
            )
            return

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

    def get_collection_name(self, base_name: str) -> str:
        """
        Resolves canonical collection name with optional namespace prefix or custom mapping.
        Defaults to base_name if no prefix or mapping is configured.
        """
        if self._custom_collection_names and base_name in self._custom_collection_names:
            return self._custom_collection_names[base_name]
        if self.collection_resolver and callable(self.collection_resolver):
            return self.collection_resolver(base_name)
        if self.config and hasattr(self.config, "get_collection"):
            return self.config.get_collection(base_name)
        if self._collection_prefix:
            return f"{self._collection_prefix}{base_name}"
        return base_name

    def collection(self, base_name: str) -> Any:
        """Convenience accessor returning a CollectionReference for the resolved collection name."""
        if self.client is None:
            raise RuntimeError("Firestore client is not initialized.")
        return self.client.collection(self.get_collection_name(base_name))

    # -------------------------------------------------------------------------
    # USER OPERATIONS
    # -------------------------------------------------------------------------

    def get_or_create_user(
        self,
        telegram_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        referrer_id: Optional[int] = None,
        clear_empty_username: bool = False,
    ) -> Dict[str, Any]:
        """Atomically gets an existing user or creates a new one with a default balance record."""
        tid = int(telegram_id)
        doc_id = str(tid)
        now_str = _get_utc_now_str()

        if not self.use_mock and self.client is not None:
            user_ref = self.client.collection("users").document(doc_id)
            user_doc = user_ref.get()
            if user_doc.exists:
                data = user_doc.to_dict() or {}
                if "id" not in data:
                    data["id"] = int(data.get("telegram_id") or doc_id)
                updates: Dict[str, Any] = {}
                clean_uname = str(username).strip().lstrip("@") if (isinstance(username, str) and username.strip()) else None
                clean_fname = str(first_name).strip() if (isinstance(first_name, str) and first_name.strip()) else None
                if clean_uname is not None:
                    if clean_uname != data.get("username"):
                        updates["username"] = clean_uname
                        data["username"] = clean_uname
                elif clear_empty_username and data.get("username"):
                    updates["username"] = None
                    data["username"] = None
                if clean_fname is not None and (clean_fname != data.get("first_name") or clean_fname != data.get("display_name")):
                    updates["first_name"] = clean_fname
                    updates["display_name"] = clean_fname
                    data["first_name"] = clean_fname
                    data["display_name"] = clean_fname
                if updates:
                    updates["updated_at"] = now_str
                    data["updated_at"] = now_str
                    user_ref.update(updates)
                    try:
                        self.invalidate_users_cache(tid)
                    except Exception:
                        pass
                data["is_new"] = False
                return data

            # Create new user & balance atomically
            valid_ref = int(referrer_id) if (referrer_id and referrer_id != tid) else None
            new_user = {
                "id": tid,
                "telegram_id": tid,
                "username": username,
                "first_name": first_name or f"User_{tid}",
                "language": "en",
                "language_selected": 0,
                "account_status": "ACTIVE",
                "referred_by": valid_ref,
                "default_payment_method": None,
                "default_wallet_number": None,
                "binance_uid": None,
                "binance_username": None,
                "payment_method_setup_completed": 0,
                "created_at": now_str,
                "updated_at": now_str,
            }
            new_balance = {
                "user_id": tid,
                "telegram_id": tid,
                "available_paisa": 0,
                "reserved_paisa": 0,
                "lifetime_credited_paisa": 0,
                "lifetime_paid_paisa": 0,
                "available_gpc": 0,
                "available_coupon": 0,
                "refunded_gpc": 0,
                "refunded_coupon": 0,
                "updated_at": now_str,
            }
            batch = self.client.batch()
            batch.set(user_ref, new_user)
            balance_ref = self.client.collection("balances").document(doc_id)
            batch.set(balance_ref, new_balance)
            batch.commit()
            result = dict(new_user)
            result["is_new"] = True
            return result

        # Mock / In-Memory Mode (with SQLite kv_store persistence)
        clean_uname = str(username).strip().lstrip("@") if (isinstance(username, str) and username.strip()) else None
        clean_fname = str(first_name).strip() if (isinstance(first_name, str) and first_name.strip()) else None
        users = self._mock_data["users"]
        if doc_id in users:
            u = users[doc_id]
            changed = False
            if clean_uname is not None:
                if u.get("username") != clean_uname:
                    u["username"] = clean_uname
                    changed = True
            elif clear_empty_username and u.get("username"):
                u["username"] = None
                changed = True
            if clean_fname is not None and (u.get("first_name") != clean_fname or u.get("display_name") != clean_fname):
                u["first_name"] = clean_fname
                u["display_name"] = clean_fname
                changed = True
            if changed:
                u["updated_at"] = now_str
                if self._persist_enabled:
                    self._persist_doc("users", doc_id, u)
                try:
                    self.invalidate_users_cache(tid)
                except Exception:
                    pass
                try:
                    from app.services.db_backup_sync import mark_db_dirty
                    mark_db_dirty(db_path=getattr(self.db, "db_path", None), reason="user_identity_sync")
                except Exception:
                    pass
            res = dict(u)
            res["is_new"] = False
            return res

        valid_ref = int(referrer_id) if (referrer_id and referrer_id != tid) else None
        new_u = {
            "id": tid,
            "telegram_id": tid,
            "username": username,
            "first_name": first_name or f"User_{tid}",
            "language": "en",
            "language_selected": 0,
            "account_status": "ACTIVE",
            "referred_by": valid_ref,
            "default_payment_method": None,
            "default_wallet_number": None,
            "binance_uid": None,
            "binance_username": None,
            "payment_method_setup_completed": 0,
            "created_at": now_str,
            "updated_at": now_str,
        }
        users[doc_id] = new_u
        self._mock_data["balances"][doc_id] = {
            "user_id": tid,
            "telegram_id": tid,
            "available_paisa": 0,
            "reserved_paisa": 0,
            "lifetime_credited_paisa": 0,
            "lifetime_paid_paisa": 0,
            "available_gpc": 0,
            "available_coupon": 0,
            "refunded_gpc": 0,
            "refunded_coupon": 0,
            "updated_at": now_str,
        }
        res = dict(new_u)
        res["is_new"] = True
        return res

    def get_user_by_telegram_id(self, telegram_id: Union[int, str]) -> Optional[Dict[str, Any]]:
        """Retrieves user profile by Telegram ID or handle with safe short TTL in-memory caching."""
        raw_s = str(telegram_id).strip()
        if not raw_s or raw_s.lower() in ("none", "null"):
            return None
        is_num = raw_s.lstrip("-").isdigit()
        tid: Union[int, str] = int(raw_s) if is_num else raw_s
        doc_id = str(tid)
        now = time.time()
        with self._repo_cache_lock:
            cached = self._user_profile_cache.get(tid)
            if cached and (now - cached.get("timestamp", 0.0)) < self.USER_PROFILE_CACHE_TTL:
                return dict(cached["data"])

        if not self.use_mock and self.client is not None:
            try:
                doc = self.client.collection("users").document(doc_id).get()
                if doc.exists:
                    data = dict(doc.to_dict() or {})
                    if "id" not in data:
                        data["id"] = data.get("telegram_id") or doc_id
                    with self._repo_cache_lock:
                        self._user_profile_cache[tid] = {"data": dict(data), "timestamp": time.time()}
                    return data
                if is_num:
                    q = self.client.collection("users").where("telegram_id", "==", int(tid)).limit(1)
                    for d in q.stream():
                        data = dict(d.to_dict() or {})
                        if "id" not in data:
                            data["id"] = data.get("telegram_id") or doc_id
                        with self._repo_cache_lock:
                            self._user_profile_cache[tid] = {"data": dict(data), "timestamp": time.time()}
                        return data
                else:
                    clean_un = raw_s.lstrip("@").lower()
                    for cand_doc in (f"@{clean_un}", clean_un):
                        d_alt = self.client.collection("users").document(cand_doc).get()
                        if d_alt.exists:
                            data = dict(d_alt.to_dict() or {})
                            if "id" not in data:
                                data["id"] = data.get("telegram_id") or d_alt.id
                            with self._repo_cache_lock:
                                self._user_profile_cache[tid] = {"data": dict(data), "timestamp": time.time()}
                            return data
                return None
            except Exception as exc:
                if is_quota_exceeded_error(exc):
                    logger.warning("Firestore get_user_by_telegram_id hit quota (429) for %s: %s", doc_id, exc)
                    with self._repo_cache_lock:
                        stale = self._user_profile_cache.get(tid)
                        if stale:
                            return dict(stale["data"])
                logger.error("Firestore get_user_by_telegram_id error (%s): %s", doc_id, exc)
                return None
        res = self._mock_data["users"].get(doc_id)
        if res and isinstance(res, dict) and "id" not in res:
            res["id"] = int(res.get("telegram_id") or doc_id)
        if res and isinstance(res, dict):
            with self._repo_cache_lock:
                self._user_profile_cache[tid] = {"data": dict(res), "timestamp": time.time()}
        return res

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Retrieves user profile by system ID."""
        return self.get_user_by_telegram_id(user_id)

    get_user = get_user_by_telegram_id

    def update_user(self, telegram_id: Union[int, str], **fields: Any) -> None:
        """Updates arbitrary user attributes non-destructively (supports numeric telegram_id or legacy handle/doc key)."""
        raw_s = str(telegram_id).strip()
        if raw_s.lower().startswith("user_"):
            raw_s = raw_s[5:].strip()
        elif raw_s.lower().startswith("telegram:"):
            raw_s = raw_s[9:].strip()
        is_num = raw_s.lstrip("-").isdigit()
        num_tid: Optional[int] = int(raw_s) if is_num else None
        doc_id = str(num_tid) if num_tid is not None else raw_s
        uname_norm = raw_s.lstrip("@").lower() if not is_num else ""

        self.invalidate_users_cache(telegram_id=num_tid if num_tid is not None else raw_s)
        fields["updated_at"] = _get_utc_now_str()
        if "is_blocked" not in fields and ("account_status" in fields or "status" in fields):
            st = str(fields.get("account_status") or fields.get("status") or "").upper()
            fields["is_blocked"] = st in ("BLOCKED", "SUSPENDED")

        # Also update matching entry in _mock_data["users"] if present (used in hybrid tests)
        mock_users = self._mock_data.get("users", {})
        matched_mock_key = None
        if doc_id in mock_users and isinstance(mock_users[doc_id], dict):
            matched_mock_key = doc_id
        else:
            for mk, mv in list(mock_users.items()):
                if not isinstance(mv, dict):
                    continue
                if num_tid is not None and str(mv.get("telegram_id") or mv.get("id") or "").strip() == str(num_tid):
                    matched_mock_key = mk
                    break
                if uname_norm and (
                    str(mk).strip().lstrip("@").lower() == uname_norm
                    or str(mv.get("username") or "").strip().lstrip("@").lower() == uname_norm
                    or str(mv.get("id") or "").strip().lstrip("@").lower() == uname_norm
                ):
                    matched_mock_key = mk
                    break
        if matched_mock_key is not None:
            mock_users[matched_mock_key].update(fields)

        if not self.use_mock and self.client is not None:
            try:
                coll = self.client.collection("users")
                doc_ref = coll.document(doc_id)
                doc = doc_ref.get()
                if doc.exists:
                    doc_ref.set(fields, merge=True)
                elif num_tid is not None:
                    q = coll.where("telegram_id", "==", num_tid).limit(1)
                    matched = list(q.stream())
                    if matched:
                        coll.document(matched[0].id).set(fields, merge=True)
                    else:
                        payload = dict(fields)
                        payload.setdefault("id", num_tid)
                        payload.setdefault("telegram_id", num_tid)
                        doc_ref.set(payload, merge=True)
                else:
                    # Handle-keyed lookup across users collection
                    target_doc_id = None
                    for snap in coll.stream():
                        sd = snap.to_dict() or {}
                        if (
                            str(snap.id).strip().lstrip("@").lower() == uname_norm
                            or str(sd.get("username") or "").strip().lstrip("@").lower() == uname_norm
                            or str(sd.get("id") or "").strip().lstrip("@").lower() == uname_norm
                        ):
                            target_doc_id = snap.id
                            break
                    if target_doc_id is not None:
                        coll.document(target_doc_id).set(fields, merge=True)
                    else:
                        payload = dict(fields)
                        payload.setdefault("id", doc_id)
                        if uname_norm and "username" not in payload:
                            payload["username"] = uname_norm
                        doc_ref.set(payload, merge=True)
            except Exception as exc:
                logger.error("Firestore update_user error (%s): %s", doc_id, exc)
            self.invalidate_users_cache(telegram_id=num_tid if num_tid is not None else raw_s)
            return

        target_key = matched_mock_key or doc_id
        if target_key not in self._mock_data["users"]:
            if num_tid is not None:
                self._mock_data["users"][target_key] = {"id": num_tid, "telegram_id": num_tid}
            else:
                self._mock_data["users"][target_key] = {"id": doc_id, "username": uname_norm}
        self._mock_data["users"][target_key].update(fields)
        self._persist_doc("users", target_key, self._mock_data["users"][target_key])
        self.invalidate_users_cache(telegram_id=num_tid if num_tid is not None else raw_s)

    def set_user_display_name(self, telegram_id: int, display_name: str) -> None:
        """Sets user display name."""
        name = str(display_name).strip() if display_name else ""
        self.update_user(telegram_id, first_name=name)

    def get_user_display_name(self, telegram_id: int) -> Optional[str]:
        """Gets user display name."""
        u = self.get_user_by_telegram_id(telegram_id)
        return u.get("first_name") if u else None

    def get_user_payment_methods(self, telegram_id: Union[int, str]) -> Dict[str, Optional[str]]:
        """Retrieves stored payment credentials for a user."""
        raw_t = str(telegram_id).strip()
        doc_id = str(int(raw_t)) if raw_t.lstrip("-").isdigit() else raw_t
        default_methods = {
            "bkash": None,
            "nagad": None,
            "rocket": None,
            "upay": None,
            "cellfin": None,
            "cellfin_account_name": None,
            "cellfin_mobile_number": None,
            "bank": None,
            "bank_account_holder": None,
            "bank_name": None,
            "bank_account_number": None,
            "binance_uid": None,
            "binance_username": None,
            "preferred_method": None,
        }
        if not self.use_mock and self.client is not None:
            try:
                doc = self.client.collection("payment_methods").document(doc_id).get()
                if doc.exists:
                    data = doc.to_dict() or {}
                    default_methods.update({k: v for k, v in data.items() if k in default_methods})
            except Exception as exc:
                logger.warning("Firestore get_user_payment_methods failed (%s): %s", doc_id, exc)
            return default_methods

        stored = self._mock_data["payment_methods"].get(doc_id, {})
        default_methods.update({k: v for k, v in stored.items() if k in default_methods})
        return default_methods

    def set_user_payment_method(self, telegram_id: int, method: str, value: str) -> None:
        """Persists a payment method identifier."""
        doc_id = str(int(telegram_id))
        field_map = {
            "bkash": "bkash",
            "nagad": "nagad",
            "rocket": "rocket",
            "upay": "upay",
            "cellfin": "cellfin",
            "cellfin_account_name": "cellfin_account_name",
            "cellfin_mobile_number": "cellfin_mobile_number",
            "bank": "bank",
            "binance": "binance_uid",
            "binance_uid": "binance_uid",
            "binance_username": "binance_username",
        }
        key = field_map.get(method.lower(), method.lower())
        clean_v = str(value).replace("UID:", "").strip() if key == "binance_uid" else str(value).strip()
        payload = {key: clean_v, "updated_at": _get_utc_now_str()}
        if not self.use_mock and self.client is not None:
            self.client.collection("payment_methods").document(doc_id).set(payload, merge=True)
            return

        if doc_id not in self._mock_data["payment_methods"]:
            self._mock_data["payment_methods"][doc_id] = {}
        self._mock_data["payment_methods"][doc_id].update(payload)

    def set_user_bank_account(
        self,
        telegram_id: int,
        holder_name: str,
        bank_name: str,
        account_number: str,
        branch: Optional[str] = None,
        routing_number: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        """Persists structured bank account details."""
        doc_id = str(int(telegram_id))
        bank_summary = f"{bank_name.strip()} - {account_number.strip()} ({holder_name.strip()})"
        payload = {
            "bank": bank_summary,
            "bank_account_holder": holder_name.strip(),
            "bank_name": bank_name.strip(),
            "bank_account_number": account_number.strip(),
            "updated_at": _get_utc_now_str(),
        }
        if branch:
            payload["bank_branch"] = branch.strip()
            payload["branch"] = branch.strip()
        if routing_number:
            payload["bank_routing_number"] = routing_number.strip()
            payload["routing_number"] = routing_number.strip()
        if not self.use_mock and self.client is not None:
            self.client.collection("payment_methods").document(doc_id).set(payload, merge=True)
            return

        if doc_id not in self._mock_data["payment_methods"]:
            self._mock_data["payment_methods"][doc_id] = {}
        self._mock_data["payment_methods"][doc_id].update(payload)

    def set_user_cellfin_account(
        self,
        telegram_id: int,
        account_name: str,
        mobile_number: str,
    ) -> None:
        """Persists CellFin (IBBL) account credentials."""
        doc_id = str(int(telegram_id))
        name = account_name.strip()
        mob = mobile_number.strip()
        payload = {
            "cellfin": mob,
            "cellfin_account_name": name,
            "cellfin_mobile_number": mob,
            "updated_at": _get_utc_now_str(),
        }
        if not self.use_mock and self.client is not None:
            self.client.collection("payment_methods").document(doc_id).set(payload, merge=True)
            return

        if doc_id not in self._mock_data["payment_methods"]:
            self._mock_data["payment_methods"][doc_id] = {}
        self._mock_data["payment_methods"][doc_id].update(payload)

    def delete_user_cellfin_account(self, telegram_id: int) -> None:
        """Deletes CellFin (IBBL) account credentials."""
        doc_id = str(int(telegram_id))
        payload = {
            "cellfin": None,
            "cellfin_account_name": None,
            "cellfin_mobile_number": None,
            "updated_at": _get_utc_now_str(),
        }
        if not self.use_mock and self.client is not None:
            self.client.collection("payment_methods").document(doc_id).set(payload, merge=True)
            return

        if doc_id in self._mock_data["payment_methods"]:
            self._mock_data["payment_methods"][doc_id].update(payload)

    def set_user_preferred_method(self, telegram_id: int, method: Optional[str]) -> None:
        """Persists the user's preferred withdrawal payment method."""
        doc_id = str(int(telegram_id))
        now_str = _get_utc_now_str()
        payload = {"preferred_method": method, "updated_at": now_str}
        user_payload = {"preferred_withdrawal_method": method, "updated_at": now_str}
        if not self.use_mock and self.client is not None:
            self.client.collection("payment_methods").document(doc_id).set(payload, merge=True)
            self.client.collection("users").document(doc_id).set(user_payload, merge=True)
            return

        if doc_id not in self._mock_data["payment_methods"]:
            self._mock_data["payment_methods"][doc_id] = {}
        self._mock_data["payment_methods"][doc_id]["preferred_method"] = method
        if doc_id in self._mock_data["users"]:
            self._mock_data["users"][doc_id]["preferred_withdrawal_method"] = method

    def delete_user_bank_account(self, telegram_id: int) -> None:
        """Deletes user's saved bank account details and resets preferred method if Bank."""
        doc_id = str(int(telegram_id))
        now_str = _get_utc_now_str()
        payload = {
            "bank": None,
            "bank_account_holder": None,
            "bank_name": None,
            "bank_account_number": None,
            "updated_at": now_str,
        }
        if not self.use_mock and self.client is not None:
            doc = self.client.collection("payment_methods").document(doc_id).get()
            if doc.exists and (doc.to_dict() or {}).get("preferred_method") in ("bank", "Bank"):
                payload["preferred_method"] = None
                self.client.collection("users").document(doc_id).set({"preferred_withdrawal_method": None, "updated_at": now_str}, merge=True)
            self.client.collection("payment_methods").document(doc_id).set(payload, merge=True)
            return

        if doc_id in self._mock_data["payment_methods"]:
            for k in ("bank", "bank_account_holder", "bank_name", "bank_account_number"):
                self._mock_data["payment_methods"][doc_id][k] = None
            if self._mock_data["payment_methods"][doc_id].get("preferred_method") in ("bank", "Bank"):
                self._mock_data["payment_methods"][doc_id]["preferred_method"] = None
        if doc_id in self._mock_data["users"]:
            if self._mock_data["users"][doc_id].get("preferred_withdrawal_method") in ("bank", "Bank"):
                self._mock_data["users"][doc_id]["preferred_withdrawal_method"] = None

    def count_users(self) -> int:
        """Counts total registered users."""
        if not self.use_mock and self.client is not None:
            # Firestore count query
            count_query = self.client.collection("users").count()
            results = count_query.get()
            return int(results[0][0].value) if results else 0
        return len(self._mock_data["users"])

    # -------------------------------------------------------------------------
    # BALANCE & PRODUCT BALANCE OPERATIONS
    # -------------------------------------------------------------------------

    def get_user_balance(self, user_id: Union[int, str]) -> Dict[str, Any]:
        """
        Retrieves user financial balance in integer paisa and GPC/Coupon counts.
        Delegates data access to BalanceDAO.
        """
        if hasattr(self, "balance_dao") and self.balance_dao is not None:
            return self.balance_dao.get_balance(user_id)
        raw_s = str(user_id).strip()
        if raw_s.startswith("telegram:"):
            raw_s = raw_s.split(":", 1)[1].strip()
        is_num = raw_s.lstrip("-").isdigit()
        uid_val: Union[int, str] = int(raw_s) if is_num else raw_s
        doc_id = str(uid_val)
        defaults = {
            "user_id": uid_val,
            "telegram_id": uid_val,
            "available_paisa": 0,
            "reserved_paisa": 0,
            "outstanding_recovery_paisa": 0,
            "refunded_balance_paisa": 0,
            "lifetime_credited_paisa": 0,
            "lifetime_paid_paisa": 0,
            "available_gpc": 0,
            "available_coupon": 0,
            "refunded_gpc": 0,
            "refunded_coupon": 0,
            "gpc_balance": 0,
            "coupon_balance": 0,
        }
        if not self.use_mock and self.client is not None:
            doc = self.client.collection("balances").document(doc_id).get()
            if doc.exists:
                d = doc.to_dict() or {}
                res = dict(defaults)
                res.update(d)
                res["gpc_balance"] = res.get("available_gpc", 0)
                res["coupon_balance"] = res.get("available_coupon", 0)
                return res
            return defaults

        stored = self._mock_data["balances"].get(doc_id, {})
        res = dict(defaults)
        res.update(stored)
        res["gpc_balance"] = res.get("available_gpc", 0)
        res["coupon_balance"] = res.get("available_coupon", 0)
        return res

    get_balance = get_user_balance

    def get_user_product_balances(self, user_id: int) -> Dict[str, Any]:
        """Returns current/remaining GPC and Coupon balances, matching Order Verified! (live balances doc)."""
        uid_str = str(user_id).strip()
        b_raw = (self._mock_data.get("balances", {}) or {}).get(uid_str)
        b_dao = self.get_user_balance(user_id)
        # Prefer the live balances doc (b_raw if populated, else b_dao); never inflate from stale historical snapshots
        b = b_raw if isinstance(b_raw, dict) and b_raw else (b_dao or {})
        return {
            "available_gpc": b.get("available_gpc", 0) or 0,
            "gpc_balance": b.get("available_gpc", 0) or 0,
            "available_coupon": b.get("available_coupon", 0) or 0,
            "coupon_balance": b.get("available_coupon", 0) or 0,
            "refunded_gpc": b.get("refunded_gpc", 0) or 0,
            "refunded_coupon": b.get("refunded_coupon", 0) or 0,
        }

    # -------------------------------------------------------------------------
    # ATOMIC FINANCIAL TRANSACTIONS
    # -------------------------------------------------------------------------

    @staticmethod
    def _resolve_order_product_units(
        order_dict: Optional[Dict[str, Any]],
        order_updates: Optional[Dict[str, Any]] = None,
    ) -> Decimal:
        """Resolves USD-equivalent GPC/Coupon units using unit_amount/product_amount or list_price / conversion_ratio."""
        sources = [d for d in (order_updates, order_dict) if isinstance(d, dict)]
        for _uk in ("unit_amount", "product_amount", "quantity", "units"):
            for src in sources:
                _uv = src.get(_uk)
                if _uv is not None and str(_uv).strip() != "":
                    try:
                        _ud = Decimal(str(_uv).strip())
                        if _ud > Decimal("0"):
                            return _ud
                    except Exception:
                        pass
        raw_lp = None
        for _lk in ("list_price", "exact_list_price", "rounded_amount"):
            for src in sources:
                if src.get(_lk) is not None and str(src.get(_lk)).strip() != "":
                    raw_lp = src.get(_lk)
                    break
            if raw_lp is not None:
                break
        if raw_lp is None:
            return Decimal("1")
        try:
            lp_dec = Decimal(str(raw_lp).strip())
        except Exception:
            return Decimal("1")
        if lp_dec <= Decimal("0"):
            return Decimal("1")
        applied_ratio = None
        for src in sources:
            if src.get("applied_conversion_ratio") is not None:
                applied_ratio = src.get("applied_conversion_ratio")
                break
            if isinstance(src.get("calculation_metadata"), dict) and src["calculation_metadata"].get("conversion_ratio") is not None:
                applied_ratio = src["calculation_metadata"]["conversion_ratio"]
                break
        r_dec = Decimal("1")
        if applied_ratio is not None:
            try:
                cand = Decimal(str(applied_ratio).strip())
                if cand > Decimal("0"):
                    r_dec = cand
            except Exception:
                pass
        else:
            curr_u = ""
            for src in sources:
                c = str(src.get("currency") or src.get("currency_code") or "").strip().upper()
                if c:
                    curr_u = c
                    break
            fallback_ratios = {
                "HKD": Decimal("10"),
                "SAR": Decimal("4"),
                "EUR": Decimal("1.19"),
                "JPY": Decimal("100"),
                "AUD": Decimal("1.4"),
            }
            if curr_u in fallback_ratios:
                r_dec = fallback_ratios[curr_u]
        return (lp_dec / r_dec) if r_dec != Decimal("1") else lp_dec

    def _sync_user_balance_aliases(self, uid: Union[int, str], balance_dict: Dict[str, Any]) -> None:
        """
        Atomically persists the canonical balance dict to SQLite kv_store under str(uid),
        syncs user record summary fields, and keeps any username-handle alias balance docs
        consistent so ghost balances can never resurrect after credits, withdrawals, or Mark Paid.
        """
        uid_str = str(uid).strip()
        if not uid_str:
            return
        clean_bal = dict(balance_dict)
        if "available_gpc" in clean_bal:
            clean_bal["gpc_balance"] = clean_bal.get("available_gpc", 0) or 0
        if "available_coupon" in clean_bal:
            clean_bal["coupon_balance"] = clean_bal.get("available_coupon", 0) or 0
        avail_val = int(clean_bal.get("available_paisa", 0) or 0)
        res_val = int(clean_bal.get("reserved_paisa", 0) or 0)
        lp_val = int(clean_bal.get("lifetime_paid_paisa", 0) or 0)

        self._mock_data["balances"][uid_str] = clean_bal
        if self._persist_enabled:
            self._persist_doc("balances", uid_str, clean_bal)

        lb_col = self._mock_data.get("ledger_balances")
        if isinstance(lb_col, dict):
            lb_col[uid_str] = dict(clean_bal)
            if self._persist_enabled:
                self._persist_doc("ledger_balances", uid_str, dict(clean_bal))

        # Keep users doc summary fields consistent (without overwriting unrelated fields)
        u_doc = self._mock_data.get("users", {}).get(uid_str)
        if not isinstance(u_doc, dict) and self._persist_enabled:
            u_doc = self._read_fresh_doc("users", uid_str)
        uname_clean = ""
        if isinstance(u_doc, dict):
            u_copy = dict(u_doc)
            u_copy["available_paisa"] = avail_val
            u_copy["balance_paisa"] = avail_val
            u_copy["balance_minor"] = avail_val
            u_copy["reserved_paisa"] = res_val
            u_copy["lifetime_paid_paisa"] = lp_val
            self._mock_data["users"][uid_str] = u_copy
            if self._persist_enabled:
                self._persist_doc("users", uid_str, u_copy)
            uname_clean = str(u_copy.get("username") or "").strip().lstrip("@")

        # Sync any existing alias balance docs (e.g. @username or username) in BOTH balances & ledger_balances
        if uname_clean:
            for col_name in ("balances", "ledger_balances"):
                bal_col = self._mock_data.get(col_name, {})
                if isinstance(bal_col, dict):
                    for alias_k in (f"@{uname_clean}", uname_clean, f"@{uname_clean.lower()}", uname_clean.lower()):
                        if alias_k != uid_str and alias_k in bal_col:
                            alias_copy = dict(clean_bal)
                            bal_col[alias_k] = alias_copy
                            if self._persist_enabled:
                                self._persist_doc(col_name, alias_k, alias_copy)
        try:
            self.invalidate_users_cache(uid_str)
        except Exception:
            pass

    def atomic_credit_order(
        self,
        user_id: int,
        order_code: str,
        amount_minor: int,
        item_type: str = "GPC",
        order_updates: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Atomically approves and credits an order, writes an immutable ledger entry,
        and increments the user's available balance and GPC/Coupon count.
        Enforces transaction-level duplicate credit guards per order_code and normalized Google Play Order ID.
        """
        uid = int(user_id)
        doc_id = str(uid)
        now_str = _get_utc_now_str()
        item_type_upper = (item_type or "GPC").strip().upper()
        norm_from_updates = str((order_updates or {}).get("order_id_normalized") or "").strip().upper()

        if order_updates and order_updates.get("is_expired") is True:
            logger.warning("Refused to credit expired order %s.", order_code)
            return False

        def _credit_entry_code(norm_oid: str) -> str:
            if norm_oid:
                oid_hash = hashlib.sha256(norm_oid.encode("utf-8")).hexdigest()[:12].upper()
                return f"TX-CRD-{oid_hash}"
            return f"TX-CRD-{order_code}"

        if not self.use_mock and self.client is not None:
            transaction = self.client.transaction()
            balance_ref = self.client.collection("balances").document(doc_id)
            order_ref = self.client.collection("orders").document(order_code)

            @transactional
            def _txn(txn: Transaction) -> bool:
                o_snap = order_ref.get(transaction=txn)
                o_existing = (o_snap.to_dict() or {}) if o_snap.exists else {}
                if o_snap.exists:
                    if (
                        o_existing.get("is_expired") is True
                        or o_existing.get("verification_status") == "ORDER_EXPIRED"
                    ):
                        return False
                    if (
                        o_existing.get("financial_status") == "CREDITED"
                        or o_existing.get("submission_status") == "APPROVED"
                    ):
                        logger.warning("Refused duplicate credit for already-credited order %s.", order_code)
                        return False

                norm_oid = norm_from_updates or str(o_existing.get("order_id_normalized") or "").strip().upper()
                entry_code = _credit_entry_code(norm_oid)
                ledger_ref = self.client.collection("ledger_transactions").document(entry_code)

                b_snap = balance_ref.get(transaction=txn)
                l_snap = ledger_ref.get(transaction=txn)
                if l_snap.exists:
                    logger.warning(
                        "Refused duplicate ORDER_CREDIT via ledger lock (%s / %s).",
                        order_code,
                        entry_code,
                    )
                    return False

                b_data = b_snap.to_dict() if b_snap.exists else {}

                order_list_price = None
                if order_updates:
                    order_list_price = order_updates.get("list_price")
                    if order_list_price is None:
                        order_list_price = order_updates.get("exact_list_price")
                    if order_list_price is None:
                        order_list_price = order_updates.get("rounded_amount")
                if order_list_price is None:
                    order_list_price = o_existing.get("list_price") or o_existing.get("exact_list_price") or o_existing.get("rounded_amount") or 1
                credit_units = self._resolve_order_product_units(o_existing, order_updates)

                cur_avail = int(b_data.get("available_paisa", 0))
                cur_debt = int(b_data.get("outstanding_recovery_paisa", 0))
                cur_lifetime = int(b_data.get("lifetime_credited_paisa", 0))
                cur_gpc = b_data.get("available_gpc", 0)
                cur_coupon = b_data.get("available_coupon", 0)

                # Option A: Negative Balance Recovery
                # New earnings automatically offset outstanding negative balance first.
                effective_balance = cur_avail - cur_debt if (cur_debt > 0 and cur_avail >= 0) else cur_avail
                new_avail = effective_balance + amount_minor
                new_debt = max(0, -new_avail)
                new_lifetime = cur_lifetime + amount_minor
                if item_type_upper == "GPC":
                    cur_gpc = _add_price(cur_gpc, credit_units)
                else:
                    cur_coupon = _add_price(cur_coupon, credit_units)

                # Update Balance
                txn.set(
                    balance_ref,
                    {
                        "user_id": uid,
                        "telegram_id": uid,
                        "available_paisa": new_avail,
                        "outstanding_recovery_paisa": new_debt,
                        "lifetime_credited_paisa": new_lifetime,
                        "available_gpc": cur_gpc,
                        "available_coupon": cur_coupon,
                        "updated_at": now_str,
                    },
                    merge=True,
                )

                # Update/Create Order atomically only inside this committed credit transaction
                o_payload = dict(order_updates) if order_updates else {}
                o_payload["order_code"] = order_code
                o_payload.setdefault("user_id", uid)
                o_payload.setdefault("telegram_id", uid)
                o_payload.setdefault("created_at", now_str)
                o_payload["submission_status"] = "APPROVED"
                o_payload["financial_status"] = "CREDITED"
                o_payload["reward_amount_minor"] = amount_minor
                o_payload["item_type"] = item_type_upper
                o_payload["verified_at"] = now_str
                o_payload["updated_at"] = now_str
                if o_payload.get("expire_at") is not None:
                    parsed_exp = _to_utc_datetime(o_payload["expire_at"])
                    if parsed_exp is not None:
                        o_payload["expire_at"] = parsed_exp
                txn.set(order_ref, o_payload, merge=True)

                # Write Immutable Ledger Entry
                ledger_payload = {
                    "entry_code": entry_code,
                    "user_id": uid,
                    "telegram_id": uid,
                    "entry_type": "ORDER_CREDIT",
                    "amount_minor": amount_minor,
                    "currency": "BDT",
                    "related_order_id": order_code,
                    "idempotency_key": f"credit_{norm_oid or order_code}",
                    "created_by": "SYSTEM",
                    "reason": f"Order {order_code} ({item_type_upper}) verification reward",
                    "created_at": now_str,
                }
                txn.set(ledger_ref, ledger_payload)

                # If debt recovery offset was applied where debt was tracked separately from available_paisa
                recovery_offset = min(cur_debt, amount_minor) if (cur_debt > 0 and cur_avail >= 0) else 0
                if recovery_offset > 0:
                    offset_code = f"TX-RCV-{uuid.uuid4().hex[:8].upper()}"
                    offset_ref = self.client.collection("ledger_transactions").document(offset_code)
                    txn.set(offset_ref, {
                        "entry_code": offset_code,
                        "user_id": uid,
                        "telegram_id": uid,
                        "entry_type": "DEBT_RECOVERY_OFFSET",
                        "amount_minor": -recovery_offset,
                        "currency": "BDT",
                        "related_order_id": order_code,
                        "idempotency_key": f"debt_offset_{order_code}",
                        "created_by": "SYSTEM",
                        "reason": f"Automatic deduction for outstanding refund liability from order {order_code}",
                        "created_at": now_str,
                    })
                return True

            try:
                res = _txn(transaction)
                if res:
                    try:
                        snap_b = balance_ref.get()
                        if snap_b.exists:
                            self._sync_user_balance_aliases(uid, snap_b.to_dict() or {})
                    except Exception:
                        pass
                    self.invalidate_orders_cache()
                    self.invalidate_withdrawals_cache()
                    self.invalidate_users_cache(uid)
                return res
            except Exception as exc:
                logger.warning("Transaction error in atomic_credit_order (%s): %s", order_code, exc)
                return False

        # Mock Mode
        with self._mock_lock:
            existing_order = self._mock_data["orders"].get(order_code)
            if existing_order is not None:
                if (
                    existing_order.get("is_expired") is True
                    or existing_order.get("verification_status") == "ORDER_EXPIRED"
                ):
                    return False
                if (
                    existing_order.get("financial_status") == "CREDITED"
                    or existing_order.get("submission_status") == "APPROVED"
                ):
                    logger.warning("Refused duplicate credit for already-credited order %s.", order_code)
                    return False

            norm_oid = norm_from_updates or str(
                (existing_order or {}).get("order_id_normalized") or ""
            ).strip().upper()
            entry_code = _credit_entry_code(norm_oid)
            if entry_code in self._mock_data["ledger_transactions"]:
                logger.warning(
                    "Refused duplicate ORDER_CREDIT via mock ledger lock (%s / %s).",
                    order_code,
                    entry_code,
                )
                return False

            fresh_b = self._read_fresh_doc("balances", doc_id)
            if isinstance(fresh_b, dict):
                b = dict(fresh_b)
            else:
                b = dict(self._mock_data["balances"].setdefault(doc_id, {
                    "user_id": uid,
                    "telegram_id": uid,
                    "available_paisa": 0,
                    "reserved_paisa": 0,
                    "lifetime_credited_paisa": 0,
                    "lifetime_paid_paisa": 0,
                    "available_gpc": 0,
                    "available_coupon": 0,
                    "refunded_gpc": 0,
                    "refunded_coupon": 0,
                    "updated_at": now_str,
                }))
            order_list_price = None
            if order_updates:
                order_list_price = order_updates.get("list_price")
                if order_list_price is None:
                    order_list_price = order_updates.get("exact_list_price")
                if order_list_price is None:
                    order_list_price = order_updates.get("rounded_amount")
            if order_list_price is None and existing_order:
                order_list_price = existing_order.get("list_price") or existing_order.get("exact_list_price") or existing_order.get("rounded_amount")
            if order_list_price is None:
                order_list_price = 1

            credit_units = self._resolve_order_product_units(existing_order, order_updates)

            cur_avail = int(b.get("available_paisa", 0))
            cur_debt = int(b.get("outstanding_recovery_paisa", 0))

            # Option A: Negative Balance Recovery
            effective_balance = cur_avail - cur_debt if (cur_debt > 0 and cur_avail >= 0) else cur_avail
            new_avail = effective_balance + amount_minor
            new_debt = max(0, -new_avail)
            recovery_offset = min(cur_debt, amount_minor) if (cur_debt > 0 and cur_avail >= 0) else 0

            b["outstanding_recovery_paisa"] = new_debt
            b["available_paisa"] = new_avail
            b["lifetime_credited_paisa"] = int(b.get("lifetime_credited_paisa", 0)) + amount_minor
            if item_type_upper == "GPC":
                b["available_gpc"] = _add_price(b.get("available_gpc", 0), credit_units)
            else:
                b["available_coupon"] = _add_price(b.get("available_coupon", 0), credit_units)
            b["updated_at"] = now_str
            self._sync_user_balance_aliases(uid, b)

            # Update/Create order in mock & persist to SQLite kv_store (matches Firestore merge=True behavior)
            o = dict(self._mock_data["orders"].setdefault(
                order_code, {"order_code": order_code, "user_id": uid, "telegram_id": uid, "created_at": now_str}
            ))
            if order_updates:
                o.update(order_updates)
            o["order_code"] = order_code
            o.setdefault("user_id", uid)
            o.setdefault("telegram_id", uid)
            o.setdefault("created_at", now_str)
            o["submission_status"] = "APPROVED"
            o["financial_status"] = "CREDITED"
            o["reward_amount_minor"] = amount_minor
            o["item_type"] = item_type_upper
            o["verified_at"] = now_str
            o["updated_at"] = now_str
            self._mock_data["orders"][order_code] = dict(o)

            # Insert Ledger Entry
            self._mock_data["ledger_transactions"][entry_code] = {
                "entry_code": entry_code,
                "user_id": uid,
                "telegram_id": uid,
                "entry_type": "ORDER_CREDIT",
                "amount_minor": amount_minor,
                "currency": "BDT",
                "related_order_id": order_code,
                "idempotency_key": f"credit_{norm_oid or order_code}",
                "created_by": "SYSTEM",
                "reason": f"Order {order_code} ({item_type_upper}) verification reward",
                "created_at": now_str,
            }
            if recovery_offset > 0:
                rcv_code = f"TX-RCV-{uuid.uuid4().hex[:8].upper()}"
                self._mock_data["ledger_transactions"][rcv_code] = {
                    "entry_code": rcv_code,
                    "user_id": uid,
                    "telegram_id": uid,
                    "entry_type": "DEBT_RECOVERY_OFFSET",
                    "amount_minor": -recovery_offset,
                    "currency": "BDT",
                    "related_order_id": order_code,
                    "idempotency_key": f"debt_offset_{order_code}",
                    "created_by": "SYSTEM",
                    "reason": f"Automatic deduction for outstanding refund liability from order {order_code}",
                    "created_at": now_str,
                }
            self.invalidate_orders_cache()
            self.invalidate_users_cache(uid)
            return True

    def atomic_add_pending_balance(
        self,
        user_id: int,
        order_code: str,
        amount_minor: int,
        order_updates: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Atomically records a GPC order in PENDING_VERIFICATION and increments the user's pending_paisa.
        Pending balance is non-withdrawable.
        """
        uid = int(user_id)
        doc_id = str(uid)
        now_str = _get_utc_now_str()

        if not self.use_mock and self.client is not None:
            balance_ref = self.client.collection("balances").document(doc_id)
            order_ref = self.client.collection("orders").document(order_code)
            transaction = self.client.transaction()

            @transactional
            def _txn(txn: Transaction) -> bool:
                o_payload = dict(order_updates) if order_updates else {}

                o_snap = order_ref.get(transaction=txn)
                if o_snap.exists:
                    o_data = o_snap.to_dict() or {}
                    if o_data.get("submission_status") in ("APPROVED", "REJECTED", "PENDING_VERIFICATION"):
                        logger.warning("Order %s already processed or pending.", order_code)
                        return False

                b_snap = balance_ref.get(transaction=txn)
                b_data = b_snap.to_dict() if b_snap.exists else {}
                cur_pending = int(b_data.get("pending_paisa", 0))
                new_pending = cur_pending + amount_minor

                txn.set(
                    balance_ref,
                    {
                        "user_id": uid,
                        "telegram_id": uid,
                        "pending_paisa": new_pending,
                        "updated_at": now_str,
                    },
                    merge=True,
                )

                o_payload["order_code"] = order_code
                o_payload.setdefault("user_id", uid)
                o_payload.setdefault("telegram_id", uid)
                o_payload.setdefault("created_at", now_str)
                o_payload["submission_status"] = "PENDING_VERIFICATION"
                o_payload["financial_status"] = "PENDING_BALANCE"
                o_payload["reward_amount_minor"] = amount_minor
                o_payload["updated_at"] = now_str
                txn.set(order_ref, o_payload, merge=True)
                return True

            try:
                res = _txn(transaction)
                if res:
                    try:
                        snap_b = balance_ref.get()
                        if snap_b.exists:
                            self._sync_user_balance_aliases(uid, snap_b.to_dict() or {})
                    except Exception:
                        pass
                    self.invalidate_orders_cache()
                    self.invalidate_withdrawals_cache()
                    self.invalidate_users_cache(uid)
                return res
            except Exception as exc:
                logger.error("Firestore atomic_add_pending_balance error: %s", exc)
                return False

        # Mock mode
        o_payload = dict(order_updates) if order_updates else {}

        if order_code in self._mock_data["orders"]:
            existing_o = self._mock_data["orders"][order_code]
            if existing_o.get("submission_status") in ("APPROVED", "REJECTED", "PENDING_VERIFICATION"):
                return False

        b = self._mock_data["balances"].setdefault(doc_id, {
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 0,
            "pending_paisa": 0,
            "reserved_paisa": 0,
            "lifetime_credited_paisa": 0,
            "lifetime_paid_paisa": 0,
            "available_gpc": 0,
            "available_coupon": 0,
            "refunded_gpc": 0,
            "refunded_coupon": 0,
        })
        b["pending_paisa"] = int(b.get("pending_paisa", 0)) + amount_minor

        o_payload["order_code"] = order_code
        o_payload.setdefault("user_id", uid)
        o_payload.setdefault("telegram_id", uid)
        o_payload.setdefault("created_at", now_str)
        o_payload["submission_status"] = "PENDING_VERIFICATION"
        o_payload["financial_status"] = "PENDING_BALANCE"
        o_payload["reward_amount_minor"] = amount_minor
        o_payload["updated_at"] = now_str
        self._mock_data["orders"][order_code] = o_payload
        self.invalidate_orders_cache()
        self.invalidate_users_cache(uid)
        return True

    def atomic_approve_gpc_order(
        self,
        user_id: int,
        order_code: str,
        admin_id: int,
        review_note: str = "",
        amount_minor: Optional[int] = None,
        pending_amount_minor: Optional[int] = None,
    ) -> bool:
        """
        Atomically approves a GPC order:
        - Transfers amount_minor from pending_paisa to available_paisa (or reconciles
          pending_amount_minor against credit amount_minor).
        - Writes an immutable ORDER_CREDIT ledger entry.
        - Updates order status to APPROVED.
        - Prevents duplicate approval or balance changes.
        """
        uid = int(user_id)
        doc_id = str(uid)
        now_str = _get_utc_now_str()

        if not self.use_mock and self.client is not None:
            balance_ref = self.client.collection("balances").document(doc_id)
            order_ref = self.client.collection("orders").document(order_code)
            transaction = self.client.transaction()

            @transactional
            def _txn(txn: Transaction) -> bool:
                o_snap = order_ref.get(transaction=txn)
                if not o_snap.exists:
                    logger.warning("Order %s not found for approval.", order_code)
                    return False
                o_data = o_snap.to_dict() or {}
                status = o_data.get("submission_status")
                if status not in ("PENDING_VERIFICATION", "PENDING_REVIEW"):
                    logger.warning("Order %s cannot be approved; status is %s", order_code, status)
                    return False

                stored_pending = int(o_data.get("reward_amount_minor") or 0)
                deduct_amt = pending_amount_minor if pending_amount_minor is not None else stored_pending
                credit_amt = amount_minor if amount_minor is not None else stored_pending
                entry_code = f"TX-CRD-GPC-{order_code}"
                ledger_ref = self.client.collection("ledger_transactions").document(entry_code)

                b_snap = balance_ref.get(transaction=txn)
                b_data = b_snap.to_dict() if b_snap.exists else {}

                cur_pending = int(b_data.get("pending_paisa", 0))
                cur_avail = int(b_data.get("available_paisa", 0))
                cur_lifetime = int(b_data.get("lifetime_credited_paisa", 0))
                cur_gpc = b_data.get("available_gpc", 0)

                order_lp = self._resolve_order_product_units(o_data)
                new_pending = max(0, cur_pending - deduct_amt)
                new_avail = cur_avail + credit_amt
                new_lifetime = cur_lifetime + credit_amt
                new_gpc = _add_price(cur_gpc, order_lp)

                txn.set(
                    balance_ref,
                    {
                        "user_id": uid,
                        "telegram_id": uid,
                        "pending_paisa": new_pending,
                        "available_paisa": new_avail,
                        "lifetime_credited_paisa": new_lifetime,
                        "available_gpc": new_gpc,
                        "updated_at": now_str,
                    },
                    merge=True,
                )

                txn.set(
                    ledger_ref,
                    {
                        "entry_code": entry_code,
                        "user_id": uid,
                        "telegram_id": uid,
                        "entry_type": "ORDER_CREDIT",
                        "amount_minor": credit_amt,
                        "running_balance_minor": new_avail,
                        "related_order_code": order_code,
                        "idempotency_key": entry_code,
                        "created_by": f"admin_{admin_id}",
                        "created_at": now_str,
                    },
                )

                txn.set(
                    order_ref,
                    {
                        "submission_status": "APPROVED",
                        "verification_status": "MANUAL_REVIEW",
                        "financial_status": "CREDITED",
                        "reward_amount_minor": credit_amt,
                        "reviewed_by": int(admin_id),
                        "reviewed_at": now_str,
                        "review_note": review_note,
                        "updated_at": now_str,
                    },
                    merge=True,
                )
                return True

            try:
                res = _txn(transaction)
                if res:
                    try:
                        snap_b = balance_ref.get()
                        if snap_b.exists:
                            self._sync_user_balance_aliases(uid, snap_b.to_dict() or {})
                    except Exception:
                        pass
                    self.invalidate_orders_cache()
                    self.invalidate_withdrawals_cache()
                    self.invalidate_users_cache(uid)
                return res
            except Exception as exc:
                logger.error("Firestore atomic_approve_gpc_order error: %s", exc)
                return False

        # Mock mode
        o = self._mock_data["orders"].get(order_code)
        if not o:
            return False
        if o.get("submission_status") not in ("PENDING_VERIFICATION", "PENDING_REVIEW"):
            return False

        stored_pending = int(o.get("reward_amount_minor") or 0)
        deduct_amt = pending_amount_minor if pending_amount_minor is not None else stored_pending
        credit_amt = amount_minor if amount_minor is not None else stored_pending
        b = self._mock_data["balances"].setdefault(doc_id, {
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 0,
            "pending_paisa": 0,
            "reserved_paisa": 0,
            "lifetime_credited_paisa": 0,
            "lifetime_paid_paisa": 0,
            "available_gpc": 0,
            "available_coupon": 0,
            "refunded_gpc": 0,
            "refunded_coupon": 0,
        })
        order_lp = o.get("list_price") or o.get("exact_list_price") or o.get("rounded_amount") or 1
        b["pending_paisa"] = max(0, int(b.get("pending_paisa", 0)) - deduct_amt)
        b["available_paisa"] = int(b.get("available_paisa", 0)) + credit_amt
        b["lifetime_credited_paisa"] = int(b.get("lifetime_credited_paisa", 0)) + credit_amt
        b["available_gpc"] = _add_price(b.get("available_gpc", 0), order_lp)
        b["updated_at"] = now_str

        o["submission_status"] = "APPROVED"
        o["verification_status"] = "MANUAL_REVIEW"
        o["financial_status"] = "CREDITED"
        o["reward_amount_minor"] = credit_amt
        o["reviewed_by"] = int(admin_id)
        o["reviewed_at"] = now_str
        o["review_note"] = review_note
        o["updated_at"] = now_str
        self.invalidate_orders_cache()
        self.invalidate_users_cache(uid)
        return True

    def atomic_reject_gpc_order(
        self,
        user_id: int,
        order_code: str,
        admin_id: int,
        review_note: str = "",
        amount_minor: Optional[int] = None,
        pending_amount_minor: Optional[int] = None,
    ) -> bool:
        """
        Atomically rejects a GPC order:
        - Removes amount_minor from pending_paisa.
        - Updates order status to REJECTED.
        - Prevents duplicate rejection or balance changes.
        """
        uid = int(user_id)
        doc_id = str(uid)
        now_str = _get_utc_now_str()

        if pending_amount_minor is not None and amount_minor is None:
            amount_minor = pending_amount_minor

        if not self.use_mock and self.client is not None:
            balance_ref = self.client.collection("balances").document(doc_id)
            order_ref = self.client.collection("orders").document(order_code)
            transaction = self.client.transaction()

            @transactional
            def _txn(txn: Transaction) -> bool:
                o_snap = order_ref.get(transaction=txn)
                if not o_snap.exists:
                    return False
                o_data = o_snap.to_dict() or {}
                status = o_data.get("submission_status")
                if status not in ("PENDING_VERIFICATION", "PENDING_REVIEW"):
                    return False

                amt = amount_minor if amount_minor is not None else int(o_data.get("reward_amount_minor") or 0)
                b_snap = balance_ref.get(transaction=txn)
                b_data = b_snap.to_dict() if b_snap.exists else {}

                cur_pending = int(b_data.get("pending_paisa", 0))
                new_pending = max(0, cur_pending - amt)

                txn.set(
                    balance_ref,
                    {
                        "user_id": uid,
                        "telegram_id": uid,
                        "pending_paisa": new_pending,
                        "updated_at": now_str,
                    },
                    merge=True,
                )

                txn.set(
                    order_ref,
                    {
                        "submission_status": "REJECTED",
                        "verification_status": "INSUFFICIENT_EVIDENCE",
                        "financial_status": "NOT_ELIGIBLE",
                        "reviewed_by": int(admin_id),
                        "reviewed_at": now_str,
                        "review_note": review_note,
                        "updated_at": now_str,
                    },
                    merge=True,
                )
                return True

            try:
                res = _txn(transaction)
                if res:
                    try:
                        snap_b = balance_ref.get()
                        if snap_b.exists:
                            self._sync_user_balance_aliases(uid, snap_b.to_dict() or {})
                    except Exception:
                        pass
                    self.invalidate_orders_cache()
                    self.invalidate_withdrawals_cache()
                    self.invalidate_users_cache(uid)
                return res
            except Exception as exc:
                logger.error("Firestore atomic_reject_gpc_order error: %s", exc)
                return False

        # Mock mode
        o = self._mock_data["orders"].get(order_code)
        if not o:
            return False
        if o.get("submission_status") not in ("PENDING_VERIFICATION", "PENDING_REVIEW"):
            return False

        amt = amount_minor if amount_minor is not None else int(o.get("reward_amount_minor") or 0)
        b = self._mock_data["balances"].setdefault(doc_id, {
            "user_id": uid,
            "telegram_id": uid,
            "available_paisa": 0,
            "pending_paisa": 0,
            "reserved_paisa": 0,
            "lifetime_credited_paisa": 0,
            "lifetime_paid_paisa": 0,
            "available_gpc": 0,
            "available_coupon": 0,
            "refunded_gpc": 0,
            "refunded_coupon": 0,
        })
        b["pending_paisa"] = max(0, int(b.get("pending_paisa", 0)) - amt)
        b["updated_at"] = now_str

        o["submission_status"] = "REJECTED"
        o["verification_status"] = "INSUFFICIENT_EVIDENCE"
        o["financial_status"] = "NOT_ELIGIBLE"
        o["reviewed_by"] = int(admin_id)
        o["reviewed_at"] = now_str
        o["review_note"] = review_note
        o["updated_at"] = now_str
        self.invalidate_orders_cache()
        self.invalidate_users_cache(uid)
        return True

    def atomic_reserve_payout(
        self,
        user_id: int,
        payout_code: str,
        amount_minor: int,
        payment_method: str,
        recipient_wallet: str,
        idempotency_key: Optional[str] = None,
        preferred_method: Optional[str] = None,
        payout_currency: Optional[str] = None,
        payout_amount_usdt: Optional[float] = None,
        conversion_rate: Optional[float] = None,
    ) -> Tuple[bool, str]:
        """
        Atomically validates balance, enforces idempotency per payout/confirmation key,
        locks funds (available -> reserved), creates a payout request, and logs PAYOUT_RESERVATION.
        """
        uid = int(user_id)
        doc_id = str(uid)
        now_str = _get_utc_now_str()
        clean_idem = str(idempotency_key).strip() if idempotency_key else None

        pm_lower = str(payment_method or "").strip().lower()
        is_binance = pm_lower in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in pm_lower
        final_payout_curr = payout_currency or ("USDT" if is_binance else "BDT")
        if is_binance:
            rate_dec = None
            if conversion_rate is not None:
                try:
                    c_dec = Decimal(str(conversion_rate))
                    if c_dec > Decimal("0"):
                        rate_dec = c_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                except Exception:
                    pass
            if rate_dec is None:
                from config import get_binance_usdt_bdt_rate
                rate_dec = get_binance_usdt_bdt_rate(firestore_repo=self)
            final_conv_rate = float(rate_dec)
            if payout_amount_usdt is not None:
                final_payout_usdt = float(payout_amount_usdt)
            else:
                bdt_dec = Decimal(amount_minor) / Decimal("100")
                final_payout_usdt = float((bdt_dec / rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        else:
            final_conv_rate = conversion_rate
            final_payout_usdt = float(payout_amount_usdt) if payout_amount_usdt is not None else None
        if clean_idem:
            idem_hash = hashlib.sha256(f"{uid}:{clean_idem}".encode("utf-8")).hexdigest()[:12].upper()
            entry_code = f"TX-RSV-{idem_hash}"
            ledger_idem = f"rsv_idem_{idem_hash}"
        else:
            entry_code = f"TX-RSV-{payout_code}"
            ledger_idem = f"rsv_{payout_code}"

        if amount_minor < 5000:
            return False, "MINIMUM_NOT_MET"

        if not self.use_mock and self.client is not None:
            balance_ref = self.client.collection("balances").document(doc_id)
            payout_ref = self.client.collection("withdrawals").document(payout_code)
            ledger_ref = self.client.collection("ledger_transactions").document(entry_code)

            @transactional
            def _txn(txn: Transaction) -> Tuple[bool, str]:
                p_snap = payout_ref.get(transaction=txn)
                l_snap = ledger_ref.get(transaction=txn)
                b_snap = balance_ref.get(transaction=txn)

                if p_snap.exists:
                    return True, f"IDEMPOTENT_EXISTING:{payout_code}"
                if l_snap.exists:
                    existing_code = (l_snap.to_dict() or {}).get("related_payout_id") or payout_code
                    return True, f"IDEMPOTENT_EXISTING:{existing_code}"

                if not b_snap.exists:
                    return False, "INSUFFICIENT_FUNDS"
                b_data = b_snap.to_dict() or {}

                active_code = b_data.get("active_payout_code")
                if active_code and active_code != payout_code:
                    active_ref = self.client.collection("withdrawals").document(active_code)
                    a_snap = active_ref.get(transaction=txn)
                    if a_snap.exists:
                        a_data = a_snap.to_dict() or {}
                        if a_data.get("status") in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"):
                            return False, "ACTIVE_PAYOUT_EXISTS"

                avail = int(b_data.get("available_paisa", 0))
                if avail < amount_minor:
                    return False, "INSUFFICIENT_FUNDS"
                require_full = os.getenv("REQUIRE_FULL_BALANCE_WITHDRAWAL", "true").lower() not in ("false", "0", "no")
                if require_full and amount_minor != avail:
                    return False, "FULL_BALANCE_REQUIRED"

                cur_reserved = int(b_data.get("reserved_paisa", 0))
                new_avail = avail - amount_minor
                new_reserved = cur_reserved + amount_minor

                cur_gpc = b_data.get("available_gpc", 0)
                cur_coupon = b_data.get("available_coupon", 0)
                cur_res_gpc = b_data.get("reserved_gpc", 0)
                cur_res_coupon = b_data.get("reserved_coupon", 0)

                if new_avail == 0:
                    res_gpc = cur_gpc
                    res_coupon = cur_coupon
                    new_gpc = 0
                    new_coupon = 0
                else:
                    res_gpc = 0
                    res_coupon = 0
                    new_gpc = cur_gpc
                    new_coupon = cur_coupon

                txn.update(balance_ref, {
                    "available_paisa": new_avail,
                    "reserved_paisa": new_reserved,
                    "available_gpc": new_gpc,
                    "available_coupon": new_coupon,
                    "gpc_balance": new_gpc,
                    "coupon_balance": new_coupon,
                    "reserved_gpc": _add_price(cur_res_gpc, res_gpc),
                    "reserved_coupon": _add_price(cur_res_coupon, res_coupon),
                    "active_payout_code": payout_code,
                    "updated_at": now_str,
                })

                payout_payload = {
                    "payout_code": payout_code,
                    "user_id": uid,
                    "telegram_id": uid,
                    "amount_minor": amount_minor,
                    "currency": "BDT",
                    "payout_currency": final_payout_curr,
                    "payout_amount_usdt": final_payout_usdt,
                    "conversion_rate": final_conv_rate,
                    "payment_method": payment_method,
                    "recipient_wallet": recipient_wallet,
                    "preferred_method": preferred_method or "Not selected",
                    "reserved_gpc": res_gpc,
                    "reserved_coupon": res_coupon,
                    "status": "REQUESTED",
                    "idempotency_key": clean_idem,
                    "reviewed_by": None,
                    "reviewed_at": None,
                    "payment_reference": None,
                    "review_note": None,
                    "created_at": now_str,
                    "updated_at": now_str,
                }
                txn.set(payout_ref, payout_payload)

                ledger_payload = {
                    "entry_code": entry_code,
                    "user_id": uid,
                    "telegram_id": uid,
                    "entry_type": "PAYOUT_RESERVATION",
                    "amount_minor": -amount_minor,
                    "currency": "BDT",
                    "related_payout_id": payout_code,
                    "idempotency_key": ledger_idem,
                    "created_by": "SYSTEM",
                    "reason": f"Funds reserved for withdrawal {payout_code}",
                    "created_at": now_str,
                }
                txn.set(ledger_ref, ledger_payload)
                return True, "SUCCESS"

            max_attempts = 4
            for attempt in range(1, max_attempts + 1):
                try:
                    transaction = self.client.transaction()
                    res = _txn(transaction)
                    if isinstance(res, tuple) and res[0] is True:
                        try:
                            snap_b = self.client.collection("balances").document(doc_id).get()
                            if snap_b.exists:
                                self._sync_user_balance_aliases(uid, snap_b.to_dict() or {})
                        except Exception:
                            pass
                        self.invalidate_withdrawals_cache()
                        self.invalidate_users_cache(uid)
                    return res
                except Exception as exc:
                    exc_str = str(exc).lower()
                    is_concurrency = (
                        "aborted" in exc_str
                        or "conflict" in exc_str
                        or "contention" in exc_str
                        or "already exists" in exc_str
                        or "transaction failed" in exc_str
                        or "failed to commit transaction" in exc_str
                    )
                    if is_concurrency and attempt < max_attempts:
                        sleep_time = (0.1 * (2 ** (attempt - 1))) + random.uniform(0.05, 0.15)
                        logger.warning(
                            "Firestore transaction contention in atomic_reserve_payout (%s, attempt %d/%d), retrying in %.2fs: %s",
                            payout_code, attempt, max_attempts, sleep_time, exc,
                        )
                        time.sleep(sleep_time)
                        continue
                    elif is_concurrency:
                        logger.warning(
                            "Firestore transaction contention in atomic_reserve_payout (%s): %s",
                            payout_code, exc,
                        )
                        return False, "TRANSACTION_CONCURRENCY_ERROR"
                    logger.exception("Unexpected error in atomic_reserve_payout (%s): %s", payout_code, exc)
                    return False, f"TRANSACTION_FAILED: {exc}"

        # Mock Mode
        with self._mock_lock:
            if payout_code in self._mock_data["withdrawals"]:
                return True, f"IDEMPOTENT_EXISTING:{payout_code}"
            existing_ledger = self._mock_data["ledger_transactions"].get(entry_code)
            if existing_ledger is not None:
                existing_code = existing_ledger.get("related_payout_id") or payout_code
                return True, f"IDEMPOTENT_EXISTING:{existing_code}"

            fresh_b = self._read_fresh_doc("balances", doc_id)
            if isinstance(fresh_b, dict):
                b = dict(fresh_b)
            else:
                b = dict(self._mock_data["balances"].setdefault(doc_id, {
                    "user_id": uid,
                    "telegram_id": uid,
                    "available_paisa": 0,
                    "reserved_paisa": 0,
                    "lifetime_credited_paisa": 0,
                    "lifetime_paid_paisa": 0,
                    "available_gpc": 0,
                    "available_coupon": 0,
                    "refunded_gpc": 0,
                    "refunded_coupon": 0,
                    "updated_at": now_str,
                }))
            # Enforce one active withdrawal request per user
            active_code = b.get("active_payout_code")
            if active_code and active_code != payout_code:
                a_payout = self._mock_data["withdrawals"].get(active_code)
                if a_payout and a_payout.get("status") in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"):
                    return False, "ACTIVE_PAYOUT_EXISTS"
            for w in self._mock_data["withdrawals"].values():
                if (
                    w.get("user_id") == uid
                    and w.get("status") in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING")
                    and w.get("payout_code") != payout_code
                ):
                    return False, "ACTIVE_PAYOUT_EXISTS"

            avail = int(b.get("available_paisa", 0))
            if avail < amount_minor:
                return False, "INSUFFICIENT_FUNDS"
            require_full = os.getenv("REQUIRE_FULL_BALANCE_WITHDRAWAL", "true").lower() not in ("false", "0", "no")
            if require_full and amount_minor != avail:
                return False, "FULL_BALANCE_REQUIRED"

            cur_gpc = b.get("available_gpc", 0)
            cur_coupon = b.get("available_coupon", 0)
            cur_res_gpc = b.get("reserved_gpc", 0)
            cur_res_coupon = b.get("reserved_coupon", 0)

            new_avail = avail - amount_minor
            if new_avail == 0:
                res_gpc = cur_gpc
                res_coupon = cur_coupon
                new_gpc = 0
                new_coupon = 0
            else:
                res_gpc = 0
                res_coupon = 0
                new_gpc = cur_gpc
                new_coupon = cur_coupon

            b["available_paisa"] = new_avail
            b["reserved_paisa"] = int(b.get("reserved_paisa", 0)) + amount_minor
            b["available_gpc"] = new_gpc
            b["available_coupon"] = new_coupon
            b["gpc_balance"] = new_gpc
            b["coupon_balance"] = new_coupon
            b["reserved_gpc"] = _add_price(cur_res_gpc, res_gpc)
            b["reserved_coupon"] = _add_price(cur_res_coupon, res_coupon)
            b["active_payout_code"] = payout_code
            b["updated_at"] = now_str
            self._sync_user_balance_aliases(uid, b)

            self._mock_data["withdrawals"][payout_code] = {
                "payout_code": payout_code,
                "user_id": uid,
                "telegram_id": uid,
                "amount_minor": amount_minor,
                "currency": "BDT",
                "payout_currency": final_payout_curr,
                "payout_amount_usdt": final_payout_usdt,
                "conversion_rate": final_conv_rate,
                "payment_method": payment_method,
                "recipient_wallet": recipient_wallet,
                "preferred_method": preferred_method or "Not selected",
                "reserved_gpc": res_gpc,
                "reserved_coupon": res_coupon,
                "status": "REQUESTED",
                "idempotency_key": clean_idem,
                "reviewed_by": None,
                "reviewed_at": None,
                "payment_reference": None,
                "review_note": None,
                "created_at": now_str,
                "updated_at": now_str,
            }

            self._mock_data["ledger_transactions"][entry_code] = {
                "entry_code": entry_code,
                "user_id": uid,
                "telegram_id": uid,
                "entry_type": "PAYOUT_RESERVATION",
                "amount_minor": -amount_minor,
                "currency": "BDT",
                "related_payout_id": payout_code,
                "idempotency_key": ledger_idem,
                "created_by": "SYSTEM",
                "reason": f"Funds reserved for withdrawal {payout_code}",
                "created_at": now_str,
            }
            self.invalidate_withdrawals_cache()
            self.invalidate_users_cache(uid)
            return True, "SUCCESS"

    def atomic_complete_payout(
        self,
        payout_code: str,
        admin_telegram_id: int,
        payment_reference: str,
        review_note: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Atomically approves payout, transitions status to PAID,
        moves reserved paisa to lifetime_paid_paisa, and records PAYOUT_COMPLETED.
        """
        now_str = _get_utc_now_str()
        entry_code = f"TX-CMP-{uuid.uuid4().hex[:8].upper()}"

        if not self.use_mock and self.client is not None:
            transaction = self.client.transaction()
            payout_ref = self.client.collection("withdrawals").document(payout_code)
            ledger_ref = self.client.collection("ledger_transactions").document(entry_code)
            txn_meta_cmp: Dict[str, Any] = {}

            @transactional
            def _txn(txn: Transaction) -> Tuple[bool, str]:
                p_snap = payout_ref.get(transaction=txn)
                if not p_snap.exists:
                    return False, "PAYOUT_NOT_FOUND"
                p_data = p_snap.to_dict() or {}
                if p_data.get("status") not in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING"):
                    return False, "INVALID_STATUS"

                uid = int(p_data["user_id"])
                amount_minor = int(p_data["amount_minor"])
                txn_meta_cmp["uid"] = uid
                txn_meta_cmp["amount_minor"] = amount_minor
                balance_ref = self.client.collection("balances").document(str(uid))
                b_snap = balance_ref.get(transaction=txn)
                b_data = b_snap.to_dict() or {}

                cur_reserved = int(b_data.get("reserved_paisa", 0))
                cur_paid = int(b_data.get("lifetime_paid_paisa", 0))
                cur_res_gpc = b_data.get("reserved_gpc", 0)
                cur_res_coupon = b_data.get("reserved_coupon", 0)

                r_gpc = p_data.get("reserved_gpc", 0)
                r_coupon = p_data.get("reserved_coupon", 0)

                new_reserved = max(0, cur_reserved - amount_minor)
                new_paid = cur_paid + amount_minor

                txn.update(balance_ref, {
                    "reserved_paisa": new_reserved,
                    "lifetime_paid_paisa": new_paid,
                    "reserved_gpc": _sub_price(cur_res_gpc, r_gpc),
                    "reserved_coupon": _sub_price(cur_res_coupon, r_coupon),
                    "active_payout_code": None,
                    "updated_at": now_str,
                })

                txn.update(payout_ref, {
                    "status": "PAID",
                    "reviewed_by": int(admin_telegram_id),
                    "reviewed_at": now_str,
                    "payment_reference": payment_reference,
                    "review_note": review_note,
                    "updated_at": now_str,
                })

                txn.set(ledger_ref, {
                    "entry_code": entry_code,
                    "user_id": uid,
                    "telegram_id": uid,
                    "entry_type": "PAYOUT_COMPLETED",
                    "amount_minor": 0,
                    "currency": "BDT",
                    "related_payout_id": payout_code,
                    "idempotency_key": f"cmp_{payout_code}",
                    "created_by": str(admin_telegram_id),
                    "reason": f"Payout {payout_code} approved and transferred (ref: {payment_reference})",
                    "created_at": now_str,
                })
                return True, "SUCCESS"

            try:
                res = _txn(transaction)
                resolved_uid = txn_meta_cmp.get("uid")
                resolved_amount_minor = int(txn_meta_cmp.get("amount_minor") or 0)
                if res and (res[0] if isinstance(res, tuple) else res) and resolved_uid is not None:
                    try:
                        col_orders = self.get_collection_name("orders")
                        q = self.client.collection(col_orders).where("user_id", "in", [resolved_uid, str(resolved_uid)]).where("submission_status", "==", "APPROVED")
                        fs_user_orders = [d.to_dict() for d in q.stream()]
                        fs_user_orders.sort(key=lambda x: str(x.get("created_at") or x.get("id") or ""))
                        rem_fs = resolved_amount_minor
                        for fo in fs_user_orders:
                            if rem_fs <= 0:
                                break
                            if fo.get("is_paid") or str(fo.get("financial_status")).upper() == "PAID":
                                continue
                            f_code = fo.get("order_code") or fo.get("id")
                            f_rew = int(fo.get("reward_amount_minor") or fo.get("reward_amount_paisa") or 0)
                            if f_code:
                                self.client.collection(col_orders).document(f_code).update({
                                    "financial_status": "PAID",
                                    "is_paid": True,
                                    "paid_at": now_str,
                                    "payout_code": payout_code,
                                    "status": "Paid",
                                    "updated_at": now_str,
                                })
                            rem_fs -= f_rew
                    except Exception as fs_exc:
                        logger.warning("Error attributing paid status to Firestore orders: %s", fs_exc)
                    self.invalidate_orders_cache()
                    self.invalidate_withdrawals_cache()
                    self.invalidate_users_cache(resolved_uid)
                return res
            except Exception as exc:
                exc_str = str(exc).lower()
                is_concurrency = (
                    "aborted" in exc_str
                    or "conflict" in exc_str
                    or "contention" in exc_str
                    or "already exists" in exc_str
                    or "transaction failed" in exc_str
                )
                if is_concurrency:
                    logger.warning("Firestore transaction contention in atomic_approve_payout (%s): %s", payout_code, exc)
                    return False, "TRANSACTION_CONCURRENCY_ERROR"
                logger.exception("Unexpected error in atomic_approve_payout (%s): %s", payout_code, exc)
                return False, f"TRANSACTION_FAILED: {exc}"

        # Mock / SQLite Mode
        fresh_p = self._read_fresh_doc("withdrawals", payout_code)
        p = dict(fresh_p) if isinstance(fresh_p, dict) else self._mock_data["withdrawals"].get(payout_code)
        if not p:
            return False, "PAYOUT_NOT_FOUND"
        p = dict(p)
        if p.get("status") not in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING"):
            return False, "INVALID_STATUS"

        uid = int(p["user_id"])
        amount_minor = int(p["amount_minor"])
        fresh_b = self._read_fresh_doc("balances", str(uid))
        b = dict(fresh_b) if isinstance(fresh_b, dict) else dict(self._mock_data["balances"].setdefault(str(uid), {}))
        cur_avail = int(b.get("available_paisa", 0) or 0)
        cur_reserved = int(b.get("reserved_paisa", 0) or 0)
        cur_paid = int(b.get("lifetime_paid_paisa", 0) or 0)
        cur_res_gpc = b.get("reserved_gpc", 0)
        cur_res_coupon = b.get("reserved_coupon", 0)

        r_gpc = p.get("reserved_gpc", 0)
        r_coupon = p.get("reserved_coupon", 0)

        # Deduct any unreserved shortfall from available_paisa so Mark Paid never leaves ghost balances
        unreserved_shortfall = max(0, amount_minor - cur_reserved)
        if unreserved_shortfall > 0 and cur_avail > 0:
            new_avail_after_paid = max(0, cur_avail - unreserved_shortfall)
            b["available_paisa"] = new_avail_after_paid
            if new_avail_after_paid == 0:
                b["available_gpc"] = 0
                b["available_coupon"] = 0
                b["gpc_balance"] = 0
                b["coupon_balance"] = 0

        b["reserved_paisa"] = max(0, cur_reserved - amount_minor)
        b["lifetime_paid_paisa"] = cur_paid + amount_minor
        b["reserved_gpc"] = _sub_price(cur_res_gpc, r_gpc)
        b["reserved_coupon"] = _sub_price(cur_res_coupon, r_coupon)
        b["active_payout_code"] = None
        b["updated_at"] = now_str
        self._sync_user_balance_aliases(uid, b)

        p["status"] = "PAID"
        p["reviewed_by"] = int(admin_telegram_id)
        p["reviewed_at"] = now_str
        p["payment_reference"] = payment_reference
        p["review_note"] = review_note
        p["updated_at"] = now_str
        self._mock_data["withdrawals"][payout_code] = dict(p)

        self._mock_data["ledger_transactions"][entry_code] = {
            "entry_code": entry_code,
            "user_id": uid,
            "telegram_id": uid,
            "entry_type": "PAYOUT_COMPLETED",
            "amount_minor": 0,
            "currency": "BDT",
            "related_payout_id": payout_code,
            "idempotency_key": f"cmp_{payout_code}",
            "created_by": str(admin_telegram_id),
            "reason": f"Payout {payout_code} approved and transferred (ref: {payment_reference})",
            "created_at": now_str,
        }

        # Update user's verified orders to PAID via FIFO
        rem_payout = amount_minor
        user_orders = [
            o for o in self._mock_data.get("orders", {}).values()
            if (
                (o.get("user_id") == uid or str(o.get("user_id")) == str(uid) or o.get("telegram_id") == uid or str(o.get("telegram_id")) == str(uid))
                and o.get("submission_status") == "APPROVED"
                and (not o.get("is_paid") and str(o.get("financial_status")).upper() != "PAID")
            )
        ]
        user_orders.sort(key=lambda x: str(x.get("created_at") or x.get("id") or ""))
        for ord_item in user_orders:
            if rem_payout <= 0:
                break
            rew_minor = int(ord_item.get("reward_amount_minor") or ord_item.get("reward_amount_paisa") or 0)
            ord_copy = dict(ord_item)
            ord_copy["financial_status"] = "PAID"
            ord_copy["is_paid"] = True
            ord_copy["paid_at"] = now_str
            ord_copy["payout_code"] = payout_code
            ord_copy["status"] = "Paid"
            ord_copy["updated_at"] = now_str
            ord_k = str(ord_copy.get("order_code") or ord_copy.get("id") or "")
            if ord_k:
                self._mock_data["orders"][ord_k] = ord_copy
            rem_payout -= rew_minor

        # If SQLite database connection available, update persistent orders table too
        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        """
                        SELECT id, reward_amount_minor FROM orders
                        WHERE user_id = ?
                          AND submission_status = 'APPROVED'
                          AND (financial_status != 'PAID' OR financial_status IS NULL)
                        ORDER BY created_at ASC, id ASC;
                        """,
                        (uid,),
                    )
                    rows = cursor.fetchall()
                    rem_db = amount_minor
                    for r in rows:
                        if rem_db <= 0:
                            break
                        oid_val = r["id"]
                        r_minor = int(r["reward_amount_minor"] or 0)
                        conn.execute(
                            """
                            UPDATE orders
                            SET financial_status = 'PAID', updated_at = ?
                            WHERE id = ?;
                            """,
                            (now_str, oid_val),
                        )
                        rem_db -= r_minor
            except Exception as exc:
                logger.warning("Error updating orders to PAID in SQLite: %s", exc)

        self.invalidate_orders_cache()
        self.invalidate_withdrawals_cache()
        self.invalidate_users_cache(uid)
        return True, "SUCCESS"

    def atomic_reject_payout(
        self,
        payout_code: str,
        admin_telegram_id: int,
        review_note: str,
    ) -> Tuple[bool, str]:
        """
        Atomically rejects payout, marks REJECTED, releases reserved paisa back to available,
        and logs PAYOUT_RELEASE in the ledger.
        """
        now_str = _get_utc_now_str()
        entry_code = f"TX-REL-{uuid.uuid4().hex[:8].upper()}"

        if not self.use_mock and self.client is not None:
            transaction = self.client.transaction()
            payout_ref = self.client.collection("withdrawals").document(payout_code)
            ledger_ref = self.client.collection("ledger_transactions").document(entry_code)
            txn_meta_cmp: Dict[str, Any] = {}

            @transactional
            def _txn(txn: Transaction) -> Tuple[bool, str]:
                p_snap = payout_ref.get(transaction=txn)
                if not p_snap.exists:
                    return False, "PAYOUT_NOT_FOUND"
                p_data = p_snap.to_dict() or {}
                if p_data.get("status") not in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING"):
                    return False, "INVALID_STATUS"

                uid = int(p_data["user_id"])
                amount_minor = int(p_data["amount_minor"])
                txn_meta_cmp["uid"] = uid
                txn_meta_cmp["amount_minor"] = amount_minor
                balance_ref = self.client.collection("balances").document(str(uid))
                b_snap = balance_ref.get(transaction=txn)
                b_data = b_snap.to_dict() or {}

                cur_reserved = int(b_data.get("reserved_paisa", 0))
                cur_avail = int(b_data.get("available_paisa", 0))
                cur_res_gpc = b_data.get("reserved_gpc", 0)
                cur_res_coupon = b_data.get("reserved_coupon", 0)

                r_gpc = p_data.get("reserved_gpc", 0)
                r_coupon = p_data.get("reserved_coupon", 0)

                new_reserved = max(0, cur_reserved - amount_minor)
                new_avail = cur_avail + amount_minor
                new_avail_gpc = _add_price(b_data.get("available_gpc", 0), r_gpc)
                new_avail_coupon = _add_price(b_data.get("available_coupon", 0), r_coupon)

                txn.update(balance_ref, {
                    "reserved_paisa": new_reserved,
                    "available_paisa": new_avail,
                    "available_gpc": new_avail_gpc,
                    "available_coupon": new_avail_coupon,
                    "gpc_balance": new_avail_gpc,
                    "coupon_balance": new_avail_coupon,
                    "reserved_gpc": _sub_price(cur_res_gpc, r_gpc),
                    "reserved_coupon": _sub_price(cur_res_coupon, r_coupon),
                    "active_payout_code": None,
                    "updated_at": now_str,
                })

                txn.update(payout_ref, {
                    "status": "REJECTED",
                    "reviewed_by": int(admin_telegram_id),
                    "reviewed_at": now_str,
                    "review_note": review_note,
                    "updated_at": now_str,
                })

                txn.set(ledger_ref, {
                    "entry_code": entry_code,
                    "user_id": uid,
                    "telegram_id": uid,
                    "entry_type": "PAYOUT_RELEASE",
                    "amount_minor": amount_minor,
                    "currency": "BDT",
                    "related_payout_id": payout_code,
                    "idempotency_key": f"rel_{payout_code}",
                    "created_by": str(admin_telegram_id),
                    "reason": f"Payout {payout_code} rejected: {review_note}",
                    "created_at": now_str,
                })
                return True, "SUCCESS"

            try:
                res = _txn(transaction)
                resolved_uid = txn_meta_cmp.get("uid")
                if res and (res[0] if isinstance(res, tuple) else res):
                    if resolved_uid is not None:
                        try:
                            snap_b = self.client.collection("balances").document(str(resolved_uid)).get()
                            if snap_b.exists:
                                self._sync_user_balance_aliases(resolved_uid, snap_b.to_dict() or {})
                        except Exception:
                            pass
                    self.invalidate_orders_cache()
                    self.invalidate_withdrawals_cache()
                    if resolved_uid is not None:
                        self.invalidate_users_cache(resolved_uid)
                return res
            except Exception as exc:
                exc_str = str(exc).lower()
                is_concurrency = (
                    "aborted" in exc_str
                    or "conflict" in exc_str
                    or "contention" in exc_str
                    or "already exists" in exc_str
                    or "transaction failed" in exc_str
                )
                if is_concurrency:
                    logger.warning("Firestore transaction contention in atomic_approve_payout (%s): %s", payout_code, exc)
                    return False, "TRANSACTION_CONCURRENCY_ERROR"
                logger.exception("Unexpected error in atomic_approve_payout (%s): %s", payout_code, exc)
                return False, f"TRANSACTION_FAILED: {exc}"

        # Mock / SQLite Mode
        fresh_p = self._read_fresh_doc("withdrawals", payout_code)
        p = dict(fresh_p) if isinstance(fresh_p, dict) else self._mock_data["withdrawals"].get(payout_code)
        if not p:
            return False, "PAYOUT_NOT_FOUND"
        p = dict(p)
        if p.get("status") not in ("REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING"):
            return False, "INVALID_STATUS"

        uid = int(p["user_id"])
        amount_minor = int(p["amount_minor"])
        fresh_b = self._read_fresh_doc("balances", str(uid))
        b = dict(fresh_b) if isinstance(fresh_b, dict) else dict(self._mock_data["balances"].setdefault(str(uid), {}))
        cur_reserved = int(b.get("reserved_paisa", 0))
        cur_avail = int(b.get("available_paisa", 0))
        cur_res_gpc = b.get("reserved_gpc", 0)
        cur_res_coupon = b.get("reserved_coupon", 0)

        r_gpc = p.get("reserved_gpc", 0)
        r_coupon = p.get("reserved_coupon", 0)
        new_avail_gpc = _add_price(b.get("available_gpc", 0), r_gpc)
        new_avail_coupon = _add_price(b.get("available_coupon", 0), r_coupon)

        b["reserved_paisa"] = max(0, cur_reserved - amount_minor)
        b["available_paisa"] = cur_avail + amount_minor
        b["available_gpc"] = new_avail_gpc
        b["available_coupon"] = new_avail_coupon
        b["gpc_balance"] = new_avail_gpc
        b["coupon_balance"] = new_avail_coupon
        b["reserved_gpc"] = _sub_price(cur_res_gpc, r_gpc)
        b["reserved_coupon"] = _sub_price(cur_res_coupon, r_coupon)
        b["active_payout_code"] = None
        b["updated_at"] = now_str
        self._sync_user_balance_aliases(uid, b)

        p["status"] = "REJECTED"
        p["reviewed_by"] = int(admin_telegram_id)
        p["reviewed_at"] = now_str
        p["review_note"] = review_note
        p["updated_at"] = now_str
        self._mock_data["withdrawals"][payout_code] = dict(p)

        self._mock_data["ledger_transactions"][entry_code] = {
            "entry_code": entry_code,
            "user_id": uid,
            "telegram_id": uid,
            "entry_type": "PAYOUT_RELEASE",
            "amount_minor": amount_minor,
            "currency": "BDT",
            "related_payout_id": payout_code,
            "idempotency_key": f"rel_{payout_code}",
            "created_by": str(admin_telegram_id),
            "reason": f"Payout {payout_code} rejected: {review_note}",
            "created_at": now_str,
        }
        self.invalidate_withdrawals_cache()
        self.invalidate_users_cache(uid)
        return True, "SUCCESS"

    def claim_refund_notification(
        self,
        order_code: str = "",
        order_id_normalized: str = "",
        user_id: Any = None,
    ) -> bool:
        """
        Atomically claims the right to send `⚠️ Order Refund Notification` for an order
        using fresh SQLite state + `INSERT OR IGNORE` into `refund_notifications` (UNIQUE order_id)
        and `kv_store`. Returns True strictly ONCE across retries, restarts, DB restores, and
        concurrent workers; returns False on every subsequent attempt.
        """
        code_clean = str(order_code or "").strip()
        norm_clean = str(order_id_normalized or "").strip().upper()
        primary_key = norm_clean or code_clean
        if not primary_key:
            return False

        now_iso = datetime.now(timezone.utc).isoformat()
        claim_doc_id = f"refund_notif:{primary_key}"
        alt_claim_doc_id = f"refund_notif:{code_clean}" if (code_clean and code_clean != primary_key) else ""
        uid_str = str(user_id).strip() if user_id is not None else ""

        with self._mock_lock:
            # 1. Check fresh SQLite order doc first
            fresh_order = None
            if code_clean:
                fresh_order = self._read_fresh_doc("orders", code_clean)
                if fresh_order is None:
                    raw_o = self._mock_data.get("orders", {}).get(code_clean)
                    if isinstance(raw_o, dict):
                        fresh_order = dict(raw_o)
            if isinstance(fresh_order, dict):
                if fresh_order.get("refund_notified") is True or bool(fresh_order.get("refund_notified_at")):
                    return False

            # 2. Check in-memory/fresh kv_store claim keys
            notif_col = self._mock_data.setdefault("refund_notifications", {})
            if claim_doc_id in notif_col or (alt_claim_doc_id and alt_claim_doc_id in notif_col):
                return False
            if self._read_fresh_doc("refund_notifications", claim_doc_id) is not None:
                return False
            if alt_claim_doc_id and self._read_fresh_doc("refund_notifications", alt_claim_doc_id) is not None:
                return False

            claim_payload = {
                "key": claim_doc_id,
                "order_code": code_clean,
                "order_id_normalized": norm_clean,
                "user_id": uid_str,
                "refund_notified": True,
                "refund_notified_at": now_iso,
            }

            # 3. Atomic SQLite INSERT OR IGNORE into dedicated refund_notifications table + kv_store
            if self._persist_enabled and getattr(self, "db", None) is not None:
                try:
                    serialized = json.dumps(claim_payload, default=str)
                    with self.db.transaction() as conn:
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
                        cur_tbl = conn.execute(
                            "INSERT OR IGNORE INTO refund_notifications (order_id, order_code, user_id, sent_at) VALUES (?, ?, ?, ?);",
                            (primary_key, code_clean, uid_str, now_iso),
                        )
                        if cur_tbl.rowcount == 0:
                            return False
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO kv_store (collection, doc_id, data_json, updated_at) VALUES (?, ?, ?, ?);",
                            ("refund_notifications", claim_doc_id, serialized, now_iso),
                        )
                        if cur.rowcount == 0:
                            return False
                        if alt_claim_doc_id:
                            conn.execute(
                                "INSERT OR IGNORE INTO kv_store (collection, doc_id, data_json, updated_at) VALUES (?, ?, ?, ?);",
                                ("refund_notifications", alt_claim_doc_id, serialized, now_iso),
                            )
                except Exception as exc:
                    logger.warning("claim_refund_notification SQLite claim failed for %s: %s", primary_key, exc)
                    return False

            notif_col[claim_doc_id] = dict(claim_payload)
            if alt_claim_doc_id:
                notif_col[alt_claim_doc_id] = dict(claim_payload)

            # 4. Mark order doc in SQLite as refunded & notified
            if code_clean and isinstance(fresh_order, dict):
                fresh_order["status"] = "refunded"
                fresh_order["refund_status"] = "refunded"
                fresh_order["submission_status"] = "REFUNDED"
                fresh_order["is_refunded"] = True
                fresh_order["refund_notified"] = True
                fresh_order["refund_notified_at"] = now_iso
                fresh_order["updated_at"] = now_iso
                self._mock_data["orders"][code_clean] = dict(fresh_order)
                if self._persist_enabled:
                    self._persist_doc("orders", code_clean, fresh_order)

            return True

    def atomic_refund_order(
        self,
        order_code: str,
        admin_telegram_id: int = 0,
        review_note: str = "",
        refund_source: str = "MANUAL_ADMIN",
    ) -> Tuple[bool, str]:
        """
        Atomically executes an order refund with balance reversal, idempotency, and debt recovery:
        - Strictly checks idempotency: returns (False, "ALREADY_REFUNDED") if already refunded or reversed.
        - If order was NOT credited, sets submission_status='REFUNDED', financial_status='NOT_ELIGIBLE', returns (True, "REFUNDED_UNCREDITED").
        - If order was CREDITED:
            * Deducts available_paisa down to min(cur_avail, reward_minor)
            * If cur_avail < reward_minor, records remainder in balance.outstanding_recovery_paisa
            * Increments refunded GPC/Coupon count and decrements available count
            * Updates order status to REFUNDED, financial_status to REVERSED, records reversed_paisa & unrecovered_paisa
            * Appends an immutable REVERSAL ledger entry
        """
        now_str = _get_utc_now_str()
        entry_code = f"TX-REV-{uuid.uuid4().hex[:8].upper()}"

        if not self.use_mock and self.client is not None and hasattr(self.client, "transaction"):
            transaction = self.client.transaction()
            order_ref = self.client.collection("orders").document(order_code)
            ledger_ref = self.client.collection("ledger_transactions").document(entry_code)

            @transactional
            def _txn(txn: Transaction) -> Tuple[bool, str]:
                o_snap = order_ref.get(transaction=txn)
                if not o_snap.exists:
                    return False, "ORDER_NOT_FOUND"
                o_data = o_snap.to_dict() or {}

                # Idempotency check: strictly refuse repeated deductions
                if (
                    str(o_data.get("submission_status") or "").upper() in ("REFUNDED", "VOIDED")
                    or str(o_data.get("status") or "").lower() in ("refunded", "voided")
                    or str(o_data.get("refund_status") or "").lower() in ("refunded", "voided")
                    or str(o_data.get("financial_status") or "").upper() in ("REVERSED", "REFUNDED", "VOIDED")
                    or o_data.get("is_refunded") is True
                    or o_data.get("refund_notified") is True
                    or bool(o_data.get("refund_notified_at"))
                ):
                    return False, "ALREADY_REFUNDED"

                f_status = o_data.get("financial_status")
                reward_minor = int(o_data.get("reward_amount_minor", 0))

                # If order was never credited (e.g. pending or rejected), mark refunded with zero deduction
                if f_status != "CREDITED" or reward_minor <= 0:
                    txn.update(order_ref, {
                        "status": "refunded",
                        "refund_status": "refunded",
                        "submission_status": "REFUNDED",
                        "financial_status": "NOT_ELIGIBLE" if f_status != "CREDITED" else "REVERSED",
                        "is_refunded": True,
                        "refunded_at": now_str,
                        "refund_source": refund_source,
                        "reversed_paisa": 0,
                        "unrecovered_paisa": 0,
                        "reviewed_by": int(admin_telegram_id),
                        "reviewed_at": now_str,
                        "review_note": review_note,
                        "updated_at": now_str,
                    })
                    return True, "REFUNDED_UNCREDITED"

                uid = int(o_data["user_id"])
                item_type = (o_data.get("item_type") or "GPC").strip().upper()

                balance_ref = self.client.collection("balances").document(str(uid))
                b_snap = balance_ref.get(transaction=txn)
                b_data = b_snap.to_dict() or {}

                cur_avail = int(b_data.get("available_paisa", 0))
                cur_debt = int(b_data.get("outstanding_recovery_paisa", 0))
                cur_refunded_bdt = int(b_data.get("refunded_balance_paisa", 0))

                # Option A: Deduct full original reward amount, allowing balance to become negative
                deducted_paisa = reward_minor
                new_avail = cur_avail - reward_minor
                new_debt = max(0, -new_avail)
                unrecovered_paisa = new_debt
                new_refunded_bdt = cur_refunded_bdt + reward_minor

                order_lp = self._resolve_order_product_units(o_data)
                updates: Dict[str, Any] = {
                    "available_paisa": new_avail,
                    "outstanding_recovery_paisa": new_debt,
                    "refunded_balance_paisa": new_refunded_bdt,
                    "updated_at": now_str,
                }
                if item_type == "GPC":
                    updates["available_gpc"] = _sub_price(b_data.get("available_gpc", 0), order_lp)
                    updates["refunded_gpc"] = _add_price(b_data.get("refunded_gpc", 0), order_lp)
                else:
                    updates["available_coupon"] = _sub_price(b_data.get("available_coupon", 0), order_lp)
                    updates["refunded_coupon"] = _add_price(b_data.get("refunded_coupon", 0), order_lp)

                txn.update(balance_ref, updates)

                txn.update(order_ref, {
                    "status": "refunded",
                    "refund_status": "refunded",
                    "submission_status": "REFUNDED",
                    "financial_status": "REVERSED",
                    "is_refunded": True,
                    "refunded_at": now_str,
                    "refund_source": refund_source,
                    "reversed_paisa": deducted_paisa,
                    "unrecovered_paisa": unrecovered_paisa,
                    "reviewed_by": int(admin_telegram_id),
                    "reviewed_at": now_str,
                    "review_note": review_note,
                    "reversal_tx_id": entry_code,
                    "updated_at": now_str,
                })

                txn.set(ledger_ref, {
                    "entry_code": entry_code,
                    "user_id": uid,
                    "telegram_id": uid,
                    "entry_type": "REVERSAL",
                    "amount_minor": -deducted_paisa,
                    "currency": "BDT",
                    "related_order_id": order_code,
                    "idempotency_key": f"rev_{order_code}",
                    "created_by": str(admin_telegram_id or refund_source),
                    "reason": f"Order {order_code} refunded ({refund_source}): {review_note}",
                    "created_at": now_str,
                })
                return True, "SUCCESS"

            try:
                res = _txn(transaction)
                if isinstance(res, tuple) and res[0] is True:
                    try:
                        o_snap = self.client.collection("orders").document(order_code).get()
                        o_uid = (o_snap.to_dict() or {}).get("user_id") if getattr(o_snap, "exists", False) else None
                        if o_uid is not None:
                            b_snap_after = self.client.collection("balances").document(str(o_uid)).get()
                            if getattr(b_snap_after, "exists", False):
                                self._sync_user_balance_aliases(o_uid, b_snap_after.to_dict() or {})
                    except Exception:
                        pass
                    self.invalidate_orders_cache()
                    self.invalidate_withdrawals_cache()
                    self.invalidate_disputes_cache()
                    self.invalidate_users_cache()
                    self._sync_refund_to_dispute(
                        order_code=order_code,
                        admin_telegram_id=admin_telegram_id,
                        review_note=review_note,
                        refund_source=refund_source,
                        deducted_paisa=deducted_paisa if "deducted_paisa" in locals() else 0,
                        unrecovered_paisa=unrecovered_paisa if "unrecovered_paisa" in locals() else 0,
                    )
                return res
            except Exception as exc:
                logger.warning("Transaction error in atomic_refund_order (%s): %s", order_code, exc)
                return False, "TRANSACTION_CONCURRENCY_ERROR"

        # Mock / SQLite Mode
        with self._mock_lock:
            fresh_o = self._read_fresh_doc("orders", order_code)
            o = dict(fresh_o) if isinstance(fresh_o, dict) else self._mock_data["orders"].get(order_code)
            if not o:
                return False, "ORDER_NOT_FOUND"
            o = dict(o)

            # Idempotency check: strictly refuse repeated deductions across workers/restarts
            if (
                str(o.get("submission_status") or "").upper() in ("REFUNDED", "VOIDED")
                or str(o.get("status") or "").lower() in ("refunded", "voided")
                or str(o.get("refund_status") or "").lower() in ("refunded", "voided")
                or str(o.get("financial_status") or "").upper() in ("REVERSED", "REFUNDED", "VOIDED")
                or o.get("is_refunded") is True
                or o.get("refund_notified") is True
                or bool(o.get("refund_notified_at"))
            ):
                self._mock_data["orders"][order_code] = dict(o)
                return False, "ALREADY_REFUNDED"

            f_status = o.get("financial_status")
            reward_minor = int(o.get("reward_amount_minor", 0))

            if f_status != "CREDITED" or reward_minor <= 0:
                uid_uncred = int(o.get("user_id") or o.get("telegram_id") or 0)
                prev_sub = str(o.get("submission_status") or "").upper()
                if prev_sub in ("PENDING_VERIFICATION", "PENDING") and reward_minor > 0 and uid_uncred:
                    b_cur = self.get_user_balance(uid_uncred)
                    cur_pend = int(b_cur.get("pending_paisa", 0))
                    new_pend = max(0, cur_pend - reward_minor)
                    self.update_balances(uid_uncred, pending_paisa=new_pend, updated_at=now_str)
                    if str(uid_uncred) in self._mock_data.get("balances", {}):
                        self._mock_data["balances"][str(uid_uncred)]["pending_paisa"] = new_pend
                        self._mock_data["balances"][str(uid_uncred)]["updated_at"] = now_str
                o["status"] = "refunded"
                o["refund_status"] = "refunded"
                o["submission_status"] = "REFUNDED"
                o["financial_status"] = "NOT_ELIGIBLE" if f_status != "CREDITED" else "REVERSED"
                o["is_refunded"] = True
                o["refunded_at"] = now_str
                o["refund_source"] = refund_source
                o["reversed_paisa"] = 0
                o["unrecovered_paisa"] = 0
                o["reviewed_by"] = int(admin_telegram_id)
                o["reviewed_at"] = now_str
                o["review_note"] = review_note
                o["updated_at"] = now_str
                self._mock_data["orders"][order_code] = dict(o)
                if self.db is not None:
                    try:
                        with self.db.transaction() as conn:
                            conn.execute(
                                """
                                UPDATE orders
                                SET submission_status = 'REFUNDED',
                                    financial_status = ?,
                                    reviewed_by = ?,
                                    reviewed_at = ?,
                                    review_note = ?,
                                    updated_at = ?
                                WHERE order_code = ?;
                                """,
                                (o["financial_status"], int(admin_telegram_id), now_str, review_note, now_str, order_code),
                            )
                    except Exception as db_exc:
                        logger.warning("DB sync error in atomic_refund_order uncredited (%s): %s", order_code, db_exc)
                self._sync_refund_to_dispute(
                    order_code=order_code,
                    admin_telegram_id=admin_telegram_id,
                    review_note=review_note,
                    refund_source=refund_source,
                    deducted_paisa=0,
                    unrecovered_paisa=0,
                )
                self.invalidate_orders_cache()
                self.invalidate_disputes_cache()
                if uid_uncred:
                    self.invalidate_users_cache(uid_uncred)
                return True, "REFUNDED_UNCREDITED"

            uid = int(o["user_id"])
            item_type = (o.get("item_type") or "GPC").strip().upper()
            order_lp = self._resolve_order_product_units(o)

            b = self.get_user_balance(uid)
            cur_avail = int(b.get("available_paisa", 0))
            cur_debt = int(b.get("outstanding_recovery_paisa", 0))
            cur_refunded_bdt = int(b.get("refunded_balance_paisa", 0))
            cur_gpc = b.get("available_gpc", 0)
            cur_coupon = b.get("available_coupon", 0)
            cur_ref_gpc = b.get("refunded_gpc", 0)
            cur_ref_coupon = b.get("refunded_coupon", 0)

            # Option A: Deduct full original reward amount, allowing balance to become negative
            deducted_paisa = reward_minor
            new_avail = cur_avail - reward_minor
            new_debt = max(0, -new_avail)
            unrecovered_paisa = new_debt

            new_refunded_bdt = cur_refunded_bdt + reward_minor
            if item_type == "GPC":
                new_avail_gpc = _sub_price(cur_gpc, order_lp)
                new_ref_gpc = _add_price(cur_ref_gpc, order_lp)
                new_avail_coupon = cur_coupon
                new_ref_coupon = cur_ref_coupon
            else:
                new_avail_coupon = _sub_price(cur_coupon, order_lp)
                new_ref_coupon = _add_price(cur_ref_coupon, order_lp)
                new_avail_gpc = cur_gpc
                new_ref_gpc = cur_ref_gpc

            # Instantly update balance in BalanceDAO / kv_store
            self.update_balances(
                uid,
                available_paisa=new_avail,
                outstanding_recovery_paisa=new_debt,
                refunded_balance_paisa=new_refunded_bdt,
                available_gpc=new_avail_gpc,
                refunded_gpc=new_ref_gpc,
                available_coupon=new_avail_coupon,
                refunded_coupon=new_ref_coupon,
                updated_at=now_str,
            )
            # Sync to in-memory mock storage
            b_dict = self._mock_data.setdefault("balances", {})
            b_dict[str(uid)] = {
                "user_id": uid,
                "telegram_id": uid,
                "available_paisa": new_avail,
                "reserved_paisa": int(b.get("reserved_paisa", 0) or 0),
                "lifetime_credited_paisa": int(b.get("lifetime_credited_paisa", 0) or 0),
                "lifetime_paid_paisa": int(b.get("lifetime_paid_paisa", 0) or 0),
                "outstanding_recovery_paisa": new_debt,
                "refunded_balance_paisa": new_refunded_bdt,
                "available_gpc": new_avail_gpc,
                "refunded_gpc": new_ref_gpc,
                "available_coupon": new_avail_coupon,
                "refunded_coupon": new_ref_coupon,
                "updated_at": now_str,
            }
            self._sync_user_balance_aliases(uid, b_dict[str(uid)])

            o["status"] = "refunded"
            o["refund_status"] = "refunded"
            o["submission_status"] = "REFUNDED"
            o["financial_status"] = "REVERSED"
            o["is_refunded"] = True
            o["refunded_at"] = now_str
            o["refund_source"] = refund_source
            o["reversed_paisa"] = deducted_paisa
            o["unrecovered_paisa"] = unrecovered_paisa
            o["reviewed_by"] = int(admin_telegram_id)
            o["reviewed_at"] = now_str
            o["review_note"] = review_note
            o["reversal_tx_id"] = entry_code
            o["updated_at"] = now_str
            self._mock_data["orders"][order_code] = dict(o)

            self._mock_data["ledger_transactions"][entry_code] = {
                "entry_code": entry_code,
                "user_id": uid,
                "telegram_id": uid,
                "entry_type": "REVERSAL",
                "amount_minor": -deducted_paisa,
                "currency": "BDT",
                "related_order_id": order_code,
                "idempotency_key": f"rev_{order_code}",
                "created_by": str(admin_telegram_id or refund_source),
                "reason": f"Order {order_code} refunded ({refund_source}): {review_note}",
                "created_at": now_str,
            }

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE orders
                            SET submission_status = 'REFUNDED',
                                financial_status = 'REVERSED',
                                reviewed_by = ?,
                                reviewed_at = ?,
                                review_note = ?,
                                updated_at = ?
                            WHERE order_code = ?;
                            """,
                            (int(admin_telegram_id), now_str, review_note, now_str, order_code),
                        )
                        u_exists = conn.execute("SELECT id FROM users WHERE id = ?;", (uid,)).fetchone()
                        if u_exists:
                            conn.execute(
                                """
                                INSERT OR IGNORE INTO ledger_entries (
                                    entry_code, user_id, entry_type, amount_minor, currency,
                                    related_order_id, idempotency_key, created_by, reason, created_at
                                ) VALUES (?, ?, 'REVERSAL', ?, 'BDT', ?, ?, ?, ?, ?);
                                """,
                                (
                                    entry_code,
                                    uid,
                                    -deducted_paisa,
                                    order_code,
                                    f"rev_{order_code}",
                                    str(admin_telegram_id or refund_source),
                                    f"Order {order_code} refunded ({refund_source}): {review_note}",
                                    now_str,
                                ),
                            )
                except Exception as db_exc:
                    logger.warning("DB sync error in atomic_refund_order (%s): %s", order_code, db_exc)

            self._sync_refund_to_dispute(
                order_code=order_code,
                admin_telegram_id=admin_telegram_id,
                review_note=review_note,
                refund_source=refund_source,
                deducted_paisa=deducted_paisa,
                unrecovered_paisa=unrecovered_paisa,
            )
            self.invalidate_orders_cache()
            self.invalidate_disputes_cache()
            self.invalidate_users_cache(uid)
            try:
                from app.services.user_service import UserService
                UserService.invalidate_user_cache(uid)
            except Exception:
                pass
            return True, "SUCCESS"

    # -------------------------------------------------------------------------
    # ORDER OPERATIONS
    # -------------------------------------------------------------------------

    def create_order(self, order_data: Dict[str, Any]) -> Dict[str, Any]:
        """Creates a new order document."""
        code = order_data.get("order_code") or f"ORD-{uuid.uuid4().hex[:8].upper()}"
        order_dict = dict(order_data)
        order_dict["order_code"] = code
        now_str = _get_utc_now_str()
        order_dict.setdefault("created_at", now_str)
        order_dict.setdefault("updated_at", now_str)

        self.invalidate_orders_cache()
        if not self.use_mock and self.client is not None:
            fs_doc = dict(order_dict)
            if fs_doc.get("expire_at") is not None:
                parsed_exp = _to_utc_datetime(fs_doc["expire_at"])
                if parsed_exp is not None:
                    fs_doc["expire_at"] = parsed_exp
            self.client.collection("orders").document(code).set(fs_doc)
            return order_dict

        self._mock_data["orders"][code] = order_dict
        return order_dict

    def get_order_by_code(self, order_code: str) -> Optional[Dict[str, Any]]:
        """Retrieves order by order_code."""
        if not self.use_mock and self.client is not None:
            doc = self.client.collection("orders").document(order_code).get()
            return doc.to_dict() if doc.exists else None
        return self._mock_data["orders"].get(order_code)

    def get_order_by_normalized_id(self, normalized_order_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves an order by its normalized Google Play Order ID (e.g. GPA.xxxx) regardless of status."""
        norm_id = str(normalized_order_id).strip().upper()
        if not norm_id:
            return None
        if not self.use_mock and self.client is not None:
            query = self.client.collection("orders").where("order_id_normalized", "==", norm_id).limit(1)
            docs = list(query.stream())
            return docs[0].to_dict() if docs else None
        for o in self._mock_data["orders"].values():
            if str(o.get("order_id_normalized")).strip().upper() == norm_id:
                return dict(o)
        return None

    def get_order_by_token_hash(self, token_hash: str) -> Optional[Dict[str, Any]]:
        """Retrieves order by purchase_token_hash."""
        if not token_hash:
            return None
        th = str(token_hash).strip()
        if not self.use_mock and self.client is not None:
            query = self.client.collection("orders").where("purchase_token_hash", "==", th).limit(1)
            docs = list(query.stream())
            return docs[0].to_dict() if docs else None
        for o in self._mock_data["orders"].values():
            if str(o.get("purchase_token_hash") or "").strip() == th:
                return dict(o)
        return None

    def get_order_by_purchase_token(self, token: str) -> Optional[Dict[str, Any]]:
        """Retrieves order by raw purchase token or hashed token."""
        if not token:
            return None
        tok_clean = str(token).strip()
        tok_hash = hashlib.sha256(tok_clean.encode("utf-8")).hexdigest()
        by_hash = self.get_order_by_token_hash(tok_hash)
        if by_hash:
            return by_hash
        # Fallback to direct match if raw token was stored
        return self.get_order_by_token_hash(tok_clean)

    def get_order_by_any_identifier(self, identifier: str) -> Optional[Dict[str, Any]]:
        """
        Finds order by order_code, order_id_normalized (GPA ID), or purchase token / token hash.
        """
        if not identifier:
            return None
        clean_id = str(identifier).strip()
        # 1. By order_code
        o = self.get_order_by_code(clean_id)
        if o:
            return o
        # 2. By normalized GPA ID
        o = self.get_order_by_normalized_id(clean_id)
        if o:
            return o
        # 3. By purchase token hash or raw purchase token
        o = self.get_order_by_token_hash(clean_id)
        if o:
            return o
        return self.get_order_by_purchase_token(clean_id)

    def check_duplicate_order_id(self, normalized_order_id: str) -> Optional[Dict[str, Any]]:
        """Checks if a normalized order ID is already approved or pending."""
        norm_id = str(normalized_order_id).strip().upper()
        if not norm_id:
            return None

        active_statuses = ["APPROVED", "PENDING_REVIEW", "UNDER_INVESTIGATION"]
        found_order = None
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("orders")
                .where("order_id_normalized", "==", norm_id)
                .where("submission_status", "in", active_statuses)
                .limit(1)
            )
            docs = list(query.stream())
            if docs:
                found_order = docs[0].to_dict()
        else:
            for o in self._mock_data["orders"].values():
                if o.get("order_id_normalized") == norm_id and o.get("submission_status") in active_statuses:
                    found_order = dict(o)
                    break

        if not found_order and self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    row = conn.execute(
                        """
                        SELECT * FROM orders
                        WHERE order_id_normalized = ?
                        AND submission_status IN ('APPROVED', 'PENDING_REVIEW', 'UNDER_INVESTIGATION')
                        LIMIT 1;
                        """,
                        (norm_id,),
                    ).fetchone()
                    if row:
                        found_order = dict(row)
            except Exception:
                pass

        if found_order:
            uid = found_order.get("user_id") or found_order.get("telegram_id")
            if uid and not found_order.get("username"):
                try:
                    u = self.get_user(int(uid))
                    if isinstance(u, dict):
                        if u.get("username"):
                            found_order["username"] = u["username"]
                        if u.get("first_name"):
                            found_order["first_name"] = u["first_name"]
                except Exception:
                    pass
            return found_order

        return None

    def check_token_duplicate(self, token_hash: str) -> Optional[Dict[str, Any]]:
        """Checks if purchase token hash has already been used in an active order."""
        if not token_hash:
            return None
        active_statuses = ["APPROVED", "PENDING_REVIEW", "UNDER_INVESTIGATION"]

        found_order = None
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("orders")
                .where("purchase_token_hash", "==", token_hash)
                .where("submission_status", "in", active_statuses)
                .limit(1)
            )
            docs = list(query.stream())
            if docs:
                found_order = docs[0].to_dict()
        else:
            for o in self._mock_data["orders"].values():
                if o.get("purchase_token_hash") == token_hash and o.get("submission_status") in active_statuses:
                    found_order = dict(o)
                    break

        if not found_order and self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    row = conn.execute(
                        """
                        SELECT * FROM orders
                        WHERE purchase_token_hash = ?
                        AND submission_status IN ('APPROVED', 'PENDING_REVIEW', 'UNDER_INVESTIGATION')
                        LIMIT 1;
                        """,
                        (token_hash,),
                    ).fetchone()
                    if row:
                        found_order = dict(row)
            except Exception:
                pass

        if found_order:
            uid = found_order.get("user_id") or found_order.get("telegram_id")
            if uid and not found_order.get("username"):
                try:
                    u = self.get_user(int(uid))
                    if isinstance(u, dict):
                        if u.get("username"):
                            found_order["username"] = u["username"]
                        if u.get("first_name"):
                            found_order["first_name"] = u["first_name"]
                except Exception:
                    pass
            return found_order

        return None

    def list_orders_for_user(self, user_id: Union[int, str], limit: int = 50) -> List[Dict[str, Any]]:
        """Lists recent orders submitted by a user with resilient fallbacks."""
        raw_uid = str(user_id).strip()
        try:
            uid: Union[int, str] = int(raw_uid)
        except (ValueError, TypeError):
            uid = raw_uid
        limit = max(1, limit)
        if not self.use_mock and self.client is not None:
            results: List[Dict[str, Any]] = []
            def _extract_doc(d):
                data = d.to_dict() or {}
                if "id" not in data or not data.get("id"):
                    data["id"] = d.id
                if "order_code" not in data or not data.get("order_code"):
                    data["order_code"] = d.id
                return data

            try:
                query = (
                    self.client.collection("orders")
                    .where("user_id", "==", uid)
                    .order_by("created_at", direction=firestore.Query.DESCENDING)
                    .limit(limit)
                )
                results = [_extract_doc(d) for d in query.stream()]
            except Exception as exc:
                logger.warning("Firestore list_orders_for_user ordered query failed, trying un-ordered query: %s", exc)
                try:
                    q_simple = self.client.collection("orders").where("user_id", "==", uid).limit(limit * 2)
                    results = [_extract_doc(d) for d in q_simple.stream()]
                except Exception as inner_exc:
                    logger.error("Firestore list_orders_for_user fallback failed: %s", inner_exc)
                    results = []

            if not results:
                try:
                    q_str = self.client.collection("orders").where("user_id", "==", str(uid)).limit(limit * 2)
                    results.extend([_extract_doc(d) for d in q_str.stream()])
                except Exception:
                    pass

            if not results:
                try:
                    q_tid = self.client.collection("orders").where("telegram_id", "==", uid).limit(limit * 2)
                    results.extend([_extract_doc(d) for d in q_tid.stream()])
                except Exception:
                    pass

            seen = set()
            deduped = []
            for r in results:
                code = r.get("order_code") or r.get("id") or r.get("order_id_normalized")
                if code and code not in seen:
                    seen.add(code)
                    deduped.append(r)
            deduped.sort(key=lambda x: str(x.get("created_at") or x.get("updated_at") or ""), reverse=True)
            return deduped[:limit]

        user_orders = [
            dict(o) for o in self._mock_data["orders"].values()
            if o.get("user_id") == uid or str(o.get("user_id")) == str(uid)
            or o.get("telegram_id") == uid or str(o.get("telegram_id")) == str(uid)
        ]
        user_orders.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        return user_orders[:limit]

    def get_lifetime_orders_for_user(
        self,
        user_id: Union[int, str],
        telegram_id: Optional[Union[int, str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Retrieves all historical order records for a user without limit.
        Checks candidate IDs across user_id and telegram_id (int and str) to guarantee
        that no orders are missed regardless of storage format or ID representation.
        """
        candidate_ids = set()
        for v in (user_id, telegram_id):
            if v is not None:
                try:
                    candidate_ids.add(int(v))
                except (ValueError, TypeError):
                    pass
                candidate_ids.add(str(v))

        orders_map: Dict[str, Dict[str, Any]] = {}

        if not self.use_mock and self.client is not None:
            for cid in candidate_ids:
                for field in ("user_id", "telegram_id"):
                    try:
                        query = self.client.collection("orders").where(field, "==", cid)
                        for doc in query.stream():
                            d = doc.to_dict()
                            if d:
                                key = str(d.get("order_code") or d.get("id") or doc.id)
                                orders_map[key] = d
                    except Exception as exc:
                        logger.error("Firestore get_lifetime_orders_for_user error (%s=%s): %s", field, cid, exc)
            return list(orders_map.values())

        int_candidates = {x for x in candidate_ids if isinstance(x, int)}
        str_candidates = {str(x) for x in candidate_ids}

        for o in self._mock_data.get("orders", {}).values():
            ouid = o.get("user_id")
            otid = o.get("telegram_id")
            match = False
            if ouid in candidate_ids or otid in candidate_ids:
                match = True
            elif str(ouid) in str_candidates or str(otid) in str_candidates:
                match = True
            else:
                try:
                    if int(ouid) in int_candidates or int(otid) in int_candidates:
                        match = True
                except (ValueError, TypeError):
                    pass

            if match:
                key = str(o.get("order_code") or o.get("id") or id(o))
                orders_map[key] = dict(o)

        return list(orders_map.values())

    def cleanup_expired_orders(self, now_dt: Optional[datetime] = None) -> int:
        """
        Cleans up expired orders whose 2-month expiration deadline has passed.
        In Firestore production, TTL policies automatically mark and purge documents on expire_at.
        This method executes on-demand cleanup and mock-mode TTL emulation.
        """
        if now_dt is None:
            now_dt = datetime.now(timezone.utc)
        elif now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

        if not self.use_mock and self.client is not None:
            try:
                query = self.client.collection("orders").where("expire_at", "<=", now_dt).limit(500)
                docs = list(query.stream())
                if not docs:
                    return 0
                batch = self.client.batch()
                count = 0
                for doc in docs:
                    batch.delete(doc.reference)
                    count += 1
                batch.commit()
                self.invalidate_orders_cache()
                logger.info("Firestore TTL cleanup: purged %d expired orders.", count)
                return count
            except Exception as exc:
                logger.error("Firestore cleanup_expired_orders error: %s", exc)
                return 0

        # Mock Mode
        orders = self._mock_data.get("orders", {})
        to_delete = []
        for code, o in orders.items():
            exp = o.get("expire_at") or o.get("expiration_date")
            exp_dt = _to_utc_datetime(exp)
            if exp_dt is not None and exp_dt <= now_dt:
                to_delete.append(code)
            elif isinstance(exp, str) and exp <= now_str:
                to_delete.append(code)
        for code in to_delete:
            del orders[code]
        if to_delete:
            logger.info("Mock TTL cleanup: purged %d expired orders.", len(to_delete))
        return len(to_delete)

    # -------------------------------------------------------------------------
    # WITHDRAWAL (PAYOUT) QUEUE OPERATIONS
    # -------------------------------------------------------------------------

    def list_payout_queue(self, status: str = "REQUESTED") -> List[Dict[str, Any]]:
        """Lists payout queue ordered strictly FIFO (created_at ASCENDING)."""
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("withdrawals")
                .where("status", "==", status)
                .order_by("created_at", direction=firestore.Query.ASCENDING)
            )
            return [d.to_dict() for d in query.stream()]

        queue = [p for p in self._mock_data["withdrawals"].values() if p.get("status") == status]
        queue.sort(key=lambda x: x.get("created_at", ""))
        return queue

    def get_payout_by_code(self, payout_code: str) -> Optional[Dict[str, Any]]:
        """Retrieves payout request by code."""
        if not self.use_mock and self.client is not None:
            doc = self.client.collection("withdrawals").document(payout_code).get()
            if doc.exists:
                data = doc.to_dict() or {}
                if "id" not in data:
                    data["id"] = data.get("payout_code") or doc.id
                return data
            return None
        p = self._mock_data["withdrawals"].get(payout_code)
        if p and isinstance(p, dict) and "id" not in p:
            p = dict(p)
            p["id"] = p.get("payout_code") or payout_code
        return p

    def list_payouts_for_user(self, user_id: Union[int, str], limit: int = 50) -> List[Dict[str, Any]]:
        """Lists payouts for a given user ordered newest first, with robust multi-field matching."""
        raw_uid = str(user_id).strip()
        try:
            uid: Union[int, str] = int(raw_uid)
        except (ValueError, TypeError):
            uid = raw_uid
        limit = max(1, limit)
        if not self.use_mock and self.client is not None:
            results: List[Dict[str, Any]] = []
            def _extract_payout_doc(d):
                data = d.to_dict() or {}
                if "id" not in data or not data.get("id"):
                    data["id"] = d.id
                if "payout_code" not in data or not data.get("payout_code"):
                    data["payout_code"] = d.id
                return data

            try:
                query = (
                    self.client.collection("withdrawals")
                    .where("user_id", "==", uid)
                    .order_by("created_at", direction=firestore.Query.DESCENDING)
                    .limit(limit)
                )
                results = [_extract_payout_doc(d) for d in query.stream()]
            except Exception as exc:
                logger.warning("Firestore list_payouts_for_user ordered query failed, trying un-ordered query: %s", exc)
                try:
                    q_simple = self.client.collection("withdrawals").where("user_id", "==", uid).limit(limit * 2)
                    results = [_extract_payout_doc(d) for d in q_simple.stream()]
                except Exception as inner_exc:
                    logger.error("Firestore list_payouts_for_user fallback failed: %s", inner_exc)
                    results = []

            if not results:
                try:
                    q_str = self.client.collection("withdrawals").where("user_id", "==", str(uid)).limit(limit * 2)
                    results.extend([_extract_payout_doc(d) for d in q_str.stream()])
                except Exception:
                    pass

            if not results:
                try:
                    q_tid = self.client.collection("withdrawals").where("telegram_id", "==", uid).limit(limit * 2)
                    results.extend([_extract_payout_doc(d) for d in q_tid.stream()])
                except Exception:
                    pass

            seen = set()
            deduped = []
            for r in results:
                code = r.get("payout_code") or r.get("id")
                if code and code not in seen:
                    seen.add(code)
                    deduped.append(r)
            deduped.sort(key=lambda x: str(x.get("created_at") or x.get("updated_at") or ""), reverse=True)
            return deduped[:limit]

        with self._mock_lock:
            user_payouts = [
                dict(p) for p in self._mock_data["withdrawals"].values()
                if p.get("user_id") == uid or p.get("telegram_id") == uid
                or str(p.get("user_id")) == str(uid) or str(p.get("telegram_id")) == str(uid)
            ]
            seen = set()
            deduped = []
            for p in user_payouts:
                code = p.get("payout_code") or p.get("id")
                if code and code not in seen:
                    seen.add(code)
                    deduped.append(p)
            deduped.sort(key=lambda x: str(x.get("created_at") or x.get("updated_at") or ""), reverse=True)
            return deduped[:limit]

    def orders_exist_with_currency(self, currency_code: str) -> bool:
        """Checks if any historical order exists with the specified currency code."""
        code_norm = (currency_code or "").strip().upper()
        if not self.use_mock and self.client is not None:
            try:
                docs = list(self.client.collection("orders").where("currency", "==", code_norm).limit(1).stream())
                return len(docs) > 0
            except Exception:
                pass
        orders = self._mock_data.get("orders", {})
        for o in orders.values():
            if str(o.get("currency", "")).upper() == code_norm:
                return True
        return False

    def orders_exist_with_pricing_rule(self, rule_id: str) -> bool:
        """Checks if any historical order exists referencing the specified pricing rule ID."""
        rid = (rule_id or "").strip()
        if not self.use_mock and self.client is not None:
            try:
                docs = list(self.client.collection("orders").where("applied_pricing_rule_id", "==", rid).limit(1).stream())
                return len(docs) > 0
            except Exception:
                pass
        orders = self._mock_data.get("orders", {})
        for o in orders.values():
            if str(o.get("applied_pricing_rule_id", "")) == rid:
                return True
        return False

    # -------------------------------------------------------------------------
    # SETTINGS & AUDIT
    # -------------------------------------------------------------------------

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Reads a system setting value. Delegates data access to SettingsDAO."""
        if hasattr(self, "settings_dao") and self.settings_dao is not None:
            return self.settings_dao.get_value(key, default=default)
        if not self.use_mock and self.client is not None:
            doc = self.client.collection("settings").document(key).get()
            if doc.exists:
                return (doc.to_dict() or {}).get("value", default)
            return default
        s = self._mock_data["settings"].get(key)
        return s.get("value", default) if s else default

    def get_setting_record(self, key: str) -> Optional[Dict[str, Any]]:
        """Reads full setting document with metadata. Delegates to SettingsDAO."""
        if hasattr(self, "settings_dao") and self.settings_dao is not None:
            return self.settings_dao.get(key)
        if not self.use_mock and self.client is not None:
            doc = self.client.collection("settings").document(key).get()
            if doc.exists:
                return doc.to_dict() or {}
            return None
        return self._mock_data["settings"].get(key)

    def set_setting(
        self,
        key: str,
        value: str,
        updated_by: str = "SYSTEM",
        version: Optional[int] = None,
        reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Sets a system setting value. Delegates data access to SettingsDAO."""
        if hasattr(self, "settings_dao") and self.settings_dao is not None:
            return self.settings_dao.set(
                key=key,
                value=value,
                updated_by=updated_by,
                version=version,
                reason=reason,
            )
        payload = {
            "key": key,
            "value": str(value),
            "updated_by": str(updated_by),
            "updated_at": _get_utc_now_str(),
            "version": version or 1,
        }
        if reason:
            payload["reason"] = str(reason).strip()
        try:
            from app.database.daos.settings_dao import SettingsDAO
            SettingsDAO.invalidate_cache()
        except Exception:
            pass
        if not self.use_mock and self.client is not None:
            self.client.collection("settings").document(key).set(payload)
            return payload
        self._mock_data["settings"][key] = payload
        return payload

    def get_or_init_setting(self, key: str, default_value: str, updated_by: str = "SYSTEM_INIT") -> str:
        """
        Atomically initializes a setting if absent and returns its persistent value.
        Guaranteed atomic across multiple concurrent workers/processes.
        """
        if not self.use_mock and self.client is not None:
            doc_ref = self.client.collection("settings").document(key)
            try:
                doc_ref.create({
                    "key": key,
                    "value": str(default_value),
                    "updated_by": str(updated_by),
                    "created_at": _get_utc_now_str(),
                    "updated_at": _get_utc_now_str(),
                })
                return str(default_value)
            except Exception:
                snap = doc_ref.get()
                if snap.exists:
                    return str((snap.to_dict() or {}).get("value", default_value))
                return str(default_value)

        s = self._mock_data["settings"].get(key)
        if s is None:
            payload = {
                "key": key,
                "value": str(default_value),
                "updated_by": str(updated_by),
                "created_at": _get_utc_now_str(),
                "updated_at": _get_utc_now_str(),
            }
            self._mock_data["settings"][key] = payload
            return str(default_value)
        return str(s.get("value", default_value) if isinstance(s, dict) else s)

    def init_setting_atomic(self, key: str, value: str, updated_by: str = "SYSTEM_INIT") -> Tuple[bool, str]:
        """
        Atomically creates a setting document ONLY if it does not already exist.
        Returns (True, value) if successfully created.
        Returns (False, existing_value) if the setting was already present.
        """
        if not self.use_mock and self.client is not None:
            doc_ref = self.client.collection("settings").document(key)
            try:
                doc_ref.create({
                    "key": key,
                    "value": str(value),
                    "updated_by": str(updated_by),
                    "created_at": _get_utc_now_str(),
                    "updated_at": _get_utc_now_str(),
                })
                return True, str(value)
            except Exception:
                snap = doc_ref.get()
                if snap.exists:
                    existing = (snap.to_dict() or {}).get("value", value)
                    return False, str(existing)
                return False, str(value)

        with self._mock_lock:
            s = self._mock_data["settings"].get(key)
            if s is None:
                payload = {
                    "key": key,
                    "value": str(value),
                    "updated_by": str(updated_by),
                    "created_at": _get_utc_now_str(),
                    "updated_at": _get_utc_now_str(),
                }
                self._mock_data["settings"][key] = payload
                return True, str(value)
            existing_val = s.get("value") if isinstance(s, dict) else s
            return False, str(existing_val)

    def get_all_settings(self) -> Dict[str, str]:
        """Returns all system settings as key-value pairs. Delegates to SettingsDAO."""
        if hasattr(self, "settings_dao") and self.settings_dao is not None:
            return self.settings_dao.get_all_values()
        if not self.use_mock and self.client is not None:
            docs = self.client.collection("settings").stream()
            return {d.id: (d.to_dict() or {}).get("value", "") for d in docs}
        return {k: v.get("value", "") for k, v in self._mock_data["settings"].items()}

    def get_all_setting_records(self) -> Dict[str, Dict[str, Any]]:
        """Returns all system settings documents with metadata. Delegates to SettingsDAO."""
        if hasattr(self, "settings_dao") and self.settings_dao is not None:
            return self.settings_dao.get_all()
        return {k: dict(v) for k, v in self._mock_data["settings"].items()}

    def record_audit(
        self,
        actor_telegram_id: Optional[int] = None,
        action: str = "",
        entity_type: str = "",
        entity_id: Optional[str] = None,
        details: Optional[str] = None,
        actor_id: Optional[str] = None,
    ) -> None:
        """Records an audit trail event supporting canonical actor_id and actor_telegram_id. Delegates to AuditDAO."""
        if hasattr(self, "audit_dao") and self.audit_dao is not None:
            self.audit_dao.append_log({
                "actor_id": actor_id,
                "actor_telegram_id": actor_telegram_id,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "details": details,
            })
            return
        log_id = f"AUD-{uuid.uuid4().hex[:12].upper()}"
        resolved_actor_id = actor_id or (f"telegram:{actor_telegram_id}" if actor_telegram_id is not None else "")
        resolved_telegram_id = actor_telegram_id
        if resolved_telegram_id is None and resolved_actor_id:
            try:
                if resolved_actor_id.startswith("telegram:"):
                    resolved_telegram_id = int(resolved_actor_id.split(":", 1)[1])
                elif resolved_actor_id.isdigit():
                    resolved_telegram_id = int(resolved_actor_id)
            except Exception:
                resolved_telegram_id = None

        payload = {
            "id": log_id,
            "actor_id": resolved_actor_id,
            "actor_telegram_id": int(resolved_telegram_id) if resolved_telegram_id is not None else 0,
            "action": action,
            "entity_type": entity_type,
            "entity_id": str(entity_id) if entity_id else None,
            "details": details,
            "created_at": _get_utc_now_str(),
        }
        if not self.use_mock and self.client is not None:
            self.client.collection("audit_logs").document(log_id).set(payload)
            return
        self._mock_data["audit_logs"][log_id] = payload

    def log_audit_event(
        self,
        action: str,
        actor_id: int,
        target_type: str,
        target_id: Optional[str] = None,
        details: Optional[Any] = None,
    ) -> None:
        """Alias for record_audit."""
        det_str = str(details) if isinstance(details, (dict, list)) else details
        self.record_audit(
            actor_telegram_id=actor_id,
            action=action,
            entity_type=target_type,
            entity_id=target_id,
            details=det_str,
        )

    # -------------------------------------------------------------------------
    # PERSISTENT ADMIN SESSIONS
    # -------------------------------------------------------------------------

    def get_admin_session(self, token_digest: str) -> Optional[Dict[str, Any]]:
        """Retrieves an admin session document by token digest."""
        if not token_digest:
            return None
        if not self.use_mock and self.client is not None:
            try:
                doc = self.client.collection("admin_sessions").document(token_digest).get()
                if doc.exists:
                    return doc.to_dict()
                return None
            except Exception as exc:
                logger.warning("Firestore get_admin_session failed: %s", exc)
                return None
        return self._mock_data.get("admin_sessions", {}).get(token_digest)

    def save_admin_session(self, token_digest: str, session_data: Dict[str, Any]) -> None:
        """Saves or updates an admin session document by token digest."""
        if not token_digest or not session_data:
            return
        clean_data = dict(session_data)
        clean_data["token_digest"] = token_digest
        if not self.use_mock and self.client is not None:
            try:
                self.client.collection("admin_sessions").document(token_digest).set(clean_data, merge=True)
                return
            except Exception as exc:
                logger.warning("Firestore save_admin_session failed: %s", exc)
                return
        self._mock_data.setdefault("admin_sessions", {})[token_digest] = clean_data

    def delete_admin_session(self, token_digest: str) -> None:
        """Deletes an admin session document."""
        if not token_digest:
            return
        if not self.use_mock and self.client is not None:
            try:
                self.client.collection("admin_sessions").document(token_digest).delete()
                return
            except Exception as exc:
                logger.warning("Firestore delete_admin_session failed: %s", exc)
                return
        self._mock_data.get("admin_sessions", {}).pop(token_digest, None)

    def revoke_all_admin_sessions(self, user_id: Optional[int] = None) -> int:
        """Revokes all active admin sessions (or for a specific user_id)."""
        count = 0
        if not self.use_mock and self.client is not None:
            try:
                query = self.client.collection("admin_sessions")
                if user_id is not None:
                    query = query.where("user_id", "==", int(user_id))
                docs = list(query.stream())
                for d in docs:
                    d.reference.delete()
                    count += 1
                return count
            except Exception as exc:
                logger.warning("Firestore revoke_all_admin_sessions failed: %s", exc)
                return count
        sessions = self._mock_data.setdefault("admin_sessions", {})
        to_del = [
            digest for digest, sess in sessions.items()
            if user_id is None or sess.get("user_id") == int(user_id)
        ]
        for d in to_del:
            sessions.pop(d, None)
            count += 1
        return count

    # -------------------------------------------------------------------------
    # ADMIN PASSWORD RECOVERY CODES
    # -------------------------------------------------------------------------

    def get_admin_recovery_code(self, admin_id: int) -> Optional[Dict[str, Any]]:
        """Retrieves an active password recovery record by admin_id."""
        if not admin_id:
            return None
        doc_key = str(admin_id)
        if not self.use_mock and self.client is not None:
            try:
                doc = self.client.collection("admin_recovery_codes").document(doc_key).get()
                if doc.exists:
                    return doc.to_dict()
                return None
            except Exception as exc:
                logger.warning("Firestore get_admin_recovery_code failed: %s", exc)
                return None
        return self._mock_data.get("admin_recovery_codes", {}).get(doc_key)

    def save_admin_recovery_code(self, admin_id: int, recovery_data: Dict[str, Any]) -> None:
        """Saves or updates a password recovery record for admin_id."""
        if not admin_id or not recovery_data:
            return
        doc_key = str(admin_id)
        clean_data = dict(recovery_data)
        clean_data["admin_id"] = int(admin_id)
        if not self.use_mock and self.client is not None:
            try:
                self.client.collection("admin_recovery_codes").document(doc_key).set(clean_data, merge=True)
                return
            except Exception as exc:
                logger.warning("Firestore save_admin_recovery_code failed: %s", exc)
                return
        self._mock_data.setdefault("admin_recovery_codes", {})[doc_key] = clean_data

    def delete_admin_recovery_code(self, admin_id: int) -> None:
        """Deletes a consumed or expired recovery record."""
        if not admin_id:
            return
        doc_key = str(admin_id)
        if not self.use_mock and self.client is not None:
            try:
                self.client.collection("admin_recovery_codes").document(doc_key).delete()
                return
            except Exception as exc:
                logger.warning("Firestore delete_admin_recovery_code failed: %s", exc)
                return
        self._mock_data.setdefault("admin_recovery_codes", {}).pop(doc_key, None)

    # -------------------------------------------------------------------------
    # SUPPORT TICKETS & DISPUTES
    # -------------------------------------------------------------------------

    def create_support_ticket(
        self,
        ticket_code: str,
        user_id: int,
        telegram_id: int,
        message: str,
        subject: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Creates a customer support ticket."""
        now_str = _get_utc_now_str()
        payload = {
            "ticket_code": ticket_code,
            "user_id": int(user_id),
            "telegram_id": int(telegram_id),
            "subject": subject,
            "message": message,
            "status": "OPEN",
            "admin_reply": None,
            "replied_by": None,
            "replied_at": None,
            "created_at": now_str,
        }
        if not self.use_mock and self.client is not None:
            self.client.collection("support_records").document(ticket_code).set(payload)
            return payload
        self._mock_data["support_records"][ticket_code] = payload
        return payload

    def list_open_support_tickets(self) -> List[Dict[str, Any]]:
        """Lists open support tickets."""
        if not self.use_mock and self.client is not None:
            query = self.client.collection("support_records").where("status", "==", "OPEN")
            return [d.to_dict() for d in query.stream()]
        return [t for t in self._mock_data["support_records"].values() if t.get("status") == "OPEN"]

    def list_user_support_tickets(self, user_id: int, limit: int = 5) -> List[Dict[str, Any]]:
        """Lists tickets for a specific user."""
        uid = int(user_id)
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("support_records")
                .where("user_id", "==", uid)
                .order_by("created_at", direction=firestore.Query.DESCENDING)
                .limit(limit)
            )
            return [d.to_dict() for d in query.stream()]
        tix = [t for t in self._mock_data["support_records"].values() if t.get("user_id") == uid]
        tix.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return tix[:limit]

    def resolve_support_ticket(self, ticket_code: str, admin_id: int, reply: str) -> bool:
        """Resolves a support ticket with admin reply."""
        now_str = _get_utc_now_str()
        updates = {
            "admin_reply": reply.strip(),
            "replied_by": int(admin_id),
            "replied_at": now_str,
            "status": "RESOLVED",
            "updated_at": now_str,
        }
        if not self.use_mock and self.client is not None:
            self.client.collection("support_records").document(ticket_code).update(updates)
            return True
        if ticket_code in self._mock_data["support_records"]:
            self._mock_data["support_records"][ticket_code].update(updates)
            return True
        return False

    def create_dispute(self, dispute_data: Dict[str, Any]) -> Dict[str, Any]:
        """Creates a dispute record."""
        code = dispute_data.get("dispute_code") or f"DSP-{uuid.uuid4().hex[:8].upper()}"
        d = dict(dispute_data)
        d["dispute_code"] = code
        d.setdefault("created_at", _get_utc_now_str())
        self.invalidate_disputes_cache()
        if not self.use_mock and self.client is not None:
            self.client.collection("disputes").document(code).set(d)
            return d
        self._mock_data.setdefault("disputes", {})[code] = d
        return d

    def list_open_disputes(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Lists open disputes."""
        if not self.use_mock and self.client is not None:
            query = self.client.collection("disputes").where("status", "==", "OPEN").limit(limit)
            return [d.to_dict() for d in query.stream()]
        disputes = [d for d in self._mock_data.get("disputes", {}).values() if d.get("status") == "OPEN"]
        return disputes[:limit]

    def get_dispute_by_order(self, order_id_or_code: Any) -> Optional[Dict[str, Any]]:
        """Retrieves an open dispute for a given order by order_code or order_id."""
        s_val = str(order_id_or_code).strip()
        if not self.use_mock and self.client is not None:
            try:
                query = self.client.collection("disputes").where("order_code", "==", s_val).where("status", "==", "OPEN").limit(1)
                results = [d.to_dict() for d in query.stream()]
                if results:
                    return results[0]
            except Exception:
                pass
            try:
                int_id = int(s_val)
                query2 = self.client.collection("disputes").where("order_id", "==", int_id).where("status", "==", "OPEN").limit(1)
                results2 = [d.to_dict() for d in query2.stream()]
                if results2:
                    return results2[0]
            except (ValueError, Exception):
                pass
            return None
        for d in self._mock_data.get("disputes", {}).values():
            if (str(d.get("order_code")) == s_val or str(d.get("order_id")) == s_val) and d.get("status") == "OPEN":
                return d
        return None

    def _sync_refund_to_dispute(
        self,
        order_code: str,
        admin_telegram_id: int = 0,
        review_note: str = "",
        refund_source: str = "MANUAL_ADMIN",
        deducted_paisa: int = 0,
        unrecovered_paisa: int = 0,
    ) -> None:
        """Ensures refunded order is synced to the disputes collection for Refunds & Disputes visibility."""
        try:
            now_str = _get_utc_now_str()
            o_data = self.get_order_by_code(order_code) or {}
            uid = o_data.get("user_id") or o_data.get("telegram_id")
            uid_int = int(uid) if uid is not None and str(uid).isdigit() else uid
            gpa_id = o_data.get("order_id_normalized") or o_data.get("order_id") or o_data.get("developer_reference")
            rev_paisa = deducted_paisa or int(o_data.get("reversed_paisa") or o_data.get("reward_amount_minor") or 0)
            unrec = unrecovered_paisa or int(o_data.get("unrecovered_paisa") or 0)

            # Check if an existing open dispute exists for this order
            existing_dsp = self.get_dispute_by_order(order_code)
            if existing_dsp and existing_dsp.get("dispute_code"):
                self.update_dispute_status(
                    dispute_code=existing_dsp["dispute_code"],
                    new_status="REVERSED",
                    admin_id=admin_telegram_id,
                    reason=review_note or f"Order refunded ({refund_source})",
                )
                return

            dsp_code = f"REF-{order_code}"
            dsp_payload = {
                "dispute_code": dsp_code,
                "order_code": order_code,
                "order_id": gpa_id,
                "user_id": uid_int,
                "telegram_id": uid_int,
                "category": "ORDER_REFUND",
                "reason": review_note or f"Order refunded ({refund_source})",
                "status": "REVERSED",
                "refund_source": refund_source,
                "reversed_paisa": rev_paisa,
                "unrecovered_paisa": unrec,
                "created_at": o_data.get("refunded_at") or now_str,
                "refunded_at": o_data.get("refunded_at") or now_str,
                "opened_by": int(admin_telegram_id),
                "opened_by_admin": f"Admin_{admin_telegram_id}" if admin_telegram_id else "System",
                "actor_id": f"system:{str(refund_source).lower()}",
                "is_order_refund": True,
            }

            if not self.use_mock and self.client is not None:
                self.client.collection("disputes").document(dsp_code).set(dsp_payload, merge=True)
            else:
                with self._mock_lock:
                    self._mock_data.setdefault("disputes", {})[dsp_code] = dsp_payload
            self.invalidate_disputes_cache()
        except Exception as exc:
            logger.warning("Failed to sync refund to dispute for order %s: %s", order_code, exc)

    def resolve_dispute(self, dispute_code: str, admin_id: int, decision: str, notes: str) -> bool:
        """Resolves an open dispute."""
        status = "REVERSED" if decision == "REVERSE" else "UPHELD"
        now_str = _get_utc_now_str()
        updates = {
            "status": status,
            "admin_notes": notes.strip(),
            "resolved_by": int(admin_id),
            "resolved_at": now_str,
            "updated_at": now_str,
        }
        self.invalidate_disputes_cache()
        if not self.use_mock and self.client is not None:
            self.client.collection("disputes").document(dispute_code).update(updates)
            return True
        if dispute_code in self._mock_data.get("disputes", {}):
            self._mock_data["disputes"][dispute_code].update(updates)
            return True
        return False

    def get_dispute(self, dispute_code: str) -> Optional[Dict[str, Any]]:
        """Retrieves a single dispute by its dispute_code or ID, falling back to refunded order."""
        if not dispute_code or not str(dispute_code).strip():
            return None
        code = str(dispute_code).strip()
        col = self.get_collection_name("disputes")
        if not self.use_mock and self.client is not None:
            try:
                doc = self.client.collection(col).document(code).get()
                if doc.exists:
                    return doc.to_dict()
                query = self.client.collection(col).where("dispute_code", "==", code).limit(1)
                docs = list(query.stream())
                if docs:
                    return docs[0].to_dict()
            except Exception as exc:
                logger.warning("Error fetching dispute %s: %s", code, exc)
        else:
            with self._mock_lock:
                for d in self._mock_data.get("disputes", {}).values():
                    if str(d.get("dispute_code") or "") == code or str(d.get("id") or "") == code:
                        return dict(d)
                raw = self._mock_data.get("disputes", {}).get(code)
                if raw is not None:
                    return dict(raw)

        # Fallback for REF-{order_code} or refunded order
        target_ocode = code[4:] if code.startswith("REF-") else code
        o = self.get_order_by_code(target_ocode)
        if o and (
            o.get("is_refunded") is True
            or str(o.get("submission_status") or "").upper() == "REFUNDED"
            or str(o.get("financial_status") or "").upper() in ("REVERSED", "REFUNDED")
        ):
            uid = o.get("user_id") or o.get("telegram_id")
            uid_int = int(uid) if uid is not None and str(uid).isdigit() else uid
            gpa_id = o.get("order_id_normalized") or o.get("order_id") or o.get("developer_reference")
            return {
                "dispute_code": f"REF-{target_ocode}",
                "order_code": target_ocode,
                "order_id": gpa_id,
                "user_id": uid_int,
                "telegram_id": uid_int,
                "category": "ORDER_REFUND",
                "reason": o.get("review_note") or o.get("reversal_reason") or "Order refunded and balance reversed",
                "status": "REVERSED",
                "refund_source": o.get("refund_source") or "MANUAL_ADMIN",
                "reversed_paisa": o.get("reversed_paisa") or o.get("reward_amount_minor") or 0,
                "unrecovered_paisa": o.get("unrecovered_paisa", 0),
                "created_at": o.get("refunded_at") or o.get("reviewed_at") or o.get("updated_at") or o.get("created_at"),
                "refunded_at": o.get("refunded_at") or o.get("reviewed_at") or o.get("updated_at"),
                "opened_by": o.get("reviewed_by") or 0,
                "opened_by_admin": f"Admin_{o.get('reviewed_by')}" if o.get("reviewed_by") else "System",
                "actor_id": f"system:{str(o.get('refund_source') or 'refund').lower()}",
                "is_order_refund": True,
            }
        return None

    def _gather_all_dispute_and_refund_records(self) -> List[Dict[str, Any]]:
        """Gathers all disputes and refunded orders with TTL caching, deduplicating so each order appears once."""
        now = time.time()
        if not self.use_mock:
            with self._repo_cache_lock:
                cached_entry = self._disputes_cache
                if cached_entry.get("docs") is not None and (now - cached_entry.get("timestamp", 0.0)) < self.DISPUTES_CACHE_TTL:
                    return [dict(d) for d in cached_entry["docs"]]

        col = self.get_collection_name("disputes")
        docs: List[Dict[str, Any]] = []

        if not self.use_mock and self.client is not None:
            try:
                for d in self.client.collection(col).stream():
                    data = d.to_dict()
                    if isinstance(data, dict):
                        docs.append(dict(data))
            except Exception as exc:
                if is_quota_exceeded_error(exc):
                    logger.warning("Firestore disputes stream hit quota (429): %s", exc)
                    with self._repo_cache_lock:
                        if self._disputes_cache.get("docs"):
                            logger.info("Serving stale cached disputes as 429 quota fallback.")
                            return [dict(d) for d in self._disputes_cache["docs"]]
                else:
                    logger.warning("Error fetching disputes collection: %s", exc)
        else:
            with self._mock_lock:
                docs = [dict(d) for d in self._mock_data.get("disputes", {}).values() if isinstance(d, dict)]

        # Ensure all existing dispute records have integer paisa and amount_bdt normalized
        for d in docs:
            if isinstance(d, dict):
                amt_p = d.get("reversed_paisa") if d.get("reversed_paisa") is not None else (
                    d.get("amount_paisa") if d.get("amount_paisa") is not None else (
                        d.get("reward_paisa") if d.get("reward_paisa") is not None else d.get("amount_minor", 0)
                    )
                )
                try:
                    amt_int = int(amt_p)
                except (ValueError, TypeError):
                    amt_int = 0
                d["reversed_paisa"] = amt_int
                d["amount_paisa"] = amt_int
                d["amount_bdt"] = round(float(amt_int) / 100.0, 2)
                if not d.get("order_id") and d.get("order_code"):
                    d["order_id"] = d.get("order_code")

        seen_order_codes = {str(d.get("order_code") or "").strip() for d in docs if d.get("order_code")}
        seen_dispute_codes = {str(d.get("dispute_code") or d.get("id") or "").strip() for d in docs}

        # Scan orders for refunded orders not yet registered in disputes
        refunded_orders: List[Dict[str, Any]] = []

        # 1. Scan in-memory cached orders first for instant zero-latency retrieval
        cached_orders = self._orders_cache.get("docs") if hasattr(self, "_orders_cache") and isinstance(self._orders_cache, dict) else None
        if cached_orders and isinstance(cached_orders, list):
            for o_dict in cached_orders:
                if isinstance(o_dict, dict):
                    if (
                        o_dict.get("is_refunded") is True
                        or str(o_dict.get("submission_status") or "").upper() == "REFUNDED"
                        or str(o_dict.get("status") or "").upper() in ("REFUNDED", "REVERSED")
                        or str(o_dict.get("financial_status") or "").upper() in ("REVERSED", "REFUNDED", "VOIDED")
                        or int(o_dict.get("reversed_paisa") or 0) > 0
                        or bool(o_dict.get("refund_source"))
                    ):
                        code = str(o_dict.get("order_code") or "").strip()
                        if code and code not in seen_order_codes:
                            seen_order_codes.add(code)
                            refunded_orders.append(dict(o_dict))

        # 2. Database collection scan
        orders_col = self.get_collection_name("orders") if hasattr(self, "get_collection_name") else "orders"
        if not self.use_mock and self.client is not None:
            try:
                query_pairs = (
                    ("is_refunded", True),
                    ("submission_status", "REFUNDED"),
                    ("status", "REFUNDED"),
                    ("financial_status", "REVERSED"),
                    ("financial_status", "REFUNDED"),
                    ("financial_status", "VOIDED"),
                )
                for q_field, q_val in query_pairs:
                    try:
                        for d in self.client.collection(orders_col).where(q_field, "==", q_val).stream():
                            o_dict = d.to_dict()
                            if isinstance(o_dict, dict):
                                code = str(o_dict.get("order_code") or "").strip()
                                if code and code not in seen_order_codes:
                                    seen_order_codes.add(code)
                                    refunded_orders.append(dict(o_dict))
                    except Exception as q_exc:
                        logger.warning("Error querying refunded orders by %s=%s: %s", q_field, q_val, q_exc)
            except Exception as exc:
                logger.warning("Error scanning refunded orders in list_disputes_paginated: %s", exc)
        else:
            with self._mock_lock:
                for o_dict in self._mock_data.get("orders", {}).values():
                    if isinstance(o_dict, dict):
                        if (
                            o_dict.get("is_refunded") is True
                            or str(o_dict.get("submission_status") or "").upper() == "REFUNDED"
                            or str(o_dict.get("status") or "").upper() in ("REFUNDED", "REVERSED")
                            or str(o_dict.get("financial_status") or "").upper() in ("REVERSED", "REFUNDED", "VOIDED")
                            or int(o_dict.get("reversed_paisa") or 0) > 0
                            or bool(o_dict.get("refund_source"))
                        ):
                            code = str(o_dict.get("order_code") or "").strip()
                            if code and code not in seen_order_codes:
                                seen_order_codes.add(code)
                                refunded_orders.append(dict(o_dict))

        # Convert missing refunded orders into unified dispute records
        for ro in refunded_orders:
            ocode = ro.get("order_code")
            dsp_code = f"REF-{ocode}"
            if dsp_code in seen_dispute_codes:
                continue
            seen_dispute_codes.add(dsp_code)
            uid = ro.get("user_id") or ro.get("telegram_id")
            uid_int = int(uid) if uid is not None and str(uid).isdigit() else uid
            gpa_id = ro.get("order_id_normalized") or ro.get("order_id") or ro.get("developer_reference")
            reason = ro.get("review_note") or ro.get("reversal_reason") or "Order refunded and balance reversed"
            created_ts = ro.get("refunded_at") or ro.get("reviewed_at") or ro.get("updated_at") or ro.get("created_at") or _get_utc_now_str()
            rev_p = ro.get("reversed_paisa") or ro.get("reward_amount_minor") or ro.get("reward_paisa") or 0
            try:
                rev_p_int = int(rev_p)
            except (ValueError, TypeError):
                rev_p_int = 0
            rev_bdt = round(float(rev_p_int) / 100.0, 2)
            u_name = ro.get("username")
            f_name = ro.get("first_name")
            display_user = f"@{u_name}" if u_name else (f_name or f"User {uid_int}")

            docs.append({
                "dispute_code": dsp_code,
                "order_code": ocode,
                "order_id": gpa_id or ocode,
                "user_id": uid_int,
                "telegram_id": uid_int,
                "username": u_name,
                "user_display": display_user,
                "category": "ORDER_REFUND",
                "reason": reason,
                "notes": reason,
                "status": "REVERSED",
                "refund_source": ro.get("refund_source") or "MANUAL_ADMIN",
                "reversed_paisa": rev_p_int,
                "amount_paisa": rev_p_int,
                "amount_bdt": rev_bdt,
                "unrecovered_paisa": ro.get("unrecovered_paisa", 0),
                "created_at": created_ts,
                "refunded_at": ro.get("refunded_at") or created_ts,
                "opened_by": ro.get("reviewed_by") or 0,
                "opened_by_admin": f"Admin_{ro.get('reviewed_by')}" if ro.get("reviewed_by") else "System",
                "actor_id": f"system:{str(ro.get('refund_source') or 'refund').lower()}",
                "is_order_refund": True,
            })

        with self._repo_cache_lock:
            self.__class__._disputes_cache["docs"] = [dict(d) for d in docs if isinstance(d, dict)]
            self.__class__._disputes_cache["timestamp"] = time.time()
        return docs

    def list_disputes_paginated(
        self,
        status: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Lists disputes and refunded orders with optional status filtering and pagination."""
        all_docs = self._gather_all_dispute_and_refund_records()

        docs = all_docs
        if status and status.upper() not in ("ALL", ""):
            st = status.upper()
            if st in ("REVERSED", "REFUNDED"):
                docs = [d for d in docs if str(d.get("status") or "").upper() in ("REVERSED", "REFUNDED")]
            else:
                docs = [d for d in docs if str(d.get("status") or "").upper() == st]

        docs.sort(key=lambda x: str(x.get("created_at") or x.get("refunded_at") or ""), reverse=True)
        total = len(docs)
        return [dict(d) for d in docs[offset : offset + limit]], total

    def get_dispute_stats(self) -> Dict[str, int]:
        """Returns aggregate statistics across all disputes and refunded orders."""
        all_docs = self._gather_all_dispute_and_refund_records()
        counts = {
            "total": len(all_docs),
            "open": 0,
            "in_review": 0,
            "resolved": 0,
            "reversed": 0,
            "refunded": 0,
            "dismissed": 0,
        }
        for d in all_docs:
            s = str(d.get("status") or "OPEN").upper()
            if s == "OPEN":
                counts["open"] += 1
            elif s in ("IN_REVIEW", "UNDER_REVIEW"):
                counts["in_review"] += 1
            elif s in ("RESOLVED", "UPHELD"):
                counts["resolved"] += 1
            elif s in ("REVERSED", "REFUNDED"):
                counts["reversed"] += 1
                counts["refunded"] += 1
            elif s == "DISMISSED":
                counts["dismissed"] += 1
        return counts

    def update_dispute_status(
        self,
        dispute_code: str,
        new_status: str,
        admin_id: int,
        reason: Optional[str] = None,
    ) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
        """Updates dispute status through validated state transitions."""
        d = self.get_dispute(dispute_code)
        if not d:
            return False, f"Dispute '{dispute_code}' not found.", None

        cur_status = str(d.get("status") or "OPEN").upper()
        target_status = str(new_status or "").strip().upper()

        allowed_statuses = {"OPEN", "UNDER_REVIEW", "RESOLVED", "UPHELD", "REVERSED", "DISMISSED"}
        if target_status not in allowed_statuses:
            return False, f"Invalid dispute status '{new_status}'. Allowed: {', '.join(sorted(allowed_statuses))}.", None

        # State transition validation
        valid_transitions = {
            "OPEN": {"UNDER_REVIEW", "RESOLVED", "UPHELD", "REVERSED", "DISMISSED"},
            "UNDER_REVIEW": {"OPEN", "RESOLVED", "UPHELD", "REVERSED", "DISMISSED"},
            "RESOLVED": {"UNDER_REVIEW", "OPEN"},
            "UPHELD": {"UNDER_REVIEW", "OPEN"},
            "REVERSED": {"UNDER_REVIEW", "OPEN"},
            "DISMISSED": {"UNDER_REVIEW", "OPEN"},
        }

        if target_status == cur_status:
            return False, f"Dispute is already in status '{cur_status}'.", None

        allowed_next = valid_transitions.get(cur_status, set())
        if target_status not in allowed_next:
            return False, f"Invalid dispute transition from '{cur_status}' to '{target_status}'.", None

        now_str = _get_utc_now_str()
        updates = {
            "status": target_status,
            "updated_at": now_str,
            "resolved_by": int(admin_id),
        }
        if reason:
            updates["admin_notes"] = str(reason).strip()
            updates["resolution_reason"] = str(reason).strip()
        if target_status in ("RESOLVED", "UPHELD", "REVERSED", "DISMISSED"):
            updates["resolved_at"] = now_str

        col = self.get_collection_name("disputes")
        code = str(d.get("dispute_code") or dispute_code)
        self.invalidate_disputes_cache()
        if not self.use_mock and self.client is not None:
            self.client.collection(col).document(code).update(updates)
        if code in self._mock_data.get("disputes", {}):
            self._mock_data["disputes"][code].update(updates)

        updated_doc = dict(d)
        updated_doc.update(updates)
        return True, None, updated_doc

    # -------------------------------------------------------------------------
    # ADMIN NOTES MANAGEMENT (Phase 3, Milestone 3.2)
    # -------------------------------------------------------------------------

    def create_admin_note(
        self,
        user_id: Union[int, str],
        note_text: str,
        admin_id: int,
        category: str = "GENERAL",
        admin_username: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Creates an immutable administrative note for a user."""
        note_id = f"NOTE-{uuid.uuid4().hex[:10].upper()}"
        now_str = _get_utc_now_str()
        raw_u = str(user_id).strip()
        uid_val: Union[int, str] = int(raw_u) if raw_u.lstrip("-").isdigit() else raw_u
        doc = {
            "note_id": note_id,
            "id": note_id,
            "user_id": uid_val,
            "telegram_id": uid_val,
            "admin_id": int(admin_id),
            "admin_username": admin_username or f"Admin_{admin_id}",
            "actor_id": f"telegram:{admin_id}",
            "note": str(note_text).strip(),
            "category": str(category or "GENERAL").strip().upper(),
            "created_at": now_str,
            "updated_at": now_str,
        }
        col_name = self.get_collection_name("admin_notes")
        if not self.use_mock and self.client is not None:
            self.client.collection(col_name).document(note_id).set(doc)
            return doc
        self._mock_data.setdefault("admin_notes", {})[note_id] = doc
        return doc

    def list_admin_notes(
        self,
        user_id: Union[int, str],
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Lists admin notes associated with a given user ordered newest first."""
        raw_u = str(user_id).strip()
        uid: Union[int, str] = int(raw_u) if raw_u.lstrip("-").isdigit() else raw_u
        if not self.use_mock and self.client is not None:
            col_name = self.get_collection_name("admin_notes")
            query = self.client.collection(col_name).where("user_id", "==", uid)
            docs = [d.to_dict() for d in query.stream()]
            docs.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
            total = len(docs)
            return docs[offset : offset + limit], total

        notes = [
            dict(n) for n in self._mock_data.get("admin_notes", {}).values()
            if str(n.get("user_id") if n.get("user_id") is not None else n.get("telegram_id") or "").strip() == str(uid)
        ]
        notes.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        total = len(notes)
        return notes[offset : offset + limit], total

    def get_admin_note(self, note_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a single admin note by ID."""
        nid = str(note_id).strip()
        if not self.use_mock and self.client is not None:
            col_name = self.get_collection_name("admin_notes")
            doc = self.client.collection(col_name).document(nid).get()
            if doc.exists:
                return doc.to_dict()
            return None
        for n in self._mock_data.get("admin_notes", {}).values():
            if str(n.get("note_id") or "") == nid:
                return dict(n)
        raw = self._mock_data.get("admin_notes", {}).get(nid)
        return dict(raw) if raw is not None else None

    # -------------------------------------------------------------------------
    # USER CONVENIENCE OPERATIONS
    # -------------------------------------------------------------------------

    def list_users(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Lists registered users ordered newest first."""
        if not self.use_mock and self.client is not None:
            query = self.client.collection("users").order_by("created_at", direction=firestore.Query.DESCENDING).limit(limit)
            return [d.to_dict() for d in query.stream()]
        users = list(self._mock_data["users"].values())
        users.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return users[:limit]

    def count_referrals(self, telegram_id: int) -> int:
        """Counts referrals registered under this telegram_id."""
        tid = int(telegram_id)
        if not self.use_mock and self.client is not None:
            query = self.client.collection("users").where("referred_by", "==", tid).count()
            results = query.get()
            return int(results[0][0].value) if results else 0
        return sum(1 for u in self._mock_data["users"].values() if u.get("referred_by") == tid)

    # -------------------------------------------------------------------------
    # BALANCE CONVENIENCE OPERATIONS
    # -------------------------------------------------------------------------

    def update_balances(self, user_id: Union[int, str], **fields: Any) -> None:
        """Updates balance document fields for a user. Delegates data access to BalanceDAO."""
        if hasattr(self, "balance_dao") and self.balance_dao is not None:
            self.balance_dao.update_balance_fields(user_id, **fields)
            return
        raw_s = str(user_id).strip()
        uid_val: Union[int, str] = int(raw_s) if raw_s.lstrip("-").isdigit() else raw_s
        doc_id = str(uid_val)
        fields["updated_at"] = _get_utc_now_str()
        if not self.use_mock and self.client is not None:
            self.client.collection("balances").document(doc_id).set(fields, merge=True)
            return
        b = self._mock_data["balances"].setdefault(doc_id, {"user_id": uid_val, "telegram_id": uid_val})
        b.update(fields)

    # -------------------------------------------------------------------------
    # ORDER CONVENIENCE OPERATIONS
    # -------------------------------------------------------------------------

    def update_order(self, order_code: str, **fields: Any) -> None:
        """Updates order fields."""
        fields["updated_at"] = _get_utc_now_str()
        self.invalidate_orders_cache()
        if not self.use_mock and self.client is not None:
            self.client.collection("orders").document(order_code).update(fields)
            return
        if order_code in self._mock_data["orders"]:
            self._mock_data["orders"][order_code].update(fields)

    def update_payout(self, payout_code: str, **fields: Any) -> None:
        """Updates payout fields."""
        fields["updated_at"] = _get_utc_now_str()
        self.invalidate_withdrawals_cache()
        if not self.use_mock and self.client is not None:
            self.client.collection("withdrawals").document(payout_code).update(fields)
            return
        if payout_code in self._mock_data["withdrawals"]:
            self._mock_data["withdrawals"][payout_code].update(fields)

    def list_ledger_transactions_for_user(self, user_id: Union[int, str], limit: int = 50) -> List[Dict[str, Any]]:
        """Lists ledger transactions for a user. Delegates to LedgerDAO."""
        if hasattr(self, "ledger_dao") and self.ledger_dao is not None:
            return self.ledger_dao.list_entries(user_id=user_id, limit=limit)
        raw_uid = str(user_id).strip()
        try:
            uid: Union[int, str] = int(raw_uid)
        except (ValueError, TypeError):
            uid = raw_uid
        if not self.use_mock and self.client is not None:
            results = []
            try:
                query = (
                    self.client.collection("ledger_transactions")
                    .where("user_id", "==", uid)
                    .order_by("created_at", direction=firestore.Query.DESCENDING)
                    .limit(limit)
                )
                results = [d.to_dict() for d in query.stream()]
            except Exception:
                try:
                    q_simple = self.client.collection("ledger_transactions").where("user_id", "==", uid).limit(limit * 2)
                    results = [d.to_dict() for d in q_simple.stream()]
                except Exception:
                    results = []
            results.sort(key=lambda x: str(x.get("created_at") or x.get("timestamp") or ""), reverse=True)
            return results[:limit]
        txs = [
            t for t in self._mock_data["ledger_transactions"].values()
            if str(t.get("user_id") or "").strip().lower() == str(uid).lower()
        ]
        txs.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        return txs[:limit]

    def count_orders_for_user(self, user_id: int) -> int:
        """Counts total orders submitted by a user."""
        uid = int(user_id)
        if not self.use_mock and self.client is not None:
            query = self.client.collection("orders").where("user_id", "==", uid).count()
            results = query.get()
            return int(results[0][0].value) if results else 0
        return sum(1 for o in self._mock_data["orders"].values() if o.get("user_id") == uid)

    def get_pending_orders(self, limit: int = 20, include_gpc: bool = False) -> List[Dict[str, Any]]:
        """Retrieves orders waiting for review."""
        if not self.use_mock and self.client is not None:
            if include_gpc:
                query = (
                    self.client.collection("orders")
                    .where("submission_status", "in", ["PENDING_REVIEW", "PENDING_VERIFICATION"])
                    .order_by("created_at", direction=firestore.Query.ASCENDING)
                    .limit(limit)
                )
                return [d.to_dict() for d in query.stream()]
            else:
                query = (
                    self.client.collection("orders")
                    .where("submission_status", "==", "PENDING_REVIEW")
                    .order_by("created_at", direction=firestore.Query.ASCENDING)
                    .limit(limit * 2)
                )
                res = []
                for d in query.stream():
                    data = d.to_dict()
                    itype = str(data.get("item_type") or "").strip().upper()
                    if itype not in ("GPC", "COUPON"):
                        res.append(data)
                        if len(res) >= limit:
                            break
                return res
        if include_gpc:
            pending = [
                o for o in self._mock_data["orders"].values()
                if o.get("submission_status") in ("PENDING_REVIEW", "PENDING_VERIFICATION")
            ]
        else:
            pending = [
                o for o in self._mock_data["orders"].values()
                if o.get("submission_status") == "PENDING_REVIEW"
                and (not o.get("item_type") or str(o.get("item_type")).strip().upper() not in ("GPC", "COUPON"))
            ]
        pending.sort(key=lambda x: x.get("created_at", ""))
        return pending[:limit]

    def count_pending_orders(self) -> int:
        """Counts pending orders."""
        if not self.use_mock and self.client is not None:
            query = self.client.collection("orders").where("submission_status", "==", "PENDING_REVIEW").count()
            results = query.get()
            return int(results[0][0].value) if results else 0
        return sum(1 for o in self._mock_data["orders"].values() if o.get("submission_status") == "PENDING_REVIEW")

    def list_refunded_orders(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        """Lists refunded or reversed orders for user."""
        uid = int(user_id)
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("orders")
                .where("user_id", "==", uid)
                .where("financial_status", "==", "REVERSED")
                .limit(limit)
            )
            return [d.to_dict() for d in query.stream()]
        refunded = [
            o for o in self._mock_data["orders"].values()
            if o.get("user_id") == uid and (o.get("submission_status") in ("REFUNDED", "REJECTED") or o.get("financial_status") in ("REVERSED", "REFUNDED"))
        ]
        refunded.sort(key=lambda x: x.get("updated_at") or x.get("created_at", ""), reverse=True)
        return refunded[:limit]

    def list_rejected_orders(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        """Lists rejected orders for user."""
        uid = int(user_id)
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("orders")
                .where("user_id", "==", uid)
                .where("submission_status", "==", "REJECTED")
                .limit(limit)
            )
            return [d.to_dict() for d in query.stream()]
        rej = [
            o for o in self._mock_data["orders"].values()
            if o.get("user_id") == uid and o.get("submission_status") == "REJECTED"
        ]
        rej.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return rej[:limit]

    # -------------------------------------------------------------------------
    # PAYOUT CONVENIENCE OPERATIONS
    # -------------------------------------------------------------------------

    def get_user_active_payout(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Finds active payout for user in queue."""
        uid = int(user_id)
        active_statuses = ["REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"]
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("withdrawals")
                .where("user_id", "==", uid)
                .where("status", "in", active_statuses)
                .limit(1)
            )
            docs = list(query.stream())
            if not docs:
                return None
            data = docs[0].to_dict() or {}
            if "id" not in data:
                data["id"] = data.get("payout_code") or docs[0].id
            return data
        for p in self._mock_data["withdrawals"].values():
            if p.get("user_id") == uid and p.get("status") in active_statuses:
                res = dict(p)
                if "id" not in res:
                    res["id"] = res.get("payout_code")
                return res
        return None

    def get_payout_queue_position(self, payout_identifier: Any) -> int:
        """Calculates 1-based FIFO position for payout."""
        p_code = str(payout_identifier)
        active_statuses = ["REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"]
        if not self.use_mock and self.client is not None:
            p = self.get_payout_by_code(p_code)
            if not p:
                return 1
            t_time = p.get("created_at", "")
            query = (
                self.client.collection("withdrawals")
                .where("status", "in", active_statuses)
                .where("created_at", "<=", t_time)
            )
            return len(list(query.stream())) or 1

        pos = 0
        for w in self._mock_data["withdrawals"].values():
            if w.get("status") in active_statuses:
                pos += 1
                if str(w.get("payout_code")) == p_code or str(w.get("id")) == p_code:
                    return pos
        return max(1, pos)

    def count_pending_payouts(self) -> int:
        """Counts pending payouts in the queue."""
        active_statuses = ["REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"]
        if not self.use_mock and self.client is not None:
            query = self.client.collection("withdrawals").where("status", "in", active_statuses).count()
            results = query.get()
            return int(results[0][0].value) if results else 0
        return sum(1 for w in self._mock_data["withdrawals"].values() if w.get("status") in active_statuses)

    def list_orders_paginated(
        self,
        status: Optional[str] = None,
        item_type: Optional[str] = None,
        search: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        sort_by: Optional[str] = None,
        sort_dir: Optional[str] = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Lists orders with server-side filtering, searching, date filtering, sorting, and pagination."""
        limit = max(1, min(limit, 100))
        offset = max(0, offset)

        now = time.time()
        all_docs = None

        if not self.use_mock and self.client is not None:
            with self._repo_cache_lock:
                cached = self._orders_cache
                if cached.get("docs") is not None and (now - cached.get("timestamp", 0.0)) < self.ORDERS_CACHE_TTL:
                    all_docs = [dict(d) for d in cached["docs"]]

            if all_docs is None:
                coll = self.client.collection("orders")
                try:
                    all_docs = [d.to_dict() for d in coll.order_by("created_at", direction=firestore.Query.DESCENDING).stream()]
                except Exception as exc:
                    if is_quota_exceeded_error(exc):
                        logger.warning("Firestore list_orders_paginated hit quota (429): %s", exc)
                        with self._repo_cache_lock:
                            if self._orders_cache.get("docs"):
                                logger.info("Serving stale cached orders as 429 quota fallback.")
                                all_docs = [dict(d) for d in self._orders_cache["docs"]]
                            else:
                                raise
                    else:
                        logger.warning("Firestore order_by('created_at') query fallback to unindexed stream: %s", exc)
                        try:
                            all_docs = [d.to_dict() for d in coll.stream()]
                        except Exception as exc2:
                            if is_quota_exceeded_error(exc2):
                                logger.warning("Firestore list_orders_paginated stream hit quota (429): %s", exc2)
                                with self._repo_cache_lock:
                                    if self._orders_cache.get("docs"):
                                        all_docs = [dict(d) for d in self._orders_cache["docs"]]
                                    else:
                                        raise
                            else:
                                logger.error("Firestore stream failed in list_orders_paginated: %s", exc2)
                                all_docs = []

                if all_docs is not None:
                    with self._repo_cache_lock:
                        self.__class__._orders_cache["docs"] = [dict(d) for d in all_docs if isinstance(d, dict)]
                        self.__class__._orders_cache["timestamp"] = time.time()
        else:
            with self._mock_lock:
                all_docs = [dict(o) for o in self._mock_data.get("orders", {}).values()]

        # Ensure all records are non-None dicts
        all_docs = [dict(d) for d in all_docs if isinstance(d, dict)]

        # Filter by status (case-insensitive across submission_status and status fields)
        if status and status.upper() not in ("ALL", ""):
            target_status = status.upper()
            if target_status in ("PENDING", "PENDING_REVIEW"):
                pending_set = {"PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "SUBMITTED"}
                all_docs = [
                    o for o in all_docs
                    if str(o.get("submission_status") or o.get("status") or "").upper() in pending_set
                ]
            else:
                all_docs = [
                    o for o in all_docs
                    if str(o.get("submission_status") or o.get("status") or "").upper() == target_status
                ]

        # Filter by item_type (case-insensitive: GPC, COUPON)
        if item_type and item_type.upper() not in ("ALL", ""):
            target_type = item_type.upper()
            all_docs = [
                o for o in all_docs
                if str(o.get("item_type") or "").upper() == target_type
            ]

        # Filter by date range (start_date, end_date) against created_at or purchase_date
        if start_date and str(start_date).strip():
            s_date = str(start_date).strip()
            all_docs = [
                o for o in all_docs
                if str(o.get("created_at") or o.get("purchase_date") or "")[:10] >= s_date
            ]
        if end_date and str(end_date).strip():
            e_date = str(end_date).strip()
            all_docs = [
                o for o in all_docs
                if str(o.get("created_at") or o.get("purchase_date") or "")[:10] <= e_date
            ]

        # Filter by search term
        if search and search.strip():
            s_term = search.strip().lower()
            all_docs = [
                o for o in all_docs
                if s_term in str(o.get("order_code", "")).lower()
                or s_term in str(o.get("user_id", "")).lower()
                or s_term in str(o.get("telegram_id", "")).lower()
                or s_term in str(o.get("order_id_normalized", "")).lower()
                or s_term in str(o.get("developer_reference", "")).lower()
            ]

        # Sorting
        sort_field = (sort_by or "created_at").strip().lower()
        reverse = (sort_dir or "desc").strip().lower() == "desc"

        def _sort_key(doc: Dict[str, Any]) -> Any:
            if not isinstance(doc, dict):
                return ""
            if sort_field in ("created_at", "updated_at", "purchase_date"):
                val = doc.get(sort_field)
                if isinstance(val, (datetime, date)):
                    return val.isoformat()
                return str(val or "")
            if sort_field in ("order_value_usd", "total_price", "list_price"):
                for k in ("order_value_usd", "total_price", "list_price", "rounded_amount", "amount_usd"):
                    v = doc.get(k)
                    if v is not None:
                        val = _to_safe_float(v)
                        if val > 0:
                            return val
                return 0.0
            if sort_field in ("reward_amount_bdt", "reward_amount_minor", "amount_minor"):
                for k in ("reward_amount_minor", "reward_amount_paisa", "amount_minor"):
                    v = doc.get(k)
                    if v is not None:
                        try:
                            return int(v)
                        except Exception:
                            pass
                v = doc.get("reward_amount_bdt") or doc.get("amount_bdt")
                if v is not None:
                    try:
                        return int(_to_safe_float(v) * 100)
                    except Exception:
                        pass
                return 0
            if sort_field == "order_code":
                return str(doc.get("order_code") or "")
            val = doc.get("created_at")
            if isinstance(val, (datetime, date)):
                return val.isoformat()
            return str(val or "")

        all_docs.sort(key=_sort_key, reverse=reverse)
        total = len(all_docs)
        return all_docs[offset : offset + limit], total

    def list_withdrawals_paginated(
        self,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Lists withdrawals with server-side filtering, searching, and pagination. Enforces FIFO for pending."""
        limit = max(1, min(limit, 100))
        offset = max(0, offset)
        active_statuses = {"REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"}

        now = time.time()
        all_docs = None

        if not self.use_mock and self.client is not None:
            with self._repo_cache_lock:
                cached = self._withdrawals_cache
                if cached.get("docs") is not None and (now - cached.get("timestamp", 0.0)) < self.WITHDRAWALS_CACHE_TTL:
                    all_docs = [dict(d) for d in cached["docs"]]

            if all_docs is None:
                coll = self.client.collection("withdrawals")
                try:
                    all_docs = [d.to_dict() for d in coll.order_by("created_at", direction=firestore.Query.DESCENDING).stream()]
                except Exception as exc:
                    if is_quota_exceeded_error(exc):
                        logger.warning("Firestore list_withdrawals_paginated hit quota (429): %s", exc)
                        with self._repo_cache_lock:
                            if self._withdrawals_cache.get("docs"):
                                logger.info("Serving stale cached withdrawals as 429 quota fallback.")
                                all_docs = [dict(d) for d in self._withdrawals_cache["docs"]]
                            else:
                                raise
                    else:
                        logger.warning("Firestore withdrawals stream fallback: %s", exc)
                        try:
                            all_docs = [d.to_dict() for d in coll.stream()]
                        except Exception as exc2:
                            if is_quota_exceeded_error(exc2):
                                logger.warning("Firestore withdrawals stream hit quota (429): %s", exc2)
                                with self._repo_cache_lock:
                                    if self._withdrawals_cache.get("docs"):
                                        all_docs = [dict(d) for d in self._withdrawals_cache["docs"]]
                                    else:
                                        raise
                            else:
                                logger.error("Firestore stream failed in list_withdrawals_paginated: %s", exc2)
                                all_docs = []

                if all_docs is not None:
                    with self._repo_cache_lock:
                        self.__class__._withdrawals_cache["docs"] = [dict(d) for d in all_docs if isinstance(d, dict)]
                        self.__class__._withdrawals_cache["timestamp"] = time.time()
        else:
            with self._mock_lock:
                all_docs = [dict(w) for w in self._mock_data.get("withdrawals", {}).values()]

        all_docs = [dict(d) for d in all_docs if isinstance(d, dict)]
        is_pending_filter = status and status.upper() in ("PENDING", "REQUESTED")
        if is_pending_filter:
            all_docs = [w for w in all_docs if str(w.get("status", "")).upper() in active_statuses]
        elif status and status.upper() not in ("ALL", ""):
            all_docs = [w for w in all_docs if str(w.get("status", "")).upper() == status.upper()]

        if search and search.strip():
            s_term = search.strip().lower()
            all_docs = [
                w for w in all_docs
                if s_term in str(w.get("payout_code", "")).lower()
                or s_term in str(w.get("user_id", "")).lower()
                or s_term in str(w.get("payment_method", "")).lower()
                or s_term in str(w.get("method", "")).lower()
                or s_term in str(w.get("recipient_wallet", "")).lower()
                or s_term in str(w.get("account_number", "")).lower()
                or s_term in str(w.get("wallet_details", "")).lower()
            ]

        if is_pending_filter:
            all_docs.sort(key=lambda x: str(x.get("created_at", "")))
        else:
            all_docs.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)

        total = len(all_docs)
        return all_docs[offset : offset + limit], total

    def list_users_paginated(
        self,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
        include_balances: bool = True,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Lists users with server-side filtering, searching, and pagination."""
        limit = max(1, min(limit, 100))
        offset = max(0, offset)

        now = time.time()
        raw_docs = None

        if not self.use_mock and self.client is not None:
            with self._repo_cache_lock:
                cached = self._users_cache
                if cached.get("docs") is not None and (now - cached.get("timestamp", 0.0)) < self.USERS_CACHE_TTL:
                    raw_docs = [dict(d) for d in cached["docs"]]

            if raw_docs is None:
                raw_docs = []
                try:
                    coll = self.client.collection("users")
                    for d in coll.stream():
                        u_data = dict(d.to_dict() or {})
                        doc_id = d.id
                        if "id" not in u_data or not u_data.get("id"):
                            u_data["id"] = doc_id
                        if "user_id" not in u_data or not u_data.get("user_id"):
                            u_data["user_id"] = doc_id
                        if "telegram_id" not in u_data or not u_data.get("telegram_id"):
                            u_data["telegram_id"] = doc_id
                        raw_docs.append(u_data)
                    with self._repo_cache_lock:
                        self.__class__._users_cache["docs"] = [dict(d) for d in raw_docs if isinstance(d, dict)]
                        self.__class__._users_cache["timestamp"] = time.time()
                except Exception as exc:
                    if is_quota_exceeded_error(exc):
                        logger.warning("Firestore list_users_paginated stream hit quota (429): %s", exc)
                        with self._repo_cache_lock:
                            if self._users_cache.get("docs"):
                                logger.info("Serving stale cached users as 429 quota fallback.")
                                raw_docs = [dict(d) for d in self._users_cache["docs"]]
                            else:
                                raise
                    else:
                        logger.error("Firestore list_users_paginated stream error: %s", exc)
                        raw_docs = []
        else:
            with self._mock_lock:
                raw_docs = []
                for doc_id, u_data in self._mock_data.get("users", {}).items():
                    ud = dict(u_data)
                    if "id" not in ud or not ud.get("id"):
                        ud["id"] = doc_id
                    if "user_id" not in ud or not ud.get("user_id"):
                        ud["user_id"] = doc_id
                    if "telegram_id" not in ud or not ud.get("telegram_id"):
                        ud["telegram_id"] = doc_id
                    raw_docs.append(ud)

        # Filter by status across both account_status and status fields
        if status and status.upper() not in ("ALL", ""):
            target_st = status.upper()
            raw_docs = [
                u for u in raw_docs
                if str(u.get("account_status") or u.get("status") or "ACTIVE").upper() == target_st
            ]

        if search and search.strip():
            s_term = search.strip().lower()
            raw_docs = [
                u for u in raw_docs
                if s_term in str(u.get("user_id", "")).lower()
                or s_term in str(u.get("telegram_id", "")).lower()
                or s_term in str(u.get("id", "")).lower()
                or s_term in str(u.get("username", "")).lower()
                or s_term in str(u.get("first_name", "")).lower()
                or s_term in str(u.get("last_name", "")).lower()
                or s_term in str(u.get("display_name", "")).lower()
            ]

        raw_docs.sort(key=lambda x: str(x.get("created_at") or x.get("registered_at") or ""), reverse=True)
        total = len(raw_docs)
        paged = raw_docs[offset : offset + limit]
        for u in paged:
            try:
                uid = int(str(u.get("user_id") or u.get("telegram_id") or u.get("id") or 0).strip())
            except (ValueError, TypeError):
                uid = 0
            if uid:
                u["user_id"] = uid
                u["telegram_id"] = uid
                u["id"] = uid
            u_status = str(u.get("account_status") or u.get("status") or "ACTIVE").upper()
            u["status"] = u_status
            u["account_status"] = u_status
            if include_balances:
                if uid:
                    bal = self.get_user_balance(uid)
                else:
                    fallback_bkey = str(
                        u.get("id")
                        or u.get("user_id")
                        or (f"@{str(u.get('username')).strip().lstrip('@')}" if u.get("username") else "")
                    ).strip()
                    bal = self.get_user_balance(fallback_bkey) if fallback_bkey else {}
                avail_paisa = int(bal.get("available_paisa") if bal.get("available_paisa") is not None else bal.get("balance_minor", 0))
                res_paisa = int(bal.get("reserved_paisa") if bal.get("reserved_paisa") is not None else bal.get("pending_minor", 0))
                u["balance_minor"] = avail_paisa
                u["pending_minor"] = res_paisa
                u["available_bdt"] = float(Decimal(str(avail_paisa)) / Decimal("100"))
                u["reserved_bdt"] = float(Decimal(str(res_paisa)) / Decimal("100"))
                u["total_orders"] = self.count_orders_for_user(uid) if uid else 0
        return paged, total

    # -------------------------------------------------------------------------
    # LEDGER CONVENIENCE OPERATIONS
    # -------------------------------------------------------------------------

    def append_ledger_entry(self, entry_dict: Dict[str, Any]) -> Dict[str, Any]:
        """Appends an immutable ledger transaction. Delegates to LedgerDAO."""
        if hasattr(self, "ledger_dao") and self.ledger_dao is not None:
            return self.ledger_dao.append_entry(entry_dict)
        code = entry_dict.get("entry_code") or f"TX-{uuid.uuid4().hex[:8].upper()}"
        d = dict(entry_dict)
        d["entry_code"] = code
        d.setdefault("created_at", _get_utc_now_str())
        if not self.use_mock and self.client is not None:
            self.client.collection("ledger_transactions").document(code).set(d)
            return d
        self._mock_data["ledger_transactions"][code] = d
        return d

    def list_user_ledger_entries(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        """Lists ledger entries for user. Delegates to LedgerDAO."""
        if hasattr(self, "ledger_dao") and self.ledger_dao is not None:
            return self.ledger_dao.list_entries(user_id=user_id, limit=limit)
        uid = int(user_id)
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("ledger_transactions")
                .where("user_id", "==", uid)
                .order_by("created_at", direction=firestore.Query.DESCENDING)
                .limit(limit)
            )
            return [d.to_dict() for d in query.stream()]
        entries = [e for e in self._mock_data["ledger_transactions"].values() if e.get("user_id") == uid]
        entries.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return entries[:limit]

    def list_all_ledger_entries(self, limit: int = 25) -> List[Dict[str, Any]]:
        """Lists all ledger entries across platform. Delegates to LedgerDAO."""
        if hasattr(self, "ledger_dao") and self.ledger_dao is not None:
            return self.ledger_dao.list_entries(limit=limit)
        if not self.use_mock and self.client is not None:
            query = (
                self.client.collection("ledger_transactions")
                .order_by("created_at", direction=firestore.Query.DESCENDING)
                .limit(limit)
            )
            return [d.to_dict() for d in query.stream()]
        entries = list(self._mock_data["ledger_transactions"].values())
        entries.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return entries[:limit]

    def query_collection_for_user_aliases(
        self,
        collection: str,
        aliases: List[Any],
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """
        Targeted SQLite json_extract lookup matching any of a user's identity aliases
        (user_id, telegram_id, username) without scanning or deserializing unrelated rows.
        Falls back to filtered in-memory lookup in pure mock mode.
        """
        norm_aliases = []
        seen_a = set()
        for a in (aliases or []):
            s = str(a or "").strip()
            if not s or s.lower() in ("none", "null"):
                continue
            sl = s.lower()
            if sl not in seen_a:
                seen_a.add(sl)
                norm_aliases.append(sl)
            if sl.startswith("@"):
                bare = sl.lstrip("@")
                if bare and bare not in seen_a:
                    seen_a.add(bare)
                    norm_aliases.append(bare)
        if not norm_aliases:
            return []

        lim = max(1, int(limit or 200))
        if self._persist_enabled and getattr(self, "db", None) is not None:
            try:
                placeholders = ",".join("?" for _ in norm_aliases)
                sql = f"""
                    SELECT data_json FROM kv_store
                    WHERE collection = ?
                      AND (
                        LOWER(CAST(json_extract(data_json, '$.user_id') AS TEXT)) IN ({placeholders})
                        OR LOWER(CAST(json_extract(data_json, '$.telegram_id') AS TEXT)) IN ({placeholders})
                        OR LOWER(LTRIM(COALESCE(CAST(json_extract(data_json, '$.username') AS TEXT), ''), '@')) IN ({placeholders})
                      )
                    ORDER BY updated_at DESC
                    LIMIT ?;
                """
                params = [collection] + norm_aliases + norm_aliases + norm_aliases + [lim]
                with self.db.get_connection() as conn:
                    rows = conn.execute(sql, params).fetchall()
                out = []
                for r in rows:
                    raw_j = r["data_json"] if hasattr(r, "keys") else r[0]
                    try:
                        parsed = json.loads(raw_j)
                        if isinstance(parsed, dict):
                            out.append(parsed)
                    except Exception:
                        continue
                if out:
                    return out
            except Exception:
                pass

        # Fast in-memory fallback (mock mode or unpersisted test seed)
        col_map = self._mock_data.get(collection, {})
        out_mem = []
        for doc in col_map.values():
            if not isinstance(doc, dict):
                continue
            u_vals = (
                str(doc.get("user_id") or "").strip().lower(),
                str(doc.get("telegram_id") or "").strip().lower(),
                str(doc.get("username") or "").strip().lstrip("@").lower(),
            )
            if any(v and v in seen_a for v in u_vals):
                out_mem.append(dict(doc))
                if len(out_mem) >= lim:
                    break
        return out_mem

    def get_all_orders(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Lists all orders across platform. Queries live Firestore or fallback mock."""
        now = time.time()
        with self._repo_cache_lock:
            cached = self._orders_cache
            if cached.get("docs") is not None and (now - cached.get("timestamp", 0.0)) < self.ORDERS_CACHE_TTL:
                docs = [dict(d) for d in cached["docs"]]
                return docs[:limit] if limit is not None and limit > 0 else docs

        if not self.use_mock and self.client is not None:
            col = self.get_collection_name("orders") if hasattr(self, "get_collection_name") else "orders"
            try:
                query = self.client.collection(col).order_by("created_at", direction=firestore.Query.DESCENDING)
                if limit is not None and limit > 0:
                    query = query.limit(limit)
                docs = [d.to_dict() for d in query.stream()]
                if limit is None or limit <= 0:
                    with self._repo_cache_lock:
                        self.__class__._orders_cache["docs"] = [dict(d) for d in docs if isinstance(d, dict)]
                        self.__class__._orders_cache["timestamp"] = time.time()
                return docs
            except Exception as exc:
                if is_quota_exceeded_error(exc):
                    logger.warning("Firestore get_all_orders hit quota (429): %s", exc)
                    with self._repo_cache_lock:
                        if self._orders_cache.get("docs"):
                            docs = [dict(d) for d in self._orders_cache["docs"]]
                            return docs[:limit] if limit is not None and limit > 0 else docs
                raise
        ttl_cache = getattr(self, "_ttl_collection_cache", None)
        if not isinstance(ttl_cache, dict):
            ttl_cache = {}
            self._ttl_collection_cache = ttl_cache
        entry = ttl_cache.get("orders")
        if entry is not None and (now - entry[0]) < 5.0 and len(entry[1]) == len(self._mock_data.get("orders", {})):
            orders = entry[1]
        else:
            orders = list(self._mock_data.get("orders", {}).values())
            orders.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
            ttl_cache["orders"] = (now, orders)
        return orders[:limit] if limit is not None else list(orders)

    def list_all_orders(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Alias for get_all_orders."""
        return self.get_all_orders(limit=limit)

    def get_all_withdrawals(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Lists all withdrawals across platform. Queries live Firestore or fallback mock."""
        now = time.time()
        with self._repo_cache_lock:
            cached = self._withdrawals_cache
            if cached.get("docs") is not None and (now - cached.get("timestamp", 0.0)) < self.WITHDRAWALS_CACHE_TTL:
                docs = [dict(d) for d in cached["docs"]]
                return docs[:limit] if limit is not None and limit > 0 else docs

        if not self.use_mock and self.client is not None:
            col = self.get_collection_name("withdrawals") if hasattr(self, "get_collection_name") else "withdrawals"
            try:
                query = self.client.collection(col).order_by("created_at", direction=firestore.Query.DESCENDING)
                if limit is not None and limit > 0:
                    query = query.limit(limit)
                docs = [d.to_dict() for d in query.stream()]
                if limit is None or limit <= 0:
                    with self._repo_cache_lock:
                        self.__class__._withdrawals_cache["docs"] = [dict(d) for d in docs if isinstance(d, dict)]
                        self.__class__._withdrawals_cache["timestamp"] = time.time()
                return docs
            except Exception as exc:
                if is_quota_exceeded_error(exc):
                    logger.warning("Firestore get_all_withdrawals hit quota (429): %s", exc)
                    with self._repo_cache_lock:
                        if self._withdrawals_cache.get("docs"):
                            docs = [dict(d) for d in self._withdrawals_cache["docs"]]
                            return docs[:limit] if limit is not None and limit > 0 else docs
                raise
        ttl_cache = getattr(self, "_ttl_collection_cache", None)
        if not isinstance(ttl_cache, dict):
            ttl_cache = {}
            self._ttl_collection_cache = ttl_cache
        entry = ttl_cache.get("withdrawals")
        cur_epoch = self.__class__._ttl_cache_epoch
        if entry is not None and len(entry) == 3 and entry[2] == cur_epoch and (now - entry[0]) < 5.0 and len(entry[1]) == len(self._mock_data.get("withdrawals", {})):
            withdrawals = entry[1]
        else:
            withdrawals = list(self._mock_data.get("withdrawals", {}).values())
            withdrawals.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
            ttl_cache["withdrawals"] = (now, withdrawals, cur_epoch)
        return withdrawals[:limit] if limit is not None else list(withdrawals)

    def list_all_withdrawals(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Alias for get_all_withdrawals."""
        return self.get_all_withdrawals(limit=limit)

    def get_all_users(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Lists all users across platform. Queries live Firestore or fallback mock."""
        now = time.time()
        with self._repo_cache_lock:
            cached = self._users_cache
            if cached.get("docs") is not None and (now - cached.get("timestamp", 0.0)) < self.USERS_CACHE_TTL:
                docs = [dict(d) for d in cached["docs"]]
                return docs[:limit] if limit is not None and limit > 0 else docs

        if not self.use_mock and self.client is not None:
            col = self.get_collection_name("users") if hasattr(self, "get_collection_name") else "users"
            try:
                query = self.client.collection(col).order_by("created_at", direction=firestore.Query.DESCENDING)
                if limit is not None and limit > 0:
                    query = query.limit(limit)
                docs = [d.to_dict() for d in query.stream()]
                if limit is None or limit <= 0:
                    with self._repo_cache_lock:
                        self.__class__._users_cache["docs"] = [dict(d) for d in docs if isinstance(d, dict)]
                        self.__class__._users_cache["timestamp"] = time.time()
                return docs
            except Exception as exc:
                if is_quota_exceeded_error(exc):
                    logger.warning("Firestore get_all_users hit quota (429): %s", exc)
                    with self._repo_cache_lock:
                        if self._users_cache.get("docs"):
                            docs = [dict(d) for d in self._users_cache["docs"]]
                            return docs[:limit] if limit is not None and limit > 0 else docs
                raise
        users = list(self._mock_data.get("users", {}).values())
        users.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        return users[:limit] if limit is not None else users

    def get_all_balances(self) -> List[Dict[str, Any]]:
        """Lists all balance records across platform. Queries live Firestore or fallback mock."""
        if not self.use_mock and self.client is not None:
            col = self.get_collection_name("balances") if hasattr(self, "get_collection_name") else "balances"
            return [d.to_dict() for d in self.client.collection(col).stream()]
        return list(self._mock_data.get("balances", {}).values())

    def get_recent_audit_logs(self, limit: int = 25) -> List[Dict[str, Any]]:
        """Lists recent audit logs across platform. Delegates to AuditDAO or live Firestore."""
        if hasattr(self, "audit_dao") and self.audit_dao is not None:
            return self.audit_dao.list_logs(limit=limit)
        if not self.use_mock and self.client is not None:
            col = self.get_collection_name("audit_logs") if hasattr(self, "get_collection_name") else "audit_logs"
            query = (
                self.client.collection(col)
                .order_by("created_at", direction=firestore.Query.DESCENDING)
                .limit(limit)
            )
            return [d.to_dict() for d in query.stream()]
        logs = list(self._mock_data.get("audit_logs", {}).values())
        logs.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        return logs[:limit]

    # -------------------------------------------------------------------------
    # CONNECTIVITY, WEBHOOK DEDUPLICATION & BOT STATE PERSISTENCE
    # -------------------------------------------------------------------------

    def verify_connection(self) -> Tuple[bool, str]:
        """Executes a lightweight read to verify live SQLite connectivity."""
        if self.use_mock:
            return False, "Mock mode active (in-memory mock storage)"
        try:
            with self.db.get_connection() as conn:
                row = conn.execute("SELECT 1;").fetchone()
                if row and row[0] == 1:
                    return True, "SQLite database active (WAL mode). In-memory cache synchronized."
            return False, "SQLite read query returned invalid response."
        except Exception as exc:
            return False, f"SQLite connectivity check failed ({type(exc).__name__}): {exc}"

    @staticmethod
    def _evaluate_webhook_claim(
        existing: Optional[Dict[str, Any]],
        update_id: int,
        lease_seconds: int,
        now_ts: float,
    ) -> Tuple[bool, str, Optional[str], Optional[Dict[str, Any]]]:
        """Evaluates atomic claim/recovery state transitions for `webhook_updates/{update_id}`."""
        now_str = _get_utc_now_str()
        uid_int = int(update_id)
        if existing is None:
            token = uuid.uuid4().hex
            return (
                True,
                "PROCESSING",
                token,
                {
                    "update_id": uid_int,
                    "status": "PROCESSING",
                    "claim_token": token,
                    "claimed_at": now_str,
                    "lease_expires_epoch": now_ts + float(lease_seconds),
                    "processed_at": now_str,
                    "attempt": 1,
                },
            )

        status = str(existing.get("status") or "COMPLETED").upper()
        if status == "COMPLETED":
            return False, "COMPLETED", None, None

        if status == "PROCESSING":
            lease_exp = existing.get("lease_expires_epoch")
            if isinstance(lease_exp, (int, float)) and now_ts < float(lease_exp):
                return False, "PROCESSING", None, None
            # Lease expired/stale -> fall through to atomic reclaim

        if status in ("FAILED", "RETRYABLE", "PROCESSING"):
            token = uuid.uuid4().hex
            prev_attempt = int(existing.get("attempt") or 1)
            new_doc = dict(existing)
            new_doc.update(
                {
                    "update_id": uid_int,
                    "status": "PROCESSING",
                    "claim_token": token,
                    "claimed_at": now_str,
                    "lease_expires_epoch": now_ts + float(lease_seconds),
                    "processed_at": now_str,
                    "attempt": prev_attempt + 1,
                }
            )
            return True, "PROCESSING", token, new_doc

        return False, status, None, None

    @staticmethod
    def _transition_claimed_webhook_doc(
        existing: Optional[Dict[str, Any]],
        claim_token: Optional[str],
        target_status: str,
        error_type: str = "",
    ) -> Optional[Dict[str, Any]]:
        """Transitions PROCESSING -> COMPLETED or FAILED only if claim_token matches."""
        if not existing or not claim_token:
            return None
        if str(existing.get("status") or "").upper() != "PROCESSING":
            return None
        if existing.get("claim_token") != claim_token:
            return None

        now_str = _get_utc_now_str()
        updated = dict(existing)
        updated["status"] = target_status
        updated["lease_expires_epoch"] = 0
        updated["claim_token"] = None
        if target_status == "COMPLETED":
            updated["completed_at"] = now_str
        else:
            updated["failed_at"] = now_str
            updated["last_error"] = str(error_type or "")[:120]
        return updated

    def claim_webhook_update(
        self,
        update_id: int,
        lease_seconds: int = 65,
        now_epoch: Optional[float] = None,
    ) -> Tuple[bool, str, Optional[str]]:
        """
        Atomically claims a Telegram `update_id` in Firestore `webhook_updates`.
        Returns `(claimed, status, claim_token)`:
        - Newly received, `FAILED`/`RETRYABLE`, or expired `PROCESSING` lease -> `(True, "PROCESSING", token)`.
        - Already `COMPLETED` or active valid `PROCESSING` lease -> `(False, status, None)`.
        """
        doc_key = str(int(update_id))
        now_ts = float(now_epoch) if now_epoch is not None else datetime.now(timezone.utc).timestamp()

        if not self.use_mock and self.client is not None:
            ref = self.client.collection("webhook_updates").document(doc_key)

            @firestore.transactional
            def _txn(txn: Transaction) -> Tuple[bool, str, Optional[str]]:
                snap = ref.get(transaction=txn)
                existing = snap.to_dict() if snap.exists else None
                claimed, status, token, new_doc = self._evaluate_webhook_claim(
                    existing, int(update_id), lease_seconds, now_ts
                )
                if claimed and new_doc is not None:
                    txn.set(ref, new_doc)
                return claimed, status, token

            return _txn(self.client.transaction())

        with self._mock_lock:
            bucket = self._mock_data.setdefault("webhook_updates", {})
            existing = bucket.get(doc_key)
            claimed, status, token, new_doc = self._evaluate_webhook_claim(
                existing, int(update_id), lease_seconds, now_ts
            )
            if claimed and new_doc is not None:
                bucket[doc_key] = new_doc
            return claimed, status, token

    def _finalize_webhook_update(
        self,
        update_id: int,
        claim_token: Optional[str],
        target_status: str,
        error_type: str = "",
    ) -> bool:
        """Atomically marks a claimed update COMPLETED or FAILED iff `claim_token` still matches."""
        if not claim_token:
            return False
        doc_key = str(int(update_id))

        if not self.use_mock and self.client is not None:
            ref = self.client.collection("webhook_updates").document(doc_key)

            @firestore.transactional
            def _txn(txn: Transaction) -> bool:
                snap = ref.get(transaction=txn)
                existing = snap.to_dict() if snap.exists else None
                updated = self._transition_claimed_webhook_doc(
                    existing, claim_token, target_status, error_type=error_type
                )
                if updated is None:
                    return False
                txn.set(ref, updated)
                return True

            return _txn(self.client.transaction())

        with self._mock_lock:
            bucket = self._mock_data.setdefault("webhook_updates", {})
            existing = bucket.get(doc_key)
            updated = self._transition_claimed_webhook_doc(
                existing, claim_token, target_status, error_type=error_type
            )
            if updated is None:
                return False
            bucket[doc_key] = updated
            return True

    def complete_webhook_update(self, update_id: int, claim_token: Optional[str]) -> bool:
        """Marks a claimed Telegram update as COMPLETED iff `claim_token` owns it."""
        return self._finalize_webhook_update(update_id, claim_token, "COMPLETED")

    def fail_webhook_update(
        self, update_id: int, claim_token: Optional[str], error_type: str = ""
    ) -> bool:
        """Marks a claimed Telegram update as FAILED/retryable iff `claim_token` still owns it."""
        return self._finalize_webhook_update(
            update_id, claim_token, "FAILED", error_type=error_type
        )

    def mark_webhook_update_processed(self, update_id: int) -> bool:
        """
        Backwards-compatible single-step helper that claims and marks COMPLETED.
        Webhook handlers use `claim_webhook_update` + `complete_webhook_update` / `fail_webhook_update`.
        """
        claimed, _, token = self.claim_webhook_update(update_id)
        if not claimed:
            return False
        self.complete_webhook_update(update_id, token)
        return True

    def get_bot_state(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """Reads serialized Telegram bot conversation/user state document."""
        if not self.use_mock and self.client is not None:
            doc = self.client.collection("bot_state").document(str(doc_id)).get()
            return doc.to_dict() if doc.exists else None
        val = self._mock_data.setdefault("bot_state", {}).get(str(doc_id))
        return dict(val) if val is not None else None

    def set_bot_state(self, doc_id: str, payload: Dict[str, Any]) -> None:
        """Persists serialized Telegram bot conversation/user state document."""
        data = dict(payload)
        data["updated_at"] = _get_utc_now_str()
        if not self.use_mock and self.client is not None:
            self.client.collection("bot_state").document(str(doc_id)).set(data)
            return
        self._mock_data.setdefault("bot_state", {})[str(doc_id)] = data

    def update_bot_conversation_entry(
        self, doc_id: str, encoded_key: str, new_state: Optional[Any]
    ) -> Dict[str, Any]:
        """
        Atomically updates or deletes a single conversation key inside `bot_state/{doc_id}`
        using a Firestore transaction so simultaneous requests for different users do not
        clobber each other's conversation state in `entries_json`.
        """
        key_str = str(encoded_key)
        doc_key = str(doc_id)

        if not self.use_mock and self.client is not None:
            doc_ref = self.client.collection("bot_state").document(doc_key)

            @firestore.transactional
            def _txn(txn: Transaction) -> Dict[str, Any]:
                snap = doc_ref.get(transaction=txn)
                entries: Dict[str, Any] = {}
                if snap.exists:
                    snap_data = snap.to_dict() or {}
                    raw_entries = snap_data.get("entries_json")
                    if isinstance(raw_entries, str) and raw_entries:
                        parsed = json.loads(raw_entries)
                        if isinstance(parsed, dict):
                            entries = parsed

                if new_state is None:
                    entries.pop(key_str, None)
                else:
                    entries[key_str] = new_state

                if not entries:
                    txn.delete(doc_ref)
                else:
                    txn.set(
                        doc_ref,
                        {
                            "entries_json": json.dumps(
                                entries, default=str, separators=(",", ":")
                            ),
                            "updated_at": _get_utc_now_str(),
                        },
                    )
                return dict(entries)

            return _txn(self.client.transaction())

        bucket = self._mock_data.setdefault("bot_state", {})
        existing_doc = bucket.get(doc_key) or {}
        entries = {}
        raw_entries = existing_doc.get("entries_json")
        if isinstance(raw_entries, str) and raw_entries:
            parsed = json.loads(raw_entries)
            if isinstance(parsed, dict):
                entries = parsed

        if new_state is None:
            entries.pop(key_str, None)
        else:
            entries[key_str] = new_state

        if not entries:
            bucket.pop(doc_key, None)
        else:
            bucket[doc_key] = {
                "entries_json": json.dumps(
                    entries, default=str, separators=(",", ":")
                ),
                "updated_at": _get_utc_now_str(),
            }
        return dict(entries)

    def delete_bot_state(self, doc_id: str) -> None:
        """Removes a bot state document when dropped or cleared."""
        if not self.use_mock and self.client is not None:
            self.client.collection("bot_state").document(str(doc_id)).delete()
            return
        self._mock_data.setdefault("bot_state", {}).pop(str(doc_id), None)

    def list_bot_state_prefix(self, prefix: str) -> Dict[str, Dict[str, Any]]:
        """Loads all bot_state documents whose ID starts with the given prefix."""
        if not self.use_mock and self.client is not None:
            results: Dict[str, Dict[str, Any]] = {}
            for doc in self.client.collection("bot_state").stream():
                if doc.id.startswith(prefix):
                    data = doc.to_dict()
                    if data:
                        results[doc.id] = data
            return results
        bucket = self._mock_data.setdefault("bot_state", {})
        return {k: dict(v) for k, v in bucket.items() if k.startswith(prefix)}

    # ---------------------------------------------------------
    # System Payment Methods
    # ---------------------------------------------------------

    def list_system_payment_methods(self, include_inactive: bool = True) -> List[Dict[str, Any]]:
        """Retrieves system payment methods via payment_method_dao."""
        return self.payment_method_dao.list_payment_methods(include_inactive=include_inactive)

    def get_system_payment_method(self, method_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a system payment method by ID."""
        return self.payment_method_dao.get_payment_method(method_id)

    def set_system_payment_method(self, method_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Creates or updates a system payment method."""
        return self.payment_method_dao.set_payment_method(method_id, data)

    def delete_system_payment_method(self, method_id: str) -> bool:
        """Deletes a system payment method."""
        return self.payment_method_dao.delete_payment_method(method_id)

    # ---------------------------------------------------------
    # Broadcast Campaigns
    # ---------------------------------------------------------

    def create_broadcast_campaign(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Creates a new broadcast campaign record."""
        return self.broadcast_dao.create(data)

    def get_broadcast_campaign(self, campaign_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a broadcast campaign by ID."""
        return self.broadcast_dao.get(campaign_id)

    def list_broadcast_campaigns(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Lists broadcast campaigns in reverse chronological order."""
        return self.broadcast_dao.list_all(limit=limit)

    def update_broadcast_campaign(self, campaign_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Updates attributes of a broadcast campaign."""
        return self.broadcast_dao.update(campaign_id, fields)





FirestoreRepository = SQLiteRepository
