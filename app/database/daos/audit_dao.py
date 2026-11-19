"""
PlayOrderBot — AuditDAO (Audit Data Access Object).

Encapsulates data access, serialization/deserialization, query filtering,
and pagination for the authoritative `audit_logs` collection.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - DAO classes handle database access and query construction only.
    - PII sanitization rules and domain-level action policies remain in Service classes.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Union

from app.common.audit_events import get_event_category

try:
    from google.cloud import firestore
    HAS_FIRESTORE = True
except ImportError:
    firestore = None
    HAS_FIRESTORE = False

logger = logging.getLogger("PlayOrderBot.DAO.Audit")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class AuditDAO:
    """
    Data Access Object for `audit_logs` collection in Firestore.
    Provides storage-layer CRUD, paginated query construction, filtering,
    and serialization with seamless mock fallback for hermetic tests.
    """

    BASE_COLLECTION = "audit_logs"

    def __init__(
        self,
        client: Optional[Any] = None,
        collection_resolver: Optional[Callable[[str], str]] = None,
        mock_storage: Optional[Dict[str, Dict[str, Any]]] = None,
        config: Optional[Any] = None,
    ) -> None:
        """
        Initializes AuditDAO with optional Firestore client, collection resolver,
        and fallback mock storage.
        """
        self.client = client
        self.collection_resolver = collection_resolver
        self.config = config
        self._mock_storage: Dict[str, Dict[str, Any]] = (
            mock_storage if mock_storage is not None else {}
        )

    # -------------------------------------------------------------------------
    # COLLECTION RESOLUTION
    # -------------------------------------------------------------------------

    def get_collection_name(self) -> str:
        """Resolves the canonical collection name using the configured resolver."""
        if self.collection_resolver and callable(self.collection_resolver):
            return self.collection_resolver(self.BASE_COLLECTION)
        if self.config and hasattr(self.config, "get_collection"):
            return self.config.get_collection(self.BASE_COLLECTION)
        return self.BASE_COLLECTION

    def get_collection_ref(self, client: Optional[Any] = None) -> Any:
        """Returns a Firestore CollectionReference for the resolved collection name."""
        active_client = client or self.client
        if active_client is None:
            raise RuntimeError("Firestore client is not initialized in AuditDAO.")
        return active_client.collection(self.get_collection_name())

    def get_log_ref(self, log_id: str, client: Optional[Any] = None) -> Any:
        """Returns a Firestore DocumentReference for a specific log_id."""
        if not log_id or not str(log_id).strip():
            raise ValueError("log_id must be a non-empty string.")
        return self.get_collection_ref(client).document(str(log_id).strip())

    # -------------------------------------------------------------------------
    # SERIALIZATION / DESERIALIZATION
    # -------------------------------------------------------------------------

    def serialize_log(self, log_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Normalizes and serializes an audit log dictionary before persistence.
        Guarantees canonical data types and fallback values.
        """
        d = dict(log_data)
        log_id = str(d.get("id") or f"AUD-{uuid.uuid4().hex[:12].upper()}").strip()
        d["id"] = log_id

        # Reciprocal actor resolution
        raw_actor_id = d.get("actor_id")
        raw_telegram_id = d.get("actor_telegram_id")
        resolved_actor_id: str = ""
        resolved_telegram_id: Optional[int] = None

        if raw_telegram_id is not None:
            try:
                resolved_telegram_id = int(raw_telegram_id)
                resolved_actor_id = f"telegram:{resolved_telegram_id}"
            except (ValueError, TypeError):
                resolved_telegram_id = None

        if raw_actor_id:
            resolved_actor_id = str(raw_actor_id).strip()
            if resolved_telegram_id is None:
                try:
                    if resolved_actor_id.startswith("telegram:"):
                        resolved_telegram_id = int(resolved_actor_id.split(":", 1)[1])
                    elif resolved_actor_id.isdigit():
                        resolved_telegram_id = int(resolved_actor_id)
                except (ValueError, TypeError):
                    resolved_telegram_id = None

        d["actor_id"] = resolved_actor_id
        d["actor_telegram_id"] = resolved_telegram_id

        d.setdefault("action", "UNKNOWN")
        d.setdefault("category", get_event_category(d.get("action", "")))
        d.setdefault("status", "SUCCESS")
        d.setdefault("entity_type", "")
        d["entity_id"] = str(d["entity_id"]) if d.get("entity_id") is not None else None
        d.setdefault("details", None)
        d.setdefault("created_at", _get_utc_now_str())

        return d

    def deserialize_log(self, raw_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Deserializes a Firestore document snapshot dictionary into a clean python dict.
        """
        if raw_data is None:
            return None
        d = dict(raw_data)
        if "actor_telegram_id" in d and d["actor_telegram_id"] is not None:
            try:
                d["actor_telegram_id"] = int(d["actor_telegram_id"])
            except (ValueError, TypeError):
                pass
        return d

    # -------------------------------------------------------------------------
    # PERSISTENCE & RETRIEVAL
    # -------------------------------------------------------------------------

    def append_log(
        self,
        log_dict: Dict[str, Any],
        transaction: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Persists an audit log record.
        Supports executing within an active Firestore Transaction.
        """
        serialized = self.serialize_log(log_dict)
        log_id = serialized["id"]

        if self.client is not None:
            log_ref = self.get_log_ref(log_id)
            if transaction is not None:
                transaction.set(log_ref, serialized)
            else:
                log_ref.set(serialized)
            return serialized

        # Fallback to in-memory mock storage
        self._mock_storage[log_id] = dict(serialized)
        return serialized

    def get_by_id(
        self,
        log_id: str,
        transaction: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Retrieves a single audit log entry by its unique log_id.
        """
        if not log_id or not str(log_id).strip():
            return None
        lid = str(log_id).strip()

        if self.client is not None:
            log_ref = self.get_log_ref(lid)
            doc = log_ref.get(transaction=transaction) if transaction is not None else log_ref.get()
            if doc.exists:
                return self.deserialize_log(doc.to_dict())
            return None

        # Fallback to mock storage
        raw = self._mock_storage.get(lid)
        return self.deserialize_log(dict(raw)) if raw is not None else None

    # -------------------------------------------------------------------------
    # PAGINATED QUERIES & FILTERING
    # -------------------------------------------------------------------------

    def list_logs(
        self,
        actor_id: Optional[str] = None,
        actor_telegram_id: Optional[Union[int, str]] = None,
        action: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """
        Queries audit logs with filtering and pagination.
        Enforces maximum limit bounds from configuration.
        """
        max_limit = getattr(self.config, "pagination_max_limit", 100) or 100
        safe_limit = max(1, min(int(limit), max_limit))
        safe_offset = max(0, int(offset))

        target_tid: Optional[int] = None
        if actor_telegram_id is not None:
            try:
                target_tid = int(actor_telegram_id)
            except (ValueError, TypeError):
                target_tid = None

        if self.client is not None:
            query = self.get_collection_ref()

            if target_tid is not None:
                query = query.where("actor_telegram_id", "==", target_tid)
            elif actor_id:
                query = query.where("actor_id", "==", str(actor_id).strip())

            if action:
                query = query.where("action", "==", str(action).strip())

            if category:
                query = query.where("category", "==", str(category).strip())

            if status:
                query = query.where("status", "==", str(status).strip())

            if entity_type:
                query = query.where("entity_type", "==", str(entity_type).strip())

            if entity_id:
                query = query.where("entity_id", "==", str(entity_id).strip())

            if start_date:
                query = query.where("created_at", ">=", str(start_date).strip())

            if end_date:
                query = query.where("created_at", "<=", str(end_date).strip())

            if HAS_FIRESTORE and firestore is not None:
                query = query.order_by("created_at", direction=firestore.Query.DESCENDING)
            else:
                query = query.order_by("created_at", direction="DESCENDING")

            if safe_offset > 0:
                query = query.offset(safe_offset)

            query = query.limit(safe_limit)
            return [self.deserialize_log(doc.to_dict()) for doc in query.stream() if doc.exists]

        # In-Memory mock storage query evaluation
        records = list(self._mock_storage.values())
        filtered: List[Dict[str, Any]] = []

        for r in records:
            if target_tid is not None and r.get("actor_telegram_id") != target_tid:
                continue
            if not target_tid and actor_id and r.get("actor_id") != str(actor_id).strip():
                continue
            if action and r.get("action") != str(action).strip():
                continue
            if category and r.get("category") != str(category).strip():
                continue
            if status and r.get("status") != str(status).strip():
                continue
            if entity_type and r.get("entity_type") != str(entity_type).strip():
                continue
            if entity_id and str(r.get("entity_id") or "") != str(entity_id).strip():
                continue
            c_at = str(r.get("created_at", ""))
            if start_date and c_at < str(start_date).strip():
                continue
            if end_date and c_at > str(end_date).strip():
                continue
            filtered.append(r)

        filtered.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        paginated = filtered[safe_offset : safe_offset + safe_limit]
        return [self.deserialize_log(dict(p)) for p in paginated]

    def count_logs(
        self,
        action: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        entity_type: Optional[str] = None,
        actor_id: Optional[str] = None,
        actor_telegram_id: Optional[Union[int, str]] = None,
        entity_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> int:
        """Counts total audit logs matching criteria."""
        target_tid: Optional[int] = None
        if actor_telegram_id is not None:
            try:
                target_tid = int(actor_telegram_id)
            except (ValueError, TypeError):
                target_tid = None

        if self.client is not None:
            query = self.get_collection_ref()
            if target_tid is not None:
                query = query.where("actor_telegram_id", "==", target_tid)
            elif actor_id:
                query = query.where("actor_id", "==", str(actor_id).strip())
            if action:
                query = query.where("action", "==", str(action).strip())
            if category:
                query = query.where("category", "==", str(category).strip())
            if status:
                query = query.where("status", "==", str(status).strip())
            if entity_type:
                query = query.where("entity_type", "==", str(entity_type).strip())
            if entity_id:
                query = query.where("entity_id", "==", str(entity_id).strip())
            if start_date:
                query = query.where("created_at", ">=", str(start_date).strip())
            if end_date:
                query = query.where("created_at", "<=", str(end_date).strip())
            if hasattr(query, "count"):
                res = query.count().get()
                if res and len(res) > 0 and len(res[0]) > 0:
                    return int(res[0][0].value)
            return len([d for d in query.stream() if d.exists])

        # Mock count
        count = 0
        for r in self._mock_storage.values():
            if target_tid is not None and r.get("actor_telegram_id") != target_tid:
                continue
            if not target_tid and actor_id and r.get("actor_id") != str(actor_id).strip():
                continue
            if action and r.get("action") != str(action).strip():
                continue
            if category and r.get("category") != str(category).strip():
                continue
            if status and r.get("status") != str(status).strip():
                continue
            if entity_type and r.get("entity_type") != str(entity_type).strip():
                continue
            if entity_id and str(r.get("entity_id") or "") != str(entity_id).strip():
                continue
            c_at = str(r.get("created_at", ""))
            if start_date and c_at < str(start_date).strip():
                continue
            if end_date and c_at > str(end_date).strip():
                continue
            count += 1
        return count
