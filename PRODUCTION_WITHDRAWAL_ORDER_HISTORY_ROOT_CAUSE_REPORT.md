# PRODUCTION ROOT CAUSE INVESTIGATION & RESOLUTION REPORT
## PLAYORDERBOT CLIENT BOT — WITHDRAWAL & ORDER HISTORY DEFECTS

**Date:** November 24, 2026  
**Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Target Environment:** Production (`https://sheikh-ibrahim-playorderbot-client.onrender.com`)  
**Render Service ID:** `srv-dbspb8rbc2fs73c6lq8g`  
**Git Commit SHA:** `4f2529c`  
**Parity Status:** 100% Byte-for-Byte SHA256 Match (52/52 files verified)  
**Test Battery:** 166 Tests Passed (0 Failures, 0 Errors)

---

## 1. Executive Summary

During production validation of the PlayOrderBot Client Bot, two severe user-facing defects were identified and reported with production screenshot evidence:

1. **Bug A (Withdrawal Failure):** Users clicking `Withdraw Balance` repeatedly received an unhandled technical error message:
   ```
   ❌ TRANSACTION_CONCURRENCY_ERROR
   ```
2. **Bug B (Submitted Orders Missing):** When users (specifically verified on user `8560553334`) clicked `My All Orders`, the bot falsely replied:
   ```
   ℹ️ You haven't submitted any orders yet.
   ```
   even though the user had submitted 4 orders that were actively present in the Firestore database.

Both issues have been thoroughly diagnosed via live Cloud Firestore forensics and codebase inspection, fixed in application logic, synchronized with byte-for-byte parity between `app/` and `functions/app/`, validated through our test suites, pushed to GitHub repository `main`, and deployed to Render.

---

## 2. Deep Root Cause Forensics

### 2.1 Bug A: Withdrawal Concurrency & Contention (`TRANSACTION_CONCURRENCY_ERROR`)

#### Forensics & Mechanisms
1. **Firestore Optimistic Concurrency Contention:**
   - In Firestore transactions, write operations require that read documents have not changed between read time and commit time. When multiple read/write operations touch user or ledger records near-simultaneously (or when network jitter causes retry conflicts), Firestore raises `aborted` or `conflict`.
   - In `app/database/firestore_repo.py`, `atomic_reserve_payout` executed a single attempt without backoff retry. Any transient contention or contention error immediately fell through to:
     ```python
     return False, "TRANSACTION_CONCURRENCY_ERROR"
     ```
2. **Client-Side Rapid Double Clicks:**
   - In Telegram UI, inline keyboard buttons remain clickable while a webhook request is in flight. A user pressing `Confirm Withdrawal` twice in rapid succession triggered two concurrent webhook executions. The first acquired the lock or updated the balance, while the second encountered document version mismatch or an in-flight conflict, generating `TRANSACTION_CONCURRENCY_ERROR`.
3. **Check Prioritization:**
   - In `atomic_reserve_payout`, the check for existing active payouts was evaluated after the balance check, occasionally masking payout state conflicts during fast state transitions.
4. **Raw Technical Error Leaked to UI:**
   - In `app/handlers/user_handlers.py`, the callback handler `ref_withdraw_callback` rendered the raw error code from `payout_service` directly to the end user:
     ```python
     await query.edit_message_text(f"❌ {err}")
     ```
   - This exposed internal database transaction terminology (`TRANSACTION_CONCURRENCY_ERROR`) instead of gracefully informing the user to wait a moment.

---

### 2.2 Bug B: Missing Submitted Orders (`You haven't submitted any orders yet`)

#### Cloud Firestore Forensic Audit (User `8560553334`)
A forensic query of the live Firestore database for Telegram user ID `8560553334` revealed 4 submitted orders:
- `ORD-11BCB266` (Status: `REJECTED`, reason: `GOOGLE_API_FAILED`)
- `ORD-889ECF83` (Status: `REJECTED`, reason: `GOOGLE_API_FAILED`)
- `ORD-BE161BD8` (Status: `REJECTED`, reason: `GOOGLE_API_FAILED`)
- `ORD-E4650049` (Status: `REJECTED`, reason: `GOOGLE_API_FAILED`)

#### Why Did the Bot Say "You haven't submitted any orders yet"?
In `app/handlers/user_handlers.py`, the handler `ref_orders_pdf_callback` executed:
```python
orders = await repo.get_user_orders(user.id)
if not orders:
    await query.edit_message_text(get_message("ref_orders_none_submitted", lang))
    return

displayed_orders = PdfService.filter_submitted_orders(orders)
if not displayed_orders:
    await query.edit_message_text(get_message("ref_orders_none_submitted", lang))
    return
```

1. `PdfService.filter_submitted_orders(orders)` intentionally excludes orders with status `REJECTED` from the normal order statement to keep the statement clean.
2. Because 100% of the user's submitted orders were `REJECTED`, `displayed_orders` evaluated to `[]` (empty list).
3. The secondary check `if not displayed_orders:` triggered the exact same fallback message as having never submitted an order: `get_message("ref_orders_none_submitted", lang)`.
4. The user was misled into believing their submissions were lost or not registered by the system.

---

## 3. Implemented Fixes & Architectural Enhancements

### 3.1 Resolving Concurrency & Contention (Bug A)

1. **Firestore Exponential Backoff & Jitter Retry Loop:**
   - In `app/database/firestore_repo.py` and `functions/app/database/firestore_repo.py`, `atomic_reserve_payout` was upgraded to implement a 4-attempt exponential backoff retry loop with randomized jitter for transient contention errors (`aborted`, `conflict`, `contention`).
   - A fresh transaction instance `self.client.transaction()` is created on each attempt to avoid stale transaction handles.
   - Active payout check was positioned before balance evaluation.
2. **In-Flight Click Guard in Telegram Session:**
   - In `app/handlers/user_handlers.py` and `functions/app/handlers/user_handlers.py`, added a per-session lock `context.user_data["withdraw_in_flight"]`:
     - If an interaction is already in flight, subsequent button presses are discarded immediately via `await query.answer()`.
     - The flag is safely cleared in a `finally:` block.
3. **User-Friendly Localized Busy Notification:**
   - Added `ref_withdraw_server_busy` and `withdraw_server_busy` to `app/localization/messages.py` in both English and Bengali:
     - *BN:* `"⚠️ সার্ভার বর্তমানে ব্যস্ত আছে বা লেনদেন প্রক্রিয়াধীন। অনুগ্রহ করে কয়েক সেকেন্ড পর আবার চেষ্টা করুন।"`
     - *EN:* `"⚠️ Server is currently busy or a transaction is in progress. Please try again in a few seconds."`
   - In `ref_withdraw_callback`, any error containing `CONCURRENCY` is intercepted and formatted using `ref_withdraw_server_busy`.

### 3.2 Resolving Missing Submitted Orders & Rejected History (Bug B)

1. **Distinct Handling for All-Rejected Order Histories:**
   - In `app/handlers/user_handlers.py`, we separated the conditions:
     - `if not orders:` -> Displays `ref_orders_none_submitted` (true zero submissions).
     - `if not displayed_orders:` -> The user submitted orders, but all were rejected. Instead of displaying the zero-order error, the system generates an `All_Orders_Rejected_{user.id}.pdf` using `PdfService.generate_all_orders_pdf(user.id, orders)` and delivers the document with the clear caption:
       `❌ All your ({len(orders)} total) submitted orders were rejected. Details attached below:`
2. **PDF Service Expiration & Status Rendering:**
   - In `app/services/pdf_service.py`, `_is_expired(o)` evaluation was prioritized before plain string equality checks so expired orders are unambiguously badged as `EXPIRED`.
   - Orders awaiting verification are cleanly rendered as `f"{st} (Unverified)"`.

### 3.3 Internal Service Cleanups
1. **Removed Cross-Test Payout State Pollution:**
   - In `app/services/payout_service.py`, removed a class-level `_runtime_payouts.append(res)` side-effect inside the SQLite transaction branch that caused cross-test data pollution.
   - Refined `get_user_active_payout` to return `None` safely when a database repository is present and returns no active payout.
2. **Type Annotation Compatibility:**
   - In `app/services/order_service.py`, added `Union` to `from typing import ...` to prevent runtime `NameError` during lazy type annotation introspection under Python 3.12/3.14.

---

## 4. Parity & File Integrity Verification

### 4.1 Parity Audit (`app/` vs `functions/app/`)
- Total application files compared: **52 files**
- Matching SHA256 checksums: **52 files (100%)**
- Discrepancies: **0**

### 4.2 Protected Files
- `web/src/api/client.js` checksum: `B7E0E710ABE2B1CE33BEBAB9B7AEADD199352A2D880708CD676330543DD28EB0` (UNTOUCHED)

---

## 5. Test Battery Verification

A full test suite run was executed using the project Python environment:
```powershell
pytest tests/test_withdrawal_and_order_bugfix.py tests/test_pdf_report_safety.py tests/test_frontend_user_inspection_drawer.py tests/test_reference_ui_clone.py tests/test_payment_history_fix.py tests/test_production_safety_check.py
```

### Results Summary
- `tests/test_withdrawal_and_order_bugfix.py`: 20 passed (includes retry backoff, in-flight lock, all-rejected PDF delivery, and server busy localization tests).
- `tests/test_pdf_report_safety.py`: 10 passed.
- `tests/test_frontend_user_inspection_drawer.py`: 32 passed.
- `tests/test_reference_ui_clone.py`: 26 passed.
- `tests/test_payment_history_fix.py`: 3 passed.
- `tests/test_production_safety_check.py`: 75 passed.
- **Total:** **166 tests passed in 14.3 seconds with 0 failures and 0 errors.**

---

## 6. Git & Deployment Status

- **Git Commit:** `4f2529c` (`fix: resolve withdrawal concurrency contention, in-flight guard, and submitted orders visibility`)
- **Remote Push:** `https://github.com/webdevoloper00001-arch/Sheikh-Ibrahim-PlayOrderBot-Client` (Branch: `main`)
- **Render Production Service:** `srv-dbspb8rbc2fs73c6lq8g` (`playorderbot`)
- **Live Health Status:** `HTTP 200 OK` (`{"status": "ok", "service": "PlayOrderBot"}`)
