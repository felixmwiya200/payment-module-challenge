from datetime import datetime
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