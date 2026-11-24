# DEPLOYMENT & INFRASTRUCTURE MAP
## PlayOrderBot Client — Hosting, Containerization & CI/CD Specification

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Cloud Hosting Provider:** Render (`https://render.com`)  
**Production Web Service Name:** `playorderbot`  
**Production Service ID:** `srv-dbspb8rbc2fs73c6lq8g`  
**Production URL:** `https://sheikh-ibrahim-playorderbot-client.onrender.com`  
**Deployment Blueprint:** `render.yaml`, `Dockerfile`, `Procfile`

---

## 1. Production Hosting Topology

```
+-------------------------------------------------------------------------+
|                              Cloudflare CDN                             |
|              (DDoS Protection, Edge SSL Termination, Caching)           |
+------------------------------------+------------------------------------+
                                     |
                                     v
+------------------------------------+------------------------------------+
|                         Render Web Service                              |
|                 Service ID: srv-dbspb8rbc2fs73c6lq8g                    |
|                      Container Runtime: Docker                          |
|                     Base Image: python:3.12-slim                        |
|                                                                         |
|  +-------------------------------------------------------------------+  |
|  |                 Unified Application Server (PORT 8080)            |  |
|  |                                                                   |  |
|  |  [ Health-Check Listener ] ---> GET /health                       |  |
|  |  [ Webhook Dispatcher ]    ---> POST /api/webhook/{bot_token}     |  |
|  |  [ Static Asset Server ]   ---> GET /admin, GET /assets/*         |  |
|  |  [ Admin REST API Server ] ---> ALL /api/admin/*                  |  |
|  +-------------------------------------------------------------------+  |
+------------------------------------+------------------------------------+
                                     |
                                     v
+------------------------------------+------------------------------------+
|                    External Cloud Services & APIs                       |
|  - Google Cloud Firestore (playorderbot-a371b)                          |
|  - Google Play Developer API v3                                         |
|  - Telegram Bot API (https://api.telegram.org)                          |
+-------------------------------------------------------------------------+
```

---

## 2. Container Architecture (`Dockerfile`)

```dockerfile
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PORT=8080
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8080
CMD ["python", "bot.py"]
```
- **Base OS:** Debian-based minimal Linux image (`python:3.12-slim`).
- **Optimization:** Bytecode writing disabled (`PYTHONDONTWRITEBYTECODE=1`), stdout/stderr unbuffered (`PYTHONUNBUFFERED=1`) for immediate Render log streaming.
- **Port Binding:** Defaults to `$PORT` (assigned dynamically by Render, typically `8080`).

---

## 3. Runtime Modes: Webhook vs. Polling

The system dynamically detects its operational environment:
1. **Webhook Mode (`WEBHOOK_MODE=true`):**
   - Active in production on Render.
   - Starts `ThreadingHTTPServer` bound to `0.0.0.0:$PORT`.
   - Listens for Telegram updates at `/api/webhook/{token}` with constant-time `X-Telegram-Bot-Api-Secret-Token` validation.
   - Responds to Render platform health probes at `/health`.
   - Serves the compiled React frontend directly from `web/dist/` at `/admin`.
2. **Polling Mode (`WEBHOOK_MODE=false`):**
   - Used for local debugging and hermetic test execution.
   - Deploys long-polling via `Application.run_polling()`.
   - Concurrently spawns `app/health_server.py` in a background daemon thread to maintain container health if deployed behind an HTTP health probe.

---

## 4. Environment Variables Directory (Names Only)

| Variable Name | Required | Purpose |
|---|:---:|---|
| `TELEGRAM_BOT_TOKEN` | Yes | Secret Telegram Bot API token |
| `TELEGRAM_WEBHOOK_SECRET` | Yes | Secret token for validating Telegram webhook header |
| `TELEGRAM_ADMIN_IDS` | Yes | Comma-separated list of numeric Super Admin Telegram IDs |
| `USE_FIRESTORE` | Yes | Enables Cloud Firestore persistence (`true`/`false`) |
| `FIREBASE_PROJECT_ID` | Yes | Google Cloud / Firebase Project ID (`playorderbot-a371b`) |
| `FIRESTORE_PREFER_ADC` | Optional| Use Application Default Credentials when available |
| `FIREBASE_SERVICE_ACCOUNT_JSON`| Optional| Base64 or raw JSON service account for Firestore |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Yes | Service account JSON with Google Play Android Developer API access |
| `GOOGLE_PLAY_AUTO_VERIFY` | Yes | Master toggle for automated verification (`true`) |
| `GOOGLE_PLAY_OWNED_PACKAGES` | Yes | Comma-separated package names owned by system owner |
| `ADMIN_MASTER_PASSWORD_HASH` | Optional| Argon2id hash of admin master password |
| `WEBHOOK_MODE` | Yes | Master toggle for HTTP webhook execution (`true`) |
| `DEFAULT_LANGUAGE` | Optional| System default language (`bn` for Bengali) |
| `WEBHOOK_LEASE_SECONDS` | Optional| Concurrency lock lease duration (default: `65`) |

---

## 5. Frontend Build & Static Asset Pipeline

1. **Build Step:**
   ```powershell
   cd web && npm install && npm run build
   ```
2. **Output Distribution:** Artifacts generated in `web/dist/` (`index.html`, `assets/index-*.js`, `assets/index-*.css`).
3. **Serving Mechanism:** `app/webhook.py` resolves `web/dist/` via `get_frontend_dist_dir()`, implements path traversal protection (`_safe_resolve_asset_path`), and injects a strict Content Security Policy (`ADMIN_CSP_HEADER`) allowing Telegram WebApp embedding.
