from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token
from app.db.session import get_db
from app.modules.users.models import User

RoleName = Literal["WORKER", "ASSESSOR", "ADMIN", "AWARDING_REVIEWER"]
VALID_ROLES: tuple[RoleName, ...] = (
    "WORKER",
    "ASSESSOR",
    "ADMIN",
    "AWARDING_REVIEWER",
)

_BEARER_SCHEME = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class CurrentUser:
    """Authenticated user context injected into route handlers."""

    id: int
    role: str
    status: str
    language: str
    name: str


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER_SCHEME)],
    db: Annotated[Session, Depends(get_db)],
) -> CurrentUser:
    """Authenticate request strictly via Bearer JWT access token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Authentication required")

    claims = decode_access_token(credentials.credentials)
    try:
        user_id = int(claims.sub)
    except ValueError as exc:
        raise UnauthorizedError("Invalid access token subject") from exc

    user = db.scalar(select(User).where(User.id == user_id))
    if user is None or user.status != "ACTIVE":
        raise UnauthorizedError("User not found or inactive")

    if user.role != claims.role:
        raise UnauthorizedError("Access token role mismatch")

    return CurrentUser(
        id=user.id,
        role=user.role,
        status=user.status,
        language=user.language,
        name=user.name,
    )


def require_roles(*allowed_roles: str) -> Callable[[CurrentUser], CurrentUser]:
    """Enforce role-based access in the backend dependency layer."""

    def _dependency(
        current_user: Annotated[CurrentUser, Depends(get_current_user)],
    ) -> CurrentUser:
        if current_user.role not in allowed_roles:
            raise ForbiddenError("You do not have permission to perform this action")
        return current_user

    return _dependency


def is_assessor_assigned_to_worker(
    db: Session,
    *,
    assessor_user_id: int,
    worker_id: int,
) -> bool:
    """
    Return True when the assessor has an open (non-cancelled, non-terminal) assignment
    for this worker, OR a completed (APPROVED/REJECTED) assignment within the
    configured read-only post-completion window (default 30 days).
    """
    from app.modules.assessments.models import AssessmentAssignment
    from app.modules.assessors.models import AssessorProfile

    cutoff = datetime.now(UTC) - timedelta(days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS)
    stmt = (
        select(AssessmentAssignment.id)
        .join(AssessorProfile, AssessmentAssignment.assessor_id == AssessorProfile.id)
        .where(
            AssessorProfile.user_id == assessor_user_id,
            AssessmentAssignment.worker_id == worker_id,
            or_(
                AssessmentAssignment.status.notin_(("CANCELLED", "APPROVED", "REJECTED")),
                and_(
                    AssessmentAssignment.status.in_(("APPROVED", "REJECTED")),
                    AssessmentAssignment.updated_at >= cutoff,
                ),
            ),
        )
        .limit(1)
    )
    return db.scalar(stmt) is not None


def ensure_worker_access(
    db: Session,
    *,
    actor: CurrentUser,
    worker_user_id: int,
    worker_id: int,
    is_write: bool = False,
) -> None:
    """
    Enforce worker self-only access, read-only assigned-assessor access, or admin access.

    Assessors are strictly denied write operations (`is_write=True`).
    """
    if actor.role == "WORKER":
        if worker_user_id != actor.id:
            raise ForbiddenError("Workers can only access their own data")
        return
    if actor.role == "ASSESSOR":
        if is_write:
            raise ForbiddenError("Assessors cannot modify worker-owned records")
        if not is_assessor_assigned_to_worker(
            db,
            assessor_user_id=actor.id,
            worker_id=worker_id,
        ):
            raise ForbiddenError("Assessor is not assigned to this worker")
        return
    if actor.role == "ADMIN":
        return
    raise ForbiddenError("Access denied")
