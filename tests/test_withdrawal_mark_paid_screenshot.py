# -*- coding: utf-8 -*-
"""Unit tests verifying optional payment screenshot upload and Telegram delivery for withdrawal mark-paid."""

import base64
import json
import os
import sys
import types
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

# Mock external optional dependencies if not installed
for pkg_name in ["google", "google.oauth2", "googleapiclient", "httpx"]:
    if pkg_name not in sys.modules:
        mod = types.ModuleType(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod
if not hasattr(sys.modules["httpx"], "Client"):
    sys.modules["httpx"].Client = MagicMock()
for submod in ["google.oauth2.service_account", "googleapiclient.discovery", "googleapiclient.errors"]:
    if submod not in sys.modules:
        sys.modules[submod] = MagicMock()

from app.handlers.admin_api import (
    AdminSessionManager,
    NonceRegistry,
    handle_admin_api_request,
    _safe_send_telegram_notification,
    reset_session_runtime,
)


class TestWithdrawalMarkPaidScreenshot(unittest.TestCase):
    """Verifies that payment proof screenshot upload is optional, properly stored, and delivered via Telegram."""

    def setUp(self):
        reset_session_runtime()
        self.mock_repo = MagicMock()
        self.mock_payout_service = MagicMock()
        self.mock_audit_service = MagicMock()
        self.admin_id = 99887766
        self.bot_token = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"

        self.session_mgr = AdminSessionManager()
        self.nonce_reg = NonceRegistry()

        raw_token, self.admin_session = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"id": self.admin_id, "first_name": "SuperAdmin", "username": "admin_boss", "roles": ["super_admin"]},
            password_verified=True,
        )
        self.auth_headers = {
            "Authorization": f"Bearer {raw_token}",
            "Content-Type": "application/json",
        }

        # Sample base64 image (1x1 PNG)
        self.sample_png_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        self.sample_data_url = f"data:image/png;base64,{self.sample_png_b64}"

    def dispatch(self, path: str, body: dict) -> tuple:
        body_bytes = json.dumps(body).encode("utf-8")

        return handle_admin_api_request(
            method="POST",
            path=path,
            headers=self.auth_headers,
            body_bytes=body_bytes,
            bot_token=self.bot_token,
            admin_ids={self.admin_id},
            session_manager=self.session_mgr,
            nonce_registry=self.nonce_reg,
            firestore_repo=self.mock_repo,
            payout_service=self.mock_payout_service,
            audit_service=self.mock_audit_service,
        )

    @patch("app.handlers.admin_api._safe_send_telegram_notification")
    def test_mark_paid_with_optional_screenshot_success(self, mock_send_notif):
        """When an admin attaches a screenshot, it is stored on the payout and delivered with photo_base64."""
        self.mock_repo.get_payout_by_code.return_value = {
            "payout_code": "WTH-SS-001",
            "user_id": 12345678,
            "status": "APPROVED",
            "amount_minor": 150000,
            "payment_method": "bKash",
        }
        self.mock_payout_service.admin_process_payout.return_value = (True, "PAID")

        status, _, body = self.dispatch(
            "/api/admin/withdrawals/WTH-SS-001/mark-paid",
            body={
                "payment_reference": "TRX-SS-999111",
                "review_note": "Paid via bKash Merchant App",
                "screenshot_base64": self.sample_data_url,
                "screenshot_filename": "bKash_receipt.png",
            },
        )

        self.assertEqual(status, 200)
        resp_data = json.loads(body.decode("utf-8"))
        self.assertTrue(resp_data["success"])

        # Payout service called with PAID
        self.mock_payout_service.admin_process_payout.assert_called_once_with(
            payout_code="WTH-SS-001",
            admin_telegram_id=self.admin_id,
            decision="PAID",
            payment_reference="TRX-SS-999111",
            review_note="Paid via bKash Merchant App",
        )

        # Repository updated with metadata only (base64 proof image is NOT persisted in DB)
        self.mock_repo.update_payout.assert_called_once()
        update_kwargs = self.mock_repo.update_payout.call_args[1]
        self.assertNotIn("proof_screenshot_base64", update_kwargs)
        self.assertNotIn("screenshot_base64", update_kwargs)
        self.assertNotIn("payment_proof_base64", update_kwargs)
        self.assertEqual(update_kwargs["has_proof_screenshot"], False)
        self.assertEqual(update_kwargs["proof_filename"], "bKash_receipt.png")

        # Caches invalidated
        self.mock_repo.invalidate_withdrawals_cache.assert_called_once()
        self.mock_repo.invalidate_users_cache.assert_called_once_with(12345678)

        # Telegram notification sent with photo_base64
        mock_send_notif.assert_called_once()
        notif_chat_id = mock_send_notif.call_args[0][0]
        notif_text = mock_send_notif.call_args[0][1]
        notif_photo = mock_send_notif.call_args[1].get("photo_base64")

        self.assertEqual(notif_chat_id, 12345678)
        self.assertIn("WTH-SS-001", notif_text)
        self.assertIn("TRX-SS-999111", notif_text)
        self.assertIn("1500.00 BDT", notif_text)
        self.assertIn("Payment receipt screenshot attached above", notif_text)
        self.assertEqual(notif_photo, self.sample_data_url)

    @patch("app.handlers.admin_api._safe_send_telegram_notification")
    def test_mark_paid_without_screenshot_success(self, mock_send_notif):
        """When screenshot is omitted, mark paid succeeds smoothly and sends text notification."""
        self.mock_repo.get_payout_by_code.return_value = {
            "payout_code": "WTH-NOSS-002",
            "user_id": 87654321,
            "status": "APPROVED",
            "amount_minor": 50000,
            "payment_method": "Nagad",
        }
        self.mock_payout_service.admin_process_payout.return_value = (True, "PAID")

        status, _, body = self.dispatch(
            "/api/admin/withdrawals/WTH-NOSS-002/mark-paid",
            body={
                "payment_reference": "TRX-NOSS-777",
                "review_note": "Direct bank transfer",
            },
        )

        self.assertEqual(status, 200)
        resp_data = json.loads(body.decode("utf-8"))
        self.assertTrue(resp_data["success"])

        # Payout service called
        self.mock_payout_service.admin_process_payout.assert_called_once()

        # update_payout is NOT called to store proof screenshot when omitted
        self.mock_repo.update_payout.assert_not_called()

        # Caches still invalidated cleanly
        self.mock_repo.invalidate_withdrawals_cache.assert_called_once()
        self.mock_repo.invalidate_users_cache.assert_called_once_with(87654321)

        # Telegram notification sent without photo
        mock_send_notif.assert_called_once()
        notif_text = mock_send_notif.call_args[0][1]
        notif_photo = mock_send_notif.call_args[1].get("photo_base64")

        self.assertIn("WTH-NOSS-002", notif_text)
        self.assertIn("500.00 BDT", notif_text)
        self.assertNotIn("Payment receipt screenshot attached above", notif_text)
        self.assertIsNone(notif_photo)

    @patch("app.handlers.admin_api.os.getenv")
    def test_safe_send_telegram_notification_fallback_handles_photo_cleanly(self, mock_getenv):
        """_safe_send_telegram_notification falls back cleanly to HTTP sendPhoto or sendMessage."""
        mock_getenv.return_value = "fake-token:123456"

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value.__enter__.return_value = mock_client
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_client.post.return_value = mock_resp

            # With photo
            _safe_send_telegram_notification(
                chat_id=11223344,
                message_text="Test notification text",
                photo_base64=self.sample_png_b64,
            )

            mock_client.post.assert_called_once()
            call_url = mock_client.post.call_args[0][0]
            self.assertIn("sendPhoto", call_url)

            # Without photo
            mock_client.reset_mock()
            _safe_send_telegram_notification(
                chat_id=11223344,
                message_text="Plain text notification",
                photo_base64=None,
            )
            mock_client.post.assert_called_once()
            call_url2 = mock_client.post.call_args[0][0]
            self.assertIn("sendMessage", call_url2)

    @patch("app.handlers.admin_api._safe_send_telegram_notification")
    def test_mark_paid_resolves_prefixed_and_nested_telegram_id(self, mock_send_notif):
        """Mark Paid resolves numeric Telegram ID from 'user_<id>' string or nested user/telegram_id fields."""
        self.mock_repo.get_payout_by_code.return_value = {
            "payout_code": "WTH-PREFIX-003",
            "user_id": "user_55443322",
            "status": "APPROVED",
            "amount_minor": 75000,
            "payment_method": "bKash",
        }
        self.mock_payout_service.admin_process_payout.return_value = (True, "PAID")

        status, _, body = self.dispatch(
            "/api/admin/withdrawals/WTH-PREFIX-003/mark-paid",
            body={
                "payment_reference": "TRX-PREFIX-333",
                "screenshot_base64": self.sample_data_url,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body.decode("utf-8"))["success"])
        mock_send_notif.assert_called_once()
        self.assertEqual(mock_send_notif.call_args[0][0], 55443322)
        self.assertEqual(mock_send_notif.call_args[1]["photo_base64"], self.sample_data_url)

    def test_safe_send_telegram_notification_falls_through_when_bot_app_fails_and_supports_url(self):
        """If _bot_app fails, _safe_send_telegram_notification falls through to httpx API with bot_token and supports URLs."""
        fake_webhook = types.ModuleType("app.webhook")
        fake_bot = MagicMock()
        fake_webhook._bot_app = types.SimpleNamespace(bot=fake_bot)
        fake_webhook._run_coro = MagicMock(side_effect=RuntimeError("Event loop is closed"))

        with patch.dict(sys.modules, {"app.webhook": fake_webhook}):
            with patch("httpx.Client") as mock_client_cls:
                mock_client = MagicMock()
                mock_client_cls.return_value.__enter__.return_value = mock_client
                mock_resp = MagicMock()
                mock_resp.status_code = 200
                mock_client.post.return_value = mock_resp

                _safe_send_telegram_notification(
                    chat_id="user_998877",
                    message_text="Paid!",
                    photo_base64="https://example.com/proof.jpg",
                    bot_token="explicit-bot-token:XYZ",
                )

                mock_client.post.assert_called_once()
                call_url = mock_client.post.call_args[0][0]
                self.assertIn("explicit-bot-token:XYZ/sendPhoto", call_url)
                self.assertEqual(mock_client.post.call_args[1]["json"]["chat_id"], "998877")
                self.assertEqual(mock_client.post.call_args[1]["json"]["photo"], "https://example.com/proof.jpg")

    @patch("app.handlers.admin_api._safe_send_telegram_notification", return_value=True)
    def test_mark_paid_resolves_internal_user_id_via_repo_telegram_id(self, mock_send_notif):
        """When payout.user_id is an internal DB row ID, mark-paid resolves the user's telegram_id from repo."""
        self.mock_repo.get_payout_by_code.return_value = {
            "payout_code": "WTH-INT-004",
            "user_id": 42,
            "status": "APPROVED",
            "amount_minor": 60000,
            "payment_method": "Nagad",
        }
        self.mock_repo.get_user.return_value = {
            "id": 42,
            "telegram_id": 777666555,
            "username": "real_user",
        }
        self.mock_payout_service.admin_process_payout.return_value = (True, "PAID")

        status, _, body = self.dispatch(
            "/api/admin/withdrawals/WTH-INT-004/mark-paid",
            body={"payment_reference": "TRX-INT-444"},
        )
        self.assertEqual(status, 200)
        resp_data = json.loads(body.decode("utf-8"))
        self.assertTrue(resp_data["success"])
        self.assertTrue(resp_data["notification_sent"])
        mock_send_notif.assert_called_once()
        self.assertEqual(mock_send_notif.call_args[0][0], 777666555)

    @patch("app.handlers.admin_api._safe_send_telegram_notification", return_value=True)
    def test_mark_paid_real_sqlite_repository_no_unbound_uid_error(self, mock_send_notif):
        """End-to-end SQLiteRepository atomic_complete_payout via mark-paid succeeds without UnboundLocalError on uid."""
        import tempfile
        from app.database.sqlite_repo import SQLiteRepository
        from app.services.payout_service import PayoutService

        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = os.path.join(tmpdir, "test_mark_paid.sqlite")
            repo = SQLiteRepository(db_path=db_file)
            ps = PayoutService(firestore_repo=repo)

            uid = 556677889
            repo.get_or_create_user(telegram_id=uid, username="e2e_paid_user", first_name="PaidUser")
            repo.atomic_credit_order(
                user_id=uid,
                order_code="ORD-E2E-PAID-1",
                amount_minor=15000,
                item_type="GPC",
                order_updates={
                    "order_id_normalized": "GPA.5555-6666-7777-88888",
                    "submission_status": "APPROVED",
                    "financial_status": "CREDITED",
                    "reward_amount_minor": 15000,
                    "created_at": "2026-12-02T10:00:00Z",
                },
            )
            ok_req, msg_req, payout = ps.request_payout(
                user_id=uid,
                amount_paisa=15000,
                payment_method="bKash",
                recipient_wallet="01711000111",
                min_payout_paisa=5000,
            )
            self.assertTrue(ok_req, msg_req)
            p_code = payout["payout_code"]

            status, _, body = handle_admin_api_request(
                method="POST",
                path=f"/api/admin/withdrawals/{p_code}/mark-paid",
                headers=self.auth_headers,
                body_bytes=json.dumps({
                    "payment_reference": "TRX-SQLITE-OK",
                    "screenshot_base64": self.sample_data_url,
                }).encode("utf-8"),
                bot_token=self.bot_token,
                admin_ids={self.admin_id},
                session_manager=self.session_mgr,
                nonce_registry=self.nonce_reg,
                firestore_repo=repo,
                payout_service=ps,
                audit_service=self.mock_audit_service,
            )

            self.assertEqual(status, 200, body.decode("utf-8"))
            resp_data = json.loads(body.decode("utf-8"))
            self.assertTrue(resp_data["success"])
            self.assertTrue(resp_data["notification_sent"])
            updated_p = repo.get_payout_by_code(p_code)
            self.assertEqual(updated_p["status"], "PAID")
            bal = repo.get_balance(uid)
            self.assertEqual(bal["reserved_paisa"], 0)
            self.assertEqual(bal["lifetime_paid_paisa"], 15000)
            mock_send_notif.assert_called_once()
            self.assertEqual(mock_send_notif.call_args[0][0], uid)


if __name__ == "__main__":
    unittest.main()
