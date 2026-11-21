# PAYMENT-METHOD-BASED WITHDRAWAL CURRENCY IMPLEMENTATION REPORT
**Repository:** `C:\Users\UseR\Sheikh-Ibrahim-PlayOrderBot-Client`  
**Branch:** `main`  
**Date:** November 21, 2026  
**Status:** Verification Complete — Ready for Review (No Commit/Push/Deploy without Approval)

---

## 1. Executive Summary

We have implemented the **Payment-Method-Based Withdrawal Currency** feature strictly within the Client Bot repository (`Sheikh-Ibrahim-PlayOrderBot-Client`).

When a user selects **Binance** as their withdrawal payment method:
- The withdrawal amount is converted from eligible **BDT** into **USDT** at the fixed rate: **`129 BDT = 1 USDT`**.
- Formula: `USDT Amount = Eligible BDT Amount / 129` (quantized to 2 decimal places with `ROUND_HALF_UP`).
- The confirmation and success messages explicitly display the original BDT amount, conversion rate (`129 BDT = 1 USDT`), calculated USDT amount, and identify the payout currency as **`USDT`**.
- The underlying ledger and user balance remain strictly denominated in **BDT** (`currency: "BDT"`), preventing double-conversion or currency skew.
- The calculated USDT amount is stored in the database (`payout_amount_usdt`, `payout_currency = 'USDT'`, `conversion_rate = 129.0`) and displayed consistently in queue tracking, payment history, and PDF exports.

When a user selects **bKash**, **Nagad**, or **Bank**:
- The withdrawal currency remains strictly **BDT**.
- No conversion rate or USDT fields are applied.
- All existing withdrawal calculations, validations, and displays are 100% preserved.

---

## 2. Technical Implementation Details

### A. Authoritative Conversion Service (`app/services/payout_service.py`)
- Defined constant: `BINANCE_USDT_CONVERSION_RATE = Decimal("129")`.
- Added helper `calculate_binance_usdt(amount_bdt: Any) -> Decimal` using standard 2-decimal rounding (`ROUND_HALF_UP`).
- In `request_payout`:
  - Detects `is_binance = str(payment_method).strip().lower() == "binance"`.
  - For Binance: sets `payout_currency = "USDT"`, `conversion_rate = 129.0`, and `payout_amount_usdt = float(calculate_binance_usdt(amount_bdt))`.
  - For other methods: sets `payout_currency = "BDT"`, `conversion_rate = None`, and `payout_amount_usdt = None`.
  - Maintains `currency = "BDT"` and `amount_minor = amount_paisa` for authoritative ledger reservation, preventing double-conversion or currency mismatch.
- In `format_admin_payout_details`:
  - If Binance, displays `• **Payout Currency:** USDT` and `• **Calculated Payout:** {usdt_val:.2f} USDT (Rate: 129 BDT = 1 USDT)`.
  - For bKash/Nagad/Bank, keeps standard BDT details only.

### B. Database Schema & Migrations (`app/database/connection.py`)
- Added safe idempotency migrations to `init_db()`:
  - `ALTER TABLE payout_requests ADD COLUMN payout_currency TEXT DEFAULT 'BDT';`
  - `ALTER TABLE payout_requests ADD COLUMN payout_amount_usdt REAL;`
  - `ALTER TABLE payout_requests ADD COLUMN conversion_rate REAL;`

### C. Firestore Repository (`app/database/firestore_repo.py`)
- Extended `atomic_reserve_payout` to accept and persist `payout_currency`, `payout_amount_usdt`, and `conversion_rate` in both live Firestore transactions and mock memory storage.
- Preserved single-active-request FIFO locking, balance reservations, and atomic restoration on rejection.

### D. Localization & Messages (`app/localization/messages.py`)
- Added localized templates across English (`en`), Bengali (`bn`), and Chinese (`zh`):
  - `ref_withdraw_confirm_summary_binance`:
    - Shows original BDT amount
    - Shows conversion rate: `129 BDT = 1 USDT`
    - Shows calculated payout: `{amount_usdt} USDT`
    - Shows payout currency: `USDT`
    - Shows payment method & masked wallet
    - Shows available balance & minimum requirement (300 BDT)
  - `ref_withdraw_success_binance`:
    - Shows queue position `#N`
    - Shows original BDT amount
    - Shows conversion rate: `129 BDT = 1 USDT`
    - Shows calculated payout: `{amount_usdt} USDT`
    - Shows payout currency: `USDT`
    - Shows payment method & destination UID/wallet

### E. Telegram Handlers (`app/handlers/user_handlers.py`)
- `ref_withdraw_callback` (`withdraw_select:`):
  - If Binance: formats confirmation with `ref_withdraw_confirm_summary_binance`.
  - If bKash/Nagad/Bank: formats confirmation with existing `ref_withdraw_confirm_summary`.
- `ref_handle_withdraw_amount_input`:
  - If custom amount entered for Binance, calculates USDT and formats with `ref_withdraw_confirm_summary_binance`.
- `ref_withdraw_callback` (`withdraw_confirm`):
  - If Binance: outputs `ref_withdraw_success_binance`.
  - If bKash/Nagad/Bank: outputs existing `ref_withdraw_success`.
- `withdraw_amount_received` (conversation flow):
  - If Binance, formats summary displaying original BDT, rate `129 BDT = 1 USDT`, and calculated USDT amount.
- Payment History (`pay_history:last5` and `pay_history:all`):
  - Binance entries render as: `**{amt} BDT ({usdt_val:.2f} USDT)** via Binance`.
  - Other methods render as: `**{amt} BDT** via {method}`.

### F. PDF Reporting (`app/services/pdf_service.py`)
- In `generate_all_payments_pdf`:
  - For Binance: sets Currency column to `USDT` and Amount column to `{usdt_val:.2f}`.
  - For bKash/Nagad/Bank: retains Currency `BDT` and Amount in BDT.

### G. Parity Maintenance (`functions/app/`)
All modified files were copied to `functions/app/` with 100% byte-for-byte verified parity:
- `app/database/connection.py` ↔ `functions/app/database/connection.py`
- `app/services/payout_service.py` ↔ `functions/app/services/payout_service.py`
- `app/database/firestore_repo.py` ↔ `functions/app/database/firestore_repo.py`
- `app/localization/messages.py` ↔ `functions/app/localization/messages.py`
- `app/handlers/user_handlers.py` ↔ `functions/app/handlers/user_handlers.py`
- `app/services/pdf_service.py` ↔ `functions/app/services/pdf_service.py`

---

## 3. Verification & Test Results

### Targeted Test Suite (`tests/test_binance_withdrawal_currency.py`)
Executed with Python virtual environment:
```
Ran 12 tests in 0.042s
OK
```
1. `test_01_binance_conversion_math`: Passed. 1290 BDT = 10.00 USDT, 500 BDT = 3.88 USDT, 300 BDT = 2.33 USDT.
2. `test_02_binance_request_payout_creates_usdt_record`: Passed. Stored USDT fields, ledger remains BDT.
3. `test_03_bkash_request_payout_retains_bdt_currency`: Passed. Retains BDT without conversion rate.
4. `test_04_nagad_and_bank_retain_bdt_currency`: Passed. Nagad & Bank stay purely BDT.
5. `test_05_binance_confirmation_screen_displays_required_fields`: Passed. Displays all 4 required currency fields.
6. `test_06_bkash_confirmation_screen_has_no_usdt_or_rate`: Passed. Zero USDT leakage into bKash UI.
7. `test_07_binance_success_message_displays_usdt_payout`: Passed. Displays position, rate, USDT payout.
8. `test_08_payment_history_shows_usdt_for_binance_only`: Passed. Binance displays BDT + USDT, bKash displays BDT.
9. `test_09_all_payments_pdf_shows_usdt_for_binance`: Passed. PDF report sets Currency to USDT for Binance.
10. `test_10_multilingual_binance_confirmation`: Passed. English, Bengali, Chinese all verified.
11. `test_11_minimum_balance_and_rejection_safety`: Passed. 300 BDT minimum enforced, rejection restores BDT.
12. `test_12_format_admin_payout_details`: Passed. Admin panel displays USDT details for Binance.

### Full Regression Test Suite
Command: `& "C:\Users\UseR\PlayOrderBot\.venv\Scripts\python.exe" -m unittest discover -s tests -p "test_*.py"`
- **Total Tests:** 1,170
- **Passed:** 1,168
- **Skipped:** 2
- **Failed:** 0
- **Errors:** 0
- **Duration:** 103.38s

### Frontend Production Build
Command: `npm --prefix web run build`
- **Modules Transformed:** 1,627
- **Output:**
  - `dist/index.html` (1.38 kB)
  - `dist/assets/index-BXWEKNcO.css` (38.07 kB)
  - `dist/assets/icons-CeiGYZZE.js` (30.72 kB)
  - `dist/assets/vendor-CYYvIwZa.js` (134.66 kB)
  - `dist/assets/charts-BhobETxr.js` (166.44 kB)
  - `dist/assets/index-i1bm4zX-.js` (242.74 kB)
- **Status:** Exit code 0 (Built in 16.92s)

---

## 4. Financial Safety & Integrity Confirmation

1. **No Real Money Transferred:** All verification conducted using sandboxed mock databases and isolated unit tests.
2. **Ledger Denomination Maintained:** Ledger entries and user balances remain in BDT paisa. Payout amounts are converted to USDT only at the withdrawal payout presentation and disbursement record level.
3. **No Double-Conversion:** Payout amounts are converted directly from the authorized BDT balance at the single point of withdrawal creation.
4. **Historical Data Untouched:** Historical orders, balance sheets, and transaction logs remain completely intact.
5. **No Unauthorized Deployments:** Zero git commit, zero git push, and zero deployment performed. All changes remain unstaged in working directory awaiting your explicit approval.
