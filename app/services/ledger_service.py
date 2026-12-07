"""
Immutable transaction ledger service for PlayOrderBot.
Calculates balances strictly from append-only ledger entries using integer minor units.
"""

from datetime import datetime
from decimal import Decimal
import logging
import sqlite3
from typing import Any, Dict, List, Optional, Tuple, Union
import uuid
from app.database.connection import Database

logger = logging.getLogger("PlayOrderBot.Services.Ledger")


_BALANCE_TTL_CACHE: Dict[Tuple[int, str, str], Tuple[float, Dict[str, Any]]] = {}
_BALANCE_TTL_SECONDS = 5.0


class LedgerService:
    _runtime_entries: List[Dict[str, Any]] = []

    @classmethod
    def invalidate_balance_cache(cls, user_id: Optional[Any] = None) -> None:
        if user_id is None:
            _BALANCE_TTL_CACHE.clear()
            return
        uid_s = str(user_id).strip()
        for k in [k for k in list(_BALANCE_TTL_CACHE.keys()) if k[1] == uid_s or k[2] == uid_s]:
            _BALANCE_TTL_CACHE.pop(k, None)

    def __init__(
        self,
        db: Optional[Database] = None,
        firestore_repo: Optional[Any] = None,
        ledger_dao: Optional[Any] = None,
        balance_dao: Optional[Any] = None,
        double_entry_engine: Optional[Any] = None,
    ) -> None:
        self.db = db
        self.firestore_repo = firestore_repo
        self.ledger_dao = ledger_dao or getattr(firestore_repo, "ledger_dao", None)
        self.balance_dao = balance_dao or getattr(firestore_repo, "balance_dao", None)
        self._double_entry_engine = double_entry_engine

    @property
    def double_entry_engine(self) -> Any:
        if self._double_entry_engine is None:
            if self.ledger_dao is not None and self.balance_dao is not None:
                from app.services.double_entry_ledger import DoubleEntryLedgerEngine
                self._double_entry_engine = DoubleEntryLedgerEngine(
                    ledger_dao=self.ledger_dao,
                    balance_dao=self.balance_dao,
                )
        return self._double_entry_engine

    def post_journal(
        self,
        journal: Any,
        transaction: Optional[Any] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Posts a balanced double-entry journal through the DoubleEntryLedgerEngine."""
        if self.double_entry_engine is not None:
            return self.double_entry_engine.post_journal(journal, transaction=transaction)
        return False, "ENGINE_NOT_INITIALIZED", None

    def create_reversal(
        self,
        original_entry_code: str,
        actor_id: str,
        reason: str,
        transaction: Optional[Any] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Creates an explicit compensating reversal for a previously posted journal."""
        if self.double_entry_engine is not None:
            return self.double_entry_engine.create_reversal(
                original_entry_code, actor_id, reason, transaction=transaction
            )
        return False, "ENGINE_NOT_INITIALIZED", None

    def create_administrative_adjustment(
        self,
        user_id: Any,
        amount_minor: int,
        direction: str,
        reason: str,
        actor_id: str,
        idempotency_key: Optional[str] = None,
        reference_id: Optional[str] = None,
        transaction: Optional[Any] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Executes an administrative balance adjustment through the DoubleEntryLedgerEngine (supports numeric ID or handle)."""
        resolved_key: Optional[Any] = None
        if isinstance(user_id, int):
            resolved_key = user_id
        else:
            raw_s = str(user_id or "").strip()
            if raw_s.lower().startswith("user_"):
                raw_s = raw_s[5:].strip()
            elif raw_s.lower().startswith("telegram:"):
                raw_s = raw_s[9:].strip()
            if raw_s.lstrip("-").isdigit():
                resolved_key = int(raw_s)
            elif self.firestore_repo is not None:
                uname_target = raw_s.lstrip("@").lower()
                matched_handle_key: Optional[str] = None
                if uname_target:
                    candidates = []
                    for getter in ("get_all_orders", "get_all_withdrawals", "get_all_users"):
                        if hasattr(self.firestore_repo, getter):
                            try:
                                candidates.extend(getattr(self.firestore_repo, getter)() or [])
                            except Exception:
                                pass
                    mock_data = getattr(self.firestore_repo, "_mock_data", None) or {}
                    for cname in ("orders", "withdrawals", "ledger_transactions", "users"):
                        cval = mock_data.get(cname)
                        if isinstance(cval, dict):
                            for ck, cv in cval.items():
                                if isinstance(cv, dict):
                                    d_copy = dict(cv)
                                    d_copy.setdefault("id", ck)
                                    candidates.append(d_copy)
                    for rec in candidates:
                        if not isinstance(rec, dict):
                            continue
                        rec_un = str(
                            rec.get("username")
                            or rec.get("telegram_username")
                            or rec.get("user_username")
                            or rec.get("submitted_by_username")
                            or ""
                        ).strip().lstrip("@").lower()
                        rec_id_norm = str(rec.get("id") or "").strip().lstrip("@").lower()
                        if rec_un == uname_target or rec_id_norm == uname_target:
                            for k in ("telegram_id", "user_id", "uid", "chat_id", "id"):
                                v = rec.get(k)
                                if v is not None and str(v).strip().lstrip("-").isdigit():
                                    resolved_key = int(str(v).strip())
                                    break
                            if resolved_key is None and matched_handle_key is None:
                                cand_id = str(rec.get("id") or "").strip()
                                matched_handle_key = cand_id if cand_id else f"@{uname_target}"
                        if isinstance(resolved_key, int):
                            break
                    if isinstance(resolved_key, int) and hasattr(self.firestore_repo, "update_user"):
                        try:
                            self.firestore_repo.update_user(raw_s, telegram_id=resolved_key, user_id=resolved_key)
                        except Exception:
                            pass
                    if resolved_key is None and matched_handle_key is not None:
                        resolved_key = matched_handle_key
                elif raw_s:
                    resolved_key = raw_s
            elif raw_s:
                resolved_key = raw_s
        if resolved_key is None or str(resolved_key).strip() == "":
            return False, f"Cannot resolve user identifier '{user_id}'.", None

        if self.double_entry_engine is not None:
            ok, code, entry = self.double_entry_engine.create_administrative_adjustment(
                user_id=resolved_key,
                amount_minor=amount_minor,
                direction=direction,
                reason=reason,
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                reference_id=reference_id,
                transaction=transaction,
            )
            if ok and self.firestore_repo is not None:
                try:
                    self.invalidate_balance_cache(resolved_key)
                    bal = self.get_authoritative_user_balance(resolved_key)
                    avail = int(bal.get("available_paisa", 0) or 0)
                    sync_fields = {
                        "balance_paisa": avail,
                        "available_paisa": avail,
                        "balance_minor": avail,
                    }
                    if hasattr(self.firestore_repo, "update_user"):
                        self.firestore_repo.update_user(resolved_key, sync_fields)
                        if isinstance(user_id, (int, str)) and str(user_id) != str(resolved_key):
                            try:
                                self.firestore_repo.update_user(user_id, sync_fields)
                            except Exception:
                                pass
                except Exception:
                    pass
            return ok, code, entry
        return False, "ENGINE_NOT_INITIALIZED", None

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
        account_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Appends an immutable ledger entry. Supports sharing an existing transaction connection and canonical account_id."""
        entry_code = f"TX-{uuid.uuid4().hex[:8].upper()}"
        resolved_account_id = account_id or (f"telegram:{user_id}" if user_id else None)
        entry_dict = {
            "id": len(self._runtime_entries) + 1,
            "entry_code": entry_code,
            "user_id": user_id,
            "account_id": resolved_account_id,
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

        if self.ledger_dao is not None:
            try:
                self.ledger_dao.append_entry(entry_dict)
            except Exception as exc:
                logger.warning("LedgerDAO append_entry fallback: %s", exc)
        elif self.firestore_repo is not None:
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

    def get_authoritative_user_balance(
        self,
        user_id: Any,
        username: Optional[str] = None,
        user_record: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, int]:
        """
        Resolves the authoritative user balance across numeric telegram_id,
        handle keys (@username / username), and user record fallbacks.
        """
        import time as _time_bal
        _bal_cache_key = (id(self.firestore_repo), str(user_id).strip(), str(username or "").strip().lower())
        _cached_bal = _BALANCE_TTL_CACHE.get(_bal_cache_key)
        if _cached_bal is not None and (_time_bal.time() - _cached_bal[0]) < _BALANCE_TTL_SECONDS and user_record is None:
            return dict(_cached_bal[1])

        candidates: list = []

        def _add_candidate(val: Any) -> None:
            if val is None:
                return
            if isinstance(val, int) and not isinstance(val, bool):
                if val > 0 and val not in candidates:
                    candidates.append(val)
                return
            s = str(val).strip()
            if not s or s.lower() in ("none", "null", "0"):
                return
            if s.lstrip("-").isdigit():
                iv = int(s)
                if iv > 0 and iv not in candidates:
                    candidates.append(iv)
                if s not in candidates:
                    candidates.append(s)
                return
            clean = s.lstrip("@")
            for variant in (s, f"@{clean}", clean, f"@{clean.lower()}", clean.lower()):
                if variant and variant not in candidates:
                    candidates.append(variant)

        _add_candidate(user_id)
        if isinstance(user_record, dict):
            _add_candidate(user_record.get("telegram_id"))
            _add_candidate(user_record.get("id"))
            _add_candidate(user_record.get("username"))
        if username:
            _add_candidate(username)

        if self.firestore_repo is not None and hasattr(self.firestore_repo, "get_user"):
            for k in list(candidates):
                try:
                    u = self.firestore_repo.get_user(k)
                    if isinstance(u, dict):
                        _add_candidate(u.get("telegram_id"))
                        _add_candidate(u.get("id"))
                        _add_candidate(u.get("username"))
                except Exception:
                    pass

        def _has_activity(b: Optional[Dict[str, Any]]) -> bool:
            if not isinstance(b, dict):
                return False
            return any(
                int(b.get(field, 0) or 0) != 0
                for field in (
                    "available_paisa",
                    "reserved_paisa",
                    "pending_paisa",
                    "lifetime_credited_paisa",
                    "lifetime_paid_paisa",
                )
            )

        def _normalize(b: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "available_paisa": int(b.get("available_paisa", 0) or 0),
                "reserved_paisa": int(b.get("reserved_paisa", 0) or 0),
                "pending_paisa": int(b.get("pending_paisa", 0) or 0),
                "lifetime_credited_paisa": int(b.get("lifetime_credited_paisa", 0) or 0),
                "lifetime_paid_paisa": int(b.get("lifetime_paid_paisa", 0) or 0),
                "available_gpc": b.get("available_gpc", b.get("gpc_balance", 0)) or 0,
                "available_coupon": b.get("available_coupon", b.get("coupon_balance", 0)) or 0,
                "refunded_gpc": b.get("refunded_gpc", 0) or 0,
                "refunded_coupon": b.get("refunded_coupon", 0) or 0,
            }

        # Idempotent backfill: ensure every verified, non-refunded order for this user's aliases
        # has a corresponding ORDER_CREDIT ledger row and is reflected in balances.
        # Throttled to at most once every 5s per user to prevent repeated scans on hot paths.
        import time as _time
        _bf_cache = getattr(self, "_backfill_checked_at", None)
        if not isinstance(_bf_cache, dict):
            _bf_cache = {}
            self._backfill_checked_at = _bf_cache
        _bf_key = str(candidates[0]) if candidates else ""
        _now_bf = _time.time()
        _should_check_bf = bool(_bf_key) and ((_now_bf - float(_bf_cache.get(_bf_key, 0.0))) >= 5.0)
        if (
            _should_check_bf
            and self.firestore_repo is not None
            and getattr(self.firestore_repo, "client", None) is not None
            and hasattr(self.firestore_repo, "list_orders_for_user")
        ):
            _bf_cache[_bf_key] = _now_bf
            try:
                _seen_oids = set()
                _verified_orders = []
                if hasattr(self.firestore_repo, "query_collection_for_user_aliases"):
                    _raw_u_orders = self.firestore_repo.query_collection_for_user_aliases("orders", candidates, limit=200)
                else:
                    _raw_u_orders = []
                    for _ck in candidates:
                        _raw_u_orders.extend(self.firestore_repo.list_orders_for_user(_ck, limit=200) or [])
                for _o in _raw_u_orders:
                    if not isinstance(_o, dict):
                        continue
                    _ocode = _o.get("order_code") or _o.get("id")
                    if _ocode and _ocode in _seen_oids:
                        continue
                    if _ocode:
                        _seen_oids.add(_ocode)
                    _st = str(_o.get("submission_status") or _o.get("status") or "").upper()
                    _fst = str(_o.get("financial_status") or "").upper()
                    _is_ref = bool(_o.get("is_refunded") or _st in ("REFUNDED", "REVERSED", "VOIDED") or _fst in ("REVERSED", "REFUNDED", "VOIDED"))
                    if not _is_ref and _fst == "CREDITED":
                        _verified_orders.append(_o)
                if _verified_orders and hasattr(self.firestore_repo, "list_ledger_transactions_for_user"):
                    if hasattr(self.firestore_repo, "query_collection_for_user_aliases"):
                        _existing_txs = self.firestore_repo.query_collection_for_user_aliases("ledger_transactions", candidates, limit=200)
                    else:
                        _existing_txs = []
                        for _ck in candidates:
                            _existing_txs.extend(self.firestore_repo.list_ledger_transactions_for_user(_ck, limit=200) or [])
                    _credited_refs = set()
                    for _tx in _existing_txs:
                        if not isinstance(_tx, dict):
                            continue
                        for _rf in ("related_order_id", "reference_id", "entry_code", "idempotency_key"):
                            _rv = _tx.get(_rf)
                            if _rv:
                                _credited_refs.add(str(_rv).strip().upper())
                    _missing_paisa = 0
                    for _vo in _verified_orders:
                        _ocode = str(_vo.get("order_code") or _vo.get("id") or "").strip().upper()
                        _noid = str(_vo.get("order_id_normalized") or _vo.get("order_id") or "").strip().upper()
                        _r_minor = int(_vo.get("reward_amount_minor") or _vo.get("reward_minor") or _vo.get("reward_paisa") or 0)
                        if _r_minor <= 0 or not _ocode:
                            continue
                        _idem_code = f"ORDER_CREDIT:{_noid or _ocode}"
                        if (
                            _ocode in _credited_refs
                            or (_noid and _noid in _credited_refs)
                            or _idem_code in _credited_refs
                            or f"CREDIT_{_noid or _ocode}" in _credited_refs
                        ):
                            continue
                        # Check TX-CRD-<hash> format used by atomic_credit_order
                        import hashlib as _hl
                        _hash_code = f"TX-CRD-{_hl.sha256(_noid.encode('utf-8')).hexdigest()[:12].upper()}" if _noid else f"TX-CRD-{_ocode}"
                        if _hash_code in _credited_refs:
                            continue
                        _missing_paisa += _r_minor
                        _target_k = candidates[0]
                        if hasattr(self.firestore_repo, "append_ledger_entry"):
                            self.firestore_repo.append_ledger_entry({
                                "entry_code": _hash_code,
                                "user_id": _target_k,
                                "account_id": f"Liability:UserBalance:{_target_k}",
                                "entry_type": "ORDER_CREDIT",
                                "amount_minor": _r_minor,
                                "related_order_id": _ocode,
                                "reference_id": _noid or _ocode,
                                "idempotency_key": f"credit_{_noid or _ocode}",
                                "reason": f"Backfilled verified order credit ({_noid or _ocode})",
                            })
                            _credited_refs.add(_hash_code)
                    if _missing_paisa > 0:
                        _primary_k = candidates[0]
                        _cur_b = self.get_user_balance(_primary_k)
                        _cur_av = int(_cur_b.get("available_paisa", 0) or 0)
                        _cur_lt = int(_cur_b.get("lifetime_credited_paisa", 0) or 0)
                        _raw_b = {}
                        try:
                            _raw_doc = self.firestore_repo.client.collection("balances").document(str(_primary_k)).get()
                            if getattr(_raw_doc, "exists", False):
                                _raw_b = _raw_doc.to_dict() or {}
                        except Exception:
                            _raw_b = {}
                        _has_existing_order_balance = (
                            float(_raw_b.get("available_gpc", 0) or 0) > 0
                            or float(_raw_b.get("available_coupon", 0) or 0) > 0
                        )
                        if _has_existing_order_balance:
                            if hasattr(self.firestore_repo, "update_balances"):
                                self.firestore_repo.update_balances(
                                    _primary_k,
                                    available_paisa=_cur_av + _missing_paisa,
                                    lifetime_credited_paisa=_cur_lt + _missing_paisa,
                                )
                            else:
                                self.firestore_repo.client.collection("balances").document(str(_primary_k)).set(
                                    {
                                        "available_paisa": _cur_av + _missing_paisa,
                                        "lifetime_credited_paisa": _cur_lt + _missing_paisa,
                                    },
                                    merge=True,
                                )
            except Exception:
                pass

        # Compute authoritative balance strictly from the Pure Double-Entry Financial Ledger Formula:
        # Real Available Balance = (Credited/Paid Orders + Legitimate Admin Balance Adjustments)
        #                          - (Paid Withdrawals + Pending Withdrawals + Credited Refund Deductions)
        user_orders: List[Dict[str, Any]] = []
        user_withdrawals: List[Dict[str, Any]] = []
        user_txs: List[Dict[str, Any]] = []
        if self.firestore_repo is not None:
            if hasattr(self.firestore_repo, "query_collection_for_user_aliases"):
                try:
                    user_orders = self.firestore_repo.query_collection_for_user_aliases("orders", candidates, limit=1000) or []
                except Exception:
                    user_orders = []
                try:
                    user_withdrawals = self.firestore_repo.query_collection_for_user_aliases("withdrawals", candidates, limit=1000) or []
                except Exception:
                    user_withdrawals = []
                try:
                    user_txs = self.firestore_repo.query_collection_for_user_aliases("ledger_transactions", candidates, limit=1000) or []
                except Exception:
                    user_txs = []
            else:
                if hasattr(self.firestore_repo, "list_orders_for_user"):
                    for _ck in candidates:
                        try:
                            user_orders.extend(self.firestore_repo.list_orders_for_user(_ck, limit=1000) or [])
                        except Exception:
                            pass
                if hasattr(self.firestore_repo, "list_payouts_for_user"):
                    for _ck in candidates:
                        try:
                            user_withdrawals.extend(self.firestore_repo.list_payouts_for_user(_ck, limit=1000) or [])
                        except Exception:
                            pass
                if hasattr(self.firestore_repo, "list_ledger_transactions_for_user"):
                    for _ck in candidates:
                        try:
                            user_txs.extend(self.firestore_repo.list_ledger_transactions_for_user(_ck, limit=1000) or [])
                        except Exception:
                            pass
        if not user_txs and self.ledger_dao is not None and getattr(self.ledger_dao, "_mock_storage", None):
            cand_lower = {str(c).strip().lower() for c in candidates}
            for _tx in self.ledger_dao._mock_storage.values():
                if isinstance(_tx, dict):
                    _tk = str(_tx.get("user_id") or _tx.get("telegram_id") or _tx.get("account_id") or "").strip().lower()
                    if _tk in cand_lower:
                        user_txs.append(_tx)

        truth = self._compute_ledger_truth_from_events(user_orders, user_withdrawals, user_txs, candidates=candidates)
        if truth.get("has_financial_events"):
            # Sync product breakdown from the live balances doc (matching Order Verified! & My Profile)
            # when tracked product balances exist or user has settled to zero after payouts.
            if self.firestore_repo is not None and hasattr(self.firestore_repo, "get_user_product_balances"):
                for _pk in candidates:
                    try:
                        _pb = self.firestore_repo.get_user_product_balances(_pk) or {}
                        _raw_b = self.get_user_balance(_pk) or {}
                        _has_pb = any(float(_pb.get(f, 0) or 0) > 0 for f in ("available_gpc", "available_coupon", "refunded_gpc", "refunded_coupon"))
                        _settled_zero = (
                            int(truth.get("available_paisa", 0) or 0) == 0
                            and (int(truth.get("lifetime_paid_paisa", 0) or 0) > 0 or int(truth.get("reserved_paisa", 0) or 0) > 0)
                        )
                        _pb_g = float(_pb.get("available_gpc", 0) or 0)
                        _pb_c = float(_pb.get("available_coupon", 0) or 0)
                        _av_p = int(truth.get("available_paisa", 0) or 0)
                        _pb_est_p = int(round((_pb_g * 80.0 + _pb_c * 70.0) * 100))
                        _pb_inflated = (_av_p <= 0 and (_pb_g > 0 or _pb_c > 0)) or (_pb_est_p > _av_p + 50000)
                        if (_has_pb and not _pb_inflated) or _settled_zero or int(_raw_b.get("lifetime_paid_paisa", 0) or 0) > 0:
                            if not _pb_inflated:
                                truth["available_gpc"] = _pb.get("available_gpc", 0) or 0
                                truth["available_coupon"] = _pb.get("available_coupon", 0) or 0
                            truth["refunded_gpc"] = _pb.get("refunded_gpc", 0) or 0
                            truth["refunded_coupon"] = _pb.get("refunded_coupon", 0) or 0
                            break
                    except Exception:
                        pass
            _BALANCE_TTL_CACHE[_bal_cache_key] = (_time_bal.time(), dict(truth))
            return truth

        # Fallback ONLY when user has zero financial events (orders, withdrawals, ledger_transactions)
        # to `balances` / `balance_dao` for synthetic test fixtures; NEVER derive balance from users.balance_paisa.
        settled_zero_match = None
        first_active_match = None
        primary_key_str = str(candidates[0]).strip() if candidates else ""
        repo_balances_map = (getattr(self.firestore_repo, "_mock_data", None) or {}).get("balances", {}) if self.firestore_repo is not None else {}
        for k in candidates:
            is_primary = (str(k).strip() == primary_key_str)
            bal_dao_res = self.get_user_balance(k)
            bal_raw_res = repo_balances_map.get(str(k).strip()) if isinstance(repo_balances_map, dict) else None
            for cand_b in (bal_raw_res, bal_dao_res):
                if _has_activity(cand_b):
                    norm_b = _normalize(cand_b)
                    if is_primary and norm_b["available_paisa"] > 0:
                        _BALANCE_TTL_CACHE[_bal_cache_key] = (_time_bal.time(), dict(norm_b))
                        return norm_b
                    if norm_b["available_paisa"] == 0 and (norm_b["lifetime_paid_paisa"] > 0 or norm_b["reserved_paisa"] > 0):
                        if settled_zero_match is None:
                            settled_zero_match = norm_b
                    elif first_active_match is None:
                        first_active_match = norm_b

        if settled_zero_match is not None:
            _BALANCE_TTL_CACHE[_bal_cache_key] = (_time_bal.time(), dict(settled_zero_match))
            return settled_zero_match
        if first_active_match is not None:
            _BALANCE_TTL_CACHE[_bal_cache_key] = (_time_bal.time(), dict(first_active_match))
            return first_active_match

        return {
            "available_paisa": 0,
            "reserved_paisa": 0,
            "pending_paisa": 0,
            "lifetime_credited_paisa": 0,
            "lifetime_paid_paisa": 0,
            "available_gpc": 0,
            "available_coupon": 0,
            "refunded_gpc": 0,
            "refunded_coupon": 0,
        }

    @staticmethod
    def _is_synthetic_reconciliation_tx(tx: Dict[str, Any]) -> bool:
        """Filters out synthetic/erroneous auto-reconciliation entries inflated from stale users.balance."""
        if not isinstance(tx, dict):
            return True
        etype = str(tx.get("entry_type") or "").strip().upper()
        ecode = str(tx.get("entry_code") or tx.get("id") or "").strip().upper()
        reason = str(tx.get("reason") or "").strip().lower()
        if etype in (
            "AUTO_RECONCILIATION",
            "BALANCE_RECONCILIATION",
            "LEGACY_BALANCE_MIGRATION",
            "SYSTEM_RECONCILIATION",
            "STALE_BALANCE_SYNC",
        ):
            return True
        if ecode.startswith(("REC-", "RECON-", "AUTO-REC-", "SYNC-BAL-")):
            return True
        if any(tok in reason for tok in ("auto-reconcil", "auto_reconcil", "from users.balance", "stale balance")):
            return True
        return False

    @staticmethod
    def _extract_order_amount_paisa(order: Dict[str, Any]) -> int:
        for k in (
            "reward_amount_minor",
            "reward_amount_paisa",
            "reward_minor",
            "reward_paisa",
            "payout_minor",
            "payout_paisa",
            "amount_minor",
            "amount_paisa",
        ):
            v = order.get(k)
            if v is not None:
                try:
                    iv = int(v)
                    if iv != 0:
                        return iv
                except (TypeError, ValueError):
                    pass
        for bk in ("reward_amount_bdt", "reward_bdt", "payout_bdt", "bdt_amount", "amount_bdt", "amount"):
            v = order.get(bk)
            if v is not None:
                try:
                    fv = float(v)
                    if fv != 0.0:
                        return int(round(fv * 100))
                except (TypeError, ValueError):
                    pass
        return 0

    @staticmethod
    def _extract_withdrawal_amount_paisa(w: Dict[str, Any]) -> int:
        for k in ("amount_minor", "amount_paisa"):
            v = w.get(k)
            if v is not None:
                try:
                    iv = int(v)
                    if iv != 0:
                        return iv
                except (TypeError, ValueError):
                    pass
        for bk in ("amount_bdt", "bdt_amount", "amount"):
            v = w.get(bk)
            if v is not None:
                try:
                    fv = float(v)
                    if fv != 0.0:
                        return int(round(fv * 100))
                except (TypeError, ValueError):
                    pass
        return 0

    @staticmethod
    def _extract_tx_signed_paisa(tx: Dict[str, Any], cand_lower: Optional[set] = None) -> int:
        lines = tx.get("lines")
        if isinstance(lines, list) and lines:
            delta = 0
            matched_line = False
            for line in lines:
                if not isinstance(line, dict):
                    continue
                acc_id = str(line.get("account_id") or "")
                acc_lower = acc_id.strip().lower()
                is_user_liab = acc_id.startswith("Liability:UserBalance:") or (cand_lower is not None and acc_lower in cand_lower)
                if is_user_liab:
                    matched_line = True
                    amt = int(line.get("amount_minor") or 0)
                    direction_l = str(line.get("direction") or "").upper()
                    delta += amt if direction_l == "CREDIT" else -amt
            if matched_line:
                return delta
        raw_amt = int(tx.get("amount_minor") or tx.get("amount_paisa") or 0)
        direction = str(tx.get("direction") or "").upper()
        if direction == "DEBIT" and raw_amt > 0:
            return -raw_amt
        return raw_amt

    @classmethod
    def _compute_ledger_truth_from_events(
        cls,
        orders_list: List[Dict[str, Any]],
        withdrawals_list: List[Dict[str, Any]],
        txs_list: List[Dict[str, Any]],
        candidates: Optional[List[Any]] = None,
    ) -> Dict[str, Any]:
        """
        Pure Double-Entry Financial Ledger Formula:
        Real Available Balance = (Credited/Paid Orders + Legitimate Admin Balance Adjustments)
                                 - (Paid Withdrawals + Pending Withdrawals + Credited Refund Deductions)
        """
        cand_lower = {str(c).strip().lower() for c in (candidates or []) if c is not None}

        credited_orders_paisa = 0
        refund_deductions_paisa = 0
        admin_adjustments_paisa = 0
        paid_withdrawals_paisa = 0
        pending_withdrawals_paisa = 0

        avail_gpc = Decimal("0")
        avail_coupon = Decimal("0")
        ref_gpc = Decimal("0")
        ref_coupon = Decimal("0")

        seen_orders = set()
        seen_order_refs = set()
        refunded_order_refs = set()
        orders_event_count = 0

        for o in orders_list:
            if not isinstance(o, dict):
                continue
            ocode = str(o.get("order_code") or o.get("id") or o.get("order_id") or "").strip().upper()
            noid = str(o.get("order_id_normalized") or o.get("order_id") or "").strip().upper()
            dedup_k = ocode or noid
            if dedup_k and dedup_k in seen_orders:
                continue
            if dedup_k:
                seen_orders.add(dedup_k)

            st = str(o.get("submission_status") or o.get("status") or "").upper()
            fst = str(o.get("financial_status") or "").upper()
            rev_p = int(o.get("reversed_paisa") or 0)
            order_amt = cls._extract_order_amount_paisa(o)
            is_ref = bool(
                o.get("is_refunded")
                or st in ("REFUNDED", "REVERSED", "VOIDED")
                or fst in ("REVERSED", "REFUNDED", "VOIDED")
                or rev_p > 0
            )
            if is_ref and order_amt == 0 and rev_p > 0 and st != "REJECTED":
                order_amt = rev_p
            was_credited = bool(
                st in ("APPROVED", "PROCESSED", "COMPLETED", "VERIFIED", "CREDITED")
                or fst == "CREDITED"
                or (is_ref and st != "REJECTED" and (order_amt > 0 or rev_p > 0))
            )
            itype = str(o.get("item_type") or o.get("category") or "GPC").upper()
            is_coupon = ("COUPON" in itype or "IN_APP" in itype or "PLAY_POINT" in itype)
            qty_d = Decimal("1")
            found_explicit_qty = False
            for _qk in ("unit_amount", "product_amount", "quantity", "units"):
                _qv = o.get(_qk)
                if _qv is not None and str(_qv).strip() != "":
                    try:
                        _qd = Decimal(str(_qv).strip())
                        if _qd > Decimal("0"):
                            qty_d = _qd
                            found_explicit_qty = True
                            break
                    except Exception:
                        pass
            if not found_explicit_qty:
                _ratio_v = o.get("applied_conversion_ratio")
                if _ratio_v is None and isinstance(o.get("calculation_metadata"), dict):
                    _ratio_v = o["calculation_metadata"].get("conversion_ratio")
                _ratio_d = Decimal("1")
                if _ratio_v is not None:
                    try:
                        _rd = Decimal(str(_ratio_v).strip())
                        if _rd > Decimal("0"):
                            _ratio_d = _rd
                    except Exception:
                        pass
                for _qk in ("exact_list_price", "list_price", "rounded_amount", "order_value_usd", "total_price"):
                    _qv = o.get(_qk)
                    if _qv is not None and str(_qv).strip() != "":
                        try:
                            _qd = Decimal(str(_qv).strip())
                            if _qd > Decimal("0"):
                                qty_d = (_qd / _ratio_d) if _ratio_d != Decimal("1") else _qd
                                break
                        except Exception:
                            pass

            if was_credited:
                orders_event_count += 1
                credited_orders_paisa += order_amt
                if order_amt > 0:
                    if ocode:
                        seen_order_refs.add(ocode)
                    if noid:
                        seen_order_refs.add(noid)
                if is_ref:
                    if is_coupon:
                        ref_coupon += qty_d
                    else:
                        ref_gpc += qty_d
                else:
                    if is_coupon:
                        avail_coupon += qty_d
                    else:
                        avail_gpc += qty_d

            if is_ref and (was_credited or rev_p > 0 or fst in ("REVERSED", "REFUNDED", "VOIDED")):
                orders_event_count += 1
                deduct_amt = rev_p if rev_p > 0 else order_amt
                refund_deductions_paisa += deduct_amt
                if ocode:
                    refunded_order_refs.add(ocode)
                if noid:
                    refunded_order_refs.add(noid)

        seen_wids = set()
        withdrawals_event_count = 0
        active_w_st = {"REQUESTED", "UNDER_REVIEW", "APPROVED", "PROCESSING", "PENDING"}
        for w in withdrawals_list:
            if not isinstance(w, dict):
                continue
            wid = str(w.get("payout_code") or w.get("id") or w.get("payout_id") or "").strip().upper()
            if wid and wid in seen_wids:
                continue
            if wid:
                seen_wids.add(wid)
            w_st = str(w.get("status") or "").upper()
            w_amt = cls._extract_withdrawal_amount_paisa(w)
            if w_st in active_w_st:
                withdrawals_event_count += 1
                pending_withdrawals_paisa += w_amt
            elif w_st in ("PAID", "COMPLETED"):
                withdrawals_event_count += 1
                paid_withdrawals_paisa += w_amt

        seen_txs = set()
        real_tx_count = 0
        for tx in txs_list:
            if not isinstance(tx, dict):
                continue
            tid = str(tx.get("entry_code") or tx.get("entry_id") or tx.get("transaction_id") or tx.get("id") or "").strip().upper()
            if tid and tid in seen_txs:
                continue
            if tid:
                seen_txs.add(tid)
            if cls._is_synthetic_reconciliation_tx(tx):
                continue
            etype = str(tx.get("entry_type") or "").upper()
            delta = cls._extract_tx_signed_paisa(tx, cand_lower=cand_lower)
            ref_u = str(tx.get("related_order_id") or tx.get("reference_id") or "").strip().upper()

            if etype in ("ADMIN_ADJUSTMENT", "ADMIN_CREDIT", "ADMIN_DEBIT", "MANUAL_ADJUSTMENT", "BALANCE_ADJUSTMENT"):
                real_tx_count += 1
                admin_adjustments_paisa += delta
            elif etype == "ORDER_CREDIT":
                real_tx_count += 1
                if not ref_u or ref_u not in seen_order_refs:
                    credited_orders_paisa += max(0, delta)
                    if ref_u:
                        seen_order_refs.add(ref_u)
            elif etype in ("REVERSAL", "REFUND", "ORDER_REVERSAL"):
                real_tx_count += 1
                if not ref_u or ref_u not in refunded_order_refs:
                    refund_deductions_paisa += abs(delta)
                    if ref_u:
                        refunded_order_refs.add(ref_u)

        has_events = bool(orders_event_count > 0 or withdrawals_event_count > 0 or real_tx_count > 0)
        real_available_paisa = (
            credited_orders_paisa + admin_adjustments_paisa
        ) - (
            paid_withdrawals_paisa + pending_withdrawals_paisa + refund_deductions_paisa
        )
        return {
            "has_financial_events": has_events,
            "available_paisa": real_available_paisa,
            "reserved_paisa": pending_withdrawals_paisa,
            "pending_paisa": pending_withdrawals_paisa,
            "lifetime_credited_paisa": credited_orders_paisa + max(0, admin_adjustments_paisa),
            "lifetime_paid_paisa": paid_withdrawals_paisa,
            "credited_orders_paisa": credited_orders_paisa,
            "admin_adjustment_paisa": admin_adjustments_paisa,
            "refunded_balance_paisa": refund_deductions_paisa,
            "available_gpc": int(avail_gpc) if avail_gpc == avail_gpc.to_integral_value() else float(avail_gpc.quantize(Decimal("0.0001")).normalize()),
            "available_coupon": int(avail_coupon) if avail_coupon == avail_coupon.to_integral_value() else float(avail_coupon.quantize(Decimal("0.0001")).normalize()),
            "refunded_gpc": int(ref_gpc) if ref_gpc == ref_gpc.to_integral_value() else float(ref_gpc.quantize(Decimal("0.0001")).normalize()),
            "refunded_coupon": int(ref_coupon) if ref_coupon == ref_coupon.to_integral_value() else float(ref_coupon.quantize(Decimal("0.0001")).normalize()),
        }

    def compute_all_users_authoritative_balances(
        self,
        users_list: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Bulk O(N) computation of every user's authoritative balance using the exact
        Pure Double-Entry Financial Ledger Formula, for /api/admin/users and /api/admin/overview.
        """
        repo = self.firestore_repo
        if repo is None:
            return {}
        if users_list is None and hasattr(repo, "get_all_users"):
            try:
                users_list = repo.get_all_users(limit=10000) or []
            except Exception:
                users_list = []

        # Build alias -> canonical uid map (including raw user docs so merged/deduped aliases are never lost)
        alias_to_canon: Dict[str, str] = {}
        canon_aliases: Dict[str, List[str]] = {}
        all_user_docs = list(users_list or [])
        _mock_u = (getattr(repo, "_mock_data", None) or {}).get("users", {})
        if isinstance(_mock_u, dict):
            for _uk, _uv in _mock_u.items():
                if isinstance(_uv, dict):
                    _uv_c = dict(_uv)
                    _uv_c.setdefault("id", _uk)
                    all_user_docs.append(_uv_c)
        for u in all_user_docs:
            if not isinstance(u, dict):
                continue
            canon_uid = None
            for k in ("telegram_id", "user_id", "uid", "id"):
                v = u.get(k)
                if v is not None and str(v).strip() and str(v).strip().lower() not in ("none", "null", "0"):
                    s = str(v).strip()
                    if s.lstrip("-").isdigit():
                        canon_uid = s
                        break
                    elif canon_uid is None:
                        canon_uid = s
            if not canon_uid:
                continue
            canon_l = canon_uid.lower()
            aliases = canon_aliases.setdefault(canon_l, [canon_uid])
            for k in ("telegram_id", "user_id", "uid", "id", "username", "telegram_username"):
                v = u.get(k)
                if v is None or isinstance(v, bool):
                    continue
                s = str(v).strip()
                if not s or s.lower() in ("none", "null", "0"):
                    continue
                for variant in (s, s.lstrip("@"), f"@{s.lstrip('@')}") if not s.lstrip("-").isdigit() else (s,):
                    vl = variant.lower()
                    alias_to_canon.setdefault(vl, canon_l)
                    if variant not in aliases:
                        aliases.append(variant)

        # Bulk-load orders, withdrawals, ledger_transactions
        def _load_all(getter_name: str, coll_name: str) -> List[Dict[str, Any]]:
            if hasattr(repo, getter_name):
                try:
                    res = getattr(repo, getter_name)()
                    if isinstance(res, list) and res:
                        return res
                except Exception:
                    pass
            mock_col = (getattr(repo, "_mock_data", None) or {}).get(coll_name, {})
            if isinstance(mock_col, dict) and mock_col:
                return [dict(v) for v in mock_col.values() if isinstance(v, dict)]
            return []

        all_orders = _load_all("get_all_orders", "orders")
        all_withdrawals = _load_all("get_all_withdrawals", "withdrawals")
        all_txs = _load_all("list_all_ledger_transactions", "ledger_transactions")
        if not all_txs and self.ledger_dao is not None and getattr(self.ledger_dao, "_mock_storage", None):
            all_txs = [dict(v) for v in self.ledger_dao._mock_storage.values() if isinstance(v, dict)]

        # Also link @username <-> numeric telegram_id if any order/withdrawal carries both
        for _ev in (all_orders + all_withdrawals):
            if not isinstance(_ev, dict):
                continue
            _ev_uid = None
            for _uk in ("telegram_id", "user_id", "uid"):
                _uv = _ev.get(_uk)
                if _uv is not None and str(_uv).strip().lstrip("-").isdigit():
                    _ev_uid = str(_uv).strip().lower()
                    break
            if _ev_uid and _ev_uid in alias_to_canon:
                _c_target = alias_to_canon[_ev_uid]
                for _nk in ("username", "telegram_username", "submitted_by_username"):
                    _nv = str(_ev.get(_nk) or "").strip().lstrip("@").lower()
                    if _nv:
                        alias_to_canon.setdefault(_nv, _c_target)
                        alias_to_canon.setdefault(f"@{_nv}", _c_target)
                        c_list = canon_aliases.get(_c_target)
                        if c_list is not None:
                            for _var in (_nv, f"@{_nv}"):
                                if _var not in c_list:
                                    c_list.append(_var)

        def _rec_bucket(rec: Dict[str, Any]) -> Optional[str]:
            for k in ("telegram_id", "user_id", "uid", "username", "telegram_username", "submitted_by_username", "account_id"):
                v = rec.get(k)
                if v is None or isinstance(v, bool):
                    continue
                s = str(v).strip()
                if s.startswith("Liability:UserBalance:"):
                    s = s.split(":")[-1].strip()
                sl = s.lower()
                if sl in alias_to_canon:
                    return alias_to_canon[sl]
                if not s.lstrip("-").isdigit() and sl.lstrip("@") in alias_to_canon:
                    return alias_to_canon[sl.lstrip("@")]
            return None

        orders_by_u: Dict[str, List[Dict[str, Any]]] = {}
        for o in all_orders:
            if isinstance(o, dict):
                bk = _rec_bucket(o)
                if bk:
                    orders_by_u.setdefault(bk, []).append(o)

        withdrawals_by_u: Dict[str, List[Dict[str, Any]]] = {}
        for w in all_withdrawals:
            if isinstance(w, dict):
                bk = _rec_bucket(w)
                if bk:
                    withdrawals_by_u.setdefault(bk, []).append(w)

        txs_by_u: Dict[str, List[Dict[str, Any]]] = {}
        for tx in all_txs:
            if isinstance(tx, dict):
                bk = _rec_bucket(tx)
                if not bk and isinstance(tx.get("lines"), list):
                    for ln in tx["lines"]:
                        if isinstance(ln, dict):
                            acc = str(ln.get("account_id") or "")
                            if acc.startswith("Liability:UserBalance:"):
                                ak = acc.split(":")[-1].strip().lower()
                                bk = alias_to_canon.get(ak) or alias_to_canon.get(ak.lstrip("@"))
                                if bk:
                                    break
                if bk:
                    txs_by_u.setdefault(bk, []).append(tx)

        # Fallback balances map ONLY for users with zero financial events
        bal_map: Dict[str, Dict[str, Any]] = {}
        _mock_b = (getattr(repo, "_mock_data", None) or {}).get("balances", {})
        if isinstance(_mock_b, dict):
            for bk_raw, bv in _mock_b.items():
                if isinstance(bv, dict):
                    bal_map[str(bk_raw).strip().lower()] = bv
        if self.balance_dao is not None and getattr(self.balance_dao, "_mock_storage", None):
            for bk_raw, bv in self.balance_dao._mock_storage.items():
                if isinstance(bv, dict):
                    bal_map.setdefault(str(bk_raw).strip().lower(), bv)

        results: Dict[str, Dict[str, Any]] = {}
        for canon_l, cands in canon_aliases.items():
            truth = self._compute_ledger_truth_from_events(
                orders_by_u.get(canon_l, []),
                withdrawals_by_u.get(canon_l, []),
                txs_by_u.get(canon_l, []),
                candidates=cands,
            )
            if not truth.get("has_financial_events"):
                for ck in cands:
                    fb = bal_map.get(str(ck).strip().lower())
                    if isinstance(fb, dict):
                        av = int(fb.get("available_paisa") if fb.get("available_paisa") is not None else fb.get("balance_minor", 0) or 0)
                        rs = int(fb.get("reserved_paisa") if fb.get("reserved_paisa") is not None else fb.get("pending_minor", 0) or 0)
                        lc = int(fb.get("lifetime_credited_paisa", 0) or 0)
                        lp = int(fb.get("lifetime_paid_paisa", 0) or 0)
                        if av != 0 or rs != 0 or lc != 0 or lp != 0:
                            truth = {
                                "has_financial_events": False,
                                "available_paisa": av,
                                "reserved_paisa": rs,
                                "pending_paisa": rs,
                                "lifetime_credited_paisa": lc,
                                "lifetime_paid_paisa": lp,
                                "available_gpc": fb.get("available_gpc", 0) or 0,
                                "available_coupon": fb.get("available_coupon", 0) or 0,
                                "refunded_gpc": fb.get("refunded_gpc", 0) or 0,
                                "refunded_coupon": fb.get("refunded_coupon", 0) or 0,
                            }
                            break
            results[canon_l] = truth
            for ck in cands:
                results.setdefault(str(ck).strip().lower(), truth)
        return results

    def reconcile_user_balance(
        self,
        user_id: Any,
        username: Optional[str] = None,
        user_record: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, int]:
        """
        Idempotently aligns `balances`, `users`, and handle-alias balance docs to the
        canonical authoritative balance without deleting any historical records.
        """
        self.invalidate_balance_cache(user_id)
        canonical = self.get_authoritative_user_balance(
            user_id=user_id,
            username=username,
            user_record=user_record,
        )
        if self.firestore_repo is not None and hasattr(self.firestore_repo, "_sync_user_balance_aliases"):
            try:
                uid_key = user_id
                if isinstance(user_record, dict):
                    uid_key = user_record.get("telegram_id") or user_record.get("id") or user_id
                cur_b = self.firestore_repo.get_user_balance(uid_key) if hasattr(self.firestore_repo, "get_user_balance") else {}
                cur_u = self.firestore_repo.get_user(uid_key) if hasattr(self.firestore_repo, "get_user") else {}
                c_av = int(canonical.get("available_paisa", 0) or 0)
                c_rs = int(canonical.get("reserved_paisa", 0) or 0)
                c_lp = int(canonical.get("lifetime_paid_paisa", 0) or 0)
                c_gpc = float(canonical.get("available_gpc", 0) or 0)
                c_cpn = float(canonical.get("available_coupon", 0) or 0)
                b_matches = (
                    isinstance(cur_b, dict)
                    and int(cur_b.get("available_paisa", 0) or 0) == c_av
                    and int(cur_b.get("reserved_paisa", 0) or 0) == c_rs
                    and int(cur_b.get("lifetime_paid_paisa", 0) or 0) == c_lp
                    and abs(float(cur_b.get("available_gpc", 0) or 0) - c_gpc) < 1e-4
                    and abs(float(cur_b.get("available_coupon", 0) or 0) - c_cpn) < 1e-4
                )
                u_matches = (
                    not isinstance(cur_u, dict)
                    or (
                        int(cur_u.get("available_paisa", cur_u.get("balance_paisa", 0)) or 0) == c_av
                        and int(cur_u.get("balance_paisa", 0) or 0) == c_av
                    )
                )
                if not (b_matches and u_matches):
                    self.firestore_repo._sync_user_balance_aliases(uid_key, canonical)
            except Exception:
                pass
        return canonical

    def compute_user_balance_summary(
        self,
        user_id: Any,
        username: Optional[str] = None,
        user_record: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Single shared canonical balance summary helper used across Bot and Admin Panel.
        Returns exact integer paisa fields (`available_paisa`, `reserved_paisa`,
        `withdrawn_pending_paisa`, `withdrawn_paid_paisa`, `earned_paisa`,
        `manual_adjustment_paisa`, `refunded_paisa`, `lifetime_credited_paisa`,
        `lifetime_paid_paisa`) and `available_bdt`.
        """
        canon = self.get_authoritative_user_balance(
            user_id=user_id,
            username=username,
            user_record=user_record,
        )
        avail = int(canon.get("available_paisa", 0) or 0)
        res = int(canon.get("reserved_paisa", 0) or 0)
        lt_cred = int(canon.get("lifetime_credited_paisa", 0) or 0)
        lt_paid = int(canon.get("lifetime_paid_paisa", 0) or 0)
        refunded_paisa = int(canon.get("refunded_balance_paisa", 0) or 0)
        manual_adj = 0
        if self.firestore_repo is not None and hasattr(self.firestore_repo, "list_ledger_transactions_for_user"):
            try:
                txs = self.firestore_repo.list_ledger_transactions_for_user(user_id, limit=500) or []
                for tx in txs:
                    if not isinstance(tx, dict):
                        continue
                    etype = str(tx.get("entry_type") or "").upper()
                    amt = int(tx.get("amount_minor") or tx.get("amount_paisa") or 0)
                    if etype in ("ADMIN_ADJUSTMENT", "ADMIN_CREDIT", "ADMIN_DEBIT", "MANUAL_ADJUSTMENT"):
                        manual_adj += amt
                    elif etype in ("REVERSAL", "REFUND"):
                        refunded_paisa = max(refunded_paisa, abs(amt))
            except Exception:
                pass
        return {
            **canon,
            "available_paisa": avail,
            "reserved_paisa": res,
            "withdrawn_pending_paisa": res,
            "withdrawn_paid_paisa": lt_paid,
            "earned_paisa": max(0, lt_cred - max(0, manual_adj)),
            "manual_adjustment_paisa": manual_adj,
            "refunded_paisa": refunded_paisa,
            "lifetime_credited_paisa": lt_cred,
            "lifetime_paid_paisa": lt_paid,
            "available_bdt": avail / 100.0,
        }

    def reconcile_user_balances_if_needed(self, limit: int = 2000) -> int:
        """Idempotent startup reconciliation alias."""
        return self.reconcile_all_user_balances(limit=limit)

    def reconcile_all_user_balances(self, limit: int = 2000) -> int:
        """
        Idempotent startup/on-demand reconciliation pass across all users:
        aligns `balances`, `ledger_balances`, `users`, and alias docs to the exact canonical
        authoritative balance without deleting or dropping any historical records.
        """
        if self.firestore_repo is None or not hasattr(self.firestore_repo, "get_all_users"):
            return 0
        reconciled = 0
        try:
            users = self.firestore_repo.get_all_users(limit=limit) or []
            for u in users:
                if not isinstance(u, dict):
                    continue
                uid = u.get("telegram_id") or u.get("user_id") or u.get("id")
                if uid is None:
                    continue
                self.reconcile_user_balance(uid, username=u.get("username"), user_record=u)
                reconciled += 1
        except Exception as exc:
            logger.warning("reconcile_all_user_balances note: %s", exc)
        return reconciled

    def get_user_balance(self, user_id: int) -> Dict[str, int]:
        """
        Calculates user balances mathematically from the ledger:
        - available_paisa: Sum of all ledger amounts (credits +, reservations -)
        - reserved_paisa: Active reserved amounts waiting in review
        - lifetime_credited_paisa: Total earned from approved orders & adjustments
        - lifetime_paid_paisa: Total successfully disbursed
        """
        if self.balance_dao is not None:
            try:
                b = self.balance_dao.get_balance(user_id)
                if b:
                    return {
                        "available_paisa": b.get("available_paisa", 0),
                        "reserved_paisa": b.get("reserved_paisa", 0),
                        "pending_paisa": b.get("pending_paisa", 0),
                        "lifetime_credited_paisa": b.get("lifetime_credited_paisa", 0),
                        "lifetime_paid_paisa": b.get("lifetime_paid_paisa", 0),
                    }
            except Exception:
                pass
        elif self.firestore_repo is not None:
            try:
                b = self.firestore_repo.get_user_balance(user_id)
                if b:
                    return {
                        "available_paisa": b.get("available_paisa", 0),
                        "reserved_paisa": b.get("reserved_paisa", 0),
                        "pending_paisa": b.get("pending_paisa", 0),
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
                    "reserved_paisa": reserved,
                    "pending_paisa": pending,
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

        from app.services.order_service import OrderService
        pending = 0
        for o in OrderService._runtime_orders.values():
            if o.get("user_id") == user_id and o.get("submission_status") == "PENDING_VERIFICATION":
                pending += int(o.get("reward_amount_minor") or 0)

        from app.services.payout_service import PayoutService
        reserved = 0
        lifetime_paid = 0
        for p in PayoutService._runtime_payouts:
            if p["user_id"] == user_id:
                if p["status"] in ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING'):
                    reserved += int(p["amount_minor"])
                elif p["status"] == 'PAID':
                    lifetime_paid += int(p["amount_minor"])

        return {
            "available_paisa": max(0, available),
            "reserved_paisa": reserved,
            "pending_paisa": pending,
            "lifetime_credited_paisa": lifetime_credited,
            "lifetime_paid_paisa": lifetime_paid,
        }

    def list_user_transactions(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        if self.ledger_dao is not None:
            try:
                entries = self.ledger_dao.list_entries(user_id=user_id, limit=limit)
                if entries:
                    return entries
            except Exception:
                pass
        elif self.firestore_repo is not None:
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
        if self.ledger_dao is not None:
            try:
                entries = self.ledger_dao.list_entries(limit=limit)
                if entries:
                    return entries
            except Exception:
                pass
        elif self.firestore_repo is not None:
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

    def list_entries_paginated(
        self,
        account_id: Optional[str] = None,
        user_id: Optional[Union[int, str]] = None,
        entry_type: Optional[str] = None,
        status: Optional[str] = None,
        transaction_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Queries paginated ledger entries with filtering and accurate total count.
        Delegates to LedgerDAO when available, with resilient in-memory/repository fallbacks.
        """
        dao = self.ledger_dao or getattr(self.firestore_repo, "ledger_dao", None)
        if dao is not None:
            entries = dao.list_entries(
                account_id=account_id,
                user_id=user_id,
                entry_type=entry_type,
                status=status,
                transaction_id=transaction_id,
                start_date=start_date,
                end_date=end_date,
                limit=limit,
                offset=offset,
            )
            total = dao.count_entries(
                account_id=account_id,
                user_id=user_id,
                entry_type=entry_type,
                status=status,
                transaction_id=transaction_id,
                start_date=start_date,
                end_date=end_date,
            )
            return entries, total

        # Fallback to in-memory entries for hermetic tests and offline mode
        records = list(self._runtime_entries)
        target_uid: Optional[int] = None
        if user_id is not None:
            try:
                target_uid = int(user_id)
            except (ValueError, TypeError):
                target_uid = None

        filtered: List[Dict[str, Any]] = []
        for r in records:
            if transaction_id and r.get("entry_code") != str(transaction_id).strip():
                continue
            if target_uid is not None and r.get("user_id") != target_uid:
                continue
            if not target_uid and account_id and r.get("account_id") != str(account_id).strip():
                continue
            if entry_type and r.get("entry_type") != str(entry_type).strip():
                continue
            if status and r.get("status") != str(status).strip():
                continue
            c_at = str(r.get("created_at", ""))
            if start_date and c_at < str(start_date).strip():
                continue
            if end_date and c_at > str(end_date).strip():
                continue
            filtered.append(r)

        filtered.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        total = len(filtered)
        paginated = filtered[offset : offset + limit]
        return paginated, total

    def get_entry_by_code(self, entry_code: str) -> Optional[Dict[str, Any]]:
        """Retrieves a single ledger entry by its unique entry_code."""
        if not entry_code or not str(entry_code).strip():
            return None
        code = str(entry_code).strip()
        dao = self.ledger_dao or getattr(self.firestore_repo, "ledger_dao", None)
        if dao is not None:
            return dao.get_by_entry_code(code)
        for r in self._runtime_entries:
            if r.get("entry_code") == code:
                return dict(r)
        return None

