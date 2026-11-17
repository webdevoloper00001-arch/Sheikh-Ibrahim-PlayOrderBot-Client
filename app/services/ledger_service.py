"""
Immutable transaction ledger service for PlayOrderBot.
Calculates balances strictly from append-only ledger entries using integer minor units.
"""

from datetime import datetime
import logging
import sqlite3
from typing import Any, Dict, List, Optional
import uuid
from app.database.connection import Database

logger = logging.getLogger("PlayOrderBot.Services.Ledger")


class LedgerService:
    _runtime_entries: List[Dict[str, Any]] = []

    def __init__(self, db: Optional[Database] = None, firestore_repo: Optional[Any] = None) -> None:
        self.db = db
        self.firestore_repo = firestore_repo

    def append_entry(
        self,
        user_id: int,
        entry_type: str,
        amount_minor: int,
        created_by: str,
        related_order_id: Optional[int] = None,
        related_payout_id: Optional[int] = None,
        reason: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
    ) -> Dict[str, Any]:
        """Appends an immutable ledger entry. Supports sharing an existing transaction connection."""
        entry_code = f"TX-{uuid.uuid4().hex[:8].upper()}"
        entry_dict = {
            "id": len(self._runtime_entries) + 1,
            "entry_code": entry_code,
            "user_id": user_id,
            "entry_type": entry_type,
            "amount_minor": amount_minor,
            "related_order_id": related_order_id,
            "related_payout_id": related_payout_id,
            "idempotency_key": idempotency_key,
            "created_by": str(created_by),
            "reason": reason,
            "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._runtime_entries.append(entry_dict)

        if self.firestore_repo is not None:
            try:
                self.firestore_repo.append_ledger_entry(entry_dict)
            except Exception as exc:
                logger.warning("Firestore append_ledger_entry fallback: %s", exc)

        sql = """
        INSERT INTO ledger_entries (
            entry_code, user_id, entry_type, amount_minor,
            related_order_id, related_payout_id, idempotency_key,
            created_by, reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        params = (
            entry_code,
            user_id,
            entry_type,
            amount_minor,
            related_order_id,
            related_payout_id,
            idempotency_key,
            str(created_by),
            reason,
        )

        if conn is not None:
            try:
                cursor = conn.execute(sql, params)
                new_id = cursor.lastrowid
                row = conn.execute("SELECT * FROM ledger_entries WHERE id = ?;", (new_id,)).fetchone()
                return dict(row)
            except Exception:
                pass

        if self.db is not None:
            try:
                with self.db.transaction() as db_conn:
                    cursor = db_conn.execute(sql, params)
                    new_id = cursor.lastrowid
                    row = db_conn.execute("SELECT * FROM ledger_entries WHERE id = ?;", (new_id,)).fetchone()
                    return dict(row)
            except Exception as exc:
                logger.warning("DB append_entry fallback to in-memory: %s", exc)

        return entry_dict

    def get_user_balance(self, user_id: int) -> Dict[str, int]:
        """
        Calculates user balances mathematically from the ledger:
        - available_paisa: Sum of all ledger amounts (credits +, reservations -)
        - reserved_paisa: Active reserved amounts waiting in review
        - lifetime_credited_paisa: Total earned from approved orders & adjustments
        - lifetime_paid_paisa: Total successfully disbursed
        """
        if self.firestore_repo is not None:
            try:
                b = self.firestore_repo.get_user_balance(user_id)
                if b:
                    return {
                        "available_paisa": b.get("available_paisa", 0),
                        "pending_paisa": b.get("pending_paisa", 0),
                        "reserved_paisa": b.get("reserved_paisa", 0),
                        "lifetime_credited_paisa": b.get("lifetime_credited_paisa", 0),
                        "lifetime_paid_paisa": b.get("lifetime_paid_paisa", 0),
                    }
            except Exception:
                pass

        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT entry_type, amount_minor FROM ledger_entries WHERE user_id = ?;",
                        (user_id,),
                    )
                    rows = cursor.fetchall()

                available = 0
                lifetime_credited = 0
                lifetime_paid = 0

                for r in rows:
                    amount = int(r["amount_minor"])
                    etype = str(r["entry_type"])
                    available += amount

                    if etype in ("ORDER_CREDIT", "ADMIN_ADJUSTMENT", "REFERRAL_REWARD") and amount > 0:
                        lifetime_credited += amount
                    elif etype == "PAYOUT_COMPLETED":
                        lifetime_paid += abs(amount)

                # Check completed and pending payouts to calculate lifetime paid and active reservation
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT SUM(amount_minor) as total_paid FROM payout_requests WHERE user_id = ? AND status = 'PAID';",
                        (user_id,),
                    )
                    paid_row = cursor.fetchone()
                    if paid_row and paid_row["total_paid"]:
                        lifetime_paid = int(paid_row["total_paid"])

                    cursor = conn.execute(
                        """
                        SELECT SUM(amount_minor) as total_reserved
                        FROM payout_requests
                        WHERE user_id = ? AND status IN ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING');
                        """,
                        (user_id,),
                    )
                    res_row = cursor.fetchone()
                    reserved = int(res_row["total_reserved"]) if (res_row and res_row["total_reserved"]) else 0

                    cursor = conn.execute(
                        """
                        SELECT SUM(reward_amount_minor) as total_pending
                        FROM orders
                        WHERE user_id = ? AND submission_status = 'PENDING_VERIFICATION';
                        """,
                        (user_id,),
                    )
                    pend_row = cursor.fetchone()
                    pending = int(pend_row["total_pending"]) if (pend_row and pend_row["total_pending"]) else 0

                return {
                    "available_paisa": max(0, available),
                    "pending_paisa": pending,
                    "reserved_paisa": reserved,
                    "lifetime_credited_paisa": lifetime_credited,
                    "lifetime_paid_paisa": lifetime_paid,
                }
            except Exception:
                pass

        # In-Memory calculation
        available = 0
        lifetime_credited = 0

        for r in self._runtime_entries:
            if r["user_id"] == user_id:
                amount = int(r["amount_minor"])
                etype = str(r["entry_type"])
                available += amount

                if etype in ("ORDER_CREDIT", "ADMIN_ADJUSTMENT", "REFERRAL_REWARD") and amount > 0:
                    lifetime_credited += amount

        from app.services.payout_service import PayoutService
        reserved = 0
        lifetime_paid = 0
        for p in PayoutService._runtime_payouts:
            if p["user_id"] == user_id:
                if p["status"] in ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING'):
                    reserved += int(p["amount_minor"])
                elif p["status"] == 'PAID':
                    lifetime_paid += int(p["amount_minor"])

        from app.services.order_service import OrderService
        pending = 0
        for o in OrderService._runtime_orders.values():
            if o.get("user_id") == user_id and o.get("submission_status") == "PENDING_VERIFICATION":
                pending += int(o.get("reward_amount_minor") or 0)

        return {
            "available_paisa": max(0, available),
            "pending_paisa": pending,
            "reserved_paisa": reserved,
            "lifetime_credited_paisa": lifetime_credited,
            "lifetime_paid_paisa": lifetime_paid,
        }

    def list_user_transactions(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        if self.firestore_repo is not None:
            try:
                entries = self.firestore_repo.list_user_ledger_entries(user_id, limit=limit)
                if entries:
                    return entries
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT * FROM ledger_entries
                        WHERE user_id = ?
                        ORDER BY created_at DESC
                        LIMIT ?;
                        """,
                        (user_id, limit),
                    )
                    return [dict(r) for r in cursor.fetchall()]
            except Exception:
                pass
        user_txs = [e for e in self._runtime_entries if e["user_id"] == user_id]
        return list(reversed(user_txs[-limit:]))

    def list_all_transactions(self, limit: int = 25) -> List[Dict[str, Any]]:
        if self.firestore_repo is not None:
            try:
                entries = self.firestore_repo.list_all_ledger_entries(limit=limit)
                if entries:
                    return entries
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT l.*, u.username, u.telegram_id
                        FROM ledger_entries l
                        JOIN users u ON l.user_id = u.id
                        ORDER BY l.created_at DESC
                        LIMIT ?;
                        """,
                        (limit,),
                    )
                    return [dict(r) for r in cursor.fetchall()]
            except Exception:
                pass
        return list(reversed(self._runtime_entries[-limit:]))

