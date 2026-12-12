import json
import logging

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    RateLimitError,
    UnauthorizedError,
)
from app.core.logging import JsonLogFormatter, trace_id_ctx
from app.main import create_app


class _SamplePayload(BaseModel):
    count: int


def _build_error_test_client() -> TestClient:
    application = create_app()
    router = APIRouter(prefix="/api/v1/_test-errors")

    @router.get("/400")
    def err_400() -> None:
        raise BadRequestError("Invalid input parameter")

    @router.get("/401")
    def err_401() -> None:
        raise UnauthorizedError("Missing token")

    @router.get("/403")
    def err_403() -> None:
        raise ForbiddenError("Insufficient permissions")

    @router.get("/404")
    def err_404() -> None:
        raise NotFoundError("Item not found")

    @router.get("/409")
    def err_409() -> None:
        raise ConflictError("Version mismatch")

    @router.post("/422")
    def err_422(payload: _SamplePayload) -> dict[str, int]:
        return {"count": payload.count}

    @router.get("/429")
    def err_429() -> None:
        raise RateLimitError("Slow down")

    @router.get("/500")
    def err_500() -> None:
        raise RuntimeError("boom")

    application.include_router(router)
    return TestClient(application, raise_server_exceptions=False)


@pytest.mark.parametrize(
    ("path", "expected_status", "expected_code"),
    [
        ("/api/v1/_test-errors/400", 400, "BAD_REQUEST"),
        ("/api/v1/_test-errors/401", 401, "UNAUTHORIZED"),
        ("/api/v1/_test-errors/403", 403, "FORBIDDEN"),
        ("/api/v1/_test-errors/404", 404, "NOT_FOUND"),
        ("/api/v1/_test-errors/409", 409, "CONFLICT"),
        ("/api/v1/_test-errors/429", 429, "RATE_LIMITED"),
        ("/api/v1/_test-errors/500", 500, "INTERNAL_SERVER_ERROR"),
    ],
)
def test_global_exception_handlers_return_standard_envelope(
    path: str, expected_status: int, expected_code: str
) -> None:
    client = _build_error_test_client()
    response = client.get(path, headers={"X-Trace-ID": "trace-err-1"})

    assert response.status_code == expected_status
    body = response.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["traceId"] == "trace-err-1"
    assert body["error"]["code"] == expected_code
    assert isinstance(body["error"]["message"], str)


def test_validation_error_422_envelope() -> None:
    client = _build_error_test_client()
    response = client.post(
        "/api/v1/_test-errors/422",
        json={"count": "not-an-int"},
        headers={"X-Trace-ID": "trace-422"},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["traceId"] == "trace-422"
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(body["error"]["details"], list)


def test_unknown_route_404_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["traceId"]


def test_structured_json_log_formatter_includes_trace_id() -> None:
    formatter = JsonLogFormatter()
    token = trace_id_ctx.set("trace-log-99")
    try:
        record = logging.LogRecord(
            name="skillbridge.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Test structured log",
            args=(),
            exc_info=None,
        )
        formatted = formatter.format(record)
    finally:
        trace_id_ctx.reset(token)

    parsed = json.loads(formatted)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "skillbridge.test"
    assert parsed["message"] == "Test structured log"
    assert parsed["traceId"] == "trace-log-99"
    assert "timestamp" in parsed
