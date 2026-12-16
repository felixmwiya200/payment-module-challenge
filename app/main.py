import asyncio
from contextlib import asynccontextmanager, suppress
from typing import Any
from uuid import UUID
import asyncpg
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.adapters.registry import AdapterRegistry
from app.core.models import ReadinessReport
from app.core.resilience import CircuitBreakerRegistry
from app.config import Settings, get_settings
from app.db.ledger import FinancialLedgerService, TrialBalanceReport
from app.ui.simulator import DemoEventBus, simulator_router
from app.reconciliation.settlement_engine import settlement_router
from app.ui.receipt import ReceiptService, receipt_router
from app.db.outbox import OutboxStats, TransactionalOutboxService
from app.core.exceptions import (
    GatewayVerificationError,
    ResourceNotFoundError,
    ValidationDomainError,
    register_exception_handlers,
)
from app.core.orchestrator import PaymentOrchestrator
from app.core.state_machine import OfflinePaymentMethod, PaymentMode
from app.istem_client.client import IStemSandboxClient
from app.reconciliation.worker import ReconciliationWorker
from app.security.rbac import ActorIdentity, require_role, resolve_actor_identity
from app.security.replay_guard import ReplayGuard
from app.ui.routes import router as ui_router


class InitiatePaymentBody(BaseModel):
    fbr_number: str
    adapter_name: str
    payment_mode: PaymentMode
    payment_method: OfflinePaymentMethod | None = None
    idempotency_key: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class CheckerDecisionBody(BaseModel):
    approved: bool
    remarks: str | None = None


class RefundBody(BaseModel):
    reason: str


def _get_app_settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


def _authorize_request(
    request: Request,
    *,
    allowed_roles: set[str],
    x_actor_id: str | None,
    x_actor_role: str | None,
    x_api_key: str | None,
    authorization: str | None,
    require_explicit_actor_headers: bool = False,
) -> ActorIdentity:
    settings = _get_app_settings(request)
    if (
        require_explicit_actor_headers
        and settings.auth_mode.strip().lower() == "headers"
        and (not x_actor_id or not x_actor_role)
    ):
        raise HTTPException(
            status_code=422,
            detail="X-Actor-Id and X-Actor-Role headers are required in headers auth mode",
        )
    identity = resolve_actor_identity(
        auth_mode=settings.auth_mode,
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
        api_keys_json=settings.api_keys_json,
        auth_hmac_secret=settings.auth_hmac_secret,
    )
    require_role(identity.actor_role, allowed_roles)
    return identity


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    pool = await asyncpg.create_pool(dsn=settings.database_url, min_size=2, max_size=10)
    adapter_cfg = settings.load_adapter_config()
    registry = AdapterRegistry.from_config(
        config=adapter_cfg,
        db_pool=pool,
        webhook_secret=settings.gateway_webhook_secret,
        app_env=settings.app_env,
        gateway_api_base_url=settings.gateway_api_base_url,
        gateway_api_key=settings.gateway_api_key,
        gateway_api_secret=settings.gateway_api_secret,
    )
    adapters = registry.as_dict()
    app.state.adapter_registry = registry
    istem_client = IStemSandboxClient(
        base_url=settings.istem_base_url,
        username=settings.istem_api_username,
        password=settings.istem_api_password,
    )
    app.state.settings = settings
    app.state.db_pool = pool
    app.state.ledger = FinancialLedgerService()
    app.state.outbox = TransactionalOutboxService()
    app.state.circuits = CircuitBreakerRegistry()
    app.state.orchestrator = PaymentOrchestrator(
        db_pool=pool, istem_client=istem_client, adapters=adapters, dry_run=settings.istem_dry_run
    )
    app.state.replay_guard = ReplayGuard(db_pool=pool, max_skew_seconds=settings.replay_window_seconds)
    app.state.reconciler = ReconciliationWorker(
        db_pool=pool,
        orchestrator=app.state.orchestrator,
        max_sync_attempts=settings.max_istem_sync_attempts,
    )
    reconcile_task: asyncio.Task[None] | None = None
    if settings.reconciliation_interval_seconds > 0:
        reconcile_task = asyncio.create_task(
            app.state.reconciler.run_periodic(settings.reconciliation_interval_seconds)
        )
    try:
        yield
    finally:
        if reconcile_task is not None:
            reconcile_task.cancel()
            with suppress(asyncio.CancelledError):
                await reconcile_task
        await pool.close()


app = FastAPI(
    title="I-STEM Reusable Payment Integration Module",
    version="1.0.0",
    description="Configurable payment middleware for I-STEM Facility Booking Records (FBR).",
    lifespan=lifespan,
)
register_exception_handlers(app)
app.include_router(ui_router)


@app.get("/health", tags=["System"])
async def health() -> dict[str, str]:
    return {"status": "ok", "spec_version": "1.0"}


@app.get("/health/ready", tags=["System"], response_model=ReadinessReport)
async def readiness(request: Request) -> JSONResponse:
    db_ok = False
    pool = getattr(request.app.state, "db_pool", None)
    if pool is not None:
        try:
            async with pool.acquire() as conn:
                await conn.fetchval("SELECT 1")
            db_ok = True
        except Exception:
            db_ok = False

    registry = getattr(request.app.state, "adapter_registry", None)
    if registry is None:
        orch = getattr(request.app.state, "orchestrator", None)
        registry = getattr(orch, "registry", None) or AdapterRegistry(getattr(orch, "adapters", {}))

    circuits = getattr(request.app.state, "circuits", None)
    if circuits is None:
        orch = getattr(request.app.state, "orchestrator", None)
        circuits = getattr(orch, "circuits", None) or CircuitBreakerRegistry()

    payload = report = ReadinessReport(
        status="ok" if db_ok else "degraded",
        database_connected=db_ok,
        adapters=registry.diagnostics(),
    )
    body = payload.model_dump(mode="json")
    body["circuits"] = circuits.diagnostics()
    return JSONResponse(status_code=200 if db_ok else 503, content=body)
    return JSONResponse(status_code=200 if db_ok else 503, content=report.model_dump(mode="json"))


@app.post("/api/v1/fbr/ingest", tags=["FBR"])
async def ingest_fbr(
    raw_fbr: dict[str, Any],
    request: Request,
    x_actor_id: str | None = Header(default="researcher.sandbox"),
    x_actor_role: str | None = Header(default="RESEARCHER"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize_request(
        request,
        allowed_roles={"RESEARCHER", "MAKER", "ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    fbr = await request.app.state.orchestrator.ingest_fbr(raw_fbr)
    return {"status": "INGESTED", "fbr_number": fbr.fbr_number, "total_payable": str(fbr.total_payable)}


@app.get("/api/v1/fbr/{fbr_number}", tags=["FBR"])
async def get_fbr_status(
    fbr_number: str,
    request: Request,
    x_actor_id: str | None = Header(default="researcher.sandbox"),
    x_actor_role: str | None = Header(default="RESEARCHER"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize_request(
        request,
        allowed_roles={"RESEARCHER", "MAKER", "CHECKER", "ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    async with request.app.state.db_pool.acquire() as conn:
        fbr_row = await conn.fetchrow("SELECT * FROM fbr_records WHERE fbr_number = $1", fbr_number)
        if not fbr_row:
            raise ResourceNotFoundError(f"FBR {fbr_number} not found")
        txn_rows = await conn.fetch(
            "SELECT * FROM transactions WHERE fbr_number = $1 ORDER BY created_at DESC",
            fbr_number,
        )
    return {"fbr": dict(fbr_row), "transactions": [dict(r) for r in txn_rows]}


@app.post("/api/v1/payments/initiate", tags=["Payments"])
async def initiate_payment(
    body: InitiatePaymentBody,
    request: Request,
    x_actor_id: str | None = Header(default="researcher.sandbox"),
    x_actor_role: str | None = Header(default="RESEARCHER"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = _authorize_request(
        request,
        allowed_roles={"RESEARCHER", "MAKER", "ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    return await request.app.state.orchestrator.initiate_payment(
        fbr_number=body.fbr_number,
        adapter_name=body.adapter_name,
        payment_mode=body.payment_mode,
        payment_method=body.payment_method,
        idempotency_key=body.idempotency_key,
        actor_id=identity.actor_id,
        metadata=body.metadata,
    )


@app.get("/api/v1/transactions/{transaction_id}", tags=["Payments"])
async def get_transaction(
    transaction_id: UUID,
    request: Request,
    x_actor_id: str | None = Header(default="researcher.sandbox"),
    x_actor_role: str | None = Header(default="RESEARCHER"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize_request(
        request,
        allowed_roles={"RESEARCHER", "MAKER", "CHECKER", "ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    async with request.app.state.db_pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM transactions WHERE transaction_id = $1", transaction_id)
        if not row:
            raise ResourceNotFoundError(f"Transaction {transaction_id} not found")
        return dict(row)


@app.get("/api/v1/transactions/{transaction_id}/audit", tags=["Payments"])
async def get_transaction_audit(
    transaction_id: UUID,
    request: Request,
    x_actor_id: str | None = Header(default="checker.sandbox"),
    x_actor_role: str | None = Header(default="CHECKER"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    _authorize_request(
        request,
        allowed_roles={"MAKER", "CHECKER", "ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    async with request.app.state.db_pool.acquire() as conn:
        exists = await conn.fetchval(
            "SELECT 1 FROM transactions WHERE transaction_id = $1", transaction_id
        )
        if not exists:
            raise ResourceNotFoundError(f"Transaction {transaction_id} not found")
        rows = await conn.fetch(
            "SELECT * FROM audit_logs WHERE transaction_id = $1 ORDER BY created_at ASC",
            transaction_id,
        )
        return [dict(r) for r in rows]


@app.post("/api/v1/webhooks/{adapter_name}", tags=["Webhooks"])
async def gateway_webhook(
    adapter_name: str,
    request: Request,
    x_event_id: str = Header(...),
    x_timestamp: str = Header(...),
) -> dict[str, Any]:
    raw_body = await request.body()
    headers = dict(request.headers)
    request.app.state.replay_guard.validate_timestamp(x_timestamp)

    adapter = request.app.state.orchestrator.adapters.get(adapter_name)
    if not adapter:
        raise ValidationDomainError(f"Unknown adapter: {adapter_name}")

    cb = await adapter.verify_callback(headers, raw_body)
    if not cb.is_valid:
        raise GatewayVerificationError("Invalid gateway webhook signature")

    is_new = await request.app.state.replay_guard.check_and_record(
        event_id=x_event_id, source=adapter_name, timestamp_header=x_timestamp
    )
    if not is_new:
        return {"status": "DUPLICATE_IGNORED", "event_id": x_event_id}

    return await request.app.state.orchestrator.process_gateway_webhook(
        adapter_name=adapter_name,
        headers=headers,
        raw_body=raw_body,
        verified_callback=cb,
    )


@app.get("/api/v1/offline/pending", tags=["Maker-Checker"])
async def list_pending_offline(
    request: Request,
    x_actor_id: str | None = Header(default="checker.sandbox"),
    x_actor_role: str | None = Header(default="CHECKER"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    _authorize_request(
        request,
        allowed_roles={"MAKER", "CHECKER", "ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    async with request.app.state.db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM transactions WHERE status = 'PENDING_VERIFICATION' ORDER BY created_at ASC"
        )
        return [dict(r) for r in rows]


@app.post("/api/v1/offline/{transaction_id}/verify", tags=["Maker-Checker"])
async def verify_offline(
    transaction_id: UUID,
    body: CheckerDecisionBody,
    request: Request,
    x_actor_id: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = _authorize_request(
        request,
        allowed_roles={"CHECKER", "ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
        require_explicit_actor_headers=True,
    )
    return await request.app.state.orchestrator.verify_offline_transaction(
        transaction_id=transaction_id,
        checker_id=identity.actor_id,
        approved=body.approved,
        remarks=body.remarks,
    )


@app.post("/api/v1/transactions/{transaction_id}/refund", tags=["Reconciliation"])
async def refund_transaction(
    transaction_id: UUID,
    body: RefundBody,
    request: Request,
    x_actor_id: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = _authorize_request(
        request,
        allowed_roles={"ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
        require_explicit_actor_headers=True,
    )
    return await request.app.state.orchestrator.refund_transaction(
        transaction_id=transaction_id, actor_id=identity.actor_id, reason=body.reason
    )


@app.post("/api/v1/reconcile", tags=["Reconciliation"])
async def run_reconciliation(
    request: Request,
    x_actor_id: str | None = Header(default="admin.sandbox"),
    x_actor_role: str | None = Header(default="ADMIN"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize_request(
        request,
        allowed_roles={"ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    return await request.app.state.reconciler.reconcile_all()


@app.get("/api/v1/reconcile/exceptions", tags=["Reconciliation"])
async def list_reconciliation_exceptions(
    request: Request,
    x_actor_id: str | None = Header(default="admin.sandbox"),
    x_actor_role: str | None = Header(default="ADMIN"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize_request(
        request,
        allowed_roles={"CHECKER", "ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    return await request.app.state.reconciler.get_exceptions()


@app.get("/api/v1/ledger/trial-balance", tags=["Ledger"], response_model=TrialBalanceReport)
async def get_ledger_trial_balance(
    request: Request,
    x_actor_id: str | None = Header(default="admin.sandbox"),
    x_actor_role: str | None = Header(default="ADMIN"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> TrialBalanceReport:
    _authorize_request(
        request,
        allowed_roles={"ADMIN", "CHECKER"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    ledger = getattr(request.app.state, "ledger", None) or FinancialLedgerService()
    async with request.app.state.db_pool.acquire() as conn:
        return await ledger.get_trial_balance(conn)


@app.get("/api/v1/resilience/circuits", tags=["System"])
async def list_circuit_breakers(
    request: Request,
    x_actor_id: str | None = Header(default="admin.sandbox"),
    x_actor_role: str | None = Header(default="ADMIN"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, list[dict[str, object]]]:
    _authorize_request(
        request,
        allowed_roles={"ADMIN", "CHECKER"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    reg = getattr(request.app.state, "circuits", None) or CircuitBreakerRegistry()
    return {"circuits": reg.diagnostics()}


@app.get("/api/v1/outbox/stats", tags=["Outbox"], response_model=OutboxStats)
async def get_outbox_stats(
    request: Request,
    x_actor_id: str | None = Header(default="admin.sandbox"),
    x_actor_role: str | None = Header(default="ADMIN"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> OutboxStats:
    _authorize_request(
        request,
        allowed_roles={"ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    outbox = getattr(request.app.state, "outbox", None) or TransactionalOutboxService()
    async with request.app.state.db_pool.acquire() as conn:
        return await outbox.stats(conn)


@app.post("/api/v1/outbox/{outbox_id}/replay", tags=["Outbox"])
async def replay_dead_letter_event(
    outbox_id: str,
    request: Request,
    x_actor_id: str | None = Header(default="admin.sandbox"),
    x_actor_role: str | None = Header(default="ADMIN"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, object]:
    from uuid import UUID
    from fastapi import HTTPException

    _authorize_request(
        request,
        allowed_roles={"ADMIN"},
        x_actor_id=x_actor_id,
        x_actor_role=x_actor_role,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    outbox = getattr(request.app.state, "outbox", None) or TransactionalOutboxService()
    async with request.app.state.db_pool.acquire() as conn:
        requeued = await outbox.replay_dead_letter(conn, UUID(outbox_id))
    if not requeued:
        raise HTTPException(status_code=404, detail="Dead-letter outbox event not found")
    return {"outbox_id": outbox_id, "status": "PENDING"}

app.include_router(receipt_router)

app.include_router(settlement_router)

app.include_router(simulator_router)
