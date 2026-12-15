from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Any
from uuid import UUID
from pydantic import BaseModel, Field

from app.core.state_machine import PaymentMode, TransactionStatus


class PaymentInitiationRequest(BaseModel):
    transaction_id: UUID
    fbr_id: str
    amount: Decimal = Field(..., gt=0, decimal_places=2)
    currency: str = "INR"
    researcher_id: str
    idempotency_key: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class PaymentInitiationResponse(BaseModel):
    transaction_id: UUID
    status: TransactionStatus
    gateway_order_id: str | None = None
    external_txn_ref: str | None = None
    redirect_url: str | None = None
    sdk_payload: dict[str, Any] | None = None
    message: str


class CallbackVerificationResult(BaseModel):
    is_valid: bool
    event_id: str
    gateway_order_id: str | None = None
    external_txn_ref: str | None = None
    status: TransactionStatus
    failure_reason: str | None = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class RefundRequest(BaseModel):
    transaction_id: UUID
    fbr_id: str
    external_txn_ref: str
    amount: Decimal = Field(..., gt=0, decimal_places=2)
    reason: str


class RefundResult(BaseModel):
    refund_ref: str
    status: TransactionStatus
    message: str


class BasePaymentAdapter(ABC):
    """Unified interface implemented by Online, Grant Ledger, and Offline adapters."""

    mode: PaymentMode
    adapter_name: str

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    @abstractmethod
    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        """Start payment flow, authorize ledger debit, or queue offline UTR."""

    @abstractmethod
    async def verify_callback(
        self, headers: dict[str, str], raw_body: bytes
    ) -> CallbackVerificationResult:
        """Verify cryptographic signature and normalize inbound gateway webhook."""

    @abstractmethod
    async def check_status(self, external_ref: str) -> TransactionStatus:
        """Query institutional gateway/ledger directly during reconciliation."""

    @abstractmethod
    async def process_refund(self, request: RefundRequest) -> RefundResult:
        """Execute or record a reversal/refund for a settled transaction."""
