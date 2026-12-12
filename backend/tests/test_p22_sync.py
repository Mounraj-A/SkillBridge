"""Comprehensive backend tests for P22 offline synchronisation and conflict handling."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.rbac import CurrentUser
from app.core.security import create_access_token
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentCorrection,
    AssessmentResult,
    AssessmentTask,
    AssessorObservation,
    ScoringFlag,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.evidence.models import Evidence
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationVersion,
)
from app.modules.skillgap.models import SkillGapRun
from app.modules.sync.models import SyncBatch, SyncConflict, SyncOperation
from app.modules.sync.schemas import SyncOperationIn, SyncPushRequest
from app.modules.sync.service import SyncService
from app.modules.users.models import Role, User
from app.modules.workers.models import Consent, WorkerProfile
from app.modules.workers.service import RequestContext


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p22"}


def _ensure_role(db: Session, name: str) -> Role:
    r = db.scalar(select(Role).where(Role.name == name))
    if r is None:
        r = Role(name=name, description=f"{name} role")
        db.add(r)
        db.flush()
    return r


def _make_user(db: Session, *, name: str, role: str) -> User:
    r = _ensure_role(db, role)
    u = User(
        name=name,
        email=f"{uuid.uuid4().hex[:8]}@t.local",
        role_id=r.id,
        status="ACTIVE",
        language="en",
        otp_verified=True,
    )
    db.add(u)
    db.flush()
    return u


def _setup_sync_fixture(db: Session, *, status: str = "IN_PROGRESS") -> dict[str, object]:
    admin = _make_user(db, name="Admin One", role="ADMIN")
    a_user = _make_user(db, name="Assessor Sync", role="ASSESSOR")
    a_prof = AssessorProfile(user_id=a_user.id, trade_specialisations=["Tailoring"], active=True)
    other_a_user = _make_user(db, name="Other Assessor", role="ASSESSOR")
    other_a_prof = AssessorProfile(
        user_id=other_a_user.id, trade_specialisations=["Tailoring"], active=True
    )
    w_user = _make_user(db, name="Worker Devi", role="WORKER")
    db.add_all([a_prof, other_a_prof])
    db.flush()

    w_prof = WorkerProfile(
        user_id=w_user.id,
        trade="Tailoring",
        years_experience=6.0,
        location="Madurai",
        preferred_language="ta",
    )
    db.add(w_prof)
    db.flush()

    db.add(Consent(user_id=w_user.id, consent_type="MEDIA", version="v1", granted=True))

    qual = Qualification(
        code=f"QP-S-{uuid.uuid4().hex[:5]}",
        title="Tailoring Sync",
        nsqf_level=4,
        sector="Apparel",
        is_illustrative=False,
    )
    db.add(qual)
    db.flush()
    qv = QualificationVersion(
        qualification_id=qual.id, version="v1", status="ACTIVE", is_active=True
    )
    db.add(qv)
    db.flush()

    nos = QualificationNOS(version_id=qv.id, nos_code="NOS-S1", title="Stitching", sort_order=1)
    db.add(nos)
    db.flush()

    crit_num = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="CRIT-NUM",
        description="Seam precision",
        scoring_type="NUMERIC",
        max_score=Decimal("10.00"),
        required_level=Decimal("6.00"),
        mandatory=True,
        safety_critical=False,
        sort_order=1,
    )
    crit_pf = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="CRIT-PF",
        description="Safety check",
        scoring_type="PASS_FAIL",
        mandatory=False,
        safety_critical=False,
        sort_order=2,
    )
    db.add_all([crit_num, crit_pf])
    db.flush()

    # Criterion from another qualification version (to test CRITERION_NOT_IN_VERSION)
    other_qv = QualificationVersion(qualification_id=qual.id, version="v2-other", is_active=False)
    db.add(other_qv)
    db.flush()
    other_nos = QualificationNOS(
        version_id=other_qv.id, nos_code="NOS-OTHER", title="Other", sort_order=1
    )
    db.add(other_nos)
    db.flush()
    foreign_crit = PerformanceCriterion(
        nos_id=other_nos.id,
        criterion_code="CRIT-FOREIGN",
        description="Foreign crit",
        scoring_type="PASS_FAIL",
        mandatory=False,
        safety_critical=False,
        sort_order=1,
    )
    db.add(foreign_crit)
    db.flush()

    assn = AssessmentAssignment(
        worker_id=w_prof.id,
        assessor_id=a_prof.id,
        qualification_id=qual.id,
        qualification_version_id=qv.id,
        mode="OFFLINE",
        status=status,
        scheduled_at=datetime.now(UTC),
        started_at=datetime.now(UTC) if status == "IN_PROGRESS" else None,
        submitted_at=datetime.now(UTC) if status == "SUBMITTED_BY_ASSESSOR" else None,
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
    db.commit()

    return {
        "admin": admin,
        "assessor": a_user,
        "other_assessor": other_a_user,
        "worker": w_user,
        "worker_prof": w_prof,
        "assignment": assn,
        "task": task,
        "crit_num": crit_num,
        "crit_pf": crit_pf,
        "foreign_crit": foreign_crit,
    }


def test_p22_idempotent_replay_crash_recovery_and_client_id_fingerprint(
    client: TestClient, db_session: Session
) -> None:
    fx = _setup_sync_fixture(db_session, status="IN_PROGRESS")
    assessor = fx["assessor"]
    assn = fx["assignment"]
    task = fx["task"]
    crit_num = fx["crit_num"]
    crit_pf = fx["crit_pf"]
    assert isinstance(assessor, User)
    assert isinstance(assn, AssessmentAssignment)
    assert isinstance(task, AssessmentTask)
    assert isinstance(crit_num, PerformanceCriterion)
    assert isinstance(crit_pf, PerformanceCriterion)

    batch_id = str(uuid.uuid4())
    cid1 = str(uuid.uuid4())
    cid2 = str(uuid.uuid4())

    body = {
        "client_batch_id": batch_id,
        "assignment_id": assn.id,
        "device_id": "tablet-1",
        "operations": [
            {
                "client_id": cid1,
                "op_type": "RESULT_UPSERT",
                "criterion_id": crit_num.id,
                "task_id": task.id,
                "base_version": None,
                "score": "8.50",
                "observation": "Accurate seam",
                "is_borderline": True,
                "needs_more_evidence": False,
            },
            {
                "client_id": cid2,
                "op_type": "OBSERVATION_APPEND",
                "task_id": task.id,
                "criterion_id": crit_pf.id,
                "observation": "Worker wore thimble",
            },
        ],
    }

    r1 = client.post("/api/v1/sync/push", json=body, headers=_headers(assessor))
    assert r1.status_code == 200, r1.text
    d1 = r1.json()["data"]
    assert d1["status"] == "APPLIED"
    assert d1["counts"] == {"applied": 2, "conflicts": 0, "rejected": 0, "duplicates": 0}
    assert d1["results"][0]["server_version_after"] == 1

    # Combined RESULT_UPSERT + flags updated atomically
    res_row = db_session.scalar(
        select(AssessmentResult).where(
            AssessmentResult.assignment_id == assn.id,
            AssessmentResult.criterion_id == crit_num.id,
        )
    )
    assert res_row is not None
    assert res_row.is_borderline is True
    assert res_row.score == Decimal("8.50")

    # Replay exact same batch -> identical outcome without duplicate rows
    r2 = client.post("/api/v1/sync/push", json=body, headers=_headers(assessor))
    assert r2.status_code == 200
    assert r2.json()["data"]["batch_id"] == d1["batch_id"]
    assert db_session.scalar(select(func.count(AssessorObservation.id))) == 1

    # Reusing cid1 in a new batch with SAME fingerprint -> DUPLICATE;
    # DIFFERENT fingerprint -> REJECTED(CLIENT_ID_REUSED)
    new_cid3 = str(uuid.uuid4())
    replay_op_res = client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(uuid.uuid4()),
            "assignment_id": assn.id,
            "device_id": "tablet-1",
            "operations": [body["operations"][0]],
        },
        headers=_headers(assessor),
    )
    assert replay_op_res.status_code == 200
    assert replay_op_res.json()["data"]["results"][0]["outcome"] == "DUPLICATE"

    tampered_cid_res = client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(uuid.uuid4()),
            "assignment_id": assn.id,
            "device_id": "tablet-1",
            "operations": [
                {
                    "client_id": cid1,
                    "op_type": "RESULT_UPSERT",
                    "criterion_id": crit_num.id,
                    "task_id": task.id,
                    "base_version": 1,
                    "score": "9.00",
                }
            ],
        },
        headers=_headers(assessor),
    )
    assert tampered_cid_res.status_code == 200
    assert tampered_cid_res.json()["data"]["results"][0]["outcome"] == "REJECTED"
    assert tampered_cid_res.json()["data"]["results"][0]["reason_code"] == "CLIENT_ID_REUSED"

    # Simulated crash mid-batch: batch stuck in RECEIVED with cid3 already recorded
    crash_batch_uuid = uuid.uuid4()
    crash_batch = SyncBatch(
        assessor_user_id=assessor.id,
        assignment_id=assn.id,
        client_batch_id=crash_batch_uuid,
        device_id="tablet-1",
        status="RECEIVED",
        counts={"applied": 0, "conflicts": 0, "rejected": 0, "duplicates": 0},
        request_fingerprint="",
    )
    crash_op_done = SyncOperationIn(
        client_id=uuid.UUID(new_cid3),
        op_type="OBSERVATION_APPEND",
        task_id=task.id,
        criterion_id=crit_pf.id,
        observation="Obs pre-crash",
    )
    new_cid4 = str(uuid.uuid4())
    crash_op_pending = SyncOperationIn(
        client_id=uuid.UUID(new_cid4),
        op_type="OBSERVATION_APPEND",
        task_id=task.id,
        criterion_id=crit_pf.id,
        observation="Obs post-crash",
    )
    from app.modules.sync.service import _batch_fingerprint, _op_fingerprint

    crash_req = SyncPushRequest(
        client_batch_id=crash_batch_uuid,
        assignment_id=assn.id,
        device_id="tablet-1",
        operations=[crash_op_done, crash_op_pending],
    )
    crash_batch.request_fingerprint = _batch_fingerprint(crash_req)
    db_session.add(crash_batch)
    db_session.flush()
    db_session.add(
        SyncOperation(
            batch_id=crash_batch.id,
            assignment_id=assn.id,
            client_id=uuid.UUID(new_cid3),
            op_type="OBSERVATION_APPEND",
            entity_key=f"obs:{task.id}:{crit_pf.id}",
            op_fingerprint=_op_fingerprint(crash_op_done),
            outcome="APPLIED",
        )
    )
    db_session.commit()

    resume_res = client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(crash_batch_uuid),
            "assignment_id": assn.id,
            "device_id": "tablet-1",
            "operations": [
                {
                    "client_id": new_cid3,
                    "op_type": "OBSERVATION_APPEND",
                    "task_id": task.id,
                    "criterion_id": crit_pf.id,
                    "observation": "Obs pre-crash",
                },
                {
                    "client_id": new_cid4,
                    "op_type": "OBSERVATION_APPEND",
                    "task_id": task.id,
                    "criterion_id": crit_pf.id,
                    "observation": "Obs post-crash",
                },
            ],
        },
        headers=_headers(assessor),
    )
    assert resume_res.status_code == 200
    rd = resume_res.json()["data"]
    assert rd["results"][0]["outcome"] == "DUPLICATE"
    assert rd["results"][1]["outcome"] == "APPLIED"


def test_p22_savepoints_intra_batch_version_chain_validation_and_future_timestamp(
    client: TestClient, db_session: Session
) -> None:
    fx = _setup_sync_fixture(db_session, status="IN_PROGRESS")
    assessor = fx["assessor"]
    assn = fx["assignment"]
    task = fx["task"]
    crit_num = fx["crit_num"]
    crit_pf = fx["crit_pf"]
    foreign_crit = fx["foreign_crit"]
    assert isinstance(assessor, User)
    assert isinstance(assn, AssessmentAssignment)
    assert isinstance(task, AssessmentTask)
    assert isinstance(crit_num, PerformanceCriterion)
    assert isinstance(crit_pf, PerformanceCriterion)
    assert isinstance(foreign_crit, PerformanceCriterion)

    far_future = (datetime.now(UTC) + timedelta(minutes=25)).isoformat()
    res = client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(uuid.uuid4()),
            "assignment_id": assn.id,
            "device_id": "tablet-1",
            "operations": [
                # 1. Valid initial insert -> v1
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "RESULT_UPSERT",
                    "criterion_id": crit_num.id,
                    "task_id": task.id,
                    "base_version": None,
                    "score": "7.00",
                },
                # 2. Same batch sequential op using v1 produced above -> v2!
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "FLAGS_SET",
                    "criterion_id": crit_num.id,
                    "task_id": task.id,
                    "base_version": 1,
                    "is_borderline": True,
                    "needs_more_evidence": True,
                },
                # 3. Invalid score (> max_score 10) -> REJECTED without rolling back ops 1 & 2
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "RESULT_UPSERT",
                    "criterion_id": crit_num.id,
                    "task_id": task.id,
                    "base_version": 2,
                    "score": "99.00",
                },
                # 4. Foreign qualification version criterion -> REJECTED(CRITERION_NOT_IN_VERSION)
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "RESULT_UPSERT",
                    "criterion_id": foreign_crit.id,
                    "task_id": task.id,
                    "base_version": None,
                    "outcome": "PASS",
                },
                # 5. Far-future client_timestamp -> REJECTED(INVALID_VALUE)
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "OBSERVATION_APPEND",
                    "task_id": task.id,
                    "criterion_id": crit_pf.id,
                    "observation": "Valid text bad clock",
                    "client_timestamp": far_future,
                },
                # 6. Mandatory NOT_ASSESSED disallowed server-side -> REJECTED
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "RESULT_UPSERT",
                    "criterion_id": crit_num.id,
                    "task_id": task.id,
                    "base_version": 2,
                    "outcome": "NOT_ASSESSED",
                    "observation": "Cannot skip mandatory",
                },
            ],
        },
        headers=_headers(assessor),
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["status"] == "PARTIAL"
    assert data["counts"] == {"applied": 2, "conflicts": 0, "rejected": 4, "duplicates": 0}
    assert [r["outcome"] for r in data["results"]] == [
        "APPLIED",
        "APPLIED",
        "REJECTED",
        "REJECTED",
        "REJECTED",
        "REJECTED",
    ]
    assert data["results"][0]["server_version_after"] == 1
    assert data["results"][1]["server_version_after"] == 2
    assert data["results"][3]["reason_code"] == "CRITERION_NOT_IN_VERSION"

    row = db_session.scalar(
        select(AssessmentResult).where(
            AssessmentResult.assignment_id == assn.id,
            AssessmentResult.criterion_id == crit_num.id,
        )
    )
    assert row is not None and row.version == 2 and row.is_borderline is True


def test_p22_two_devices_conflict_concurrent_apply_as_new_and_resolutions(
    client: TestClient, db_session: Session
) -> None:
    fx = _setup_sync_fixture(db_session, status="IN_PROGRESS")
    assessor = fx["assessor"]
    assn = fx["assignment"]
    task = fx["task"]
    crit_num = fx["crit_num"]
    assert isinstance(assessor, User)
    assert isinstance(assn, AssessmentAssignment)
    assert isinstance(task, AssessmentTask)
    assert isinstance(crit_num, PerformanceCriterion)

    # Device A pushes first -> APPLIED (v1)
    r_a = client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(uuid.uuid4()),
            "assignment_id": assn.id,
            "device_id": "device-A",
            "operations": [
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "RESULT_UPSERT",
                    "criterion_id": crit_num.id,
                    "task_id": task.id,
                    "base_version": None,
                    "score": "6.00",
                    "observation": "Device A initial",
                }
            ],
        },
        headers=_headers(assessor),
    )
    assert r_a.status_code == 200 and r_a.json()["data"]["counts"]["applied"] == 1

    # Device B pushes stale base_version=None -> CONFLICT (never overwrites v1!)
    dev_b_cid = str(uuid.uuid4())
    r_b = client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(uuid.uuid4()),
            "assignment_id": assn.id,
            "device_id": "device-B",
            "operations": [
                {
                    "client_id": dev_b_cid,
                    "op_type": "RESULT_UPSERT",
                    "criterion_id": crit_num.id,
                    "task_id": task.id,
                    "base_version": None,
                    "score": "9.00",
                    "observation": "Device B better score",
                }
            ],
        },
        headers=_headers(assessor),
    )
    assert r_b.status_code == 200
    rb_op = r_b.json()["data"]["results"][0]
    assert rb_op["outcome"] == "CONFLICT"
    assert rb_op["reason_code"] == "VERSION_MISMATCH"
    conflict_id = rb_op["conflict_id"]

    # Server value remains Device A's 6.00 (v1)
    cur_res = db_session.scalar(
        select(AssessmentResult).where(
            AssessmentResult.assignment_id == assn.id,
            AssessmentResult.criterion_id == crit_num.id,
        )
    )
    assert cur_res is not None and cur_res.score == Decimal("6.00")

    # Device A advances server to v2 BEFORE Device B resolves -> APPLY_LOCAL_AS_NEW
    # must return 409 + fresh conflict
    r_a2 = client.put(
        f"/api/v1/assessments/{assn.id}/results/{crit_num.id}",
        json={"score": "7.50", "observation": "Online bump to v2", "version": 1},
        headers=_headers(assessor),
    )
    assert r_a2.status_code == 200

    res_stale = client.post(
        f"/api/v1/sync/conflicts/{conflict_id}/resolve",
        json={"resolution": "APPLY_LOCAL_AS_NEW", "note": "Prefer Device B observation"},
        headers=_headers(assessor),
    )
    assert res_stale.status_code == 409
    fresh_conflict_id = res_stale.json()["error"]["details"]["fresh_conflict_id"]

    # Now resolve the fresh conflict cleanly (v2 -> v3)
    res_ok = client.post(
        f"/api/v1/sync/conflicts/{fresh_conflict_id}/resolve",
        json={"resolution": "APPLY_LOCAL_AS_NEW", "note": "Confirmed Device B after checking v2"},
        headers=_headers(assessor),
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["data"]["server_version_after"] == 3

    # Replay same resolution -> idempotent
    res_replay = client.post(
        f"/api/v1/sync/conflicts/{fresh_conflict_id}/resolve",
        json={"resolution": "APPLY_LOCAL_AS_NEW", "note": "Confirmed Device B after checking v2"},
        headers=_headers(assessor),
    )
    assert res_replay.status_code == 200 and res_replay.json()["data"]["replayed"] is True

    # Different resolution -> 409
    res_diff = client.post(
        f"/api/v1/sync/conflicts/{fresh_conflict_id}/resolve",
        json={"resolution": "KEEP_SERVER"},
        headers=_headers(assessor),
    )
    assert res_diff.status_code == 409

    # Verify audit trail contains original_client_id -> new_client_id chain
    # and resolved conflict preserved
    chain_audit = db_session.scalar(
        select(AuditLog)
        .where(
            AuditLog.action == "SYNC_CONFLICT_RESOLVED",
            AuditLog.entity_id == str(fresh_conflict_id),
        )
        .limit(1)
    )
    assert chain_audit is not None
    assert chain_audit.new_value["original_client_id"] == dev_b_cid
    assert "new_client_id" in chain_audit.new_value
    assert (
        db_session.scalar(select(SyncConflict).where(SyncConflict.id == fresh_conflict_id))
        is not None
    )


def test_p22_submitted_correction_cancelled_pull_observations_admin_and_rbac(
    client: TestClient, db_session: Session
) -> None:
    fx = _setup_sync_fixture(db_session, status="IN_PROGRESS")
    admin = fx["admin"]
    assessor = fx["assessor"]
    other_assessor = fx["other_assessor"]
    worker = fx["worker"]
    assn = fx["assignment"]
    task = fx["task"]
    crit_num = fx["crit_num"]
    crit_pf = fx["crit_pf"]
    assert isinstance(admin, User)
    assert isinstance(assessor, User)
    assert isinstance(other_assessor, User)
    assert isinstance(worker, User)
    assert isinstance(assn, AssessmentAssignment)
    assert isinstance(task, AssessmentTask)
    assert isinstance(crit_num, PerformanceCriterion)
    assert isinstance(crit_pf, PerformanceCriterion)

    # Seed submitted result + scoring flag + gap run + evidence to assert pull exclusion
    res_row = AssessmentResult(
        assignment_id=assn.id,
        criterion_id=crit_num.id,
        task_id=task.id,
        score=Decimal("7.00"),
        entered_by=assessor.id,
    )
    db_session.add(res_row)
    db_session.add(
        ScoringFlag(
            assignment_id=assn.id,
            criterion_id=crit_num.id,
            flag_type="LOW_SCORE",
            severity="MEDIUM",
            explanation="Advisory low score",
            input_fingerprint="b" * 64,
            engine_version="p17-rules-v1",
        )
    )
    db_session.add(
        Evidence(
            assignment_id=assn.id,
            worker_id=fx["worker_prof"].id,  # type: ignore[attr-defined]
            task_id=task.id,
            criterion_id=crit_num.id,
            type="PHOTO",
            original_filename="ev.jpg",
            sha256="a" * 64,
            size_bytes=123,
            mime="image/jpeg",
            captured_at=datetime.now(UTC),
            captured_by=assessor.id,
            device_id="dev-1",
            storage_key="k/1",
            status="VERIFIED",
        )
    )
    db_session.add(
        SkillGapRun(
            assignment_id=assn.id,
            worker_id=assn.worker_id,
            qualification_id=assn.qualification_id,
            qualification_version_id=assn.qualification_version_id,
            run_number=1,
            status="APPROVED",
            engine_version="p18-v1",
            input_fingerprint="f" * 64,
            total_criteria=2,
            demonstrated_count=1,
            partially_demonstrated_count=0,
            gap_identified_count=0,
            pending_verification_count=1,
            generated_by=assessor.id,
        )
    )
    assn.status = "SUBMITTED_BY_ASSESSOR"
    assn.submitted_at = datetime.now(UTC)
    db_session.commit()

    # Pull on SUBMITTED_BY_ASSESSOR omits scoring flags, gap runs, and evidence
    pull_sub = client.get(f"/api/v1/sync/pull/{assn.id}", headers=_headers(assessor))
    assert pull_sub.status_code == 200
    pull_json = pull_sub.json()["data"]
    assert set(pull_json.keys()) == {
        "assignment_id",
        "status",
        "assignment_version",
        "etag",
        "results",
        "observations",
    }

    # Push offline score + observation to SUBMITTED_BY_ASSESSOR -> ASSIGNMENT_SUBMITTED conflicts
    push_sub = client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(uuid.uuid4()),
            "assignment_id": assn.id,
            "device_id": "tablet-1",
            "operations": [
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "RESULT_UPSERT",
                    "criterion_id": crit_num.id,
                    "task_id": task.id,
                    "base_version": 1,
                    "score": "8.00",
                },
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "OBSERVATION_APPEND",
                    "task_id": task.id,
                    "criterion_id": crit_pf.id,
                    "observation": "Note written offline after submit",
                },
            ],
        },
        headers=_headers(assessor),
    )
    assert push_sub.status_code == 200
    r_sub = push_sub.json()["data"]["results"]
    assert all(
        r["outcome"] == "CONFLICT" and r["reason_code"] == "ASSIGNMENT_SUBMITTED"
        for r in r_sub
    )
    score_cid = r_sub[0]["conflict_id"]
    obs_cid = r_sub[1]["conflict_id"]

    # Resolve score conflict with CORRECTION_REQUESTED -> creates 1 correction
    corr_res = client.post(
        f"/api/v1/sync/conflicts/{score_cid}/resolve",
        json={"resolution": "CORRECTION_REQUESTED", "note": "Missed bonus stitch"},
        headers=_headers(assessor),
    )
    assert corr_res.status_code == 200
    assert corr_res.json()["data"]["correction_id"] is not None
    assert db_session.scalar(select(func.count(AssessmentCorrection.id))) == 1
    db_session.refresh(res_row)
    assert res_row.score == Decimal("7.00")

    # Observation conflict resolved with DISCARDED preserves client_snapshot text in DB history
    obs_disc = client.post(
        f"/api/v1/sync/conflicts/{obs_cid}/resolve",
        json={"resolution": "DISCARDED", "note": "Copied manually"},
        headers=_headers(assessor),
    )
    assert obs_disc.status_code == 200

    # Admin gets metadata ONLY (no snapshots, no notes) and 403 on push/pull/resolve
    admin_confs = client.get(
        f"/api/v1/sync/conflicts?assignment_id={assn.id}", headers=_headers(admin)
    )
    assert admin_confs.status_code == 200
    for c in admin_confs.json()["data"]:
        assert "server_snapshot" not in c
        assert "client_snapshot" not in c
        assert "resolution_note" not in c

    admin_batches = client.get(
        f"/api/v1/sync/admin/batches?assignment_id={assn.id}", headers=_headers(admin)
    )
    assert admin_batches.status_code == 200 and len(admin_batches.json()["data"]) >= 1
    assert client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(uuid.uuid4()),
            "assignment_id": assn.id,
            "device_id": "d",
            "operations": [
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "OBSERVATION_APPEND",
                    "task_id": task.id,
                    "observation": "x",
                }
            ],
        },
        headers=_headers(admin),
    ).status_code == 403
    assert client.get(f"/api/v1/sync/pull/{assn.id}", headers=_headers(admin)).status_code == 403
    assert client.post(
        f"/api/v1/sync/conflicts/{obs_cid}/resolve",
        json={"resolution": "KEEP_SERVER"},
        headers=_headers(admin),
    ).status_code == 403

    # Worker & unassigned assessor get 403
    assert client.get(f"/api/v1/sync/pull/{assn.id}", headers=_headers(worker)).status_code == 403
    assert client.get("/api/v1/sync/conflicts", headers=_headers(worker)).status_code == 403
    assert (
        client.get(f"/api/v1/sync/pull/{assn.id}", headers=_headers(other_assessor)).status_code
        == 403
    )

    # Cancelled assignment: pull returns status CANCELLED and empty results/observations
    assn.status = "CANCELLED"
    db_session.commit()
    pull_can = client.get(f"/api/v1/sync/pull/{assn.id}", headers=_headers(assessor))
    assert pull_can.status_code == 200
    assert pull_can.json()["data"]["status"] == "CANCELLED"
    assert pull_can.json()["data"]["results"] == []
    assert pull_can.json()["data"]["observations"] == []

    # Post-completion read window check (APPROVED > 30d denied)
    assn.status = "APPROVED"
    assn.updated_at = datetime.now(UTC) - timedelta(
        days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS + 2
    )
    db_session.commit()
    assert client.get(f"/api/v1/sync/pull/{assn.id}", headers=_headers(assessor)).status_code == 403


def test_p22_caps_rate_limit_and_concurrent_push_serialization(
    client: TestClient, db_session: Session, test_engine: Engine, monkeypatch: object
) -> None:
    fx = _setup_sync_fixture(db_session, status="IN_PROGRESS")
    assessor = fx["assessor"]
    assn = fx["assignment"]
    task = fx["task"]
    crit_num = fx["crit_num"]
    assert isinstance(assessor, User)
    assert isinstance(assn, AssessmentAssignment)
    assert isinstance(task, AssessmentTask)
    assert isinstance(crit_num, PerformanceCriterion)

    # Batch > 200 ops -> 422
    too_many_ops = [
        {
            "client_id": str(uuid.uuid4()),
            "op_type": "OBSERVATION_APPEND",
            "task_id": task.id,
            "observation": f"obs {i}",
        }
        for i in range(201)
    ]
    assert (
        client.post(
            "/api/v1/sync/push",
            json={
                "client_batch_id": str(uuid.uuid4()),
                "assignment_id": assn.id,
                "device_id": "t",
                "operations": too_many_ops,
            },
            headers=_headers(assessor),
        ).status_code
        == 422
    )

    # Payload size cap -> 413
    monkeypatch.setattr(settings, "SYNC_MAX_BATCH_PAYLOAD_BYTES", 200)  # type: ignore[attr-defined]
    assert (
        client.post(
            "/api/v1/sync/push",
            json={
                "client_batch_id": str(uuid.uuid4()),
                "assignment_id": assn.id,
                "device_id": "t",
                "operations": [
                    {
                        "client_id": str(uuid.uuid4()),
                        "op_type": "OBSERVATION_APPEND",
                        "task_id": task.id,
                        "observation": "x" * 300,
                    }
                ],
            },
            headers=_headers(assessor),
        ).status_code
        == 413
    )
    monkeypatch.setattr(settings, "SYNC_MAX_BATCH_PAYLOAD_BYTES", 1024 * 1024)  # type: ignore[attr-defined]

    # Concurrent pushes for the SAME assignment serialize cleanly under SELECT ... FOR UPDATE:
    # one succeeds APPLIED (v1) and one detects VERSION_MISMATCH CONFLICT without lost updates.
    session_factory = sessionmaker(
        bind=test_engine, autocommit=False, autoflush=False, expire_on_commit=False
    )
    actor = CurrentUser(
        id=assessor.id, role="ASSESSOR", status="ACTIVE", language="en", name=assessor.name
    )

    def _run_concurrent_push(score_val: Decimal) -> str:
        with session_factory() as s:
            ctx = RequestContext(user=actor, ip="127.0.0.1", device="concurrent-test")
            req = SyncPushRequest(
                client_batch_id=uuid.uuid4(),
                assignment_id=assn.id,
                device_id=f"dev-{score_val}",
                operations=[
                    SyncOperationIn(
                        client_id=uuid.uuid4(),
                        op_type="RESULT_UPSERT",
                        criterion_id=crit_num.id,
                        task_id=task.id,
                        base_version=None,
                        score=score_val,
                    )
                ],
            )
            resp = SyncService(s).push_batch(ctx, req)
            return resp.results[0].outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_run_concurrent_push, Decimal("6.00"))
        f2 = pool.submit(_run_concurrent_push, Decimal("8.00"))
        outcomes = sorted([f1.result(), f2.result()])

    assert outcomes == ["APPLIED", "CONFLICT"]

    # Observation cap enforcement
    monkeypatch.setattr(settings, "MAX_OBSERVATIONS_PER_ASSIGNMENT", 1)  # type: ignore[attr-defined]
    obs_res = client.post(
        "/api/v1/sync/push",
        json={
            "client_batch_id": str(uuid.uuid4()),
            "assignment_id": assn.id,
            "device_id": "t",
            "operations": [
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "OBSERVATION_APPEND",
                    "task_id": task.id,
                    "observation": "First obs",
                },
                {
                    "client_id": str(uuid.uuid4()),
                    "op_type": "OBSERVATION_APPEND",
                    "task_id": task.id,
                    "observation": "Second obs over cap",
                },
            ],
        },
        headers=_headers(assessor),
    )
    assert obs_res.status_code == 200
    assert [r["outcome"] for r in obs_res.json()["data"]["results"]] == ["APPLIED", "REJECTED"]

    # Rate limit enforcement (429) on push
    monkeypatch.setattr(settings, "SYNC_PUSH_RATE_LIMIT_PER_MINUTE", 1)  # type: ignore[attr-defined]
    from app.core.rate_limit import get_redis_client

    try:
        rc = get_redis_client()
        rc.delete(f"ratelimit:sync_push:{assessor.id}")
        _ = client.post(
            "/api/v1/sync/push",
            json={
                "client_batch_id": str(uuid.uuid4()),
                "assignment_id": assn.id,
                "device_id": "t",
                "operations": [
                    {
                        "client_id": str(uuid.uuid4()),
                        "op_type": "FLAGS_SET",
                        "criterion_id": crit_num.id,
                        "task_id": task.id,
                        "base_version": 1,
                        "is_borderline": True,
                    }
                ],
            },
            headers=_headers(assessor),
        )
        r429 = client.post(
            "/api/v1/sync/push",
            json={
                "client_batch_id": str(uuid.uuid4()),
                "assignment_id": assn.id,
                "device_id": "t",
                "operations": [
                    {
                        "client_id": str(uuid.uuid4()),
                        "op_type": "FLAGS_SET",
                        "criterion_id": crit_num.id,
                        "task_id": task.id,
                        "base_version": 2,
                        "is_borderline": False,
                    }
                ],
            },
            headers=_headers(assessor),
        )
        assert r429.status_code == 429
    finally:
        monkeypatch.setattr(settings, "SYNC_PUSH_RATE_LIMIT_PER_MINUTE", 30)  # type: ignore[attr-defined]
        monkeypatch.setattr(settings, "MAX_OBSERVATIONS_PER_ASSIGNMENT", 100)  # type: ignore[attr-defined]
