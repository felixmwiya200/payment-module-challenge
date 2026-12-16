from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid
from fastapi import HTTPException
import pytest

from app.adapters.base import PaymentInitiationRequest
from app.adapters.grant_ledger import GrantLedgerAdapter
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
