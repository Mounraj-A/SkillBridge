from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token
from app.core.storage import get_object_storage
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentTask,
)
from app.modules.assessors.models import AssessorCredential, AssessorProfile
from app.modules.evidence.models import (
    Evidence,
    EvidenceAccessLog,
    EvidenceSegment,
    EvidenceVerification,
)
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.quality.models import (
    AssessorReview,
    ReviewerAssignment,
)
from app.modules.users.models import Role, User
from app.modules.workers.models import Consent, WorkerProfile
from scripts.simulate_consistency_study import simulate_consistency_study


class _MemoryStorage:
    """Minimal ObjectStorage double capturing playback presigned URL calls."""

    def __init__(self) -> None:
        self.presigned_calls: list[dict[str, object]] = []

    def generate_presigned_get_url(
        self,
        *,
        key: str,
        mime_type: str,
        original_filename: str,
        expires_in_seconds: int = 180,
        force_attachment: bool = False,
    ) -> str:
        self.presigned_calls.append(
            {
                "key": key,
                "mime_type": mime_type,
                "original_filename": original_filename,
                "expires_in_seconds": expires_in_seconds,
                "force_attachment": force_attachment,
            }
        )
        return f"https://minio.test/bucket/{key}?expires={expires_in_seconds}"


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p20"}


def _ensure_role(db: Session, role_name: str) -> Role:
    r = db.scalar(select(Role).where(Role.name == role_name))
    if r is None:
        r = Role(name=role_name, description=f"{role_name} role")
        db.add(r)
        db.flush()
    return r


def _make_user(db: Session, *, name: str, role: str, email: str) -> User:
    role_obj = _ensure_role(db, role)
    u = User(
        name=name,
        email=email,
        role_id=role_obj.id,
        status="ACTIVE",
        language="en",
        otp_verified=True,
    )
    db.add(u)
    db.flush()
    return u


def _make_assessor(
    db: Session,
    *,
    name: str,
    email: str,
    trades: list[str] | None = None,
    verified_credential: bool = True,
) -> tuple[User, AssessorProfile]:
    u = _make_user(db, name=name, role="ASSESSOR", email=email)
    prof = AssessorProfile(
        user_id=u.id,
        trade_specialisations=trades or ["Apparel", "Tailoring"],
        region="Coimbatore",
        active=True,
    )
    db.add(prof)
    db.flush()
    if verified_credential:
        now = datetime.now(UTC)
        admin_id = u.id
        db.add(
            AssessorCredential(
                assessor_id=prof.id,
                name="Trade Assessor Licence",
                credential_type="SECTOR_LICENCE",
                issuer="NCVET",
                valid_from=now - timedelta(days=90),
                valid_until=now + timedelta(days=365),
                status="VERIFIED",
                verified_by=admin_id,
                verified_at=now,
            )
        )
        db.flush()
    return u, prof


def _setup_completed_assessment(
    db: Session,
    *,
    grant_research: bool = True,
    grant_media: bool = True,
) -> dict[str, object]:
    admin = _make_user(
        db, name="Quality Admin", role="ADMIN", email=f"admin-{uuid.uuid4().hex[:6]}@t.local"
    )
    orig_user, orig_prof = _make_assessor(
        db,
        name="Original Assessor",
        email=f"orig-{uuid.uuid4().hex[:6]}@t.local",
    )
    sec_user, sec_prof = _make_assessor(
        db,
        name="Reviewer One",
        email=f"rev1-{uuid.uuid4().hex[:6]}@t.local",
    )
    third_user, _ = _make_assessor(
        db,
        name="Reviewer Two",
        email=f"rev2-{uuid.uuid4().hex[:6]}@t.local",
    )
    verifier_user, _ = _make_assessor(
        db,
        name="Evidence Verifier",
        email=f"verif-{uuid.uuid4().hex[:6]}@t.local",
    )
    wrong_trade_user, _ = _make_assessor(
        db,
        name="Plumbing Assessor",
        email=f"plumb-{uuid.uuid4().hex[:6]}@t.local",
        trades=["Plumbing"],
    )

    w_user = _make_user(
        db, name="Worker Priya", role="WORKER", email=f"w-{uuid.uuid4().hex[:6]}@t.local"
    )
    w_prof = WorkerProfile(
        user_id=w_user.id,
        trade="Tailoring",
        years_experience=5.0,
        location="Coimbatore",
        preferred_language="en",
    )
    db.add(w_prof)
    db.flush()

    if grant_research:
        db.add(
            Consent(
                user_id=w_user.id,
                consent_type="RESEARCH",
                version="v1",
                granted=True,
            )
        )
    if grant_media:
        db.add(
            Consent(
                user_id=w_user.id,
                consent_type="MEDIA",
                version="v1",
                granted=True,
            )
        )

    qual = Qualification(
        code=f"QP-TEST-{uuid.uuid4().hex[:6]}",
        title="Apparel Tailor QP",
        nsqf_level=4,
        sector="Apparel",
        status="ACTIVE",
        is_illustrative=False,
    )
    db.add(qual)
    db.flush()
    qv = QualificationVersion(
        qualification_id=qual.id,
        version="v1",
        status="ACTIVE",
        is_active=True,
        effective_from=datetime.now(UTC) - timedelta(days=30),
        embedding_status="DONE",
    )
    db.add(qv)
    db.flush()
    nos = QualificationNOS(
        version_id=qv.id,
        nos_code="NOS-01",
        title="Garment Stitching",
        sort_order=1,
    )
    db.add(nos)
    db.flush()

    c_disc = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="CRIT-DISC",
        description="Seam alignment rubric check",
        max_score=Decimal("3.00"),
        required_level=Decimal("2.00"),
        mandatory=True,
        safety_critical=False,
        scoring_type="NUMERIC",
        sort_order=1,
    )
    c_cont = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="CRIT-CONT",
        description="Continuous dimensional accuracy",
        max_score=Decimal("100.00"),
        required_level=Decimal("70.00"),
        mandatory=True,
        safety_critical=False,
        scoring_type="NUMERIC",
        sort_order=2,
    )
    c_pf = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="CRIT-PF",
        description="Needle guard safety check",
        mandatory=True,
        safety_critical=True,
        scoring_type="PASS_FAIL",
        allowed_outcomes=["PASS", "FAIL"],
        sort_order=3,
    )
    db.add_all([c_disc, c_cont, c_pf])
    db.flush()

    rubric = Rubric(
        criterion_id=c_disc.id,
        title="Seam Alignment Rubric",
        notes="Inspect stitch spacing.",
    )
    db.add(rubric)
    db.flush()
    for idx, (lbl, val) in enumerate(
        [
            ("Poor", Decimal("0")),
            ("Fair", Decimal("1")),
            ("Good", Decimal("2")),
            ("Great", Decimal("3")),
        ]
    ):
        db.add(
            RubricLevel(
                rubric_id=rubric.id,
                label=lbl,
                description=f"{lbl} seam",
                score_value=val,
                sort_order=idx,
            )
        )

    assn = AssessmentAssignment(
        worker_id=w_prof.id,
        assessor_id=orig_prof.id,
        qualification_id=qual.id,
        qualification_version_id=qv.id,
        mode="ONLINE",
        status="SUBMITTED_BY_ASSESSOR",
        started_at=datetime.now(UTC) - timedelta(days=3),
        submitted_at=datetime.now(UTC) - timedelta(days=1),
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

    res_disc = AssessmentResult(
        assignment_id=assn.id,
        criterion_id=c_disc.id,
        task_id=task.id,
        score=Decimal("2.00"),
        outcome=None,
        observation="Good stitch",
        entered_by=orig_user.id,
    )
    res_cont = AssessmentResult(
        assignment_id=assn.id,
        criterion_id=c_cont.id,
        task_id=task.id,
        score=Decimal("82.00"),
        outcome=None,
        observation="Accurate cut",
        entered_by=orig_user.id,
    )
    res_pf = AssessmentResult(
        assignment_id=assn.id,
        criterion_id=c_pf.id,
        task_id=task.id,
        score=None,
        outcome="PASS",
        observation="Guard closed",
        entered_by=orig_user.id,
    )
    db.add_all([res_disc, res_cont, res_pf])

    ev_verified = Evidence(
        assignment_id=assn.id,
        worker_id=w_prof.id,
        task_id=task.id,
        criterion_id=c_disc.id,
        type="VIDEO",
        storage_key=f"evidence/orig/{uuid.uuid4().hex}.mp4",
        playback_key=f"evidence/playback/{uuid.uuid4().hex}.mp4",
        original_filename="stitching.mp4",
        sha256="a" * 64,
        size_bytes=102400,
        duration_sec=35,
        mime="video/mp4",
        captured_at=datetime.now(UTC) - timedelta(days=2),
        captured_by=orig_user.id,
        device_id="tablet-1",
        status="VERIFIED",
    )
    ev_unverified = Evidence(
        assignment_id=assn.id,
        worker_id=w_prof.id,
        task_id=task.id,
        criterion_id=c_cont.id,
        type="VIDEO",
        storage_key=f"evidence/orig/{uuid.uuid4().hex}.mp4",
        playback_key=f"evidence/playback/{uuid.uuid4().hex}.mp4",
        original_filename="unverified.mp4",
        sha256="b" * 64,
        size_bytes=20480,
        duration_sec=15,
        mime="video/mp4",
        captured_at=datetime.now(UTC) - timedelta(days=2),
        captured_by=orig_user.id,
        device_id="tablet-1",
        status="PENDING_VERIFICATION",
    )
    db.add_all([ev_verified, ev_unverified])
    db.flush()

    db.add(
        EvidenceVerification(
            evidence_id=ev_verified.id,
            verifier_id=verifier_user.id,
            decision="VERIFIED",
            comment="Clear clip",
        )
    )
    db.add(
        EvidenceSegment(
            evidence_id=ev_verified.id,
            criterion_id=c_disc.id,
            start_sec=5,
            end_sec=20,
            label="Hem stitching",
            created_by=orig_user.id,
        )
    )
    db.commit()

    return {
        "admin": admin,
        "orig_user": orig_user,
        "sec_user": sec_user,
        "third_user": third_user,
        "verifier_user": verifier_user,
        "wrong_trade_user": wrong_trade_user,
        "worker_user": w_user,
        "worker_profile": w_prof,
        "assignment": assn,
        "criteria": [c_disc, c_cont, c_pf],
        "ev_verified": ev_verified,
        "ev_unverified": ev_unverified,
    }


def test_eligibility_and_access_isolation(client: TestClient, db_session: Session) -> None:
    ctx = _setup_completed_assessment(db_session)
    admin = ctx["admin"]
    orig_user = ctx["orig_user"]
    sec_user = ctx["sec_user"]
    verifier_user = ctx["verifier_user"]
    wrong_trade_user = ctx["wrong_trade_user"]
    assn = ctx["assignment"]
    worker_profile = ctx["worker_profile"]
    assert isinstance(admin, User)
    assert isinstance(orig_user, User)
    assert isinstance(sec_user, User)
    assert isinstance(verifier_user, User)
    assert isinstance(wrong_trade_user, User)
    assert isinstance(assn, AssessmentAssignment)
    assert isinstance(worker_profile, WorkerProfile)

    # Admin cannot assign original assessor, evidence verifier, admin, or wrong-trade assessor
    for bad_user in (orig_user, verifier_user, admin, wrong_trade_user):
        r = client.post(
            "/api/v1/quality/reviewer-assignments",
            headers=_headers(admin),
            json={
                "assignment_id": assn.id,
                "reviewer_id": bad_user.id,
                "role": "SECOND",
                "condition": "SKILLBRIDGE",
            },
        )
        assert r.status_code in (400, 409), f"Expected rejection for {bad_user.email}: {r.text}"

    # Valid assignment succeeds in SKILLBRIDGE
    r_ok = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": assn.id,
            "reviewer_id": sec_user.id,
            "role": "SECOND",
            "condition": "SKILLBRIDGE",
        },
    )
    assert r_ok.status_code == 201, r_ok.text
    ra = r_ok.json()["data"]
    assert ra["study_code"].startswith("STD-")
    assert ra["condition"] == "SKILLBRIDGE"

    # Same reviewer cannot be assigned to BASELINE on the same assessment
    r_dup_cond = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": assn.id,
            "reviewer_id": sec_user.id,
            "role": "SECOND",
            "condition": "BASELINE",
        },
    )
    assert r_dup_cond.status_code == 409

    # Reviewer does NOT get assignment or worker profile access!
    assert (
        client.get(f"/api/v1/assessments/{assn.id}", headers=_headers(sec_user)).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/workers/{worker_profile.id}", headers=_headers(sec_user)).status_code
        == 403
    )


def test_consent_required_and_revocation_excludes_data(
    client: TestClient, db_session: Session
) -> None:
    # Missing MEDIA consent -> creation fails cleanly
    ctx_no_media = _setup_completed_assessment(db_session, grant_research=True, grant_media=False)
    admin = ctx_no_media["admin"]
    sec_user = ctx_no_media["sec_user"]
    assn = ctx_no_media["assignment"]
    assert (
        isinstance(admin, User)
        and isinstance(sec_user, User)
        and isinstance(assn, AssessmentAssignment)
    )

    r_no = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": assn.id,
            "reviewer_id": sec_user.id,
            "role": "SECOND",
            "condition": "BASELINE",
        },
    )
    assert r_no.status_code == 403

    # Grant MEDIA consent, assign BOTH sec_user (submit) and third_user (unsubmitted)
    worker_user = ctx_no_media["worker_user"]
    third_user = ctx_no_media["third_user"]
    criteria = ctx_no_media["criteria"]
    assert (
        isinstance(worker_user, User)
        and isinstance(third_user, User)
        and isinstance(criteria, list)
    )

    r_grant = client.post(
        "/api/v1/consents",
        headers=_headers(worker_user),
        json={"consent_type": "MEDIA", "version": "v1", "granted": True},
    )
    assert r_grant.status_code in (200, 201), r_grant.text

    ra1 = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": assn.id,
            "reviewer_id": sec_user.id,
            "role": "SECOND",
            "condition": "SKILLBRIDGE",
        },
    ).json()["data"]
    ra2 = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": assn.id,
            "reviewer_id": third_user.id,
            "role": "SECOND",
            "condition": "BASELINE",
        },
    ).json()["data"]

    # sec_user scores and submits ra1; third_user starts ra2 without submitting
    for c in criteria:
        payload = (
            {"score": "2.00"}
            if c.criterion_code == "CRIT-DISC"
            else {"score": "80.00"}
            if c.criterion_code == "CRIT-CONT"
            else {"outcome": "PASS"}
        )
        assert (
            client.put(
                f"/api/v1/assessor-quality/reviews/{ra1['id']}/criteria/{c.id}",
                headers=_headers(sec_user),
                json=payload,
            ).status_code
            == 200
        )
    assert (
        client.post(
            f"/api/v1/assessor-quality/reviews/{ra1['id']}/submit",
            headers=_headers(sec_user),
        ).status_code
        == 200
    )

    assert (
        client.put(
            f"/api/v1/assessor-quality/reviews/{ra2['id']}/criteria/{criteria[0].id}",
            headers=_headers(third_user),
            json={"score": "1.00"},
        ).status_code
        == 200
    )

    # Worker revokes RESEARCH consent -> ra2 becomes VOIDED, ra1 becomes EXCLUDED!
    r_rev = client.post(
        "/api/v1/consents",
        headers=_headers(worker_user),
        json={"consent_type": "RESEARCH", "version": "v1", "granted": False},
    )
    assert r_rev.status_code in (200, 201), r_rev.text

    db_session.expire_all()
    ra1_db = db_session.get(ReviewerAssignment, ra1["id"])
    ra2_db = db_session.get(ReviewerAssignment, ra2["id"])
    assert ra1_db is not None and ra1_db.status == "EXCLUDED"
    assert ra1_db.excluded_at is not None
    assert ra2_db is not None and ra2_db.status == "VOIDED"

    # Unsubmitted reviewer access fails immediately
    assert (
        client.get(
            f"/api/v1/assessor-quality/reviews/{ra2['id']}/checklist",
            headers=_headers(third_user),
        ).status_code
        == 403
    )

    # Analytics exclude revoked submissions and report count + date
    an = client.post("/api/v1/quality/analyze", headers=_headers(admin), json={})
    assert an.status_code == 200, an.text
    data = an.json()["data"]
    assert data["excluded_by_consent_count"] == 1
    assert len(data["consent_exclusion_dates"]) == 1
    assert data["total_valid_items"] == 0


def test_blinded_review_conditions_and_playback_only_evidence(
    client: TestClient, db_session: Session
) -> None:
    mem_storage = _MemoryStorage()
    client.app.dependency_overrides[get_object_storage] = lambda: mem_storage
    try:
        ctx = _setup_completed_assessment(db_session)
        admin = ctx["admin"]
        sec_user = ctx["sec_user"]
        third_user = ctx["third_user"]
        assn = ctx["assignment"]
        criteria = ctx["criteria"]
        ev_verified = ctx["ev_verified"]
        ev_unverified = ctx["ev_unverified"]
        assert (
            isinstance(admin, User)
            and isinstance(sec_user, User)
            and isinstance(third_user, User)
            and isinstance(assn, AssessmentAssignment)
            and isinstance(criteria, list)
            and isinstance(ev_verified, Evidence)
            and isinstance(ev_unverified, Evidence)
        )

        # Assign sec_user to BASELINE, third_user to SKILLBRIDGE
        ra_base = client.post(
            "/api/v1/quality/reviewer-assignments",
            headers=_headers(admin),
            json={
                "assignment_id": assn.id,
                "reviewer_id": sec_user.id,
                "role": "SECOND",
                "condition": "BASELINE",
            },
        ).json()["data"]
        ra_sb = client.post(
            "/api/v1/quality/reviewer-assignments",
            headers=_headers(admin),
            json={
                "assignment_id": assn.id,
                "reviewer_id": third_user.id,
                "role": "SECOND",
                "condition": "SKILLBRIDGE",
            },
        ).json()["data"]

        # BASELINE checklist strips rubrics and verified evidence
        cl_base = client.get(
            f"/api/v1/assessor-quality/reviews/{ra_base['id']}/checklist",
            headers=_headers(sec_user),
        ).json()["data"]
        assert cl_base["condition"] == "BASELINE"
        assert cl_base["verified_evidence"] == []
        assert all(item["rubric_levels"] is None for item in cl_base["criteria"])
        assert "Priya" not in str(cl_base)

        # BASELINE reviewer blocked from evidence endpoints
        assert (
            client.get(
                f"/api/v1/assessor-quality/reviews/{ra_base['id']}/evidence",
                headers=_headers(sec_user),
            ).status_code
            == 403
        )

        # SKILLBRIDGE checklist exposes rubric levels & ONLY VERIFIED evidence
        cl_sb = client.get(
            f"/api/v1/assessor-quality/reviews/{ra_sb['id']}/checklist",
            headers=_headers(third_user),
        ).json()["data"]
        assert cl_sb["condition"] == "SKILLBRIDGE"
        disc_item = next(i for i in cl_sb["criteria"] if i["criterion_code"] == "CRIT-DISC")
        assert disc_item["rubric_levels"] is not None and len(disc_item["rubric_levels"]) == 4
        assert len(cl_sb["verified_evidence"]) == 1
        assert cl_sb["verified_evidence"][0]["id"] == ev_verified.id

        # Non-playback variant forbidden
        assert (
            client.get(
                f"/api/v1/assessor-quality/reviews/{ra_sb['id']}/evidence/{ev_verified.id}/url",
                params={"variant": "original"},
                headers=_headers(third_user),
            ).status_code
            == 403
        )

        # Playback variant succeeds using playback_key ONLY and writes EvidenceAccessLog
        r_url = client.get(
            f"/api/v1/assessor-quality/reviews/{ra_sb['id']}/evidence/{ev_verified.id}/url",
            params={"variant": "playback"},
            headers=_headers(third_user),
        )
        assert r_url.status_code == 200, r_url.text
        assert mem_storage.presigned_calls[-1]["key"] == ev_verified.playback_key
        logs = db_session.scalars(
            select(EvidenceAccessLog).where(EvidenceAccessLog.evidence_id == ev_verified.id)
        ).all()
        assert len(logs) == 1

        # Unverified evidence rejected even in SKILLBRIDGE
        assert (
            client.get(
                f"/api/v1/assessor-quality/reviews/{ra_sb['id']}/evidence/{ev_unverified.id}/url",
                headers=_headers(third_user),
            ).status_code
            == 403
        )

        # Score & submit SKILLBRIDGE review; afterward read-only & playback ends
        for c in criteria:
            payload = (
                {"score": "2.00"}
                if c.criterion_code == "CRIT-DISC"
                else {"score": "83.00"}
                if c.criterion_code == "CRIT-CONT"
                else {"outcome": "PASS"}
            )
            assert (
                client.put(
                    f"/api/v1/assessor-quality/reviews/{ra_sb['id']}/criteria/{c.id}",
                    headers=_headers(third_user),
                    json=payload,
                ).status_code
                == 200
            )
        r_sub = client.post(
            f"/api/v1/assessor-quality/reviews/{ra_sb['id']}/submit",
            headers=_headers(third_user),
        )
        assert r_sub.status_code == 200
        assert r_sub.json()["data"]["status"] == "SUBMITTED"

        # Editing after submit fails; playback access after submit ends!
        assert (
            client.put(
                f"/api/v1/assessor-quality/reviews/{ra_sb['id']}/criteria/{criteria[0].id}",
                headers=_headers(third_user),
                json={"score": "1.00"},
            ).status_code
            == 409
        )
        assert (
            client.get(
                f"/api/v1/assessor-quality/reviews/{ra_sb['id']}/evidence/{ev_verified.id}/url",
                headers=_headers(third_user),
            ).status_code
            == 409
        )

        # Unsubmitted reviewer cannot access comparison (403); submitted reviewer sees 409 lock
        # until ALL active SECOND reviewers (including ra_base) submit
        assert (
            client.get(
                f"/api/v1/assessor-quality/assignments/{assn.id}/comparison",
                headers=_headers(sec_user),
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/assessor-quality/assignments/{assn.id}/comparison",
                headers=_headers(third_user),
            ).status_code
            == 409
        )
    finally:
        client.app.dependency_overrides.pop(get_object_storage, None)


def test_comparison_disputes_and_official_non_mutation(
    client: TestClient, db_session: Session
) -> None:
    ctx = _setup_completed_assessment(db_session)
    admin = ctx["admin"]
    orig_user = ctx["orig_user"]
    sec_user = ctx["sec_user"]
    third_user = ctx["third_user"]
    assn = ctx["assignment"]
    criteria = ctx["criteria"]
    assert (
        isinstance(admin, User)
        and isinstance(orig_user, User)
        and isinstance(sec_user, User)
        and isinstance(third_user, User)
        and isinstance(assn, AssessmentAssignment)
        and isinstance(criteria, list)
    )

    ra_sec = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": assn.id,
            "reviewer_id": sec_user.id,
            "role": "SECOND",
            "condition": "SKILLBRIDGE",
        },
    ).json()["data"]

    # Assigning THIRD_ADJUDICATOR before initial review comparison unlocks is blocked (409)
    r_adj_early = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": assn.id,
            "reviewer_id": third_user.id,
            "role": "THIRD_ADJUDICATOR",
            "condition": "SKILLBRIDGE",
        },
    )
    assert r_adj_early.status_code == 409

    # sec_user disagrees on CRIT-DISC (1.00 vs official 2.00)
    for c in criteria:
        payload = (
            {"score": "1.00"}
            if c.criterion_code == "CRIT-DISC"
            else {"score": "82.00"}
            if c.criterion_code == "CRIT-CONT"
            else {"outcome": "PASS"}
        )
        client.put(
            f"/api/v1/assessor-quality/reviews/{ra_sec['id']}/criteria/{c.id}",
            headers=_headers(sec_user),
            json=payload,
        )
    assert (
        client.post(
            f"/api/v1/assessor-quality/reviews/{ra_sec['id']}/submit",
            headers=_headers(sec_user),
        ).status_code
        == 200
    )

    # Now comparison is unlocked; assign & submit THIRD_ADJUDICATOR
    r_adj = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": assn.id,
            "reviewer_id": third_user.id,
            "role": "THIRD_ADJUDICATOR",
            "condition": "SKILLBRIDGE",
        },
    )
    assert r_adj.status_code == 201, r_adj.text
    ra_adj = r_adj.json()["data"]

    # Adjudicator submits score 2.00
    for c in criteria:
        payload = (
            {"score": "2.00"}
            if c.criterion_code == "CRIT-DISC"
            else {"score": "82.00"}
            if c.criterion_code == "CRIT-CONT"
            else {"outcome": "PASS"}
        )
        client.put(
            f"/api/v1/assessor-quality/reviews/{ra_adj['id']}/criteria/{c.id}",
            headers=_headers(third_user),
            json=payload,
        )
    client.post(
        f"/api/v1/assessor-quality/reviews/{ra_adj['id']}/submit",
        headers=_headers(third_user),
    )

    # Now comparison unlocks for original assessor & reviewers & admin
    comp_r = client.get(
        f"/api/v1/assessor-quality/assignments/{assn.id}/comparison",
        headers=_headers(orig_user),
    )
    assert comp_r.status_code == 200, comp_r.text
    comp = comp_r.json()["data"]
    assert comp["unlocked"] is True
    assert "NEVER alter official assessment results" in comp["official_non_mutation_notice"]
    disc_row = next(r for r in comp["criteria"] if r["criterion_code"] == "CRIT-DISC")
    assert disc_row["differs"] is True

    # Open dispute and resolve it -> official AssessmentResult unchanged!
    d_open = client.post(
        "/api/v1/assessor-quality/disputes",
        headers=_headers(orig_user),
        json={"assignment_id": assn.id, "criterion_id": criteria[0].id, "note": "Check hem angle"},
    )
    assert d_open.status_code == 201, d_open.text
    disp_id = d_open.json()["data"]["id"]

    adj_rev = db_session.scalar(
        select(AssessorReview).where(
            AssessorReview.reviewer_assignment_id == ra_adj["id"],
            AssessorReview.criterion_id == criteria[0].id,
        )
    )
    assert adj_rev is not None

    d_res = client.post(
        f"/api/v1/assessor-quality/disputes/{disp_id}/resolve",
        headers=_headers(admin),
        json={
            "resolution_note": "Rubric level 1 agreed for research reference",
            "score": "1.00",
            "adjudicator_review_id": adj_rev.id,
        },
    )
    assert d_res.status_code == 200, d_res.text
    assert d_res.json()["data"]["status"] == "RESOLVED"
    assert d_res.json()["data"]["final_value"]["research_only"] is True

    # Open & withdraw a dispute on CRIT-CONT
    d_open2 = client.post(
        "/api/v1/assessor-quality/disputes",
        headers=_headers(sec_user),
        json={"assignment_id": assn.id, "criterion_id": criteria[1].id},
    ).json()["data"]
    d_wd = client.post(
        f"/api/v1/assessor-quality/disputes/{d_open2['id']}/withdraw",
        headers=_headers(sec_user),
        json={"reason": "Withdrawn after review"},
    )
    assert d_wd.status_code == 200
    assert d_wd.json()["data"]["status"] == "WITHDRAWN"

    # CRITICAL INVARIANT: official score (2.00) & status (SUBMITTED_BY_ASSESSOR) never touched!
    db_session.expire_all()
    official_disc = db_session.scalar(
        select(AssessmentResult).where(
            AssessmentResult.assignment_id == assn.id,
            AssessmentResult.criterion_id == criteria[0].id,
        )
    )
    assn_db = db_session.get(AssessmentAssignment, assn.id)
    assert official_disc is not None and official_disc.score == Decimal("2.00")
    assert assn_db is not None and assn_db.status == "SUBMITTED_BY_ASSESSOR"

    # Pre-discussion SECOND raters ONLY (counts CRIT-DISC disagreement, not resolved/adj!)
    an = client.post("/api/v1/quality/analyze", headers=_headers(admin), json={}).json()["data"]
    disc_bucket = next(b for b in an["overall_buckets"] if b["scoring_type"] == "NUMERIC_DISCRETE")
    assert disc_bucket["n_items"] == 1
    assert Decimal(str(disc_bucket["exact_agreement_rate"])) == Decimal("0")


def test_analytics_caching_min_n_csv_and_simulator(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = _make_user(
        db_session, name="Study Admin", role="ADMIN", email="study.admin@t.local"
    )
    db_session.commit()

    # Simulator refuses ENVIRONMENT=production
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="production"):
        simulate_consistency_study(db=db_session, n_assessments=4, run_analyze=False)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    # Run synthetic simulation with clear SkillBridge > Baseline separation
    sim = simulate_consistency_study(
        db=db_session,
        n_assessments=30,
        baseline_agreement_rate=0.45,
        skillbridge_agreement_rate=0.95,
        seed=42,
        run_analyze=True,
        actor_id=admin.id,
    )
    assert sim["is_synthetic"] is True
    assert sim["baseline_assessments"] >= 10
    assert sim["skillbridge_assessments"] >= 10

    # Non-synthetic default analytics does NOT leak synthetic data!
    r_real = client.get("/api/v1/quality/analytics", headers=_headers(admin))
    assert r_real.status_code == 200
    assert r_real.json()["data"]["total_valid_items"] == 0
    assert r_real.json()["data"]["is_synthetic_included"] is False

    # Synthetic analytics hits fingerprint cache cleanly and recovers SkillBridge > Baseline
    r_syn = client.get(
        "/api/v1/quality/analytics",
        params={"include_synthetic": True},
        headers=_headers(admin),
    )
    assert r_syn.status_code == 200
    syn = r_syn.json()["data"]
    assert syn["cached_from_fingerprint"] is True
    assert syn["synthetic_warning_banner"] is not None
    comp_disc = next(
        c for c in syn["condition_comparisons"] if c["scoring_type"] == "NUMERIC_DISCRETE"
    )
    assert comp_disc["available"] is True
    assert Decimal(str(comp_disc["skillbridge_value"])) > Decimal(str(comp_disc["baseline_value"]))

    # Minimum condition gate check: if min assessments per condition is 20, comparison is withheld
    monkeypatch.setattr(settings, "QUALITY_MIN_ASSESSMENTS_PER_CONDITION", 20)
    r_gated = client.get(
        "/api/v1/quality/analytics",
        params={"include_synthetic": True, "condition": "BASELINE"},
        headers=_headers(admin),
    )
    # Also unfiltered fresh analyze respects min threshold
    r_gated2 = client.post(
        "/api/v1/quality/analyze",
        headers=_headers(admin),
        json={"include_synthetic": True},
    )
    assert r_gated2.status_code == 200
    gated_comp = next(
        c
        for c in r_gated2.json()["data"]["condition_comparisons"]
        if c["scoring_type"] == "NUMERIC_DISCRETE"
    )
    assert gated_comp["available"] is False
    assert "Requires at least 20 assessments per condition" in (
        gated_comp["unavailable_reason"] or ""
    )
    assert r_gated.status_code == 200
    monkeypatch.setattr(settings, "QUALITY_MIN_ASSESSMENTS_PER_CONDITION", 10)

    # Personal assessor /me respects min 30 items gate!
    synth_assessor = db_session.scalar(
        select(User).where(User.email == "synthetic.assessor.1@synthetic.skillbridge.local")
    )
    assert synth_assessor is not None
    # Note: /me checks non-synthetic items; create a quick check with <30 -> visible=False
    r_me = client.get("/api/v1/assessor-quality/me", headers=_headers(synth_assessor))
    assert r_me.status_code == 200
    me_data = r_me.json()["data"]
    assert me_data["visible"] is False
    assert me_data["min_required"] == 30
    assert me_data["buckets"] == []

    # Export CSV: pseudonymous, no worker/reviewer names, formula cells neutralized
    r_csv = client.get(
        "/api/v1/quality/export",
        params={"include_synthetic": True},
        headers=_headers(admin),
    )
    assert r_csv.status_code == 200
    csv_text = r_csv.text
    assert "SYNTHETIC Assessor" not in csv_text
    assert "SYNTHETIC Worker" not in csv_text
    reader = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(reader) > 0
    assert all(row["study_code"].startswith("SYNTHETIC-STD-") for row in reader)
