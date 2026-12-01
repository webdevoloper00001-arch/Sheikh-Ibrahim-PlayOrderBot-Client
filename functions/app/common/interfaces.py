"""
PlayOrderBot Master Architecture — Standard Interface Protocols & Adapters.

Defines canonical structural interfaces (typing.Protocol) and concrete default adapters
enabling platform-agnostic modularity ("Build Once, Configure Anywhere").

Interfaces:
  - IIdentityProvider: Canonical actor identity abstraction across Telegram, Web, Discord.
  - INotificationDispatcher: Channel-agnostic messaging and notification routing.
  - IPaymentRailAdapter: Payment rail validation, masking, and amount formatting.
  - IOrderVerifier: Purchase and order verification abstraction across digital app stores.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Protocol, Set, Tuple, Union, runtime_checkable

logger = logging.getLogger("PlayOrderBot.Common.Interfaces")


# =============================================================================
# 1. IDENTITY PROVIDER PROTOCOL & ADAPTERS
# =============================================================================

@runtime_checkable
class IIdentityProvider(Protocol):
    """
    Structural interface for identity providers.
    Normalizes platform-specific user identifiers into canonical actor_id strings.
    """

    def parse_actor_id(self, raw_id: Union[str, int]) -> Tuple[str, str]:
        """
        Parses raw actor identifier into (provider_name, native_id).
        E.g. 'telegram:12345678' -> ('telegram', '12345678')
             12345678           -> ('telegram', '12345678')
        """
        ...

    def format_actor_id(self, provider: str, native_id: Union[str, int]) -> str:
        """Constructs canonical actor_id from provider and native ID."""
        ...

    def format_mention(self, actor_id: str, display_name: Optional[str] = None) -> str:
        """Formats a human-readable mention or link for the actor."""
        ...

    def get_user_identity(self, actor_id: str) -> Optional[Dict[str, Any]]:
        """Resolves user profile and metadata for actor_id."""
        ...


class TelegramIdentityProvider:
    """
    Concrete Telegram identity adapter.
    Resolves Telegram user IDs and usernames into canonical actor representations.
    """

    DEFAULT_PROVIDER = "telegram"

    def __init__(self, bot_client: Optional[Any] = None) -> None:
        self.bot_client = bot_client

    def parse_actor_id(self, raw_id: Union[str, int]) -> Tuple[str, str]:
        if isinstance(raw_id, int):
            return self.DEFAULT_PROVIDER, str(raw_id)
        raw_str = str(raw_id).strip()
        if ":" in raw_str:
            parts = raw_str.split(":", 1)
            return parts[0].strip().lower(), parts[1].strip()
        if raw_str.isdigit():
            return self.DEFAULT_PROVIDER, raw_str
        return self.DEFAULT_PROVIDER, raw_str

    def format_actor_id(self, provider: str, native_id: Union[str, int]) -> str:
        clean_provider = (provider or self.DEFAULT_PROVIDER).strip().lower()
        clean_id = str(native_id).strip()
        return f"{clean_provider}:{clean_id}"

    def format_mention(self, actor_id: str, display_name: Optional[str] = None) -> str:
        provider, native_id = self.parse_actor_id(actor_id)
        name = display_name or f"User {native_id}"
        if provider == "telegram":
            if native_id.isdigit():
                return f"[{name}](tg://user?id={native_id})"
            return f"@{native_id.lstrip('@')}"
        return f"[{name}]({provider}:{native_id})"

    def get_user_identity(self, actor_id: str) -> Optional[Dict[str, Any]]:
        provider, native_id = self.parse_actor_id(actor_id)
        return {
            "actor_id": f"{provider}:{native_id}",
            "provider": provider,
            "native_id": native_id,
            "display_name": f"User {native_id}",
            "telegram_id": int(native_id) if native_id.isdigit() else None,
        }


# =============================================================================
# 2. NOTIFICATION DISPATCHER PROTOCOL & ADAPTERS
# =============================================================================

@runtime_checkable
class INotificationDispatcher(Protocol):
    """
    Structural interface for sending transactional notifications and announcements.
    """

    def send_notification(
        self,
        recipient_id: str,
        message: str,
        *,
        parse_mode: Optional[str] = None,
        keyboard: Optional[Any] = None,
        **kwargs: Any,
    ) -> bool:
        """Sends a direct notification to a specific recipient actor."""
        ...

    def broadcast(
        self,
        recipient_ids: List[str],
        message: str,
        *,
        parse_mode: Optional[str] = None,
        rate_limit_per_second: float = 20.0,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Broadcasts a notification to multiple recipient actors."""
        ...


class TelegramNotificationDispatcher:
    """
    Concrete Telegram notification dispatcher adapter.
    """

    def __init__(self, bot: Optional[Any] = None) -> None:
        self.bot = bot

    def send_notification(
        self,
        recipient_id: str,
        message: str,
        *,
        parse_mode: Optional[str] = "Markdown",
        keyboard: Optional[Any] = None,
        **kwargs: Any,
    ) -> bool:
        if not self.bot:
            logger.info("TelegramNotificationDispatcher (dry-run) to %s: %s", recipient_id, message[:60])
            return True
        try:
            native_id = int(recipient_id.split(":", 1)[1]) if ":" in recipient_id else int(recipient_id)
            self.bot.send_message(
                chat_id=native_id,
                text=message,
                parse_mode=parse_mode,
                reply_markup=keyboard,
            )
            return True
        except Exception as exc:
            logger.warning("Failed to dispatch notification to %s: %s", recipient_id, exc)
            return False

    def broadcast(
        self,
        recipient_ids: List[str],
        message: str,
        *,
        parse_mode: Optional[str] = "Markdown",
        rate_limit_per_second: float = 20.0,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        success_count = 0
        failure_count = 0
        for rid in recipient_ids:
            if self.send_notification(rid, message, parse_mode=parse_mode):
                success_count += 1
            else:
                failure_count += 1
        return {
            "total": len(recipient_ids),
            "success": success_count,
            "failure": failure_count,
        }


# =============================================================================
# 3. PAYMENT RAIL ADAPTER PROTOCOL & REGISTRY
# =============================================================================

@runtime_checkable
class IPaymentRailAdapter(Protocol):
    """
    Structural interface for payment methods and payout rails.
    Validates destination accounts, produces masked representations, and formats amounts.
    """

    @property
    def rail_name(self) -> str:
        """Canonical identifier of the payment rail (e.g. bkash, nagad, bank, binance)."""
        ...

    @property
    def display_name(self) -> str:
        """Human-readable name of the payment rail."""
        ...

    def validate_account(self, account_number: str) -> Tuple[bool, Optional[str]]:
        """
        Validates account number format.
        Returns (is_valid, optional_error_message).
        """
        ...

    def mask_account(self, account_number: str) -> str:
        """
        Masks the account number for safe unprivileged presentation.
        E.g. '01712345678' -> '017****5678'
        """
        ...

    def format_amount(self, amount_minor: int, currency: str = "BDT") -> str:
        """Formats amount in minor units (paisa/cents) to human-readable string."""
        ...


class BkashRailAdapter:
    """bKash Mobile Financial Service rail adapter."""

    @property
    def rail_name(self) -> str:
        return "bkash"

    @property
    def display_name(self) -> str:
        return "bKash"

    def validate_account(self, account_number: str) -> Tuple[bool, Optional[str]]:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if not clean:
            return False, "bKash wallet number cannot be empty"
        if not re.match(r"^01[3-9]\d{8}$", clean):
            return False, "bKash number must be an 11-digit Bangladeshi mobile number starting with 01[3-9]"
        return True, None

    def mask_account(self, account_number: str) -> str:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if len(clean) >= 11:
            return f"{clean[:3]}****{clean[-4:]}"
        if len(clean) >= 8:
            return f"{clean[:3]}***{clean[-4:]}"
        return "***"

    def format_amount(self, amount_minor: int, currency: str = "BDT") -> str:
        amt = Decimal(amount_minor) / Decimal("100")
        return f"{amt:.2f} {currency}"


class NagadRailAdapter:
    """Nagad Mobile Financial Service rail adapter."""

    @property
    def rail_name(self) -> str:
        return "nagad"

    @property
    def display_name(self) -> str:
        return "Nagad"

    def validate_account(self, account_number: str) -> Tuple[bool, Optional[str]]:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if not clean:
            return False, "Nagad wallet number cannot be empty"
        if not re.match(r"^01[3-9]\d{8}$", clean):
            return False, "Nagad number must be an 11-digit Bangladeshi mobile number starting with 01[3-9]"
        return True, None

    def mask_account(self, account_number: str) -> str:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if len(clean) >= 11:
            return f"{clean[:3]}****{clean[-4:]}"
        if len(clean) >= 8:
            return f"{clean[:3]}***{clean[-4:]}"
        return "***"

    def format_amount(self, amount_minor: int, currency: str = "BDT") -> str:
        amt = Decimal(amount_minor) / Decimal("100")
        return f"{amt:.2f} {currency}"


class RocketRailAdapter:
    """Rocket (DBBL) Mobile Financial Service rail adapter."""

    @property
    def rail_name(self) -> str:
        return "rocket"

    @property
    def display_name(self) -> str:
        return "Rocket"

    def validate_account(self, account_number: str) -> Tuple[bool, Optional[str]]:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if not clean:
            return False, "Rocket account number cannot be empty"
        if not re.match(r"^01[3-9]\d{8,9}$", clean):
            return False, "Rocket number must be an 11- or 12-digit Bangladeshi mobile/account number starting with 01[3-9]"
        return True, None

    def mask_account(self, account_number: str) -> str:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if len(clean) >= 11:
            return f"{clean[:3]}****{clean[-4:]}"
        if len(clean) >= 8:
            return f"{clean[:3]}***{clean[-4:]}"
        return "***"

    def format_amount(self, amount_minor: int, currency: str = "BDT") -> str:
        amt = Decimal(amount_minor) / Decimal("100")
        return f"{amt:.2f} {currency}"


class UpayRailAdapter:
    """Upay Mobile Financial Service rail adapter."""

    @property
    def rail_name(self) -> str:
        return "upay"

    @property
    def display_name(self) -> str:
        return "Upay"

    def validate_account(self, account_number: str) -> Tuple[bool, Optional[str]]:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if not clean:
            return False, "Upay wallet number cannot be empty"
        if not re.match(r"^01[3-9]\d{8}$", clean):
            return False, "Upay number must be an 11-digit Bangladeshi mobile number starting with 01[3-9]"
        return True, None

    def mask_account(self, account_number: str) -> str:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if len(clean) >= 11:
            return f"{clean[:3]}****{clean[-4:]}"
        if len(clean) >= 8:
            return f"{clean[:3]}***{clean[-4:]}"
        return "***"

    def format_amount(self, amount_minor: int, currency: str = "BDT") -> str:
        amt = Decimal(amount_minor) / Decimal("100")
        return f"{amt:.2f} {currency}"


class BankRailAdapter:
    """Traditional Bank Transfer rail adapter."""

    @property
    def rail_name(self) -> str:
        return "bank"

    @property
    def display_name(self) -> str:
        return "Bank Transfer"

    def validate_account(self, account_number: str) -> Tuple[bool, Optional[str]]:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if not clean:
            return False, "Bank account number cannot be empty"
        if len(clean) < 6 or len(clean) > 34:
            return False, "Bank account number must be between 6 and 34 characters"
        return True, None

    def mask_account(self, account_number: str) -> str:
        clean = re.sub(r"[\s\-]", "", str(account_number or "").strip())
        if len(clean) >= 8:
            return f"***{clean[-4:]}"
        if len(clean) > 4:
            return f"***{clean[-2:]}"
        return "***"

    def format_amount(self, amount_minor: int, currency: str = "BDT") -> str:
        amt = Decimal(amount_minor) / Decimal("100")
        return f"{amt:.2f} {currency}"


class BinanceRailAdapter:
    """Binance Pay / USDT rail adapter."""

    @property
    def rail_name(self) -> str:
        return "binance"

    @property
    def display_name(self) -> str:
        return "Binance Pay"

    def validate_account(self, account_number: str) -> Tuple[bool, Optional[str]]:
        clean = str(account_number or "").strip()
        if not clean:
            return False, "Binance Pay ID / Email cannot be empty"
        # Can be Binance Pay ID (8-10 digits) or email address
        if clean.isdigit() and 8 <= len(clean) <= 10:
            return True, None
        if "@" in clean and "." in clean:
            return True, None
        return False, "Binance identifier must be a valid Binance Pay ID (8-10 digits) or registered Email"

    def mask_account(self, account_number: str) -> str:
        clean = str(account_number or "").strip()
        if "@" in clean:
            parts = clean.split("@", 1)
            name = parts[0]
            domain = parts[1]
            masked_name = f"{name[:2]}***{name[-1]}" if len(name) > 3 else f"{name[:1]}***"
            return f"{masked_name}@{domain}"
        if len(clean) >= 8:
            return f"{clean[:2]}****{clean[-3:]}"
        return "***"

    def format_amount(self, amount_minor: int, currency: str = "USDT") -> str:
        amt = Decimal(amount_minor) / Decimal("100")
        return f"{amt:.2f} {currency}"


class PaymentRailRegistry:
    """Registry managing available payment rail adapters."""

    def __init__(self) -> None:
        self._adapters: Dict[str, IPaymentRailAdapter] = {
            "bkash": BkashRailAdapter(),
            "nagad": NagadRailAdapter(),
            "rocket": RocketRailAdapter(),
            "upay": UpayRailAdapter(),
            "bank": BankRailAdapter(),
            "binance": BinanceRailAdapter(),
        }

    def register(self, adapter: IPaymentRailAdapter) -> None:
        self._adapters[adapter.rail_name.strip().lower()] = adapter

    def get(self, rail_name: str) -> Optional[IPaymentRailAdapter]:
        return self._adapters.get((rail_name or "").strip().lower())

    def list_supported_rails(self) -> List[str]:
        return list(self._adapters.keys())


# Global singleton registry
_GLOBAL_RAIL_REGISTRY = PaymentRailRegistry()


def get_payment_rail_adapter(rail_name: str) -> Optional[IPaymentRailAdapter]:
    """Retrieves payment rail adapter by name."""
    return _GLOBAL_RAIL_REGISTRY.get(rail_name)


# =============================================================================
# 4. ORDER VERIFIER PROTOCOL & ADAPTERS
# =============================================================================

@runtime_checkable
class IOrderVerifier(Protocol):
    """
    Structural interface for order and purchase verifiers.
    Decouples bot business logic from specific store APIs (Google Play, Apple, Stripe).
    """

    def verify_order(
        self,
        order_payload: Dict[str, Any],
    ) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
        """
        Verifies purchase validity with upstream authority.
        Returns (is_valid, error_code, verified_details).
        """
        ...


class GooglePlayOrderVerifier:
    """
    Concrete Google Play purchase verification adapter.
    Validates Order ID pattern, purchase token, and product eligibility.
    """

    ORDER_ID_PATTERN = re.compile(r"^GPA\.\d{4}-\d{4}-\d{4}-\d{5}$")

    def __init__(self, google_play_service: Optional[Any] = None) -> None:
        self.google_play_service = google_play_service

    def verify_order(
        self,
        order_payload: Dict[str, Any],
    ) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
        order_id = str(order_payload.get("order_id") or "").strip()
        if not order_id:
            return False, "missing_order_id", None

        # Verify Google Play GPA Order ID format
        if not self.ORDER_ID_PATTERN.match(order_id):
            return False, "invalid_order_id_format", None

        # If upstream service is attached, invoke it; otherwise validate payload structure
        if self.google_play_service is not None:
            try:
                result = self.google_play_service.verify_purchase(order_payload)
                return result.is_valid, result.error_code, result.to_dict()
            except Exception as exc:
                logger.error("Upstream Google Play verification exception: %s", exc)
                return False, "upstream_verification_error", None

        # Offline / Structural validation
        product_id = str(order_payload.get("product_id") or "").strip()
        purchase_token = str(order_payload.get("purchase_token") or "").strip()
        if not product_id:
            return False, "missing_product_id", None
        if not purchase_token:
            return False, "missing_purchase_token", None

        return True, None, {
            "order_id": order_id,
            "product_id": product_id,
            "status": "VERIFIED_STRUCTURALLY",
        }
