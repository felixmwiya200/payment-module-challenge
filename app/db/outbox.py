from datetime import datetime, timedelta, timezone
from enum import Enum
import json
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from pydantic import BaseModel, Field

from app.core.resilience import compute_backoff_seconds


class OutboxStatus(str, Enum):
    PENDING = "PENDING"
    DELIVERED = "DELIVERED"
    DEAD_LETTER = "DEAD_LETTER"


OUTBOX_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS outbox_events (
    outbox_id UUID PRIMARY KEY,
    transaction_id UUID NOT NULL,
    fbr_number VARCHAR(64) NOT NULL,
    event_type VARCHAR(64) NOT NULL DEFAULT 'ISTEM_PAYMENT_CALLBACK',
    payload JSONB NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'DELIVERED', 'DEAD_LETTER')),
    attempt_count INT NOT NULL DEFAULT 0,
    max_attempts INT NOT NULL DEFAULT 8,
    next_retry_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_error TEXT,
    delivered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_outbox_pending_due
    ON outbox_events (status, next_retry_at)
    WHERE status = 'PENDING';
"""


class OutboxRecord(BaseModel):
    outbox_id: UUID = Field(default_factory=uuid4)
    transaction_id: UUID
    fbr_number: str
    event_type: str = "ISTEM_PAYMENT_CALLBACK"
    payload: dict[str, Any]
    status: OutboxStatus = OutboxStatus.PENDING
    attempt_count: int = 0
    max_attempts: int = 8
    next_retry_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_error: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class OutboxStats(BaseModel):
    pending: int = 0
    delivered: int = 0
    dead_letter: int = 0


class TransactionalOutboxService:
    """Svix-style transactional outbox with SKIP LOCKED batching and dead-letter replay."""

    async def enqueue(
        self,
        conn: asyncpg.Connection,
        *,
        transaction_id: UUID,
        fbr_number: str,
        payload: dict[str, Any],
        event_type: str = "ISTEM_PAYMENT_CALLBACK",
        max_attempts: int = 8,
    ) -> OutboxRecord:
        rec = OutboxRecord(
            transaction_id=transaction_id,
            fbr_number=fbr_number,
            event_type=event_type,
            payload=payload,
            max_attempts=max_attempts,
        )
        await conn.execute(
            """
            INSERT INTO outbox_events (
                outbox_id, transaction_id, fbr_number, event_type,
                payload, status, attempt_count, max_attempts, next_retry_at
            ) VALUES ($1, $2, $3, $4, $5::jsonb, 'PENDING', 0, $6, $7)
            """,
            rec.outbox_id,
            rec.transaction_id,
            rec.fbr_number,
            rec.event_type,
            json.dumps(rec.payload, default=str),
            rec.max_attempts,
            rec.next_retry_at,
        )
        return rec

    async def claim_due_batch(self, conn: asyncpg.Connection, *, limit: int = 25) -> list[OutboxRecord]:
        rows = await conn.fetch(
            """
            SELECT outbox_id, transaction_id, fbr_number, event_type, payload,
                   status, attempt_count, max_attempts, next_retry_at, last_error, created_at
            FROM outbox_events
            WHERE status = 'PENDING' AND next_retry_at <= NOW()
            ORDER BY next_retry_at ASC, created_at ASC
            LIMIT $1
            FOR UPDATE SKIP LOCKED
            """,
            limit,
        )
        claimed: list[OutboxRecord] = []
        for r in rows:
            raw_payload = r["payload"]
            parsed = json.loads(raw_payload) if isinstance(raw_payload, str) else dict(raw_payload)
            claimed.append(
                OutboxRecord(
                    outbox_id=UUID(str(r["outbox_id"])),
                    transaction_id=UUID(str(r["transaction_id"])),
                    fbr_number=str(r["fbr_number"]),
                    event_type=str(r["event_type"]),
                    payload=parsed,
                    status=OutboxStatus(r["status"]),
                    attempt_count=int(r["attempt_count"]),
                    max_attempts=int(r["max_attempts"]),
                    next_retry_at=r["next_retry_at"],
                    last_error=r["last_error"],
                    created_at=r["created_at"],
                )
            )
        return claimed

    async def mark_delivered(self, conn: asyncpg.Connection, outbox_id: UUID) -> None:
        await conn.execute(
            """
            UPDATE outbox_events
            SET status = 'DELIVERED',
                attempt_count = attempt_count + 1,
                delivered_at = NOW(),
                last_error = NULL
            WHERE outbox_id = $1
            """,
            outbox_id,
        )

    async def record_attempt_failure(
        self,
        conn: asyncpg.Connection,
        outbox_id: UUID,
        *,
        attempt_count: int,
        max_attempts: int,
        error: str,
    ) -> OutboxStatus:
        next_attempt = attempt_count + 1
        if next_attempt >= max_attempts:
            await conn.execute(
                """
                UPDATE outbox_events
                SET status = 'DEAD_LETTER',
                    attempt_count = $2,
                    last_error = $3
                WHERE outbox_id = $1
                """,
                outbox_id,
                next_attempt,
                error[:1000],
            )
            return OutboxStatus.DEAD_LETTER

        delay_sec = compute_backoff_seconds(next_attempt - 1, base_delay=2.0, max_delay=300.0)
        next_retry = datetime.now(timezone.utc) + timedelta(seconds=delay_sec)
        await conn.execute(
            """
            UPDATE outbox_events
            SET attempt_count = $2,
                next_retry_at = $3,
                last_error = $4
            WHERE outbox_id = $1
            """,
            outbox_id,
            next_attempt,
            next_retry,
            error[:1000],
        )
        return OutboxStatus.PENDING

    async def replay_dead_letter(self, conn: asyncpg.Connection, outbox_id: UUID) -> bool:
        tag = await conn.execute(
            """
            UPDATE outbox_events
            SET status = 'PENDING',
                attempt_count = 0,
                next_retry_at = NOW(),
                last_error = NULL
            WHERE outbox_id = $1 AND status = 'DEAD_LETTER'
            """,
            outbox_id,
        )
        return tag.endswith("1")

    async def stats(self, conn: asyncpg.Connection) -> OutboxStats:
        rows = await conn.fetch(
            "SELECT status, COUNT(*)::int AS cnt FROM outbox_events GROUP BY status"
        )
        counts = {r["status"]: int(r["cnt"]) for r in rows}
        return OutboxStats(
            pending=counts.get(OutboxStatus.PENDING.value, 0),
            delivered=counts.get(OutboxStatus.DELIVERED.value, 0),
            dead_letter=counts.get(OutboxStatus.DEAD_LETTER.value, 0),
        )
