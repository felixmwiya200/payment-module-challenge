from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid
from fastapi import HTTPException
import pytest

from app.adapters.base import PaymentInitiationRequest, RefundRequest
from app.adapters.grant_ledger import GrantLedgerAdapter
from app.core.resilience import CircuitBreaker, CircuitState
from app.core.state_machine import OfflinePaymentMethod, PaymentMode, TransactionStatus
from app.security.rbac import require_role
from app.security.replay_guard import ReplayGuard


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeConn:
    def __init__(self, balances: dict[str, Decimal]) -> None:
        self.balances = balances

    def transaction(self) -> _FakeTx:
        return _FakeTx()

    async def fetchrow(self, query: str, grant_code: str):
        if grant_code not in self.balances:
            return None
        return {"available_balance": self.balances[grant_code], "is_active": True}

    async def execute(self, query: str, amount: Decimal, grant_code: str) -> None:
        self.balances[grant_code] -= amount


class _FakeAcquire:
    def __init__(self, conn: _FakeConn) -> None:
        self.conn = conn

    async def __aenter__(self) -> _FakeConn:
        return self.conn

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakePool:
    def __init__(self, balances: dict[str, Decimal]) -> None:
        self.conn = _FakeConn(balances)

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.conn)


def test_rbac_enforcement() -> None:
    require_role("CHECKER", {"CHECKER", "ADMIN"})
    with pytest.raises(HTTPException) as exc_info:
        require_role("RESEARCHER", {"CHECKER", "ADMIN"})
    assert exc_info.value.status_code == 403


def test_replay_guard_timestamp_window() -> None:
    guard = ReplayGuard(db_pool=None, max_skew_seconds=300)  # type: ignore[arg-type]
    fresh = datetime.now(timezone.utc).isoformat()
    assert guard.validate_timestamp(fresh) is not None

    stale = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with pytest.raises(HTTPException) as exc_info:
        guard.validate_timestamp(stale)
    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_grant_ledger_atomic_debit_and_insufficient_balance() -> None:
    pool = _FakePool({"DST-MAT-2026": Decimal("1500.00")})
    adapter = GrantLedgerAdapter(config={"require_checker_approval": True}, db_pool=pool)  # type: ignore[arg-type]

    ok_req = PaymentInitiationRequest(
        transaction_id=uuid.uuid4(),
        trans_ref_id="SBX00000000010",
        fbr_number="9999000123",
        booking_ref="100123",
        amount_paid=Decimal("1180.00"),
        res_usr_id=7781,
        idempotency_key="idem-grant-1",
        payment_mode=PaymentMode.OFFLINE,
        payment_method=OfflinePaymentMethod.CREDIT_NOTE,
        metadata={"grant_code": "DST-MAT-2026"},
    )
    ok_res = await adapter.initiate_payment(ok_req)
    assert ok_res.status == TransactionStatus.PENDING_VERIFICATION
    assert pool.conn.balances["DST-MAT-2026"] == Decimal("320.00")

    fail_res = await adapter.initiate_payment(ok_req)
    assert fail_res.status == TransactionStatus.FAILED
    assert "Insufficient grant balance" in fail_res.message


@pytest.mark.asyncio
async def test_grant_ledger_guards_inactive_check_status_and_standalone_refund() -> None:
    from tests.test_maker_checker_routes import _FakeAcquire, _FakeConn, _FakePool as _FullFakePool

    class _GrantConn(_FakeConn):
        async def fetchrow(self, query: str, *args):
            if "SELECT status FROM transactions WHERE fund_ref_no = $1" in " ".join(query.split()):
                for row in self.store.transactions.values():
                    if row.get("fund_ref_no") == args[0]:
                        return {"status": row["status"]}
                return None
            return await super().fetchrow(query, *args)

    class _GrantPool(_FullFakePool):
        def acquire(self):
            acq = _FakeAcquire(self.store)
            acq.conn = _GrantConn(self.store)
            return acq

    pool = _GrantPool()
    txn_id = uuid.uuid4()
    pool.store.grant_ledgers["INACTIVE-GRANT"] = {
        "grant_code": "INACTIVE-GRANT",
        "available_balance": Decimal("2000.00"),
        "is_active": False,
    }
    pool.store.grant_ledgers["DST-ACTIVE"] = {
        "grant_code": "DST-ACTIVE",
        "available_balance": Decimal("1000.00"),
        "is_active": True,
    }
    pool.store.transactions[txn_id] = {
        "transaction_id": txn_id,
        "trans_ref_id": "SBXGRNT99",
        "fbr_number": "9999000123",
        "booking_ref": "100123",
        "idempotency_key": "idem-standalone-refund",
        "payment_mode": "OFFLINE",
        "payment_method": "CREDIT_NOTE",
        "adapter_name": "grant_ledger",
        "amount_paid": Decimal("500.00"),
        "status": "SUCCESS",
        "fund_ref_no": "GRV-12345",
        "grant_code": "DST-ACTIVE",
        "created_at": datetime.now(timezone.utc),
    }

    adapter = GrantLedgerAdapter(config={"require_checker_approval": True}, db_pool=pool)  # type: ignore[arg-type]

    # Missing grant_code
    no_code_req = PaymentInitiationRequest(
        transaction_id=uuid.uuid4(),
        trans_ref_id="SBX-NOCODE",
        fbr_number="9999000123",
        booking_ref="100123",
        amount_paid=Decimal("100.00"),
        res_usr_id=7781,
        idempotency_key="idem-nocode",
        payment_mode=PaymentMode.OFFLINE,
        payment_method=OfflinePaymentMethod.CREDIT_NOTE,
        metadata={},
    )
    with pytest.raises(ValueError, match="grant_code is required"):
        await adapter.initiate_payment(no_code_req)

    # Zero debit/credit guards
    zero_req = no_code_req.model_copy(
        update={"amount_paid": Decimal("0.00"), "metadata": {"grant_code": "DST-ACTIVE"}}
    )
    with pytest.raises(ValueError, match="positive"):
        await adapter.initiate_payment(zero_req)
    async with pool.acquire() as conn:
        with pytest.raises(ValueError, match="grant_code is required"):
            await adapter.credit_grant(conn, "", Decimal("10.00"))
        with pytest.raises(ValueError, match="positive"):
            await adapter.credit_grant(conn, "DST-ACTIVE", Decimal("0.00"))

    # Inactive grant returns FAILED
    inactive_req = no_code_req.model_copy(update={"metadata": {"grant_code": "INACTIVE-GRANT"}})
    inactive_res = await adapter.initiate_payment(inactive_req)
    assert inactive_res.status == TransactionStatus.FAILED
    assert "inactive" in inactive_res.message

    # check_status by fund_ref_no and missing ref
    assert await adapter.check_status("GRV-12345") == TransactionStatus.SUCCESS
    assert await adapter.check_status("GRV-MISSING") == TransactionStatus.FAILED

    # Standalone refund credits balance back; missing txn raises ValueError
    rfd = await adapter.process_refund(
        RefundRequest(
            transaction_id=txn_id,
            trans_ref_id="SBXGRNT99",
            fbr_number="9999000123",
            fund_ref_no="GRV-12345",
            amount_paid=Decimal("500.00"),
            reason="Cancelled booking",
        )
    )
    assert rfd.status == TransactionStatus.REVERSED
    assert pool.store.grant_ledgers["DST-ACTIVE"]["available_balance"] == Decimal("1500.00")

    with pytest.raises(ValueError, match="No grant_code"):
        await adapter.process_refund(
            RefundRequest(
                transaction_id=uuid.uuid4(),
                trans_ref_id="SBXNONE",
                fbr_number="9999000123",
                fund_ref_no="GRV-NONE",
                amount_paid=Decimal("100.00"),
                reason="Missing",
            )
        )


@pytest.mark.asyncio
async def test_circuit_breaker_does_not_trip_on_business_validation_errors() -> None:
    breaker = CircuitBreaker(name="test-selective", failure_threshold=2)

    async def bad_input():
        raise ValueError("Invalid parameter")

    for _ in range(3):
        with pytest.raises(ValueError):
            await breaker.call(bad_input)

    assert breaker.failure_count == 0
    assert breaker.state == CircuitState.CLOSED

    async def upstream_down():
        raise RuntimeError("503 upstream timeout")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            await breaker.call(upstream_down)

    assert breaker.failure_count == 2
    assert breaker.state == CircuitState.OPEN
