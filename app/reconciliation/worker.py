import asyncio
import logging
from typing import Any
from uuid import UUID

import asyncpg

from app.core.models import CallbackSyncRequest
from app.core.orchestrator import PaymentOrchestrator
from app.core.state_machine import PaymentMode, TransactionStatus, validate_transition
from app.db.outbox import TransactionalOutboxService
from app.db.repository import TransactionRepository

logger = logging.getLogger(__name__)


class ReconciliationWorker:
    """Reconciles pending online gateway orders and retries unsynced I-STEM callbacks."""

    def __init__(
        self,
        db_pool: asyncpg.Pool,
        orchestrator: PaymentOrchestrator,
        max_sync_attempts: int = 10,
        repository: TransactionRepository | None = None,
        outbox: TransactionalOutboxService | None = None,
    ) -> None:
        self.db_pool = db_pool
        self.orchestrator = orchestrator
        self.max_sync_attempts = max_sync_attempts
        self.repo = repository or TransactionRepository()
        self.outbox = outbox or TransactionalOutboxService()

    async def reconcile_all(self) -> dict[str, Any]:
        gateway_checked = 0
        callbacks_retried = 0
        handled_txn_ids: set[UUID] = set()

        async with self.db_pool.acquire() as conn:
            pending_rows = await self.repo.list_by_status(conn, TransactionStatus.PENDING_GATEWAY)
            for row in pending_rows:
                adapter = self.orchestrator.adapters.get(row["adapter_name"])
                if not adapter:
                    continue
                ref = row["fund_ref_no"] or row["gateway_order_id"] or row["trans_ref_id"]
                live_status = await adapter.check_status(ref)
                gateway_checked += 1
                if live_status != TransactionStatus.PENDING_GATEWAY:
                    validate_transition(
                        TransactionStatus.PENDING_GATEWAY, live_status, PaymentMode(row["payment_mode"])
                    )
                    sync_req = CallbackSyncRequest.from_record(
                        row,
                        status=live_status,
                        updated_by="reconciliation_worker",
                    )
                    async with conn.transaction():
                        await self.repo.update_polled_gateway_status(
                            conn,
                            row["transaction_id"],
                            live_status,
                            updated_by="reconciliation_worker",
                        )
                        await self.orchestrator._record_ledger_safely(
                            conn, txn_row=row, new_status=live_status
                        )
                        outbox_id = await self.orchestrator._enqueue_outbox_safely(
                            conn, sync_req=sync_req
                        )
                    await self.orchestrator.sync_transaction_callback(
                        conn,
                        sync_req,
                        outbox_id=outbox_id,
                    )
                    handled_txn_ids.add(UUID(str(row["transaction_id"])))

            unsynced_rows = await self.repo.list_unsynced_callbacks(
                conn, max_attempts=self.max_sync_attempts
            )
            for row in unsynced_rows:
                txn_uuid = UUID(str(row["transaction_id"]))
                if txn_uuid in handled_txn_ids:
                    continue
                await self.orchestrator.sync_transaction_callback(
                    conn,
                    CallbackSyncRequest.from_record(row),
                )
                handled_txn_ids.add(txn_uuid)
                callbacks_retried += 1

            try:
                due_events = await self.outbox.claim_due_batch(conn, limit=25)
            except NotImplementedError:
                due_events = []

            for event in due_events:
                if event.transaction_id in handled_txn_ids:
                    continue
                txn_row = await self.repo.get_transaction(conn, event.transaction_id)
                if not txn_row or txn_row.get("istem_synced"):
                    await self.outbox.mark_delivered(conn, event.outbox_id)
                    continue
                cb_req = CallbackSyncRequest.from_record(
                    txn_row,
                    status=TransactionStatus(str(event.payload.get("status") or txn_row["status"])),
                    updated_by=str(
                        event.payload.get("updated_by")
                        or txn_row.get("status_updated_by")
                        or "outbox_worker"
                    ),
                    remarks=event.payload.get("remarks"),
                )
                await self.orchestrator.sync_transaction_callback(
                    conn,
                    cb_req,
                    outbox_id=event.outbox_id,
                    attempt_count=event.attempt_count,
                    max_attempts=event.max_attempts,
                )
                handled_txn_ids.add(event.transaction_id)
                callbacks_retried += 1

        return {
            "pending_gateway_checked": gateway_checked,
            "unsynced_callbacks_retried": callbacks_retried,
        }

    async def get_exceptions(self) -> dict[str, Any]:
        """Return stuck gateway/offline transactions and exhausted callback retries."""
        async with self.db_pool.acquire() as conn:
            items = await self.repo.list_reconciliation_exceptions(
                conn, max_attempts=self.max_sync_attempts
            )
        dead_letter_count = sum(
            1 for r in items if not r["istem_synced"] and r["istem_sync_attempts"] >= self.max_sync_attempts
        )
        return {
            "total_exceptions": len(items),
            "dead_letter_unsynced": dead_letter_count,
            "max_sync_attempts": self.max_sync_attempts,
            "items": items,
        }

    async def run_periodic(self, interval_seconds: int) -> None:
        """Background reconciliation loop stopped cleanly via asyncio.CancelledError."""
        while True:
            try:
                await self.reconcile_all()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Periodic reconciliation error")
            await asyncio.sleep(interval_seconds)
