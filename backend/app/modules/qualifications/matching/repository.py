from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.modules.qualifications.matching.models import (
    QualificationMatch,
    WorkerQualificationChoice,
)
from app.modules.qualifications.models import (
    PerformanceCriterion,
    QualificationNOS,
    QualificationVersion,
)


class MatchingRepository:
    """Data-access layer for pgvector criterion similarity, match runs, and worker choices."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def list_active_ready_versions(self) -> list[QualificationVersion]:
        """Return ACTIVE qualification versions with DONE embeddings."""
        stmt = (
            select(QualificationVersion)
            .where(
                QualificationVersion.is_active.is_(True),
                QualificationVersion.status == "ACTIVE",
                QualificationVersion.embedding_status == "DONE",
            )
            .order_by(QualificationVersion.id.asc())
            .options(
                selectinload(QualificationVersion.qualification),
                selectinload(QualificationVersion.nos_items).selectinload(
                    QualificationNOS.criteria
                ),
            )
        )
        return list(self.db.scalars(stmt).unique().all())

    def query_version_criterion_similarities(
        self,
        *,
        version_id: int,
        skill_vector: list[float],
    ) -> list[tuple[int, str, float]]:
        """
        Compute pgvector cosine similarity (1 - cosine_distance) between one skill vector
        and all embedded criteria in a qualification version.

        Returns rows of (nos_id, criterion_code, raw_cosine_similarity).
        """
        cosine_sim = (1.0 - PerformanceCriterion.embedding.cosine_distance(skill_vector)).label(
            "cosine_sim"
        )
        stmt = (
            select(
                QualificationNOS.id,
                PerformanceCriterion.criterion_code,
                cosine_sim,
            )
            .join(QualificationNOS, PerformanceCriterion.nos_id == QualificationNOS.id)
            .where(
                QualificationNOS.version_id == version_id,
                PerformanceCriterion.embedding.is_not(None),
            )
        )
        rows = self.db.execute(stmt).all()
        return [(int(r[0]), str(r[1]), float(r[2])) for r in rows]

    def add_matches(self, matches: list[QualificationMatch]) -> None:
        self.db.add_all(matches)
        self.db.flush()

    def get_match_by_id(self, match_id: int, worker_id: int) -> QualificationMatch | None:
        stmt = select(QualificationMatch).where(
            QualificationMatch.id == match_id,
            QualificationMatch.worker_id == worker_id,
        )
        return self.db.scalar(stmt)

    def get_latest_run_matches(self, worker_id: int) -> list[QualificationMatch]:
        latest = self.db.scalar(
            select(QualificationMatch)
            .where(QualificationMatch.worker_id == worker_id)
            .order_by(QualificationMatch.created_at.desc(), QualificationMatch.id.desc())
            .limit(1)
        )
        if latest is None:
            return []
        stmt = (
            select(QualificationMatch)
            .where(
                QualificationMatch.worker_id == worker_id,
                QualificationMatch.run_id == latest.run_id,
            )
            .order_by(QualificationMatch.score.desc(), QualificationMatch.id.asc())
            .options(
                selectinload(QualificationMatch.qualification_version).selectinload(
                    QualificationVersion.qualification
                )
            )
        )
        return list(self.db.scalars(stmt).all())

    def get_choice_by_worker_id(self, worker_id: int) -> WorkerQualificationChoice | None:
        stmt = (
            select(WorkerQualificationChoice)
            .where(WorkerQualificationChoice.worker_id == worker_id)
            .options(
                selectinload(WorkerQualificationChoice.qualification_version).selectinload(
                    QualificationVersion.qualification
                )
            )
        )
        return self.db.scalar(stmt)

    def add_choice(self, choice: WorkerQualificationChoice) -> WorkerQualificationChoice:
        self.db.add(choice)
        self.db.flush()
        return choice
