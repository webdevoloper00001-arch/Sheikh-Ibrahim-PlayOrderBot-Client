# AUTOMATIC ORDER VERIFICATION FLOW
## PlayOrderBot Client — End-to-End Verification Lifecycle Specification

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Primary Engine:** `OrderService.submit_order` (`app/services/order_service.py`)  
**External Verification Authority:** Google Play Developer API v3 (`app/services/google_play_service.py`)  
**Configuration Flags:** `GOOGLE_PLAY_AUTO_VERIFY=true`, `GOOGLE_PLAY_OWNED_PACKAGES`

---

## 1. Complete Order Submission & Verification Lifecycle

```
[ User in Telegram Bot ]
          |
          | 1. Submits: Package, SKU, Purchase Token, GPA.xxxx-xxxx, Evidence Screenshot
          v
[ OrderService.submit_order ]
          |
          | 2. Account Check: Is user SUSPENDED?
          |    --> If Yes: Reject with "ACCOUNT_SUSPENDED"
          |
          | 3. Replay Defense 1: Token Hash Duplicate Check?
          |    --> If Match: Reject with "DUPLICATE_TOKEN_FOUND"
          |
          | 4. Replay Defense 2: Normalized Order ID (GPA.xxxx) Match?
          |    --> If Match: Reject with "DUPLICATE_FOUND"
          |
          | 5. Evaluation: Is Package Owned & Token Supplied & Auto-Verify ON?
          +-----------------------+-----------------------+
          | No                                            | Yes
          v                                               v
[ Queue for Manual Review ]                  [ GooglePlayService.verify_product_purchase ]
  - Status: PENDING_REVIEW                     - androidpublisher.purchases.products.get
  - Verification: NOT_CHECKED                             |
  - Financial: NOT_ELIGIBLE                               +-------------------------------------+
                                                          |                                     |
                                                    API Failure / Timeout             API Success / Purchase State
                                                          |                                     |
                                                          v                                     v
                                             [ Queue for Manual Review ]             [ Verification Outcome ]
                                               - Status: PENDING_REVIEW                         |
                                               - Note: API inconclusive                         |
                        +---------------------------------+-------------------------------------+
                        |                                 |                                     |
                        v                                 v                                     v
                [ INVALID / CANCELED ]            [ PURCHASE_PENDING ]                 [ VERIFIED ]
                  - Status: REJECTED                - Status: PENDING_REVIEW            - Check Cutoff Date
                  - Verif: GOOGLE_API_FAILED        - Verif: PURCHASE_PENDING           - Check Expiration (30d)
                  - Fin: NOT_ELIGIBLE               - Fin: NOT_ELIGIBLE                 - Check Future Date
                                                                                                |
                                                                        +-----------------------+-----------------------+
                                                                        | Failed Cutoff/Exp                             | Passed All Checks
                                                                        v                                               v
                                                              [ Status: REJECTED ]                            [ Status: APPROVED ]
                                                              - ORDER_EXPIRED or                              - Verif: GOOGLE_API_CONFIRMED
                                                              - PURCHASE_BEFORE_COMMON_START                  - Fin: CREDITED
                                                                                                              - Atomic Credit to User Balance
                                                                                                              - Double-Entry Journal Posted
```

---

## 2. Technical Investigation & Verification Mechanisms

### 2.1 Replay Defense & Token Hashing
- **Algorithm:** SHA-256 (`hashlib.sha256(tok.strip().encode("utf-8")).hexdigest()`).
- **Storage:** Stored in `orders.purchase_token_hash`.
- **Enforcement:** Before calling any Google Play API, `check_token_duplicate(tok_hash)` queries all orders with active/approved statuses. If the token hash exists anywhere in the database, submission is aborted immediately without performing an external API request.

### 2.2 Order ID Standardization & Collision Detection
- **Normalization:** Uppercased, stripped, and standardized via `normalize_order_id` (e.g., `GPA.1234-5678-9012-34567`).
- **Enforcement:** `check_duplicate(normalized_id)` queries Firestore / SQLite. If an order with that ID is already in `APPROVED`, `PENDING_REVIEW`, `PENDING_VERIFICATION`, or `UNDER_INVESTIGATION`, submission fails with `DUPLICATE_FOUND`.

### 2.3 Google Play Developer API Integration
- **Client Configuration:** Initialized using Google OAuth2 Service Account credentials (`GOOGLE_SERVICE_ACCOUNT_JSON` or Application Default Credentials ADC).
- **Endpoint:** `androidpublisher.purchases.products.get(packageName, productId, token)`.
- **Returned Purchase State Codes:**
  - `0`: Purchased (Legitimate, completed purchase).
  - `1`: Canceled (User refunded or payment failed).
  - `2`: Pending (Payment authorization pending).

---

## 3. Eligibility Invariants & Business Cutoff Rules

Even when Google Play returns `purchaseState: 0 (Purchased)`, the system enforces three critical non-negotiable eligibility checks:

### 1. Global Common Purchase Start Time Cutoff
- **Configuration:** Set in `settings.common_purchase_start_time` (Asia/Dhaka timestamp).
- **Rule:** If Google Play's authoritative `purchaseTimeMillis` is $\le$ `common_purchase_start_time`, the order is **REJECTED**:
  - `submission_status: REJECTED`
  - `verification_status: PURCHASE_BEFORE_COMMON_START`
  - `financial_status: NOT_ELIGIBLE`
  - Zero reward credited.

### 2. 30-Day Expiration Policy
- **Rule:** If the order's purchase date is older than 30 calendar days from current time, it is **REJECTED**:
  - `submission_status: REJECTED`
  - `verification_status: ORDER_EXPIRED`
  - Zero reward credited.

### 3. Future-Dated Purchase Safeguard
- **Rule:** If `purchaseTimeMillis` is in the future (> 60 seconds from server clock), it is **REJECTED** with `FUTURE_PURCHASE_DATE`.

---

## 4. Atomic Settlement on Success

When all checks pass:
1. `submission_status = 'APPROVED'`
2. `verification_status = 'GOOGLE_API_CONFIRMED'`
3. `financial_status = 'CREDITED'`
4. `reward_amount_minor = reward_paisa` (calculated from active pricing rule)
5. **Atomic Firestore Transaction:**
   ```python
   self.firestore_repo.atomic_credit_order(
       user_id=user_id,
       order_code=order_code,
       amount_minor=reward_amount_paisa,
       item_type="GPC",
       order_updates=order_updates_payload
   )
   ```
6. **Double-Entry Journal Posting:**
   - **Debit:** `Expense:RewardsPool`
   - **Credit:** `Liability:UserBalance:{uid}`
   - **Idempotency Key:** `order_credit_{order_code}`

---

## 5. Failure Modes & Inconclusive Behavior

| Scenario | System Response | Resulting Status |
|---|---|---|
| User provides invalid / fake token | Google Play API returns 404 / 400 | `REJECTED` / `GOOGLE_API_FAILED` |
| User refunded on Google Play | Google Play API returns `purchaseState: 1` | `REJECTED` / `GOOGLE_API_FAILED` |
| Purchase pending authorization | Google Play API returns `purchaseState: 2` | `PENDING_REVIEW` / `PURCHASE_PENDING` |
| User skips token or unowned package | Skipped auto-verify | `PENDING_REVIEW` / `NOT_CHECKED` (Manual Queue) |
| Google Play API 500 / Network Timeout | Catches exception safely | `PENDING_REVIEW` / `MANUAL_REVIEW_QUEUED` |
| Firestore Contention on Credit | Retries 4 times with exponential backoff | Aborts transaction safely if unresolved |
