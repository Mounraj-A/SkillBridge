from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.core.logging import get_trace_id

T = TypeVar("T")


class ErrorDetail(BaseModel):
    """Standard error payload inside the API response envelope."""

    code: str
    message: str
    details: Any = None


class Envelope(BaseModel, Generic[T]):
    """Standard SkillBridge API response envelope: {success, data, error, traceId}."""

    model_config = ConfigDict(populate_by_name=True)

    success: bool
    data: T | None = None
    error: ErrorDetail | None = None
    trace_id: str = Field(alias="traceId")


def success_response(data: Any = None, trace_id: str | None = None) -> dict[str, Any]:
    """Build a serialized success envelope dictionary."""
    return {
        "success": True,
        "data": data,
        "error": None,
        "traceId": trace_id or get_trace_id(),
    }


def error_response(
    code: str,
    message: str,
    details: Any = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """Build a serialized error envelope dictionary."""
    return {
        "success": False,
        "data": None,
        "error": {
            "code": code,
            "message": message,
            "details": details,
        },
        "traceId": trace_id or get_trace_id(),
    }
