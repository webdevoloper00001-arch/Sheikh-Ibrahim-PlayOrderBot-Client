"""
PlayOrderBot — Abstract Base Repository Architecture & Foundation Protocol.

Defines the standard repository contract (IBaseRepository Protocol and BaseRepository ABC)
enabling platform-agnostic data access ("Build Once, Configure Anywhere").
Allows future database migrations (e.g., PostgreSQL via Supabase/Neon, SQLite, MySQL)
without altering service or handler business logic.
"""

from __future__ import annotations

import abc
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Protocol, Set, Tuple, Union, runtime_checkable

logger = logging.getLogger("PlayOrderBot.Database.BaseRepository")


def is_quota_exceeded_error(exc: Optional[BaseException]) -> bool:
    """Generic rate limit / quota exceeded detector without external cloud SDK dependencies."""
    if exc is None:
        return False
    current: Optional[BaseException] = exc
    visited = set()
    while current and id(current) not in visited:
        visited.add(id(current))
        err_msg = str(current).lower()
        err_type = type(current).__name__.lower()
        if "quota exceeded" in err_msg or "resource_exhausted" in err_msg or "429" in err_msg or "resourceexhausted" in err_type:
            return True
        if hasattr(current, "code") and callable(getattr(current, "code")):
            try:
                c = current.code()
                c_name = getattr(c, "name", str(c)).upper()
                if "RESOURCE_EXHAUSTED" in c_name:
                    return True
            except Exception:
                pass
        current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)
    return False


@runtime_checkable
class IBaseRepository(Protocol):
    """
    Structural interface protocol for PlayOrderBot data repositories.
    Any concrete storage engine (Firestore, PostgreSQL, SQLite) conforms to this contract.
    """

    # --- User Management ---
    def get_or_create_user(
        self,
        telegram_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        referrer_id: Optional[int] = None,
    ) -> Dict[str, Any]: ...

    def get_user_by_telegram_id(self, telegram_id: int) -> Optional[Dict[str, Any]]: ...

    def update_user(self, telegram_id: int, **fields: Any) -> None: ...

    def list_users(self, limit: int = 50) -> List[Dict[str, Any]]: ...

    def list_users_paginated(
        self,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]: ...

    # --- Balance & Ledger ---
    def get_balance(self, user_id: int) -> Dict[str, Any]: ...

    def get_all_balances(self) -> List[Dict[str, Any]]: ...

    def list_user_ledger_entries(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]: ...

    def list_all_ledger_entries(self, limit: int = 25) -> List[Dict[str, Any]]: ...

    def list_ledger_transactions_for_user(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]: ...

    # --- Order Management ---
    def get_order_by_code(self, order_code: str) -> Optional[Dict[str, Any]]: ...

    def check_duplicate_order_id(self, normalized_order_id: str) -> Optional[Dict[str, Any]]: ...

    def check_token_duplicate(self, token_hash: str) -> Optional[Dict[str, Any]]: ...

    def list_orders_paginated(
        self,
        status: Optional[str] = None,
        item_type: Optional[str] = None,
        search: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        sort_by: Optional[str] = None,
        sort_dir: Optional[str] = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]: ...

    def get_all_orders(self, limit: Optional[int] = None) -> List[Dict[str, Any]]: ...

    # --- Withdrawal Management ---
    def list_withdrawals_paginated(
        self,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]: ...

    def get_all_withdrawals(self, limit: Optional[int] = None) -> List[Dict[str, Any]]: ...

    def list_payout_queue(self, status: str = "REQUESTED") -> List[Dict[str, Any]]: ...

    # --- Settings & Payment Methods ---
    def get_all_settings(self) -> Dict[str, str]: ...

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]: ...

    def set_setting(self, key: str, value: str, updated_by: str = "SYSTEM") -> None: ...

    # --- Disputes & Diagnostics ---
    def list_open_disputes(self, limit: int = 20) -> List[Dict[str, Any]]: ...

    def verify_connection(self) -> Tuple[bool, str]: ...


class BaseRepository(abc.ABC):
    """
    Abstract Base Class for PlayOrderBot repositories.
    Provides standard helper utilities, caching contracts, and error classification.
    """

    @classmethod
    def is_quota_error(cls, exc: BaseException) -> bool:
        """Returns True if exception is a 429 Quota Exceeded / ResourceExhausted condition."""
        return is_quota_exceeded_error(exc)

    @abc.abstractmethod
    def verify_connection(self) -> Tuple[bool, str]:
        """Verifies underlying database connectivity and returns (is_ok, message)."""
        pass
