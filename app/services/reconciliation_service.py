"""
PlayOrderBot — Read-Only Financial Ledger & Balance Reconciliation Service.

Verifies institutional accounting equilibrium, detects balance drift,
identifies orphaned references, and produces structured audit reports.

CRITICAL SAFETY MANDATE:
    Reconciliation is strictly READ-ONLY.
    It NEVER mutates or overwrites balances or ledger entries.
    It reports discrepancies for forensic administrative review.

Core Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Union

from app.common.chart_of_accounts import is_valid_account, normalize_account_id
from app.database.daos.balance_dao import BalanceDAO
from app.database.daos.ledger_dao import LedgerDAO

logger = logging.getLogger("PlayOrderBot.Services.Reconciliation")


def _get_utc_now_str() -> str:
    """Returns current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class ReconciliationDiscrepancy:
    """Structured report item for an accounting discrepancy."""
    check_name: str
    account_or_reference: str
    expected_value: Any
    actual_value: Any
    difference: Any
    severity: str  # "CRITICAL", "WARNING", "INFO"
    timestamp: str
    recommended_action: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ReconciliationService:
    """
    Read-only accounting integrity verification service.
    Validates double-entry equilibrium, user balance consistency, and orphaned references.
    """

    def __init__(
        self,
        ledger_dao: LedgerDAO,
        balance_dao: BalanceDAO,
        firestore_repo: Optional[Any] = None,
        config: Optional[Any] = None,
    ) -> None:
        self.ledger_dao = ledger_dao
        self.balance_dao = balance_dao
        self.firestore_repo = firestore_repo
        self.config = config

    # -------------------------------------------------------------------------
    # 1. JOURNAL EQUILIBRIUM CHECK (Total Debits == Total Credits)
    # -------------------------------------------------------------------------

    def check_journal_equilibrium(self, limit: int = 1000) -> List[Dict[str, Any]]:
        """
        Verifies that every posted journal transaction satisfies Debits == Credits.
        """
        discrepancies: List[Dict[str, Any]] = []
        entries = self.ledger_dao.list_entries(limit=limit)

        for entry in entries:
            code = str(entry.get("entry_code") or "UNKNOWN")
            lines = entry.get("lines") or entry.get("legs") or []

            if not lines:
                discrepancies.append(ReconciliationDiscrepancy(
                    check_name="journal_equilibrium",
                    account_or_reference=code,
                    expected_value=">= 2 journal lines",
                    actual_value="0 lines",
                    difference="Missing journal legs",
                    severity="CRITICAL",
                    timestamp=_get_utc_now_str(),
                    recommended_action="Inspect transaction logging and enrich with double-entry lines.",
                ).to_dict())
                continue

            debits = sum(int(l.get("amount_minor") or 0) for l in lines if l.get("direction") == "DEBIT")
            credits = sum(int(l.get("amount_minor") or 0) for l in lines if l.get("direction") == "CREDIT")

            if debits != credits:
                diff = abs(debits - credits)
                discrepancies.append(ReconciliationDiscrepancy(
                    check_name="journal_equilibrium",
                    account_or_reference=code,
                    expected_value=f"Debits == Credits ({debits} paisa)",
                    actual_value=f"Debits={debits}, Credits={credits}",
                    difference=f"{diff} paisa mismatch",
                    severity="CRITICAL",
                    timestamp=_get_utc_now_str(),
                    recommended_action="Investigate unbalanced journal entry and post a compensating adjustment.",
                ).to_dict())

        return discrepancies

    # -------------------------------------------------------------------------
    # 2. JOURNAL LINE INTEGRITY CHECK
    # -------------------------------------------------------------------------

    def check_journal_line_integrity(self, limit: int = 1000) -> List[Dict[str, Any]]:
        """
        Verifies line amounts are strictly positive (> 0) and accounts belong to Chart of Accounts.
        """
        discrepancies: List[Dict[str, Any]] = []
        entries = self.ledger_dao.list_entries(limit=limit)

        for entry in entries:
            code = str(entry.get("entry_code") or "UNKNOWN")
            lines = entry.get("lines") or []

            for idx, line in enumerate(lines):
                acc = str(line.get("account_id") or "")
                amt = int(line.get("amount_minor") or 0)

                if amt <= 0 and entry.get("entry_type") != "PAYOUT_COMPLETED":
                    discrepancies.append(ReconciliationDiscrepancy(
                        check_name="line_integrity",
                        account_or_reference=f"{code}:line_{idx+1}",
                        expected_value="amount_minor > 0",
                        actual_value=amt,
                        difference="Non-positive line amount",
                        severity="WARNING",
                        timestamp=_get_utc_now_str(),
                        recommended_action="Verify line amount formulation in posting engine.",
                    ).to_dict())

                if acc and not is_valid_account(acc):
                    discrepancies.append(ReconciliationDiscrepancy(
                        check_name="line_integrity",
                        account_or_reference=f"{code}:{acc}",
                        expected_value="Valid Chart of Accounts entry",
                        actual_value=acc,
                        difference="Unrecognized account identifier",
                        severity="WARNING",
                        timestamp=_get_utc_now_str(),
                        recommended_action="Register account in Chart of Accounts registry or fix mapping.",
                    ).to_dict())

        return discrepancies

    # -------------------------------------------------------------------------
    # 3. USER BALANCE INTEGRITY CHECK (Ledger vs. Balance Snapshot)
    # -------------------------------------------------------------------------

    def check_user_balance_integrity(self, user_id: Union[int, str]) -> List[Dict[str, Any]]:
        """
        Recalculates user balances mathematically from all ledger entries
        and compares against cached balance snapshot in balances collection.
        """
        discrepancies: List[Dict[str, Any]] = []
        canon_user = normalize_account_id(user_id)
        numeric_uid = int(canon_user.split(":", 1)[1]) if canon_user.startswith("telegram:") else None

        # 1. Fetch cached snapshot
        cached_bal = self.balance_dao.get_balance(user_id)
        cached_available = int(cached_bal.get("available_paisa", 0))
        cached_reserved = int(cached_bal.get("reserved_paisa", 0))

        # 2. Recompute mathematically from all ledger transactions
        user_entries = self.ledger_dao.list_entries(
            user_id=numeric_uid,
            account_id=canon_user,
            limit=5000,
        )

        expected_available = 0
        expected_reserved = 0

        for entry in user_entries:
            lines = entry.get("lines") or []
            if lines:
                for line in lines:
                    acc = line.get("account_id", "")
                    amt = int(line.get("amount_minor", 0))
                    direction = line.get("direction", "")

                    if f"Liability:UserBalance:{canon_user}" in acc or (numeric_uid and f"Liability:UserBalance:telegram:{numeric_uid}" in acc):
                        if direction == "CREDIT":
                            expected_available += amt
                        elif direction == "DEBIT":
                            expected_available -= amt

                    elif f"Liability:PendingPayouts:{canon_user}" in acc or (numeric_uid and f"Liability:PendingPayouts:telegram:{numeric_uid}" in acc):
                        if direction == "CREDIT":
                            expected_reserved += amt
                        elif direction == "DEBIT":
                            expected_reserved -= amt
            else:
                # Legacy single-leg calculation fallback
                amt = int(entry.get("amount_minor", 0))
                etype = entry.get("entry_type", "")
                if etype in ("ORDER_CREDIT", "ADMIN_ADJUSTMENT"):
                    expected_available += amt
                elif etype == "PAYOUT_RESERVATION":
                    expected_available -= abs(amt)
                    expected_reserved += abs(amt)
                elif etype == "PAYOUT_RELEASE":
                    expected_reserved -= abs(amt)
                    expected_available += abs(amt)
                elif etype == "PAYOUT_COMPLETED":
                    expected_reserved -= abs(amt)
                elif etype == "REVERSAL":
                    expected_available -= abs(amt)

        expected_available = max(0, expected_available)
        expected_reserved = max(0, expected_reserved)

        if cached_available != expected_available:
            diff = cached_available - expected_available
            discrepancies.append(ReconciliationDiscrepancy(
                check_name="user_available_balance_drift",
                account_or_reference=f"Liability:UserBalance:{canon_user}",
                expected_value=expected_available,
                actual_value=cached_available,
                difference=diff,
                severity="CRITICAL",
                timestamp=_get_utc_now_str(),
                recommended_action=f"Investigate balance drift of {diff} paisa for user {user_id}.",
            ).to_dict())

        if cached_reserved != expected_reserved:
            diff = cached_reserved - expected_reserved
            discrepancies.append(ReconciliationDiscrepancy(
                check_name="user_reserved_balance_drift",
                account_or_reference=f"Liability:PendingPayouts:{canon_user}",
                expected_value=expected_reserved,
                actual_value=cached_reserved,
                difference=diff,
                severity="WARNING",
                timestamp=_get_utc_now_str(),
                recommended_action=f"Investigate reserved drift of {diff} paisa for user {user_id}.",
            ).to_dict())

        return discrepancies

    # -------------------------------------------------------------------------
    # 4. NEGATIVE BALANCE CHECK
    # -------------------------------------------------------------------------

    def check_negative_balances(self) -> List[Dict[str, Any]]:
        """
        Verifies that no user balance document contains negative available or reserved paisa.
        """
        discrepancies: List[Dict[str, Any]] = []
        all_balances = self.balance_dao.list_all_balances(limit=500)

        for bal in all_balances:
            uid = bal.get("user_id") or bal.get("telegram_id") or "UNKNOWN"
            avail = int(bal.get("available_paisa", 0))
            rsv = int(bal.get("reserved_paisa", 0))

            if avail < 0:
                discrepancies.append(ReconciliationDiscrepancy(
                    check_name="negative_balance_prohibited",
                    account_or_reference=f"user:{uid}:available_paisa",
                    expected_value=">= 0",
                    actual_value=avail,
                    difference=avail,
                    severity="CRITICAL",
                    timestamp=_get_utc_now_str(),
                    recommended_action=f"User {uid} available balance is negative ({avail} paisa). Freeze account and audit.",
                ).to_dict())

            if rsv < 0:
                discrepancies.append(ReconciliationDiscrepancy(
                    check_name="negative_reservation_prohibited",
                    account_or_reference=f"user:{uid}:reserved_paisa",
                    expected_value=">= 0",
                    actual_value=rsv,
                    difference=rsv,
                    severity="CRITICAL",
                    timestamp=_get_utc_now_str(),
                    recommended_action=f"User {uid} reserved balance is negative ({rsv} paisa). Freeze payouts and audit.",
                ).to_dict())

        return discrepancies

    # -------------------------------------------------------------------------
    # 5. DUPLICATE IDEMPOTENCY CHECK
    # -------------------------------------------------------------------------

    def check_duplicate_idempotency(self, limit: int = 1000) -> List[Dict[str, Any]]:
        """
        Detects duplicate idempotency keys across distinct transactions.
        """
        discrepancies: List[Dict[str, Any]] = []
        entries = self.ledger_dao.list_entries(limit=limit)
        seen_keys: Dict[str, str] = {}

        for entry in entries:
            idem = entry.get("idempotency_key")
            code = entry.get("entry_code")
            if not idem or not str(idem).strip():
                continue
            s_idem = str(idem).strip()
            if s_idem in seen_keys:
                discrepancies.append(ReconciliationDiscrepancy(
                    check_name="duplicate_idempotency_key",
                    account_or_reference=s_idem,
                    expected_value=f"Single transaction {seen_keys[s_idem]}",
                    actual_value=f"Duplicated in {code}",
                    difference="Duplicate idempotency key detected",
                    severity="CRITICAL",
                    timestamp=_get_utc_now_str(),
                    recommended_action=f"Investigate duplicate transaction execution between {seen_keys[s_idem]} and {code}.",
                ).to_dict())
            else:
                seen_keys[s_idem] = str(code)

        return discrepancies

    # -------------------------------------------------------------------------
    # 6. FULL RECONCILIATION SUITE
    # -------------------------------------------------------------------------

    def run_full_reconciliation(
        self,
        user_ids: Optional[List[Union[int, str]]] = None,
        limit: int = 1000,
    ) -> Dict[str, Any]:
        """
        Runs the complete suite of read-only reconciliation checks and generates a structured report.
        """
        all_discrepancies: List[Dict[str, Any]] = []

        # 1. Equilibrium Check
        all_discrepancies.extend(self.check_journal_equilibrium(limit=limit))

        # 2. Line Integrity Check
        all_discrepancies.extend(self.check_journal_line_integrity(limit=limit))

        # 3. Duplicate Idempotency Check
        all_discrepancies.extend(self.check_duplicate_idempotency(limit=limit))

        # 4. Negative Balance Check
        all_discrepancies.extend(self.check_negative_balances())

        # 5. User Balance Drift Checks
        target_users: Set[Union[int, str]] = set(user_ids or [])
        if not target_users:
            # Inspect active users in balances
            balances = self.balance_dao.list_all_balances(limit=100)
            target_users = {b.get("user_id") for b in balances if b.get("user_id")}

        for uid in target_users:
            if uid:
                all_discrepancies.extend(self.check_user_balance_integrity(uid))

        status = "HEALTHY" if len(all_discrepancies) == 0 else "DISCREPANCIES_DETECTED"

        return {
            "status": status,
            "timestamp": _get_utc_now_str(),
            "total_checks": 5,
            "total_discrepancies": len(all_discrepancies),
            "discrepancies": all_discrepancies,
            "summary": {
                "critical_count": sum(1 for d in all_discrepancies if d.get("severity") == "CRITICAL"),
                "warning_count": sum(1 for d in all_discrepancies if d.get("severity") == "WARNING"),
                "users_inspected": len(target_users),
                "is_solvency_intact": not any(d.get("check_name") == "journal_equilibrium" for d in all_discrepancies),
            },
        }
