"""
PlayOrderBot — BalanceDAO (Balance Data Access Object).

Encapsulates data access, serialization/deserialization, and atomic operations
for the authoritative `balances` collection in Firestore.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - DAO classes handle database access, schema mapping, and persistence only.
    - Business rules and accounting balance calculations remain in Service classes.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Union

try:
    from google.cloud import firestore
    HAS_FIRESTORE = True
except ImportError:
    firestore = None
    HAS_FIRESTORE = False

logger = logging.getLogger("PlayOrderBot.DAO.Balance")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class BalanceDAO:
    """
    Data Access Object for `balances` collection in Firestore.
    Provides storage-layer CRUD, defaults injection, atomic transaction helpers,
    and batch retrieval for future balance reconciliation.
    """

    BASE_COLLECTION = "balances"

    def __init__(
        self,
        client: Optional[Any] = None,
        collection_resolver: Optional[Callable[[str], str]] = None,
        mock_storage: Optional[Dict[str, Dict[str, Any]]] = None,
        config: Optional[Any] = None,
    ) -> None:
        """
        Initializes BalanceDAO with optional Firestore client, collection resolver,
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
            raise RuntimeError("Firestore client is not initialized in BalanceDAO.")
        return active_client.collection(self.get_collection_name())

    def normalize_doc_id(self, user_id: Union[int, str]) -> str:
        """Normalizes user_id / account_id into canonical Firestore document ID."""
        s = str(user_id).strip()
        if s.startswith("telegram:"):
            s = s.split(":", 1)[1].strip()
        return s

    def get_balance_ref(self, user_id: Union[int, str], client: Optional[Any] = None) -> Any:
        """Returns a Firestore DocumentReference for a specific user balance."""
        doc_id = self.normalize_doc_id(user_id)
        if not doc_id:
            raise ValueError("user_id must resolve to a non-empty document ID.")
        return self.get_collection_ref(client).document(doc_id)

    # -------------------------------------------------------------------------
    # DEFAULTS & SERIALIZATION
    # -------------------------------------------------------------------------

    def get_default_balance(self, user_id: Union[int, str]) -> Dict[str, Any]:
        """Returns standard default balance dictionary with zero-filled minor units."""
        doc_id = self.normalize_doc_id(user_id)
        numeric_id = int(doc_id) if doc_id.isdigit() else 0
        return {
            "user_id": numeric_id,
            "telegram_id": numeric_id,
            "account_id": f"telegram:{doc_id}" if doc_id.isdigit() else str(user_id),
            "available_paisa": 0,
            "reserved_paisa": 0,
            "pending_paisa": 0,
            "outstanding_recovery_paisa": 0,
            "refunded_balance_paisa": 0,
            "lifetime_credited_paisa": 0,
            "lifetime_paid_paisa": 0,
            "available_gpc": 0,
            "available_coupon": 0,
            "reserved_gpc": 0,
            "reserved_coupon": 0,
            "refunded_gpc": 0,
            "refunded_coupon": 0,
            "gpc_balance": 0,
            "coupon_balance": 0,
            "updated_at": _get_utc_now_str(),
        }

    def serialize_balance(self, balance_data: Dict[str, Any]) -> Dict[str, Any]:
        """Normalizes balance fields ensuring integer minor-unit precision."""
        d = dict(balance_data)

        # Convert minor unit amounts to integer
        int_fields = (
            "user_id",
            "telegram_id",
            "available_paisa",
            "reserved_paisa",
            "pending_paisa",
            "outstanding_recovery_paisa",
            "refunded_balance_paisa",
            "lifetime_credited_paisa",
            "lifetime_paid_paisa",
        )
        for k in int_fields:
            if k in d and d[k] is not None:
                try:
                    d[k] = int(d[k])
                except (ValueError, TypeError):
                    d[k] = 0

        # Preserve exact Listed Price for product balances
        price_fields = (
            "available_gpc",
            "available_coupon",
            "reserved_gpc",
            "reserved_coupon",
            "refunded_gpc",
            "refunded_coupon",
            "gpc_balance",
            "coupon_balance",
        )
        for k in price_fields:
            if k in d and d[k] is not None:
                try:
                    f = float(d[k])
                    if f.is_integer():
                        d[k] = int(f)
                    else:
                        d[k] = round(f, 2)
                except (ValueError, TypeError):
                    d[k] = 0

        # Keep product balance aliases in sync
        if "available_gpc" in d:
            d["gpc_balance"] = d["available_gpc"]
        elif "gpc_balance" in d:
            d["available_gpc"] = d["gpc_balance"]

        if "available_coupon" in d:
            d["coupon_balance"] = d["available_coupon"]
        elif "coupon_balance" in d:
            d["available_coupon"] = d["coupon_balance"]

        d.setdefault("updated_at", _get_utc_now_str())
        return d

    def deserialize_balance(
        self,
        raw_data: Optional[Dict[str, Any]],
        user_id: Union[int, str],
    ) -> Dict[str, Any]:
        """
        Deserializes a balance document, filling in any missing keys with default values.
        """
        defaults = self.get_default_balance(user_id)
        if raw_data is None:
            return defaults
        res = dict(defaults)
        res.update(raw_data)
        res = self.serialize_balance(res)
        return res

    # -------------------------------------------------------------------------
    # PERSISTENCE & RETRIEVAL
    # -------------------------------------------------------------------------

    def get_balance(
        self,
        user_id: Union[int, str],
        transaction: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Retrieves user financial balance.
        If document does not exist, returns safe zeroed default dictionary.
        Supports reading inside an active Firestore Transaction.
        """
        doc_id = self.normalize_doc_id(user_id)

        if self.client is not None:
            doc_ref = self.get_balance_ref(doc_id)
            doc = doc_ref.get(transaction=transaction) if transaction is not None else doc_ref.get()
            if doc.exists:
                return self.deserialize_balance(doc.to_dict(), user_id)
            return self.get_default_balance(user_id)

        # Fallback to mock storage
        raw = self._mock_storage.get(doc_id)
        if raw is not None:
            return self.deserialize_balance(dict(raw), user_id)
        return self.get_default_balance(user_id)

    def set_balance(
        self,
        user_id: Union[int, str],
        balance_data: Dict[str, Any],
        merge: bool = True,
        transaction: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Writes or updates a user balance document.
        Supports executing within an active Firestore Transaction.
        """
        doc_id = self.normalize_doc_id(user_id)
        serialized = self.serialize_balance(balance_data)
        serialized["updated_at"] = _get_utc_now_str()

        if self.client is not None:
            doc_ref = self.get_balance_ref(doc_id)
            if transaction is not None:
                transaction.set(doc_ref, serialized, merge=merge)
            else:
                doc_ref.set(serialized, merge=merge)
            return serialized

        # Fallback to mock storage
        if merge:
            cur = self._mock_storage.setdefault(doc_id, self.get_default_balance(user_id))
            cur.update(serialized)
            return dict(cur)
        self._mock_storage[doc_id] = dict(serialized)
        return dict(serialized)

    def update_balance_fields(
        self,
        user_id: Union[int, str],
        transaction: Optional[Any] = None,
        **fields: Any,
    ) -> Dict[str, Any]:
        """
        Convenience helper to update specific fields on a user balance document.
        """
        doc_id = self.normalize_doc_id(user_id)
        fields["updated_at"] = _get_utc_now_str()

        if self.client is not None:
            doc_ref = self.get_balance_ref(doc_id)
            if transaction is not None:
                transaction.set(doc_ref, fields, merge=True)
            else:
                doc_ref.set(fields, merge=True)
            return fields

        # Fallback to mock storage
        cur = self._mock_storage.setdefault(doc_id, self.get_default_balance(user_id))
        cur.update(fields)
        return dict(cur)

    # -------------------------------------------------------------------------
    # RECONCILIATION BATCH DATA ACCESS
    # -------------------------------------------------------------------------

    def list_all_balances(
        self,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """
        Retrieves a paginated batch of user balances for audit or reconciliation.
        """
        safe_limit = max(1, min(int(limit), 500))
        safe_offset = max(0, int(offset))

        if self.client is not None:
            query = self.get_collection_ref().order_by("updated_at", direction="DESCENDING")
            if safe_offset > 0:
                query = query.offset(safe_offset)
            query = query.limit(safe_limit)
            return [self.deserialize_balance(doc.to_dict(), doc.id) for doc in query.stream() if doc.exists]

        # Mock storage batching
        records = list(self._mock_storage.values())
        records.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)
        paginated = records[safe_offset : safe_offset + safe_limit]
        return [self.deserialize_balance(dict(r), r.get("user_id", 0)) for r in paginated]

    def count_balances(self) -> int:
        """Returns total count of user balance documents."""
        if self.client is not None:
            query = self.get_collection_ref()
            if hasattr(query, "count"):
                res = query.count().get()
                if res and len(res) > 0 and len(res[0]) > 0:
                    return int(res[0][0].value)
            return len([d for d in query.stream() if d.exists])

        return len(self._mock_storage)
