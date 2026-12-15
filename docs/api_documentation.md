# REST API & I-STEM v1.0 Integration Reference

## 1. Actor Headers
* `X-Actor-Id`: User identifier performing the action (e.g., `maker.042`, `checker.finance`).
* `X-Actor-Role`: `RESEARCHER`, `MAKER`, `CHECKER`, or `ADMIN`.

## 2. Internal Endpoints

| Method | Path | Permitted Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Liveness and schema version check (`1.0`). |
| `POST` | `/api/v1/fbr/ingest` | Authenticated | Validates and upserts an I-STEM v1.0 FBR JSON payload. |
| `POST` | `/api/v1/payments/initiate` | `RESEARCHER`, `MAKER`, `ADMIN` | Initiates `GATEWAY`, `OFFLINE`, or `ZERO_PAYMENT` idempotently. |
| `POST` | `/api/v1/webhooks/{adapter_name}` | Gateway HMAC | Verifies `X-Signature`, `X-Timestamp`, and `X-Event-Id`. |
| `GET` | `/api/v1/offline/pending` | `MAKER`, `CHECKER`, `ADMIN` | Lists offline/grant transactions awaiting Checker sign-off. |
| `POST` | `/api/v1/offline/{transaction_id}/verify` | `CHECKER`, `ADMIN` | Approves or rejects offline payment (`checker_id != maker_id`). |
| `POST` | `/api/v1/transactions/{transaction_id}/refund` | `ADMIN` | Executes adapter reversal and transitions `SUCCESS` -> `REVERSED`. |
| `POST` | `/api/v1/reconcile` | `ADMIN` | Polls `PENDING_GATEWAY` orders and retries unsynced callbacks. |
