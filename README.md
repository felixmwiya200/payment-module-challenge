# I-STEM Reusable Payment Integration Module

Decoupled, adapter-driven payment middleware connecting institutional payment workflows with **I-STEM Facility Booking Records (FBR)** under **I-STEM Sandbox API & FBR Schema Reference v1.0**.

## Core Capabilities

* **Multi-Mode Payment Engine:** Supports `GATEWAY` (online checkout + HMAC webhooks), `OFFLINE` (`NEFT_RTGS`, `DEMAND_DRAFT`, `PURCHASE_ORDER`, `CREDIT_NOTE`), institutional project grant/wallet ledgers, and `ZERO_PAYMENT` bookings.
* **I-STEM v1.0 Protocol Compliance:** Authenticates via `POST /auth/token` with `Token: <jwt>` header (auto-refresh on 401), registers initiations at `POST /api/payments/save-payment-details`, and sends `application/x-www-form-urlencoded` status callbacks to `POST /api/payments/callback`.
* **Maker-Checker Controls:** Enforces dual-custody approval (`checker_id != maker_id`) in both Python state transitions and PostgreSQL constraints before offline/grant payments reach `SUCCESS`.
* **Financial & Security Controls:** Uses `Decimal` / `NUMERIC(12, 2)`, idempotency keys, HMAC-SHA256 webhook checks, replay-window timestamp guards, RBAC headers, and append-only `audit_logs`.

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up --build -d
curl http://localhost:8000/health
```

## License

GNU General Public License v3.0 (`LICENSE`).
