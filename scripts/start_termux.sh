#!/data/data/com.termux/files/usr/bin/bash
# One-command launcher for running PlayOrderBot on Android Termux with
# automatic Cloudflare Quick-Tunnel + 1-Click Hugging Face Admin link on Telegram.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_DIR"

# Keep CPU awake while screen is off (Termux)
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
  echo "[Termux] Wake lock acquired."
fi

# Auto-install cloudflared in Termux if missing
if ! command -v cloudflared >/dev/null 2>&1; then
  if command -v pkg >/dev/null 2>&1; then
    echo "[Termux] Installing cloudflared..."
    pkg update -y && pkg install -y cloudflared
  else
    echo "[Warning] cloudflared not found. Install cloudflared to auto-expose HTTPS tunnel."
  fi
fi

export WEBHOOK_MODE=false
export AUTO_CLOUDFLARE_TUNNEL=true
export PORT="${PORT:-8080}"
# Phone storage has no Render bandwidth cap; allow periodic HF backups unless overridden
export BACKUP_ON_SHUTDOWN_ONLY="${BACKUP_ON_SHUTDOWN_ONLY:-false}"

echo "[Termux] Starting PlayOrderBot (Admin UI + API on port $PORT + Auto Cloudflare Tunnel)..."
exec python bot.py
