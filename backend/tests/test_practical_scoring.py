import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentCorrection,
    AssessmentIdentityCheck,
    AssessmentResult,
    AssessmentStatusHistory,
    AssessmentTask,
    Notification,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationVersion,
)
from app.modules.qualifications.repository import QualificationRepository
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile
from scripts.seed_qualifications import seed_illustrative_qualification


def _resolve_data_file(*parts: str) -> Path:
    app_data = Path(__file__).resolve().parents[1] / "data" / Path(*parts)
    if app_data.exists():
        return app_data
    return Path(__file__).resolve().parents[2] / "data" / Path(*parts)


_TAILORING_SEED = _resolve_data_file("tailoring_illustrative.json")


def _fake_embedder(texts: list[str]) -> list[list[float]]:
    return [[0.01 * (i + 1)] + [0.0] * (EMBEDDING_DIMENSION - 1) for i, _ in enumerate(texts)]


def _create_user(
    db: Session,
    *,
    name: str,
    role: str,
    mobile: str,
) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        email=None,
        mobile=mobile,
        password_hash=hash_password("StrongDevPass!2026"),
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language="en",
        otp_verified=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p12"}


def _seed_tailoring(db: Session) -> tuple[Qualification, QualificationVersion]:
    seed_illustrative_qualification(db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder)
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    return qual, qual.versions[0]


def test_start_assessment_guards_and_window_validation(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9600000001")
    a1_user = _create_user(db_session, name="Meera Assessor", role="ASSESSOR", mobile="9600000002")
    a2_user = _create_user(db_session, name="Other Assessor", role="ASSESSOR", mobile="9600000003")
    w1_user = _create_user(db_session, name="Lakshmi Worker", role="WORKER", mobile="9600000004")
    qual, ver = _seed_tailoring(db_session)

    a1_prof = AssessorProfile(user_id=a1_user.id, trade_specialisations=["Tailoring"], active=True)
    a2_prof = AssessorProfile(user_id=a2_user.id, trade_specialisations=["Tailoring"], active=True)
    wp1 = WorkerProfile(user_id=w1_user.id, trade="Tailoring", preferred_language="en")
    db_session.add_all([a1_prof, a2_prof, wp1])
    db_session.flush()

    now = datetime.now(UTC).replace(microsecond=0)
    assignment = AssessmentAssignment(
        worker_id=wp1.id,
        assessor_id=a1_prof.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        scheduled_at=now + timedelta(hours=6),  # Outside start window initially
        duration_minutes=60,
        status="SCHEDULED",
        created_by=admin.id,
    )
    db_session.add(assignment)
    db_session.flush()
    for nos in ver.nos_items:
        db_session.add(
            AssessmentTask(
                assignment_id=assignment.id,
                nos_id=nos.id,
                nos_code=nos.nos_code,
                title=nos.title,
                sort_order=nos.sort_order,
            )
        )
    db_session.commit()

    # Worker & Admin & unassigned Assessor get 403 on write endpoints
    assert (
        client.post(
            f"/api/v1/assessments/{assignment.id}/start",
            headers=_headers(w1_user),
            json={"method": "VISUAL"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/assessments/{assignment.id}/start",
            headers=_headers(admin),
            json={"method": "VISUAL"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/assessments/{assignment.id}/start",
            headers=_headers(a2_user),
            json={"method": "VISUAL"},
        ).status_code
        == 403
    )

    # Identity note with digit sequence rejected (422)
    assert (
        client.post(
            f"/api/v1/assessments/{assignment.id}/start",
            headers=_headers(a1_user),
            json={"method": "ID_DOCUMENT", "note": "Aadhaar 1234 5678 9012"},
        ).status_code
        == 422
    )

    # Outside server time window -> 409 telling assessor to request reschedule
    outside = client.post(
        f"/api/v1/assessments/{assignment.id}/start",
        headers=_headers(a1_user),
        json={"method": "VISUAL", "note": "Verified face-to-face"},
    )
    assert outside.status_code == 409
    assert "reschedule" in outside.json()["error"]["message"].lower()

    # Adjust scheduled_at into window, verify blocked without MEDIA consent (403 CONSENT_REQUIRED)
    assignment.scheduled_at = datetime.now(UTC)
    db_session.commit()
    no_consent = client.post(
        f"/api/v1/assessments/{assignment.id}/start",
        headers=_headers(a1_user),
        json={"method": "VISUAL", "note": "Verified face-to-face"},
    )
    assert no_consent.status_code == 403
    assert no_consent.json()["error"]["code"] == "CONSENT_REQUIRED"

    # Cannot enter scores before IN_PROGRESS (409)
    crit = ver.nos_items[0].criteria[0]
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{crit.id}",
            headers=_headers(a1_user),
            json={"score": 3},
        ).status_code
        == 409
    )

    # Grant MEDIA consent -> start succeeds -> status IN_PROGRESS + identity check + history + audit
    db_session.add(Consent(user_id=w1_user.id, consent_type="MEDIA", version="1.0", granted=True))
    db_session.commit()

    started = client.post(
        f"/api/v1/assessments/{assignment.id}/start",
        headers=_headers(a1_user),
        json={"method": "VISUAL", "note": "Verified candidate face-to-face"},
    )
    assert started.status_code == 200
    assert started.json()["data"]["status"] == "IN_PROGRESS"
    assert started.json()["data"]["identity_check"]["method"] == "VISUAL"

    checks = db_session.scalars(
        select(AssessmentIdentityCheck).where(
            AssessmentIdentityCheck.assignment_id == assignment.id
        )
    ).all()
    assert len(checks) == 1
    hist = db_session.scalars(
        select(AssessmentStatusHistory).where(
            AssessmentStatusHistory.assignment_id == assignment.id
        )
    ).all()
    assert [(h.from_status, h.to_status) for h in hist] == [("SCHEDULED", "IN_PROGRESS")]


def test_scoring_validation_idempotency_locks_submit_corrections_and_worker_privacy(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9600000010")
    assessor_user = _create_user(
        db_session, name="Meera Assessor", role="ASSESSOR", mobile="9600000011"
    )
    worker_user = _create_user(
        db_session, name="Lakshmi Worker", role="WORKER", mobile="9600000012"
    )
    qual, ver = _seed_tailoring(db_session)

    # Create a second qualification version (not pinned) to verify cross-version guard
    other_qual = Qualification(
        code="QP-OTHER-999",
        title="Other Qualification",
        sector="Other",
        status="ACTIVE",
        is_illustrative=True,
    )
    db_session.add(other_qual)
    db_session.flush()
    other_ver = QualificationVersion(
        qualification_id=other_qual.id, version="1.0", status="ACTIVE", is_active=True
    )
    db_session.add(other_ver)
    db_session.flush()
    other_nos = QualificationNOS(version_id=other_ver.id, nos_code="NOS-OTHER", title="Other NOS")
    db_session.add(other_nos)
    db_session.flush()
    other_crit = PerformanceCriterion(
        nos_id=other_nos.id,
        criterion_code="PC-OTHER-1",
        description="Unrelated criterion",
        scoring_type="NUMERIC",
        max_score=Decimal("5.00"),
    )
    db_session.add(other_crit)

    # Add a NUMERIC criterion without discrete rubric levels on ver to verify decimal places
    opt_nos = ver.nos_items[1]
    free_numeric_crit = PerformanceCriterion(
        nos_id=opt_nos.id,
        criterion_code="PC-FREE-DEC",
        description="Free decimal precision score criterion",
        scoring_type="NUMERIC",
        max_score=Decimal("10.00"),
        required_level=Decimal("6.00"),
        mandatory=False,
        safety_critical=False,
        sort_order=99,
    )
    db_session.add(free_numeric_crit)

    assessor_prof = AssessorProfile(
        user_id=assessor_user.id, trade_specialisations=["Tailoring"], active=True
    )
    wp = WorkerProfile(user_id=worker_user.id, trade="Tailoring", preferred_language="en")
    db_session.add_all([assessor_prof, wp])
    db_session.flush()

    now = datetime.now(UTC).replace(microsecond=0)
    assignment = AssessmentAssignment(
        worker_id=wp.id,
        assessor_id=assessor_prof.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        scheduled_at=now,
        duration_minutes=60,
        status="IN_PROGRESS",
        started_at=now,
        created_by=admin.id,
    )
    db_session.add(assignment)
    db_session.flush()
    task_map: dict[int, AssessmentTask] = {}
    for nos in ver.nos_items:
        t = AssessmentTask(
            assignment_id=assignment.id,
            nos_id=nos.id,
            nos_code=nos.nos_code,
            title=nos.title,
            sort_order=nos.sort_order,
        )
        db_session.add(t)
        db_session.flush()
        task_map[nos.id] = t
    db_session.commit()

    # Refresh tree & collect criteria by code
    db_session.refresh(ver)
    crit_by_code = {c.criterion_code: c for n in ver.nos_items for c in n.criteria}

    # 1. Checklist access control: Worker 403, Admin 200 (read-only), Assessor 200
    assert (
        client.get(
            f"/api/v1/assessments/{assignment.id}/checklist", headers=_headers(worker_user)
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/assessments/{assignment.id}/checklist", headers=_headers(admin)
        ).status_code
        == 200
    )
    checklist = client.get(
        f"/api/v1/assessments/{assignment.id}/checklist", headers=_headers(assessor_user)
    )
    assert checklist.status_code == 200

    # Admin receives 403 on EVERY write endpoint
    meas1 = crit_by_code["PC-MEAS-01"]
    meas2 = crit_by_code["PC-MEAS-02"]
    stitch1 = crit_by_code["PC-STITCH-01"]
    stitch2 = crit_by_code["PC-STITCH-02"]
    oper1 = crit_by_code["PC-OPER-01"]
    maint1 = crit_by_code["PC-MAINT-01"]
    safe1 = crit_by_code["PC-SAFE-01"]
    first_task = task_map[meas1.nos_id]

    for method, url, payload in [
        ("PUT", f"/api/v1/assessments/{assignment.id}/results/{meas1.id}", {"score": 3}),
        (
            "PUT",
            f"/api/v1/assessments/{assignment.id}/results/{meas1.id}/flags",
            {"is_borderline": True},
        ),
        (
            "POST",
            f"/api/v1/assessments/{assignment.id}/observations",
            {"task_id": first_task.id, "text": "Admin cannot write"},
        ),
        ("POST", f"/api/v1/assessments/{assignment.id}/submit", {}),
        (
            "POST",
            f"/api/v1/assessments/{assignment.id}/corrections",
            {"criterion_id": meas1.id, "new_score": 5, "reason": "Admin block"},
        ),
    ]:
        assert client.request(method, url, headers=_headers(admin), json=payload).status_code == 403

    # 2. Criterion from another qualification/version rejected (404)
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{other_crit.id}",
            headers=_headers(assessor_user),
            json={"score": 3},
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{other_crit.id}/flags",
            headers=_headers(assessor_user),
            json={"is_borderline": True},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/assessments/{assignment.id}/observations",
            headers=_headers(assessor_user),
            json={"task_id": first_task.id, "criterion_id": other_crit.id, "text": "Wrong ver"},
        ).status_code
        == 404
    )

    # 3. Validation per scoring_type & Decimal places
    # NUMERIC wrong type / out of range / off-rubric discrete level / >2 decimals
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
            headers=_headers(assessor_user),
            json={"outcome": "PASS"},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
            headers=_headers(assessor_user),
            json={"score": 6},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
            headers=_headers(assessor_user),
            json={"score": 2},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{free_numeric_crit.id}",
            headers=_headers(assessor_user),
            json={"score": "7.123"},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{free_numeric_crit.id}",
            headers=_headers(assessor_user),
            json={"score": "7.25"},
        ).status_code
        == 200
    )

    # CATEGORICAL & PASS_FAIL wrong types / invalid outcomes
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{stitch2.id}",
            headers=_headers(assessor_user),
            json={"score": 3},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{stitch2.id}",
            headers=_headers(assessor_user),
            json={"outcome": "UNKNOWN_LEVEL"},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{safe1.id}",
            headers=_headers(assessor_user),
            json={"outcome": "MAYBE"},
        ).status_code
        == 422
    )

    # NOT_ASSESSED blocked on mandatory/safety_critical & without reason on optional
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{safe1.id}",
            headers=_headers(assessor_user),
            json={"outcome": "NOT_ASSESSED", "observation": "Tool unavailable"},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{maint1.id}",
            headers=_headers(assessor_user),
            json={"outcome": "NOT_ASSESSED", "observation": "no"},
        ).status_code
        == 422
    )

    # 4. client_id idempotency & version optimistic lock
    cid = str(uuid.uuid4())
    r1 = client.put(
        f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
        headers=_headers(assessor_user),
        json={"score": 3, "observation": "Clean measuring tape alignment", "client_id": cid},
    )
    assert r1.status_code == 200
    r1_data = r1.json()["data"]
    assert r1_data["version"] == 1

    # Same client_id + same payload -> idempotent replay, no version bump or extra audit log
    audits_before_replay = len(
        db_session.scalars(select(AuditLog).where(AuditLog.entity == "assessment_result")).all()
    )
    replay = client.put(
        f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
        headers=_headers(assessor_user),
        json={"score": 3, "observation": "Clean measuring tape alignment", "client_id": cid},
    )
    assert replay.status_code == 200
    assert replay.json()["data"]["version"] == 1
    audits_after_replay = len(
        db_session.scalars(select(AuditLog).where(AuditLog.entity == "assessment_result")).all()
    )
    assert audits_after_replay == audits_before_replay

    # Same client_id + different payload -> 409 Conflict
    diff_replay = client.put(
        f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
        headers=_headers(assessor_user),
        json={"score": 5, "observation": "Changed score", "client_id": cid},
    )
    assert diff_replay.status_code == 409

    # Versioned update succeeds -> bumps to version 2; stale version=1 -> 409 with server_result
    upd = client.put(
        f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
        headers=_headers(assessor_user),
        json={"score": 5, "version": 1},
    )
    assert upd.status_code == 200
    assert upd.json()["data"]["version"] == 2

    stale = client.put(
        f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
        headers=_headers(assessor_user),
        json={"score": 1, "version": 1},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["details"]["server_result"]["version"] == 2

    # 5. Flags + append-only observations (per-assignment cap check)
    flag_res = client.put(
        f"/api/v1/assessments/{assignment.id}/results/{meas1.id}/flags",
        headers=_headers(assessor_user),
        json={"is_borderline": True, "needs_more_evidence": True, "version": 2},
    )
    assert flag_res.status_code == 200
    assert flag_res.json()["data"]["is_borderline"] is True
    assert flag_res.json()["data"]["needs_more_evidence"] is True

    monkeypatch.setattr(settings, "MAX_OBSERVATIONS_PER_ASSIGNMENT", 1)
    assert (
        client.post(
            f"/api/v1/assessments/{assignment.id}/observations",
            headers=_headers(assessor_user),
            json={
                "task_id": first_task.id,
                "criterion_id": meas1.id,
                "text": "Private observation note XYZ",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/v1/assessments/{assignment.id}/observations",
            headers=_headers(assessor_user),
            json={
                "task_id": first_task.id,
                "criterion_id": meas1.id,
                "text": "Exceeds cap",
            },
        ).status_code
        == 409
    )

    # 6. Submit blocked while mandatory/other criteria are missing (422)
    assert (
        client.post(
            f"/api/v1/assessments/{assignment.id}/submit",
            headers=_headers(assessor_user),
            json={},
        ).status_code
        == 422
    )

    # Complete remaining criteria cleanly (optional PC-MAINT-01 explicitly NOT_ASSESSED)
    for crit_obj, body in [
        (meas2, {"score": 5}),
        (stitch1, {"score": 3}),
        (stitch2, {"outcome": "MEETS_STANDARD"}),
        (oper1, {"score": 3}),
        (
            maint1,
            {
                "outcome": "NOT_ASSESSED",
                "observation": "Workshop power maintenance scheduled later",
            },
        ),
        (safe1, {"outcome": "PASS"}),
    ]:
        resp = client.put(
            f"/api/v1/assessments/{assignment.id}/results/{crit_obj.id}",
            headers=_headers(assessor_user),
            json=body,
        )
        assert resp.status_code == 200

    # Submit succeeds (IN_PROGRESS -> SUBMITTED_BY_ASSESSOR), repeated submit is idempotent
    sub1 = client.post(
        f"/api/v1/assessments/{assignment.id}/submit",
        headers=_headers(assessor_user),
        json={"version": assignment.version},
    )
    assert sub1.status_code == 200
    assert sub1.json()["data"]["status"] == "SUBMITTED_BY_ASSESSOR"
    assert sub1.json()["data"]["progress"]["needs_more_evidence_count"] == 1

    hist_count_before = len(
        db_session.scalars(
            select(AssessmentStatusHistory).where(
                AssessmentStatusHistory.assignment_id == assignment.id
            )
        ).all()
    )
    notif_count_before = len(db_session.scalars(select(Notification)).all())
    audit_count_before = len(
        db_session.scalars(select(AuditLog).where(AuditLog.action == "ASSESSMENT_SUBMITTED")).all()
    )

    sub2 = client.post(
        f"/api/v1/assessments/{assignment.id}/submit",
        headers=_headers(assessor_user),
        json={},
    )
    assert sub2.status_code == 200
    assert sub2.json()["data"]["status"] == "SUBMITTED_BY_ASSESSOR"
    assert (
        len(
            db_session.scalars(
                select(AssessmentStatusHistory).where(
                    AssessmentStatusHistory.assignment_id == assignment.id
                )
            ).all()
        )
        == hist_count_before
    )
    assert len(db_session.scalars(select(Notification)).all()) == notif_count_before
    assert (
        len(
            db_session.scalars(
                select(AuditLog).where(AuditLog.action == "ASSESSMENT_SUBMITTED")
            ).all()
        )
        == audit_count_before
    )

    # After submit, results are immutable (409)
    assert (
        client.put(
            f"/api/v1/assessments/{assignment.id}/results/{meas1.id}",
            headers=_headers(assessor_user),
            json={"score": 1, "version": 3},
        ).status_code
        == 409
    )

    # 7. Post-submit correction request records PENDING row without mutating result
    corr = client.post(
        f"/api/v1/assessments/{assignment.id}/corrections",
        headers=_headers(assessor_user),
        json={"criterion_id": meas1.id, "new_score": 3, "reason": "Rechecked tape reading"},
    )
    assert corr.status_code == 201
    corr_data = corr.json()["data"]
    assert corr_data["status"] == "PENDING"
    assert corr_data["old_value"]["score"] == "5.00"
    assert corr_data["new_value"]["score"] == "3.00"

    stored_meas1 = db_session.scalar(
        select(AssessmentResult).where(
            AssessmentResult.assignment_id == assignment.id,
            AssessmentResult.criterion_id == meas1.id,
        )
    )
    assert stored_meas1 is not None and stored_meas1.score == Decimal("5.00")
    assert (
        len(
            db_session.scalars(
                select(AssessmentCorrection).where(
                    AssessmentCorrection.assignment_id == assignment.id
                )
            ).all()
        )
        == 1
    )

    # 8. Worker endpoints NEVER include scores, observations, flags, or NOT_ASSESSED
    for worker_url in (
        "/api/v1/workers/me/assessments",
        "/api/v1/workers/me/notifications",
        "/api/v1/workers/me",
        "/api/v1/workers/me/export",
    ):
        w_res = client.get(worker_url, headers=_headers(worker_user))
        assert w_res.status_code == 200
        text = w_res.text
        for forbidden in (
            "is_borderline",
            "needs_more_evidence",
            "Private observation note XYZ",
            "NOT_ASSESSED",
            "assessment_results",
            "assessor_observations",
            '"score"',
        ):
            assert forbidden not in text, f"{forbidden} leaked on {worker_url}"

    assert AuditService(db_session).verify_chain().is_valid is True
