"""
PlayOrderBot — AdminDAO (Admin Accounts Data Access Object).

Encapsulates data access and persistence for the authoritative
`admin_accounts` collection in Firestore.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("PlayOrderBot.DAO.Admin")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class AdminDAO:
    """
    Data Access Object for `admin_accounts` collection in Firestore.
    Provides storage-layer CRUD and mock persistence.
    """

    BASE_COLLECTION = "admin_accounts"

    def __init__(
        self,
        client: Optional[Any] = None,
        collection_resolver: Optional[Callable[[str], str]] = None,
        mock_storage: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> None:
        self.client = client
        self.collection_resolver = collection_resolver
        self._mock_storage: Dict[str, Dict[str, Any]] = (
            mock_storage if mock_storage is not None else {}
        )

    def get_collection_name(self) -> str:
        if self.collection_resolver and callable(self.collection_resolver):
            return self.collection_resolver(self.BASE_COLLECTION)
        return self.BASE_COLLECTION

    def get(self, telegram_id: int) -> Optional[Dict[str, Any]]:
        doc_id = str(int(telegram_id))
        if self.client is not None:
            cname = self.get_collection_name()
            doc = self.client.collection(cname).document(doc_id).get()
            if doc.exists:
                return doc.to_dict()
            return None
        return dict(self._mock_storage[doc_id]) if doc_id in self._mock_storage else None

    def set(self, telegram_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
        doc_id = str(int(telegram_id))
        doc_data = dict(data)
        doc_data["telegram_id"] = int(telegram_id)
        now_str = _get_utc_now_str()
        doc_data.setdefault("created_at", now_str)
        doc_data["updated_at"] = now_str
        doc_data.setdefault("status", "active")

        if self.client is not None:
            cname = self.get_collection_name()
            self.client.collection(cname).document(doc_id).set(doc_data)
            return doc_data

        self._mock_storage[doc_id] = doc_data
        return dict(doc_data)

    def delete(self, telegram_id: int) -> bool:
        doc_id = str(int(telegram_id))
        if self.client is not None:
            cname = self.get_collection_name()
            self.client.collection(cname).document(doc_id).delete()
            return True
        if doc_id in self._mock_storage:
            del self._mock_storage[doc_id]
            return True
        return False

    def list_all(self) -> List[Dict[str, Any]]:
        if self.client is not None:
            cname = self.get_collection_name()
            docs = self.client.collection(cname).stream()
            results = [d.to_dict() for d in docs if d.exists]
            results.sort(key=lambda x: str(x.get("created_at") or ""))
            return results

        items = list(self._mock_storage.values())
        items.sort(key=lambda x: str(x.get("created_at") or ""))
        return items
