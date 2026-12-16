# I-STEM Reusable Payment Integration Module

Decoupled, adapter-driven payment middleware connecting institutional payment workflows with **I-STEM Facility Booking Records (FBR)** under **I-STEM Sandbox API & FBR Schema Reference v1.0**.

## Core Capabilities

* **Multi-Mode Payment Engine:** Supports `GATEWAY` (configurable HTTP gateway APIs plus HMAC webhooks), `OFFLINE` (`NEFT_RTGS`, `DEMAND_DRAFT`, `PURCHASE_ORDER`, and `CREDIT_NOTE`), institutional project grant ledgers (mapped to `OFFLINE / CREDIT_NOTE` with atomic balance debit and rejection credit reversal), and `ZERO_PAYMENT` bookings.
* **I-STEM v1.0 Protocol Compliance:** Authenticates via `POST /auth/token` with `Token: <jwt>` header (auto-refresh on 401), fetches and validates FBR records, registers initiations at `POST /api/payments/save-payment-details`, and sends `application/x-www-form-urlencoded` status callbacks to `POST /api/payments/callback`.
* **Maker-Checker Controls:** Enforces dual-custody approval (`checker_id != maker_id`) in both Python state transitions and PostgreSQL constraints before offline or grant payments reach `SUCCESS`.
* **Query, Audit, & Reconciliation:** Exposes `GET` lookup endpoints for FBR status, transactions, append-only `audit_logs`, and reconciliation exceptions, alongside manual and periodic background reconciliation capped by `MAX_ISTEM_SYNC_ATTEMPTS`.
* **Financial & Security Controls:** Uses `Decimal` / `NUMERIC(12, 2)`, idempotency keys, HMAC-SHA256 webhook verification, timestamp replay-window guards, and configurable caller authentication (`headers`, `api_key`, or `hmac_token`).

## Quick Start

### 1. Zero-Database Sandbox Demo & Localhost UI

Run the self-contained ASGI and mock I-STEM demonstration without PostgreSQL or Docker:

```bash
pip install -e ".[dev]"
python scripts/sandbox_demo.py          # scripted CLI walkthrough
python scripts/sandbox_demo.py --serve  # interactive UI at http://127.0.0.1:8000/ui and /docs
```

### 2. Full Stack with Docker Compose

```bash
cp .env.example .env
docker compose up --build -d
curl http://localhost:8000/health
```

## Environment Variables

All runtime settings are loaded from environment variables or `.env` (see `.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | `sandbox` | Loads `config/<APP_ENV>.yaml` adapter settings (`sandbox` or `production`). |
| `DATABASE_URL` | `postgresql://istem_user:istem_pass@localhost:5432/istem_payments` | Primary PostgreSQL DSN used by the FastAPI service. |
| `ISTEM_BASE_URL` | `https://sandbox-api.istem.gov.in` | Base URL for the I-STEM Sandbox or production API. |
| `ISTEM_API_USERNAME` | `sandbox_user` | I-STEM API username for `POST /auth/token`. |
| `ISTEM_API_PASSWORD` | `sandbox_pass` | I-STEM API password for `POST /auth/token`. |
| `ISTEM_DRY_RUN` | `true` | When `true`, skips live outbound I-STEM HTTP calls and marks sync state locally. |
| `GATEWAY_WEBHOOK_SECRET` | `sandbox_hmac_secret_key` | Shared secret used to verify `X-Signature` HMAC-SHA256 gateway webhooks. |
| `GATEWAY_API_BASE_URL` | `""` | Optional external gateway HTTP API base URL; empty uses built-in sandbox mode. |
| `GATEWAY_API_KEY` | `""` | Optional gateway API key for Bearer or Basic authentication. |
| `GATEWAY_API_SECRET` | `""` | Optional gateway API secret paired with `GATEWAY_API_KEY`. |
| `REPLAY_WINDOW_SECONDS` | `300` | Maximum allowed clock skew in seconds for webhook `X-Timestamp` headers. |
| `AUTH_MODE` | `headers` | Caller authentication mode: `headers`, `api_key` (`X-API-Key`), or `hmac_token`. |
| `AUTH_HMAC_SECRET` | `""` | HMAC secret used when `AUTH_MODE=hmac_token`. |
| `API_KEYS_JSON` | `{}` | JSON map of SHA-256 key digests to `{"actor_id", "role"}` when `AUTH_MODE=api_key`. |
| `RECONCILIATION_INTERVAL_SECONDS` | `0` | Periodic background reconciliation interval in seconds (`0` disables background polling). |
| `MAX_ISTEM_SYNC_ATTEMPTS` | `10` | Maximum callback retry attempts before a transaction is flagged in exceptions. |
| `TEST_DATABASE_URL` | unset | Dedicated PostgreSQL database DSN initialized from `db/schema.sql` for integration tests. |

## Testing & Continuous Integration

* **Windows PowerShell (unit + optional PostgreSQL integration tests):**

```powershell
.\scripts\test_all.ps1
```

* **Direct pytest run with coverage:**

```bash
pytest -v --cov=app --cov-report=term-missing
```

GitHub Actions (`.github/workflows/ci.yml`) provisions `postgres:16`, initializes `istem_payments_test` from `db/schema.sql`, sets `TEST_DATABASE_URL`, and runs the full test set on `feat/team-payment-module`.

## Documentation

* [System Architecture](docs/architecture.md)
* [API Documentation](docs/api_documentation.md)
* [Installation Guide](docs/installation_guide.md)
* [Institutional SOP](docs/institutional_sop.md)
* [Sandbox Demo Walkthrough](docs/demo_walkthrough.md)

## License

GNU General Public License v3.0 (`LICENSE`).
