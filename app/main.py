from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID
import asyncpg
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.adapters.registry import build_adapter_registry
from app.config import get_settings
from app.core.orchestrator import PaymentOrchestrator
from app.core.state_machine import (
    InvalidStateTransitionError,
    OfflinePaymentMethod,
    PaymentMode,
)
from app.istem_client.client import IStemSandboxClient
from app.reconciliation.worker import ReconciliationWorker
from app.security.rbac import require_role
from app.security.replay_guard import ReplayGuard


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    pool = await asyncpg.create_pool(dsn=settings.database_url, min_size=2, max_size=10)
    adapter_cfg = settings.load_adapter_config()
    adapters = build_adapter_registry(
        config=adapter_cfg, db_pool=pool, webhook_secret=settings.gateway_webhook_secret
    )
    istem_client = IStemSandboxClient(
        base_url=settings.istem_base_url,
        username=settings.istem_api_username,
        password=settings.istem_api_password,
    )
    app.state.db_pool = pool
    app.state.orchestrator = PaymentOrchestrator(
        db_pool=pool, istem_client=istem_client, adapters=adapters, dry_run=settings.istem_dry_run
    )
    app.state.replay_guard = ReplayGuard(db_pool=pool, max_skew_seconds=settings.replay_window_seconds)
    app.state.reconciler = ReconciliationWorker(db_pool=pool, orchestrator=app.state.orchestrator)
    yield
    await pool.close()


app = FastAPI(
    title="I-STEM Reusable Payment Integration Module",
    version="1.0.0",
    description="Configurable payment middleware for I-STEM Facility Booking Records (FBR).",
    lifespan=lifespan,
)


@app.get("/health", tags=["System"])
async def health() -> dict[str, str]:
    return {"status": "ok", "spec_version": "1.0"}


@app.post("/api/v1/fbr/ingest", tags=["FBR"])
async def ingest_fbr(raw_fbr: dict[str, Any], request: Request) -> dict[str, Any]:
    try:
        fbr = await request.app.state.orchestrator.ingest_fbr(raw_fbr)
        return {"status": "INGESTED", "fbr_number": fbr.fbr_number, "total_payable": str(fbr.total_payable)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/payments/initiate", tags=["Payments"])
async def initiate_payment(
    body: InitiatePaymentBody,
    request: Request,
    x_actor_id: str = Header(default="researcher.sandbox"),
    x_actor_role: str = Header(default="RESEARCHER"),
) -> dict[str, Any]:
    require_role(x_actor_role, {"RESEARCHER", "MAKER", "ADMIN"})
    try:
        return await request.app.state.orchestrator.initiate_payment(
            fbr_number=body.fbr_number,
            adapter_name=body.adapter_name,
            payment_mode=body.payment_mode,
            payment_method=body.payment_method,
            idempotency_key=body.idempotency_key,
            actor_id=x_actor_id,
            metadata=body.metadata,
        )
    except (ValueError, InvalidStateTransitionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
        raise HTTPException(status_code=400, detail=f"Unknown adapter: {adapter_name}")

    cb = await adapter.verify_callback(headers, raw_body)
    if not cb.is_valid:
        raise HTTPException(status_code=401, detail="Invalid gateway webhook signature")

    is_new = await request.app.state.replay_guard.check_and_record(
        event_id=x_event_id, source=adapter_name, timestamp_header=x_timestamp
    )
    if not is_new:
        return {"status": "DUPLICATE_IGNORED", "event_id": x_event_id}

    try:
        return await request.app.state.orchestrator.process_gateway_webhook(
            adapter_name=adapter_name, headers=headers, raw_body=raw_body
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except (ValueError, InvalidStateTransitionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/offline/pending", tags=["Maker-Checker"])
async def list_pending_offline(
    request: Request, x_actor_role: str = Header(default="CHECKER")
) -> list[dict[str, Any]]:
    require_role(x_actor_role, {"MAKER", "CHECKER", "ADMIN"})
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
    x_actor_id: str = Header(...),
    x_actor_role: str = Header(...),
) -> dict[str, Any]:
    require_role(x_actor_role, {"CHECKER", "ADMIN"})
    try:
        return await request.app.state.orchestrator.verify_offline_transaction(
            transaction_id=transaction_id, checker_id=x_actor_id, approved=body.approved, remarks=body.remarks
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, InvalidStateTransitionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/transactions/{transaction_id}/refund", tags=["Reconciliation"])
async def refund_transaction(
    transaction_id: UUID,
    body: RefundBody,
    request: Request,
    x_actor_id: str = Header(...),
    x_actor_role: str = Header(...),
) -> dict[str, Any]:
    require_role(x_actor_role, {"ADMIN"})
    try:
        return await request.app.state.orchestrator.refund_transaction(
            transaction_id=transaction_id, actor_id=x_actor_id, reason=body.reason
        )
    except (ValueError, InvalidStateTransitionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/reconcile", tags=["Reconciliation"])
async def run_reconciliation(
    request: Request, x_actor_role: str = Header(default="ADMIN")
) -> dict[str, Any]:
    require_role(x_actor_role, {"ADMIN"})
    return await request.app.state.reconciler.reconcile_all()