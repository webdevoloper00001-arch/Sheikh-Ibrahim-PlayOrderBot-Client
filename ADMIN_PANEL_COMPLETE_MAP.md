# ADMIN PANEL COMPLETE MODULE MAP
## PlayOrderBot Client — Complete 13-Module Control Center Inventory

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Frontend Root:** `web/src/` (React 18 / Vite 5 / Tailwind CSS)  
**Backend Handler:** `app/handlers/admin_api.py` (Native Python REST API Dispatcher)  
**Authentication Gate:** `web/src/components/auth/PasswordGate.jsx` (Dual-Layer TMA + Master Password)

---

## 1. Global Navigation & Architecture

The Admin Control Center is structured into **13 dedicated modules** accessible via `web/src/components/layout/Sidebar.jsx` and rendered dynamically within `web/src/App.jsx`.

```
+-----------------------------------------------------------------------------------------+
|                                    PLAYORDERBOT CONTROL CENTER                          |
+-------------------+---------------------------------------------------------------------+
| SIDEBAR MODULES   | ACTIVE VIEWPORT                                                     |
|                   |                                                                     |
| 1. Dashboard      |  +---------------------------------------------------------------+  |
| 2. Orders         |  | Top Header: Active Admin Profile, Role Badge, Sync Status    |  |
| 3. Users          |  +---------------------------------------------------------------+  |
| 4. Withdrawals    |  |                                                               |  |
| 5. Payment Methods|  |                                                               |  |
| 6. Currency/Price |  |                   Module Page Component                       |  |
| 7. Ledger         |  |                                                               |  |
| 8. Refunds/Disp.  |  |                                                               |  |
| 9. Broadcast      |  +---------------------------------------------------------------+  |
| 10. Reports       |  | Secondary Drawers: UserInspectionDrawer (Full 360 Profile)    |  |
| 11. Bot Settings  |  +---------------------------------------------------------------+  |
| 12. Roles & RBAC  |                                                                     |
| 13. Audit Trail   |                                                                     |
+-------------------+---------------------------------------------------------------------+
```

---

## 2. Module-by-Module Technical Breakdown

---

### Module 1: Dashboard (`DashboardPage.jsx`)
- **Purpose:** Central operational executive cockpit displaying real-time business health, queues, and activity.
- **UI Elements:**
  - **KPI Cards:** Confirmed Order Volume (BDT), Pending Orders Queue Count & Latency, Pending Withdrawals Queue Count & Value, Active Users (DAU/WAU), Vault Balance Liability, Daily Velocity (orders/hr).
  - **Period Selectors:** `Today`, `Yesterday`, `Last 7 Days`, `Last 30 Days`, `This Month`, `Custom Date Range`.
  - **Interactive Charts:** 7-Day / 30-Day Volume & Disbursement Timeline, Order Status Breakdown Doughnut.
  - **Recent Activity Stream:** Chronological feed of orders, withdrawals, and system events with masked recipient wallets.
- **Backend Endpoints:**
  - `GET /api/admin/overview?period={period}&start_date={s}&end_date={e}`
  - `GET /api/admin/charts?period={period}`
  - `GET /api/admin/recent-activity?limit=10`
- **Backend Service:** `AdminDashboardService` (`app/services/admin_dashboard_service.py`).
- **Database Collections:** `orders`, `withdrawals`, `balances`, `users`.
- **RBAC Required:** `dashboard:read` (Super Admin, Operator, Support Agent, Auditor).
- **Current Status:** **WORKING (Audited & Repaired)**. In-memory 30s TTL caching, future-date exclusion, and Dhaka timezone boundaries verified.

---

### Module 2: Orders (`OrdersPage.jsx`)
- **Purpose:** Comprehensive management, inspection, manual review, and reconciliation of user-submitted orders.
- **UI Elements:**
  - **Data Table:** Order Code, User ID, Package Name, Google Play Order ID (`GPA.xxxx`), Product SKU, Submission Status, Verification Status, Reward (BDT), Purchase Date, Actions.
  - **Status Filters:** `All`, `PENDING_REVIEW`, `APPROVED`, `REJECTED`, `EXPIRED`, `NEEDS_INFORMATION`.
  - **Action Modals:** Order Detail Inspector, Receipt Screenshot Viewer, Manual Approval Dialog with custom reward adjustment, Rejection Dialog with predefined/custom reason tags.
- **Backend Endpoints:**
  - `GET /api/admin/orders`
  - `GET /api/admin/orders/{order_code}`
  - `POST /api/admin/orders/{order_code}/approve`
  - `POST /api/admin/orders/{order_code}/reject`
  - `POST /api/admin/orders/{order_code}/refund`
  - `POST /api/admin/orders/reconcile-refunds`
- **Backend Services:** `OrderService`, `GooglePlayService`, `DoubleEntryLedgerEngine`.
- **Database Collections:** `orders`, `balances`, `ledger_transactions`.
- **RBAC Required:** `orders:read` (Read), `orders:write` (Approval/Rejection/Refund - Super Admin, Operator).
- **Current Status:** **WORKING**. Double-spending and replay safeguards active.

---

### Module 3: Users (`UsersPage.jsx` & `UserInspectionDrawer.jsx`)
- **Purpose:** User directory, risk categorization, and 360-degree forensic inspection.
- **UI Elements:**
  - **User Table:** Telegram ID, Username, Account Status (`ACTIVE`, `TRUSTED`, `SUSPENDED`), Available Balance, Orders Count, Registration Date.
  - **Filter / Search:** Search by numeric ID or username; filter by status.
  - **User Inspection Drawer (Secondary Pane):**
    - Forensic balance summary (Available, Reserved, Credited, Withdrawn).
    - Tab 1: Order History (complete listing of all submissions).
    - Tab 2: Withdrawal History (complete listing of disbursements).
    - Tab 3: Transaction Ledger (itemized debit/credit entries).
    - Tab 4: Internal Admin Notes (collaborative notes among staff).
    - Action Controls: Account Status Toggle (`SUSPEND`, `TRUST`), Manual Balance Adjustment Dialog.
- **Backend Endpoints:**
  - `GET /api/admin/users`
  - `GET /api/admin/users/{userId}/full-profile`
  - `POST /api/admin/users/{userId}/status`
  - `POST /api/admin/users/{userId}/balance-adjustment`
  - `GET /api/admin/users/{userId}/notes`
  - `POST /api/admin/users/{userId}/notes`
- **Backend Services:** `UserService`, `DoubleEntryLedgerEngine`, `AuditService`.
- **Database Collections:** `users`, `balances`, `orders`, `withdrawals`, `ledger_transactions`, `user_notes`.
- **RBAC Required:** `users:read` (All roles), `users:write` (Status/Balance adjustments - Super Admin only).
- **Current Status:** **WORKING**. Drawer correctly loads cross-collection datasets.

---

### Module 4: Withdrawals (`WithdrawalsPage.jsx`)
- **Purpose:** FIFO queue management for processing and disbursing user withdrawal requests.
- **UI Elements:**
  - **Queue Table:** Payout Code, User ID, Payment Rail (`bKash`, `Nagad`, `Binance`, `CellFin`, `Bank`), Requested Amount (BDT / USDT), Destination Account (Masked), Status, Created Timestamp.
  - **Action Dialogs:**
    - `Reveal Account`: Authoritative unmasking of recipient account for disburser (Super Admin / Authorized Operator).
    - `Mark Paid`: Records external payment reference (e.g. bKash TrxID) and finalizes ledger settlement.
    - `Reject Payout`: Returns reserved funds back to user's available balance with audit reason.
- **Backend Endpoints:**
  - `GET /api/admin/withdrawals`
  - `GET /api/admin/withdrawals/{payoutCode}`
  - `POST /api/admin/withdrawals/{payoutCode}/reveal-account`
  - `POST /api/admin/withdrawals/{payoutCode}/mark-paid`
  - `POST /api/admin/withdrawals/{payoutCode}/reject`
- **Backend Services:** `PayoutService`, `DoubleEntryLedgerEngine`.
- **Database Collections:** `withdrawals`, `balances`, `ledger_transactions`.
- **RBAC Required:** `withdrawals:read` (All), `withdrawals:write` (Mark Paid / Reject - Super Admin, Operator).
- **Current Status:** **WORKING**. Full balance reservation and ৳50 global minimum enforced.

---

### Module 5: Payment Methods (`PaymentMethodsPage.jsx`)
- **Purpose:** Configuration of supported withdrawal channels, operational statuses, and minimum/maximum thresholds.
- **UI Elements:**
  - Method cards for `bKash`, `Nagad`, `Binance`, `CellFin (IBBL)`, and `Bank Transfer`.
  - Global toggle (Active / Maintenance).
  - Minimum payout and fee threshold inputs.
  - Button `Initialize Default Payment Rails`.
- **Backend Endpoints:**
  - `GET /api/admin/payment-methods`
  - `POST /api/admin/payment-methods`
  - `POST /api/admin/payment-methods/initialize`
  - `PUT /api/admin/payment-methods/{id}`
- **Backend Service:** `PaymentMethodService` (`app/services/payment_method_service.py`).
- **Database Collections:** `payment_methods`.
- **RBAC Required:** `payment_methods:read` (All), `payment_methods:write` (Super Admin).
- **Current Status:** **WORKING**.

---

### Module 6: Currency & Pricing Management (`CurrencyPricingPage.jsx`)
- **Purpose:** Manages package exchange rates, SKU pricing rules, fixed Binance USDT rates, and rate previews.
- **UI Elements:**
  - **Currency Rates Table:** Base currency (BDT), USD conversion, Binance USDT conversion (fixed 129 BDT / USDT).
  - **Package Pricing Rules Table:** Package Name, Item Type (`GPC`, `OTHER`), Base Rate, Multiplier, Calculated Reward (BDT).
  - **Rule Simulation Drawer:** Interactive simulator to test how a given package + SKU evaluates to a final reward.
- **Backend Endpoints:**
  - `GET /api/admin/pricing/overview`
  - `GET /api/admin/pricing/currencies`
  - `POST /api/admin/pricing/currencies`
  - `GET /api/admin/pricing/rules`
  - `POST /api/admin/pricing/rules`
  - `POST /api/admin/pricing/rules/preview`
- **Backend Service:** `PricingService` (`app/services/pricing_service.py`).
- **Database Collections:** `pricing_rules`, `currencies`, `settings`.
- **RBAC Required:** `pricing:read` (All), `pricing:write` (Super Admin).
- **Current Status:** **WORKING**.

---

### Module 7: Financial Ledger (`LedgerPage.jsx`)
- **Purpose:** Institutional double-entry audit record showing every debit and credit leg across the platform.
- **UI Elements:**
  - **Ledger Entries Table:** Entry Code, Timestamp, Entry Type (`ORDER_CREDIT`, `PAYOUT_RESERVATION`, `PAYOUT_SETTLEMENT`, `REVERSAL`), Debit Account, Credit Account, Amount (BDT), Balanced Badge, Related Entity Link.
  - **Filter Controls:** Date range picker, Account filter, Entry Type filter.
- **Backend Endpoints:**
  - `GET /api/admin/ledger`
  - `GET /api/admin/ledger/{entryCode}`
- **Backend Service:** `DoubleEntryLedgerEngine` (`app/services/double_entry_ledger.py`).
- **Database Collections:** `ledger_transactions`.
- **RBAC Required:** `ledger:read` (Super Admin, Auditor).
- **Current Status:** **WORKING**. Strict mathematical balancing enforced on every write.

---

### Module 8: Refunds & Disputes (`RefundsPage.jsx`)
- **Purpose:** Management of customer disputes and detection of Google Play refunded transactions.
- **UI Elements:**
  - **Disputes Table:** Dispute Code, Order Code, User ID, Reason, Status (`OPEN`, `UPHELD`, `REVERSED`), Created At, Actions.
  - **Dispute Resolution Modal:** Approve reversal or dismiss dispute with explanatory notes.
  - **Automated Refund Scanner Trigger:** Manually invokes `reconcile_refunds` against Google Play API.
- **Backend Endpoints:**
  - `GET /api/admin/disputes`
  - `GET /api/admin/disputes/{disputeCode}`
  - `POST /api/admin/disputes/{disputeCode}/status`
- **Backend Services:** `SupportService`, `ReconciliationService`.
- **Database Collections:** `disputes`, `orders`, `balances`.
- **RBAC Required:** `disputes:read` (All), `disputes:write` (Super Admin, Operator, Support Agent).
- **Current Status:** **WORKING**.

---

### Module 9: Broadcast (`BroadcastPage.jsx`)
- **Purpose:** Authoring, targeting, scheduling, and dispatching announcements to bot users.
- **UI Elements:**
  - **Audience Selector:** All Users, Active Users (Submitted >= 1 order), Suspended Users, Language (`bn` or `en`).
  - **Message Editor:** Markdown-enabled message compose box with real-time character and formatting preview.
  - **Test Dispatch Button:** Sends test broadcast directly to logged-in administrator's Telegram account.
  - **Dispatch Queue:** Campaign progress bar showing delivery count, failures, and latency.
- **Backend Endpoints:**
  - `GET /api/admin/broadcast/stats`
  - `GET /api/admin/broadcast/audience?target={target}`
  - `POST /api/admin/broadcast/send-test`
  - `POST /api/admin/broadcast/campaigns`
  - `POST /api/admin/broadcast/campaigns/{id}/dispatch`
- **Backend Service:** `BroadcastService` (`app/services/broadcast_service.py`).
- **Database Collections:** `broadcasts`, `users`.
- **RBAC Required:** `broadcast:read` (All), `broadcast:write` (Super Admin).
- **Current Status:** **WORKING**.

---

### Module 10: Reports & Analytics (`ReportsPage.jsx`)
- **Purpose:** Aggregates business data and generates exportable CSV/JSON financial and operational reports.
- **UI Elements:**
  - **Report Type Cards:** Order Fulfillment Report, Disbursement Summary, User Growth & Retention, Financial Audit Trail.
  - **Export Generator:** Format selector (`CSV`, `JSON`), Date range selector, Direct Download trigger.
- **Backend Endpoints:**
  - `GET /api/admin/reports`
  - `GET /api/admin/reports/export?type={t}&format={f}&start_date={s}&end_date={e}`
- **Backend Service:** `ReportingService` (`app/services/reporting_service.py`).
- **Database Collections:** `orders`, `withdrawals`, `ledger_transactions`, `users`.
- **RBAC Required:** `reports:read` (Super Admin, Auditor).
- **Current Status:** **WORKING**.

---

### Module 11: Bot Settings (`SettingsPage.jsx`)
- **Purpose:** Configuration of system-wide behavioral parameters, cutoffs, and maintenance modes.
- **UI Elements:**
  - **Common Purchase Start Time:** Date-time picker for the global purchase cutoff timestamp.
  - **Maintenance Mode:** Global toggle halting user order submissions during system maintenance.
  - **Mandatory Channel Subscription:** Channel ID/Username requirement toggle.
  - **Audit History Tab:** Chronological diff of who changed which setting and when.
- **Backend Endpoints:**
  - `GET /api/admin/settings`
  - `PUT /api/admin/settings/{key}`
  - `GET /api/admin/settings/history`
- **Backend Service:** `SettingsService` (`app/services/settings_service.py`).
- **Database Collections:** `settings`, `audit_logs`.
- **RBAC Required:** `settings:read` (All), `settings:write` (Super Admin).
- **Current Status:** **WORKING**.

---

### Module 12: Admin Roles & RBAC (`RolesPage.jsx`)
- **Purpose:** Administration of staff accounts, role assignments, and permission boundaries.
- **UI Elements:**
  - **Admin Users Table:** Telegram ID, Display Name, Role (`Super Admin`, `Operator`, `Support Agent`, `Auditor`), Status, Created At.
  - **Add Admin Modal:** Form to grant administrative privileges to a Telegram user.
  - **Role Mutation Controls:** Edit role, Deactivate account. Enforces **Self-Demotion Prevention** and **Last Super Admin Safeguard**.
- **Backend Endpoints:**
  - `GET /api/admin/roles`
  - `GET /api/admin/roles/admins`
  - `POST /api/admin/roles/admins`
  - `PUT /api/admin/roles/admins/{telegramId}`
  - `DELETE /api/admin/roles/admins/{telegramId}`
- **Backend Service:** `AdminRoleService` (`app/services/admin_role_service.py`).
- **Database Collections:** `admin_users`, `admin_roles`.
- **RBAC Required:** `roles:read` (All), `roles:write` (Super Admin).
- **Current Status:** **WORKING**.

---

### Module 13: Audit Trail (`AuditTrailPage.jsx`)
- **Purpose:** Immutable compliance log recording every administrative action across the entire platform.
- **UI Elements:**
  - **Log Table:** Log ID, Actor Telegram ID / Name, Action Category (`FINANCIAL`, `ORDER`, `AUTH`, `SYSTEM`), Target Entity, Detailed Diff / Metadata, Timestamp.
  - **Filter Controls:** Actor search, Action type dropdown, Date range picker.
  - **CSV Export:** Direct compliance export of filtered logs.
- **Backend Endpoints:**
  - `GET /api/admin/audit-logs`
  - `GET /api/admin/audit-logs/{logId}`
  - `GET /api/admin/audit-logs/export`
- **Backend Service:** `AuditService` (`app/services/audit_service.py`).
- **Database Collections:** `audit_logs`.
- **RBAC Required:** `audit:read` (Super Admin, Auditor).
- **Current Status:** **WORKING**.
