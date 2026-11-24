# BOT FUNCTIONALITY MAP
## PlayOrderBot Client — Complete Telegram Bot Features & User Journeys

**Target Repository:** `Sheikh-Ibrahim-PlayOrderBot-Client`  
**Primary Source Modules:** `bot.py`, `app/handlers/user_handlers.py`, `app/handlers/common.py`, `app/handlers/keyboards.py`  
**Localization:** `app/localization/messages.py` (Bengali `bn` / English `en`)

---

## 1. Global Command & Menu Directory

### 1.1 Telegram Slash Commands
| Command | Trigger Handler | Module | Description | Access Level |
|---|---|---|---|---|
| `/start` | `start_handler` | `common.py` | Initializes user session, handles referral tags, sets language, sends welcome banner. | Public |
| `/menu` | `menu_handler` | `common.py` | Displays the persistent main navigation keyboard and balance summary. | Public |
| `/language` | `language_handler` | `common.py` | Opens interactive language switcher between Bengali (বাংলা) and English. | Public |
| `/help` | `help_handler` | `common.py` | Shows usage instructions, FAQ cards, video guides, and support links. | Public |
| `/cancel` | `cancel_conversation` | `user_handlers.py` | Immediately aborts any active conversation (order submission or withdrawal). | Public |
| `/admin` | `admin_command_handler` | `common.py` | Provides authorized admins with direct link and WebApp button to Admin Panel. | Admin Only |

### 1.2 Persistent Reply Keyboard
Always rendered at the bottom of the user's Telegram chat:
```
+------------------------------------+------------------------------------+
|          ➕ Submit Order           |            💳 Withdraw             |
+------------------------------------+------------------------------------+
|            👤 My Profile           |             📋 Orders              |
+------------------------------------+------------------------------------+
|          ⚙️ Payment Method         |         ℹ️ Help & Support          |
+------------------------------------+------------------------------------+
```

---

## 2. Comprehensive Feature Breakdown

---

### Feature 1: User Registration & Onboarding (`/start`)
- **Purpose:** Registers new users, captures referral attribution, prompts for preferred language, and verifies channel membership.
- **Entry Point:** Telegram command `/start` or `/start ref_{referrer_id}`.
- **Underlying Services:** `UserService.get_or_create_user`, `ChannelService.check_user_membership`.
- **Database Collections:** `users`, `balances`.
- **Workflow:**
  1. Captures `telegram_id`, `username`, `first_name`, and optional deep-link referral parameter.
  2. If user already exists: updates `username` / `first_name` and displays welcome-back message.
  3. If user is new: initializes record in `users` with `account_status: ACTIVE`, `language: bn`, and creates zero-balance wallet in `balances`.
  4. Channel Guard: checks if the mandatory Telegram announcement channel is configured. If enabled and user is not a member, locks UI and presents `📢 Join Channel` inline button with `verify_channel_join` callback.
- **User-Visible Output:** Bilingual greeting, user ID card, and persistent reply keyboard.
- **Error Handling:** Gracefully handles private chat requirements and missing referral parents.

---

### Feature 2: Interactive Order Submission (`➕ Submit Order`)
- **Purpose:** Guides users through submitting Google Play in-app purchase receipts for automated or manual verification.
- **Access:** Persistent menu button `➕ Submit Order` or inline callback `menu:submit_order`.
- **ConversationHandler Flow:** `start_order_submission` (`app/handlers/user_handlers.py`).
  - **State 1 (`ORDER_PACKAGE`):** Asks user for application package name (e.g. `com.imagefiletoolkit.image_file_toolkit`). Offers quick-select buttons for owned packages.
  - **State 2 (`ORDER_SKU`):** Requests product SKU / In-App Item ID. User can type SKU or press `⏩ Skip SKU`.
  - **State 3 (`ORDER_TOKEN`):** Requests Google Play purchase token. User can provide token or press `⏩ Skip Token`.
  - **State 4 (`ORDER_ID`):** Prompts for official Google Play Order ID (`GPA.xxxx-xxxx-xxxx-xxxxx`). Validates string pattern.
  - **State 5 (`ORDER_DESC` / Screenshot):** Requests product description or receipt screenshot. Accepts photo uploads (`ref_handle_screenshot_upload`).
  - **State 6 (`ORDER_CONFIRM`):** Renders itemized Order Confirmation Summary:
    - Package Name, Product ID, Order ID.
    - Category exchange rate and calculated reward amount in BDT.
    - User clicks `✅ Confirm & Submit` (`confirm_submit_order`) or `❌ Cancel` (`cancel_conv`).
- **Backend Service:** `OrderService.submit_order`.
- **Database Collections:** `orders`, `balances`, `ledger_transactions`.
- **Verification Trigger:** If package is owned and token is supplied, instantly triggers `GooglePlayService.verify_product_purchase`.
- **Outcomes:**
  - **Auto-Verified:** Immediate credit of reward to user wallet; order marked `APPROVED` / `GOOGLE_API_CONFIRMED` / `CREDITED`.
  - **Inconclusive / Skipped Token:** Stored in `PENDING_REVIEW` / `NOT_CHECKED` for administrative inspection.
  - **Duplicate Detected:** Rejected immediately with order collision reference.
  - **Purchase Expired (> 30 days):** Automatically marked `REJECTED` / `ORDER_EXPIRED`.

---

### Feature 3: Available Balance Withdrawal (`💳 Withdraw`)
- **Purpose:** Allows users to withdraw their available earnings to local payment channels or cryptocurrency.
- **Access:** Persistent menu button `💳 Withdraw` or inline callback `menu:withdraw`.
- **ConversationHandler Flow:** `start_withdrawal` (`app/handlers/user_handlers.py`).
  - **State 1 (`WITHDRAW_METHOD`):** Displays supported payment methods:
    1. `bKash` (বিকাশ)
    2. `Nagad` (নগদ)
    3. `Binance` (USDT - Rate: 129 BDT / USDT)
    4. `CellFin` (Islami Bank Bangladesh Limited)
    5. `Bank Transfer` (Direct Bank Deposit)
  - **State 2 (`WITHDRAW_WALLET`):** Prompts for recipient wallet number, Binance UID, or bank account credentials. Validates Bangladeshi 11-digit mobile format for bKash/Nagad/CellFin.
  - **State 3 (`WITHDRAW_AMOUNT`):** System applies **Full Available Balance Withdrawal** policy. If balance is below minimum (৳50.00 BDT), transaction is aborted.
  - **State 4 (`WITHDRAW_CONFIRM`):** Prompts user with final summary. Features **In-Flight Lock** (`withdraw_in_flight`) to prevent duplicate double-click submissions.
- **Backend Services:** `PayoutService.request_payout`, `DoubleEntryLedgerEngine`.
- **Financial Rule:** Immediately moves balance from `Liability:UserBalance:{uid}` to `Liability:PendingPayouts:{uid}`.
- **Concurrency Protection:** Handled via Firestore 4-attempt exponential backoff retry loop with randomized jitter.

---

### Feature 4: User Profile & Financial Overview (`👤 My Profile`)
- **Purpose:** Comprehensive financial dashboard for end users.
- **Access:** Persistent button `👤 My Profile` or `/menu`.
- **Backend Function:** `UserService.get_user_profile_summary`.
- **Displayed Metrics:**
  - **User Identity:** Telegram ID, Username, Registration Date.
  - **Account Status:** `ACTIVE`, `TRUSTED`, or `SUSPENDED`.
  - **Available Balance:** Real-time BDT balance eligible for withdrawal.
  - **Pending Balance:** Funds locked in pending order reviews.
  - **Total Earned / Total Withdrawn:** Cumulative lifetime earnings and completed disbursements.
  - **Configured Payment Rails:** Default withdrawal method and masked destination number.
- **Action Buttons:** `[ 💳 Withdraw Balance ]`, `[ 📋 My All Orders ]`, `[ 📜 Transaction History ]`, `[ ⚙️ Payment Methods ]`.

---

### Feature 5: Order History & Signed PDF Statement (`📋 Orders`)
- **Purpose:** Provides users with full visibility of their submitted orders and exports downloadable, high-fidelity PDF statements.
- **Access:** Persistent menu button `📋 Orders` or inline button `menu:history`.
- **Backend Service:** `PdfService.generate_all_orders_pdf`, `app/handlers/user_handlers.py`.
- **Behavioral Scenarios:**
  1. **Zero Orders Submitted:** Displays `ℹ️ You haven't submitted any orders yet.`.
  2. **Active / Approved / Pending History:** Generates `All_Orders_{user.id}.pdf` containing tabular transaction history, status badges, and payout details.
  3. **100% Rejected Submissions (Specialized Fallback):** If all user orders were rejected by automated API verification, delivers `All_Orders_Rejected_{user.id}.pdf` with caption:
     `❌ All your (X total) submitted orders were rejected. Details attached below:`
     allowing users to inspect precise rejection notes (e.g. `GOOGLE_API_FAILED`, `PURCHASE_BEFORE_COMMON_START`).

---

### Feature 6: Payment Methods Configuration (`⚙️ Payment Method`)
- **Purpose:** Enables users to save, modify, and switch their primary payout destinations.
- **Access:** Persistent button `⚙️ Payment Method` or profile inline buttons.
- **Supported Methods:** `bKash`, `Nagad`, `Binance`, `CellFin`, `Bank Transfer`.
- **Data Model:** Stored in `users.preferred_withdrawal_method` and individual `payment_methods` collection documents.
- **Masking:** Account numbers are displayed with privacy masking (e.g., `017***5678`).

---

### Feature 7: Help, Tutorial & Support System (`ℹ️ Help & Support`)
- **Purpose:** Sells assistance, video guides, FAQs, and ticket submission.
- **Access:** Persistent button `ℹ️ Help & Support` or `/help`.
- **Features:**
  - **Tutorial Video:** Direct links/videos showing how to extract Google Play Order IDs and Purchase Tokens.
  - **Contact Admin / Support Ticket:** Users can open interactive support tickets stored in `support_records`.
  - **Order Dispute:** Direct option to dispute a rejected order, moving status to `UNDER_INVESTIGATION`.

---

## 3. Telegram Interaction State Machine

```mermaid
stateDiagram-v2
    [*] --> Idle: User enters /start or /menu
    
    Idle --> OrderSubmission: ➕ Submit Order
    OrderSubmission --> OrderPackage: Prompt Package
    OrderPackage --> OrderSku: Receive/Skip Package
    OrderSku --> OrderToken: Receive/Skip SKU
    OrderToken --> OrderId: Receive/Skip Token
    OrderId --> OrderEvidence: Validate GPA.xxxx
    OrderEvidence --> OrderConfirm: Screenshot/Desc
    OrderConfirm --> Idle: Cancel or Confirm
    
    Idle --> WithdrawalFlow: 💳 Withdraw
    WithdrawalFlow --> SelectMethod: Pick Payment Rail
    SelectMethod --> InputWallet: Enter Account
    InputWallet --> ConfirmWithdraw: Check Min ৳50 & Avail Bal
    ConfirmWithdraw --> Idle: Atomic Reserve & Enqueue
```
