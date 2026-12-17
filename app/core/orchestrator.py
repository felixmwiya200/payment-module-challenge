import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import asyncpg

from app.adapters.base import (
    BasePaymentAdapter,
    PaymentInitiationRequest,
    RefundRequest,
)
from app.adapters.grant_ledger import GrantLedgerAdapter
from app.adapters.registry import AdapterRegistry
from app.core.models import CallbackSyncRequest
from app.core.resilience import CircuitBreakerRegistry
from app.core.state_machine import (
    OfflinePaymentMethod,
    PaymentMode,
    TransactionStatus,
    to_istem_callback_status,
    validate_transition,
)
from app.db.ledger import FinancialLedgerService
from app.db.outbox import TransactionalOutboxService
from app.db.repository import TransactionRepository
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
        ledger: FinancialLedgerService | None = None,
        outbox: TransactionalOutboxService | None = None,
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
        self.ledger = ledger or FinancialLedgerService()
        self.outbox = outbox or TransactionalOutboxService()
        self.repo = repository or TransactionRepository()

        self.circuits = CircuitBreakerRegistry()
    async def ingest_fbr(self, raw_fbr: dict[str, Any]) -> IStemFBRPayload:
        fbr = self.istem_client.validate_fbr_payload(raw_fbr)
        async with self.db_pool.acquire() as conn:
            await self.repo.upsert_fbr(conn, fbr, raw_fbr)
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
            existing = await self.repo.get_transaction_by_idempotency_key(conn, idempotency_key)
            if existing:
                expected_adapter = (
                    "zero_payment" if payment_mode == PaymentMode.ZERO_PAYMENT else adapter_name
                )
                expected_method = (
                    None
                    if payment_mode == PaymentMode.ZERO_PAYMENT
                    else (
                        OfflinePaymentMethod.CREDIT_NOTE.value
                        if adapter_name == "grant_ledger" and payment_method is None
                        else (payment_method.value if payment_method else None)
                    )
                )
                if (
                    existing["fbr_number"] != fbr_number
                    or existing["payment_mode"] != payment_mode.value
                    or existing["adapter_name"] != expected_adapter
                    or existing.get("payment_method") != expected_method
                ):
                    raise ValueError(
                        f"Idempotency key '{idempotency_key}' already used with different payment parameters"
                    )
                return existing

            fbr = await self.repo.get_fbr_row(conn, fbr_number)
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
                zero_sync_req = CallbackSyncRequest(
                    transaction_id=txn_id,
                    fbr_number=fbr_number,
                    booking_ref=booking_ref,
                    trans_ref_id=trans_ref_id,
                    amount_paid=Decimal("0.00"),
                    status=TransactionStatus.SUCCESS,
                    fund_ref_no=fund_ref,
                    updated_by=actor_id,
                    transaction_date=datetime.now(UTC),
                )
                async with conn.transaction():
                    await self.repo.create_zero_payment_transaction(
                        conn,
                        txn_id=txn_id,
                        trans_ref_id=trans_ref_id,
                        fbr_number=fbr_number,
                        booking_ref=booking_ref,
                        idempotency_key=idempotency_key,
                        fund_ref_no=fund_ref,
                        actor_id=actor_id,
                    )
                    await self._log_audit(
                        conn, txn_id, fbr_number, TransactionStatus.INITIATED,
                        TransactionStatus.SUCCESS, "SYSTEM", actor_id, {"mode": "ZERO_PAYMENT"},
                    )
                    outbox_id = await self._enqueue_outbox_safely(conn, sync_req=zero_sync_req)
                await self._register_and_sync_istem(
                    conn, txn_id, fbr_number, booking_ref, trans_ref_id,
                    Decimal("0.00"), PaymentMode.ZERO_PAYMENT, None,
                    TransactionStatus.SUCCESS, fund_ref, actor_id,
                    outbox_id=outbox_id,
                )
                row = await self.repo.get_transaction(conn, txn_id)
                assert row is not None
                return row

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

            outbox_id: UUID | None = None
            if isinstance(adapter, GrantLedgerAdapter):
                async with conn.transaction():
                    await self.repo.create_initiated_transaction(
                        conn,
                        txn_id=txn_id,
                        trans_ref_id=trans_ref_id,
                        fbr_number=fbr_number,
                        booking_ref=booking_ref,
                        idempotency_key=idempotency_key,
                        payment_mode=payment_mode,
                        payment_method=effective_method,
                        adapter_name=adapter_name,
                        amount_paid=amount_paid,
                        grant_code=meta.get("grant_code"),
                        maker_id=actor_id if payment_mode == PaymentMode.OFFLINE else None,
                        actor_id=actor_id,
                    )
                    adapter_res = await adapter.debit_grant(conn, init_req)
                    validate_transition(TransactionStatus.INITIATED, adapter_res.status, payment_mode)
                    await self.repo.update_initiated_outcome(
                        conn,
                        transaction_id=txn_id,
                        status=adapter_res.status,
                        gateway_order_id=adapter_res.gateway_order_id,
                        fund_ref_no=adapter_res.fund_ref_no,
                        failure_reason=adapter_res.message if adapter_res.status == TransactionStatus.FAILED else None,
                    )
                    await self._log_audit(
                        conn, txn_id, fbr_number, TransactionStatus.INITIATED,
                        adapter_res.status, "RESEARCHER", actor_id, {"message": adapter_res.message},
                    )
                    init_txn_row = {
                        "transaction_id": txn_id,
                        "fbr_number": fbr_number,
                        "adapter_name": adapter_name,
                        "payment_mode": payment_mode.value,
                        "amount_paid": amount_paid,
                    }
                    await self._record_ledger_safely(
                        conn, txn_row=init_txn_row, new_status=adapter_res.status, fbr_row=fbr
                    )
                    outbox_id = await self._enqueue_outbox_safely(
                        conn,
                        sync_req=CallbackSyncRequest(
                            transaction_id=txn_id,
                            fbr_number=fbr_number,
                            booking_ref=booking_ref,
                            trans_ref_id=trans_ref_id,
                            amount_paid=amount_paid,
                            status=adapter_res.status,
                            fund_ref_no=adapter_res.fund_ref_no or trans_ref_id,
                            updated_by=actor_id,
                            transaction_date=datetime.now(UTC),
                        ),
                    )
            else:
                await self.repo.create_initiated_transaction(
                    conn,
                    txn_id=txn_id,
                    trans_ref_id=trans_ref_id,
                    fbr_number=fbr_number,
                    booking_ref=booking_ref,
                    idempotency_key=idempotency_key,
                    payment_mode=payment_mode,
                    payment_method=effective_method,
                    adapter_name=adapter_name,
                    amount_paid=amount_paid,
                    grant_code=meta.get("grant_code"),
                    maker_id=actor_id if payment_mode == PaymentMode.OFFLINE else None,
                    actor_id=actor_id,
                )

        if not isinstance(adapter, GrantLedgerAdapter):
            breaker = self.circuits.get_or_create(f"adapter:{adapter_name}")
            adapter_res = await breaker.call(lambda: adapter.initiate_payment(init_req))
            validate_transition(TransactionStatus.INITIATED, adapter_res.status, payment_mode)

        async with self.db_pool.acquire() as conn:
            if not isinstance(adapter, GrantLedgerAdapter):
                async with conn.transaction():
                    await self.repo.update_initiated_outcome(
                        conn,
                        transaction_id=txn_id,
                        status=adapter_res.status,
                        gateway_order_id=adapter_res.gateway_order_id,
                        fund_ref_no=adapter_res.fund_ref_no,
                        failure_reason=adapter_res.message if adapter_res.status == TransactionStatus.FAILED else None,
                    )
                    await self._log_audit(
                        conn, txn_id, fbr_number, TransactionStatus.INITIATED,
                        adapter_res.status, "RESEARCHER", actor_id, {"message": adapter_res.message},
                    )
                    init_txn_row = {
                        "transaction_id": txn_id,
                        "fbr_number": fbr_number,
                        "adapter_name": adapter_name,
                        "payment_mode": payment_mode.value,
                        "amount_paid": amount_paid,
                    }
                    await self._record_ledger_safely(
                        conn, txn_row=init_txn_row, new_status=adapter_res.status, fbr_row=fbr
                    )
                    outbox_id = await self._enqueue_outbox_safely(
                        conn,
                        sync_req=CallbackSyncRequest(
                            transaction_id=txn_id,
                            fbr_number=fbr_number,
                            booking_ref=booking_ref,
                            trans_ref_id=trans_ref_id,
                            amount_paid=amount_paid,
                            status=adapter_res.status,
                            fund_ref_no=adapter_res.fund_ref_no or trans_ref_id,
                            updated_by=actor_id,
                            transaction_date=datetime.now(UTC),
                        ),
                    )
            await self._register_and_sync_istem(
                conn, txn_id, fbr_number, booking_ref, trans_ref_id,
                amount_paid, payment_mode, effective_method,
                adapter_res.status, adapter_res.fund_ref_no or trans_ref_id, actor_id,
                outbox_id=outbox_id,
            )
            row = await self.repo.get_transaction(conn, txn_id)
            assert row is not None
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
            row = await self.repo.get_transaction_for_webhook(
                conn, trans_ref_id=cb.trans_ref_id, gateway_order_id=cb.gateway_order_id
            )
            if not row:
                raise ValueError("Matching transaction not found for webhook")

            current_status = TransactionStatus(row["status"])
            if current_status in {TransactionStatus.SUCCESS, TransactionStatus.FAILED, TransactionStatus.CANCELLED}:
                return row

            validate_transition(current_status, cb.status, PaymentMode(row["payment_mode"]))
            fund_ref = cb.fund_ref_no or row["fund_ref_no"] or row["trans_ref_id"]
            updated_row = {**row, "fund_ref_no": fund_ref}
            sync_req = CallbackSyncRequest.from_record(
                updated_row,
                status=cb.status,
                updated_by="gateway_webhook",
            )

            async with conn.transaction():
                await self.repo.update_webhook_outcome(
                    conn,
                    transaction_id=row["transaction_id"],
                    status=cb.status,
                    fund_ref_no=fund_ref,
                    failure_reason=cb.failure_reason,
                )
                await self._log_audit(
                    conn, row["transaction_id"], row["fbr_number"], current_status,
                    cb.status, "WEBHOOK", adapter_name, cb.raw_payload,
                )
                await self._record_ledger_safely(
                    conn, txn_row=updated_row, new_status=cb.status
                )
                outbox_id = await self._enqueue_outbox_safely(conn, sync_req=sync_req)

            await self.sync_transaction_callback(
                conn,
                sync_req,
                outbox_id=outbox_id,
            )
            updated = await self.repo.get_transaction(conn, row["transaction_id"])
            assert updated is not None
            return updated

    async def verify_offline_transaction(
        self, *, transaction_id: UUID, checker_id: str, approved: bool, remarks: str | None = None
    ) -> dict[str, Any]:
        target_status = TransactionStatus.SUCCESS if approved else TransactionStatus.FAILED
        async with self.db_pool.acquire() as conn:
            async with conn.transaction():
                row = await self.repo.get_transaction(conn, transaction_id, for_update=True)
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
                        await self.repo.credit_grant_balance_fallback(
                            conn, grant_code=row["grant_code"], amount=amount_paid
                        )
                    grant_refunded = True

                await self.repo.update_checker_verification(
                    conn,
                    transaction_id=transaction_id,
                    target_status=target_status,
                    checker_id=checker_id,
                    remarks=remarks,
                )
                audit_meta: dict[str, Any] = {"approved": approved, "remarks": remarks}
                if grant_refunded:
                    audit_meta["grant_refunded"] = True
                    audit_meta["grant_code"] = row["grant_code"]
                await self._log_audit(
                    conn, transaction_id, row["fbr_number"], current_status,
                    target_status, "CHECKER", checker_id, audit_meta,
                )
                updated_row = {**row, "fund_ref_no": fund_ref}
                sync_req = CallbackSyncRequest.from_record(
                    updated_row,
                    status=target_status,
                    updated_by=checker_id,
                    remarks=remarks if remarks is not None else row.get("remarks"),
                )
                await self._record_ledger_safely(
                    conn, txn_row=updated_row, new_status=target_status
                )
                outbox_id = await self._enqueue_outbox_safely(conn, sync_req=sync_req)

            await self.sync_transaction_callback(
                conn,
                sync_req,
                outbox_id=outbox_id,
            )
            updated = await self.repo.get_transaction(conn, transaction_id)
            assert updated is not None
            return updated

    async def refund_transaction(
        self, *, transaction_id: UUID, actor_id: str, reason: str
    ) -> dict[str, Any]:
        async with self.db_pool.acquire() as conn:
            row = await self.repo.get_transaction(conn, transaction_id)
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
                    locked = await self.repo.get_transaction(conn, transaction_id, for_update=True)
                    assert locked is not None
                    locked_status = TransactionStatus(locked["status"])
                    validate_transition(
                        locked_status, TransactionStatus.REVERSED, PaymentMode(locked["payment_mode"])
                    )
                    refund_res = await adapter.refund_with_conn(conn, refund_req)
                    await self.repo.mark_transaction_reversed(
                        conn,
                        transaction_id=transaction_id,
                        remarks=f"Refund {refund_res.refund_ref}: {reason}",
                        actor_id=actor_id,
                    )
                    await self._log_audit(
                        conn, transaction_id, locked["fbr_number"], locked_status,
                        TransactionStatus.REVERSED, "ADMIN", actor_id,
                        {"refund_ref": refund_res.refund_ref, "reason": reason},
                    )
                    await self._record_ledger_safely(
                        conn, txn_row=locked, new_status=TransactionStatus.REVERSED
                    )
            else:
                refund_res = await adapter.process_refund(refund_req)
                async with conn.transaction():
                    locked = await self.repo.get_transaction(conn, transaction_id, for_update=True)
                    assert locked is not None
                    locked_status = TransactionStatus(locked["status"])
                    validate_transition(
                        locked_status, TransactionStatus.REVERSED, PaymentMode(locked["payment_mode"])
                    )
                    await self.repo.mark_transaction_reversed(
                        conn,
                        transaction_id=transaction_id,
                        remarks=f"Refund {refund_res.refund_ref}: {reason}",
                        actor_id=actor_id,
                    )
                    await self._log_audit(
                        conn, transaction_id, locked["fbr_number"], locked_status,
                        TransactionStatus.REVERSED, "ADMIN", actor_id,
                        {"refund_ref": refund_res.refund_ref, "reason": reason},
                    )
                    await self._record_ledger_safely(
                        conn, txn_row=locked, new_status=TransactionStatus.REVERSED
                    )
            updated = await self.repo.get_transaction(conn, transaction_id)
            assert updated is not None
            return updated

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
        outbox_id: UUID | None = None,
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
            try:
                breaker = self.circuits.get_or_create("istem_save_payment")
                await breaker.call(lambda: self.istem_client.save_payment_details(save_req))
            except Exception as exc:
                logger.exception("I-STEM save_payment_details failed for %s", trans_ref_id)
                await self.repo.mark_callback_failed(conn, txn_id, f"save-payment-details: {exc}")
                await self._record_outbox_failure_safely(
                    conn,
                    transaction_id=txn_id,
                    outbox_id=outbox_id,
                    attempt_count=0,
                    max_attempts=8,
                    error=f"save-payment-details: {exc}",
                )
                return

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
                transaction_date=datetime.now(UTC),
            ),
            outbox_id=outbox_id,
        )

    async def sync_transaction_callback(
        self,
        conn: asyncpg.Connection,
        sync_req: CallbackSyncRequest,
        *,
        outbox_id: UUID | None = None,
        attempt_count: int = 0,
        max_attempts: int = 8,
    ) -> bool:
        cb_status = to_istem_callback_status(sync_req.status)
        if not cb_status:
            return False

        now = datetime.now(UTC)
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
            inv_number=sync_req.inv_number,
            remarks=sync_req.remarks,
        )
        try:
            if not self.dry_run:
                cb = self.circuits.get_or_create("istem_callback")
                await cb.call(lambda: self.istem_client.send_payment_callback(payload))
            await self.repo.mark_callback_synced(conn, sync_req.transaction_id)
            await self._mark_outbox_delivered_safely(
                conn, transaction_id=sync_req.transaction_id, outbox_id=outbox_id
            )
            return True
        except Exception as exc:
            logger.exception("I-STEM callback sync failed for %s", sync_req.trans_ref_id)
            await self.repo.mark_callback_failed(conn, sync_req.transaction_id, str(exc))
            await self._record_outbox_failure_safely(
                conn,
                transaction_id=sync_req.transaction_id,
                outbox_id=outbox_id,
                attempt_count=attempt_count,
                max_attempts=max_attempts,
                error=str(exc),
            )
            return False

    async def _record_ledger_safely(
        self,
        conn: asyncpg.Connection,
        *,
        txn_row: dict[str, Any],
        new_status: TransactionStatus,
        fbr_row: dict[str, Any] | None = None,
    ) -> None:
        if new_status not in {TransactionStatus.SUCCESS, TransactionStatus.REVERSED}:
            return
        if Decimal(str(txn_row.get("amount_paid") or "0.00")) <= Decimal("0.00"):
            return
        try:
            resolved_fbr = fbr_row
            if resolved_fbr is None and txn_row.get("fbr_number"):
                resolved_fbr = await self.repo.get_fbr_row(conn, str(txn_row["fbr_number"]))
            await self.ledger.record_status_entry(
                conn,
                txn_row=txn_row,
                new_status=new_status,
                fbr_row=resolved_fbr,
            )
        except NotImplementedError:
            logger.debug("Ledger storage not implemented in stub connection; skipping journal posting.")

    async def _enqueue_outbox_safely(
        self,
        conn: asyncpg.Connection,
        *,
        sync_req: CallbackSyncRequest,
    ) -> UUID | None:
        cb_status = to_istem_callback_status(sync_req.status)
        if not cb_status:
            return None
        payload = {
            "transaction_id": str(sync_req.transaction_id),
            "fbr_number": sync_req.fbr_number,
            "booking_ref": sync_req.booking_ref,
            "trans_ref_id": sync_req.trans_ref_id,
            "amount_paid": f"{sync_req.amount_paid:.2f}",
            "status": sync_req.status.value,
            "stat_pmt": cb_status,
            "fund_ref_no": sync_req.fund_ref_no,
            "updated_by": sync_req.updated_by,
            "transaction_date": sync_req.transaction_date.isoformat(),
            "inv_number": sync_req.inv_number,
            "remarks": sync_req.remarks,
        }
        try:
            record = await self.outbox.enqueue(
                conn,
                transaction_id=sync_req.transaction_id,
                fbr_number=sync_req.fbr_number,
                payload=payload,
                event_type="ISTEM_PAYMENT_CALLBACK",
            )
            return record.outbox_id
        except NotImplementedError:
            logger.debug("Outbox storage not implemented in stub connection; skipping outbox enqueue.")
            return None

    async def _mark_outbox_delivered_safely(
        self,
        conn: asyncpg.Connection,
        *,
        transaction_id: UUID,
        outbox_id: UUID | None,
    ) -> None:
        try:
            if outbox_id is not None:
                await self.outbox.mark_delivered(conn, outbox_id)
            else:
                await self.repo.mark_outbox_pending_delivered(conn, transaction_id)
        except NotImplementedError:
            logger.debug("Outbox delivery update skipped on stub connection.")

    async def _record_outbox_failure_safely(
        self,
        conn: asyncpg.Connection,
        *,
        transaction_id: UUID,
        outbox_id: UUID | None,
        attempt_count: int,
        max_attempts: int,
        error: str,
    ) -> None:
        try:
            target_id = outbox_id
            effective_attempt = attempt_count
            effective_max = max_attempts
            if target_id is None:
                pending_row = await self.repo.get_pending_outbox_for_transaction(conn, transaction_id)
                if not pending_row:
                    return
                target_id = UUID(str(pending_row["outbox_id"]))
                effective_attempt = int(pending_row["attempt_count"])
                effective_max = int(pending_row["max_attempts"])
            await self.outbox.record_attempt_failure(
                conn,
                target_id,
                attempt_count=effective_attempt,
                max_attempts=effective_max,
                error=error,
            )
        except NotImplementedError:
            logger.debug("Outbox failure recording skipped on stub connection.")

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
