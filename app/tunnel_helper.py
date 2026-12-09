"""
Automatic Cloudflare Quick-Tunnel helper for Termux / local polling deployments.

When `AUTO_CLOUDFLARE_TUNNEL=true`, starts `cloudflared tunnel --url http://127.0.0.1:<port>`,
captures the live `https://*.trycloudflare.com` URL, logs the ready-to-open Admin Panel URL,
and notifies the Super Admin on Telegram with a one-tap link pointing the Hugging Face
Admin Space to the active tunnel.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import urllib.request
from typing import Any, Iterable, Optional, Set

logger = logging.getLogger("PlayOrderBot.Tunnel")

DEFAULT_HF_ADMIN_SPACE_URL = "https://huggingface.co/spaces/hujkgfujg/playorderbot-admin"
_TRYCLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")

_tunnel_lock = threading.Lock()
_tunnel_proc: Optional[subprocess.Popen] = None
_active_tunnel_url: Optional[str] = None


def get_active_tunnel_url() -> Optional[str]:
    """Returns the currently active Cloudflare Quick-Tunnel HTTPS URL, if running."""
    with _tunnel_lock:
        return _active_tunnel_url


def _send_telegram_admin_tunnel_link(
    bot_token: str,
    admin_ids: Iterable[int],
    tunnel_url: str,
    hf_space_url: str,
) -> None:
    """Sends a one-tap Admin Control Center link to Super Admin(s) via Telegram Bot API."""
    if not bot_token:
        return
    targets: Set[int] = {9195266251}
    for aid in admin_ids or ():
        try:
            val = int(aid)
            if val > 0:
                targets.add(val)
        except (TypeError, ValueError):
            pass

    direct_panel_url = f"{hf_space_url.rstrip('/')}?api_base={tunnel_url}"
    text = (
        "🟢 <b>PlayOrderBot Phone/Local Server Online</b>\n\n"
        f"🌐 <b>Tunnel URL:</b> <code>{tunnel_url}</code>\n"
        f"🖥️ <b>Admin Panel (1-Click Connect):</b>\n{direct_panel_url}\n\n"
        "<i>Open the link above on your PC or phone browser — it connects automatically.</i>"
    )
    payload = {
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "🚀 Open Admin Panel (Auto-Connect)", "url": direct_panel_url}]
            ]
        },
    }
    api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for chat_id in sorted(targets):
        try:
            body = json.dumps({**payload, "chat_id": chat_id}).encode("utf-8")
            req = urllib.request.Request(
                api_url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
        except Exception as exc:
            logger.debug("Could not send tunnel link to chat_id=%s: %s", chat_id, exc)


def start_cloudflared_tunnel_in_background(
    port: int = 8080,
    bot_token: Optional[str] = None,
    admin_ids: Optional[Iterable[int]] = None,
    hf_space_url: Optional[str] = None,
) -> bool:
    """Spawns `cloudflared` in a daemon thread and captures the public HTTPS URL."""
    global _tunnel_proc, _active_tunnel_url

    exe = shutil.which("cloudflared")
    if not exe:
        logger.warning(
            "AUTO_CLOUDFLARE_TUNNEL=true but `cloudflared` was not found in PATH. "
            "Install it in Termux with: pkg install cloudflared"
        )
        return False

    space_url = (hf_space_url or os.getenv("HF_ADMIN_SPACE_URL") or DEFAULT_HF_ADMIN_SPACE_URL).strip()
    token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()

    with _tunnel_lock:
        if _tunnel_proc is not None and _tunnel_proc.poll() is None:
            return True
        _active_tunnel_url = None
        proc = subprocess.Popen(
            [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{int(port)}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        _tunnel_proc = proc

    def _watch_output() -> None:
        global _active_tunnel_url
        notified = False
        try:
            if proc.stdout is None:
                return
            for line in proc.stdout:
                if not notified:
                    match = _TRYCLOUDFLARE_RE.search(line)
                    if match:
                        url = match.group(0).rstrip("/")
                        with _tunnel_lock:
                            _active_tunnel_url = url
                        os.environ["ACTIVE_TUNNEL_URL"] = url
                        direct_link = f"{space_url.rstrip('/')}?api_base={url}"
                        logger.info("====================================================")
                        logger.info("CLOUDFLARE TUNNEL LIVE: %s", url)
                        logger.info("1-CLICK ADMIN PANEL  : %s", direct_link)
                        logger.info("====================================================")
                        if token:
                            _send_telegram_admin_tunnel_link(token, admin_ids or (), url, space_url)
                        notified = True
        except Exception as exc:
            logger.debug("cloudflared watcher exited: %s", exc)

    threading.Thread(target=_watch_output, name="cloudflared-tunnel-watcher", daemon=True).start()
    return True


def stop_cloudflared_tunnel() -> None:
    """Terminates the background `cloudflared` process cleanly if running."""
    global _tunnel_proc, _active_tunnel_url
    with _tunnel_lock:
        proc = _tunnel_proc
        _tunnel_proc = None
        _active_tunnel_url = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
