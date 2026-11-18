-- PlayOrderBot SQLite Database Schema
-- Enforces referential integrity and optimized indexes

PRAGMA foreign_keys = ON;

-- Users table
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER UNIQUE NOT NULL,
    username TEXT,
    first_name TEXT,
    language TEXT DEFAULT 'bn',
    language_selected INTEGER DEFAULT 0,
    account_status TEXT DEFAULT 'ACTIVE', -- ACTIVE, SUSPENDED, TRUSTED
    default_payment_method TEXT,          -- bKash, Nagad, Binance
    default_wallet_number TEXT,
    binance_uid TEXT,
    binance_username TEXT,
    gpc_balance INTEGER DEFAULT 0,
    coupon_balance INTEGER DEFAULT 0,
    refunded_gpc INTEGER DEFAULT 0,
    refunded_coupon INTEGER DEFAULT 0,
    notifications_enabled INTEGER DEFAULT 1,
    referred_by INTEGER,                  -- telegram_id of referrer
    preferred_withdrawal_method TEXT,     -- User's chosen preferred withdrawal method
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Orders table
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_code TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    application_package TEXT,
    developer_reference TEXT,
    order_id_normalized TEXT,
    product_id TEXT,
    purchase_token_hash TEXT,
    product_description TEXT,
    purchase_date TEXT,
    evidence_file_id TEXT,
    receipt_screenshots TEXT,
    declaration_accepted INTEGER DEFAULT 1,
    item_type TEXT DEFAULT 'GPC',
    quantity INTEGER DEFAULT 1,
    list_price REAL,
    total_price REAL,
    rounded_amount REAL,
    category_rate REAL,
    submission_status TEXT DEFAULT 'PENDING_REVIEW', -- PENDING_REVIEW, NEEDS_INFORMATION, APPROVED, REJECTED, DUPLICATE, CANCELLED
    verification_status TEXT DEFAULT 'NOT_CHECKED',  -- NOT_CHECKED, MANUAL_REVIEW, GOOGLE_API_CONFIRMED, GOOGLE_API_FAILED, PURCHASE_PENDING, UNVERIFIABLE
    financial_status TEXT DEFAULT 'NOT_ELIGIBLE',    -- NOT_ELIGIBLE, AWAITING_CREDIT, CREDITED, REVERSED
    reward_amount_minor INTEGER DEFAULT 0,
    reviewed_by INTEGER,                             -- Admin telegram_id
    reviewed_at TIMESTAMP,
    review_note TEXT,
    verification_data TEXT,                          -- Sanitized non-sensitive Google API metadata
    verified_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Append-only Transaction Ledger table
CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_code TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    entry_type TEXT NOT NULL,                        -- ORDER_CREDIT, PAYOUT_RESERVATION, PAYOUT_COMPLETED, PAYOUT_RELEASE, ADMIN_ADJUSTMENT, REVERSAL, REFERRAL_REWARD
    amount_minor INTEGER NOT NULL,                   -- positive for credit, negative for reservation/debit
    currency TEXT DEFAULT 'BDT',
    related_order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
    related_payout_id INTEGER,
    idempotency_key TEXT UNIQUE,
    created_by TEXT NOT NULL,                        -- SYSTEM or Admin telegram_id
    reason TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Payout Requests table
CREATE TABLE IF NOT EXISTS payout_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payout_code TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    amount_minor INTEGER NOT NULL,
    currency TEXT DEFAULT 'BDT',
    payment_method TEXT NOT NULL,                    -- bKash, Nagad
    recipient_wallet TEXT NOT NULL,
    preferred_method TEXT,                           -- User's preferred method at time of withdrawal
    status TEXT DEFAULT 'REQUESTED',                 -- REQUESTED, UNDER_REVIEW, APPROVED, PROCESSING, PAID, REJECTED, CANCELLED
    reviewed_by INTEGER,
    reviewed_at TIMESTAMP,
    payment_reference TEXT,                          -- External bKash/Nagad TrxID
    review_note TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Support Tickets table
CREATE TABLE IF NOT EXISTS support_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_code TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject TEXT,
    message TEXT NOT NULL,
    status TEXT DEFAULT 'OPEN',                      -- OPEN, RESOLVED, CLOSED
    admin_reply TEXT,
    replied_by INTEGER,
    replied_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Disputes table
CREATE TABLE IF NOT EXISTS disputes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dispute_code TEXT UNIQUE NOT NULL,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    status TEXT DEFAULT 'OPEN',                      -- OPEN, UPHELD, REVERSED
    admin_notes TEXT,
    resolved_by INTEGER,
    resolved_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Announcements table
CREATE TABLE IF NOT EXISTS announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    created_by INTEGER NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Audit Logs table
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_telegram_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT,
    details TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Global System Settings table
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_by TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Indexes for high-performance querying
CREATE INDEX IF NOT EXISTS idx_orders_user_id ON orders(user_id);
CREATE INDEX IF NOT EXISTS idx_orders_order_id_norm ON orders(order_id_normalized);
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_token_hash ON orders(purchase_token_hash) WHERE purchase_token_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_orders_product_id ON orders(product_id);
CREATE INDEX IF NOT EXISTS idx_orders_submission_status ON orders(submission_status);
CREATE INDEX IF NOT EXISTS idx_ledger_user_id ON ledger_entries(user_id);
CREATE INDEX IF NOT EXISTS idx_ledger_entry_type ON ledger_entries(entry_type);
CREATE INDEX IF NOT EXISTS idx_payouts_user_id ON payout_requests(user_id);
CREATE INDEX IF NOT EXISTS idx_payouts_status ON payout_requests(status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_payout_per_user ON payout_requests(user_id) WHERE status IN ('REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING');
CREATE INDEX IF NOT EXISTS idx_support_user_id ON support_tickets(user_id);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_logs(actor_telegram_id);

