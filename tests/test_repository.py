from datetime import datetime, timezone
from decimal import Decimal
import json
from typing import Any
from uuid import uuid4
import pytest

from app.core.exceptions import _correlation_id_ctx
from app.core.state_machine import OfflinePaymentMethod, PaymentMode, TransactionStatus
from app.db.repository import TransactionRepository
from app.istem_client.mapper import IStemFBRPayload


class _FakeConn:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.row_response: dict[str, Any] | None = None
        self.rows_response: list[dict[str, Any]] = []
        self.val_response: Any = 1

    async def fetchval(self, query: str, *args: Any) -> Any:
        self.executed.append((query, args))
        return self.val_response

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        self.executed.append((query, args))
        return self.row_response

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        self.executed.append((query, args))
        return self.rows_response

    async def execute(self, query: str, *args: Any) -> str:
        self.executed.append((query, args))
        return "UPDATE 1"


@pytest.mark.asyncio
async def test_repository_fbr_and_transaction_lifecycle(sample_fbr_v1: dict[str, Any]) -> None:
    repo = TransactionRepository()
    conn = _FakeConn()

    assert await repo.ping(conn) is True  # type: ignore[arg-type]

    fbr_payload = IStemFBRPayload.model_validate(sample_fbr_v1)
    await repo.upsert_fbr(conn, fbr_payload, sample_fbr_v1)  # type: ignore[arg-type]
    assert "INSERT INTO fbr_records" in conn.executed[-1][0]

    conn.row_response = sample_fbr_v1
    fbr = await repo.get_fbr(conn, sample_fbr_v1["fbr_number"])  # type: ignore[arg-type]
    assert fbr is not None and fbr.fbr_number == sample_fbr_v1["fbr_number"]

    txn_id = uuid4()
    await repo.create_zero_payment_transaction(
        conn,  # type: ignore[arg-type]
        txn_id=txn_id,
        trans_ref_id="SBXZERO1",
        fbr_number=fbr.fbr_number,
        booking_ref="100123",
        idempotency_key="idem-zero-1",
        fund_ref_no="ZERO-SBXZERO1",
        actor_id="researcher.1",
    )
    await repo.create_initiated_transaction(
        conn,  # type: ignore[arg-type]
        txn_id=txn_id,
        trans_ref_id="SBXINIT1",
        fbr_number=fbr.fbr_number,
        booking_ref="100123",
        idempotency_key="idem-init-1",
        payment_mode=PaymentMode.OFFLINE,
        payment_method=OfflinePaymentMethod.NEFT_RTGS,
        adapter_name="offline_bank",
        amount_paid=Decimal("1180.00"),
        grant_code=None,
        maker_id="maker.1",
        actor_id="maker.1",
    )
    await repo.update_initiated_outcome(
        conn,  # type: ignore[arg-type]
        transaction_id=txn_id,
        status=TransactionStatus.PENDING_VERIFICATION,
        gateway_order_id=None,
        fund_ref_no="UTR-1001",
        failure_reason=None,
    )
    await repo.update_checker_verification(
        conn,  # type: ignore[arg-type]
        transaction_id=txn_id,
        target_status=TransactionStatus.SUCCESS,
        checker_id="checker.1",
        remarks="Verified NEFT",
    )
    await repo.credit_grant_balance_fallback(conn, grant_code="GR-01", amount=Decimal("500.00"))  # type: ignore[arg-type]
    await repo.mark_transaction_reversed(
        conn, transaction_id=txn_id, remarks="Refunded", actor_id="admin.1"  # type: ignore[arg-type]
    )

    conn.row_response = {
        "transaction_id": txn_id,
        "trans_ref_id": "SBXINIT1",
        "fbr_number": fbr.fbr_number,
        "booking_ref": "100123",
        "idempotency_key": "idem-init-1",
        "payment_mode": "GATEWAY",
        "payment_method": None,
        "adapter_name": "online_gateway",
        "amount_paid": Decimal("1180.00"),
        "status": "REVERSED",
    }
    locked = await repo.get_transaction(conn, txn_id, for_update=True)  # type: ignore[arg-type]
    assert locked is not None and "FOR UPDATE" in conn.executed[-1][0]
    assert await repo.get_transaction_by_idempotency_key(conn, "idem-init-1") is not None  # type: ignore[arg-type]
    assert await repo.get_transaction_for_webhook(conn, trans_ref_id="SBXINIT1", gateway_order_id=None) is not None  # type: ignore[arg-type]
    model = await repo.get_transaction_model(conn, txn_id)  # type: ignore[arg-type]
    assert model is not None and model.status == TransactionStatus.REVERSED


@pytest.mark.asyncio
async def test_repository_callback_sync_and_correlation_audit_log() -> None:
    repo = TransactionRepository()
    conn = _FakeConn()
    txn_id = uuid4()

    await repo.update_webhook_outcome(
        conn, transaction_id=txn_id, status=TransactionStatus.SUCCESS, fund_ref_no="pay_1", failure_reason=None  # type: ignore[arg-type]
    )
    await repo.update_polled_gateway_status(conn, txn_id, TransactionStatus.SUCCESS)  # type: ignore[arg-type]
    await repo.mark_callback_synced(conn, txn_id)  # type: ignore[arg-type]
    await repo.mark_callback_failed(conn, txn_id, "timeout")  # type: ignore[arg-type]
    await repo.list_reconciliation_exceptions(conn, max_attempts=10)  # type: ignore[arg-type]

    token = _correlation_id_ctx.set("cid-audit-trace-99")
    try:
        await repo.append_audit_log(
            conn,  # type: ignore[arg-type]
            transaction_id=txn_id,
            fbr_number="9999000123",
            previous_status=TransactionStatus.PENDING_GATEWAY,
            new_status=TransactionStatus.SUCCESS,
            actor_role="WEBHOOK",
            actor_id="online_gateway",
            metadata={"gateway_ref": "pay_123"},
        )
    finally:
        _correlation_id_ctx.reset(token)

    inserted_meta = json.loads(conn.executed[-1][1][6])
    assert inserted_meta == {"gateway_ref": "pay_123", "correlation_id": "cid-audit-trace-99"}
