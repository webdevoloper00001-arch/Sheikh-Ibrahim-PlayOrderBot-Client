"""
Database package for PlayOrderBot.
Provides self-contained SQLite database with WAL mode and in-memory caching.
"""

from app.database.connection import Database
from app.database.base_repository import BaseRepository, IBaseRepository, is_quota_exceeded_error
from app.database.sqlite_repo import SQLiteRepository, FirestoreRepository

__all__ = [
    "Database",
    "BaseRepository",
    "IBaseRepository",
    "is_quota_exceeded_error",
    "SQLiteRepository",
    "FirestoreRepository",
]
