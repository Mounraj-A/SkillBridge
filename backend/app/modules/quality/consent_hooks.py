"""Consent-revocation isolation hook for P20 reviewer assignments."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.assessments.models import AssessmentAssignment
from app.modules.audit.service import AuditService
from app.modules.quality.models import ReviewerAssignment
from app.modules.workers.models import WorkerProfile


def handle_worker_consent_revoked(
    db: Session,
    *,
    worker_user_id: int,
    consent_type: str,
    actor_id: int,
    ip: str | None = None,
    device: str | None = None,
) -> dict[str, Any]:
    """
    When a worker revokes RESEARCH or MEDIA consent:
    - Unsubmitted active reviewer assignments (ASSIGNED / IN_PROGRESS) are immediately VOIDED.
    - Previously SUBMITTED reviewer assignments are flagged EXCLUDED (recording exact
      `excluded_at` date so published analytics can report exclusion counts & dates cleanly).
    Note: Current RESEARCH consent text authorizes anonymised statistics only while active
    and does not permit retaining withdrawn records inside study metrics.
    """
    if consent_type not in {"RESEARCH", "MEDIA"}:
        return {"voided_count": 0, "excluded_count": 0}

    profile = db.scalar(select(WorkerProfile).where(WorkerProfile.user_id == worker_user_id))
    if profile is None:
        return {"voided_count": 0, "excluded_count": 0}

    rows = list(
        db.scalars(
            select(ReviewerAssignment)
            .join(
                AssessmentAssignment,
                ReviewerAssignment.assignment_id == AssessmentAssignment.id,
            )
            .where(
                AssessmentAssignment.worker_id == profile.id,
                ReviewerAssignment.status.in_(("ASSIGNED", "IN_PROGRESS", "SUBMITTED")),
            )
            .with_for_update()
        ).all()
    )
    if not rows:
        return {"voided_count": 0, "excluded_count": 0}

    now = datetime.now(UTC)
    voided = 0
    excluded = 0
    reason = f"{consent_type}_CONSENT_REVOKED"
    for ra in rows:
        if ra.status in {"ASSIGNED", "IN_PROGRESS"}:
            ra.status = "VOIDED"
            ra.void_reason = reason
            ra.updated_at = now
            voided += 1
        elif ra.status == "SUBMITTED":
            ra.status = "EXCLUDED"
            ra.void_reason = reason
            ra.excluded_at = now
            ra.updated_at = now
            excluded += 1

    AuditService(db).log(
        actor_id=actor_id,
        action="QUALITY_REVIEWS_REVOKED_ON_CONSENT",
        entity="worker_profile",
        entity_id=profile.id,
        new={
            "consent_type": consent_type,
            "voided_count": voided,
            "excluded_count": excluded,
        },
        ip=ip,
        device=device,
    )
    return {"voided_count": voided, "excluded_count": excluded}
