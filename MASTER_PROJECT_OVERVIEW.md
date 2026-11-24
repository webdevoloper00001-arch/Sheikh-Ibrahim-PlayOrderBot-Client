# MASTER PROJECT OVERVIEW
## PlayOrderBot Client — Complete Architectural & Operational Specification

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Current Git Branch:** `main`  
**Production URL:** `https://sheikh-ibrahim-playorderbot-client.onrender.com`  
**Render Service ID:** `srv-dbspb8rbc2fs73c6lq8g` (`playorderbot`)  
**Database Backend:** Cloud Firestore (Primary Production) / SQLite WAL (Local/Container Fallback)  
**Document Classification:** High-Level Architecture & System Discovery

---

## 1. System Mission & Core Purpose

PlayOrderBot Client is an automated order processing, verification, and reward disbursement platform integrated with Telegram and Google Play. 

The primary business workflow enables users to:
1. Purchase digital in-app items (such as Google Play Cards / in-app packages) from approved mobile applications.
2. Submit their purchase receipts and Google Play transaction identifiers via a specialized Telegram Bot interface.
3. Automatically verify the transaction's legitimacy, timestamp, package ownership, and non-refunded status against the Google Play Developer API.
4. Receive automated financial reward credits in Bangladeshi Taka (BDT, tracked internally in integer paisa).
5. Request cash disbursements to local Bangladeshi mobile financial services (**bKash**, **Nagad**, **CellFin / IBBL Bank**, **Bank Transfer**) or cryptocurrency (**Binance USDT**).

Administrators monitor operations, manage financial ledgers, inspect user profiles, control exchange and reward rates, broadcast announcements, and audit transactions through a responsive web-based **Admin Control Center** accessible via desktop browser or embedded directly within Telegram as a Telegram Mini App (TMA).

---

## 2. High-Level Architectural Topology

```
                  +-------------------------------------------------+
                  |                 End Users                       |
                  |          (Telegram Mobile & Desktop)            |
                  +------------------------+------------------------+
                                           |
                                  HTTPS Webhook Updates
                                           |
                                           v
+-----------------------------------------------------------------------------------+
|               PlayOrderBot Production Runtime (Render Docker Container)           |
|                                                                                   |
|  +------------------------+  +-------------------------+  +--------------------+  |
|  |   Health-Check Server  |  |    Webhook Dispatcher   |  |   Static Frontend  |  |
|  |     (GET /health)      |  |  (POST /api/webhook/...) |  |   (/admin, /assets)|  |
|  +------------------------+  +------------+------------+  +---------+----------+  |
|                                           |                         |             |
|                                           v                         v             |
|                             +-----------------------------+         |             |
|                             |      Admin REST API         |<--------+             |
|                             |   (/api/admin/* endpoints)  |   (Admin WebApp UI)   |
|                             +--------------+--------------+                       |
|                                            |                                      |
|                                            v                                      |
|                             +-----------------------------+                       |
|                             |     Core Service Layer      |                       |
|                             | - OrderService              |                       |
|                             | - PayoutService             |                       |
|                             | - DoubleEntryLedgerEngine   |                       |
|                             | - GooglePlayService         |                       |
|                             | - AdminRoleService (RBAC)   |                       |
|                             | - SettingsService & Audit   |                       |
|                             +--------------+--------------+                       |
|                                            |                                      |
+--------------------------------------------|--------------------------------------+
                                             |
                   +-------------------------+-------------------------+
                   |                                                   |
                   v                                                   v
+------------------------------------+               +------------------------------------+
|        Google Play Services        |               |      Google Cloud Firestore        |
|  - Google Play Developer API v3    |               |  - orders, users, balances         |
|  - Service Account Authentication  |               |  - withdrawals, ledger_transactions|
|  - Real-time Purchase Verification |               |  - settings, audit_logs, roles     |
+------------------------------------+               +------------------------------------+
```

---

## 3. Subsystem Breakdown

### 3.1 Telegram Bot Subsystem
- **Framework:** `python-telegram-bot` (v22.8+), fully asynchronous `asyncio` architecture.
- **Entry Points:** `bot.py` (polling / worker execution) and `app/webhook.py` (production containerized HTTP webhook).
- **Core User Handlers:**
  - `start_handler`: Onboarding, language setup (Bengali/English), referral tracking, persistent reply keyboard.
  - `start_order_submission`: 6-state `ConversationHandler` capturing package name, product ID (SKU), Google Play purchase token, Google Play Order ID (`GPA.xxxx-xxxx-xxxx-xxxxx`), and evidence screenshots.
  - `start_withdrawal`: 4-state `ConversationHandler` managing payment rail selection, account validation, amount confirmation, and FIFO queue insertion.
  - `ref_handle_menu_text_message`: Central router handling navigation buttons (`👤 My Profile`, `➕ Submit Order`, `💳 Withdraw`, `📋 Orders`, `ℹ️ Help & Support`).
  - `ref_orders_pdf_callback`: High-fidelity signed PDF statement generation delivering chronological order histories or detailed rejection notices.

### 3.2 Automatic Verification Subsystem
- **Core Engine:** `OrderService` (`app/services/order_service.py`) coupled with `GooglePlayService` (`app/services/google_play_service.py`).
- **Validation Authority:** Direct, real-time query to the Google Play Developer API (`androidpublisher.purchases.products.get`).
- **Replay & Fraud Protection:**
  - SHA-256 hash checking against all historical purchase tokens.
  - Strict string normalization and uniqueness enforcement on Google Play Order IDs (`GPA.xxxx`).
  - Global `common_purchase_start_time` cutoff: automatically rejects submissions purchased before system inception.
  - Expiration policy: orders older than 30 days are automatically badged `EXPIRED`.
- **Immediate Financial Settlement:** When an order is confirmed, an atomic database transaction credits the user's available balance and appends an immutable double-entry journal line.

### 3.3 Financial Ledger & Payout Subsystem
- **Accounting Engine:** `DoubleEntryLedgerEngine` (`app/services/double_entry_ledger.py`) strictly enforcing the invariant:
  $$\sum \text{Debits} \equiv \sum \text{Credits}$$
- **Currency Standard:** Integer minor units (paisa), where $100\text{ paisa} = 1.00\text{ BDT}$. Zero floating-point arithmetic.
- **Withdrawal Processing:**
  - Globally harmonized ৳50.00 BDT minimum withdrawal across all 5 payment rails (**bKash**, **Nagad**, **Binance USDT**, **CellFin IBBL**, **Bank Transfer**).
  - Strict reservation pattern: funds are deducted from available balance and placed into `Liability:PendingPayouts` upon request creation.
  - Single active payout limit per user (`uq_active_payout_per_user`).
  - Idempotent disbursement and rejection rollback capabilities.

### 3.4 Admin Control Center (Web Frontend & Backend API)
- **Frontend Stack:** Modern React 18 SPA built with Vite, Tailwind CSS, Lucide icons, and Chart.js.
- **Backend Stack:** Native Python HTTP server (`ThreadingHTTPServer`) serving `/api/admin/*` endpoints with zero external framework overhead.
- **Security & RBAC:**
  - Dual-layer security: Telegram WebApp HMAC authentication + Argon2-hashed admin master password.
  - Session tokens with 32-byte cryptographically derived CSRF tokens and idle timeouts.
  - Multi-tier Role-Based Access Control (**Super Admin**, **Operator**, **Support Agent**, **Auditor**).
  - Mandatory audit trail logging for every privileged mutation.

---

## 4. Repository & Runtime Parity Architecture

The repository enforces a strict dual-deployment architecture:
1. `app/`: Canonical runtime imported by containerized servers, long-polling processes, and automated test runners.
2. `functions/app/`: Mirror runtime designated for serverless / edge environments.

> **CRITICAL ARCHITECTURAL INVARIANT:**  
> All 52 Python modules across `app/` and `functions/app/` maintain **100% byte-for-byte SHA256 checksum parity**. No modification is ever permitted in one directory without identical synchronization in the other.

---

## 5. Technology Stack Summary

| Layer | Technologies / Libraries |
|---|---|
| **Programming Language** | Python 3.12 (Backend) / ECMAScript 2022 (Frontend) |
| **Telegram Framework** | `python-telegram-bot` >= 22.8 (`asyncio`, `ConversationHandler`) |
| **Databases** | Google Cloud Firestore (Primary) & SQLite 3 with WAL Mode (Local) |
| **External APIs** | Google Play Developer API v3, Google OAuth 2.0 Service Accounts |
| **Cryptography** | `argon2-cffi` (Admin Passwords), `hashlib.sha256` (Tokens & CSRF), `hmac` (Telegram) |
| **PDF Generation** | ReportLab (Custom Canvas, Tables, Dynamic Barcodes, Signed Receipts) |
| **Frontend Framework** | React 18, Vite 5, Tailwind CSS 3, Lucide React, Chart.js |
| **Infrastructure** | Docker, Render Cloud Platform (`render.yaml`), Cloudflare Edge CDN |
| **Test Framework** | `pytest`, `pytest-asyncio`, `pytest-mock` (166+ automated tests) |
