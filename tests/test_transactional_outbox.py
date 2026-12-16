from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core.exceptions import register_exception_handlers
from app.db.outbox import OutboxStatus, TransactionalOutboxService
from app.main import get_outbox_stats, replay_dead_letter_event


class _OutboxFakeConn:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.fetch_rows: list[dict[str, Any]] = []
        self.execute_return = "UPDATE 1"

    async def execute(self, query: str, *args: Any) -> str:
        self.executed.append((query, args))
        return self.execute_return

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        return self.fetch_rows


@pytest.mark.asyncio
async def test_transactional_outbox_lifecycle_and_dead_letter_replay() -> None:
    svc = TransactionalOutboxService()
    conn = _OutboxFakeConn()
    txn_id = uuid4()

    rec = await svc.enqueue(
        conn,  # type: ignore[arg-type]
        transaction_id=txn_id,
        fbr_number="9999000123",
        payload={"status": "SUCCESS", "amount": "1180.00"},
        max_attempts=2,
    )
    assert rec.status == OutboxStatus.PENDING
    assert len(conn.executed) == 1

    conn.fetch_rows = [
        {
            "outbox_id": rec.outbox_id,
            "transaction_id": txn_id,
            "fbr_number": "9999000123",
            "event_type": "ISTEM_PAYMENT_CALLBACK",
            "payload": '{"status":"SUCCESS","amount":"1180.00"}',
            "status": "PENDING",
            "attempt_count": 0,
            "max_attempts": 2,
            "next_retry_at": datetime.now(timezone.utc),
            "last_error": None,
            "created_at": datetime.now(timezone.utc),
        }
    ]
    claimed = await svc.claim_due_batch(conn, limit=10)  # type: ignore[arg-type]
    assert len(claimed) == 1
    assert claimed[0].payload["status"] == "SUCCESS"

    # Attempt 1 failure stays PENDING with backoff
    st1 = await svc.record_attempt_failure(
        conn, rec.outbox_id, attempt_count=0, max_attempts=2, error="502 upstream"  # type: ignore[arg-type]
    )
    assert st1 == OutboxStatus.PENDING

    # Attempt 2 failure exhausts max_attempts -> DEAD_LETTER
    st2 = await svc.record_attempt_failure(
        conn, rec.outbox_id, attempt_count=1, max_attempts=2, error="504 timeout"  # type: ignore[arg-type]
    )
    assert st2 == OutboxStatus.DEAD_LETTER

    # Replay resets DEAD_LETTER -> PENDING
    assert await svc.replay_dead_letter(conn, rec.outbox_id) is True  # type: ignore[arg-type]
    await svc.mark_delivered(conn, rec.outbox_id)  # type: ignore[arg-type]


def test_outbox_http_endpoints() -> None:
    app = FastAPI()
    register_exception_handlers(app)
    app.add_api_route("/api/v1/outbox/stats", get_outbox_stats, methods=["GET"])
    app.add_api_route("/api/v1/outbox/{outbox_id}/replay", replay_dead_letter_event, methods=["POST"])

    fake_conn = _OutboxFakeConn()
    fake_conn.fetch_rows = [
        {"status": "PENDING", "cnt": 3},
        {"status": "DELIVERED", "cnt": 14},
        {"status": "DEAD_LETTER", "cnt": 1},
    ]

    class _Pool:
        def acquire(self):
            class _Ctx:
                async def __aenter__(self):
                    return fake_conn

                async def __aexit__(self, *a):
                    return False

            return _Ctx()

    app.state.db_pool = _Pool()
    app.state.outbox = TransactionalOutboxService()

    client = TestClient(app)
    stats_res = client.get("/api/v1/outbox/stats")
    assert stats_res.status_code == 200
    assert stats_res.json() == {"pending": 3, "delivered": 14, "dead_letter": 1}

    oid = str(uuid4())
    rep_res = client.post(f"/api/v1/outbox/{oid}/replay")
    assert rep_res.status_code == 200
    assert rep_res.json()["status"] == "PENDING"
