"""
PlayOrderBot — BroadcastDAO (Telegram Broadcast Campaigns Data Access Object).

Encapsulates data access and persistence for the authoritative
`broadcast_campaigns` collection in Firestore.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("PlayOrderBot.DAO.Broadcast")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class BroadcastDAO:
    """
    Data Access Object for `broadcast_campaigns` collection in Firestore.
    Provides storage-layer CRUD, metrics aggregation, filtering, and mock persistence.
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
        self._lock = threading.Lock()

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
        doc_data.setdefault("retry_count", 0)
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

    def list_all(self, limit: int = 200) -> List[Dict[str, Any]]:
        if self.client is not None:
            cname = self.get_collection_name()
            docs = self.client.collection(cname).limit(limit).stream()
            results = [d.to_dict() for d in docs if d.exists]
            results.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
            return results

        items = [dict(v) for v in self._mock_storage.values()]
        items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        return items[:limit]

    def list_paginated(
        self,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        all_campaigns = self.list_all(limit=500)
        filtered = all_campaigns

        if status and status.upper() not in ("ALL", ""):
            st = status.upper().strip()
            filtered = [c for c in filtered if str(c.get("status") or "").upper() == st]

        if search and search.strip():
            q = search.strip().lower()
            filtered = [
                c for c in filtered
                if q in str(c.get("id") or "").lower()
                or q in str(c.get("message") or "").lower()
                or q in str(c.get("target_audience") or "").lower()
            ]

        total = len(filtered)
        limit = max(1, min(limit, 100))
        offset = max(0, offset)
        return filtered[offset : offset + limit], total

    def update(self, campaign_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        cid = str(campaign_id).strip()
        update_fields = dict(fields)
        update_fields["updated_at"] = _get_utc_now_str()

        if self.client is not None:
            cname = self.get_collection_name()
            doc_ref = self.client.collection(cname).document(cid)
            doc_ref.update(update_fields)
            doc = doc_ref.get()
            return doc.to_dict() if doc.exists else None

        if cid in self._mock_storage:
            self._mock_storage[cid].update(update_fields)
            return dict(self._mock_storage[cid])
        return None

    def atomic_claim_for_dispatch(
        self,
        campaign_id: str,
        expected_statuses: Optional[List[str]] = None,
    ) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """
        Atomically claims a campaign for dispatch by transitioning status to 'SENDING'.
        Guarantees cross-worker and cross-process safety using Firestore transactions
        or storage locks.
        """
        cid = str(campaign_id).strip()
        allowed = [s.upper() for s in (expected_statuses or ["QUEUED", "SCHEDULED", "DRAFT", "FAILED", "PARTIAL_FAILURE"])]

        if self.client is not None:
            try:
                from google.cloud import firestore
                cname = self.get_collection_name()
                doc_ref = self.client.collection(cname).document(cid)

                @firestore.transactional
                def _claim_txn(txn):
                    snap = doc_ref.get(transaction=txn)
                    if not snap.exists:
                        return False, None
                    doc_data = snap.to_dict()
                    curr = str(doc_data.get("status") or "").upper()
                    if curr not in allowed:
                        return False, doc_data
                    payload = {
                        "status": "SENDING",
                        "claim_time": _get_utc_now_str(),
                        "updated_at": _get_utc_now_str(),
                    }
                    txn.update(doc_ref, payload)
                    doc_data.update(payload)
                    return True, doc_data

                txn = self.client.transaction()
                return _claim_txn(txn)
            except Exception as exc:
                logger.error("Atomic dispatch claim failed for %s: %s", cid, exc)
                return False, None

        with self._lock:
            doc_data = self._mock_storage.get(cid)
            if not doc_data:
                return False, None
            curr = str(doc_data.get("status") or "").upper()
            if curr not in allowed:
                return False, dict(doc_data)
            payload = {
                "status": "SENDING",
                "claim_time": _get_utc_now_str(),
                "updated_at": _get_utc_now_str(),
            }
            doc_data.update(payload)
            return True, dict(doc_data)

    def delete(self, campaign_id: str) -> bool:
        cid = str(campaign_id).strip()
        if self.client is not None:
            cname = self.get_collection_name()
            self.client.collection(cname).document(cid).delete()
            return True
        if cid in self._mock_storage:
            del self._mock_storage[cid]
            return True
        return False

    def get_metrics(self) -> Dict[str, Any]:
        """Calculates authoritative aggregate broadcast delivery metrics."""
        campaigns = self.list_all(limit=1000)
        total = len(campaigns)
        draft_count = 0
        scheduled_count = 0
        queued_count = 0
        sending_count = 0
        completed_count = 0
        cancelled_count = 0
        failed_count = 0
        partial_failure_count = 0
        total_sent = 0
        total_failed = 0

        for c in campaigns:
            st = str(c.get("status") or "").upper()
            if st == "DRAFT":
                draft_count += 1
            elif st == "SCHEDULED":
                scheduled_count += 1
            elif st == "QUEUED":
                queued_count += 1
            elif st == "SENDING":
                sending_count += 1
            elif st == "COMPLETED":
                completed_count += 1
            elif st == "CANCELLED":
                cancelled_count += 1
            elif st == "FAILED":
                failed_count += 1
            elif st == "PARTIAL_FAILURE":
                partial_failure_count += 1

            total_sent += int(c.get("sent_count") or 0)
            total_failed += int(c.get("failed_count") or 0)

        delivered_sum = total_sent + total_failed
        delivery_rate = round((total_sent / delivered_sum * 100), 1) if delivered_sum > 0 else 100.0

        return {
            "total_broadcasts": total,
            "draft": draft_count,
            "scheduled": scheduled_count,
            "queued": queued_count,
            "sending": sending_count,
            "completed": completed_count,
            "cancelled": cancelled_count,
            "failed": failed_count,
            "partial_failure": partial_failure_count,
            "total_sent": total_sent,
            "total_failed": total_failed,
            "delivery_rate_percent": delivery_rate,
        }
