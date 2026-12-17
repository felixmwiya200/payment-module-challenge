import json
import uuid
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from app.adapters.base import PaymentInitiationRequest, RefundRequest
from app.adapters.grant_ledger import GrantLedgerAdapter
from app.adapters.offline_bank import OfflineBankAdapter
from app.adapters.online_gateway import OnlineGatewayAdapter
from app.config import Settings
from app.core.orchestrator import PaymentOrchestrator
from app.core.state_machine import PaymentMode, TransactionStatus
from app.istem_client.client import IStemSandboxClient
from app.main import app
from app.reconciliation.worker import ReconciliationWorker
from app.security.rbac import hash_api_key, sign_actor_token
from app.security.replay_guard import ReplayGuard
from app.security.signatures import compute_hmac_sha256
from app.ui.qr import encode_qr_matrix


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _InMemoryStore:
    """Minimal asyncpg-compatible in-memory relational store for route and orchestrator tests."""

    def __init__(self) -> None:
        self.fbr_records: dict[str, dict[str, Any]] = {}
        self.grant_ledgers: dict[str, dict[str, Any]] = {}
        self.transactions: dict[uuid.UUID, dict[str, Any]] = {}
        self.audit_logs: list[dict[str, Any]] = []
        self.processed_events: dict[str, dict[str, Any]] = {}
        self.ledger_entries: list[dict[str, Any]] = []
        self.outbox_events: list[dict[str, Any]] = []


class _FakeConn:
    def __init__(self, store: _InMemoryStore) -> None:
        self.store = store

    def transaction(self) -> _FakeTx:
        return _FakeTx()

    async def fetchval(self, query: str, *args: Any) -> Any:
        q = " ".join(query.split())
        if q == "SELECT 1":
            return 1
        if q.startswith("SELECT 1 FROM transactions WHERE transaction_id = $1"):
            return 1 if args[0] in self.store.transactions else None
        if q.startswith("INSERT INTO processed_events"):
            event_id, source, event_ts = args
            if event_id in self.store.processed_events:
                return None
            self.store.processed_events[event_id] = {
                "event_id": event_id,
                "source": source,
                "event_timestamp": event_ts,
            }
            return event_id
        raise NotImplementedError(f"Unsupported fetchval query: {q}")

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        q = " ".join(query.split())
        if "FROM transactions WHERE idempotency_key = $1" in q:
            for row in self.store.transactions.values():
                if row["idempotency_key"] == args[0]:
                    return deepcopy(row)
            return None
        if "FROM fbr_records WHERE fbr_number = $1" in q:
            row = self.store.fbr_records.get(args[0])
            return deepcopy(row) if row else None
        if "FROM grant_ledgers WHERE grant_code = $1" in q:
            row = self.store.grant_ledgers.get(args[0])
            return deepcopy(row) if row else None
        if "SELECT grant_code FROM transactions WHERE transaction_id = $1" in q:
            row = self.store.transactions.get(args[0])
            return {"grant_code": row["grant_code"]} if row else None
        if "FROM transactions WHERE transaction_id = $1" in q:
            row = self.store.transactions.get(args[0])
            return deepcopy(row) if row else None
        if "FROM transactions WHERE fbr_number = $1 ORDER BY created_at DESC LIMIT 1" in q:
            rows = [r for r in self.store.transactions.values() if r["fbr_number"] == args[0]]
            rows.sort(key=lambda r: r["created_at"], reverse=True)
            return deepcopy(rows[0]) if rows else None
        if "FROM transactions WHERE trans_ref_id = $1 OR gateway_order_id = $2" in q:
            for row in self.store.transactions.values():
                if row["trans_ref_id"] == args[0] or (
                    args[1] is not None and row["gateway_order_id"] == args[1]
                ):
                    return deepcopy(row)
            return None
        if "FROM ledger_entries WHERE transaction_id = $1" in q:
            txn_id = args[0]
            want_rev = args[1] if len(args) > 1 else "false"
            for entry in self.store.ledger_entries:
                meta = entry.get("metadata") or {}
                is_rev = "true" if meta.get("reversal") else "false"
                if entry["transaction_id"] == txn_id and is_rev == want_rev:
                    return {"1": 1}
            return None
        if "FROM outbox_events WHERE transaction_id = $1 AND status = 'PENDING'" in q:
            rows = [
                e for e in self.store.outbox_events
                if e["transaction_id"] == args[0] and e["status"] == "PENDING"
            ]
            rows.sort(key=lambda e: e["created_at"], reverse=True)
            return deepcopy(rows[0]) if rows else None
        raise NotImplementedError(f"Unsupported fetchrow query: {q}")

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        q = " ".join(query.split())
        if "FROM transactions WHERE status = $1" in q:
            rows = [r for r in self.store.transactions.values() if r["status"] == args[0]]
            rows.sort(key=lambda r: r["created_at"])
            return [deepcopy(r) for r in rows]
        if "FROM transactions WHERE status = 'PENDING_VERIFICATION'" in q:
            rows = [r for r in self.store.transactions.values() if r["status"] == "PENDING_VERIFICATION"]
            rows.sort(key=lambda r: r["created_at"])
            return [deepcopy(r) for r in rows]
        if "FROM transactions WHERE status = 'PENDING_GATEWAY'" in q:
            return [
                deepcopy(r) for r in self.store.transactions.values() if r["status"] == "PENDING_GATEWAY"
            ]
        if "FROM transactions WHERE istem_synced = FALSE AND istem_sync_attempts < $1" in q:
            max_attempts = args[0]
            allowed = {"PENDING_GATEWAY", "PENDING_VERIFICATION", "SUCCESS", "FAILED", "CANCELLED"}
            return [
                deepcopy(r)
                for r in self.store.transactions.values()
                if not r["istem_synced"]
                and r["istem_sync_attempts"] < max_attempts
                and r["status"] in allowed
            ]
        if "FROM transactions WHERE status IN ('PENDING_GATEWAY', 'PENDING_VERIFICATION')" in q:
            max_attempts = args[0]
            return [
                deepcopy(r)
                for r in self.store.transactions.values()
                if r["status"] in {"PENDING_GATEWAY", "PENDING_VERIFICATION"}
                or (not r["istem_synced"] and r["istem_sync_attempts"] >= max_attempts)
            ]
        if "FROM transactions WHERE fbr_number = $1" in q:
            rows = [r for r in self.store.transactions.values() if r["fbr_number"] == args[0]]
            rows.sort(key=lambda r: r["created_at"], reverse=True)
            return [deepcopy(r) for r in rows]
        if "FROM audit_logs WHERE transaction_id = $1" in q:
            rows = [r for r in self.store.audit_logs if r["transaction_id"] == args[0]]
            rows.sort(key=lambda r: r["created_at"])
            out: list[dict[str, Any]] = []
            for r in rows:
                item = deepcopy(r)
                item.setdefault("from_status", item.get("previous_status"))
                item.setdefault("to_status", item.get("new_status"))
                item.setdefault("details", item.get("metadata", {}))
                out.append(item)
            return out
        if "FROM ledger_entries WHERE transaction_id = $1" in q:
            return [deepcopy(e) for e in self.store.ledger_entries if e["transaction_id"] == args[0]]
        if "FROM ledger_entries GROUP BY account, side" in q:
            totals: dict[tuple[str, str], Decimal] = {}
            for e in self.store.ledger_entries:
                key = (e["account"], e["side"])
                totals[key] = totals.get(key, Decimal("0.00")) + Decimal(str(e["amount"]))
            return [{"account": a, "side": s, "total_amount": v} for (a, s), v in sorted(totals.items())]
        if "FROM outbox_events GROUP BY status" in q:
            counts: dict[str, int] = {}
            for ev in self.store.outbox_events:
                counts[ev["status"]] = counts.get(ev["status"], 0) + 1
            return [{"status": k, "cnt": v} for k, v in counts.items()]
        if "FROM outbox_events WHERE status = 'PENDING' AND next_retry_at <= NOW()" in q:
            limit = int(args[0]) if args else 25
            rows = [
                deepcopy(ev)
                for ev in self.store.outbox_events
                if ev["status"] == "PENDING" and ev["next_retry_at"] <= datetime.now(UTC)
            ]
            rows.sort(key=lambda r: (r["next_retry_at"], r["created_at"]))
            return rows[:limit]
        raise NotImplementedError(f"Unsupported fetch query: {q}")

    async def execute(self, query: str, *args: Any) -> None:
        q = " ".join(query.split())
        now = datetime.now(UTC)
        if q.startswith("INSERT INTO fbr_records"):
            (
                fbr_number, request_id, bkg_confirmation_id, cust_inst_id, equip_id,
                res_usr_id, user_cat, fbr_stage, invoice_info, user_gstin,
                base_amount, gst_type, gst_amount, tds_amount, total_payable, raw_payload,
            ) = args
            self.store.fbr_records[fbr_number] = {
                "fbr_number": fbr_number,
                "request_id": request_id,
                "bkg_confirmation_id": bkg_confirmation_id,
                "cust_inst_id": cust_inst_id,
                "equip_id": equip_id,
                "res_usr_id": res_usr_id,
                "user_cat": user_cat,
                "fbr_stage": fbr_stage,
                "invoice_info": invoice_info,
                "user_gstin": user_gstin,
                "base_amount": base_amount,
                "gst_type": gst_type,
                "gst_amount": gst_amount,
                "tds_amount": tds_amount,
                "total_payable": total_payable,
                "raw_payload": raw_payload,
                "updated_at": now,
            }
            return

        if q.startswith("INSERT INTO transactions") and "'ZERO_PAYMENT'" in q:
            txn_id, trans_ref_id, fbr_number, booking_ref, idem_key, fund_ref, actor_id = args
            self.store.transactions[txn_id] = {
                "transaction_id": txn_id,
                "trans_ref_id": trans_ref_id,
                "fbr_number": fbr_number,
                "booking_ref": booking_ref,
                "idempotency_key": idem_key,
                "payment_mode": "ZERO_PAYMENT",
                "payment_method": None,
                "adapter_name": "zero_payment",
                "amount_paid": Decimal("0.00"),
                "currency": "INR",
                "status": "SUCCESS",
                "gateway_order_id": None,
                "fund_ref_no": fund_ref,
                "grant_code": None,
                "remarks": None,
                "maker_id": None,
                "checker_id": None,
                "status_updated_by": actor_id,
                "transaction_date": now,
                "verified_at": None,
                "istem_synced": False,
                "istem_sync_attempts": 0,
                "istem_last_sync_at": None,
                "failure_reason": None,
                "created_at": now,
                "updated_at": now,
            }
            return

        if q.startswith("INSERT INTO transactions"):
            (
                txn_id, trans_ref_id, fbr_number, booking_ref, idem_key,
                payment_mode, payment_method, adapter_name, amount_paid,
                grant_code, maker_id, actor_id,
            ) = args
            self.store.transactions[txn_id] = {
                "transaction_id": txn_id,
                "trans_ref_id": trans_ref_id,
                "fbr_number": fbr_number,
                "booking_ref": booking_ref,
                "idempotency_key": idem_key,
                "payment_mode": payment_mode,
                "payment_method": payment_method,
                "adapter_name": adapter_name,
                "amount_paid": amount_paid,
                "currency": "INR",
                "status": "INITIATED",
                "gateway_order_id": None,
                "fund_ref_no": None,
                "grant_code": grant_code,
                "remarks": None,
                "maker_id": maker_id,
                "checker_id": None,
                "status_updated_by": actor_id,
                "transaction_date": now,
                "verified_at": None,
                "istem_synced": False,
                "istem_sync_attempts": 0,
                "istem_last_sync_at": None,
                "failure_reason": None,
                "created_at": now,
                "updated_at": now,
            }
            return

        if q.startswith("UPDATE grant_ledgers SET available_balance = available_balance - $1"):
            amount, grant_code = args
            self.store.grant_ledgers[grant_code]["available_balance"] -= amount
            return

        if q.startswith("UPDATE grant_ledgers SET available_balance = available_balance + $1"):
            amount, grant_code = args
            self.store.grant_ledgers[grant_code]["available_balance"] += amount
            return

        if q.startswith("UPDATE transactions SET status = $1, gateway_order_id = $2"):
            status_val, gw_order, fund_ref, failure_reason, txn_id = args
            row = self.store.transactions[txn_id]
            row["status"] = status_val
            row["gateway_order_id"] = gw_order
            row["fund_ref_no"] = fund_ref
            row["failure_reason"] = failure_reason
            row["updated_at"] = now
            return

        if q.startswith("UPDATE transactions SET status = $1, fund_ref_no = $2"):
            status_val, fund_ref, failure_reason, txn_id = args
            row = self.store.transactions[txn_id]
            row["status"] = status_val
            row["fund_ref_no"] = fund_ref
            row["failure_reason"] = failure_reason
            row["status_updated_by"] = "gateway_webhook"
            row["updated_at"] = now
            return

        if q.startswith("UPDATE transactions SET status = $1, checker_id = $2"):
            status_val, checker_id, remarks, txn_id = args
            row = self.store.transactions[txn_id]
            row["status"] = status_val
            row["checker_id"] = checker_id
            if remarks is not None:
                row["remarks"] = remarks
            row["verified_at"] = now
            row["status_updated_by"] = checker_id
            row["updated_at"] = now
            return

        if q.startswith("UPDATE transactions SET status = 'REVERSED'"):
            remarks, actor_id, txn_id = args
            row = self.store.transactions[txn_id]
            row["status"] = "REVERSED"
            row["remarks"] = remarks
            row["status_updated_by"] = actor_id
            row["updated_at"] = now
            return

        if q.startswith("UPDATE transactions SET istem_synced = TRUE"):
            (txn_id,) = args
            row = self.store.transactions[txn_id]
            row["istem_synced"] = True
            row["istem_sync_attempts"] += 1
            row["istem_last_sync_at"] = now
            return

        if q.startswith("UPDATE transactions SET istem_synced = FALSE, istem_sync_attempts"):
            failure_reason, txn_id = args
            row = self.store.transactions[txn_id]
            row["istem_synced"] = False
            row["istem_sync_attempts"] += 1
            row["failure_reason"] = failure_reason
            return

        if q.startswith("INSERT INTO audit_logs"):
            txn_id, fbr_number, prev_status, new_status, actor_role, actor_id, metadata_json = args
            self.store.audit_logs.append(
                {
                    "log_id": uuid.uuid4(),
                    "transaction_id": txn_id,
                    "fbr_number": fbr_number,
                    "previous_status": prev_status,
                    "new_status": new_status,
                    "actor_role": actor_role,
                    "actor_id": actor_id,
                    "metadata": json.loads(metadata_json),
                    "created_at": now,
                }
            )
            return

        if q.startswith("INSERT INTO ledger_entries"):
            entry_id, txn_id, fbr_number, account, side, amount, narration, metadata_json = args
            self.store.ledger_entries.append(
                {
                    "entry_id": entry_id,
                    "transaction_id": txn_id,
                    "fbr_number": fbr_number,
                    "account": account,
                    "side": side,
                    "amount": amount,
                    "narration": narration,
                    "metadata": json.loads(metadata_json) if isinstance(metadata_json, str) else metadata_json,
                    "created_at": now,
                }
            )
            return "INSERT 0 1"

        if q.startswith("INSERT INTO outbox_events"):
            (
                outbox_id, transaction_id, fbr_number, event_type,
                payload_json, max_attempts, next_retry_at,
            ) = args
            self.store.outbox_events.append(
                {
                    "outbox_id": outbox_id,
                    "transaction_id": transaction_id,
                    "fbr_number": fbr_number,
                    "event_type": event_type,
                    "payload": json.loads(payload_json) if isinstance(payload_json, str) else payload_json,
                    "status": "PENDING",
                    "attempt_count": 0,
                    "max_attempts": max_attempts,
                    "next_retry_at": next_retry_at,
                    "last_error": None,
                    "created_at": now,
                    "delivered_at": None,
                }
            )
            return "INSERT 0 1"

        if q.startswith("UPDATE outbox_events SET status = 'DELIVERED'"):
            target_id = args[0]
            updated_count = 0
            for ev in self.store.outbox_events:
                if ev["outbox_id"] == target_id or (
                    "WHERE transaction_id = $1" in q and ev["transaction_id"] == target_id and ev["status"] == "PENDING"
                ):
                    ev["status"] = "DELIVERED"
                    if "attempt_count = attempt_count + 1" in q:
                        ev["attempt_count"] = int(ev["attempt_count"]) + 1
                    ev["delivered_at"] = now
                    ev["last_error"] = None
                    updated_count += 1
            return f"UPDATE {updated_count}"

        if q.startswith("UPDATE outbox_events SET status = 'DEAD_LETTER'"):
            outbox_id, new_attempts, error = args
            for ev in self.store.outbox_events:
                if ev["outbox_id"] == outbox_id:
                    ev["status"] = "DEAD_LETTER"
                    ev["attempt_count"] = new_attempts
                    ev["last_error"] = error
                    return "UPDATE 1"
            return "UPDATE 0"

        if q.startswith("UPDATE outbox_events SET attempt_count = $2"):
            outbox_id, new_attempts, next_retry_at, error = args
            for ev in self.store.outbox_events:
                if ev["outbox_id"] == outbox_id:
                    ev["attempt_count"] = new_attempts
                    ev["next_retry_at"] = next_retry_at
                    ev["last_error"] = error
                    return "UPDATE 1"
            return "UPDATE 0"

        if q.startswith("UPDATE outbox_events SET status = 'PENDING', attempt_count = 0"):
            (outbox_id,) = args
            for ev in self.store.outbox_events:
                if ev["outbox_id"] == outbox_id and ev["status"] == "DEAD_LETTER":
                    ev["status"] = "PENDING"
                    ev["attempt_count"] = 0
                    ev["next_retry_at"] = now
                    ev["last_error"] = None
                    return "UPDATE 1"
            return "UPDATE 0"

        raise NotImplementedError(f"Unsupported execute query: {q}")


class _FakeAcquire:
    def __init__(self, store: _InMemoryStore) -> None:
        self.conn = _FakeConn(store)

    async def __aenter__(self) -> _FakeConn:
        return self.conn

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakePool:
    def __init__(self) -> None:
        self.store = _InMemoryStore()

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.store)


@pytest.fixture
def wired_memory_app():
    pool = _FakePool()
    pool.store.grant_ledgers["DST-MAT-2026"] = {
        "grant_code": "DST-MAT-2026",
        "available_balance": Decimal("5000.00"),
        "is_active": True,
    }
    captured_callbacks: list[dict[str, Any]] = []

    def istem_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            return httpx.Response(200, json={"token": "sandbox-jwt-token"})
        if request.url.path == "/api/payments/save-payment-details":
            return httpx.Response(200, json={"status": "SAVED"})
        if request.url.path == "/api/payments/callback":
            parsed = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()}
            captured_callbacks.append(parsed)
            return httpx.Response(200, json={"status": "RECEIVED"})
        return httpx.Response(404)

    istem_client = IStemSandboxClient(
        base_url="https://sandbox-api.istem.gov.in",
        username="sandbox_user",
        password="sandbox_pass",
        transport=httpx.MockTransport(istem_handler),
    )
    adapters = {
        "online_gateway": OnlineGatewayAdapter(config={}, webhook_secret="test_webhook_secret"),
        "offline_bank": OfflineBankAdapter(config={}),
        "grant_ledger": GrantLedgerAdapter(config={"require_checker_approval": True}, db_pool=pool),  # type: ignore[arg-type]
    }
    orchestrator = PaymentOrchestrator(
        db_pool=pool,  # type: ignore[arg-type]
        istem_client=istem_client,
        adapters=adapters,
        dry_run=False,
    )
    replay_guard = ReplayGuard(db_pool=pool, max_skew_seconds=300)  # type: ignore[arg-type]
    reconciler = ReconciliationWorker(
        db_pool=pool,  # type: ignore[arg-type]
        orchestrator=orchestrator,
        max_sync_attempts=2,
    )
    settings = Settings()

    keys = ("db_pool", "orchestrator", "replay_guard", "reconciler", "settings")
    prev = {k: getattr(app.state, k, None) for k in keys}
    app.state.db_pool = pool
    app.state.orchestrator = orchestrator
    app.state.replay_guard = replay_guard
    app.state.reconciler = reconciler
    app.state.settings = settings
    try:
        yield {"app": app, "pool": pool, "callbacks": captured_callbacks, "settings": settings}
    finally:
        for k, v in prev.items():
            if v is None and hasattr(app.state, k):
                delattr(app.state, k)
            elif v is not None:
                setattr(app.state, k, v)


@pytest.mark.asyncio
async def test_maker_checker_pending_verify_and_refund_routes(
    wired_memory_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    callbacks: list[dict[str, Any]] = wired_memory_app["callbacks"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_memory_app["app"]), base_url="http://test"
    ) as client:
        assert (await client.post("/api/v1/fbr/ingest", json=sample_fbr_v1)).status_code == 200

        init_resp = await client.post(
            "/api/v1/payments/initiate",
            headers={"X-Actor-Id": "maker.1", "X-Actor-Role": "MAKER"},
            json={
                "fbr_number": sample_fbr_v1["fbr_number"],
                "adapter_name": "offline_bank",
                "payment_mode": "OFFLINE",
                "payment_method": "NEFT_RTGS",
                "idempotency_key": "idem-route-mc-1",
                "metadata": {"fund_ref_no": "UTR99881122"},
            },
        )
        assert init_resp.status_code == 200
        txn_id = init_resp.json()["transaction_id"]

        # Researcher cannot list pending offline items
        denied_list = await client.get(
            "/api/v1/offline/pending", headers={"X-Actor-Role": "RESEARCHER"}
        )
        assert denied_list.status_code == 403

        pending = await client.get("/api/v1/offline/pending", headers={"X-Actor-Role": "CHECKER"})
        assert pending.status_code == 200
        assert len(pending.json()) == 1

        # Missing actor headers returns 422 in headers mode
        missing_headers = await client.post(
            f"/api/v1/offline/{txn_id}/verify", json={"approved": True}
        )
        assert missing_headers.status_code == 422

        # Maker cannot approve own transaction
        self_approve = await client.post(
            f"/api/v1/offline/{txn_id}/verify",
            headers={"X-Actor-Id": "maker.1", "X-Actor-Role": "CHECKER"},
            json={"approved": True},
        )
        assert self_approve.status_code == 403

        # MAKER role cannot verify
        maker_role = await client.post(
            f"/api/v1/offline/{txn_id}/verify",
            headers={"X-Actor-Id": "checker.2", "X-Actor-Role": "MAKER"},
            json={"approved": True},
        )
        assert maker_role.status_code == 403

        # Distinct CHECKER approves -> SUCCESS + I-STEM callback
        approved = await client.post(
            f"/api/v1/offline/{txn_id}/verify",
            headers={"X-Actor-Id": "checker.2", "X-Actor-Role": "CHECKER"},
            json={"approved": True, "remarks": "NEFT UTR matched bank statement"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "SUCCESS"
        assert callbacks[-1]["stat_pmt"] == "SUCCESS"

        # Non-ADMIN cannot refund; ADMIN can refund
        checker_refund = await client.post(
            f"/api/v1/transactions/{txn_id}/refund",
            headers={"X-Actor-Id": "checker.2", "X-Actor-Role": "CHECKER"},
            json={"reason": "Booking cancelled"},
        )
        assert checker_refund.status_code == 403

        admin_refund = await client.post(
            f"/api/v1/transactions/{txn_id}/refund",
            headers={"X-Actor-Id": "admin.1", "X-Actor-Role": "ADMIN"},
            json={"reason": "Booking cancelled"},
        )
        assert admin_refund.status_code == 200
        assert admin_refund.json()["status"] == "REVERSED"

        # Query endpoints return FBR, transaction, and chronological audit trail
        fbr_res = await client.get(f"/api/v1/fbr/{sample_fbr_v1['fbr_number']}")
        assert fbr_res.status_code == 200
        assert len(fbr_res.json()["transactions"]) == 1

        txn_res = await client.get(f"/api/v1/transactions/{txn_id}")
        assert txn_res.status_code == 200
        assert txn_res.json()["status"] == "REVERSED"

        audit_res = await client.get(
            f"/api/v1/transactions/{txn_id}/audit", headers={"X-Actor-Role": "CHECKER"}
        )
        assert audit_res.status_code == 200
        assert [entry["new_status"] for entry in audit_res.json()] == [
            "PENDING_VERIFICATION",
            "SUCCESS",
            "REVERSED",
        ]


@pytest.mark.asyncio
async def test_grant_ledger_rejection_restores_available_balance(
    wired_memory_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    pool: _FakePool = wired_memory_app["pool"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_memory_app["app"]), base_url="http://test"
    ) as client:
        await client.post("/api/v1/fbr/ingest", json=sample_fbr_v1)
        init_resp = await client.post(
            "/api/v1/payments/initiate",
            headers={"X-Actor-Id": "maker.grant", "X-Actor-Role": "MAKER"},
            json={
                "fbr_number": sample_fbr_v1["fbr_number"],
                "adapter_name": "grant_ledger",
                "payment_mode": "OFFLINE",
                "payment_method": "CREDIT_NOTE",
                "idempotency_key": "idem-grant-reject-1",
                "metadata": {"grant_code": "DST-MAT-2026"},
            },
        )
        assert init_resp.status_code == 200
        txn_id = init_resp.json()["transaction_id"]
        assert pool.store.grant_ledgers["DST-MAT-2026"]["available_balance"] == Decimal("3820.00")

        rejected = await client.post(
            f"/api/v1/offline/{txn_id}/verify",
            headers={"X-Actor-Id": "checker.grant", "X-Actor-Role": "CHECKER"},
            json={"approved": False, "remarks": "Grant expired for requested period"},
        )
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "FAILED"
        assert pool.store.grant_ledgers["DST-MAT-2026"]["available_balance"] == Decimal("5000.00")


@pytest.mark.asyncio
async def test_online_gateway_http_api_orders_status_and_refunds() -> None:
    seen_paths: list[tuple[str, str]] = []

    def gw_handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/v1/orders":
            return httpx.Response(
                201,
                json={
                    "order_id": "ORD-LIVE-001",
                    "redirect_url": "https://pay.example.org/checkout/ORD-LIVE-001",
                },
            )
        if request.method == "GET" and request.url.path == "/v1/orders/ORD-LIVE-001":
            return httpx.Response(200, json={"status": "CAPTURED"})
        if request.method == "POST" and request.url.path == "/v1/refunds":
            return httpx.Response(200, json={"refund_ref": "RFD-LIVE-99"})
        return httpx.Response(404)

    adapter = OnlineGatewayAdapter(
        config={},
        webhook_secret="secret",
        api_base_url="https://gw.example.org/v1",
        api_key="key123",
        transport=httpx.MockTransport(gw_handler),
    )
    init_res = await adapter.initiate_payment(
        PaymentInitiationRequest(
            transaction_id=uuid.uuid4(),
            trans_ref_id="SBX001",
            fbr_number="9999000123",
            booking_ref="100123",
            amount_paid=Decimal("1180.00"),
            res_usr_id=7781,
            idempotency_key="idem-http-gw-1",
            payment_mode=PaymentMode.GATEWAY,
        )
    )
    assert init_res.gateway_order_id == "ORD-LIVE-001"
    assert init_res.redirect_url == "https://pay.example.org/checkout/ORD-LIVE-001"
    assert await adapter.check_status("ORD-LIVE-001") == TransactionStatus.SUCCESS

    rfd = await adapter.process_refund(
        RefundRequest(
            transaction_id=uuid.uuid4(),
            trans_ref_id="SBX001",
            fbr_number="9999000123",
            fund_ref_no="ORD-LIVE-001",
            amount_paid=Decimal("1180.00"),
            reason="Cancelled",
        )
    )
    assert rfd.refund_ref == "RFD-LIVE-99"
    assert rfd.status == TransactionStatus.REVERSED
    assert seen_paths == [
        ("POST", "/v1/orders"),
        ("GET", "/v1/orders/ORD-LIVE-001"),
        ("POST", "/v1/refunds"),
    ]


@pytest.mark.asyncio
async def test_auth_modes_api_key_and_hmac_token(wired_memory_app: dict[str, Any]) -> None:
    settings: Settings = wired_memory_app["settings"]
    raw_key = "inst-admin-secret-key"
    settings.auth_mode = "api_key"
    settings.api_keys_json = json.dumps(
        {hash_api_key(raw_key): {"actor_id": "admin.key", "role": "ADMIN"}}
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_memory_app["app"]), base_url="http://test"
    ) as client:
        assert (await client.post("/api/v1/reconcile")).status_code == 401
        assert (
            await client.post("/api/v1/reconcile", headers={"X-API-Key": "wrong"})
        ).status_code == 401
        ok_key = await client.post("/api/v1/reconcile", headers={"X-API-Key": raw_key})
        assert ok_key.status_code == 200

        settings.auth_mode = "hmac_token"
        settings.auth_hmac_secret = "cluster-hmac-secret"
        checker_tok = sign_actor_token(settings.auth_hmac_secret, "checker.1", "CHECKER")
        admin_tok = sign_actor_token(settings.auth_hmac_secret, "admin.1", "ADMIN")

        assert (
            await client.post(
                "/api/v1/reconcile", headers={"Authorization": f"Bearer {checker_tok}"}
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/v1/reconcile", headers={"Authorization": f"Bearer {admin_tok}"}
            )
        ).status_code == 200


@pytest.mark.asyncio
async def test_reconciliation_retry_cap_and_exceptions_endpoint(
    wired_memory_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    pool: _FakePool = wired_memory_app["pool"]
    reconciler: ReconciliationWorker = wired_memory_app["app"].state.reconciler
    txn_id = uuid.uuid4()
    pool.store.transactions[txn_id] = {
        "transaction_id": txn_id,
        "trans_ref_id": "SBXEXHAUST01",
        "fbr_number": sample_fbr_v1["fbr_number"],
        "booking_ref": "100123",
        "idempotency_key": "idem-exhaust-1",
        "payment_mode": "OFFLINE",
        "payment_method": "NEFT_RTGS",
        "adapter_name": "offline_bank",
        "amount_paid": Decimal("1180.00"),
        "currency": "INR",
        "status": "PENDING_VERIFICATION",
        "gateway_order_id": None,
        "fund_ref_no": "UTR-EXH-1",
        "grant_code": None,
        "remarks": None,
        "maker_id": "maker.1",
        "checker_id": None,
        "status_updated_by": "maker.1",
        "transaction_date": datetime.now(UTC),
        "verified_at": None,
        "istem_synced": False,
        "istem_sync_attempts": 2,
        "istem_last_sync_at": None,
        "failure_reason": "500 upstream",
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }

    summary = await reconciler.reconcile_all()
    assert summary["unsynced_callbacks_retried"] == 0

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_memory_app["app"]), base_url="http://test"
    ) as client:
        exc_resp = await client.get(
            "/api/v1/reconcile/exceptions", headers={"X-Actor-Role": "ADMIN"}
        )
        assert exc_resp.status_code == 200
        body = exc_resp.json()
        assert body["dead_letter_unsynced"] == 1
        assert body["total_exceptions"] == 1


@pytest.mark.asyncio
async def test_istem_client_fetch_fbr() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            return httpx.Response(200, json={"token": "jwt-fetch"})
        if request.url.path == "/api/fbr/9999000123":
            assert request.headers.get("Token") == "jwt-fetch"
            return httpx.Response(
                200,
                json={
                    "fbr_number": "9999000123",
                    "request_id": 100123,
                    "bkg_confirmation_id": 200456,
                    "cust_inst_id": 42,
                    "equip_id": 1001,
                    "res_usr_id": 7781,
                    "user_cat": "EXTERNAL_ACADEMIC",
                    "fbr_stage": "SLOT_ALLOCATED",
                    "rate_per_unit": "250.00",
                    "usage_units": 4,
                    "usage_amount": "1000.00",
                    "base_amount": "1000.00",
                    "gst_type": "INTRASTATE",
                    "gst_amount": "180.00",
                    "total_payable": "1180.00",
                },
            )
        return httpx.Response(404)

    client = IStemSandboxClient(
        base_url="https://sandbox-api.istem.gov.in",
        username="u",
        password="p",
        transport=httpx.MockTransport(handler),
    )
    fbr = await client.fetch_fbr("9999000123")
    assert fbr.fbr_number == "9999000123"
    assert fbr.total_payable == Decimal("1180.00")


@pytest.mark.asyncio
async def test_payment_console_ui_endpoint() -> None:
    upi_uri = "upi://pay?pa=istem.sandbox@sbi&pn=I-STEM%20Facility%20Booking&tr=SBX0001&am=1180.00&cu=INR"
    matrix = encode_qr_matrix(upi_uri)
    size = len(matrix)
    assert size >= 29
    # Top-left finder outer border & center module
    assert all(matrix[0][c] for c in range(7))
    assert matrix[3][3] is True

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        root_resp = await client.get("/", follow_redirects=False)
        user_resp = await client.get("/user", follow_redirects=False)
        resp = await client.get("/ui")
        qr_resp = await client.get("/ui/qr.svg", params={"data": upi_uri})
    assert root_resp.status_code == 307
    assert root_resp.headers["location"] == "/ui"
    assert user_resp.status_code == 307
    assert user_resp.headers["location"] == "/ui"
    assert resp.status_code == 200
    assert "I-STEM Facility Booking Payment Portal" in resp.text
    assert "/api/v1/offline/pending" in resp.text
    assert "Industry Interstate Sample" in resp.text
    assert "Sample Parcel Instructions" in resp.text
    assert "Institutional Grant / Department Credit Note" in resp.text
    assert "Internal Department Waiver (No Fee Payable)" in resp.text
    assert "loadAccountingHealth()" in resp.text
    assert "userStepper" in resp.text
    assert "usrBillingFor" in resp.text
    assert "usrAckCheck" in resp.text
    assert qr_resp.status_code == 200
    assert qr_resp.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in qr_resp.text and "<rect" in qr_resp.text


@pytest.mark.asyncio
async def test_orchestrator_ledger_outbox_and_worker_drain_in_memory(
    wired_memory_app: dict[str, Any], sample_fbr_v1: dict[str, Any]
) -> None:
    pool: _FakePool = wired_memory_app["pool"]
    orchestrator: PaymentOrchestrator = wired_memory_app["app"].state.orchestrator
    reconciler: ReconciliationWorker = wired_memory_app["app"].state.reconciler
    gateway = orchestrator.adapters["online_gateway"]

    await orchestrator.ingest_fbr(sample_fbr_v1)
    txn = await orchestrator.initiate_payment(
        fbr_number=sample_fbr_v1["fbr_number"],
        adapter_name="online_gateway",
        payment_mode=PaymentMode.GATEWAY,
        payment_method=None,
        idempotency_key="idem-mem-ledger-outbox-1",
        actor_id="researcher.1",
    )
    assert txn["status"] == "PENDING_GATEWAY"
    assert len(pool.store.outbox_events) == 1
    assert pool.store.outbox_events[0]["status"] == "DELIVERED"

    raw_webhook = json.dumps(
        {
            "event": "PAYMENT.CAPTURED",
            "status": "SUCCESS",
            "trans_ref_id": txn["trans_ref_id"],
            "gateway_order_id": txn["gateway_order_id"],
            "bank_rrn": "UTR-MEM-901",
        }
    ).encode("utf-8")
    sig = compute_hmac_sha256(gateway.webhook_secret, raw_webhook)
    verified = await gateway.verify_callback({"X-Signature": f"sha256={sig}"}, raw_webhook)
    settled = await orchestrator.process_gateway_webhook(
        adapter_name="online_gateway",
        headers={},
        raw_body=raw_webhook,
        verified_callback=verified,
    )
    assert settled["status"] == "SUCCESS"
    assert len(pool.store.ledger_entries) == 4
    assert len(pool.store.outbox_events) == 2
    assert all(e["status"] == "DELIVERED" for e in pool.store.outbox_events)

    # Simulate Phase 2 failure updating pending outbox row, then Phase 3 due outbox drain
    pool.store.outbox_events[1]["status"] = "PENDING"
    pool.store.outbox_events[1]["attempt_count"] = 0
    pool.store.outbox_events[1]["next_retry_at"] = datetime(2020, 1, 1, tzinfo=UTC)
    pool.store.transactions[txn["transaction_id"]]["istem_synced"] = False

    async with pool.acquire() as conn:
        await orchestrator._record_outbox_failure_safely(
            conn,  # type: ignore[arg-type]
            transaction_id=txn["transaction_id"],
            outbox_id=None,
            attempt_count=0,
            max_attempts=8,
            error="simulated-500",
        )
        assert pool.store.outbox_events[1]["attempt_count"] == 1

    # Push next_retry_at back into due window and execute reconcile_all()
    pool.store.outbox_events[1]["next_retry_at"] = datetime(2020, 1, 1, tzinfo=UTC)
    summary = await reconciler.reconcile_all()
    assert summary["unsynced_callbacks_retried"] == 1
    assert pool.store.outbox_events[1]["status"] == "DELIVERED"

    # Direct Phase 3 claim_due_batch execution when txn already synced
    pool.store.outbox_events[1]["status"] = "PENDING"
    pool.store.outbox_events[1]["next_retry_at"] = datetime(2020, 1, 1, tzinfo=UTC)
    summary_phase3 = await reconciler.reconcile_all()
    assert summary_phase3["unsynced_callbacks_retried"] == 0
    assert pool.store.outbox_events[1]["status"] == "DELIVERED"

    reversed_txn = await orchestrator.refund_transaction(
        transaction_id=txn["transaction_id"],
        actor_id="admin.1",
        reason="Test reversal balancing",
    )
    assert reversed_txn["status"] == "REVERSED"
    assert len(pool.store.ledger_entries) == 8

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_memory_app["app"]), base_url="http://test"
    ) as client:
        tb_res = await client.get(
            "/api/v1/ledger/trial-balance",
            headers={"X-Actor-Id": "admin.1", "X-Actor-Role": "ADMIN"},
        )
        assert tb_res.status_code == 200
        assert tb_res.json()["is_balanced"] is True

        stats_res = await client.get(
            "/api/v1/outbox/stats",
            headers={"X-Actor-Id": "admin.1", "X-Actor-Role": "ADMIN"},
        )
        assert stats_res.status_code == 200
        assert stats_res.json()["delivered"] == 2

        receipt_res = await client.get(f"/api/v1/receipts/{txn['transaction_id']}")
        assert receipt_res.status_code == 200
        assert len(receipt_res.json()["ledger_postings"]) == 8
        assert len(receipt_res.json()["audit_trail"]) >= 3
