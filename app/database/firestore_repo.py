"""
PlayOrderBot — Firestore Repository Backward Compatibility Layer.
Re-exports SQLiteRepository as FirestoreRepository for seamless zero-downtime compatibility.
All database persistence runs on self-contained SQLite (WAL mode) with in-memory caching.
"""

import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Dict, Optional, Tuple

from app.database.sqlite_repo import (
    SQLiteRepository,
    FirestoreRepository,
    AutoPersistCollection,
    AutoPersistDoc,
    _MockFirestoreClient,
    _MockCollectionProxy,
    _MockQuery,
    _MockDocSnapshot,
    _MockDocRef,
    _PrefixedFirestoreClient,
    _parse_service_account_json_env,
    _to_safe_float,
    _to_utc_datetime,
    _get_utc_now_str,
    is_quota_exceeded_error,
)


def _resolve_firestore_credentials() -> Tuple[Optional[Any], Optional[str], str]:
    """Resolves credentials safely without external cloud SDK dependencies."""
    for env_key in ("FIREBASE_SERVICE_ACCOUNT_JSON", "GOOGLE_APPLICATION_CREDENTIALS_JSON"):
        raw_json = os.getenv(env_key, "").strip()
        if raw_json:
            info, _ = _parse_service_account_json_env(raw_json)
            if info:
                creds = None
                try:
                    from google.oauth2 import service_account
                    creds = service_account.Credentials.from_service_account_info(info)
                except Exception:
                    pass
                return creds, info.get("project_id"), f"env:{env_key}"
            raise ValueError(f"Invalid service account JSON in {env_key}.")

    render_secret = Path("/etc/secrets/firebase-service-account.json")
    if render_secret.is_file():
        try:
            info = json.loads(render_secret.read_text(encoding="utf-8"))
            creds = None
            try:
                from google.oauth2 import service_account
                creds = service_account.Credentials.from_service_account_info(info)
            except Exception:
                pass
            return creds, info.get("project_id"), "render:/etc/secrets/firebase-service-account.json"
        except Exception:
            pass

    for env_key in ("FIREBASE_SERVICE_ACCOUNT_FILE", "GOOGLE_APPLICATION_CREDENTIALS"):
        val = os.getenv(env_key, "").strip()
        if val and Path(val).is_file():
            try:
                info = json.loads(Path(val).read_text(encoding="utf-8"))
                creds = None
                try:
                    from google.oauth2 import service_account
                    creds = service_account.Credentials.from_service_account_info(info)
                except Exception:
                    pass
                return creds, info.get("project_id"), f"file_env:{env_key}"
            except Exception:
                pass

    if os.getenv("FIRESTORE_PREFER_ADC", "").lower() not in ("false", "0", "no"):
        try:
            import google.auth
            adc_creds, adc_project = google.auth.default()
            if adc_creds is not None:
                source_tag = "env:GOOGLE_APPLICATION_CREDENTIALS" if os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip() else "adc_default"
                return adc_creds, adc_project, source_tag
        except Exception:
            pass

    return None, None, "adc_default"

__all__ = [
    "SQLiteRepository",
    "FirestoreRepository",
    "AutoPersistCollection",
    "AutoPersistDoc",
    "_MockFirestoreClient",
    "_MockCollectionProxy",
    "_MockQuery",
    "_MockDocSnapshot",
    "_MockDocRef",
    "_PrefixedFirestoreClient",
    "_parse_service_account_json_env",
    "_resolve_firestore_credentials",
    "_to_safe_float",
    "_to_utc_datetime",
    "_get_utc_now_str",
    "is_quota_exceeded_error",
]
