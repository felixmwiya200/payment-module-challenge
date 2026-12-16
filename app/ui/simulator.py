import asyncio
import base64
from collections import deque
from datetime import datetime, timezone
import hashlib
import hmac
import json
import time
from typing import Any, Literal
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, StreamingResponse
import httpx
from pydantic import BaseModel, Field

from app.core.exceptions import get_correlation_id

simulator_router = APIRouter(tags=["Demo Simulator & Live Stream"])


class DemoEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    category: str
    title: str
    status: str
    correlation_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class DemoEventBus:
    def __init__(self, maxlen: int = 100) -> None:
        self._history: deque[DemoEvent] = deque(maxlen=maxlen)
        self._subscribers: set[asyncio.Queue[DemoEvent]] = set()

    def publish(self, event: DemoEvent) -> DemoEvent:
        self._history.append(event)
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(event)
        return event

    def history(self, limit: int = 25) -> list[dict[str, Any]]:
        items = list(self._history)[-max(1, limit) :]
        return [e.model_dump(mode="json") for e in reversed(items)]

    def subscribe(self) -> asyncio.Queue[DemoEvent]:
        q: asyncio.Queue[DemoEvent] = asyncio.Queue(maxsize=50)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[DemoEvent]) -> None:
        self._subscribers.discard(q)


def _get_event_bus(request: Request) -> DemoEventBus:
    bus = getattr(request.app.state, "event_bus", None)
    if bus is None:
        bus = DemoEventBus()
        request.app.state.event_bus = bus
    return bus


class WebhookSimulationRequest(BaseModel):
    adapter_name: str = "online_gateway"
    provider: Literal["generic", "razorpay", "cashfree", "phonepe"] = "generic"
    scenario: Literal["VALID_CAPTURED", "PAYMENT_FAILED", "TAMPERED_HMAC", "REPLAY_ATTACK"] = "VALID_CAPTURED"
    gateway_order_id: str = "order_demo_2026_01"
    gateway_payment_id: str = "pay_demo_2026_99"
    amount: str = "11800.00"

def _build_signed_webhook(
    *, provider: str, scenario: str, secret: str, gateway_order_id: str, gateway_payment_id: str, amount: str
) -> tuple[bytes, dict[str, str]]:
    now_ts = int(time.time())
    ts_str = str(now_ts - 600) if scenario == "REPLAY_ATTACK" else str(now_ts)
    event_id = f"sim-evt-{uuid.uuid4().hex[:12]}"
    is_failed = scenario == "PAYMENT_FAILED"
    status_val = ("failed" if provider == "razorpay" else "FAILED") if is_failed else (
        "captured" if provider == "razorpay" else ("PAID" if provider == "cashfree" else ("COMPLETED" if provider == "phonepe" else "SUCCESS"))
    )
    payload_obj = {
        "event": "payment.failed" if is_failed else "payment.captured",
        "order_id": gateway_order_id,
        "gateway_order_id": gateway_order_id,
        "payment_id": gateway_payment_id,
        "gateway_payment_id": gateway_payment_id,
        "status": status_val,
        "amount": amount,
        "currency": "INR",
    }
    raw_body = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")
    headers: dict[str, str] = {"Content-Type": "application/json", "X-Event-Id": event_id, "X-Timestamp": ts_str}

    if scenario == "TAMPERED_HMAC":
        headers.update({"X-Signature": "0" * 64, "X-Webhook-Signature": "0" * 64, "X-Razorpay-Signature": "0" * 64, "x-webhook-timestamp": ts_str, "x-webhook-signature": "tampered==", "X-VERIFY": "0" * 64 + "###1"})
        return raw_body, headers

    if provider == "razorpay":
        headers["X-Razorpay-Signature"] = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    elif provider == "cashfree":
        signed_msg = f"{ts_str}.".encode("utf-8") + raw_body
        headers["x-webhook-timestamp"] = ts_str
        headers["x-webhook-signature"] = base64.b64encode(hmac.new(secret.encode("utf-8"), signed_msg, hashlib.sha256).digest()).decode("utf-8")
    elif provider == "phonepe":
        b64_payload = base64.b64encode(raw_body)
        headers["X-VERIFY"] = hashlib.sha256(b64_payload + b"/pg/v1/status" + secret.encode("utf-8")).hexdigest() + "###1"
    else:
        headers["X-Signature"] = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return raw_body, headers


@simulator_router.get("/api/v1/ui/events/history")
async def get_event_history(request: Request, limit: int = 25) -> dict[str, Any]:
    return {"events": _get_event_bus(request).history(limit=limit)}


@simulator_router.get("/api/v1/ui/events/stream")
async def stream_live_events(request: Request, max_events: int | None = None) -> StreamingResponse:
    bus = _get_event_bus(request)
    queue = bus.subscribe()

    async def event_generator():
        sent = 0
        try:
            welcome = DemoEvent(category="SYSTEM", title="SSE stream connected", status="CONNECTED", correlation_id=get_correlation_id())
            yield f"data: {welcome.model_dump_json()}\n\n"
            sent += 1
            if max_events is not None and sent >= max_events:
                return
            while not await request.is_disconnected():
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {ev.model_dump_json()}\n\n"
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

@simulator_router.post("/api/v1/ui/simulator/seed-demo")
async def seed_demo_fbr_and_payment(request: Request) -> dict[str, Any]:
    bus = _get_event_bus(request)
    suffix = uuid.uuid4().hex[:6].upper()
    fbr_number = f"9999{int(time.time()) % 1000000:06d}"
    fbr_payload = {
        "fbr_number": fbr_number, "request_id": 700100 + (int(time.time()) % 1000), "bkg_confirmation_id": 800200,
        "cust_inst_id": 42, "res_usr_id": 108, "base_amount": "10000.00", "gst_type": "CGST_SGST",
        "gst_amount": "1800.00", "tds_amount": "0.00", "total_payable": "11800.00", "status": "PENDING",
    }
    init_payload = {"fbr_number": fbr_number, "adapter_name": "online_gateway", "payment_mode": "GATEWAY", "idempotency_key": f"demo-seed-{suffix}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request.app), base_url="http://demo-simulator") as client:
        fbr_res = await client.post("/api/v1/fbr/ingest", json=fbr_payload)
        init_res = await client.post("/api/v1/payments/initiate", headers={"X-Actor-Id": "researcher.demo", "X-Actor-Role": "RESEARCHER"}, json=init_payload)

    init_body = init_res.json() if init_res.headers.get("content-type", "").startswith("application/json") else {}
    gateway_order_id = init_body.get("gateway_order_id") or f"order_demo_{suffix}"
    bus.publish(DemoEvent(
        category="DEMO_SEED", title=f"Seeded FBR {fbr_number} (INR 11,800 incl. CGST/SGST)",
        status="READY" if init_res.status_code == 200 else f"HTTP_{init_res.status_code}",
        correlation_id=init_res.headers.get("X-Correlation-ID"), details={"fbr_number": fbr_number, "gateway_order_id": gateway_order_id},
    ))
    return {"fbr_status": fbr_res.status_code, "initiate_status": init_res.status_code, "fbr_number": fbr_number, "gateway_order_id": gateway_order_id, "transaction": init_body}


@simulator_router.post("/api/v1/ui/simulator/webhook")
async def simulate_gateway_webhook(request: Request, sim: WebhookSimulationRequest) -> dict[str, Any]:
    bus = _get_event_bus(request)
    orch = getattr(request.app.state, "orchestrator", None)
    adapter = getattr(orch, "adapters", {}).get(sim.adapter_name) if orch is not None else None
    secret = getattr(adapter, "webhook_secret", None) or "test_webhook_secret"

    raw_body, headers = _build_signed_webhook(
        provider=sim.provider, scenario=sim.scenario, secret=secret,
        gateway_order_id=sim.gateway_order_id, gateway_payment_id=sim.gateway_payment_id, amount=sim.amount,
    )
    t0 = time.perf_counter()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request.app), base_url="http://demo-simulator") as client:
        resp = await client.post(f"/api/v1/webhooks/{sim.adapter_name}", content=raw_body, headers=headers)
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    try:
        resp_body: Any = resp.json()
    except Exception:
        resp_body = resp.text

    cid = resp.headers.get("X-Correlation-ID")
    bus.publish(DemoEvent(
        category="SECURITY_GUARD" if sim.scenario in {"TAMPERED_HMAC", "REPLAY_ATTACK"} else "WEBHOOK_SIMULATION",
        title=f"{sim.provider.upper()} [{sim.scenario}] -> HTTP {resp.status_code}",
        status="BLOCKED" if resp.status_code >= 400 else "SETTLED",
        correlation_id=cid, details={"adapter": sim.adapter_name, "gateway_order_id": sim.gateway_order_id, "latency_ms": latency_ms},
    ))
    return {"scenario": sim.scenario, "provider": sim.provider, "http_status": resp.status_code, "latency_ms": latency_ms, "correlation_id": cid, "response": resp_body}


SIMULATOR_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"/><title>I-STEM Live Webhook Simulator</title>
<style>
  body{margin:0;background:#0b1120;color:#f3f4f6;font-family:system-ui,sans-serif;padding:20px}
  .grid{display:grid;grid-template-columns:1.1fr 1fr;gap:16px}
  .card{background:#111827;border:1px solid #1f2937;border-radius:10px;padding:16px}
  h1{font-size:1.2rem;margin:0 0 12px} h2{font-size:.9rem;color:#38bdf8;margin:0 0 10px;text-transform:uppercase}
  .row{display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap}
  input,select{background:#0f172a;border:1px solid #1f2937;color:#f3f4f6;padding:8px;border-radius:6px;flex:1}
  button{border:none;border-radius:6px;padding:8px 12px;font-weight:600;cursor:pointer;background:#38bdf8;color:#090d16}
  button.ok{background:#22c55e} button.warn{background:#f59e0b} button.err{background:#ef4444;color:#fff}
  pre{background:#070b14;border:1px solid #1f2937;padding:10px;border-radius:6px;font-size:.78rem;overflow:auto;max-height:220px}
  .ev{background:#0f172a;border-left:3px solid #38bdf8;padding:8px;margin-bottom:8px;border-radius:4px;font-size:.82rem}
  .ev.BLOCKED{border-left-color:#ef4444} .ev.SETTLED,.ev.READY{border-left-color:#22c55e}
</style></head><body>
  <h1>I-STEM FBR v1.0 Financial Clearinghouse &mdash; Live Operations Console (<span id="sseStatus">SSE: CONNECTING</span>)</h1>
  <div class="grid">
    <div class="card"><h2>1. Interactive Webhook Simulator</h2>
      <div class="row"><button onclick="seedDemo()">Seed FBR + Pending Txn (INR 11,800)</button><button class="ok" onclick="openReceipt()">Open Printable QR Receipt</button></div>
      <div class="row"><select id="provider"><option value="generic">Generic HMAC-SHA256</option><option value="razorpay">Razorpay</option><option value="cashfree">Cashfree</option><option value="phonepe">PhonePe</option></select><input id="orderId" value="order_demo_2026_01"/><input id="fbrNum" placeholder="FBR Number"/></div>
      <div class="row"><button class="ok" onclick="fireWebhook('VALID_CAPTURED')">Valid Capture (200)</button><button class="warn" onclick="fireWebhook('PAYMENT_FAILED')">Gateway Failure</button><button class="err" onclick="fireWebhook('TAMPERED_HMAC')">Tampered HMAC (401)</button><button class="err" onclick="fireWebhook('REPLAY_ATTACK')">Stale Replay (401)</button></div>
      <pre id="simOutput">Ready...</pre>
    </div>
    <div class="card"><h2>2. Live SSE Event Stream</h2><div id="eventFeed"></div></div>
  </div>
  <div class="grid" style="margin-top:16px">
    <div class="card"><h2>3. Double-Entry Trial Balance</h2><pre id="ledgerOut">Loading...</pre></div>
    <div class="card"><h2>4. Circuit Breakers</h2><pre id="circuitOut">Loading...</pre></div>
  </div>
<script>
  const es = new EventSource('/api/v1/ui/events/stream');
  es.onopen = () => document.getElementById('sseStatus').textContent = 'SSE: LIVE';
  es.onmessage = (m) => { const ev = JSON.parse(m.data); const d = document.createElement('div'); d.className = 'ev ' + (ev.status||''); d.innerHTML = '<strong>['+ev.category+']</strong> '+ev.title+'<br><small>'+ev.timestamp+'</small>'; document.getElementById('eventFeed').prepend(d); refreshTelemetry(); };
  async function seedDemo(){ const d = await (await fetch('/api/v1/ui/simulator/seed-demo',{method:'POST'})).json(); if(d.gateway_order_id) document.getElementById('orderId').value=d.gateway_order_id; if(d.fbr_number) document.getElementById('fbrNum').value=d.fbr_number; document.getElementById('simOutput').textContent=JSON.stringify(d,null,2); }
  async function fireWebhook(scenario){ const r = await fetch('/api/v1/ui/simulator/webhook',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({provider:document.getElementById('provider').value,scenario,gateway_order_id:document.getElementById('orderId').value})}); document.getElementById('simOutput').textContent=JSON.stringify(await r.json(),null,2); }
  function openReceipt(){ const f=document.getElementById('fbrNum').value.trim(); if(f) window.open('/ui/receipts/by-fbr/'+encodeURIComponent(f),'_blank'); }
  async function refreshTelemetry(){ const [tb,c]=await Promise.all([fetch('/api/v1/ledger/trial-balance').then(r=>r.json()).catch(e=>({error:String(e)})),fetch('/api/v1/resilience/circuits').then(r=>r.json()).catch(e=>({error:String(e)}))]); document.getElementById('ledgerOut').textContent=JSON.stringify(tb,null,2); document.getElementById('circuitOut').textContent=JSON.stringify(c,null,2); }
  refreshTelemetry();
</script></body></html>"""


@simulator_router.get("/ui/simulator", response_class=HTMLResponse)
async def render_simulator_console() -> HTMLResponse:
    return HTMLResponse(content=SIMULATOR_HTML)
