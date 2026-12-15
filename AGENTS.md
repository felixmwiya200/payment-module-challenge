# AGENTS.md — I-STEM Payment Integration Module

## 1. Mission & Non-Negotiable Constraints
This repository implements a reusable, configurable payment integration middleware connecting institutional payment systems with the **I-STEM Facility Booking Record (FBR)** workflow under **GPL-3.0**.
- **Synthetic Data Only:** NEVER include real institutional keys, bank credentials, PII, or production FBR records in code, tests, logs, or docs.
- **Zero Hardcoded Secrets:** All API keys, webhook secrets, and DB URLs must load via environment variables (`app/config.py`).
- **Preserve Upstream Files:** Do NOT overwrite or delete `LICENSE` (GPL-3.0), `CONTRIBUTING.md`, or `.github/` workflows/templates.
- **Strict I-STEM Schema Adherence:** Outbound status updates and inbound FBR parsing must strictly follow `specs/istem_fbr_schema.json`. Do not invent custom status strings when communicating with I-STEM.
- **Financial Precision:** Always use `Decimal` in Python and `NUMERIC(12, 2)` in PostgreSQL for monetary amounts. NEVER use `float`.

## 2. Team Ownership & File Boundaries
Respect module boundaries to avoid merge conflicts during parallel development:
- **Felix (`felixmwiya200`):** `app/core/*`, `app/istem_client/*`, `app/adapters/grant_ledger.py`, `docs/architecture.md`, `docs/institutional_sop.md`
- **Hitesh (`T-HITESH-CHOW`):** `app/security/*`, `app/reconciliation/*`, `tests/*`, `Dockerfile`, `docker-compose.yml`, `docs/api_documentation.md`, `docs/installation_guide.md`
- **Rupam (`mondalrupam535`):** `app/adapters/base.py`, `app/adapters/registry.py`, `app/adapters/online_gateway.py`, `app/adapters/offline_bank.py`, `app/ui/*`

## 3. Canonical Transaction State Machine
Every transaction in `transactions.status` MUST use one of these exact states:
- `FETCHED`: Validated FBR pulled from I-STEM; payment not yet started.
- `INITIATED`: Payment order or ledger hold created.
- `PENDING_GATEWAY`: Awaiting asynchronous webhook or gateway confirmation (`ONLINE_GATEWAY`).
- `PENDING_CHECKER`: Offline UTR/challan logged by Maker; awaiting Checker approval (`OFFLINE_BANK`).
- `SUCCESS`: Verified settlement; eligible to push final success status to I-STEM.
- `FAILED`: Gateway decline, insufficient grant balance, or Checker rejection.
- `REVERSED`: Post-settlement refund or reversal completed and reconciled.

**Critical Invariant:** An `OFFLINE_BANK` transaction MUST NOT transition to `SUCCESS` or trigger an outbound I-STEM success update without passing through `PENDING_CHECKER` with `checker_id != maker_id`.

## 4. Security & Reliability Standards
- **Idempotency:** Every payment initiation and webhook handler requires a unique `idempotency_key` / `event_id`. Duplicate events must return HTTP 200 with the existing transaction state without re-debiting funds.
- **Replay Protection:** Reject inbound webhooks or callbacks whose timestamp header deviates by more than 300 seconds from UTC server time.
- **Auditability:** Every state transition must insert an immutable row into `audit_logs`.
