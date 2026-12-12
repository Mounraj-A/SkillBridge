"""Backend tests for P21 minimal offline assessment package endpoint & ETag check."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentTask,
    AssessorObservation,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.users.models import Role, User
from app.modules.workers.models import Consent, WorkerDocument, WorkerProfile


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p21"}


def _ensure_role(db: Session, name: str) -> Role:
    r = db.scalar(select(Role).where(Role.name == name))
    if r is None:
        r = Role(name=name, description=f"{name} role")
        db.add(r)
        db.flush()
    return r


def _make_user(
    db: Session,
    *,
    name: str,
    role: str,
    email: str | None = None,
    mobile: str | None = None,
) -> User:
    r = _ensure_role(db, role)
    u = User(
        name=name,
        email=email or f"{uuid.uuid4().hex[:8]}@t.local",
        mobile=mobile,
        role_id=r.id,
        status="ACTIVE",
        language="en",
        otp_verified=True,
    )
    db.add(u)
    db.flush()
    return u


def _setup_offline_fixture(
    db: Session, *, status: str = "SCHEDULED"
) -> dict[str, object]:
    admin = _make_user(db, name="Admin One", role="ADMIN")
    a_user = _make_user(db, name="Assigned Assessor", role="ASSESSOR")
    a_prof = AssessorProfile(
        user_id=a_user.id,
        trade_specialisations=["Tailoring"],
        active=True,
    )
    other_a_user = _make_user(db, name="Other Assessor", role="ASSESSOR")
    other_a_prof = AssessorProfile(
        user_id=other_a_user.id,
        trade_specialisations=["Tailoring"],
        active=True,
    )
    db.add_all([a_prof, other_a_prof])
    db.flush()

    w_user = _make_user(
        db,
        name="Lakshmi Devi",
        role="WORKER",
        email=f"lakshmi.private.{uuid.uuid4().hex[:6]}@secret.local",
        mobile=f"987{uuid.uuid4().int % 10_000_000:07d}",
    )
    w_prof = WorkerProfile(
        user_id=w_user.id,
        trade="Tailoring",
        years_experience=8.0,
        location="Coimbatore",
        dob=datetime(1992, 5, 14, tzinfo=UTC).date(),
        gender="FEMALE",
        preferred_language="ta",
    )
    db.add(w_prof)
    db.flush()

    # Worker sensitive document & consent (must NEVER leak in offline package)
    db.add(
        WorkerDocument(
            worker_id=w_prof.id,
            doc_type="EXPERIENCE_LETTER",
            storage_key=f"worker-docs/secret-key-{uuid.uuid4().hex[:6]}.pdf",
            original_filename="private_letter.pdf",
            mime_type="application/pdf",
            size_bytes=1234,
            sha256="c" * 64,
        )
    )
    db.add(
        Consent(
            user_id=w_user.id,
            consent_type="MEDIA",
            version="v1",
            granted=True,
        )
    )

    qual = Qualification(
        code=f"QP-OFF-{uuid.uuid4().hex[:6]}",
        title="Tailor Offline QP",
        nsqf_level=4,
        sector="Apparel",
        status="ACTIVE",
        is_illustrative=False,
    )
    db.add(qual)
    db.flush()
    qv = QualificationVersion(
        qualification_id=qual.id,
        version="v2",
        status="ACTIVE",
        is_active=True,
        effective_from=datetime.now(UTC) - timedelta(days=10),
        embedding_status="DONE",
    )
    db.add(qv)
    db.flush()
    nos = QualificationNOS(
        version_id=qv.id,
        nos_code="NOS-OFF-01",
        title="Pattern Cutting",
        sort_order=1,
    )
    db.add(nos)
    db.flush()
    crit = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="CRIT-OFF-01",
        description="Straight grain cut within tolerance",
        max_score=Decimal("3.00"),
        required_level=Decimal("2.00"),
        mandatory=True,
        safety_critical=False,
        scoring_type="NUMERIC",
        sort_order=1,
    )
    db.add(crit)
    db.flush()
    rubric = Rubric(criterion_id=crit.id, title="Cut Rubric", notes="Check alignment")
    db.add(rubric)
    db.flush()
    db.add(
        RubricLevel(
            rubric_id=rubric.id,
            label="Competent",
            description="Even cut",
            score_value=Decimal("2.00"),
            sort_order=1,
        )
    )

    assn = AssessmentAssignment(
        worker_id=w_prof.id,
        assessor_id=a_prof.id,
        qualification_id=qual.id,
        qualification_version_id=qv.id,
        mode="OFFLINE",
        scheduled_at=datetime.now(UTC) + timedelta(hours=2),
        duration_minutes=90,
        venue="Coimbatore Hub B",
        instructions="Bring calibration tape.",
        status=status,
        is_synthetic=False,
        created_by=admin.id,
    )
    db.add(assn)
    db.flush()

    task = AssessmentTask(
        assignment_id=assn.id,
        nos_id=nos.id,
        nos_code=nos.nos_code,
        title=nos.title,
        sort_order=1,
    )
    db.add(task)
    db.flush()

    if status == "IN_PROGRESS":
        r_row = AssessmentResult(
            assignment_id=assn.id,
            criterion_id=crit.id,
            task_id=task.id,
            score=Decimal("2.00"),
            observation="Initial draft",
            entered_by=a_user.id,
        )
        db.add(r_row)
        db.flush()
        r_row.observation = "Edited draft"
        db.flush()
        db.add(
            AssessorObservation(
                assignment_id=assn.id,
                task_id=task.id,
                criterion_id=crit.id,
                text="Observed cloth fold",
                author_id=a_user.id,
            )
        )
    db.commit()

    return {
        "admin": admin,
        "assessor": a_user,
        "other_assessor": other_a_user,
        "worker": w_user,
        "assignment": assn,
        "criterion": crit,
    }


def test_offline_package_rbac_excludes_admin_worker_and_other_assessor(
    client: TestClient, db_session: Session
) -> None:
    ctx = _setup_offline_fixture(db_session, status="SCHEDULED")
    assn = ctx["assignment"]
    admin = ctx["admin"]
    worker = ctx["worker"]
    other_assessor = ctx["other_assessor"]
    assessor = ctx["assessor"]
    assert (
        isinstance(assn, AssessmentAssignment)
        and isinstance(admin, User)
        and isinstance(worker, User)
        and isinstance(other_assessor, User)
        and isinstance(assessor, User)
    )

    for forbidden_user in (admin, worker, other_assessor):
        r = client.get(
            f"/api/v1/assessments/{assn.id}/offline-package",
            headers=_headers(forbidden_user),
        )
        assert r.status_code == 403, f"Expected 403 for {forbidden_user.role}: {r.text}"
        r_head = client.head(
            f"/api/v1/assessments/{assn.id}/offline-package",
            headers=_headers(forbidden_user),
        )
        assert r_head.status_code == 403

    r_ok = client.get(
        f"/api/v1/assessments/{assn.id}/offline-package",
        headers=_headers(assessor),
    )
    assert r_ok.status_code == 200, r_ok.text


def test_offline_package_status_gate_payload_minimisation_etag_and_audit(
    client: TestClient, db_session: Session
) -> None:
    ctx_inprog = _setup_offline_fixture(db_session, status="IN_PROGRESS")
    assn = ctx_inprog["assignment"]
    assessor = ctx_inprog["assessor"]
    assert isinstance(assn, AssessmentAssignment) and isinstance(assessor, User)

    r_get = client.get(
        f"/api/v1/assessments/{assn.id}/offline-package",
        headers=_headers(assessor),
    )
    assert r_get.status_code == 200, r_get.text
    assert r_get.headers.get("Cache-Control") == "no-store"
    etag = r_get.headers.get("ETag")
    assert etag and len(etag) >= 10

    body = r_get.json()["data"]
    assert body["package_version"] == "p21-v1"
    assert body["ttl_days"] == settings.OFFLINE_PACKAGE_TTL_DAYS
    assert body["assignment"]["worker_display_name"] == "Lakshmi Devi"
    assert body["assignment"]["worker_trade"] == "Tailoring"
    assert body["existing_results"][0]["version"] == 2
    assert len(body["existing_observations"]) == 1

    # Strict payload minimisation: no private contact/DOB/gender/doc/storage keys/URLs
    worker_user = ctx_inprog["worker"]
    assert isinstance(worker_user, User)
    raw_text = r_get.text
    for forbidden_fragment in (
        worker_user.email or "@secret.local",
        worker_user.mobile or "987",
        "1992-05-14",
        "FEMALE",
        "secret-key-999",
        "private_letter.pdf",
        "storage_key",
        "signed_url",
    ):
        assert forbidden_fragment not in raw_text

    # HEAD returns matching ETag with no body; If-None-Match returns 304
    r_head = client.head(
        f"/api/v1/assessments/{assn.id}/offline-package",
        headers=_headers(assessor),
    )
    assert r_head.status_code == 200
    assert r_head.headers.get("ETag") == etag

    r_304 = client.get(
        f"/api/v1/assessments/{assn.id}/offline-package",
        headers={**_headers(assessor), "If-None-Match": etag},
    )
    assert r_304.status_code == 304

    # Audit log captures IDs & counts only (never worker name or notes!)
    audit = db_session.scalar(
        select(AuditLog)
        .where(AuditLog.action == "OFFLINE_PACKAGE_DOWNLOADED")
        .order_by(AuditLog.id.desc())
        .limit(1)
    )
    assert audit is not None
    assert audit.new_value is not None
    assert audit.new_value["assignment_id"] == assn.id
    assert audit.new_value["criteria_count"] == 1
    assert audit.new_value["results_count"] == 1
    assert audit.new_value["observations_count"] == 1
    assert "Lakshmi" not in str(audit.new_value)

    # Disallowed statuses (e.g. SUBMITTED_BY_ASSESSOR) return 409
    ctx_done = _setup_offline_fixture(db_session, status="SUBMITTED_BY_ASSESSOR")
    done_assn = ctx_done["assignment"]
    done_assessor = ctx_done["assessor"]
    assert isinstance(done_assn, AssessmentAssignment) and isinstance(done_assessor, User)
    assert (
        client.get(
            f"/api/v1/assessments/{done_assn.id}/offline-package",
            headers=_headers(done_assessor),
        ).status_code
        == 409
    )


def test_offline_package_rate_limit(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _setup_offline_fixture(db_session, status="SCHEDULED")
    assn = ctx["assignment"]
    assessor = ctx["assessor"]
    assert isinstance(assn, AssessmentAssignment) and isinstance(assessor, User)

    monkeypatch.setattr(settings, "OFFLINE_PACKAGE_RATE_LIMIT_PER_MINUTE", 2)
    assert (
        client.head(
            f"/api/v1/assessments/{assn.id}/offline-package",
            headers=_headers(assessor),
        ).status_code
        == 200
    )
    assert (
        client.head(
            f"/api/v1/assessments/{assn.id}/offline-package",
            headers=_headers(assessor),
        ).status_code
        == 200
    )
    assert (
        client.head(
            f"/api/v1/assessments/{assn.id}/offline-package",
            headers=_headers(assessor),
        ).status_code
        == 429
    )
