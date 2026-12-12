from __future__ import annotations

import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pyotp
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.security import hash_password, hash_token
from app.core.storage import get_object_storage
from app.db.session import get_db
from app.main import create_app
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentTask,
    AssessorObservation,
    Notification,
    ScoringFlag,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import Evidence, EvidenceVerification
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationPack,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.quality.models import ReviewerAssignment
from app.modules.reports.models import (
    AssessmentReport,
    ReportDecision,
    VerificationToken,
)
from app.modules.reports.pdf_renderer import render_report_pdf
from app.modules.reports.snapshot import (
    ReportCriterionInput,
    ReportEvidenceRefInput,
    ReportObservationInput,
    ReportSnapshotInput,
    build_report_snapshots,
)
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.training.models import (
    TrainingEnrolment,
    TrainingEnrolmentEvent,
    TrainingModule,
    TrainingPlan,
    TrainingProvider,
    TrainingRecommendation,
)
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile


class _InMemoryObjectStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def upload_bytes(
        self,
        *,
        prefix: str,
        extension: str,
        content: bytes,
        content_type: str,
    ) -> str:
        key = f"{prefix.strip('/')}/{uuid.uuid4().hex}{extension}"
        self.objects[key] = content
        return key

    def generate_presigned_get_url(
        self,
        *,
        key: str,
        mime_type: str,
        original_filename: str,
        expires_in_seconds: int = 180,
        force_attachment: bool = False,
    ) -> str:
        return (
            f"https://minio.local/bucket/{key}"
            f"?X-Amz-Signature=deadbeef&filename={original_filename}&exp={expires_in_seconds}"
        )


def _create_user(db: Session, *, role: str, name: str, language: str = "en") -> User:
    repo = AuthRepository(db)
    role_obj = repo.ensure_role(role, f"{role} role")
    tag = uuid.uuid4().hex[:8]
    u = User(
        name=name,
        email=f"{role.lower()}_{tag}@skillbridge.test",
        mobile=f"9{int(tag, 16) % 900000000 + 100000000}",
        password_hash=hash_password("TestPassword!2026"),
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language=language,
        otp_verified=True,
    )
    repo.add_user(u)
    db.flush()
    return u


def _auth_header(client: TestClient, user: User) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"identifier": user.email, "password": "TestPassword!2026"},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_full_assessment_fixture(
    db: Session, *, worker_lang: str = "en"
) -> dict[str, Any]:
    now = datetime.now(UTC)
    admin = _create_user(db, role="ADMIN", name="Admin P23")
    assessor_u = _create_user(db, role="ASSESSOR", name="R. Assessor")
    worker_u = _create_user(db, role="WORKER", name="Lakshmi Worker", language=worker_lang)
    reviewer_u = _create_user(db, role="AWARDING_REVIEWER", name="Awarding Officer")
    verifier_u = _create_user(db, role="ASSESSOR", name="V. Verifier")
    study_rev_u = _create_user(db, role="ASSESSOR", name="S. StudyReviewer")
    training_rev_u = _create_user(db, role="ASSESSOR", name="T. TrainingReviewer")

    assessor_p = AssessorProfile(
        user_id=assessor_u.id,
        trade_specialisations=["Tailoring"],
        region="Chennai",
        active=True,
    )
    worker_p = WorkerProfile(
        user_id=worker_u.id,
        trade="Tailoring",
        location="Secret Home Address Line 1, Coimbatore",
        preferred_language=worker_lang,
    )
    db.add_all([assessor_p, worker_p])
    db.flush()

    db.add(
        Consent(
            user_id=worker_u.id,
            consent_type="DATA",
            version="1.0",
            granted=True,
        )
    )

    qual = Qualification(
        code=f"QP-P23-{uuid.uuid4().hex[:6]}",
        title="Assistant Dressmaker",
        sector="Apparel",
        nsqf_level=4,
        status="ACTIVE",
        is_illustrative=True,
    )
    db.add(qual)
    db.flush()
    qver = QualificationVersion(
        qualification_id=qual.id,
        version="v2.1",
        status="ACTIVE",
        is_active=True,
    )
    db.add(qver)
    db.flush()
    pack = QualificationPack(
        version_id=qver.id,
        qp_code=f"{qual.code}-PK",
        title="Assistant Dressmaker QP",
    )
    db.add(pack)
    db.flush()
    nos = QualificationNOS(
        version_id=qver.id,
        nos_code="NOS-TAILOR-01",
        title="Pattern Cutting & Seam Construction",
        sort_order=1,
    )
    db.add(nos)
    db.flush()

    crit1 = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="PC-01",
        description="Cut fabric panels accurately following template allowance",
        scoring_type="NUMERIC",
        max_score=Decimal("3.00"),
        required_level=Decimal("2.00"),
        mandatory=True,
        safety_critical=False,
        sort_order=1,
    )
    crit2 = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="PC-02",
        description="Operate overlock machine safely wearing guard",
        scoring_type="PASS_FAIL",
        mandatory=True,
        safety_critical=True,
        allowed_outcomes=["PASS", "FAIL"],
        sort_order=2,
    )
    db.add_all([crit1, crit2])
    db.flush()

    rubric = Rubric(criterion_id=crit1.id, title="Tailoring Scale", notes="Official 0-3")
    db.add(rubric)
    db.flush()
    lvl_2 = RubricLevel(
        rubric_id=rubric.id,
        label="Demonstrated",
        description="Meets tolerance",
        score_value=Decimal("2.00"),
        sort_order=2,
    )
    db.add(lvl_2)
    db.flush()

    assn = AssessmentAssignment(
        worker_id=worker_p.id,
        assessor_id=assessor_p.id,
        qualification_id=qual.id,
        qualification_version_id=qver.id,
        mode="OFFLINE",
        venue="Chennai Assessment Bay",
        scheduled_at=now - timedelta(hours=3),
        started_at=now - timedelta(hours=2),
        submitted_at=now - timedelta(hours=1),
        duration_minutes=90,
        status="GAP_ANALYSIS_DONE",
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

    res1 = AssessmentResult(
        assignment_id=assn.id,
        task_id=task.id,
        criterion_id=crit1.id,
        score=Decimal("2.00"),
        entered_by=assessor_u.id,
        version=1,
    )
    res2 = AssessmentResult(
        assignment_id=assn.id,
        task_id=task.id,
        criterion_id=crit2.id,
        outcome="FAIL",
        entered_by=assessor_u.id,
        version=1,
    )
    obs1 = AssessorObservation(
        assignment_id=assn.id,
        task_id=task.id,
        criterion_id=crit2.id,
        author_id=assessor_u.id,
        text="CONFIDENTIAL_OBS_NOTE: Guard misaligned on second pass.",
    )
    db.add_all([res1, res2, obs1])
    db.flush()

    ev1 = Evidence(
        assignment_id=assn.id,
        worker_id=worker_p.id,
        task_id=task.id,
        criterion_id=crit1.id,
        type="VIDEO",
        storage_key=f"evidence/secret-storage-{uuid.uuid4().hex}.mp4",
        original_filename="cutting.mp4",
        sha256="a" * 64,
        size_bytes=12345,
        duration_sec=30,
        mime="video/mp4",
        captured_at=now - timedelta(hours=2),
        captured_by=assessor_u.id,
        device_id="dev-1",
        status="VERIFIED",
    )
    db.add(ev1)
    db.flush()
    db.add(
        EvidenceVerification(
            evidence_id=ev1.id,
            verifier_id=verifier_u.id,
            decision="VERIFIED",
            comment="Looks clean",
            created_at=now - timedelta(minutes=50),
        )
    )

    # Deliberately excluded rows that must NEVER leak into reports:
    # 1) ScoringFlag (P17 AI suggestion)
    db.add(
        ScoringFlag(
            assignment_id=assn.id,
            criterion_id=crit1.id,
            flag_type="UNUSUAL_PATTERN",
            severity="MEDIUM",
            explanation="EXCLUDED_AI_SCORING_FLAG_TEXT",
            evidence_ids=[ev1.id],
            input_fingerprint="f" * 64,
            engine_version="v1",
            status="OPEN",
        )
    )
    # 2) P20 consistency study row
    db.add(
        ReviewerAssignment(
            assignment_id=assn.id,
            reviewer_id=study_rev_u.id,
            original_assessor_user_id=assessor_u.id,
            assigned_by=admin.id,
            study_code=f"STU-{uuid.uuid4().hex[:8]}",
            condition="SKILLBRIDGE",
            role="SECOND",
            status="ASSIGNED",
        )
    )

    # 3) DRAFT skill-gap run (must NEVER be used) vs APPROVED gap run
    draft_gap = SkillGapRun(
        assignment_id=assn.id,
        worker_id=worker_p.id,
        qualification_id=qual.id,
        qualification_version_id=qver.id,
        run_number=1,
        status="SUPERSEDED",
        engine_version="v1",
        input_fingerprint="1" * 64,
        total_criteria=2,
        demonstrated_count=0,
        partially_demonstrated_count=0,
        gap_identified_count=2,
        pending_verification_count=0,
        generated_by=assessor_u.id,
    )
    approved_gap = SkillGapRun(
        assignment_id=assn.id,
        worker_id=worker_p.id,
        qualification_id=qual.id,
        qualification_version_id=qver.id,
        run_number=2,
        status="APPROVED",
        engine_version="v1",
        input_fingerprint="2" * 64,
        total_criteria=2,
        demonstrated_count=1,
        partially_demonstrated_count=0,
        gap_identified_count=1,
        pending_verification_count=0,
        data_quality_warning_count=1,
        generated_by=assessor_u.id,
        approved_by=assessor_u.id,
        approved_at=now - timedelta(minutes=20),
        acknowledge_pending=True,
        approval_comment="Acknowledged safety gap item cleanly.",
    )
    db.add_all([draft_gap, approved_gap])
    db.flush()

    db.add_all(
        [
            SkillGapResult(
                run_id=draft_gap.id,
                assignment_id=assn.id,
                criterion_id=crit1.id,
                nos_id=nos.id,
                status="GAP_IDENTIFIED",
                is_mandatory=True,
                is_safety_critical=False,
                critical=False,
                worker_reason_code="GAP_BELOW_STANDARD",
                explanation="EXCLUDED_DRAFT_GAP_TEXT",
                sort_order=1,
            ),
            SkillGapResult(
                run_id=approved_gap.id,
                assignment_id=assn.id,
                criterion_id=crit1.id,
                nos_id=nos.id,
                status="DEMONSTRATED",
                is_mandatory=True,
                is_safety_critical=False,
                critical=False,
                rubric_level_label=lvl_2.label,
                verified_evidence_ids=[ev1.id],
                worker_reason_code="DEMONSTRATED_MEETS_STANDARD",
                explanation="Recorded score 2.00 meets tolerance with verified evidence.",
                sort_order=1,
            ),
            SkillGapResult(
                run_id=approved_gap.id,
                assignment_id=assn.id,
                criterion_id=crit2.id,
                nos_id=nos.id,
                status="GAP_IDENTIFIED",
                is_mandatory=True,
                is_safety_critical=True,
                critical=True,
                critical_reason="Safety critical criterion not demonstrated",
                data_quality_warning="Score recorded with pending verification review",
                worker_reason_code="GAP_BELOW_STANDARD",
                explanation="Recorded FAIL score 0 requires guard training.",
                sort_order=2,
            ),
        ]
    )

    # 4) Approved TrainingPlan + TrainingEnrolment actor for COI testing
    prov = TrainingProvider(name="Coimbatore Skill Hub", location="Coimbatore", region="West")
    db.add(prov)
    db.flush()
    mod_ok = TrainingModule(
        code=f"MOD-OK-{uuid.uuid4().hex[:5]}",
        revision=1,
        is_latest=True,
        title="Overlock Machine Guard Safety",
        description="Safe operation module",
        duration_hours=Decimal("6.00"),
        mode="CLASSROOM",
        provider_id=prov.id,
        location="Coimbatore",
    )
    mod_unapproved = TrainingModule(
        code=f"MOD-NO-{uuid.uuid4().hex[:5]}",
        revision=1,
        is_latest=True,
        title="EXCLUDED_UNAPPROVED_MODULE",
        description="Rejected module",
        duration_hours=Decimal("4.00"),
        mode="ONLINE",
        provider_id=prov.id,
        location="Online",
    )
    db.add_all([mod_ok, mod_unapproved])
    db.flush()

    tplan = TrainingPlan(
        assignment_id=assn.id,
        worker_id=worker_p.id,
        skill_gap_run_id=approved_gap.id,
        plan_number=1,
        status="APPROVED",
        generated_by=assessor_u.id,
        generated_on_ist=now.date(),
        reviewed_by=assessor_u.id,
        reviewed_at=now - timedelta(minutes=15),
        engine_version="v1",
        input_fingerprint="3" * 64,
    )
    db.add(tplan)
    db.flush()
    rec_ok = TrainingRecommendation(
        plan_id=tplan.id,
        module_id=mod_ok.id,
        module_revision=1,
        rank=1,
        decision="APPROVED",
        decided_by=assessor_u.id,
    )
    rec_rej = TrainingRecommendation(
        plan_id=tplan.id,
        module_id=mod_unapproved.id,
        module_revision=1,
        rank=2,
        decision="REJECTED",
        decided_by=assessor_u.id,
    )
    db.add_all([rec_ok, rec_rej])
    db.flush()

    enrol = TrainingEnrolment(
        worker_id=worker_p.id,
        plan_recommendation_id=rec_ok.id,
        module_id=mod_ok.id,
        module_code=mod_ok.code,
        module_revision=1,
        status="ENROLLED",
        confirmed_by=training_rev_u.id,
        confirmed_at=now - timedelta(minutes=10),
    )
    db.add(enrol)
    db.flush()
    db.add(
        TrainingEnrolmentEvent(
            enrolment_id=enrol.id,
            from_status="REQUESTED",
            to_status="ENROLLED",
            actor_id=training_rev_u.id,
            role="ASSESSOR",
        )
    )
    db.commit()

    return {
        "admin": admin,
        "assessor_u": assessor_u,
        "worker_u": worker_u,
        "reviewer_u": reviewer_u,
        "verifier_u": verifier_u,
        "study_rev_u": study_rev_u,
        "training_rev_u": training_rev_u,
        "assn": assn,
        "ev1": ev1,
        "crit1": crit1,
        "crit2": crit2,
        "res1": res1,
    }


def test_p23_snapshot_determinism_exclusions_worker_redaction_and_pdfs(
    db_session: Session,
    monkeypatch: Any,
) -> None:
    # 1. Pure snapshot determinism + size cap
    base_crit = ReportCriterionInput(
        criterion_id=10,
        criterion_code="PC-01",
        criterion_description="Cut fabric accurately",
        nos_id=1,
        nos_code="N1",
        nos_title="Cutting",
        scoring_type="NUMERIC",
        mandatory=True,
        safety_critical=False,
        recorded_score=Decimal("2.00"),
        recorded_outcome=None,
        rubric_level_label="Demonstrated",
        result_version=1,
        competency_status="DEMONSTRATED",
        worker_reason_code="DEMONSTRATED_MEETS_STANDARD",
        explanation="Recorded 2.00 meets standard.",
        data_quality_warning=None,
        sort_order=1,
        verified_evidence_refs=(
            ReportEvidenceRefInput(
                evidence_id=5,
                evidence_type="VIDEO",
                verification_status="VERIFIED",
                verified_at="2026-12-09T05:00:00+00:00",
            ),
        ),
    )
    snap_in = ReportSnapshotInput(
        assignment_id=1,
        assignment_mode="OFFLINE",
        assignment_venue="Hall A",
        scheduled_at="2026-12-09T04:00:00+00:00",
        started_at="2026-12-09T04:10:00+00:00",
        submitted_at="2026-12-09T04:45:00+00:00",
        worker_display_name="Lakshmi",
        worker_trade="Tailoring",
        worker_preferred_language="ta",
        assessor_display_name="Assessor A",
        qualification_id=1,
        qualification_code="QP-1",
        qualification_title="Tailoring",
        qualification_version_id=1,
        qualification_version="v1",
        nsqf_level=4,
        is_illustrative=True,
        gap_run_id=9,
        gap_run_number=2,
        gap_engine_version="v1",
        gap_approved_at="2026-12-09T05:10:00+00:00",
        gap_acknowledge_pending=False,
        gap_approval_comment=None,
        total_criteria=1,
        demonstrated_count=1,
        partially_demonstrated_count=0,
        gap_identified_count=0,
        pending_verification_count=0,
        data_quality_warning_count=0,
        criteria=(base_crit,),
        observations=(
            ReportObservationInput(
                observation_id=1,
                task_id=1,
                criterion_id=10,
                text="A" * 1500,
                created_at="2026-12-09T04:30:00+00:00",
            ),
        ),
        max_observations=200,
        observation_max_length=1000,
    )
    out1 = build_report_snapshots(snap_in)
    out2 = build_report_snapshots(snap_in)
    assert out1.content_hash == out2.content_hash
    assert len(out1.reviewer_snapshot["observations"][0]["text"]) <= 1000

    # Render Tamil worker PDF and inspect with pypdf
    ta_pdf = render_report_pdf(
        audience="WORKER",
        report_id=42,
        version=1,
        content_hash=out1.content_hash,
        snapshot=out1.worker_snapshot,
        generated_at=datetime.now(UTC),
        is_final=True,
        verify_url="http://localhost:5173/verify/testtoken1234567890",
    )
    reader = PdfReader(io.BytesIO(ta_pdf))
    assert len(reader.pages) >= 1
    extracted = "\n".join((p.extract_text() or "") for p in reader.pages)
    assert out1.content_hash[:24] in extracted
    assert "This report supports the official decision" in extracted
    assert "http://localhost:5173/verify/testtoken1234567890" in extracted
    assert "X-Amz-Signature" not in extracted

    # 2. Integration: generation exclusions, idempotence, failure retry & new version on change
    data = _seed_full_assessment_fixture(db_session, worker_lang="ta")
    storage = _InMemoryObjectStorage()
    testing_session = sessionmaker(bind=db_session.get_bind(), expire_on_commit=False)
    test_app = create_app()

    def _override_db() -> Any:
        with testing_session() as s:
            yield s

    test_app.dependency_overrides[get_db] = _override_db
    test_app.dependency_overrides[get_object_storage] = lambda: storage

    should_fail = {"flag": False}

    def _dispatcher(report_id: int) -> None:
        from app.modules.reports.service import ReportService

        with testing_session() as ds:
            if should_fail["flag"]:
                rep = ds.scalar(
                    select(AssessmentReport).where(AssessmentReport.id == report_id)
                )
                assert rep is not None
                rep.pdf_status = "FAILED"
                rep.failure_reason = "Simulated PDF renderer crash"
                ds.commit()
                return
            ReportService(ds, storage=storage).process_report_pdf(report_id)

    monkeypatch.setattr("app.modules.reports.service._default_pdf_dispatcher", _dispatcher)

    try:
        client = TestClient(test_app)
        assn: AssessmentAssignment = data["assn"]
        assessor_h = _auth_header(client, data["assessor_u"])
        worker_h = _auth_header(client, data["worker_u"])
        admin_h = _auth_header(client, data["admin"])

        # Worker gets 403 on generate
        assert client.post(
            f"/api/v1/reports/assessments/{assn.id}/generate", headers=worker_h
        ).status_code == 403

        # Requires GAP_ANALYSIS_DONE
        assn.status = "UNDER_REVIEW"
        db_session.commit()
        assert client.post(
            f"/api/v1/reports/assessments/{assn.id}/generate", headers=assessor_h
        ).status_code == 409
        assn.status = "GAP_ANALYSIS_DONE"
        db_session.commit()

        # First generation with simulated failure -> retry recovers cleanly
        should_fail["flag"] = True
        r_fail = client.post(
            f"/api/v1/reports/assessments/{assn.id}/generate", headers=assessor_h
        )
        assert r_fail.status_code == 201, r_fail.text
        rep_id = r_fail.json()["data"]["id"]
        assert r_fail.json()["data"]["pdf_status"] == "FAILED"

        # Submit blocked while pdf_status != READY
        assert client.post(
            f"/api/v1/reports/{rep_id}/submit",
            headers=assessor_h,
            json={"acknowledge": True, "expected_version": 1},
        ).status_code == 409

        # Retry PDF (by admin or assessor) succeeds
        should_fail["flag"] = False
        r_retry = client.post(f"/api/v1/reports/{rep_id}/retry-pdf", headers=admin_h)
        assert r_retry.status_code == 200, r_retry.text
        assert r_retry.json()["data"]["pdf_status"] == "READY"
        assert r_retry.json()["data"]["pdf_sha256"]

        # Regenerating with identical upstream data is idempotent (still v1)
        r_idem = client.post(
            f"/api/v1/reports/assessments/{assn.id}/generate", headers=assessor_h
        )
        assert r_idem.status_code == 201
        assert r_idem.json()["data"]["version"] == 1
        assert r_idem.json()["data"]["content_hash"] == r_fail.json()["data"]["content_hash"]

        # Verify PDF bytes cleanly via pypdf: NO QR yet (status != FINAL), NO storage URLs
        rev_key = db_session.scalar(
            select(AssessmentReport.pdf_storage_key).where(AssessmentReport.id == rep_id)
        )
        assert rev_key is not None
        draft_reader = PdfReader(io.BytesIO(storage.objects[rev_key]))
        draft_txt = "\n".join((p.extract_text() or "") for p in draft_reader.pages)
        assert "This report supports the official decision" in draft_txt
        assert "/verify/" not in draft_txt
        assert "X-Amz-Signature" not in draft_txt
        assert "secret-storage" not in draft_txt

        # Verify exclusions & worker snapshot redaction on DB row
        rep_row = db_session.scalar(select(AssessmentReport).where(AssessmentReport.id == rep_id))
        assert rep_row is not None
        rev_str = str(rep_row.reviewer_snapshot)
        assert "EXCLUDED_AI_SCORING_FLAG_TEXT" not in rev_str
        assert "EXCLUDED_DRAFT_GAP_TEXT" not in rev_str
        assert "EXCLUDED_UNAPPROVED_MODULE" not in rev_str
        assert "Secret Home Address Line 1" not in rev_str
        assert "CONFIDENTIAL_OBS_NOTE" in rev_str

        wrk_str = str(rep_row.worker_snapshot)
        assert "CONFIDENTIAL_OBS_NOTE" not in wrk_str
        assert "Recorded FAIL" not in wrk_str
        assert "2.00" not in wrk_str
        assert f"EV#{data['ev1'].id}" not in wrk_str
        assert "Overlock Machine Guard Safety" in wrk_str

        # Adding new observation changes inputs -> creates v2, marks v1 SUPERSEDED
        first_task_id = db_session.scalar(
            select(AssessmentTask.id).where(AssessmentTask.assignment_id == assn.id)
        )
        db_session.add(
            AssessorObservation(
                assignment_id=assn.id,
                task_id=first_task_id,  # type: ignore[arg-type]
                criterion_id=data["crit1"].id,
                author_id=data["assessor_u"].id,
                text="Additional approved observation.",
            )
        )
        db_session.commit()
        r_v2 = client.post(
            f"/api/v1/reports/assessments/{assn.id}/generate", headers=assessor_h
        )
        assert r_v2.status_code == 201
        assert r_v2.json()["data"]["version"] == 2
        assert r_v2.json()["data"]["content_hash"] != r_idem.json()["data"]["content_hash"]
        db_session.expire_all()
        v1_after = db_session.scalar(select(AssessmentReport).where(AssessmentReport.id == rep_id))
        assert v1_after is not None and v1_after.status == "SUPERSEDED"
    finally:
        test_app.dependency_overrides.clear()


def test_p23_submit_withdraw_coi_concurrency_and_non_mutation(
    db_session: Session,
    monkeypatch: Any,
) -> None:
    data = _seed_full_assessment_fixture(db_session)
    storage = _InMemoryObjectStorage()
    testing_session = sessionmaker(bind=db_session.get_bind(), expire_on_commit=False)
    test_app = create_app()

    def _override_db() -> Any:
        with testing_session() as s:
            yield s

    test_app.dependency_overrides[get_db] = _override_db
    test_app.dependency_overrides[get_object_storage] = lambda: storage

    def _dispatcher(report_id: int) -> None:
        from app.modules.reports.service import ReportService

        with testing_session() as ds:
            ReportService(ds, storage=storage).process_report_pdf(report_id)

    monkeypatch.setattr("app.modules.reports.service._default_pdf_dispatcher", _dispatcher)

    try:
        client = TestClient(test_app)
        assn: AssessmentAssignment = data["assn"]
        admin_h = _auth_header(client, data["admin"])
        assessor_h = _auth_header(client, data["assessor_u"])
        reviewer_h = _auth_header(client, data["reviewer_u"])

        # Promote test COI users to AWARDING_REVIEWER-role separate check vs COI rejection
        # 1) Non-AWARDING_REVIEWER (ADMIN / ASSESSOR) cannot be assigned
        assert (
            client.post(
                f"/api/v1/reports/admin/assignments/{assn.id}/reviewers",
                headers=admin_h,
                json={"reviewer_user_id": data["admin"].id},
            ).status_code
            == 400
        )

        # 2) Check COI at assignment time (even if role were AWARDING_REVIEWER)
        rev_role = AuthRepository(db_session).ensure_role("AWARDING_REVIEWER")
        data["verifier_u"].role_id = rev_role.id
        data["study_rev_u"].role_id = rev_role.id
        data["training_rev_u"].role_id = rev_role.id
        db_session.commit()
        for conflicted_key in ("verifier_u", "study_rev_u", "training_rev_u"):
            resp_coi = client.post(
                f"/api/v1/reports/admin/assignments/{assn.id}/reviewers",
                headers=admin_h,
                json={"reviewer_user_id": data[conflicted_key].id},
            )
            assert resp_coi.status_code == 409, f"{conflicted_key} should hit COI: {resp_coi.text}"

        # Generate + acknowledge validation + submit BEFORE reviewer assignment
        gen = client.post(
            f"/api/v1/reports/assessments/{assn.id}/generate", headers=assessor_h
        ).json()["data"]
        rep_id = gen["id"]

        assert (
            client.post(
                f"/api/v1/reports/{rep_id}/submit",
                headers=assessor_h,
                json={"acknowledge": False, "expected_version": 1},
            ).status_code
            == 400
        )
        sub = client.post(
            f"/api/v1/reports/{rep_id}/submit",
            headers=assessor_h,
            json={"acknowledge": True, "expected_version": 1},
        )
        assert sub.status_code == 200
        assert sub.json()["data"]["awaiting_reviewer_assignment"] is True

        # Admin list flags awaiting_reviewer_assignment cleanly
        admin_rows = client.get("/api/v1/reports/admin/list", headers=admin_h).json()["data"]
        assert any(
            r["report_id"] == rep_id and r["awaiting_reviewer_assignment"] for r in admin_rows
        )

        # Withdraw atomically resets to GAP_ANALYSIS_DONE + SUPERSEDED
        wd = client.post(f"/api/v1/reports/{rep_id}/withdraw", headers=assessor_h)
        assert wd.status_code == 200
        assert wd.json()["data"]["status"] == "SUPERSEDED"
        assert wd.json()["data"]["assignment_status"] == "GAP_ANALYSIS_DONE"

        # Generate & submit v2 cleanly after assigning valid independent reviewer
        gen2 = client.post(
            f"/api/v1/reports/assessments/{assn.id}/generate", headers=assessor_h
        ).json()["data"]
        rep2_id = gen2["id"]
        assert gen2["version"] == 2

        assign_ok = client.post(
            f"/api/v1/reports/admin/assignments/{assn.id}/reviewers",
            headers=admin_h,
            json={"reviewer_user_id": data["reviewer_u"].id},
        )
        assert assign_ok.status_code == 200

        # Submit report v2 -> reviewer pool gets minimal notification WITHOUT worker name
        sub2 = client.post(
            f"/api/v1/reports/{rep2_id}/submit",
            headers=assessor_h,
            json={"acknowledge": True, "expected_version": 2},
        )
        assert sub2.status_code == 200
        rev_notifs = list(
            db_session.scalars(
                select(Notification).where(Notification.user_id == data["reviewer_u"].id)
            ).all()
        )
        assert rev_notifs and rev_notifs[-1].body == "A report is awaiting your review."
        assert "Lakshmi" not in rev_notifs[-1].body

        # ADMIN always gets 403 on decision; unassigned reviewer gets 403
        other_rev = _create_user(db_session, role="AWARDING_REVIEWER", name="Unassigned Rev")
        db_session.commit()
        other_rev_h = _auth_header(client, other_rev)
        assert (
            client.post(
                f"/api/v1/reports/{rep2_id}/decision",
                headers=admin_h,
                json={"decision": "APPROVED", "expected_version": 2},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/reports/{rep2_id}/decision",
                headers=other_rev_h,
                json={"decision": "APPROVED", "expected_version": 2},
            ).status_code
            == 403
        )

        # Decision validations: REJECTED requires comment;
        # HTML rejected in comment_for_worker; stale version 409
        assert (
            client.post(
                f"/api/v1/reports/{rep2_id}/decision",
                headers=reviewer_h,
                json={"decision": "REJECTED", "comment": "", "expected_version": 2},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/reports/{rep2_id}/decision",
                headers=reviewer_h,
                json={
                    "decision": "APPROVED",
                    "comment_for_worker": "<script>alert(1)</script>",
                    "expected_version": 2,
                },
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/reports/{rep2_id}/decision",
                headers=reviewer_h,
                json={"decision": "APPROVED", "expected_version": 1},
            ).status_code
            == 409
        )

        # Snapshot pre-decision upstream counts to prove non-mutation
        pre_res_score = db_session.scalar(
            select(AssessmentResult.score).where(AssessmentResult.id == data["res1"].id)
        )
        pre_ev_status = db_session.scalar(
            select(Evidence.status).where(Evidence.id == data["ev1"].id)
        )

        # Concurrent race: withdraw vs decision -> row lock guarantees exactly one wins!
        def _call_decision() -> int:
            c2 = TestClient(test_app)
            return c2.post(
                f"/api/v1/reports/{rep2_id}/decision",
                headers=reviewer_h,
                json={
                    "decision": "REASSESSMENT_REQUIRED",
                    "comment": "INTERNAL_REVIEWER_ONLY_NOTE",
                    "comment_for_worker": (
                        "Please practise overlock guard setup before reassessment."
                    ),
                    "expected_version": 2,
                },
            ).status_code

        def _call_withdraw() -> int:
            c3 = TestClient(test_app)
            return c3.post(
                f"/api/v1/reports/{rep2_id}/withdraw", headers=assessor_h
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_dec = pool.submit(_call_decision)
            f_wd = pool.submit(_call_withdraw)
            codes = sorted([f_dec.result(), f_wd.result()])

        assert codes == [200, 409], f"Expected exactly one win and one 409, got {codes}"

        # Ensure if withdraw won the timing race, decide after re-submit so we verify DB constraints
        db_session.expire_all()
        rep2_after = db_session.scalar(
            select(AssessmentReport).where(AssessmentReport.id == rep2_id)
        )
        assert rep2_after is not None
        if rep2_after.status == "SUPERSEDED":
            gen3 = client.post(
                f"/api/v1/reports/assessments/{assn.id}/generate", headers=assessor_h
            ).json()["data"]
            rep2_id = gen3["id"]
            client.post(
                f"/api/v1/reports/{rep2_id}/submit",
                headers=assessor_h,
                json={"acknowledge": True, "expected_version": gen3["version"]},
            )
            dec_ok = client.post(
                f"/api/v1/reports/{rep2_id}/decision",
                headers=reviewer_h,
                json={
                    "decision": "REASSESSMENT_REQUIRED",
                    "comment": "INTERNAL_REVIEWER_ONLY_NOTE",
                    "comment_for_worker": (
                        "Please practise overlock guard setup before reassessment."
                    ),
                    "expected_version": gen3["version"],
                },
            )
            assert dec_ok.status_code == 200

        # Non-mutation verified
        db_session.expire_all()
        assert (
            db_session.scalar(
                select(AssessmentResult.score).where(AssessmentResult.id == data["res1"].id)
            )
            == pre_res_score
        )
        assert (
            db_session.scalar(
                select(Evidence.status).where(Evidence.id == data["ev1"].id)
            )
            == pre_ev_status
        )

        # Direct DB constraint prevents second FINAL decision per assignment
        dec_row = db_session.scalar(
            select(ReportDecision).where(ReportDecision.assignment_id == assn.id)
        )
        assert dec_row is not None
        dup_dec = ReportDecision(
            report_id=rep_id,
            assignment_id=assn.id,
            decision="APPROVED",
            decided_by=data["reviewer_u"].id,
            decider_role="AWARDING_REVIEWER",
        )
        db_session.add(dup_dec)
        try:
            db_session.flush()
            raise AssertionError("Expected IntegrityError for second decision on same assignment")
        except IntegrityError:
            db_session.rollback()

        # Worker notification contains ZERO outcome or comment
        w_notifs = list(
            db_session.scalars(
                select(Notification).where(Notification.user_id == data["worker_u"].id)
            ).all()
        )
        assert any(n.body == "A decision on your assessment has been recorded." for n in w_notifs)
        assert all(
            "REASSESSMENT_REQUIRED" not in n.body and "INTERNAL_REVIEWER_ONLY_NOTE" not in n.body
            for n in w_notifs
        )
    finally:
        test_app.dependency_overrides.clear()


def test_p23_worker_downloads_public_verify_enumeration_mfa_and_revocation(
    db_session: Session,
    monkeypatch: Any,
) -> None:
    data = _seed_full_assessment_fixture(db_session, worker_lang="ta")
    storage = _InMemoryObjectStorage()
    testing_session = sessionmaker(bind=db_session.get_bind(), expire_on_commit=False)
    test_app = create_app()

    def _override_db() -> Any:
        with testing_session() as s:
            yield s

    test_app.dependency_overrides[get_db] = _override_db
    test_app.dependency_overrides[get_object_storage] = lambda: storage

    captured_verify_urls: list[str] = []
    orig_render = render_report_pdf

    def _spy_render(**kwargs: Any) -> bytes:
        if kwargs.get("verify_url"):
            captured_verify_urls.append(str(kwargs["verify_url"]))
        return orig_render(**kwargs)

    monkeypatch.setattr("app.modules.reports.service.render_report_pdf", _spy_render)

    def _dispatcher(report_id: int) -> None:
        from app.modules.reports.service import ReportService

        with testing_session() as ds:
            ReportService(ds, storage=storage).process_report_pdf(report_id)

    monkeypatch.setattr("app.modules.reports.service._default_pdf_dispatcher", _dispatcher)

    try:
        client = TestClient(test_app)
        assn: AssessmentAssignment = data["assn"]
        admin_h = _auth_header(client, data["admin"])
        assessor_h = _auth_header(client, data["assessor_u"])
        reviewer_h = _auth_header(client, data["reviewer_u"])
        worker_h = _auth_header(client, data["worker_u"])

        # Worker sees empty reports before FINAL decision
        assert client.get("/api/v1/workers/me/reports", headers=worker_h).json()["data"] == []

        client.post(
            f"/api/v1/reports/admin/assignments/{assn.id}/reviewers",
            headers=admin_h,
            json={"reviewer_user_id": data["reviewer_u"].id},
        )
        gen = client.post(
            f"/api/v1/reports/assessments/{assn.id}/generate", headers=assessor_h
        ).json()["data"]
        rep_id = gen["id"]
        client.post(
            f"/api/v1/reports/{rep_id}/submit",
            headers=assessor_h,
            json={"acknowledge": True, "expected_version": 1},
        )

        # Before decision -> /workers/me/assessments shows "Awaiting decision"
        w_assns = client.get("/api/v1/workers/me/assessments", headers=worker_h).json()["data"]
        assert w_assns[0]["approval_status_label"] == "Awaiting decision"
        # Worker cannot download PDF before FINAL decision
        assert (
            client.get(f"/api/v1/reports/{rep_id}/download-worker", headers=worker_h).status_code
            == 403
        )

        # Record APPROVED decision -> generates FINAL PDFs + verification token
        dec = client.post(
            f"/api/v1/reports/{rep_id}/decision",
            headers=reviewer_h,
            json={
                "decision": "APPROVED",
                "comment": "SECRET_INTERNAL_COMMENT",
                "comment_for_worker": "Well done on cutting accuracy.",
                "expected_version": 1,
            },
        )
        assert dec.status_code == 200, dec.text
        assert dec.json()["data"]["status"] == "FINAL"
        assert dec.json()["data"]["worker_pdf_sha256"]
        assert captured_verify_urls
        raw_token = captured_verify_urls[0].rsplit("/", 1)[-1]
        assert len(raw_token) >= 32  # >= 192 bits random URL-safe

        # Token stored strictly as hash in DB
        tok_row = db_session.scalar(
            select(VerificationToken).where(VerificationToken.report_id == rep_id)
        )
        assert tok_row is not None
        assert tok_row.token_hash == hash_token(raw_token)
        assert tok_row.token_hash != raw_token

        # Worker now sees neutral final report without internal comment/scores/observations
        w_reports = client.get("/api/v1/workers/me/reports", headers=worker_h).json()["data"]
        assert len(w_reports) == 1
        assert "Approved" in w_reports[0]["neutral_decision_label"]
        assert w_reports[0]["comment_for_worker"] == "Well done on cutting accuracy."
        assert "SECRET_INTERNAL_COMMENT" not in str(w_reports[0])
        assert "CONFIDENTIAL_OBS_NOTE" not in str(w_reports[0])

        w_assns_after = client.get(
            "/api/v1/workers/me/assessments", headers=worker_h
        ).json()["data"]
        assert w_assns_after[0]["approval_status_label"] == "Decision recorded"

        # Worker gets 403 on reviewer PDF download; gets 200 signed URL on worker PDF download
        assert (
            client.get(f"/api/v1/reports/{rep_id}/download", headers=worker_h).status_code == 403
        )
        dl_w = client.get(f"/api/v1/reports/{rep_id}/download-worker", headers=worker_h)
        assert dl_w.status_code == 200
        dl_url = dl_w.json()["data"]["url"]
        assert "X-Amz-Signature" in dl_url

        # Signed URL itself is NEVER stored in AuditLog
        audit_rows = list(db_session.scalars(select(AuditLog)).all())
        assert all("X-Amz-Signature" not in str(a.new_value or {}) for a in audit_rows)

        # Public verify returns minimal fields, no names/IDs/scores, Cache-Control: no-store
        ver_ok = client.get(f"/api/v1/verify/{raw_token}")
        assert ver_ok.status_code == 200, ver_ok.text
        assert ver_ok.headers.get("cache-control") == "no-store"
        assert "noindex" in (ver_ok.headers.get("x-robots-tag") or "").lower()
        assert not ver_ok.cookies
        vdata = ver_ok.json()["data"]
        assert vdata["report_id"] == rep_id
        assert vdata["neutral_decision_label"] == "Approved"
        assert vdata["content_hash"] == gen["content_hash"]
        assert vdata["pdf_sha256"]
        assert vdata["worker_pdf_sha256"]
        assert "Lakshmi" not in str(vdata)
        assert "Assessor" not in str(vdata)

        # Lookup audit recorded counts/outcome ONLY with NO IP stored
        ver_audit = db_session.scalar(
            select(AuditLog)
            .where(AuditLog.action == "REPORT_VERIFICATION_LOOKUP")
            .order_by(AuditLog.id.desc())
        )
        assert ver_audit is not None
        assert ver_audit.ip is None
        assert ver_audit.device is None

        # Unknown, revoked, and expired tokens return identical uniform 404 body (no enumeration)
        unknown_resp = client.get(f"/api/v1/verify/{'x' * 40}")
        assert unknown_resp.status_code == 404
        assert unknown_resp.headers.get("cache-control") == "no-store"

        # Revoke token via admin -> identical 404
        rev_resp = client.post(
            f"/api/v1/reports/admin/tokens/{tok_row.id}/revoke", headers=admin_h
        )
        assert rev_resp.status_code == 200
        revoked_lookup = client.get(f"/api/v1/verify/{raw_token}")
        assert revoked_lookup.status_code == 404
        assert revoked_lookup.json()["error"]["message"] == unknown_resp.json()["error"]["message"]

        # Unrevoke & expire token -> identical 404
        tok_row.revoked_at = None
        tok_row.expires_at = datetime.now(UTC) - timedelta(days=1)
        db_session.commit()
        expired_lookup = client.get(f"/api/v1/verify/{raw_token}")
        assert expired_lookup.status_code == 404
        assert expired_lookup.json()["error"]["message"] == unknown_resp.json()["error"]["message"]

        # Public verify rate limit returns 429 & honors TRUSTED_PROXY_IPS safely
        # (4 verify calls have already run under this testclient IP cleanly)
        monkeypatch.setattr(settings, "REPORT_VERIFY_RATE_LIMIT_PER_MINUTE", 6)
        monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", "")
        assert client.get(f"/api/v1/verify/{'y' * 32}").status_code == 404
        assert client.get(f"/api/v1/verify/{'y' * 32}").status_code == 404
        assert client.get(f"/api/v1/verify/{'y' * 32}").status_code == 429
        # Untrusted X-Forwarded-For cannot spoof past rate limit when TRUSTED_PROXY_IPS is empty
        assert (
            client.get(
                f"/api/v1/verify/{'y' * 32}", headers={"X-Forwarded-For": "198.51.100.7"}
            ).status_code
            == 429
        )
        # When direct proxy peer IP is in TRUSTED_PROXY_IPS,
        # real forwarded client IP gets its own bucket
        monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", "10.0.0.5")
        proxy_client = TestClient(test_app, client=("10.0.0.5", 50000))
        assert (
            proxy_client.get(
                f"/api/v1/verify/{'y' * 32}", headers={"X-Forwarded-For": "198.51.100.8"}
            ).status_code
            == 404
        )

        # MFA requirement respected on AWARDING_REVIEWER created via /admin/users
        monkeypatch.setattr(settings, "REQUIRE_ADMIN_ASSESSOR_MFA", True)
        created_rev = client.post(
            "/api/v1/admin/users",
            headers=admin_h,
            json={
                "name": "MFA Reviewer",
                "email": f"mfa_rev_{uuid.uuid4().hex[:6]}@example.com",
                "password": "ReviewerPassword!2026",
                "role": "AWARDING_REVIEWER",
            },
        )
        assert created_rev.status_code == 201, created_rev.text
        rev_email = created_rev.json()["data"]["email"]
        # Blocked before MFA setup
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"identifier": rev_email, "password": "ReviewerPassword!2026"},
            ).status_code
            == 403
        )
        # Enroll MFA cleanly & log in with TOTP
        mfa_user = db_session.scalar(select(User).where(User.email == rev_email))
        assert mfa_user is not None
        secret = pyotp.random_base32()
        mfa_user.mfa_secret = secret
        mfa_user.mfa_enabled = True
        db_session.commit()
        assert (
            client.post(
                "/api/v1/auth/login",
                json={
                    "identifier": rev_email,
                    "password": "ReviewerPassword!2026",
                    "totp_code": pyotp.TOTP(secret).now(),
                },
            ).status_code
            == 200
        )
    finally:
        test_app.dependency_overrides.clear()
