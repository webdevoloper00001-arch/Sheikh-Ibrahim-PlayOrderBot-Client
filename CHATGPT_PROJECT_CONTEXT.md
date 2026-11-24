# CHATGPT PROJECT CONTEXT & MASTER ARCHITECTURAL BRIEFING
## PlayOrderBot Client — Comprehensive Knowledge Base & System Specification

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Document Audience:** ChatGPT / Future AI Software Architects  
**Authoritative Environment:** Render Production (`https://sheikh-ibrahim-playorderbot-client.onrender.com`)  
**Production Service ID:** `srv-dbspb8rbc2fs73c6lq8g` (`playorderbot`)  
**Active Git Branch:** `main` (Latest Verified Commit: `fdb1166`)  
**Date:** November 24, 2026

---

## 1. Executive Briefing: What is PlayOrderBot Client?

**PlayOrderBot Client** is an automated, production-grade financial order processing, verification, and disbursement platform built around a Telegram Bot interface and a React 18 Admin Control Center.

### The Core Business Model
1. **User Action:** Mobile users make in-app purchases (such as Google Play Cards or in-app items) inside approved Android applications (e.g. `com.imagefiletoolkit.image_file_toolkit`).
2. **Submission:** Users submit their purchase evidence (application package, product SKU, purchase token, Google Play Order ID `GPA.xxxx`, and receipt screenshots) through the Telegram Bot.
3. **Automated Verification:** The system interfaces directly with the official **Google Play Developer API v3** in real time to verify purchase legitimacy, check for cancellations/refunds, validate ownership, and ensure the order was placed after system launch and within the last 30 days.
4. **Instant Crediting:** Valid orders are instantly credited with a financial reward in Bangladeshi Taka (BDT, tracked in 64-bit integer minor units called **paisa**, where 100 paisa = 1.00 BDT).
5. **Disbursement (Withdrawals):** Users withdraw their accumulated available balance to Bangladeshi mobile financial services (**bKash**, **Nagad**, **CellFin / IBBL Bank**, **Bank Transfer**) or cryptocurrency (**Binance USDT** at a fixed rate of 129 BDT / USDT).
6. **Administration:** System administrators monitor transaction volume, review inconclusive orders, inspect user profiles, disburse payouts, manage pricing rules, broadcast messages, and audit activities through the web-based **Admin Control Center** (accessible via browser or embedded as a Telegram Mini App).

---

## 2. High-Level Architectural Topology

```
+-----------------------------------------------------------------------------------------+
|                                    END USERS (TELEGRAM)                                 |
+--------------------------------------------+--------------------------------------------+
                                             | Webhook Updates (HTTPS)
                                             v
+-----------------------------------------------------------------------------------------+
|                         RENDER DOCKER CONTAINER (PORT 8080)                             |
|                                                                                         |
|  [ app/webhook.py ] -----------------------------------------------------------------+  |
|  - Validates X-Telegram-Bot-Api-Secret-Token                                         |  |
|  - Deduplicates update_ids atomically via webhook_updates collection                 |  |
|  - Dispatches Telegram updates to python-telegram-bot Application                   |  |
|  - Serves static compiled React assets from web/dist/ at /admin                     |  |
|  - Serves REST API routes at /api/admin/* (via app/handlers/admin_api.py)           |  |
|                                                                                      |  |
|  [ app/health_server.py ] -----------------------------------------------------------+  |
|  - Responds to platform health checks at GET /health (HTTP 200 OK)                   |  |
|                                                                                      |  |
|  [ Core Application & Service Layer ]                                                |  |
|  - UserService (app/services/user_service.py)                                       |  |
|  - OrderService (app/services/order_service.py)                                     |  |
|  - GooglePlayService (app/services/google_play_service.py)                           |  |
|  - DoubleEntryLedgerEngine (app/services/double_entry_ledger.py)                     |  |
|  - PayoutService (app/services/payout_service.py)                                   |  |
|  - AdminRoleService (app/services/admin_role_service.py)                             |  |
|  - AdminDashboardService (app/services/admin_dashboard_service.py)                   |  |
|  - SettingsService & AuditService (app/services/settings_service.py)                 |  |
+--------------------+-----------------------------------------------+--------------------+
                     |                                               |
                     v                                               v
+------------------------------------+             +------------------------------------+
|        GOOGLE PLAY SERVICES        |             |       GOOGLE CLOUD FIRESTORE       |
|  - Google Play Developer API v3    |             |  Database: playorderbot-a371b      |
|  - Purchases.products API          |             |  Collections: users, orders,       |
|  - Service Account Authentication  |             |  balances, withdrawals, ledger     |
+------------------------------------+             +------------------------------------+
```

---

## 3. How the Telegram Bot Works

### 3.1 Entry Point & Dispatching
- **Bot Launcher:** `bot.py` is the top-level script executed by Docker (`CMD ["python", "bot.py"]`). In production (`WEBHOOK_MODE=true`), it initializes the webhook runtime defined in `app/webhook.py`.
- **Primary Handlers Module:** `app/handlers/user_handlers.py` contains all conversation state machines and callback routers.
- **Common Commands:** `app/handlers/common.py` handles `/start`, `/help`, `/menu`, `/language`, `/cancel`, and `/admin`.

### 3.2 Persistent User Interface
End users always have access to a persistent 6-button reply keyboard:
- `➕ Submit Order` $\rightarrow$ Initiates order submission flow.
- `💳 Withdraw` $\rightarrow$ Initiates withdrawal request flow.
- `👤 My Profile` $\rightarrow$ Displays balance sheet, account status, and quick links.
- `📋 Orders` $\rightarrow$ Downloads signed PDF order history statement.
- `⚙️ Payment Method` $\rightarrow$ Manages saved payout destinations.
- `ℹ️ Help & Support` $\rightarrow$ Displays video tutorials, FAQs, and support ticket creation.

### 3.3 The Order Submission Conversation Flow
Managed by `start_order_submission` (`app/handlers/user_handlers.py`, line ~60):
1. **State `ORDER_PACKAGE`:** User enters package name (e.g. `com.imagefiletoolkit.image_file_toolkit`).
2. **State `ORDER_SKU`:** User enters SKU or clicks `⏩ Skip SKU`.
3. **State `ORDER_TOKEN`:** User enters purchase token or clicks `⏩ Skip Token`.
4. **State `ORDER_ID`:** User enters Google Play Order ID (`GPA.xxxx-xxxx-xxxx-xxxxx`).
5. **State `ORDER_DESC`:** User uploads receipt screenshot or text description.
6. **State `ORDER_CONFIRM`:** User reviews calculated listed price, category rate, and reward in BDT. Clicking `✅ Confirm & Submit` calls `OrderService.submit_order`.

### 3.4 The Withdrawal Conversation Flow
Managed by `start_withdrawal` (`app/handlers/user_handlers.py`, line ~170):
1. **State `WITHDRAW_METHOD`:** Selects from `bKash`, `Nagad`, `Binance`, `CellFin`, `Bank Transfer`.
2. **State `WITHDRAW_WALLET`:** Enters destination wallet/account (validated for 11 digits on Bangladeshi rails).
3. **State `WITHDRAW_AMOUNT`:** Enforces **Full Available Balance Withdrawal** policy. Aborts if balance is $< \text{৳}50.00$ BDT.
4. **State `WITHDRAW_CONFIRM`:** Features an **In-Flight Lock** (`withdraw_in_flight`) preventing duplicate double clicks. Calls `PayoutService.request_payout`, reserves funds, and posts double-entry ledger lines.

---

## 4. How Automatic Order Verification Works

**Core File:** `app/services/order_service.py` (lines 270–720) & `app/services/google_play_service.py`.

### Step-by-Step Verification Pipeline:
1. **Account Status Check:** Ensures user is not in `SUSPENDED` status (`is_user_suspended`).
2. **Token Replay Defense:** Hashes purchase token with SHA-256 and checks `orders.purchase_token_hash`. If already present in any active/approved order, rejects with `DUPLICATE_TOKEN_FOUND`.
3. **Order ID Collision Check:** Normalizes `GPA.xxxx` to uppercase and checks `orders.order_id_normalized`. If duplicate found, rejects with `DUPLICATE_FOUND`.
4. **Auto-Verify Feasibility Check:**
   ```python
   can_auto_verify = bool(auto_verify and tok and google_play_service and google_play_service.is_owned_package(pkg))
   ```
   - If `False` $\rightarrow$ Order saved with `submission_status: PENDING_REVIEW`, `verification_status: NOT_CHECKED`, `financial_status: NOT_ELIGIBLE` (queued for manual inspection).
   - If `True` $\rightarrow$ Invokes Google Play API.
5. **Google Play API Execution:**
   Calls `androidpublisher.purchases.products.get(packageName, productId, token)`.
6. **Outcome Branching:**
   - **`VERIFIED` (`purchaseState == 0`):**
     - Checks `purchaseTimeMillis` against `common_purchase_start_time` (global system launch cutoff). If purchased before cutoff $\rightarrow$ `REJECTED`, `PURCHASE_BEFORE_COMMON_START`.
     - Checks 30-day expiration window. If $> 30$ days old $\rightarrow$ `REJECTED`, `ORDER_EXPIRED`.
     - Checks future purchase date. If in future $\rightarrow$ `REJECTED`, `FUTURE_PURCHASE_DATE`.
     - If all pass $\rightarrow$ **Atomic Credit:** `atomic_credit_order` increments `balances.available_paisa`, sets order to `APPROVED` / `GOOGLE_API_CONFIRMED` / `CREDITED`, and posts double-entry journal transaction (`Expense:RewardsPool` $\rightarrow$ `Liability:UserBalance`).
   - **`INVALID_PURCHASE` / `PURCHASE_CANCELED` (`purchaseState == 1`):**
     - Order marked `REJECTED` / `GOOGLE_API_FAILED` / `NOT_ELIGIBLE`.
   - **`PURCHASE_PENDING` (`purchaseState == 2`):**
     - Order retained in `PENDING_REVIEW` / `PURCHASE_PENDING` / `NOT_ELIGIBLE`.
   - **API Outage / Timeout / Rate Limit:**
     - Order safely retained in `PENDING_REVIEW` / `MANUAL_REVIEW_QUEUED` for staff review.

---

## 5. How Financial Operations & The Ledger Work

**Core Files:** `app/services/double_entry_ledger.py`, `app/common/chart_of_accounts.py`, `app/services/payout_service.py`.

### 5.1 The Mathematical Invariants
- **Integer Paisa Only:** $100\text{ paisa} = 1.00\text{ BDT}$. No floats.
- **Double-Entry Equilibrium:**
  $$\sum \text{Debits} \equiv \sum \text{Credits}$$
- **Append-Only Immutability:** No deletions or updates to posted lines. Corrections use `REVERSAL`.

### 5.2 The 4 Money Movement States
1. **Order Credit:**
   `Debit: Expense:RewardsPool` | `Credit: Liability:UserBalance:{uid}`
2. **Withdrawal Reservation:**
   `Debit: Liability:UserBalance:{uid}` | `Credit: Liability:PendingPayouts:{uid}`
3. **Withdrawal Settlement (Mark Paid):**
   `Debit: Liability:PendingPayouts:{uid}` | `Credit: Asset:BankCash`
4. **Withdrawal Rejection (Release):**
   `Debit: Liability:PendingPayouts:{uid}` | `Credit: Liability:UserBalance:{uid}`

### 5.3 Global Withdrawal Policy
- **Minimum Withdrawal:** Globally harmonized at **৳50.00 BDT** (5,000 paisa) across all rails.
- **Binance USDT Rate:** Fixed formula: $\text{USDT} = \text{BDT} / 129.00$, rounded to 2 decimal places (`ROUND_HALF_UP`).
- **Single Active Payout Limit:** Users can have only 1 active withdrawal in the queue at any time.

---

## 6. How the Admin Control Center Works

**Frontend Root:** `web/src/` (React 18, Vite 5, Tailwind CSS).  
**Backend REST API:** `app/handlers/admin_api.py`.

### 6.1 Authentication & Master Password Gate
- **Layer 1:** Telegram WebApp `initData` HMAC-SHA256 signature validation.
- **Layer 2 (`PasswordGate.jsx`):** Second-layer master password verified with Argon2id.
- **Session Tokens:** 64-char token, 32-char CSRF token, 1-hour idle timeout, 24-hour absolute expiration.

### 6.2 The 13 Admin Modules
1. `dashboard`: Executive KPI cards, queues, velocity, DAU/WAU, and Chart.js analytics.
2. `orders`: Full order management, screenshot modal, manual approvals, and rejections.
3. `users`: User list and 360-degree forensic `UserInspectionDrawer` (orders, payouts, ledger, notes).
4. `withdrawals`: FIFO payout queue, account reveal, mark paid (with TrxID), and payout rejections.
5. `payment-methods`: Enable/disable payment rails, fee rules, and minimums.
6. `currency-pricing`: Manage package rates, SKU multipliers, and pricing simulation.
7. `ledger`: Institutional double-entry audit records with itemized journal legs.
8. `refunds`: Dispute management and Google Play automated refund detection trigger.
9. `broadcast`: Targeted announcement authoring, test dispatch, and campaign queue.
10. `reports`: Exportable analytical reports in CSV and JSON formats.
11. `settings`: Global cutoff date (`common_purchase_start_time`), maintenance mode, channel guard.
12. `roles`: Staff accounts, role assignments, self-demotion prevention, and last Super Admin guard.
13. `audit-trail`: Immutable log of every privileged mutation across the system.

---

## 7. Protected Files & Critical Rules — NEVER BREAK THESE

### 1. The 100% Dual-Runtime Parity Rule
- Every file in `app/` has an identical twin in `functions/app/`.
- **Invariant:** All 52 Python modules must maintain **100% byte-for-byte SHA256 parity**. If you modify `app/foo.py`, you must immediately copy it to `functions/app/foo.py`.

### 2. The Protected File Rule: `web/src/api/client.js`
- **Expected SHA-256:** `B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0`
- Do NOT edit `web/src/api/client.js` unless explicitly authorized. The test suite strictly validates this checksum.

### 3. Financial Immutability Rule
- Never delete or modify records in `ledger_transactions` or historical `withdrawals`.
- Never execute real financial transactions during automated testing.

---

## 8. Key Source File Map

| Purpose / Domain | Key Source Files |
|---|---|
| **Bot Entry Points** | `bot.py`, `app/webhook.py`, `app/health_server.py` |
| **Telegram Handlers** | `app/handlers/user_handlers.py`, `app/handlers/common.py`, `app/handlers/keyboards.py` |
| **Admin REST API** | `app/handlers/admin_api.py` (8,000+ lines covering all 62+ admin endpoints) |
| **Order Verification** | `app/services/order_service.py`, `app/services/google_play_service.py` |
| **Financial Ledger** | `app/services/double_entry_ledger.py`, `app/services/payout_service.py` |
| **Dashboard Analytics**| `app/services/admin_dashboard_service.py` |
| **Security & RBAC** | `app/services/admin_role_service.py`, `app/services/admin_password_service.py` |
| **Database Repositories**| `app/database/firestore_repo.py`, `app/database/connection.py`, `app/database/daos/*` |
| **PDF Statements** | `app/services/pdf_service.py` |
| **Frontend Root** | `web/src/App.jsx`, `web/src/components/layout/Sidebar.jsx` |
| **Frontend Pages** | `web/src/pages/*.jsx` (13 modular pages matching the 13 modules) |
| **Test Suites** | `tests/test_withdrawal_and_order_bugfix.py`, `tests/test_production_safety_check.py` |

---

## 9. Current Operational Status & Next Development Steps

- **Completed:**
  - Full synchronization between Main Bot and Client Bot.
  - Resolved `TRANSACTION_CONCURRENCY_ERROR` on withdrawals (added retry backoff + in-flight lock).
  - Resolved missing submitted orders in history (delivered `All_Orders_Rejected.pdf` when 100% rejected).
  - Globally harmonized ৳50 BDT minimum withdrawal across all 5 payment rails.
  - Verified 100% parity across all 52 modules.
  - Verified 166 passing unit/integration tests with 0 failures.
  - Git commit `fdb1166` pushed to GitHub `main` and live on Render with `HTTP 200 OK`.
- **Recommended Next Step:**
  - Conduct progressive, module-by-module validation of Admin Panel modules (starting with Module 2: Orders) without making disruptive structural changes.
