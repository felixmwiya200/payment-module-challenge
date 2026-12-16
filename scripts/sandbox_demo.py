"""End-to-end HTTP demonstration using the FastAPI ASGI app, mock I-STEM transport, and in-memory store."""

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
from urllib.parse import parse_qs

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.adapters.grant_ledger import GrantLedgerAdapter
from app.adapters.offline_bank import OfflineBankAdapter
from app.adapters.online_gateway import OnlineGatewayAdapter
from app.config import Settings
from app.core.orchestrator import PaymentOrchestrator
from app.istem_client.client import IStemSandboxClient
from app.main import app
from app.reconciliation.worker import ReconciliationWorker
from app.security.replay_guard import ReplayGuard
from app.security.signatures import compute_hmac_sha256
from tests.test_maker_checker_routes import _FakePool


SAMPLE_FBR = {
    "fbr_number": "9999000123",
    "request_id": 100123,
    "bkg_confirmation_id": 200456,
    "cust_inst_id": 42,
    "equip_id": 1001,
    "res_usr_id": 7781,
    "user_cat": "EXTERNAL_ACADEMIC",
    "fbr_stage": "SLOT_ALLOCATED",
    "invoice_info": "REGULAR",
    "user_gstin": "",
    "rate_per_unit": "250.00",
    "usage_units": 4,
    "usage_amount": "1000.00",
    "additional_amount": "0.00",
    "other_amount": "0.00",
    "discount_amount": "0.00",
    "base_amount": "1000.00",
    "gst_type": "INTRASTATE",
    "cgst_rate": "9.00",
    "cgst_amount": "90.00",
    "sgst_rate": "9.00",
    "sgst_amount": "90.00",
    "igst_rate": "18.00",
    "igst_amount": "0.00",
    "gst_amount": "180.00",
    "tds_rate": "0.00",
    "tds_amount": "0.00",
    "total_payable": "1180.00",
}


async def main() -> None:
    pool = _FakePool()
    pool.store.grant_ledgers["DST-MAT-2026"] = {
        "grant_code": "DST-MAT-2026",
        "available_balance": Decimal("5000.00"),
        "is_active": True,
    }
    istem_callbacks: list[dict[str, str]] = []

    def istem_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            return httpx.Response(200, json={"token": "demo-jwt-token"})
        if request.url.path == "/api/payments/save-payment-details":
            return httpx.Response(200, json={"status": "SAVED"})
        if request.url.path == "/api/payments/callback":
            parsed = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()}
            istem_callbacks.append(parsed)
            return httpx.Response(200, json={"status": "RECEIVED"})
        return httpx.Response(404)

    webhook_secret = "demo_webhook_secret"
    istem_client = IStemSandboxClient(
        base_url="https://sandbox-api.istem.gov.in",
        username="sandbox_user",
        password="sandbox_pass",
        transport=httpx.MockTransport(istem_handler),
    )
    adapters = {
        "online_gateway": OnlineGatewayAdapter(config={}, webhook_secret=webhook_secret),
        "offline_bank": OfflineBankAdapter(config={}),
        "grant_ledger": GrantLedgerAdapter(config={"require_checker_approval": True}, db_pool=pool),  # type: ignore[arg-type]
    }
    orchestrator = PaymentOrchestrator(
        db_pool=pool,  # type: ignore[arg-type]
        istem_client=istem_client,
        adapters=adapters,
        dry_run=False,
    )
    app.state.db_pool = pool
    app.state.orchestrator = orchestrator
    app.state.replay_guard = ReplayGuard(db_pool=pool, max_skew_seconds=300)  # type: ignore[arg-type]
    app.state.reconciler = ReconciliationWorker(db_pool=pool, orchestrator=orchestrator)  # type: ignore[arg-type]
    app.state.settings = Settings()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://demo.local"
    ) as client:
        ingest = await client.post("/api/v1/fbr/ingest", json=SAMPLE_FBR)
        print("1. FBR ingest:", ingest.status_code, ingest.json())

        gw = await client.post(
            "/api/v1/payments/initiate",
            json={
                "fbr_number": SAMPLE_FBR["fbr_number"],
                "adapter_name": "online_gateway",
                "payment_mode": "GATEWAY",
                "idempotency_key": "demo-gw-1",
            },
        )
        gw_data = gw.json()
        print("2. Gateway initiated:", gw.status_code, gw_data["status"], gw_data["gateway_order_id"])

        webhook_body = json.dumps(
            {
                "trans_ref_id": gw_data["trans_ref_id"],
                "gateway_order_id": gw_data["gateway_order_id"],
                "bank_rrn": "UTR-DEMO-001",
                "status": "CAPTURED",
            }
        ).encode("utf-8")
        sig = f"sha256={compute_hmac_sha256(webhook_secret, webhook_body)}"
        wh = await client.post(
            "/api/v1/webhooks/online_gateway",
            content=webhook_body,
            headers={
                "X-Event-Id": "evt-demo-1",
                "X-Timestamp": datetime.now(timezone.utc).isoformat(),
                "X-Signature": sig,
            },
        )
        print("3. Gateway webhook settled:", wh.status_code, wh.json()["status"])

        grant_init = await client.post(
            "/api/v1/payments/initiate",
            headers={"X-Actor-Id": "maker.demo", "X-Actor-Role": "MAKER"},
            json={
                "fbr_number": SAMPLE_FBR["fbr_number"],
                "adapter_name": "grant_ledger",
                "payment_mode": "OFFLINE",
                "payment_method": "CREDIT_NOTE",
                "idempotency_key": "demo-grant-1",
                "metadata": {"grant_code": "DST-MAT-2026"},
            },
        )
        grant_txn_id = grant_init.json()["transaction_id"]
        print(
            "4. Grant initiated:",
            grant_init.status_code,
            grant_init.json()["status"],
            "balance=",
            pool.store.grant_ledgers["DST-MAT-2026"]["available_balance"],
        )

        reject = await client.post(
            f"/api/v1/offline/{grant_txn_id}/verify",
            headers={"X-Actor-Id": "checker.demo", "X-Actor-Role": "CHECKER"},
            json={"approved": False, "remarks": "Demo rejection credits grant back"},
        )
        print(
            "5. Grant rejected & refunded:",
            reject.status_code,
            reject.json()["status"],
            "balance=",
            pool.store.grant_ledgers["DST-MAT-2026"]["available_balance"],
        )

        print("6. Total I-STEM callbacks sent:", len(istem_callbacks))


if __name__ == "__main__":
    asyncio.run(main())
