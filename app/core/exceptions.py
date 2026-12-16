from contextvars import ContextVar
import logging
import re
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

try:
    from app.core.state_machine import InvalidStateTransitionError
except ImportError:  # pragma: no cover
    class InvalidStateTransitionError(ValueError):  # type: ignore[no-redef]
        pass

logger = logging.getLogger(__name__)

CORRELATION_ID_HEADER = "X-Correlation-ID"
_SAFE_CID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_correlation_id_ctx: ContextVar[str] = ContextVar("correlation_id", default="")


def get_correlation_id() -> str:
    """Return the active request correlation ID (empty string outside HTTP scope)."""
    return _correlation_id_ctx.get()


def sanitize_correlation_id(raw: str | None) -> str | None:
    if not raw:
        return None
    candidate = raw.strip()
    return candidate if _SAFE_CID_RE.match(candidate) else None


class ErrorResponse(BaseModel):
    detail: Any
    error_code: str
    correlation_id: str
    path: str


class PaymentDomainError(Exception):
    """Base structured exception for payment orchestration and policy failures."""

    status_code: int = 400
    error_code: str = "PAYMENT_DOMAIN_ERROR"

    def __init__(
        self,
        detail: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code


class ValidationDomainError(PaymentDomainError, ValueError):
    status_code = 400
    error_code = "INVALID_REQUEST"


class GatewayVerificationError(PaymentDomainError, PermissionError):
    status_code = 401
    error_code = "WEBHOOK_VERIFICATION_FAILED"


class AuthorizationError(PaymentDomainError, PermissionError):
    status_code = 403
    error_code = "FORBIDDEN"


class ResourceNotFoundError(PaymentDomainError):
    status_code = 404
    error_code = "NOT_FOUND"


class ConflictStateError(PaymentDomainError):
    status_code = 409
    error_code = "STATE_CONFLICT"


class CorrelationIdMiddleware:
    """Pure ASGI middleware propagating X-Correlation-ID across requests and logs."""

    def __init__(self, app: ASGIApp, header_name: str = CORRELATION_ID_HEADER) -> None:
        self.app = app
        self.header_name = header_name
        self._header_bytes = header_name.lower().encode("latin-1")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = ""
        for key, value in scope.get("headers", []):
            if key.lower() == self._header_bytes:
                incoming = value.decode("latin-1").strip()
                break

        cid = sanitize_correlation_id(incoming) or str(uuid4())
        scope.setdefault("state", {})["correlation_id"] = cid
        token = _correlation_id_ctx.set(cid)

        async def send_with_cid(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[self.header_name] = cid
            await send(message)

        try:
            await self.app(scope, receive, send_with_cid)
        finally:
            _correlation_id_ctx.reset(token)


def _error_json(request: Request, *, status_code: int, error_code: str, detail: Any) -> JSONResponse:
    cid = getattr(request.state, "correlation_id", "") or get_correlation_id() or str(uuid4())
    body = ErrorResponse(
        detail=detail,
        error_code=error_code,
        correlation_id=cid,
        path=request.url.path,
    ).model_dump()
    return JSONResponse(
        status_code=status_code,
        content=body,
        headers={CORRELATION_ID_HEADER: cid},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach CorrelationIdMiddleware and global structured exception handlers to FastAPI."""
    app.add_middleware(CorrelationIdMiddleware)

    @app.exception_handler(PaymentDomainError)
    async def handle_domain_error(request: Request, exc: PaymentDomainError) -> JSONResponse:
        return _error_json(
            request,
            status_code=exc.status_code,
            error_code=exc.error_code,
            detail=exc.detail,
        )

    @app.exception_handler(InvalidStateTransitionError)
    async def handle_state_transition_error(
        request: Request, exc: InvalidStateTransitionError
    ) -> JSONResponse:
        return _error_json(
            request,
            status_code=400,
            error_code="INVALID_STATE_TRANSITION",
            detail=str(exc),
        )

    @app.exception_handler(PermissionError)
    async def handle_permission_error(request: Request, exc: PermissionError) -> JSONResponse:
        return _error_json(
            request,
            status_code=403,
            error_code="FORBIDDEN",
            detail=str(exc),
        )

    @app.exception_handler(ValueError)
    async def handle_value_error(request: Request, exc: ValueError) -> JSONResponse:
        return _error_json(
            request,
            status_code=400,
            error_code="INVALID_REQUEST",
            detail=str(exc),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _error_json(
            request,
            status_code=exc.status_code,
            error_code=f"HTTP_{exc.status_code}",
            detail=exc.detail,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _error_json(
            request,
            status_code=422,
            error_code="VALIDATION_ERROR",
            detail=exc.errors(),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        cid = getattr(request.state, "correlation_id", "") or get_correlation_id()
        logger.exception("Unhandled error [correlation_id=%s]: %s", cid, exc)
        return _error_json(
            request,
            status_code=500,
            error_code="INTERNAL_SERVER_ERROR",
            detail="Internal server error",
        )

