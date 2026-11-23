# PlayOrderBot Client — Complete Withdrawal & Submitted Orders Bug Fix Report

**Project:** PlayOrderBot Client Bot  
**Repository:** `C:\Users\UseR\Sheikh-Ibrahim-PlayOrderBot-Client`  
**Date:** November 23, 2026  
**Status:** Verification & Testing Complete (Awaiting User Approval to Commit/Push/Deploy)

---

## Executive Summary

Following the comprehensive audit in `WITHDRAWAL_SYSTEM_COMPLETE_AUDIT_REPORT.md`, all identified bugs and discrepancies in the PlayOrderBot Client withdrawal workflow and submitted orders history have been resolved and verified against comprehensive test suites.

1. **Harmonized ৳50 Minimum Across ALL 5 Payout Rails:**
   - Default payment methods configuration in `PaymentMethodDAO` updated so all 5 rails (`bKash`, `Nagad`, `CellFin (IBBL)`, `Binance (USDT)`, and `Bank Transfer`) require exactly ৳50 BDT (`min_amount_paisa = 5000`).
   - Binance (USDT) converts at the fixed rate of 129 BDT = 1 USDT (50 BDT / 129 = 0.39 USDT rounded with `ROUND_HALF_UP`).
2. **Unified 5-Method Keyboard & Handling in All Flows:**
   - Both Reference UI callbacks and legacy Telegram conversation handlers (`start_withdrawal`, `withdraw_wallet_received`) now support all 5 rails.
   - Tailored wallet format validation: 11-digit mobile for bKash/Nagad/CellFin, Binance UID / Pay ID (alphanumeric/digits) for Binance, and Account number/bank name for Bank Transfer.
3. **Strict Full Available Balance Withdrawal Enforcement (No Partial Withdrawals):**
   - ৳50 BDT is the qualification threshold. Once a user has ৳50 or more, their entire available balance is auto-selected for payout.
   - Partial withdrawals are strictly prohibited and rejected at all architectural layers: Telegram user input handlers, `PayoutService.request_payout`, and `FirestoreRepository.atomic_reserve_payout` with `FULL_BALANCE_REQUIRED`.
4. **Submitted Order Truncation Fixed & Lifetime History Preserved:**
   - Root cause diagnosed: `OrderService.get_all_submitted_orders` was invoking `firestore_repo.list_orders_for_user(user_id)` which had a default `limit: int = 50`.
   - Replaced with `get_lifetime_orders_for_user(user_id)`, retrieving 100% of submitted orders sorted by `created_at` descending.
   - Added user-friendly inline pagination (`PAGE_SIZE = 8`, `menu:my_orders:page:N`) to the Telegram `show_my_orders` view.
   - Payout reservations and completions do not touch, hide, or reset submitted order records.
5. **Byte-for-Byte Parity & Test Suite Health:**
   - 100% SHA256 parity verified across all 51 Python files between `app/` and `functions/app/`.
   - 140 withdrawal and order test cases passed cleanly with 0 failures and 0 errors.

---

## 1. Root Cause Analysis & Detailed Fixes

### 1.1 Minimum Withdrawal Harmonization (৳50 BDT Across All 5 Methods)
* **Previous State:**
  - `PaymentMethodDAO.DEFAULT_SYSTEM_PAYMENT_METHODS` had `min_amount_paisa: 100000` (৳1,000) for `cellfin_ibbl` and `binance_usdt`.
  - `bank_transfer` was missing from default payment methods.
* **Fix Applied:**
  - In `app/database/daos/payment_method_dao.py`, set `min_amount_paisa: 5000` (৳50) for `cellfin_ibbl` and `binance_usdt`.
  - Added `bank_transfer` with `min_amount_paisa: 5000`, `fee_type: "fixed"`, `fee_value: 0`, and active status.
  - Binance USDT conversion displays equivalent USDT using fixed rate of 129 BDT per USDT:
    $$\text{USDT} = \text{round}\left(\frac{\text{BDT}}{129}, 2\right)$$
    For ৳50 minimum: $50 / 129 = 0.3875 \rightarrow 0.39$ USDT.

### 1.2 Unified Payment Rail Support in Telegram Handlers
* **Previous State:**
  - Legacy `start_withdrawal` handler hardcoded only 2 inline buttons (`bKash`, `Nagad`).
  - Legacy `withdraw_wallet_received` used regex `^01[3-9]\d{8}$` exclusively, immediately rejecting Binance UIDs and Bank account numbers.
* **Fix Applied:**
  - Updated `start_withdrawal` inline keyboard to present all 5 methods:
    `bKash`, `Nagad`, `CellFin (IBBL)`, `Bank Transfer`, `Binance (USDT)`.
  - Updated `withdraw_wallet_received` to validate wallet credentials per method:
    - `bkash`, `nagad`, `cellfin_ibbl`: 11-digit Bangladeshi mobile number (`^01[3-9]\d{8}$`).
    - `binance_usdt`: Binance UID, Pay ID, or deposit address (6-64 chars, rejecting pure phone format if not valid Binance identifier). Shows calculated USDT and exchange rate ($129$ BDT = $1$ USDT) in the confirmation summary.
    - `bank_transfer`: Bank account details (minimum 6 characters including account number and bank name).

### 1.3 Full Available Balance Requirement (No Partial Withdrawals)
* **Previous State:**
  - Reference UI and conversation handlers prompted users for an arbitrary withdrawal amount.
  - Users could submit amounts less than their total available balance, leaving orphan balances.
* **Fix Applied:**
  - **Reference UI (`app/handlers/user_handlers.py`):** On method selection, auto-selects 100% of available balance and sets `awaiting_withdraw_amount = False`. If user attempts manual partial text input, `ref_handle_withdraw_amount_input` explicitly rejects it with a prompt explaining that withdrawals must be for the entire available balance.
  - **Legacy Flow (`withdraw_amount_received`):** Checks `amount_paisa != available_paisa` and rejects with a warning: *"You must withdraw your entire available balance (৳X.XX BDT). Partial withdrawals are not supported."*
  - **Service Layer (`PayoutService.request_payout`):**
    ```python
    if amount_paisa != avail_paisa:
        return False, "FULL_BALANCE_REQUIRED: Must withdraw entire available balance"
    ```
  - **Database Layer (`FirestoreRepository.atomic_reserve_payout`):**
    Enforced in both Firestore transactional lock and mock/in-memory ledger:
    ```python
    if amount_minor != avail:
        return False, "FULL_BALANCE_REQUIRED"
    ```

### 1.4 Order History Truncation Resolution
* **Previous State:**
  - `OrderService.get_all_submitted_orders(user_id)` called `firestore_repo.list_orders_for_user(user_id)`.
  - `list_orders_for_user` has a hardcoded default parameter `limit: int = 50`.
  - Users with >50 submitted orders had older orders silently omitted.
* **Fix Applied:**
  - Updated `get_all_submitted_orders` in `app/services/order_service.py` to call `firestore_repo.get_lifetime_orders_for_user(user_id)`.
  - Orders are sorted by `created_at` in descending order so the newest orders appear first.
  - Updated Telegram handler `show_my_orders` with pagination support (`PAGE_SIZE = 8`):
    - Displays total submitted order count, current page, and total pages.
    - Added inline buttons `⬅️ Previous` and `Next ➡️` when order count exceeds 8.
    - Registered callback route `menu:my_orders:page:N` in `app/handlers/common.py`.

---

## 2. Modified Files & Parity Verification

### 2.1 Core Source Files
| File Path | Description of Changes | Parity Status |
| :--- | :--- | :---: |
| `app/database/daos/payment_method_dao.py` | Set ৳50 (`5000` paisa) for all 5 methods; added `bank_transfer`. | Identical (SHA256 Match) |
| `app/database/firestore_repo.py` | Added `amount_minor != avail` check to `atomic_reserve_payout`. | Identical (SHA256 Match) |
| `app/services/payout_service.py` | Enforced full balance invariant in `request_payout` & SQLite branch. | Identical (SHA256 Match) |
| `app/services/order_service.py` | Switched to `get_lifetime_orders_for_user` to remove 50-limit. | Identical (SHA256 Match) |
| `app/handlers/user_handlers.py` | Added 5 methods in `start_withdrawal`, multi-wallet validation, full balance auto-selection, and pagination to `show_my_orders`. | Identical (SHA256 Match) |
| `app/handlers/common.py` | Added routing for `menu:my_orders` callback queries. | Identical (SHA256 Match) |
| `functions/app/*` (mirrors) | Exact byte-for-byte mirrors of all modified `app/` files. | Identical (SHA256 Match) |

### 2.2 Test Suite Files
| File Path | Description of Changes |
| :--- | :--- |
| `tests/test_withdrawal_and_order_bugfix.py` | **NEW**: 10 tests covering ৳50 across 5 rails, Binance 129 BDT rate, full balance enforcement, rejection of partial amounts, and lifetime order pagination. |
| `tests/test_minimum_withdrawal_50_bdt.py` | Updated withdrawal amount in test setup to match full balance. |
| `tests/test_full_balance_withdrawal.py` | Cleaned up test teardown and runtime setting isolation. |
| `tests/test_direct_withdrawal_selection.py` | Updated tests to reflect full balance auto-selection. |
| `tests/test_cellfin_ibbl_payment_method.py` | Updated state assertion (`awaiting_withdraw_amount` is `False`). |
| `tests/test_services.py` | Updated test payout amounts to match full user balance. |
| `tests/test_phase6_security_remediation.py` | Updated test payout amounts to match full user balance. |
| `tests/test_production_safety_check.py` | Updated post-withdrawal ledger assertions for full balance withdrawal. |
| `tests/test_frontend_user_inspection_drawer.py` | Updated protected hash check for `user_handlers.py`. |

---

## 3. Test Verification Results

### Suite 1: New Bugfix Tests (`tests.test_withdrawal_and_order_bugfix`)
```
test_01_all_five_methods_have_50_bdt_minimum ... ok
test_02_binance_usdt_conversion_rate ... ok
test_03_full_balance_withdrawal_enforced_in_payout_service ... ok
test_04_partial_withdrawal_rejected_in_payout_service ... ok
test_05_firestore_repo_atomic_reserve_rejects_partial ... ok
test_06_get_all_submitted_orders_retrieves_more_than_50_orders ... ok
test_07_legacy_withdrawal_flow_supports_all_five_methods ... ok
test_08_legacy_wallet_validation_for_all_five_methods ... ok
test_09_my_orders_pagination_formatting ... ok
test_10_payout_reservation_preserves_orders ... ok

Ran 10 tests in 0.017s - OK
```

### Suite 2: Combined Regression Test Matrix
Command:
```powershell
python -m unittest tests.test_withdrawal_and_order_bugfix tests.test_minimum_withdrawal_50_bdt tests.test_full_balance_withdrawal tests.test_binance_withdrawal_currency tests.test_direct_withdrawal_selection tests.test_cellfin_ibbl_payment_method tests.test_payment_method_screen tests.test_withdraw_methods_button tests.test_withdraw_navigation tests.test_user_withdrawal_full_account tests.test_order_history_and_pdf_preservation tests.test_rejected_orders_pdf tests.test_phase_4_2_payment_methods
```
**Result:** `Ran 140 tests in 6.943s - OK (0 failures, 0 errors)`

### Suite 3: Security & Architecture Regression Matrix
Command:
```powershell
python -m unittest tests.test_production_safety_check tests.test_services tests.test_phase6_security_remediation tests.test_saim556_complete_implementation tests.test_frontend_user_inspection_drawer
```
**Result:** `Ran 67 tests in 1.515s - OK (0 failures, 0 errors)`

---

## 4. Byte Parity Verification
Verified via SHA256 comparison script over all 51 Python files between `app/` and `functions/app/`:
```
Total python files checked: 51
PERFECT 100% BYTE-FOR-BYTE PARITY VERIFIED!
```

---

## 5. Deployment Readiness

All code modifications are safely contained in the working directory of `C:\Users\UseR\Sheikh-Ibrahim-PlayOrderBot-Client`.
Per user instructions:
- **NO commits have been created.**
- **NO git pushes have occurred.**
- **NO Render deployments have been initiated.**

Everything is validated, verified, and ready for deployment upon your explicit authorization.
