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
                await self._register_and_sync_istem(
                    conn, txn_id, fbr_number, booking_ref, trans_ref_id,
                    Decimal("0.00"), PaymentMode.ZERO_PAYMENT, None,
                    TransactionStatus.SUCCESS, fund_ref, actor_id,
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
            await self._register_and_sync_istem(
                conn, txn_id, fbr_number, booking_ref, trans_ref_id,
                amount_paid, payment_mode, effective_method,
                adapter_res.status, adapter_res.fund_ref_no or trans_ref_id, actor_id,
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
            await self.sync_transaction_callback(
                conn,
                CallbackSyncRequest.from_record(
                    {**row, "fund_ref_no": fund_ref},
                    status=cb.status,
                    updated_by="gateway_webhook",
                ),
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

            await self.sync_transaction_callback(
                conn,
                CallbackSyncRequest.from_record(
                    {**row, "fund_ref_no": fund_ref},
                    status=target_status,
                    updated_by=checker_id,
                    remarks=remarks if remarks is not None else row.get("remarks"),
                ),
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
                logger.exception("I-STEM save_payment_details failed for %s: %s", trans_ref_id, exc)
                await self.repo.mark_callback_failed(conn, txn_id, f"save-payment-details: {exc}")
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
            inv_number=sync_req.inv_number,
            remarks=sync_req.remarks,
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
