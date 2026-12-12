import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.ai.scoring_support.lexicon import analyze_note_polarity
from app.ai.scoring_support.rules import (
    AssignmentAnalysisSnapshot,
    CriterionSnapshot,
    EvidenceSnapshot,
    ResultSnapshot,
    RubricLevelSnapshot,
    analyze_assignment_snapshot,
)
from app.core.config import settings
from app.core.rate_limit import get_redis_client
from app.core.security import create_access_token, hash_password
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentTask,
    AssessorObservation,
    Notification,
    ScoringFlag,
)
from app.modules.assessments.scoring_support_service import ScoringSupportService
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import Evidence
from app.modules.qualifications.models import (
    PerformanceCriterion,
    QualificationNOS,
    QualificationVersion,
)
from app.modules.qualifications.repository import QualificationRepository
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile
from app.modules.workers.service import RequestContext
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
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p17"}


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


def _setup_p17_context(
    db: Session, *, suffix: str, grant_ai_consent: bool = True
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
    admin = _create_user(db, name=f"Admin {suffix}", role="ADMIN", mobile=f"930000{suffix}1")
    a_user = _create_user(db, name=f"Assessor {suffix}", role="ASSESSOR", mobile=f"930000{suffix}2")
    other_a = _create_user(db, name=f"Other {suffix}", role="ASSESSOR", mobile=f"930000{suffix}4")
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

    w_user = _create_user(db, name=f"Worker {suffix}", role="WORKER", mobile=f"930000{suffix}3")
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

    assn = AssessmentAssignment(
        worker_id=worker.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        status="IN_PROGRESS",
        started_at=datetime.now(UTC) - timedelta(minutes=25),
        created_by=admin.id,
        version=1,
    )
    db.add(assn)
    db.commit()
    db.refresh(assn)

    nos_rows = list(
        db.scalars(
            select(QualificationNOS)
            .where(QualificationNOS.version_id == ver.id)
            .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
        ).all()
    )
    criteria: list[PerformanceCriterion] = []
    for idx, nos in enumerate(nos_rows):
        db.add(
            AssessmentTask(
                assignment_id=assn.id,
                nos_id=nos.id,
                nos_code=nos.nos_code,
                title=nos.title,
                sort_order=idx + 1,
            )
        )
        for crit in sorted(nos.criteria, key=lambda c: (c.sort_order, c.id)):
            criteria.append(crit)
    db.commit()
    return admin, a_user, assessor, other_a, w_user, worker, assn, criteria


def _add_ev(
    db: Session,
    *,
    assn: AssessmentAssignment,
    worker: WorkerProfile,
    a_user: User,
    crit: PerformanceCriterion,
    status: str,
    tag: str,
) -> Evidence:
    task = db.scalar(
        select(AssessmentTask)
        .where(AssessmentTask.assignment_id == assn.id, AssessmentTask.nos_id == crit.nos_id)
        .limit(1)
    )
    assert task is not None
    row = Evidence(
        assignment_id=assn.id,
        worker_id=worker.id,
        task_id=task.id,
        criterion_id=crit.id,
        type="VIDEO",
        storage_key=f"evidence/2026/12/{tag}.mp4",
        original_filename=f"{tag}.mp4",
        sha256=hashlib.sha256(tag.encode()).hexdigest(),
        size_bytes=4096,
        duration_sec=15,
        mime="video/mp4",
        captured_at=datetime.now(UTC) - timedelta(minutes=10),
        captured_by=a_user.id,
        device_id="cam-p17",
        status=status,
        version=1,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_disjoint_evidence_flags_rubric_borderline_and_low_score_types() -> None:
    """
    Unit-test pure scoring rules:
    - Disjoint evidence flags (criterion NEVER receives both MISSING and UNVERIFIED)
    - REJECTED-only -> MISSING_EVIDENCE (ONLY_REJECTED_OR_FAILED)
    - PENDING_VERIFICATION -> UNVERIFIED_EVIDENCE (ONLY_PENDING_VERIFICATION)
    - BORDERLINE with unevenly spaced rubric levels [1, 4, 9] (req=4 -> adj lower=1)
    - LOW_SCORE across NUMERIC, CATEGORICAL, and PASS_FAIL
    """
    now = datetime.now(UTC)
    c_num = CriterionSnapshot(
        criterion_id=1,
        criterion_code="C-NUM",
        nos_code="N1",
        description="Numeric uneven rubric",
        scoring_type="NUMERIC",
        max_score=Decimal("9"),
        required_level=Decimal("4"),
        mandatory=True,
        safety_critical=False,
        allowed_outcomes=(),
        sort_order=1,
        rubric_id=1,
        rubric_title="Uneven",
        rubric_levels=(
            RubricLevelSnapshot("Low", Decimal("1"), None, "Low", 1),
            RubricLevelSnapshot("Req", Decimal("4"), None, "Req", 2),
            RubricLevelSnapshot("High", Decimal("9"), None, "High", 3),
        ),
    )
    c_cat = CriterionSnapshot(
        criterion_id=2,
        criterion_code="C-CAT",
        nos_code="N1",
        description="Categorical",
        scoring_type="CATEGORICAL",
        max_score=None,
        required_level=None,
        mandatory=False,
        safety_critical=False,
        allowed_outcomes=("EXCEEDS_STANDARD", "MEETS_STANDARD", "NEEDS_IMPROVEMENT"),
        sort_order=2,
        rubric_id=2,
        rubric_title="Cat",
        rubric_levels=(
            RubricLevelSnapshot("Meets", None, "MEETS_STANDARD", "Good", 1),
            RubricLevelSnapshot("Needs improvement", None, "NEEDS_IMPROVEMENT", "Low", 2),
        ),
    )
    c_pf = CriterionSnapshot(
        criterion_id=3,
        criterion_code="C-PF",
        nos_code="N1",
        description="Safety pass/fail",
        scoring_type="PASS_FAIL",
        max_score=None,
        required_level=None,
        mandatory=True,
        safety_critical=True,
        allowed_outcomes=("PASS", "FAIL"),
        sort_order=3,
        rubric_id=None,
        rubric_title=None,
        rubric_levels=(),
    )
    c_unscored = CriterionSnapshot(
        criterion_id=4,
        criterion_code="C-MISS",
        nos_code="N1",
        description="Optional unscored",
        scoring_type="NUMERIC",
        max_score=Decimal("5"),
        required_level=Decimal("3"),
        mandatory=False,
        safety_critical=False,
        allowed_outcomes=(),
        sort_order=4,
        rubric_id=None,
        rubric_title=None,
        rubric_levels=(),
    )

    # C-NUM at score=1 (adjacent lower in [1,4,9]), REJECTED-only ->
    # MISSING_EVIDENCE (HIGH), LOW_SCORE (MEDIUM), BORDERLINE ("just below the required level")
    snap = AssignmentAnalysisSnapshot(
        assignment_id=10,
        assignment_status="IN_PROGRESS",
        qualification_version_id=1,
        worker_user_id=99,
        ai_consent_granted=True,
        criteria=(c_num, c_cat, c_pf, c_unscored),
        results_by_criterion={
            1: ResultSnapshot(1, Decimal("1"), None, None, False, False, None, None, now),
            2: ResultSnapshot(2, None, "NEEDS_IMPROVEMENT", None, False, False, None, None, now),
            3: ResultSnapshot(3, None, "FAIL", None, False, False, None, None, now),
        },
        observations_by_criterion={},
        evidence_by_criterion={
            1: (EvidenceSnapshot(101, 1, "REJECTED"),),
            2: (EvidenceSnapshot(102, 2, "PENDING_VERIFICATION"),),
            3: (EvidenceSnapshot(103, 3, "VERIFIED"),),
        },
    )
    out = analyze_assignment_snapshot(snap)
    wf_by_crit = {}
    for f in out.workflow_flags:
        wf_by_crit.setdefault(f.criterion_id, []).append(f)

    # Disjointness assertions
    c1_wf_types = {f.flag_type for f in wf_by_crit[1]}
    assert c1_wf_types == {"MISSING_EVIDENCE"}
    assert "ONLY_REJECTED_OR_FAILED" in wf_by_crit[1][0].explanation
    assert wf_by_crit[1][0].severity == "HIGH"

    c2_wf_types = {f.flag_type for f in wf_by_crit[2]}
    assert c2_wf_types == {"UNVERIFIED_EVIDENCE"}
    assert "ONLY_PENDING_VERIFICATION" in wf_by_crit[2][0].explanation
    assert wf_by_crit[2][0].severity == "MEDIUM"

    # C-PF has VERIFIED evidence -> zero evidence flags
    assert 3 not in wf_by_crit
    # C-MISS unscored -> UNSCORED_CRITERION (MEDIUM since optional)
    assert wf_by_crit[4][0].flag_type == "UNSCORED_CRITERION"
    assert wf_by_crit[4][0].severity == "MEDIUM"

    auto_by_crit: dict[int | None, dict[str, Any]] = {}
    for f in out.automated_flags:
        auto_by_crit.setdefault(f.criterion_id, {})[f.flag_type] = f

    assert "LOW_SCORE" in auto_by_crit[1]
    assert "below the stated required level" in auto_by_crit[1]["LOW_SCORE"].explanation
    assert "BORDERLINE" in auto_by_crit[1]
    assert "just below the required level" in auto_by_crit[1]["BORDERLINE"].explanation
    assert auto_by_crit[1]["BORDERLINE"].severity == "LOW"

    assert "LOW_SCORE" in auto_by_crit[2]
    assert "LOW_SCORE" in auto_by_crit[3]
    assert "below the stated required level" in auto_by_crit[3]["LOW_SCORE"].explanation.lower()
    assert "fail" not in auto_by_crit[3]["LOW_SCORE"].explanation.lower()
    assert "not competent" not in auto_by_crit[3]["LOW_SCORE"].explanation.lower()

    # Exact required level -> BORDERLINE says "meets the minimum level with no margin", no LOW_SCORE
    snap_exact = AssignmentAnalysisSnapshot(
        assignment_id=10,
        assignment_status="IN_PROGRESS",
        qualification_version_id=1,
        worker_user_id=99,
        ai_consent_granted=True,
        criteria=(c_num,),
        results_by_criterion={
            1: ResultSnapshot(1, Decimal("4"), None, None, False, False, None, None, now),
        },
        observations_by_criterion={},
        evidence_by_criterion={1: (EvidenceSnapshot(101, 1, "VERIFIED"),)},
    )
    out_exact = analyze_assignment_snapshot(snap_exact)
    exact_types = {f.flag_type: f for f in out_exact.automated_flags}
    assert "LOW_SCORE" not in exact_types
    assert "BORDERLINE" in exact_types
    assert "meets the minimum level with no margin" in exact_types["BORDERLINE"].explanation


def test_lexicon_english_tamil_negations_and_unusual_pattern_rules() -> None:
    # English negation
    neg_en = analyze_note_polarity("Stitch was not accurate and showed uneven alignment.")
    assert neg_en.polarity == "NEGATIVE"
    # Positive EN
    pos_en = analyze_note_polarity("Clean hem finish and secure backstitching throughout.")
    assert pos_en.polarity == "POSITIVE"
    assert pos_en.confidence > 0.4
    # Tamil negation (post-positional + sandhi) & lower confidence
    neg_ta_post = analyze_note_polarity("அளவீடு சரியாக இல்லை மற்றும் தவறாக உள்ளது.")
    assert neg_ta_post.polarity == "NEGATIVE"
    assert neg_ta_post.confidence < neg_en.confidence
    neg_ta_double = analyze_note_polarity("வேலை தவறாக இல்லை, மிகத் துல்லியமாக உள்ளது.")
    assert neg_ta_double.polarity == "POSITIVE"
    neg_ta_sandhi = analyze_note_polarity("அளவீடு சரியில்லை என்று குறிக்கப்பட்டது.")
    assert neg_ta_sandhi.polarity == "NEGATIVE"
    # Too short (< 3 words) and mixed skipped
    assert analyze_note_polarity("நன்றாக இல்லை").skipped_reason == "TOO_SHORT"
    assert (
        analyze_note_polarity("Clean stitching overall but slightly loose ends.").skipped_reason
        == "MIXED_SIGNALS"
    )

    # UNUSUAL_PATTERN uses created_at, skips interval check when offline/sync marker exists
    base = datetime.now(UTC) - timedelta(minutes=30)
    crit_list = tuple(
        CriterionSnapshot(
            criterion_id=i,
            criterion_code=f"C{i}",
            nos_code="N1",
            description="D",
            scoring_type="NUMERIC",
            max_score=Decimal("5"),
            required_level=Decimal("3"),
            mandatory=True,
            safety_critical=False,
            allowed_outcomes=(),
            sort_order=i,
            rubric_id=None,
            rubric_title=None,
            rubric_levels=(),
        )
        for i in range(1, 5)
    )
    # Different scores [3, 4, 3, 5] within 1 second on created_at WITHOUT offline marker -> triggers
    res_fast_online = {
        i: ResultSnapshot(
            i,
            Decimal(str(3 + (i % 3))),
            None,
            None,
            False,
            False,
            None,
            "browser",
            base + timedelta(seconds=i - 1),
        )
        for i in range(1, 5)
    }
    snap_fast = AssignmentAnalysisSnapshot(
        1,
        "IN_PROGRESS",
        1,
        10,
        True,
        crit_list,
        res_fast_online,
        {},
        {i: (EvidenceSnapshot(i, i, "VERIFIED"),) for i in range(1, 5)},
    )
    out_fast = analyze_assignment_snapshot(
        snap_fast, min_identical_criteria=4, min_interval_seconds=5
    )
    pat_flags = [f for f in out_fast.automated_flags if f.flag_type == "UNUSUAL_PATTERN"]
    assert len(pat_flags) == 1
    assert pat_flags[0].severity == "LOW"
    assert "offline capture" in pat_flags[0].explanation.lower()
    assert "delayed sync" in pat_flags[0].explanation.lower()

    # Same fast timestamps WITH offline-queue marker -> interval check skipped!
    res_offline = {
        i: ResultSnapshot(
            i,
            Decimal(str(3 + (i % 3))),
            None,
            None,
            False,
            False,
            "uuid-1",
            "offline-sync-v1",
            base + timedelta(seconds=i - 1),
        )
        for i in range(1, 5)
    }
    snap_off = AssignmentAnalysisSnapshot(
        1,
        "IN_PROGRESS",
        1,
        10,
        True,
        crit_list,
        res_offline,
        {},
        {i: (EvidenceSnapshot(i, i, "VERIFIED"),) for i in range(1, 5)},
    )
    out_off = analyze_assignment_snapshot(
        snap_off, min_identical_criteria=4, min_interval_seconds=5
    )
    assert not any(f.flag_type == "UNUSUAL_PATTERN" for f in out_off.automated_flags)


def test_consent_gate_reopen_idempotency_no_mutation_snapshot_and_privacy(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin, a_user, _, other_a, w_user, worker, assn, criteria = _setup_p17_context(
        db_session, suffix="701", grant_ai_consent=False
    )
    # Criterion 0 (PC-MEAS-01 mandatory, NUMERIC req=2, levels [1, 3, 5]): score=1 + positive note
    c0 = criteria[0]
    res0 = client.put(
        f"/api/v1/assessments/{assn.id}/results/{c0.id}",
        headers=_headers(a_user),
        json={"score": 1, "observation": "Clean stitch line and accurate seam work."},
    )
    assert res0.status_code == 200
    _add_ev(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        crit=c0,
        status="VERIFIED",
        tag="s1",
    )

    # 1. Without AI consent: Group A works, Group B returns CONSENT_REQUIRED
    r_no_ai = client.post(
        f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(a_user)
    )
    assert r_no_ai.status_code == 200
    d_no_ai = r_no_ai.json()["data"]
    assert d_no_ai["automated_status"] == "CONSENT_REQUIRED"
    assert d_no_ai["automated_error_code"] == "CONSENT_REQUIRED"
    assert len(d_no_ai["workflow_flags"]) >= 1
    assert d_no_ai["automated_flags"] == []

    # 2. Grant AI consent -> Group B runs (LOW_SCORE, BORDERLINE, NOTE_SCORE_MISMATCH)
    db_session.add(Consent(user_id=w_user.id, consent_type="AI", version="1.0", granted=True))
    db_session.commit()

    # Snapshot all assessment_results, evidence, and assignment BEFORE analysis
    def _take_snapshot() -> tuple[Any, ...]:
        db_session.expire_all()
        assn_row = db_session.get(AssessmentAssignment, assn.id)
        assert assn_row is not None
        res_rows = list(
            db_session.scalars(
                select(AssessmentResult)
                .where(AssessmentResult.assignment_id == assn.id)
                .order_by(AssessmentResult.id.asc())
            ).all()
        )
        ev_rows = list(
            db_session.scalars(
                select(Evidence)
                .where(Evidence.assignment_id == assn.id)
                .order_by(Evidence.id.asc())
            ).all()
        )
        obs_rows = list(
            db_session.scalars(
                select(AssessorObservation)
                .where(AssessorObservation.assignment_id == assn.id)
                .order_by(AssessorObservation.id.asc())
            ).all()
        )
        return (
            assn_row.status,
            assn_row.version,
            [
                (
                    r.id,
                    r.score,
                    r.outcome,
                    r.observation,
                    r.is_borderline,
                    r.needs_more_evidence,
                    r.version,
                    r.updated_at,
                )
                for r in res_rows
            ],
            [(e.id, e.status, e.version) for e in ev_rows],
            [(o.id, o.text) for o in obs_rows],
        )

    snap_before = _take_snapshot()
    r_ai = client.post(
        f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(a_user)
    )
    assert r_ai.status_code == 200
    snap_after = _take_snapshot()
    assert snap_after == snap_before  # PROOF: zero mutation!

    d_ai = r_ai.json()["data"]
    assert d_ai["automated_status"] == "COMPLETED"
    auto_types = {f["flag_type"]: f for f in d_ai["automated_flags"] if f["criterion_id"] == c0.id}
    assert {"LOW_SCORE", "BORDERLINE", "NOTE_SCORE_MISMATCH"} <= set(auto_types.keys())
    assert "possible" in auto_types["NOTE_SCORE_MISMATCH"]["explanation"].lower()

    # 3. Dismiss LOW_SCORE (requires reason >= 3 chars); re-save SAME score (updates updated_at) ->
    #    fingerprint excludes updated_at, so dismissal stays DISMISSED!
    low_id = auto_types["LOW_SCORE"]["id"]
    assert (
        client.post(
            f"/api/v1/scoring-flags/{low_id}/dismiss",
            headers=_headers(a_user),
            json={"reason": "  "},
        ).status_code
        == 422
    )
    dis_res = client.post(
        f"/api/v1/scoring-flags/{low_id}/dismiss",
        headers=_headers(a_user),
        json={"reason": "Confirmed low score matches observed tape error"},
    )
    assert dis_res.status_code == 200
    assert dis_res.json()["data"]["status"] == "DISMISSED"

    cur_v = db_session.scalar(
        select(AssessmentResult.version).where(
            AssessmentResult.assignment_id == assn.id, AssessmentResult.criterion_id == c0.id
        )
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assn.id}/results/{c0.id}",
            headers=_headers(a_user),
            json={
                "score": 1,
                "observation": "Clean stitch line and accurate seam work.",
                "version": cur_v,
            },
        ).status_code
        == 200
    )
    client.post(f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(a_user))
    db_session.expire_all()
    assert db_session.get(ScoringFlag, low_id).status == "DISMISSED"  # type: ignore[union-attr]

    # Change score (1 -> 5) -> resolves; change back or change note -> reopens!
    cur_v2 = db_session.scalar(
        select(AssessmentResult.version).where(
            AssessmentResult.assignment_id == assn.id, AssessmentResult.criterion_id == c0.id
        )
    )
    assert (
        client.put(
            f"/api/v1/assessments/{assn.id}/results/{c0.id}",
            headers=_headers(a_user),
            json={"score": 5, "observation": "Accurate tape work", "version": cur_v2},
        ).status_code
        == 200
    )
    client.post(f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(a_user))
    db_session.expire_all()
    assert db_session.get(ScoringFlag, low_id).status == "RESOLVED"  # type: ignore[union-attr]

    # Drop score to 1 with different observation -> LOW_SCORE reopens to OPEN (never deleted)!
    cur_v3 = db_session.scalar(
        select(AssessmentResult.version).where(
            AssessmentResult.assignment_id == assn.id, AssessmentResult.criterion_id == c0.id
        )
    )
    client.put(
        f"/api/v1/assessments/{assn.id}/results/{c0.id}",
        headers=_headers(a_user),
        json={"score": 1, "observation": "Poor alignment", "version": cur_v3},
    )
    client.post(f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(a_user))
    db_session.expire_all()
    reopened = db_session.get(ScoringFlag, low_id)
    assert reopened is not None and reopened.status == "OPEN"

    # 4. Revoke AI consent mid-way -> automated flags stop immediately on analyze & list
    db_session.add(Consent(user_id=w_user.id, consent_type="AI", version="1.0", granted=False))
    db_session.commit()
    r_rev = client.post(f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(a_user))
    assert r_rev.status_code == 200
    assert r_rev.json()["data"]["automated_status"] == "CONSENT_REQUIRED"
    assert r_rev.json()["data"]["automated_flags"] == []
    list_after_rev = client.get(
        f"/api/v1/assessments/{assn.id}/scoring-flags", headers=_headers(a_user)
    ).json()["data"]
    assert all(f["group"] == "WORKFLOW" for f in list_after_rev["items"])

    # 5. RBAC, admin read-only, worker isolation, notifications, dossier, and audit counts check
    assert (
        client.get(
            f"/api/v1/assessments/{assn.id}/scoring-flags", headers=_headers(admin)
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(admin)
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/scoring-flags/{low_id}/acknowledge", headers=_headers(admin)
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/scoring-flags/{low_id}/dismiss",
            headers=_headers(admin),
            json={"reason": "No write"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(other_a)
        ).status_code
        == 403
    )
    for w_path in [
        f"/api/v1/assessments/{assn.id}/scoring-flags",
    ]:
        assert client.get(w_path, headers=_headers(w_user)).status_code == 403
    assert (
        client.post(
            f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(w_user)
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/scoring-flags/{low_id}/acknowledge", headers=_headers(w_user)
        ).status_code
        == 403
    )

    # Zero flag leaks in worker endpoints, notifications, dossier, and audit logs
    w_assns = client.get("/api/v1/workers/me/assessments", headers=_headers(w_user))
    assert w_assns.status_code == 200
    assert "scoring_flag" not in w_assns.text and "LOW_SCORE" not in w_assns.text

    w_notifs = client.get("/api/v1/workers/me/notifications", headers=_headers(w_user))
    assert w_notifs.status_code == 200
    assert "scoring_flag" not in w_notifs.text and "UNSCORED" not in w_notifs.text

    dossier = client.get(f"/api/v1/assessor/candidates/{assn.id}", headers=_headers(a_user))
    assert dossier.status_code == 200
    assert "scoring_flags" not in dossier.text and "UNSCORED_CRITERION" not in dossier.text

    audit_runs = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.action == "SCORING_ANALYSIS_RUN")
        ).all()
    )
    assert len(audit_runs) >= 3
    for entry in audit_runs:
        new_val = entry.new_value or {}
        assert "workflow_flag_count" in new_val
        assert "automated_flag_count" in new_val
        assert "Clean stitch" not in str(new_val)
        assert "Poor alignment" not in str(new_val)

    # 6. Rate limiting -> 429
    get_redis_client().delete(f"ratelimit:scoring_analyze:{a_user.id}")
    monkeypatch.setattr(settings, "SCORING_ANALYZE_RATE_LIMIT_PER_MINUTE", 1)
    assert (
        client.post(
            f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(a_user)
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/assessments/{assn.id}/analyze-scoring", headers=_headers(a_user)
        ).status_code
        == 429
    )


def test_concurrent_analyses_and_submitted_assessment_allowed(
    db_session: Session,
    test_engine: Engine,
) -> None:
    _, a_user, _, _, _, worker, assn, criteria = _setup_p17_context(
        db_session, suffix="702", grant_ai_consent=True
    )
    for crit in criteria:
        db_session.add(
            AssessmentResult(
                assignment_id=assn.id,
                criterion_id=crit.id,
                task_id=db_session.scalar(
                    select(AssessmentTask.id).where(
                        AssessmentTask.assignment_id == assn.id,
                        AssessmentTask.nos_id == crit.nos_id,
                    )
                ),
                score=Decimal("3") if crit.scoring_type == "NUMERIC" else None,
                outcome="PASS" if crit.scoring_type != "NUMERIC" else None,
                entered_by=a_user.id,
            )
        )
    assn.status = "SUBMITTED_BY_ASSESSOR"
    assn.submitted_at = datetime.now(UTC)
    db_session.commit()

    session_factory = sessionmaker(bind=test_engine, autocommit=False, autoflush=False)

    def _run_one() -> dict[str, int]:
        with session_factory() as s:
            ctx = RequestContext(user=a_user, ip="127.0.0.1", device="concurrent-test")
            res = ScoringSupportService(s).analyze_assignment(ctx, assn.id)
            return dict(res.counts)

    # Run two simultaneous analyses on separate DB connections (assignment row lock + upsert)
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_run_one)
        f2 = pool.submit(_run_one)
        c1 = f1.result()
        c2 = f2.result()

    assert c1["automated_active"] == c2["automated_active"]
    db_session.expire_all()
    rows = list(
        db_session.scalars(select(ScoringFlag).where(ScoringFlag.assignment_id == assn.id)).all()
    )
    keys = [(r.assignment_id, r.criterion_id, r.flag_type) for r in rows]
    assert len(keys) == len(set(keys))
    # Ensure UNUSUAL_PATTERN (criterion_id=None) also has exactly 1 row
    pattern_rows = [r for r in rows if r.flag_type == "UNUSUAL_PATTERN"]
    assert len(pattern_rows) == 1
    assert db_session.scalar(select(func.count(Notification.id))) == 0
