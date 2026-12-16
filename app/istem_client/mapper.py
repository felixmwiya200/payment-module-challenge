from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from pydantic import BaseModel, Field, field_validator

from app.core.state_machine import (
    IStemCallbackStatus,
    OfflinePaymentMethod,
    PaymentMode,
)

ISTEM_TIMESTAMP_FMT = "%Y-%m-%d %H:%M:%S"


class IStemFBRPayload(BaseModel):
    """Validated Facility Booking Record matching I-STEM Sandbox Schema v1.0."""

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
    rate_per_unit: Decimal
    usage_units: int
    usage_amount: Decimal
    additional_amount: Decimal = Decimal("0.00")
    other_amount: Decimal = Decimal("0.00")
    discount_amount: Decimal = Decimal("0.00")
    base_amount: Decimal
    gst_type: str
    cgst_rate: Decimal = Decimal("0.00")
    cgst_amount: Decimal = Decimal("0.00")
    sgst_rate: Decimal = Decimal("0.00")
    sgst_amount: Decimal = Decimal("0.00")
    igst_rate: Decimal = Decimal("0.00")
    igst_amount: Decimal = Decimal("0.00")
    gst_amount: Decimal
    tds_rate: Decimal = Decimal("0.00")
    tds_amount: Decimal = Decimal("0.00")
    total_payable: Decimal

    @field_validator("fbr_stage")
    @classmethod
    def check_payable_stage(cls, value: str) -> str:
        allowed = {"PENDING", "SLOT_ALLOCATED", "EXECUTED", "REJECTED", "CANCELLED"}
        if value not in allowed:
            raise ValueError(f"Unsupported fbr_stage: {value}")
        return value

    def assert_payable(self) -> None:
        if self.fbr_stage in {"REJECTED", "CANCELLED"}:
            raise ValueError(
                f"FBR {self.fbr_number} is in non-payable stage {self.fbr_stage}"
            )
        expected_total = (self.base_amount + self.gst_amount).quantize(Decimal("0.01"))
        if self.total_payable.quantize(Decimal("0.01")) != expected_total:
            raise ValueError(
                f"FBR {self.fbr_number} total_payable ({self.total_payable}) "
                f"!= base_amount + gst_amount ({expected_total})"
            )


class SavePaymentDetailsRequest(BaseModel):
    fbr_number: str
    booking_ref: str
    trans_ref_id: str
    amount_payable: Decimal
    currency: str = "INR"
    payment_mode: PaymentMode
    payment_method: OfflinePaymentMethod | None = None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "fbr_number": self.fbr_number,
            "booking_ref": self.booking_ref,
            "trans_ref_id": self.trans_ref_id,
            "amount_payable": f"{self.amount_payable:.2f}",
            "currency": self.currency,
            "payment_mode": self.payment_mode.value,
        }
        if self.payment_mode == PaymentMode.OFFLINE and self.payment_method:
            payload["payment_method"] = self.payment_method.value
        return payload


class OutboundCallbackPayload(BaseModel):
    """Exact POST form fields expected by POST /api/payments/callback."""

    trans_ref_id: str
    stat_pmt: IStemCallbackStatus
    amount_paid: Decimal
    currency: str = "INR"
    booking_ref: str
    callback_time: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    status_updated_by: str
    status_updated_at: datetime
    transaction_date: datetime
    fund_ref_no: str
    fbr_number: str
    inv_number: str | None = None
    remarks: str | None = None

    def to_form_fields(self) -> dict[str, str]:
        form: dict[str, str] = {
            "trans_ref_id": self.trans_ref_id,
            "stat_pmt": self.stat_pmt.value,
            "amount_paid": f"{self.amount_paid:.2f}",
            "currency": self.currency,
            "booking_ref": self.booking_ref,
            "callback_time": self.callback_time.strftime(ISTEM_TIMESTAMP_FMT),
            "status_updated_by": self.status_updated_by,
            "status_updated_at": self.status_updated_at.strftime(ISTEM_TIMESTAMP_FMT),
            "transaction_date": self.transaction_date.strftime(ISTEM_TIMESTAMP_FMT),
            "fund_ref_no": self.fund_ref_no,
            "fbr_number": self.fbr_number,
        }
        if self.inv_number:
            form["inv_number"] = self.inv_number
        if self.remarks:
            form["remarks"] = self.remarks
        return form
