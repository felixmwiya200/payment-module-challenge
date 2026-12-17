# System Architecture & Protocol Design

## 1. Component Overview

```mermaid
flowchart LR
    ISTEM[I-STEM Sandbox API v1.0] <-->|Token JWT + JSON / Form POST| CLIENT[IStemSandboxClient]
    CLIENT <--> ORCH[PaymentOrchestrator]
    API[FastAPI REST + UI + SSE] --> SEC[RBAC + ReplayGuard + HMAC + Guards]
    SEC --> ORCH
    ORCH --> SM[Finite State Machine]
    ORCH --> REPO[TransactionRepository]
    ORCH --> LEDGER[FinancialLedgerService]
    ORCH --> OUTBOX[TransactionalOutboxService]
    ORCH --> CB[CircuitBreakerRegistry]
    ORCH --> REG[AdapterRegistry]
    REG --> GW[OnlineGatewayAdapter]
    REG --> OFF[OfflineBankAdapter]
    REG --> GRT[GrantLedgerAdapter]
    REPO <--> DB[(PostgreSQL 16)]
    LEDGER <--> DB
    OUTBOX <--> DB
    REC[ReconciliationWorker + SettlementEngine] <--> DB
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
    Adp-->>Orch: PENDING_GATEWAY (with UPI QR intent) or PENDING_VERIFICATION
    Orch->>ISTEM: POST /auth/token -> POST /api/payments/save-payment-details
    Orch->>ISTEM: POST /api/payments/callback (form-urlencoded, stat_pmt=PENDING_VERIFICATION)
    alt Online Gateway Webhook
        Adp->>API: POST /api/v1/webhooks/online_gateway (Single-Pass HMAC + Timestamp)
        API->>Orch: Verify signature & transition to SUCCESS
    else Offline Bank / Grant Ledger
        Chk->>API: POST /api/v1/offline/{id}/verify (checker_id != maker_id)
        API->>Orch: Approve (SUCCESS) or Reject (FAILED + credit grant_ledgers)
    end
    Orch->>DB: Update transactions, write ledger_entries, queue outbox_events, append audit_logs
    Orch->>ISTEM: POST /api/payments/callback (form-urlencoded, stat_pmt=SUCCESS)
```

## 3. Core Architectural Guarantees

* **Maker-Checker Gate:** `OFFLINE` transactions cannot enter `SUCCESS` unless `current == PENDING_VERIFICATION` and `checker_verified=True` with `checker_id != maker_id`. Rejecting a `grant_ledger` transaction executes backward Saga compensation, restoring `grant_ledgers.available_balance` inside the same database transaction.
* **Idempotency Parameter Fingerprinting:** `PaymentOrchestrator.initiate_payment` rejects `idempotency_key` reuse when `fbr_number`, `payment_mode`, `payment_method`, or `adapter_name` differs from the recorded transaction.
* **Exact Arithmetic & Double-Entry Accounting:** All currency columns use `NUMERIC(12, 2)` in PostgreSQL and `Decimal` in Python. `FinancialLedgerService` posts balanced debit/credit rows inside the same ACID database transaction as payment settlement and refund reversal, enforcing `(transaction_id, reversal)` idempotency with unique `uuid4()` entry keys, routing both `IGST` and I-STEM `INTERSTATE` FBRs to `IGST_PAYABLE` (`INTRASTATE` to `CGST_PAYABLE` and `SGST_PAYABLE`), and exposing `/api/v1/ledger/trial-balance`.
* **Transactional Outbox & Selective Circuit Breakers:** `PaymentOrchestrator` enqueues callback payloads into `outbox_events` atomically on state transitions, updates `outbox_events` on delivery or retry failure via `TransactionRepository`, and pairs this with `TransactionalOutboxService` (`FOR UPDATE SKIP LOCKED` batching, exponential backoff, and dead-letter replay) drained alongside `PENDING_GATEWAY` polling in `ReconciliationWorker.reconcile_all()`. Three-state circuit breakers guard `save-payment-details` and `callback` against transient HTTP failures without tripping on `ValueError` validation errors.
* **Three-Way Settlement & Printable Receipts:** `ThreeWaySettlementEngine` matches gateway settlement CSV uploads and batches against `transactions.fund_ref_no`, `gateway_order_id`, and `fbr_number` with MDR and GST ITC postings, while `ReceiptService` renders JSON and `@media print` HTML GST/TDS receipts hydrated safely from PostgreSQL `audit_logs`, `ledger_entries`, and HMAC-SHA256 QR verification blocks.
* **Immutable Audit:** Every state transition writes an append-only row to `audit_logs` tagged with `X-Correlation-ID`.
