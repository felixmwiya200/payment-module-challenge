from decimal import Decimal
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.exceptions import register_exception_handlers
from app.reconciliation.settlement_engine import MatchClassification, settlement_router


class _ReconFakeConn:
    def __init__(self, txns: list[dict[str, Any]]) -> None:
        self.txns = txns

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        target = str(args[0])
        q = query.lower()
        for t in self.txns:
            if ("fund_ref_no" in q or "gateway_payment_id" in q) and target in {
                str(t.get("fund_ref_no")),
                str(t.get("gateway_payment_id")),
            }:
                return t
            if "gateway_order_id" in q and str(t.get("gateway_order_id")) == target:
                return t
            if "fbr_number" in q and str(t.get("fbr_number")) == target:
                return t
        return None


def test_three_way_settlement_batch_and_csv_reconciliation() -> None:
    tx1_id, tx2_id = uuid4(), uuid4()
    conn = _ReconFakeConn(
        [
            {
                "transaction_id": tx1_id,
                "fbr_number": "9999000101",
                "gateway_payment_id": "pay_rzp_101",
                "gateway_order_id": "order_rzp_101",
                "amount_paid": Decimal("1180.00"),
                "status": "SUCCESS",
            },
            {
                "transaction_id": tx2_id,
                "fbr_number": "9999000102",
                "gateway_payment_id": "pay_rzp_102",
                "gateway_order_id": "order_rzp_102",
                "amount_paid": Decimal("2360.00"),
                "status": "SUCCESS",
            },
        ]
    )

    class _Pool:
        def acquire(self):
            class _Ctx:
                async def __aenter__(self): return conn
                async def __aexit__(self, *a): return False
            return _Ctx()

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(settlement_router)
    app.state.db_pool = _Pool()

    client = TestClient(app)

    # 1. RBAC blocks RESEARCHER
    denied = client.post(
        "/api/v1/reconciliation/settlement-batch",
        headers={"X-Actor-Role": "RESEARCHER"},
        json={"provider": "razorpay", "lines": []},
    )
    assert denied.status_code == 403

    # 2. JSON batch with matched line, amount drift line, and unmatched line
    res = client.post(
        "/api/v1/reconciliation/settlement-batch",
        headers={"X-Actor-Role": "CHECKER"},
        json={
            "provider": "razorpay",
            "lines": [
                {
                    "settlement_id": "setl_001",
                    "gateway_payment_id": "pay_rzp_101",
                    "utr": "HDFC202612170001",
                    "gross_amount": "1180.00",
                    "gateway_fee": "20.00",
                    "gst_on_fee": "3.60",
                    "net_settled": "1156.40",
                },
                {
                    "settlement_id": "setl_002",
                    "gateway_payment_id": "pay_rzp_102",
                    "utr": "HDFC202612170001",
                    "gross_amount": "2300.00",
                    "gateway_fee": "40.00",
                    "gst_on_fee": "7.20",
                    "net_settled": "2252.80",
                },
                {
                    "settlement_id": "setl_003",
                    "gateway_payment_id": "pay_unknown_999",
                    "utr": "HDFC202612170002",
                    "gross_amount": "500.00",
                    "net_settled": "500.00",
                },
            ],
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["matched_count"] == 1
    assert body["variance_count"] == 1
    assert body["unmatched_count"] == 1
    assert Decimal(str(body["total_mdr_fees"])) == Decimal("20.00")
    assert Decimal(str(body["total_gst_itc"])) == Decimal("3.60")
    assert Decimal(str(body["utr_summary"]["HDFC202612170001"])) == Decimal("1156.40")
    assert body["results"][0]["classification"] == MatchClassification.MATCHED.value
    assert len(body["results"][0]["mdr_journal_lines"]) == 4
    assert body["results"][1]["classification"] == MatchClassification.AMOUNT_DRIFT.value
    assert body["results"][2]["classification"] == MatchClassification.UNMATCHED_SETTLEMENT.value

    # 3. Raw CSV settlement upload
    csv_payload = (
        "settlement_id,gateway_payment_id,utr,gross_amount,gateway_fee,gst_on_fee,net_settled\n"
        "setl_csv_1,pay_rzp_102,ICIC202612179999,2360.00,40.00,7.20,2312.80\n"
    )
    csv_res = client.post(
        "/api/v1/reconciliation/settlement-csv?provider=razorpay",
        headers={"Content-Type": "text/plain", "X-Actor-Role": "ADMIN"},
        content=csv_payload,
    )
    assert csv_res.status_code == 200
    assert csv_res.json()["matched_count"] == 1
    assert Decimal(str(csv_res.json()["total_net_bank_credit"])) == Decimal("2312.80")
