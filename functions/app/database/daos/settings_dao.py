"""
PlayOrderBot — SettingsDAO (Settings Data Access Object).

Encapsulates data access, schema normalization, and persistence
for the authoritative `settings` collection in Firestore.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - DAO handles database access, schema mapping, and persistence only.
    - Business rules, metadata, and validation reside in SettingsService.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Union

try:
    from google.cloud import firestore
    HAS_FIRESTORE = True
except ImportError:
    firestore = None
    HAS_FIRESTORE = False

logger = logging.getLogger("PlayOrderBot.DAO.Settings")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class SettingsDAO:
    """
    Data Access Object for `settings` collection in Firestore.
    Provides storage-layer CRUD, version tracking, in-memory caching, and batch retrieval.
    """

    BASE_COLLECTION = "settings"
    _cached_settings: Optional[Dict[str, Dict[str, Any]]] = None
    _cached_at: float = 0.0
    CACHE_TTL: float = 60.0  # 60s in-memory cache to eliminate redundant full collection reads

    @classmethod
    def invalidate_cache(cls) -> None:
        """Invalidates in-memory settings cache."""
        cls._cached_settings = None
        cls._cached_at = 0.0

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
        """Returns a Firestore CollectionReference for the resolved collection name."""
        active_client = client or self.client
        if active_client is None:
            raise RuntimeError("Firestore client is not initialized in SettingsDAO.")
        return active_client.collection(self.get_collection_name())

    # -------------------------------------------------------------------------
    # CRUD OPERATIONS
    # -------------------------------------------------------------------------

    def get(self, key: str, client: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        """
        Retrieves full setting document including value, metadata, version, and updated timestamp.
        Returns None if setting document does not exist.
        """
        clean_key = str(key).strip()
        if not clean_key:
            return None

        active_client = client or self.client
        if active_client is not None:
            try:
                doc = self.get_collection_ref(active_client).document(clean_key).get()
                if doc.exists:
                    data = doc.to_dict() or {}
                    data.setdefault("key", clean_key)
                    return data
                return None
            except Exception as exc:
                logger.warning("SettingsDAO.get error for key '%s': %s", clean_key, exc)
                return None

        # Fallback to mock storage
        raw = self._mock_storage.get(clean_key)
        if raw is not None:
            data = dict(raw)
            data.setdefault("key", clean_key)
            return data
        return None

    def get_value(self, key: str, default: Optional[str] = None, client: Optional[Any] = None) -> Optional[str]:
        """Reads setting value string, returning default if not found."""
        doc = self.get(key, client=client)
        if doc is not None and "value" in doc:
            return str(doc["value"])
        return default

    def set(
        self,
        key: str,
        value: str,
        updated_by: str = "SYSTEM",
        version: Optional[int] = None,
        reason: Optional[str] = None,
        client: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Sets a system setting value with versioning and audit metadata.
        Returns the updated document payload.
        """
        SettingsDAO.invalidate_cache()
        clean_key = str(key).strip()
        if not clean_key:
            raise ValueError("Setting key cannot be empty.")

        existing = self.get(clean_key, client=client)
        current_version = int(existing.get("version", 0)) if existing and "version" in existing else 0
        new_version = version if version is not None else (current_version + 1)

        payload: Dict[str, Any] = {
            "key": clean_key,
            "value": str(value),
            "updated_by": str(updated_by),
            "updated_at": _get_utc_now_str(),
            "version": new_version,
        }
        if reason:
            payload["reason"] = str(reason).strip()

        active_client = client or self.client
        if active_client is not None:
            try:
                self.get_collection_ref(active_client).document(clean_key).set(payload)
                return payload
            except Exception as exc:
                logger.error("SettingsDAO.set error for key '%s': %s", clean_key, exc)
                raise

        self._mock_storage[clean_key] = payload
        return payload

    def get_all(self, client: Optional[Any] = None) -> Dict[str, Dict[str, Any]]:
        """
        Returns all stored settings documents keyed by setting key.
        Uses in-memory TTL caching to avoid repeated full-collection scans.
        """
        now = time.time()
        if (
            SettingsDAO._cached_settings is not None
            and (now - SettingsDAO._cached_at) < SettingsDAO.CACHE_TTL
        ):
            return {k: dict(v) for k, v in SettingsDAO._cached_settings.items()}

        res: Dict[str, Dict[str, Any]] = {}
        active_client = client or self.client
        if active_client is not None:
            try:
                docs = self.get_collection_ref(active_client).stream()
                for d in docs:
                    data = d.to_dict() or {}
                    data.setdefault("key", d.id)
                    res[d.id] = data
                SettingsDAO._cached_settings = {k: dict(v) for k, v in res.items()}
                SettingsDAO._cached_at = time.time()
                return res
            except Exception as exc:
                logger.warning("SettingsDAO.get_all error: %s", exc)
                if SettingsDAO._cached_settings is not None:
                    logger.info("Serving stale cached settings as fallback.")
                    return {k: dict(v) for k, v in SettingsDAO._cached_settings.items()}
                return res

        for k, v in self._mock_storage.items():
            data = dict(v)
            data.setdefault("key", k)
            res[k] = data
        SettingsDAO._cached_settings = {k: dict(v) for k, v in res.items()}
        SettingsDAO._cached_at = time.time()
        return res

    def get_all_values(self, client: Optional[Any] = None) -> Dict[str, str]:
        """Returns all system settings as key-value pairs."""
        all_docs = self.get_all(client=client)
        return {k: str(doc.get("value", "")) for k, doc in all_docs.items() if "value" in doc}
