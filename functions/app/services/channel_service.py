"""
Channel membership verification service for PlayOrderBot.

Integrates Telegram Bot API getChatMember with in-memory TTL caching,
status resolution, and centralized configuration.
"""

import logging
import time
from typing import Any, Dict, Optional, Tuple
from telegram import ChatMember
from telegram.error import BadRequest, NetworkError, TelegramError, TimedOut
from config import (
    DEFAULT_OFFICIAL_CHANNEL_URL,
    DEFAULT_OFFICIAL_CHANNEL_USERNAME,
    parse_telegram_channel_url,
)

logger = logging.getLogger("PlayOrderBot.Services.Channel")

# Accepted membership statuses
VALID_MEMBER_STATUSES = {
    ChatMember.OWNER,           # "creator"
    ChatMember.ADMINISTRATOR,   # "administrator"
    ChatMember.MEMBER,          # "member"
    "creator",
    "administrator",
    "member",
}

# Rejected/Unsubscribed statuses
NOT_MEMBER_STATUSES = {
    ChatMember.LEFT,            # "left"
    ChatMember.BANNED,          # "kicked"
    "left",
    "kicked",
}


class ChannelService:
    """Service to verify user membership in the official Telegram channel."""

    DEFAULT_CHANNEL_URL: str = DEFAULT_OFFICIAL_CHANNEL_URL
    DEFAULT_CHANNEL_USERNAME: str = DEFAULT_OFFICIAL_CHANNEL_USERNAME

    def __init__(
        self,
        channel_username: Optional[str] = None,
        channel_url: Optional[str] = None,
        channel_id: Optional[str] = None,
        cache_ttl_seconds: int = 45,
        settings_service: Optional[Any] = None,
    ) -> None:
        self.settings_service = settings_service
        self._channel_url = ""
        self._channel_username = ""
        if channel_url and not channel_username:
            try:
                norm_url, derived_user = parse_telegram_channel_url(channel_url)
                self._channel_url = norm_url
                self._channel_username = derived_user
            except Exception:
                self._channel_url = channel_url.strip()
                raw_user = (channel_username or self.DEFAULT_CHANNEL_USERNAME).strip()
                if not raw_user.startswith("@") and not raw_user.startswith("-"):
                    raw_user = f"@{raw_user}"
                self._channel_username = raw_user
        else:
            raw_user = (channel_username or self.DEFAULT_CHANNEL_USERNAME).strip()
            if not raw_user.startswith("@") and not raw_user.startswith("-"):
                raw_user = f"@{raw_user}"
            self._channel_username = raw_user
            self._channel_url = (channel_url or f"https://t.me/{self._channel_username.lstrip('@')}").strip()

        self.channel_id = channel_id.strip() if channel_id else None
        self.cache_ttl = cache_ttl_seconds
        # user_id -> (is_member: bool, timestamp: float, status_str: str)
        self._cache: Dict[int, Tuple[bool, float, str]] = {}

    def set_settings_service(self, settings_service: Any) -> None:
        """Injects or updates settings_service for dynamic channel URL/username lookups."""
        self.settings_service = settings_service

    @property
    def channel_url(self) -> str:
        if self.settings_service is not None:
            try:
                val = self.settings_service.get("official_channel_url") or self.settings_service.get("channel_url")
                if val and str(val).strip():
                    return str(val).strip()
            except Exception:
                pass
        return self._channel_url

    @channel_url.setter
    def channel_url(self, val: str) -> None:
        self._channel_url = str(val).strip() if val else ""

    @property
    def channel_username(self) -> str:
        if self.settings_service is not None:
            try:
                val = self.settings_service.get("official_channel_username") or self.settings_service.get("channel_username")
                if val and str(val).strip():
                    u = str(val).strip()
                    if not u.startswith("@") and not u.startswith("-"):
                        u = f"@{u}"
                    return u
            except Exception:
                pass
        return self._channel_username

    @channel_username.setter
    def channel_username(self, val: str) -> None:
        self._channel_username = str(val).strip() if val else ""

    @property
    def target_chat_id(self) -> str:
        """Returns the identifier used for Telegram getChatMember."""
        if self.settings_service is not None:
            try:
                val = self.settings_service.get("official_channel_id") or self.settings_service.get("channel_id")
                if val and str(val).strip():
                    return str(val).strip()
            except Exception:
                pass
        return self.channel_id or self.channel_username

    def invalidate_cache(self, user_id: int) -> None:
        """Clears cached membership status for a specific user."""
        self._cache.pop(user_id, None)

    def clear_cache(self) -> None:
        """Clears all cached membership entries."""
        self._cache.clear()

    async def check_membership(
        self,
        bot: Any,
        user_id: int,
        use_cache: bool = True,
    ) -> Tuple[bool, str]:
        """
        Verifies whether a user is a member of the official channel.

        Returns:
            Tuple[bool, str]: (is_member, status_or_reason)
            - is_member: True if creator, admin, member, or restricted with is_member=True.
            - status_or_reason: status string or error code ('not_member', 'api_error', 'config_error', etc.)
        """
        now = time.time()
        if use_cache and user_id in self._cache:
            is_mem, ts, status_str = self._cache[user_id]
            # Valid member cached within TTL
            if is_mem and (now - ts) < self.cache_ttl:
                return True, status_str
            # Negative result cached with a short 5-second debounce
            if not is_mem and (now - ts) < 5:
                return False, status_str

        target_chat = self.target_chat_id
        try:
            member = await bot.get_chat_member(chat_id=target_chat, user_id=user_id)
        except BadRequest as exc:
            err_msg = str(exc).lower()
            if "user not found" in err_msg or "participant_id_invalid" in err_msg:
                # User has not joined or interacted with the channel
                self._cache[user_id] = (False, now, "left")
                return False, "left"
            if (
                "chat not found" in err_msg
                or "not enough rights" in err_msg
                or "chat_admin_required" in err_msg
                or "bot is not a member" in err_msg
                or "channel_private" in err_msg
            ):
                logger.error(
                    "CRITICAL: Official channel membership verification configuration error: %s. "
                    "The bot must be an administrator in '%s' so membership checks function.",
                    exc,
                    target_chat,
                )
                return False, "config_error"

            logger.warning("BadRequest during get_chat_member for user %s: %s", user_id, exc)
            return False, "bad_request"
        except (TimedOut, NetworkError) as exc:
            logger.warning("Telegram network error verifying membership for user %s: %s", user_id, exc)
            return False, "api_error"
        except TelegramError as exc:
            logger.error("TelegramError verifying membership for user %s: %s", user_id, exc)
            return False, "api_error"
        except Exception as exc:
            logger.error("Unexpected error verifying channel membership for user %s: %s", user_id, exc)
            return False, "unknown_error"

        # Resolve status
        raw_status = getattr(member, "status", "")
        # Status might be an enum or string
        status = raw_status.value if hasattr(raw_status, "value") else str(raw_status).lower()

        if status in VALID_MEMBER_STATUSES:
            self._cache[user_id] = (True, now, status)
            return True, status

        if status == ChatMember.RESTRICTED or status == "restricted":
            # Restricted: accept only if is_member is True
            is_sub = bool(getattr(member, "is_member", False))
            self._cache[user_id] = (is_sub, now, f"restricted(is_member={is_sub})")
            return is_sub, f"restricted(is_member={is_sub})"

        if status in NOT_MEMBER_STATUSES:
            self._cache[user_id] = (False, now, status)
            return False, status

        # Any other unknown status is treated as not joined
        self._cache[user_id] = (False, now, status or "unknown")
        return False, status or "unknown"
