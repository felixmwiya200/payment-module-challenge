import base64
import hashlib
import hmac
import json
import pytest

from app.adapters.gateway_providers import normalize_gateway_status
from app.adapters.online_gateway import OnlineGatewayAdapter
from app.core.state_machine import TransactionStatus
from app.security.guards import assert_sandbox_safe_credentials, validate_safe_http_url
from app.security.signatures import compute_hmac_sha256


@pytest.mark.parametrize(
    ("provider", "raw_status", "event_name", "expected"),
    [
        ("razorpay", "authorized", "payment.authorized", TransactionStatus.PENDING_GATEWAY),
        ("razorpay", "captured", "payment.captured", TransactionStatus.SUCCESS),
        ("razorpay", "paid", "order.paid", TransactionStatus.SUCCESS),
        ("razorpay", "failed", "payment.failed", TransactionStatus.FAILED),
        ("phonepe", "COMPLETED", None, TransactionStatus.SUCCESS),
        ("phonepe", "PENDING", None, TransactionStatus.PENDING_GATEWAY),
        ("phonepe", "FAILED", None, TransactionStatus.FAILED),
        ("cashfree", "PAID", None, TransactionStatus.SUCCESS),
        ("cashfree", "ACTIVE", None, TransactionStatus.PENDING_GATEWAY),
        ("cashfree", "USER_DROPPED", None, TransactionStatus.CANCELLED),
        ("payu", "success", None, TransactionStatus.SUCCESS),
        ("payu", "failure", None, TransactionStatus.FAILED),
        ("paytm", "TXN_SUCCESS", None, TransactionStatus.SUCCESS),
        ("paytm", "TXN_FAILURE", None, TransactionStatus.FAILED),
        ("billdesk", "0300", None, TransactionStatus.SUCCESS),
        ("billdesk", "0399", None, TransactionStatus.FAILED),
        ("ccavenue", "Successful", None, TransactionStatus.SUCCESS),
        ("ccavenue", "Aborted", None, TransactionStatus.CANCELLED),
    ],
)
def test_cross_gateway_status_normalization(
    provider: str, raw_status: str, event_name: str | None, expected: TransactionStatus
) -> None:
    assert normalize_gateway_status(provider, raw_status, event_name=event_name) == expected


@pytest.mark.asyncio
async def test_razorpay_webhook_scheme_and_authorized_stays_pending() -> None:
    secret = "rzp_webhook_secret"
    adapter = OnlineGatewayAdapter(config={"provider": "razorpay"}, webhook_secret=secret)

    auth_payload = json.dumps(
        {
            "event": "payment.authorized",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_001",
                        "order_id": "order_001",
                        "status": "authorized",
                        "notes": {"trans_ref_id": "SBX-RZP-1"},
                    }
                }
            },
        }
    ).encode("utf-8")
    sig = compute_hmac_sha256(secret, auth_payload)
    res = await adapter.verify_callback(
        {"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": "evt_rzp_1"}, auth_payload
    )
    assert res.is_valid is True
    assert res.status == TransactionStatus.PENDING_GATEWAY
    assert res.gateway_order_id == "order_001"

    bad_res = await adapter.verify_callback(
        {"X-Razorpay-Signature": "bad", "X-Razorpay-Event-Id": "evt_rzp_1"}, auth_payload
    )
    assert bad_res.is_valid is False


@pytest.mark.asyncio
async def test_cashfree_base64_timestamp_webhook_verification() -> None:
    secret = "cf_secret"
    adapter = OnlineGatewayAdapter(config={"provider": "cashfree"}, webhook_secret=secret)
    body = json.dumps(
        {
            "type": "PAYMENT_SUCCESS_WEBHOOK",
            "trans_ref_id": "SBX-CF-1",
            "data": {
                "order": {"order_id": "CF-ORD-1"},
                "payment": {"cf_payment_id": "CFPAY-99", "payment_status": "SUCCESS"},
            },
        }
    ).encode("utf-8")
    ts = "1700000000"
    sig = base64.b64encode(
        hmac.new(secret.encode("utf-8"), ts.encode("utf-8") + body, hashlib.sha256).digest()
    ).decode("ascii")

    res = await adapter.verify_callback(
        {"X-Webhook-Timestamp": ts, "X-Webhook-Signature": sig, "X-Event-Id": "evt_cf_1"}, body
    )
    assert res.is_valid is True
    assert res.status == TransactionStatus.SUCCESS
    assert res.gateway_order_id == "CF-ORD-1"
    assert res.fund_ref_no == "CFPAY-99"


@pytest.mark.asyncio
async def test_phonepe_sha256_auth_webhook_verification() -> None:
    adapter = OnlineGatewayAdapter(
        config={"provider": "phonepe"},
        webhook_secret="unused",
        api_key="PGTESTPAYUAT",
        api_secret="phonepe_cb_pass",
    )
    body = json.dumps(
        {
            "event": "checkout.order.completed",
            "trans_ref_id": "SBX-PP-1",
            "payload": {
                "merchantOrderId": "PP-ORD-1",
                "transactionId": "PP-TXN-1",
                "state": "COMPLETED",
            },
        }
    ).encode("utf-8")
    expected_auth = hashlib.sha256(b"PGTESTPAYUAT:phonepe_cb_pass").hexdigest()

    res = await adapter.verify_callback(
        {"Authorization": expected_auth, "X-Event-Id": "evt_pp_1"}, body
    )
    assert res.is_valid is True
    assert res.status == TransactionStatus.SUCCESS
    assert res.gateway_order_id == "PP-ORD-1"


def test_sandbox_live_key_guard() -> None:
    assert_sandbox_safe_credentials(
        app_env="sandbox", api_key="rzp_test_123", api_secret="sandbox_secret", provider="razorpay"
    )
    assert_sandbox_safe_credentials(
        app_env="production", api_key="rzp_live_123", api_secret="live_secret", provider="razorpay"
    )
    for bad_key in ("rzp_live_abc", "sk_live_abc", "cfsk_ma_prod_abc"):
        with pytest.raises(ValueError, match="live-looking"):
            assert_sandbox_safe_credentials(app_env="sandbox", api_key=bad_key)

    with pytest.raises(ValueError, match="PhonePe sandbox"):
        assert_sandbox_safe_credentials(app_env="sandbox", api_key="MERCHANT_PROD", provider="phonepe")


def test_url_ssrf_safety_guard() -> None:
    assert validate_safe_http_url("http://127.0.0.1:4010/v1/") == "http://127.0.0.1:4010/v1"
    assert validate_safe_http_url("https://sandbox-api.istem.gov.in") == "https://sandbox-api.istem.gov.in"

    for bad_url in (
        "file:///etc/passwd",
        "http://169.254.169.254/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://0.0.0.0:8000",
    ):
        with pytest.raises(ValueError):
            validate_safe_http_url(bad_url)
