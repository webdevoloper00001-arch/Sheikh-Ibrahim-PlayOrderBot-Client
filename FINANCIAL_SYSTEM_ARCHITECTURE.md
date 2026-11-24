# FINANCIAL SYSTEM ARCHITECTURE
## PlayOrderBot Client — Complete Money Movement & Ledger Specification

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Core Accounting Engine:** `DoubleEntryLedgerEngine` (`app/services/double_entry_ledger.py`)  
**Payout Orchestrator:** `PayoutService` (`app/services/payout_service.py`)  
**Chart of Accounts Definition:** `app/common/chart_of_accounts.py`  
**Currency Standard:** Integer Paisa ($100\text{ paisa} = 1.00\text{ BDT}$). Zero floating-point arithmetic.

---

## 1. Accounting Principles & Financial Invariants

The financial engine operates under institutional-grade accounting rules:

1. **Double-Entry Equality Invariant:** Every journal entry consists of balanced debit and credit legs:
   $$\sum \text{Debits} \equiv \sum \text{Credits}$$
2. **Integer Arithmetic:** All internal balances, adjustments, fees, and transfers are tracked in 64-bit integer minor units (paisa). Floating-point math is strictly prohibited to eliminate rounding drift.
3. **Append-Only Immutability:** Historical ledger transactions can never be modified or deleted. Corrections must execute as explicit compensatory reversals (`REVERSAL`).
4. **Idempotency Keys:** Every transaction requires a deterministic idempotency key (e.g. `order_credit_ORD-12345678`), preventing duplicate credits or double disbursements.
5. **Full Balance Withdrawal Policy:** Users withdraw their full available balance upon request. The minimum withdrawal is globally harmonized at **৳50.00 BDT** (5,000 paisa) across all payment rails.

---

## 2. Standard Chart of Accounts

| Account Code | Category | Normal Balance | Description |
|---|---|---|---|
| `Expense:RewardsPool` | Expense | Debit | System reward expense pool funded by business owner |
| `Liability:UserBalance:{uid}` | Liability | Credit | Real-time available balance owed to Telegram user |
| `Liability:PendingPayouts:{uid}` | Liability | Credit | Funds reserved in an active, in-flight withdrawal request |
| `Asset:BankCash` | Asset | Debit | Disbursing bank/MFS pool account (bKash/Nagad/Bank) |
| `Equity:AdjustmentPool` | Equity | Credit | Balancing pool for administrative manual corrections |

---

## 3. End-to-End Money Movement Lifecycle

### Phase 1: Order Credit (User Earns Reward)
When an order is approved automatically by Google Play or manually by an administrator:
```
Debit:  Expense:RewardsPool          ৳60.00 (6,000 paisa)
Credit: Liability:UserBalance:{uid}  ৳60.00 (6,000 paisa)
```
- **Effect:** User's available balance increases by ৳60.00.
- **Ledger Record:** `entry_type: ORDER_CREDIT`, `source_reference_id: ORD-XXXXXX`.

---

### Phase 2: Withdrawal Request (Balance Reservation)
When a user requests a payout via bKash, Nagad, Binance, CellFin, or Bank:
```
Debit:  Liability:UserBalance:{uid}    ৳60.00 (6,000 paisa)
Credit: Liability:PendingPayouts:{uid} ৳60.00 (6,000 paisa)
```
- **Effect:** User's available balance decreases to ৳0.00. Funds are locked in `reserved_paisa`.
- **Ledger Record:** `entry_type: PAYOUT_RESERVATION`, `source_reference_id: PAY-XXXXXX`.
- **Queue Insertion:** Payout record added to FIFO queue with status `REQUESTED`.

---

### Phase 3A: Payout Disbursement (Marked Paid)
When an administrator reviews the queue, reveals the destination number, sends the funds via bKash/Nagad/Bank/Binance, and enters the external transaction ID (TrxID):
```
Debit:  Liability:PendingPayouts:{uid} ৳60.00 (6,000 paisa)
Credit: Asset:BankCash                 ৳60.00 (6,000 paisa)
```
- **Effect:** Reserved liability is cleared; disbursement is final.
- **Ledger Record:** `entry_type: PAYOUT_SETTLEMENT`, `payment_reference: TrxID-12345678`.

---

### Phase 3B: Payout Rejection (Funds Released)
If a payout is rejected due to an invalid wallet number or suspicious activity:
```
Debit:  Liability:PendingPayouts:{uid} ৳60.00 (6,000 paisa)
Credit: Liability:UserBalance:{uid}    ৳60.00 (6,000 paisa)
```
- **Effect:** Reserved funds are returned to the user's available balance immediately.
- **Ledger Record:** `entry_type: PAYOUT_RELEASE`.

---

### Phase 4: Order Reversal / Refund Detection
If Google Play reports an order was refunded or canceled after initial credit:
```
Debit:  Liability:UserBalance:{uid}  ৳60.00 (6,000 paisa)
Credit: Expense:RewardsPool          ৳60.00 (6,000 paisa)
```
- **Effect:** User balance is clawed back. If available balance is insufficient, user balance is set to zero or tracked as negative liability depending on admin override.
- **Ledger Record:** `entry_type: REVERSAL`, `reversal_of: TX-ORIGINAL`.

---

## 4. Binance USDT Conversion Standard

For Binance payouts, currency conversion uses the fixed business standard:
$$\text{USDT Amount} = \frac{\text{Eligible BDT Amount}}{129.00}$$
- **Rounding Rule:** Rounded to 2 decimal places using `ROUND_HALF_UP` (`Decimal.quantize(Decimal("0.01"))`).
- Example: ৳50.00 BDT $\rightarrow$ 0.39 USDT; ৳129.00 BDT $\rightarrow$ 1.00 USDT.

---

## 5. Single Source of Truth & Balance Integrity

- **Authoritative Balance Source:** `balances` collection in Firestore (`available_paisa`, `reserved_paisa`).
- **Audit Verification:** The balance must always equal the sum of unreserved ledger credit entries:
  $$\text{Balance} = \sum \text{Credits}(\text{UserBalance}) - \sum \text{Debits}(\text{UserBalance})$$
- **Reconciliation Engine:** `ReconciliationService` (`app/services/reconciliation_service.py`) periodically reconciles ledger transaction totals against balance sheet totals to verify 100% mathematical integrity.
