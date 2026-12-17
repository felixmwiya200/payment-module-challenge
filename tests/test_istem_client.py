from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import parse_qs
import httpx
import pytest

from app.core.state_machine import (
    IStemCallbackStatus,
    OfflinePaymentMethod,
    PaymentMode,
)
from app.istem_client.client import IStemSandboxClient
from app.istem_client.mapper import (
    OutboundCallbackPayload,
    SavePaymentDetailsRequest,
)


def test_fbr_validation_accepts_valid_v1_payload(sample_fbr_v1: dict) -> None:
    fbr = IStemSandboxClient.validate_fbr_payload(sample_fbr_v1)
    assert fbr.fbr_number == "9999000123"
    assert fbr.total_payable == Decimal("1180.00")


def test_fbr_validation_rejects_cancelled_or_mismatched_tax(sample_fbr_v1: dict) -> None:
    cancelled = {**sample_fbr_v1, "fbr_stage": "CANCELLED"}
    with pytest.raises(ValueError, match="non-payable stage"):
        IStemSandboxClient.validate_fbr_payload(cancelled)

    tampered_total = {**sample_fbr_v1, "total_payable": "999.00"}
    with pytest.raises(ValueError, match="total_payable"):
        IStemSandboxClient.validate_fbr_payload(tampered_total)


def test_save_payment_details_serialization() -> None:
    req = SavePaymentDetailsRequest(
        fbr_number="9999000123",
        booking_ref="100123",
        trans_ref_id="SBX00000000001",
        amount_payable=Decimal("1180.00"),
        payment_mode=PaymentMode.OFFLINE,
        payment_method=OfflinePaymentMethod.CREDIT_NOTE,
    )
    payload = req.to_payload()
    assert payload["payment_mode"] == "OFFLINE"
    assert payload["payment_method"] == "CREDIT_NOTE"
    assert payload["amount_payable"] == "1180.00"


@pytest.mark.asyncio
async def test_istem_client_auth_token_header_and_form_callback(monkeypatch: pytest.MonkeyPatch) -> None:
    auth_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal auth_calls
        if request.url.path == "/auth/token":
            auth_calls += 1
            return httpx.Response(200, json={"token": f"jwt-token-{auth_calls}"})

        if request.url.path == "/api/payments/callback":
            if request.headers.get("Token") == "jwt-token-1":
                return httpx.Response(401, json={"error": "Invalid or expired token"})
            assert request.headers.get("Token") == "jwt-token-2"
            assert request.headers.get("Content-Type", "").startswith(
                "application/x-www-form-urlencoded"
            )
            parsed = parse_qs(request.content.decode("utf-8"))
            assert parsed["fbr_number"] == ["9999000123"]
            assert parsed["stat_pmt"] == ["SUCCESS"]
            assert parsed["amount_paid"] == ["1180.00"]
            assert parsed["callback_time"] == ["2026-11-25 11:32:08"]
            return httpx.Response(200, json={"status": "RECEIVED"})

        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_async_client = httpx.AsyncClient

    def mock_async_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", mock_async_client)

    client = IStemSandboxClient(
        base_url="https://sandbox-api.istem.gov.in",
        username="sandbox_user",
        password="sandbox_pass",
    )
    dt = datetime(2026, 11, 25, 11, 32, 8, tzinfo=timezone.utc)
    cb = OutboundCallbackPayload(
        trans_ref_id="SBX00000000001",
        stat_pmt=IStemCallbackStatus.SUCCESS,
        amount_paid=Decimal("1180.00"),
        booking_ref="100123",
        callback_time=dt,
        status_updated_by="sandbox.custodian",
        status_updated_at=datetime(2026, 11, 25, 11, 32, 5, tzinfo=timezone.utc),
        transaction_date=datetime(2026, 11, 25, 11, 32, 1, tzinfo=timezone.utc),
        fund_ref_no="SBXBANK0000123",
        fbr_number="9999000123",
        inv_number="042/000777/26-27",
        remarks="Sandbox payment",
    )
    res = await client.send_payment_callback(cb)
    assert res == {"status": "RECEIVED"}
    assert auth_calls == 2


def test_fbr_validation_rejects_invalid_invoice_and_gst_split(sample_fbr_v1: dict) -> None:
    bad_invoice = {**sample_fbr_v1, "invoice_info": "INVALID"}
    with pytest.raises(ValueError, match="invoice_info"):
        IStemSandboxClient.validate_fbr_payload(bad_invoice)

    bad_gst_type = {**sample_fbr_v1, "gst_type": "EXPORT"}
    with pytest.raises(ValueError, match="gst_type"):
        IStemSandboxClient.validate_fbr_payload(bad_gst_type)

    bad_intrastate = {**sample_fbr_v1, "igst_amount": "180.00"}
    with pytest.raises(ValueError, match="cgst \\+ sgst \\+ igst"):
        IStemSandboxClient.validate_fbr_payload(bad_intrastate)


@pytest.mark.asyncio
async def test_orchestrator_save_payment_failure_is_captured_for_retry(
    sample_fbr_v1: dict,
) -> None:
    from app.adapters.grant_ledger import GrantLedgerAdapter
    from app.core.orchestrator import PaymentOrchestrator
    from tests.test_maker_checker_routes import _FakePool

    def failing_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            return httpx.Response(200, json={"token": "jwt-ok"})
        if request.url.path == "/api/payments/save-payment-details":
            return httpx.Response(503, text="I-STEM sandbox temporarily unavailable")
        return httpx.Response(404)

    pool = _FakePool()
    pool.store.grant_ledgers["DST-MAT-2026"] = {
        "grant_code": "DST-MAT-2026",
        "available_balance": Decimal("5000.00"),
        "is_active": True,
    }
    client = IStemSandboxClient(
        base_url="https://sandbox-api.istem.gov.in",
        username="u",
        password="p",
        transport=httpx.MockTransport(failing_handler),
    )
    orch = PaymentOrchestrator(
        db_pool=pool,  # type: ignore[arg-type]
        istem_client=client,
        adapters={"grant_ledger": GrantLedgerAdapter(config={}, db_pool=pool)},  # type: ignore[arg-type]
        dry_run=False,
    )
    await orch.ingest_fbr(sample_fbr_v1)
    txn = await orch.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="grant_ledger",
        payment_mode=PaymentMode.OFFLINE,
        payment_method=OfflinePaymentMethod.CREDIT_NOTE,
        idempotency_key="idem-save-fail-1",
        actor_id="maker.felix",
        metadata={"grant_code": "DST-MAT-2026"},
    )
    assert txn["status"] == "PENDING_VERIFICATION"
    assert txn["istem_synced"] is False
    assert "save-payment-details" in (txn["failure_reason"] or "")
    assert pool.store.grant_ledgers["DST-MAT-2026"]["available_balance"] == Decimal("3820.00")
    assert orch.circuits.get_or_create("istem_save_payment").failure_count == 1


@pytest.mark.asyncio
async def test_orchestrator_zero_payment_missing_fbr_idempotency_conflict_and_grant_refund(
    sample_fbr_v1: dict,
) -> None:
    from app.adapters.grant_ledger import GrantLedgerAdapter
    from app.core.orchestrator import PaymentOrchestrator
    from tests.test_maker_checker_routes import _FakePool

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            return httpx.Response(200, json={"token": "jwt-ok"})
        if request.url.path in ("/api/payments/save-payment-details", "/api/payments/callback"):
            return httpx.Response(200, json={"status": "OK"})
        return httpx.Response(404)

    pool = _FakePool()
    pool.store.grant_ledgers["DST-MAT-2026"] = {
        "grant_code": "DST-MAT-2026",
        "available_balance": Decimal("5000.00"),
        "is_active": True,
    }
    client = IStemSandboxClient(
        base_url="https://sandbox-api.istem.gov.in",
        username="u",
        password="p",
        transport=httpx.MockTransport(ok_handler),
    )
    orch = PaymentOrchestrator(
        db_pool=pool,  # type: ignore[arg-type]
        istem_client=client,
        adapters={"grant_ledger": GrantLedgerAdapter(config={}, db_pool=pool)},  # type: ignore[arg-type]
        dry_run=False,
    )

    with pytest.raises(ValueError, match="ingest FBR first"):
        await orch.initiate_payment(
            fbr_number="MISSING-999",
            adapter_name="grant_ledger",
            payment_mode=PaymentMode.OFFLINE,
            payment_method=OfflinePaymentMethod.CREDIT_NOTE,
            idempotency_key="idem-missing-fbr",
            actor_id="maker.felix",
        )

    await orch.ingest_fbr(sample_fbr_v1)

    zero_txn = await orch.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="zero_payment",
        payment_mode=PaymentMode.ZERO_PAYMENT,
        payment_method=None,
        idempotency_key="idem-zero-1",
        actor_id="researcher.felix",
    )
    assert zero_txn["status"] == "SUCCESS"
    assert zero_txn["amount_paid"] == Decimal("0.00")
    assert zero_txn["fund_ref_no"].startswith("ZERO-")

    # Exact idempotent replay returns same transaction; parameter mismatch raises ValueError
    replay_zero = await orch.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="zero_payment",
        payment_mode=PaymentMode.ZERO_PAYMENT,
        payment_method=None,
        idempotency_key="idem-zero-1",
        actor_id="researcher.felix",
    )
    assert replay_zero["transaction_id"] == zero_txn["transaction_id"]

    with pytest.raises(ValueError, match="different payment parameters"):
        await orch.initiate_payment(
            fbr_number=sample_fbr_v1["fbr_number"],
            adapter_name="grant_ledger",
            payment_mode=PaymentMode.OFFLINE,
            payment_method=OfflinePaymentMethod.CREDIT_NOTE,
            idempotency_key="idem-zero-1",
            actor_id="researcher.felix",
        )

    # Full Grant Ledger debit -> Checker approval -> Admin refund cycle
    grant_txn = await orch.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="grant_ledger",
        payment_mode=PaymentMode.OFFLINE,
        payment_method=None,
        idempotency_key="idem-grant-full-1",
        actor_id="maker.felix",
        metadata={"grant_code": "DST-MAT-2026"},
    )
    assert pool.store.grant_ledgers["DST-MAT-2026"]["available_balance"] == Decimal("3820.00")

    approved = await orch.verify_offline_transaction(
        transaction_id=grant_txn["transaction_id"],
        checker_id="checker.felix",
        approved=True,
        remarks="Sanction verified",
    )
    assert approved["status"] == "SUCCESS"

    reversed_txn = await orch.refund_transaction(
        transaction_id=grant_txn["transaction_id"],
        actor_id="admin.felix",
        reason="Slot cancelled by host",
    )
    assert reversed_txn["status"] == "REVERSED"
    assert pool.store.grant_ledgers["DST-MAT-2026"]["available_balance"] == Decimal("5000.00")
