from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rbac import CurrentUser
from app.core.security import hash_password
from app.core.storage import ObjectStorage
from app.modules.analytics.suppression import (
    SuppressibleCell,
    apply_complementary_suppression,
    build_merged_workload_histogram,
    csv_formula_safe,
)
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentCorrection,
    AssessmentResult,
    AssessmentStatusHistory,
    AssessmentTask,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import Evidence, EvidenceVerification, UploadSession
from app.modules.governance.ai_logging import record_ai_invocation
from app.modules.governance.audit_service import mask_contact_strings, sanitize_audit_payload
from app.modules.governance.models import (
    AIRequestLog,
)
from app.modules.governance.retention_service import (
    RETENTION_CONFIRMATION_PHRASE,
    RetentionService,
)
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationPack,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.reports.models import AssessmentReport, ReportDecision
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.users.models import User
from app.modules.workers.models import WorkerProfile


class _FakeStorage(ObjectStorage):
    def __init__(self) -> None:
        self.deleted_keys: list[str] = []
        self.aborted_uploads: list[tuple[str, str]] = []

    def delete_object(self, key: str) -> None:
        self.deleted_keys.append(key)

    def abort_multipart_if_present(self, key: str, upload_id: str | None) -> None:
        if upload_id:
            self.aborted_uploads.append((key, upload_id))


def _create_user(
    db: Session,
    *,
    role: str,
    name: str,
    email: str | None = None,
) -> User:
    repo = AuthRepository(db)
    role_obj = repo.ensure_role(role, f"{role} role")
    tag = uuid.uuid4().hex[:8]
    u = User(
        name=name,
        email=email or f"{role.lower()}_{tag}@skillbridge.test",
        mobile=f"9{int(tag, 16) % 900000000 + 100000000}",
        password_hash=hash_password("TestPassword!2026"),
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language="en",
        otp_verified=True,
        email_verified_at=datetime.now(UTC),
    )
    repo.add_user(u)
    db.flush()
    return u


def _auth_header(client: TestClient, user: User) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"identifier": user.email or user.mobile, "password": "TestPassword!2026"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


def _seed_qual_and_criterion(db: Session, *, code_suffix: str = "") -> dict[str, Any]:
    qual = Qualification(
        code=f"QP-P25-{uuid.uuid4().hex[:6]}{code_suffix}",
        title="Industrial Tailor P25",
        sector="Apparel",
        nsqf_level=4,
        status="ACTIVE",
    )
    db.add(qual)
    db.flush()

    qv = QualificationVersion(
        qualification_id=qual.id,
        version="1.0",
        status="ACTIVE",
        is_active=True,
    )
    db.add(qv)
    db.flush()

    pack = QualificationPack(
        version_id=qv.id,
        qp_code=f"{qual.code}-PK",
        title="Industrial Tailor QP",
    )
    db.add(pack)
    db.flush()

    nos = QualificationNOS(
        version_id=qv.id,
        nos_code=f"NOS-{uuid.uuid4().hex[:5]}",
        title="Precision Stitching",
        sort_order=1,
    )
    db.add(nos)
    db.flush()

    crit = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="PC-01",
        description="Maintain seam straightness within 2mm tolerance",
        scoring_type="NUMERIC",
        max_score=Decimal("10.00"),
        required_level=Decimal("5.00"),
        mandatory=True,
        safety_critical=False,
        sort_order=1,
    )
    db.add(crit)
    db.flush()

    rubric = Rubric(criterion_id=crit.id, title="0-10 accuracy scale")
    db.add(rubric)
    db.flush()
    for idx, (val, lbl) in enumerate(
        [(Decimal("0.00"), "Not shown"), (Decimal("5.00"), "Partly"), (Decimal("10.00"), "Full")],
        start=1,
    ):
        db.add(
            RubricLevel(
                rubric_id=rubric.id,
                score_value=val,
                label=lbl,
                description=lbl,
                sort_order=idx,
            )
        )
    db.flush()
    return {"qual": qual, "qv": qv, "nos": nos, "crit": crit}


# ---------------------------------------------------------------------------
# 1. Pure Suppression & Subtraction Attack Defense (Override 1)
# ---------------------------------------------------------------------------


def test_p25_complementary_suppression_blocks_subtraction_attack() -> None:
    # Cell A has 2 distinct persons (< 5 -> primary suppressed).
    # Cell B has 6 distinct persons (smallest safe non-zero group -> complementary suppressed).
    # Cell C has 12 distinct persons (visible).
    # Total is 20 -> attacker knows C=12, Total=20, so A+B=8, cannot isolate A!
    cells = [
        SuppressibleCell(key="carpentry", label="Carpentry", value=2, distinct_persons=2),
        SuppressibleCell(key="plumbing", label="Plumbing", value=6, distinct_persons=6),
        SuppressibleCell(key="tailoring", label="Tailoring", value=12, distinct_persons=12),
    ]
    out, safe_total, total_sup = apply_complementary_suppression(cells, threshold=5)
    assert safe_total == 20
    assert not total_sup
    assert out[0].suppressed is True and out[0].suppression_reason == "SMALL_CELL"
    assert out[1].suppressed is True and out[1].suppression_reason == "COMPLEMENTARY_SUPPRESSION"
    assert out[2].suppressed is False

    # Single non-zero cell (< 5) -> total itself must ALSO be suppressed!
    single_small = [
        SuppressibleCell(key="solo", label="Solo Trade", value=3, distinct_persons=3),
    ]
    out2, safe_total2, total_sup2 = apply_complementary_suppression(single_small, threshold=5)
    assert out2[0].suppressed is True
    assert safe_total2 is None
    assert total_sup2 is True

    # Assessor workload histogram merges bins until non-empty bins >= threshold
    bins, hist_sup, total_a = build_merged_workload_histogram(
        [0, 0, 1, 1, 1, 2, 2, 4, 4, 7], threshold=5
    )
    assert not hist_sup and total_a == 10
    assert all((b["assessor_count"] or 0) >= 5 for b in bins)

    # Fewer than threshold assessors -> full suppression
    bins_small, hist_sup2, _ = build_merged_workload_histogram([0, 1, 4], threshold=5)
    assert hist_sup2 is True
    assert bins_small[0]["display"] == "fewer than 5"

    # CSV formula injection neutralization
    assert csv_formula_safe("=cmd()").startswith("'=")
    assert csv_formula_safe("+123").startswith("'+")
    assert csv_formula_safe("-123").startswith("'-")
    assert csv_formula_safe("@SUM(A1)").startswith("'@")


# ---------------------------------------------------------------------------
# 2. Analytics Accuracy, Read-Only, Suppression, Cache & Exports (Overrides 1 & 7)
# ---------------------------------------------------------------------------


def test_p25_analytics_accuracy_suppression_cache_export_and_rbac(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Analytics Admin")
    worker_u = _create_user(db_session, role="WORKER", name="Blocked Worker")
    assessor_u = _create_user(db_session, role="ASSESSOR", name="Blocked Assessor")
    rev_u = _create_user(db_session, role="AWARDING_REVIEWER", name="Blocked Reviewer")
    assessor_p = AssessorProfile(
        user_id=assessor_u.id, trade_specialisations=["Tailoring"], region="Chennai", active=True
    )
    db_session.add(assessor_p)
    db_session.flush()

    qbundle = _seed_qual_and_criterion(db_session)
    qual, qv, nos, crit = qbundle["qual"], qbundle["qv"], qbundle["nos"], qbundle["crit"]

    # Create 6 workers in "Tailoring" (safe >= 5) and 2 workers in "Plumbing" (< 5 -> small cell).
    now = datetime.now(UTC)
    workers_tailoring: list[WorkerProfile] = []
    for idx in range(6):
        wu = _create_user(db_session, role="WORKER", name=f"SecretWorkerT{idx}")
        wp = WorkerProfile(
            user_id=wu.id,
            trade="Tailoring",
            location="Chennai",
            preferred_language="en",
        )
        db_session.add(wp)
        db_session.flush()
        workers_tailoring.append(wp)

        assn = AssessmentAssignment(
            worker_id=wp.id,
            assessor_id=assessor_p.id,
            qualification_id=qual.id,
            qualification_version_id=qv.id,
            mode="HYBRID",
            status="APPROVED",
            created_by=admin.id,
            created_at=now - timedelta(days=5),
        )
        db_session.add(assn)
        db_session.flush()
        db_session.add(
            AssessmentStatusHistory(
                assignment_id=assn.id,
                from_status=None,
                to_status="SCHEDULED",
                actor_id=admin.id,
                at=now - timedelta(hours=10),
            )
        )
        db_session.add(
            AssessmentStatusHistory(
                assignment_id=assn.id,
                from_status="SCHEDULED",
                to_status="APPROVED",
                actor_id=rev_u.id,
                at=now - timedelta(hours=2),
            )
        )
        task = AssessmentTask(
            assignment_id=assn.id,
            nos_id=nos.id,
            nos_code=nos.nos_code,
            title="Task 1",
            sort_order=1,
        )
        db_session.add(task)
        db_session.flush()
        ev = Evidence(
            assignment_id=assn.id,
            worker_id=wp.id,
            task_id=task.id,
            criterion_id=crit.id,
            type="VIDEO",
            device_id="dev-p25",
            sha256="a" * 64,
            captured_at=now - timedelta(seconds=25),
            captured_by=assessor_u.id,
            status="VERIFIED" if idx < 5 else "REJECTED",
            original_filename="clip.mp4",
            mime="video/mp4",
            size_bytes=1024,
            created_at=now - timedelta(seconds=20),
            processed_at=now - timedelta(seconds=10),
        )
        db_session.add(ev)
        sg_run = SkillGapRun(
            assignment_id=assn.id,
            worker_id=wp.id,
            qualification_id=qual.id,
            qualification_version_id=qv.id,
            run_number=1,
            status="APPROVED",
            engine_version="v1",
            input_fingerprint=f"fp-{idx}-{uuid.uuid4().hex[:6]}",
            total_criteria=1,
            demonstrated_count=0,
            partially_demonstrated_count=0,
            gap_identified_count=1,
            pending_verification_count=0,
            generated_by=assessor_u.id,
        )
        db_session.add(sg_run)
        db_session.flush()
        db_session.add(
            SkillGapResult(
                run_id=sg_run.id,
                assignment_id=assn.id,
                criterion_id=crit.id,
                nos_id=nos.id,
                status="GAP_IDENTIFIED",
                worker_reason_code="NEED_PRACTICE",
                explanation="Practice required",
            )
        )

    db_session.add(
        WorkerProfile(
            user_id=worker_u.id,
            trade="Plumbing",
            location="Madurai",
            preferred_language="en",
        )
    )
    wu_p1 = _create_user(db_session, role="WORKER", name="SecretWorkerP1")
    db_session.add(
        WorkerProfile(
            user_id=wu_p1.id,
            trade="Plumbing",
            location="Madurai",
            preferred_language="en",
        )
    )
    db_session.commit()

    # Non-admins get 403 across all admin analytics endpoints
    for u in (worker_u, assessor_u, rev_u):
        h = _auth_header(client, u)
        assert client.get("/api/v1/admin/analytics", headers=h).status_code == 403
        assert client.get("/api/v1/admin/analytics/export", headers=h).status_code == 403

    admin_h = _auth_header(client, admin)
    resp1 = client.get("/api/v1/admin/analytics", headers=admin_h)
    assert resp1.status_code == 200, resp1.text
    data = resp1.json()["data"]
    assert data["cache_hit"] is False
    assert data["suppression_threshold"] == 5

    # Distinct-worker trade counts: Plumbing (2) is SMALL_CELL AND Tailoring (6) is
    # COMPLEMENTARY_SUPPRESSION to prevent subtraction from total (2+6=8)!
    trade_items = {it["key"]: it for it in data["trade_counts"]["items"]}
    assert trade_items["Plumbing"]["suppressed"] is True
    assert trade_items["Plumbing"]["suppression_reason"] == "SMALL_CELL"
    assert trade_items["Plumbing"]["display"] == "fewer than 5"
    assert trade_items["Tailoring"]["suppressed"] is True
    assert trade_items["Tailoring"]["suppression_reason"] == "COMPLEMENTARY_SUPPRESSION"

    # Most common gaps: PC-01 has 6 distinct workers >= 5 -> visible!
    assert len(data["most_common_gaps"]["items"]) == 1
    assert data["most_common_gaps"]["items"][0]["distinct_workers"] == 6

    # Evidence failure/rejection rates (6 distinct workers >= 5 -> visible)
    assert data["evidence_statistics"]["rejection_rate_suppressed"] is False
    assert data["evidence_statistics"]["rejection_rate_pct"] == 16.7
    assert data["evidence_statistics"]["median_processing_seconds"] == 10.0

    # Funnel median time in SCHEDULED -> APPROVED = 8.0 hours across 6 distinct workers
    sched_stage = next(s for s in data["assessment_funnel"] if s["status"] == "SCHEDULED")
    assert sched_stage["distinct_workers"] == 6
    assert sched_stage["median_hours_in_stage"] == 8.0

    # Second call with same filters hits cache with identical computed_at
    resp2 = client.get("/api/v1/admin/analytics", headers=admin_h)
    assert resp2.status_code == 200
    assert resp2.json()["data"]["cache_hit"] is True
    assert resp2.json()["data"]["computed_at"] == data["computed_at"]

    # Forced refresh recomputes cleanly
    resp3 = client.get("/api/v1/admin/analytics?force_refresh=true", headers=admin_h)
    assert resp3.status_code == 200
    assert resp3.json()["data"]["cache_hit"] is False

    # Export CSV: zero PII (no SecretWorker names/emails) and suppressed values preserved
    exp = client.get("/api/v1/admin/analytics/export?format=csv", headers=admin_h)
    assert exp.status_code == 200
    csv_body = exp.text
    assert "SecretWorker" not in csv_body
    assert "@skillbridge.test" not in csv_body
    assert "fewer than 5" in csv_body

    # Audit trail records export
    audit_exp = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "ADMIN_ANALYTICS_EXPORTED")
    )
    assert audit_exp is not None


# ---------------------------------------------------------------------------
# 3. Audit Keyset Viewer, Sanitizer, Masking & Range Chain Verification
# ---------------------------------------------------------------------------


def test_p25_audit_viewer_masking_keyset_and_tamper_detection(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Audit Admin")
    worker_u = _create_user(db_session, role="WORKER", name="Regular Worker")

    # Sanity unit check on payload sanitizer & contact masking
    cleaned = sanitize_audit_payload(
        {
            "reason": "Sensitive medical reason should be stripped",
            "comment": "Private reviewer comment",
            "email": "alice.worker@example.com",
            "mobile": "+91 9876543210",
            "note_embedded": "Reach bob@test.org or 9123456789",
            "assignment_id": 42,
            "count": 3,
        }
    )
    assert cleaned["reason"] == "[REDACTED]"
    assert cleaned["comment"] == "[REDACTED]"
    assert cleaned["email"] == "a***@example.com"
    assert cleaned["mobile"] == "******3210"
    assert cleaned["assignment_id"] == 42
    assert "9123456789" not in mask_contact_strings("call 9123456789")

    audit = AuditService(db_session)
    for i in range(6):
        audit.log(
            actor_id=admin.id,
            action=f"P25_SAMPLE_EVENT_{i}",
            entity="sample_rec",
            entity_id=i,
            old=None,
            new={
                "reason": f"Secret internal reason #{i}",
                "email": f"person{i}@example.com",
                "count": i + 1,
            },
        )
    db_session.commit()

    # Non-admin 403
    assert (
        client.get("/api/v1/admin/audit", headers=_auth_header(client, worker_u)).status_code
        == 403
    )

    admin_h = _auth_header(client, admin)
    page1 = client.get("/api/v1/admin/audit?limit=3", headers=admin_h)
    assert page1.status_code == 200, page1.text
    p1_data = page1.json()["data"]
    assert len(p1_data["items"]) == 3
    assert p1_data["has_more"] is True
    cursor = p1_data["next_cursor_id"]
    assert cursor is not None

    page2 = client.get(
        f"/api/v1/admin/audit?limit=3&cursor_id={cursor}&direction=older",
        headers=admin_h,
    )
    assert page2.status_code == 200
    p2_ids = [it["id"] for it in page2.json()["data"]["items"]]
    assert all(pid < cursor for pid in p2_ids)

    # Confirm free text stripped and emails masked in API output
    ev_resp = client.get(
        "/api/v1/admin/audit?action=P25_SAMPLE_EVENT_2", headers=admin_h
    ).json()["data"]["items"][0]
    assert ev_resp["new_summary"]["reason"] == "[REDACTED]"
    assert "person2@example.com" not in str(ev_resp["new_summary"])
    assert "p***@example.com" in str(ev_resp["new_summary"])

    # Verify chain in resumable batch of 3 -> intact
    v1 = client.post(
        "/api/v1/admin/audit/verify-chain",
        headers=admin_h,
        json={"batch_size": 3},
    )
    assert v1.status_code == 200
    v1_d = v1.json()["data"]
    assert v1_d["status"] == "intact"
    assert v1_d["checked_count"] == 3
    assert v1_d["has_more"] is True

    # Resume from next_cursor_id
    v2 = client.post(
        "/api/v1/admin/audit/verify-chain",
        headers=admin_h,
        json={"from_id": v1_d["next_cursor_id"], "batch_size": 500},
    )
    assert v2.status_code == 200
    assert v2.json()["data"]["status"] == "intact"

    # Directly tamper one row in DB -> verify-chain catches exact broken_at_id!
    victim = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "P25_SAMPLE_EVENT_3")
    )
    assert victim is not None
    db_session.execute(
        text("UPDATE audit_logs SET action = 'TAMPERED_ACTION' WHERE id = :id"),
        {"id": victim.id},
    )
    db_session.commit()
    db_session.expire_all()

    v_broken = client.post(
        "/api/v1/admin/audit/verify-chain",
        headers=admin_h,
        json={"batch_size": 500},
    )
    assert v_broken.status_code == 200
    bd = v_broken.json()["data"]
    assert bd["status"] == "broken"
    assert bd["broken_at_id"] == victim.id
    assert bd["reason"] == "row_hash_mismatch"
    assert bd["expected_hash_prefix"] != bd["actual_hash_prefix"]


# ---------------------------------------------------------------------------
# 4. Maker-Checker Corrections: COI, Separation, FINAL Block, P12 Link
# ---------------------------------------------------------------------------


def test_p25_correction_workflow_separation_coi_final_block_and_apply(
    client: TestClient, db_session: Session
) -> None:
    admin1 = _create_user(db_session, role="ADMIN", name="Admin One")
    admin2 = _create_user(db_session, role="ADMIN", name="Admin Two")
    assessor_u = _create_user(db_session, role="ASSESSOR", name="Assessor C")
    verifier_rev = _create_user(db_session, role="AWARDING_REVIEWER", name="COI Verifier")
    clean_rev = _create_user(db_session, role="AWARDING_REVIEWER", name="Clean Reviewer")
    worker_u = _create_user(db_session, role="WORKER", name="Worker C")

    assessor_p = AssessorProfile(
        user_id=assessor_u.id, trade_specialisations=["Tailoring"], active=True
    )
    worker_p = WorkerProfile(user_id=worker_u.id, trade="Tailoring", preferred_language="en")
    db_session.add_all([assessor_p, worker_p])
    db_session.flush()

    qbundle = _seed_qual_and_criterion(db_session)
    qual, qv, crit = qbundle["qual"], qbundle["qv"], qbundle["crit"]

    assn = AssessmentAssignment(
        worker_id=worker_p.id,
        assessor_id=assessor_p.id,
        qualification_id=qual.id,
        qualification_version_id=qv.id,
        mode="ONLINE",
        status="SUBMITTED_BY_ASSESSOR",
        created_by=admin1.id,
    )
    db_session.add(assn)
    db_session.flush()

    task = AssessmentTask(
        assignment_id=assn.id,
        nos_id=qbundle["nos"].id,
        nos_code=qbundle["nos"].nos_code,
        title="Task 1",
        sort_order=1,
    )
    db_session.add(task)
    db_session.flush()

    res = AssessmentResult(
        assignment_id=assn.id,
        criterion_id=crit.id,
        task_id=task.id,
        score=Decimal("5.00"),
        entered_by=assessor_u.id,
        version=1,
        client_id=uuid.uuid4(),
    )
    db_session.add(res)
    ev = Evidence(
        assignment_id=assn.id,
        worker_id=worker_p.id,
        task_id=task.id,
        criterion_id=crit.id,
        type="PHOTO",
        device_id="dev-p25",
        sha256="b" * 64,
        captured_at=datetime.now(UTC),
        captured_by=assessor_u.id,
        status="VERIFIED",
        original_filename="seam.jpg",
        mime="image/jpeg",
        size_bytes=512,
    )
    db_session.add(ev)
    db_session.flush()
    db_session.add(
        EvidenceVerification(
            evidence_id=ev.id,
            verifier_id=verifier_rev.id,
            decision="VERIFIED",
        )
    )
    db_session.commit()

    assessor_h = _auth_header(client, assessor_u)
    admin1_h = _auth_header(client, admin1)
    admin2_h = _auth_header(client, admin2)
    coi_rev_h = _auth_header(client, verifier_rev)
    clean_rev_h = _auth_header(client, clean_rev)

    # P12 correction creation automatically opens paired P25 CorrectionRequest
    p12_corr = client.post(
        f"/api/v1/assessments/{assn.id}/corrections",
        headers=assessor_h,
        json={"criterion_id": crit.id, "new_score": 10, "reason": "Re-measured tape margin"},
    )
    assert p12_corr.status_code == 201, p12_corr.text

    cr_list = client.get("/api/v1/corrections", headers=clean_rev_h).json()["data"]
    assert len(cr_list) == 1
    cr = cr_list[0]
    assert cr["subject_type"] == "RESULT"
    assert cr["original_snapshot"]["score"] == "5.00"
    assert cr["proposed_change"]["score"] == "10.00"

    # Override 3: ADMIN gets 403 trying to decide a RESULT correction!
    assert (
        client.post(
            f"/api/v1/corrections/{cr['id']}/decide",
            headers=admin1_h,
            json={"decision": "APPROVED", "version": cr["version"]},
        ).status_code
        == 403
    )

    # COI reviewer who verified evidence gets 403!
    assert (
        client.post(
            f"/api/v1/corrections/{cr['id']}/decide",
            headers=coi_rev_h,
            json={"decision": "APPROVED", "version": cr["version"]},
        ).status_code
        == 403
    )

    # Rejecting requires note (>= 3 chars)
    assert (
        client.post(
            f"/api/v1/corrections/{cr['id']}/decide",
            headers=clean_rev_h,
            json={"decision": "REJECTED", "decision_note": "ok", "version": cr["version"]},
        ).status_code
        == 422
    )

    # Stale version returns 409
    assert (
        client.post(
            f"/api/v1/corrections/{cr['id']}/decide",
            headers=clean_rev_h,
            json={"decision": "APPROVED", "version": 999},
        ).status_code
        == 409
    )

    # Eligible reviewer approves
    dec = client.post(
        f"/api/v1/corrections/{cr['id']}/decide",
        headers=clean_rev_h,
        json={
            "decision": "APPROVED",
            "decision_note": "Verified measurement log",
            "version": cr["version"],
        },
    )
    assert dec.status_code == 200
    assert dec.json()["data"]["status"] == "APPROVED"

    # Applying writes through AssessmentResult & AssessmentCorrection and records applied_ref
    app_res = client.post(
        f"/api/v1/corrections/{cr['id']}/apply",
        headers=clean_rev_h,
        json={"version": dec.json()["data"]["version"]},
    )
    assert app_res.status_code == 200
    applied_d = app_res.json()["data"]
    assert applied_d["status"] == "APPLIED"
    assert applied_d["applied_ref"]["result_version_after"] == 2

    db_session.expire_all()
    updated_result = db_session.scalar(
        select(AssessmentResult).where(AssessmentResult.id == res.id)
    )
    assert updated_result is not None and updated_result.score == Decimal("10.00")
    linked_corr = db_session.scalar(
        select(AssessmentCorrection).where(
            AssessmentCorrection.id == applied_d["applied_ref"]["assessment_correction_id"]
        )
    )
    assert linked_corr is not None and linked_corr.status == "APPROVED"

    # Support correction: ADMIN1 creates -> ADMIN2 approves; ADMIN1 cannot approve own;
    # AWARDING_REVIEWER gets 403 on support correction; apply returns 409 not-yet-supported.
    sup_c = client.post(
        "/api/v1/corrections",
        headers=admin1_h,
        json={
            "subject_type": "EVIDENCE_VERIFICATION",
            "subject_id": ev.id,
            "assignment_id": assn.id,
            "reason": "Timestamp display label fix",
            "proposed_change": {"support_note": "Flagged for metadata check"},
        },
    )
    assert sup_c.status_code == 201
    sup_id = sup_c.json()["data"]["id"]
    sup_v = sup_c.json()["data"]["version"]

    assert (
        client.post(
            f"/api/v1/corrections/{sup_id}/decide",
            headers=admin1_h,
            json={"decision": "APPROVED", "version": sup_v},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/corrections/{sup_id}/decide",
            headers=clean_rev_h,
            json={"decision": "APPROVED", "version": sup_v},
        ).status_code
        == 403
    )
    sup_dec = client.post(
        f"/api/v1/corrections/{sup_id}/decide",
        headers=admin2_h,
        json={"decision": "APPROVED", "decision_note": "Support record ack", "version": sup_v},
    )
    assert sup_dec.status_code == 200
    # Support apply refuses and keeps applied_at=None
    assert (
        client.post(
            f"/api/v1/corrections/{sup_id}/apply",
            headers=admin2_h,
        ).status_code
        == 409
    )

    # Override 4: Approved RESULT correction BLOCKED when a FINAL report decision exists!
    cr2 = client.post(
        "/api/v1/corrections",
        headers=assessor_h,
        json={
            "subject_type": "RESULT",
            "subject_id": res.id,
            "assignment_id": assn.id,
            "reason": "Late edit before report finalize",
            "proposed_change": {"new_score": 5},
        },
    ).json()["data"]
    cr2_dec = client.post(
        f"/api/v1/corrections/{cr2['id']}/decide",
        headers=clean_rev_h,
        json={"decision": "APPROVED", "version": cr2["version"]},
    ).json()["data"]

    rep = AssessmentReport(
        assignment_id=assn.id,
        version=1,
        status="FINAL",
        source_ids={"gap_run_id": 1},
        reviewer_snapshot={},
        worker_snapshot={},
        content_hash="f" * 64,
        template_version="v1",
        engine_version="v1",
        generated_by=assessor_u.id,
        pdf_status="READY",
    )
    db_session.add(rep)
    db_session.flush()
    db_session.add(
        ReportDecision(
            report_id=rep.id,
            assignment_id=assn.id,
            decision="APPROVED",
            comment="Finalized",
            decided_by=clean_rev.id,
            decider_role="AWARDING_REVIEWER",
        )
    )
    db_session.commit()

    blocked_apply = client.post(
        f"/api/v1/corrections/{cr2['id']}/apply",
        headers=clean_rev_h,
        json={"version": cr2_dec["version"]},
    )
    assert blocked_apply.status_code == 409
    assert "FINAL" in blocked_apply.text


# ---------------------------------------------------------------------------
# 5. Retention Dry-Run First, Dual Control, Exclusions & Caps (Override 5)
# ---------------------------------------------------------------------------


def test_p25_retention_safety_dual_control_and_protected_exclusions(
    client: TestClient, db_session: Session, monkeypatch: Any
) -> None:
    admin1 = _create_user(db_session, role="ADMIN", name="Ret Admin 1")
    admin2 = _create_user(db_session, role="ADMIN", name="Ret Admin 2")
    assessor_u = _create_user(db_session, role="ASSESSOR", name="Ret Assessor")
    worker_u = _create_user(db_session, role="WORKER", name="Ret Worker")
    assessor_p = AssessorProfile(user_id=assessor_u.id, trade_specialisations=["T"], active=True)
    worker_p = WorkerProfile(user_id=worker_u.id, trade="T", preferred_language="en")
    db_session.add_all([assessor_p, worker_p])
    db_session.flush()

    qual = Qualification(
        code="QP-RET-1", title="Ret Qual", sector="S", nsqf_level=4, status="ACTIVE"
    )
    db_session.add(qual)
    db_session.flush()
    qv = QualificationVersion(
        qualification_id=qual.id, version="1", status="ACTIVE", is_active=True
    )
    db_session.add(qv)
    db_session.flush()

    nos_r = QualificationNOS(version_id=qv.id, nos_code="NOS-RET-1", title="Ret NOS", sort_order=1)
    db_session.add(nos_r)
    db_session.flush()
    crit_r = PerformanceCriterion(
        nos_id=nos_r.id,
        criterion_code="PC-RET",
        description="Ret criterion",
        scoring_type="PASS_FAIL",
        mandatory=True,
        safety_critical=False,
        sort_order=1,
    )
    db_session.add(crit_r)
    db_session.flush()

    term_assn = AssessmentAssignment(
        worker_id=worker_p.id,
        assessor_id=assessor_p.id,
        qualification_id=qual.id,
        qualification_version_id=qv.id,
        mode="ONLINE",
        status="APPROVED",
        created_by=admin1.id,
    )
    active_assn = AssessmentAssignment(
        worker_id=worker_p.id,
        assessor_id=assessor_p.id,
        qualification_id=qual.id,
        qualification_version_id=qv.id,
        mode="ONLINE",
        status="IN_PROGRESS",
        created_by=admin1.id,
    )
    db_session.add_all([term_assn, active_assn])
    db_session.flush()

    t_term = AssessmentTask(
        assignment_id=term_assn.id,
        nos_id=nos_r.id,
        nos_code=nos_r.nos_code,
        title="Term Task",
        sort_order=1,
    )
    t_act = AssessmentTask(
        assignment_id=active_assn.id,
        nos_id=nos_r.id,
        nos_code=nos_r.nos_code,
        title="Active Task",
        sort_order=1,
    )
    db_session.add_all([t_term, t_act])
    db_session.flush()

    old_dt = datetime.now(UTC) - timedelta(days=200)
    ev_up = Evidence(
        assignment_id=term_assn.id,
        worker_id=worker_p.id,
        task_id=t_term.id,
        criterion_id=crit_r.id,
        type="VIDEO",
        device_id="dev-ret",
        sha256="c" * 64,
        captured_at=old_dt,
        captured_by=assessor_u.id,
        status="UPLOADING",
        original_filename="old.mp4",
        mime="video/mp4",
        size_bytes=100,
        storage_key="staging/old.mp4",
        created_at=old_dt,
    )
    db_session.add(ev_up)
    db_session.flush()

    # Eligible rows on terminal assignment:
    db_session.add(
        UploadSession(
            id=uuid.uuid4(),
            evidence_id=ev_up.id,
            provider_upload_id="up-p25",
            chunk_size=1024,
            total_parts=1,
            status="EXPIRED",
            expires_at=old_dt,
            created_by=assessor_u.id,
            created_at=old_dt,
        )
    )
    ev_sup = Evidence(
        assignment_id=term_assn.id,
        worker_id=worker_p.id,
        task_id=t_term.id,
        criterion_id=crit_r.id,
        type="VIDEO",
        device_id="dev-ret",
        sha256="d" * 64,
        captured_at=old_dt,
        captured_by=assessor_u.id,
        status="SUPERSEDED",
        original_filename="orig.mp4",
        mime="video/mp4",
        size_bytes=100,
        storage_key="evidence/orig_must_stay.mp4",
        playback_key="playback/old_deriv.mp4",
        thumbnail_keys=["thumbs/t1.jpg"],
        created_at=old_dt,
    )
    # Protected active assignment row MUST NEVER be touched:
    ev_active_quar = Evidence(
        assignment_id=active_assn.id,
        worker_id=worker_p.id,
        task_id=t_act.id,
        criterion_id=crit_r.id,
        type="PHOTO",
        device_id="dev-ret",
        sha256="e" * 64,
        captured_at=old_dt,
        captured_by=assessor_u.id,
        status="UPLOAD_FAILED",
        scan_status="INFECTED",
        flags={"malware_detected": True, "quarantine_key": "quarantine/must_keep_active.jpg"},
        original_filename="keep_active.jpg",
        mime="image/jpeg",
        size_bytes=100,
        storage_key="quarantine/must_keep_active.jpg",
        created_at=old_dt,
    )
    db_session.add_all([ev_sup, ev_active_quar])
    db_session.commit()

    admin1_h = _auth_header(client, admin1)
    admin2_h = _auth_header(client, admin2)

    # Dry-run succeeds even while RETENTION_EXECUTE_ENABLED=False
    dry = client.post("/api/v1/admin/retention/runs", headers=admin1_h, json={"mode": "DRY_RUN"})
    assert dry.status_code == 200
    dry_d = dry.json()["data"]
    assert dry_d["counts"]["eligible_by_category"]["expired_upload_sessions"] == 1
    assert dry_d["counts"]["eligible_by_category"]["superseded_derivatives"] == 1
    assert dry_d["counts"]["eligible_by_category"]["quarantined_files_expired"] == 0

    # Default feature flag blocks EXECUTE (403)
    blocked_exec = client.post(
        "/api/v1/admin/retention/runs",
        headers=admin2_h,
        json={
            "mode": "EXECUTE",
            "dry_run_id": dry_d["id"],
            "confirmation_token": dry_d["confirmation_token"],
            "confirmation_phrase": RETENTION_CONFIRMATION_PHRASE,
            "recent_backup_confirmed": True,
            "reason": "Testing retention disabled by default",
        },
    )
    assert blocked_exec.status_code == 403

    # Enable flag, verify self-approve blocked (403), then 2nd admin approves
    monkeypatch.setattr(settings, "RETENTION_EXECUTE_ENABLED", True)
    assert (
        client.post(
            f"/api/v1/admin/retention/runs/{dry_d['id']}/approve",
            headers=admin1_h,
            json={"reason": "Self approval must fail"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/admin/retention/runs/{dry_d['id']}/approve",
            headers=admin2_h,
            json={"reason": "Backup verified in S3 snapshot"},
        ).status_code
        == 200
    )

    fake_storage = _FakeStorage()
    from app.modules.governance.retention_service import RetentionRunRequest
    from app.modules.workers.service import RequestContext

    exec_res = RetentionService(db_session, storage=fake_storage).run_retention(
        RequestContext(
            user=CurrentUser(
                id=admin1.id,
                role="ADMIN",
                status=admin1.status,
                language=admin1.language,
                name=admin1.name,
            )
        ),
        RetentionRunRequest(
            mode="EXECUTE",
            dry_run_id=dry_d["id"],
            confirmation_token=dry_d["confirmation_token"],
            confirmation_phrase=RETENTION_CONFIRMATION_PHRASE,
            recent_backup_confirmed=True,
            reason="Routine quarterly derivative cleanup",
        ),
    )
    assert exec_res.counts["total_deleted"] == 2
    assert "playback/old_deriv.mp4" in fake_storage.deleted_keys
    assert "evidence/orig_must_stay.mp4" not in fake_storage.deleted_keys
    assert "quarantine/must_keep_active.jpg" not in fake_storage.deleted_keys

    db_session.expire_all()
    refreshed_sup = db_session.scalar(select(Evidence).where(Evidence.id == ev_sup.id))
    assert refreshed_sup is not None
    assert refreshed_sup.playback_key is None
    assert refreshed_sup.storage_key == "evidence/orig_must_stay.mp4"

    # Reusing the same confirmation token fails with 409
    assert (
        client.post(
            "/api/v1/admin/retention/runs",
            headers=admin1_h,
            json={
                "mode": "EXECUTE",
                "dry_run_id": dry_d["id"],
                "confirmation_token": dry_d["confirmation_token"],
                "confirmation_phrase": RETENTION_CONFIRMATION_PHRASE,
                "recent_backup_confirmed": True,
                "reason": "Replay token must be rejected",
            },
        ).status_code
        == 409
    )


# ---------------------------------------------------------------------------
# 6. System Settings Bounds & AI Governance Non-Mutation (Overrides 6 & 8)
# ---------------------------------------------------------------------------


def test_p25_settings_hard_minimums_and_ai_governance_non_mutation(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Settings Admin")
    worker_u = _create_user(db_session, role="WORKER", name="Snapshot Worker")
    assessor_u = _create_user(db_session, role="ASSESSOR", name="Snapshot Assessor")
    worker_p = WorkerProfile(user_id=worker_u.id, trade="Tailoring", preferred_language="en")
    assessor_p = AssessorProfile(
        user_id=assessor_u.id, trade_specialisations=["Tailoring"], active=True
    )
    db_session.add_all([worker_p, assessor_p])
    db_session.flush()

    qbundle = _seed_qual_and_criterion(db_session)
    assn = AssessmentAssignment(
        worker_id=worker_p.id,
        assessor_id=assessor_p.id,
        qualification_id=qbundle["qual"].id,
        qualification_version_id=qbundle["qv"].id,
        mode="ONLINE",
        status="SUBMITTED_BY_ASSESSOR",
        created_by=admin.id,
    )
    db_session.add(assn)
    db_session.flush()
    t6 = AssessmentTask(
        assignment_id=assn.id,
        nos_id=qbundle["nos"].id,
        nos_code=qbundle["nos"].nos_code,
        title="Task 1",
        sort_order=1,
    )
    db_session.add(t6)
    db_session.flush()
    res = AssessmentResult(
        assignment_id=assn.id,
        criterion_id=qbundle["crit"].id,
        task_id=t6.id,
        score=Decimal("5.00"),
        entered_by=assessor_u.id,
        version=1,
        client_id=uuid.uuid4(),
    )
    db_session.add(res)
    db_session.commit()

    admin_h = _auth_header(client, admin)

    # Below code-level hard minimum -> 422
    assert (
        client.put(
            "/api/v1/admin/settings/password_min_length",
            headers=admin_h,
            json={"value": 4, "reason": "Lowering too far"},
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/v1/admin/settings/small_cell_threshold",
            headers=admin_h,
            json={"value": 2},
        ).status_code
        == 422
    )
    # Security setting without reason -> 422
    assert (
        client.put(
            "/api/v1/admin/settings/password_min_length",
            headers=admin_h,
            json={"value": 12},
        ).status_code
        == 422
    )
    ok_set = client.put(
        "/api/v1/admin/settings/password_min_length",
        headers=admin_h,
        json={"value": 12, "reason": "Annual security policy tightening"},
    )
    assert ok_set.status_code == 200
    assert ok_set.json()["data"]["value"] == 12

    settings_list = client.get("/api/v1/admin/settings", headers=admin_h).json()["data"]
    assert "NEW sessions only" in settings_list["security_notice"]

    # AI telemetry non-blocking + registry + zero-PII + non-mutation proof
    models_resp = client.get("/api/v1/admin/ai/models", headers=admin_h)
    assert models_resp.status_code == 200
    models = models_resp.json()["data"]["models"]
    assert len(models) >= 8

    # Direct non-blocking telemetry insert & instrumentation check
    test_bind = db_session.get_bind()
    assert isinstance(test_bind, Engine)
    record_ai_invocation(
        component="skill_gap",
        outcome="OK",
        latency_ms=14.5,
        bind=test_bind,
    )
    record_ai_invocation(
        component="skill_extraction",
        outcome="CONSENT_BLOCKED",
        latency_ms=3.2,
        bind=test_bind,
    )

    metrics = client.get("/api/v1/admin/ai/metrics?period_days=7", headers=admin_h).json()["data"]
    comps = {c["component"]: c for c in metrics["components"]}
    assert comps["skill_gap"]["ok_count"] >= 1
    assert comps["skill_extraction"]["consent_blocked_count"] >= 1

    # Retire model + upload evaluation -> NEVER modifies official assessment_results
    retire = client.post(f"/api/v1/admin/ai/models/{models[0]['id']}/retire", headers=admin_h)
    assert retire.status_code == 200 and retire.json()["data"]["status"] == "RETIRED"

    ev_up = client.post(
        "/api/v1/admin/ai/evaluations",
        headers=admin_h,
        json={
            "model_id": models[0]["id"],
            "name": "Quarterly Synthetic Eval",
            "dataset_label": "synthetic-bench-v1",
            "metrics": {"f1": 0.92},
            "is_synthetic": True,
            "notes": "Synthetic validation only",
        },
    )
    assert ev_up.status_code == 201 and ev_up.json()["data"]["is_synthetic"] is True

    # Snapshot invariance: official result score and version remain completely untouched!
    db_session.expire_all()
    unchanged = db_session.scalar(select(AssessmentResult).where(AssessmentResult.id == res.id))
    assert unchanged is not None
    assert unchanged.score == Decimal("5.00")
    assert unchanged.version == 1

    # Ensure AIRequestLog contains zero user_id/text columns
    raw_log_cols = {c.name for c in AIRequestLog.__table__.columns}
    assert "user_id" not in raw_log_cols and "input_text" not in raw_log_cols
