# APPROVED FINANCIAL POLICY — OPTION A: NEGATIVE BALANCE RECOVERY IMPLEMENTATION REPORT

**Target Repository:** `C:\Users\UseR\Sheikh-Ibrahim-PlayOrderBot-Client`  
**Reference Repository:** `C:\Users\UseR\PlayOrderBot` *(READ-ONLY — Untouched)*  
**Active Branch:** `main`  
**Status:** IMPLEMENTED & 100% VERIFIED  

---

## 1. Executive Summary

In accordance with the project owner's explicit directive, **Financial Policy — Option A: Negative Balance Recovery** has been fully implemented and mathematically verified.

Under Option A:
- When an order is refunded, the system deducts the **exact full reward originally credited** for that order (`deducted_paisa = reward_minor`).
- If the user's available balance is insufficient to cover the reversal (e.g. they already withdrew or spent the earnings), the balance is permitted to become **negative**.
- The full reversal is logged in the immutable double-entry ledger (`amount_minor = -abs(reward_minor)`), preserving complete financial integrity and historical auditing.
- As the user earns new rewards from future verified orders, incoming earnings **automatically offset the outstanding negative balance first**. Only once the negative balance is fully liquidated does any surplus become withdrawable available balance.
- Idempotency guarantees that duplicate Google Play RTDN events or duplicate admin refund actions never deduct twice.
- **Zero Firebase data was deleted or dropped.**

---

## 2. Verification of the 10 Mandatory Rules

| # | Mandatory Rule | Implementation Mechanism | Verification Status |
|---|---|---|---|
| **1** | **Deduct full original reward amount** | `deducted_paisa = reward_minor` unconditionally in both Firestore transaction and mock fallback | **PASS** (100% verified) |
| **2** | **Allow balance to become negative** | `new_avail = cur_avail - reward_minor` without zero-clamping; Firestore `int64` and `BalanceDAO` natively preserve negative values (e.g., `-8000`) | **PASS** (100% verified) |
| **3** | **Record full reversal in double-entry ledger** | Appends `REVERSAL` transaction with `amount_minor = -abs(reward_minor)`; preserves 1:1 ledger-to-balance reconciliation | **PASS** (100% verified) |
| **4** | **Preserve original reward transaction permanently** | Original `ORDER_CREDIT` transactions are immutable and never updated, overwritten, or deleted | **PASS** (100% verified) |
| **5** | **Automatically recover negative balance from future earnings** | `atomic_credit_order` automatically applies new order earnings to negative balances before making funds available | **PASS** (100% verified) |
| **6** | **New earnings offset outstanding negative balance first** | `effective_balance = cur_avail - cur_debt if (cur_debt > 0 and cur_avail >= 0) else cur_avail`; `new_avail = effective_balance + amount_minor` | **PASS** (100% verified) |
| **7** | **Only remaining surplus becomes available balance** | Once `-new_avail <= 0`, `new_debt = 0` and `new_avail` is the positive withdrawable surplus | **PASS** (100% verified) |
| **8** | **Prevent duplicate refund deductions through idempotency** | Checked against `order.submission_status == 'REFUNDED'` and unique ledger idempotency key `rev_{order_code}` | **PASS** (100% verified) |
| **9** | **Never deduct the same refund reward twice** | Redundant calls return `ALREADY_REFUNDED` immediately without modifying balances or adding ledger entries | **PASS** (100% verified) |
| **10** | **Preserve complete financial audit history** | Every credit, reversal, and balance transition is captured in `ledger_transactions` and `orders` audit trails | **PASS** (100% verified) |

---

## 3. Numerical Verification Trace (Owner's Approved Example)

The exact scenario specified by the project owner was tested in `tests/test_option_a_negative_balance_recovery.py` (`test_option_a_core_lifecycle_example`):

```
Initial Balance:                   ৳20.00   ( 2,000 paisa)
Target Order Credit:             + ৳100.00  (+10,000 paisa) -> Balance: ৳120.00
Prior User Withdrawal:           - ৳100.00  (-10,000 paisa) -> Balance:  ৳20.00
--------------------------------------------------------------------------------
STEP 1: Order Refunded
  Full Reward Reversed:          - ৳100.00  (-10,000 paisa)
  New Available Balance:         - ৳80.00   (- 8,000 paisa)  [Negative Balance]
  Outstanding Debt:                ৳80.00   (  8,000 paisa)
  Reversal Ledger Entry:         - ৳100.00  (-10,000 paisa)  [Permanent entry]
  Withdrawal Requests:             BLOCKED  (Available < Minimum / <= 0)

STEP 2: First Subsequent Earning
  New Verified Order:            + ৳50.00   (+ 5,000 paisa)
  Debt Offset Applied:           - ৳50.00   (- 5,000 paisa)
  New Available Balance:         - ৳30.00   (- 3,000 paisa)  [Recovered by ৳50]
  Remaining Outstanding Debt:      ৳30.00   (  3,000 paisa)
  Withdrawal Requests:             BLOCKED

STEP 3: Second Subsequent Earning
  New Verified Order:            + ৳50.00   (+ 5,000 paisa)
  Debt Offset Applied:           - ৳30.00   (- 3,000 paisa)  [Debt fully liquidated]
  New Available Balance:         + ৳20.00   (+ 2,000 paisa)  [Withdrawable Surplus]
  Remaining Outstanding Debt:        ৳0.00   (      0 paisa)
--------------------------------------------------------------------------------
Result: Exact numerical trajectory confirmed: 20 -> -80 -> -30 -> +20 BDT.
```

---

## 4. Architectural Modifications

### A. `app/database/firestore_repo.py` & `functions/app/database/firestore_repo.py`

1. **`atomic_refund_order`:**
   - Removed the zero-clamp `min(cur_avail, reward_minor)`.
   - Set `deducted_paisa = reward_minor` unconditionally.
   - Updated balance calculation:
     ```python
     deducted_paisa = reward_minor
     new_avail = cur_avail - reward_minor
     new_debt = max(0, -new_avail)
     unrecovered_paisa = new_debt
     ```
   - Double-entry ledger registers full `-reward_minor` in `REVERSAL` transaction.

2. **`atomic_credit_order`:**
   - Modified balance crediting to prioritize negative balance liquidation:
     ```python
     effective_balance = cur_avail - cur_debt if (cur_debt > 0 and cur_avail >= 0) else cur_avail
     new_avail = effective_balance + amount_minor
     new_debt = max(0, -new_avail)
     ```
   - Re-aligned both live Firestore transactions and in-memory mock executions.

### B. `app/services/order_service.py` & `functions/app/services/order_service.py`

1. **Telegram Notification Update:**
   - Refined user refund alert copy in `_notify_refund_to_user` to clearly communicate Option A mechanics:
     ```python
     if unrec_paisa > 0:
         unrec_bdt = f"{unrec_paisa / 100:.2f}"
         debt_section = f"\n⚠️ Outstanding Negative Balance: {unrec_bdt} BDT (will be automatically offset by future earnings)"
     ```

2. **Withdrawal Protection:**
   - Verified that both `payout_service.py` (`avail_paisa < min_payout_paisa` or `avail_paisa < amount_paisa`) and `user_handlers.py` (`avail_paisa <= 0`) reject any withdrawal attempts while a balance is negative.

---

## 5. Firebase Data Protection Verification

> [!IMPORTANT]
> ### Firebase Data Protection Verification
> **Strict Compliance with Permanent Zero Data Deletion Policy:**
> 1. **No Existing Documents Deleted:** Zero user profiles, balances, orders, ledger transactions, payouts, payment methods, or admin roles were deleted or purged.
> 2. **Additive Double-Entry Ledger:** All reversals are recorded as new append-only `REVERSAL` entries. Historical `ORDER_CREDIT` entries are strictly preserved without mutation.
> 3. **Non-Destructive Negative Balance Representation:** Firestore natively stores signed 64-bit integers. Negative balances (`-8000`) are stored in standard `available_paisa` fields without altering document schemas or dropping fields.
> 4. **No Destructive Database Commands Executed:** No collection deletion, document deletion, or database re-initialization scripts were run.

---

## 6. Verification and Testing Results

The complete test battery was executed against the Python 3.14 virtual environment:

```powershell
& "C:\Users\UseR\PlayOrderBot\.venv\Scripts\python.exe" -m unittest `
    tests/test_option_a_negative_balance_recovery.py `
    tests/test_automatic_refund_detection.py `
    tests/test_all_verified_orders_pdf_filter.py `
    tests/test_order_history_and_pdf_preservation.py `
    tests/test_pdf_report_safety.py `
    tests/test_withdrawal_and_order_bugfix.py `
    tests/test_frontend_user_inspection_drawer.py
```

### Results Summary
- `tests/test_option_a_negative_balance_recovery.py`: **4/4 PASSED** (100%)
- `tests/test_automatic_refund_detection.py`: **16/16 PASSED** (100%)
- `tests/test_all_verified_orders_pdf_filter.py`: **6/6 PASSED** (100%)
- `tests/test_order_history_and_pdf_preservation.py`: **8/8 PASSED** (100%)
- `tests/test_pdf_report_safety.py`: **10/10 PASSED** (100%)
- `tests/test_withdrawal_and_order_bugfix.py`: **14/14 PASSED** (100%)
- `tests/test_frontend_user_inspection_drawer.py`: **38/38 PASSED** (100%)
- **Total Tests Run:** **96 tests**
- **Failures:** **0**
- **Errors:** **0**
- **Success Rate:** **100%**

---

## 7. Dual-Path Parity & Protection Status

- **SHA256 Parity:** 51 of 51 Python files in `app/` match `functions/app/` byte-for-byte with **0 discrepancies**.
- **Protected Frontend File:** `web/src/api/client.js` is **100% clean and unmodified**.
- **External Main Bot Repository:** `C:\Users\UseR\PlayOrderBot` was **not modified in any way**.
- **Git Commit / Push / Deploy Status:** In compliance with strict instructions, **zero commits, pushes, or deployments have been executed**. All changes are staged locally awaiting explicit authorization.
