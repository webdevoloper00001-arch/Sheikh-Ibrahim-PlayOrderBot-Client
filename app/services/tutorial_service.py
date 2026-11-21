"""
Reusable Video Tutorial Service for PlayOrderBot.

Delivers official video tutorials:
1. Immediately following successful channel membership verification with a warm welcome caption.
2. On-demand under Help & FAQ with navigation back to Help.

Optimized for Telegram file_id reuse:
- If file_id is available, delivers via Telegram file_id (instant delivery, zero re-upload bandwidth).
- If file_id is not yet cached and a local file is available, uploads once via send_video,
  extracts file_id from response, and caches it persistently in SettingsService, Firestore, and memory.
- Graceful error handling: never blocks main menu or crashes on network, delivery, or file errors.
"""

from __future__ import annotations
import inspect
import logging
import os
from typing import Any, Dict, Optional, Tuple
from app.localization.messages import get_message

logger = logging.getLogger("PlayOrderBot.Services.TutorialService")

TUTORIAL_VIDEO_SETTING_KEY = "tutorial_video_file_id"
TUTORIAL_VIDEO_PATH_KEY = "tutorial_video_path"


class TutorialService:
    """Authoritative Video Tutorial delivery and asset management service."""

    _runtime_file_id: Optional[str] = None
    _runtime_video_path: Optional[str] = None

    def __init__(
        self,
        settings_service: Optional[Any] = None,
        firestore_repo: Optional[Any] = None,
        config: Optional[Any] = None,
    ) -> None:
        self.settings_service = settings_service
        self.firestore_repo = firestore_repo
        self.config = config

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

        # Standard candidates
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
        Reuses file_id if available; otherwise uploads from local file and caches file_id.
        Never throws or blocks execution if video is unavailable or delivery fails.
        """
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

                # Cache newly assigned file_id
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
