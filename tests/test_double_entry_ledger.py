from decimal import Decimal
from typing import Any
from uuid import uuid4
import pytest

from app.core.state_machine import TransactionStatus
from app.db.ledger import (
    EntrySide,
    FinancialLedgerService,
    LedgerAccount,
    build_settlement_journal,
)


class _LedgerFakeConn:
    def __init__(self) -> None:
        self.inserts: list[tuple[str, tuple[Any, ...]]] = []
        self.agg_rows: list[dict[str, Any]] = []

    async def execute(self, query: str, *args: Any) -> str:
        self.inserts.append((query, args))
        return "INSERT 0 1"

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        return self.agg_rows


def test_cgst_sgst_and_igst_journal_balancing() -> None:
    txn_id = uuid4()
    cgst_entry = build_settlement_journal(
        transaction_id=txn_id,
        fbr_number="9999000123",
        adapter_name="online_gateway",
        payment_mode="GATEWAY",
        amount_paid=Decimal("1180.00"),
        fbr_record={
            "base_amount": Decimal("1000.00"),
            "gst_type": "CGST_SGST",
            "gst_amount": Decimal("180.00"),
            "tds_amount": Decimal("0.00"),
        },
    )
    cgst_entry.validate_balanced()
    debits = sum((p.amount for p in cgst_entry.postings if p.side == EntrySide.DEBIT), Decimal("0.00"))
    credits = sum((p.amount for p in cgst_entry.postings if p.side == EntrySide.CREDIT), Decimal("0.00"))
    assert debits == credits == Decimal("1180.00")
    accounts = {p.account: p.amount for p in cgst_entry.postings}
    assert accounts[LedgerAccount.CGST_PAYABLE] == Decimal("90.00")
    assert accounts[LedgerAccount.SGST_PAYABLE] == Decimal("90.00")
    assert accounts[LedgerAccount.ISTEM_FACILITY_REVENUE] == Decimal("1000.00")

    igst_entry = build_settlement_journal(
        transaction_id=txn_id,
        fbr_number="9999000124",
        adapter_name="grant_ledger",
        payment_mode="GRANT_LEDGER",
        amount_paid=Decimal("2360.00"),
        fbr_record={"gst_type": "IGST", "gst_amount": Decimal("360.00")},
    )
    igst_entry.validate_balanced()
    igst_map = {p.account: p.amount for p in igst_entry.postings}
    assert igst_map[LedgerAccount.GRANT_ESCROW] == Decimal("2360.00")
    assert igst_map[LedgerAccount.IGST_PAYABLE] == Decimal("360.00")
    assert igst_map[LedgerAccount.ISTEM_FACILITY_REVENUE] == Decimal("2000.00")


@pytest.mark.asyncio
async def test_ledger_service_records_settlement_reversal_and_trial_balance() -> None:
    svc = FinancialLedgerService()
    conn = _LedgerFakeConn()
    txn = {
        "transaction_id": uuid4(),
        "fbr_number": "9999000123",
        "adapter_name": "online_gateway",
        "payment_mode": "GATEWAY",
        "amount_paid": Decimal("1180.00"),
    }
    fbr = {"gst_type": "CGST_SGST", "gst_amount": Decimal("180.00")}

    settled = await svc.record_status_entry(
        conn, txn_row=txn, new_status=TransactionStatus.SUCCESS, fbr_row=fbr  # type: ignore[arg-type]
    )
    assert settled is not None and len(conn.inserts) == 4

    reversed_entry = await svc.record_status_entry(
        conn, txn_row=txn, new_status=TransactionStatus.REVERSED, fbr_row=fbr  # type: ignore[arg-type]
    )
    assert reversed_entry is not None and len(conn.inserts) == 8

    # Simulate balanced ledger totals for trial balance verification
    conn.agg_rows = [
        {"account": "GATEWAY_CLEARING", "side": "DEBIT", "total_amount": Decimal("1180.00")},
        {"account": "GATEWAY_CLEARING", "side": "CREDIT", "total_amount": Decimal("1180.00")},
        {"account": "REFUND_CLEARING", "side": "DEBIT", "total_amount": Decimal("1180.00")},
        {"account": "REFUND_CLEARING", "side": "CREDIT", "total_amount": Decimal("1180.00")},
        {"account": "ISTEM_FACILITY_REVENUE", "side": "CREDIT", "total_amount": Decimal("1000.00")},
        {"account": "ISTEM_FACILITY_REVENUE", "side": "DEBIT", "total_amount": Decimal("1000.00")},
        {"account": "CGST_PAYABLE", "side": "CREDIT", "total_amount": Decimal("90.00")},
        {"account": "CGST_PAYABLE", "side": "DEBIT", "total_amount": Decimal("90.00")},
        {"account": "SGST_PAYABLE", "side": "CREDIT", "total_amount": Decimal("90.00")},
        {"account": "SGST_PAYABLE", "side": "DEBIT", "total_amount": Decimal("90.00")},
    ]
    report = await svc.get_trial_balance(conn)  # type: ignore[arg-type]
    assert report.is_balanced is True
    assert report.total_debits == report.total_credits == Decimal("3540.00")
