import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_trace_id
from app.core.responses import error_response

logger = logging.getLogger("skillbridge.exceptions")

_STATUS_TO_CODE: dict[int, str] = {
    status.HTTP_400_BAD_REQUEST: "BAD_REQUEST",
    status.HTTP_401_UNAUTHORIZED: "UNAUTHORIZED",
    status.HTTP_403_FORBIDDEN: "FORBIDDEN",
    status.HTTP_404_NOT_FOUND: "NOT_FOUND",
    status.HTTP_409_CONFLICT: "CONFLICT",
    status.HTTP_410_GONE: "GONE",
    status.HTTP_413_REQUEST_ENTITY_TOO_LARGE: "PAYLOAD_TOO_LARGE",
    status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: "UNSUPPORTED_MEDIA_TYPE",
    status.HTTP_422_UNPROCESSABLE_ENTITY: "VALIDATION_ERROR",
    status.HTTP_429_TOO_MANY_REQUESTS: "RATE_LIMITED",
    status.HTTP_500_INTERNAL_SERVER_ERROR: "INTERNAL_SERVER_ERROR",
    status.HTTP_503_SERVICE_UNAVAILABLE: "SERVICE_UNAVAILABLE",
}


class AppError(Exception):
    """Base domain exception mapped to the standard SkillBridge error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


class BadRequestError(AppError):
    def __init__(self, message: str = "Bad request", details: Any = None) -> None:
        super().__init__(status.HTTP_400_BAD_REQUEST, "BAD_REQUEST", message, details)


class UnauthorizedError(AppError):
    def __init__(self, message: str = "Authentication required", details: Any = None) -> None:
        super().__init__(status.HTTP_401_UNAUTHORIZED, "UNAUTHORIZED", message, details)


class ForbiddenError(AppError):
    def __init__(self, message: str = "Access forbidden", details: Any = None) -> None:
        super().__init__(status.HTTP_403_FORBIDDEN, "FORBIDDEN", message, details)


class ConsentRequiredError(AppError):
    """403 error returned when required user consent is missing or revoked."""

    def __init__(
        self,
        message: str = "Required consent is missing",
        details: Any = None,
    ) -> None:
        super().__init__(
            status.HTTP_403_FORBIDDEN,
            "CONSENT_REQUIRED",
            message,
            details,
        )


class NotFoundError(AppError):
    def __init__(self, message: str = "Resource not found", details: Any = None) -> None:
        super().__init__(status.HTTP_404_NOT_FOUND, "NOT_FOUND", message, details)


class ConflictError(AppError):
    def __init__(self, message: str = "Conflict detected", details: Any = None) -> None:
        super().__init__(status.HTTP_409_CONFLICT, "CONFLICT", message, details)


class PayloadTooLargeError(AppError):
    def __init__(self, message: str = "File too large", details: Any = None) -> None:
        super().__init__(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            "PAYLOAD_TOO_LARGE",
            message,
            details,
        )


class UnsupportedMediaTypeError(AppError):
    def __init__(self, message: str = "Unsupported media type", details: Any = None) -> None:
        super().__init__(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "UNSUPPORTED_MEDIA_TYPE",
            message,
            details,
        )


class RateLimitError(AppError):
    def __init__(self, message: str = "Too many requests", details: Any = None) -> None:
        super().__init__(status.HTTP_429_TOO_MANY_REQUESTS, "RATE_LIMITED", message, details)


def _trace_id_for(request: Request) -> str:
    state_trace = getattr(request.state, "trace_id", None)
    return str(state_trace) if state_trace else get_trace_id()


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global exception handlers returning the standard error envelope."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        trace_id = _trace_id_for(request)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_response(
                code=exc.code,
                message=exc.message,
                details=exc.details,
                trace_id=trace_id,
            ),
            headers={"X-Trace-ID": trace_id},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        trace_id = _trace_id_for(request)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=error_response(
                code="VALIDATION_ERROR",
                message="Request validation failed",
                details=jsonable_encoder(exc.errors()),
                trace_id=trace_id,
            ),
            headers={"X-Trace-ID": trace_id},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        trace_id = _trace_id_for(request)
        code = _STATUS_TO_CODE.get(exc.status_code, f"HTTP_{exc.status_code}")
        message = str(exc.detail) if exc.detail else code
        return JSONResponse(
            status_code=exc.status_code,
            content=error_response(
                code=code,
                message=message,
                trace_id=trace_id,
            ),
            headers={"X-Trace-ID": trace_id},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        trace_id = _trace_id_for(request)
        logger.exception(
            "Unhandled server exception",
            exc_info=exc,
            extra={"path": request.url.path, "method": request.method},
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=error_response(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected internal error occurred.",
                trace_id=trace_id,
            ),
            headers={"X-Trace-ID": trace_id},
        )
