from decimal import Decimal
import json
import uuid
import pytest

from app.adapters.base import PaymentInitiationRequest
from app.adapters.offline_bank import OfflineBankAdapter
from app.adapters.online_gateway import OnlineGatewayAdapter
from app.core.state_machine import (
    InvalidStateTransitionError,
    IStemCallbackStatus,
    OfflinePaymentMethod,
    PaymentMode,
    TransactionStatus,
    to_istem_callback_status,
    validate_transition,
)
from app.security.signatures import compute_hmac_sha256


def test_offline_requires_checker_verification_before_success() -> None:
    with pytest.raises(InvalidStateTransitionError, match="Maker-Checker"):
        validate_transition(
            TransactionStatus.PENDING_VERIFICATION,
            TransactionStatus.SUCCESS,
            PaymentMode.OFFLINE,
            checker_verified=False,
        )

    validate_transition(
        TransactionStatus.PENDING_VERIFICATION,
        TransactionStatus.SUCCESS,
        PaymentMode.OFFLINE,
        checker_verified=True,
    )


def test_illegal_terminal_transition_rejected() -> None:
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(
            TransactionStatus.FAILED,
            TransactionStatus.SUCCESS,
            PaymentMode.GATEWAY,
        )


def test_istem_callback_status_mapping() -> None:
    assert to_istem_callback_status(TransactionStatus.PENDING_GATEWAY) == IStemCallbackStatus.PENDING_VERIFICATION
    assert to_istem_callback_status(TransactionStatus.SUCCESS) == IStemCallbackStatus.SUCCESS
    assert to_istem_callback_status(TransactionStatus.REVERSED) is None


@pytest.mark.asyncio
async def test_online_gateway_webhook_hmac_verification() -> None:
    secret = "test_secret_key"
    adapter = OnlineGatewayAdapter(config={}, webhook_secret=secret)

    raw_body = json.dumps({
        "trans_ref_id": "SBX00000000001",
        "gateway_order_id": "ORD-123",
        "bank_rrn": "UTR998877",
        "status": "CAPTURED",
    }).encode("utf-8")

    bad_res = await adapter.verify_callback({"x-signature": "sha256=deadbeef"}, raw_body)
    assert bad_res.is_valid is False

    good_sig = f"sha256={compute_hmac_sha256(secret, raw_body)}"
    good_res = await adapter.verify_callback(
        {"X-Signature": good_sig, "X-Event-Id": "evt-001"}, raw_body
    )
    assert good_res.is_valid is True
    assert good_res.status == TransactionStatus.SUCCESS
    assert good_res.fund_ref_no == "UTR998877"


@pytest.mark.asyncio
async def test_offline_bank_adapter_queues_for_verification() -> None:
    adapter = OfflineBankAdapter(config={})
    req = PaymentInitiationRequest(
        transaction_id=uuid.uuid4(),
        trans_ref_id="SBX00000000002",
        fbr_number="9999000123",
        booking_ref="100123",
        amount_paid=Decimal("1180.00"),
        res_usr_id=7781,
        idempotency_key="idem-offline-1",
        payment_mode=PaymentMode.OFFLINE,
        payment_method=OfflinePaymentMethod.NEFT_RTGS,
        metadata={"fund_ref_no": "SBIN26329123456"},
    )
    res = await adapter.initiate_payment(req)
    assert res.status == TransactionStatus.PENDING_VERIFICATION
    assert res.fund_ref_no == "SBIN26329123456"
