from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID
from pydantic import BaseModel, Field

from app.core.state_machine import (
    OfflinePaymentMethod,
    PaymentMode,
    TransactionStatus,
)


class FBRRecordModel(BaseModel):
    fbr_number: str
    request_id: int
    bkg_confirmation_id: int
    cust_inst_id: int
    equip_id: int
    res_usr_id: int
    user_cat: str
    fbr_stage: str
    invoice_info: str = "REGULAR"
    user_gstin: str = ""
    base_amount: Decimal
    gst_type: str
    gst_amount: Decimal
    tds_amount: Decimal = Decimal("0.00")
    total_payable: Decimal


class TransactionModel(BaseModel):
    transaction_id: UUID
    trans_ref_id: str
    fbr_number: str
    booking_ref: str
    idempotency_key: str
    payment_mode: PaymentMode
    payment_method: OfflinePaymentMethod | None = None
    adapter_name: str
    amount_paid: Decimal
    currency: str = "INR"
    status: TransactionStatus
    gateway_order_id: str | None = None
    fund_ref_no: str | None = None
    grant_code: str | None = None
    maker_id: str | None = None
    checker_id: str | None = None
    istem_synced: bool = False

    @classmethod
    def from_record(cls, row: Mapping[str, Any]) -> "TransactionModel":
        data = dict(row)
        if data.get("payment_method") == "":
            data["payment_method"] = None
        return cls.model_validate(data)


class AuditLogModel(BaseModel):
    log_id: UUID
    transaction_id: UUID
    fbr_number: str
    previous_status: TransactionStatus | None = None
    new_status: TransactionStatus
    actor_role: str
    actor_id: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    @classmethod
    def from_record(cls, row: Mapping[str, Any]) -> "AuditLogModel":
        return cls.model_validate(dict(row))


class CallbackSyncRequest(BaseModel):
    """Typed DTO replacing positional argument lists when syncing callbacks to I-STEM."""

    transaction_id: UUID
    fbr_number: str
    booking_ref: str
    trans_ref_id: str
    amount_paid: Decimal
    status: TransactionStatus
    fund_ref_no: str
    updated_by: str
    transaction_date: datetime
    inv_number: str | None = None
    remarks: str | None = None

    @classmethod
    def from_record(
        cls,
        row: Mapping[str, Any],
        *,
        status: TransactionStatus | None = None,
        updated_by: str | None = None,
        transaction_date: datetime | None = None,
        inv_number: str | None = None,
        remarks: str | None = None,
    ) -> "CallbackSyncRequest":
        resolved_status = status or TransactionStatus(row["status"])
        resolved_actor = updated_by or str(row.get("status_updated_by") or "system")
        resolved_date = transaction_date or row.get("transaction_date") or datetime.now(timezone.utc)
        resolved_ref = str(row.get("fund_ref_no") or row["trans_ref_id"])
        return cls(
            transaction_id=row["transaction_id"],
            fbr_number=row["fbr_number"],
            booking_ref=row["booking_ref"],
            trans_ref_id=row["trans_ref_id"],
            amount_paid=Decimal(str(row["amount_paid"])),
            status=resolved_status,
            fund_ref_no=resolved_ref,
            updated_by=resolved_actor,
            transaction_date=resolved_date,
            inv_number=inv_number if inv_number is not None else row.get("inv_number"),
            remarks=remarks if remarks is not None else row.get("remarks"),
        )


class AdapterDiagnostic(BaseModel):
    adapter_name: str
    payment_mode: PaymentMode
    enabled: bool = True


class ReadinessReport(BaseModel):
    status: str
    spec_version: str = "1.0"
    database_connected: bool
    adapters: list[AdapterDiagnostic] = Field(default_factory=list)
