import unittest
import os
import sys
import types
from unittest.mock import MagicMock, AsyncMock, patch

# Ensure test mocks for external modules
class MockModule(types.ModuleType):
    def __getattr__(self, name):
        mock_obj = MagicMock()
        setattr(self, name, mock_obj)
        return mock_obj

for pkg_name in [
    "dotenv",
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "google",
    "google.oauth2",
    "googleapiclient",
    "httpx",
]:
    if pkg_name not in sys.modules:
        mod = MockModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod

class MockInlineKeyboardButton:
    def __init__(self, text, callback_data=None, **kwargs):
        self.text = text
        self.callback_data = callback_data

class MockInlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard

sys.modules["telegram"].InlineKeyboardButton = MockInlineKeyboardButton
sys.modules["telegram"].InlineKeyboardMarkup = MockInlineKeyboardMarkup
sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from app.database.sqlite_repo import SQLiteRepository
from app.services.user_service import UserService
from app.services.payout_service import PayoutService
from app.services.payment_method_service import PaymentMethodService
from app.handlers.user_handlers import _render_payment_methods_screen, ref_withdraw_callback


class TestDailyLimitsAndPaymentMethodsScreen(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.database.daos.payment_method_dao import PaymentMethodDAO
        PaymentMethodDAO.invalidate_cache()
        self.repo = SQLiteRepository(use_mock=True)
        self.pm_svc = PaymentMethodService(firestore_repo=self.repo)
        self.payout_svc = PayoutService(firestore_repo=self.repo, payment_method_service=self.pm_svc)
        self.user_svc = UserService(firestore_repo=self.repo)

    def test_daily_limit_reached_message_copy_in_payout_service(self):
        """PayoutService returns updated copy indicating user can try again tomorrow or use another payment method."""
        user_id = 112233
        self.user_svc.get_or_create_user(telegram_id=user_id, username="limit_user", first_name="LimitUser")
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 5000, "pending_paisa": 0}

        # Configure bkash method limit = 1
        self.pm_svc.update_method(
            method_id="bkash_personal",
            payload={"status": "active", "daily_limit_count": 1},
            actor_id="admin_1",
        )

        # First payout succeeds
        ok1, msg1, _ = self.payout_svc.request_payout(
            user_id=user_id,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01712345678",
            min_payout_paisa=5000,
        )
        self.assertTrue(ok1, f"First payout should succeed: {msg1}")

        # Top up balance for second payout attempt
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 5000, "pending_paisa": 0}

        # Second payout hits daily limit
        ok2, msg2, _ = self.payout_svc.request_payout(
            user_id=user_id,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01712345678",
            min_payout_paisa=5000,
        )
        self.assertFalse(ok2)
        self.assertIn("DAILY_LIMIT_REACHED", msg2)
        self.assertIn("Daily withdrawal limit reached for bKash", msg2)
        self.assertIn("1 withdrawal(s) per day", msg2)
        self.assertIn("You can try again tomorrow or use another available payment method.", msg2)

    def test_overall_daily_limit_reached_message_copy_in_payout_service(self):
        """Overall daily withdrawal limit reached message contains updated copy."""
        user_id = 445566
        self.user_svc.get_or_create_user(telegram_id=user_id, username="overall_user", first_name="OverallUser")
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 5000, "pending_paisa": 0}
        self.repo.update_user(user_id, daily_withdrawal_limit_count=1)

        # First payout
        ok1, _, _ = self.payout_svc.request_payout(
            user_id=user_id,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01712345678",
            min_payout_paisa=5000,
        )
        self.assertTrue(ok1)

        # Top up balance for second payout attempt
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 5000, "pending_paisa": 0}

        # Second payout
        ok2, msg2, _ = self.payout_svc.request_payout(
            user_id=user_id,
            amount_paisa=5000,
            payment_method="Nagad",
            recipient_wallet="01812345678",
            min_payout_paisa=5000,
        )
        self.assertFalse(ok2)
        self.assertIn("DAILY_LIMIT_REACHED", msg2)
        self.assertIn("Daily withdrawal limit reached", msg2)
        self.assertIn("1 withdrawal(s) per day", msg2)
        self.assertIn("You can try again tomorrow or use another available payment method.", msg2)

    async def test_bot_payment_methods_screen_displays_daily_allowance_and_used_count(self):
        """_render_payment_methods_screen displays configured daily limits, used count, and remaining allowance."""
        user_id = 778899
        self.user_svc.get_or_create_user(telegram_id=user_id, username="display_user", first_name="DisplayUser")
        self.repo._mock_data["balances"][str(user_id)] = {"available_paisa": 5000, "pending_paisa": 0}
        self.user_svc.set_user_payment_method(telegram_id=user_id, method_type="bkash", account_value="01799887766")
        self.user_svc.set_user_payment_method(telegram_id=user_id, method_type="nagad", account_value="01899887766")

        # Configure bKash method daily limit = 3
        self.pm_svc.update_method(
            method_id="bkash_personal",
            payload={"status": "active", "daily_limit_count": 3},
            actor_id="admin_1",
        )

        # User-specific override on Nagad = 5
        self.repo.update_user(user_id, daily_method_limits={"nagad": 5})

        # Record 1 payout for bKash today
        ok, _, _ = self.payout_svc.request_payout(
            user_id=user_id,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01799887766",
            min_payout_paisa=5000,
        )
        self.assertTrue(ok)

        # Mock Telegram Update & Context
        mock_user = MagicMock(id=user_id, username="display_user", first_name="DisplayUser")
        mock_message = MagicMock()
        mock_message.reply_text = AsyncMock()
        mock_update = MagicMock(effective_user=mock_user, effective_message=mock_message)
        mock_context = MagicMock()
        mock_context.user_data = {}
        mock_context.bot_data = {
            "user_service": self.user_svc,
            "payment_method_service": self.pm_svc,
            "payout_service": self.payout_svc,
            "firestore_repo": self.repo,
        }

        await _render_payment_methods_screen(mock_update, mock_context)

        mock_message.reply_text.assert_called_once()
        rendered_text = mock_message.reply_text.call_args[0][0]

        # Check bKash display: limit 3, used 1, remaining 2
        self.assertIn("bKash: `01799887766`", rendered_text)
        self.assertIn("Daily Limit: 3 per day (Used: 1, Remaining: 2)", rendered_text)

        # Check Nagad display: limit 5, used 0, remaining 5
        self.assertIn("Nagad: `01899887766`", rendered_text)
        self.assertIn("Daily Limit: 5 per day (Used: 0, Remaining: 5)", rendered_text)

    async def test_bot_payment_methods_screen_displays_unlimited_when_no_limit(self):
        """Methods without configured limit show Unlimited."""
        user_id = 991122
        repo2 = SQLiteRepository(use_mock=True)
        pm_svc2 = PaymentMethodService(firestore_repo=repo2)
        payout_svc2 = PayoutService(firestore_repo=repo2, payment_method_service=pm_svc2)
        user_svc2 = UserService(firestore_repo=repo2)

        user_svc2.get_or_create_user(telegram_id=user_id, username="unlimited_user", first_name="Unlimited")
        user_svc2.set_user_payment_method(telegram_id=user_id, method_type="bkash", account_value="01711223344")

        mock_user = MagicMock(id=user_id, username="unlimited_user", first_name="Unlimited")
        mock_message = MagicMock()
        mock_message.reply_text = AsyncMock()
        mock_update = MagicMock(effective_user=mock_user, effective_message=mock_message)
        mock_context = MagicMock()
        mock_context.user_data = {}
        mock_context.bot_data = {
            "user_service": user_svc2,
            "payment_method_service": pm_svc2,
            "payout_service": payout_svc2,
            "firestore_repo": repo2,
        }

        await _render_payment_methods_screen(mock_update, mock_context)

        rendered_text = mock_message.reply_text.call_args[0][0]
        self.assertIn("bKash: `01711223344`", rendered_text)
        self.assertIn("Daily Limit: Unlimited (Used today: 0)", rendered_text)


if __name__ == "__main__":
    unittest.main()
