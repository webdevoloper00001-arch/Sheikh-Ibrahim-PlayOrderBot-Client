"""
Reusable Video Tutorial Service for PlayOrderBot.

Delivers official video tutorials:
1. Dynamic Admin-managed video tutorials (create, edit, reorder, enable/disable, soft-delete)
   persisted durably in storage (`video_tutorials` collection & settings mirror) with instant
   cache invalidation so updates appear immediately in the Telegram bot's Help / Video Tutorial flow.
2. Immediately following successful channel membership verification with a warm welcome caption.
3. On-demand under Help & FAQ with navigation back to Help.

Optimized for Telegram file_id reuse & URL delivery:
- If a tutorial has a Telegram `file_id`, delivers instantaneously via `bot.send_video`.
- If a tutorial has a `video_url`, delivers direct video links via `bot.send_video` with graceful
  rich-message + Watch Video URL button fallback for web/YouTube/Drive/Telegram links.
- Preserves legacy single-video `file_id` / local file path fallback when no dynamic tutorials
  are configured.
- Zero Data Deletion Policy: removing a tutorial sets `is_deleted=True, is_active=False` rather
  than physically deleting database rows or documents.
"""

from __future__ import annotations

from datetime import datetime, timezone
import inspect
import json
import logging
import os
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.localization.messages import get_message

logger = logging.getLogger("PlayOrderBot.Services.TutorialService")

TUTORIAL_VIDEO_SETTING_KEY = "tutorial_video_file_id"
TUTORIAL_VIDEO_PATH_KEY = "tutorial_video_path"
VIDEO_TUTORIALS_COLLECTION = "video_tutorials"
VIDEO_TUTORIALS_SETTINGS_KEY = "video_tutorials_json"


def _utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _get_bot_name() -> str:
    try:
        from config import get_bot_display_name
        return get_bot_display_name()
    except Exception:
        return "PlayOrderBot"


def _normalize_tutorial(raw: Dict[str, Any], doc_id: Optional[str] = None) -> Dict[str, Any]:
    tid = str(raw.get("id") or doc_id or "").strip()
    title = str(raw.get("title") or "").strip()
    video_url = str(raw.get("video_url") or raw.get("url") or "").strip()
    file_id = str(raw.get("file_id") or raw.get("telegram_file_id") or "").strip()
    description = str(raw.get("description") or "").strip()
    try:
        display_order = int(raw.get("display_order", 1))
    except (ValueError, TypeError):
        display_order = 1
    is_active = bool(raw.get("is_active", True))
    is_deleted = bool(raw.get("is_deleted", False))
    if is_deleted:
        is_active = False

    return {
        "id": tid,
        "title": title,
        "description": description,
        "video_url": video_url,
        "file_id": file_id,
        "display_order": display_order,
        "is_active": is_active,
        "is_deleted": is_deleted,
        "created_at": str(raw.get("created_at") or _utc_now_str()),
        "updated_at": str(raw.get("updated_at") or _utc_now_str()),
        "created_by": str(raw.get("created_by") or "ADMIN"),
        "updated_by": str(raw.get("updated_by") or "ADMIN"),
        **({"deleted_at": str(raw["deleted_at"])} if raw.get("deleted_at") else {}),
    }


def _is_direct_video_url(url: str) -> bool:
    low = (url or "").strip().lower().split("?", 1)[0]
    return low.endswith((".mp4", ".mov", ".webm", ".m4v"))


class TutorialService:
    """Authoritative Video Tutorial delivery and Admin-managed catalog service."""

    _runtime_file_id: Optional[str] = None
    _runtime_video_path: Optional[str] = None
    _runtime_tutorials: Dict[str, Dict[str, Any]] = {}
    _cache_version: int = 1

    @classmethod
    def invalidate_cache(cls) -> None:
        cls._cache_version += 1

    @classmethod
    def reset_runtime_tutorials(cls) -> None:
        cls._runtime_tutorials.clear()
        cls._cache_version += 1

    def __init__(
        self,
        settings_service: Optional[Any] = None,
        firestore_repo: Optional[Any] = None,
        config: Optional[Any] = None,
        audit_service: Optional[Any] = None,
    ) -> None:
        self.settings_service = settings_service
        self.firestore_repo = firestore_repo
        self.config = config
        self.audit_service = audit_service

    # -------------------------------------------------------------------------
    # PERSISTENT VIDEO TUTORIALS CATALOG (CRUD + SOFT DELETE)
    # -------------------------------------------------------------------------

    def _get_collection_name(self) -> str:
        if self.firestore_repo and hasattr(self.firestore_repo, "get_collection_name"):
            try:
                return self.firestore_repo.get_collection_name(VIDEO_TUTORIALS_COLLECTION)
            except Exception:
                pass
        return VIDEO_TUTORIALS_COLLECTION

    def _load_all_raw_tutorials(self) -> Dict[str, Dict[str, Any]]:
        """Loads all tutorial documents (including soft-deleted) from authoritative store."""
        records: Dict[str, Dict[str, Any]] = {}

        if self.firestore_repo is not None:
            # 1. Live Firestore / SQLite client
            if not getattr(self.firestore_repo, "use_mock", False) and getattr(self.firestore_repo, "client", None) is not None:
                try:
                    col_ref = self.firestore_repo.client.collection(self._get_collection_name())
                    for doc in col_ref.stream():
                        data = doc.to_dict() or {}
                        norm = _normalize_tutorial(data, doc_id=doc.id)
                        if norm["id"]:
                            records[norm["id"]] = norm
                    return records
                except Exception as exc:
                    logger.warning("Failed reading video_tutorials from client: %s", exc)

            # 2. Mock / AutoPersistCollection storage
            mock_data = getattr(self.firestore_repo, "_mock_data", None)
            if isinstance(mock_data, dict):
                col = mock_data.get(VIDEO_TUTORIALS_COLLECTION)
                if col is None:
                    col = mock_data.get(self._get_collection_name())
                if isinstance(col, dict):
                    for doc_id, data in col.items():
                        if isinstance(data, dict):
                            norm = _normalize_tutorial(data, doc_id=str(doc_id))
                            if norm["id"]:
                                records[norm["id"]] = norm
                    return records

        # 3. SettingsService JSON fallback
        if self.settings_service is not None:
            try:
                raw_json = self.settings_service.get(VIDEO_TUTORIALS_SETTINGS_KEY, "")
                if raw_json and str(raw_json).strip():
                    parsed = json.loads(str(raw_json))
                    if isinstance(parsed, list):
                        for item in parsed:
                            if isinstance(item, dict):
                                norm = _normalize_tutorial(item)
                                if norm["id"]:
                                    records[norm["id"]] = norm
                        return records
            except Exception as exc:
                logger.warning("Failed parsing video_tutorials_json setting: %s", exc)

        # 4. In-memory runtime store (only when no repo/settings store is attached)
        for doc_id, data in TutorialService._runtime_tutorials.items():
            norm = _normalize_tutorial(data, doc_id=doc_id)
            if norm["id"]:
                records[norm["id"]] = norm
        return records

    def _persist_tutorial(self, record: Dict[str, Any]) -> Dict[str, Any]:
        """Persists a single tutorial document durably and mirrors to settings when available."""
        norm = _normalize_tutorial(record)
        tid = norm["id"]

        if self.firestore_repo is not None:
            if not getattr(self.firestore_repo, "use_mock", False) and getattr(self.firestore_repo, "client", None) is not None:
                try:
                    col_ref = self.firestore_repo.client.collection(self._get_collection_name())
                    col_ref.document(tid).set(norm, merge=True)
                except Exception as exc:
                    logger.error("Failed persisting tutorial %s to client: %s", tid, exc)
                    raise
            else:
                mock_data = getattr(self.firestore_repo, "_mock_data", None)
                if isinstance(mock_data, dict):
                    if VIDEO_TUTORIALS_COLLECTION not in mock_data or not isinstance(mock_data[VIDEO_TUTORIALS_COLLECTION], dict):
                        mock_data[VIDEO_TUTORIALS_COLLECTION] = {}
                    mock_data[VIDEO_TUTORIALS_COLLECTION][tid] = dict(norm)
        else:
            TutorialService._runtime_tutorials[tid] = dict(norm)

        # Mirror snapshot to settings_service if attached
        if self.settings_service is not None:
            try:
                all_recs = self._load_all_raw_tutorials()
                all_recs[tid] = dict(norm)
                serialized = json.dumps(list(all_recs.values()))
                self.settings_service.set(
                    key=VIDEO_TUTORIALS_SETTINGS_KEY,
                    value=serialized,
                    updated_by=norm.get("updated_by", "ADMIN"),
                    reason=f"Synced video tutorial {tid}",
                )
            except Exception as exc:
                logger.debug("Non-fatal settings mirror skip for video_tutorials: %s", exc)

        TutorialService.invalidate_cache()
        return dict(norm)

    def _record_audit(self, actor_id: str, action: str, target: str, details: Dict[str, Any]) -> None:
        if self.audit_service is not None and hasattr(self.audit_service, "log_action"):
            try:
                self.audit_service.log_action(
                    actor_id=str(actor_id),
                    action=action,
                    target=target,
                    details=details,
                )
            except Exception:
                pass

    @staticmethod
    def validate_tutorial_payload(
        payload: Dict[str, Any],
        is_update: bool = False,
        existing: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        cleaned: Dict[str, Any] = {}

        if not is_update or "title" in payload:
            title = str(payload.get("title") or "").strip()
            if len(title) < 2:
                return False, "Tutorial title must be at least 2 characters.", {}
            if len(title) > 120:
                return False, "Tutorial title must not exceed 120 characters.", {}
            cleaned["title"] = title

        if "description" in payload or not is_update:
            desc = str(payload.get("description") or "").strip()
            if len(desc) > 800:
                return False, "Tutorial description must not exceed 800 characters.", {}
            cleaned["description"] = desc

        if "video_url" in payload or "url" in payload or not is_update:
            raw_url = payload.get("video_url") if "video_url" in payload else payload.get("url", "")
            video_url = str(raw_url or "").strip()
            if video_url and not (video_url.startswith("http://") or video_url.startswith("https://")):
                return False, "Video URL must start with http:// or https://.", {}
            cleaned["video_url"] = video_url

        if "file_id" in payload or "telegram_file_id" in payload or not is_update:
            raw_fid = payload.get("file_id") if "file_id" in payload else payload.get("telegram_file_id", "")
            file_id = str(raw_fid or "").strip()
            cleaned["file_id"] = file_id

        eff_url = cleaned.get("video_url") if "video_url" in cleaned else (existing.get("video_url", "") if existing else "")
        eff_fid = cleaned.get("file_id") if "file_id" in cleaned else (existing.get("file_id", "") if existing else "")
        if not eff_url and not eff_fid:
            return False, "Please provide either a Video URL or a Telegram Video File ID.", {}

        if "display_order" in payload and payload.get("display_order") is not None and str(payload.get("display_order")).strip() != "":
            try:
                order_val = int(payload["display_order"])
                if order_val < 0:
                    return False, "Display order must be a non-negative integer.", {}
                cleaned["display_order"] = order_val
            except (ValueError, TypeError):
                return False, "Display order must be a valid integer.", {}

        if "is_active" in payload:
            raw_active = payload.get("is_active")
            if isinstance(raw_active, str):
                cleaned["is_active"] = raw_active.strip().lower() in ("true", "1", "yes", "active")
            else:
                cleaned["is_active"] = bool(raw_active)

        return True, "", cleaned

    def list_tutorials(self, active_only: bool = False, include_deleted: bool = False) -> List[Dict[str, Any]]:
        """Returns sorted list of persisted video tutorials."""
        all_map = self._load_all_raw_tutorials()
        items = list(all_map.values())
        if not include_deleted:
            items = [t for t in items if not t.get("is_deleted", False)]
        if active_only:
            items = [t for t in items if t.get("is_active", True) and not t.get("is_deleted", False)]
        items.sort(key=lambda t: (int(t.get("display_order", 9999)), str(t.get("created_at", "")), str(t.get("id", ""))))
        return items

    def get_tutorial(self, tutorial_id: str, include_deleted: bool = False) -> Optional[Dict[str, Any]]:
        tid = str(tutorial_id or "").strip()
        if not tid:
            return None
        all_map = self._load_all_raw_tutorials()
        found = all_map.get(tid)
        if not found:
            return None
        if not include_deleted and found.get("is_deleted", False):
            return None
        return dict(found)

    def create_tutorial(
        self,
        payload: Dict[str, Any],
        actor_id: str = "ADMIN",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        ok, err, cleaned = self.validate_tutorial_payload(payload, is_update=False)
        if not ok:
            return False, err, None

        existing_list = self.list_tutorials(active_only=False, include_deleted=False)
        next_order = (max((int(t.get("display_order", 0)) for t in existing_list), default=0) + 1)
        display_order = cleaned.get("display_order", next_order)
        is_active = cleaned.get("is_active", True)
        now_str = _utc_now_str()
        tid = f"vid_{uuid.uuid4().hex[:10]}"

        record = {
            "id": tid,
            "title": cleaned["title"],
            "description": cleaned.get("description", ""),
            "video_url": cleaned.get("video_url", ""),
            "file_id": cleaned.get("file_id", ""),
            "display_order": display_order,
            "is_active": is_active,
            "is_deleted": False,
            "created_at": now_str,
            "updated_at": now_str,
            "created_by": str(actor_id),
            "updated_by": str(actor_id),
        }
        saved = self._persist_tutorial(record)
        self._record_audit(actor_id, "VIDEO_TUTORIAL_CREATED", tid, {"title": saved["title"], "display_order": saved["display_order"]})
        return True, "", saved

    def update_tutorial(
        self,
        tutorial_id: str,
        payload: Dict[str, Any],
        actor_id: str = "ADMIN",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        existing = self.get_tutorial(tutorial_id, include_deleted=False)
        if not existing:
            return False, f"Video tutorial '{tutorial_id}' not found.", None

        ok, err, cleaned = self.validate_tutorial_payload(payload, is_update=True, existing=existing)
        if not ok:
            return False, err, None

        updated = dict(existing)
        updated.update(cleaned)
        updated["updated_at"] = _utc_now_str()
        updated["updated_by"] = str(actor_id)
        saved = self._persist_tutorial(updated)
        self._record_audit(actor_id, "VIDEO_TUTORIAL_UPDATED", tutorial_id, {"title": saved["title"], "is_active": saved["is_active"]})
        return True, "", saved

    def toggle_tutorial(
        self,
        tutorial_id: str,
        is_active: Optional[bool] = None,
        actor_id: str = "ADMIN",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        existing = self.get_tutorial(tutorial_id, include_deleted=False)
        if not existing:
            return False, f"Video tutorial '{tutorial_id}' not found.", None

        new_state = (not bool(existing.get("is_active", True))) if is_active is None else bool(is_active)
        updated = dict(existing)
        updated["is_active"] = new_state
        updated["updated_at"] = _utc_now_str()
        updated["updated_by"] = str(actor_id)
        saved = self._persist_tutorial(updated)
        self._record_audit(actor_id, "VIDEO_TUTORIAL_TOGGLED", tutorial_id, {"is_active": new_state})
        return True, "", saved

    def reorder_tutorials(
        self,
        ordered_ids: List[str],
        actor_id: str = "ADMIN",
    ) -> Tuple[bool, str, List[Dict[str, Any]]]:
        if not isinstance(ordered_ids, list) or not ordered_ids:
            return False, "ordered_ids must be a non-empty list of tutorial IDs.", []

        current = {t["id"]: t for t in self.list_tutorials(active_only=False, include_deleted=False)}
        seen = set()
        now_str = _utc_now_str()
        order_idx = 1

        for raw_id in ordered_ids:
            tid = str(raw_id or "").strip()
            if tid in current and tid not in seen:
                seen.add(tid)
                rec = dict(current[tid])
                rec["display_order"] = order_idx
                rec["updated_at"] = now_str
                rec["updated_by"] = str(actor_id)
                self._persist_tutorial(rec)
                order_idx += 1

        # Preserve any remaining non-deleted tutorials cleanly after specified IDs
        for tid, rec in sorted(current.items(), key=lambda kv: int(kv[1].get("display_order", 9999))):
            if tid not in seen:
                rec_copy = dict(rec)
                rec_copy["display_order"] = order_idx
                rec_copy["updated_at"] = now_str
                rec_copy["updated_by"] = str(actor_id)
                self._persist_tutorial(rec_copy)
                order_idx += 1

        self._record_audit(actor_id, "VIDEO_TUTORIALS_REORDERED", "video_tutorials", {"ordered_ids": ordered_ids})
        return True, "", self.list_tutorials(active_only=False, include_deleted=False)

    def delete_tutorial(
        self,
        tutorial_id: str,
        actor_id: str = "ADMIN",
    ) -> Tuple[bool, str]:
        """
        Soft-deletes / archives a video tutorial.
        ZERO DATA DELETION POLICY: Record remains preserved with is_deleted=True, is_active=False.
        """
        existing = self.get_tutorial(tutorial_id, include_deleted=False)
        if not existing:
            return False, f"Video tutorial '{tutorial_id}' not found."

        now_str = _utc_now_str()
        archived = dict(existing)
        archived["is_deleted"] = True
        archived["is_active"] = False
        archived["deleted_at"] = now_str
        archived["updated_at"] = now_str
        archived["updated_by"] = str(actor_id)
        self._persist_tutorial(archived)
        self._record_audit(actor_id, "VIDEO_TUTORIAL_ARCHIVED", tutorial_id, {"title": existing.get("title")})
        return True, ""

    # -------------------------------------------------------------------------
    # DYNAMIC TUTORIAL DELIVERY FOR TELEGRAM BOT
    # -------------------------------------------------------------------------

    async def send_specific_tutorial(
        self,
        bot: Any,
        chat_id: int,
        tutorial_id: str,
        lang: str = "en",
        reply_markup: Any = None,
    ) -> Tuple[bool, Optional[Any]]:
        """Delivers a specific managed video tutorial (via Telegram file_id or video_url)."""
        tutorial = self.get_tutorial(tutorial_id, include_deleted=False)
        if not tutorial or not tutorial.get("is_active", True):
            return False, None

        b_name = _get_bot_name()
        title = tutorial.get("title") or f"{b_name} Video Tutorial"
        desc = tutorial.get("description") or ""
        file_id = (tutorial.get("file_id") or "").strip()
        video_url = (tutorial.get("video_url") or "").strip()

        caption_lines = [f"🎥 **{title}**"]
        if desc:
            caption_lines.append("")
            caption_lines.append(desc)
        caption = "\n".join(caption_lines)

        # 1. Deliver via Telegram file_id if available
        if file_id:
            try:
                res = bot.send_video(
                    chat_id=chat_id,
                    video=file_id,
                    caption=caption,
                    parse_mode="Markdown",
                    reply_markup=reply_markup,
                    supports_streaming=True,
                )
                msg = await res if inspect.isawaitable(res) else res
                return True, msg
            except Exception as exc:
                logger.warning("send_specific_tutorial file_id Markdown failed (%s): %s; retrying plain", tutorial_id, exc)
                try:
                    res = bot.send_video(
                        chat_id=chat_id,
                        video=file_id,
                        caption=caption.replace("**", "").replace("*", ""),
                        reply_markup=reply_markup,
                        supports_streaming=True,
                    )
                    msg = await res if inspect.isawaitable(res) else res
                    return True, msg
                except Exception as inner_exc:
                    logger.error("send_specific_tutorial file_id fallback failed (%s): %s", tutorial_id, inner_exc)

        # 2. Deliver via video_url
        if video_url:
            if _is_direct_video_url(video_url):
                try:
                    res = bot.send_video(
                        chat_id=chat_id,
                        video=video_url,
                        caption=caption,
                        parse_mode="Markdown",
                        reply_markup=reply_markup,
                        supports_streaming=True,
                    )
                    msg = await res if inspect.isawaitable(res) else res
                    # Cache Telegram-assigned file_id back onto this tutorial for instant reuse
                    if msg and hasattr(msg, "video") and msg.video and getattr(msg.video, "file_id", None):
                        try:
                            self.update_tutorial(tutorial_id, {"file_id": msg.video.file_id}, actor_id="SYSTEM")
                        except Exception:
                            pass
                    return True, msg
                except Exception as exc:
                    logger.warning("Direct video_url send_video failed (%s): %s; falling back to link message", tutorial_id, exc)

            # Build link keyboard combining Watch Video button + Back button(s)
            link_markup = reply_markup
            try:
                from telegram import InlineKeyboardButton, InlineKeyboardMarkup
                rows = [[InlineKeyboardButton("▶️ Watch Video Tutorial", url=video_url)]]
                if reply_markup and hasattr(reply_markup, "inline_keyboard"):
                    for r in reply_markup.inline_keyboard:
                        rows.append(list(r))
                link_markup = InlineKeyboardMarkup(rows)
            except Exception:
                pass

            msg_text = f"{caption}\n\n🔗 **Video Link:** {video_url}"
            try:
                res = bot.send_message(
                    chat_id=chat_id,
                    text=msg_text,
                    parse_mode="Markdown",
                    reply_markup=link_markup,
                    disable_web_page_preview=False,
                )
                msg = await res if inspect.isawaitable(res) else res
                return True, msg
            except Exception:
                try:
                    res = bot.send_message(
                        chat_id=chat_id,
                        text=msg_text.replace("**", "").replace("*", ""),
                        reply_markup=link_markup,
                    )
                    msg = await res if inspect.isawaitable(res) else res
                    return True, msg
                except Exception as inner_exc:
                    logger.error("send_specific_tutorial link fallback failed (%s): %s", tutorial_id, inner_exc)

        return False, None

    # -------------------------------------------------------------------------
    # LEGACY SINGLE-VIDEO COMPATIBILITY (FILE_ID / LOCAL FILE FALLBACK)
    # -------------------------------------------------------------------------

    def get_video_file_id(self) -> Optional[str]:
        """Retrieves cached Telegram file_id from memory, settings, firestore, or environment."""
        if self._runtime_file_id:
            return self._runtime_file_id

        if self.settings_service:
            try:
                val = self.settings_service.get(TUTORIAL_VIDEO_SETTING_KEY, "").strip()
                if val:
                    self._runtime_file_id = val
                    return val
            except Exception:
                pass

        if self.firestore_repo:
            try:
                val = self.firestore_repo.get_setting(TUTORIAL_VIDEO_SETTING_KEY)
                if val and str(val).strip():
                    self._runtime_file_id = str(val).strip()
                    return self._runtime_file_id
            except Exception:
                pass

        if self.config:
            val = getattr(self.config, "tutorial_video_file_id", None)
            if val and str(val).strip():
                return str(val).strip()

        env_val = os.environ.get("TUTORIAL_VIDEO_FILE_ID", "").strip()
        if env_val:
            return env_val

        return None

    def set_video_file_id(self, file_id: str) -> None:
        """Persists the Telegram video file_id across memory, SettingsService, and Firestore."""
        clean = str(file_id).strip()
        if not clean:
            return
        TutorialService._runtime_file_id = clean

        if self.settings_service:
            try:
                self.settings_service.set(
                    key=TUTORIAL_VIDEO_SETTING_KEY,
                    value=clean,
                    updated_by="SYSTEM",
                    reason="Cached Telegram tutorial video file_id",
                )
            except Exception as exc:
                logger.warning("Could not persist tutorial_video_file_id to SettingsService: %s", exc)

        if self.firestore_repo:
            try:
                self.firestore_repo.set_setting(TUTORIAL_VIDEO_SETTING_KEY, clean)
            except Exception as exc:
                logger.warning("Could not persist tutorial_video_file_id to Firestore: %s", exc)

    def get_video_file_path(self) -> Optional[str]:
        """Resolves existing video file path from memory, settings, environment, or workspace."""
        if self._runtime_video_path and os.path.exists(self._runtime_video_path):
            return self._runtime_video_path

        if self.settings_service:
            try:
                p = self.settings_service.get(TUTORIAL_VIDEO_PATH_KEY, "").strip()
                if p and os.path.exists(p):
                    return p
            except Exception:
                pass

        if self.config:
            p = getattr(self.config, "tutorial_video_path", None)
            if p and os.path.exists(str(p)):
                return str(p)

        env_p = os.environ.get("TUTORIAL_VIDEO_PATH", "").strip()
        if env_p and os.path.exists(env_p):
            return env_p

        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        candidates = [
            os.path.join(base_dir, "assets", "videos", "tutorial.mp4"),
            os.path.join(base_dir, "assets", "tutorial.mp4"),
            os.path.join(base_dir, "tutorial.mp4"),
            r"C:\Users\UseR\Downloads\38833FF26BA1D.UnigramPreview_g9c9v27vpyspw!App\6053377201049446070.mp4",
        ]
        for c in candidates:
            if os.path.exists(c):
                return c

        return None

    def set_video_file_path(self, path: str) -> None:
        """Sets the runtime video file path."""
        TutorialService._runtime_video_path = path

    async def send_tutorial_video(
        self,
        bot: Any,
        chat_id: int,
        lang: str = "en",
        is_welcome: bool = False,
        reply_markup: Any = None,
    ) -> Tuple[bool, Optional[Any]]:
        """
        Safely delivers the tutorial video to chat_id.
        - Checks Admin-managed active video tutorials first (delivering the first active tutorial).
        - Falls back to legacy cached file_id or local video file if no managed tutorials exist.
        Never throws or blocks execution if video is unavailable or delivery fails.
        """
        # 0. Deliver first active Admin-managed video tutorial if configured
        active_tutorials = self.list_tutorials(active_only=True)
        if active_tutorials:
            ok_dyn, msg_dyn = await self.send_specific_tutorial(
                bot=bot,
                chat_id=chat_id,
                tutorial_id=active_tutorials[0]["id"],
                lang=lang,
                reply_markup=reply_markup,
            )
            if ok_dyn:
                return True, msg_dyn

        caption_key = "tutorial_video_welcome_caption" if is_welcome else "tutorial_video_help_caption"
        caption = get_message(caption_key, lang)

        # 1. Try sending via cached Telegram file_id
        file_id = self.get_video_file_id()
        if file_id:
            try:
                res = bot.send_video(
                    chat_id=chat_id,
                    video=file_id,
                    caption=caption,
                    parse_mode="Markdown",
                    reply_markup=reply_markup,
                    supports_streaming=True,
                )
                msg = await res if inspect.isawaitable(res) else res
                logger.info("Successfully delivered tutorial video via file_id %s to chat %s", file_id, chat_id)
                return True, msg
            except Exception as exc:
                logger.warning("Failed sending tutorial video via file_id %s: %s; trying plain text", file_id, exc)
                try:
                    plain_caption = caption.replace("**", "").replace("*", "")
                    res = bot.send_video(
                        chat_id=chat_id,
                        video=file_id,
                        caption=plain_caption,
                        reply_markup=reply_markup,
                        supports_streaming=True,
                    )
                    msg = await res if inspect.isawaitable(res) else res
                    return True, msg
                except Exception as inner_exc:
                    logger.error("Failed sending tutorial video via file_id fallback: %s", inner_exc)

        # 2. Try sending via local file path
        video_path = self.get_video_file_path()
        if video_path and os.path.exists(video_path):
            try:
                with open(video_path, "rb") as vf:
                    res = bot.send_video(
                        chat_id=chat_id,
                        video=vf,
                        caption=caption,
                        parse_mode="Markdown",
                        reply_markup=reply_markup,
                        supports_streaming=True,
                        read_timeout=120,
                        write_timeout=120,
                        connect_timeout=30,
                    )
                    msg = await res if inspect.isawaitable(res) else res

                if msg and hasattr(msg, "video") and msg.video and getattr(msg.video, "file_id", None):
                    new_file_id = msg.video.file_id
                    logger.info("Cached new Telegram video file_id: %s", new_file_id)
                    self.set_video_file_id(new_file_id)

                return True, msg
            except Exception as exc:
                logger.warning("Failed sending tutorial video via file %s: %s; trying plain text", video_path, exc)
                try:
                    plain_caption = caption.replace("**", "").replace("*", "")
                    with open(video_path, "rb") as vf:
                        res = bot.send_video(
                            chat_id=chat_id,
                            video=vf,
                            caption=plain_caption,
                            reply_markup=reply_markup,
                            supports_streaming=True,
                            read_timeout=120,
                            write_timeout=120,
                            connect_timeout=30,
                        )
                        msg = await res if inspect.isawaitable(res) else res
                    if msg and hasattr(msg, "video") and msg.video and getattr(msg.video, "file_id", None):
                        self.set_video_file_id(msg.video.file_id)
                    return True, msg
                except Exception as inner_exc:
                    logger.error("Failed sending tutorial video plain text fallback: %s", inner_exc)

        logger.info("No tutorial video file_id or local file available to send to chat %s", chat_id)
        return False, None


# Global convenience dispatcher function
async def send_tutorial_video(
    bot: Any,
    chat_id: int,
    lang: str = "en",
    is_welcome: bool = False,
    reply_markup: Any = None,
    context: Optional[Any] = None,
) -> Tuple[bool, Optional[Any]]:
    """
    Convenience function that uses the bot_data tutorial_service or a fallback instance.
    Guaranteed not to raise unhandled exceptions.
    """
    ts: Optional[TutorialService] = None
    if context and getattr(context, "bot_data", None):
        ts = context.bot_data.get("tutorial_service")
        if not ts:
            ss = context.bot_data.get("settings_service")
            fr = context.bot_data.get("firestore_repo")
            cfg = context.bot_data.get("config")
            ts = TutorialService(settings_service=ss, firestore_repo=fr, config=cfg)
            context.bot_data["tutorial_service"] = ts

    if not ts:
        ts = TutorialService()

    try:
        return await ts.send_tutorial_video(
            bot=bot,
            chat_id=chat_id,
            lang=lang,
            is_welcome=is_welcome,
            reply_markup=reply_markup,
        )
    except Exception as exc:
        logger.error("send_tutorial_video failed gracefully: %s", exc)
        return False, None
