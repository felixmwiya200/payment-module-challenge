# Sandbox Demonstration Walkthrough

## 1. Zero-Database Localhost Web UI (`--serve`)

Start the interactive localhost console without Docker or PostgreSQL:

```bash
python scripts/sandbox_demo.py --serve
```

Open `http://127.0.0.1:8000/ui` (or `http://127.0.0.1:8000/docs` for Swagger UI). The server pre-seeds synthetic FBR `9999000123` and grant `DST-MAT-2026` (`5000.00 INR`) so you can test FBR ingestion, `OFFLINE` / `grant_ledger` / `GATEWAY` initiation, Maker-Checker approval and rejection, audit trails, and live grant balance updates directly in the browser.

## 2. Scripted HTTP Demo (`scripts/sandbox_demo.py`)

This demonstration runs the real FastAPI ASGI application over `httpx.AsyncClient` paired with an in-memory relational store and an `httpx.MockTransport` stand-in for the I-STEM Sandbox API v1.0.

Run from the repository root:

```bash
python scripts/sandbox_demo.py
```

### Observed Execution Flow

1. **FBR Ingestion (`POST /api/v1/fbr/ingest`):** Validates synthetic FBR `9999000123` (`base_amount=1000.00`, `gst_amount=180.00`, `total_payable=1180.00`) and stores it.
2. **Online Gateway Initiation (`POST /api/v1/payments/initiate`):** Issues a `PENDING_GATEWAY` order (`ORD-...`), registers payment details with I-STEM, and dispatches `stat_pmt=PENDING_VERIFICATION`.
3. **Signed Webhook Settlement (`POST /api/v1/webhooks/online_gateway`):** Verifies `X-Signature` (HMAC-SHA256) and `X-Timestamp` replay bounds, transitions the transaction to `SUCCESS`, and dispatches `stat_pmt=SUCCESS`.
4. **Grant Ledger Initiation (`POST /api/v1/payments/initiate`):** Atomically debits `DST-MAT-2026` from `5000.00` to `3820.00` and enters `PENDING_VERIFICATION`.
5. **Maker-Checker Rejection & Balance Restoration (`POST /api/v1/offline/{transaction_id}/verify`):** Rejects the pending grant transaction (`approved=false`), transitions status to `FAILED`, credits `DST-MAT-2026` back to `5000.00`, and sends `stat_pmt=FAILED` to I-STEM.

Recorded run evidence is saved in [sandbox_demo_output.txt](evidence/sandbox_demo_output.txt) and [pytest_output.txt](evidence/pytest_output.txt).

## 2. Live PostgreSQL + Swagger UI Walkthrough

When running via Docker Compose (`docker compose up --build -d`), open `http://localhost:8000/docs` to test:

1. `POST /api/v1/fbr/ingest` with a synthetic FBR v1.0 JSON payload.
2. `POST /api/v1/payments/initiate` for `OFFLINE` (`NEFT_RTGS`) as `X-Actor-Id: maker.042`, `X-Actor-Role: MAKER`.
3. `GET /api/v1/offline/pending` and `POST /api/v1/offline/{transaction_id}/verify` as `X-Actor-Id: checker.finance`, `X-Actor-Role: CHECKER`.
4. `GET /api/v1/transactions/{transaction_id}/audit` to verify the full state-transition trail.
