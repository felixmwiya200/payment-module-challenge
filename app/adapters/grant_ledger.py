from decimal import Decimal
from typing import Any
import uuid
import asyncpg

from app.adapters.base import (
    BasePaymentAdapter,
    CallbackVerificationResult,
    PaymentInitiationRequest,
    PaymentInitiationResponse,
    RefundRequest,
    RefundResult,
)
from app.core.state_machine import (
    OfflinePaymentMethod,
    PaymentMode,
    TransactionStatus,
)


class GrantLedgerAdapter(BasePaymentAdapter):
    """
    Institutional project grant & departmental wallet adapter.
    Executes row-locked atomic debits and maps externally to I-STEM OFFLINE / CREDIT_NOTE.
    """

    mode = PaymentMode.OFFLINE
    adapter_name = "grant_ledger"

    def __init__(self, config: dict[str, Any], db_pool: asyncpg.Pool) -> None:
        super().__init__(config)
        self.db_pool = db_pool
        self.require_checker = bool(config.get("require_checker_approval", True))

    async def debit_grant(
        self, conn: Any, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        """Atomically verify balance and debit grant_ledgers on an existing DB connection."""
        if request.amount_paid <= Decimal("0.00"):
            raise ValueError("Grant debit amount must be positive")
        grant_code = request.metadata.get("grant_code")
        if not grant_code:
            raise ValueError("grant_code is required in metadata for GrantLedgerAdapter")

        voucher_ref = f"GRV-{uuid.uuid4().hex[:10].upper()}"
        row = await conn.fetchrow(
            """
            SELECT available_balance, is_active
            FROM grant_ledgers
            WHERE grant_code = $1
            FOR UPDATE
            """,
            grant_code,
        )
        if not row or not row["is_active"]:
            return PaymentInitiationResponse(
                transaction_id=request.transaction_id,
                trans_ref_id=request.trans_ref_id,
                status=TransactionStatus.FAILED,
                message=f"Grant ledger {grant_code} not found or inactive",
            )

        balance = Decimal(str(row["available_balance"]))
        if balance < request.amount_paid:
            return PaymentInitiationResponse(
                transaction_id=request.transaction_id,
                trans_ref_id=request.trans_ref_id,
                status=TransactionStatus.FAILED,
                message=(
                    f"Insufficient grant balance ({balance:.2f}) "
                    f"for payable amount ({request.amount_paid:.2f})"
                ),
            )

        await conn.execute(
            """
            UPDATE grant_ledgers
            SET available_balance = available_balance - $1,
                updated_at = NOW()
            WHERE grant_code = $2
            """,
            request.amount_paid,
            grant_code,
        )

        next_status = (
            TransactionStatus.PENDING_VERIFICATION
            if self.require_checker
            else TransactionStatus.SUCCESS
        )
        return PaymentInitiationResponse(
            transaction_id=request.transaction_id,
            trans_ref_id=request.trans_ref_id,
            status=next_status,
            fund_ref_no=voucher_ref,
            message=(
                f"Grant {grant_code} debited ({request.amount_paid:.2f} INR); "
                f"mapped as {OfflinePaymentMethod.CREDIT_NOTE.value}"
            ),
        )

    async def credit_grant(
        self, conn: Any, grant_code: str, amount_paid: Decimal
    ) -> None:
        """Credit funds back to grant_ledgers on rejection or refund using an active connection."""
        if not grant_code:
            raise ValueError("grant_code is required to credit grant ledger")
        if amount_paid <= Decimal("0.00"):
            raise ValueError("Grant credit amount must be positive")
        await conn.execute(
            """
            UPDATE grant_ledgers
            SET available_balance = available_balance + $1,
                updated_at = NOW()
            WHERE grant_code = $2
            """,
            amount_paid,
            grant_code,
        )

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        if not request.metadata.get("grant_code"):
            raise ValueError("grant_code is required in metadata for GrantLedgerAdapter")

        async with self.db_pool.acquire() as conn:
            async with conn.transaction():
                return await self.debit_grant(conn, request)

    async def verify_callback(
        self, headers: dict[str, str], raw_body: bytes
    ) -> CallbackVerificationResult:
        raise NotImplementedError("GrantLedgerAdapter settles internally without webhooks")

    async def check_status(self, fund_ref_no: str) -> TransactionStatus:
        async with self.db_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT status FROM transactions WHERE fund_ref_no = $1",
                fund_ref_no,
            )
            if not row:
                return TransactionStatus.FAILED
            return TransactionStatus(row["status"])

    async def refund_with_conn(
        self, conn: Any, request: RefundRequest
    ) -> RefundResult:
        """Execute a grant refund using the caller's active transaction connection."""
        refund_ref = f"GRF-{uuid.uuid4().hex[:10].upper()}"
        txn = await conn.fetchrow(
            """
            SELECT grant_code
            FROM transactions
            WHERE transaction_id = $1
            FOR UPDATE
            """,
            request.transaction_id,
        )
        if not txn or not txn["grant_code"]:
            raise ValueError(f"No grant_code linked to transaction {request.transaction_id}")

        await self.credit_grant(conn, txn["grant_code"], request.amount_paid)
        return RefundResult(
            refund_ref=refund_ref,
            status=TransactionStatus.REVERSED,
            message=f"Credited {request.amount_paid:.2f} INR back to grant {txn['grant_code']}",
        )

    async def process_refund(self, request: RefundRequest) -> RefundResult:
        async with self.db_pool.acquire() as conn:
            async with conn.transaction():
                return await self.refund_with_conn(conn, request)
