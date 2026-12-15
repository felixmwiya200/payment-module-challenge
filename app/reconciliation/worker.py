from decimal import Decimal
from typing import Any
import asyncpg

from app.core.orchestrator import PaymentOrchestrator
from app.core.state_machine import PaymentMode, TransactionStatus, validate_transition


class ReconciliationWorker:
    """Reconciles pending online gateway orders and retries unsynced I-STEM callbacks."""

    def __init__(self, db_pool: asyncpg.Pool, orchestrator: PaymentOrchestrator) -> None:
        self.db_pool = db_pool
        self.orchestrator = orchestrator

    async def reconcile_all(self) -> dict[str, Any]:
        gateway_checked = 0
        callbacks_retried = 0

        async with self.db_pool.acquire() as conn:
            pending_rows = await conn.fetch("SELECT * FROM transactions WHERE status = 'PENDING_GATEWAY'")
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
                    await conn.execute(
                        """
                        UPDATE transactions
                        SET status = $1, istem_synced = FALSE,
                            status_updated_by = 'reconciliation_worker', updated_at = NOW()
                        WHERE transaction_id = $2
                        """,
                        live_status.value, row["transaction_id"],
                    )
                    await self.orchestrator._sync_callback_only(
                        conn, row["transaction_id"], row["fbr_number"], row["booking_ref"],
                        row["trans_ref_id"], Decimal(str(row["amount_paid"])),
                        live_status, row["fund_ref_no"] or row["trans_ref_id"],
                        "reconciliation_worker", row["transaction_date"],
                    )

            unsynced_rows = await conn.fetch(
                """
                SELECT * FROM transactions
                WHERE istem_synced = FALSE
                  AND status IN ('PENDING_GATEWAY', 'PENDING_VERIFICATION', 'SUCCESS', 'FAILED', 'CANCELLED')
                """
            )
            for row in unsynced_rows:
                await self.orchestrator._sync_callback_only(
                    conn, row["transaction_id"], row["fbr_number"], row["booking_ref"],
                    row["trans_ref_id"], Decimal(str(row["amount_paid"])),
                    TransactionStatus(row["status"]), row["fund_ref_no"] or row["trans_ref_id"],
                    row["status_updated_by"], row["transaction_date"],
                )
                callbacks_retried += 1

        return {
            "pending_gateway_checked": gateway_checked,
            "unsynced_callbacks_retried": callbacks_retried,
        }