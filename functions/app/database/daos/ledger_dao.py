"""
PlayOrderBot — LedgerDAO (Ledger Data Access Object).

Encapsulates data access, serialization/deserialization, query filtering,
and pagination for the authoritative `ledger_transactions` collection.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - DAO classes handle database access and query construction only.
    - Business rules and accounting balance calculations remain in Service classes.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Union

firestore = None
HAS_FIRESTORE = False

logger = logging.getLogger("PlayOrderBot.DAO.Ledger")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class LedgerDAO:
    """
    Data Access Object for `ledger_transactions` collection in Firestore.
    Provides storage-layer CRUD, paginated query construction, filtering,
    and serialization with seamless mock fallback for hermetic tests.
    """

    BASE_COLLECTION = "ledger_transactions"

    def __init__(
        self,
        client: Optional[Any] = None,
        collection_resolver: Optional[Callable[[str], str]] = None,
        mock_storage: Optional[Dict[str, Dict[str, Any]]] = None,
        config: Optional[Any] = None,
    ) -> None:
        """
        Initializes LedgerDAO with optional Firestore client, collection resolver,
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
            raise RuntimeError("Firestore client is not initialized in LedgerDAO.")
        return active_client.collection(self.get_collection_name())

    def get_entry_ref(self, entry_code: str, client: Optional[Any] = None) -> Any:
        """Returns a Firestore DocumentReference for a specific entry_code."""
        if not entry_code or not str(entry_code).strip():
            raise ValueError("entry_code must be a non-empty string.")
        return self.get_collection_ref(client).document(str(entry_code).strip())

    # -------------------------------------------------------------------------
    # SERIALIZATION / DESERIALIZATION
    # -------------------------------------------------------------------------

    def serialize_entry(self, entry_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Normalizes and serializes a ledger entry dictionary before persistence.
        Guarantees canonical data types and fallback values.
        """
        d = dict(entry_data)
        code = str(d.get("entry_code") or d.get("id") or f"TX-{uuid.uuid4().hex[:8].upper()}").strip()
        d["entry_code"] = code

        # Resolve user_id and canonical account_id
        raw_uid = d.get("user_id")
        raw_aid = d.get("account_id")
        resolved_uid: Optional[int] = None
        if raw_uid is not None:
            try:
                resolved_uid = int(raw_uid)
            except (ValueError, TypeError):
                resolved_uid = None
        elif raw_aid and str(raw_aid).startswith("telegram:"):
            try:
                resolved_uid = int(str(raw_aid).split(":", 1)[1])
            except (ValueError, TypeError):
                resolved_uid = None

        if resolved_uid is not None:
            d["user_id"] = resolved_uid
            d.setdefault("telegram_id", resolved_uid)
            if not raw_aid:
                d["account_id"] = f"telegram:{resolved_uid}"
        elif raw_aid:
            d["account_id"] = str(raw_aid)

        # Ensure integer minor unit precision
        if "amount_minor" in d:
            try:
                d["amount_minor"] = int(d["amount_minor"])
            except (ValueError, TypeError):
                d["amount_minor"] = 0
        else:
            d["amount_minor"] = 0

        d.setdefault("currency", "BDT")
        d.setdefault("entry_type", "GENERAL")
        d.setdefault("created_at", _get_utc_now_str())
        d.setdefault("created_by", "SYSTEM")

        # Automatically enrich with double-entry legs if not provided
        if "lines" not in d or not d["lines"]:
            etype = str(d.get("entry_type") or "").strip().upper()
            amt = abs(int(d.get("amount_minor") or 0))
            aid = str(d.get("account_id") or (f"telegram:{d.get('user_id')}" if d.get("user_id") else ""))
            user_bal_acc = f"Liability:UserBalance:{aid}" if aid else "Liability:UserBalance:system"
            user_rsv_acc = f"Liability:PendingPayouts:{aid}" if aid else "Liability:PendingPayouts:system"

            if etype == "ORDER_CREDIT":
                d.setdefault("debit_account", "Expense:OrderRewards")
                d.setdefault("credit_account", user_bal_acc)
                d["lines"] = [
                    {"account_id": "Expense:OrderRewards", "direction": "DEBIT", "amount_minor": amt},
                    {"account_id": user_bal_acc, "direction": "CREDIT", "amount_minor": amt},
                ]
            elif etype == "PAYOUT_RESERVATION":
                d.setdefault("debit_account", user_bal_acc)
                d.setdefault("credit_account", user_rsv_acc)
                d["lines"] = [
                    {"account_id": user_bal_acc, "direction": "DEBIT", "amount_minor": amt},
                    {"account_id": user_rsv_acc, "direction": "CREDIT", "amount_minor": amt},
                ]
            elif etype == "PAYOUT_COMPLETED":
                channel = str(d.get("payment_method") or "bKash").strip().lower()
                pool_chan_map = {
                    "bkash": "bKash",
                    "nagad": "Nagad",
                    "rocket": "Rocket",
                    "upay": "Upay",
                    "cellfin": "Cellfin",
                    "ibbl": "Cellfin",
                    "bank": "Bank",
                    "binance": "Binance",
                    "usdt": "Binance",
                }
                pool_chan = "bKash"
                for c, canonical_pool in pool_chan_map.items():
                    if c in channel:
                        pool_chan = canonical_pool
                        break
                m_pool = f"Asset:MerchantPool:{pool_chan}"
                payout_amt = amt if amt > 0 else abs(int(d.get("payout_amount_minor") or 0))
                d.setdefault("debit_account", user_rsv_acc)
                d.setdefault("credit_account", m_pool)
                d["lines"] = [
                    {"account_id": user_rsv_acc, "direction": "DEBIT", "amount_minor": payout_amt},
                    {"account_id": m_pool, "direction": "CREDIT", "amount_minor": payout_amt},
                ]
            elif etype == "PAYOUT_RELEASE":
                d.setdefault("debit_account", user_rsv_acc)
                d.setdefault("credit_account", user_bal_acc)
                d["lines"] = [
                    {"account_id": user_rsv_acc, "direction": "DEBIT", "amount_minor": amt},
                    {"account_id": user_bal_acc, "direction": "CREDIT", "amount_minor": amt},
                ]
            elif etype == "REVERSAL":
                d.setdefault("debit_account", user_bal_acc)
                d.setdefault("credit_account", "Expense:OrderRewards")
                d["lines"] = [
                    {"account_id": user_bal_acc, "direction": "DEBIT", "amount_minor": amt},
                    {"account_id": "Expense:OrderRewards", "direction": "CREDIT", "amount_minor": amt},
                ]
            elif etype == "ADMIN_ADJUSTMENT":
                if int(d.get("amount_minor") or 0) >= 0:
                    d.setdefault("debit_account", "Expense:AdminDiscretionary")
                    d.setdefault("credit_account", user_bal_acc)
                    d["lines"] = [
                        {"account_id": "Expense:AdminDiscretionary", "direction": "DEBIT", "amount_minor": amt},
                        {"account_id": user_bal_acc, "direction": "CREDIT", "amount_minor": amt},
                    ]
                else:
                    d.setdefault("debit_account", user_bal_acc)
                    d.setdefault("credit_account", "Expense:AdminDiscretionary")
                    d["lines"] = [
                        {"account_id": user_bal_acc, "direction": "DEBIT", "amount_minor": amt},
                        {"account_id": "Expense:AdminDiscretionary", "direction": "CREDIT", "amount_minor": amt},
                    ]

        # Calculate totals and balancing flag
        total_debits = sum(int(l.get("amount_minor") or 0) for l in d.get("lines", []) if l.get("direction") == "DEBIT")
        total_credits = sum(int(l.get("amount_minor") or 0) for l in d.get("lines", []) if l.get("direction") == "CREDIT")
        d["total_debit_minor"] = total_debits
        d["total_credit_minor"] = total_credits
        d["is_balanced"] = bool(d.get("lines")) and (total_debits == total_credits)

        return d

    def deserialize_entry(self, raw_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Deserializes a Firestore document snapshot dictionary into a clean python dict.
        """
        if raw_data is None:
            return None
        d = dict(raw_data)
        if "amount_minor" in d:
            try:
                d["amount_minor"] = int(d["amount_minor"])
            except (ValueError, TypeError):
                pass
        if "user_id" in d and d["user_id"] is not None:
            try:
                d["user_id"] = int(d["user_id"])
            except (ValueError, TypeError):
                pass
        return d

    # -------------------------------------------------------------------------
    # PERSISTENCE & RETRIEVAL
    # -------------------------------------------------------------------------

    def append_entry(
        self,
        entry_dict: Dict[str, Any],
        transaction: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Persists an immutable ledger entry.
        Supports executing within an active Firestore Transaction.
        """
        serialized = self.serialize_entry(entry_dict)
        entry_code = serialized["entry_code"]

        if self.client is not None:
            entry_ref = self.get_entry_ref(entry_code)
            if transaction is not None:
                transaction.set(entry_ref, serialized)
            else:
                entry_ref.set(serialized)
            return serialized

        # Fallback to in-memory mock storage
        self._mock_storage[entry_code] = dict(serialized)
        return serialized

    def get_by_entry_code(
        self,
        entry_code: str,
        transaction: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Retrieves a single ledger entry by its unique entry_code.
        Supports reading inside an active Firestore Transaction.
        """
        if not entry_code or not str(entry_code).strip():
            return None
        code = str(entry_code).strip()

        if self.client is not None:
            entry_ref = self.get_entry_ref(code)
            doc = entry_ref.get(transaction=transaction) if transaction is not None else entry_ref.get()
            if doc.exists:
                return self.deserialize_entry(doc.to_dict())
            return None

        # Fallback to mock storage
        raw = self._mock_storage.get(code)
        return self.deserialize_entry(dict(raw)) if raw is not None else None

    def get_by_idempotency_key(
        self,
        idempotency_key: str,
        transaction: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Retrieves a single ledger entry by its unique idempotency_key.
        Supports reading inside an active Firestore Transaction.
        """
        if not idempotency_key or not str(idempotency_key).strip():
            return None
        key = str(idempotency_key).strip()

        if self.client is not None:
            try:
                coll_ref = self.get_collection_ref()
                query = coll_ref.where("idempotency_key", "==", key).limit(1)
                docs = list(query.get(transaction=transaction)) if transaction is not None else list(query.stream())
                if docs:
                    return self.deserialize_entry(docs[0].to_dict())
            except Exception as exc:
                logger.warning("Error fetching ledger entry by idempotency_key=%s: %s", key, exc)

        for entry in self._mock_storage.values():
            if str(entry.get("idempotency_key") or "") == key:
                return self.deserialize_entry(dict(entry))

        return None

    # -------------------------------------------------------------------------
    # PAGINATED QUERIES & FILTERING
    # -------------------------------------------------------------------------

    def list_entries(
        self,
        account_id: Optional[str] = None,
        user_id: Optional[Union[int, str]] = None,
        entry_type: Optional[str] = None,
        status: Optional[str] = None,
        transaction_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """
        Queries ledger entries with filtering and pagination.
        Enforces maximum limit bounds from configuration.
        """
        # Clamp pagination bounds
        max_limit = getattr(self.config, "pagination_max_limit", 100) or 100
        safe_limit = max(1, min(int(limit), max_limit))
        safe_offset = max(0, int(offset))

        target_uid: Optional[Union[int, str]] = None
        if user_id is not None:
            raw_uid = str(user_id).strip()
            if raw_uid and raw_uid.lower() not in ("none", "null"):
                try:
                    target_uid = int(raw_uid)
                except (ValueError, TypeError):
                    target_uid = raw_uid

        if self.client is not None:
            query = self.get_collection_ref()

            if transaction_id:
                query = query.where("entry_code", "==", str(transaction_id).strip())
            elif target_uid is not None:
                query = query.where("user_id", "==", target_uid)
            elif account_id:
                query = query.where("account_id", "==", str(account_id).strip())

            if entry_type:
                query = query.where("entry_type", "==", str(entry_type).strip())

            if status:
                query = query.where("status", "==", str(status).strip())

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
            return [self.deserialize_entry(doc.to_dict()) for doc in query.stream() if doc.exists]

        # In-Memory mock storage query evaluation
        records = list(self._mock_storage.values())
        filtered: List[Dict[str, Any]] = []

        for r in records:
            if transaction_id and r.get("entry_code") != str(transaction_id).strip():
                continue
            if target_uid is not None:
                r_uid = r.get("user_id")
                if isinstance(target_uid, int):
                    if str(r_uid).strip() != str(target_uid):
                        continue
                else:
                    if str(r_uid or "").strip().lower() != str(target_uid).lower():
                        continue
            if target_uid is None and account_id and r.get("account_id") != str(account_id).strip():
                continue
            if entry_type and r.get("entry_type") != str(entry_type).strip():
                continue
            if status and r.get("status") != str(status).strip():
                continue
            c_at = str(r.get("created_at", ""))
            if start_date and c_at < str(start_date).strip():
                continue
            if end_date and c_at > str(end_date).strip():
                continue
            filtered.append(r)

        # Sort descending by created_at
        filtered.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        paginated = filtered[safe_offset : safe_offset + safe_limit]
        return [self.deserialize_entry(dict(p)) for p in paginated]

    def count_entries(
        self,
        account_id: Optional[str] = None,
        user_id: Optional[Union[int, str]] = None,
        entry_type: Optional[str] = None,
        status: Optional[str] = None,
        transaction_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> int:
        """Counts total ledger entries matching criteria."""
        target_uid: Optional[Union[int, str]] = None
        if user_id is not None:
            raw_uid = str(user_id).strip()
            if raw_uid and raw_uid.lower() not in ("none", "null"):
                try:
                    target_uid = int(raw_uid)
                except (ValueError, TypeError):
                    target_uid = raw_uid

        if self.client is not None:
            query = self.get_collection_ref()
            if transaction_id:
                query = query.where("entry_code", "==", str(transaction_id).strip())
            elif target_uid is not None:
                query = query.where("user_id", "==", target_uid)
            elif account_id:
                query = query.where("account_id", "==", str(account_id).strip())
            if entry_type:
                query = query.where("entry_type", "==", str(entry_type).strip())
            if status:
                query = query.where("status", "==", str(status).strip())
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
            if transaction_id and r.get("entry_code") != str(transaction_id).strip():
                continue
            if target_uid is not None:
                r_uid = r.get("user_id")
                if isinstance(target_uid, int):
                    if str(r_uid).strip() != str(target_uid):
                        continue
                else:
                    if str(r_uid or "").strip().lower() != str(target_uid).lower():
                        continue
            if target_uid is None and account_id and r.get("account_id") != str(account_id).strip():
                continue
            if entry_type and r.get("entry_type") != str(entry_type).strip():
                continue
            if status and r.get("status") != str(status).strip():
                continue
            c_at = str(r.get("created_at", ""))
            if start_date and c_at < str(start_date).strip():
                continue
            if end_date and c_at > str(end_date).strip():
                continue
            count += 1
        return count
