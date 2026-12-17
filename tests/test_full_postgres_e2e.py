from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest

from app.security.signatures import compute_hmac_sha256
from tests.test_reconciliation_and_replay import (  # noqa: F401
    TEST_WEBHOOK_SECRET,
    istem_mock_state,
    test_db_pool,
    wired_app,
)


def _signed_webhook_headers(event_id: str, raw_body: bytes) -> dict[str, str]:
    ts = str(int(datetime.now(UTC).timestamp()))
    sig = compute_hmac_sha256(TEST_WEBHOOK_SECRET, raw_body)
    return {
        "X-Event-Id": event_id,
        "X-Timestamp": ts,
        "X-Signature": f"sha256={sig}",
        "Content-Type": "application/json",
    }


@pytest.mark.asyncio
async def test_full_postgres_e2e_flow_fbr_to_receipt_and_settlement(
    wired_app: dict[str, Any], sample_fbr_v1: dict[str, Any]  # noqa: F811
) -> None:
    pool: asyncpg.Pool = wired_app["pool"]
    istem = wired_app["istem"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_app["app"]), base_url="http://test"
    ) as client:
        # 1. Ingest official FBR record
        ingest_res = await client.post(
            "/api/v1/fbr/ingest",
            headers={"X-Actor-Id": "researcher.e2e", "X-Actor-Role": "RESEARCHER"},
            json=sample_fbr_v1,
        )
        assert ingest_res.status_code == 200

        # 2. Initiate ONLINE GATEWAY payment
        init_res = await client.post(
            "/api/v1/payments/initiate",
            headers={"X-Actor-Id": "researcher.e2e", "X-Actor-Role": "RESEARCHER"},
            json={
                "fbr_number": sample_fbr_v1["fbr_number"],
                "adapter_name": "online_gateway",
                "payment_mode": "GATEWAY",
                "idempotency_key": "idem-pg16-e2e-gw-1",
                "metadata": {},
            },
        )
        assert init_res.status_code == 200
        txn = init_res.json()
        assert txn["status"] == "PENDING_GATEWAY"
        txn_id = uuid.UUID(txn["transaction_id"])

        async with pool.acquire() as conn:
            outbox_delivered = await conn.fetchval(
                "SELECT COUNT(*) FROM outbox_events WHERE transaction_id = $1 AND status = 'DELIVERED'",
                txn_id,
            )
            assert outbox_delivered == 1

        # 3. Signed gateway webhook settles transaction -> atomic ledger + outbox + I-STEM callback
        webhook_body = json.dumps(
            {
                "event": "PAYMENT.CAPTURED",
                "status": "SUCCESS",
                "trans_ref_id": txn["trans_ref_id"],
                "gateway_order_id": txn["gateway_order_id"],
                "bank_rrn": "UTR-PG16-1001",
            }
        ).encode("utf-8")
        wh_res = await client.post(
            "/api/v1/webhooks/online_gateway",
            headers=_signed_webhook_headers("evt-pg16-e2e-001", webhook_body),
            content=webhook_body,
        )
        assert wh_res.status_code == 200
        settled = wh_res.json()
        assert settled["status"] == "SUCCESS"
        assert settled["fund_ref_no"] == "UTR-PG16-1001"
        assert settled["istem_synced"] is True

        # 4. Verify 4 distinct-PK ledger postings and balanced Trial Balance in PostgreSQL 16
        async with pool.acquire() as conn:
            ledger_rows = await conn.fetch(
                "SELECT entry_id, account, side, amount, metadata FROM ledger_entries WHERE transaction_id = $1",
                txn_id,
            )
            assert len(ledger_rows) == 4
            assert len({r["entry_id"] for r in ledger_rows}) == 4

            outbox_rows = await conn.fetch(
                "SELECT status, event_type FROM outbox_events WHERE transaction_id = $1",
                txn_id,
            )
            assert len(outbox_rows) == 2
            assert all(r["status"] == "DELIVERED" for r in outbox_rows)
            assert all(r["event_type"] == "ISTEM_PAYMENT_CALLBACK" for r in outbox_rows)

        tb_res = await client.get(
            "/api/v1/ledger/trial-balance",
            headers={"X-Actor-Id": "admin.e2e", "X-Actor-Role": "ADMIN"},
        )
        assert tb_res.status_code == 200
        tb = tb_res.json()
        assert tb["is_balanced"] is True
        assert Decimal(str(tb["total_debits"])) >= Decimal("1180.00")
        assert Decimal(str(tb["total_debits"])) == Decimal(str(tb["total_credits"]))

        outbox_stats_res = await client.get(
            "/api/v1/outbox/stats",
            headers={"X-Actor-Id": "admin.e2e", "X-Actor-Role": "ADMIN"},
        )
        assert outbox_stats_res.status_code == 200
        assert outbox_stats_res.json()["delivered"] >= 1
        assert outbox_stats_res.json()["dead_letter"] == 0

        # 5. Three-way CSV settlement reconciliation matching against transactions.fund_ref_no
        csv_body = (
            "settlement_id,gateway_payment_id,gateway_order_id,fbr_number,utr,gross_amount,gateway_fee,gst_on_fee,net_settled\n"
            f"setl_pg16_1,UTR-PG16-1001,{txn['gateway_order_id']},{sample_fbr_v1['fbr_number']},HDFC2026121701,1180.00,20.00,3.60,1156.40\n"
        )
        recon_res = await client.post(
            "/api/v1/reconciliation/settlement-csv?provider=razorpay",
            headers={
                "X-Actor-Id": "admin.e2e",
                "X-Actor-Role": "ADMIN",
                "Content-Type": "text/plain",
            },
            content=csv_body.encode("utf-8"),
        )
        assert recon_res.status_code == 200
        recon = recon_res.json()
        assert recon["matched_count"] == 1
        assert recon["variance_count"] == 0
        assert recon["unmatched_count"] == 0

        # 6. JSON & Printable HTML receipt reading live audit_logs and ledger_entries in PostgreSQL 16
        receipt_json_res = await client.get(
            f"/api/v1/receipts/{txn_id}",
            headers={"X-Correlation-ID": "cid-pg16-receipt-1"},
        )
        assert receipt_json_res.status_code == 200
        receipt = receipt_json_res.json()
        assert receipt["status"] == "SUCCESS"
        assert Decimal(str(receipt["tax_breakdown"]["cgst_amount"])) == Decimal("90.00")
        assert Decimal(str(receipt["tax_breakdown"]["sgst_amount"])) == Decimal("90.00")
        assert len(receipt["ledger_postings"]) == 4
        assert len(receipt["audit_trail"]) >= 2
        assert "cid-pg16-receipt-1" in receipt["correlation_ids"]

        receipt_html_res = await client.get(f"/ui/receipts/{txn_id}")
        assert receipt_html_res.status_code == 200
        assert "@media print" in receipt_html_res.text
        assert "<svg" in receipt_html_res.text

        assert any(
            c["form"]["trans_ref_id"] == txn["trans_ref_id"]
            and c["form"]["stat_pmt"] == "SUCCESS"
            and c["form"]["fund_ref_no"] == "UTR-PG16-1001"
            for c in istem.callback_calls
        )


@pytest.mark.asyncio
async def test_full_postgres_e2e_offline_maker_checker_outbox_recovery_and_reversal(
    wired_app: dict[str, Any], sample_fbr_v1: dict[str, Any]  # noqa: F811
) -> None:
    pool: asyncpg.Pool = wired_app["pool"]
    istem = wired_app["istem"]

    igst_fbr = {
        **sample_fbr_v1,
        "fbr_number": "9999000222",
        "request_id": 200222,
        "base_amount": "2000.00",
        "gst_type": "INTERSTATE",
        "cgst_rate": "0.00",
        "cgst_amount": "0.00",
        "sgst_rate": "0.00",
        "sgst_amount": "0.00",
        "igst_rate": "18.00",
        "igst_amount": "360.00",
        "gst_amount": "360.00",
        "tds_rate": "0.00",
        "tds_amount": "0.00",
        "total_payable": "2360.00",
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wired_app["app"]), base_url="http://test"
    ) as client:
        assert (
            await client.post(
                "/api/v1/fbr/ingest",
                headers={"X-Actor-Id": "maker.e2e", "X-Actor-Role": "MAKER"},
                json=igst_fbr,
            )
        ).status_code == 200

        # Force upstream I-STEM 500 to leave initial offline outbox event PENDING
        istem.callback_status_code = 500
        init_res = await client.post(
            "/api/v1/payments/initiate",
            headers={"X-Actor-Id": "maker.e2e", "X-Actor-Role": "MAKER"},
            json={
                "fbr_number": igst_fbr["fbr_number"],
                "adapter_name": "offline_bank",
                "payment_mode": "OFFLINE",
                "payment_method": "NEFT_RTGS",
                "idempotency_key": "idem-pg16-e2e-offline-1",
                "metadata": {"fund_ref_no": "UTR-OFFLINE-222"},
            },
        )
        assert init_res.status_code == 200
        txn = init_res.json()
        assert txn["status"] == "PENDING_VERIFICATION"
        assert txn["istem_synced"] is False
        txn_id = uuid.UUID(txn["transaction_id"])

        async with pool.acquire() as conn:
            pending_cnt = await conn.fetchval(
                "SELECT COUNT(*) FROM outbox_events WHERE transaction_id = $1 AND status = 'PENDING'",
                txn_id,
            )
            assert pending_cnt == 1

        # Restore I-STEM 200 and execute distinct Checker approval
        istem.callback_status_code = 200
        verify_res = await client.post(
            f"/api/v1/offline/{txn_id}/verify",
            headers={"X-Actor-Id": "checker.e2e", "X-Actor-Role": "CHECKER"},
            json={"approved": True, "remarks": "Verified UTR in PostgreSQL 16 E2E"},
        )
        assert verify_res.status_code == 200
        verified = verify_res.json()
        assert verified["status"] == "SUCCESS"
        assert verified["checker_id"] == "checker.e2e"
        assert verified["istem_synced"] is True

        # Simulate due PENDING outbox retry picked up cleanly by /api/v1/reconcile
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox_events SET status = 'PENDING', next_retry_at = NOW() - INTERVAL '5 seconds' WHERE transaction_id = $1",
                txn_id,
            )
            await conn.execute(
                "UPDATE transactions SET istem_synced = FALSE WHERE transaction_id = $1",
                txn_id,
            )

        rec_res = await client.post(
            "/api/v1/reconcile",
            headers={"X-Actor-Id": "admin.e2e", "X-Actor-Role": "ADMIN"},
        )
        assert rec_res.status_code == 200
        assert rec_res.json()["unsynced_callbacks_retried"] >= 1

        async with pool.acquire() as conn:
            remaining_pending = await conn.fetchval(
                "SELECT COUNT(*) FROM outbox_events WHERE transaction_id = $1 AND status = 'PENDING'",
                txn_id,
            )
            assert remaining_pending == 0

        # Execute full Admin refund -> posts 3 reversal ledger entries balancing to net zero
        refund_res = await client.post(
            f"/api/v1/transactions/{txn_id}/refund",
            headers={"X-Actor-Id": "admin.e2e", "X-Actor-Role": "ADMIN"},
            json={"reason": "Duplicate institutional booking"},
        )
        assert refund_res.status_code == 200
        assert refund_res.json()["status"] == "REVERSED"

        async with pool.acquire() as conn:
            total_ledger_rows = await conn.fetchval(
                "SELECT COUNT(*) FROM ledger_entries WHERE transaction_id = $1",
                txn_id,
            )
            assert total_ledger_rows == 6

        tb_res = await client.get(
            "/api/v1/ledger/trial-balance",
            headers={"X-Actor-Id": "admin.e2e", "X-Actor-Role": "ADMIN"},
        )
        assert tb_res.status_code == 200
        tb = tb_res.json()
        assert tb["is_balanced"] is True
