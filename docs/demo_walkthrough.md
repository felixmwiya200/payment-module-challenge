# Sandbox Demonstration Walkthrough

## 1. Zero-Database Localhost Web UI (`--serve`)

Start the interactive localhost console without Docker or PostgreSQL:

```bash
python scripts/sandbox_demo.py --serve
```

Open `http://127.0.0.1:8000` (redirects to `/ui`) for **User Mode (I-STEM Checkout & UPI QR)** or switch to **Maker-Checker & Admin Console**, open `/ui/simulator` for the interactive webhook simulator and live SSE stream, or open `/docs` for Swagger UI (`29` routes).

The server pre-seeds synthetic FBR `9999000123` (`1180.00 INR`) and grant `DST-MAT-2026` (`5000.00 INR`) so you can test:

1. **UPI QR Checkout (User Mode):** Generate a scannable SVG UPI QR code (`upi://pay?pa=istem.sandbox@sbi&...`) and click **Simulate QR Scan Paid (Webhook)** to fire a real HMAC-SHA256 webhook and view the settled I-STEM callback receipt.
2. **Institutional Grant & Offline Maker-Checker:** Initiate a `grant_ledger` or `offline_bank` payment as `maker.042`, verify self-approval is blocked (`403`), then approve or reject as `checker.finance` (rejecting a grant payment restores `DST-MAT-2026` back to `5000.00`).

## 2. Scripted HTTP Demo (`scripts/sandbox_demo.py`)

This demonstration runs the FastAPI ASGI application over `httpx.AsyncClient` paired with an in-memory relational store and an `httpx.MockTransport` stand-in for the I-STEM Sandbox API v1.0:

```bash
python scripts/sandbox_demo.py
```

Recorded run evidence is saved in [sandbox_demo_output.txt](evidence/sandbox_demo_output.txt) and [pytest_output.txt](evidence/pytest_output.txt).

## 3. Live PostgreSQL + Swagger UI Walkthrough

When running via Docker Compose (`docker compose up --build -d`), open `http://localhost:8000/docs` or `http://localhost:8000/ui/simulator` to test:

1. `POST /api/v1/fbr/ingest` with a synthetic FBR v1.0 JSON payload.
2. `POST /api/v1/payments/initiate` for `OFFLINE` (`NEFT_RTGS`) as `X-Actor-Id: maker.042`, `X-Actor-Role: MAKER`.
3. `GET /api/v1/offline/pending` and `POST /api/v1/offline/{transaction_id}/verify` as `X-Actor-Id: checker.finance`, `X-Actor-Role: CHECKER`.
4. `GET /api/v1/transactions/{transaction_id}/audit`, `GET /api/v1/ledger/trial-balance`, and `GET /ui/receipts/{transaction_id}` to inspect the full audit trail, double-entry postings, and printable receipt.
