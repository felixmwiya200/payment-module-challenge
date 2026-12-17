import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.exceptions import CorrelationIdMiddleware, register_exception_handlers
from app.ui.receipt import ReceiptService, receipt_router


class _ReceiptFakeConn:
    def __init__(self, txn: dict[str, Any], fbr: dict[str, Any], ledger: list[dict[str, Any]], audits: list[dict[str, Any]]) -> None:
        self.txn, self.fbr, self.ledger, self.audits = txn, fbr, ledger, audits

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        q = query.lower()
        if "from transactions" in q:
            return self.txn if str(args[0]) in {str(self.txn["transaction_id"]), str(self.txn["fbr_number"])} else None
        if "from fbr_records" in q:
            return self.fbr if str(args[0]) == str(self.fbr["fbr_number"]) else None
        return None

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        q = query.lower()
        if "from ledger_entries" in q:
            return self.ledger
        if "from audit_logs" in q:
            return self.audits
        return []


def test_json_and_printable_html_receipt_with_gst_tds_audit_and_qr() -> None:
    txn_id, fbr_num, now = uuid4(), "9999000888", datetime.now(UTC)
    txn = {
        "transaction_id": txn_id, "trans_ref_id": "SBX889900AA1", "fbr_number": fbr_num, "booking_ref": "300456",
        "status": "SUCCESS", "payment_mode": "GATEWAY", "payment_method": "UPI", "adapter_name": "online_gateway",
        "fund_ref_no": "UTR44556677", "gateway_order_id": "order_rzp_888", "gateway_payment_id": "pay_rzp_999",
        "maker_id": "researcher.1", "checker_id": None, "amount_paid": Decimal("1180.00"),
    }
    fbr = {
        "fbr_number": fbr_num,
        "request_id": 300456,
        "equip_id": 1001,
        "user_gstin": "27AABCS1429B1ZS",
        "base_amount": Decimal("1000.00"),
        "gst_type": "CGST_SGST",
        "gst_amount": Decimal("180.00"),
        "tds_amount": Decimal("20.00"),
        "total_payable": Decimal("1180.00"),
        "raw_payload": json.dumps({"usage_units": 4, "rate_per_unit": "250.00"}),
    }
    ledger = [
        {"account": "GATEWAY_CLEARING", "side": "DEBIT", "amount": Decimal("1180.00"), "narration": "Gateway settlement"},
        {"account": "ISTEM_FACILITY_REVENUE", "side": "CREDIT", "amount": Decimal("1000.00"), "narration": "Facility revenue"},
        {"account": "CGST_PAYABLE", "side": "CREDIT", "amount": Decimal("90.00"), "narration": "CGST accrual"},
        {"account": "SGST_PAYABLE", "side": "CREDIT", "amount": Decimal("90.00"), "narration": "SGST accrual"},
    ]
    audits = [
        {"from_status": "INITIATED", "to_status": "PENDING_GATEWAY", "actor_role": "RESEARCHER", "actor_id": "researcher.1", "details": json.dumps({"correlation_id": "cid-init-001"}), "created_at": now},
        {"from_status": "PENDING_GATEWAY", "to_status": "SUCCESS", "actor_role": "WEBHOOK", "actor_id": "razorpay", "details": json.dumps({"correlation_id": "cid-wh-002"}), "created_at": now},
    ]
    conn = _ReceiptFakeConn(txn, fbr, ledger, audits)

    class _Pool:
        def acquire(self):
            class _Ctx:
                async def __aenter__(self): return conn
                async def __aexit__(self, *a): return False
            return _Ctx()

    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)
    register_exception_handlers(app)
    app.include_router(receipt_router)
    app.state.db_pool = _Pool()
    app.state.receipt_service = ReceiptService(signing_secret="test_receipt_secret")

    client = TestClient(app)
    res_json = client.get(f"/api/v1/receipts/{txn_id}", headers={"X-Correlation-ID": "cid-view-003"})
    assert res_json.status_code == 200
    data = res_json.json()
    assert Decimal(str(data["tax_breakdown"]["cgst_amount"])) == Decimal("90.00")
    assert Decimal(str(data["tax_breakdown"]["tds_amount"])) == Decimal("20.00")
    assert data["correlation_ids"] == ["cid-init-001", "cid-wh-002", "cid-view-003"]
    assert "<svg" in data["qr_verification"]["qr_svg"]
    assert data["amount_in_words"] == "Rupees One Thousand One Hundred and Eighty Only"
    assert data["user_gstin"] == "27AABCS1429B1ZS"
    assert "Equipment #1001" in (data["equipment_summary"] or "")

    assert client.get(f"/api/v1/receipts/by-fbr/{fbr_num}").status_code == 200
    res_html = client.get(f"/ui/receipts/{txn_id}")
    assert (
        res_html.status_code == 200
        and "@media print" in res_html.text
        and "cid-init-001" in res_html.text
        and "Amount in Words" in res_html.text
        and "Institutional Custody" in res_html.text
    )
    assert client.get(f"/api/v1/receipts/{uuid4()}").status_code == 404

    from app.ui.receipt import _compute_tax_breakdown

    interstate = _compute_tax_breakdown(
        {"amount_paid": Decimal("2360.00")},
        {"base_amount": Decimal("2000.00"), "gst_type": "INTERSTATE", "gst_amount": Decimal("360.00"), "total_payable": Decimal("2360.00")},
    )
    assert interstate.cgst_amount == Decimal("0.00")
    assert interstate.sgst_amount == Decimal("0.00")
    assert interstate.igst_amount == Decimal("360.00")
