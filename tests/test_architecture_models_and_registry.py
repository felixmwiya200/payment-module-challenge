from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4
import pytest

from app.adapters.registry import AdapterRegistry, build_adapter_registry
from app.core.models import (
    AuditLogModel,
    CallbackSyncRequest,
    FBRRecordModel,
    ReadinessReport,
    TransactionModel,
)
from app.core.state_machine import OfflinePaymentMethod, PaymentMode, TransactionStatus


def test_domain_models_and_callback_sync_dto_hydration(sample_fbr_v1: dict) -> None:
    fbr = FBRRecordModel.model_validate(sample_fbr_v1)
    assert fbr.fbr_number == sample_fbr_v1["fbr_number"]

    txn_id = uuid4()
    now = datetime.now(timezone.utc)
    raw_row = {
        "transaction_id": txn_id,
        "trans_ref_id": "TXN-ARCH-001",
        "fbr_number": fbr.fbr_number,
        "booking_ref": "BKG-200456",
        "idempotency_key": "idem-arch-1",
        "payment_mode": "OFFLINE",
        "payment_method": "NEFT_RTGS",
        "adapter_name": "offline_bank",
        "amount_paid": Decimal("1180.00"),
        "status": "PENDING_VERIFICATION",
        "fund_ref_no": None,
        "status_updated_by": "maker.1",
        "transaction_date": now,
    }

    txn = TransactionModel.from_record(raw_row)
    assert txn.transaction_id == txn_id
    assert txn.payment_method == OfflinePaymentMethod.NEFT_RTGS

    # Empty string payment_method from legacy DB rows normalizes to None
    gateway_txn = TransactionModel.from_record(
        {**raw_row, "payment_mode": "GATEWAY", "payment_method": ""}
    )
    assert gateway_txn.payment_method is None

    sync_req = CallbackSyncRequest.from_record(raw_row, status=TransactionStatus.SUCCESS)
    assert sync_req.fund_ref_no == "TXN-ARCH-001"
    assert sync_req.status == TransactionStatus.SUCCESS
    assert sync_req.updated_by == "maker.1"

    audit = AuditLogModel.from_record(
        {
            "log_id": uuid4(),
            "transaction_id": txn_id,
            "fbr_number": fbr.fbr_number,
            "previous_status": "PENDING_VERIFICATION",
            "new_status": "SUCCESS",
            "actor_role": "CHECKER",
            "actor_id": "checker.1",
            "metadata": {"approved": True},
            "created_at": now,
        }
    )
    assert audit.new_status == TransactionStatus.SUCCESS


def test_adapter_registry_mode_resolution_and_diagnostics() -> None:
    adapters = build_adapter_registry(
        config={
            "adapters": {
                "online_gateway": {"enabled": True, "provider": "razorpay"},
                "offline_bank": {"enabled": True},
                "grant_ledger": {"enabled": False},
            }
        },
        db_pool=None,  # type: ignore[arg-type]
        webhook_secret="test_secret",
    )
    registry = AdapterRegistry(adapters)

    assert registry.get("online_gateway") is not None
    assert registry.get("grant_ledger") is None

    gw = registry.resolve("online_gateway", expected_mode=PaymentMode.GATEWAY)
    assert gw.mode == PaymentMode.GATEWAY

    with pytest.raises(ValueError, match="supports mode 'GATEWAY'"):
        registry.resolve("online_gateway", expected_mode=PaymentMode.OFFLINE)

    with pytest.raises(ValueError, match="Unknown or disabled"):
        registry.resolve("grant_ledger")

    with pytest.raises(ValueError, match="must not be empty"):
        registry.register(gw, name="   ")

    report = ReadinessReport(
        status="ok",
        database_connected=True,
        adapters=registry.diagnostics(),
    )
    assert [a.adapter_name for a in report.adapters] == ["offline_bank", "online_gateway"]


def test_adapter_registry_blocks_live_keys_in_sandbox() -> None:
    with pytest.raises(ValueError, match="Refusing live"):
        build_adapter_registry(
            config={"adapters": {"online_gateway": {"enabled": True, "provider": "razorpay"}}},
            db_pool=None,  # type: ignore[arg-type]
            webhook_secret="test_secret",
            app_env="sandbox",
            gateway_api_key="rzp_live_1234567890",
        )


