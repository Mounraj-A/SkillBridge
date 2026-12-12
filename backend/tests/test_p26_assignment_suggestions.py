"""Tests for P26 Part 5 (X-12): read-only rule-based assessor assignment suggestions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.modules.assessments.models import AssessmentAssignment
from app.modules.assessors.models import (
    AssessorAvailability,
    AssessorCredential,
    AssessorProfile,
)
from app.modules.audit.models import AuditLog
from app.modules.auth.repository import AuthRepository
from app.modules.qualifications.models import Qualification, QualificationVersion
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile


def _create_user(
    db: Session,
    *,
    role: str,
    name: str,
    mobile: str,
    status: str = "ACTIVE",
) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        mobile=mobile,
        role_id=role_obj.id,
        role_obj=role_obj,
        password_hash=hash_password("StrongPass123!"),
        language="en",
        status=status,
        otp_verified=True,
    )
    db.add(user)
    db.flush()
    return user


def _headers(user: User) -> dict[str, str]:
    tok = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {tok}"}


def _seed_qualification(db: Session, *, code: str, title: str, sector: str) -> QualificationVersion:
    qual = Qualification(
        code=code,
        title=title,
        sector=sector,
        nsqf_level=3,
        is_illustrative=True,
    )
    db.add(qual)
    db.flush()
    qv = QualificationVersion(
        qualification_id=qual.id,
        version="1.0",
        status="ACTIVE",
        embedding_status="DONE",
    )
    db.add(qv)
    db.flush()
    return qv


def _seed_worker(
    db: Session,
    *,
    name: str,
    mobile: str,
    location: str | None,
) -> WorkerProfile:
    user = _create_user(db, role="WORKER", name=name, mobile=mobile)
    worker = WorkerProfile(
        user_id=user.id,
        trade="Tailoring",
        location=location,
    )
    db.add(worker)
    db.add(
        Consent(
            user_id=user.id,
            consent_type="DATA",
            granted=True,
            version="1.0",
            created_at=datetime.now(UTC),
        )
    )
    db.flush()
    return worker


def _seed_assessor(
    db: Session,
    *,
    name: str,
    mobile: str,
    trades: list[str],
    region: str | None,
    active: bool = True,
    user_status: str = "ACTIVE",
    cred_status: str = "VERIFIED",
    cred_valid_days: int = 180,
    slot_start: datetime | None = None,
    slot_end: datetime | None = None,
) -> AssessorProfile:
    user = _create_user(db, role="ASSESSOR", name=name, mobile=mobile, status=user_status)
    profile = AssessorProfile(
        user_id=user.id,
        trade_specialisations=trades,
        region=region,
        active=active,
    )
    db.add(profile)
    db.flush()

    now = datetime.now(UTC)
    db.add(
        AssessorCredential(
            assessor_id=profile.id,
            name=f"NSDC Cert {user.id}",
            credential_type="CERT",
            issuer="SkillBridge QA",
            valid_from=now - timedelta(days=30),
            valid_until=now + timedelta(days=cred_valid_days),
            status=cred_status,
        )
    )
    if slot_start is not None and slot_end is not None:
        db.add(
            AssessorAvailability(
                assessor_id=profile.id,
                start_at=slot_start,
                end_at=slot_end,
            )
        )
    db.flush()
    return profile


def _collect_keys(obj: Any) -> list[str]:
    keys: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.append(str(k))
            keys.extend(_collect_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.extend(_collect_keys(item))
    return keys


def test_assessor_suggestions_role_guard_and_read_only(
    client: TestClient,
    db_session: Session,
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Admin User", mobile="+919800001001")
    assessor = _create_user(
        db_session, role="ASSESSOR", name="Assessor User", mobile="+919800001002"
    )
    reviewer = _create_user(
        db_session, role="AWARDING_REVIEWER", name="Reviewer User", mobile="+919800001003"
    )
    worker = _seed_worker(
        db_session, name="Meena Devi", mobile="+919800001004", location="Coimbatore, Tamil Nadu"
    )
    qv = _seed_qualification(
        db_session, code="SUG-TAIL-01", title="Tailoring Assistant", sector="Apparel & Tailoring"
    )
    assignment = AssessmentAssignment(
        worker_id=worker.id,
        qualification_id=qv.qualification_id,
        qualification_version_id=qv.id,
        created_by=admin.id,
        status="PROFILE_SUBMITTED",
        duration_minutes=90,
    )
    db_session.add(assignment)
    db_session.commit()

    # Non-admin roles must be rejected
    for u in (worker.user, assessor, reviewer):
        resp = client.get(
            f"/api/v1/assessments/{assignment.id}/assessor-suggestions",
            headers=_headers(u),
        )
        assert resp.status_code == 403

    unauth = client.get(f"/api/v1/assessments/{assignment.id}/assessor-suggestions")
    assert unauth.status_code == 401

    audit_before = db_session.scalar(select(func.count(AuditLog.id))) or 0
    ok = client.get(
        f"/api/v1/assessments/{assignment.id}/assessor-suggestions",
        headers=_headers(admin),
    )
    assert ok.status_code == 200
    body = ok.json()["data"]
    assert body["assignment_id"] == assignment.id
    assert "advisory_notice" in body
    # Read-only: zero audit entries or assignment mutations created by suggestions lookup
    db_session.expire_all()
    refreshed = db_session.get(AssessmentAssignment, assignment.id)
    assert refreshed is not None
    assert refreshed.assessor_id is None
    audit_after = db_session.scalar(select(func.count(AuditLog.id))) or 0
    assert audit_after == audit_before


def test_assessor_suggestions_ranking_exclusions_privacy_and_manual_freedom(
    client: TestClient,
    db_session: Session,
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Admin Two", mobile="+919800002001")
    worker = _seed_worker(
        db_session,
        name="Kavitha S",
        mobile="+919800002002",
        location="Coimbatore District",
    )
    qv = _seed_qualification(
        db_session, code="SUG-TAIL-02", title="Tailoring Operator", sector="Apparel"
    )

    slot_start = datetime.now(UTC) + timedelta(days=2)
    slot_end = slot_start + timedelta(hours=4)

    target = AssessmentAssignment(
        worker_id=worker.id,
        qualification_id=qv.qualification_id,
        qualification_version_id=qv.id,
        created_by=admin.id,
        status="PROFILE_SUBMITTED",
        duration_minutes=90,
    )
    db_session.add(target)
    db_session.flush()

    # 1. Eligible, Coimbatore match, 0 open load -> expected rank #1
    top_assessor = _seed_assessor(
        db_session,
        name="Region Low Load",
        mobile="+919800002010",
        trades=["Apparel", "Tailoring"],
        region="Coimbatore",
        slot_start=slot_start,
        slot_end=slot_end,
    )
    # 2. Eligible, Coimbatore match, 1 open load -> expected rank #2
    busy_local = _seed_assessor(
        db_session,
        name="Region Busy Load",
        mobile="+919800002011",
        trades=["Apparel"],
        region="Coimbatore, TN",
        slot_start=slot_start,
        slot_end=slot_end,
    )
    other_worker = _seed_worker(
        db_session, name="Other Worker", mobile="+919800002099", location="Madurai"
    )
    db_session.add(
        AssessmentAssignment(
            worker_id=other_worker.id,
            qualification_id=qv.qualification_id,
            qualification_version_id=qv.id,
            assessor_id=busy_local.id,
            created_by=admin.id,
            status="ASSESSMENT_ASSIGNED",
            duration_minutes=90,
        )
    )
    # 3. Eligible, different region, 0 open load -> expected rank #3
    remote_assessor = _seed_assessor(
        db_session,
        name="Remote Zero Load",
        mobile="+919800002012",
        trades=["Tailoring"],
        region="Salem",
        slot_start=slot_start,
        slot_end=slot_end,
    )

    # Excluded assessors for explicit reason checks
    expired_cred = _seed_assessor(
        db_session,
        name="Expired Cred",
        mobile="+919800002020",
        trades=["Apparel"],
        region="Coimbatore",
        cred_valid_days=-2,
        slot_start=slot_start,
        slot_end=slot_end,
    )
    wrong_trade = _seed_assessor(
        db_session,
        name="Wrong Trade",
        mobile="+919800002021",
        trades=["Electrical"],
        region="Coimbatore",
        slot_start=slot_start,
        slot_end=slot_end,
    )
    inactive_assessor = _seed_assessor(
        db_session,
        name="Inactive Assessor",
        mobile="+919800002022",
        trades=["Apparel"],
        region="Coimbatore",
        active=False,
        slot_start=slot_start,
        slot_end=slot_end,
    )
    no_slot_assessor = _seed_assessor(
        db_session,
        name="No Slot Assessor",
        mobile="+919800002023",
        trades=["Apparel"],
        region="Coimbatore",
        slot_start=slot_start + timedelta(days=10),
        slot_end=slot_start + timedelta(days=10, hours=2),
    )
    overlapping_assessor = _seed_assessor(
        db_session,
        name="Overlapping Assessor",
        mobile="+919800002024",
        trades=["Apparel"],
        region="Coimbatore",
        slot_start=slot_start,
        slot_end=slot_end,
    )
    other_worker_2 = _seed_worker(
        db_session, name="Other Worker Two", mobile="+919800002098", location="Madurai"
    )
    db_session.add(
        AssessmentAssignment(
            worker_id=other_worker_2.id,
            qualification_id=qv.qualification_id,
            qualification_version_id=qv.id,
            assessor_id=overlapping_assessor.id,
            created_by=admin.id,
            status="SCHEDULED",
            scheduled_at=slot_start + timedelta(minutes=15),
            duration_minutes=90,
        )
    )
    db_session.commit()

    scheduled_param = (slot_start + timedelta(minutes=30)).isoformat()
    resp = client.get(
        f"/api/v1/assessments/{target.id}/assessor-suggestions",
        params={"scheduled_at": scheduled_param, "duration_minutes": 60},
        headers=_headers(admin),
    )
    assert resp.status_code == 200
    data = resp.json()["data"]

    eligible_ids = [item["assessor_id"] for item in data["eligible"]]
    assert eligible_ids[:3] == [top_assessor.id, busy_local.id, remote_assessor.id]
    assert data["eligible"][0]["location_match"] is True
    assert data["eligible"][0]["open_assignments_count"] == 0
    assert data["eligible"][1]["open_assignments_count"] == 1
    assert data["eligible"][2]["location_match"] is False
    assert all(len(item["reasons"]) >= 3 for item in data["eligible"])

    excluded_by_id = {item["assessor_id"]: " ".join(item["reasons"]) for item in data["excluded"]}
    assert "non-expired credential" in excluded_by_id[expired_cred.id]
    assert "do not match" in excluded_by_id[wrong_trade.id]
    assert "inactive" in excluded_by_id[inactive_assessor.id].lower()
    assert "No availability window" in excluded_by_id[no_slot_assessor.id]
    assert "Overlapping" in excluded_by_id[overlapping_assessor.id]

    # Scan response recursively to prove zero performance, consistency, rating, or PII leakage
    all_keys = {k.lower() for k in _collect_keys(data)}
    forbidden_substrings = (
        "kappa",
        "icc",
        "consistency",
        "agreement",
        "rating",
        "rank",
        "score",
        "performance",
        "dispute",
        "appeal",
        "analytics",
        "email",
        "mobile",
        "phone",
        "dob",
        "date_of_birth",
        "gender",
        "aadhaar",
        "address",
    )
    for key in all_keys:
        assert not any(
            bad in key for bad in forbidden_substrings
        ), f"Unexpected forbidden key: {key}"

    serialized = str(data)
    assert "Kavitha S" not in serialized
    assert "+919800002002" not in serialized

    # Admin's manual selection of a non-top assessor (#3 remote_assessor) is never blocked
    assign_resp = client.post(
        f"/api/v1/assessments/{target.id}/assign",
        json={"assessor_id": remote_assessor.id},
        headers=_headers(admin),
    )
    assert assign_resp.status_code == 200, assign_resp.text
    assert assign_resp.json()["data"]["assessor_id"] == remote_assessor.id


def test_assessor_suggestions_rate_limit(
    client: TestClient,
    db_session: Session,
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Admin RL", mobile="+919800003001")
    worker = _seed_worker(
        db_session, name="Worker RL", mobile="+919800003002", location="Trichy"
    )
    qv = _seed_qualification(
        db_session, code="SUG-RL-01", title="Tailoring RL", sector="Apparel"
    )
    assignment = AssessmentAssignment(
        worker_id=worker.id,
        qualification_id=qv.qualification_id,
        qualification_version_id=qv.id,
        created_by=admin.id,
        status="PROFILE_SUBMITTED",
        duration_minutes=90,
    )
    db_session.add(assignment)
    db_session.commit()

    orig_limit = settings.ASSESSOR_SUGGESTIONS_RATE_LIMIT_PER_MINUTE
    settings.ASSESSOR_SUGGESTIONS_RATE_LIMIT_PER_MINUTE = 2
    try:
        assert (
            client.get(
                f"/api/v1/assessments/{assignment.id}/assessor-suggestions",
                headers=_headers(admin),
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/assessments/{assignment.id}/assessor-suggestions",
                headers=_headers(admin),
            ).status_code
            == 200
        )
        blocked = client.get(
            f"/api/v1/assessments/{assignment.id}/assessor-suggestions",
            headers=_headers(admin),
        )
        assert blocked.status_code == 429
    finally:
        settings.ASSESSOR_SUGGESTIONS_RATE_LIMIT_PER_MINUTE = orig_limit
