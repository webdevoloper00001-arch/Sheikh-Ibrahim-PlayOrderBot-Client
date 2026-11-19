"""
PlayOrderBot — BroadcastDAO (Telegram Broadcast Campaigns Data Access Object).

Encapsulates data access and persistence for the authoritative
`broadcast_campaigns` collection in Firestore.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("PlayOrderBot.DAO.Broadcast")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class BroadcastDAO:
    """
    Data Access Object for `broadcast_campaigns` collection in Firestore.
    Provides storage-layer CRUD and mock persistence.
    """

    BASE_COLLECTION = "broadcast_campaigns"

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

    def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        cid = data.get("id") or f"BC-{uuid.uuid4().hex[:10].upper()}"
        doc_data = dict(data)
        doc_data["id"] = cid
        doc_data.setdefault("status", "QUEUED")
        doc_data.setdefault("sent_count", 0)
        doc_data.setdefault("failed_count", 0)
        now_str = _get_utc_now_str()
        doc_data.setdefault("created_at", now_str)
        doc_data["updated_at"] = now_str

        if self.client is not None:
            cname = self.get_collection_name()
            self.client.collection(cname).document(cid).set(doc_data)
            return doc_data

        self._mock_storage[cid] = doc_data
        return dict(doc_data)

    def get(self, campaign_id: str) -> Optional[Dict[str, Any]]:
        cid = str(campaign_id).strip()
        if self.client is not None:
            cname = self.get_collection_name()
            doc = self.client.collection(cname).document(cid).get()
            if doc.exists:
                return doc.to_dict()
            return None
        return dict(self._mock_storage[cid]) if cid in self._mock_storage else None

    def list_all(self, limit: int = 50) -> List[Dict[str, Any]]:
        if self.client is not None:
            cname = self.get_collection_name()
            docs = self.client.collection(cname).limit(limit).stream()
            results = [d.to_dict() for d in docs if d.exists]
            results.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
            return results

        items = list(self._mock_storage.values())
        items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        return items[:limit]

    def update(self, campaign_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        cid = str(campaign_id).strip()
        fields["updated_at"] = _get_utc_now_str()

        if self.client is not None:
            cname = self.get_collection_name()
            doc_ref = self.client.collection(cname).document(cid)
            doc_ref.update(fields)
            doc = doc_ref.get()
            return doc.to_dict() if doc.exists else None

        if cid in self._mock_storage:
            self._mock_storage[cid].update(fields)
            return dict(self._mock_storage[cid])
        return None
