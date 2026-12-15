from typing import Any
import uuid

from app.adapters.base import (
    BasePaymentAdapter,
    CallbackVerificationResult,
    PaymentInitiationRequest,
    PaymentInitiationResponse,
    RefundRequest,
    RefundResult,
)
from app.core.state_machine import (
    OfflinePaymentMethod,
    PaymentMode,
    TransactionStatus,
)


class OfflineBankAdapter(BasePaymentAdapter):
    """Handles NEFT_RTGS, DEMAND_DRAFT, PURCHASE_ORDER, and CREDIT_NOTE settlements."""

    mode = PaymentMode.OFFLINE
    adapter_name = "offline_bank"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.allowed_methods = set(
            config.get("allowed_methods", [m.value for m in OfflinePaymentMethod])
        )

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        if not request.payment_method or request.payment_method.value not in self.allowed_methods:
            raise ValueError(f"Unsupported offline payment_method: {request.payment_method}")

        instrument_ref = str(request.metadata.get("fund_ref_no", "")).strip()
        if not instrument_ref:
            raise ValueError("fund_ref_no (UTR / DD / PO / Credit Note reference) is required")

        return PaymentInitiationResponse(
            transaction_id=request.transaction_id,
            trans_ref_id=request.trans_ref_id,
            status=TransactionStatus.PENDING_VERIFICATION,
            fund_ref_no=instrument_ref,
            message=(
                f"Offline {request.payment_method.value} reference {instrument_ref} logged; "
                "queued for Maker-Checker verification"
            ),
        )

    async def verify_callback(
        self, headers: dict[str, str], raw_body: bytes
    ) -> CallbackVerificationResult:
        raise NotImplementedError("OfflineBankAdapter verifies via institutional Checker role")

    async def check_status(self, fund_ref_no: str) -> TransactionStatus:
        return TransactionStatus.PENDING_VERIFICATION

    async def process_refund(self, request: RefundRequest) -> RefundResult:
        return RefundResult(
            refund_ref=f"OFF-REV-{uuid.uuid4().hex[:8].upper()}",
            status=TransactionStatus.REVERSED,
            message=f"Offline reversal recorded for instrument {request.fund_ref_no}",
        )