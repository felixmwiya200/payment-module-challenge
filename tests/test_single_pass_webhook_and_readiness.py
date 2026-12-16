from datetime import datetime, timezone
from decimal import Decimal
import time
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.online_gateway import OnlineGatewayAdapter
from app.adapters.registry import AdapterRegistry
from app.core.exceptions import register_exception_handlers
from app.core.orchestrator import PaymentOrchestrator
from app.core.state_machine import PaymentMode, TransactionStatus
from app.main import app as main_app, gateway_webhook, readiness
from app.security.replay_guard import ReplayGuard
import hashlib
import hmac


class _FakePool:
    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy

    def acquire(self):
        pool = self

        class _Ctx:
            async def __aenter__(self):
                if not pool.healthy:
                    raise RuntimeError("DB unreachable")
                return self

            async def __aexit__(self, *args):
                return False

            async def fetchval(self, query: str):
                return 1

        return _Ctx()


def test_readiness_endpoint_healthy_and_degraded() -> None:
    app = FastAPI()
    register_exception_handlers(app)
    app.add_api_route("/health/ready", readiness, methods=["GET"])

    gw = OnlineGatewayAdapter(config={"provider": "razorpay"}, webhook_secret="sec_test")
    app.state.adapter_registry = AdapterRegistry({"online_gateway": gw})
    app.state.db_pool = _FakePool(healthy=True)

    client = TestClient(app)
    ok_res = client.get("/health/ready", headers={"X-Correlation-ID": "ready-check-1"})
    assert ok_res.status_code == 200
    assert ok_res.headers["X-Correlation-ID"] == "ready-check-1"
    body = ok_res.json()
    assert body["status"] == "ok"
    assert body["database_connected"] is True
    assert body["adapters"] == [
        {"adapter_name": "online_gateway", "payment_mode": "GATEWAY", "enabled": True}
    ]

    app.state.db_pool = _FakePool(healthy=False)
    deg_res = client.get("/health/ready")
    assert deg_res.status_code == 503
    assert deg_res.json()["status"] == "degraded"
    assert deg_res.json()["database_connected"] is False


def test_gateway_webhook_verifies_signature_single_pass() -> None:
    app = FastAPI()
    register_exception_handlers(app)
    app.add_api_route("/api/v1/webhooks/{adapter_name}", gateway_webhook, methods=["POST"])

    secret = "whsec_single_pass_test"
    adapter = OnlineGatewayAdapter(config={"provider": "generic"}, webhook_secret=secret)
    spy_verify = AsyncMock(wraps=adapter.verify_callback)
    adapter.verify_callback = spy_verify  # type: ignore[method-assign]

    orch = PaymentOrchestrator(
        db_pool=_FakePool(),  # type: ignore[arg-type]
        istem_client=AsyncMock(),  # type: ignore[arg-type]
        adapters=AdapterRegistry({"online_gateway": adapter}),
        dry_run=True,
    )
    orch.process_gateway_webhook = AsyncMock(  # type: ignore[method-assign]
        return_value={"status": "SUCCESS", "transaction_id": str(uuid4())}
    )

    replay_guard = ReplayGuard(db_pool=_FakePool(), max_skew_seconds=300)  # type: ignore[arg-type]
    replay_guard.check_and_record = AsyncMock(return_value=True)  # type: ignore[method-assign]

    app.state.orchestrator = orch
    app.state.replay_guard = replay_guard

    payload = b'{"trans_ref_id":"TXN-SP-1","status":"SUCCESS","amount_paid":"1180.00"}'
    sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    ts = str(int(time.time()))

    client = TestClient(app)
    res = client.post(
        "/api/v1/webhooks/online_gateway",
        content=payload,
        headers={
            "X-Signature": sig,
            "X-Event-Id": "evt-single-pass-1",
            "X-Timestamp": ts,
            "X-Correlation-ID": "wh-trace-77",
        },
    )
    assert res.status_code == 200
    assert res.headers["X-Correlation-ID"] == "wh-trace-77"
    assert spy_verify.await_count == 1
    assert orch.process_gateway_webhook.await_args.kwargs["verified_callback"].is_valid is True


def test_main_app_exposes_readiness_route() -> None:
    paths = {getattr(route, "path", None) for route in main_app.routes}
    assert "/health/ready" in paths

