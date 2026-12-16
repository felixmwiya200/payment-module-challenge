import time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import httpx
import pytest

from app.adapters.online_gateway import OnlineGatewayAdapter
from app.core.exceptions import CorrelationIdMiddleware, register_exception_handlers
from app.ui.simulator import DemoEvent, DemoEventBus, simulator_router


def _make_sim_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)
    register_exception_handlers(app)
    app.include_router(simulator_router)
    gw = OnlineGatewayAdapter(config={"provider": "generic"}, webhook_secret="sim_secret_123")

    class _Orch:
        adapters = {"online_gateway": gw}

    app.state.orchestrator = _Orch()
    app.state.event_bus = DemoEventBus()

    @app.post("/api/v1/webhooks/{adapter_name}")
    async def wh(adapter_name: str, request: Request):
        raw = await request.body()
        headers = {k.lower(): v for k, v in request.headers.items()}
        if abs(int(time.time()) - int(headers.get("x-timestamp", "0"))) > 300:
            return JSONResponse(status_code=401, content={"detail": "Stale"})
        cb = await gw.verify_callback(headers, raw)
        if not cb.is_valid:
            return JSONResponse(status_code=401, content={'detail': 'Invalid signature'})
        return {'status': cb.status.value, 'gateway_order_id': cb.gateway_order_id}

    return app


@pytest.mark.asyncio
async def test_simulator_console_sse_and_webhook_scenarios() -> None:
    app = _make_sim_app()
    client = TestClient(app)
    assert client.get("/ui/simulator").status_code == 200
    app.state.event_bus.publish(DemoEvent(category="TEST", title="Event 1", status="SETTLED"))
    assert client.get("/api/v1/ui/events/history").json()["events"][0]["title"] == "Event 1"

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sim") as ac:
        ok = await ac.post("/api/v1/ui/simulator/webhook", json={"provider": "generic", "scenario": "VALID_CAPTURED", "gateway_order_id": "ord_1"})
        assert ok.status_code == 200 and ok.json()["http_status"] == 200
        fail = await ac.post("/api/v1/ui/simulator/webhook", json={"provider": "generic", "scenario": "PAYMENT_FAILED"})
        assert fail.status_code == 200 and fail.json()["response"]["status"] == "FAILED"
        tamper = await ac.post("/api/v1/ui/simulator/webhook", json={"provider": "generic", "scenario": "TAMPERED_HMAC"})
        assert tamper.json()["http_status"] == 401
        replay = await ac.post("/api/v1/ui/simulator/webhook", json={"provider": "generic", "scenario": "REPLAY_ATTACK"})
        assert replay.json()["http_status"] == 401
        sse = await ac.get("/api/v1/ui/events/stream?max_events=1")
        assert sse.status_code == 200 and "SSE stream connected" in sse.text
