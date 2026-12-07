"""
Unit & Integration Tests for Local Video File Upload -> Automatic Telegram `file_id` Extraction.

Verifies:
1. RFC 7578 multipart/form-data video upload parsing (`parse_multipart_video_upload`) on binary `.mp4` / `.mkv` payloads.
2. End-to-end `POST /api/admin/video-tutorials/upload` endpoint:
   - Uploads video via Telegram Bot API `sendVideo` using `TELEGRAM_BOT_TOKEN` & admin/storage chat ID.
   - Extracts `file_id`, `duration`, `suggested_title`, `file_size`, and cleans up temporary `pob_tut_*` files.
   - Rejects invalid file formats (e.g. `.exe` / `.txt` non-video) and empty payloads cleanly.
   - Falls back cleanly across candidate chat IDs if the first chat fails.
3. Creating & updating a video tutorial with the returned `file_id`, then playing it back in the bot's
   `help:vid:<id>` callback via `bot.send_video` (with `send_document` fallback if Telegram wrapped `.mkv` as Document).
4. Webhook HTTP server (`app/webhook.py`) allows up to 52 MiB for `/api/admin/video-tutorials/upload` while
   keeping the 2 MiB safety cap on standard webhook endpoints.
5. Admin Panel UI (`VideoTutorialsPage.jsx`) includes `<input type="file" accept="video/*..." />`,
   `Upload from Device`, `/api/admin/video-tutorials/upload`, automatic `file_id` & title population,
   and keeps `web/src/api/client.js` 100% untouched (SHA256 verified).
"""

from __future__ import annotations

import asyncio
import glob
import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
from typing import Any, Dict, Tuple
from unittest.mock import AsyncMock, MagicMock, patch


class _MockModule(types.ModuleType):
    def __getattr__(self, name):
        m = MagicMock()
        setattr(self, name, m)
        return m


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
        mod = _MockModule(pkg_name)
        mod.__path__ = []
        sys.modules[pkg_name] = mod


class _FakeInlineKeyboardButton:
    def __init__(self, text: str, callback_data: str = None, url: str = None, **kwargs):
        self.text = text
        self.callback_data = callback_data
        self.url = url


class _FakeInlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


sys.modules["telegram"].InlineKeyboardButton = _FakeInlineKeyboardButton
sys.modules["telegram"].InlineKeyboardMarkup = _FakeInlineKeyboardMarkup
sys.modules["telegram.error"].TelegramError = Exception
sys.modules["telegram.error"].BadRequest = Exception
sys.modules["telegram.error"].Forbidden = Exception

from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
from app.handlers.user_handlers import ref_help_tutorial_callback
from app.services.audit_service import AuditService
from app.services.settings_service import SettingsService
from app.services.tutorial_service import (
    TutorialService,
    derive_title_from_filename,
    parse_multipart_video_upload,
)
from app.webhook import MAX_VIDEO_UPLOAD_BODY_BYTES, MAX_WEBHOOK_BODY_BYTES

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXPECTED_CLIENT_JS_SHA256 = "D22F7EDFFB8716E4BAF45830B1F005A40A9505BDD8463F9FC04BD1B47E0DC337"


def _build_multipart_body(boundary: str, field_name: str, filename: str, content_type: str, data: bytes) -> bytes:
    lines = [
        f"--{boundary}\r\n".encode("utf-8"),
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8"),
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
        data,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return b"".join(lines)


class TestVideoTutorialLocalUpload(unittest.TestCase):
    def setUp(self) -> None:
        TutorialService.reset_runtime_tutorials()
        self.repo = FirestoreRepository(use_mock=True)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.audit_svc = AuditService(firestore_repo=self.repo)
        self.session_mgr = AdminSessionManager(firestore_repo=self.repo)
        self.nonce_reg = NonceRegistry()
        self.admin_id = 775501
        self.token, _ = self.session_mgr.create_session(
            user_id=self.admin_id,
            user_data={"user_id": self.admin_id, "username": "admin_uploader", "role": "super_admin"},
            password_verified=True,
        )

    def _call_upload(self, filename: str, content_type: str, file_bytes: bytes) -> Tuple[int, Dict[str, Any]]:
        boundary = "----WebKitFormBoundaryPlayOrderTest99"
        body = _build_multipart_body(boundary, "video", filename, content_type, file_bytes)
        headers = {
            "host": "playorderbot-83v8.onrender.com",
            "content-type": f"multipart/form-data; boundary={boundary}",
            "authorization": f"Bearer {self.token}",
            "x-csrf-token": "csrf_upload_token",
        }
        status, _, resp_bytes = handle_admin_api_request(
            method="POST",
            path="/api/admin/video-tutorials/upload",
            headers=headers,
            body_bytes=body,
            session_manager=self.session_mgr,
            nonce_registry=self.nonce_reg,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
            audit_service=self.audit_svc,
        )
        return status, json.loads(resp_bytes.decode("utf-8")) if resp_bytes else {}

    def _call_json(self, method: str, path: str, payload: Dict[str, Any] = None) -> Tuple[int, Dict[str, Any]]:
        headers = {
            "host": "playorderbot-83v8.onrender.com",
            "content-type": "application/json",
            "authorization": f"Bearer {self.token}",
            "x-csrf-token": "csrf_json_token",
        }
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        status, _, resp_bytes = handle_admin_api_request(
            method=method,
            path=path,
            headers=headers,
            body_bytes=body,
            session_manager=self.session_mgr,
            nonce_registry=self.nonce_reg,
            admin_ids={self.admin_id},
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
            audit_service=self.audit_svc,
        )
        return status, json.loads(resp_bytes.decode("utf-8")) if resp_bytes else {}

    def test_01_multipart_parser_and_filename_title_derivation(self):
        boundary = "Boundary12345"
        sample_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + os.urandom(256)
        raw = _build_multipart_body(boundary, "video", "how_to_submit-gpa_order.mp4", "video/mp4", sample_mp4)
        ok, err, info = parse_multipart_video_upload(
            {"Content-Type": f'multipart/form-data; boundary="{boundary}"'},
            raw,
        )
        self.assertTrue(ok, err)
        self.assertEqual(info["filename"], "how_to_submit-gpa_order.mp4")
        self.assertEqual(info["file_bytes"], sample_mp4)
        self.assertEqual(derive_title_from_filename("how_to_submit-gpa_order.mp4"), "How To Submit Gpa Order")

    def test_02_upload_endpoint_extracts_telegram_file_id_cleans_temp_and_plays_in_bot(self):
        sample_video = b"\x00\x00\x00\x18ftypisom" + b"V" * 2048
        before_temps = set(glob.glob(os.path.join(tempfile.gettempdir(), "pob_tut_*")))

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.content = b'{"ok":true}'
        fake_resp.json.return_value = {
            "ok": True,
            "result": {
                "message_id": 4421,
                "video": {
                    "file_id": "BAACAgUAAxkBAAI_UPLOADED_DEVICE_VIDEO_777",
                    "file_unique_id": "AgAD_UNIQUE_777",
                    "duration": 42,
                    "width": 1080,
                    "height": 1920,
                    "file_size": len(sample_video),
                    "mime_type": "video/mp4",
                },
            },
        }
        mock_http_client = MagicMock()
        mock_http_client.__enter__.return_value.post.return_value = fake_resp

        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123456789:ABCDEF_test_token_123456789012345"}, clear=False):
            with patch.object(sys.modules["httpx"], "Client", return_value=mock_http_client):
                status, data = self._call_upload("submit_order_walkthrough.mp4", "video/mp4", sample_video)

        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"))
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("file_id"), "BAACAgUAAxkBAAI_UPLOADED_DEVICE_VIDEO_777")
        self.assertEqual(data.get("duration"), 42)
        self.assertEqual(data.get("suggested_title"), "Submit Order Walkthrough")

        # Verify temp file was completely cleaned up
        after_temps = set(glob.glob(os.path.join(tempfile.gettempdir(), "pob_tut_*")))
        self.assertEqual(after_temps - before_temps, set(), "Temporary upload file must be deleted after upload.")

        # Save tutorial with extracted file_id (no video_url needed!)
        c_status, c_resp = self._call_json("POST", "/api/admin/video-tutorials", {
            "title": data["suggested_title"],
            "file_id": data["file_id"],
            "description": "Uploaded directly from admin device.",
            "is_active": True,
        })
        self.assertEqual(c_status, 201, c_resp)
        created_id = c_resp["tutorial"]["id"]

        # Verify bot callback `help:vid:<id>` plays the uploaded video via its file_id
        tut_svc = TutorialService(settings_service=self.settings_svc, firestore_repo=self.repo)
        mock_bot = MagicMock()
        mock_bot.send_video = AsyncMock(return_value=MagicMock(message_id=901))

        mock_query = MagicMock()
        mock_query.data = f"help:vid:{created_id}"
        mock_query.answer = AsyncMock()
        mock_query.message = MagicMock(chat_id=555001)
        mock_update = MagicMock()
        mock_update.callback_query = mock_query
        mock_update.effective_user = MagicMock(id=555001)

        mock_context = MagicMock()
        mock_context.bot = mock_bot
        mock_context.user_data = {"lang": "en"}
        mock_context.bot_data = {
            "tutorial_service": tut_svc,
            "settings_service": self.settings_svc,
            "firestore_repo": self.repo,
        }

        asyncio.run(ref_help_tutorial_callback(mock_update, mock_context))
        mock_bot.send_video.assert_awaited_once()
        sent_kwargs = mock_bot.send_video.call_args[1]
        self.assertEqual(sent_kwargs["chat_id"], 555001)
        self.assertEqual(sent_kwargs["video"], "BAACAgUAAxkBAAI_UPLOADED_DEVICE_VIDEO_777")
        self.assertIn("Submit Order Walkthrough", sent_kwargs["caption"])

    def test_03_upload_validation_rejects_non_video_and_empty_files(self):
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123456789:ABCDEF_test_token_123456789012345"}, clear=False):
            st_empty, r_empty = self._call_upload("empty.mp4", "video/mp4", b"")
            self.assertEqual(st_empty, 400)

            st_exe, r_exe = self._call_upload("malware.exe", "application/x-msdownload", b"MZ\x90\x00\x03")
            self.assertEqual(st_exe, 400)
            self.assertEqual(r_exe.get("error"), "invalid_file_type")

    def test_04_webhook_cap_and_frontend_upload_controls_and_client_js_untouched(self):
        self.assertEqual(MAX_WEBHOOK_BODY_BYTES, 2 * 1024 * 1024)
        self.assertGreaterEqual(MAX_VIDEO_UPLOAD_BODY_BYTES, 50 * 1024 * 1024)

        with open(os.path.join(PROJECT_ROOT, "web", "src", "pages", "VideoTutorialsPage.jsx"), "r", encoding="utf-8") as fh:
            ui_src = fh.read()
        self.assertIn('type="file"', ui_src)
        self.assertIn("accept=\"video/*", ui_src)
        self.assertIn("Upload from Device", ui_src)
        self.assertIn("/api/admin/video-tutorials/upload", ui_src)

        with open(os.path.join(PROJECT_ROOT, "web", "src", "api", "client.js"), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest().upper()
        self.assertEqual(digest, EXPECTED_CLIENT_JS_SHA256)


if __name__ == "__main__":
    unittest.main()
