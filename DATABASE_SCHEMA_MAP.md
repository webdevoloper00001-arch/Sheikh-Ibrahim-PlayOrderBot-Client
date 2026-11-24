# DATABASE SCHEMA MAP
## PlayOrderBot Client — Complete Data Model & Schema Architecture

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Primary Database Engine:** Google Cloud Firestore (Document/NoSQL in Production)  
**Fallback/Local Engine:** SQLite 3 with WAL Mode (`PRAGMA foreign_keys = ON;`)  
**Schema Definition Source:** `app/database/firestore_repo.py`, `app/database/schema.sql`, `app/database/daos/*`

---

## 1. Dual-Database Architecture & Dynamic Collection Resolution

The platform supports both **Google Cloud Firestore** (production high-concurrency cloud storage) and **SQLite 3** (local hermetic development and container fallback).

In Firestore mode, collection names are dynamically resolved through `get_collection_name(base_name)` to allow environment-level or tenant-level namespacing:
```python
resolved_collection = self.get_collection_name("orders")
```

---

## 2. Complete Entity & Collection Directory

---

### 2.1 Entity: Users (`users`)
- **Purpose:** Central identity record for all Telegram users interacting with the bot.
- **Document Key / Primary Key:** Numeric `telegram_id` (Firestore stringified doc ID; SQLite integer PK).
- **Core Fields:**
  | Field | Type | Description |
  |---|---|---|
  | `telegram_id` | Integer | Unique numeric Telegram User ID |
  | `username` | String / Null | Telegram @handle |
  | `first_name` | String / Null | User's displayed first name |
  | `language` | String | User locale (`bn` for Bengali, `en` for English). Default: `bn` |
  | `account_status` | String | Status enum: `ACTIVE`, `TRUSTED`, `SUSPENDED` |
  | `preferred_withdrawal_method` | String / Null | User's preferred payment rail (`bKash`, `Nagad`, `Binance`, `CellFin`, `Bank`) |
  | `default_payment_method` | String / Null | Legacy alias for payment rail |
  | `default_wallet_number` | String / Null | Saved 11-digit mobile wallet number |
  | `binance_uid` | String / Null | Saved Binance account identifier |
  | `binance_username` | String / Null | Saved Binance nickname |
  | `notifications_enabled` | Boolean / Int | Push notification preference flag |
  | `referred_by` | Integer / Null | Telegram ID of the user who invited this account |
  | `created_at` | Timestamp | Account creation timestamp (UTC) |
  | `updated_at` | Timestamp | Last profile update timestamp |
- **Indexes:** Unique index on `telegram_id`, index on `referred_by`.

---

### 2.2 Entity: Balances (`balances`)
- **Purpose:** Financial balance sheet for each individual user.
- **Document Key / Primary Key:** Stringified user ID (`str(telegram_id)`).
- **Core Fields:**
  | Field | Type | Description |
  |---|---|---|
  | `user_id` / `telegram_id` | Integer | User foreign key |
  | `available_paisa` | Integer | Current funds available for withdrawal (in paisa: 100 paisa = 1 BDT) |
  | `available_bdt` | Float / String | Available balance represented in decimal BDT |
  | `reserved_paisa` | Integer | Funds locked in in-flight withdrawal requests |
  | `pending_paisa` | Integer | Anticipated earnings from orders currently under review |
  | `total_credited_paisa` | Integer | Cumulative lifetime earnings credited from approved orders |
  | `total_withdrawn_paisa`| Integer | Cumulative lifetime disbursements successfully marked paid |
  | `updated_at` | Timestamp | Last balance mutation timestamp |
- **Invariants:** $\text{available\_paisa} \ge 0$, $\text{reserved\_paisa} \ge 0$. Mutated strictly through atomic transactions.

---

### 2.3 Entity: Orders (`orders`)
- **Purpose:** Authoritative record of submitted Google Play purchase receipts and verification lifecycles.
- **Document Key / Primary Key:** `order_code` (e.g. `ORD-E4650049`).
- **Core Fields:**
  | Field | Type | Description |
  |---|---|---|
  | `order_code` | String (Unique) | System-generated alphanumeric order identifier |
  | `user_id` | Integer | Submitting user's Telegram ID |
  | `application_package`| String | Target Android app package (e.g. `com.imagefiletoolkit.image_file_toolkit`) |
  | `product_id` | String / Null | SKU or in-app item identifier |
  | `order_id_normalized`| String | Uppercase standardized Google Play Order ID (`GPA.xxxx-xxxx-xxxx-xxxxx`) |
  | `purchase_token_hash`| String / Null | SHA-256 hash of the Google Play purchase token |
  | `purchase_date` | String | Purchase timestamp reported by Google Play |
  | `submission_status` | String | Lifecycle enum: `PENDING_REVIEW`, `APPROVED`, `REJECTED`, `EXPIRED`, `NEEDS_INFORMATION`, `DUPLICATE` |
  | `verification_status`| String | Verification enum: `NOT_CHECKED`, `GOOGLE_API_CONFIRMED`, `GOOGLE_API_FAILED`, `PURCHASE_PENDING`, `PURCHASE_BEFORE_COMMON_START`, `ORDER_EXPIRED` |
  | `financial_status` | String | Settlement enum: `NOT_ELIGIBLE`, `AWAITING_CREDIT`, `CREDITED`, `REVERSED` |
  | `reward_amount_minor`| Integer | Confirmed reward amount in integer paisa |
  | `evidence_file_id` | String / Null | Telegram File ID of submitted receipt screenshot |
  | `receipt_screenshots`| Array / JSON | Structured metadata list of all uploaded receipt images |
  | `verification_data` | JSON String | Sanitized non-sensitive Google Play Developer API response metadata |
  | `reviewed_by` | Integer / Null | Admin Telegram ID who acted on order (0 for automated system) |
  | `reviewed_at` | Timestamp | Timestamp when decision was executed |
  | `review_note` | String / Null | Explanatory note or automated rejection reason |
  | `created_at` | Timestamp | Submission timestamp |
- **Indexes:**
  - Unique index on `purchase_token_hash` (preventing token replays across all users).
  - Index on `order_id_normalized` (detecting Order ID duplicates).
  - Compound index on `user_id` + `created_at`.
  - Index on `submission_status`.

---

### 2.4 Entity: Withdrawals (`withdrawals` / `payout_requests`)
- **Purpose:** FIFO queue tracking all user withdrawal requests from initial reservation to disbursement.
- **Document Key / Primary Key:** `payout_code` (e.g. `PAY-3A9B2C1D`).
- **Core Fields:**
  | Field | Type | Description |
  |---|---|---|
  | `payout_code` | String (Unique) | System-generated payout identifier |
  | `user_id` | Integer | Requesting user's Telegram ID |
  | `amount_minor` | Integer | Requested payout amount in integer paisa (Min: 5000 paisa / ৳50.00 BDT) |
  | `currency` | String | Currency tag (`BDT` or `USDT`) |
  | `payment_method` | String | Payment rail: `bKash`, `Nagad`, `Binance`, `CellFin`, `Bank Transfer` |
  | `recipient_wallet` | String | Destination account number / Binance UID / Bank details |
  | `status` | String | Lifecycle enum: `REQUESTED`, `UNDER_REVIEW`, `APPROVED`, `PROCESSING`, `PAID`, `REJECTED`, `CANCELLED` |
  | `payment_reference` | String / Null | External transaction reference (e.g. bKash/Nagad TrxID) |
  | `reviewed_by` | Integer / Null | Admin Telegram ID who approved/disbursed payout |
  | `reviewed_at` | Timestamp | Timestamp when payout was marked paid or rejected |
  | `review_note` | String / Null | Administrative note or rejection explanation |
  | `created_at` | Timestamp | Request creation timestamp |
- **Uniqueness Constraint:** Unique partial index enforcing **only 1 active withdrawal per user** in (`REQUESTED`, `UNDER_REVIEW`, `APPROVED`, `PROCESSING`, `PENDING`).

---

### 2.5 Entity: Financial Ledger (`ledger_transactions` / `ledger_entries`)
- **Purpose:** Append-only, immutable double-entry journal tracking all money movement.
- **Document Key / Primary Key:** `transaction_id` or `entry_code` (e.g. `TX-7F8A1B2C`).
- **Core Fields:**
  | Field | Type | Description |
  |---|---|---|
  | `entry_code` | String (Unique) | Unique journal transaction reference |
  | `entry_type` | String | Type enum: `ORDER_CREDIT`, `PAYOUT_RESERVATION`, `PAYOUT_SETTLEMENT`, `PAYOUT_RELEASE`, `ADMIN_ADJUSTMENT`, `REVERSAL` |
  | `amount_minor` | Integer | Net transaction volume in paisa |
  | `currency` | String | `BDT` |
  | `debit_account` | String | Chart of accounts debit leg (e.g. `Expense:RewardsPool`) |
  | `credit_account` | String | Chart of accounts credit leg (e.g. `Liability:UserBalance:{uid}`) |
  | `lines` / `legs` | Array of Objects | Detailed debit and credit line objects (`account_id`, `direction`, `amount_minor`) |
  | `is_balanced` | Boolean | True if $\sum \text{Debits} == \sum \text{Credits}$ |
  | `related_order_id` | String / Null | Associated order code |
  | `related_payout_id`| String / Null | Associated payout code |
  | `idempotency_key` | String (Unique) | Unique key preventing duplicate processing |
  | `created_by` | String | Actor ID (`SYSTEM_GOOGLE_PLAY_API` or admin identifier) |
  | `created_at` | Timestamp | Immutable journal posting timestamp |

---

### 2.6 Entity: Audit Logs (`audit_logs`)
- **Purpose:** Institutional compliance log of all privileged administrative events.
- **Document Key:** Auto-generated UUID.
- **Core Fields:** `log_id`, `actor_telegram_id`, `actor_id`, `action`, `category` (`FINANCIAL`, `ORDER`, `AUTH`, `SYSTEM`), `entity_type`, `entity_id`, `details` (JSON before/after diff), `created_at`.

---

### 2.7 Other System Collections
- `settings`: Global configuration pairs (`common_purchase_start_time`, `maintenance_mode`, `mandatory_channel_id`).
- `payment_methods`: Configuration documents for each supported payment rail.
- `pricing_rules`: Currency multipliers and category pricing formulas.
- `admin_users`: Administrative accounts, assigned roles, and statuses.
- `admin_roles`: Role definitions and permission scopes.
- `admin_recovery_codes`: Cryptographically hashed 6-digit recovery codes with 15-minute expirations.
- `disputes`: Customer order dispute records and administrative findings.
- `support_records`: Interactive support tickets opened by users.
- `broadcasts`: Broadcast campaigns, targeting criteria, and delivery counters.
- `webhook_updates`: In-flight update deduplication locks.
- `bot_state`: ConversationHandler session persistence.

---

## 3. Entity-Relationship Diagram

```mermaid
erDiagram
    USERS ||--o| BALANCES : "owns balance sheet"
    USERS ||--o{ ORDERS : "submits"
    USERS ||--o{ WITHDRAWALS : "requests"
    USERS ||--o{ PAYMENT_METHODS : "configures"
    USERS ||--o{ SUPPORT_RECORDS : "opens"
    USERS ||--o{ DISPUTES : "initiates"

    ORDERS ||--o{ LEDGER_TRANSACTIONS : "generates credit"
    ORDERS ||--o| DISPUTES : "disputed by"

    WITHDRAWALS ||--o{ LEDGER_TRANSACTIONS : "reserves and settles"

    ADMIN_USERS ||--o{ AUDIT_LOGS : "acts as actor"
    ADMIN_USERS }|--|| ADMIN_ROLES : "assigned role"
```
