# Institutional SOP: Offline & Grant Settlement

## 1. Roles

* **Maker (`RESEARCHER` / `MAKER`):** Submits bank instrument references (`NEFT_RTGS`, `DEMAND_DRAFT`, `PURCHASE_ORDER`, `CREDIT_NOTE`) or institutional `grant_code` debits.
* **Checker (`CHECKER`):** Independent finance officer verifying bank credit or grant sanction before approval.
* **Admin (`ADMIN`):** Runs batch reconciliation, inspects exception reports, and executes post-settlement refunds.

## 2. Verification Workflow

1. **Initiation:** Maker calls `POST /api/v1/payments/initiate` (`payment_mode="OFFLINE"`). Grant debits lock and reserve funds in `grant_ledgers`. Status moves to `PENDING_VERIFICATION` and syncs to I-STEM.
2. **Review:** Checker lists pending items via `GET /api/v1/offline/pending` and verifies `fund_ref_no` and `amount_paid` against bank or ledger records.
3. **Decision:** Checker submits `POST /api/v1/offline/{transaction_id}/verify` with `X-Actor-Id` distinct from `maker_id`.
   - Approval (`approved=true`) transitions status to `SUCCESS` and dispatches the `application/x-www-form-urlencoded` callback to I-STEM.
   - Rejection (`approved=false`) transitions status to `FAILED`, dispatches `stat_pmt=FAILED` to I-STEM, and automatically credits any debited `grant_ledgers.available_balance` back inside the same database transaction.
4. **Retry & Exceptions:** Run `POST /api/v1/reconcile` (`X-Actor-Role: ADMIN`) to retry `istem_synced = FALSE` records below `MAX_ISTEM_SYNC_ATTEMPTS`, and check `GET /api/v1/reconcile/exceptions` for items that exceeded the retry limit.
