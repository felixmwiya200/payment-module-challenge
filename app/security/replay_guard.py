from datetime import datetime, timezone
import asyncpg
from fastapi import HTTPException


class ReplayGuard:
    """Blocks stale/replayed webhooks via timestamp window and event_id deduplication."""

    def __init__(self, db_pool: asyncpg.Pool, max_skew_seconds: int = 300) -> None:
        self.db_pool = db_pool
        self.max_skew_seconds = max_skew_seconds

    def validate_timestamp(self, timestamp_header: str) -> datetime:
        try:
            if timestamp_header.isdigit():
                event_dt = datetime.fromtimestamp(int(timestamp_header), tz=timezone.utc)
            else:
                event_dt = datetime.fromisoformat(timestamp_header.replace("Z", "+00:00"))
                if event_dt.tzinfo is None:
                    event_dt = event_dt.replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid X-Timestamp header") from exc

        skew = abs((datetime.now(timezone.utc) - event_dt).total_seconds())
        if skew > self.max_skew_seconds:
            raise HTTPException(
                status_code=401,
                detail=f"Webhook timestamp outside {self.max_skew_seconds}s replay window",
            )
        return event_dt

    async def check_and_record(
        self, *, event_id: str, source: str, timestamp_header: str
    ) -> bool:
        event_dt = self.validate_timestamp(timestamp_header)
        async with self.db_pool.acquire() as conn:
            inserted = await conn.fetchval(
                """
                INSERT INTO processed_events (event_id, source, event_timestamp)
                VALUES ($1, $2, $3)
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_id
                """,
                event_id,
                source,
                event_dt,
            )
            return inserted is not None