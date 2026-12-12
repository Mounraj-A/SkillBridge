import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AppError
from app.core.responses import Envelope, success_response
from app.db.session import get_db

logger = logging.getLogger("skillbridge.health")

router = APIRouter(tags=["Health"])


class HealthStatus(BaseModel):
    """Health check payload."""

    status: str
    database: str
    environment: str


@router.get("/health", response_model=Envelope[HealthStatus])
def health_check(db: Annotated[Session, Depends(get_db)]) -> dict[str, object]:
    """Return service and database connectivity status inside the standard envelope."""
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error("Database health check failed", exc_info=exc)
        raise AppError(
            status_code=503,
            code="SERVICE_UNAVAILABLE",
            message="Database health check failed",
        ) from exc

    payload = HealthStatus(
        status="ok",
        database="ok",
        environment=settings.ENVIRONMENT,
    )
    return success_response(payload.model_dump())
