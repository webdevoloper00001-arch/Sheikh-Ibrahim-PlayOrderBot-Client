"""
User management service for PlayOrderBot.
Handles user registration, profile lookups, preferences, and account statuses.
"""

from datetime import datetime
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from app.database.connection import Database

logger = logging.getLogger("PlayOrderBot.Services.User")


class UserService:
    # In-memory runtime persistence for development without database dependency
    _runtime_users: Dict[int, Dict[str, Any]] = {}
    _runtime_users_by_id: Dict[int, Dict[str, Any]] = {}
    _runtime_payment_methods: Dict[int, Dict[str, str]] = {}
    _runtime_display_names: Dict[int, str] = {}

    @classmethod
    def invalidate_user_cache(cls, telegram_id: Optional[int] = None) -> None:
        """Invalidates in-memory runtime user caches."""
        if telegram_id is not None:
            try:
                tid = int(telegram_id)
                cls._runtime_users.pop(tid, None)
                to_del = [uid for uid, u in cls._runtime_users_by_id.items() if u.get("telegram_id") == tid or u.get("id") == tid]
                for uid in to_del:
                    cls._runtime_users_by_id.pop(uid, None)
                cls._runtime_payment_methods.pop(tid, None)
            except Exception:
                pass
        else:
            cls._runtime_users.clear()
            cls._runtime_users_by_id.clear()
            cls._runtime_payment_methods.clear()

    invalidate_users_cache = invalidate_user_cache

    def __init__(self, db: Optional[Database] = None, firestore_repo: Optional[Any] = None) -> None:
        self.db = db
        self.firestore_repo = firestore_repo

    def sync_telegram_user(
        self,
        effective_user: Any,
        referrer_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Synchronizes Telegram user profile fields (first_name, last_name, display_name, username)
        non-destructively so admin views always show Name / Handle alongside Telegram ID.
        """
        if not effective_user:
            return None
        tid = getattr(effective_user, "id", None)
        if tid is None:
            return None
        try:
            tid = int(tid)
        except (ValueError, TypeError):
            return None

        uname = getattr(effective_user, "username", None)
        if uname:
            uname = str(uname).strip().lstrip("@")
            if not uname:
                uname = None

        first_name = getattr(effective_user, "first_name", None)
        first_name = str(first_name).strip() if (first_name and str(first_name).strip()) else None

        last_name = getattr(effective_user, "last_name", None)
        last_name = str(last_name).strip() if (last_name and str(last_name).strip()) else None

        full_name = getattr(effective_user, "full_name", None)
        if not full_name and (first_name or last_name):
            full_name = f"{first_name or ''} {last_name or ''}".strip()
        full_name = str(full_name).strip() if (full_name and str(full_name).strip()) else (first_name or (f"@{uname}" if uname else f"User_{tid}"))

        if full_name:
            self._runtime_display_names[tid] = full_name

        return self.get_or_create_user(
            telegram_id=tid,
            username=uname,
            first_name=full_name,
            referrer_id=referrer_id,
            clear_empty_username=True,
        )

    def get_or_create_user(
        self,
        telegram_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        referrer_id: Optional[int] = None,
        clear_empty_username: bool = False,
    ) -> Dict[str, Any]:
        """Registers a user automatically or returns the existing profile."""
        tid = int(telegram_id)
        uname = str(username).strip().lstrip("@") if (username is not None and isinstance(username, str) and username.strip()) else None
        if first_name is not None and isinstance(first_name, str) and first_name.strip():
            fname = first_name.strip()
            self._runtime_display_names[tid] = fname
        else:
            fname = self._runtime_display_names.get(tid)

        if self.firestore_repo is not None:
            try:
                try:
                    res = self.firestore_repo.get_or_create_user(
                        telegram_id=tid,
                        username=uname,
                        first_name=fname,
                        referrer_id=referrer_id,
                        clear_empty_username=clear_empty_username,
                    )
                except TypeError:
                    res = self.firestore_repo.get_or_create_user(
                        telegram_id=tid,
                        username=uname,
                        first_name=fname,
                        referrer_id=referrer_id,
                    )
                if res and isinstance(res, dict) and "id" not in res:
                    res["id"] = res.get("telegram_id") or tid
                return res
            except Exception as exc:
                logger.warning("Firestore get_or_create_user failed, falling back: %s", exc)

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        "SELECT * FROM users WHERE telegram_id = ?;",
                        (tid,),
                    )
                    row = cursor.fetchone()
                    if row:
                        conn.execute(
                            """
                            UPDATE users
                            SET username = COALESCE(?, username), first_name = COALESCE(?, first_name), updated_at = CURRENT_TIMESTAMP
                            WHERE telegram_id = ?;
                            """,
                            (uname, fname, tid),
                        )
                        res = dict(row)
                        if fname:
                            res["first_name"] = fname
                        if uname:
                            res["username"] = uname
                        res["is_new"] = False
                        self._runtime_users[tid] = res
                        self._runtime_users_by_id[res["id"]] = res
                        return res

                    valid_ref = int(referrer_id) if (referrer_id and isinstance(referrer_id, int) and referrer_id != tid) else None
                    cursor = conn.execute(
                        """
                        INSERT INTO users (telegram_id, username, first_name, referred_by, language_selected)
                        VALUES (?, ?, ?, ?, 0);
                        """,
                        (tid, uname, fname, valid_ref),
                    )
                    new_id = cursor.lastrowid
                    cursor = conn.execute("SELECT * FROM users WHERE id = ?;", (new_id,))
                    res = dict(cursor.fetchone())
                    res["is_new"] = True
                    self._runtime_users[tid] = res
                    self._runtime_users_by_id[new_id] = res
                    return res
            except Exception as exc:
                logger.warning("DB get_or_create_user fallback to in-memory: %s", exc)

        # In-Memory execution
        if tid in self._runtime_users:
            user = self._runtime_users[tid]
            if uname:
                user["username"] = uname
            if fname:
                user["first_name"] = fname
            user["is_new"] = False
            return dict(user)

        new_id = len(self._runtime_users_by_id) + 1
        valid_ref = int(referrer_id) if (referrer_id and isinstance(referrer_id, int) and referrer_id != tid) else None
        new_user = {
            "id": new_id,
            "telegram_id": tid,
            "username": uname,
            "first_name": fname or f"User_{tid}",
            "language": "en",
            "language_selected": 0,
            "account_status": "ACTIVE",
            "referred_by": valid_ref,
            "default_payment_method": None,
            "default_wallet_number": None,
            "binance_uid": None,
            "binance_username": None,
            "payment_method_setup_completed": 0,
            "gpc_balance": 0,
            "coupon_balance": 0,
            "refunded_gpc": 0,
            "refunded_coupon": 0,
            "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            "is_new": True,
        }
        self._runtime_users[tid] = new_user
        self._runtime_users_by_id[new_id] = new_user
        return dict(new_user)

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        if self.firestore_repo is not None:
            try:
                u = self.firestore_repo.get_user_by_id(user_id)
                if u:
                    if isinstance(u, dict) and "id" not in u:
                        u["id"] = u.get("telegram_id") or user_id
                    return u
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute("SELECT * FROM users WHERE id = ?;", (user_id,))
                    row = cursor.fetchone()
                    if row:
                        u = dict(row)
                        if u["telegram_id"] in self._runtime_display_names:
                            u["first_name"] = self._runtime_display_names[u["telegram_id"]]
                        return u
            except Exception:
                pass
        return self._runtime_users_by_id.get(user_id)

    def resolve_canonical_telegram_id(self, user_identifier: Any) -> Optional[Any]:
        """
        Safely resolves a numeric telegram_id or @username handle to canonical integer telegram_id
        (backfilling from orders/withdrawals/ledger when available), or falls back to the existing
        user record's string key/handle if no numeric ID exists anywhere.
        """
        if user_identifier is None:
            return None
        if isinstance(user_identifier, int):
            return user_identifier
        raw_s = str(user_identifier).strip()
        if raw_s.lower().startswith("user_"):
            raw_s = raw_s[5:].strip()
        elif raw_s.lower().startswith("telegram:"):
            raw_s = raw_s[9:].strip()
        if raw_s.lstrip("-").isdigit():
            return int(raw_s)
        uname_target = raw_s.lstrip("@").lower()
        if not uname_target:
            return None
        fallback_handle_key: Optional[str] = None
        if self.firestore_repo is not None:
            for getter in ("get_all_orders", "get_all_withdrawals", "get_all_users"):
                if hasattr(self.firestore_repo, getter):
                    try:
                        for rec in (getattr(self.firestore_repo, getter)() or []):
                            if not isinstance(rec, dict):
                                continue
                            rec_un = str(
                                rec.get("username")
                                or rec.get("telegram_username")
                                or rec.get("user_username")
                                or ""
                            ).strip().lstrip("@").lower()
                            rec_id = str(rec.get("id") or "").strip().lstrip("@").lower()
                            if rec_un == uname_target or rec_id == uname_target:
                                for k in ("telegram_id", "user_id", "uid", "chat_id", "id"):
                                    v = rec.get(k)
                                    if v is not None and str(v).strip().lstrip("-").isdigit():
                                        num_id = int(str(v).strip())
                                        if hasattr(self.firestore_repo, "update_user"):
                                            try:
                                                self.firestore_repo.update_user(raw_s, telegram_id=num_id, user_id=num_id)
                                            except Exception:
                                                pass
                                        return num_id
                                if getter == "get_all_users" and fallback_handle_key is None:
                                    cid = str(rec.get("id") or "").strip()
                                    fallback_handle_key = cid if cid else f"@{uname_target}"
                    except Exception:
                        pass
            mock_users = (getattr(self.firestore_repo, "_mock_data", None) or {}).get("users", {})
            for mk, mv in mock_users.items():
                if isinstance(mv, dict):
                    if (
                        str(mk).strip().lstrip("@").lower() == uname_target
                        or str(mv.get("username") or "").strip().lstrip("@").lower() == uname_target
                    ):
                        for k in ("telegram_id", "user_id", "uid", "id"):
                            v = mv.get(k)
                            if v is not None and str(v).strip().lstrip("-").isdigit():
                                return int(str(v).strip())
                        if fallback_handle_key is None:
                            fallback_handle_key = str(mv.get("id") or mk).strip() or f"@{uname_target}"
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    row = conn.execute(
                        "SELECT telegram_id FROM users WHERE LOWER(LTRIM(COALESCE(username, ''), '@')) = ? LIMIT 1;",
                        (uname_target,),
                    ).fetchone()
                    if row and row["telegram_id"] is not None:
                        return int(row["telegram_id"])
            except Exception:
                pass
        return fallback_handle_key

    def get_user_by_telegram_id(self, telegram_id: int) -> Optional[Dict[str, Any]]:
        tid = int(telegram_id)
        if self.firestore_repo is not None:
            try:
                u = self.firestore_repo.get_user_by_telegram_id(tid)
                if u:
                    if isinstance(u, dict) and "id" not in u:
                        u["id"] = u.get("telegram_id") or tid
                    return u
            except Exception:
                pass
        user = None
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT * FROM users WHERE telegram_id = ?;",
                        (tid,),
                    )
                    row = cursor.fetchone()
                    if row:
                        user = dict(row)
            except Exception as exc:
                logger.warning("DB get_user_by_telegram_id failed: %s", exc)
        if not user:
            user = self._runtime_users.get(tid)
        if user and tid in self._runtime_display_names:
            user = dict(user)
            user["first_name"] = self._runtime_display_names[tid]
        return dict(user) if user else None

    def update_language(self, telegram_id: int, language: str) -> None:
        tid = int(telegram_id)
        supported = ("bn", "en", "hi", "ar", "ur", "es", "fr", "pt", "ru", "zh")
        valid_lang = "bn" if language not in supported else language
        if self.firestore_repo is not None:
            try:
                self.firestore_repo.update_user(tid, language=valid_lang, language_selected=1)
            except Exception:
                pass
        if tid in self._runtime_users:
            self._runtime_users[tid]["language"] = valid_lang
            self._runtime_users[tid]["language_selected"] = 1
        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE users
                        SET language = ?, language_selected = 1, updated_at = CURRENT_TIMESTAMP
                        WHERE telegram_id = ?;
                        """,
                        (valid_lang, tid),
                    )
            except Exception:
                pass

    def has_saved_language(self, telegram_id: int) -> bool:
        u = self.get_user_by_telegram_id(telegram_id)
        if not u:
            return False
        return bool(u.get("language_selected"))

    def update_payment_method(
        self, telegram_id: int, method: str, wallet_number: str
    ) -> None:
        tid = int(telegram_id)
        if self.firestore_repo is not None:
            try:
                self.firestore_repo.update_user(
                    tid, default_payment_method=method, default_wallet_number=wallet_number
                )
            except Exception:
                pass
        if tid in self._runtime_users:
            self._runtime_users[tid]["default_payment_method"] = method
            self._runtime_users[tid]["default_wallet_number"] = wallet_number
        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE users
                        SET default_payment_method = ?, default_wallet_number = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE telegram_id = ?;
                        """,
                        (method, wallet_number, tid),
                    )
            except Exception:
                pass

    def update_name(self, telegram_id: int, new_name: str) -> Tuple[bool, str]:
        """Updates the user's custom display first_name with persistence confirmation."""
        clean_name = new_name.strip()
        if self.firestore_repo is not None:
            try:
                self.firestore_repo.set_user_display_name(telegram_id, clean_name)
                self._runtime_display_names[telegram_id] = clean_name
                return True, "SUCCESS"
            except Exception as exc:
                logger.error("Firestore update_name failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"
        if self.db:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE users
                        SET first_name = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE telegram_id = ?;
                        """,
                        (clean_name, telegram_id),
                    )
                self._runtime_display_names[telegram_id] = clean_name
                return True, "SUCCESS"
            except Exception as exc:
                logger.error("DB update_name failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        self._runtime_display_names[telegram_id] = clean_name
        return True, "SUCCESS"

    def get_user_display_name(self, telegram_id: int) -> Optional[str]:
        """Returns the user's display first_name."""
        if self.firestore_repo is not None:
            try:
                name = self.firestore_repo.get_user_display_name(telegram_id)
                if name:
                    return name
            except Exception:
                pass
        u = self.get_user_by_telegram_id(telegram_id)
        return u.get("first_name") if u else None

    def get_user_payment_methods(self, telegram_id: int) -> Dict[str, str]:
        """Retrieves all saved payment methods for this user (Binance, bKash, Nagad, CellFin, Bank)."""
        methods: Dict[str, str] = {
            "binance_uid": "",
            "binance_username": "",
            "binance_pay_id": "",
            "pay_id": "",
            "bkash": "",
            "nagad": "",
            "rocket": "",
            "upay": "",
            "cellfin": "",
            "cellfin_account_name": "",
            "cellfin_mobile_number": "",
            "bank": "",
            "bank_account_holder": "",
            "bank_name": "",
            "bank_account_number": "",
            "branch": "",
            "bank_branch": "",
            "routing_number": "",
            "bank_routing_number": "",
            "preferred_method": "",
        }

        # 1. Retrieve from Firestore first if available (authoritative persistence)
        if self.firestore_repo is not None:
            try:
                stored = self.firestore_repo.get_user_payment_methods(telegram_id)
                if stored and any(stored.values()):
                    for k, v in stored.items():
                        if v is not None:
                            methods[k] = str(v)
                    # Normalize alias keys
                    if methods.get("binance_pay_id") and not methods.get("pay_id"):
                        methods["pay_id"] = methods["binance_pay_id"]
                    elif methods.get("pay_id") and not methods.get("binance_pay_id"):
                        methods["binance_pay_id"] = methods["pay_id"]
                    self._runtime_payment_methods[telegram_id] = dict(methods)
                    return dict(methods)
            except Exception:
                pass

        # 2. Retrieve from in-memory runtime store fallback
        if telegram_id in self._runtime_payment_methods:
            methods.update(self._runtime_payment_methods[telegram_id])
            return dict(methods)

        # 2. Fall back to DB if available
        if self.db:
            try:
                user = self.get_user_by_telegram_id(telegram_id)
                if user:
                    if user.get("binance_uid"):
                        methods["binance_uid"] = str(user["binance_uid"])
                    if user.get("binance_username"):
                        methods["binance_username"] = str(user["binance_username"])
                    if user.get("binance_pay_id"):
                        methods["binance_pay_id"] = str(user["binance_pay_id"])
                        methods["pay_id"] = str(user["binance_pay_id"])
                    elif user.get("pay_id"):
                        methods["pay_id"] = str(user["pay_id"])
                        methods["binance_pay_id"] = str(user["pay_id"])
                    if user.get("preferred_withdrawal_method"):
                        methods["preferred_method"] = str(user["preferred_withdrawal_method"])
                    if user.get("default_payment_method"):
                        meth = str(user["default_payment_method"]).lower()
                        wallet = str(user.get("default_wallet_number") or "")
                        if "bkash" in meth:
                            methods["bkash"] = wallet
                        elif "nagad" in meth:
                            methods["nagad"] = wallet
                        elif "rocket" in meth:
                            methods["rocket"] = wallet
                        elif "upay" in meth:
                            methods["upay"] = wallet
                        elif "cellfin" in meth:
                            methods["cellfin"] = wallet
                        elif "bank" in meth:
                            methods["bank"] = wallet

                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT value FROM settings WHERE key = ?;",
                        (f"user_methods_{telegram_id}",),
                    )
                    row = cursor.fetchone()
                    if row and row["value"]:
                        import json
                        saved = json.loads(row["value"])
                        if isinstance(saved, dict):
                            for k, v in saved.items():
                                if v:
                                    methods[k] = str(v)
            except Exception as exc:
                logger.warning("DB read in get_user_payment_methods skipped: %s", exc)

        # Cache in runtime store
        self._runtime_payment_methods[telegram_id] = dict(methods)
        return dict(methods)

    def get_user_preferred_method(self, telegram_id: int) -> Optional[str]:
        """
        Preferred withdrawal method feature is removed.
        Returns None to ensure direct method selection is always used.
        """
        return None

    def set_user_preferred_method(self, telegram_id: int, method: Optional[str]) -> Tuple[bool, str]:
        """Deprecated: Preferred withdrawal method feature is removed."""
        return False, "FEATURE_REMOVED"

    def has_any_payment_method(self, telegram_id: int) -> bool:
        """Checks whether the user has at least one configured payment method across all rails."""
        try:
            tid = int(telegram_id)
            methods = self.get_user_payment_methods(tid)
            if methods:
                for key in (
                    "bkash", "nagad", "rocket", "upay", "cellfin", "cellfin_mobile_number",
                    "bank", "bank_account_number", "binance", "binance_uid",
                    "binance_pay_id", "pay_id"
                ):
                    val = methods.get(key)
                    if val and str(val).strip():
                        return True
            user = self.get_user_by_telegram_id(tid)
            if user:
                if user.get("default_payment_method") and user.get("default_wallet_number"):
                    return True
                if user.get("binance_uid") or user.get("binance_pay_id") or user.get("cellfin_mobile_number"):
                    return True
            if self.get_user_bank_account(tid):
                return True
            if self.get_user_cellfin_account(tid):
                return True
        except Exception as exc:
            logger.warning("has_any_payment_method check error: %s", exc)
        return False

    def is_payment_method_onboarding_completed(self, telegram_id: int) -> bool:
        """
        Returns True if user has completed payment method onboarding, or is an existing active user.
        If an existing user already has saved payment methods, orders, or active balances,
        this automatically marks onboarding as completed to guarantee zero disruption.
        """
        try:
            tid = int(telegram_id)
            user = self.get_user_by_telegram_id(tid)
            if not user:
                return False

            if user.get("payment_method_setup_completed") in (1, "1", True):
                return True

            if self.has_any_payment_method(tid):
                self.mark_payment_method_setup_completed(tid)
                return True

            gpc = user.get("gpc_balance") or 0
            coupon = user.get("coupon_balance") or 0
            paisa = user.get("available_paisa") or 0
            if gpc > 0 or coupon > 0 or paisa > 0:
                self.mark_payment_method_setup_completed(tid)
                return True

            if not user.get("is_new", False) and user.get("language_selected", 0) == 1:
                if self.db is not None:
                    try:
                        with self.db.get_connection() as conn:
                            cur = conn.execute("SELECT COUNT(*) AS cnt FROM orders WHERE telegram_id = ?;", (tid,))
                            row = cur.fetchone()
                            if row and row["cnt"] > 0:
                                self.mark_payment_method_setup_completed(tid)
                                return True
                    except Exception:
                        pass

            return False
        except Exception as exc:
            logger.warning("is_payment_method_onboarding_completed error: %s", exc)
            return False

    def mark_payment_method_setup_completed(self, telegram_id: int) -> None:
        """Marks payment method setup as completed for the user across all storage layers."""
        try:
            tid = int(telegram_id)
            if tid in self._runtime_users:
                self._runtime_users[tid]["payment_method_setup_completed"] = 1

            if self.firestore_repo is not None:
                try:
                    self.firestore_repo.update_user(tid, payment_method_setup_completed=1)
                except Exception as exc:
                    logger.warning("Firestore mark_payment_method_setup_completed failed: %s", exc)

            if self.db is not None:
                try:
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE users
                            SET payment_method_setup_completed = 1, updated_at = CURRENT_TIMESTAMP
                            WHERE telegram_id = ?;
                            """,
                            (tid,),
                        )
                except Exception as exc:
                    logger.warning("DB mark_payment_method_setup_completed failed: %s", exc)
        except Exception as exc:
            logger.error("mark_payment_method_setup_completed error: %s", exc)

    def set_user_payment_method(self, telegram_id: int, method_type: str, account_value: str) -> Tuple[bool, str]:
        """Saves or updates a specific payment method with persistence confirmation."""
        import json
        current = self.get_user_payment_methods(telegram_id)
        mtype = method_type.strip().lower()
        clean_val = account_value.strip()
        current[mtype] = clean_val
        if mtype in ("binance", "binance_uid"):
            raw_uid = clean_val.replace("UID:", "").strip()
            current["binance_uid"] = raw_uid
        elif mtype in ("cellfin", "cellfin_mobile_number"):
            current["cellfin"] = clean_val
            current["cellfin_mobile_number"] = clean_val

        if self.firestore_repo is not None:
            try:
                val_to_store = current.get("binance_uid", clean_val) if mtype in ("binance", "binance_uid") else clean_val
                self.firestore_repo.set_user_payment_method(telegram_id, mtype, val_to_store)
                self._runtime_payment_methods[telegram_id] = dict(current)
                self.mark_payment_method_setup_completed(telegram_id)
                return True, "SUCCESS"
            except Exception as exc:
                logger.error("Firestore set_user_payment_method failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        if self.db:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, 'USER', CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP;
                        """,
                        (f"user_methods_{telegram_id}", json.dumps(current)),
                    )
                    conn.execute(
                        """
                        UPDATE users
                        SET default_payment_method = ?, default_wallet_number = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE telegram_id = ?;
                        """,
                        (method_type.capitalize(), clean_val, telegram_id),
                    )
                    if mtype in ("binance", "binance_uid"):
                        conn.execute(
                            """
                            UPDATE users
                            SET binance_uid = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE telegram_id = ?;
                            """,
                            (clean_val, telegram_id),
                        )
                self._runtime_payment_methods[telegram_id] = dict(current)
                self.mark_payment_method_setup_completed(telegram_id)
                return True, "SUCCESS"
            except Exception as exc:
                logger.error("DB set_user_payment_method failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        # In-memory execution (testing/dev without DB)
        self._runtime_payment_methods[telegram_id] = dict(current)
        self.mark_payment_method_setup_completed(telegram_id)
        return True, "SUCCESS"

    def save_user_bank_account(
        self,
        telegram_id: int,
        holder_name: str,
        bank_name: str,
        account_number: str,
        branch: Optional[str] = None,
        routing_number: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Saves structured bank account credentials with cross-layer persistence."""
        import json
        tid = int(telegram_id)
        holder = holder_name.strip()
        b_name = bank_name.strip()
        acct_no = account_number.strip()
        br = branch.strip() if branch else ""
        rt = routing_number.strip() if routing_number else ""
        bank_summary = f"{b_name} - {acct_no} ({holder})"

        # 1. Update in-memory runtime store
        current = self.get_user_payment_methods(tid)
        current["bank"] = bank_summary
        current["bank_account_holder"] = holder
        current["bank_name"] = b_name
        current["bank_account_number"] = acct_no
        if br:
            current["branch"] = br
            current["bank_branch"] = br
        if rt:
            current["routing_number"] = rt
            current["bank_routing_number"] = rt
        self._runtime_payment_methods[tid] = dict(current)

        # 2. Firestore persistence
        if self.firestore_repo is not None:
            try:
                self.firestore_repo.set_user_bank_account(tid, holder, b_name, acct_no, branch=br or None, routing_number=rt or None)
            except Exception as exc:
                masked_acct = f"***{acct_no[-4:]}" if len(acct_no) >= 4 else "***"
                logger.error("Firestore save_user_bank_account failed for user %s (%s): %s", tid, masked_acct, exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        # 3. SQLite persistence (if db is configured)
        if self.db:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, 'USER', CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP;
                        """,
                        (f"user_methods_{tid}", json.dumps(current)),
                    )
                    conn.execute(
                        """
                        UPDATE users
                        SET default_payment_method = 'Bank', default_wallet_number = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE telegram_id = ?;
                        """,
                        (bank_summary, tid),
                    )
            except Exception as exc:
                logger.error("DB save_user_bank_account failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        masked_acct = f"***{acct_no[-4:]}" if len(acct_no) >= 4 else "***"
        logger.info("Bank account successfully saved for user %s: Bank=%s, Acct=%s", tid, b_name, masked_acct)
        self.mark_payment_method_setup_completed(tid)
        return True, "SUCCESS"

    def delete_user_bank_account(self, telegram_id: int) -> Tuple[bool, str]:
        """Deletes user's saved bank account credentials across all persistence layers."""
        import json
        tid = int(telegram_id)
        current = self.get_user_payment_methods(tid)
        current["bank"] = ""
        current["bank_account_holder"] = ""
        current["bank_name"] = ""
        current["bank_account_number"] = ""
        current["branch"] = ""
        current["bank_branch"] = ""
        current["routing_number"] = ""
        current["bank_routing_number"] = ""
        if current.get("preferred_method") in ("Bank", "bank"):
            current["preferred_method"] = ""
        if tid in self._runtime_users and self._runtime_users[tid].get("preferred_withdrawal_method") in ("Bank", "bank"):
            self._runtime_users[tid]["preferred_withdrawal_method"] = None
        self._runtime_payment_methods[tid] = dict(current)

        if self.firestore_repo is not None:
            try:
                self.firestore_repo.delete_user_bank_account(tid)
            except Exception as exc:
                logger.error("Firestore delete_user_bank_account failed for user %s: %s", tid, exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        if self.db:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, 'USER', CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP;
                        """,
                        (f"user_methods_{tid}", json.dumps(current)),
                    )
                    conn.execute(
                        """
                        UPDATE users
                        SET default_wallet_number = NULL,
                            preferred_withdrawal_method = CASE WHEN preferred_withdrawal_method IN ('Bank', 'bank') THEN NULL ELSE preferred_withdrawal_method END,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE telegram_id = ?;
                        """,
                        (tid,),
                    )
            except Exception as exc:
                logger.error("DB delete_user_bank_account failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        logger.info("Bank account deleted for user %s", tid)
        return True, "SUCCESS"

    def get_user_bank_account(self, telegram_id: int) -> Optional[Dict[str, str]]:
        """Returns structured bank account details if configured, else None."""
        methods = self.get_user_payment_methods(telegram_id)
        acct_no = methods.get("bank_account_number") or ""
        holder = methods.get("bank_account_holder") or ""
        b_name = methods.get("bank_name") or ""
        br = methods.get("branch") or methods.get("bank_branch") or ""
        rt = methods.get("routing_number") or methods.get("bank_routing_number") or ""
        if acct_no or (holder and b_name):
            res = {
                "holder_name": holder,
                "bank_account_holder": holder,
                "bank_name": b_name,
                "account_number": acct_no,
                "bank_account_number": acct_no,
            }
            if br:
                res["branch"] = br
                res["bank_branch"] = br
            if rt:
                res["routing_number"] = rt
                res["bank_routing_number"] = rt
            return res
        bank_raw = methods.get("bank") or ""
        if bank_raw and "," in bank_raw:
            parts = [p.strip() for p in bank_raw.split(",")]
            if len(parts) >= 3:
                res = {
                    "bank_name": parts[0],
                    "holder_name": parts[1],
                    "bank_account_holder": parts[1],
                    "account_number": parts[2],
                    "bank_account_number": parts[2],
                }
                if len(parts) >= 4 and parts[3]:
                    res["branch"] = parts[3]
                    res["bank_branch"] = parts[3]
                if len(parts) >= 5 and parts[4]:
                    res["routing_number"] = parts[4]
                    res["bank_routing_number"] = parts[4]
                return res
        elif bank_raw and " - " in bank_raw:
            import re
            m = re.match(r"^(.*?)\s*-\s*(\d+)\s*\((.*?)\)$", bank_raw)
            if m:
                return {
                    "bank_name": m.group(1).strip(),
                    "account_number": m.group(2).strip(),
                    "bank_account_number": m.group(2).strip(),
                    "holder_name": m.group(3).strip(),
                    "bank_account_holder": m.group(3).strip(),
                }
        return None

    def save_user_cellfin_account(
        self,
        telegram_id: int,
        account_name: str,
        mobile_number: str,
    ) -> Tuple[bool, str]:
        """Saves CellFin (IBBL) credentials with cross-layer persistence."""
        import json
        tid = int(telegram_id)
        name = account_name.strip()
        mob = mobile_number.strip()

        if not name or len(name) > 30 or not re.match(r"^[A-Za-z\s]+$", name) or not name.replace(" ", ""):
            return False, "INVALID_CELLFIN_ACCOUNT_NAME: English letters only, max 30 characters."

        clean_mob = re.sub(r"[\s\-]", "", mob)
        if not re.match(r"^01[3-9]\d{8}$", clean_mob):
            return False, "INVALID_CELLFIN_MOBILE_NUMBER: Must be an 11-digit Bangladeshi mobile number starting with 01."
        mob = clean_mob
        cellfin_summary = f"{mob} ({name})"

        # 1. Update in-memory runtime store
        current = self.get_user_payment_methods(tid)
        current["cellfin"] = mob
        current["cellfin_account_name"] = name
        current["cellfin_mobile_number"] = mob
        self._runtime_payment_methods[tid] = dict(current)

        # 2. Firestore persistence
        if self.firestore_repo is not None:
            try:
                if hasattr(self.firestore_repo, "set_user_cellfin_account"):
                    self.firestore_repo.set_user_cellfin_account(tid, name, mob)
                else:
                    self.firestore_repo.set_user_payment_method(tid, "cellfin", mob)
                    self.firestore_repo.set_user_payment_method(tid, "cellfin_account_name", name)
                    self.firestore_repo.set_user_payment_method(tid, "cellfin_mobile_number", mob)
            except Exception as exc:
                masked_mob = f"***{mob[-4:]}" if len(mob) >= 4 else "***"
                logger.error("Firestore save_user_cellfin_account failed for user %s (%s): %s", tid, masked_mob, exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        # 3. SQLite persistence (if db is configured)
        if self.db:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, 'USER', CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP;
                        """,
                        (f"user_methods_{tid}", json.dumps(current)),
                    )
                    conn.execute(
                        """
                        UPDATE users
                        SET default_payment_method = 'CellFin (IBBL)', default_wallet_number = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE telegram_id = ?;
                        """,
                        (cellfin_summary, tid),
                    )
            except Exception as exc:
                logger.error("DB save_user_cellfin_account failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        masked_mob = f"***{mob[-4:]}" if len(mob) >= 4 else "***"
        logger.info("CellFin (IBBL) account successfully saved for user %s: Name=%s, Mob=%s", tid, name, masked_mob)
        self.mark_payment_method_setup_completed(tid)
        return True, "SUCCESS"

    def delete_user_cellfin_account(self, telegram_id: int) -> Tuple[bool, str]:
        """Deletes user's saved CellFin account credentials across all persistence layers."""
        import json
        tid = int(telegram_id)
        current = self.get_user_payment_methods(tid)
        current["cellfin"] = ""
        current["cellfin_account_name"] = ""
        current["cellfin_mobile_number"] = ""
        self._runtime_payment_methods[tid] = dict(current)

        if self.firestore_repo is not None:
            try:
                if hasattr(self.firestore_repo, "delete_user_cellfin_account"):
                    self.firestore_repo.delete_user_cellfin_account(tid)
                else:
                    self.firestore_repo.set_user_payment_method(tid, "cellfin", "")
                    self.firestore_repo.set_user_payment_method(tid, "cellfin_account_name", "")
                    self.firestore_repo.set_user_payment_method(tid, "cellfin_mobile_number", "")
            except Exception as exc:
                logger.error("Firestore delete_user_cellfin_account failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        if self.db:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, 'USER', CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP;
                        """,
                        (f"user_methods_{tid}", json.dumps(current)),
                    )
                    conn.execute(
                        """
                        UPDATE users
                        SET default_payment_method = NULL, default_wallet_number = NULL, updated_at = CURRENT_TIMESTAMP
                        WHERE telegram_id = ? AND (default_payment_method LIKE '%CellFin%' OR default_payment_method = 'CellFin (IBBL)');
                        """,
                        (tid,),
                    )
            except Exception as exc:
                logger.error("DB delete_user_cellfin_account failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        logger.info("CellFin account deleted for user %s", tid)
        return True, "SUCCESS"

    def get_user_cellfin_account(self, telegram_id: int) -> Optional[Dict[str, str]]:
        """Returns structured CellFin account details if configured, else None."""
        methods = self.get_user_payment_methods(telegram_id)
        mob = (methods.get("cellfin_mobile_number") or methods.get("cellfin") or "").strip()
        name = (methods.get("cellfin_account_name") or "").strip()
        if mob in ("Not set", "Not Added"):
            mob = ""
        if name in ("Not set", "Not Added"):
            name = ""
        if mob:
            return {
                "account_name": name,
                "cellfin_account_name": name,
                "mobile_number": mob,
                "cellfin_mobile_number": mob,
            }
        return None

    def update_binance_details(
        self,
        telegram_id: int,
        binance_uid: Optional[str] = None,
        binance_username: Optional[str] = None,
        binance_pay_id: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Saves or updates the user's authentic Binance payment details."""
        tid = int(telegram_id)
        if self.firestore_repo is not None:
            try:
                updates: Dict[str, Any] = {}
                if binance_uid is not None:
                    updates["binance_uid"] = binance_uid.strip() if binance_uid else None
                if binance_username is not None:
                    updates["binance_username"] = binance_username.strip().lstrip("@") if binance_username else None
                if binance_pay_id is not None:
                    updates["binance_pay_id"] = binance_pay_id.strip() if binance_pay_id else None
                if updates:
                    self.firestore_repo.update_user(tid, **updates)
                    if binance_uid:
                        self.firestore_repo.set_user_payment_method(tid, "binance_uid", binance_uid.strip())
                    if binance_username:
                        self.firestore_repo.set_user_payment_method(tid, "binance_username", binance_username.strip().lstrip("@"))
                    if binance_pay_id:
                        self.firestore_repo.set_user_payment_method(tid, "binance_pay_id", binance_pay_id.strip())
                if tid in self._runtime_users:
                    if binance_uid is not None:
                        self._runtime_users[tid]["binance_uid"] = binance_uid.strip() if binance_uid else None
                    if binance_username is not None:
                        self._runtime_users[tid]["binance_username"] = binance_username.strip().lstrip("@") if binance_username else None
                    if binance_pay_id is not None:
                        self._runtime_users[tid]["binance_pay_id"] = binance_pay_id.strip() if binance_pay_id else None
                current = self.get_user_payment_methods(tid)
                if binance_uid is not None:
                    current["binance_uid"] = binance_uid.strip() if binance_uid else ""
                if binance_username is not None:
                    current["binance_username"] = binance_username.strip().lstrip("@") if binance_username else ""
                if binance_pay_id is not None:
                    current["binance_pay_id"] = binance_pay_id.strip() if binance_pay_id else ""
                    current["pay_id"] = binance_pay_id.strip() if binance_pay_id else ""
                self._runtime_payment_methods[tid] = dict(current)
                return True, "SUCCESS"
            except Exception as exc:
                logger.error("Firestore update_binance_details failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"

        if tid in self._runtime_users:
            if binance_uid is not None:
                self._runtime_users[tid]["binance_uid"] = binance_uid.strip() if binance_uid else None
            if binance_username is not None:
                self._runtime_users[tid]["binance_username"] = binance_username.strip().lstrip("@") if binance_username else None
            if binance_pay_id is not None:
                self._runtime_users[tid]["binance_pay_id"] = binance_pay_id.strip() if binance_pay_id else None

        current = self.get_user_payment_methods(tid)
        if binance_uid is not None:
            current["binance_uid"] = binance_uid.strip() if binance_uid else ""
        if binance_username is not None:
            current["binance_username"] = binance_username.strip().lstrip("@") if binance_username else ""
        if binance_pay_id is not None:
            current["binance_pay_id"] = binance_pay_id.strip() if binance_pay_id else ""
            current["pay_id"] = binance_pay_id.strip() if binance_pay_id else ""
        self._runtime_payment_methods[tid] = dict(current)

        if self.db is not None:
            try:
                import json
                with self.db.transaction() as conn:
                    updates = []
                    params = []
                    if binance_uid is not None:
                        updates.append("binance_uid = ?")
                        params.append(binance_uid.strip() if binance_uid else None)
                    if binance_username is not None:
                        updates.append("binance_username = ?")
                        params.append(binance_username.strip().lstrip("@") if binance_username else None)
                    if not updates:
                        return True, "SUCCESS"
                    updates.append("updated_at = CURRENT_TIMESTAMP")
                    params.append(tid)
                    sql = f"UPDATE users SET {', '.join(updates)} WHERE telegram_id = ?;"
                    conn.execute(sql, tuple(params))
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, 'USER', CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP;
                        """,
                        (f"user_methods_{tid}", json.dumps(current)),
                    )
                self.mark_payment_method_setup_completed(tid)
                return True, "SUCCESS"
            except Exception as exc:
                logger.error("DB update_binance_details failed: %s", exc)
                return False, f"PERSISTENCE_ERROR: {exc}"
        self.mark_payment_method_setup_completed(tid)
        return True, "SUCCESS"

    def update_product_balances(
        self,
        telegram_id: int,
        gpc_balance: Optional[int] = None,
        coupon_balance: Optional[int] = None,
        refunded_gpc: Optional[int] = None,
        refunded_coupon: Optional[int] = None,
    ) -> None:
        """Updates user-specific GPC and Coupon product balances."""
        tid = int(telegram_id)
        if self.firestore_repo is not None:
            try:
                fields: Dict[str, Any] = {}
                if gpc_balance is not None:
                    fields["available_gpc"] = max(0, int(gpc_balance))
                if coupon_balance is not None:
                    fields["available_coupon"] = max(0, int(coupon_balance))
                if refunded_gpc is not None:
                    fields["refunded_gpc"] = max(0, int(refunded_gpc))
                if refunded_coupon is not None:
                    fields["refunded_coupon"] = max(0, int(refunded_coupon))
                if fields:
                    self.firestore_repo.update_balances(tid, **fields)
            except Exception as exc:
                logger.warning("Firestore update_product_balances failed: %s", exc)

        if tid in self._runtime_users:
            u = self._runtime_users[tid]
            if gpc_balance is not None:
                u["gpc_balance"] = max(0, int(gpc_balance))
            if coupon_balance is not None:
                u["coupon_balance"] = max(0, int(coupon_balance))
            if refunded_gpc is not None:
                u["refunded_gpc"] = max(0, int(refunded_gpc))
            if refunded_coupon is not None:
                u["refunded_coupon"] = max(0, int(refunded_coupon))

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    updates = []
                    params = []
                    if gpc_balance is not None:
                        updates.append("gpc_balance = ?")
                        params.append(max(0, int(gpc_balance)))
                    if coupon_balance is not None:
                        updates.append("coupon_balance = ?")
                        params.append(max(0, int(coupon_balance)))
                    if refunded_gpc is not None:
                        updates.append("refunded_gpc = ?")
                        params.append(max(0, int(refunded_gpc)))
                    if refunded_coupon is not None:
                        updates.append("refunded_coupon = ?")
                        params.append(max(0, int(refunded_coupon)))
                    if not updates:
                        return
                    updates.append("updated_at = CURRENT_TIMESTAMP")
                    params.append(tid)
                    sql = f"UPDATE users SET {', '.join(updates)} WHERE telegram_id = ?;"
                    conn.execute(sql, tuple(params))
            except Exception:
                pass

    def get_user_product_balances(self, user_id: int) -> Dict[str, Any]:
        """
        Calculates user-specific available and refunded product quantities (GPC and Coupon).
        Combines direct balance records and verified order counts.
        """
        if self.firestore_repo is not None:
            try:
                b = self.firestore_repo.get_user_product_balances(user_id)
                if b:
                    return b
            except Exception:
                pass

        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        """
                        SELECT gpc_balance, coupon_balance, refunded_gpc, refunded_coupon
                        FROM users WHERE id = ?;
                        """,
                        (user_id,),
                    )
                    row = cursor.fetchone()
                    gpc_base = row["gpc_balance"] if (row and "gpc_balance" in row.keys() and row["gpc_balance"] is not None) else 0
                    coupon_base = row["coupon_balance"] if (row and "coupon_balance" in row.keys() and row["coupon_balance"] is not None) else 0
                    ref_gpc_base = row["refunded_gpc"] if (row and "refunded_gpc" in row.keys() and row["refunded_gpc"] is not None) else 0
                    ref_coupon_base = row["refunded_coupon"] if (row and "refunded_coupon" in row.keys() and row["refunded_coupon"] is not None) else 0

                    cursor = conn.execute(
                        """
                        SELECT * FROM orders WHERE user_id = ?;
                        """,
                        (user_id,),
                    )
                    order_rows = cursor.fetchall()

                    has_order_floats = False
                    order_gpc = 0.0
                    order_coupon = 0.0
                    order_ref_gpc = 0.0
                    order_ref_coupon = 0.0

                    for r in order_rows:
                        itype = (r["item_type"] or "").strip().upper() if "item_type" in r.keys() and r["item_type"] else ""
                        pid = (r["product_id"] or "").strip().lower() if "product_id" in r.keys() and r["product_id"] else ""
                        if "list_price" in r.keys() and r["list_price"] is not None:
                            qty = float(r["list_price"])
                            has_order_floats = True
                        elif "exact_list_price" in r.keys() and r["exact_list_price"] is not None:
                            qty = float(r["exact_list_price"])
                            has_order_floats = True
                        elif "rounded_amount" in r.keys() and r["rounded_amount"] is not None:
                            qty = float(r["rounded_amount"])
                            has_order_floats = True
                        else:
                            qty = float(r["quantity"] if ("quantity" in r.keys() and r["quantity"] is not None) else 1)

                        f_status = (r["financial_status"] or "").strip().upper() if "financial_status" in r.keys() and r["financial_status"] else ""
                        s_status = (r["submission_status"] or "").strip().upper() if "submission_status" in r.keys() and r["submission_status"] else ""

                        is_coupon = (itype == "COUPON") or ("coupon" in pid)
                        is_gpc = (itype == "GPC") or ("gpc" in pid)

                        if f_status == "CREDITED" and s_status == "APPROVED":
                            if is_coupon:
                                order_coupon += qty
                            elif is_gpc:
                                order_gpc += qty
                        elif f_status == "REVERSED" or s_status == "REFUNDED":
                            if is_coupon:
                                order_ref_coupon += qty
                            elif is_gpc:
                                order_ref_gpc += qty

                    total_gpc = gpc_base + order_gpc
                    total_coupon = coupon_base + order_coupon
                    total_ref_gpc = ref_gpc_base + order_ref_gpc
                    total_ref_coupon = ref_coupon_base + order_ref_coupon

                    g_val = int(total_gpc) if total_gpc % 1 == 0 else round(total_gpc, 2)
                    c_val = int(total_coupon) if total_coupon % 1 == 0 else round(total_coupon, 2)
                    rg_val = int(total_ref_gpc) if total_ref_gpc % 1 == 0 else round(total_ref_gpc, 2)
                    rc_val = int(total_ref_coupon) if total_ref_coupon % 1 == 0 else round(total_ref_coupon, 2)

                    return {
                        "gpc_balance": g_val,
                        "coupon_balance": c_val,
                        "available_gpc": g_val,
                        "available_coupon": c_val,
                        "refunded_gpc": rg_val,
                        "refunded_coupon": rc_val,
                    }
            except Exception:
                pass

        # In-Memory fallback
        u = self.get_user_by_id(user_id) or {}
        gpc_base = u.get("gpc_balance", 0)
        coupon_base = u.get("coupon_balance", 0)
        ref_gpc_base = u.get("refunded_gpc", 0)
        ref_coupon_base = u.get("refunded_coupon", 0)

        from app.services.order_service import OrderService
        order_gpc = 0.0
        order_coupon = 0.0
        order_ref_gpc = 0.0
        order_ref_coupon = 0.0
        has_order_floats = False

        for o in OrderService._runtime_orders.values():
            if o.get("user_id") == user_id:
                itype = (o.get("item_type") or "").strip().upper()
                pid = (o.get("product_id") or "").strip().lower()
                lp = o.get("list_price")
                if lp is not None:
                    qty = float(lp)
                    has_order_floats = True
                elif o.get("exact_list_price") is not None:
                    qty = float(o.get("exact_list_price"))
                    has_order_floats = True
                elif o.get("rounded_amount") is not None:
                    qty = float(o.get("rounded_amount"))
                    has_order_floats = True
                else:
                    qty = float(o.get("quantity") or 1.0)

                f_status = (o.get("financial_status") or "").strip().upper()
                s_status = (o.get("submission_status") or "").strip().upper()

                is_coupon = (itype == "COUPON") or ("coupon" in pid)
                is_gpc = (itype == "GPC") or ("gpc" in pid)

                if f_status == "CREDITED" and s_status == "APPROVED":
                    if is_coupon:
                        order_coupon += qty
                    elif is_gpc:
                        order_gpc += qty
                elif f_status == "REVERSED" or s_status == "REFUNDED":
                    if is_coupon:
                        order_ref_coupon += qty
                    elif is_gpc:
                        order_ref_gpc += qty

        tot_gpc = float(gpc_base) + order_gpc
        tot_coupon = float(coupon_base) + order_coupon
        tot_ref_gpc = float(ref_gpc_base) + order_ref_gpc
        tot_ref_coupon = float(ref_coupon_base) + order_ref_coupon

        if not has_order_floats and isinstance(gpc_base, int) and isinstance(coupon_base, int):
            return {
                "gpc_balance": max(0, int(tot_gpc)),
                "coupon_balance": max(0, int(tot_coupon)),
                "available_gpc": max(0, int(tot_gpc)),
                "available_coupon": max(0, int(tot_coupon)),
                "refunded_gpc": max(0, int(tot_ref_gpc)),
                "refunded_coupon": max(0, int(tot_ref_coupon)),
            }

        g_val = max(0.0, float(int(tot_gpc)) if tot_gpc % 1 == 0 else round(tot_gpc, 2))
        c_val = max(0.0, float(int(tot_coupon)) if tot_coupon % 1 == 0 else round(tot_coupon, 2))
        rg_val = max(0.0, float(int(tot_ref_gpc)) if tot_ref_gpc % 1 == 0 else round(tot_ref_gpc, 2))
        rc_val = max(0.0, float(int(tot_ref_coupon)) if tot_ref_coupon % 1 == 0 else round(tot_ref_coupon, 2))
        if tot_gpc % 1 == 0:
            g_val = int(g_val)
        if tot_coupon % 1 == 0:
            c_val = int(c_val)
        if tot_ref_gpc % 1 == 0:
            rg_val = int(rg_val)
        if tot_ref_coupon % 1 == 0:
            rc_val = int(rc_val)

        return {
            "gpc_balance": g_val,
            "coupon_balance": c_val,
            "available_gpc": g_val,
            "available_coupon": c_val,
            "refunded_gpc": rg_val,
            "refunded_coupon": rc_val,
        }

    def toggle_notifications(self, telegram_id: int) -> bool:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "SELECT notifications_enabled FROM users WHERE telegram_id = ?;",
                (telegram_id,),
            )
            row = cursor.fetchone()
            new_state = 0 if (row and row["notifications_enabled"] == 1) else 1
            conn.execute(
                "UPDATE users SET notifications_enabled = ?, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?;",
                (new_state, telegram_id),
            )
            return bool(new_state)

    def set_account_status(self, telegram_id: Any, status: str) -> bool:
        norm_status = str(status or "").strip().upper()
        if norm_status not in ("ACTIVE", "SUSPENDED", "BLOCKED", "TRUSTED"):
            return False
        raw_t = str(telegram_id).strip()
        tid: Any = int(raw_t) if raw_t.lstrip("-").isdigit() else raw_t
        is_blk = norm_status in ("SUSPENDED", "BLOCKED")
        updated = False
        if self.firestore_repo is not None:
            self.firestore_repo.update_user(
                tid,
                account_status=norm_status,
                status=norm_status,
                is_blocked=is_blk,
            )
            updated = True
        if self.db is not None and isinstance(tid, int):
            try:
                with self.db.transaction() as conn:
                    cursor = conn.execute(
                        "UPDATE users SET account_status = ?, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?;",
                        (norm_status, tid),
                    )
                    updated = updated or (cursor.rowcount > 0)
            except Exception as exc:
                logger.warning("DB set_account_status fallback to in-memory: %s", exc)
        if tid in self._runtime_users:
            self._runtime_users[tid]["account_status"] = norm_status
            self._runtime_users[tid]["status"] = norm_status
            self._runtime_users[tid]["is_blocked"] = is_blk
            updated = True
        for u in self._runtime_users_by_id.values():
            if u.get("telegram_id") == tid:
                u["account_status"] = norm_status
                u["status"] = norm_status
                u["is_blocked"] = is_blk
                updated = True
        return updated

    @staticmethod
    def is_account_suspended(profile: Optional[Dict[str, Any]]) -> bool:
        """Returns True strictly when an account profile carries account_status == 'SUSPENDED'."""
        if not profile or not isinstance(profile, dict):
            return False
        return str(profile.get("account_status") or "").strip().upper() == "SUSPENDED"

    def list_users(self, limit: int = 50) -> List[Dict[str, Any]]:
        if self.firestore_repo is not None:
            try:
                users = self.firestore_repo.list_users(limit=limit)
                if users:
                    return users
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT * FROM users ORDER BY created_at DESC LIMIT ?;",
                        (limit,),
                    )
                    return [dict(r) for r in cursor.fetchall()]
            except Exception:
                pass
        return list(self._runtime_users.values())[:limit]

    def count_referrals(self, telegram_id: int) -> int:
        tid = int(telegram_id)
        if self.firestore_repo is not None:
            try:
                return self.firestore_repo.count_referrals(tid)
            except Exception:
                pass
        if self.db is not None:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.execute(
                        "SELECT COUNT(*) as cnt FROM users WHERE referred_by = ?;",
                        (tid,),
                    )
                    row = cursor.fetchone()
                    return int(row["cnt"]) if row else 0
            except Exception:
                pass
        return sum(1 for u in self._runtime_users.values() if u.get("referred_by") == tid)


def is_user_suspended(
    user_id: int,
    db: Optional[Any] = None,
    firestore_repo: Optional[Any] = None,
) -> bool:
    """Shared safe check determining whether `user_id` is currently SUSPENDED."""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False

    if firestore_repo is not None:
        try:
            u = firestore_repo.get_user_by_id(uid)
            if UserService.is_account_suspended(u):
                return True
            if u is not None:
                return False
        except Exception as exc:
            logger.warning("Firestore suspension check error for user %s: %s", uid, type(exc).__name__)

    if db is not None:
        try:
            with db.get_connection() as conn:
                row = conn.execute(
                    "SELECT account_status FROM users WHERE id = ? OR telegram_id = ? LIMIT 1;",
                    (uid, uid),
                ).fetchone()
                if row is not None:
                    return str(row["account_status"] or "").strip().upper() == "SUSPENDED"
        except Exception:
            pass

    rt = UserService._runtime_users_by_id.get(uid) or UserService._runtime_users.get(uid)
    return UserService.is_account_suspended(rt)

