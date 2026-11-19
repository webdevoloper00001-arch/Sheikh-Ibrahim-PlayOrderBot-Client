"""
Unit tests for Architecture Foundation Interfaces and Adapters (app/common/interfaces.py).
Tests typing.Protocol conformance, Identity adapters, Notification adapters,
Payment Rail adapters, and Order Verifier adapters.
"""

import unittest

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


class TestFoundationInterfaces(unittest.TestCase):
    def test_identity_provider_protocol_and_telegram_adapter(self) -> None:
        adapter = TelegramIdentityProvider()
        self.assertIsInstance(adapter, IIdentityProvider)

        # Parsing integer Telegram ID
        provider, uid = adapter.parse_actor_id(12345678)
        self.assertEqual(provider, "telegram")
        self.assertEqual(uid, "12345678")

        # Parsing prefixed string ID
        provider, uid = adapter.parse_actor_id("discord:987654")
        self.assertEqual(provider, "discord")
        self.assertEqual(uid, "987654")

        # Formatting actor ID
        self.assertEqual(adapter.format_actor_id("telegram", 555), "telegram:555")

        # Mentions
        self.assertEqual(
            adapter.format_mention("telegram:12345678", "Alice"),
            "[Alice](tg://user?id=12345678)",
        )
        self.assertEqual(
            adapter.format_mention("telegram:@alice_tg"),
            "@alice_tg",
        )

        # Resolving profile identity
        ident = adapter.get_user_identity("telegram:999")
        self.assertIsNotNone(ident)
        self.assertEqual(ident["telegram_id"], 999)
        self.assertEqual(ident["actor_id"], "telegram:999")

    def test_notification_dispatcher_protocol_and_adapter(self) -> None:
        dispatcher = TelegramNotificationDispatcher(bot=None)
        self.assertIsInstance(dispatcher, INotificationDispatcher)

        # Offline / dry-run dispatch
        ok = dispatcher.send_notification("telegram:12345", "Test message")
        self.assertTrue(ok)

        # Broadcast
        res = dispatcher.broadcast(["telegram:1", "telegram:2"], "Announcement")
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["success"], 2)
        self.assertEqual(res["failure"], 0)

    def test_payment_rail_adapters(self) -> None:
        # bKash
        bkash = get_payment_rail_adapter("bkash")
        self.assertIsNotNone(bkash)
        self.assertIsInstance(bkash, IPaymentRailAdapter)
        self.assertEqual(bkash.rail_name, "bkash")
        valid, _ = bkash.validate_account("01712345678")
        self.assertTrue(valid)
        invalid, err = bkash.validate_account("12345")
        self.assertFalse(invalid)
        self.assertIn("11-digit", str(err))
        self.assertEqual(bkash.mask_account("01712345678"), "017****5678")
        self.assertEqual(bkash.format_amount(15000), "150.00 BDT")

        # Nagad
        nagad = get_payment_rail_adapter("nagad")
        self.assertIsNotNone(nagad)
        self.assertIsInstance(nagad, IPaymentRailAdapter)
        valid, _ = nagad.validate_account("01898765432")
        self.assertTrue(valid)
        self.assertEqual(nagad.mask_account("01898765432"), "018****5432")

        # Bank
        bank = get_payment_rail_adapter("bank")
        self.assertIsNotNone(bank)
        self.assertIsInstance(bank, IPaymentRailAdapter)
        valid, _ = bank.validate_account("1234567890123")
        self.assertTrue(valid)
        invalid, _ = bank.validate_account("123")
        self.assertFalse(invalid)
        self.assertEqual(bank.mask_account("1234567890123"), "***0123")

        # Binance
        binance = get_payment_rail_adapter("binance")
        self.assertIsNotNone(binance)
        self.assertIsInstance(binance, IPaymentRailAdapter)
        # Binance Pay ID
        valid, _ = binance.validate_account("123456789")
        self.assertTrue(valid)
        # Binance Email
        valid, _ = binance.validate_account("trader@example.com")
        self.assertTrue(valid)
        invalid, _ = binance.validate_account("not_an_email_or_id")
        self.assertFalse(invalid)
        self.assertEqual(binance.mask_account("trader@example.com"), "tr***r@example.com")
        self.assertEqual(binance.mask_account("123456789"), "12****789")

    def test_payment_rail_registry_custom_registration(self) -> None:
        registry = PaymentRailRegistry()
        self.assertIn("bkash", registry.list_supported_rails())

        class CustomCryptoAdapter:
            @property
            def rail_name(self) -> str:
                return "polygon"

            @property
            def display_name(self) -> str:
                return "Polygon MATIC"

            def validate_account(self, account_number: str):
                return account_number.startswith("0x"), None

            def mask_account(self, account_number: str) -> str:
                return f"{account_number[:4]}...{account_number[-4:]}"

            def format_amount(self, amount_minor: int, currency: str = "MATIC") -> str:
                return f"{amount_minor} {currency}"

        custom = CustomCryptoAdapter()
        self.assertIsInstance(custom, IPaymentRailAdapter)
        registry.register(custom)
        self.assertIn("polygon", registry.list_supported_rails())
        self.assertEqual(registry.get("polygon").mask_account("0x123456789abcdef"), "0x12...cdef")

    def test_order_verifier_protocol_and_google_play_adapter(self) -> None:
        verifier = GooglePlayOrderVerifier(google_play_service=None)
        self.assertIsInstance(verifier, IOrderVerifier)

        # Valid order format
        valid, err, meta = verifier.verify_order({
            "order_id": "GPA.1234-5678-9012-34567",
            "product_id": "com.game.diamonds",
            "purchase_token": "token_abc_xyz",
        })
        self.assertTrue(valid)
        self.assertIsNone(err)
        self.assertEqual(meta["status"], "VERIFIED_STRUCTURALLY")

        # Invalid order format
        valid, err, _ = verifier.verify_order({
            "order_id": "INVALID-ORDER-1234",
            "product_id": "com.game.diamonds",
            "purchase_token": "token_abc_xyz",
        })
        self.assertFalse(valid)
        self.assertEqual(err, "invalid_order_id_format")

        # Missing token
        valid, err, _ = verifier.verify_order({
            "order_id": "GPA.1234-5678-9012-34567",
            "product_id": "com.game.diamonds",
        })
        self.assertFalse(valid)
        self.assertEqual(err, "missing_purchase_token")


if __name__ == "__main__":
    unittest.main()
