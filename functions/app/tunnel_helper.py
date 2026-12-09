"""
Automatic Cloudflare / zrok Quick-Tunnel helper for Termux & local polling deployments.

When `AUTO_CLOUDFLARE_TUNNEL=true`, starts `cloudflared tunnel --url http://127.0.0.1:<port>`
(or `zrok share public http://127.0.0.1:<port> --headless` if `TUNNEL_PROVIDER=zrok` or
`cloudflared` is unavailable), captures the live HTTPS URL, logs the 1-click Admin Panel
link, notifies Super Admin ID `9195266251` on Telegram, and auto-reconnects if the
tunnel process drops.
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
from typing import Iterable, List, Optional, Set, Tuple

logger = logging.getLogger("PlayOrderBot.Tunnel")

DEFAULT_HF_ADMIN_SPACE_URL = "https://huggingface.co/spaces/hujkgfujg/playorderbot-admin"
PRIMARY_SUPER_ADMIN_ID = 9195266251
_TUNNEL_URL_RE = re.compile(
    r"https://[a-zA-Z0-9-]+\.(?:trycloudflare\.com|share\.zrok\.io)"
)

_tunnel_lock = threading.Lock()
_tunnel_proc: Optional[subprocess.Popen] = None
_active_tunnel_url: Optional[str] = None
_stop_event = threading.Event()
_supervisor_thread: Optional[threading.Thread] = None


def get_active_tunnel_url() -> Optional[str]:
    """Returns the currently active Quick-Tunnel HTTPS URL, if running."""
    with _tunnel_lock:
        return _active_tunnel_url


def _resolve_tunnel_command(port: int) -> Optional[Tuple[str, List[str]]]:
    """Resolves the tunnel provider binary and CLI arguments."""
    pref = (os.getenv("TUNNEL_PROVIDER") or "auto").strip().lower()
    cf_exe = shutil.which("cloudflared")
    zrok_exe = shutil.which("zrok")

    if pref == "zrok" and zrok_exe:
        return "zrok", [zrok_exe, "share", "public", f"http://127.0.0.1:{int(port)}", "--headless"]
    if cf_exe and pref != "zrok":
        return "cloudflared", [cf_exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{int(port)}"]
    if zrok_exe:
        return "zrok", [zrok_exe, "share", "public", f"http://127.0.0.1:{int(port)}", "--headless"]
    return None


def _send_telegram_admin_tunnel_link(
    bot_token: str,
    admin_ids: Iterable[int],
    tunnel_url: str,
    hf_space_url: str,
    is_reconnect: bool = False,
) -> None:
    """Sends a one-tap Admin Control Center link to Super Admin(s) via Telegram Bot API."""
    if not bot_token:
        return
    targets: Set[int] = {PRIMARY_SUPER_ADMIN_ID}
    for aid in admin_ids or ():
        try:
            val = int(aid)
            if val > 0:
                targets.add(val)
        except (TypeError, ValueError):
            pass

    direct_panel_url = f"{hf_space_url.rstrip('/')}?api_base={tunnel_url}"
    status_line = (
        "🔄 <b>PlayOrderBot Tunnel Reconnected</b>"
        if is_reconnect
        else "🟢 <b>PlayOrderBot Phone/Local Server Online</b>"
    )
    text = (
        f"{status_line}\n\n"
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
    """Starts a supervised daemon thread that runs and auto-reconnects the HTTPS tunnel."""
    global _supervisor_thread

    resolved = _resolve_tunnel_command(port)
    if resolved is None:
        logger.warning(
            "AUTO_CLOUDFLARE_TUNNEL=true but neither `cloudflared` nor `zrok` was found in PATH. "
            "Install cloudflared in Termux with: pkg install cloudflared"
        )
        return False

    space_url = (hf_space_url or os.getenv("HF_ADMIN_SPACE_URL") or DEFAULT_HF_ADMIN_SPACE_URL).strip()
    token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()

    with _tunnel_lock:
        if _supervisor_thread is not None and _supervisor_thread.is_alive():
            return True
        _stop_event.clear()

        def _supervisor() -> None:
            global _tunnel_proc, _active_tunnel_url
            last_sent_url: Optional[str] = None
            has_started_once = False

            while not _stop_event.is_set():
                cmd_info = _resolve_tunnel_command(port)
                if cmd_info is None:
                    break
                provider, cmd = cmd_info
                try:
                    proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                    )
                except Exception as exc:
                    logger.warning("Failed to start %s tunnel: %s", provider, exc)
                    if _stop_event.wait(5.0):
                        break
                    continue

                with _tunnel_lock:
                    _tunnel_proc = proc

                notified_this_run = False
                try:
                    if proc.stdout is not None:
                        for line in proc.stdout:
                            if _stop_event.is_set():
                                break
                            if not notified_this_run:
                                match = _TUNNEL_URL_RE.search(line)
                                if match:
                                    url = match.group(0).rstrip("/")
                                    with _tunnel_lock:
                                        _active_tunnel_url = url
                                    os.environ["ACTIVE_TUNNEL_URL"] = url
                                    direct_link = f"{space_url.rstrip('/')}?api_base={url}"
                                    logger.info("====================================================")
                                    logger.info("%s TUNNEL LIVE: %s", provider.upper(), url)
                                    logger.info("1-CLICK ADMIN PANEL  : %s", direct_link)
                                    logger.info("====================================================")
                                    if token and url != last_sent_url:
                                        _send_telegram_admin_tunnel_link(
                                            token,
                                            admin_ids or (),
                                            url,
                                            space_url,
                                            is_reconnect=has_started_once,
                                        )
                                        last_sent_url = url
                                    has_started_once = True
                                    notified_this_run = True
                except Exception as exc:
                    logger.debug("Tunnel output reader note: %s", exc)
                finally:
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass
                    with _tunnel_lock:
                        if _tunnel_proc is proc:
                            _tunnel_proc = None
                        _active_tunnel_url = None

                if _stop_event.is_set():
                    break
                logger.warning("%s tunnel exited; reconnecting in 5s...", provider)
                if _stop_event.wait(5.0):
                    break

        t = threading.Thread(target=_supervisor, name="cloudflared-tunnel-supervisor", daemon=True)
        _supervisor_thread = t
        t.start()
    return True


def stop_cloudflared_tunnel() -> None:
    """Stops the tunnel supervisor and terminates any active tunnel process cleanly."""
    global _tunnel_proc, _active_tunnel_url, _supervisor_thread
    _stop_event.set()
    with _tunnel_lock:
        proc = _tunnel_proc
        _tunnel_proc = None
        _active_tunnel_url = None
        _supervisor_thread = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
