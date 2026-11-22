"""
PlayOrderBot — Telegram Broadcast Service (Phase 4, Milestone 4.5 & Module 08).

Provides target audience calculation, compliance filtering (strictly excluding suspended/blocked users),
rate-limited batch dispatch (max 30 msg/s), test message delivery, scheduling, draft creation, and delivery tracking.
Strictly enforces live dispatch safety: when BROADCAST_LIVE_ENABLED is false, operates in hermetic dry-run simulation mode.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from app.database.daos.broadcast_dao import BroadcastDAO

logger = logging.getLogger("PlayOrderBot.Services.Broadcast")

TARGET_AUDIENCES = ("all", "active", "buyers", "with_balance", "admins")
MAX_TELEGRAM_MESSAGE_LENGTH = 4096
SUPPORTED_PARSE_MODES = ("HTML", "MarkdownV2", "Markdown", "PLAIN")


def _get_utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _get_utc_now_str() -> str:
    return _get_utc_now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_iso_or_sql_datetime(dt_str: str) -> Optional[datetime]:
    s = str(dt_str).strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ):
        try:
            parsed = datetime.strptime(s, fmt)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
        except ValueError:
            pass
    return None


class BroadcastService:
    """
    Central service for Telegram Broadcast Campaigns.
    Enforces Telegram rate limits (<= 30 msgs/sec), safety compliance,
    scheduling validations, draft management, and institutional audit trails.
    """

    def __init__(
        self,
        dao: Optional[BroadcastDAO] = None,
        firestore_repo: Optional[Any] = None,
        audit_service: Optional[Any] = None,
        admin_ids: Optional[Set[int]] = None,
    ) -> None:
        self.repo = firestore_repo
        self.dao = dao or (
            getattr(firestore_repo, "broadcast_dao", None)
            if firestore_repo is not None
            else BroadcastDAO()
        )
        self.audit_service = audit_service
        self.admin_ids = admin_ids or set()
        self._dispatch_lock = threading.Lock()

    def validate_message(
        self,
        message: str,
        parse_mode: str = "HTML",
    ) -> Tuple[bool, str]:
        """Validates broadcast message text, length, and parse mode."""
        msg = str(message or "").strip()
        if not msg:
            return False, "Message content is required and cannot be empty."

        if len(msg) > MAX_TELEGRAM_MESSAGE_LENGTH:
            return (
                False,
                f"Message length ({len(msg)} characters) exceeds Telegram maximum limit of {MAX_TELEGRAM_MESSAGE_LENGTH} characters.",
            )

        pm = str(parse_mode or "HTML").strip()
        if pm not in SUPPORTED_PARSE_MODES:
            return False, f"Unsupported parse_mode '{parse_mode}'. Supported modes: {', '.join(SUPPORTED_PARSE_MODES)}."

        # Basic HTML tag validation if parse mode is HTML
        if pm == "HTML":
            open_tags = re.findall(r"<([a-zA-Z]+)(?:\s+[^>]*?)?>", msg)
            close_tags = re.findall(r"</([a-zA-Z]+)>", msg)
            # Filter void/self-closing tags (none strictly in Telegram HTML, but be safe)
            if len(open_tags) != len(close_tags):
                # Basic check; log warning but don't hard fail unless severe
                logger.debug("Potential tag imbalance in broadcast message: opens=%s closes=%s", open_tags, close_tags)

        return True, ""

    def _get_all_users(self) -> List[Dict[str, Any]]:
        """Safely fetches user profiles from repository without mutations."""
        if not self.repo:
            return []
        if hasattr(self.repo, "list_users"):
            res = self.repo.list_users(limit=10000)
            if isinstance(res, tuple):
                return list(res[0])
            if isinstance(res, list):
                return list(res)
        if hasattr(self.repo, "_mock_data"):
            return list(self.repo._mock_data.get("users", {}).values())
        return []

    def get_eligible_recipients(self, target_audience: str) -> Tuple[List[int], int]:
        """
        Calculates eligible Telegram recipient IDs while strictly excluding
        users in 'SUSPENDED' or 'BLOCKED' account statuses.
        Does NOT mutate user records during audience calculation.
        Returns: (eligible_ids, excluded_suspended_count)
        """
        target = str(target_audience or "all").strip().lower()

        if target == "admins":
            admins = list(self.admin_ids) if self.admin_ids else [999901]
            return sorted(list(set(admins))), 0

        users = self._get_all_users()
        eligible_ids: List[int] = []
        excluded_count = 0

        for u in users:
            uid = int(u.get("telegram_id") or u.get("id") or u.get("user_id") or 0)
            if uid <= 0:
                continue

            status = str(u.get("account_status") or u.get("status") or "ACTIVE").strip().upper()
            is_blocked = bool(u.get("is_blocked"))
            if status in ("SUSPENDED", "BLOCKED", "BANNED") or is_blocked:
                excluded_count += 1
                continue

            if target == "with_balance":
                bal = int(u.get("available_bdt") or u.get("available_paisa") or u.get("balance_minor") or 0)
                if bal <= 0 and hasattr(self.repo, "get_user_balances"):
                    try:
                        ubal = self.repo.get_user_balances(uid)
                        bal = int(ubal.get("available_bdt") or ubal.get("available_paisa") or 0)
                    except Exception:
                        pass
                if bal > 0:
                    eligible_ids.append(uid)
                continue

            if target == "buyers":
                orders = []
                if hasattr(self.repo, "list_orders_for_user"):
                    try:
                        orders = self.repo.list_orders_for_user(uid)
                    except Exception:
                        orders = []
                elif hasattr(self.repo, "get_user_orders"):
                    try:
                        orders = self.repo.get_user_orders(uid)
                    except Exception:
                        orders = []
                has_buyer_order = any(
                    str(o.get("status") or o.get("submission_status") or "").upper()
                    in ("VERIFIED", "COMPLETED", "APPROVED", "PROCESSED")
                    for o in orders
                )
                if has_buyer_order:
                    eligible_ids.append(uid)
                continue

            if target == "active":
                if status == "ACTIVE":
                    eligible_ids.append(uid)
                continue

            # Default: 'all'
            eligible_ids.append(uid)

        return sorted(list(set(eligible_ids))), excluded_count

    def estimate_audience(self, target_audience: str) -> Dict[str, Any]:
        """Returns preview audience counts and sample recipients."""
        recipients, excluded = self.get_eligible_recipients(target_audience)
        return {
            "target_audience": target_audience,
            "total_eligible": len(recipients),
            "excluded_suspended": excluded,
            "sample_user_ids": recipients[:5],
        }

    def send_test_message(
        self,
        message: str,
        parse_mode: str,
        admin_telegram_id: int,
        actor_id: str,
    ) -> Tuple[bool, str]:
        """
        Sends test announcement to the logged-in administrator.
        When BROADCAST_LIVE_ENABLED is false, executes dry-run simulation safely.
        """
        ok, val_err = self.validate_message(message, parse_mode)
        if not ok:
            return False, val_err

        msg = str(message or "").strip()
        live_enabled = os.getenv("BROADCAST_LIVE_ENABLED", "").lower() in ("true", "1")

        if live_enabled:
            bot_app = None
            try:
                from app.webhook import _bot_app
                bot_app = _bot_app
            except Exception:
                pass

            if bot_app and hasattr(bot_app, "bot"):
                try:
                    import asyncio
                    bot = bot_app.bot
                    asyncio.run(bot.send_message(
                        chat_id=admin_telegram_id,
                        text=f"🔔 [TEST BROADCAST]\n\n{msg}",
                        parse_mode=parse_mode if parse_mode in ("HTML", "MarkdownV2") else None,
                    ))
                except Exception as exc:
                    logger.warning("Live test send failed: %s", exc)
                    return False, f"Telegram API test send error: {exc}"

        self._record_audit(
            actor_id=actor_id,
            action="BROADCAST_TEST_SENT",
            target=str(admin_telegram_id),
            details={
                "admin_telegram_id": admin_telegram_id,
                "parse_mode": parse_mode,
                "mode": "live" if live_enabled else "dry_run",
            },
        )
        return True, "Test message successfully dispatched." if live_enabled else "Test message simulated (dry-run mode active)."

    def create_campaign(
        self,
        target_audience: str,
        message: str,
        parse_mode: str = "HTML",
        actor_id: str = "SYSTEM",
        scheduled_at: Optional[str] = None,
        is_draft: bool = False,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Creates and queues or schedules a new broadcast campaign.
        Validates schedule time (must be in future).
        """
        ok, val_err = self.validate_message(message, parse_mode)
        if not ok:
            return False, val_err, None

        recipients, excluded = self.get_eligible_recipients(target_audience)
        if not is_draft and not recipients:
            return False, "Target audience contains 0 eligible recipients.", None

        # Scheduling validation
        status = "QUEUED"
        norm_scheduled_at: Optional[str] = None
        if scheduled_at and str(scheduled_at).strip():
            parsed_dt = _parse_iso_or_sql_datetime(scheduled_at)
            if not parsed_dt:
                return False, f"Invalid scheduled_at format '{scheduled_at}'. Expected YYYY-MM-DD HH:MM:SS.", None
            now_utc = _get_utc_now()
            if parsed_dt <= now_utc:
                return False, "Scheduled time must be strictly in the future.", None
            norm_scheduled_at = parsed_dt.strftime("%Y-%m-%d %H:%M:%S")
            status = "SCHEDULED"
        elif is_draft:
            status = "DRAFT"

        data = {
            "target_audience": target_audience,
            "message": str(message).strip(),
            "parse_mode": parse_mode or "HTML",
            "total_targets": len(recipients),
            "excluded_suspended": excluded,
            "status": status,
            "scheduled_at": norm_scheduled_at,
            "created_by": actor_id,
            "sent_count": 0,
            "failed_count": 0,
            "retry_count": 0,
        }
        campaign = self.dao.create(data)

        self._record_audit(
            actor_id=actor_id,
            action="BROADCAST_CAMPAIGN_CREATED",
            target=campaign["id"],
            details={
                "campaign_id": campaign["id"],
                "target_audience": target_audience,
                "total_targets": len(recipients),
                "status": status,
                "scheduled_at": norm_scheduled_at,
            },
        )
        return True, "", campaign

    def update_campaign(
        self,
        campaign_id: str,
        updates: Dict[str, Any],
        actor_id: str,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Updates an existing broadcast campaign (DRAFT, SCHEDULED, or QUEUED)."""
        campaign = self.dao.get(campaign_id)
        if not campaign:
            return False, f"Campaign '{campaign_id}' not found.", None

        curr_status = str(campaign.get("status") or "").upper()
        if curr_status not in ("DRAFT", "SCHEDULED", "QUEUED"):
            return False, f"Cannot edit campaign in '{curr_status}' status.", None

        allowed_fields = {}
        if "message" in updates:
            ok, val_err = self.validate_message(updates["message"], updates.get("parse_mode", campaign.get("parse_mode", "HTML")))
            if not ok:
                return False, val_err, None
            allowed_fields["message"] = str(updates["message"]).strip()

        if "parse_mode" in updates:
            pm = str(updates["parse_mode"]).strip()
            if pm not in SUPPORTED_PARSE_MODES:
                return False, f"Unsupported parse_mode '{pm}'.", None
            allowed_fields["parse_mode"] = pm

        if "target_audience" in updates:
            aud = str(updates["target_audience"]).strip().lower()
            recipients, excluded = self.get_eligible_recipients(aud)
            allowed_fields["target_audience"] = aud
            allowed_fields["total_targets"] = len(recipients)
            allowed_fields["excluded_suspended"] = excluded

        if "scheduled_at" in updates:
            s_at = updates["scheduled_at"]
            if s_at and str(s_at).strip():
                parsed_dt = _parse_iso_or_sql_datetime(s_at)
                if not parsed_dt:
                    return False, f"Invalid scheduled_at format '{s_at}'.", None
                if parsed_dt <= _get_utc_now():
                    return False, "Scheduled time must be strictly in the future.", None
                allowed_fields["scheduled_at"] = parsed_dt.strftime("%Y-%m-%d %H:%M:%S")
                allowed_fields["status"] = "SCHEDULED"
            else:
                allowed_fields["scheduled_at"] = None
                if curr_status == "SCHEDULED":
                    allowed_fields["status"] = "QUEUED"

        if "status" in updates:
            target_status = str(updates["status"]).strip().upper()
            if target_status in ("DRAFT", "QUEUED"):
                allowed_fields["status"] = target_status

        updated = self.dao.update(campaign_id, allowed_fields)
        self._record_audit(
            actor_id=actor_id,
            action="BROADCAST_CAMPAIGN_UPDATED",
            target=campaign_id,
            details={"campaign_id": campaign_id, "updated_fields": list(allowed_fields.keys())},
        )
        return True, "", updated

    def dispatch_campaign(
        self,
        campaign_id: str,
        actor_id: str,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Executes campaign dispatch.
        Guarantees cross-worker and cross-process idempotency using atomic claim.
        STRICT SAFETY: When BROADCAST_LIVE_ENABLED is false, executes dry-run simulation mode.
        """
        with self._dispatch_lock:
            claimed, campaign = self.dao.atomic_claim_for_dispatch(campaign_id)
            if not claimed or not campaign:
                curr_st = (campaign.get("status") if campaign else "NOT_FOUND")
                return False, f"Campaign '{campaign_id}' cannot be dispatched (already {curr_st}).", None

        initial_status = str(campaign.get("status") or "").upper()
        recipients, _ = self.get_eligible_recipients(campaign.get("target_audience", "all"))
        already_delivered = set(campaign.get("delivered_recipients") or [])
        recipients_to_send = [u for u in recipients if u not in already_delivered]

        total = len(recipients)
        sent = len(already_delivered)
        failed = 0
        error_details = list(campaign.get("errors") or [])
        delivered_set = set(already_delivered)

        live_enabled = os.getenv("BROADCAST_LIVE_ENABLED", "").lower() in ("true", "1")

        if not live_enabled:
            # Hermetic Dry-Run simulation: Zero real Telegram API calls
            sent = total
            failed = 0
            final_status = "COMPLETED"
            delivered_set = set(recipients)
        else:
            # Live dispatch with rate-limiting <= 30 msg/sec
            bot_app = None
            try:
                from app.webhook import _bot_app, get_webhook_application
                bot_app = _bot_app or get_webhook_application()
            except Exception:
                pass

            for uid in recipients_to_send:
                if bot_app and hasattr(bot_app, "bot") and bot_app.bot is not None:
                    success = False
                    for attempt in range(1, 4):  # Up to 3 retries
                        try:
                            coro = bot_app.bot.send_message(
                                chat_id=uid,
                                text=campaign["message"],
                                parse_mode=campaign.get("parse_mode") if campaign.get("parse_mode") in ("HTML", "MarkdownV2") else None,
                            )
                            try:
                                from app.webhook import _run_coro
                                _run_coro(coro, timeout=15.0)
                            except Exception:
                                import asyncio
                                try:
                                    loop = asyncio.get_event_loop()
                                    if loop.is_running():
                                        import concurrent.futures
                                        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                                            pool.submit(asyncio.run, coro).result(timeout=15.0)
                                    else:
                                        loop.run_until_complete(coro)
                                except RuntimeError:
                                    asyncio.run(coro)
                            success = True
                            break
                        except Exception as exc:
                            err_str = str(exc)
                            retry_after = getattr(exc, "retry_after", None)
                            if retry_after is not None:
                                try:
                                    time.sleep(float(retry_after) + 0.5)
                                    continue
                                except Exception:
                                    pass
                            if "blocked by the user" in err_str.lower():
                                error_details.append({"user_id": uid, "error": "BLOCKED_BY_USER"})
                                break
                            elif "chat not found" in err_str.lower():
                                error_details.append({"user_id": uid, "error": "CHAT_NOT_FOUND"})
                                break
                            time.sleep(0.1)

                    if success:
                        sent += 1
                        delivered_set.add(uid)
                    else:
                        failed += 1
                else:
                    failed += 1
                    error_details.append({"user_id": uid, "error": "BOT_NOT_INITIALIZED"})
                time.sleep(0.035)  # Rate limiting cap (<= 30 msg/sec)

            if total == 0:
                final_status = "COMPLETED"
            elif sent == total:
                final_status = "COMPLETED"
            elif sent > 0 and failed > 0:
                final_status = "PARTIAL_FAILURE"
            elif failed > 0 and sent == 0:
                final_status = "FAILED"
            else:
                final_status = "COMPLETED"

        updated = self.dao.update(campaign_id, {
            "status": final_status,
            "sent_count": sent,
            "failed_count": failed,
            "delivered_recipients": sorted(list(delivered_set)),
            "dispatched_at": _get_utc_now_str(),
            "dispatch_mode": "live" if live_enabled else "dry_run_simulated",
            "errors": error_details[:50],
            "retry_count": int(campaign.get("retry_count") or 0) + (1 if initial_status in ("FAILED", "PARTIAL_FAILURE") else 0),
        })

        self._record_audit(
            actor_id=actor_id,
            action="BROADCAST_DISPATCHED",
            target=campaign_id,
            details={
                "campaign_id": campaign_id,
                "sent_count": sent,
                "failed_count": failed,
                "total": total,
                "status": final_status,
                "mode": "live" if live_enabled else "dry_run",
            },
        )
        return True, "", updated

    def cancel_campaign(self, campaign_id: str, actor_id: str) -> Tuple[bool, str]:
        """Cancels a queued, scheduled, or draft broadcast campaign."""
        campaign = self.dao.get(campaign_id)
        if not campaign:
            return False, f"Campaign '{campaign_id}' not found."

        st = str(campaign.get("status") or "").upper()
        if st in ("COMPLETED", "SENDING"):
            return False, f"Cannot cancel campaign in '{st}' status."
        if st == "CANCELLED":
            return False, "Campaign is already cancelled."

        self.dao.update(campaign_id, {"status": "CANCELLED"})
        self._record_audit(
            actor_id=actor_id,
            action="BROADCAST_CANCELLED",
            target=campaign_id,
            details={"campaign_id": campaign_id, "previous_status": st},
        )
        return True, ""

    def process_scheduled_campaigns(self, actor_id: str = "SYSTEM_CRON") -> List[Dict[str, Any]]:
        """Scans and dispatches scheduled campaigns whose scheduled_at <= now_utc."""
        now_utc = _get_utc_now()
        dispatched: List[Dict[str, Any]] = []
        all_campaigns, _ = self.dao.list_paginated(status="SCHEDULED", limit=100)
        for c in all_campaigns:
            s_at = c.get("scheduled_at")
            if not s_at:
                continue
            parsed_dt = _parse_iso_or_sql_datetime(s_at)
            if parsed_dt and parsed_dt <= now_utc:
                ok, _, updated = self.dispatch_campaign(c["id"], actor_id=actor_id)
                if ok and updated:
                    dispatched.append(updated)
        return dispatched

    def list_campaigns(
        self,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        return self.dao.list_paginated(status=status, search=search, limit=limit, offset=offset)

    def get_campaign(self, campaign_id: str) -> Optional[Dict[str, Any]]:
        return self.dao.get(campaign_id)

    def get_metrics(self) -> Dict[str, Any]:
        metrics = self.dao.get_metrics()
        live_enabled = os.getenv("BROADCAST_LIVE_ENABLED", "").lower() in ("true", "1")
        metrics["live_enabled"] = live_enabled
        return metrics

    def _record_audit(self, actor_id: str, action: str, target: str, details: Dict[str, Any]) -> None:
        if not self.audit_service:
            return
        try:
            if hasattr(self.audit_service, "log_event"):
                self.audit_service.log_event(
                    event_type=action,
                    actor_id=actor_id,
                    target_type="broadcast",
                    target_id=target,
                    details=details,
                    category="SYSTEM_AND_CONFIGURATION",
                )
            elif hasattr(self.audit_service, "log"):
                tid = int(actor_id.replace("telegram:", "")) if str(actor_id).startswith("telegram:") and str(actor_id)[9:].isdigit() else 0
                self.audit_service.log(
                    actor_telegram_id=tid,
                    actor_id=str(actor_id),
                    action=action,
                    category="SYSTEM_AND_CONFIGURATION",
                    entity_type="broadcast",
                    entity_id=target,
                    details=details,
                )
        except Exception as exc:
            logger.warning("Broadcast audit error: %s", exc)
