import csv
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
import io
from typing import Any
from uuid import uuid4

import asyncpg
from fastapi import APIRouter, Body, Header, HTTPException, Request
from pydantic import BaseModel, Field

settlement_router = APIRouter(tags=["Three-Way Settlement Reconciliation"])
_CENT = Decimal("0.01")


def _q2(val: Decimal | int | float | str | None) -> Decimal:
    if val is None or str(val).strip() == "":
        return Decimal("0.00")
    return Decimal(str(val)).quantize(_CENT, rounding=ROUND_HALF_UP)


class MatchClassification(str, Enum):
    MATCHED = "MATCHED"
    FEE_VARIANCE = "FEE_VARIANCE"
    AMOUNT_DRIFT = "AMOUNT_DRIFT"
    NOT_SETTLED_IN_LEDGER = "NOT_SETTLED_IN_LEDGER"
    UNMATCHED_SETTLEMENT = "UNMATCHED_SETTLEMENT"


class SettlementLineInput(BaseModel):
    settlement_id: str
    provider: str = "razorpay"
    gateway_payment_id: str | None = None
    gateway_order_id: str | None = None
    fbr_number: str | None = None
    utr: str
    gross_amount: Decimal
    gateway_fee: Decimal = Decimal("0.00")
    gst_on_fee: Decimal = Decimal("0.00")
    net_settled: Decimal


class SettlementBatchRequest(BaseModel):
    provider: str = "razorpay"
    lines: list[SettlementLineInput]


class SettlementLineResult(BaseModel):
    settlement_id: str
    utr: str
    classification: MatchClassification
    transaction_id: str | None = None
    fbr_number: str | None = None
    expected_gross: Decimal = Decimal("0.00")
    reported_gross: Decimal
    gross_drift: Decimal = Decimal("0.00")
    gateway_fee: Decimal = Decimal("0.00")
    gst_on_fee: Decimal = Decimal("0.00")
    net_settled: Decimal = Decimal("0.00")
    mdr_journal_lines: list[dict[str, Any]] = Field(default_factory=list)


class SettlementBatchReport(BaseModel):
    batch_id: str
    reconciled_at: str
    provider: str
    total_lines: int
    matched_count: int
    variance_count: int
    unmatched_count: int
    total_gross_settled: Decimal
    total_mdr_fees: Decimal
    total_gst_itc: Decimal
    total_net_bank_credit: Decimal
    utr_summary: dict[str, Decimal]
    results: list[SettlementLineResult]

def build_mdr_settlement_journal(line: SettlementLineInput) -> list[dict[str, Any]]:
    """Build balanced double-entry postings clearing GATEWAY_CLEARING into Bank, MDR & GST ITC."""
    gross = _q2(line.gross_amount)
    fee = _q2(line.gateway_fee)
    gst_fee = _q2(line.gst_on_fee)
    net = _q2(line.net_settled)
    if gross <= Decimal("0.00"):
        return []

    postings: list[dict[str, Any]] = [
        {"account": "BANK_MAIN_OPERATING", "side": "DEBIT", "amount": str(net), "utr": line.utr},
    ]
    if fee > Decimal("0.00"):
        postings.append({"account": "GATEWAY_MDR_EXPENSE", "side": "DEBIT", "amount": str(fee), "utr": line.utr})
    if gst_fee > Decimal("0.00"):
        postings.append({"account": "GST_INPUT_TAX_CREDIT", "side": "DEBIT", "amount": str(gst_fee), "utr": line.utr})
    postings.append({"account": "GATEWAY_CLEARING", "side": "CREDIT", "amount": str(gross), "utr": line.utr})
    return postings


class ThreeWaySettlementEngine:
    """Reconciles internal transactions, gateway settlement reports, and bank UTR credits."""

    def parse_csv(self, csv_text: str, *, provider: str = "razorpay") -> list[SettlementLineInput]:
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        lines: list[SettlementLineInput] = []
        for idx, row in enumerate(reader, start=1):
            norm = {k.strip().lower(): (v.strip() if v is not None else "") for k, v in row.items() if k}
            gross = _q2(norm.get("gross_amount") or norm.get("amount") or "0.00")
            fee = _q2(norm.get("gateway_fee") or norm.get("fee") or "0.00")
            gst_fee = _q2(norm.get("gst_on_fee") or norm.get("tax") or "0.00")
            net_raw = norm.get("net_settled") or norm.get("net_amount")
            net = _q2(net_raw) if net_raw else _q2(gross - fee - gst_fee)
            lines.append(
                SettlementLineInput(
                    settlement_id=norm.get("settlement_id") or f"setl_csv_{idx}",
                    provider=norm.get("provider") or provider,
                    gateway_payment_id=norm.get("gateway_payment_id") or norm.get("payment_id") or None,
                    gateway_order_id=norm.get("gateway_order_id") or norm.get("order_id") or None,
                    fbr_number=norm.get("fbr_number") or None,
                    utr=norm.get("utr") or f"UTR-MISSING-{idx}",
                    gross_amount=gross,
                    gateway_fee=fee,
                    gst_on_fee=gst_fee,
                    net_settled=net,
                )
            )
        return lines

    async def _lookup_transaction(
        self, conn: asyncpg.Connection, line: SettlementLineInput
    ) -> dict[str, Any] | None:
        if line.gateway_payment_id:
            row = await conn.fetchrow(
                "SELECT * FROM transactions WHERE gateway_payment_id = $1 LIMIT 1",
                line.gateway_payment_id,
            )
            if row:
                return dict(row)
        if line.gateway_order_id:
            row = await conn.fetchrow(
                "SELECT * FROM transactions WHERE gateway_order_id = $1 LIMIT 1",
                line.gateway_order_id,
            )
            if row:
                return dict(row)
        if line.fbr_number:
            row = await conn.fetchrow(
                "SELECT * FROM transactions WHERE fbr_number = $1 ORDER BY created_at DESC LIMIT 1",
                line.fbr_number,
            )
            if row:
                return dict(row)
        return None

    async def reconcile_batch(
        self,
        conn: asyncpg.Connection,
        *,
        provider: str,
        lines: list[SettlementLineInput],
    ) -> SettlementBatchReport:
        results: list[SettlementLineResult] = []
        utr_totals: dict[str, Decimal] = {}
        matched = variance = unmatched = 0
        tot_gross = tot_fee = tot_itc = tot_net = Decimal("0.00")

        for line in lines:
            gross = _q2(line.gross_amount)
            fee = _q2(line.gateway_fee)
            gst_fee = _q2(line.gst_on_fee)
            net = _q2(line.net_settled)

            txn = await self._lookup_transaction(conn, line)
            if not txn:
                unmatched += 1
                results.append(
                    SettlementLineResult(
                        settlement_id=line.settlement_id,
                        utr=line.utr,
                        classification=MatchClassification.UNMATCHED_SETTLEMENT,
                        reported_gross=gross,
                        gateway_fee=fee,
                        gst_on_fee=gst_fee,
                        net_settled=net,
                    )
                )
                continue

            expected_gross = _q2(txn.get("amount_paid"))
            drift = _q2(gross - expected_gross)
            status_str = str(txn.get("status") or "")

            if status_str != "SUCCESS":
                classification = MatchClassification.NOT_SETTLED_IN_LEDGER
                variance += 1
                journal: list[dict[str, Any]] = []
            elif abs(drift) > Decimal("0.01"):
                classification = MatchClassification.AMOUNT_DRIFT
                variance += 1
                journal = []
            elif abs(_q2(gross - fee - gst_fee) - net) > Decimal("0.01"):
                classification = MatchClassification.FEE_VARIANCE
                variance += 1
                journal = build_mdr_settlement_journal(line)
            else:
                classification = MatchClassification.MATCHED
                matched += 1
                journal = build_mdr_settlement_journal(line)
                tot_gross = _q2(tot_gross + gross)
                tot_fee = _q2(tot_fee + fee)
                tot_itc = _q2(tot_itc + gst_fee)
                tot_net = _q2(tot_net + net)
                utr_totals[line.utr] = _q2(utr_totals.get(line.utr, Decimal("0.00")) + net)

            results.append(
                SettlementLineResult(
                    settlement_id=line.settlement_id,
                    utr=line.utr,
                    classification=classification,
                    transaction_id=str(txn["transaction_id"]),
                    fbr_number=str(txn.get("fbr_number") or ""),
                    expected_gross=expected_gross,
                    reported_gross=gross,
                    gross_drift=drift,
                    gateway_fee=fee,
                    gst_on_fee=gst_fee,
                    net_settled=net,
                    mdr_journal_lines=journal,
                )
            )

        return SettlementBatchReport(
            batch_id=f"RECON-{uuid4().hex[:10].upper()}",
            reconciled_at=datetime.now(timezone.utc).isoformat(),
            provider=provider,
            total_lines=len(lines),
            matched_count=matched,
            variance_count=variance,
            unmatched_count=unmatched,
            total_gross_settled=tot_gross,
            total_mdr_fees=tot_fee,
            total_gst_itc=tot_itc,
            total_net_bank_credit=tot_net,
            utr_summary=utr_totals,
            results=results,
        )

def _enforce_finance_role(x_actor_role: str | None) -> None:
    role = (x_actor_role or "ADMIN").strip().upper()
    if role not in {"ADMIN", "CHECKER"}:
        raise HTTPException(status_code=403, detail=f"Role '{role}' is not permitted to reconcile settlements")


@settlement_router.post("/api/v1/reconciliation/settlement-batch", response_model=SettlementBatchReport)
async def reconcile_settlement_batch(
    payload: SettlementBatchRequest,
    request: Request,
    x_actor_role: str | None = Header(default="ADMIN"),
) -> SettlementBatchReport:
    _enforce_finance_role(x_actor_role)
    engine = ThreeWaySettlementEngine()
    async with request.app.state.db_pool.acquire() as conn:
        return await engine.reconcile_batch(conn, provider=payload.provider, lines=payload.lines)


@settlement_router.post("/api/v1/reconciliation/settlement-csv", response_model=SettlementBatchReport)
async def reconcile_settlement_csv(
    request: Request,
    provider: str = "razorpay",
    csv_body: str = Body(..., media_type="text/plain"),
    x_actor_role: str | None = Header(default="ADMIN"),
) -> SettlementBatchReport:
    _enforce_finance_role(x_actor_role)
    engine = ThreeWaySettlementEngine()
    lines = engine.parse_csv(csv_body, provider=provider)
    async with request.app.state.db_pool.acquire() as conn:
        return await engine.reconcile_batch(conn, provider=provider, lines=lines)
