"""
PlayOrderBot — Authoritative Centralized Audit Service.

Provides unified, institutional-grade audit trail logging with automated PII sanitization,
standardized event classification, and canonical identity tracking.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - Decoupled from transport layer and storage implementations.
    - Reusable across bot handlers, admin REST APIs, and background tasks.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

from app.common.audit_events import AuditEventCategory, AuditEventType, get_event_category
from app.common.pii_sanitizer import sanitize_audit_data
from app.database.daos.audit_dao import AuditDAO

logger = logging.getLogger("PlayOrderBot.Services.Audit")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def normalize_actor_id(actor: Union[str, int, None]) -> Tuple[str, Optional[int]]:
    """
    Resolves an actor reference into (canonical_actor_id, numeric_telegram_id).
    e.g. 12345 -> ('telegram:12345', 12345)
    e.g. 'telegram:12345' -> ('telegram:12345', 12345)
    e.g. 'admin:superadmin' -> ('admin:superadmin', None)
    """
    if actor is None:
        return "", None

    s = str(actor).strip()
    if not s:
        return "", None

    if s.isdigit():
        num = int(s)
        return f"telegram:{num}", num

    if s.startswith("telegram:"):
        raw_num = s.split(":", 1)[1].strip()
        try:
            return s, int(raw_num)
        except (ValueError, TypeError):
            return s, None

    return s, None


class AuditService:
    """
    Centralized Authoritative Audit Service for PlayOrderBot.
    Enforces automatic PII scrubbing, canonical actor resolution, and standardized classification.
    """

    _runtime_logs: List[Dict[str, Any]] = []

    def __init__(
        self,
        db: Optional[Any] = None,
        firestore_repo: Optional[Any] = None,
        audit_dao: Optional[AuditDAO] = None,
        config: Optional[Any] = None,
    ) -> None:
        self.db = db
        self.firestore_repo = firestore_repo
        self.audit_dao = audit_dao or getattr(firestore_repo, "audit_dao", None)
        self.config = config

    # -------------------------------------------------------------------------
    # CORE LOGGING METHODS
    # -------------------------------------------------------------------------

    def log(
        self,
        actor_telegram_id: Optional[int] = None,
        action: str = "",
        entity_type: str = "",
        entity_id: Optional[str] = None,
        details: Optional[Union[Dict[str, Any], str]] = None,
        actor_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        status: str = "SUCCESS",
        category: Optional[str] = None,
        transaction: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Primary audit logging method.
        Preserves 100% backward compatibility with legacy `AuditService.log()` calls.
        """
        # 1. Identity Resolution
        raw_actor = actor_id or actor_telegram_id
        canon_actor_id, numeric_tid = normalize_actor_id(raw_actor)
        if numeric_tid is None and actor_telegram_id is not None:
            try:
                numeric_tid = int(actor_telegram_id)
            except (ValueError, TypeError):
                numeric_tid = None

        # 2. Automated PII & Secret Sanitization
        sanitized_details = sanitize_audit_data(details)
        if isinstance(sanitized_details, (dict, list)):
            details_str = json.dumps(sanitized_details)
        else:
            details_str = str(sanitized_details or "")

        # 3. Standardized Event Classification
        resolved_category = category or get_event_category(action)
        norm_status = str(status or "SUCCESS").strip().upper()

        log_id = f"AUD-{uuid.uuid4().hex[:12].upper()}"
        log_entry: Dict[str, Any] = {
            "id": log_id,
            "actor_id": canon_actor_id,
            "actor_telegram_id": numeric_tid,
            "action": str(action or "UNKNOWN").strip(),
            "category": resolved_category,
            "entity_type": str(entity_type or "").strip(),
            "entity_id": str(entity_id) if entity_id is not None else None,
            "details": details_str,
            "raw_details": sanitized_details if isinstance(sanitized_details, dict) else {},
            "status": norm_status,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "created_at": _get_utc_now_str(),
        }

        # 4. In-Memory Tracking (for tests and isolated harnesses)
        self._runtime_logs.append(log_entry)

        # 5. Authoritative Persistence via AuditDAO
        if self.audit_dao is not None:
            try:
                self.audit_dao.append_log(log_entry, transaction=transaction)
            except Exception as exc:
                logger.warning("AuditDAO append_log fallback: %s", exc)
        elif self.firestore_repo is not None:
            try:
                self.firestore_repo.record_audit(
                    actor_telegram_id=numeric_tid,
                    action=action,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    details=details_str,
                    actor_id=canon_actor_id,
                )
            except Exception as exc:
                logger.warning("Firestore record_audit fallback: %s", exc)

        # 6. SQLite Fallback (if relational connection configured)
        if self.db is not None:
            try:
                sql = """
                INSERT INTO audit_logs (
                    actor_telegram_id, action, entity_type, entity_id, details
                ) VALUES (?, ?, ?, ?, ?);
                """
                with self.db.transaction() as conn:
                    conn.execute(sql, (numeric_tid, action, entity_type, entity_id, details_str))
            except Exception as exc:
                logger.debug("SQLite audit fallback: %s", exc)

        return log_entry

    def log_action(
        self,
        admin_id: Optional[Union[int, str]] = None,
        action: str = "",
        details: Optional[Union[Dict[str, Any], str]] = None,
        actor_id: Optional[str] = None,
        entity_type: str = "admin",
        entity_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        status: str = "SUCCESS",
        category: Optional[str] = None,
        transaction: Optional[Any] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """
        Standard alias for `log_action` expected by Admin API and Security Handlers.
        Resolves the previous `hasattr(audit_service, 'log_action')` mismatch across the codebase.
        """
        resolved_actor = actor_id or admin_id
        resolved_entity_id = entity_id or (str(admin_id) if admin_id is not None else None)

        # Merge any extra kwargs into details
        merged_details = dict(details) if isinstance(details, dict) else ({"info": details} if details else {})
        for k, v in kwargs.items():
            if k not in ("actor_telegram_id", "admin_telegram_id"):
                merged_details[k] = v

        numeric_tid: Optional[int] = None
        if isinstance(admin_id, int):
            numeric_tid = admin_id
        elif isinstance(admin_id, str) and admin_id.isdigit():
            numeric_tid = int(admin_id)

        return self.log(
            actor_telegram_id=numeric_tid,
            action=action,
            entity_type=entity_type,
            entity_id=resolved_entity_id,
            details=merged_details,
            actor_id=str(resolved_actor) if resolved_actor else None,
            ip_address=ip_address,
            user_agent=user_agent,
            status=status,
            category=category,
            transaction=transaction,
        )

    def log_event(
        self,
        event_type: str,
        actor_id: Union[str, int],
        target_type: str = "",
        target_id: Optional[str] = None,
        details: Optional[Any] = None,
        status: str = "SUCCESS",
        category: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
        transaction: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Structured canonical event logger for modern event-driven modules.
        """
        merged_details = dict(details) if isinstance(details, dict) else ({"payload": details} if details else {})
        if request_id:
            merged_details["request_id"] = str(request_id)

        return self.log(
            action=event_type,
            actor_id=str(actor_id),
            entity_type=target_type,
            entity_id=target_id,
            details=merged_details,
            status=status,
            category=category,
            ip_address=ip_address,
            user_agent=user_agent,
            transaction=transaction,
        )

    # -------------------------------------------------------------------------
    # QUERY & REPORTING API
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
        """Queries audit log records with filtering and pagination."""
        if self.audit_dao is not None:
            try:
                return self.audit_dao.list_logs(
                    actor_id=actor_id,
                    actor_telegram_id=actor_telegram_id,
                    action=action,
                    category=category,
                    status=status,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    start_date=start_date,
                    end_date=end_date,
                    limit=limit,
                    offset=offset,
                )
            except Exception as exc:
                logger.warning("AuditDAO list_logs fallback to runtime: %s", exc)

        # In-Memory query evaluation
        filtered = list(self._runtime_logs)
        if actor_id:
            filtered = [r for r in filtered if r.get("actor_id") == actor_id]
        if actor_telegram_id is not None:
            filtered = [r for r in filtered if r.get("actor_telegram_id") == int(actor_telegram_id)]
        if action:
            filtered = [r for r in filtered if r.get("action") == action]
        if category:
            filtered = [r for r in filtered if r.get("category") == category]
        if status:
            filtered = [r for r in filtered if r.get("status") == status]
        if entity_type:
            filtered = [r for r in filtered if r.get("entity_type") == entity_type]
        if entity_id:
            filtered = [r for r in filtered if str(r.get("entity_id") or "") == str(entity_id)]
        if start_date:
            filtered = [r for r in filtered if str(r.get("created_at", "")) >= str(start_date).strip()]
        if end_date:
            filtered = [r for r in filtered if str(r.get("created_at", "")) <= str(end_date).strip()]

        filtered.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        return filtered[offset : offset + limit]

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
        """Counts total audit log entries matching criteria."""
        if self.audit_dao is not None:
            try:
                return self.audit_dao.count_logs(
                    action=action,
                    category=category,
                    status=status,
                    entity_type=entity_type,
                    actor_id=actor_id,
                    actor_telegram_id=actor_telegram_id,
                    entity_id=entity_id,
                    start_date=start_date,
                    end_date=end_date,
                )
            except Exception as exc:
                logger.warning("AuditDAO count_logs fallback: %s", exc)

        count = 0
        target_tid = int(actor_telegram_id) if actor_telegram_id is not None else None
        for r in self._runtime_logs:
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

    def list_logs_paginated(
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
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Queries paginated audit logs with filtering and accurate total count.
        Delegates to AuditDAO when available, with runtime in-memory fallbacks.
        """
        logs = self.list_logs(
            actor_id=actor_id,
            actor_telegram_id=actor_telegram_id,
            action=action,
            category=category,
            status=status,
            entity_type=entity_type,
            entity_id=entity_id,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=offset,
        )
        total = self.count_logs(
            action=action,
            category=category,
            status=status,
            entity_type=entity_type,
            actor_id=actor_id,
            actor_telegram_id=actor_telegram_id,
            entity_id=entity_id,
            start_date=start_date,
            end_date=end_date,
        )
        return logs, total

    def get_log_by_id(self, log_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a single audit log entry by its unique log_id."""
        if not log_id or not str(log_id).strip():
            return None
        lid = str(log_id).strip()
        dao = self.audit_dao or getattr(self.firestore_repo, "audit_dao", None)
        if dao is not None:
            return dao.get_by_id(lid)
        for r in self._runtime_logs:
            if r.get("id") == lid:
                return dict(r)
        return None
