"""
Unit and integration tests for Admin Mini App routing demultiplexer (Phase 1).

Verifies safe demultiplexing in app/webhook.py across:
- GET /health and status probes
- POST /webhook Telegram updates
- /api/admin/* API boundary dispatch
- /admin/assets/* static frontend asset serving with traversal protection
- /admin and /admin/* SPA fallback with CSP and security headers
- 404 and 405 handling on unknown routes and unsupported methods
- WebhookHTTPRequestHandler HTTP wire compliance (including OPTIONS)
"""

import io
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from app.webhook import (
    ADMIN_CSP_HEADER,
    HEALTH_JSON,
    STATIC_MIME_TYPES,
    WebhookHTTPRequestHandler,
    _safe_resolve_asset_path,
    dispatch_admin_api_request,
    get_frontend_dist_dir,
    handle_webhook_request,
    reset_webhook_runtime,
)


class MockSocket:
    """Mock socket for testing WebhookHTTPRequestHandler over simulated HTTP wire."""

    def __init__(self, request_bytes: bytes):
        self.rfile = io.BytesIO(request_bytes)
        self.wfile = io.BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        if "b" in mode:
            if "r" in mode:
                return self.rfile
            return self.wfile
        raise ValueError("Only binary mode supported")

    def sendall(self, data: bytes) -> None:
        self.wfile.write(data)


def _simulate_wire_request(raw_request: bytes) -> tuple[int, dict[str, str], bytes]:
    """Runs a simulated HTTP request through WebhookHTTPRequestHandler and returns (status, headers, body)."""
    sock = MockSocket(raw_request)
    handler = WebhookHTTPRequestHandler(sock, ("127.0.0.1", 54321), None)  # type: ignore
    raw_response = sock.wfile.getvalue()

    parts = raw_response.split(b"\r\n\r\n", 1)
    header_block = parts[0].decode("utf-8", errors="replace")
    body = parts[1] if len(parts) > 1 else b""

    lines = header_block.split("\r\n")
    status_line = lines[0]
    status_code = int(status_line.split(" ")[1])

    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    return status_code, headers, body


class TestAdminRoutingDemultiplexer(unittest.TestCase):
    """Test suite for Phase 1 routing and ingress demultiplexing."""

    def setUp(self):
        reset_webhook_runtime()
        self.test_dir = tempfile.mkdtemp(prefix="playorderbot_web_dist_")
        self.assets_dir = os.path.join(self.test_dir, "assets")
        os.makedirs(self.assets_dir, exist_ok=True)

        # Create sample frontend dist files
        self.index_html_content = b"<!DOCTYPE html><html><head><title>Admin</title></head><body><div id='root'></div></body></html>"
        with open(os.path.join(self.test_dir, "index.html"), "wb") as f:
            f.write(self.index_html_content)

        self.sample_js_content = b"console.log('Admin App');"
        with open(os.path.join(self.assets_dir, "app-main.js"), "wb") as f:
            f.write(self.sample_js_content)

        self.sample_css_content = b"body { margin: 0; background-color: #0f172a; }"
        with open(os.path.join(self.assets_dir, "style-main.css"), "wb") as f:
            f.write(self.sample_css_content)

        self.sample_svg_content = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"
        with open(os.path.join(self.assets_dir, "icon.svg"), "wb") as f:
            f.write(self.sample_svg_content)

        self.env_patcher = patch.dict(os.environ, {"ADMIN_WEB_DIST_DIR": self.test_dir})
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()
        shutil.rmtree(self.test_dir, ignore_errors=True)
        reset_webhook_runtime()

    # -------------------------------------------------------------------------
    # 1. Health check & status probes
    # -------------------------------------------------------------------------
    def test_health_check_routes(self):
        """GET and HEAD on /, /health, /webhook, /api/webhook return 200 OK."""
        for path in ("/", "/health", "/webhook", "/api/webhook"):
            status, headers, body = handle_webhook_request("GET", path, {}, b"")
            self.assertEqual(status, 200, f"Failed on path {path}")
            self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(json.loads(body.decode("utf-8")), {"status": "ok", "service": "PlayOrderBot"})

            # HEAD returns empty body
            h_status, h_headers, h_body = handle_webhook_request("HEAD", path, {}, b"")
            self.assertEqual(h_status, 200)
            self.assertEqual(h_body, b"")

    def test_health_rejects_non_get_head_methods(self):
        """POST, PUT, DELETE on /health return 405 Method Not Allowed."""
        for method in ("POST", "PUT", "DELETE"):
            status, headers, body = handle_webhook_request(method, "/health", {}, b"")
            self.assertEqual(status, 405)
            self.assertEqual(json.loads(body.decode("utf-8")), {"error": "method_not_allowed"})

    # -------------------------------------------------------------------------
    # 2. Static frontend assets (/admin/assets/*)
    # -------------------------------------------------------------------------
    def test_static_asset_serving_javascript(self):
        """GET /admin/assets/*.js serves JS with immutable cache and nosniff."""
        status, headers, body = handle_webhook_request("GET", "/admin/assets/app-main.js", {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/javascript; charset=utf-8")
        self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(body, self.sample_js_content)

    def test_static_asset_serving_css(self):
        """GET /admin/assets/*.css serves CSS with immutable cache."""
        status, headers, body = handle_webhook_request("GET", "/admin/assets/style-main.css", {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/css; charset=utf-8")
        self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
        self.assertEqual(body, self.sample_css_content)

    def test_static_asset_serving_svg(self):
        """GET /admin/assets/*.svg serves SVG with immutable cache."""
        status, headers, body = handle_webhook_request("GET", "/admin/assets/icon.svg", {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
        self.assertEqual(body, self.sample_svg_content)

    def test_static_asset_head_request(self):
        """HEAD /admin/assets/*.js returns 200 with empty body."""
        status, headers, body = handle_webhook_request("HEAD", "/admin/assets/app-main.js", {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/javascript; charset=utf-8")
        self.assertEqual(body, b"")

    def test_static_asset_strips_query_string(self):
        """GET /admin/assets/app-main.js?v=999 correctly serves file."""
        status, headers, body = handle_webhook_request("GET", "/admin/assets/app-main.js?v=999", {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(body, self.sample_js_content)

    def test_static_asset_missing_file_returns_404(self):
        """GET /admin/assets/nonexistent.js returns 404."""
        status, headers, body = handle_webhook_request("GET", "/admin/assets/nonexistent.js", {}, b"")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body.decode("utf-8")), {"error": "not_found"})

    def test_static_asset_rejects_mutating_methods(self):
        """POST, PUT, DELETE on /admin/assets/* return 405 Method Not Allowed."""
        for method in ("POST", "PUT", "DELETE"):
            status, _, body = handle_webhook_request(method, "/admin/assets/app-main.js", {}, b"{}")
            self.assertEqual(status, 405)
            self.assertEqual(json.loads(body.decode("utf-8")), {"error": "method_not_allowed"})

    def test_static_asset_bare_path_returns_404(self):
        """GET /admin/assets and /admin/assets/ return 404 (no directory indexing)."""
        for path in ("/admin/assets", "/admin/assets/"):
            status, _, _ = handle_webhook_request("GET", path, {}, b"")
            self.assertEqual(status, 404)

    # -------------------------------------------------------------------------
    # 3. Path traversal security checks
    # -------------------------------------------------------------------------
    def test_path_traversal_dot_dot_blocked(self):
        """Path traversal attempts with ../ are blocked with 403 Forbidden."""
        status, _, body = handle_webhook_request("GET", "/admin/assets/../../config.py", {}, b"")
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body.decode("utf-8"))["error"], "forbidden")

    def test_path_traversal_url_encoded_blocked(self):
        """URL-encoded traversal attempts (%2e%2e%2f) are blocked with 403 Forbidden."""
        for traversal in (
            "/admin/assets/%2e%2e%2f%2e%2e%2fconfig.py",
            "/admin/assets/..%2f..%2fbot.py",
            "/admin/assets/%2e%2e/index.html",
        ):
            status, _, body = handle_webhook_request("GET", traversal, {}, b"")
            self.assertEqual(status, 403, f"Failed on traversal: {traversal}")
            self.assertEqual(json.loads(body.decode("utf-8"))["error"], "forbidden")

    def test_path_traversal_null_byte_blocked(self):
        """Null byte injection in static asset paths is blocked."""
        status, _, body = handle_webhook_request("GET", "/admin/assets/app.js%00.png", {}, b"")
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body.decode("utf-8"))["error"], "forbidden")

    def test_safe_resolve_asset_path_helper(self):
        """Direct verification of _safe_resolve_asset_path invariants."""
        # Valid asset path
        valid = _safe_resolve_asset_path(self.assets_dir, "app-main.js")
        self.assertEqual(valid, os.path.join(self.assets_dir, "app-main.js"))

        # Valid nested asset path
        valid_nested = _safe_resolve_asset_path(self.assets_dir, "sub/chunk.js")
        self.assertEqual(valid_nested, os.path.join(self.assets_dir, "sub", "chunk.js"))

        # Traversal attempts return None
        self.assertIsNone(_safe_resolve_asset_path(self.assets_dir, "../index.html"))
        self.assertIsNone(_safe_resolve_asset_path(self.assets_dir, "../../secret.txt"))
        self.assertIsNone(_safe_resolve_asset_path(self.assets_dir, "C:/Windows/win.ini"))
        self.assertIsNone(_safe_resolve_asset_path(self.assets_dir, ""))
        self.assertIsNone(_safe_resolve_asset_path(self.assets_dir, "\x00invalid"))

    # -------------------------------------------------------------------------
    # 4. Admin SPA fallback routing (/admin and /admin/*)
    # -------------------------------------------------------------------------
    def test_spa_fallback_serves_index_html_with_security_headers(self):
        """GET on /admin, /admin/, /admin/overview serves index.html with strict security headers."""
        for path in ("/admin", "/admin/", "/admin/overview", "/admin/analytics", "/admin/orders/view"):
            status, headers, body = handle_webhook_request("GET", path, {}, b"")
            self.assertEqual(status, 200, f"Failed on path {path}")
            self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
            self.assertEqual(headers["Cache-Control"], "no-cache, no-store, must-revalidate")
            self.assertEqual(headers["Content-Security-Policy"], ADMIN_CSP_HEADER)
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["Referrer-Policy"], "strict-origin-when-cross-origin")
            # Must NOT contain X-Frame-Options: DENY (which would break Telegram Web App iframes)
            self.assertNotIn("X-Frame-Options", headers)
            self.assertEqual(body, self.index_html_content)

    def test_spa_fallback_head_request(self):
        """HEAD /admin/overview returns 200 with empty body and all security headers."""
        status, headers, body = handle_webhook_request("HEAD", "/admin/overview", {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertEqual(headers["Content-Security-Policy"], ADMIN_CSP_HEADER)

    def test_spa_fallback_rejects_mutating_methods(self):
        """POST, PUT, DELETE on /admin/* return 405 Method Not Allowed."""
        for method in ("POST", "PUT", "DELETE"):
            status, _, body = handle_webhook_request(method, "/admin/overview", {}, b"{}")
            self.assertEqual(status, 405)
            self.assertEqual(json.loads(body.decode("utf-8")), {"error": "method_not_allowed"})

    def test_spa_fallback_when_index_html_missing(self):
        """If index.html is missing, returns 404 with frontend_not_built error."""
        os.remove(os.path.join(self.test_dir, "index.html"))
        status, _, body = handle_webhook_request("GET", "/admin/overview", {}, b"")
        self.assertEqual(status, 404)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "frontend_not_built")

    # -------------------------------------------------------------------------
    # 5. Admin API ingress boundary (/api/admin/*)
    # -------------------------------------------------------------------------
    def test_admin_api_not_implemented_placeholder(self):
        """Unimplemented /api/admin/* endpoints return 501 Not Implemented."""
        for path in ("/api/admin", "/api/admin/", "/api/admin/unimplemented", "/api/admin/unknown_feature"):
            status, headers, body = handle_webhook_request("GET", path, {}, b"")
            self.assertEqual(status, 501, f"Failed on path {path}")
            self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data["error"], "not_implemented")

    def test_admin_api_delegates_to_handler_when_present(self):
        """When handle_admin_api_request is present, routes requests with exact args."""
        mock_handler = MagicMock(return_value=(200, {"Content-Type": "application/json"}, b'{"ok": true}'))
        with patch.dict("sys.modules", {"app.handlers.admin_api": MagicMock(handle_admin_api_request=mock_handler)}):
            status, headers, body = handle_webhook_request(
                "POST",
                "/api/admin/auth/session",
                {"authorization": "Bearer test_tok"},
                b'{"initData": "sample"}',
            )
            self.assertEqual(status, 200)
            self.assertEqual(body, b'{"ok": true}')
            mock_handler.assert_called_once_with(
                "POST",
                "/api/admin/auth/session",
                {"authorization": "Bearer test_tok"},
                b'{"initData": "sample"}',
            )

    def test_admin_api_preserves_query_params(self):
        """Query parameters like ?period=30d are forwarded intact to admin api handler."""
        mock_handler = MagicMock(return_value=(200, {"Content-Type": "application/json"}, b'{"charts": []}'))
        with patch.dict("sys.modules", {"app.handlers.admin_api": MagicMock(handle_admin_api_request=mock_handler)}):
            status, _, _ = handle_webhook_request("GET", "/api/admin/charts?period=30d&limit=10", {}, b"")
            self.assertEqual(status, 200)
            args = mock_handler.call_args[0]
            self.assertEqual(args[0], "GET")
            self.assertEqual(args[1], "/api/admin/charts?period=30d&limit=10")

    def test_admin_api_rejects_unsupported_http_methods(self):
        """Invalid HTTP methods on /api/admin/* return 405 Method Not Allowed."""
        status, _, body = handle_webhook_request("TRACE", "/api/admin/overview", {}, b"")
        self.assertEqual(status, 405)
        self.assertEqual(json.loads(body.decode("utf-8")), {"error": "method_not_allowed"})

    # -------------------------------------------------------------------------
    # 6. Telegram webhook regression preservation
    # -------------------------------------------------------------------------
    def test_webhook_preserves_secret_check_and_processing(self):
        """POST /webhook and /api/webhook still require secret and reject missing secret."""
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "test_sec_phase1"}):
            # Missing secret -> 403
            st_no, _, _ = handle_webhook_request("POST", "/webhook", {}, b'{"update_id": 101}')
            self.assertEqual(st_no, 403)

            # Invalid secret -> 403
            st_bad, _, _ = handle_webhook_request(
                "POST",
                "/api/webhook",
                {"X-Telegram-Bot-Api-Secret-Token": "wrong"},
                b'{"update_id": 101}',
            )
            self.assertEqual(st_bad, 403)

    # -------------------------------------------------------------------------
    # 7. Unknown routes
    # -------------------------------------------------------------------------
    def test_unknown_routes_return_404(self):
        """Any unrecognized path returns 404 Not Found."""
        for path in ("/secret-dump", "/unknown", "/api/v1/something", "/favicon.ico"):
            for method in ("GET", "POST", "PUT"):
                status, headers, body = handle_webhook_request(method, path, {}, b"")
                self.assertEqual(status, 404, f"Failed on {method} {path}")
                self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
                self.assertEqual(json.loads(body.decode("utf-8")), {"error": "not_found"})

    # -------------------------------------------------------------------------
    # 8. WebhookHTTPRequestHandler wire simulation
    # -------------------------------------------------------------------------
    def test_wire_simulation_health_check(self):
        """Simulated raw HTTP GET /health over wire returns 200."""
        req = b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n"
        status, headers, body = _simulate_wire_request(req)
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers["content-type"])
        self.assertEqual(json.loads(body.decode("utf-8")), {"status": "ok", "service": "PlayOrderBot"})

    def test_wire_simulation_spa_fallback(self):
        """Simulated raw HTTP GET /admin/overview returns 200 HTML with CSP."""
        req = b"GET /admin/overview HTTP/1.1\r\nHost: localhost\r\n\r\n"
        status, headers, body = _simulate_wire_request(req)
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("content-security-policy", headers)
        self.assertIn("frame-ancestors", headers["content-security-policy"])
        self.assertEqual(body, self.index_html_content)

    def test_wire_simulation_static_asset(self):
        """Simulated raw HTTP GET /admin/assets/app-main.js returns 200 with immutable cache."""
        req = b"GET /admin/assets/app-main.js HTTP/1.1\r\nHost: localhost\r\n\r\n"
        status, headers, body = _simulate_wire_request(req)
        self.assertEqual(status, 200)
        self.assertIn("application/javascript", headers["content-type"])
        self.assertIn("immutable", headers["cache-control"])
        self.assertEqual(body, self.sample_js_content)

    def test_wire_simulation_options_preflight(self):
        """Simulated raw HTTP OPTIONS /api/admin/overview calls do_OPTIONS cleanly."""
        req = b"OPTIONS /api/admin/overview HTTP/1.1\r\nHost: localhost\r\n\r\n"
        status, headers, body = _simulate_wire_request(req)
        # Returns 501 (not implemented placeholder) cleanly without BaseHTTPRequestHandler crash
        self.assertEqual(status, 501)
        self.assertIn("application/json", headers["content-type"])

    def test_wire_simulation_unknown_route(self):
        """Simulated raw HTTP GET /unknown returns 404."""
        req = b"GET /unknown HTTP/1.1\r\nHost: localhost\r\n\r\n"
        status, headers, body = _simulate_wire_request(req)
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body.decode("utf-8")), {"error": "not_found"})


if __name__ == "__main__":
    unittest.main()
