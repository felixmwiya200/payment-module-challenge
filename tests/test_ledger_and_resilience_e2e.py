from decimal import Decimal
from unittest.mock import AsyncMock
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.adapters.online_gateway import OnlineGatewayAdapter
from app.adapters.registry import AdapterRegistry
from app.core.exceptions import register_exception_handlers
from app.core.orchestrator import PaymentOrchestrator
from app.core.resilience import CircuitBreakerRegistry
from app.db.ledger import FinancialLedgerService
from app.main import get_ledger_trial_balance, list_circuit_breakers, readiness


class _StubPool:
    def __init__(self, *, rows=None, healthy: bool = True) -> None:
        self.rows = rows or []
        self.healthy = healthy

    def acquire(self):
        pool = self

        class _Ctx:
            async def __aenter__(self):
                if not pool.healthy:
                    raise RuntimeError("DB down")
                return self

            async def __aexit__(self, *args):
                return False

            async def fetchval(self, query: str):
                return 1

            async def fetch(self, query: str, *args):
                return pool.rows

        return _Ctx()


def test_trial_balance_and_circuits_endpoints() -> None:
    app = FastAPI()
    register_exception_handlers(app)
    app.add_api_route("/health/ready", readiness, methods=["GET"])
    app.add_api_route("/api/v1/ledger/trial-balance", get_ledger_trial_balance, methods=["GET"])
    app.add_api_route("/api/v1/resilience/circuits", list_circuit_breakers, methods=["GET"])

    gw = OnlineGatewayAdapter(config={"provider": "razorpay"}, webhook_secret="wh_sec")
    circuits = CircuitBreakerRegistry()
    cb = circuits.get_or_create("istem_callback")
    cb.record_failure(RuntimeError("502 bad gateway"))

    app.state.db_pool = _StubPool(
        rows=[
            {"account": "GATEWAY_CLEARING", "side": "DEBIT", "total_amount": Decimal("1180.00")},
            {"account": "ISTEM_FACILITY_REVENUE", "side": "CREDIT", "total_amount": Decimal("1000.00")},
            {"account": "CGST_PAYABLE", "side": "CREDIT", "total_amount": Decimal("90.00")},
            {"account": "SGST_PAYABLE", "side": "CREDIT", "total_amount": Decimal("90.00")},
        ]
    )
    app.state.adapter_registry = AdapterRegistry({"online_gateway": gw})
    app.state.ledger = FinancialLedgerService()
    app.state.circuits = circuits

    client = TestClient(app)

    tb = client.get("/api/v1/ledger/trial-balance")
    assert tb.status_code == 200
    tb_data = tb.json()
    assert tb_data["is_balanced"] is True
    assert Decimal(str(tb_data["tax_summary"]["cgst_payable"])) == Decimal("90.00")
    assert Decimal(str(tb_data["tax_summary"]["sgst_payable"])) == Decimal("90.00")

    circ = client.get("/api/v1/resilience/circuits")
    assert circ.status_code == 200
    assert circ.json()["circuits"][0]["name"] == "istem_callback"
    assert circ.json()["circuits"][0]["failure_count"] == 1

    ready_res = client.get("/health/ready")
    assert ready_res.status_code == 200
    assert ready_res.json()["circuits"][0]["name"] == "istem_callback"


@pytest.mark.asyncio
async def test_orchestrator_exposes_ledger_and_circuit_registry() -> None:
    orch = PaymentOrchestrator(
        db_pool=_StubPool(),  # type: ignore[arg-type]
        istem_client=AsyncMock(),  # type: ignore[arg-type]
        adapters={},
        dry_run=True,
    )
    assert isinstance(orch.ledger, FinancialLedgerService)
    assert isinstance(orch.circuits, CircuitBreakerRegistry)
