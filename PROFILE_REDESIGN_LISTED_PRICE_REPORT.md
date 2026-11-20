# PLAYORDERBOT CLIENT — MY PROFILE REDESIGN & EXACT LISTED PRICE REPORT

**Date:** 2026-11-20  
**Repository:** `C:\Users\UseR\Sheikh-Ibrahim-PlayOrderBot-Client`  
**GitHub:** `https://github.com/webdevoloper00001-arch/Sheikh-Ibrahim-PlayOrderBot-Client`  
**Branch:** `main`  
**Render Service ID:** `srv-dbspb8rbc2fs73c6lq8g`  
**Production URL:** `https://sheikh-ibrahim-playorderbot-client.onrender.com`  

---

## 1. Executive Summary

This report documents the end-to-end redesign of the Telegram Bot **My Profile** feature, the mathematical and transactional enforcement of Google Play **Listed Price** (`list_price`) accumulation for GPC and Coupon balances, and the complete removal of the legacy **Pending Balance** display.

All 1,094 unit, integration, and security tests pass with 100% success (1,092 passed, 2 skipped, 0 failed), and the frontend production build succeeds with exit code 0.

---

## 2. Root Cause Analysis: Old Listed Price / Profile Mismatch

### A. Hardcoded Increment (`+1`) in Firestore Repository
In `atomic_credit_order` (`app/database/firestore_repo.py` and `functions/app/database/firestore_repo.py`), when an order was approved and credited, the code executed:
```python
if item_type_upper == "GPC":
    cur_gpc += 1
else:
    cur_coupon += 1
```
This treated the balance as an integer **order count** instead of accumulating the order's actual Google Play **Listed Price** (`list_price`).
Similarly, in `atomic_refund_order`, the balance was decremented by 1 (`cur_gpc - 1`) and refunded counter incremented by 1 (`refunded_gpc + 1`).

### B. Integer Truncation in `BalanceDAO`
In `app/database/daos/balance_dao.py`, the serialization helper `serialize_balance` included `available_gpc`, `available_coupon`, `refunded_gpc`, and `refunded_coupon` in `int_fields`. When an order had a fractional list price (e.g., `$4.99` or `$2.50`), `int(d[k])` truncated `$4.99` to `4`.

### C. Quantity Prioritization in `UserService`
In `app/services/user_service.py`, `get_user_product_balances` checked `rounded_amount` before `list_price`.

### D. Misleading Pending Balance Display
`profile_card` in `app/localization/messages.py` rendered `Pending Balance: {pending_balance_bdt} BDT` and `Available Balance: {available_balance_bdt} BDT` between user info and rates. Since Order Submit auto-verifies and manual review was disabled, showing a pending balance was confusing and redundant with the authoritative Available Total in BDT under `✅ Available`.

---

## 3. Implementation Details & Architecture

### A. Exact Price Arithmetic & Balance Tracking
Created high-precision Decimal-based arithmetic helpers `_add_price` and `_sub_price`:
- Accurately adds or deducts Listed Price amounts without floating-point artifacts.
- Automatically normalizes whole numbers to clean integers (e.g. `$5.00` becomes `5`) and fractional values to floats (e.g. `$4.99` becomes `4.99`).

### B. Eligible Order Statuses
- **Available Balance**: Authoritative qualification requires:
  `financial_status == "CREDITED" and submission_status == "APPROVED"`
- **Refunded Balance**: Only orders that were previously credited and subsequently reversed qualify:
  `financial_status == "REVERSED" or submission_status == "REFUNDED"`
  (Uncredited rejected orders, e.g. invalid GPA format or expired orders, are never counted as refunds).

### C. Complete Removal of Pending Balance
- Removed `Available Balance: {available_balance_bdt} BDT` and `Pending Balance: {pending_balance_bdt} BDT` from `profile_card` across Bengali (`bn`), English (`en`), and Chinese (`zh`).
- The user's total available balance is authoritatively displayed under `✅ Available` as `- Total: {total_available_bdt} BDT`.

### D. Copyable Monospace Values in Telegram
All critical user-facing fields use Telegram Markdown backticks (`code` entities) for one-tap copy:
- Telegram ID: ``{telegram_id}``
- Username: ``@{clean_uname}``
- Available GPC: ``{available_gpc}``
- Available Coupon: ``{available_coupon}``
- Total Available BDT: ``{total_available_bdt}`` BDT
- Refunded GPC: ``{refunded_gpc}``
- Refunded Coupon: ``{refunded_coupon}``
- Binance UID: ``{binance_uid}``
- Binance Username: ``{binance_username}``
- Binance Pay ID: ``{binance_pay_id}``
- bKash Account Number: ``{bkash_num}``
- Nagad Account Number: ``{nagad_num}``
- Bank Account Number: ``{acc_no}``
- Bank Routing Number: ``{routing}``

---

## 4. Exact Files Modified

1. `app/database/daos/balance_dao.py`: Separated `int_fields` (minor-unit paisa) from `price_fields` (`available_gpc`, `available_coupon`, `refunded_gpc`, `refunded_coupon`) to prevent truncation of fractional Listed Prices.
2. `functions/app/database/daos/balance_dao.py`: Exact parity copy.
3. `app/database/firestore_repo.py`:
   - Added `_add_price` and `_sub_price` helpers.
   - Updated `atomic_credit_order` to accumulate order's exact `list_price`.
   - Updated `atomic_approve_gpc_order` to accumulate order's exact `list_price`.
   - Updated `atomic_refund_order` to deduct order's exact `list_price` from available and add to refunded.
4. `functions/app/database/firestore_repo.py`: Exact parity copy.
5. `app/services/user_service.py`: Updated `get_user_product_balances` (both SQLite and in-memory fallback) to check `list_price` and `exact_list_price` first, enforce eligible statuses (`CREDITED` + `APPROVED` for available, `REVERSED` / `REFUNDED` for refunded), and return formatted integer/float amounts.
6. `functions/app/services/user_service.py`: Exact parity copy.
7. `app/localization/messages.py`: Removed `Pending Balance` and duplicate top-level `Available Balance` from `profile_card` in Bengali, English, and Chinese.
8. `functions/app/localization/messages.py`: Exact parity copy.
9. `app/handlers/user_handlers.py`: Ensured `total_calc` normalizes whole numbers to integers and fractional numbers to 2 decimal places.
10. `functions/app/handlers/user_handlers.py`: Exact parity copy.
11. `app/services/order_service.py`: Updated `check_order_expiration` to support `now` kwarg alongside `now_dt`.
12. `functions/app/services/order_service.py`: Exact parity copy.
13. `tests/test_profile_redesign_listed_price.py`: New comprehensive test suite covering all 11 prompt requirements.
14. `tests/test_saim556_complete_implementation.py`: Updated test 10 to assert `Pending Balance` is absent from profile.
15. `tests/test_automatic_persistence.py`: Updated assertions to expect Listed Price ($5.00) rather than order count (1).
16. `tests/test_frontend_user_inspection_drawer.py`: Updated hash expectations for modified `user_handlers.py` and `messages.py`.

---

## 5. Test Suite Results

- **Command:** `& "C:\Users\UseR\PlayOrderBot\.venv\Scripts\python.exe" -m unittest discover tests`
- **Total Tests:** 1,094
- **Passed:** 1,092
- **Skipped:** 2
- **Failed:** 0
- **Execution Time:** 112.154s
- **Status:** OK

---

## 6. Frontend Production Build
- **Command:** `npm --prefix web run build`
- **Output:** Built in 16.41s
- **Exit Code:** 0
