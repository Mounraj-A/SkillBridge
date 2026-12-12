from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationVersion,
    Rubric,
)


class QualificationRepository:
    """Data-access layer for versioned qualifications, NOS, criteria, and rubrics."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def list_qualifications(self, *, active_only: bool = False) -> list[Qualification]:
        stmt = select(Qualification).order_by(Qualification.id.asc())
        if active_only:
            stmt = stmt.where(
                Qualification.versions.any(QualificationVersion.is_active.is_(True))
            )
        stmt = stmt.options(selectinload(Qualification.versions))
        return list(self.db.scalars(stmt).unique().all())

    def list_qualifications_with_active_details(self) -> list[Qualification]:
        stmt = (
            select(Qualification)
            .where(Qualification.versions.any(QualificationVersion.is_active.is_(True)))
            .order_by(Qualification.id.asc())
            .options(
                selectinload(Qualification.versions).options(
                    selectinload(QualificationVersion.packs),
                    selectinload(QualificationVersion.nos_items).selectinload(
                        QualificationNOS.criteria
                    ),
                )
            )
        )
        return list(self.db.scalars(stmt).unique().all())

    def get_qualification_by_id(
        self, qualification_id: int, *, include_details: bool = True
    ) -> Qualification | None:
        stmt = select(Qualification).where(Qualification.id == qualification_id)
        if include_details:
            stmt = stmt.options(
                selectinload(Qualification.versions).options(
                    selectinload(QualificationVersion.packs),
                    selectinload(QualificationVersion.nos_items)
                    .selectinload(QualificationNOS.criteria)
                    .selectinload(PerformanceCriterion.rubric)
                    .selectinload(Rubric.levels),
                )
            )
        else:
            stmt = stmt.options(selectinload(Qualification.versions))
        return self.db.scalar(stmt)

    def get_qualification_for_update(self, qualification_id: int) -> Qualification | None:
        """Acquire a PostgreSQL row lock (SELECT ... FOR UPDATE) on a qualification."""
        stmt = (
            select(Qualification)
            .where(Qualification.id == qualification_id)
            .with_for_update()
        )
        return self.db.scalar(stmt)

    def get_qualification_by_code(self, code: str) -> Qualification | None:
        stmt = (
            select(Qualification)
            .where(Qualification.code == code)
            .options(selectinload(Qualification.versions))
        )
        return self.db.scalar(stmt)

    def get_version(
        self, version_id: int, qualification_id: int | None = None
    ) -> QualificationVersion | None:
        stmt = select(QualificationVersion).where(QualificationVersion.id == version_id)
        if qualification_id is not None:
            stmt = stmt.where(QualificationVersion.qualification_id == qualification_id)
        stmt = stmt.options(
            selectinload(QualificationVersion.qualification),
            selectinload(QualificationVersion.packs),
            selectinload(QualificationVersion.nos_items)
            .selectinload(QualificationNOS.criteria)
            .selectinload(PerformanceCriterion.rubric)
            .selectinload(Rubric.levels),
        )
        return self.db.scalar(stmt)

    def get_version_by_number(
        self, qualification_id: int, version: str
    ) -> QualificationVersion | None:
        stmt = select(QualificationVersion).where(
            QualificationVersion.qualification_id == qualification_id,
            QualificationVersion.version == version,
        )
        return self.db.scalar(stmt)

    def get_active_version(self, qualification_id: int) -> QualificationVersion | None:
        stmt = (
            select(QualificationVersion)
            .where(
                QualificationVersion.qualification_id == qualification_id,
                QualificationVersion.is_active.is_(True),
            )
            .options(
                selectinload(QualificationVersion.packs),
                selectinload(QualificationVersion.nos_items)
                .selectinload(QualificationNOS.criteria)
                .selectinload(PerformanceCriterion.rubric)
                .selectinload(Rubric.levels),
            )
        )
        return self.db.scalar(stmt)

    def add_qualification(self, qual: Qualification) -> Qualification:
        self.db.add(qual)
        self.db.flush()
        return qual

    def add_version(self, version: QualificationVersion) -> QualificationVersion:
        self.db.add(version)
        self.db.flush()
        return version
