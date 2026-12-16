from datetime import datetime, timezone
from decimal import Decimal
import json
import logging
from typing import Any
from uuid import UUID
import uuid
import asyncpg

from app.adapters.base import BasePaymentAdapter, PaymentInitiationRequest, RefundRequest
from app.adapters.grant_ledger import GrantLedgerAdapter
from app.adapters.registry import AdapterRegistry
from app.core.models import CallbackSyncRequest
from app.db.repository import TransactionRepository
from app.core.resilience import CircuitBreakerRegistry
from app.db.ledger import FinancialLedgerService
from app.core.state_machine import (
    OfflinePaymentMethod,
    PaymentMode,
    TransactionStatus,
    to_istem_callback_status,
    validate_transition,
)
from app.istem_client.client import IStemSandboxClient
from app.istem_client.mapper import (
    IStemFBRPayload,
    OutboundCallbackPayload,
    SavePaymentDetailsRequest,
)

logger = logging.getLogger(__name__)


class PaymentOrchestrator:
    """Coordinates FBR ingestion, adapter execution, state transitions, and I-STEM sync."""

    def __init__(
        self,
        db_pool: asyncpg.Pool,
        istem_client: IStemSandboxClient,
        adapters: dict[str, BasePaymentAdapter] | AdapterRegistry,
        dry_run: bool = True,
        repository: TransactionRepository | None = None,
    ) -> None:
        self.db_pool = db_pool
        self.istem_client = istem_client
        if isinstance(adapters, AdapterRegistry):
            self.registry = adapters
            self.adapters = adapters.as_dict()
        else:
            self.registry = AdapterRegistry(adapters)
            self.adapters = adapters
        self.dry_run = dry_run
        self.ledger = FinancialLedgerService()
        self.repo = repository or TransactionRepository()

        self.circuits = CircuitBreakerRegistry()
    async def ingest_fbr(self, raw_fbr: dict[str, Any]) -> IStemFBRPayload:
        fbr = self.istem_client.validate_fbr_payload(raw_fbr)
        async with self.db_pool.acquire() as conn:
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
        return fbr

    async def initiate_payment(
        self,
        *,
        fbr_number: str,
        adapter_name: str,
        payment_mode: PaymentMode,
        payment_method: OfflinePaymentMethod | None,
        idempotency_key: str,
        actor_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        meta = metadata or {}
        async with self.db_pool.acquire() as conn:
            existing = await conn.fetchrow(
                "SELECT * FROM transactions WHERE idempotency_key = $1", idempotency_key
            )
            if existing:
                return dict(existing)

            fbr = await conn.fetchrow("SELECT * FROM fbr_records WHERE fbr_number = $1", fbr_number)
            if not fbr:
                raise ValueError(f"FBR {fbr_number} not found; ingest FBR first")

            amount_paid = Decimal(str(fbr["total_payable"]))
            booking_ref = str(fbr["request_id"])
            txn_id = uuid.uuid4()
            trans_ref_id = f"SBX{uuid.uuid4().hex[:11].upper()}"

            if payment_mode == PaymentMode.ZERO_PAYMENT or amount_paid == Decimal("0.00"):
                validate_transition(
                    TransactionStatus.INITIATED, TransactionStatus.SUCCESS, PaymentMode.ZERO_PAYMENT
                )
                fund_ref = f"ZERO-{trans_ref_id}"
                await conn.execute(
                    """
                    INSERT INTO transactions (
                        transaction_id, trans_ref_id, fbr_number, booking_ref,
                        idempotency_key, payment_mode, adapter_name, amount_paid,
                        status, fund_ref_no, status_updated_by
                    ) VALUES ($1, $2, $3, $4, $5, 'ZERO_PAYMENT', 'zero_payment', 0.00, 'SUCCESS', $6, $7)
                    """,
                    txn_id, trans_ref_id, fbr_number, booking_ref, idempotency_key, fund_ref, actor_id,
                )
                await self._log_audit(
                    conn, txn_id, fbr_number, TransactionStatus.INITIATED,
                    TransactionStatus.SUCCESS, "SYSTEM", actor_id, {"mode": "ZERO_PAYMENT"},
                )
                await self._register_and_sync_istem(
                    conn, txn_id, fbr_number, booking_ref, trans_ref_id,
                    Decimal("0.00"), PaymentMode.ZERO_PAYMENT, None,
                    TransactionStatus.SUCCESS, fund_ref, actor_id,
                )
                row = await conn.fetchrow("SELECT * FROM transactions WHERE transaction_id = $1", txn_id)
                return dict(row)

            adapter = self.adapters.get(adapter_name)
            if not adapter:
                raise ValueError(f"Unsupported or disabled adapter: {adapter_name}")

            effective_method = (
                OfflinePaymentMethod.CREDIT_NOTE
                if adapter_name == "grant_ledger" and payment_method is None
                else payment_method
            )

            init_req = PaymentInitiationRequest(
                transaction_id=txn_id,
                trans_ref_id=trans_ref_id,
                fbr_number=fbr_number,
                booking_ref=booking_ref,
                amount_paid=amount_paid,
                res_usr_id=int(fbr["res_usr_id"]),
                idempotency_key=idempotency_key,
                payment_mode=payment_mode,
                payment_method=effective_method,
                metadata=meta,
            )

            if isinstance(adapter, GrantLedgerAdapter):
                async with conn.transaction():
                    await conn.execute(
                        """
                        INSERT INTO transactions (
                            transaction_id, trans_ref_id, fbr_number, booking_ref,
                            idempotency_key, payment_mode, payment_method, adapter_name,
                            amount_paid, status, grant_code, maker_id, status_updated_by
                        ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'INITIATED', $10, $11, $12)
                        """,
                        txn_id, trans_ref_id, fbr_number, booking_ref, idempotency_key,
                        payment_mode.value, effective_method.value if effective_method else None,
                        adapter_name, amount_paid, meta.get("grant_code"),
                        actor_id if payment_mode == PaymentMode.OFFLINE else None, actor_id,
                    )
                    adapter_res = await adapter.debit_grant(conn, init_req)
                    validate_transition(TransactionStatus.INITIATED, adapter_res.status, payment_mode)
                    await conn.execute(
                        """
                        UPDATE transactions
                        SET status = $1, gateway_order_id = $2, fund_ref_no = $3,
                            failure_reason = $4, updated_at = NOW()
                        WHERE transaction_id = $5
                        """,
                        adapter_res.status.value, adapter_res.gateway_order_id, adapter_res.fund_ref_no,
                        adapter_res.message if adapter_res.status == TransactionStatus.FAILED else None,
                        txn_id,
                    )
                    await self._log_audit(
                        conn, txn_id, fbr_number, TransactionStatus.INITIATED,
                        adapter_res.status, "RESEARCHER", actor_id, {"message": adapter_res.message},
                    )
            else:
                await conn.execute(
                    """
                    INSERT INTO transactions (
                        transaction_id, trans_ref_id, fbr_number, booking_ref,
                        idempotency_key, payment_mode, payment_method, adapter_name,
                        amount_paid, status, grant_code, maker_id, status_updated_by
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'INITIATED', $10, $11, $12)
                    """,
                    txn_id, trans_ref_id, fbr_number, booking_ref, idempotency_key,
                    payment_mode.value, effective_method.value if effective_method else None,
                    adapter_name, amount_paid, meta.get("grant_code"),
                    actor_id if payment_mode == PaymentMode.OFFLINE else None, actor_id,
                )

        if not isinstance(adapter, GrantLedgerAdapter):
            breaker = self.circuits.get_or_create(f"adapter:{adapter_name}")
            adapter_res = await breaker.call(lambda: adapter.initiate_payment(init_req))
            validate_transition(TransactionStatus.INITIATED, adapter_res.status, payment_mode)

        async with self.db_pool.acquire() as conn:
            if not isinstance(adapter, GrantLedgerAdapter):
                async with conn.transaction():
                    await conn.execute(
                        """
                        UPDATE transactions
                        SET status = $1, gateway_order_id = $2, fund_ref_no = $3,
                            failure_reason = $4, updated_at = NOW()
                        WHERE transaction_id = $5
                        """,
                        adapter_res.status.value, adapter_res.gateway_order_id, adapter_res.fund_ref_no,
                        adapter_res.message if adapter_res.status == TransactionStatus.FAILED else None,
                        txn_id,
                    )
                    await self._log_audit(
                        conn, txn_id, fbr_number, TransactionStatus.INITIATED,
                        adapter_res.status, "RESEARCHER", actor_id, {"message": adapter_res.message},
                    )
            await self._register_and_sync_istem(
                conn, txn_id, fbr_number, booking_ref, trans_ref_id,
                amount_paid, payment_mode, effective_method,
                adapter_res.status, adapter_res.fund_ref_no or trans_ref_id, actor_id,
            )
            row = await conn.fetchrow("SELECT * FROM transactions WHERE transaction_id = $1", txn_id)
            result = dict(row)
            result["redirect_url"] = adapter_res.redirect_url
            result["sdk_payload"] = adapter_res.sdk_payload
            result["message"] = adapter_res.message
            return result

    async def process_gateway_webhook(
        self,
        *,
        adapter_name: str,
        headers: dict[str, str],
        raw_body: bytes,
        verified_callback: Any = None,
    ) -> dict[str, Any]:
        adapter = self.adapters.get(adapter_name)
        if not adapter:
            raise ValueError(f"Unknown adapter: {adapter_name}")

        cb = verified_callback if verified_callback is not None else await adapter.verify_callback(headers, raw_body)
        if not cb.is_valid:
            raise PermissionError("Invalid gateway webhook signature")

        async with self.db_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM transactions WHERE trans_ref_id = $1 OR gateway_order_id = $2 FOR UPDATE",
                cb.trans_ref_id, cb.gateway_order_id,
            )
            if not row:
                raise ValueError("Matching transaction not found for webhook")

            current_status = TransactionStatus(row["status"])
            if current_status in {TransactionStatus.SUCCESS, TransactionStatus.FAILED, TransactionStatus.CANCELLED}:
                return dict(row)

            validate_transition(current_status, cb.status, PaymentMode(row["payment_mode"]))
            fund_ref = cb.fund_ref_no or row["fund_ref_no"] or row["trans_ref_id"]

            await conn.execute(
                """
                UPDATE transactions
                SET status = $1, fund_ref_no = $2, failure_reason = $3,
                    status_updated_by = 'gateway_webhook', updated_at = NOW()
                WHERE transaction_id = $4
                """,
                cb.status.value, fund_ref, cb.failure_reason, row["transaction_id"],
            )
            await self._log_audit(
                conn, row["transaction_id"], row["fbr_number"], current_status,
                cb.status, "WEBHOOK", adapter_name, cb.raw_payload,
            )
            await self.sync_transaction_callback(
                conn,
                CallbackSyncRequest.from_record(
                    {**dict(row), "fund_ref_no": fund_ref},
                    status=cb.status,
                    updated_by="gateway_webhook",
                ),
            )
            updated = await conn.fetchrow(
                "SELECT * FROM transactions WHERE transaction_id = $1", row["transaction_id"]
            )
            return dict(updated)

    async def verify_offline_transaction(
        self, *, transaction_id: UUID, checker_id: str, approved: bool, remarks: str | None = None
    ) -> dict[str, Any]:
        target_status = TransactionStatus.SUCCESS if approved else TransactionStatus.FAILED
        async with self.db_pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    "SELECT * FROM transactions WHERE transaction_id = $1 FOR UPDATE", transaction_id
                )
                if not row:
                    raise ValueError(f"Transaction {transaction_id} not found")
                if row["maker_id"] and row["maker_id"] == checker_id:
                    raise PermissionError("Maker and Checker must be distinct users")

                current_status = TransactionStatus(row["status"])
                validate_transition(
                    current_status, target_status, PaymentMode(row["payment_mode"]), checker_verified=approved
                )
                fund_ref = row["fund_ref_no"] or row["trans_ref_id"]

                grant_refunded = False
                if not approved and row["adapter_name"] == "grant_ledger" and row["grant_code"]:
                    adapter = self.adapters.get("grant_ledger")
                    amount_paid = Decimal(str(row["amount_paid"]))
                    if isinstance(adapter, GrantLedgerAdapter):
                        await adapter.credit_grant(conn, row["grant_code"], amount_paid)
                    else:
                        await conn.execute(
                            """
                            UPDATE grant_ledgers
                            SET available_balance = available_balance + $1,
                                updated_at = NOW()
                            WHERE grant_code = $2
                            """,
                            amount_paid,
                            row["grant_code"],
                        )
                    grant_refunded = True

                await conn.execute(
                    """
                    UPDATE transactions
                    SET status = $1, checker_id = $2, remarks = COALESCE($3, remarks),
                        verified_at = NOW(), status_updated_by = $2, updated_at = NOW()
                    WHERE transaction_id = $4
                    """,
                    target_status.value, checker_id, remarks, transaction_id,
                )
                audit_meta: dict[str, Any] = {"approved": approved, "remarks": remarks}
                if grant_refunded:
                    audit_meta["grant_refunded"] = True
                    audit_meta["grant_code"] = row["grant_code"]
                await self._log_audit(
                    conn, transaction_id, row["fbr_number"], current_status,
                    target_status, "CHECKER", checker_id, audit_meta,
                )

            await self.sync_transaction_callback(
                conn,
                CallbackSyncRequest.from_record(
                    {**dict(row), "fund_ref_no": fund_ref},
                    status=target_status,
                    updated_by=checker_id,
                ),
            )
            updated = await conn.fetchrow(
                "SELECT * FROM transactions WHERE transaction_id = $1", transaction_id
            )
            return dict(updated)

    async def refund_transaction(
        self, *, transaction_id: UUID, actor_id: str, reason: str
    ) -> dict[str, Any]:
        async with self.db_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM transactions WHERE transaction_id = $1", transaction_id
            )
            if not row:
                raise ValueError(f"Transaction {transaction_id} not found")

            current_status = TransactionStatus(row["status"])
            validate_transition(
                current_status, TransactionStatus.REVERSED, PaymentMode(row["payment_mode"])
            )
            adapter = self.adapters[row["adapter_name"]]
            refund_req = RefundRequest(
                transaction_id=transaction_id,
                trans_ref_id=row["trans_ref_id"],
                fbr_number=row["fbr_number"],
                fund_ref_no=row["fund_ref_no"] or row["trans_ref_id"],
                amount_paid=Decimal(str(row["amount_paid"])),
                reason=reason,
            )

            if isinstance(adapter, GrantLedgerAdapter):
                async with conn.transaction():
                    locked = await conn.fetchrow(
                        "SELECT * FROM transactions WHERE transaction_id = $1 FOR UPDATE", transaction_id
                    )
                    locked_status = TransactionStatus(locked["status"])
                    validate_transition(
                        locked_status, TransactionStatus.REVERSED, PaymentMode(locked["payment_mode"])
                    )
                    refund_res = await adapter.refund_with_conn(conn, refund_req)
                    await conn.execute(
                        "UPDATE transactions SET status = 'REVERSED', remarks = $1, status_updated_by = $2, updated_at = NOW() WHERE transaction_id = $3",
                        f"Refund {refund_res.refund_ref}: {reason}", actor_id, transaction_id,
                    )
                    await self._log_audit(
                        conn, transaction_id, locked["fbr_number"], locked_status,
                        TransactionStatus.REVERSED, "ADMIN", actor_id,
                        {"refund_ref": refund_res.refund_ref, "reason": reason},
                    )
            else:
                refund_res = await adapter.process_refund(refund_req)
                async with conn.transaction():
                    locked = await conn.fetchrow(
                        "SELECT * FROM transactions WHERE transaction_id = $1 FOR UPDATE", transaction_id
                    )
                    locked_status = TransactionStatus(locked["status"])
                    validate_transition(
                        locked_status, TransactionStatus.REVERSED, PaymentMode(locked["payment_mode"])
                    )
                    await conn.execute(
                        "UPDATE transactions SET status = 'REVERSED', remarks = $1, status_updated_by = $2, updated_at = NOW() WHERE transaction_id = $3",
                        f"Refund {refund_res.refund_ref}: {reason}", actor_id, transaction_id,
                    )
                    await self._log_audit(
                        conn, transaction_id, locked["fbr_number"], locked_status,
                        TransactionStatus.REVERSED, "ADMIN", actor_id,
                        {"refund_ref": refund_res.refund_ref, "reason": reason},
                    )
            updated = await conn.fetchrow(
                "SELECT * FROM transactions WHERE transaction_id = $1", transaction_id
            )
            return dict(updated)

    async def _register_and_sync_istem(
        self,
        conn: asyncpg.Connection,
        txn_id: UUID,
        fbr_number: str,
        booking_ref: str,
        trans_ref_id: str,
        amount_paid: Decimal,
        payment_mode: PaymentMode,
        payment_method: OfflinePaymentMethod | None,
        status: TransactionStatus,
        fund_ref_no: str,
        updated_by: str,
    ) -> None:
        save_req = SavePaymentDetailsRequest(
            fbr_number=fbr_number,
            booking_ref=booking_ref,
            trans_ref_id=trans_ref_id,
            amount_payable=amount_paid,
            payment_mode=payment_mode,
            payment_method=payment_method,
        )
        if not self.dry_run:
            await self.istem_client.save_payment_details(save_req)

        await self.sync_transaction_callback(
            conn,
            CallbackSyncRequest(
                transaction_id=txn_id,
                fbr_number=fbr_number,
                booking_ref=booking_ref,
                trans_ref_id=trans_ref_id,
                amount_paid=amount_paid,
                status=status,
                fund_ref_no=fund_ref_no,
                updated_by=updated_by,
                transaction_date=datetime.now(timezone.utc),
            ),
        )

    async def sync_transaction_callback(
        self,
        conn: asyncpg.Connection,
        sync_req: CallbackSyncRequest,
    ) -> bool:
        cb_status = to_istem_callback_status(sync_req.status)
        if not cb_status:
            return False

        now = datetime.now(timezone.utc)
        payload = OutboundCallbackPayload(
            trans_ref_id=sync_req.trans_ref_id,
            stat_pmt=cb_status,
            amount_paid=sync_req.amount_paid,
            booking_ref=sync_req.booking_ref,
            callback_time=now,
            status_updated_by=sync_req.updated_by,
            status_updated_at=now,
            transaction_date=sync_req.transaction_date,
            fund_ref_no=sync_req.fund_ref_no,
            fbr_number=sync_req.fbr_number,
        )
        try:
            if not self.dry_run:
                cb = self.circuits.get_or_create("istem_callback")
                await cb.call(lambda: self.istem_client.send_payment_callback(payload))
            await self.repo.mark_callback_synced(conn, sync_req.transaction_id)
            return True
        except Exception as exc:
            logger.exception("I-STEM callback sync failed for %s: %s", sync_req.trans_ref_id, exc)
            await self.repo.mark_callback_failed(conn, sync_req.transaction_id, str(exc))
            return False

    async def _sync_callback_only(
        self,
        conn: asyncpg.Connection,
        txn_id: UUID,
        fbr_number: str,
        booking_ref: str,
        trans_ref_id: str,
        amount_paid: Decimal,
        status: TransactionStatus,
        fund_ref_no: str,
        updated_by: str,
        txn_date: datetime,
    ) -> None:
        await self.sync_transaction_callback(
            conn,
            CallbackSyncRequest(
                transaction_id=txn_id,
                fbr_number=fbr_number,
                booking_ref=booking_ref,
                trans_ref_id=trans_ref_id,
                amount_paid=amount_paid,
                status=status,
                fund_ref_no=fund_ref_no,
                updated_by=updated_by,
                transaction_date=txn_date,
            ),
        )

    async def _log_audit(
        self,
        conn: asyncpg.Connection,
        txn_id: UUID,
        fbr_number: str,
        prev_status: TransactionStatus | None,
        new_status: TransactionStatus,
        actor_role: str,
        actor_id: str,
        metadata: dict[str, Any],
    ) -> None:
        await self.repo.append_audit_log(
            conn,
            transaction_id=txn_id,
            fbr_number=fbr_number,
            previous_status=prev_status,
            new_status=new_status,
            actor_role=actor_role,
            actor_id=actor_id,
            metadata=metadata,
        )
