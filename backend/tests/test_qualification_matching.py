from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import encode_normalized_texts
from app.core.config import settings
from app.core.rate_limit import get_redis_client
from app.core.security import create_access_token
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.qualifications.matching.models import (
    QualificationMatch,
    WorkerQualificationChoice,
)
from app.modules.qualifications.models import Qualification, QualificationVersion
from app.modules.qualifications.repository import QualificationRepository
from app.modules.qualifications.router import get_skill_embedder_dep
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile, WorkerSkill
from scripts.seed_qualifications import seed_illustrative_qualification


def _resolve_data_file(*parts: str) -> Path:
    app_data = Path(__file__).resolve().parents[1] / "data" / Path(*parts)
    if app_data.exists():
        return app_data
    return Path(__file__).resolve().parents[2] / "data" / Path(*parts)


_TAILORING_SEED = _resolve_data_file("tailoring_illustrative.json")


def _create_user(db: Session, *, name: str, role: str, mobile: str) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language="en",
        mobile=mobile,
        otp_verified=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-matching"}


def _grant_ai_consent(db: Session, user_id: int) -> None:
    db.add(Consent(user_id=user_id, consent_type="AI", version="1.0", granted=True))
    db.commit()


def _create_worker_with_skills(
    db: Session,
    *,
    name: str,
    mobile: str,
    trade: str | None,
    skills: list[tuple[str, str]],
) -> tuple[User, WorkerProfile]:
    user = _create_user(db, name=name, role="WORKER", mobile=mobile)
    profile = WorkerProfile(user_id=user.id, trade=trade, preferred_language="en")
    db.add(profile)
    db.flush()
    for skill_name, status in skills:
        db.add(
            WorkerSkill(
                worker_id=profile.id,
                skill_name=skill_name,
                source="MANUAL",
                confidence=None,
                status=status,
            )
        )
    db.commit()
    db.refresh(profile)
    return user, profile


def _seed_tailoring_with_real_sbert(db: Session) -> tuple[Qualification, QualificationVersion]:
    seed_illustrative_qualification(
        db=db,
        seed_path=_TAILORING_SEED,
        embedder=encode_normalized_texts,
    )
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    ver = qual.versions[0]
    return qual, ver


def test_matching_uses_confirmed_skills_calibration_consent_and_no_eligible_wording(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9300000001")
    _ = admin
    _seed_tailoring_with_real_sbert(db_session)

    # Worker 1: tailoring skills (only some CONFIRMED, plus DECLARED/REMOVED distractor)
    tailor_user, tailor_profile = _create_worker_with_skills(
        db_session,
        name="Lakshmi (ILLUSTRATIVE)",
        mobile="9300000002",
        trade="Tailoring",
        skills=[
            ("Fabric measurement", "CONFIRMED"),
            ("Basic stitching", "CONFIRMED"),
            ("Sewing machine operation", "CONFIRMED"),
            ("Pipe fitting", "DECLARED"),  # Must NOT be included
            ("Truck driving", "REMOVED"),  # Must NOT be included
        ],
    )

    # 1. AI consent missing -> 403 CONSENT_REQUIRED
    no_consent_res = client.post("/api/v1/qualifications/match", headers=_headers(tailor_user))
    assert no_consent_res.status_code == 403
    assert no_consent_res.json()["error"]["code"] == "CONSENT_REQUIRED"
    assert "AI" in no_consent_res.json()["error"]["message"]

    _grant_ai_consent(db_session, tailor_user.id)

    # 2. Match tailoring worker -> STRONG or PARTIAL on QP-ILLUSTRATIVE-001
    res = client.post("/api/v1/qualifications/match", headers=_headers(tailor_user))
    assert res.status_code == 200
    body_text = res.text.lower()
    for banned in ("eligible", "approved", "qualified"):
        assert banned not in body_text

    data = res.json()["data"]
    assert data["reused_cached_run"] is False
    assert data["no_strong_match"] is False
    assert len(data["suggestions"]) == 1
    top = data["suggestions"][0]
    assert top["qualification_code"] == "QP-ILLUSTRATIVE-001"
    assert top["band"] in {"STRONG", "PARTIAL"}
    assert top["score"] >= settings.MATCH_BAND_PARTIAL_MIN
    assert len(top["matched_nos"]) >= 3
    assert top["is_illustrative"] is True
    assert "CONFIRMED" not in top["explanation"]
    # Only the 3 CONFIRMED skills were included
    assert len(top["input_skill_ids"]) == 3

    # 3. Calling match again without changes reuses latest run unless force=true
    cached_res = client.post("/api/v1/qualifications/match", headers=_headers(tailor_user))
    assert cached_res.status_code == 200
    assert cached_res.json()["data"]["reused_cached_run"] is True

    # Calling with force=true inserts a fresh run while keeping historical rows
    rerun_res = client.post(
        "/api/v1/qualifications/match?force=true", headers=_headers(tailor_user)
    )
    assert rerun_res.status_code == 200
    assert rerun_res.json()["data"]["reused_cached_run"] is False
    assert rerun_res.json()["data"]["run_id"] != data["run_id"]

    db_session.expire_all()
    all_runs = list(
        db_session.scalars(
            select(QualificationMatch).where(
                QualificationMatch.worker_id == tailor_profile.id
            )
        ).all()
    )
    assert len(all_runs) == 2

    # 4. Plumbing worker does NOT get a strong or partial tailoring match
    plumber_user, _ = _create_worker_with_skills(
        db_session,
        name="Plumber (ILLUSTRATIVE)",
        mobile="9300000003",
        trade="Plumbing",
        skills=[("Pipe fitting", "CONFIRMED"), ("PVC plumbing repair", "CONFIRMED")],
    )
    _grant_ai_consent(db_session, plumber_user.id)
    plumb_res = client.post("/api/v1/qualifications/match", headers=_headers(plumber_user))
    assert plumb_res.status_code == 200
    plumb_data = plumb_res.json()["data"]
    assert plumb_data["no_strong_match"] is True
    assert plumb_data["suggestions"][0]["band"] == "WEAK"


def test_matching_empty_confirmed_exclusions_model_mismatch_and_rate_limit(
    client: TestClient, db_session: Session
) -> None:
    qual, ver = _seed_tailoring_with_real_sbert(db_session)

    # Worker with ONLY DECLARED skills gets clear prompt to confirm skills first
    declared_only_user, _ = _create_worker_with_skills(
        db_session,
        name="Declared Only",
        mobile="9300000010",
        trade=None,
        skills=[("Fabric measurement", "DECLARED")],
    )
    _grant_ai_consent(db_session, declared_only_user.id)
    empty_res = client.post(
        "/api/v1/qualifications/match", headers=_headers(declared_only_user)
    )
    assert empty_res.status_code == 400
    assert "confirm" in empty_res.json()["error"]["message"].lower()

    # Add a second DRAFT version and confirm DRAFT is ignored during matching
    draft_ver = QualificationVersion(
        qualification_id=qual.id,
        version="2.0",
        status="DRAFT",
        is_active=False,
        embedding_status="DONE",
        embedding_model=settings.SBERT_MODEL_NAME,
    )
    db_session.add(draft_ver)
    db_session.commit()

    worker_user, _ = _create_worker_with_skills(
        db_session,
        name="Confirmed Worker",
        mobile="9300000011",
        trade="Tailor",
        skills=[("Fabric measurement", "CONFIRMED")],
    )
    _grant_ai_consent(db_session, worker_user.id)

    client.app.dependency_overrides[get_skill_embedder_dep] = lambda: encode_normalized_texts  # type: ignore[attr-defined]
    try:
        # 1. Only ACTIVE + DONE versions matched (DRAFT 2.0 ignored)
        ok_res = client.post("/api/v1/qualifications/match", headers=_headers(worker_user))
        assert ok_res.status_code == 200
        assert len(ok_res.json()["data"]["suggestions"]) == 1
        assert ok_res.json()["data"]["suggestions"][0]["version"] == "1.0"

        # 2. Mismatched embedding_model on active version refuses matching cleanly
        ver.embedding_model = "some-other-incompatible-model"
        db_session.commit()
        mismatch_res = client.post(
            "/api/v1/qualifications/match?force=true", headers=_headers(worker_user)
        )
        assert mismatch_res.status_code == 409
        assert "model" in mismatch_res.json()["error"]["message"].lower()

        # 3. Non-DONE active version excluded -> no ready versions message
        ver.embedding_model = settings.SBERT_MODEL_NAME
        ver.embedding_status = "PENDING"
        db_session.commit()
        no_ready_res = client.post(
            "/api/v1/qualifications/match?force=true", headers=_headers(worker_user)
        )
        assert no_ready_res.status_code == 200
        assert no_ready_res.json()["data"]["no_strong_match"] is True
        assert no_ready_res.json()["data"]["suggestions"] == []

        # 4. Per-user rate limit triggers 429
        ver.embedding_status = "DONE"
        db_session.commit()
        get_redis_client().delete(f"ratelimit:match:{worker_user.id}")
        with patch.object(settings, "MATCH_RATE_LIMIT_PER_MINUTE", 1):
            first = client.post("/api/v1/qualifications/match", headers=_headers(worker_user))
            assert first.status_code == 200
            second = client.post("/api/v1/qualifications/match", headers=_headers(worker_user))
            assert second.status_code == 429
    finally:
        client.app.dependency_overrides.pop(get_skill_embedder_dep, None)  # type: ignore[attr-defined]


def test_choice_review_change_retire_and_access_controls(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9300000020")
    assessor = _create_user(db_session, name="Assessor", role="ASSESSOR", mobile="9300000021")
    qual, ver = _seed_tailoring_with_real_sbert(db_session)

    w1, p1 = _create_worker_with_skills(
        db_session,
        name="Worker 1",
        mobile="9300000022",
        trade="Tailoring",
        skills=[("Fabric measurement", "CONFIRMED"), ("Basic stitching", "CONFIRMED")],
    )
    w2, _p2 = _create_worker_with_skills(
        db_session,
        name="Worker 2",
        mobile="9300000023",
        trade="Tailoring",
        skills=[("Fabric measurement", "CONFIRMED")],
    )
    _grant_ai_consent(db_session, w1.id)

    match_res = client.post("/api/v1/qualifications/match", headers=_headers(w1))
    assert match_res.status_code == 200
    suggestion = match_res.json()["data"]["suggestions"][0]

    # Worker 2 cannot read Worker 1's matches (403)
    w2_forbidden = client.get(
        f"/api/v1/qualifications/match/latest?worker_id={p1.id}",
        headers=_headers(w2),
    )
    assert w2_forbidden.status_code == 403

    # Assessor without assignment is denied by default (403)
    assessor_forbidden = client.get(
        f"/api/v1/qualifications/match/latest?worker_id={p1.id}",
        headers=_headers(assessor),
    )
    assert assessor_forbidden.status_code == 403

    # Admin can read Worker 1's matches
    admin_ok = client.get(
        f"/api/v1/qualifications/match/latest?worker_id={p1.id}",
        headers=_headers(admin),
    )
    assert admin_ok.status_code == 200
    assert len(admin_ok.json()["data"]["suggestions"]) == 1

    # Choose -> Request Review -> Change resets back to CHOSEN
    choose_res = client.post(
        "/api/v1/workers/me/qualification-choice",
        headers=_headers(w1),
        json={
            "qualification_version_id": ver.id,
            "match_id": suggestion["id"],
            "note": "Primary tailoring experience",
        },
    )
    assert choose_res.status_code == 200
    assert choose_res.json()["data"]["status"] == "CHOSEN"
    assert "eligible" not in choose_res.text.lower()

    rev_res = client.post(
        "/api/v1/workers/me/qualification-choice/request-review",
        headers=_headers(w1),
        json={"note": "Ready for assessor review"},
    )
    assert rev_res.status_code == 200
    assert rev_res.json()["data"]["status"] == "REVIEW_REQUESTED"

    # Changing choice after REVIEW_REQUESTED resets status to CHOSEN and keeps single row
    change_res = client.post(
        "/api/v1/workers/me/qualification-choice",
        headers=_headers(w1),
        json={"qualification_version_id": ver.id, "note": "Updated note"},
    )
    assert change_res.status_code == 200
    assert change_res.json()["data"]["status"] == "CHOSEN"
    choices = list(
        db_session.scalars(
            select(WorkerQualificationChoice).where(
                WorkerQualificationChoice.worker_id == p1.id
            )
        ).all()
    )
    assert len(choices) == 1

    # Retiring chosen version exposes chosen_version_is_active=False and blocks request-review
    client.post(
        f"/api/v1/qualifications/{qual.id}/versions/{ver.id}/retire",
        headers=_headers(admin),
    )
    get_choice = client.get("/api/v1/workers/me/qualification-choice", headers=_headers(w1))
    assert get_choice.status_code == 200
    assert get_choice.json()["data"]["chosen_version_is_active"] is False

    blocked_review = client.post(
        "/api/v1/workers/me/qualification-choice/request-review",
        headers=_headers(w1),
    )
    assert blocked_review.status_code == 409

    actions = set(db_session.scalars(select(AuditLog.action)).all())
    assert {
        "QUALIFICATION_MATCH_RUN",
        "QUALIFICATION_CHOICE_SELECTED",
        "QUALIFICATION_REVIEW_REQUESTED",
        "QUALIFICATION_CHOICE_CHANGED",
    }.issubset(actions)
    assert AuditService(db_session).verify_chain().is_valid is True
