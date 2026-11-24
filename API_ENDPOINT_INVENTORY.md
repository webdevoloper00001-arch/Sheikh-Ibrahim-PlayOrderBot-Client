# API ENDPOINT INVENTORY
## PlayOrderBot Client — Complete REST API Catalog

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Primary Dispatcher:** `app/handlers/admin_api.py` (`handle_admin_api_request`)  
**Base Route Prefix:** `/api/admin/`  
**Authentication Standard:** Dual-Layer Session Token (`X-Admin-Session-Token`) + Cryptographic CSRF Token (`X-CSRF-Token`)

---

## 1. Authentication & Session Management APIs

| Endpoint | Method | Purpose | Auth | RBAC Permission | Service Handler |
|---|---|---|---|---|---|
| `/api/admin/auth/session` | `GET` | Restores admin session from token / Telegram initData | Optional | Public / Initial | `admin_api.py` |
| `/api/admin/auth/session` | `POST` | Authenticates via Telegram WebApp initData HMAC | None | Public | `admin_api.py` |
| `/api/admin/auth/login` | `POST` | Primary administrator login endpoint | None | Public | `admin_api.py` |
| `/api/admin/auth/logout` | `POST` | Revokes current admin session and clears cookies | Session | Authenticated | `admin_api.py` |
| `/api/admin/auth/refresh` | `POST` | Refreshes idle session timeout | Session | Authenticated | `admin_api.py` |
| `/api/admin/auth/password/status` | `GET` | Checks if master second-layer password is set | Session | Authenticated | `admin_password_service.py` |
| `/api/admin/auth/password/setup` | `POST` | Sets up initial master password (Argon2 hash) | Session | Super Admin | `admin_password_service.py` |
| `/api/admin/auth/password/verify` | `POST` | Verifies master password to unlock privileged routes | Session | Authenticated | `admin_password_service.py` |
| `/api/admin/auth/password/change` | `POST` | Changes existing master password | Session | Super Admin | `admin_password_service.py` |
| `/api/admin/auth/recovery/request` | `POST` | Generates 6-digit emergency password recovery code | Session | Super Admin | `admin_password_service.py` |
| `/api/admin/auth/recovery/verify` | `POST` | Verifies 6-digit recovery code | Session | Super Admin | `admin_password_service.py` |
| `/api/admin/auth/recovery/reset` | `POST` | Resets master password via verified recovery token | Session | Super Admin | `admin_password_service.py` |

---

## 2. Executive Dashboard & Analytics APIs

| Endpoint | Method | Purpose | Auth | RBAC Permission | Service Handler |
|---|---|---|---|---|---|
| `/api/admin/overview` | `GET` | Real-time aggregate KPIs (Volume, Queues, Users, Vault) | Session | `dashboard:read` | `AdminDashboardService.get_overview` |
| `/api/admin/charts` | `GET` | Chart.js time-series data (Volume, Disbursements, Status) | Session | `dashboard:read` | `AdminDashboardService.get_charts` |
| `/api/admin/recent-activity` | `GET` | Latest 10 activities stream with masked wallets | Session | `dashboard:read` | `AdminDashboardService.get_recent_activity` |

---

## 3. Order Management APIs

| Endpoint | Method | Purpose | Auth | RBAC Permission | Service Handler |
|---|---|---|---|---|---|
| `/api/admin/orders` | `GET` | Paginated, filtered list of submitted orders | Session | `orders:read` | `order_service.py` |
| `/api/admin/orders/{code}` | `GET` | Full order detail inspection with receipt metadata | Session | `orders:read` | `order_service.py` |
| `/api/admin/orders/{code}/approve` | `POST` | Manually approves order and credits reward | Session | `orders:write` | `order_service.py` |
| `/api/admin/orders/{code}/reject` | `POST` | Rejects order with categorized reason note | Session | `orders:write` | `order_service.py` |
| `/api/admin/orders/{code}/refund` | `POST` | Reverses credited order upon refund detection | Session | `orders:write` | `order_service.py` |
| `/api/admin/orders/reconcile-refunds`| `POST` | Triggers batch Google Play refund reconciliation scan | Session | `orders:write` | `reconciliation_service.py` |

---

## 4. User Inspection & Profile APIs

| Endpoint | Method | Purpose | Auth | RBAC Permission | Service Handler |
|---|---|---|---|---|---|
| `/api/admin/users` | `GET` | User list with balance, order count, and risk status | Session | `users:read` | `user_service.py` |
| `/api/admin/users/{userId}` | `GET` | User basic profile details | Session | `users:read` | `user_service.py` |
| `/api/admin/users/{userId}/full-profile` | `GET` | 360-degree forensic profile (orders, payouts, ledger) | Session | `users:read` | `user_service.py` |
| `/api/admin/users/{userId}/status` | `POST` | Mutates account status (`ACTIVE`, `SUSPENDED`, `TRUSTED`) | Session | `users:write` | `user_service.py` |
| `/api/admin/users/{userId}/balance-adjustment` | `POST` | Executes manual ledger balance adjustment | Session | `users:write` | `DoubleEntryLedgerEngine` |
| `/api/admin/users/{userId}/notes` | `GET` | Lists internal staff notes for user | Session | `notes:read` | `admin_api.py` |
| `/api/admin/users/{userId}/notes` | `POST` | Appends new internal note for user | Session | `notes:write` | `admin_api.py` |

---

## 5. Withdrawal & Payout APIs

| Endpoint | Method | Purpose | Auth | RBAC Permission | Service Handler |
|---|---|---|---|---|---|
| `/api/admin/withdrawals` | `GET` | FIFO queue of user withdrawal requests | Session | `withdrawals:read` | `payout_service.py` |
| `/api/admin/withdrawals/{code}` | `GET` | Full payout inspection record | Session | `withdrawals:read` | `payout_service.py` |
| `/api/admin/withdrawals/{code}/reveal-account` | `POST` | Authoritative unmasking of payout destination account | Session | `withdrawals:write` | `payout_service.py` |
| `/api/admin/withdrawals/{code}/mark-paid` | `POST` | Confirms external disbursement (records TrxID) | Session | `withdrawals:write` | `payout_service.py` |
| `/api/admin/withdrawals/{code}/reject` | `POST` | Rejects payout and returns reserved funds | Session | `withdrawals:write` | `payout_service.py` |

---

## 6. Financial Ledger & Audit APIs

| Endpoint | Method | Purpose | Auth | RBAC Permission | Service Handler |
|---|---|---|---|---|---|
| `/api/admin/ledger` | `GET` | Double-entry journal entries list | Session | `ledger:read` | `double_entry_ledger.py` |
| `/api/admin/ledger/{code}` | `GET` | Itemized journal legs inspection | Session | `ledger:read` | `double_entry_ledger.py` |
| `/api/admin/audit-logs` | `GET` | Filtered system audit trail events | Session | `audit:read` | `audit_service.py` |
| `/api/admin/audit-logs/{id}` | `GET` | Specific audit log detail with JSON diff | Session | `audit:read` | `audit_service.py` |
| `/api/admin/audit-logs/export` | `GET` | Exports audit logs to compliance CSV | Session | `audit:read` | `audit_service.py` |

---

## 7. Pricing, Currency & Payment Configuration APIs

| Endpoint | Method | Purpose | Auth | RBAC Permission | Service Handler |
|---|---|---|---|---|---|
| `/api/admin/pricing/overview` | `GET` | Summary of active rates, currencies, and rules | Session | `pricing:read` | `pricing_service.py` |
| `/api/admin/pricing/currencies` | `GET` | Supported currency conversion rules | Session | `pricing:read` | `pricing_service.py` |
| `/api/admin/pricing/rules` | `GET` | Package and SKU pricing rules list | Session | `pricing:read` | `pricing_service.py` |
| `/api/admin/pricing/rules` | `POST` | Creates or updates a pricing rule | Session | `pricing:write` | `pricing_service.py` |
| `/api/admin/pricing/rules/preview` | `POST` | Simulates pricing rule evaluation on raw order | Session | `pricing:read` | `pricing_service.py` |
| `/api/admin/payment-methods` | `GET` | Active payment rails configuration | Session | `payment_methods:read` | `payment_method_service.py` |
| `/api/admin/payment-methods` | `POST` | Creates or updates payment rail settings | Session | `payment_methods:write` | `payment_method_service.py` |
| `/api/admin/payment-methods/initialize` | `POST` | Seeds default 5 payment methods | Session | `payment_methods:write` | `payment_method_service.py` |

---

## 8. Broadcast, Disputes, Settings & RBAC APIs

| Endpoint | Method | Purpose | Auth | RBAC Permission | Service Handler |
|---|---|---|---|---|---|
| `/api/admin/broadcast/stats` | `GET` | User reach counts for targeting options | Session | `broadcast:read` | `broadcast_service.py` |
| `/api/admin/broadcast/send-test` | `POST` | Dispatches test broadcast to calling admin | Session | `broadcast:write` | `broadcast_service.py` |
| `/api/admin/broadcast/campaigns` | `POST` | Schedules / creates broadcast campaign | Session | `broadcast:write` | `broadcast_service.py` |
| `/api/admin/disputes` | `GET` | Customer dispute cases list | Session | `disputes:read` | `support_service.py` |
| `/api/admin/disputes/{code}/status` | `POST` | Resolves or rejects dispute | Session | `disputes:write` | `support_service.py` |
| `/api/admin/settings` | `GET` | Global bot configuration parameters | Session | `settings:read` | `settings_service.py` |
| `/api/admin/settings/{key}` | `PUT` | Updates system configuration key | Session | `settings:write` | `settings_service.py` |
| `/api/admin/roles` | `GET` | Defined system roles metadata | Session | `roles:read` | `admin_role_service.py` |
| `/api/admin/roles/admins` | `GET` | List of privileged admin accounts | Session | `roles:read` | `admin_role_service.py` |
| `/api/admin/roles/admins` | `POST` | Grants admin role to Telegram user ID | Session | `roles:write` | `admin_role_service.py` |
| `/api/admin/roles/admins/{id}` | `PUT` | Mutates admin role / status (with self-demotion check) | Session | `roles:write` | `admin_role_service.py` |
| `/api/admin/roles/admins/{id}` | `DELETE` | Deletes admin account (with last Super Admin guard) | Session | `roles:write` | `admin_role_service.py` |
| `/api/admin/reports/export` | `GET` | Generates CSV/JSON analytical reports | Session | `reports:read` | `reporting_service.py` |
