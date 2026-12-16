import re
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import json
import time
from typing import Any

import httpx
import pytest

from app.adapters.offline_bank import OfflineBankAdapter
from app.adapters.online_gateway import OnlineGatewayAdapter
from app.adapters.registry import AdapterRegistry
from app.core.orchestrator import PaymentOrchestrator
from app.db.ledger import FinancialLedgerService
from app.db.outbox import TransactionalOutboxService
from app.istem_client.client import IStemSandboxClient
from app.main import app
from app.config import get_settings
from app.security.replay_guard import ReplayGuard
from app.ui.receipt import ReceiptService
from app.ui.simulator import DemoEventBus


class _E2EStore:
    def __init__(self) -> None:
        self.fbr: dict[str, dict[str, Any]] = {}
        self.txns: dict[str, dict[str, Any]] = {}
        self.ledger: list[dict[str, Any]] = []
        self.audits: list[dict[str, Any]] = []
        self.seen_events: set[str] = set()


class _E2EConn:
    def __init__(self, store: _E2EStore) -> None:
        self.store = store

    def transaction(self):
        class _Tx:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
        return _Tx()

    async def execute(self, query: str, *args: Any) -> str:
        q = " ".join(query.lower().split())
        if q.startswith("insert into "):
            cols = [c.strip() for c in query[query.index("(") + 1 : query.index(")")].split(",")]
            row = dict(zip(cols, args))
            if q.startswith("insert into fbr_records"):
                self.store.fbr[str(row["fbr_number"])] = row
            elif q.startswith("insert into transactions"):
                for col in ("fund_ref_no", "gateway_order_id", "gateway_payment_id", "maker_id", "checker_id", "payment_method", "failure_reason"):
                    row.setdefault(col, None)
                row.setdefault("status", "INITIATED")
                self.store.txns[str(row["transaction_id"])] = row
            elif q.startswith("insert into ledger_entries"):
                row["amount"] = Decimal(str(row["amount"]))
                row.setdefault("created_at", datetime.now(timezone.utc))
                self.store.ledger.append(row)
            elif q.startswith("insert into audit_logs"):
                row.setdefault("created_at", datetime.now(timezone.utc))
                self.store.audits.append(row)
        elif q.startswith("update transactions"):
            row = self.store.txns.get(str(args[-1]))
            if row:
                for col, idx_str in re.findall(r"(\w+)\s*=\s*\$(\d+)", query):
                    idx = int(idx_str) - 1
                    if col != "transaction_id" and idx < len(args) and args[idx] is not None:
                        row[col] = args[idx]
        elif "processed_events" in q and args:
            self.store.seen_events.add(str(args[0]))
        return "OK"

    async def fetchval(self, query: str, *args: Any) -> Any:
        q = query.lower()
        if "select 1" in q:
            return 1
        if "processed_events" in q:
            ev = str(args[0]) if args else "evt"
            if q.lstrip().startswith("select"):
                return 1 if ev in self.store.seen_events else None
            if ev in self.store.seen_events:
                return None
            self.store.seen_events.add(ev)
            return ev
        return None

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        q = " ".join(query.lower().split())
        if "processed_events" in q:
            ev = str(args[0]) if args else "evt"
            if q.lstrip().startswith("select"):
                return {"event_id": ev} if ev in self.store.seen_events else None
            if ev in self.store.seen_events:
                return None
            self.store.seen_events.add(ev)
            return {"event_id": ev}
        if "from fbr_records" in q:
            return self.store.fbr.get(str(args[0]))
        if "from transactions" in q:
            targets = {str(a) for a in args if a is not None}
            for row in self.store.txns.values():
                vals = {
                    str(row.get("transaction_id")), str(row.get("trans_ref_id")),
                    str(row.get("idempotency_key")), str(row.get("gateway_order_id")),
                    str(row.get("gateway_payment_id")), str(row.get("fbr_number")),
                }
                if targets & vals:
                    return row
        return None

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        q = " ".join(query.lower().split())
        if "from ledger_entries" in q and "group by" in q:
            grouped: dict[tuple[str, str], Decimal] = {}
            for e in self.store.ledger:
                key = (e["account"], e["side"])
                grouped[key] = grouped.get(key, Decimal("0.00")) + e["amount"]
            return [{"account": k[0], "side": k[1], "total_amount": v} for k, v in grouped.items()]
        if "from ledger_entries" in q:
            return [e for e in self.store.ledger if str(e["transaction_id"]) == str(args[0])]
        if "from audit_logs" in q:
            return [a for a in self.store.audits if str(a["transaction_id"]) == str(args[0])]
        return []


class _E2EPool:
    def __init__(self) -> None:
        self.store = _E2EStore()

    def acquire(self):
        conn = _E2EConn(self.store)
        class _Ctx:
            async def __aenter__(self): return conn
            async def __aexit__(self, *a): return False
        return _Ctx()

@pytest.mark.asyncio
async def test_end_to_end_clearinghouse_lifecycle(sample_fbr_v1: dict[str, Any]) -> None:
    pool = _E2EPool()
    secret = "e2e_wh_secret_2026"
    gw = OnlineGatewayAdapter(config={"provider": "generic"}, webhook_secret=secret)
    registry = AdapterRegistry({"online_gateway": gw, "offline_bank": OfflineBankAdapter(config={})})

    def istem_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            return httpx.Response(200, json={"token": "e2e-sandbox-jwt"})
        if request.url.path in {"/api/payments/save-payment-details", "/api/payments/callback"}:
            return httpx.Response(200, json={"status": "OK"})
        return httpx.Response(404)

    istem_client = IStemSandboxClient(
        base_url="https://sandbox-api.istem.gov.in", username="sandbox_user",
        password="sandbox_pass", transport=httpx.MockTransport(istem_handler),
    )
    orch = PaymentOrchestrator(db_pool=pool, istem_client=istem_client, adapters=registry, dry_run=False)  # type: ignore[arg-type]
    app.state.db_pool, app.state.adapter_registry, app.state.orchestrator = pool, registry, orch
    app.state.ledger, app.state.outbox = FinancialLedgerService(), TransactionalOutboxService()
    app.state.event_bus, app.state.receipt_service = DemoEventBus(), ReceiptService(signing_secret="e2e_rcpt_secret")
    app.state.replay_guard, app.state.settings = ReplayGuard(pool), get_settings()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://e2e") as client:
        fbr_payload = {**sample_fbr_v1, "fbr_number": "9999777001"}
        fbr_resp = await client.post("/api/v1/fbr/ingest", json=fbr_payload)
        assert fbr_resp.status_code == 200, fbr_resp.text
        gross_str = str(fbr_payload["total_payable"])

        init_res = await client.post(
            "/api/v1/payments/initiate",
            headers={"X-Actor-Id": "res.e2e", "X-Actor-Role": "RESEARCHER", "X-Correlation-ID": "cid-e2e-1"},
            json={"fbr_number": "9999777001", "adapter_name": "online_gateway", "payment_mode": "GATEWAY", "idempotency_key": "idem-e2e-1"},
        )
        assert init_res.status_code == 200
        txn = init_res.json()
        txn_id, order_id = txn["transaction_id"], txn["gateway_order_id"]

        wh_body = json.dumps({"event": "payment.captured", "order_id": order_id, "gateway_order_id": order_id, "payment_id": "pay_e2e_777", "status": "SUCCESS", "amount": gross_str}).encode("utf-8")
        sig = hmac.new(secret.encode("utf-8"), wh_body, hashlib.sha256).hexdigest()
        wh_res = await client.post(
            "/api/v1/webhooks/online_gateway", content=wh_body,
            headers={"Content-Type": "application/json", "X-Event-Id": "evt-e2e-777", "X-Timestamp": str(int(time.time())), "X-Signature": sig, "X-Correlation-ID": "cid-e2e-2"},
        )
        assert wh_res.status_code == 200, wh_res.text
        assert wh_res.json()["status"] == "SUCCESS"

        recon_res = await client.post(
            "/api/v1/reconciliation/settlement-batch", headers={"X-Actor-Role": "CHECKER"},
            json={"provider": "razorpay", "lines": [{"settlement_id": "setl_e2e_1", "gateway_order_id": order_id, "utr": "SBIN202612178888", "gross_amount": gross_str, "gateway_fee": "20.00", "gst_on_fee": "3.60", "net_settled": str(Decimal(gross_str) - Decimal("23.60"))}]},
        )
        assert recon_res.status_code == 200 and recon_res.json()["matched_count"] == 1
        assert (await client.get(f"/api/v1/receipts/{txn_id}")).status_code == 200
        assert "<svg" in (await client.get("/ui/receipts/by-fbr/9999777001")).text
        assert (await client.get("/ui/simulator")).status_code == 200
        assert (await client.get("/api/v1/ledger/trial-balance")).status_code == 200
