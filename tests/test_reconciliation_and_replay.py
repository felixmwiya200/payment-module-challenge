import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import asyncpg
import httpx
import pytest
from fastapi import HTTPException

from app.adapters.base import (
    BasePaymentAdapter,
    CallbackVerificationResult,
    PaymentInitiationRequest,
    PaymentInitiationResponse,
    RefundRequest,
    RefundResult,
)
from app.adapters.offline_bank import OfflineBankAdapter
from app.adapters.online_gateway import OnlineGatewayAdapter
from app.config import get_settings
from app.core.orchestrator import PaymentOrchestrator
from app.core.state_machine import (
    InvalidStateTransitionError,
    OfflinePaymentMethod,
    PaymentMode,
    TransactionStatus,
)
from app.istem_client.client import IStemSandboxClient
from app.main import app
from app.reconciliation.worker import ReconciliationWorker
from app.security.replay_guard import ReplayGuard
from app.security.signatures import compute_hmac_sha256

TEST_WEBHOOK_SECRET = "test_sandbox_webhook_hmac_secret"
REQUIRED_SCHEMA_TABLES = {
    "audit_logs",
    "fbr_records",
    "grant_ledgers",
    "processed_events",
    "transactions",
}
PROTECTED_DB_NAMES = {"istem_payments", "postgres", "template0", "template1"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}


def _dsn_identity(dsn: str) -> tuple[str, int, str]:
    parsed = urlsplit(dsn)
    host = (parsed.hostname or "").lower()
    normalized_host = "local" if host in LOCAL_HOSTS else host
    port = parsed.port or 5432
    db_name = parsed.path.lstrip("/")
    return normalized_host, port, db_name


def _require_separate_test_database_url() -> str:
    test_dsn = os.getenv("TEST_DATABASE_URL", "").strip()
    if not test_dsn:
        pytest.skip(
            "TEST_DATABASE_URL is not set; PostgreSQL integration tests require a "
            "dedicated test database initialized from db/schema.sql."
        )

    test_host, test_port, test_db = _dsn_identity(test_dsn)
    dev_host, dev_port, dev_db = _dsn_identity(get_settings().database_url)

    if not test_db:
        pytest.fail("TEST_DATABASE_URL must include an explicit database name.")
    if test_db in PROTECTED_DB_NAMES:
        pytest.fail(
            f"Refusing to run integration tests against protected database '{test_db}'."
        )
    if (test_host, test_port, test_db) == (dev_host, dev_port, dev_db):
        pytest.fail(
            "Refusing to run integration tests: TEST_DATABASE_URL resolves to the same "
            "database as DATABASE_URL."
        )
    return test_dsn


class _StubGatewayStatusAdapter(BasePaymentAdapter):
    """Test double simulating live gateway status polling for ReconciliationWorker."""

    mode = PaymentMode.GATEWAY
    adapter_name = "stub_gateway"

    def __init__(self, next_status: TransactionStatus = TransactionStatus.PENDING_GATEWAY) -> None:
        super().__init__(config={})
        self.next_status = next_status
        self.checked_refs: list[str] = []

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        return PaymentInitiationResponse(
            transaction_id=request.transaction_id,
            trans_ref_id=request.trans_ref_id,
            status=TransactionStatus.PENDING_GATEWAY,
            gateway_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
            message="Pending gateway order created",
        )

    async def verify_callback(
        self, headers: dict[str, str], raw_body: bytes
    ) -> CallbackVerificationResult:
        raise NotImplementedError

    async def check_status(self, fund_ref_no: str) -> TransactionStatus:
        self.checked_refs.append(fund_ref_no)
        return self.next_status

    async def process_refund(self, request: RefundRequest) -> RefundResult:
        raise NotImplementedError


class _MockIStemTransportState:
    """Captures outbound I-STEM HTTP calls and simulates callback failures."""

    def __init__(self) -> None:
        self.callback_status_code: int = 200
        self.save_payment_calls: list[dict[str, Any]] = []
        self.callback_calls: list[dict[str, Any]] = []
        self.auth_calls: int = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            self.auth_calls += 1
            return httpx.Response(200, json={"token": f"test-jwt-{self.auth_calls}"})

        if request.url.path == "/api/payments/save-payment-details":
            self.save_payment_calls.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"status": "SAVED"})

        if request.url.path == "/api/payments/callback":
            content_type = request.headers.get("Content-Type", "")
            raw = request.content.decode("utf-8")
            self.callback_calls.append(
                {
                    "token": request.headers.get("Token"),
                    "content_type": content_type,
                    "form": {k: v[0] for k, v in parse_qs(raw).items()},
                }
            )
            if self.callback_status_code >= 400:
                return httpx.Response(
                    self.callback_status_code,
                    json={"error": "Injected sandbox failure"},
                )
            return httpx.Response(200, json={"status": "RECEIVED"})

        return httpx.Response(404)


@pytest.fixture
async def test_db_pool() -> AsyncIterator[asyncpg.Pool]:
    """Provides an isolated asyncpg pool connected only to TEST_DATABASE_URL."""
    test_dsn = _require_separate_test_database_url()
    _, _, expected_db = _dsn_identity(test_dsn)

    try:
        pool = await asyncpg.create_pool(dsn=test_dsn, min_size=1, max_size=5)
    except (OSError, asyncpg.PostgresError, ValueError) as exc:
        pytest.fail(f"Could not connect to TEST_DATABASE_URL: {exc}")

    try:
        async with pool.acquire() as conn:
            current_db = await conn.fetchval("SELECT current_database()")
            if current_db != expected_db or current_db in PROTECTED_DB_NAMES:
                pytest.fail(
                    f"Connected database '{current_db}' failed separate-test-DB safety check."
                )

            existing_tables = {
                row["tablename"]
                for row in await conn.fetch(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                )
            }
            missing = sorted(REQUIRED_SCHEMA_TABLES - existing_tables)
            if missing:
                pytest.fail(
                    f"TEST_DATABASE_URL is missing tables {missing}; apply db/schema.sql first."
                )

            await conn.execute(
                "TRUNCATE audit_logs, transactions, processed_events, grant_ledgers, fbr_records CASCADE"
            )

        yield pool
    finally:
        async with pool.acquire() as conn:
            await conn.execute(
                "TRUNCATE audit_logs, transactions, processed_events, grant_ledgers, fbr_records CASCADE"
            )
        await pool.close()


@pytest.fixture
def istem_mock_state(monkeypatch: pytest.MonkeyPatch) -> _MockIStemTransportState:
    """Routes IStemSandboxClient HTTP requests through MockTransport while preserving ASGITransport."""
    state = _MockIStemTransportState()
    istem_transport = httpx.MockTransport(state.handler)
    orig_async_client = httpx.AsyncClient

    def wrapped_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        if "transport" not in kwargs:
            kwargs["transport"] = istem_transport
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", wrapped_async_client)
    return state


@pytest.fixture
async def wired_app(
    test_db_pool: asyncpg.Pool,
    istem_mock_state: _MockIStemTransportState,
) -> AsyncIterator[dict[str, Any]]:
    """Wires real orchestrator, ReplayGuard, ReconciliationWorker, and test DB onto app.state."""
    adapters: dict[str, BasePaymentAdapter] = {
        "online_gateway": OnlineGatewayAdapter(config={}, webhook_secret=TEST_WEBHOOK_SECRET),
        "offline_bank": OfflineBankAdapter(config={}),
    }
    istem_client = IStemSandboxClient(
        base_url="https://sandbox-api.istem.gov.in",
        username="sandbox_test_user",
        password="sandbox_test_pass",
    )
    orchestrator = PaymentOrchestrator(
        db_pool=test_db_pool,
        istem_client=istem_client,
        adapters=adapters,
        dry_run=False,
    )
    replay_guard = ReplayGuard(db_pool=test_db_pool, max_skew_seconds=300)
    reconciler = ReconciliationWorker(db_pool=test_db_pool, orchestrator=orchestrator)

    state_keys = ("db_pool", "orchestrator", "replay_guard", "reconciler")
    prior_state = {k: getattr(app.state, k, None) for k in state_keys}

    app.state.db_pool = test_db_pool
    app.state.orchestrator = orchestrator
    app.state.replay_guard = replay_guard
    app.state.reconciler = reconciler

    try:
        yield {
            "app": app,
            "pool": test_db_pool,
            "adapters": adapters,
            "orchestrator": orchestrator,
            "replay_guard": replay_guard,
            "reconciler": reconciler,
            "istem": istem_mock_state,
        }
    finally:
        for key, value in prior_state.items():
            if value is None and hasattr(app.state, key):
                delattr(app.state, key)
            elif value is not None:
                setattr(app.state, key, value)


async def _initiate_gateway_via_http(
    client: httpx.AsyncClient,
    fbr_payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    ingest_resp = await client.post("/api/v1/fbr/ingest", json=fbr_payload)
    assert ingest_resp.status_code == 200

    init_resp = await client.post(
        "/api/v1/payments/initiate",
        json={
            "fbr_number": fbr_payload["fbr_number"],
            "adapter_name": "online_gateway",
            "payment_mode": "GATEWAY",
            "idempotency_key": idempotency_key,
        },
    )
    assert init_resp.status_code == 200
    return init_resp.json()


def _build_captured_webhook(txn: dict[str, Any], bank_rrn: str) -> bytes:
    return json.dumps(
        {
            "trans_ref_id": txn["trans_ref_id"],
            "gateway_order_id": txn["gateway_order_id"],
            "bank_rrn": bank_rrn,
            "status": "CAPTURED",
        }
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Safe non-DB unit & FastAPI validation tests
# ---------------------------------------------------------------------------


def test_replay_guard_timestamp_accepts_supported_formats_and_window_bounds() -> None:
    guard = ReplayGuard(db_pool=None, max_skew_seconds=300)  # type: ignore[arg-type]
    now = datetime.now(UTC)

    epoch_dt = guard.validate_timestamp(str(int(now.timestamp())))
    assert epoch_dt.tzinfo == UTC

    zulu_dt = guard.validate_timestamp(now.isoformat().replace("+00:00", "Z"))
    assert zulu_dt.tzinfo == UTC

    naive_dt = guard.validate_timestamp(now.replace(tzinfo=None).isoformat())
    assert naive_dt.tzinfo == UTC

    within_past = (now - timedelta(seconds=290)).isoformat()
    within_future = (now + timedelta(seconds=290)).isoformat()
    assert guard.validate_timestamp(within_past) is not None
    assert guard.validate_timestamp(within_future) is not None


@pytest.mark.parametrize(
    ("header_or_offset", "expected_status"),
    [
        ("", 400),
        ("not-a-timestamp", 400),
        ("-100", 400),
        ("1700000000.5", 400),
        (-305, 401),
        (305, 401),
    ],
)
def test_replay_guard_timestamp_rejects_malformed_stale_and_future_headers(
    header_or_offset: str | int, expected_status: int
) -> None:
    guard = ReplayGuard(db_pool=None, max_skew_seconds=300)  # type: ignore[arg-type]
    header_value = (
        (datetime.now(UTC) + timedelta(seconds=header_or_offset)).isoformat()
        if isinstance(header_or_offset, int)
        else header_or_offset
    )
    with pytest.raises(HTTPException) as exc_info:
        guard.validate_timestamp(header_value)
    assert exc_info.value.status_code == expected_status


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["RESEARCHER", "MAKER", "CHECKER", "GUEST"])
async def test_reconcile_endpoint_rejects_non_admin_roles(role: str) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.post("/api/v1/reconcile", headers={"X-Actor-Role": role})
    assert resp.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        {"X-Timestamp": "1700000000"},
        {"X-Event-Id": "evt-missing-ts"},
    ],
)
async def test_webhook_requires_event_id_and_timestamp_headers(
    headers: dict[str, str],
) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.post(
            "/api/v1/webhooks/online_gateway",
            headers=headers,
            content=b"{}",
        )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# PostgreSQL integration tests (require dedicated TEST_DATABASE_URL)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_replay_guard_postgres_deduplication_and_stale_rejection(
    test_db_pool: asyncpg.Pool,
) -> None:
    guard = ReplayGuard(db_pool=test_db_pool, max_skew_seconds=300)
    fresh_ts = datetime.now(UTC).isoformat()
    stale_ts = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()

    assert (
        await guard.check_and_record(
            event_id="evt-pg-001", source="online_gateway", timestamp_header=fresh_ts
        )
        is True
    )
    assert (
        await guard.check_and_record(
            event_id="evt-pg-001", source="online_gateway", timestamp_header=fresh_ts
        )
        is False
    )

    with pytest.raises(HTTPException) as exc_info:
        await guard.check_and_record(
            event_id="evt-pg-stale", source="online_gateway", timestamp_header=stale_ts
        )
    assert exc_info.value.status_code == 401

    async with test_db_pool.acquire() as conn:
        total_for_evt = await conn.fetchval(
            "SELECT COUNT(*) FROM processed_events WHERE event_id = $1", "evt-pg-001"
        )
        stale_count = await conn.fetchval(
            "SELECT COUNT(*) FROM processed_events WHERE event_id = $1", "evt-pg-stale"
        )

    assert total_for_evt == 1
    assert stale_count == 0


@pytest.mark.asyncio
async def test_webhook_replay_protection_end_to_end(
    wired_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    pool: asyncpg.Pool = wired_app["pool"]
    istem: _MockIStemTransportState = wired_app["istem"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_app["app"]), base_url="http://test"
    ) as client:
        txn = await _initiate_gateway_via_http(
            client, sample_fbr_v1, idempotency_key="idem-webhook-replay-1"
        )
        assert txn["status"] == "PENDING_GATEWAY"

        callback_count_after_init = len(istem.callback_calls)
        webhook_body = _build_captured_webhook(txn, bank_rrn="UTR-PG-9001")
        fresh_ts = str(int(datetime.now(UTC).timestamp()))
        valid_sig = f"sha256={compute_hmac_sha256(TEST_WEBHOOK_SECRET, webhook_body)}"

        # Stale timestamp must fail before touching transactions or processed_events
        stale_ts = (datetime.now(UTC) - timedelta(minutes=15)).isoformat()
        stale_resp = await client.post(
            "/api/v1/webhooks/online_gateway",
            headers={
                "X-Event-Id": "evt-stale-webhook",
                "X-Timestamp": stale_ts,
                "X-Signature": valid_sig,
            },
            content=webhook_body,
        )
        assert stale_resp.status_code == 401

        # First legitimate webhook settles transaction
        first_resp = await client.post(
            "/api/v1/webhooks/online_gateway",
            headers={
                "X-Event-Id": "evt-gw-legit-1",
                "X-Timestamp": fresh_ts,
                "X-Signature": valid_sig,
            },
            content=webhook_body,
        )
        assert first_resp.status_code == 200
        assert first_resp.json()["status"] == "SUCCESS"
        assert first_resp.json()["fund_ref_no"] == "UTR-PG-9001"
        assert len(istem.callback_calls) == callback_count_after_init + 1
        assert istem.callback_calls[-1]["form"]["stat_pmt"] == "SUCCESS"

        # Replaying the exact event ID must be ignored without extra audit rows or callbacks
        replay_resp = await client.post(
            "/api/v1/webhooks/online_gateway",
            headers={
                "X-Event-Id": "evt-gw-legit-1",
                "X-Timestamp": fresh_ts,
                "X-Signature": valid_sig,
            },
            content=webhook_body,
        )
        assert replay_resp.status_code == 200
        assert replay_resp.json() == {
            "status": "DUPLICATE_IGNORED",
            "event_id": "evt-gw-legit-1",
        }
        assert len(istem.callback_calls) == callback_count_after_init + 1

    async with pool.acquire() as conn:
        audit_count = await conn.fetchval(
            "SELECT COUNT(*) FROM audit_logs WHERE transaction_id = $1",
            uuid.UUID(txn["transaction_id"]),
        )
        stale_event_count = await conn.fetchval(
            "SELECT COUNT(*) FROM processed_events WHERE event_id = 'evt-stale-webhook'"
        )
    assert audit_count == 2  # INITIATED -> PENDING_GATEWAY, PENDING_GATEWAY -> SUCCESS
    assert stale_event_count == 0


@pytest.mark.asyncio
async def test_webhook_invalid_hmac_does_not_consume_event_id_regression(
    wired_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    """
    Security regression test:
    An invalid HMAC signature must be rejected (401) WITHOUT recording X-Event-Id
    in processed_events so a subsequent legitimate webhook with that same X-Event-Id
    can still settle the payment.
    """
    pool: asyncpg.Pool = wired_app["pool"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_app["app"]), base_url="http://test"
    ) as client:
        txn = await _initiate_gateway_via_http(
            client, sample_fbr_v1, idempotency_key="idem-hmac-regression-1"
        )
        webhook_body = _build_captured_webhook(txn, bank_rrn="UTR-REG-777")
        fresh_ts = str(int(datetime.now(UTC).timestamp()))
        valid_sig = f"sha256={compute_hmac_sha256(TEST_WEBHOOK_SECRET, webhook_body)}"

        forged_resp = await client.post(
            "/api/v1/webhooks/online_gateway",
            headers={
                "X-Event-Id": "evt-regression-shared-id",
                "X-Timestamp": fresh_ts,
                "X-Signature": "sha256=deadbeef",
            },
            content=webhook_body,
        )
        assert forged_resp.status_code == 401

        legit_resp = await client.post(
            "/api/v1/webhooks/online_gateway",
            headers={
                "X-Event-Id": "evt-regression-shared-id",
                "X-Timestamp": fresh_ts,
                "X-Signature": valid_sig,
            },
            content=webhook_body,
        )
        assert legit_resp.status_code == 200
        assert legit_resp.json()["status"] == "SUCCESS"

    async with pool.acquire() as conn:
        db_status = await conn.fetchval(
            "SELECT status FROM transactions WHERE transaction_id = $1",
            uuid.UUID(txn["transaction_id"]),
        )
    assert db_status == "SUCCESS"


@pytest.mark.asyncio
async def test_reconcile_empty_db_returns_zero_counts(wired_app: dict[str, Any]) -> None:
    reconciler: ReconciliationWorker = wired_app["reconciler"]
    summary = await reconciler.reconcile_all()
    assert summary == {
        "pending_gateway_checked": 0,
        "unsynced_callbacks_retried": 0,
    }


@pytest.mark.asyncio
async def test_reconcile_polls_pending_gateway_and_validates_transitions(
    wired_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    pool: asyncpg.Pool = wired_app["pool"]
    orchestrator: PaymentOrchestrator = wired_app["orchestrator"]
    reconciler: ReconciliationWorker = wired_app["reconciler"]
    adapters: dict[str, BasePaymentAdapter] = wired_app["adapters"]

    await orchestrator.ingest_fbr(sample_fbr_v1)

    # 1. Default OnlineGatewayAdapter remains PENDING_GATEWAY; unknown adapter row is skipped
    gw_txn = await orchestrator.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="online_gateway",
        payment_mode=PaymentMode.GATEWAY,
        payment_method=None,
        idempotency_key="idem-rec-gw-default",
        actor_id="researcher.1",
    )
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO transactions (
                transaction_id, trans_ref_id, fbr_number, booking_ref,
                idempotency_key, payment_mode, adapter_name, amount_paid,
                status, istem_synced
            ) VALUES ($1, $2, $3, $4, $5, 'GATEWAY', 'unknown_adapter', 1180.00, 'PENDING_GATEWAY', TRUE)
            """,
            uuid.uuid4(),
            "SBXUNKNOWN01",
            sample_fbr_v1["fbr_number"],
            str(sample_fbr_v1["request_id"]),
            "idem-rec-unknown-adapter",
        )

    summary_pending = await reconciler.reconcile_all()
    assert summary_pending == {
        "pending_gateway_checked": 1,
        "unsynced_callbacks_retried": 0,
    }

    # 2. Stub gateway adapter transitions PENDING_GATEWAY -> SUCCESS via reconcile_all()
    stub = _StubGatewayStatusAdapter(next_status=TransactionStatus.SUCCESS)
    adapters["stub_gateway"] = stub
    stub_txn = await orchestrator.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="stub_gateway",
        payment_mode=PaymentMode.GATEWAY,
        payment_method=None,
        idempotency_key="idem-rec-stub-ok",
        actor_id="researcher.1",
    )
    summary_settled = await reconciler.reconcile_all()
    assert summary_settled["pending_gateway_checked"] == 2  # online_gateway + stub_gateway
    assert stub_txn["gateway_order_id"] in stub.checked_refs

    async with pool.acquire() as conn:
        stub_status = await conn.fetchval(
            "SELECT status FROM transactions WHERE transaction_id = $1",
            stub_txn["transaction_id"],
        )
        gw_status = await conn.fetchval(
            "SELECT status FROM transactions WHERE transaction_id = $1",
            gw_txn["transaction_id"],
        )
    assert stub_status == "SUCCESS"
    assert gw_status == "PENDING_GATEWAY"

    # 3. Illegal transition returned by adapter (PENDING_GATEWAY -> REVERSED) must fail safely
    stub.next_status = TransactionStatus.REVERSED
    bad_txn = await orchestrator.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="stub_gateway",
        payment_mode=PaymentMode.GATEWAY,
        payment_method=None,
        idempotency_key="idem-rec-stub-illegal",
        actor_id="researcher.1",
    )
    with pytest.raises(InvalidStateTransitionError):
        await reconciler.reconcile_all()

    async with pool.acquire() as conn:
        bad_status = await conn.fetchval(
            "SELECT status FROM transactions WHERE transaction_id = $1",
            bad_txn["transaction_id"],
        )
    assert bad_status == "PENDING_GATEWAY"


@pytest.mark.asyncio
async def test_reconcile_settled_gateway_syncs_success_callback_to_istem(
    wired_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    """
    When ReconciliationWorker transitions a PENDING_GATEWAY order to SUCCESS via
    adapter.check_status(), the newly settled SUCCESS status must also be synced
    to I-STEM (stat_pmt=SUCCESS).
    """
    orchestrator: PaymentOrchestrator = wired_app["orchestrator"]
    reconciler: ReconciliationWorker = wired_app["reconciler"]
    adapters: dict[str, BasePaymentAdapter] = wired_app["adapters"]
    istem: _MockIStemTransportState = wired_app["istem"]

    await orchestrator.ingest_fbr(sample_fbr_v1)
    adapters["stub_gateway"] = _StubGatewayStatusAdapter(next_status=TransactionStatus.SUCCESS)
    stub_txn = await orchestrator.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="stub_gateway",
        payment_mode=PaymentMode.GATEWAY,
        payment_method=None,
        idempotency_key="idem-rec-sync-after-poll",
        actor_id="researcher.1",
    )

    callbacks_before = len(istem.callback_calls)
    await reconciler.reconcile_all()

    assert any(
        c["form"]["trans_ref_id"] == stub_txn["trans_ref_id"]
        and c["form"]["stat_pmt"] == "SUCCESS"
        for c in istem.callback_calls[callbacks_before:]
    )


@pytest.mark.asyncio
async def test_reconcile_retries_unsynced_callbacks_and_handles_failures(
    wired_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    pool: asyncpg.Pool = wired_app["pool"]
    orchestrator: PaymentOrchestrator = wired_app["orchestrator"]
    reconciler: ReconciliationWorker = wired_app["reconciler"]
    istem: _MockIStemTransportState = wired_app["istem"]

    await orchestrator.ingest_fbr(sample_fbr_v1)

    # Insert an INITIATED row with istem_synced=FALSE; Phase 2 must ignore non-syncable states
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO transactions (
                transaction_id, trans_ref_id, fbr_number, booking_ref,
                idempotency_key, payment_mode, adapter_name, amount_paid,
                status, istem_synced
            ) VALUES ($1, $2, $3, $4, $5, 'GATEWAY', 'online_gateway', 1180.00, 'INITIATED', FALSE)
            """,
            uuid.uuid4(),
            "SBXINITSKIP01",
            sample_fbr_v1["fbr_number"],
            str(sample_fbr_v1["request_id"]),
            "idem-rec-skip-initiated",
        )

    # Force callback failure during initiation so offline transaction persists with istem_synced=FALSE
    istem.callback_status_code = 500
    offline_txn = await orchestrator.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="offline_bank",
        payment_mode=PaymentMode.OFFLINE,
        payment_method=OfflinePaymentMethod.NEFT_RTGS,
        idempotency_key="idem-rec-retry-1",
        actor_id="maker.042",
        metadata={"fund_ref_no": "UTR-RETRY-001"},
    )
    assert offline_txn["istem_synced"] is False
    assert offline_txn["istem_sync_attempts"] == 1
    assert offline_txn["failure_reason"] is not None

    # First retry still encounters I-STEM 500 -> increments attempts, keeps istem_synced=FALSE
    fail_summary = await reconciler.reconcile_all()
    assert fail_summary["unsynced_callbacks_retried"] == 1
    async with pool.acquire() as conn:
        mid_row = await conn.fetchrow(
            "SELECT istem_synced, istem_sync_attempts, failure_reason FROM transactions WHERE transaction_id = $1",
            offline_txn["transaction_id"],
        )
    assert mid_row["istem_synced"] is False
    assert mid_row["istem_sync_attempts"] == 2
    assert mid_row["failure_reason"] is not None

    # Restore I-STEM 200 -> retry marks istem_synced=TRUE and delivers form-encoded callback
    istem.callback_status_code = 200
    ok_summary = await reconciler.reconcile_all()
    assert ok_summary["unsynced_callbacks_retried"] == 1

    async with pool.acquire() as conn:
        synced_row = await conn.fetchrow(
            "SELECT istem_synced, istem_sync_attempts, istem_last_sync_at FROM transactions WHERE transaction_id = $1",
            offline_txn["transaction_id"],
        )
    assert synced_row["istem_synced"] is True
    assert synced_row["istem_sync_attempts"] == 3
    assert synced_row["istem_last_sync_at"] is not None

    last_cb = istem.callback_calls[-1]
    assert last_cb["content_type"].startswith("application/x-www-form-urlencoded")
    assert last_cb["form"]["trans_ref_id"] == offline_txn["trans_ref_id"]
    assert last_cb["form"]["stat_pmt"] == "PENDING_VERIFICATION"
    assert last_cb["form"]["amount_paid"] == "1180.00"
    assert last_cb["form"]["booking_ref"] == str(sample_fbr_v1["request_id"])
    datetime.strptime(last_cb["form"]["callback_time"], "%Y-%m-%d %H:%M:%S")


@pytest.mark.asyncio
async def test_reconcile_endpoint_executes_for_admin_role(
    wired_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    orchestrator: PaymentOrchestrator = wired_app["orchestrator"]
    istem: _MockIStemTransportState = wired_app["istem"]

    await orchestrator.ingest_fbr(sample_fbr_v1)
    istem.callback_status_code = 500
    await orchestrator.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="offline_bank",
        payment_mode=PaymentMode.OFFLINE,
        payment_method=OfflinePaymentMethod.DEMAND_DRAFT,
        idempotency_key="idem-rec-endpoint-1",
        actor_id="maker.042",
        metadata={"fund_ref_no": "DD-009911"},
    )
    istem.callback_status_code = 200

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_app["app"]), base_url="http://test"
    ) as client:
        denied = await client.post("/api/v1/reconcile", headers={"X-Actor-Role": "CHECKER"})
        assert denied.status_code == 403

        ok = await client.post("/api/v1/reconcile", headers={"X-Actor-Role": "ADMIN"})
        assert ok.status_code == 200
        assert ok.json() == {
            "pending_gateway_checked": 0,
            "unsynced_callbacks_retried": 1,
        }
