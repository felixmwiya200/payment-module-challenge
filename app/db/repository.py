import json
from decimal import Decimal
from typing import Any
from uuid import UUID

import asyncpg

from app.core.exceptions import get_correlation_id
from app.core.models import AuditLogModel, FBRRecordModel, TransactionModel
from app.core.state_machine import OfflinePaymentMethod, PaymentMode, TransactionStatus
from app.istem_client.mapper import IStemFBRPayload


class TransactionRepository:
    """Data access layer isolating PostgreSQL queries and row locks from domain services."""

    async def ping(self, conn: asyncpg.Connection) -> bool:
        return (await conn.fetchval("SELECT 1")) == 1

    async def upsert_fbr(
        self, conn: asyncpg.Connection, fbr: IStemFBRPayload, raw_fbr: dict[str, Any]
    ) -> None:
        await conn.execute(
            """
            INSERT INTO fbr_records (
                fbr_number, request_id, bkg_confirmation_id, cust_inst_id,
                equip_id, res_usr_id, user_cat, fbr_stage, invoice_info,
                user_gstin, base_amount, gst_type, gst_amount, tds_amount,
                total_payable, raw_payload
            ) VALUES (
                $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16::jsonb
            )
            ON CONFLICT (fbr_number) DO UPDATE SET
                fbr_stage = EXCLUDED.fbr_stage,
                total_payable = EXCLUDED.total_payable,
                raw_payload = EXCLUDED.raw_payload,
                updated_at = NOW()
            """,
            fbr.fbr_number, fbr.request_id, fbr.bkg_confirmation_id, fbr.cust_inst_id,
            fbr.equip_id, fbr.res_usr_id, fbr.user_cat, fbr.fbr_stage, fbr.invoice_info,
            fbr.user_gstin, fbr.base_amount, fbr.gst_type, fbr.gst_amount, fbr.tds_amount,
            fbr.total_payable, json.dumps(raw_fbr),
        )

    async def get_fbr_row(
        self, conn: asyncpg.Connection, fbr_number: str
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow("SELECT * FROM fbr_records WHERE fbr_number = $1", fbr_number)
        return dict(row) if row else None

    async def get_fbr(self, conn: asyncpg.Connection, fbr_number: str) -> FBRRecordModel | None:
        row = await self.get_fbr_row(conn, fbr_number)
        return FBRRecordModel.model_validate(row) if row else None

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

    async def get_transaction_by_idempotency_key(
        self, conn: asyncpg.Connection, idempotency_key: str
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            "SELECT * FROM transactions WHERE idempotency_key = $1", idempotency_key
        )
        return dict(row) if row else None

    async def get_transaction_for_webhook(
        self,
        conn: asyncpg.Connection,
        *,
        trans_ref_id: str | None,
        gateway_order_id: str | None,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            "SELECT * FROM transactions WHERE trans_ref_id = $1 OR gateway_order_id = $2 FOR UPDATE",
            trans_ref_id,
            gateway_order_id,
        )
        return dict(row) if row else None

    async def create_zero_payment_transaction(
        self,
        conn: asyncpg.Connection,
        *,
        txn_id: UUID,
        trans_ref_id: str,
        fbr_number: str,
        booking_ref: str,
        idempotency_key: str,
        fund_ref_no: str,
        actor_id: str,
    ) -> None:
        await conn.execute(
            """
            INSERT INTO transactions (
                transaction_id, trans_ref_id, fbr_number, booking_ref,
                idempotency_key, payment_mode, adapter_name, amount_paid,
                status, fund_ref_no, status_updated_by
            ) VALUES ($1, $2, $3, $4, $5, 'ZERO_PAYMENT', 'zero_payment', 0.00, 'SUCCESS', $6, $7)
            """,
            txn_id, trans_ref_id, fbr_number, booking_ref, idempotency_key, fund_ref_no, actor_id,
        )

    async def create_initiated_transaction(
        self,
        conn: asyncpg.Connection,
        *,
        txn_id: UUID,
        trans_ref_id: str,
        fbr_number: str,
        booking_ref: str,
        idempotency_key: str,
        payment_mode: PaymentMode,
        payment_method: OfflinePaymentMethod | None,
        adapter_name: str,
        amount_paid: Decimal,
        grant_code: str | None,
        maker_id: str | None,
        actor_id: str,
    ) -> None:
        await conn.execute(
            """
            INSERT INTO transactions (
                transaction_id, trans_ref_id, fbr_number, booking_ref,
                idempotency_key, payment_mode, payment_method, adapter_name,
                amount_paid, status, grant_code, maker_id, status_updated_by
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'INITIATED', $10, $11, $12)
            """,
            txn_id, trans_ref_id, fbr_number, booking_ref, idempotency_key,
            payment_mode.value, payment_method.value if payment_method else None,
            adapter_name, amount_paid, grant_code, maker_id, actor_id,
        )

    async def update_initiated_outcome(
        self,
        conn: asyncpg.Connection,
        *,
        transaction_id: UUID,
        status: TransactionStatus,
        gateway_order_id: str | None,
        fund_ref_no: str | None,
        failure_reason: str | None,
    ) -> None:
        await conn.execute(
            """
            UPDATE transactions
            SET status = $1, gateway_order_id = $2, fund_ref_no = $3,
                failure_reason = $4, updated_at = NOW()
            WHERE transaction_id = $5
            """,
            status.value, gateway_order_id, fund_ref_no, failure_reason, transaction_id,
        )

    async def update_webhook_outcome(
        self,
        conn: asyncpg.Connection,
        *,
        transaction_id: UUID,
        status: TransactionStatus,
        fund_ref_no: str,
        failure_reason: str | None,
    ) -> None:
        await conn.execute(
            """
            UPDATE transactions
            SET status = $1, fund_ref_no = $2, failure_reason = $3,
                status_updated_by = 'gateway_webhook', updated_at = NOW()
            WHERE transaction_id = $4
            """,
            status.value, fund_ref_no, failure_reason, transaction_id,
        )

    async def credit_grant_balance_fallback(
        self, conn: asyncpg.Connection, *, grant_code: str, amount: Decimal
    ) -> None:
        await conn.execute(
            """
            UPDATE grant_ledgers
            SET available_balance = available_balance + $1,
                updated_at = NOW()
            WHERE grant_code = $2
            """,
            amount, grant_code,
        )

    async def update_checker_verification(
        self,
        conn: asyncpg.Connection,
        *,
        transaction_id: UUID,
        target_status: TransactionStatus,
        checker_id: str,
        remarks: str | None,
    ) -> None:
        await conn.execute(
            """
            UPDATE transactions
            SET status = $1, checker_id = $2, remarks = COALESCE($3, remarks),
                verified_at = NOW(), status_updated_by = $2, updated_at = NOW()
            WHERE transaction_id = $4
            """,
            target_status.value, checker_id, remarks, transaction_id,
        )

    async def mark_transaction_reversed(
        self,
        conn: asyncpg.Connection,
        *,
        transaction_id: UUID,
        remarks: str,
        actor_id: str,
    ) -> None:
        await conn.execute(
            "UPDATE transactions SET status = 'REVERSED', remarks = $1, status_updated_by = $2, updated_at = NOW() WHERE transaction_id = $3",
            remarks, actor_id, transaction_id,
        )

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
            new_status.value, updated_by, transaction_id,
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
            error_message, transaction_id,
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
            transaction_id, fbr_number, previous_status.value if previous_status else None,
            new_status.value, actor_role, actor_id, json.dumps(enriched_meta, default=str),
        )

    async def list_audit_log_rows(
        self, conn: asyncpg.Connection, transaction_id: UUID
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            "SELECT * FROM audit_logs WHERE transaction_id = $1 ORDER BY created_at ASC",
            transaction_id,
        )
        return [dict(r) for r in rows]

    async def list_audit_logs(
        self, conn: asyncpg.Connection, transaction_id: UUID
    ) -> list[AuditLogModel]:
        rows = await self.list_audit_log_rows(conn, transaction_id)
        return [AuditLogModel.from_record(r) for r in rows]

    async def list_reconciliation_exceptions(
        self, conn: asyncpg.Connection, *, max_attempts: int
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT transaction_id, trans_ref_id, fbr_number, status, adapter_name,
                   istem_synced, istem_sync_attempts, failure_reason, updated_at
            FROM transactions
            WHERE status IN ('PENDING_GATEWAY', 'PENDING_VERIFICATION')
               OR (istem_synced = FALSE AND istem_sync_attempts >= $1)
            ORDER BY updated_at ASC
            """,
            max_attempts,
        )
        return [dict(r) for r in rows]

    async def mark_outbox_pending_delivered(
        self, conn: asyncpg.Connection, transaction_id: UUID
    ) -> None:
        await conn.execute(
            """
            UPDATE outbox_events
            SET status = 'DELIVERED', delivered_at = NOW(), last_error = NULL
            WHERE transaction_id = $1 AND status = 'PENDING'
            """,
            transaction_id,
        )

    async def get_pending_outbox_for_transaction(
        self, conn: asyncpg.Connection, transaction_id: UUID
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT outbox_id, attempt_count, max_attempts
            FROM outbox_events
            WHERE transaction_id = $1 AND status = 'PENDING'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            transaction_id,
        )
        return dict(row) if row else None
