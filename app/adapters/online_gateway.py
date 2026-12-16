import json
from typing import Any
from urllib.parse import quote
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
from app.adapters.gateway_providers import (
    extract_webhook_fields,
    normalize_gateway_status,
    resolve_webhook_scheme,
)
from app.core.state_machine import PaymentMode, TransactionStatus
from app.security.guards import validate_safe_http_url
from app.security.signatures import (
    verify_cashfree_hmac_base64,
    verify_hmac_sha256,
    verify_phonepe_sha256_auth,
)


class OnlineGatewayError(RuntimeError):
    """Raised when an external online payment gateway API returns an HTTP error."""


class OnlineGatewayAdapter(BasePaymentAdapter):
    """Configurable online gateway adapter supporting HTTP APIs and multi-provider webhooks."""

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
        self.provider = str(config.get("provider", "generic"))
        self.webhook_scheme = resolve_webhook_scheme(self.provider, config.get("webhook_scheme"))
        self.upi_vpa = str(config.get("upi_vpa", "istem.sandbox@sbi")).strip()
        self.merchant_name = str(config.get("merchant_name", "I-STEM Facility Booking")).strip()
        self.checkout_base_url = validate_safe_http_url(
            str(config.get("checkout_base_url", "https://sandbox-gateway.example.org/checkout")),
            field_name="checkout_base_url",
        )
        raw_api_url = api_base_url if api_base_url is not None else config.get("api_base_url", "")
        cleaned_api_url = str(raw_api_url or "").strip()
        self.api_base_url = (
            validate_safe_http_url(cleaned_api_url, field_name="gateway_api_base_url")
            if cleaned_api_url
            else ""
        )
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

    def _build_upi_intent(self, request: PaymentInitiationRequest) -> str:
        return (
            f"upi://pay?pa={quote(self.upi_vpa, safe='@')}"
            f"&pn={quote(self.merchant_name)}"
            f"&tr={quote(request.trans_ref_id)}"
            f"&tn={quote(f'FBR {request.fbr_number}')}"
            f"&am={request.amount_paid:.2f}"
            f"&cu={quote(request.currency)}"
        )

    async def initiate_payment(
        self, request: PaymentInitiationRequest
    ) -> PaymentInitiationResponse:
        amount_paise = int(request.amount_paid * 100)
        upi_intent = self._build_upi_intent(request)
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
                "upi_intent": upi_intent,
                "upi_vpa": self.upi_vpa,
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
                "upi_intent": upi_intent,
                "upi_vpa": self.upi_vpa,
            },
            message="Online gateway order created; awaiting customer checkout & webhook",
        )

    def _verify_webhook_signature(
        self, normalized_headers: dict[str, str], raw_body: bytes
    ) -> bool:
        if self.webhook_scheme == "razorpay_hmac_hex":
            sig = normalized_headers.get("x-razorpay-signature") or normalized_headers.get(
                "x-signature", ""
            )
            return verify_hmac_sha256(self.webhook_secret, raw_body, sig)
        if self.webhook_scheme == "cashfree_ts_b64":
            ts = normalized_headers.get("x-webhook-timestamp") or normalized_headers.get(
                "x-timestamp", ""
            )
            sig = normalized_headers.get("x-webhook-signature") or normalized_headers.get(
                "x-signature", ""
            )
            return verify_cashfree_hmac_base64(self.webhook_secret, ts, raw_body, sig)
        if self.webhook_scheme == "phonepe_sha256_auth":
            auth_header = normalized_headers.get("authorization", "")
            secret_pass = self.api_secret or self.webhook_secret
            return verify_phonepe_sha256_auth(self.api_key, secret_pass, auth_header)

        sig = normalized_headers.get("x-signature", "")
        return verify_hmac_sha256(self.webhook_secret, raw_body, sig)

    async def verify_callback(
        self, headers: dict[str, str], raw_body: bytes
    ) -> CallbackVerificationResult:
        normalized_headers = {k.lower(): v for k, v in headers.items()}
        if not self._verify_webhook_signature(normalized_headers, raw_body):
            return CallbackVerificationResult(
                is_valid=False,
                event_id=normalized_headers.get("x-event-id", "invalid"),
                status=TransactionStatus.FAILED,
                failure_reason="Webhook signature verification failed",
            )

        payload = json.loads(raw_body.decode("utf-8"))
        fields = extract_webhook_fields(self.provider, normalized_headers, payload)
        status = (
            TransactionStatus.FAILED
            if fields["raw_status"] is None and fields["event_name"] is None
            else normalize_gateway_status(
                self.provider, fields["raw_status"], event_name=fields["event_name"]
            )
        )
        return CallbackVerificationResult(
            is_valid=True,
            event_id=fields["event_id"] or "",
            trans_ref_id=fields["trans_ref_id"],
            gateway_order_id=fields["gateway_order_id"],
            fund_ref_no=fields["fund_ref_no"],
            status=status,
            failure_reason=fields["failure_reason"],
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
        raw_status = data.get("status") or data.get("state") or "PENDING"
        return normalize_gateway_status(self.provider, str(raw_status))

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