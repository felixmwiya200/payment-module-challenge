import json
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
from app.core.state_machine import PaymentMode, TransactionStatus
from app.security.signatures import verify_hmac_sha256


class OnlineGatewayAdapter(BasePaymentAdapter):
    """Configurable online gateway adapter supporting redirect/SDK checkout and HMAC webhooks."""

    mode = PaymentMode.GATEWAY
    adapter_name = "online_gateway"

    def __init__(self, config: dict[str, Any], webhook_secret: str) -> None:
        super().__init__(config)
        self.webhook_secret = webhook_secret
        self.checkout_base_url = str(
            config.get("checkout_base_url", "https://sandbox-gateway.example.org/checkout")
        )

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        order_id = f"ORD-{uuid.uuid4().hex[:12].upper()}"
        redirect_url = f"{self.checkout_base_url}?order_id={order_id}&ref={request.trans_ref_id}"
        return PaymentInitiationResponse(
            transaction_id=request.transaction_id,
            trans_ref_id=request.trans_ref_id,
            status=TransactionStatus.PENDING_GATEWAY,
            gateway_order_id=order_id,
            redirect_url=redirect_url,
            sdk_payload={
                "order_id": order_id,
                "amount_paise": int(request.amount_paid * 100),
                "currency": request.currency,
                "trans_ref_id": request.trans_ref_id,
            },
            message="Online gateway order created; awaiting customer checkout & webhook",
        )

    async def verify_callback(
        self, headers: dict[str, str], raw_body: bytes
    ) -> CallbackVerificationResult:
        normalized_headers = {k.lower(): v for k, v in headers.items()}
        sig = normalized_headers.get("x-signature", "")
        if not verify_hmac_sha256(self.webhook_secret, raw_body, sig):
            return CallbackVerificationResult(
                is_valid=False,
                event_id=normalized_headers.get("x-event-id", "invalid"),
                status=TransactionStatus.FAILED,
                failure_reason="HMAC signature mismatch",
            )

        payload = json.loads(raw_body.decode("utf-8"))
        raw_status = str(payload.get("status", "FAILED")).upper()
        status_map = {
            "SUCCESS": TransactionStatus.SUCCESS,
            "CAPTURED": TransactionStatus.SUCCESS,
            "FAILED": TransactionStatus.FAILED,
            "CANCELLED": TransactionStatus.CANCELLED,
        }
        return CallbackVerificationResult(
            is_valid=True,
            event_id=normalized_headers.get("x-event-id", payload.get("event_id", "")),
            trans_ref_id=payload.get("trans_ref_id"),
            gateway_order_id=payload.get("gateway_order_id"),
            fund_ref_no=payload.get("bank_rrn") or payload.get("gateway_txn_id"),
            status=status_map.get(raw_status, TransactionStatus.FAILED),
            failure_reason=payload.get("failure_reason"),
            raw_payload=payload,
        )

    async def check_status(self, fund_ref_no: str) -> TransactionStatus:
        return TransactionStatus.PENDING_GATEWAY

    async def process_refund(self, request: RefundRequest) -> RefundResult:
        return RefundResult(
            refund_ref=f"RFD-{uuid.uuid4().hex[:10].upper()}",
            status=TransactionStatus.REVERSED,
            message=f"Gateway refund initiated for {request.fund_ref_no}",
        )