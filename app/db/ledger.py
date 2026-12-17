import json
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from pydantic import BaseModel, Field

from app.core.exceptions import get_correlation_id
from app.core.state_machine import TransactionStatus

_CENT = Decimal("0.01")


def _q2(val: Decimal | float | str) -> Decimal:
    return Decimal(str(val)).quantize(_CENT, rounding=ROUND_HALF_UP)


class EntrySide(str, Enum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


class LedgerAccount(str, Enum):
    RESEARCHER_RECEIVABLE = "RESEARCHER_RECEIVABLE"
    GATEWAY_CLEARING = "GATEWAY_CLEARING"
    OFFLINE_BANK_CLEARING = "OFFLINE_BANK_CLEARING"
    GRANT_ESCROW = "GRANT_ESCROW"
    ISTEM_FACILITY_REVENUE = "ISTEM_FACILITY_REVENUE"
    CGST_PAYABLE = "CGST_PAYABLE"
    SGST_PAYABLE = "SGST_PAYABLE"
    IGST_PAYABLE = "IGST_PAYABLE"
    TDS_RECEIVABLE = "TDS_RECEIVABLE"
    REFUND_CLEARING = "REFUND_CLEARING"


LEDGER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ledger_entries (
    entry_id UUID PRIMARY KEY,
    transaction_id UUID NOT NULL REFERENCES transactions(transaction_id),
    fbr_number VARCHAR(64) NOT NULL,
    account VARCHAR(64) NOT NULL,
    side VARCHAR(8) NOT NULL CHECK (side IN ('DEBIT', 'CREDIT')),
    amount NUMERIC(14, 2) NOT NULL CHECK (amount >= 0),
    currency VARCHAR(8) NOT NULL DEFAULT 'INR',
    narration TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ledger_entries_txn ON ledger_entries(transaction_id);
CREATE INDEX IF NOT EXISTS idx_ledger_entries_fbr ON ledger_entries(fbr_number);
"""


class LedgerPosting(BaseModel):
    account: LedgerAccount
    side: EntrySide
    amount: Decimal
    narration: str


class JournalEntry(BaseModel):
    entry_id: UUID = Field(default_factory=uuid4)
    transaction_id: UUID
    fbr_number: str
    currency: str = "INR"
    postings: list[LedgerPosting]
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def validate_balanced(self) -> None:
        total_debit = sum((p.amount for p in self.postings if p.side == EntrySide.DEBIT), Decimal("0.00"))
        total_credit = sum((p.amount for p in self.postings if p.side == EntrySide.CREDIT), Decimal("0.00"))
        if _q2(total_debit) != _q2(total_credit):
            raise ValueError(
                f"Unbalanced journal entry for txn {self.transaction_id}: "
                f"debits={_q2(total_debit)} != credits={_q2(total_credit)}"
            )


class AccountBalance(BaseModel):
    account: LedgerAccount
    total_debit: Decimal
    total_credit: Decimal
    net_balance: Decimal


class TrialBalanceReport(BaseModel):
    currency: str = "INR"
    total_debits: Decimal
    total_credits: Decimal
    is_balanced: bool
    tax_summary: dict[str, Decimal]
    accounts: list[AccountBalance]


def _settlement_account(adapter_name: str, payment_mode: str) -> LedgerAccount:
    mode_up = (payment_mode or "").upper()
    if adapter_name == "grant_ledger" or mode_up == "GRANT_LEDGER":
        return LedgerAccount.GRANT_ESCROW
    if adapter_name == "offline_bank" or mode_up == "OFFLINE":
        return LedgerAccount.OFFLINE_BANK_CLEARING
    return LedgerAccount.GATEWAY_CLEARING


def build_settlement_journal(
    *,
    transaction_id: UUID,
    fbr_number: str,
    adapter_name: str,
    payment_mode: str,
    amount_paid: Decimal,
    fbr_record: dict[str, Any] | None = None,
    reversal: bool = False,
) -> JournalEntry:
    """Build a balanced double-entry journal for settlement or reversal with GST/TDS split."""
    paid = _q2(amount_paid)
    fbr = fbr_record or {}
    base = _q2(fbr.get("base_amount", paid))
    gst_total = _q2(fbr.get("gst_amount", Decimal("0.00")))
    tds = _q2(fbr.get("tds_amount", Decimal("0.00")))
    gst_type = str(fbr.get("gst_type") or "").upper()

    # Keep total recognized/settled legs aligned when FBR amounts are partial or zero
    if paid == Decimal("0.00"):
        postings = [
            LedgerPosting(
                account=LedgerAccount.RESEARCHER_RECEIVABLE,
                side=EntrySide.CREDIT if reversal else EntrySide.DEBIT,
                amount=Decimal("0.00"),
                narration="Zero-payment FBR booking settlement",
            ),
            LedgerPosting(
                account=LedgerAccount.ISTEM_FACILITY_REVENUE,
                side=EntrySide.DEBIT if reversal else EntrySide.CREDIT,
                amount=Decimal("0.00"),
                narration="Zero-payment FBR revenue recognition",
            ),
        ]
    else:
        clearing_acc = LedgerAccount.REFUND_CLEARING if reversal else _settlement_account(adapter_name, payment_mode)
        # Revenue + GST legs should sum to `paid` so debits and credits balance cleanly
        tax_legs: list[tuple[LedgerAccount, Decimal]] = []
        if gst_total > Decimal("0.00"):
            if "IGST" in gst_type or "INTERSTATE" in gst_type:
                tax_legs.append((LedgerAccount.IGST_PAYABLE, gst_total))
            else:
                cgst = _q2(gst_total / Decimal(2))
                sgst = _q2(gst_total - cgst)
                tax_legs.append((LedgerAccount.CGST_PAYABLE, cgst))
                tax_legs.append((LedgerAccount.SGST_PAYABLE, sgst))

        allocated_tax = sum((amt for _, amt in tax_legs), Decimal("0.00"))
        revenue_amount = _q2(paid - allocated_tax)
        if revenue_amount < Decimal("0.00"):
            revenue_amount = paid
            tax_legs = []

        if reversal:
            postings = [
                LedgerPosting(
                    account=clearing_acc,
                    side=EntrySide.DEBIT,
                    amount=paid,
                    narration=f"Reversal clearing for FBR {fbr_number}",
                ),
                LedgerPosting(
                    account=LedgerAccount.ISTEM_FACILITY_REVENUE,
                    side=EntrySide.CREDIT,
                    amount=revenue_amount,
                    narration=f"Reverse facility revenue for FBR {fbr_number}",
                ),
            ]
            for tax_acc, tax_amt in tax_legs:
                postings.append(
                    LedgerPosting(
                        account=tax_acc,
                        side=EntrySide.CREDIT,
                        amount=tax_amt,
                        narration=f"Reverse {tax_acc.value} for FBR {fbr_number}",
                    )
                )
        else:
            postings = [
                LedgerPosting(
                    account=clearing_acc,
                    side=EntrySide.DEBIT,
                    amount=paid,
                    narration=f"Settlement received via {adapter_name} for FBR {fbr_number}",
                ),
                LedgerPosting(
                    account=LedgerAccount.ISTEM_FACILITY_REVENUE,
                    side=EntrySide.CREDIT,
                    amount=revenue_amount,
                    narration=f"Facility booking revenue for FBR {fbr_number}",
                ),
            ]
            for tax_acc, tax_amt in tax_legs:
                postings.append(
                    LedgerPosting(
                        account=tax_acc,
                        side=EntrySide.CREDIT,
                        amount=tax_amt,
                        narration=f"{tax_acc.value} accrual for FBR {fbr_number}",
                    )
                )

    meta: dict[str, Any] = {
        "gst_type": gst_type or None,
        "base_amount": str(base),
        "gst_amount": str(gst_total),
        "tds_amount": str(tds),
        "reversal": reversal,
    }
    cid = get_correlation_id()
    if cid:
        meta["correlation_id"] = cid

    entry = JournalEntry(
        transaction_id=transaction_id,
        fbr_number=fbr_number,
        postings=postings,
        metadata=meta,
    )
    entry.validate_balanced()
    return entry


class FinancialLedgerService:
    """Persists balanced double-entry journal postings and computes trial balances."""

    async def record_status_entry(
        self,
        conn: asyncpg.Connection,
        *,
        txn_row: dict[str, Any],
        new_status: TransactionStatus,
        fbr_row: dict[str, Any] | None = None,
    ) -> JournalEntry | None:
        if new_status not in {TransactionStatus.SUCCESS, TransactionStatus.REVERSED}:
            return None

        is_reversal = new_status == TransactionStatus.REVERSED
        txn_uuid = UUID(str(txn_row["transaction_id"]))
        fetchrow = getattr(conn, "fetchrow", None)
        if callable(fetchrow):
            existing = await fetchrow(
                """
                SELECT 1 FROM ledger_entries
                WHERE transaction_id = $1
                  AND COALESCE(metadata->>'reversal', 'false') = $2
                LIMIT 1
                """,
                txn_uuid,
                "true" if is_reversal else "false",
            )
            if existing:
                return None

        entry = build_settlement_journal(
            transaction_id=txn_uuid,
            fbr_number=str(txn_row["fbr_number"]),
            adapter_name=str(txn_row.get("adapter_name") or "unknown"),
            payment_mode=str(txn_row.get("payment_mode") or ""),
            amount_paid=Decimal(str(txn_row.get("amount_paid") or "0.00")),
            fbr_record=fbr_row,
            reversal=is_reversal,
        )
        row_metadata = json.dumps(
            {
                **entry.metadata,
                "journal_id": str(entry.entry_id),
                "reversal": is_reversal,
            },
            default=str,
        )
        for p in entry.postings:
            await conn.execute(
                """
                INSERT INTO ledger_entries (
                    entry_id, transaction_id, fbr_number, account, side, amount, narration, metadata
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                """,
                uuid4(),
                entry.transaction_id,
                entry.fbr_number,
                p.account.value,
                p.side.value,
                p.amount,
                p.narration,
                row_metadata,
            )
        return entry

    async def get_trial_balance(self, conn: asyncpg.Connection) -> TrialBalanceReport:
        rows = await conn.fetch(
            """
            SELECT account, side, COALESCE(SUM(amount), 0) AS total_amount
            FROM ledger_entries
            GROUP BY account, side
            ORDER BY account ASC
            """
        )
        totals_by_acc: dict[LedgerAccount, dict[EntrySide, Decimal]] = {
            acc: {EntrySide.DEBIT: Decimal("0.00"), EntrySide.CREDIT: Decimal("0.00")}
            for acc in LedgerAccount
        }
        for r in rows:
            acc = LedgerAccount(r["account"])
            side = EntrySide(r["side"])
            totals_by_acc[acc][side] = _q2(r["total_amount"])

        accounts: list[AccountBalance] = []
        total_debits = Decimal("0.00")
        total_credits = Decimal("0.00")
        for acc in LedgerAccount:
            dr = totals_by_acc[acc][EntrySide.DEBIT]
            cr = totals_by_acc[acc][EntrySide.CREDIT]
            total_debits = _q2(total_debits + dr)
            total_credits = _q2(total_credits + cr)
            accounts.append(
                AccountBalance(
                    account=acc,
                    total_debit=dr,
                    total_credit=cr,
                    net_balance=_q2(dr - cr),
                )
            )

        tax_summary = {
            "cgst_payable": totals_by_acc[LedgerAccount.CGST_PAYABLE][EntrySide.CREDIT]
            - totals_by_acc[LedgerAccount.CGST_PAYABLE][EntrySide.DEBIT],
            "sgst_payable": totals_by_acc[LedgerAccount.SGST_PAYABLE][EntrySide.CREDIT]
            - totals_by_acc[LedgerAccount.SGST_PAYABLE][EntrySide.DEBIT],
            "igst_payable": totals_by_acc[LedgerAccount.IGST_PAYABLE][EntrySide.CREDIT]
            - totals_by_acc[LedgerAccount.IGST_PAYABLE][EntrySide.DEBIT],
            "tds_receivable": totals_by_acc[LedgerAccount.TDS_RECEIVABLE][EntrySide.DEBIT]
            - totals_by_acc[LedgerAccount.TDS_RECEIVABLE][EntrySide.CREDIT],
        }
        tax_summary = {k: _q2(v) for k, v in tax_summary.items()}

        return TrialBalanceReport(
            total_debits=total_debits,
            total_credits=total_credits,
            is_balanced=(total_debits == total_credits),
            tax_summary=tax_summary,
            accounts=accounts,
        )
