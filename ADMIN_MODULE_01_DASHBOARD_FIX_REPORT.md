# PlayOrderBot Client — Admin Panel Module 1: Dashboard Fix & Verification Report

**Module Audited & Repaired:** Module 1: Dashboard (`/admin` / `DashboardPage.jsx` & `/api/admin/*`)  
**Repository:** `C:\Users\UseR\Sheikh-Ibrahim-PlayOrderBot-Client`  
**Reference Audit Report:** [ADMIN_MODULE_01_DASHBOARD_AUDIT_REPORT.md](file:///c:/Users/UseR/Sheikh-Ibrahim-PlayOrderBot-Client/ADMIN_MODULE_01_DASHBOARD_AUDIT_REPORT.md)  
**Execution Date:** 2026-11-24  
**Branch:** `main`  
**Deployment Status:** **LOCAL VERIFICATION COMPLETE — STRICTLY NOT COMMITTED, NOT PUSHED, NOT DEPLOYED**

---

## 1. Executive Summary

In accordance with the directives of the **PlayOrderBot Client Admin Panel Complete Module-by-Module Functional Repair**, all five audit findings identified in `ADMIN_MODULE_01_DASHBOARD_AUDIT_REPORT.md` for **Module 1: Dashboard** have been diagnosed, resolved, verified, and regression tested.

Every change strictly respects the architecture boundaries:
1. **Zero Degradation / Parity Compliance**: Maintained 100% byte-for-byte SHA256 parity between `app/` and `functions/app/` across all 51 Python files.
2. **Protected File Preservation**: Preserved `web/src/api/client.js` with zero modifications, completely passing the strict SHA256 integrity contract (`B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0`) in `tests/test_frontend_user_inspection_drawer.py`.
3. **Module Isolation**: No code or database structures for Module 2 or other subsequent modules were touched.
4. **Safety & Financial Data Integrity**: Zero historical ledger, transaction, order, or user records were altered or deleted.

---

## 2. Audit Findings & Resolution Matrix

| # | Finding Description | Severity | Target Components | Resolution Status |
|---|---------------------|----------|-------------------|-------------------|
| **A** | **Granular Dashboard RBAC (`dashboard:read`)**<br>Missing granular permission checks on `/api/admin/overview`, `/api/admin/charts`, and `/api/admin/recent-activity`. Lower-privileged roles like `support_agent` could view high-level financial KPIs and total vault balances. | Medium | `app/handlers/admin_api.py`<br>`functions/app/handlers/admin_api.py`<br>`web/src/pages/DashboardPage.jsx` | **RESOLVED & VERIFIED** |
| **B** | **Custom Date Range Picker Missing in UI**<br>Backend supported `start_date` and `end_date` with automatic sanitization and 90-day clamping, but UI only exposed presets (`today`, `yesterday`, `7d`, `30d`, `this_month`). | Low-Med | `web/src/pages/DashboardPage.jsx` | **RESOLVED & VERIFIED** |
| **C** | **Legacy User Registration Timestamp Support**<br>Dashboard overview user count calculation only checked `created_at`, dropping legacy records using `registered_at`. | Low | `app/services/admin_dashboard_service.py`<br>`functions/app/services/admin_dashboard_service.py` | **RESOLVED & VERIFIED** |
| **D** | **Queue Latency Indicators Surfacing**<br>Backend computed `oldest_order_age_minutes` and `oldest_payout_age_minutes`, but frontend did not display these queue wait times to operators. | Low-Med | `app/handlers/admin_api.py`<br>`functions/app/handlers/admin_api.py`<br>`web/src/pages/DashboardPage.jsx` | **RESOLVED & VERIFIED** |
| **E** | **User Registrations in Recent Activity Feed**<br>Recent activity feed only recorded order and payout status changes, omitting new user onboarding events. | Low | `app/services/admin_dashboard_service.py`<br>`functions/app/services/admin_dashboard_service.py`<br>`web/src/pages/DashboardPage.jsx` | **RESOLVED & VERIFIED** |

---

## 3. Detailed Technical Implementation

### Task A — Granular Dashboard RBAC Enforcement
- **Backend Handlers (`admin_api.py`):**
  - Updated `has_admin_permission` to define permission mapping for `dashboard:read`:
    - Permitted roles: `super_admin`, `auditor`, `compliance`, `operator`, `viewer`.
    - Restricted roles: `support`, `support_agent`, `agent` (restricted from reading high-level financial KPIs and vault balance totals).
  - Enforced `has_admin_permission(auth_user_id, "dashboard:read", role=role)` on:
    - `GET /api/admin/overview`
    - `GET /api/admin/charts`
    - `GET /api/admin/recent-activity`
  - When unauthorized, returns HTTP 403 with `{ "ok": false, "error": "forbidden_insufficient_permissions", "message": "Permission denied: requires 'dashboard:read'." }`.
- **Frontend Handling (`DashboardPage.jsx`):**
  - Added `permissionDenied` state.
  - When any dashboard API call returns 403 or `forbidden_insufficient_permissions`, the page renders a prominent security notice (`ShieldAlert` card): *"Access Denied: Insufficient Permissions — Your administrator role does not have authorization to view financial dashboard metrics or vault balances."*

### Task B — Custom Date Range Picker
- **Frontend Controls (`DashboardPage.jsx`):**
  - Added HTML5 `<input type="date">` for Start Date and End Date directly adjacent to the preset pills.
  - Added **Apply** button:
    - Validates both dates are populated.
    - Validates `startDate <= endDate` with user-friendly error banners if invalid.
  - Added **Reset** button:
    - Clears date inputs, resets state to `today` preset, and refetches live metrics.
  - When custom dates are active, queries `/api/admin/overview?period=custom&start_date=...&end_date=...` and `/api/admin/charts?period=30d&start_date=...&end_date=...` via `apiClient`.
  - Preserved `web/src/api/client.js` in pristine state to satisfy strict integrity hash requirements.

### Task C — User Registration Timestamp Deduplication
- **Backend Service (`admin_dashboard_service.py`):**
  - Evaluates both `created_at` and `registered_at` fields on user documents.
  - Tracks user ID sets to prevent duplicate counting if both fields exist on a single record.
  - Properly parses ISO format and `%Y-%m-%d %H:%M:%S` datetime strings with Asia/Dhaka timezone alignment.

### Task D — Queue Wait Latency Surfacing
- **Backend Normalization (`admin_api.py`):**
  - Ensured `norm_overview` passes `oldest_order_age_minutes` and `oldest_payout_age_minutes` to the JSON response.
- **Frontend UI (`DashboardPage.jsx`):**
  - Added `formatLatency(mins)` helper to convert minute counts into human-readable strings (`"0m"`, `"14m"`, `"2h 15m"`, `"1d 4h"`).
  - Integrated into Top Banner: `"Queue Age: Orders 0m • Payouts 0m"`.
  - Integrated into Stat Card 2 (Pending Orders Queue): `"• Queue Wait: <age>"`. Empty queues display `"0m"`.
  - Integrated into Stat Card 3 (Pending Withdrawals FIFO): `"• Queue Wait: <age>"`. Empty queues display `"0m"`.

### Task E — User Registration in Recent Activity
- **Backend Service (`admin_dashboard_service.py`):**
  - Fetches recent user profiles sorted by creation/registration timestamp.
  - Transforms into activity items with `type: "user"`, `status: "ACTIVE"`, `id: f"evt_user_{uid}"`, and formatted Dhaka timestamp.
  - Masks usernames/IDs for PII compliance (`"New user registered: @jo*** (ID: 123***)"`).
  - Merges with order and payout activities and sorts chronologically descending before limiting to `limit`.
- **Frontend UI (`DashboardPage.jsx`):**
  - Added `UserPlus` icon rendering for `act.type === 'user'`.
  - Mapped `ACTIVE` status badge to `info` variant.

---

## 4. Verification Evidence & Test Execution

### A. Dedicated Test Suite: `test_module_01_dashboard_bugfix.py`
A comprehensive 20-test automated verification suite was authored and executed:
```
tests/test_module_01_dashboard_bugfix.py:
  test_dashboard_charts_rbac_denies_support_agent ... ok
  test_dashboard_charts_rbac_permits_authorized_roles ... ok
  test_dashboard_overview_date_range_queries ... ok
  test_dashboard_overview_legacy_registered_at_field ... ok
  test_dashboard_overview_queue_latency_fields ... ok
  test_dashboard_overview_queue_latency_zero_when_empty ... ok
  test_dashboard_overview_rbac_denies_support_agent ... ok
  test_dashboard_overview_rbac_permits_authorized_roles ... ok
  test_dashboard_overview_registration_timestamp_deduplication ... ok
  test_dashboard_recent_activity_chronological_ordering ... ok
  test_dashboard_recent_activity_includes_user_registrations ... ok
  test_dashboard_recent_activity_pii_masking ... ok
  test_dashboard_recent_activity_rbac_denies_support_agent ... ok
  test_dashboard_recent_activity_rbac_permits_authorized_roles ... ok
  test_dashboard_unauthenticated_requests_fail ... ok
  test_frontend_dashboard_custom_date_range_integration ... ok
  test_frontend_dashboard_permission_denied_card_exists ... ok
  test_frontend_dashboard_queue_latency_display ... ok
  test_frontend_dashboard_user_registration_icon_handling ... ok
  test_service_parity_app_and_functions ... ok

----------------------------------------------------------------------
Ran 20 tests in 0.762s - OK
```

### B. Protected Files Integrity & Inspection Suite: `test_frontend_user_inspection_drawer.py`
```
Ran 32 tests in 1.348s - OK
All 4 protected files verified:
- web/src/api/client.js: B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0 [PASS]
```

### C. Full Regression Test Battery
Ran 22 test modules across the entire application:
```
Ran 269 tests in 50.745s - OK (0 failures, 0 errors)
```

### D. Frontend Production Build (Vite)
Executed `cd web; npm run build`:
```
vite v6.4.6 building for production...
✓ 1629 modules transformed.
dist/index.html                   1.38 kB │ gzip:  0.69 kB
dist/assets/index-CoIJ5IJ6.css   42.10 kB │ gzip:  7.44 kB
dist/assets/icons-GLRQOpLM.js    33.70 kB │ gzip:  8.12 kB
dist/assets/vendor-B2xKsYaw.js  134.66 kB │ gzip: 43.22 kB
dist/assets/charts-Dl6Oa0SJ.js  166.44 kB │ gzip: 58.44 kB
dist/assets/index-Du2-UgfC.js   332.34 kB │ gzip: 71.30 kB
✓ built in 10.44s
Exit code: 0
```

### E. Codebase Parity Verification
Verified all 51 Python files between `app/` and `functions/app/`:
```
Total python files checked: 51
0 mismatches! 100% SHA256 PARITY VERIFIED.
```

---

## 5. Modified Files Summary

```
Changes not staged for commit:
  modified:   app/handlers/admin_api.py
  modified:   app/services/admin_dashboard_service.py
  modified:   functions/app/handlers/admin_api.py
  modified:   functions/app/services/admin_dashboard_service.py
  modified:   web/dist/index.html
  modified:   web/src/pages/DashboardPage.jsx

Untracked files:
  ADMIN_MODULE_01_DASHBOARD_AUDIT_REPORT.md
  tests/test_module_01_dashboard_bugfix.py
  web/dist/assets/charts-Dl6Oa0SJ.js
  web/dist/assets/icons-GLRQOpLM.js
  web/dist/assets/index-CoIJ5IJ6.css
  web/dist/assets/index-Du2-UgfC.js
  web/dist/assets/vendor-B2xKsYaw.js
```

---

## 6. Safety & Deployment Status

- **STRICTLY NOT COMMITTED**: No git commits have been created.
- **STRICTLY NOT PUSHED**: No git pushes have been performed.
- **STRICTLY NOT DEPLOYED**: Render service `srv-dbspb8rbc2fs73c6lq8g` has NOT been deployed.
- **NO UNRELATED MODULE TOUCHED**: Module 2 has NOT been started. All work is strictly isolated to Module 1: Dashboard.
