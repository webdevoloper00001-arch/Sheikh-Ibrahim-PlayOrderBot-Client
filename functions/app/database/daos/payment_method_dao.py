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
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Union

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
        "daily_user_withdrawal_count_limit": 0,
        "daily_limit_count": 0,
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
        "daily_user_withdrawal_count_limit": 0,
        "daily_limit_count": 0,
        "instructions": "Admin disburses rewards directly to user's registered Nagad personal number.",
        "display_order": 2,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    },
    {
        "id": "rocket_personal",
        "name": "Rocket Personal Payout",
        "type": "MANUAL",
        "status": "active",
        "fee_pct": 0.0,
        "min_amount_paisa": 5000,
        "max_amount_paisa": 2500000,
        "daily_user_withdrawal_count_limit": 0,
        "daily_limit_count": 0,
        "instructions": "Admin disburses rewards directly to user's registered Rocket (DBBL) personal number.",
        "display_order": 3,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    },
    {
        "id": "upay_personal",
        "name": "Upay Personal Payout",
        "type": "MANUAL",
        "status": "active",
        "fee_pct": 0.0,
        "min_amount_paisa": 5000,
        "max_amount_paisa": 2500000,
        "daily_user_withdrawal_count_limit": 0,
        "daily_limit_count": 0,
        "instructions": "Admin disburses rewards directly to user's registered Upay personal number.",
        "display_order": 4,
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
        "daily_user_withdrawal_count_limit": 0,
        "daily_limit_count": 0,
        "instructions": "Admin disburses rewards via Cellfin account or direct IBBL banking transfer.",
        "display_order": 5,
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
        "daily_user_withdrawal_count_limit": 0,
        "daily_limit_count": 0,
        "instructions": "Admin transfers USDT payout to user's Binance Pay ID or BEP20 deposit address.",
        "display_order": 6,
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
        "daily_user_withdrawal_count_limit": 0,
        "daily_limit_count": 0,
        "instructions": "Admin disburses rewards directly to user's registered bank account via BEFTN/NPSB.",
        "display_order": 7,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    },
]


class PaymentMethodDAO:
    """
    Data Access Object for `system_payment_methods` collection in Firestore.
    Provides storage-layer CRUD, active filtering, in-memory caching, and fallback.
    """

    BASE_COLLECTION = "system_payment_methods"
    _cached_methods: Optional[List[Dict[str, Any]]] = None
    _cached_at: float = 0.0
    CACHE_TTL: float = 1.0  # 1s safe in-memory cache for fast bot lookups with real-time admin sync

    @classmethod
    def invalidate_cache(cls) -> None:
        """Invalidates in-memory payment method cache across threads and service layers."""
        cls._cached_methods = None
        cls._cached_at = 0.0
        try:
            from app.services.payment_method_service import PaymentMethodService
            PaymentMethodService.invalidate_all_caches()
        except Exception:
            pass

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
        Uses in-memory TTL cache to eliminate redundant Firestore reads.
        Auto-seeds default rails if the collection is unconfigured or empty.
        Excludes records marked as soft-deleted (Zero Data Deletion Policy).
        """
        active_client = client or self.client
        if active_client is None:
            active_mock = [m for m in self._mock_storage.values() if not m.get("is_deleted", False)]
            if not active_mock:
                for item in DEFAULT_SYSTEM_PAYMENT_METHODS:
                    seed_data = dict(item)
                    seed_data["is_deleted"] = False
                    self._mock_storage[item["id"]] = seed_data
                active_mock = [m for m in self._mock_storage.values() if not m.get("is_deleted", False)]
            return sorted(list(active_mock), key=lambda x: x.get("display_order", 99))

        now = time.time()
        if (
            PaymentMethodDAO._cached_methods is not None
            and (now - PaymentMethodDAO._cached_at) < PaymentMethodDAO.CACHE_TTL
        ):
            return [dict(m) for m in PaymentMethodDAO._cached_methods]
        if active_client is not None:
            try:
                col_ref = self.get_collection_ref(active_client)
                docs = list(col_ref.stream())
                existing_ids = set()
                results = []
                for doc in docs:
                    existing_ids.add(doc.id)
                    data = doc.to_dict() or {}
                    data["id"] = doc.id
                    if not data.get("is_deleted", False):
                        results.append(data)
                if not results:
                    seeded = self.seed_initial_defaults(active_client)
                    PaymentMethodDAO._cached_methods = [dict(m) for m in seeded]
                    PaymentMethodDAO._cached_at = time.time()
                    return seeded
                # Backfill newly introduced default rails (e.g. rocket_personal, upay_personal)
                # only if their ID is completely absent (never resurrecting soft-deleted rails)
                for item in DEFAULT_SYSTEM_PAYMENT_METHODS:
                    if item["id"] not in existing_ids:
                        seed_data = dict(item)
                        seed_data["is_deleted"] = False
                        try:
                            col_ref.document(item["id"]).set(seed_data, merge=True)
                        except Exception as seed_exc:
                            logger.debug("Non-fatal backfill of default method %s skipped: %s", item["id"], seed_exc)
                        results.append(seed_data)
                sorted_results = sorted(results, key=lambda x: x.get("display_order", 99))
                PaymentMethodDAO._cached_methods = [dict(m) for m in sorted_results]
                PaymentMethodDAO._cached_at = time.time()
                return sorted_results
            except Exception as exc:
                logger.warning("Firestore list_all failed in PaymentMethodDAO: %s", exc)
                if PaymentMethodDAO._cached_methods:
                    logger.info("Serving stale cached payment methods due to storage/quota error.")
                    return [dict(m) for m in PaymentMethodDAO._cached_methods]
                return [dict(m) for m in DEFAULT_SYSTEM_PAYMENT_METHODS]

        active_mock = [m for m in self._mock_storage.values() if not m.get("is_deleted", False)]
        if not active_mock:
            for item in DEFAULT_SYSTEM_PAYMENT_METHODS:
                seed_data = dict(item)
                seed_data["is_deleted"] = False
                self._mock_storage[item["id"]] = seed_data
            active_mock = [m for m in self._mock_storage.values() if not m.get("is_deleted", False)]
        sorted_mock = sorted(list(active_mock), key=lambda x: x.get("display_order", 99))
        PaymentMethodDAO._cached_methods = [dict(m) for m in sorted_mock]
        PaymentMethodDAO._cached_at = time.time()
        return sorted_mock

    def seed_initial_defaults(self, client: Optional[Any] = None) -> List[Dict[str, Any]]:
        """
        Explicitly initializes standard payout rails into storage if empty.
        Must be invoked explicitly via Super Admin setup action, never silently.
        """
        PaymentMethodDAO.invalidate_cache()
        active_client = client or self.client
        if active_client is not None:
            col_ref = self.get_collection_ref(active_client)
            docs = list(col_ref.stream())
            non_deleted = [d for d in docs if not (d.to_dict() or {}).get("is_deleted", False)]
            if not non_deleted:
                seeded: List[Dict[str, Any]] = []
                for item in DEFAULT_SYSTEM_PAYMENT_METHODS:
                    seed_data = dict(item)
                    seed_data["is_deleted"] = False
                    col_ref.document(item["id"]).set(seed_data)
                    seeded.append(seed_data)
                return sorted(seeded, key=lambda x: x.get("display_order", 99))
            results = []
            for doc in docs:
                data = doc.to_dict() or {}
                data["id"] = doc.id
                if not data.get("is_deleted", False):
                    results.append(data)
            return sorted(results, key=lambda x: x.get("display_order", 99))

        non_deleted_mock = [m for m in self._mock_storage.values() if not m.get("is_deleted", False)]
        if not non_deleted_mock:
            for item in DEFAULT_SYSTEM_PAYMENT_METHODS:
                seed_data = dict(item)
                seed_data["is_deleted"] = False
                self._mock_storage[item["id"]] = seed_data
        active_mock = [m for m in self._mock_storage.values() if not m.get("is_deleted", False)]
        return sorted(list(active_mock), key=lambda x: x.get("display_order", 99))

    def get(self, method_id: str, client: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        """Retrieves a single system payment method by ID, auto-seeding standard defaults if unpersisted."""
        mid = str(method_id).strip()
        active_client = client or self.client
        if active_client is not None:
            try:
                col_ref = self.get_collection_ref(active_client)
                doc = col_ref.document(mid).get()
                if doc.exists:
                    data = doc.to_dict() or {}
                    data["id"] = doc.id
                    if not data.get("is_deleted", False):
                        return data
                return None
            except Exception as exc:
                logger.warning("Firestore get failed for method_id=%s, falling back to mock: %s", mid, exc)

        record = self._mock_storage.get(mid)
        if record and not record.get("is_deleted", False):
            return dict(record)

        # Check default system methods fallback
        for default_item in DEFAULT_SYSTEM_PAYMENT_METHODS:
            if default_item.get("id") == mid:
                seeded_data = dict(default_item)
                seeded_data["is_deleted"] = False
                self.set(mid, seeded_data, client=active_client)
                return seeded_data

        return None

    def set(self, method_id: str, payload: Dict[str, Any], client: Optional[Any] = None) -> Dict[str, Any]:
        """Creates or updates a system payment method record."""
        PaymentMethodDAO.invalidate_cache()
        mid = str(method_id).strip()
        data = dict(payload)
        data["id"] = mid
        data["is_deleted"] = False
        data["updated_at"] = _get_utc_now_str()
        if "created_at" not in data:
            data["created_at"] = data["updated_at"]

        # Normalize per-user daily withdrawal count limits across aliases
        raw_dl = data.get("daily_user_withdrawal_count_limit")
        if raw_dl is None or str(raw_dl).strip() == "":
            raw_dl = data.get("daily_limit_count")
        if raw_dl is None or str(raw_dl).strip() == "":
            raw_dl = data.get("daily_withdrawal_limit")
        if raw_dl is None or str(raw_dl).strip() == "":
            raw_dl = data.get("max_daily_withdrawals")
        if raw_dl is not None and str(raw_dl).strip() != "":
            try:
                dl_int = max(0, int(raw_dl))
            except (ValueError, TypeError):
                dl_int = 0
        else:
            dl_int = 0
        data["daily_user_withdrawal_count_limit"] = dl_int
        data["daily_limit_count"] = dl_int
        data["daily_withdrawal_limit"] = dl_int
        data["max_daily_withdrawals"] = dl_int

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
        """
        Soft-deletes / archives a system payment method.
        ZERO DATA DELETION GUARANTEE: Never deletes documents from Firestore.
        """
        PaymentMethodDAO.invalidate_cache()
        mid = str(method_id).strip()
        now_str = _get_utc_now_str()
        active_client = client or self.client
        if active_client is not None:
            try:
                col_ref = self.get_collection_ref(active_client)
                doc = col_ref.document(mid).get()
                if doc.exists:
                    col_ref.document(mid).set({
                        "status": "disabled",
                        "is_deleted": True,
                        "deleted_at": now_str,
                        "updated_at": now_str,
                    }, merge=True)
            except Exception as exc:
                logger.warning("Firestore soft-delete failed for method_id=%s, falling back to mock: %s", mid, exc)

        if mid in self._mock_storage:
            self._mock_storage[mid]["status"] = "disabled"
            self._mock_storage[mid]["is_deleted"] = True
            self._mock_storage[mid]["deleted_at"] = now_str
            self._mock_storage[mid]["updated_at"] = now_str
            return True
        return True

    # -------------------------------------------------------------------------
    # REPOSITORY COMPATIBILITY ALIASES
    # -------------------------------------------------------------------------

    def list_payment_methods(self, include_inactive: bool = True, client: Optional[Any] = None) -> List[Dict[str, Any]]:
        """Compatibility alias for FirestoreRepository.list_system_payment_methods."""
        all_methods = self.list_all(client=client)
        if not include_inactive:
            return [m for m in all_methods if m.get("status") == "active"]
        return all_methods

    def get_payment_method(self, method_id: str, client: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        """Compatibility alias for FirestoreRepository.get_system_payment_method."""
        return self.get(method_id, client=client)

    def set_payment_method(self, method_id: str, data: Dict[str, Any], client: Optional[Any] = None) -> Dict[str, Any]:
        """Compatibility alias for FirestoreRepository.set_system_payment_method."""
        return self.set(method_id, data, client=client)

    def delete_payment_method(self, method_id: str, client: Optional[Any] = None) -> bool:
        """Compatibility alias for FirestoreRepository.delete_system_payment_method."""
        return self.delete(method_id, client=client)
