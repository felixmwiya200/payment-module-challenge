from uuid import UUID
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.exceptions import (
    ConflictStateError,
    GatewayVerificationError,
    ResourceNotFoundError,
    ValidationDomainError,
    get_correlation_id,
    register_exception_handlers,
)
from app.core.state_machine import InvalidStateTransitionError, PaymentMode, TransactionStatus
from app.main import app as main_app


def _build_isolated_app() -> FastAPI:
    test_app = FastAPI()
    register_exception_handlers(test_app)

    @test_app.get("/ok")
    async def ok_route() -> dict[str, str]:
        return {"cid": get_correlation_id()}

    @test_app.get("/not-found")
    async def not_found_route() -> None:
        raise ResourceNotFoundError("Record missing")

    @test_app.get("/bad-request")
    async def bad_request_route() -> None:
        raise ValidationDomainError("Invalid FBR payload")

    @test_app.get("/webhook-unauth")
    async def webhook_unauth_route() -> None:
        raise GatewayVerificationError("Bad HMAC")

    @test_app.get("/conflict")
    async def conflict_route() -> None:
        raise ConflictStateError("Duplicate lock")

    @test_app.get("/bad-transition")
    async def bad_transition_route() -> None:
        raise InvalidStateTransitionError(
            TransactionStatus.SUCCESS, TransactionStatus.INITIATED, PaymentMode.GATEWAY
        )

    @test_app.get("/forbidden")
    async def forbidden_route() -> None:
        raise PermissionError("Role GUEST cannot access")

    @test_app.get("/crash")
    async def crash_route() -> None:
        raise RuntimeError("sensitive internal connection string")

    return test_app


def test_correlation_id_propagation_and_sanitization() -> None:
    client = TestClient(_build_isolated_app(), raise_server_exceptions=False)

    # 1. Valid incoming X-Correlation-ID is preserved in response headers and ContextVar
    res = client.get("/ok", headers={"X-Correlation-ID": "req-istem-2026:01"})
    assert res.status_code == 200
    assert res.headers["X-Correlation-ID"] == "req-istem-2026:01"
    assert res.json()["cid"] == "req-istem-2026:01"

    # 2. Unsafe/CRLF header value is replaced with a clean UUID4
    unsafe = client.get("/ok", headers={"X-Correlation-ID": "bad header with spaces!"})
    generated = unsafe.headers["X-Correlation-ID"]
    assert UUID(generated)
    assert unsafe.json()["cid"] == generated


def test_structured_exception_envelopes() -> None:
    client = TestClient(_build_isolated_app(), raise_server_exceptions=False)

    cases = [
        ("/not-found", 404, "NOT_FOUND"),
        ("/bad-request", 400, "INVALID_REQUEST"),
        ("/webhook-unauth", 401, "WEBHOOK_VERIFICATION_FAILED"),
        ("/conflict", 409, "STATE_CONFLICT"),
        ("/bad-transition", 400, "INVALID_STATE_TRANSITION"),
        ("/forbidden", 403, "FORBIDDEN"),
    ]
    for path, expected_status, expected_code in cases:
        resp = client.get(path, headers={"X-Correlation-ID": "trace-abc-123"})
        assert resp.status_code == expected_status
        body = resp.json()
        assert body["error_code"] == expected_code
        assert body["correlation_id"] == "trace-abc-123"
        assert body["path"] == path
        assert "detail" in body

    # Unhandled RuntimeError masks internal details behind 500 INTERNAL_SERVER_ERROR
    crash = client.get("/crash")
    assert crash.status_code == 500
    crash_body = crash.json()
    assert crash_body["error_code"] == "INTERNAL_SERVER_ERROR"
    assert crash_body["detail"] == "Internal server error"
    assert UUID(crash_body["correlation_id"])


def test_main_app_health_and_validation_envelopes() -> None:
    client = TestClient(main_app)

    health = client.get("/health", headers={"X-Correlation-ID": "health-probe-1"})
    assert health.status_code == 200
    assert health.headers["X-Correlation-ID"] == "health-probe-1"

    # Missing required webhook headers triggers RequestValidationError handler (422)
    invalid_webhook = client.post("/api/v1/webhooks/online_gateway", content=b"{}")
    assert invalid_webhook.status_code == 422
    body = invalid_webhook.json()
    assert body["error_code"] == "VALIDATION_ERROR"
    assert UUID(body["correlation_id"])
