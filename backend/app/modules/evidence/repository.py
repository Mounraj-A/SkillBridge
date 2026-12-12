import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, and_, exists, func, select
from sqlalchemy.orm import Session, selectinload

from app.modules.assessments.models import AssessmentAssignment
from app.modules.evidence.models import (
    Evidence,
    EvidenceAccessLog,
    EvidenceComment,
    EvidenceRetentionSetting,
    EvidenceSegment,
    EvidenceVerification,
    UploadSession,
)
from app.modules.evidence.state_machine import (
    IGNORED_COMPLETENESS_STATUSES,
    USABLE_EVIDENCE_STATUSES,
)
from app.modules.qualifications.models import PerformanceCriterion, QualificationNOS


class EvidenceRepository:
    """Data-access layer for evidence items, upload sessions, and access logs."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_evidence_by_id(self, evidence_id: int) -> Evidence | None:
        stmt = (
            select(Evidence)
            .where(Evidence.id == evidence_id)
            .options(selectinload(Evidence.upload_session))
        )
        return self.db.scalar(stmt)

    def get_evidence_for_update(self, evidence_id: int) -> Evidence | None:
        stmt = (
            select(Evidence)
            .where(Evidence.id == evidence_id)
            .with_for_update(of=Evidence)
        )
        return self.db.scalar(stmt)

    def get_session_by_id(self, session_id: uuid.UUID) -> UploadSession | None:
        stmt = (
            select(UploadSession)
            .where(UploadSession.id == session_id)
            .options(selectinload(UploadSession.evidence))
        )
        return self.db.scalar(stmt)

    def get_session_for_update(self, session_id: uuid.UUID) -> UploadSession | None:
        stmt = (
            select(UploadSession)
            .where(UploadSession.id == session_id)
            .with_for_update(of=UploadSession)
        )
        return self.db.scalar(stmt)

    def get_assignment_active_totals(
        self,
        assignment_id: int,
        *,
        exclude_evidence_id: int | None = None,
    ) -> tuple[int, int]:
        """
        Return ``(item_count, total_bytes)`` across non-failed/non-rejected/
        non-superseded evidence for ``assignment_id``.
        """
        stmt = select(
            func.count(Evidence.id),
            func.coalesce(func.sum(Evidence.size_bytes), 0),
        ).where(
            Evidence.assignment_id == assignment_id,
            Evidence.status.notin_(("UPLOAD_FAILED", "REJECTED", "SUPERSEDED")),
        )
        if exclude_evidence_id is not None:
            stmt = stmt.where(Evidence.id != exclude_evidence_id)
        row = self.db.execute(stmt).one()
        return int(row[0] or 0), int(row[1] or 0)

    def find_same_worker_assignment_duplicate(
        self,
        *,
        assignment_id: int,
        worker_id: int,
        sha256: str,
        exclude_evidence_id: int | None = None,
        exclude_supersedes_id: int | None = None,
    ) -> Evidence | None:
        stmt = select(Evidence).where(
            Evidence.assignment_id == assignment_id,
            Evidence.worker_id == worker_id,
            Evidence.sha256 == sha256,
            Evidence.status.notin_(("UPLOAD_FAILED", "REJECTED", "SUPERSEDED")),
        )
        if exclude_evidence_id is not None:
            stmt = stmt.where(Evidence.id != exclude_evidence_id)
        if exclude_supersedes_id is not None:
            stmt = stmt.where(Evidence.id != exclude_supersedes_id)
        return self.db.scalar(stmt.limit(1))

    def find_cross_worker_duplicate(
        self,
        *,
        worker_id: int,
        sha256: str,
    ) -> Evidence | None:
        """Find any stored non-failed evidence with matching SHA-256 for a different worker."""
        stmt = (
            select(Evidence)
            .where(
                Evidence.worker_id != worker_id,
                Evidence.sha256 == sha256,
                Evidence.status.notin_(("UPLOADING", "UPLOAD_FAILED")),
            )
            .order_by(Evidence.id.asc())
            .limit(1)
        )
        return self.db.scalar(stmt)

    def list_by_assignment(self, assignment_id: int) -> list[Evidence]:
        stmt = (
            select(Evidence)
            .where(Evidence.assignment_id == assignment_id)
            .order_by(Evidence.id.asc())
        )
        return list(self.db.scalars(stmt).all())

    def list_by_assignment_paginated(
        self,
        assignment_id: int,
        *,
        criterion_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Evidence]:
        stmt = select(Evidence).where(Evidence.assignment_id == assignment_id)
        if criterion_id is not None:
            stmt = stmt.where(Evidence.criterion_id == criterion_id)
        stmt = (
            stmt.order_by(Evidence.created_at.desc(), Evidence.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())

    def list_expired_active_sessions_for_update(
        self, *, now: datetime, limit: int = 100
    ) -> list[UploadSession]:
        stmt = (
            select(UploadSession)
            .where(
                UploadSession.status == "ACTIVE",
                UploadSession.expires_at <= now,
            )
            .order_by(UploadSession.expires_at.asc())
            .limit(limit)
            .with_for_update(of=UploadSession, skip_locked=True)
        )
        return list(self.db.scalars(stmt).all())

    def list_access_logs(self, evidence_id: int) -> list[EvidenceAccessLog]:
        stmt = (
            select(EvidenceAccessLog)
            .where(EvidenceAccessLog.evidence_id == evidence_id)
            .order_by(EvidenceAccessLog.accessed_at.desc(), EvidenceAccessLog.id.desc())
        )
        return list(self.db.scalars(stmt).all())

    def list_processing_failures(
        self, *, limit: int = 100, offset: int = 0
    ) -> list[Evidence]:
        stmt = (
            select(Evidence)
            .where(Evidence.status == "PROCESSING_FAILED")
            .order_by(Evidence.created_at.desc(), Evidence.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())

    def add_evidence(self, row: Evidence) -> Evidence:
        self.db.add(row)
        self.db.flush()
        return row

    def add_session(self, row: UploadSession) -> UploadSession:
        self.db.add(row)
        self.db.flush()
        return row

    def add_access_log(self, row: EvidenceAccessLog) -> EvidenceAccessLog:
        self.db.add(row)
        self.db.flush()
        return row

    def get_latest_verification(self, evidence_id: int) -> EvidenceVerification | None:
        stmt = (
            select(EvidenceVerification)
            .where(EvidenceVerification.evidence_id == evidence_id)
            .order_by(EvidenceVerification.created_at.desc(), EvidenceVerification.id.desc())
            .limit(1)
        )
        return self.db.scalar(stmt)

    def list_verifications(self, evidence_id: int) -> list[EvidenceVerification]:
        stmt = (
            select(EvidenceVerification)
            .where(EvidenceVerification.evidence_id == evidence_id)
            .order_by(EvidenceVerification.created_at.desc(), EvidenceVerification.id.desc())
        )
        return list(self.db.scalars(stmt).all())

    def add_verification(self, row: EvidenceVerification) -> EvidenceVerification:
        self.db.add(row)
        self.db.flush()
        return row

    def list_segments(
        self, evidence_id: int, *, include_deleted: bool = False
    ) -> list[EvidenceSegment]:
        stmt = select(EvidenceSegment).where(EvidenceSegment.evidence_id == evidence_id)
        if not include_deleted:
            stmt = stmt.where(EvidenceSegment.deleted_at.is_(None))
        stmt = stmt.order_by(EvidenceSegment.start_sec.asc(), EvidenceSegment.id.asc())
        return list(self.db.scalars(stmt).all())

    def count_active_segments(self, evidence_id: int) -> int:
        stmt = select(func.count(EvidenceSegment.id)).where(
            EvidenceSegment.evidence_id == evidence_id,
            EvidenceSegment.deleted_at.is_(None),
        )
        return int(self.db.scalar(stmt) or 0)

    def get_segment_for_update(
        self, evidence_id: int, segment_id: int
    ) -> EvidenceSegment | None:
        stmt = (
            select(EvidenceSegment)
            .where(
                EvidenceSegment.id == segment_id,
                EvidenceSegment.evidence_id == evidence_id,
                EvidenceSegment.deleted_at.is_(None),
            )
            .with_for_update(of=EvidenceSegment)
        )
        return self.db.scalar(stmt)

    def add_segment(self, row: EvidenceSegment) -> EvidenceSegment:
        self.db.add(row)
        self.db.flush()
        return row

    def list_comments(self, evidence_id: int) -> list[EvidenceComment]:
        stmt = (
            select(EvidenceComment)
            .where(EvidenceComment.evidence_id == evidence_id)
            .order_by(EvidenceComment.created_at.asc(), EvidenceComment.id.asc())
        )
        return list(self.db.scalars(stmt).all())

    def count_comments(self, evidence_id: int) -> int:
        stmt = select(func.count(EvidenceComment.id)).where(
            EvidenceComment.evidence_id == evidence_id
        )
        return int(self.db.scalar(stmt) or 0)

    def add_comment(self, row: EvidenceComment) -> EvidenceComment:
        self.db.add(row)
        self.db.flush()
        return row

    def list_retention_settings(self) -> list[EvidenceRetentionSetting]:
        stmt = select(EvidenceRetentionSetting).order_by(
            EvidenceRetentionSetting.evidence_type.asc()
        )
        return list(self.db.scalars(stmt).all())

    def get_retention_setting_for_update(
        self, evidence_type: str
    ) -> EvidenceRetentionSetting | None:
        stmt = (
            select(EvidenceRetentionSetting)
            .where(EvidenceRetentionSetting.evidence_type == evidence_type)
            .with_for_update(of=EvidenceRetentionSetting)
        )
        return self.db.scalar(stmt)

    def list_admin_evidence(
        self,
        *,
        status: str | None = None,
        evidence_type: str | None = None,
        assignment_id: int | None = None,
        worker_id: int | None = None,
        assessor_id: int | None = None,
        possible_duplicate: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Evidence], int]:
        filters: list[ColumnElement[bool]] = []
        if status is not None:
            filters.append(Evidence.status == status)
        if evidence_type is not None:
            filters.append(Evidence.type == evidence_type)
        if assignment_id is not None:
            filters.append(Evidence.assignment_id == assignment_id)
        if worker_id is not None:
            filters.append(Evidence.worker_id == worker_id)
        if assessor_id is not None:
            filters.append(AssessmentAssignment.assessor_id == assessor_id)
        if possible_duplicate is True:
            filters.append(Evidence.duplicate_of.is_not(None))
        elif possible_duplicate is False:
            filters.append(Evidence.duplicate_of.is_(None))

        count_stmt = (
            select(func.count(Evidence.id))
            .join(AssessmentAssignment, Evidence.assignment_id == AssessmentAssignment.id)
            .where(*filters)
        )
        total = int(self.db.scalar(count_stmt) or 0)

        stmt = (
            select(Evidence)
            .join(AssessmentAssignment, Evidence.assignment_id == AssessmentAssignment.id)
            .where(*filters)
            .order_by(Evidence.created_at.desc(), Evidence.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all()), total

    def list_admin_rejected_missing_pairs(
        self,
        *,
        assignment_status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[tuple[AssessmentAssignment, PerformanceCriterion]], int]:
        """
        Return paginated ``(assignment, criterion)`` pairs where either usable evidence is
        missing OR rejected / additional-evidence-required items exist, evaluated per page.
        """
        usable_exists = exists().where(
            and_(
                Evidence.assignment_id == AssessmentAssignment.id,
                Evidence.criterion_id == PerformanceCriterion.id,
                Evidence.status.in_(tuple(USABLE_EVIDENCE_STATUSES)),
            )
        )
        rejected_exists = exists().where(
            and_(
                Evidence.assignment_id == AssessmentAssignment.id,
                Evidence.criterion_id == PerformanceCriterion.id,
                Evidence.status.in_(("REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED")),
            )
        )
        conditions: list[ColumnElement[bool]] = [~usable_exists | rejected_exists]
        if assignment_status is not None:
            conditions.append(AssessmentAssignment.status == assignment_status)
        else:
            conditions.append(AssessmentAssignment.status != "CANCELLED")

        base_from = (
            select(AssessmentAssignment.id)
            .join(
                QualificationNOS,
                QualificationNOS.version_id == AssessmentAssignment.qualification_version_id,
            )
            .join(PerformanceCriterion, PerformanceCriterion.nos_id == QualificationNOS.id)
            .where(*conditions)
        )
        total = int(
            self.db.scalar(select(func.count()).select_from(base_from.subquery())) or 0
        )

        rows_stmt = (
            select(AssessmentAssignment, PerformanceCriterion)
            .join(
                QualificationNOS,
                QualificationNOS.version_id == AssessmentAssignment.qualification_version_id,
            )
            .join(PerformanceCriterion, PerformanceCriterion.nos_id == QualificationNOS.id)
            .where(*conditions)
            .order_by(
                AssessmentAssignment.id.desc(),
                QualificationNOS.sort_order.asc(),
                PerformanceCriterion.sort_order.asc(),
                PerformanceCriterion.id.asc(),
            )
            .offset(offset)
            .limit(limit)
        )
        pairs = [(row[0], row[1]) for row in self.db.execute(rows_stmt).all()]
        return pairs, total


__all__ = ["EvidenceRepository", "IGNORED_COMPLETENESS_STATUSES"]
