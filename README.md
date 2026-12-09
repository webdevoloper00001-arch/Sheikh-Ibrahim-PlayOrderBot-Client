---
title: PlayOrderBot
emoji: 🤖
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# PlayOrderBot — Production Manual & Technical Documentation

**Version:** 1.0  
**Framework:** Python 3.10+, `python-telegram-bot` 22.8, SQLite3  
**Languages:** বাংলা (Bangla) & English  

---

## 1. Overview

PlayOrderBot is a high-reliability, bilingual Telegram bot designed for Google Play order submission, administrative review, immutable seller accounting, and manual bKash/Nagad payout management.

### Key Features
* **Full Bilingual Interface:** Dynamic toggle between বাংলা 🇧🇩 and English 🇺🇸 across all 16 user and 20 admin screens.
* **Append-Only Financial Ledger:** Balances are computed from immutable ledger transactions (`ledger_entries`) using integer minor units (paisa). No mutable balance columns.
* **Safe Duplicate Detection:** Automated normalization of Google Play Order IDs (`GPA.xxxx-xxxx-xxxx-xxxxx`) and cross-user duplicate rejection.
* **Separation of Statuses:** Distinct tracking for `submission_status`, `verification_status`, and `financial_status`.
* **Zero Credential Exposure:** Strict protection of secrets in `.env`, `secrets/`, and safe error logs.

---

## 2. Bot Menus & Buttons

### User Menu (16 Buttons)
1. **📤 Submit Order / অর্ডার জমা দিন** — 4-step conversation to submit target app package, Google Play Order ID, product details, and authorization declaration.
2. **📋 My Orders / আমার অর্ডার** — View real-time status of all submitted orders (`PENDING_REVIEW`, `APPROVED`, `REJECTED`, etc.).
3. **💰 My Balance / আমার ব্যালান্স** — Real-time ledger summary of Available, Reserved, and Lifetime Credited amounts.
4. **💸 Withdraw / টাকা উত্তোলন** — Request payout to bKash or Nagad with automated balance reservation to prevent double-spending.
5. **💳 Payment History / পেমেন্ট ইতিহাস** — List of completed disbursements with external transaction references (TrxID).
6. **📜 Transaction History / লেনদেনের ইতিহাস** — Chronological ledger audit of all credits, reservations, and releases.
7. **👤 My Profile / আমার প্রোফাইল** — View Telegram ID, joined date, account status (`ACTIVE`, `SUSPENDED`, `TRUSTED`), and configured wallet.
8. **🏷️ Rewards & Rates / রিওয়ার্ড ও রেট** — View current reward per order, minimum payout amount, and indicative exchange rate.
9. **🌐 Language / ভাষা** — Switch between Bengali and English with instant persistent update.
10. **❓ Help & FAQ / সাহায্য ও FAQ** — Detailed operational guidance and frequently asked questions.
11. **📜 Terms & Rules / নিয়মাবলি ও শর্ত** — Anti-fraud declarations, privacy guidelines, and submission terms.
12. **📞 Contact Support / সাপোর্ট** — Official helpdesk and admin contact channels.
13. **📱 Payment Method / পেমেন্ট মাধ্যম** — Save or update primary bKash/Nagad wallet number.
14. **🔔 Notification Settings / নোটিফিকেশন সেটিংস** — Toggle user alerts for review decisions and payouts.
15. **📑 Withdrawal History / উত্তোলন ইতিহাস** — Filter and view all payout requests and their lifecycle stages.
16. **🎁 Refer & Earn / রেফার ও ইনকাম** — Unique deep-link generation (`/start ref_<id>`) and referral tracking.

### Admin Dashboard (20 Buttons — Restricted to Numeric Telegram IDs)
1. **📊 Dashboard** — System overview metrics: total users, pending queues, platform volumes.
2. **⏳ Pending Queue** — Combined operational queue of pending submissions and payouts.
3. **🔎 Review Orders** — Interactive inspection queue with one-click Approve or Reject actions.
4. **💸 Manage Payouts** — Review withdrawal requests and mark as Paid with external TrxID, or Reject with balance release.
5. **👥 Manage Users** — Search and browse registered users.
6. **🚫 Block / Unblock** — Toggle user status between `ACTIVE` and `SUSPENDED`.
7. **🛡️ Verify User** — Promote trusted sellers.
8. **📊 Seller Statistics** — Per-seller volume, approval ratios, and performance metrics.
9. **⚙️ Rates & Rewards** — Configure base rewards per order and currency exchange rates.
10. **💰 Manage Commissions** — Configure withdrawal or platform processing fees.
11. **🛠️ Bot Settings** — Inspect and configure operational thresholds.
12. **🚧 Maintenance Mode** — One-click toggle to pause public submissions during maintenance while keeping admin access active.
13. **📈 Reports** — Financial performance reports and volume aggregations.
14. **📥 Export Reports** — Generate and receive on-demand CSV exports directly in Telegram.
15. **📜 Audit Logs** — Immutable record of all administrative actions, decisions, and timestamps.
16. **🩺 System Health** — Live database size, WAL status, runtime memory, and uptime diagnostics.
17. **📢 Announcements** — Publish markdown notices to users.
18. **📨 Admin Broadcast** — Broadcast messages to all registered users with confirmation prompt.
19. **🎫 Support Tickets** — Manage open user inquiries and reply directly.
20. **⚖️ Manage Disputes** — Re-examine rejected orders contested by sellers.

---

## 3. Configuration & Canonical Environment Variables

Copy `.env.example` to `.env` for local development, and bind Cloud Functions production secrets in Firebase Secret Manager (`functions/main.py` `secrets=[...]`). **Never place real credentials in `.env.example` or commit `.env` / `secrets/`.**

| Canonical Variable | Status | Backward-Compatible Alias | Purpose | Dev Usage | Production Requirement | Safe Missing Behavior |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | **Required** | None | Telegram Bot API token | Local/dev bot token in `.env` | Secret Manager (`TELEGRAM_BOT_TOKEN`) | `load_config()` raises `ValueError` (`create_application` raises `RuntimeError`) |
| `TELEGRAM_WEBHOOK_SECRET` | **Required (Webhook)** | `WEBHOOK_SECRET_TOKEN` | Verifies `X-Telegram-Bot-Api-Secret-Token` | Local test secret (`ALLOW_INSECURE_WEBHOOK_IN_TESTS` in tests only) | Secret Manager (`32+` char secret matching `setWebhook`) | Fail closed HTTP `500` (`webhook_secret_unconfigured`) |
| `TELEGRAM_ADMIN_IDS` | **Recommended** | `ADMIN_IDS` | Comma-separated numeric admin Telegram IDs | Developer numeric Telegram IDs | Secret Manager (`TELEGRAM_ADMIN_IDS`) | Fail closed (`config.admin_ids = set()`, no admin access) |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | **Optional (Required for serverless Auto-Verify)** | `GOOGLE_PLAY_SERVICE_ACCOUNT` (JSON/b64) | Google Play Developer API JSON credentials | Empty (uses local file) | Secret Manager (`GOOGLE_SERVICE_ACCOUNT_JSON`) | Safe fallback to file or `MANUAL_REVIEW_QUEUED` |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | **Optional (Local)** | `GOOGLE_PLAY_SERVICE_ACCOUNT` (path) | Path to Google Play JSON key | `secrets/google-service-account.json` | Ignored in Cloud Functions (`secrets/**`) | Safe fallback to `missing` (manual review) |
| `FIREBASE_PROJECT_ID` | **Recommended** | `GOOGLE_CLOUD_PROJECT` | Target Firebase project ID | `playorderbot-a371b` | `playorderbot-a371b` | Defaults to `playorderbot-a371b` |
| `USE_FIRESTORE` | **Required (`true` on Firebase)** | None | Enables Cloud Firestore persistence | `"true"` with Emulator or `"false"` for SQLite | `"true"` (implicit & strict in Cloud Functions) | Webhook rejects missing Firestore; `bot.py` uses SQLite/in-memory |
| `WEBHOOK_LEASE_SECONDS` | **Optional** | None | Webhook `PROCESSING` claim lease duration (`15..600`s) | `65` | `65` (Cloud Fn `timeout_sec=60` + `5s` grace) | Defaults safely to `65` on missing/invalid/out-of-bounds |
| `FIRESTORE_EMULATOR_HOST` | **Emulator Only** | None | Routes Firestore client to localhost emulator | `127.0.0.1:8080` | **FORBIDDEN / MUST BE UNSET** | Connects to real Firestore when unset |
| `FIRESTORE_ALLOW_MOCK`, `ALLOW_INSECURE_WEBHOOK_IN_TESTS` | **Test-Only** | None | Enables mock Firestore / secret bypass in unit tests | Only in isolated test runs | **FORBIDDEN / MUST BE UNSET (`false`)** | Fail-closed strict Firestore & webhook secret checks |

See [.env.example](file:///c:/Users/UseR/PlayOrderBot/.env.example) for the full placeholder template.

---

## 4. Local Execution & Testing

### Run Automated Tests
```powershell
.\.venv\Scripts\python.exe -m unittest discover tests
```

### Start the Bot Locally
```powershell
.\.venv\Scripts\python.exe bot.py
```

### Take a Live Database Backup
```powershell
.\.venv\Scripts\python.exe scripts\database_backup.py
```

---

## 5. Deployment Guide

PlayOrderBot supports **Docker Web Service** (Webhook mode via `WEBHOOK_MODE=true` + Cloud Firestore `playorderbot-a371b`) as well as persistent polling workers.

### Option A: Render Docker Web Service (Branch: `main` + Cloud Firestore)
1. Push `main` to GitHub (never commit `.env`, `secrets/`, or `data/`).
2. On [Render](https://render.com), create a **Web Service** (`Runtime: Docker`, `Branch: main`, `Health Check Path: /health`) or apply [render.yaml](file:///c:/Users/UseR/PlayOrderBot/render.yaml).
3. Configure **Environment Variables** in Render (keep secrets encrypted / unset in Git):
   * `WEBHOOK_MODE=true`
   * `USE_FIRESTORE=true`
   * `FIREBASE_PROJECT_ID=playorderbot-a371b`
   * `WEBHOOK_LEASE_SECONDS=65`
   * `TELEGRAM_BOT_TOKEN` *(Secret)*
   * `TELEGRAM_WEBHOOK_SECRET` *(Secret — `32+` random chars matching Telegram `setWebhook`)*
   * `TELEGRAM_ADMIN_IDS` *(Secret — comma-separated numeric admin Telegram IDs)*
   * `FIREBASE_SERVICE_ACCOUNT_JSON` *(Secret — Firebase Admin SDK JSON or base64, OR mount Secret File `/etc/secrets/firebase-service-account.json`)*
   * `GOOGLE_SERVICE_ACCOUNT_JSON` *(Secret — Google Play Developer API JSON, OR mount `/etc/secrets/google-service-account.json`)*
4. Render automatically binds `$PORT`; PlayOrderBot serves `GET /health` (`200 OK`) and `POST /` / `POST /webhook` with strict Firestore persistence and atomic webhook deduplication.

### Option B: Railway or Fly.io
Deploy using the included `Dockerfile` and `Procfile`.
* For Fly.io: Run `fly launch` and attach a 1GB volume mounted at `/app/data`.
* For Railway: Connect repo, set as worker, and add a persistent volume to `/app/data`.

### Option C: Ubuntu / Linux VPS (Systemd Service)
1. Clone repository to `/opt/playorderbot`.
2. Create Python virtual environment and install dependencies:
   ```bash
   python3 -m venv .venv
   ./.venv/bin/pip install -r requirements.txt
   ```
3. Create systemd service `/etc/systemd/system/playorderbot.service`:
   ```ini
   [Unit]
   Description=PlayOrderBot Service
   After=network.target

   [Service]
   Type=simple
   User=www-data
   WorkingDirectory=/opt/playorderbot
   ExecStart=/opt/playorderbot/.venv/bin/python bot.py
   Restart=always
   RestartSec=5
   EnvironmentFile=/opt/playorderbot/.env

   [Install]
   WantedBy=multi-user.target
   ```
4. Start and enable service:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now playorderbot
   ```

---

## 6. Security & Financial Guarantees
* **No False Verification:** Google Play Developer API limitations are strictly observed. Orders without app-level purchase tokens cannot be verified via API; they are labeled as `MANUAL_REVIEW`.
* **Zero Credential Leaks:** Secrets in `.env` and `secrets/` are never exposed in logs, outputs, or error traces.
* **Double Spend Protection:** Withdrawal requests immediately reserve funds in the immutable ledger.

---

## 7. Firebase Serverless Architecture & Zero-Binary Storage Policy

PlayOrderBot supports serverless deployment via **Firebase Cloud Functions (Python 3.10+)** and **Cloud Firestore** under a strict **Zero-Binary Storage Policy**:

### Strict Storage Architecture
1. **Zero Firebase Storage:** Firebase Storage / Google Cloud Storage buckets are completely eliminated ($0.00 cost).
2. **Zero Binary Data in Firestore:** Cloud Firestore stores exclusively lightweight structured text and numerical metadata (users, balances, orders, ledger entries, payouts, payment methods). Average document size is ~300 bytes. No binary blobs, base64 strings, images, or PDFs are stored.
3. **Dynamic In-Memory PDF Generation:** PDF reports (All Orders, Refunded Orders, Rejected Orders, Payment History) are generated on-demand in temporary RAM using pure-Python `SimplePDFBuilder` (`io.BytesIO`) and streamed directly to Telegram via `reply_document`.
4. **Zero Permanent File Persistence:** Generated PDF buffers are automatically discarded by Python runtime garbage collection immediately after Telegram transmission. No files are written to local disk or remote file stores.
5. **Zero External Storage Providers:** No AWS S3, Cloudflare R2, Supabase, or external storage services are used or required.

### Firebase Monthly Cost Assessment
* **Cloud Storage:** **$0.00 / month** (Policy strictly excludes all storage buckets).
* **Cloud Firestore:** **$0.00 / month** (Free tier includes 50,000 reads/day, 20,000 writes/day, and 1 GiB stored data; ~60,000 orders/users consume < 20 MB total).
* **Cloud Functions (2nd Gen):** **$0.00 / month** (Free tier includes 2,000,000 invocations/month and 400,000 GB-seconds; typical webhook execution takes ~150ms at 512MB).
* **Total Estimated Monthly Infrastructure Cost:** **$0.00** (100% covered by Google Cloud Free Tier).




---

## 24/7 Android Termux Quick Start

Run PlayOrderBot + Local Admin API (`0.0.0.0:8080`, `WEBHOOK_MODE=false`) + self-healing tunnel inside a persistent `tmux` session (`playorder`):

```bash
git clone https://github.com/webdevoloper00001-arch/Sheikh-Ibrahim-PlayOrderBot-Client.git && cd Sheikh-Ibrahim-PlayOrderBot-Client && chmod +x termux_start.sh && ./termux_start.sh
```

To update an existing installation and restart:

```bash
git pull origin main && chmod +x termux_start.sh && ./termux_start.sh
```

* **View live logs:** `tmux attach -t playorder` (`Ctrl+B` then `D` to detach without stopping).
* **Admin Panel:** Open `https://huggingface.co/spaces/hujkgfujg/playorderbot-admin?api_base=<YOUR_TUNNEL_URL>`.
