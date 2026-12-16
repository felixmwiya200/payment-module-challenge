# REST API & I-STEM v1.0 Integration Reference

## 1. Authentication Modes (`AUTH_MODE`)

Configure caller authentication with `AUTH_MODE`:

- `headers` (sandbox default):
  - `X-Actor-Id`: User identifier performing the action (for example, `maker.042`, `checker.finance`).
  - `X-Actor-Role`: `RESEARCHER`, `MAKER`, `CHECKER`, or `ADMIN`.
- `api_key`:
  - `X-API-Key`: Raw API key whose SHA-256 hex digest maps to `{"actor_id", "role"}` in `API_KEYS_JSON`.
- `hmac_token`:
  - `Authorization: Bearer <actor_id>:<ROLE>:<hmac_sha256_hex>` signed using `AUTH_HMAC_SECRET`.

## 2. Internal Endpoints

OpenAPI JSON is exported at [openapi.json](openapi.json) and served live at `/openapi.json` and `/docs`.

| Method | Path | Permitted Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Liveness and schema version check (`1.0`). |
| `POST` | `/api/v1/fbr/ingest` | `RESEARCHER`, `MAKER`, `ADMIN` | Validates and upserts an I-STEM v1.0 FBR JSON payload. |
| `GET` | `/api/v1/fbr/{fbr_number}` | `RESEARCHER`, `MAKER`, `CHECKER`, `ADMIN` | Returns the stored FBR record and its associated transactions. |
| `POST` | `/api/v1/payments/initiate` | `RESEARCHER`, `MAKER`, `ADMIN` | Initiates `GATEWAY`, `OFFLINE`, or `ZERO_PAYMENT` idempotently. |
| `GET` | `/api/v1/transactions/{transaction_id}` | `RESEARCHER`, `MAKER`, `CHECKER`, `ADMIN` | Returns a single transaction record by UUID. |
| `GET` | `/api/v1/transactions/{transaction_id}/audit` | `MAKER`, `CHECKER`, `ADMIN` | Returns chronological append-only `audit_logs` for a transaction. |
| `POST` | `/api/v1/webhooks/{adapter_name}` | Gateway HMAC | Verifies `X-Signature`, `X-Timestamp`, and `X-Event-Id`. |
| `GET` | `/api/v1/offline/pending` | `MAKER`, `CHECKER`, `ADMIN` | Lists offline and grant transactions awaiting Checker sign-off. |
| `POST` | `/api/v1/offline/{transaction_id}/verify` | `CHECKER`, `ADMIN` | Approves or rejects offline payment (`checker_id != maker_id`); credits grant balance back on rejection. |
| `POST` | `/api/v1/transactions/{transaction_id}/refund` | `ADMIN` | Executes adapter reversal and transitions `SUCCESS` -> `REVERSED`. |
| `POST` | `/api/v1/reconcile` | `ADMIN` | Polls `PENDING_GATEWAY` orders and retries unsynced callbacks under `MAX_ISTEM_SYNC_ATTEMPTS`. |
| `GET` | `/api/v1/reconcile/exceptions` | `CHECKER`, `ADMIN` | Lists stuck pending transactions and callbacks exceeding `MAX_ISTEM_SYNC_ATTEMPTS`. |
