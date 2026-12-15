-- db/schema.sql
-- Canonical relational schema for I-STEM Payment Integration Module

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TYPE payment_mode_enum AS ENUM (
    'ONLINE_GATEWAY',
    'GRANT_LEDGER',
    'OFFLINE_BANK'
);

CREATE TYPE txn_status_enum AS ENUM (
    'FETCHED',
    'INITIATED',
    'PENDING_GATEWAY',
    'PENDING_CHECKER',
    'SUCCESS',
    'FAILED',
    'REVERSED'
);

CREATE TABLE fbr_records (
    fbr_id              VARCHAR(64) PRIMARY KEY,
    institution_code    VARCHAR(64) NOT NULL,
    researcher_id       VARCHAR(64) NOT NULL,
    facility_name       VARCHAR(255) NOT NULL,
    payable_amount      NUMERIC(12, 2) NOT NULL CHECK (payable_amount > 0),
    currency            VARCHAR(3) NOT NULL DEFAULT 'INR',
    istem_fbr_status    VARCHAR(32) NOT NULL,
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
    fbr_id                  VARCHAR(64) NOT NULL REFERENCES fbr_records(fbr_id),
    idempotency_key         VARCHAR(128) UNIQUE NOT NULL,
    payment_mode            payment_mode_enum NOT NULL,
    adapter_name            VARCHAR(64) NOT NULL,
    amount                  NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    currency                VARCHAR(3) NOT NULL DEFAULT 'INR',
    status                  txn_status_enum NOT NULL DEFAULT 'INITIATED',
    gateway_order_id        VARCHAR(128),
    external_txn_ref        VARCHAR(128),
    grant_code              VARCHAR(64) REFERENCES grant_ledgers(grant_code),
    offline_instrument      VARCHAR(32),
    utr_or_receipt_no       VARCHAR(128),
    maker_id                VARCHAR(64),
    checker_id              VARCHAR(64),
    checker_remarks         TEXT,
    verified_at             TIMESTAMPTZ,
    istem_synced            BOOLEAN NOT NULL DEFAULT FALSE,
    istem_sync_attempts     INTEGER NOT NULL DEFAULT 0,
    istem_last_sync_at      TIMESTAMPTZ,
    failure_reason          TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_maker_checker_distinct CHECK (
        checker_id IS NULL OR maker_id IS NULL OR checker_id <> maker_id
    )
);

CREATE INDEX idx_transactions_fbr_id ON transactions(fbr_id);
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
    fbr_id              VARCHAR(64) NOT NULL,
    previous_status     txn_status_enum,
    new_status          txn_status_enum NOT NULL,
    actor_role          VARCHAR(32) NOT NULL,
    actor_id            VARCHAR(64) NOT NULL,
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_audit_logs_txn_id ON audit_logs(transaction_id);
