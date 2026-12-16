-- db/schema.sql
-- PostgreSQL schema aligned with I-STEM Sandbox API & FBR Schema v1.0

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TYPE payment_mode_enum AS ENUM (
    'GATEWAY',
    'OFFLINE',
    'ZERO_PAYMENT'
);

CREATE TYPE offline_method_enum AS ENUM (
    'NEFT_RTGS',
    'DEMAND_DRAFT',
    'PURCHASE_ORDER',
    'CREDIT_NOTE'
);

CREATE TYPE txn_status_enum AS ENUM (
    'FETCHED',
    'INITIATED',
    'PENDING_GATEWAY',
    'PENDING_VERIFICATION',
    'SUCCESS',
    'FAILED',
    'CANCELLED',
    'REVERSED'
);

CREATE TABLE fbr_records (
    fbr_number          VARCHAR(32) PRIMARY KEY,
    request_id          BIGINT NOT NULL,
    bkg_confirmation_id BIGINT NOT NULL,
    cust_inst_id        INTEGER NOT NULL,
    equip_id            INTEGER NOT NULL,
    res_usr_id          INTEGER NOT NULL,
    user_cat            VARCHAR(64) NOT NULL,
    fbr_stage           VARCHAR(32) NOT NULL,
    invoice_info        VARCHAR(32) NOT NULL DEFAULT 'REGULAR',
    user_gstin          VARCHAR(32) NOT NULL DEFAULT '',
    base_amount         NUMERIC(12, 2) NOT NULL CHECK (base_amount >= 0),
    gst_type            VARCHAR(16) NOT NULL,
    gst_amount          NUMERIC(12, 2) NOT NULL CHECK (gst_amount >= 0),
    tds_amount          NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
    total_payable       NUMERIC(12, 2) NOT NULL CHECK (total_payable >= 0),
    raw_payload         JSONB NOT NULL,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE grant_ledgers (
    ledger_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    grant_code          VARCHAR(64) UNIQUE NOT NULL,
    pi_name             VARCHAR(128) NOT NULL,
    department          VARCHAR(128) NOT NULL,
    available_balance   NUMERIC(12, 2) NOT NULL CHECK (available_balance >= 0),
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE transactions (
    transaction_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trans_ref_id            VARCHAR(64) UNIQUE NOT NULL,
    fbr_number              VARCHAR(32) NOT NULL REFERENCES fbr_records(fbr_number),
    booking_ref             VARCHAR(64) NOT NULL,
    idempotency_key         VARCHAR(128) UNIQUE NOT NULL,
    payment_mode            payment_mode_enum NOT NULL,
    payment_method          offline_method_enum,
    adapter_name            VARCHAR(64) NOT NULL,
    amount_paid             NUMERIC(12, 2) NOT NULL CHECK (amount_paid >= 0),
    currency                VARCHAR(3) NOT NULL DEFAULT 'INR',
    status                  txn_status_enum NOT NULL DEFAULT 'INITIATED',

    -- Gateway / Bank / Grant references
    gateway_order_id        VARCHAR(128),
    fund_ref_no             VARCHAR(128),
    grant_code              VARCHAR(64) REFERENCES grant_ledgers(grant_code),
    inv_number              VARCHAR(64),
    remarks                 TEXT,

    -- Maker-Checker verification fields
    maker_id                VARCHAR(64),
    checker_id              VARCHAR(64),
    status_updated_by       VARCHAR(64) NOT NULL DEFAULT 'system',
    transaction_date        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    verified_at             TIMESTAMPTZ,

    -- I-STEM Callback synchronization tracking
    istem_synced            BOOLEAN NOT NULL DEFAULT FALSE,
    istem_sync_attempts     INTEGER NOT NULL DEFAULT 0,
    istem_last_sync_at      TIMESTAMPTZ,
    failure_reason          TEXT,

    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_offline_method_required CHECK (
        payment_mode <> 'OFFLINE' OR payment_method IS NOT NULL
    ),
    CONSTRAINT chk_maker_checker_distinct CHECK (
        checker_id IS NULL OR maker_id IS NULL OR checker_id <> maker_id
    )
);

CREATE INDEX idx_transactions_fbr_number ON transactions(fbr_number);
CREATE INDEX idx_transactions_status ON transactions(status);
CREATE INDEX idx_transactions_unsynced ON transactions(istem_synced) WHERE istem_synced = FALSE;

CREATE TABLE processed_events (
    event_id            VARCHAR(128) PRIMARY KEY,
    source              VARCHAR(64) NOT NULL,
    event_timestamp     TIMESTAMPTZ NOT NULL,
    processed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE audit_logs (
    log_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    transaction_id      UUID NOT NULL REFERENCES transactions(transaction_id),
    fbr_number          VARCHAR(32) NOT NULL,
    previous_status     txn_status_enum,
    new_status          txn_status_enum NOT NULL,
    actor_role          VARCHAR(32) NOT NULL,
    actor_id            VARCHAR(64) NOT NULL,
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_audit_logs_txn_id ON audit_logs(transaction_id);

CREATE TABLE IF NOT EXISTS ledger_entries (
    entry_id UUID PRIMARY KEY,
    transaction_id UUID NOT NULL REFERENCES transactions(transaction_id),
    fbr_number VARCHAR(64) NOT NULL,
    account VARCHAR(64) NOT NULL,
    side VARCHAR(8) NOT NULL CHECK (side IN ('DEBIT', 'CREDIT')),
    amount NUMERIC(14, 2) NOT NULL CHECK (amount >= 0),
    currency VARCHAR(8) NOT NULL DEFAULT 'INR',
    narration TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ledger_entries_txn ON ledger_entries(transaction_id);
CREATE INDEX IF NOT EXISTS idx_ledger_entries_fbr ON ledger_entries(fbr_number);

CREATE TABLE IF NOT EXISTS outbox_events (
    outbox_id UUID PRIMARY KEY,
    transaction_id UUID NOT NULL,
    fbr_number VARCHAR(64) NOT NULL,
    event_type VARCHAR(64) NOT NULL DEFAULT 'ISTEM_PAYMENT_CALLBACK',
    payload JSONB NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'DELIVERED', 'DEAD_LETTER')),
    attempt_count INT NOT NULL DEFAULT 0,
    max_attempts INT NOT NULL DEFAULT 8,
    next_retry_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_error TEXT,
    delivered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_outbox_pending_due
    ON outbox_events (status, next_retry_at)
    WHERE status = 'PENDING';
