import hashlib
import hmac
import html
import json
import os
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.core.exceptions import get_correlation_id

receipt_router = APIRouter(tags=["Receipts & Audit Certificates"])
_CENT = Decimal("0.01")


def _q2(val: Decimal | float | str | None) -> Decimal:
    if val is None:
        return Decimal("0.00")
    return Decimal(str(val)).quantize(_CENT, rounding=ROUND_HALF_UP)


class TaxBreakdown(BaseModel):
    currency: str = "INR"
    base_amount: Decimal
    gst_type: str
    cgst_amount: Decimal
    sgst_amount: Decimal
    igst_amount: Decimal
    total_gst_amount: Decimal
    tds_amount: Decimal
    total_payable: Decimal
    amount_paid: Decimal

class ReceiptLedgerLine(BaseModel):
    account: str
    side: str
    amount: Decimal
    narration: str


class AuditTrailEntry(BaseModel):
    from_status: str | None = None
    to_status: str
    actor_role: str | None = None
    actor_id: str | None = None
    correlation_id: str | None = None
    created_at: str | None = None


class QrVerificationBlock(BaseModel):
    verification_code: str
    verification_digest: str
    verification_payload: str
    qr_svg: str


class FbrPaymentReceipt(BaseModel):
    receipt_number: str
    issued_at: str
    transaction_id: str
    trans_ref_id: str
    fbr_number: str
    booking_ref: str
    status: str
    payment_mode: str
    payment_method: str | None = None
    adapter_name: str
    fund_ref_no: str | None = None
    gateway_order_id: str | None = None
    gateway_payment_id: str | None = None
    maker_id: str | None = None
    checker_id: str | None = None
    user_gstin: str | None = None
    equipment_summary: str | None = None
    tax_breakdown: TaxBreakdown
    ledger_postings: list[ReceiptLedgerLine] = Field(default_factory=list)
    correlation_ids: list[str] = Field(default_factory=list)
    audit_trail: list[AuditTrailEntry] = Field(default_factory=list)
    amount_in_words: str = ""
    qr_verification: QrVerificationBlock


_ONES = (
    "",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
)
_TENS = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")


def _two_digits_words(num: int) -> str:
    if num < 20:
        return _ONES[num]
    tens, rem = divmod(num, 10)
    return f"{_TENS[tens]} {_ONES[rem]}".strip()


def _indian_integer_words(num: int) -> str:
    if num == 0:
        return "Zero"
    parts: list[str] = []
    crore, rem = divmod(num, 10_000_000)
    if crore:
        parts.append(f"{_indian_integer_words(crore)} Crore")
    lakh, rem = divmod(rem, 100_000)
    if lakh:
        parts.append(f"{_two_digits_words(lakh)} Lakh")
    thousand, rem = divmod(rem, 1_000)
    if thousand:
        parts.append(f"{_two_digits_words(thousand)} Thousand")
    hundred, rem = divmod(rem, 100)
    if hundred:
        parts.append(f"{_ONES[hundred]} Hundred")
    if rem:
        if parts:
            parts.append("and")
        parts.append(_two_digits_words(rem))
    return " ".join(parts)


def amount_in_words_inr(amount: Decimal) -> str:
    """Convert a monetary Decimal amount into Indian Rupee wording."""
    q = _q2(amount)
    rupees = int(q)
    paise = int(((q - Decimal(rupees)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    rupee_text = f"Rupees {_indian_integer_words(rupees)}"
    if paise > 0:
        return f"{rupee_text} and {_two_digits_words(paise)} Paise Only"
    return f"{rupee_text} Only"

def _render_qr_svg(payload: str) -> str:
    size = 25
    modules = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def place_finder(top: int, left: int) -> None:
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = top + r, left + c
                if 0 <= rr < size and 0 <= cc < size:
                    reserved[rr][cc] = True
                    in_outer = 0 <= r <= 6 and 0 <= c <= 6 and (r in (0, 6) or c in (0, 6))
                    in_inner = 2 <= r <= 4 and 2 <= c <= 4
                    modules[rr][cc] = in_outer or in_inner

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)
    for i in range(8, size - 8):
        reserved[6][i] = reserved[i][6] = True
        modules[6][i] = modules[i][6] = i % 2 == 0

    digest_stream = b""
    counter = 0
    while len(digest_stream) * 8 < size * size:
        digest_stream += hashlib.sha256(f"{counter}:{payload}".encode()).digest()
        counter += 1

    bit_idx = 0
    for r in range(size):
        for c in range(size):
            if not reserved[r][c]:
                modules[r][c] = bool((digest_stream[bit_idx // 8] >> (bit_idx % 8)) & 1)
                bit_idx += 1

    rects = [f'<rect x="{c + 2}" y="{r + 2}" width="1" height="1"/>' for r in range(size) for c in range(size) if modules[r][c]]
    quiet = size + 4
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {quiet} {quiet}" width="136" height="136" role="img" aria-label="QR"><rect width="{quiet}" height="{quiet}" fill="#fff"/><g fill="#0f172a">{"".join(rects)}</g></svg>'


def _compute_tax_breakdown(txn: dict[str, Any], fbr: dict[str, Any] | None) -> TaxBreakdown:
    fbr_data = fbr or {}
    amount_paid = _q2(txn.get("amount_paid"))
    total_payable = _q2(fbr_data.get("total_payable") if fbr_data.get("total_payable") is not None else amount_paid)
    base_amount = _q2(fbr_data.get("base_amount") if fbr_data.get("base_amount") is not None else amount_paid)
    gst_total = _q2(fbr_data.get("gst_amount"))
    tds_amount = _q2(fbr_data.get("tds_amount"))
    raw_gst_type = str(fbr_data.get("gst_type") or ("CGST_SGST" if gst_total > Decimal("0.00") else "NONE")).upper()

    if "IGST" in raw_gst_type or "INTERSTATE" in raw_gst_type:
        cgst, sgst, igst = Decimal("0.00"), Decimal("0.00"), gst_total
    elif gst_total > Decimal("0.00"):
        cgst = _q2(gst_total / Decimal(2))
        sgst = _q2(gst_total - cgst)
        igst = Decimal("0.00")
    else:
        cgst = sgst = igst = Decimal("0.00")

    return TaxBreakdown(
        base_amount=base_amount, gst_type=raw_gst_type, cgst_amount=cgst, sgst_amount=sgst,
        igst_amount=igst, total_gst_amount=gst_total, tds_amount=tds_amount,
        total_payable=total_payable, amount_paid=amount_paid,
    )

class ReceiptService:
    def __init__(self, signing_secret: str | None = None) -> None:
        self.signing_secret = (
            signing_secret or os.getenv("AUTH_HMAC_SECRET") or os.getenv("WEBHOOK_SECRET") or "istem-clearinghouse-receipt-key"
        )

    async def build_receipt(
        self, conn: asyncpg.Connection, *, transaction_id: UUID | None = None, fbr_number: str | None = None
    ) -> FbrPaymentReceipt | None:
        txn_row: Any = None
        if transaction_id is not None:
            txn_row = await conn.fetchrow("SELECT * FROM transactions WHERE transaction_id = $1", transaction_id)
        elif fbr_number is not None:
            txn_row = await conn.fetchrow("SELECT * FROM transactions WHERE fbr_number = $1 ORDER BY created_at DESC LIMIT 1", fbr_number)
        if not txn_row:
            return None

        txn = dict(txn_row)
        txn_uuid = UUID(str(txn["transaction_id"]))
        fbr_num = str(txn["fbr_number"])
        fbr_row = await conn.fetchrow("SELECT * FROM fbr_records WHERE fbr_number = $1", fbr_num)
        fbr = dict(fbr_row) if fbr_row else None

        ledger_lines: list[ReceiptLedgerLine] = []
        try:
            l_rows = await conn.fetch("SELECT account, side, amount, narration FROM ledger_entries WHERE transaction_id = $1 ORDER BY created_at ASC, side DESC", txn_uuid)
            for r in l_rows or []:
                ledger_lines.append(ReceiptLedgerLine(account=str(r["account"]), side=str(r["side"]), amount=_q2(r["amount"]), narration=str(r["narration"])))
        except (asyncpg.PostgresError, NotImplementedError, KeyError, TypeError, ValueError):
            ledger_lines = []

        audit_entries: list[AuditTrailEntry] = []
        seen_cids: list[str] = []
        try:
            a_rows = await conn.fetch(
                """
                SELECT previous_status AS from_status,
                       new_status AS to_status,
                       actor_role,
                       actor_id,
                       metadata AS details,
                       created_at
                FROM audit_logs
                WHERE transaction_id = $1
                ORDER BY created_at ASC
                """,
                txn_uuid,
            )
            for raw_r in a_rows or []:
                r = dict(raw_r)
                raw_det = r.get("details")
                det_dict: dict[str, Any] = json.loads(raw_det) if isinstance(raw_det, str) else (dict(raw_det) if isinstance(raw_det, dict) else {})
                cid = det_dict.get("correlation_id") or r.get("correlation_id")
                cid_str = str(cid) if cid else None
                if cid_str and cid_str not in seen_cids:
                    seen_cids.append(cid_str)
                created_val = r.get("created_at")
                audit_entries.append(
                    AuditTrailEntry(
                        from_status=str(r["from_status"]) if r.get("from_status") else None,
                        to_status=str(r["to_status"]),
                        actor_role=str(r["actor_role"]) if r.get("actor_role") else None,
                        actor_id=str(r["actor_id"]) if r.get("actor_id") else None,
                        correlation_id=cid_str,
                        created_at=created_val.isoformat() if hasattr(created_val, "isoformat") else (str(created_val) if created_val else None),
                    )
                )
        except (asyncpg.PostgresError, NotImplementedError, KeyError, TypeError, ValueError):
            audit_entries = []

        active_cid = get_correlation_id()
        if active_cid and active_cid not in seen_cids:
            seen_cids.append(active_cid)

        tax = _compute_tax_breakdown(txn, fbr)
        trans_ref_id = str(txn.get("trans_ref_id") or f"REF-{txn_uuid.hex[:10].upper()}")
        status_str = str(txn.get("status") or "UNKNOWN")
        canonical = f"{txn_uuid}|{fbr_num}|{trans_ref_id}|{tax.amount_paid}|{status_str}"
        digest = hmac.new(self.signing_secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
        short_code = f"ISTEM-{digest[:12].upper()}"
        qr_payload = json.dumps({"v": 1, "receipt": short_code, "txn": str(txn_uuid), "fbr": fbr_num, "paid": str(tax.amount_paid), "status": status_str, "sig": digest[:24]}, separators=(",", ":"))

        raw_payload_val = (fbr or {}).get("raw_payload")
        if isinstance(raw_payload_val, str):
            try:
                raw_payload_dict = json.loads(raw_payload_val)
            except json.JSONDecodeError:
                raw_payload_dict = {}
        elif isinstance(raw_payload_val, dict):
            raw_payload_dict = dict(raw_payload_val)
        else:
            raw_payload_dict = {}
        equip_id_val = (fbr or {}).get("equip_id") or raw_payload_dict.get("equip_id")
        usage_units_val = raw_payload_dict.get("usage_units")
        rate_per_unit_val = raw_payload_dict.get("rate_per_unit")
        equip_parts: list[str] = []
        if equip_id_val:
            equip_parts.append(f"Equipment #{equip_id_val}")
        if usage_units_val is not None and rate_per_unit_val is not None:
            equip_parts.append(f"{usage_units_val} units x INR {rate_per_unit_val}")
        user_gstin_val = str((fbr or {}).get("user_gstin") or raw_payload_dict.get("user_gstin") or "").strip() or None

        return FbrPaymentReceipt(
            receipt_number=f"RCPT-{fbr_num}-{txn_uuid.hex[:6].upper()}",
            issued_at=datetime.now(UTC).isoformat(),
            transaction_id=str(txn_uuid),
            trans_ref_id=trans_ref_id,
            fbr_number=fbr_num,
            booking_ref=str(txn.get("booking_ref") or (fbr or {}).get("request_id") or ""),
            status=status_str,
            payment_mode=str(txn.get("payment_mode") or ""),
            payment_method=str(txn["payment_method"]) if txn.get("payment_method") else None,
            adapter_name=str(txn.get("adapter_name") or ""),
            fund_ref_no=str(txn["fund_ref_no"]) if txn.get("fund_ref_no") else None,
            gateway_order_id=str(txn["gateway_order_id"]) if txn.get("gateway_order_id") else None,
            gateway_payment_id=str(txn["gateway_payment_id"]) if txn.get("gateway_payment_id") else None,
            maker_id=str(txn["maker_id"]) if txn.get("maker_id") else None,
            checker_id=str(txn["checker_id"]) if txn.get("checker_id") else None,
            user_gstin=user_gstin_val,
            equipment_summary=" | ".join(equip_parts) if equip_parts else None,
            tax_breakdown=tax,
            ledger_postings=ledger_lines,
            correlation_ids=seen_cids,
            audit_trail=audit_entries,
            amount_in_words=amount_in_words_inr(tax.amount_paid),
            qr_verification=QrVerificationBlock(verification_code=short_code, verification_digest=digest, verification_payload=qr_payload, qr_svg=_render_qr_svg(qr_payload)),
        )

def render_printable_receipt_html(receipt: FbrPaymentReceipt) -> str:
    esc = html.escape
    tb = receipt.tax_breakdown
    ledger_rows = "".join(
        f"<tr><td>{esc(l.account)}</td><td>{esc(l.side)}</td><td class='num'>&#8377; {esc(str(l.amount))}</td><td>{esc(l.narration)}</td></tr>"
        for l in receipt.ledger_postings
    ) or "<tr><td colspan='4' class='muted'>No posted double-entry lines for current status.</td></tr>"
    audit_rows = "".join(
        f"<tr><td>{esc(a.from_status or 'START')} &rarr; <strong>{esc(a.to_status)}</strong></td><td>{esc(a.actor_role or '-')} ({esc(a.actor_id or 'system')})</td><td><code>{esc(a.correlation_id or '-')}</code></td><td>{esc(a.created_at or '-')}</td></tr>"
        for a in receipt.audit_trail
    ) or "<tr><td colspan='4' class='muted'>No audit transitions recorded.</td></tr>"
    cid_badges = " ".join(f"<code class='cid'>{esc(c)}</code>" for c in receipt.correlation_ids) or "<span class='muted'>None</span>"

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8" /><title>I-STEM Payment Receipt: {esc(receipt.receipt_number)}</title>
<style>
  * {{ box-sizing: border-box; font-family: 'Segoe UI', Roboto, Arial, sans-serif; }}
  body {{ margin: 0; padding: 24px; background: #f3f6f9; color: #212529; }}
  .sheet {{ max-width: 860px; margin: 0 auto; background: #fff; border: 1px solid #cfd8e3; border-top: 4px solid #1f4e8c; border-radius: 4px; padding: 26px; }}
  .top {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #1f4e8c; padding-bottom: 14px; gap: 16px; }}
  .title h1 {{ margin: 0 0 4px; font-size: 1.2rem; color: #1f4e8c; }}
  .status {{ display: inline-block; margin-top: 8px; padding: 3px 9px; border-radius: 3px; font-weight: 700; font-size: 0.78rem; background: #d4edda; color: #155724; border: 1px solid #c3e6cb; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px 24px; margin: 16px 0; font-size: 0.86rem; }}
  .kv strong {{ display: inline-block; min-width: 150px; color: #343a40; }}
  h2 {{ font-size: 0.85rem; text-transform: uppercase; letter-spacing: 0.03em; background: #1f4e8c; color: #ffffff; padding: 6px 10px; border-radius: 3px; margin: 18px 0 8px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.83rem; }}
  th, td {{ border: 1px solid #dee2e6; padding: 6px 10px; text-align: left; }}
  th {{ background: #263238; color: #ffffff; font-weight: 600; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .total-row {{ background: #f8f9fa; font-weight: 700; }}
  .words-box {{ margin-top: 8px; padding: 8px 12px; background: #d9edf7; border: 1px solid #bce8f1; color: #245269; border-radius: 4px; font-size: 0.84rem; }}
  .sign-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 16px; }}
  .sign-box {{ border: 1px solid #cfd8e3; border-radius: 4px; padding: 10px; min-height: 64px; font-size: 0.78rem; color: #343a40; background: #f8fafc; }}
  .sign-box strong {{ display: block; color: #1f4e8c; margin-bottom: 6px; }}
  .cid {{ background: #eef3f8; border: 1px solid #cfd8e3; padding: 2px 6px; border-radius: 3px; font-size: 0.75rem; }}
  .qr-box {{ text-align: center; border: 1px solid #dee2e6; border-radius: 4px; padding: 8px; background: #f8f9fa; }}
  .qr-code {{ font-family: monospace; font-size: 0.72rem; font-weight: 700; margin-top: 4px; }}
  .actions {{ max-width: 860px; margin: 0 auto 12px; display: flex; justify-content: flex-end; gap: 8px; }}
  button {{ background: #28a745; color: #fff; border: 1px solid #218838; padding: 8px 15px; border-radius: 4px; font-weight: 600; cursor: pointer; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .actions {{ display: none; }} .sheet {{ border: none; padding: 0; }} }}
</style></head><body>
  <div class="actions"><button onclick="window.print()">Print / Save PDF Receipt</button></div>
  <div class="sheet">
    <div class="top">
      <div class="title"><h1>I-STEM Facility Booking &amp; Financial Clearinghouse Receipt</h1><div>Receipt No: <strong>{esc(receipt.receipt_number)}</strong> &bull; Issued: {esc(receipt.issued_at)}</div><span class="status">STATUS: {esc(receipt.status)}</span></div>
      <div class="qr-box">{receipt.qr_verification.qr_svg}<div class="qr-code">{esc(receipt.qr_verification.verification_code)}</div></div>
    </div>
    <div class="grid">
      <div class="kv"><strong>FBR Number:</strong> {esc(receipt.fbr_number)}</div><div class="kv"><strong>Booking Ref:</strong> {esc(receipt.booking_ref)}</div>
      <div class="kv"><strong>Transaction ID:</strong> <code>{esc(receipt.transaction_id)}</code></div><div class="kv"><strong>Sandbox Ref ID:</strong> {esc(receipt.trans_ref_id)}</div>
      <div class="kv"><strong>Payment Mode:</strong> {esc(receipt.payment_mode)} ({esc(receipt.adapter_name)})</div><div class="kv"><strong>Payment Method:</strong> {esc(receipt.payment_method or 'N/A')}</div>
      <div class="kv"><strong>Fund / UTR Ref:</strong> {esc(receipt.fund_ref_no or 'N/A')}</div><div class="kv"><strong>Gateway Order ID:</strong> {esc(receipt.gateway_order_id or 'N/A')}</div>
      <div class="kv"><strong>Maker / Checker:</strong> {esc(receipt.maker_id or '-')} / {esc(receipt.checker_id or '-')}</div><div class="kv"><strong>GST Classification:</strong> {esc(tb.gst_type)}</div>
      <div class="kv"><strong>User GSTIN:</strong> {esc(receipt.user_gstin or 'Unregistered')}</div><div class="kv"><strong>Facility Rate Info:</strong> {esc(receipt.equipment_summary or 'Standard FBR Tariff')}</div>
    </div>
    <h2>1. Tax &amp; Settlement Breakdown (INR)</h2>
    <table><thead><tr><th>Component</th><th class="num">Amount (INR)</th></tr></thead><tbody>
      <tr><td>Facility Base Charge</td><td class="num">&#8377; {esc(str(tb.base_amount))}</td></tr>
      <tr><td>Central GST (CGST)</td><td class="num">&#8377; {esc(str(tb.cgst_amount))}</td></tr>
      <tr><td>State GST (SGST)</td><td class="num">&#8377; {esc(str(tb.sgst_amount))}</td></tr>
      <tr><td>Integrated GST (IGST)</td><td class="num">&#8377; {esc(str(tb.igst_amount))}</td></tr>
      <tr><td>TDS Deducted at Source (Receivable)</td><td class="num">&#8377; {esc(str(tb.tds_amount))}</td></tr>
      <tr class="total-row"><td>Total Payable / Settled</td><td class="num">&#8377; {esc(str(tb.amount_paid))}</td></tr>
    </tbody></table>
    <div class="words-box"><strong>Amount in Words:</strong> {esc(receipt.amount_in_words or amount_in_words_inr(tb.amount_paid))}</div>
    <h2>2. Double-Entry General Ledger Postings</h2>
    <table><thead><tr><th>Ledger Account</th><th>Side</th><th class="num">Amount</th><th>Narration</th></tr></thead><tbody>{ledger_rows}</tbody></table>
    <h2>3. X-Correlation-ID &amp; State Audit Trail</h2>
    <p style="font-size:0.82rem;margin:6px 0 10px;"><strong>Trace IDs:</strong> {cid_badges}</p>
    <table><thead><tr><th>State Transition</th><th>Actor</th><th>X-Correlation-ID</th><th>Timestamp</th></tr></thead><tbody>{audit_rows}</tbody></table>
    <h2>4. Institutional Custody &amp; Sign-Off Record</h2>
    <div class="sign-grid">
      <div class="sign-box"><strong>Researcher / Maker</strong><div>ID: {esc(receipt.maker_id or 'Online Self-Service')}</div></div>
      <div class="sign-box"><strong>Finance Checker / HOD</strong><div>Verified By: {esc(receipt.checker_id or 'Automated Webhook')}</div></div>
      <div class="sign-box"><strong>CRF Custodian &amp; Dispatch Note</strong><div>Quote FBR <code>{esc(receipt.fbr_number)}</code> and sample count on parcel.</div></div>
    </div>
  </div></body></html>"""


def _get_receipt_service(request: Request) -> ReceiptService:
    svc = getattr(request.app.state, "receipt_service", None)
    if svc is None:
        svc = ReceiptService()
        request.app.state.receipt_service = svc
    return svc


@receipt_router.get("/api/v1/receipts/by-fbr/{fbr_number}", response_model=FbrPaymentReceipt)
async def get_receipt_by_fbr_json(fbr_number: str, request: Request) -> FbrPaymentReceipt:
    async with request.app.state.db_pool.acquire() as conn:
        receipt = await _get_receipt_service(request).build_receipt(conn, fbr_number=fbr_number)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"No transaction receipt found for FBR {fbr_number}")
    return receipt


@receipt_router.get("/api/v1/receipts/{transaction_id}", response_model=FbrPaymentReceipt)
async def get_receipt_json(transaction_id: UUID, request: Request) -> FbrPaymentReceipt:
    async with request.app.state.db_pool.acquire() as conn:
        receipt = await _get_receipt_service(request).build_receipt(conn, transaction_id=transaction_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"Transaction {transaction_id} not found")
    return receipt


@receipt_router.get("/ui/receipts/by-fbr/{fbr_number}", response_class=HTMLResponse)
async def get_receipt_by_fbr_html(fbr_number: str, request: Request) -> HTMLResponse:
    async with request.app.state.db_pool.acquire() as conn:
        receipt = await _get_receipt_service(request).build_receipt(conn, fbr_number=fbr_number)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"No transaction receipt found for FBR {fbr_number}")
    return HTMLResponse(content=render_printable_receipt_html(receipt))


@receipt_router.get("/ui/receipts/{transaction_id}", response_class=HTMLResponse)
async def get_receipt_html(transaction_id: UUID, request: Request) -> HTMLResponse:
    async with request.app.state.db_pool.acquire() as conn:
        receipt = await _get_receipt_service(request).build_receipt(conn, transaction_id=transaction_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"Transaction {transaction_id} not found")
    return HTMLResponse(content=render_printable_receipt_html(receipt))
