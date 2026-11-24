# AUTHENTICATION, RBAC & SECURITY AUDIT
## PlayOrderBot Client — Security Architecture & Access Control Specification

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Security Services:** `AdminRoleService` (`app/services/admin_role_service.py`), `AdminPasswordService` (`app/services/admin_password_service.py`)  
**API RBAC Guard:** `has_admin_permission`, `is_super_admin` (`app/handlers/admin_api.py`)  
**Frontend Gate:** `PasswordGate.jsx` (`web/src/components/auth/PasswordGate.jsx`)

---

## 1. Dual-Layer Authentication Architecture

```
Layer 1: Telegram WebApp Identity Verification
         HMAC-SHA256 signature check against TELEGRAM_BOT_TOKEN
                                |
                                v
Layer 2: Master Password Protection Gate
         Argon2id password verification (prevents unauthorized access if Telegram device is unlocked)
                                |
                                v
Session Establishment:
  - Cryptographically secure 64-char hex session token
  - Deterministic 32-char CSRF token: sha256("admin_csrf:" + session_digest)[:32]
  - Absolute timeout: 24 Hours | Idle timeout: 1 Hour
```

### 1.1 Telegram Authentication (Layer 1)
- **Mechanism:** In Telegram WebApp mode, the client passes `initData` containing `hash`, `user`, and `auth_date`.
- **Validation:** Backend calculates `secret_key = HMAC_SHA256("WebAppData", bot_token)` and verifies the HMAC hash of sorted key-value pairs.
- **Admin Verification:** The extracted `user.id` must be present in `TELEGRAM_ADMIN_IDS` or registered in `admin_users`.

### 1.2 Master Password Gate (Layer 2)
- **Algorithm:** Argon2id via `argon2-cffi` (`Type.ID`, 64 MiB memory, 3 iterations).
- **Behavior:** Unlocks privileged administrative mutations. Sessions without password verification are restricted to initial status checks.
- **Recovery Protocol:** If the password is lost, a Super Admin can generate a 6-digit emergency recovery code delivered to the owner's Telegram ID with a strict 15-minute expiration window.

---

## 2. Role-Based Access Control (RBAC) Hierarchy

| Role ID | Role Name | Hierarchy Level | Primary Scope |
|---|---|---|---|
| `super_admin` | **Super Admin** | 100 | Full unrestricted system access (`*:*`). Manage settings, roles, pricing, ledger, and payouts. |
| `operator` | **Operator** | 75 | Order reviews, manual approvals/rejections, and processing withdrawal disbursements. |
| `support_agent`| **Support Agent** | 50 | Read-only orders/users/withdrawals; customer dispute resolution and internal notes. |
| `auditor` | **Auditor / Compliance** | 10 | Read-only compliance access to Audit Trail, Ledger, Reports, and System Settings. |
| `viewer` | **Viewer** | 5 | Read-only visibility across dashboards and non-sensitive operational tables. |

---

## 3. Authoritative Permission Matrix

| Module / Action | Super Admin | Operator | Support Agent | Auditor | Viewer |
|---|:---:|:---:|:---:|:---:|:---:|
| **Dashboard** (Overview & Charts) | `ALLOW` | `ALLOW` | `ALLOW` | `ALLOW` | `ALLOW` |
| **Orders: Read** | `ALLOW` | `ALLOW` | `ALLOW` | `ALLOW` | `ALLOW` |
| **Orders: Approve / Reject / Refund** | `ALLOW` | `ALLOW` | `DENY` | `DENY` | `DENY` |
| **Users: Read & Full Profile** | `ALLOW` | `ALLOW` | `ALLOW` | `ALLOW` | `ALLOW` |
| **Users: Suspend / Trust / Adjust** | `ALLOW` | `DENY` | `DENY` | `DENY` | `DENY` |
| **User Notes: Read & Write** | `ALLOW` | `ALLOW` | `ALLOW` | `DENY` | `DENY` |
| **Withdrawals: Queue Read** | `ALLOW` | `ALLOW` | `ALLOW` | `ALLOW` | `ALLOW` |
| **Withdrawals: Reveal Account** | `ALLOW` | `ALLOW` | `DENY` | `DENY` | `DENY` |
| **Withdrawals: Mark Paid / Reject** | `ALLOW` | `ALLOW` | `DENY` | `DENY` | `DENY` |
| **Financial Ledger: View** | `ALLOW` | `ALLOW` | `DENY` | `ALLOW` | `DENY` |
| **Refunds & Disputes: Resolve** | `ALLOW` | `ALLOW` | `ALLOW` | `DENY` | `DENY` |
| **Broadcast: Compose & Dispatch** | `ALLOW` | `DENY` | `DENY` | `DENY` | `DENY` |
| **Currency & Pricing: Modify** | `ALLOW` | `DENY` | `DENY` | `DENY` | `DENY` |
| **Payment Methods: Configure** | `ALLOW` | `DENY` | `DENY` | `DENY` | `DENY` |
| **Bot Settings: Modify** | `ALLOW` | `DENY` | `DENY` | `DENY` | `DENY` |
| **Admin Roles: Add / Edit / Delete** | `ALLOW` | `DENY` | `DENY` | `DENY` | `DENY` |
| **Audit Trail: View & Export** | `ALLOW` | `ALLOW` | `DENY` | `ALLOW` | `DENY` |

---

## 4. Institutional Safeguards

Implemented in `AdminRoleService` (`app/services/admin_role_service.py`):
1. **Self-Demotion Prevention:** A Super Admin cannot downgrade their own account to a lower tier.
2. **Self-Deletion Prevention:** An administrator cannot delete their own account.
3. **Last Super Admin Protection:** The system strictly rejects demoting or deleting the final remaining active Super Admin account (`count_active_super_admins() <= 1`).

---

## 5. Security Audit Findings & Classifications

### [LOW] Finding SEC-01: Development Environment Mock Fallbacks
- **Location:** `app/handlers/admin_api.py`, lines 120–150.
- **Detail:** In local development, if `ALLOW_TEST_AUTH` or `ALLOW_DEV_LOGIN` is set to `"true"`, non-production credentials can be utilized.
- **Production Status:** Disabled by default in production (`ALLOW_DEV_LOGIN=false`). Fails closed in Docker containers.

### [INFORMATIONAL] Finding SEC-02: Client-Side Masking of Payment Destinations
- **Location:** `app/services/admin_dashboard_service.py`, lines 135–145.
- **Detail:** Recent activity feeds mask account numbers (e.g. `017***5678`). Unmasking is strictly gated by the `/reveal-account` API which logs an `ACCOUNT_REVEALED` event in the audit trail.
