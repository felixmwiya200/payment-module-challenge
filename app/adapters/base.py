from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Any
from uuid import UUID
from pydantic import BaseModel, Field

from app.core.state_machine import (
    OfflinePaymentMethod,
    PaymentMode,
    TransactionStatus,
)


class PaymentInitiationRequest(BaseModel):
    transaction_id: UUID
    trans_ref_id: str
    fbr_number: str
    booking_ref: str
    amount_paid: Decimal = Field(..., ge=0, decimal_places=2)
    currency: str = "INR"
    res_usr_id: int
    idempotency_key: str
    payment_mode: PaymentMode
    payment_method: OfflinePaymentMethod | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class PaymentInitiationResponse(BaseModel):
    transaction_id: UUID
    trans_ref_id: str
    status: TransactionStatus
    gateway_order_id: str | None = None
    fund_ref_no: str | None = None
    redirect_url: str | None = None
    sdk_payload: dict[str, Any] | None = None
    message: str


class CallbackVerificationResult(BaseModel):
    is_valid: bool
    event_id: str
    trans_ref_id: str | None = None
    gateway_order_id: str | None = None
    fund_ref_no: str | None = None
    status: TransactionStatus
    failure_reason: str | None = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class RefundRequest(BaseModel):
    transaction_id: UUID
    trans_ref_id: str
    fbr_number: str
    fund_ref_no: str
    amount_paid: Decimal = Field(..., gt=0, decimal_places=2)
    reason: str


class RefundResult(BaseModel):
    refund_ref: str
    status: TransactionStatus
    message: str


class BasePaymentAdapter(ABC):
    """Unified interface implemented by Gateway, Offline, and Grant Ledger adapters."""

    mode: PaymentMode
    adapter_name: str

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    @abstractmethod
    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        """Initiate payment, queue offline instrument, or debit institutional grant."""

    @abstractmethod
    async def verify_callback(
        self, headers: dict[str, str], raw_body: bytes
    ) -> CallbackVerificationResult:
        """Verify cryptographic signature and normalize inbound gateway webhook."""

    @abstractmethod
    async def check_status(self, fund_ref_no: str) -> TransactionStatus:
        """Query institutional gateway or ledger directly during reconciliation."""

    @abstractmethod
    async def process_refund(self, request: RefundRequest) -> RefundResult:
        """Execute or record a reversal/refund for a settled transaction."""
