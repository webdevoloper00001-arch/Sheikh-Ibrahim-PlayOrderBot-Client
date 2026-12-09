#!/data/data/com.termux/files/usr/bin/bash
# One-command launcher for running PlayOrderBot on Android Termux with
# automatic Cloudflare/zrok Quick-Tunnel + 1-Click Hugging Face Admin link on Telegram.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_DIR"

# Ensure local directories exist non-destructively (never overwrite existing .db files)
mkdir -p data data/evidence backups

# Helpful non-destructive check if data/playorderbot.db is not yet present
if [ ! -f "data/playorderbot.db" ] && [ ! -f "data/playorderbot.sqlite" ]; then
  if [ -d "$HOME/storage/downloads" ]; then
    DL_DB="$(ls -t "$HOME/storage/downloads"/playorderbot*.db 2>/dev/null | head -n 1 || true)"
    if [ -n "$DL_DB" ]; then
      echo "[Termux] Found backup DB in Downloads: $DL_DB"
      echo "[Termux] You can copy it non-destructively with: cp \"$DL_DB\" data/playorderbot.db"
    fi
  fi
fi

# Keep CPU awake while screen is off (Termux)
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
  echo "[Termux] Wake lock acquired."
fi

# Auto-install cloudflared in Termux if neither cloudflared nor zrok is available
if ! command -v cloudflared >/dev/null 2>&1 && ! command -v zrok >/dev/null 2>&1; then
  if command -v pkg >/dev/null 2>&1; then
    echo "[Termux] Installing cloudflared..."
    pkg update -y && pkg install -y cloudflared
  else
    echo "[Warning] Neither cloudflared nor zrok found. Install one to auto-expose HTTPS tunnel."
  fi
fi

export WEBHOOK_MODE=false
export USE_FIRESTORE=false
export AUTO_CLOUDFLARE_TUNNEL="${AUTO_CLOUDFLARE_TUNNEL:-true}"
export PORT="${PORT:-8080}"
# Phone storage has no Render bandwidth cap; allow periodic HF backups unless overridden
export BACKUP_ON_SHUTDOWN_ONLY="${BACKUP_ON_SHUTDOWN_ONLY:-false}"

echo "[Termux] Starting PlayOrderBot (WEBHOOK_MODE=false, USE_FIRESTORE=false, PORT=$PORT, AUTO_TUNNEL=$AUTO_CLOUDFLARE_TUNNEL)..."
exec python bot.py
