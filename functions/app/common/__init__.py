"""Common modular components and standard architecture interfaces."""

from app.common.interfaces import (
    BankRailAdapter,
    BinanceRailAdapter,
    BkashRailAdapter,
    GooglePlayOrderVerifier,
    IIdentityProvider,
    INotificationDispatcher,
    IOrderVerifier,
    IPaymentRailAdapter,
    NagadRailAdapter,
    PaymentRailRegistry,
    TelegramIdentityProvider,
    TelegramNotificationDispatcher,
    get_payment_rail_adapter,
)

__all__ = [
    "IIdentityProvider",
    "TelegramIdentityProvider",
    "INotificationDispatcher",
    "TelegramNotificationDispatcher",
    "IPaymentRailAdapter",
    "BkashRailAdapter",
    "NagadRailAdapter",
    "BankRailAdapter",
    "BinanceRailAdapter",
    "PaymentRailRegistry",
    "get_payment_rail_adapter",
    "IOrderVerifier",
    "GooglePlayOrderVerifier",
]
