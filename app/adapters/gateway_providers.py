from typing import Any

from app.core.state_machine import TransactionStatus

_GENERIC_STATUS_MAP: dict[str, TransactionStatus] = {
    "SUCCESS": TransactionStatus.SUCCESS,
    "CAPTURED": TransactionStatus.SUCCESS,
    "PAID": TransactionStatus.SUCCESS,
    "SETTLED": TransactionStatus.SUCCESS,
    "COMPLETED": TransactionStatus.SUCCESS,
    "FAILED": TransactionStatus.FAILED,
    "CANCELLED": TransactionStatus.CANCELLED,
    "PENDING": TransactionStatus.PENDING_GATEWAY,
    "CREATED": TransactionStatus.PENDING_GATEWAY,
    "AUTHORIZED": TransactionStatus.PENDING_GATEWAY,
}

_PROVIDER_STATUS_MAPS: dict[str, dict[str, TransactionStatus]] = {
    "razorpay": {
        "PAYMENT.CAPTURED": TransactionStatus.SUCCESS,
        "ORDER.PAID": TransactionStatus.SUCCESS,
        "CAPTURED": TransactionStatus.SUCCESS,
        "PAID": TransactionStatus.SUCCESS,
        "PAYMENT.AUTHORIZED": TransactionStatus.PENDING_GATEWAY,
        "AUTHORIZED": TransactionStatus.PENDING_GATEWAY,
        "CREATED": TransactionStatus.PENDING_GATEWAY,
        "ATTEMPTED": TransactionStatus.PENDING_GATEWAY,
        "PAYMENT.FAILED": TransactionStatus.FAILED,
        "FAILED": TransactionStatus.FAILED,
    },
    "phonepe": {
        "COMPLETED": TransactionStatus.SUCCESS,
        "CHECKOUT.ORDER.COMPLETED": TransactionStatus.SUCCESS,
        "FAILED": TransactionStatus.FAILED,
        "CHECKOUT.ORDER.FAILED": TransactionStatus.FAILED,
        "PENDING": TransactionStatus.PENDING_GATEWAY,
    },
    "cashfree": {
        "PAID": TransactionStatus.SUCCESS,
        "SUCCESS": TransactionStatus.SUCCESS,
        "PAYMENT_SUCCESS_WEBHOOK": TransactionStatus.SUCCESS,
        "FAILED": TransactionStatus.FAILED,
        "PAYMENT_FAILED_WEBHOOK": TransactionStatus.FAILED,
        "USER_DROPPED": TransactionStatus.CANCELLED,
        "CANCELLED": TransactionStatus.CANCELLED,
        "ACTIVE": TransactionStatus.PENDING_GATEWAY,
        "PENDING": TransactionStatus.PENDING_GATEWAY,
    },
    "payu": {
        "SUCCESS": TransactionStatus.SUCCESS,
        "FAILURE": TransactionStatus.FAILED,
        "FAILED": TransactionStatus.FAILED,
        "PENDING": TransactionStatus.PENDING_GATEWAY,
        "NOT FOUND": TransactionStatus.PENDING_GATEWAY,
    },
    "paytm": {
        "TXN_SUCCESS": TransactionStatus.SUCCESS,
        "TXN_FAILURE": TransactionStatus.FAILED,
        "PENDING": TransactionStatus.PENDING_GATEWAY,
    },
    "billdesk": {
        "0300": TransactionStatus.SUCCESS,
        "0399": TransactionStatus.FAILED,
    },
    "ccavenue": {
        "SUCCESSFUL": TransactionStatus.SUCCESS,
        "SHIPPED": TransactionStatus.SUCCESS,
        "SUCCESS": TransactionStatus.SUCCESS,
        "UNSUCCESSFUL": TransactionStatus.FAILED,
        "ABORTED": TransactionStatus.CANCELLED,
        "FAILURE": TransactionStatus.FAILED,
        "INVALID": TransactionStatus.FAILED,
        "CANCELLED": TransactionStatus.CANCELLED,
        "INITIATED": TransactionStatus.PENDING_GATEWAY,
    },
}


def normalize_gateway_status(
    provider: str, raw_status: str | None, *, event_name: str | None = None
) -> TransactionStatus:
    """Map provider-specific status codes and webhook event names to TransactionStatus."""
    norm_provider = provider.strip().lower()
    provider_map = _PROVIDER_STATUS_MAPS.get(norm_provider, {})

    if event_name:
        key = event_name.strip().upper()
        if key in provider_map:
            return provider_map[key]

    if raw_status:
        key = raw_status.strip().upper()
        if key in provider_map:
            return provider_map[key]
        if key in _GENERIC_STATUS_MAP:
            return _GENERIC_STATUS_MAP[key]

    return TransactionStatus.PENDING_GATEWAY


def resolve_webhook_scheme(provider: str, explicit_scheme: str | None = None) -> str:
    """Return signature verification scheme for the configured gateway provider."""
    if explicit_scheme:
        return explicit_scheme.strip().lower()
    norm_provider = provider.strip().lower()
    if norm_provider == "razorpay":
        return "razorpay_hmac_hex"
    if norm_provider == "cashfree":
        return "cashfree_ts_b64"
    if norm_provider == "phonepe":
        return "phonepe_sha256_auth"
    return "generic_hmac_hex"


def extract_webhook_fields(
    provider: str, headers: dict[str, str], payload: dict[str, Any]
) -> dict[str, str | None]:
    """Normalize event_id, order_id, fund_ref_no, status, and failure_reason across providers."""
    norm_provider = provider.strip().lower()
    if norm_provider == "razorpay":
        entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
        return {
            "event_id": headers.get("x-razorpay-event-id") or headers.get("x-event-id") or payload.get("event_id"),
            "event_name": payload.get("event"),
            "trans_ref_id": entity.get("notes", {}).get("trans_ref_id") or payload.get("trans_ref_id"),
            "gateway_order_id": entity.get("order_id") or payload.get("gateway_order_id"),
            "fund_ref_no": entity.get("id") or entity.get("acquirer_data", {}).get("rrn"),
            "raw_status": entity.get("status") or payload.get("status"),
            "failure_reason": entity.get("error_description") or payload.get("failure_reason"),
        }

    if norm_provider == "cashfree":
        data = payload.get("data", {})
        order = data.get("order", {})
        payment = data.get("payment", {})
        return {
            "event_id": headers.get("x-event-id") or headers.get("x-idempotency-key") or payload.get("event_id"),
            "event_name": payload.get("type"),
            "trans_ref_id": payload.get("trans_ref_id"),
            "gateway_order_id": order.get("order_id") or payload.get("gateway_order_id"),
            "fund_ref_no": str(payment.get("cf_payment_id")) if payment.get("cf_payment_id") else payment.get("bank_reference"),
            "raw_status": payment.get("payment_status") or payload.get("status"),
            "failure_reason": payment.get("payment_message") or payload.get("failure_reason"),
        }

    if norm_provider == "phonepe":
        inner = payload.get("payload", {})
        return {
            "event_id": headers.get("x-event-id") or payload.get("event_id"),
            "event_name": payload.get("event"),
            "trans_ref_id": payload.get("trans_ref_id"),
            "gateway_order_id": inner.get("merchantOrderId") or inner.get("orderId") or payload.get("gateway_order_id"),
            "fund_ref_no": inner.get("transactionId") or payload.get("fund_ref_no"),
            "raw_status": inner.get("state") or payload.get("status"),
            "failure_reason": inner.get("errorCode") or payload.get("failure_reason"),
        }

    return {
        "event_id": headers.get("x-event-id") or payload.get("event_id") or "",
        "event_name": payload.get("event"),
        "trans_ref_id": payload.get("trans_ref_id"),
        "gateway_order_id": payload.get("gateway_order_id"),
        "fund_ref_no": payload.get("bank_rrn") or payload.get("gateway_txn_id"),
        "raw_status": str(payload.get("status", "FAILED")),
        "failure_reason": payload.get("failure_reason"),
    }
