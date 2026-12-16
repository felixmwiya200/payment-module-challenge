import json
from typing import Any
import uuid
import httpx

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

_GATEWAY_STATUS_MAP: dict[str, TransactionStatus] = {
    "SUCCESS": TransactionStatus.SUCCESS,
    "CAPTURED": TransactionStatus.SUCCESS,
    "PAID": TransactionStatus.SUCCESS,
    "SETTLED": TransactionStatus.SUCCESS,
    "FAILED": TransactionStatus.FAILED,
    "CANCELLED": TransactionStatus.CANCELLED,
    "PENDING": TransactionStatus.PENDING_GATEWAY,
    "CREATED": TransactionStatus.PENDING_GATEWAY,
}


class OnlineGatewayError(RuntimeError):
    """Raised when an external online payment gateway API returns an HTTP error."""


class OnlineGatewayAdapter(BasePaymentAdapter):
    """Configurable online gateway adapter supporting HTTP APIs and HMAC webhooks."""

    mode = PaymentMode.GATEWAY
    adapter_name = "online_gateway"

    def __init__(
        self,
        config: dict[str, Any],
        webhook_secret: str,
        *,
        api_base_url: str | None = None,
        api_key: str | None = None,
        api_secret: str | None = None,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(config)
        self.webhook_secret = webhook_secret
        self.checkout_base_url = str(
            config.get("checkout_base_url", "https://sandbox-gateway.example.org/checkout")
        )
        raw_api_url = api_base_url if api_base_url is not None else config.get("api_base_url", "")
        self.api_base_url = str(raw_api_url or "").strip().rstrip("/")
        self.api_key = str(api_key if api_key is not None else config.get("api_key", "") or "").strip()
        self.api_secret = str(
            api_secret if api_secret is not None else config.get("api_secret", "") or ""
        ).strip()
        self.timeout_seconds = float(config.get("timeout_seconds", timeout_seconds))
        self._transport = transport

    def _use_http_api(self) -> bool:
        return bool(self.api_base_url)

    def _build_client(self) -> httpx.AsyncClient:
        headers: dict[str, str] = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        auth = httpx.BasicAuth(self.api_key, self.api_secret) if self.api_key and self.api_secret else None
        client_kwargs: dict[str, Any] = {
            "timeout": self.timeout_seconds,
            "headers": headers,
            "auth": auth,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        return httpx.AsyncClient(**client_kwargs)

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        amount_paise = int(request.amount_paid * 100)
        if self._use_http_api():
            async with self._build_client() as client:
                resp = await client.post(
                    f"{self.api_base_url}/orders",
                    json={
                        "trans_ref_id": request.trans_ref_id,
                        "fbr_number": request.fbr_number,
                        "booking_ref": request.booking_ref,
                        "amount_paise": amount_paise,
                        "currency": request.currency,
                        "res_usr_id": request.res_usr_id,
                        "idempotency_key": request.idempotency_key,
                    },
                )
            if resp.status_code >= 400:
                raise OnlineGatewayError(
                    f"Gateway order creation failed ({resp.status_code}): {resp.text}"
                )
            data = resp.json()
            order_id = str(data.get("order_id") or data.get("id") or f"ORD-{uuid.uuid4().hex[:12].upper()}")
            redirect_url = str(
                data.get("redirect_url")
                or f"{self.checkout_base_url}?order_id={order_id}&ref={request.trans_ref_id}"
            )
            sdk_payload = data.get("sdk_payload") or {
                "order_id": order_id,
                "amount_paise": amount_paise,
                "currency": request.currency,
                "trans_ref_id": request.trans_ref_id,
            }
            return PaymentInitiationResponse(
                transaction_id=request.transaction_id,
                trans_ref_id=request.trans_ref_id,
                status=TransactionStatus.PENDING_GATEWAY,
                gateway_order_id=order_id,
                redirect_url=redirect_url,
                sdk_payload=sdk_payload,
                message=str(data.get("message") or "Online gateway order created via HTTP API"),
            )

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
                "amount_paise": amount_paise,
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
        return CallbackVerificationResult(
            is_valid=True,
            event_id=normalized_headers.get("x-event-id", payload.get("event_id", "")),
            trans_ref_id=payload.get("trans_ref_id"),
            gateway_order_id=payload.get("gateway_order_id"),
            fund_ref_no=payload.get("bank_rrn") or payload.get("gateway_txn_id"),
            status=_GATEWAY_STATUS_MAP.get(raw_status, TransactionStatus.FAILED),
            failure_reason=payload.get("failure_reason"),
            raw_payload=payload,
        )

    async def check_status(self, fund_ref_no: str) -> TransactionStatus:
        if not self._use_http_api():
            return TransactionStatus.PENDING_GATEWAY

        async with self._build_client() as client:
            resp = await client.get(f"{self.api_base_url}/orders/{fund_ref_no}")
        if resp.status_code >= 400:
            raise OnlineGatewayError(
                f"Gateway status lookup failed ({resp.status_code}): {resp.text}"
            )
        data = resp.json()
        raw_status = str(data.get("status", "PENDING")).upper()
        return _GATEWAY_STATUS_MAP.get(raw_status, TransactionStatus.PENDING_GATEWAY)

    async def process_refund(self, request: RefundRequest) -> RefundResult:
        if self._use_http_api():
            async with self._build_client() as client:
                resp = await client.post(
                    f"{self.api_base_url}/refunds",
                    json={
                        "transaction_id": str(request.transaction_id),
                        "trans_ref_id": request.trans_ref_id,
                        "fbr_number": request.fbr_number,
                        "fund_ref_no": request.fund_ref_no,
                        "amount_paise": int(request.amount_paid * 100),
                        "reason": request.reason,
                    },
                )
            if resp.status_code >= 400:
                raise OnlineGatewayError(
                    f"Gateway refund failed ({resp.status_code}): {resp.text}"
                )
            data = resp.json()
            refund_ref = str(data.get("refund_ref") or data.get("id") or f"RFD-{uuid.uuid4().hex[:10].upper()}")
            return RefundResult(
                refund_ref=refund_ref,
                status=TransactionStatus.REVERSED,
                message=str(data.get("message") or f"Gateway refund processed for {request.fund_ref_no}"),
            )

        return RefundResult(
            refund_ref=f"RFD-{uuid.uuid4().hex[:10].upper()}",
            status=TransactionStatus.REVERSED,
            message=f"Gateway refund initiated for {request.fund_ref_no}",
        )