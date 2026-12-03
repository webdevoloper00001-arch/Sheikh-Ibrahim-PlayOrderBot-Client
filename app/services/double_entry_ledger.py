"""
PlayOrderBot — Double-Entry Financial Ledger Engine.

Implements immutable, atomic double-entry journal posting, balance mutation,
and transaction reversal governed by strict financial invariants:
  1. 100 paisa = 1 BDT.
  2. Integer minor units only; zero floating-point arithmetic.
  3. Total Debits == Total Credits for every journal entry.
  4. Atomic commit of journal lines and balance mutations.
  5. Idempotent duplicate protection.
  6. Historical entries are append-only; corrections execute as explicit reversals.

Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from app.common.chart_of_accounts import (
    AccountCategory,
    NormalBalance,
    get_account_definition,
    get_merchant_pool_account,
    get_pending_payouts_account,
    get_user_balance_account,
    is_valid_account,
    normalize_account_id,
)
from app.database.daos.balance_dao import BalanceDAO
from app.database.daos.ledger_dao import LedgerDAO

logger = logging.getLogger("PlayOrderBot.Services.DoubleEntryLedger")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# =============================================================================
# DATA STRUCTURES
# =============================================================================

@dataclass
class JournalLine:
    """Individual debit or credit leg of a double-entry journal transaction."""
    account_id: str
    direction: str  # "DEBIT" or "CREDIT"
    amount_minor: int  # Must be strictly positive integer (> 0)
    description: Optional[str] = None

    def __post_init__(self) -> None:
        self.direction = str(self.direction).strip().upper()
        if self.direction not in ("DEBIT", "CREDIT"):
            raise ValueError(f"Invalid journal line direction: {self.direction}. Must be DEBIT or CREDIT.")
        try:
            self.amount_minor = int(self.amount_minor)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Line amount_minor must be an integer: {self.amount_minor}") from exc
        if self.amount_minor <= 0:
            raise ValueError(f"Line amount_minor must be strictly positive: {self.amount_minor}")


@dataclass
class JournalTransaction:
    """A balanced double-entry financial journal transaction."""
    entry_type: str
    description: str
    lines: List[JournalLine]
    transaction_id: Optional[str] = None
    entry_code: Optional[str] = None
    idempotency_key: Optional[str] = None
    source_type: str = "manual"
    source_reference_id: Optional[str] = None
    actor_id: str = "SYSTEM"
    currency: str = "BDT"
    created_at: Optional[str] = None
    status: str = "POSTED"
    reversal_of: Optional[str] = None
    reversed_by: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.entry_code:
            self.entry_code = f"TX-{uuid.uuid4().hex[:8].upper()}"
        if not self.transaction_id:
            self.transaction_id = f"JRN-{self.entry_code}"
        if not self.created_at:
            self.created_at = _get_utc_now_str()
        self.currency = (self.currency or "BDT").strip().upper()

    @property
    def total_debit_minor(self) -> int:
        return sum(line.amount_minor for line in self.lines if line.direction == "DEBIT")

    @property
    def total_credit_minor(self) -> int:
        return sum(line.amount_minor for line in self.lines if line.direction == "CREDIT")

    @property
    def is_balanced(self) -> bool:
        return (
            len(self.lines) >= 2
            and self.total_debit_minor > 0
            and self.total_debit_minor == self.total_credit_minor
        )

    def to_dict(self) -> Dict[str, Any]:
        """Serializes journal transaction for Firestore storage with legacy backward compatibility."""
        debit_line = next((line for line in self.lines if line.direction == "DEBIT"), None)
        credit_line = next((line for line in self.lines if line.direction == "CREDIT"), None)

        # Extract primary user if any liability line exists
        user_id: Optional[int] = None
        account_id: Optional[str] = None
        for line in self.lines:
            if line.account_id.startswith("Liability:UserBalance:") or line.account_id.startswith("Liability:PendingPayouts:"):
                raw_aid = line.account_id.split(":", 2)[2]
                account_id = raw_aid
                if raw_aid.startswith("telegram:"):
                    try:
                        user_id = int(raw_aid.split(":", 1)[1])
                    except (ValueError, TypeError):
                        pass
                elif raw_aid.isdigit():
                    user_id = int(raw_aid)
                break

        # Compute user-perspective single-leg amount_minor for legacy readers
        user_amount_minor = 0
        if user_id is not None:
            user_credits = sum(line.amount_minor for line in self.lines if line.direction == "CREDIT" and str(user_id) in line.account_id)
            user_debits = sum(line.amount_minor for line in self.lines if line.direction == "DEBIT" and str(user_id) in line.account_id)
            user_amount_minor = user_credits - user_debits
        else:
            user_amount_minor = self.total_credit_minor

        payload = {
            "transaction_id": self.transaction_id,
            "entry_code": self.entry_code,
            "idempotency_key": self.idempotency_key,
            "entry_type": self.entry_type,
            "source_type": self.source_type,
            "source_reference_id": self.source_reference_id,
            "description": self.description,
            "reason": self.description,
            "actor_id": self.actor_id,
            "created_by": self.actor_id,
            "currency": self.currency,
            "created_at": self.created_at,
            "status": self.status,
            "total_debit_minor": self.total_debit_minor,
            "total_credit_minor": self.total_credit_minor,
            "is_balanced": self.is_balanced,
            "reversal_of": self.reversal_of,
            "reversed_by": self.reversed_by,
            "debit_account": debit_line.account_id if debit_line else "",
            "credit_account": credit_line.account_id if credit_line else "",
            "lines": [asdict(line) for line in self.lines],
            "legs": [asdict(line) for line in self.lines],
            # Legacy single-leg compatibility fields
            "amount_minor": user_amount_minor,
            "user_id": user_id,
            "telegram_id": user_id,
            "account_id": account_id or self.actor_id,
        }

        # Source reference aliases
        if self.source_type == "order" or self.entry_type in ("ORDER_CREDIT", "REVERSAL"):
            payload["related_order_id"] = self.source_reference_id
        elif self.source_type == "payout" or "PAYOUT" in self.entry_type:
            payload["related_payout_id"] = self.source_reference_id

        if self.metadata:
            payload.update(self.metadata)

        return payload


# =============================================================================
# DOUBLE-ENTRY LEDGER ENGINE
# =============================================================================

class DoubleEntryLedgerEngine:
    """
    Authoritative double-entry financial journal posting and balance settlement engine.
    """

    def __init__(
        self,
        ledger_dao: LedgerDAO,
        balance_dao: BalanceDAO,
        config: Optional[Any] = None,
    ) -> None:
        self.ledger_dao = ledger_dao
        self.balance_dao = balance_dao
        self.config = config
        self._lock = threading.RLock()

    # -------------------------------------------------------------------------
    # VALIDATION
    # -------------------------------------------------------------------------

    def validate_journal(self, journal: JournalTransaction) -> Tuple[bool, Optional[str]]:
        """
        Validates all financial invariants of a journal transaction prior to posting.
        Returns (is_valid, error_message).
        """
        if not journal.lines or len(journal.lines) < 2:
            return False, "INVALID_JOURNAL: A double-entry transaction must have at least 2 lines."

        if not journal.currency or journal.currency != "BDT":
            return False, f"INVALID_CURRENCY: Only 'BDT' is currently supported, got '{journal.currency}'."

        if not journal.description or not str(journal.description).strip():
            return False, "INVALID_METADATA: Transaction description is required."

        if not journal.entry_type or not str(journal.entry_type).strip():
            return False, "INVALID_METADATA: Transaction entry_type is required."

        # Validate lines and accounts
        total_debit = 0
        total_credit = 0

        for idx, line in enumerate(journal.lines):
            if not line.account_id or not is_valid_account(line.account_id):
                return False, f"INVALID_ACCOUNT: Account '{line.account_id}' at line {idx+1} is not in the authorized Chart of Accounts."

            if line.amount_minor <= 0:
                return False, f"INVALID_AMOUNT: Line {idx+1} amount must be strictly positive integer paisa (> 0)."

            if line.direction == "DEBIT":
                total_debit += line.amount_minor
            elif line.direction == "CREDIT":
                total_credit += line.amount_minor
            else:
                return False, f"INVALID_DIRECTION: Line {idx+1} direction must be DEBIT or CREDIT."

        # Check equilibrium
        if total_debit != total_credit:
            diff = abs(total_debit - total_credit)
            return False, (
                f"UNBALANCED_JOURNAL: Total Debits ({total_debit} paisa) != "
                f"Total Credits ({total_credit} paisa). Difference: {diff} paisa."
            )

        return True, None

    # -------------------------------------------------------------------------
    # POSTING & ATOMIC SETTLEMENT
    # -------------------------------------------------------------------------

    def post_journal(
        self,
        journal: JournalTransaction,
        transaction: Optional[Any] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Atomically posts a validated journal transaction and updates affected balance snapshots.
        Supports execution inside an active Firestore Transaction.
        """
        # 1. Invariant Validation
        is_valid, error_msg = self.validate_journal(journal)
        if not is_valid:
            logger.error("Journal validation failed: %s", error_msg)
            return False, error_msg or "VALIDATION_FAILED", None

        # 2. Idempotency Check
        idem_key = journal.idempotency_key
        if idem_key:
            existing = self.ledger_dao.get_by_entry_code(journal.entry_code, transaction=transaction)
            if existing is None and hasattr(self.ledger_dao, "get_by_idempotency_key"):
                existing = self.ledger_dao.get_by_idempotency_key(idem_key, transaction=transaction)
            if existing is not None:
                logger.info("Idempotent journal bypass for entry_code=%s / idem_key=%s", journal.entry_code, idem_key)
                return True, "IDEMPOTENT_EXISTING", existing

        # Extract balance mutations needed per user account
        # Mapping: user_id -> {"avail_delta": int, "rsv_delta": int}
        mutations: Dict[str, Dict[str, int]] = {}

        for line in journal.lines:
            if line.account_id.startswith("Liability:UserBalance:"):
                raw_user = line.account_id.split(":", 2)[2]
                delta = line.amount_minor if line.direction == "CREDIT" else -line.amount_minor
                m = mutations.setdefault(raw_user, {"avail_delta": 0, "rsv_delta": 0})
                m["avail_delta"] += delta

            elif line.account_id.startswith("Liability:PendingPayouts:"):
                raw_user = line.account_id.split(":", 2)[2]
                delta = line.amount_minor if line.direction == "CREDIT" else -line.amount_minor
                m = mutations.setdefault(raw_user, {"avail_delta": 0, "rsv_delta": 0})
                m["rsv_delta"] += delta

        payload = journal.to_dict()

        with self._lock:
            # 3. Verify user available balances do not drop below zero
            for raw_user, delta_dict in mutations.items():
                cur_bal = self.balance_dao.get_balance(raw_user, transaction=transaction)
                new_avail = cur_bal.get("available_paisa", 0) + delta_dict["avail_delta"]
                new_rsv = cur_bal.get("reserved_paisa", 0) + delta_dict["rsv_delta"]

                if new_avail < 0:
                    err = f"INSUFFICIENT_FUNDS: User '{raw_user}' available balance cannot be negative (current={cur_bal.get('available_paisa')}, delta={delta_dict['avail_delta']})."
                    logger.warning(err)
                    return False, err, None

                if new_rsv < 0:
                    err = f"INVALID_RESERVATION: User '{raw_user}' reserved balance cannot be negative (current={cur_bal.get('reserved_paisa')}, delta={delta_dict['rsv_delta']})."
                    logger.warning(err)
                    return False, err, None

                # Apply balance updates
                updates: Dict[str, Any] = {
                    "available_paisa": new_avail,
                    "reserved_paisa": new_rsv,
                }
                # Track lifetime metrics
                if delta_dict["avail_delta"] > 0 and journal.entry_type in ("ORDER_CREDIT", "ADMIN_ADJUSTMENT"):
                    updates["lifetime_credited_paisa"] = cur_bal.get("lifetime_credited_paisa", 0) + delta_dict["avail_delta"]
                elif journal.entry_type == "PAYOUT_COMPLETED":
                    updates["lifetime_paid_paisa"] = cur_bal.get("lifetime_paid_paisa", 0) + abs(delta_dict["rsv_delta"])

                self.balance_dao.update_balance_fields(raw_user, transaction=transaction, **updates)

            # 4. Write immutable ledger entry
            self.ledger_dao.append_entry(payload, transaction=transaction)

        return True, "POSTED", payload

    # -------------------------------------------------------------------------
    # REVERSALS
    # -------------------------------------------------------------------------

    def create_reversal(
        self,
        original_entry_code: str,
        actor_id: str,
        reason: str,
        transaction: Optional[Any] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Creates an explicit, atomic compensating reversal transaction for a posted journal.
        - Never edits or deletes the original journal.
        - Inverts every debit and credit line.
        - Prevents duplicate reversals.
        """
        if not original_entry_code or not str(original_entry_code).strip():
            return False, "INVALID_REFERENCE: original_entry_code is required.", None

        orig_code = str(original_entry_code).strip()
        original = self.ledger_dao.get_by_entry_code(orig_code, transaction=transaction)
        if original is None:
            return False, f"ENTRY_NOT_FOUND: Original transaction '{orig_code}' does not exist.", None

        if original.get("entry_type") == "REVERSAL":
            return False, "CANNOT_REVERSE_REVERSAL: Cannot reverse an existing reversal entry.", None

        if original.get("reversed_by"):
            return False, f"ALREADY_REVERSED: Transaction '{orig_code}' has already been reversed by '{original.get('reversed_by')}'.", None

        # Build inverted lines
        raw_lines = original.get("lines") or []
        if not raw_lines:
            # Fallback construct from debit_account and credit_account if legacy record
            d_acc = original.get("debit_account")
            c_acc = original.get("credit_account")
            amt = abs(int(original.get("amount_minor") or 0))
            if d_acc and c_acc and amt > 0:
                raw_lines = [
                    {"account_id": d_acc, "direction": "DEBIT", "amount_minor": amt},
                    {"account_id": c_acc, "direction": "CREDIT", "amount_minor": amt},
                ]
            else:
                return False, f"CANNOT_REVERSE: Original entry '{orig_code}' lacks journal lines.", None

        reversed_lines: List[JournalLine] = []
        for line in raw_lines:
            inv_dir = "CREDIT" if line.get("direction") == "DEBIT" else "DEBIT"
            reversed_lines.append(JournalLine(
                account_id=line["account_id"],
                direction=inv_dir,
                amount_minor=int(line["amount_minor"]),
                description=f"Reversal of {orig_code} leg",
            ))

        reversal_code = f"TX-REV-{uuid.uuid4().hex[:8].upper()}"
        reversal_journal = JournalTransaction(
            entry_type="REVERSAL",
            description=f"Compensating reversal of {orig_code}: {reason}",
            lines=reversed_lines,
            entry_code=reversal_code,
            idempotency_key=f"reversal_{orig_code}",
            source_type=original.get("source_type", "reversal"),
            source_reference_id=original.get("source_reference_id") or orig_code,
            actor_id=actor_id,
            currency=original.get("currency", "BDT"),
            reversal_of=orig_code,
        )

        ok, status_msg, payload = self.post_journal(reversal_journal, transaction=transaction)
        if not ok:
            return False, status_msg, None

        # Mark original as reversed
        original["reversed_by"] = reversal_code
        original["status"] = "REVERSED"
        self.ledger_dao.append_entry(original, transaction=transaction)

        return True, "REVERSED", payload

    # -------------------------------------------------------------------------
    # ADMINISTRATIVE ADJUSTMENTS
    # -------------------------------------------------------------------------

    def create_administrative_adjustment(
        self,
        user_id: Union[int, str],
        amount_minor: int,
        direction: str,
        reason: str,
        actor_id: str,
        idempotency_key: Optional[str] = None,
        reference_id: Optional[str] = None,
        transaction: Optional[Any] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Executes a secure, balanced double-entry administrative balance adjustment.
        - direction: 'CREDIT' (adds funds to user liability) or 'DEBIT' (deducts funds from user liability)
        - amount_minor: strictly positive integer paisa (> 0)
        - balanced legs: total debits == total credits
        - idempotent when idempotency_key is supplied
        """
        norm_dir = str(direction or "").strip().upper()
        if norm_dir not in ("CREDIT", "DEBIT"):
            return False, f"INVALID_DIRECTION: Adjustment direction must be 'CREDIT' or 'DEBIT', got '{direction}'.", None

        try:
            amt = int(amount_minor)
        except (ValueError, TypeError):
            return False, f"INVALID_AMOUNT: Amount must be an integer: {amount_minor}", None

        if amt <= 0:
            return False, f"INVALID_AMOUNT: Amount must be strictly positive integer paisa (> 0), got {amt}.", None

        if not reason or not str(reason).strip():
            return False, "INVALID_REASON: A descriptive reason is required for administrative adjustments.", None

        # Resolve accounts
        user_account = get_user_balance_account(user_id)
        discretionary_account = "Expense:AdminDiscretionary"

        if norm_dir == "CREDIT":
            # Administrative Credit:
            # Debit: Expense:AdminDiscretionary (increases operational discretionary expense)
            # Credit: Liability:UserBalance (increases user payable balance)
            lines = [
                JournalLine(account_id=discretionary_account, direction="DEBIT", amount_minor=amt, description=f"Admin credit: {reason}"),
                JournalLine(account_id=user_account, direction="CREDIT", amount_minor=amt, description=f"Admin credit to user {user_id}"),
            ]
        else:
            # Administrative Debit:
            # Debit: Liability:UserBalance (decreases user payable balance)
            # Credit: Expense:AdminDiscretionary (recovers discretionary expense / reduces liability)
            lines = [
                JournalLine(account_id=user_account, direction="DEBIT", amount_minor=amt, description=f"Admin debit from user {user_id}"),
                JournalLine(account_id=discretionary_account, direction="CREDIT", amount_minor=amt, description=f"Admin recovery: {reason}"),
            ]

        # Determine entry code and transaction ID
        clean_idem = str(idempotency_key).strip() if idempotency_key else None
        if clean_idem:
            entry_code = f"ADJ-{hashlib.sha256(clean_idem.encode()).hexdigest()[:10].upper()}"
        else:
            entry_code = f"ADJ-{uuid.uuid4().hex[:8].upper()}"

        journal = JournalTransaction(
            entry_type="ADMIN_ADJUSTMENT",
            description=str(reason).strip(),
            lines=lines,
            entry_code=entry_code,
            transaction_id=f"JRN-{entry_code}",
            idempotency_key=clean_idem,
            source_type="admin_adjustment",
            source_reference_id=reference_id or clean_idem or entry_code,
            actor_id=str(actor_id or "SYSTEM"),
            currency="BDT",
            metadata={
                "adjustment_direction": norm_dir,
                "target_user_id": int(str(user_id).strip()) if str(user_id).strip().lstrip("-").isdigit() else str(user_id).strip(),
                "reason": str(reason).strip(),
            },
        )

        return self.post_journal(journal, transaction=transaction)
