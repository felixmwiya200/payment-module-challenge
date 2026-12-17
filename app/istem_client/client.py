import logging
from typing import Any

import httpx

from app.istem_client.mapper import (
    IStemFBRPayload,
    OutboundCallbackPayload,
    SavePaymentDetailsRequest,
)
from app.security.guards import validate_safe_http_url

logger = logging.getLogger(__name__)


class IStemClientError(RuntimeError):
    """Raised when the I-STEM Sandbox API returns an authentication or HTTP error."""


class IStemSandboxClient:
    """Async client for I-STEM Sandbox API v1.0 using custom `Token` JWT header."""

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        timeout_seconds: float = 15.0,
        fbr_path_template: str = "/api/fbr/{fbr_number}",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = validate_safe_http_url(base_url, field_name="istem_base_url")
        self.username = username
        self.password = password
        self.timeout = timeout_seconds
        self.fbr_path_template = fbr_path_template
        self._transport = transport
        self._jwt_token: str | None = None

    async def authenticate(self, client: httpx.AsyncClient) -> str:
        """Obtain JWT from POST /auth/token."""
        resp = await client.post(
            f"{self.base_url}/auth/token",
            data={"username": self.username, "password": self.password},
        )
        if resp.status_code != 200:
            raise IStemClientError(
                f"I-STEM /auth/token failed ({resp.status_code}): {resp.text}"
            )
        body = resp.json()
        token = body.get("token") or body.get("access_token")
        if not token:
            raise IStemClientError("I-STEM /auth/token response missing token field")
        self._jwt_token = str(token)
        return self._jwt_token

    async def _authorized_request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        form_data: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            if not self._jwt_token:
                await self.authenticate(client)

            headers = {"Token": self._jwt_token or ""}
            resp = await client.request(
                method,
                f"{self.base_url}{path}",
                headers=headers,
                json=json_body,
                data=form_data,
            )

            # Refresh token once if I-STEM returns 401 Invalid or expired token
            if resp.status_code == 401:
                logger.info("Refreshing expired I-STEM JWT token")
                await self.authenticate(client)
                headers = {"Token": self._jwt_token or ""}
                resp = await client.request(
                    method,
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=json_body,
                    data=form_data,
                )

            if resp.status_code >= 400:
                raise IStemClientError(
                    f"I-STEM {method} {path} failed ({resp.status_code}): {resp.text}"
                )
            return resp.json() if resp.content else {"status": "OK"}

    @staticmethod
    def validate_fbr_payload(raw_fbr: dict[str, Any]) -> IStemFBRPayload:
        """Validate a fetched or webhook-delivered FBR JSON payload."""
        fbr = IStemFBRPayload.model_validate(raw_fbr)
        fbr.assert_payable()
        return fbr

    async def fetch_fbr(self, fbr_number: str) -> IStemFBRPayload:
        """Fetch and validate a Facility Booking Record from the I-STEM API."""
        path = self.fbr_path_template.format(fbr_number=fbr_number)
        raw = await self._authorized_request("GET", path)
        payload = raw.get("data", raw) if isinstance(raw, dict) else raw
        return self.validate_fbr_payload(payload)

    async def save_payment_details(
        self, request: SavePaymentDetailsRequest
    ) -> dict[str, Any]:
        """Register payment initiation via POST /api/payments/save-payment-details."""
        return await self._authorized_request(
            "POST",
            "/api/payments/save-payment-details",
            json_body=request.to_payload(),
        )

    async def send_payment_callback(
        self, callback: OutboundCallbackPayload
    ) -> dict[str, Any]:
        """Transmit verified status to POST /api/payments/callback as POST form fields."""
        form_fields = callback.to_form_fields()
        logger.info(
            "Dispatching I-STEM callback fbr=%s trans_ref=%s stat_pmt=%s",
            callback.fbr_number,
            callback.trans_ref_id,
            callback.stat_pmt.value,
        )
        return await self._authorized_request(
            "POST",
            "/api/payments/callback",
            form_data=form_fields,
        )
