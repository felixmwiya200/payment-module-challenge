# AGENTS.md — I-STEM Payment Integration Module (Spec v1.0 Aligned)

## 1. Mission & Non-Negotiable Constraints
Reusable payment integration middleware connecting institutional payment workflows with I-STEM Facility Booking Records (FBR) under **GPL-3.0**.
- **Synthetic Data Only:** NEVER commit real credentials, JWTs, GSTINs, bank details, or live FBR records.
- **Zero Hardcoded Secrets:** Load `ISTEM_API_USERNAME`, `ISTEM_API_PASSWORD`, `ISTEM_BASE_URL`, webhook secrets, and DB URLs strictly from environment variables.
- **Preserve Upstream Files:** Do NOT modify or delete `LICENSE` (GPL-3.0), `CONTRIBUTING.md`, or `.github/`.
- **Financial Precision:** Use `Decimal` in Python and `NUMERIC(12, 2)` in PostgreSQL. NEVER use `float`.

## 2. Official I-STEM Sandbox API v1.0 Wire Rules (`specs/istem_fbr_schema.json`)
- **Authentication:** Obtain JWT via `POST /auth/token` (`username`, `password`) and pass it in HTTP header `Token: <jwt>`.
- **Payment Initiation (`POST /api/payments/save-payment-details`):**
  - `payment_mode`: `GATEWAY` | `OFFLINE` | `ZERO_PAYMENT`
  - `payment_method` (required when `payment_mode == OFFLINE`): `NEFT_RTGS` | `DEMAND_DRAFT` | `PURCHASE_ORDER` | `CREDIT_NOTE`
  - Institutional Grant/Wallet debits map externally to `payment_mode="OFFLINE"`, `payment_method="CREDIT_NOTE"` (or `"PURCHASE_ORDER"`).
- **Outbound Status Callback (`POST /api/payments/callback`):**
  - MUST be sent as **POST form fields** (`application/x-www-form-urlencoded`), NOT JSON.
  - Required fields: `trans_ref_id`, `stat_pmt`, `amount_paid`, `currency`, `booking_ref` (= `str(request_id)`), `callback_time`, `status_updated_by`, `status_updated_at`, `transaction_date`, `fund_ref_no`, `fbr_number`. Optional: `inv_number`, `remarks`.
  - Allowed `stat_pmt` values: `SUCCESS` | `FAILED` | `PENDING_VERIFICATION` | `CANCELLED`.
  - Timestamp format: `%Y-%m-%d %H:%M:%S`.

## 3. Team Ownership & File Boundaries
- **Felix (`felixmwiya200`):** `app/core/*`, `app/istem_client/*`, `app/adapters/grant_ledger.py`, `docs/architecture.md`, `docs/institutional_sop.md`
- **Hitesh (`T-HITESH-CHOW`):** `app/security/*`, `app/reconciliation/*`, `tests/*`, `Dockerfile`, `docker-compose.yml`, `docs/api_documentation.md`, `docs/installation_guide.md`
- **Rupam (`mondalrupam535`):** `app/adapters/base.py`, `app/adapters/registry.py`, `app/adapters/online_gateway.py`, `app/adapters/offline_bank.py`, `app/ui/*`

## 4. Internal State Machine & Maker-Checker Invariant
- Internal `TransactionStatus`: `FETCHED`, `INITIATED`, `PENDING_GATEWAY`, `PENDING_VERIFICATION`, `SUCCESS`, `FAILED`, `CANCELLED`, `REVERSED`.
- Any `OFFLINE` payment (`NEFT_RTGS`, `DEMAND_DRAFT`, `PURCHASE_ORDER`, `CREDIT_NOTE`) MUST pass through `PENDING_VERIFICATION` with `checker_id != maker_id` before transitioning to `SUCCESS` or pushing `stat_pmt="SUCCESS"` to I-STEM.

## 5. Database Parity, GST Mapping, & Reference File Hygiene
- **Cast `asyncpg.Record` Before `.get()`:** Always convert fetched database rows with `dict(row)` before calling `.get(...)` so live PostgreSQL `asyncpg.Record` objects never fail silently where test stubs return `dict`.
- **Verify SQL Against `db/schema.sql`:** Confirm exact table column names, primary keys, and JSONB metadata fields against `db/schema.sql` (`audit_logs` uses `previous_status`/`new_status`/`metadata`; `transactions` uses `fund_ref_no`; `ledger_entries.entry_id` requires a distinct `uuid4()` per posting row).
- **GST Enum Parity:** Treat both `IGST` and `INTERSTATE` identically when splitting taxes across ledger postings and receipt breakdowns.
- **Keep Real Institutional Files Out of Git:** Never stage or commit downloaded portal PDFs, HTML snapshots, bank numbers, GSTINs, or screenshots containing real user or institution data (`docs/37777 (20)/`, `docs/40385/`, `I-stem website/`). Mirror UI patterns using synthetic values only.
