"""
PlayOrderBot — PaymentMethodDAO (System Payment Methods Data Access Object).

Encapsulates data access, schema normalization, and persistence
for the authoritative `system_payment_methods` collection in Firestore.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - Manages global/system-wide payment method configurations (e.g. bKash, Nagad, Binance).
    - Distinct from users' individual withdrawal accounts stored in user profiles.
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

logger = logging.getLogger("PlayOrderBot.DAO.PaymentMethod")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


DEFAULT_SYSTEM_PAYMENT_METHODS: List[Dict[str, Any]] = [
    {
        "id": "bkash_personal",
        "name": "bKash Personal Payout",
        "type": "MANUAL",
        "status": "active",
        "fee_pct": 0.0,
        "min_amount_paisa": 5000,
        "max_amount_paisa": 2500000,
        "instructions": "Admin disburses rewards directly to user's registered bKash personal number.",
        "display_order": 1,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    },
    {
        "id": "nagad_personal",
        "name": "Nagad Personal Payout",
        "type": "MANUAL",
        "status": "active",
        "fee_pct": 0.0,
        "min_amount_paisa": 5000,
        "max_amount_paisa": 2500000,
        "instructions": "Admin disburses rewards directly to user's registered Nagad personal number.",
        "display_order": 2,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    },
    {
        "id": "cellfin_ibbl",
        "name": "Cellfin / Islami Bank (IBBL) Payout",
        "type": "MANUAL",
        "status": "active",
        "fee_pct": 0.0,
        "min_amount_paisa": 5000,
        "max_amount_paisa": 5000000,
        "instructions": "Admin disburses rewards via Cellfin account or direct IBBL banking transfer.",
        "display_order": 3,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    },
    {
        "id": "binance_usdt",
        "name": "Binance Pay / USDT Payout",
        "type": "AUTOMATED",
        "status": "active",
        "fee_pct": 1.0,
        "min_amount_paisa": 5000,
        "max_amount_paisa": 5000000,
        "instructions": "Admin transfers USDT payout to user's Binance Pay ID or BEP20 deposit address.",
        "display_order": 4,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    },
    {
        "id": "bank_transfer",
        "name": "Bank Transfer Payout",
        "type": "MANUAL",
        "status": "active",
        "fee_pct": 0.0,
        "min_amount_paisa": 5000,
        "max_amount_paisa": 5000000,
        "instructions": "Admin disburses rewards directly to user's registered bank account via BEFTN/NPSB.",
        "display_order": 5,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    },
]


class PaymentMethodDAO:
    """
    Data Access Object for `system_payment_methods` collection in Firestore.
    Provides storage-layer CRUD, active filtering, and in-memory fallback.
    """

    BASE_COLLECTION = "system_payment_methods"

    def __init__(
        self,
        client: Optional[Any] = None,
        collection_resolver: Optional[Callable[[str], str]] = None,
        mock_storage: Optional[Dict[str, Dict[str, Any]]] = None,
        config: Optional[Any] = None,
    ) -> None:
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
        active_client = client or self.client
        if active_client is None:
            raise RuntimeError("Firestore client is not initialized in PaymentMethodDAO.")
        return active_client.collection(self.get_collection_name())

    # -------------------------------------------------------------------------
    # CRUD OPERATIONS
    # -------------------------------------------------------------------------

    def list_all(self, client: Optional[Any] = None) -> List[Dict[str, Any]]:
        """
        Retrieves all system payment methods from authoritative storage.
        Returns an empty list if the collection is unconfigured.
        Does NOT silently seed defaults.
        """
        active_client = client or self.client
        if active_client is not None:
            try:
                col_ref = self.get_collection_ref(active_client)
                docs = list(col_ref.stream())
                results = []
                for doc in docs:
                    data = doc.to_dict() or {}
                    data["id"] = doc.id
                    results.append(data)
                return sorted(results, key=lambda x: x.get("display_order", 99))
            except Exception as exc:
                logger.warning("Firestore list_all failed in PaymentMethodDAO: %s", exc)
                return []

        return sorted(list(self._mock_storage.values()), key=lambda x: x.get("display_order", 99))

    def seed_initial_defaults(self, client: Optional[Any] = None) -> List[Dict[str, Any]]:
        """
        Explicitly initializes standard payout rails into storage if empty.
        Must be invoked explicitly via Super Admin setup action, never silently.
        """
        active_client = client or self.client
        if active_client is not None:
            col_ref = self.get_collection_ref(active_client)
            docs = list(col_ref.stream())
            if not docs:
                seeded: List[Dict[str, Any]] = []
                for item in DEFAULT_SYSTEM_PAYMENT_METHODS:
                    col_ref.document(item["id"]).set(dict(item))
                    seeded.append(dict(item))
                return sorted(seeded, key=lambda x: x.get("display_order", 99))
            results = []
            for doc in docs:
                data = doc.to_dict() or {}
                data["id"] = doc.id
                results.append(data)
            return sorted(results, key=lambda x: x.get("display_order", 99))

        if not self._mock_storage:
            for item in DEFAULT_SYSTEM_PAYMENT_METHODS:
                self._mock_storage[item["id"]] = dict(item)
        return sorted(list(self._mock_storage.values()), key=lambda x: x.get("display_order", 99))

    def get(self, method_id: str, client: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        """Retrieves a single system payment method by ID."""
        active_client = client or self.client
        if active_client is not None:
            try:
                col_ref = self.get_collection_ref(active_client)
                doc = col_ref.document(str(method_id)).get()
                if doc.exists:
                    data = doc.to_dict() or {}
                    data["id"] = doc.id
                    return data
                return None
            except Exception as exc:
                logger.warning("Firestore get failed for method_id=%s, falling back to mock: %s", method_id, exc)

        record = self._mock_storage.get(str(method_id))
        return dict(record) if record else None

    def set(self, method_id: str, payload: Dict[str, Any], client: Optional[Any] = None) -> Dict[str, Any]:
        """Creates or updates a system payment method record."""
        mid = str(method_id).strip()
        data = dict(payload)
        data["id"] = mid
        data["updated_at"] = _get_utc_now_str()
        if "created_at" not in data:
            data["created_at"] = data["updated_at"]

        active_client = client or self.client
        if active_client is not None:
            try:
                col_ref = self.get_collection_ref(active_client)
                col_ref.document(mid).set(data, merge=True)
                doc = col_ref.document(mid).get()
                if doc.exists:
                    saved = doc.to_dict() or {}
                    saved["id"] = doc.id
                    self._mock_storage[mid] = dict(saved)
                    return saved
            except Exception as exc:
                logger.warning("Firestore set failed for method_id=%s, falling back to mock: %s", mid, exc)

        self._mock_storage[mid] = dict(data)
        return dict(data)

    def delete(self, method_id: str, client: Optional[Any] = None) -> bool:
        """Deletes or archives a system payment method."""
        mid = str(method_id).strip()
        active_client = client or self.client
        if active_client is not None:
            try:
                col_ref = self.get_collection_ref(active_client)
                col_ref.document(mid).delete()
            except Exception as exc:
                logger.warning("Firestore delete failed for method_id=%s, falling back to mock: %s", mid, exc)

        if mid in self._mock_storage:
            del self._mock_storage[mid]
            return True
        return False
