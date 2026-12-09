#!/data/data/com.termux/files/usr/bin/bash
# Self-healing 24/7 Termux Runner for PlayOrderBot (Bot + Local Admin API + Tunnel)

set -e

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

export WEBHOOK_MODE="${WEBHOOK_MODE:-false}"
export USE_FIRESTORE="${USE_FIRESTORE:-false}"
export PORT="${PORT:-8080}"

mkdir -p data data/evidence backups logs

# 1. Acquire Termux wake-lock so Android keeps CPU active when screen is off
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
  echo "[Termux] Wake lock acquired."
fi

# 2. Install missing Python requirements if needed
if ! python -c "import telegram, dotenv, huggingface_hub, httpx" >/dev/null 2>&1; then
  echo "[Termux] Installing missing packages from requirements.txt..."
  pip install -r requirements.txt
fi

# 3. Ensure tmux is available
if ! command -v tmux >/dev/null 2>&1; then
  if command -v pkg >/dev/null 2>&1; then
    echo "[Termux] Installing tmux..."
    pkg update -y && pkg install -y tmux
  else
    echo "[Error] tmux is required for persistent 24/7 sessions."
    exit 1
  fi
fi

SESSION_NAME="playorder"

if tmux has-session -t "$SESSION_NAME" 2>/dev/null; then
  echo "[Termux] Existing tmux session '$SESSION_NAME' found. Restarting cleanly..."
  tmux kill-session -t "$SESSION_NAME" || true
fi

BOT_CMD="cd \"$REPO_DIR\" && export WEBHOOK_MODE=false USE_FIRESTORE=false PORT=8080 AUTO_CLOUDFLARE_TUNNEL=false BACKUP_ON_SHUTDOWN_ONLY=false && while true; do command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock >/dev/null 2>&1 || true; echo \"[\$(date '+%Y-%m-%d %H:%M:%S')] Starting PlayOrderBot...\"; python bot.py 2>&1 | tee -a logs/termux_bot.log; echo \"[\$(date '+%Y-%m-%d %H:%M:%S')] bot.py exited; restarting in 2s...\"; sleep 2; done"

TUNNEL_CMD="cd \"$REPO_DIR\" && while true; do if command -v zrok >/dev/null 2>&1; then echo \"[\$(date '+%Y-%m-%d %H:%M:%S')] Starting zrok reserved tunnel...\"; zrok share reserved 0l49rjfgccj7 2>&1 | tee -a logs/termux_tunnel.log || true; fi; if command -v cloudflared >/dev/null 2>&1; then echo \"[\$(date '+%Y-%m-%d %H:%M:%S')] Starting cloudflared quick tunnel...\"; cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8080 2>&1 | tee -a logs/termux_tunnel.log || true; else echo \"[Warning] Neither zrok nor cloudflared found. Install cloudflared via: pkg install cloudflared\"; sleep 10; fi; sleep 2; done"

tmux new-session -d -s "$SESSION_NAME" -n bot "bash -c '$BOT_CMD'"
tmux new-window -t "$SESSION_NAME" -n tunnel "bash -c '$TUNNEL_CMD'"

echo "============================================================"
echo " PlayOrderBot 24/7 Termux session '$SESSION_NAME' started!"
echo " - Window 0 (bot)   : Bot + Admin API on 0.0.0.0:8080"
echo " - Window 1 (tunnel): zrok (0l49rjfgccj7) / cloudflared"
echo " Attach to view logs: tmux attach -t $SESSION_NAME"
echo " Detach safely     : Ctrl+B then D"
echo "============================================================"
