import json
from typing import Any
from uuid import UUID
import asyncpg

from app.core.exceptions import get_correlation_id
from app.core.models import AuditLogModel, FBRRecordModel, TransactionModel
from app.core.state_machine import TransactionStatus


class TransactionRepository:
    """Data access layer isolating PostgreSQL queries and row locks from domain services."""

    async def get_fbr(self, conn: asyncpg.Connection, fbr_number: str) -> FBRRecordModel | None:
        row = await conn.fetchrow("SELECT * FROM fbr_records WHERE fbr_number = $1", fbr_number)
        return FBRRecordModel.model_validate(dict(row)) if row else None

    async def get_transaction(
        self, conn: asyncpg.Connection, transaction_id: UUID, *, for_update: bool = False
    ) -> dict[str, Any] | None:
        suffix = " FOR UPDATE" if for_update else ""
        row = await conn.fetchrow(
            f"SELECT * FROM transactions WHERE transaction_id = $1{suffix}",
            transaction_id,
        )
        return dict(row) if row else None

    async def get_transaction_model(
        self, conn: asyncpg.Connection, transaction_id: UUID
    ) -> TransactionModel | None:
        row = await self.get_transaction(conn, transaction_id)
        return TransactionModel.from_record(row) if row else None

    async def list_transactions_by_fbr(
        self, conn: asyncpg.Connection, fbr_number: str
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            "SELECT * FROM transactions WHERE fbr_number = $1 ORDER BY created_at DESC",
            fbr_number,
        )
        return [dict(r) for r in rows]

    async def list_by_status(
        self, conn: asyncpg.Connection, status: TransactionStatus
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            "SELECT * FROM transactions WHERE status = $1 ORDER BY created_at ASC",
            status.value,
        )
        return [dict(r) for r in rows]

    async def list_unsynced_callbacks(
        self, conn: asyncpg.Connection, *, max_attempts: int
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT * FROM transactions
            WHERE istem_synced = FALSE
              AND istem_sync_attempts < $1
              AND status IN ('PENDING_GATEWAY', 'PENDING_VERIFICATION', 'SUCCESS', 'FAILED', 'CANCELLED')
            """,
            max_attempts,
        )
        return [dict(r) for r in rows]

    async def update_polled_gateway_status(
        self,
        conn: asyncpg.Connection,
        transaction_id: UUID,
        new_status: TransactionStatus,
        *,
        updated_by: str = "reconciliation_worker",
    ) -> None:
        await conn.execute(
            """
            UPDATE transactions
            SET status = $1, istem_synced = FALSE,
                status_updated_by = $2, updated_at = NOW()
            WHERE transaction_id = $3
            """,
            new_status.value,
            updated_by,
            transaction_id,
        )

    async def mark_callback_synced(self, conn: asyncpg.Connection, transaction_id: UUID) -> None:
        await conn.execute(
            """
            UPDATE transactions
            SET istem_synced = TRUE, istem_sync_attempts = istem_sync_attempts + 1,
                istem_last_sync_at = NOW()
            WHERE transaction_id = $1
            """,
            transaction_id,
        )

    async def mark_callback_failed(
        self, conn: asyncpg.Connection, transaction_id: UUID, error_message: str
    ) -> None:
        await conn.execute(
            """
            UPDATE transactions
            SET istem_synced = FALSE, istem_sync_attempts = istem_sync_attempts + 1,
                failure_reason = $1
            WHERE transaction_id = $2
            """,
            error_message,
            transaction_id,
        )

    async def append_audit_log(
        self,
        conn: asyncpg.Connection,
        *,
        transaction_id: UUID,
        fbr_number: str,
        previous_status: TransactionStatus | None,
        new_status: TransactionStatus,
        actor_role: str,
        actor_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        enriched_meta = dict(metadata or {})
        cid = get_correlation_id()
        if cid and "correlation_id" not in enriched_meta:
            enriched_meta["correlation_id"] = cid

        await conn.execute(
            """
            INSERT INTO audit_logs (
                transaction_id, fbr_number, previous_status, new_status,
                actor_role, actor_id, metadata
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
            """,
            transaction_id,
            fbr_number,
            previous_status.value if previous_status else None,
            new_status.value,
            actor_role,
            actor_id,
            json.dumps(enriched_meta, default=str),
        )

    async def list_audit_logs(
        self, conn: asyncpg.Connection, transaction_id: UUID
    ) -> list[AuditLogModel]:
        rows = await conn.fetch(
            "SELECT * FROM audit_logs WHERE transaction_id = $1 ORDER BY created_at ASC",
            transaction_id,
        )
        return [AuditLogModel.from_record(r) for r in rows]
