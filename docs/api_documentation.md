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

Every response carries `X-Correlation-ID` via `CorrelationIdMiddleware` for end-to-end request tracing.

## 2. Internal Endpoints (`29` OpenAPI Paths)

The complete OpenAPI schema is exported at [openapi.json](openapi.json) and served live at `/openapi.json` and `/docs`.

### System & Resilience
| Method | Path | Permitted Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Liveness and schema version check (`1.0`). |
| `GET` | `/health/ready` | Public | Checks PostgreSQL connectivity, adapter diagnostics, and circuit-breaker states. |
| `GET` | `/api/v1/resilience/circuits` | `CHECKER`, `ADMIN` | Lists current circuit-breaker failure counts and states. |

### FBR & Payments
| Method | Path | Permitted Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/fbr/ingest` | `RESEARCHER`, `MAKER`, `ADMIN` | Validates and upserts an I-STEM v1.0 FBR JSON payload. |
| `GET` | `/api/v1/fbr/{fbr_number}` | `RESEARCHER`, `MAKER`, `CHECKER`, `ADMIN` | Returns the stored FBR record and its associated transactions. |
| `POST` | `/api/v1/payments/initiate` | `RESEARCHER`, `MAKER`, `ADMIN` | Initiates `GATEWAY` (with UPI QR intent), `OFFLINE`, or `ZERO_PAYMENT` idempotently. |
| `GET` | `/api/v1/transactions/{transaction_id}` | `RESEARCHER`, `MAKER`, `CHECKER`, `ADMIN` | Returns a single transaction record by UUID. |
| `GET` | `/api/v1/transactions/{transaction_id}/audit` | `MAKER`, `CHECKER`, `ADMIN` | Returns chronological append-only `audit_logs` for a transaction. |
| `POST` | `/api/v1/webhooks/{adapter_name}` | Gateway Signature | Verifies provider signature, timestamp window, and `X-Event-Id` in a single pass. |

### Maker-Checker, Receipts, Ledger, & Outbox
| Method | Path | Permitted Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/offline/pending` | `MAKER`, `CHECKER`, `ADMIN` | Lists offline and grant transactions awaiting Checker sign-off. |
| `POST` | `/api/v1/offline/{transaction_id}/verify` | `CHECKER`, `ADMIN` | Approves or rejects offline payment (`checker_id != maker_id`); credits grant balance back on rejection. |
| `POST` | `/api/v1/transactions/{transaction_id}/refund` | `ADMIN` | Executes adapter reversal and transitions `SUCCESS` -> `REVERSED`. |
| `GET` | `/api/v1/receipts/{transaction_id}` | Public (Read) | Returns structured JSON FBR payment receipt with GST/TDS, ledger lines, and trace IDs. |
| `GET` | `/api/v1/receipts/by-fbr/{fbr_number}` | Public (Read) | Returns structured JSON receipt for the latest transaction on an FBR. |
| `GET` | `/api/v1/ledger/trial-balance` | `CHECKER`, `ADMIN` | Computes double-entry ledger account totals and balanced status. |
| `GET` | `/api/v1/outbox/stats` | `ADMIN` | Returns counts of `PENDING`, `SENT`, and `DEAD_LETTER` outbox events. |
| `POST` | `/api/v1/outbox/{outbox_id}/replay` | `ADMIN` | Requeues a `DEAD_LETTER` outbox event back to `PENDING`. |

### Reconciliation & Three-Way Settlement
| Method | Path | Permitted Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/reconcile` | `ADMIN` | Polls `PENDING_GATEWAY` orders and retries unsynced callbacks under `MAX_ISTEM_SYNC_ATTEMPTS`. |
| `GET` | `/api/v1/reconcile/exceptions` | `CHECKER`, `ADMIN` | Lists stuck pending transactions and callbacks exceeding `MAX_ISTEM_SYNC_ATTEMPTS`. |
| `POST` | `/api/v1/reconciliation/settlement-batch` | Public / Internal | Reconciles structured bank UTR and gateway settlement batches with MDR/GST ITC postings. |
| `POST` | `/api/v1/reconciliation/settlement-csv` | Public / Internal | Parses and reconciles raw CSV bank/gateway settlement files. |

### UI & Interactive Simulator
| Method | Path | Permitted Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/ui` | Public | Serves the I-STEM User Mode UPI QR Checkout and Maker-Checker HTML console (`/` and `/user` redirect here). |
| `GET` | `/ui/receipts/{transaction_id}` | Public | Renders printable HTML FBR payment receipt with QR verification. |
| `GET` | `/ui/receipts/by-fbr/{fbr_number}` | Public | Renders printable HTML receipt for the latest transaction on an FBR. |
| `GET` | `/ui/simulator` | Public | Serves the interactive webhook simulator and live SSE event viewer. |
| `GET` | `/api/v1/ui/events/history` | Public | Lists recent simulator events. |
| `GET` | `/api/v1/ui/events/stream` | Public | Server-Sent Events (SSE) stream of live simulator and webhook activity. |
| `POST` | `/api/v1/ui/simulator/seed-demo` | Public | Seeds a demo FBR and pending gateway transaction for simulator testing. |
| `POST` | `/api/v1/ui/simulator/webhook` | Public | Generates and dispatches signed, tampered, failed, or replayed webhooks to `/api/v1/webhooks/{adapter_name}`. |

## 3. Multi-Provider Gateway Normalization & Security Guards

* **Supported Provider Normalization (`app/adapters/gateway_providers.py`):** `OnlineGatewayAdapter` normalizes statuses and webhook payloads across `generic`, `razorpay` (`payment.authorized` remains `PENDING_GATEWAY`; `payment.captured` / `order.paid` settles to `SUCCESS`), `phonepe`, `cashfree`, `payu`, `paytm`, `billdesk`, and `ccavenue`.
* **Selectable Webhook Verification Schemes (`app/security/signatures.py`):** Supports `generic_hmac_hex` (`X-Signature`), `razorpay_hmac_hex` (`X-Razorpay-Signature`), `cashfree_ts_b64` (`X-Webhook-Timestamp` + `X-Webhook-Signature` base64 HMAC), and `phonepe_sha256_auth` (`Authorization` SHA-256).
* **Sandbox Live-Key & URL Guards (`app/security/guards.py`):** Rejects live-looking gateway keys (`rzp_live_`, `sk_live_`, `cfsk_ma_prod_`, and production PayU/PhonePe keys) when `APP_ENV=sandbox`, and blocks non-HTTP(S), link-local, or cloud-metadata URLs on configured endpoints.
