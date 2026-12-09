#!/data/data/com.termux/files/usr/bin/bash
# Resilient one-command launcher for running PlayOrderBot on Android Termux.
# Features:
# - Acquires termux-wake-lock so Android keeps CPU active when screen is off
# - Auto-installs cloudflared if missing
# - Optional --daemon mode (runs inside persistent `tmux` session `playorderbot`)
# - Auto-restart watchdog loop if bot.py exits due to transient network/process issues
# - Non-destructive data/backups protection

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_DIR"

# Optional persistent tmux daemon mode: `bash scripts/start_termux.sh --daemon`
if [ "${1:-}" = "--daemon" ]; then
  if ! command -v tmux >/dev/null 2>&1; then
    if command -v pkg >/dev/null 2>&1; then
      echo "[Termux] Installing tmux for persistent background session..."
      pkg update -y && pkg install -y tmux
    fi
  fi
  if command -v tmux >/dev/null 2>&1; then
    if tmux has-session -t playorderbot 2>/dev/null; then
      echo "[Termux] Session 'playorderbot' already running. Attaching (detach with Ctrl+B then D)..."
      exec tmux attach -t playorderbot
    fi
    tmux new-session -d -s playorderbot "bash \"$SCRIPT_DIR/start_termux.sh\""
    echo "[Termux] Started persistent tmux session 'playorderbot'."
    echo "[Termux] View logs/attach anytime: tmux attach -t playorderbot"
    exit 0
  fi
fi

# Ensure local directories exist non-destructively (never overwrite existing .db files)
mkdir -p data data/evidence backups logs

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
export BACKUP_ON_SHUTDOWN_ONLY="${BACKUP_ON_SHUTDOWN_ONLY:-false}"

trap 'echo "[Termux] Stopping launcher (Ctrl+C)..."; exit 0' INT TERM

echo "[Termux] Starting PlayOrderBot Watchdog (WEBHOOK_MODE=false, USE_FIRESTORE=false, PORT=$PORT, AUTO_TUNNEL=$AUTO_CLOUDFLARE_TUNNEL)..."
while true; do
  # Re-assert wake-lock before each start in case Android dropped it
  if command -v termux-wake-lock >/dev/null 2>&1; then
    termux-wake-lock >/dev/null 2>&1 || true
  fi
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] Starting python bot.py..." | tee -a logs/termux_bot.log
  python bot.py 2>&1 | tee -a logs/termux_bot.log
  EXIT_CODE=${PIPESTATUS[0]}
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] bot.py exited with code $EXIT_CODE. Restarting in 5s (press Ctrl+C to stop)..." | tee -a logs/termux_bot.log
  sleep 5
done
