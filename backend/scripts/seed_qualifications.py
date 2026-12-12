from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rbac import CurrentUser
from app.db.session import SessionLocal
from app.modules.qualifications.repository import QualificationRepository
from app.modules.qualifications.service import QualificationService
from app.modules.users.models import Role, User
from app.modules.workers.service import RequestContext
from app.workers.ai_tasks import run_qualification_embeddings_task


def _default_seed_path() -> Path:
    app_data = Path(__file__).resolve().parents[1] / "data" / "tailoring_illustrative.json"
    if app_data.exists():
        return app_data
    return Path(__file__).resolve().parents[2] / "data" / "tailoring_illustrative.json"


def _resolve_seed_actor(db: Session) -> CurrentUser:
    admin = db.scalar(
        select(User)
        .join(Role, User.role_id == Role.id)
        .where(Role.name == "ADMIN")
        .order_by(User.id.asc())
    )
    if admin is not None:
        return CurrentUser(
            id=admin.id,
            role="ADMIN",
            status=admin.status,
            language=admin.language,
            name=admin.name,
        )
    return CurrentUser(
        id=0,
        role="ADMIN",
        status="ACTIVE",
        language="en",
        name="Seed Script",
    )


def seed_illustrative_qualification(
    *,
    db: Session | None = None,
    seed_path: Path | None = None,
    embedder: Callable[[list[str]], list[list[float]]] | None = None,
) -> dict[str, object]:
    """
    Idempotently seed the illustrative tailoring qualification, compute 384-d embeddings,
    and activate version 1.0 (refused in production because is_illustrative=True).
    """
    if settings.ENVIRONMENT.strip().lower() == "production":
        raise RuntimeError(
            "seed_qualifications.py must NEVER run when ENVIRONMENT=production."
        )

    owns_session = db is None
    session = db or SessionLocal()
    resolved_path = seed_path or _default_seed_path()
    content = resolved_path.read_bytes()

    try:
        repo = QualificationRepository(session)
        existing_qual = repo.get_qualification_by_code("QP-ILLUSTRATIVE-001")
        if existing_qual is not None:
            existing_ver = repo.get_version_by_number(existing_qual.id, "1.0")
            if existing_ver is not None:
                return {
                    "created": False,
                    "qualification_id": existing_qual.id,
                    "version_id": existing_ver.id,
                    "status": existing_ver.status,
                    "embedding_status": existing_ver.embedding_status,
                }

        actor = _resolve_seed_actor(session)
        ctx = RequestContext(user=actor, ip="127.0.0.1", device="seed_qualifications.py")
        service = QualificationService(session, dispatcher=lambda _vid, _force: None)
        imported = service.import_qualification(
            ctx,
            filename=resolved_path.name,
            content=content,
            dry_run=False,
        )
        assert imported.version_id is not None

        run_qualification_embeddings_task(
            imported.version_id,
            force=False,
            db=session,
            embedder=embedder,
        )
        qual = repo.get_qualification_by_code("QP-ILLUSTRATIVE-001")
        assert qual is not None
        activated = service.activate_version(ctx, qual.id, imported.version_id)
        return {
            "created": True,
            "qualification_id": qual.id,
            "version_id": activated.id,
            "status": activated.status,
            "embedding_status": activated.embedding_status,
        }
    finally:
        if owns_session:
            session.close()


if __name__ == "__main__":
    result = seed_illustrative_qualification()
    print(f"Qualification seed result: {result}")
