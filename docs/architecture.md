# System Architecture & Protocol Design

## 1. Component Overview

```mermaid
flowchart LR
    ISTEM[I-STEM Sandbox API v1.0] <-->|Token JWT + JSON / Form POST| CLIENT[IStemSandboxClient]
    CLIENT <--> ORCH[PaymentOrchestrator]
    API[FastAPI REST Layer] --> SEC[RBAC + ReplayGuard + HMAC]
    SEC --> ORCH
    ORCH --> SM[Finite State Machine]
    ORCH --> REG[Adapter Registry]
    REG --> GW[OnlineGatewayAdapter]
    REG --> OFF[OfflineBankAdapter]
    REG --> GRT[GrantLedgerAdapter]
    ORCH <--> DB[(PostgreSQL 16)]
    REC[ReconciliationWorker] <--> DB
    REC --> ORCH
```

## 2. End-to-End Settlement Sequence

```mermaid
sequenceDiagram
    autonumber
    participant Inst as Researcher / Maker
    participant API as FastAPI Middleware
    participant Orch as PaymentOrchestrator
    participant Adp as Payment Adapter
    participant Chk as Institutional Checker
    participant DB as PostgreSQL
    participant ISTEM as I-STEM Sandbox API

    Inst->>API: POST /api/v1/fbr/ingest (FBR v1.0 JSON)
    API->>Orch: Validate stage & base + GST == total_payable
    Orch->>DB: Upsert fbr_records
    Inst->>API: POST /api/v1/payments/initiate
    API->>Orch: Check idempotency_key & create INITIATED txn
    Orch->>Adp: initiate_payment()
    Adp-->>Orch: PENDING_GATEWAY or PENDING_VERIFICATION
    Orch->>ISTEM: POST /auth/token -> POST /api/payments/save-payment-details
    Orch->>ISTEM: POST /api/payments/callback (form-urlencoded, stat_pmt=PENDING_VERIFICATION)
    alt Online Gateway Webhook
        Adp->>API: POST /api/v1/webhooks/online_gateway (HMAC + Timestamp)
        API->>Orch: Verify signature & transition to SUCCESS
    else Offline Bank / Grant Ledger
        Chk->>API: POST /api/v1/offline/{id}/verify (checker_id != maker_id)
        API->>Orch: Approve & transition to SUCCESS
    end
    Orch->>DB: Update transactions & append audit_logs
    Orch->>ISTEM: POST /api/payments/callback (form-urlencoded, stat_pmt=SUCCESS)
```

## 3. State Machine & Database Controls

* **Maker-Checker Gate:** `OFFLINE` transactions cannot enter `SUCCESS` unless `current == PENDING_VERIFICATION` and `checker_verified=True` with `checker_id != maker_id`.
* **Exact Arithmetic:** All currency columns use `NUMERIC(12, 2)` in PostgreSQL and `Decimal` in Python.
* **Immutable Audit:** Every state transition writes an append-only row to `audit_logs`.
