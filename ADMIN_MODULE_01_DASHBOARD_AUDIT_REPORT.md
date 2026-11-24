# PLAYORDERBOT CLIENT — ADMIN PANEL MODULE 1 AUDIT REPORT
## MODULE 1: DASHBOARD — COMPLETE READ-ONLY FUNCTIONAL AUDIT

**Target Repository:** `C:\Users\UseR\Sheikh-Ibrahim-PlayOrderBot-Client`  
**Main Bot Repository:** `C:\Users\UseR\PlayOrderBot` (STRICTLY READ-ONLY — Untouched)  
**Production URL:** [https://sheikh-ibrahim-playorderbot-client.onrender.com](https://sheikh-ibrahim-playorderbot-client.onrender.com)  
**Admin Panel URL:** [https://sheikh-ibrahim-playorderbot-client.onrender.com/admin](https://sheikh-ibrahim-playorderbot-client.onrender.com/admin)  
**Health Check URL:** [https://sheikh-ibrahim-playorderbot-client.onrender.com/health](https://sheikh-ibrahim-playorderbot-client.onrender.com/health)  
**Target Branch:** `main` (HEAD: `8fe9b3d7ea119a3bb2e69e5f0c534de05ecda0a0`)  
**Audit Mode:** **STRICTLY READ-ONLY** (Zero code edits, zero database modifications, zero commits/pushes)  
**Audit Date:** 23 November 2026  

---

## A. Executive Summary

A comprehensive, read-only technical and functional audit was conducted on **Module 1: Dashboard** of the PlayOrderBot Client Admin Panel. The audit encompassed frontend UI/UX components (`web/src/pages/DashboardPage.jsx`), API client bindings (`web/src/api/client.js`), backend routing and serialization (`app/handlers/admin_api.py`), core analytics and aggregation services (`app/services/admin_dashboard_service.py`), and the underlying database access layer (`app/database/firestore_repo.py`).

### Overall Condition
The Dashboard is **architecturally solid and functionally sound**. It implements real-time KPI metrics calculation across users, orders, balances, and payouts, with strict Asia/Dhaka (`UTC+6`) calendar-day boundary aggregation. Aggregated metrics are protected by an in-memory 30-second TTL cache to prevent database contention under frequent admin traffic. Chart.js daily analytics series and recent activity audit trails render with dual-axis scaling and automated PII masking on financial withdrawal destinations.

### Major Findings
1. **Decoupled Server Health & Queue Status:** Server health and queue status are decoupled in the backend. Server status reflects operational API availability (`"Online"`), while queue health is dynamically evaluated based on pending order (`pending_orders`) and payout (`pending_withdrawals`) queues, returning `"Normal"`, `"Busy"`, or `"Backlogged"`.
2. **Preset vs. Custom Date Range Filters:** The backend service (`admin_dashboard_service.py`) fully implements `custom` date range boundaries with start and end date parameters (`get_period_boundaries(period="custom", start_date_str, end_date_str)`). However, the frontend UI (`DashboardPage.jsx`) currently only provides buttons for 5 preset periods (`today`, `yesterday`, `7d`, `30d`, `this_month`) and does not render date-picker inputs for custom date intervals.
3. **Multi-Series Chart Data:** The backend delivers 8 distinct daily series (`order_volume_bdt`, `orders_count`, `dau_count`, `disbursements_bdt`, `gpc_count`, `coupon_count`, `approved_count`, `rejected_count`). The frontend receives and parses all 8, but intentionally visualizes two primary series (`Confirmed Volume (BDT)` and `Orders Count`) to preserve clean chart readability.
4. **Second-Layer Security & RBAC:** The Dashboard is protected behind bearer-token session authentication, admin Telegram ID whitelisting, and mandatory second-layer administrator password verification. However, there is no granular role-level permission gating (e.g. `view_dashboard` permission); all authenticated administrators with verified passwords can view all dashboard metrics.
5. **PII Protection:** Destination phone and wallet numbers in the Recent Activity feed are masked via `mask_wallet_account` (e.g. `017***5678`), preventing raw financial credential exposure.

---

## B. Complete Feature Inventory

Below is the verified inventory of all elements specified in the audit checklist:

| # | Element / Feature | Present in UI | Present in Backend | Current Implementation Details |
|---|---|:---:|:---:|---|
| 1 | Dashboard overview and summary cards | Yes | Yes | 4 primary stat cards in top grid displaying financial volume, orders, payouts, and user metrics. |
| 2 | Total Users | Yes | Yes | Displayed in Card 4 subtext (`X Total`) and returned as `kpis.total_users`. |
| 3 | Total Orders | Subtext / API | Yes | Returned in `kpis.total_orders` (lifetime) and `kpis.orders_count` (period). |
| 4 | Pending Orders | Yes | Yes | Displayed as primary value in Card 2 (`Pending Orders Queue`), feeds Queue status. |
| 5 | Approved Orders | Yes | Yes | Displayed in Card 2 subtext (`X approved (Y%)`) and returned in `kpis.approved_orders`. |
| 6 | Rejected Orders | No (Card) / Yes (API) | Yes | Computed in `kpis.rejected_orders` & `rejection_rate_pct`; plotted in chart series `rejected_count`. |
| 7 | Total Withdrawals | No (Card) / Yes (API) | Yes | Computed in `kpis.total_withdrawals` and `kpis.paid_withdrawals`. |
| 8 | Pending Withdrawals | Yes | Yes | Displayed as primary value in Card 3 (`Pending Withdrawals (FIFO)`), feeds Queue status. |
| 9 | Completed Withdrawals | Subtext / API | Yes | Displayed in Card 1 subtext (`Disbursed: ৳X BDT`) and `kpis.total_paid_bdt`. |
| 10 | Total Revenue / Financial Summary | Yes | Yes | Displayed in Card 1 (`Confirmed Order Volume`, `Total: ৳X BDT • Disbursed: ৳Y BDT`). |
| 11 | Available / Reserved Balance indicators | Vault Subtext / API | Yes | Total vault balances displayed above cards (`User Balances in Vault: ৳X BDT`). API provides `total_available_bdt` & `total_reserved_bdt`. |
| 12 | Recent Orders | Yes (Stream) | Yes | Interleaved into `Recent Activity` stream with order code, item type, and reward. |
| 13 | Recent Users | No | No | Users are not included in the `recent-activity` stream (only orders, payouts, and audits). |
| 14 | Recent Withdrawal Requests | Yes (Stream) | Yes | Interleaved into `Recent Activity` stream with payout code, masked wallet, and amount. |
| 15 | Charts and Analytics | Yes | Yes | Chart.js dual-axis Line chart (`Daily Volume & Order Velocity`). |
| 16 | Date Range Filters | Partial (Presets) | Full | Preset buttons (`today`, `yesterday`, `7d`, `30d`, `this_month`). Custom dates supported in backend only. |
| 17 | Status Filters | Respective Pages | Yes | Global filters not present on dashboard; individual status filters exist on Orders and Withdrawals tabs. |
| 18 | Refresh functionality | Yes | Yes | Dedicated `Refresh` button with spinning icon, loading state, and button disabling. |
| 19 | Quick Action buttons | Navigation only | Yes | Cards 2, 3, 4 click through to Orders, Withdrawals, Users; Activity header clicks to Audit Trail. |
| 20 | Navigation links | Yes | Yes | Integrated via `onNavigate('orders' \| 'withdrawals' \| 'users' \| 'audit-trail')`. |
| 21 | Server Health Status | Yes | Yes | Badge in header (`Server: Online`) reflecting API operational status. |
| 22 | Queue / Worker Status | Yes | Yes | Badge in header (`Queue: Normal / Busy / Backlogged`) dynamically calculated from pending backlog. |
| 23 | Database connection indicators | Alert / Implicit | Yes | On failure, backend returns HTTP 503 `database_unavailable` triggering `AlertBanner`. No standalone DB badge. |
| 24 | Timezone indicator | Yes | Yes | Top banner badge explicitly declares `Asia/Dhaka (UTC+6)`. |

---

## C. Feature-by-Feature Audit

| Feature | Exists | Backend Connected | Functional Status | Findings |
|---|:---:|:---:|:---:|---|
| **Top Banner & Branding** | Yes | Yes | **WORKING** | Displays title, system mission description, Asia/Dhaka timezone badge, server status badge, and queue health badge. |
| **Server Status Indicator** | Yes | Yes | **WORKING** | Displays `Server: Online` derived from API operational response. Handled gracefully on server outage. |
| **Queue Health Status** | Yes | Yes | **WORKING** | Displays `Queue: Normal / Busy / Backlogged` evaluated against threshold rules (`<=10` orders & `<=5` payouts = Normal). |
| **Data Refresh Control** | Yes | Yes | **WORKING** | Refreshes overview, charts, and activity asynchronously. Sets `refreshing=true`, spins icon, and prevents duplicate requests. |
| **Period Selector Tabs** | Yes | Yes | **WORKING** | 5 period tabs (`today`, `yesterday`, `7d`, `30d`, `this_month`). Correctly updates query param and refetches data. |
| **User Balances in Vault** | Yes | Yes | **WORKING** | Formatted to 2 decimal places with `৳` prefix and comma separators, representing aggregate available + reserved paisa. |
| **Card 1: Confirmed Volume** | Yes | Yes | **WORKING** | Formats confirmed period volume as hero metric; subtext displays lifetime total volume and total disbursed volume. |
| **Card 2: Pending Orders** | Yes | Yes | **WORKING** | Hero metric shows pending orders; subtext shows approved count and approval rate percentage. Clicking navigates to Orders. |
| **Card 3: Pending Withdrawals** | Yes | Yes | **WORKING** | Hero metric shows pending payout count; subtext shows total pending BDT amount. Clicking navigates to Withdrawals. |
| **Card 4: Active Users** | Yes | Yes | **WORKING** | Hero metric shows DAU (distinct users with >= 1 order in 24h / Dhaka day); subtext shows WAU (7d) and lifetime total users. Clicking navigates to Users. |
| **Velocity Line Chart** | Yes | Yes | **WORKING** | Dual Y-axis Chart.js Line chart. Left axis plots Confirmed Volume (BDT) with currency formatting; right axis plots Orders Count. |
| **Chart Error Boundary** | Yes | Yes | **WORKING** | React `ErrorBoundary` and `chartError` state handle empty or malformed data gracefully without breaking page render. |
| **Recent Activity Timeline** | Yes | Yes | **WORKING** | Unified reverse-chronological stream of recent orders, withdrawals, and admin audit actions. |
| **Payment PII Masking** | Yes | Yes | **WORKING** | Phone numbers and wallet account numbers in activity details are strictly masked (`017***5678`). |
| **Activity Status Badging** | Yes | Yes | **WORKING** | Color-coded badges: Green for `APPROVED`/`PAID`, Red for `REJECTED`, Blue for `INFO`, Amber for `PENDING`/`REQUESTED`. |
| **Activity Empty State** | Yes | Yes | **WORKING** | Displays centered `No recent activity recorded.` notice when empty. |
| **Audit Trail Link** | Yes | Yes | **WORKING** | Header text button triggers `onNavigate('audit-trail')`. |
| **Custom Date Picker Inputs** | No | Backend Only | **PARTIALLY WORKING** | Backend supports `start_date` and `end_date`, but UI only exposes preset period buttons. |
| **Independent DB Badge** | No | Implicit | **PARTIALLY WORKING** | DB status is not explicitly badged; failure triggers HTTP 503 error banner. |
| **Recent Users Feed** | No | No | **MISSING** | `Recent Activity` stream includes orders, payouts, and audits, but does not list user registrations. |

---

## D. API & Backend Mapping

### 1. Data Flow & Component Mapping
```
[ Browser / Admin SPA ]
         │
         ▼
[ DashboardPage.jsx ] ─── uses ───► [ dashboardApi in client.js ]
                                              │
              ┌───────────────────────────────┴───────────────────────────────┐
              ▼                               ▼                               ▼
GET /api/admin/overview        GET /api/admin/charts          GET /api/admin/recent-activity
              │                               │                               │
              └───────────────────────────────┼───────────────────────────────┘
                                              ▼
                                   [ admin_api.py ]
                             (Session Auth + Password Gate)
                                              │
                                              ▼
                             [ admin_dashboard_service.py ]
                             (AdminDashboardService Class)
                                  │               │
                 (30s In-Memory Cache)      (Asia/Dhaka Boundaries)
                                  │               │
                                  ▼               ▼
                             [ firestore_repo.py / Firestore ]
                             (orders, withdrawals, balances, users, audit_logs)
```

### 2. Endpoints Specification

| Endpoint | Method | Auth Required | Password Required | Cache TTL | Query Parameters | Response Structure |
|---|:---:|:---:|:---:|:---:|---|---|
| `/api/admin/overview` | `GET` | Yes (Bearer/Cookie) | Yes (Layer 2) | 30s | `period`, `start_date`, `end_date`, `bypass_cache` | `{"success": true, "overview": {...}, "kpis": {...}, "queue_health": {...}}` |
| `/api/admin/charts` | `GET` | Yes (Bearer/Cookie) | Yes (Layer 2) | None (Live) | `period`, `days`, `start_date`, `end_date` | `{"success": true, "labels": [...], "datasets": {order_volume_bdt, orders_count, ...}}` |
| `/api/admin/recent-activity` | `GET` | Yes (Bearer/Cookie) | Yes (Layer 2) | None (Live) | `limit` (max 50, default 15) | `{"success": true, "activities": [...], "activity": [...]}` |

---

## E. Bugs & Issues

### Issue 1: Missing Custom Date Range Inputs in Frontend UI
- **Severity:** `LOW`
- **Description:** The backend `admin_dashboard_service.py` (`get_period_boundaries`) supports custom calendar ranges via `period=custom`, `start_date`, and `end_date` with a 90-day window cap. However, `web/src/pages/DashboardPage.jsx` (lines 48-54) only exposes 5 hardcoded preset buttons (`today`, `yesterday`, `7d`, `30d`, `this_month`). Administrators cannot select custom calendar date ranges directly on the Dashboard.
- **Relevant File & Lines:** [DashboardPage.jsx](file:///C:/Users/UseR/Sheikh-Ibrahim-PlayOrderBot-Client/web/src/pages/DashboardPage.jsx#L48-L54)
- **Root Cause:** Frontend UI omission; date picker input components were not rendered alongside preset tabs.
- **Evidence:** `PERIODS` array defines only the 5 presets; no `<input type="date">` elements exist in `DashboardPage.jsx`.

### Issue 2: Lack of Granular Role-Based Access Control (RBAC) on Dashboard Endpoints
- **Severity:** `MEDIUM`
- **Description:** In `app/handlers/admin_api.py` (lines 3206-3327), access to `/api/admin/overview`, `/api/admin/charts`, and `/api/admin/recent-activity` checks for an active admin session and second-layer password verification. However, it does not check the specific admin role (e.g. `super_admin`, `admin`, `auditor`, `support`). Any authenticated admin can view aggregate financial figures, vault balances, and withdrawal metrics.
- **Relevant File & Lines:** [admin_api.py](file:///C:/Users/UseR/Sheikh-Ibrahim-PlayOrderBot-Client/app/handlers/admin_api.py#L3206-L3230)
- **Root Cause:** Authorization check enforces generic admin authentication without evaluating role permissions.
- **Evidence:** `admin_api.py` lines 3206-3216 enforce `session.password_verified`, but subsequent lines execute `get_overview` without role inspection.

### Issue 3: Inconsistent User Registration Timestamp Field in Test Fixtures
- **Severity:** `LOW`
- **Description:** `admin_dashboard_service.py` (line 271) expects `u.get("created_at")` to compute `new_users_in_period`. While standard production user records created by `firestore_repo.py` (lines 527, 579) write `created_at`, some legacy test fixtures in `tests/test_admin_dashboard_service.py` (lines 107-109) define `registered_at`. If an older record contains `registered_at` but lacks `created_at`, it is omitted from the `new_users_today` metric.
- **Relevant File & Lines:** [admin_dashboard_service.py](file:///C:/Users/UseR/Sheikh-Ibrahim-PlayOrderBot-Client/app/services/admin_dashboard_service.py#L271)
- **Root Cause:** Timestamp attribute name discrepancy (`created_at` vs. `registered_at`).
- **Evidence:** `u_created = parse_iso_or_sql_dt(u.get("created_at"))` does not fallback to `u.get("registered_at")`.

---

## F. UI/UX Findings

1. **Responsiveness:**
   - The top banner gracefully transitions from flex-row on desktops (`md:flex-row md:items-center`) to stacked column on mobile devices (`flex flex-col`).
   - The metric card container utilizes Tailwind CSS grid (`grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4`), adapting from 1 column on smartphones, 2 columns on tablets, to 4 columns on large displays.
   - The main section spans 2 columns for the chart and 1 column for recent activity on large screens (`lg:col-span-2` / `lg:col-span-1`), collapsing to single-column vertical layout on mobile devices.
2. **Chart Usability & Error Resilience:**
   - Chart.js Line chart is configured with `maintainAspectRatio: false` inside a fixed `h-72` responsive container.
   - The chart includes custom tooltips (`#0f172a` slate background, rounded corners) and dual Y-axes with currency formatting (`৳` callback).
   - If analytics data is unavailable or encounters an error, the `ErrorBoundary` renders an inline warning banner without crashing the entire page.
3. **Activity Timeline Usability:**
   - The Recent Activity list is constrained to `max-h-[380px]` with vertical scrolling (`overflow-y-auto`).
   - Word breaks (`break-words`) and flex layouts ensure long order codes or titles do not overflow horizontal boundaries.

---

## G. Security & RBAC Findings

1. **Authentication Gate:**
   - Unauthenticated requests to `/api/admin/overview`, `/api/admin/charts`, or `/api/admin/recent-activity` fail closed with `HTTP 401 Unauthorized` (`{"ok": false, "authenticated": false, "error": "unauthorized"}`).
2. **Second-Layer Password Requirement:**
   - Requests with an active session where `password_verified == False` fail closed with `HTTP 403 Forbidden` (`{"ok": false, "success": false, "error": "password_verification_required"}`).
3. **Session Cookies & Bearer Tokens:**
   - Secure extraction via `extract_bearer_token` supporting `Authorization: Bearer <token>` and `Cookie: admin_session=<token>`.
4. **PII Masking:**
   - Recipient payment numbers in recent activity are sanitized using regex (`mask_wallet_account`), masking middle digits with asterisks (`017***5678`).
5. **No Dangerous Actions in Module 1:**
   - The Dashboard module is strictly read-only and provides no mutation endpoints (no state changes, deletions, or credit adjustments can be executed from this module).

---

## H. Test Results

The non-destructive test suite was executed against Module 1 Dashboard services and APIs:

### Test Execution Log
```powershell
C:\Users\UseR\PlayOrderBot\.venv\Scripts\python.exe -m unittest tests.test_admin_dashboard_service tests.test_admin_panel_deep_audit tests.test_phase6_core_modules
```

**Output Summary:**
- **Ran 36 tests in 16.955s**
- **Failures:** 0
- **Errors:** 0
- **Exit Code:** `0` (Success)

### Frontend Production Bundle Verification
```powershell
cd web; npm run build
```

**Output Summary:**
- **Vite v6.4.6:** 1,629 modules transformed
- **Output Artifacts:**
  - `dist/index.html` (1.38 kB)
  - `dist/assets/index-D-66NGhD.css` (41.93 kB)
  - `dist/assets/icons-mBfIjZAV.js` (33.70 kB)
  - `dist/assets/vendor-RBrw48Y_.js` (134.66 kB)
  - `dist/assets/charts-CHM3tbQm.js` (166.44 kB)
  - `dist/assets/index-u4fjIioS.js` (328.90 kB)
- **Build Duration:** 10.48s
- **Exit Code:** `0` (Success)

---

## I. Final Task Checklist

| Task | Objective | Verification Method | Status | Evidence |
|---|---|---|:---:|---|
| **Task 1: Setup Audit Plan & Checklist** | Establish ordered audit plan | Task tracking initialized | **COMPLETED** | Checklist displayed and tracked throughout turns. |
| **Task 2: Codebase Discovery & Feature Inventory** | Inspect `DashboardPage.jsx` and components | Source code review | **COMPLETED** | All 24 checklist elements mapped to code lines. |
| **Task 3: Backend API & Financial Metric Flow** | Verify KPI calculations, caching, and currency | Inspect `admin_dashboard_service.py` | **COMPLETED** | Verified BDT extraction, Dhaka timezone, 30s cache. |
| **Task 4: Server Health & Queue Status Audit** | Inspect decoupling of health and queue status | Code logic trace | **COMPLETED** | Verified dynamic threshold evaluation (`Normal`/`Busy`/`Backlogged`). |
| **Task 5: Security & RBAC Permission Audit** | Check auth, 2nd-layer password, RBAC, and PII | Security boundary inspection | **COMPLETED** | Verified 401/403 fail-closed gates and PII masking. |
| **Task 6: UI/UX & Responsive Layout Audit** | Audit responsiveness, error states, and layouts | CSS & component analysis | **COMPLETED** | Verified mobile grid, `ErrorBoundary`, and empty states. |
| **Task 7: Safe Non-Destructive Test Battery** | Execute Dashboard test suite & Vite bundle | CLI execution | **COMPLETED** | 36/36 tests passed (0 failures); Vite built in 10.48s. |
| **Task 8: Author Final Dashboard Audit Report** | Compile formal audit report | Markdown authoring | **COMPLETED** | Generated report in workspace root and Brain Artifacts. |

---

## J. Recommendations (Improvements vs. Confirmed Bugs)

### Recommended Improvements (Non-Bug Enhancements)
1. **Add Custom Date Range Picker to Frontend:**
   - Connect the existing backend `start_date` and `end_date` parameters to an interactive date picker in `DashboardPage.jsx`, allowing admins to audit custom date spans beyond the 5 presets.
2. **Expose Queue Latency Metrics on Dashboard:**
   - The backend `queue_health` object returns `oldest_order_age_minutes` and `oldest_payout_age_minutes`. Rendering these age metrics in the UI would give operators immediate visibility into SLA compliance.
3. **Include User Signups in Recent Activity Feed:**
   - Augment `get_recent_activity` to optionally include recent user registrations alongside orders, withdrawals, and admin actions.
4. **Add Granular RBAC Permissions:**
   - Introduce a `view_dashboard` or `view_financial_kpis` permission check in `admin_api.py` so restricted support roles cannot view vault balances or aggregate revenue.

### Confirmed Bugs to Address Later
1. **Fallback for User Registration Timestamp:**
   - In `admin_dashboard_service.py` line 271, update `u.get("created_at")` to `u.get("created_at") or u.get("registered_at")` to ensure legacy records are accounted for in `new_users_in_period`.

---

## K. Overall Module Status

### Status: **READY WITH MINOR ISSUES**

**Justification:**  
Module 1 (Dashboard) is fully functional, secure, responsive, and backed by robust services and tests. All core KPIs, Chart.js multi-axis velocity trends, live syncing controls, timezone boundaries, and masked audit activities operate without failures. The only identified gaps are minor (the omission of custom date picker UI inputs, which default gracefully to presets, and the lack of fine-grained RBAC differentiation beyond standard admin password verification).
