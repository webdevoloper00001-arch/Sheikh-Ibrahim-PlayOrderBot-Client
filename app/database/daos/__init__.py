"""
PlayOrderBot DAO (Data Access Object) Layer.

Encapsulates database access, collection resolution, serialization,
and query construction for authoritative Firestore collections and in-memory mock testing.

Core Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
"""

from app.database.daos.ledger_dao import LedgerDAO
from app.database.daos.audit_dao import AuditDAO
from app.database.daos.balance_dao import BalanceDAO
from app.database.daos.settings_dao import SettingsDAO
from app.database.daos.payment_method_dao import PaymentMethodDAO
from app.database.daos.broadcast_dao import BroadcastDAO
from app.database.daos.admin_dao import AdminDAO

__all__ = [
    "LedgerDAO",
    "AuditDAO",
    "BalanceDAO",
    "SettingsDAO",
    "PaymentMethodDAO",
    "BroadcastDAO",
    "AdminDAO",
]
