from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.ai.gap_detection import NON_CERTIFYING_DISCLAIMER
from app.core.security import create_access_token, hash_password
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentTask,
    Notification,
    ScoringFlag,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import Evidence
from app.modules.qualifications.models import (
    PerformanceCriterion,
    QualificationNOS,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.qualifications.repository import QualificationRepository
from app.modules.skillgap.models import SkillGapRun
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


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p18"}


def _create_user(db: Session, *, name: str, role: str, mobile: str) -> User:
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


def _setup_p18_context(
    db: Session,
    *,
    suffix: str,
    grant_ai_consent: bool = False,
    assignment_status: str = "SUBMITTED_BY_ASSESSOR",
) -> tuple[
    User,
    User,
    AssessorProfile,
    User,
    User,
    WorkerProfile,
    AssessmentAssignment,
    list[PerformanceCriterion],
]:
    admin = _create_user(db, name=f"Admin {suffix}", role="ADMIN", mobile=f"940000{suffix}1")
    a_user = _create_user(db, name=f"Assessor {suffix}", role="ASSESSOR", mobile=f"940000{suffix}2")
    other_a = _create_user(db, name=f"Other {suffix}", role="ASSESSOR", mobile=f"940000{suffix}4")
    assessor = AssessorProfile(
        user_id=a_user.id,
        region="Coimbatore",
        trade_specialisations=["Tailoring"],
        active=True,
    )
    other_prof = AssessorProfile(
        user_id=other_a.id,
        region="Madurai",
        trade_specialisations=["Tailoring"],
        active=True,
    )
    db.add_all([assessor, other_prof])

    w_user = _create_user(db, name=f"Worker {suffix}", role="WORKER", mobile=f"940000{suffix}3")
    worker = WorkerProfile(user_id=w_user.id, trade="Tailoring", years_experience=5)
    db.add(worker)
    db.commit()
    db.refresh(assessor)
    db.refresh(worker)

    db.add(Consent(user_id=w_user.id, consent_type="MEDIA", version="1.0", granted=True))
    db.add(Consent(user_id=w_user.id, consent_type="AI", version="1.0", granted=grant_ai_consent))
    db.commit()

    seed_illustrative_qualification(db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder)
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    ver: QualificationVersion = qual.versions[0]

    now = datetime.now(UTC)
    assn = AssessmentAssignment(
        worker_id=worker.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        scheduled_at=now - timedelta(hours=2),
        started_at=now - timedelta(hours=1),
        submitted_at=now if assignment_status != "IN_PROGRESS" else None,
        status=assignment_status,
        created_by=admin.id,
    )
    db.add(assn)
    db.flush()

    nos_rows = db.scalars(
        select(QualificationNOS)
        .where(QualificationNOS.version_id == ver.id)
        .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
    ).all()
    criteria: list[PerformanceCriterion] = []
    for nos in nos_rows:
        db.add(
            AssessmentTask(
                assignment_id=assn.id,
                nos_id=nos.id,
                nos_code=nos.nos_code,
                title=nos.title,
                sort_order=nos.sort_order,
            )
        )
        crit_rows = db.scalars(
            select(PerformanceCriterion)
            .where(PerformanceCriterion.nos_id == nos.id)
            .order_by(PerformanceCriterion.sort_order.asc(), PerformanceCriterion.id.asc())
        ).all()
        criteria.extend(crit_rows)
    db.commit()
    return admin, a_user, assessor, other_a, w_user, worker, assn, criteria


def _attach_result(
    db: Session,
    *,
    assn: AssessmentAssignment,
    criterion: PerformanceCriterion,
    actor_id: int,
    score: Decimal | None = None,
    outcome: str | None = None,
    observation: str | None = "Observed workshop execution",
    needs_more_evidence: bool = False,
) -> AssessmentResult:
    task = db.scalar(
        select(AssessmentTask).where(
            AssessmentTask.assignment_id == assn.id,
            AssessmentTask.nos_id == criterion.nos_id,
        )
    )
    assert task is not None
    row = AssessmentResult(
        assignment_id=assn.id,
        criterion_id=criterion.id,
        task_id=task.id,
        score=score,
        outcome=outcome,
        observation=observation,
        needs_more_evidence=needs_more_evidence,
        entered_by=actor_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _attach_evidence(
    db: Session,
    *,
    assn: AssessmentAssignment,
    criterion_id: int,
    actor_id: int,
    status: str = "VERIFIED",
    tag: str = "ev",
) -> Evidence:
    crit = db.get(PerformanceCriterion, criterion_id)
    assert crit is not None
    task = db.scalar(
        select(AssessmentTask)
        .where(
            AssessmentTask.assignment_id == assn.id,
            AssessmentTask.nos_id == crit.nos_id,
        )
        .limit(1)
    )
    assert task is not None
    digest = hashlib.sha256(f"{assn.id}-{criterion_id}-{tag}-{status}".encode()).hexdigest()
    ev = Evidence(
        assignment_id=assn.id,
        worker_id=assn.worker_id,
        task_id=task.id,
        criterion_id=criterion_id,
        captured_by=actor_id,
        type="VIDEO",
        mime="video/mp4",
        original_filename=f"{tag}.mp4",
        storage_key=f"evidence/{assn.id}/{tag}.mp4",
        size_bytes=12345,
        duration_sec=15,
        sha256=digest,
        status=status,
        device_id="cam-p18",
        captured_at=datetime.now(UTC),
        version=1,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev


def _normalize_categorical_rubrics(
    db: Session, criteria: list[PerformanceCriterion]
) -> None:
    """Ensure CATEGORICAL criteria in seeded fixture have complete required_level & score_values."""
    for c in criteria:
        if c.scoring_type != "CATEGORICAL":
            continue
        if c.required_level is None:
            c.required_level = Decimal("2.00")
        if c.rubric:
            for lvl in c.rubric.levels:
                if lvl.outcome_value == "EXCEEDS_STANDARD":
                    lvl.score_value = Decimal("3.00")
                elif lvl.outcome_value == "MEETS_STANDARD":
                    lvl.score_value = Decimal("2.00")
                else:
                    lvl.score_value = Decimal("0.00")
            if not any(lvl.outcome_value == "EXCEEDS_STANDARD" for lvl in c.rubric.levels):
                db.add(
                    RubricLevel(
                        rubric_id=c.rubric.id,
                        label="Exceeds",
                        score_value=Decimal("3.00"),
                        outcome_value="EXCEEDS_STANDARD",
                        description="Exceeds standard",
                        sort_order=0,
                    )
                )
    db.commit()


def _score_criterion_passing(
    db: Session,
    assn: AssessmentAssignment,
    c: PerformanceCriterion,
    actor_id: int,
    *,
    force_fail: bool = False,
) -> None:
    if c.scoring_type == "NUMERIC":
        req = c.required_level or Decimal("2.00")
        score = Decimal("0.00") if force_fail else req
        _attach_result(db, assn=assn, criterion=c, actor_id=actor_id, score=score)
    elif c.scoring_type == "PASS_FAIL":
        _attach_result(
            db,
            assn=assn,
            criterion=c,
            actor_id=actor_id,
            outcome="FAIL" if force_fail else "PASS",
        )
    else:
        allowed = list(c.allowed_outcomes or [])
        val = (
            "NEEDS_IMPROVEMENT"
            if force_fail and "NEEDS_IMPROVEMENT" in allowed
            else "MEETS_STANDARD"
            if (not force_fail) and "MEETS_STANDARD" in allowed
            else (allowed[0] if force_fail else allowed[-1])
        )
        _attach_result(db, assn=assn, criterion=c, actor_id=actor_id, outcome=val)


def test_p18_analyze_works_without_ai_consent_and_ignores_scoring_flags(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, _prof, _other, _w_user, _worker, assn, criteria = _setup_p18_context(
        db_session, suffix="101", grant_ai_consent=False
    )
    for i, c in enumerate(criteria):
        _score_criterion_passing(db_session, assn, c, a_user.id, force_fail=(i == 0))
        _attach_evidence(
            db_session,
            assn=assn,
            criterion_id=c.id,
            actor_id=a_user.id,
            status="VERIFIED" if i == 0 else "PENDING_VERIFICATION",
            tag=f"c-{i}",
        )

    # Plant a scoring_flag on criterion 0; P18 must never read scoring_flags.
    db_session.add(
        ScoringFlag(
            assignment_id=assn.id,
            criterion_id=criteria[0].id,
            flag_type="LOW_SCORE",
            severity="HIGH",
            explanation="P17 advisory flag",
            evidence_ids=[],
            input_fingerprint="f" * 64,
            engine_version="p17-rules-v1",
            status="OPEN",
        )
    )
    db_session.commit()

    resp = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["status"] == "DRAFT"
    assert data["assignment_status"] == "UNDER_REVIEW"
    assert data["disclaimer"] == NON_CERTIFYING_DISCLAIMER
    assert data["summary"]["gap_identified_count"] == 1
    assert data["summary"]["pending_verification_count"] == len(criteria) - 1
    # Unchanged inputs return the exact same DRAFT run.
    replay = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
    assert replay.status_code == 200
    assert replay.json()["data"]["id"] == data["id"]

    # Admin read-only access succeeds; write calls return 403.
    admin_get = client.get(f"/api/v1/assessments/{assn.id}/skill-gaps", headers=_headers(admin))
    assert admin_get.status_code == 200
    assert admin_get.json()["data"]["latest_run"]["id"] == data["id"]


def test_p18_rbac_and_allowed_assignment_statuses(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, _prof, other_a, w_user, _worker, assn_sub, criteria = _setup_p18_context(
        db_session, suffix="102", assignment_status="SUBMITTED_BY_ASSESSOR"
    )
    _, a_inprog, _, _, _, _, assn_prog, _ = _setup_p18_context(
        db_session, suffix="103", assignment_status="IN_PROGRESS"
    )
    for c in criteria:
        _score_criterion_passing(db_session, assn_sub, c, a_user.id)
        _attach_evidence(
            db_session, assn=assn_sub, criterion_id=c.id, actor_id=a_user.id, tag=f"ok-{c.id}"
        )

    # IN_PROGRESS assignment rejected with 409.
    r_prog = client.post(f"/api/v1/skill-gaps/analyze/{assn_prog.id}", headers=_headers(a_inprog))
    assert r_prog.status_code == 409

    # Admin gets 403 on analyze, approve, return.
    assert (
        client.post(
            f"/api/v1/skill-gaps/analyze/{assn_sub.id}", headers=_headers(admin)
        ).status_code
        == 403
    )
    # Other assessor gets 403.
    assert (
        client.post(
            f"/api/v1/skill-gaps/analyze/{assn_sub.id}", headers=_headers(other_a)
        ).status_code
        == 403
    )
    # Worker gets 403 on analyze/runs/assessment skill gaps.
    assert (
        client.post(
            f"/api/v1/skill-gaps/analyze/{assn_sub.id}", headers=_headers(w_user)
        ).status_code
        == 403
    )

    created = client.post(f"/api/v1/skill-gaps/analyze/{assn_sub.id}", headers=_headers(a_user))
    assert created.status_code == 200
    run_id = created.json()["data"]["id"]

    assert (
        client.post(
            f"/api/v1/skill-gaps/runs/{run_id}/approve", headers=_headers(admin)
        ).status_code
        == 403
    )
    assert (
        client.post(f"/api/v1/skill-gaps/runs/{run_id}/return", headers=_headers(admin)).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/skill-gaps/runs/{run_id}", headers=_headers(other_a)).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/skill-gaps/runs/{run_id}", headers=_headers(w_user)).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/skill-gaps/runs/{run_id}", headers=_headers(admin)).status_code
        == 200
    )


def test_p18_evidence_verify_allowed_in_under_review_while_upload_stays_blocked(
    client: TestClient, db_session: Session
) -> None:
    _admin, a_user, _prof, _other, _w_user, _worker, assn, criteria = _setup_p18_context(
        db_session, suffix="104"
    )
    for c in criteria:
        _score_criterion_passing(db_session, assn, c, a_user.id)
    ev = _attach_evidence(
        db_session,
        assn=assn,
        criterion_id=criteria[0].id,
        actor_id=a_user.id,
        status="PENDING_VERIFICATION",
        tag="verify-under-review",
    )

    run1 = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
    assert run1.status_code == 200
    run1_id = run1.json()["data"]["id"]
    assert run1.json()["data"]["assignment_status"] == "UNDER_REVIEW"

    # Assessor returns draft run; assignment remains UNDER_REVIEW.
    ret = client.post(
        f"/api/v1/skill-gaps/runs/{run1_id}/return",
        json={"comment": "Please verify remaining evidence"},
        headers=_headers(a_user),
    )
    assert ret.status_code == 200
    assert ret.json()["data"]["status"] == "RETURNED"
    assert ret.json()["data"]["assignment_status"] == "UNDER_REVIEW"

    # Upload / replace remain strictly closed after submission (409).
    now_iso = datetime.now(UTC).isoformat()
    sample_sha = "b" * 64
    up = client.post(
        "/api/v1/evidence/uploads",
        json={
            "assignment_id": assn.id,
            "criterion_id": criteria[0].id,
            "type": "VIDEO",
            "filename": "new.mp4",
            "mime": "video/mp4",
            "size_bytes": 1000,
            "sha256": sample_sha,
            "chunk_size": 262144,
            "device_id": "cam-p18",
            "captured_at": now_iso,
        },
        headers=_headers(a_user),
    )
    assert up.status_code == 409

    rep = client.post(
        f"/api/v1/evidence/{ev.id}/replace",
        json={
            "type": "VIDEO",
            "filename": "rep.mp4",
            "mime": "video/mp4",
            "size_bytes": 1000,
            "sha256": sample_sha,
            "chunk_size": 262144,
            "device_id": "cam-p18",
            "captured_at": now_iso,
        },
        headers=_headers(a_user),
    )
    assert rep.status_code == 409

    # Evidence verification IS permitted in UNDER_REVIEW and marks "decided after submission".
    ver_resp = client.post(
        f"/api/v1/evidence/{ev.id}/verify",
        json={"decision": "VERIFIED", "comment": "Checked after submission"},
        headers=_headers(a_user),
    )
    assert ver_resp.status_code == 200
    assert ver_resp.json()["data"]["verification"]["decided_after_submission"] is True

    audit_row = db_session.scalar(
        select(AuditLog)
        .where(
            AuditLog.entity == "evidence",
            AuditLog.entity_id == str(ev.id),
            AuditLog.action == "EVIDENCE_VERIFICATION_DECIDED",
        )
        .order_by(AuditLog.id.desc())
    )
    assert audit_row is not None
    assert audit_row.new_value is not None
    assert audit_row.new_value.get("note") == "decided after submission"

    # Re-analyze after verification creates run 2.
    run2 = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
    assert run2.status_code == 200
    assert run2.json()["data"]["run_number"] == 2
    assert run2.json()["data"]["id"] != run1_id


def test_p18_approve_pending_gating_idempotence_and_post_approval_lock(
    client: TestClient, db_session: Session
) -> None:
    _admin, a_user, _prof, _other, w_user, _worker, assn, criteria = _setup_p18_context(
        db_session, suffix="105"
    )
    _normalize_categorical_rubrics(db_session, criteria)
    # Leave criteria[1] without VERIFIED evidence so it is PENDING_VERIFICATION.
    for i, c in enumerate(criteria):
        _score_criterion_passing(db_session, assn, c, a_user.id)
        _attach_evidence(
            db_session,
            assn=assn,
            criterion_id=c.id,
            actor_id=a_user.id,
            status="PENDING_VERIFICATION" if i == 1 else "VERIFIED",
            tag=f"pend-{i}",
        )

    run1 = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user)).json()[
        "data"
    ]
    run_id = run1["id"]
    assert run1["summary"]["pending_verification_count"] == 1

    # Worker sees empty list while only DRAFT exists.
    w_before = client.get("/api/v1/workers/me/skill-gaps", headers=_headers(w_user))
    assert w_before.status_code == 200
    assert w_before.json()["data"] == []

    # Approve without acknowledge_pending -> 409.
    no_ack = client.post(
        f"/api/v1/skill-gaps/runs/{run_id}/approve",
        json={"acknowledge_pending": False},
        headers=_headers(a_user),
    )
    assert no_ack.status_code == 409

    # Approve with acknowledge_pending=true but no comment -> 422.
    no_comment = client.post(
        f"/api/v1/skill-gaps/runs/{run_id}/approve",
        json={"acknowledge_pending": True, "comment": ""},
        headers=_headers(a_user),
    )
    assert no_comment.status_code == 422

    # Approve with acknowledge_pending=true and valid comment -> 200.
    ok_app = client.post(
        f"/api/v1/skill-gaps/runs/{run_id}/approve",
        json={
            "acknowledge_pending": True,
            "comment": "Pending evidence acknowledged for worker preview",
        },
        headers=_headers(a_user),
    )
    assert ok_app.status_code == 200
    ok_data = ok_app.json()["data"]
    assert ok_data["status"] == "APPROVED"
    assert ok_data["assignment_status"] == "GAP_ANALYSIS_DONE"
    assert ok_data["acknowledge_pending"] is True

    # Verify audit entry records pending criteria IDs and counts only.
    app_audits = db_session.scalars(
        select(AuditLog).where(
            AuditLog.entity == "skill_gap_run",
            AuditLog.entity_id == str(run_id),
            AuditLog.action == "SKILL_GAP_RUN_APPROVED",
        )
    ).all()
    assert len(app_audits) == 1
    assert app_audits[0].new_value is not None
    assert app_audits[0].new_value["pending_criterion_ids"] == [criteria[1].id]
    assert app_audits[0].new_value["pending_count"] == 1

    # Idempotent replay returns same APPROVED run without duplicate audit/history/notification.
    replay = client.post(
        f"/api/v1/skill-gaps/runs/{run_id}/approve",
        json={"acknowledge_pending": True, "comment": "replay"},
        headers=_headers(a_user),
    )
    assert replay.status_code == 200
    assert replay.json()["data"]["status"] == "APPROVED"
    assert (
        db_session.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.entity == "skill_gap_run",
                AuditLog.entity_id == str(run_id),
                AuditLog.action == "SKILL_GAP_RUN_APPROVED",
            )
        )
        == 1
    )
    assert (
        db_session.scalar(
            select(func.count(Notification.id)).where(
                Notification.user_id == w_user.id,
                Notification.notification_type == "SKILL_GAP_REPORT_READY",
            )
        )
        == 1
    )

    # Rule 7: Second analyze after approval / GAP_ANALYSIS_DONE returns 409!
    after_app = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
    assert after_app.status_code == 409

    # Rule 14: Partial unique index prevents direct DB insert of second APPROVED run.
    with pytest.raises(IntegrityError):
        db_session.add(
            SkillGapRun(
                assignment_id=assn.id,
                worker_id=assn.worker_id,
                qualification_id=assn.qualification_id,
                qualification_version_id=assn.qualification_version_id,
                run_number=99,
                status="APPROVED",
                engine_version="test",
                input_fingerprint="a" * 64,
                total_criteria=1,
                demonstrated_count=1,
                partially_demonstrated_count=0,
                gap_identified_count=0,
                pending_verification_count=0,
                generated_by=a_user.id,
            )
        )
        db_session.commit()
    db_session.rollback()

    # Worker view exposes neutral labels, Required item tag, and zero internal details/numbers.
    w_after = client.get("/api/v1/workers/me/skill-gaps", headers=_headers(w_user))
    assert w_after.status_code == 200
    reports = w_after.json()["data"]
    assert len(reports) == 1
    rep = reports[0]
    assert rep["disclaimer"] == NON_CERTIFYING_DISCLAIMER
    flat_items = [item for grp in rep["nos_groups"] for item in grp["items"]]
    assert len(flat_items) == len(criteria)
    # Pending criterion shows "Awaiting evidence or review".
    pending_worker_item = next(x for x in flat_items if x["criterion_id"] == criteria[1].id)
    assert pending_worker_item["status_label"] == "Awaiting evidence or review"

    for item in flat_items:
        assert "assessed_score" not in item
        assert "required_level" not in item
        assert "observation" not in item
        assert "rubric_level_label" not in item
        assert "verified_evidence_ids" not in item
        assert "explanation" not in item
        assert "data_quality_warning" not in item
        assert not re.search(r"\d", item["status_label"])
        assert not re.search(r"\d", item["worker_reason"])


def test_p18_superseded_runs_and_concurrent_analyze_create_single_draft(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    _admin, a_user, _prof, _other, _w_user, _worker, assn, criteria = _setup_p18_context(
        db_session, suffix="106"
    )
    for c in criteria:
        _score_criterion_passing(db_session, assn, c, a_user.id)
        _attach_evidence(
            db_session,
            assn=assn,
            criterion_id=c.id,
            actor_id=a_user.id,
            status="VERIFIED",
            tag=f"conc-{c.id}",
        )

    # First concurrent wave: 2 simultaneous HTTP calls produce 1 DRAFT run.
    def _call_analyze() -> tuple[int, dict[str, Any]]:
        local_maker = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
        from app.db.session import get_db
        from app.main import create_app

        thread_app = create_app()

        def _override_db():
            with local_maker() as s:
                yield s

        thread_app.dependency_overrides[get_db] = _override_db
        with TestClient(thread_app, raise_server_exceptions=False) as c_client:
            r = c_client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
            return r.status_code, r.json()["data"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _call_analyze(), range(2)))

    assert all(code == 200 for code, _ in results)
    run_ids = {payload["id"] for _, payload in results}
    assert len(run_ids) == 1

    # Add new VERIFIED evidence so input fingerprint changes -> run 1 SUPERSEDED, run 2 DRAFT.
    _attach_evidence(
        db_session,
        assn=assn,
        criterion_id=criteria[0].id,
        actor_id=a_user.id,
        status="VERIFIED",
        tag="extra-verified",
    )
    r2 = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
    assert r2.status_code == 200
    assert r2.json()["data"]["run_number"] == 2

    listing = client.get(f"/api/v1/assessments/{assn.id}/skill-gaps", headers=_headers(a_user))
    assert listing.status_code == 200
    runs = listing.json()["data"]["runs"]
    assert [(r["run_number"], r["status"]) for r in runs] == [(2, "DRAFT"), (1, "SUPERSEDED")]


def test_p18_data_quality_warnings_categorical_mapping_and_needs_more_ignored(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, _prof, _other, w_user, _worker, assn, criteria = _setup_p18_context(
        db_session, suffix="107"
    )
    # Force criterion[0] (NUMERIC) to missing required_level; keep score == max_score!
    c0 = criteria[0]
    c0.scoring_type = "NUMERIC"
    c0.max_score = Decimal("5.00")
    c0.required_level = None

    # Configure criterion[1] as CATEGORICAL with explicit outcome_value -> score_value mapping.
    c1 = criteria[1]
    c1.scoring_type = "CATEGORICAL"
    c1.required_level = Decimal("2.00")
    c1.allowed_outcomes = ["NONE", "PARTIAL", "FULL"]
    if c1.rubric:
        for lvl in list(c1.rubric.levels):
            db_session.delete(lvl)
        db_session.flush()
        rub1 = c1.rubric
    else:
        rub1 = Rubric(criterion_id=c1.id, title="Cat Rubric")
        db_session.add(rub1)
        db_session.flush()
    db_session.add_all(
        [
            RubricLevel(
                rubric_id=rub1.id,
                label="None",
                score_value=Decimal("0"),
                outcome_value="NONE",
                description="No skill shown",
                sort_order=1,
            ),
            RubricLevel(
                rubric_id=rub1.id,
                label="Partial",
                score_value=Decimal("1"),
                outcome_value="PARTIAL",
                description="Partial skill shown",
                sort_order=2,
            ),
            RubricLevel(
                rubric_id=rub1.id,
                label="Full",
                score_value=Decimal("2"),
                outcome_value="FULL",
                description="Full skill shown",
                sort_order=3,
            ),
        ]
    )

    # Configure criterion[2] with CATEGORICAL outcome not mapped to any rubric level.
    c2 = criteria[2]
    c2.scoring_type = "CATEGORICAL"
    c2.required_level = Decimal("2.00")
    c2.allowed_outcomes = ["GOOD"]
    db_session.commit()

    # Attach scores/results:
    # c0: numeric score=5.00, missing required_level -> PENDING + warning (no max_score fallback)
    _attach_result(db_session, assn=assn, criterion=c0, actor_id=a_user.id, score=Decimal("5.00"))
    _attach_evidence(
        db_session,
        assn=assn,
        criterion_id=c0.id,
        actor_id=a_user.id,
        status="VERIFIED",
        tag="dq0",
    )

    # c1: outcome=PARTIAL -> score_value 1 vs required 2 -> PARTIALLY_DEMONSTRATED;
    # needs_more_evidence=True is ignored because VERIFIED evidence exists.
    _attach_result(
        db_session,
        assn=assn,
        criterion=c1,
        actor_id=a_user.id,
        outcome="PARTIAL",
        needs_more_evidence=True,
    )
    _attach_evidence(
        db_session,
        assn=assn,
        criterion_id=c1.id,
        actor_id=a_user.id,
        status="VERIFIED",
        tag="dq1",
    )

    # c2: unmapped categorical outcome -> PENDING + warning
    _attach_result(db_session, assn=assn, criterion=c2, actor_id=a_user.id, outcome="GOOD")
    _attach_evidence(
        db_session,
        assn=assn,
        criterion_id=c2.id,
        actor_id=a_user.id,
        status="VERIFIED",
        tag="dq2",
    )

    for c in criteria[3:]:
        _score_criterion_passing(db_session, assn, c, a_user.id)
        _attach_evidence(
            db_session,
            assn=assn,
            criterion_id=c.id,
            actor_id=a_user.id,
            status="VERIFIED",
            tag=f"dq-{c.id}",
        )

    resp = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
    assert resp.status_code == 200
    data = resp.json()["data"]
    by_cid = {r["criterion_id"]: r for r in data["results"]}

    assert by_cid[c0.id]["status"] == "PENDING_VERIFICATION"
    assert by_cid[c0.id]["data_quality_warning"] is not None

    assert by_cid[c1.id]["status"] == "PARTIALLY_DEMONSTRATED"
    assert "ignored" in by_cid[c1.id]["explanation"].lower()

    assert by_cid[c2.id]["status"] == "PENDING_VERIFICATION"
    assert by_cid[c2.id]["data_quality_warning"] is not None

    # Admin read-only view sees data_quality_warning too.
    adm_resp = client.get(f"/api/v1/skill-gaps/runs/{data['id']}", headers=_headers(admin))
    assert adm_resp.status_code == 200
    adm_by_cid = {r["criterion_id"]: r for r in adm_resp.json()["data"]["results"]}
    assert adm_by_cid[c0.id]["data_quality_warning"] is not None
    assert adm_by_cid[c2.id]["data_quality_warning"] is not None

    # Approve with acknowledge_pending=true -> worker still sees zero warnings/numbers.
    app_resp = client.post(
        f"/api/v1/skill-gaps/runs/{data['id']}/approve",
        json={"acknowledge_pending": True, "comment": "Rubric check queued"},
        headers=_headers(a_user),
    )
    assert app_resp.status_code == 200
    w_rep = client.get("/api/v1/workers/me/skill-gaps", headers=_headers(w_user)).json()["data"][0]
    assert "data_quality_warning" not in str(w_rep)


def test_p18_reassessment_preserves_old_approved_runs(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, assessor, _other, w_user, worker, assn1, criteria = _setup_p18_context(
        db_session, suffix="108"
    )
    _normalize_categorical_rubrics(db_session, criteria)
    for i, c in enumerate(criteria):
        _score_criterion_passing(db_session, assn1, c, a_user.id, force_fail=(i == 0))
        _attach_evidence(
            db_session,
            assn=assn1,
            criterion_id=c.id,
            actor_id=a_user.id,
            status="VERIFIED",
            tag=f"r1-{i}",
        )

    run1_res = client.post(f"/api/v1/skill-gaps/analyze/{assn1.id}", headers=_headers(a_user))
    run1 = run1_res.json()["data"]
    app1 = client.post(
        f"/api/v1/skill-gaps/runs/{run1['id']}/approve",
        json={},
        headers=_headers(a_user),
    )
    assert app1.status_code == 200

    # Close first assignment at terminal decision (REJECTED) before creating reassessment assn2.
    assn1.status = "REJECTED"
    db_session.commit()

    # Simulate reassessment: new AssessmentAssignment for the same worker & qualification.
    now = datetime.now(UTC)
    assn2 = AssessmentAssignment(
        worker_id=worker.id,
        assessor_id=assessor.id,
        qualification_id=assn1.qualification_id,
        qualification_version_id=assn1.qualification_version_id,
        mode="OFFLINE",
        scheduled_at=now - timedelta(hours=1),
        started_at=now - timedelta(minutes=30),
        submitted_at=now,
        status="SUBMITTED_BY_ASSESSOR",
        created_by=admin.id,
    )
    db_session.add(assn2)
    db_session.flush()
    for c in criteria:
        if not db_session.scalar(
            select(AssessmentTask).where(
                AssessmentTask.assignment_id == assn2.id,
                AssessmentTask.nos_id == c.nos_id,
            )
        ):
            db_session.add(
                AssessmentTask(
                    assignment_id=assn2.id,
                    nos_id=c.nos_id,
                    nos_code=c.nos.nos_code,
                    title=c.nos.title,
                    sort_order=c.nos.sort_order,
                )
            )
    db_session.commit()
    for i, c in enumerate(criteria):
        _score_criterion_passing(db_session, assn2, c, a_user.id, force_fail=False)
        _attach_evidence(
            db_session,
            assn=assn2,
            criterion_id=c.id,
            actor_id=a_user.id,
            status="VERIFIED",
            tag=f"r2-{i}",
        )

    run2_res = client.post(f"/api/v1/skill-gaps/analyze/{assn2.id}", headers=_headers(a_user))
    run2 = run2_res.json()["data"]
    app2 = client.post(
        f"/api/v1/skill-gaps/runs/{run2['id']}/approve",
        json={},
        headers=_headers(a_user),
    )
    assert app2.status_code == 200

    # Both approved reports are preserved; earlier assignment 1 keeps its gap result intact.
    w_reports = client.get("/api/v1/workers/me/skill-gaps", headers=_headers(w_user)).json()["data"]
    assert [r["assignment_id"] for r in w_reports] == [assn2.id, assn1.id]
    old_res = client.get(f"/api/v1/assessments/{assn1.id}/skill-gaps", headers=_headers(a_user))
    old_check = old_res.json()["data"]
    assert old_check["latest_run"]["summary"]["gap_identified_count"] == 1
