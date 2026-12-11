"""Typed API failures and structured JSON error envelopes.

Every response that is not a success carries an :class:`ApplyErrorCode` from the
canonical taxonomy. Validation errors deliberately omit the offending input
value so passwords, OTP codes, and other PII never bounce back in a response.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from apply_os.domain.models import (
    ApplyErrorCode,
    ApplyErrorCodeValue,
    StrictModel,
)

if TYPE_CHECKING:
    from fastapi import Request

__all__ = [
    "ApiError",
    "ApiErrorResponse",
    "DuplicateJobError",
    "ErrorIssue",
    "api_error_handler",
    "http_exception_handler",
    "unhandled_exception_handler",
    "validation_exception_handler",
]

logger = structlog.get_logger(__name__)


class ErrorIssue(StrictModel):
    """Sanitized Pydantic validation issue (never includes the input value)."""

    loc: list[str] = Field(default_factory=list)
    msg: str
    type: str


class ApiErrorResponse(StrictModel):
    """Canonical JSON error body returned by every failing API request."""

    error_code: ApplyErrorCodeValue
    detail: str
    issues: list[ErrorIssue] = Field(default_factory=list)


class DuplicateJobError(RuntimeError):
    """Raised when a job insert conflicts with an existing external hash."""


class ApiError(Exception):
    """Typed HTTP error that maps directly to a canonical ``ApplyErrorCode``."""

    def __init__(
        self,
        *,
        status_code: int,
        error_code: ApplyErrorCode,
        detail: str,
        issues: list[ErrorIssue] | None = None,
    ) -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.detail = detail
        self.issues = list(issues or ())
        super().__init__(detail)

    def to_response(self) -> JSONResponse:
        payload = ApiErrorResponse(
            error_code=self.error_code,
            detail=self.detail,
            issues=list(self.issues),
        )
        return JSONResponse(
            status_code=self.status_code,
            content=payload.model_dump(mode="json"),
        )


def _error_response(
    status_code: int,
    error_code: ApplyErrorCode,
    detail: str,
    issues: list[ErrorIssue] | None = None,
) -> JSONResponse:
    payload = ApiErrorResponse(
        error_code=error_code,
        detail=detail,
        issues=list(issues or ()),
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
    )


async def api_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Render :class:`ApiError` without leaking implementation detail."""
    if not isinstance(exc, ApiError):
        logger.error("api_error_handler_mismatch", error_type=type(exc).__name__)
        return _error_response(500, ApplyErrorCode.NETWORK_TIMEOUT, "internal server error")
    return exc.to_response()


async def validation_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Convert FastAPI/Pydantic validation failures into the typed envelope."""
    if not isinstance(exc, RequestValidationError):
        logger.error("api_validation_handler_mismatch", error_type=type(exc).__name__)
        return _error_response(422, ApplyErrorCode.CRITIC_VALIDATION_FAILED, "invalid request")
    issues = [
        ErrorIssue(
            loc=[str(part) for part in error.get("loc", ())],
            msg=str(error.get("msg", "invalid value")),
            type=str(error.get("type", "value_error")),
        )
        for error in exc.errors()
    ]
    return _error_response(
        422,
        ApplyErrorCode.CRITIC_VALIDATION_FAILED,
        "request validation failed",
        issues,
    )


async def http_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Map framework HTTP errors to the canonical envelope."""
    if not isinstance(exc, StarletteHTTPException):
        logger.error("api_http_handler_mismatch", error_type=type(exc).__name__)
        return _error_response(500, ApplyErrorCode.NETWORK_TIMEOUT, "internal server error")
    status_code = int(exc.status_code)
    error_code = (
        ApplyErrorCode.CRITIC_VALIDATION_FAILED
        if status_code < 500
        else ApplyErrorCode.NETWORK_TIMEOUT
    )
    detail = "not found" if status_code == 404 else "request failed"
    return _error_response(status_code, error_code, detail)


async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Return a generic 500 while logging only the exception type."""
    logger.error("api_unhandled_exception", error_type=type(exc).__name__)
    return _error_response(500, ApplyErrorCode.NETWORK_TIMEOUT, "internal server error")
