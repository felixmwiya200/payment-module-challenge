from datetime import datetime, timezone
from decimal import Decimal
import json
from typing import Any
from uuid import uuid4
import pytest

from app.core.exceptions import _correlation_id_ctx
from app.core.state_machine import TransactionStatus
from app.db.repository import TransactionRepository


class _FakeConn:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.row_response: dict[str, Any] | None = None
        self.rows_response: list[dict[str, Any]] = []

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
async def test_repository_fbr_and_transaction_queries(sample_fbr_v1: dict[str, Any]) -> None:
    repo = TransactionRepository()
    conn = _FakeConn()

    conn.row_response = sample_fbr_v1
    fbr = await repo.get_fbr(conn, sample_fbr_v1["fbr_number"])  # type: ignore[arg-type]
    assert fbr is not None
    assert fbr.fbr_number == sample_fbr_v1["fbr_number"]

    txn_id = uuid4()
    conn.row_response = {
        "transaction_id": txn_id,
        "trans_ref_id": "TXN-REPO-1",
        "fbr_number": sample_fbr_v1["fbr_number"],
        "booking_ref": "BKG-200456",
        "idempotency_key": "idem-repo-1",
        "payment_mode": "GATEWAY",
        "payment_method": None,
        "adapter_name": "online_gateway",
        "amount_paid": Decimal("1180.00"),
        "status": "PENDING_GATEWAY",
    }
    locked = await repo.get_transaction(conn, txn_id, for_update=True)  # type: ignore[arg-type]
    assert locked is not None
    assert "FOR UPDATE" in conn.executed[-1][0]

    model = await repo.get_transaction_model(conn, txn_id)  # type: ignore[arg-type]
    assert model is not None
    assert model.transaction_id == txn_id


@pytest.mark.asyncio
async def test_repository_callback_sync_and_correlation_audit_log() -> None:
    repo = TransactionRepository()
    conn = _FakeConn()
    txn_id = uuid4()

    await repo.update_polled_gateway_status(conn, txn_id, TransactionStatus.SUCCESS)  # type: ignore[arg-type]
    assert conn.executed[-1][1][0] == "SUCCESS"

    await repo.mark_callback_synced(conn, txn_id)  # type: ignore[arg-type]
    assert "istem_synced = TRUE" in conn.executed[-1][0]

    await repo.mark_callback_failed(conn, txn_id, "timeout")  # type: ignore[arg-type]
    assert conn.executed[-1][1][0] == "timeout"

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

    conn.rows_response = [
        {
            "log_id": uuid4(),
            "transaction_id": txn_id,
            "fbr_number": "9999000123",
            "previous_status": "PENDING_GATEWAY",
            "new_status": "SUCCESS",
            "actor_role": "WEBHOOK",
            "actor_id": "online_gateway",
            "metadata": inserted_meta,
            "created_at": datetime.now(timezone.utc),
        }
    ]
    logs = await repo.list_audit_logs(conn, txn_id)  # type: ignore[arg-type]
    assert len(logs) == 1
    assert logs[0].metadata["correlation_id"] == "cid-audit-trace-99"
