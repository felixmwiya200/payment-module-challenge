# Institutional Standard Operating Procedure (SOP): FBR Payment, Grant Ledger, & Failure Recovery

## 1. Roles and Segregation of Duties

* **Researcher / Maker (`RESEARCHER` / `MAKER`):** Validates the Facility Booking Record (FBR), submits online checkout, bank instrument references (`NEFT_RTGS`, `DEMAND_DRAFT`, `PURCHASE_ORDER`, `CREDIT_NOTE`), or institutional `grant_code` debits.
* **Checker (`CHECKER`):** Independent finance officer who verifies bank settlement or project grant sanction before final approval. Must hold a user ID strictly distinct from `maker_id` (enforced in both Python state transitions and PostgreSQL `chk_maker_checker_distinct`).
* **Admin (`ADMIN`):** Executes batch reconciliation, monitors circuit breakers and dead-letter exceptions, replays failed outbox events, and authorizes post-settlement refunds.

## 2. Pre-Initiation FBR Validation Gate

Before accepting any payment attempt (`POST /api/v1/fbr/ingest` or `IStemSandboxClient.fetch_fbr`), the middleware rejects invalid records:

1. `fbr_stage` must be payable (`PENDING`, `SLOT_ALLOCATED`, or `EXECUTED`; `REJECTED` and `CANCELLED` are blocked).
2. `invoice_info` must be `REGULAR` or `PROVISIONAL`, and `gst_type` must be `INTRASTATE` (CGST + SGST only) or `INTERSTATE` (IGST only).
3. All monetary fields must be non-negative `Decimal` values matching `cgst_amount + sgst_amount + igst_amount == gst_amount` (when component fields are supplied) and `base_amount + gst_amount == total_payable`.

## 3. Payment Modes & Idempotency Rules

1. **Idempotent Initiation (`POST /api/v1/payments/initiate`):** Every initiation requires a unique `idempotency_key`. Repeating the exact same `fbr_number`, `payment_mode`, `payment_method`, and `adapter_name` returns the stored transaction without double-charging. Reusing an existing `idempotency_key` with altered parameters fails with an explicit conflict error.
2. **Online Gateway (`GATEWAY`):** Creates a `PENDING_GATEWAY` order and awaits a signed server-to-server webhook (`POST /api/v1/webhooks/{adapter_name}`) or scheduled `check_status` reconciliation. Browser redirect parameters are never treated as payment confirmation.
3. **Zero Payment (`ZERO_PAYMENT`):** Immediately marks `0.00 INR` bookings as `SUCCESS` and dispatches the I-STEM confirmation callback.
4. **Offline Bank (`OFFLINE`):** Logs the UTR, DD, PO, or Credit Note reference in `PENDING_VERIFICATION` and sends `stat_pmt=PENDING_VERIFICATION` to I-STEM.

## 4. Grant Ledger Semantic Locking & Compensation Workflow

1. **Atomic Debit (`GrantLedgerAdapter.debit_grant`):** Inside a single database transaction, locks the target `grant_ledgers` row with `SELECT ... FOR UPDATE`, confirms `is_active = TRUE` and `available_balance >= total_payable` (enforced by `CHECK (available_balance >= 0)`), deducts the payable amount, and sets status to `PENDING_VERIFICATION` (mapped externally to I-STEM `OFFLINE` / `CREDIT_NOTE`).
2. **Checker Review (`GET /api/v1/offline/pending`):** The Checker inspects `fund_ref_no`, `grant_code`, and `amount_paid` against departmental sanction records.
3. **Approval (`POST /api/v1/offline/{transaction_id}/verify`, `approved=true`):** Transitions the transaction to `SUCCESS`, records `checker_id` and `verified_at`, writes an append-only `audit_logs` entry, and dispatches `stat_pmt=SUCCESS` as `application/x-www-form-urlencoded` form fields to I-STEM.
4. **Rejection Compensation (`approved=false`):** Transitions the transaction to `FAILED`, dispatches `stat_pmt=FAILED` to I-STEM, and atomically credits `amount_paid` back to `grant_ledgers.available_balance` inside the same database transaction.
5. **Post-Settlement Refund (`POST /api/v1/transactions/{transaction_id}/refund`, `ADMIN`):** Only `SUCCESS` transactions may transition to `REVERSED`. Grant refunds restore `available_balance` on the same row-locked connection to prevent deadlocks.

## 5. Failure Recovery, Circuit Breakers, & Escalation

1. **I-STEM API Outages (`istem_save_payment` / `istem_callback`):** Both outbound I-STEM calls are guarded by 3-state circuit breakers (`CLOSED` -> `OPEN` -> `HALF_OPEN`). Business validation failures (`ValueError`) do not trip infrastructure breakers.
2. **Preserved Local State:** If `POST /api/payments/save-payment-details` or `POST /api/payments/callback` fails after local commit, the transaction and any grant debit remain intact with `istem_synced = FALSE` and the failure recorded in `failure_reason`.
3. **Retry & Dead-Letter Escalation:** Run `POST /api/v1/reconcile` (`ADMIN`) to poll `PENDING_GATEWAY` orders (including late authorizations) and retry unsynced callbacks below `MAX_ISTEM_SYNC_ATTEMPTS`. Inspect `GET /api/v1/reconcile/exceptions` and `GET /api/v1/resilience/circuits` to triage items that exceed retry thresholds.

## 6. Security & Data Governance

* Use synthetic FBR records and sandbox credentials only during development, testing, and demonstrations.
* Never commit `.env` secrets, live gateway keys (`rzp_live_`, `sk_live_`), real GSTINs, or confidential institutional financial records.
