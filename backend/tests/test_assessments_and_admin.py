from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.config import settings
from app.core.exceptions import ConflictError, ForbiddenError
from app.core.rbac import CurrentUser, ensure_worker_access
from app.core.security import create_access_token, hash_password
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentStatusHistory,
    AssessmentTask,
    Notification,
)
from app.modules.assessments.schemas import AssessmentScheduleRequest
from app.modules.assessments.service import AssessmentService
from app.modules.assessments.state_machine import assert_valid_transition
from app.modules.assessors.models import AssessorAvailability, AssessorCredential, AssessorProfile
from app.modules.audit.service import AuditService
from app.modules.auth.models import RefreshToken
from app.modules.auth.repository import AuthRepository
from app.modules.qualifications.matching.models import WorkerQualificationChoice
from app.modules.qualifications.models import Qualification, QualificationVersion
from app.modules.qualifications.repository import QualificationRepository
from app.modules.users.models import User
from app.modules.workers.models import WorkerProfile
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


def _create_user(
    db: Session,
    *,
    name: str,
    role: str,
    mobile: str,
    email: str | None = None,
    password: str = "StrongDevPass!2026",
) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        email=email,
        mobile=mobile,
        password_hash=hash_password(password),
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
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p10"}


def _seed_tailoring_qual(db: Session) -> tuple[Qualification, QualificationVersion]:
    seed_illustrative_qualification(
        db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder
    )
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    return qual, qual.versions[0]


def _setup_worker_with_choice(
    db: Session, *, user: User, version: QualificationVersion, status: str = "REVIEW_REQUESTED"
) -> WorkerProfile:
    profile = WorkerProfile(user_id=user.id, trade="Tailoring", preferred_language="en")
    db.add(profile)
    db.flush()
    db.add(
        WorkerQualificationChoice(
            worker_id=profile.id,
            qualification_version_id=version.id,
            status=status,
        )
    )
    db.commit()
    db.refresh(profile)
    return profile


def test_admin_user_lifecycle_token_revocation_and_role_guards(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(
        db_session,
        name="Only Admin",
        role="ADMIN",
        mobile="9400000001",
        email="only.admin@skillbridge.local",
    )
    worker_user = _create_user(
        db_session,
        name="Worker User",
        role="WORKER",
        mobile="9400000002",
        email="w1@skillbridge.local",
        password="WorkerPassword!2026",
    )
    plain_user = _create_user(
        db_session,
        name="Plain Assessor",
        role="ASSESSOR",
        mobile="9400000003",
        email="plain.a@skillbridge.local",
        password="AssessorPassword!2026",
    )

    # Non-admin blocked from admin endpoints (403)
    assert (
        client.get("/api/v1/admin/users", headers=_headers(worker_user)).status_code == 403
    )
    assert (
        client.get("/api/v1/admin/dashboard", headers=_headers(plain_user)).status_code == 403
    )

    # Admin users list never returns password hashes
    list_res = client.get("/api/v1/admin/users?search=Worker", headers=_headers(admin))
    assert list_res.status_code == 200
    assert len(list_res.json()["data"]) == 1
    assert "password" not in list_res.text.lower()

    # Cannot deactivate self or last active admin
    self_deact = client.post(
        f"/api/v1/admin/users/{admin.id}/deactivate", headers=_headers(admin)
    )
    assert self_deact.status_code == 409

    # Login plain_user to get access + refresh tokens, then deactivate -> both fail immediately
    login_res = client.post(
        "/api/v1/auth/login",
        json={"identifier": "plain.a@skillbridge.local", "password": "AssessorPassword!2026"},
    )
    assert login_res.status_code == 200
    p_access = login_res.json()["data"]["access_token"]
    p_refresh = login_res.json()["data"]["refresh_token"]

    deact = client.post(
        f"/api/v1/admin/users/{plain_user.id}/deactivate", headers=_headers(admin)
    )
    assert deact.status_code == 200
    assert deact.json()["data"]["status"] == "INACTIVE"

    # Existing access token fails on get_current_user (401)
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {p_access}"}
        ).status_code
        == 401
    )
    # Refresh token was revoked (401)
    assert (
        client.post("/api/v1/auth/refresh", json={"refresh_token": p_refresh}).status_code
        == 401
    )

    # Re-activate and issue fresh login, then change role -> old tokens revoked & role mismatch 401
    assert (
        client.post(
            f"/api/v1/admin/users/{plain_user.id}/activate", headers=_headers(admin)
        ).status_code
        == 200
    )
    login2 = client.post(
        "/api/v1/auth/login",
        json={"identifier": "plain.a@skillbridge.local", "password": "AssessorPassword!2026"},
    )
    a2_tok = login2.json()["data"]["access_token"]
    r2_tok = login2.json()["data"]["refresh_token"]

    role_chg = client.patch(
        f"/api/v1/admin/users/{plain_user.id}/role",
        headers=_headers(admin),
        json={"role": "ADMIN"},
    )
    assert role_chg.status_code == 200
    assert role_chg.json()["data"]["role"] == "ADMIN"

    # Old access token fails role check (401) & refresh token revoked (401)
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {a2_tok}"}
        ).status_code
        == 401
    )
    assert (
        client.post("/api/v1/auth/refresh", json={"refresh_token": r2_tok}).status_code
        == 401
    )
    active_tokens = db_session.scalars(
        select(RefreshToken).where(
            RefreshToken.user_id == plain_user.id, RefreshToken.revoked_at.is_(None)
        )
    ).all()
    assert active_tokens == []

    # Block role change when user already has a WorkerProfile
    _qual, ver = _seed_tailoring_qual(db_session)
    _setup_worker_with_choice(db_session, user=worker_user, version=ver)
    blocked_role = client.patch(
        f"/api/v1/admin/users/{worker_user.id}/role",
        headers=_headers(admin),
        json={"role": "ASSESSOR"},
    )
    assert blocked_role.status_code == 409


def test_assessor_validation_rules_and_assignment_scheduling_lifecycle(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(
        db_session, name="Admin", role="ADMIN", mobile="9400000010", email="a@sb.local"
    )
    assessor_user = _create_user(
        db_session, name="Meera Assessor", role="ASSESSOR", mobile="9400000011"
    )
    other_assessor_user = _create_user(
        db_session, name="Other Assessor", role="ASSESSOR", mobile="9400000012"
    )
    w1_user = _create_user(
        db_session, name="Lakshmi Worker", role="WORKER", mobile="9400000013"
    )
    w2_user = _create_user(
        db_session, name="Kavitha Worker", role="WORKER", mobile="9400000014"
    )
    qual, v1 = _seed_tailoring_qual(db_session)

    # 1. Worker without qualification choice cannot have assessment created
    no_choice_wp = WorkerProfile(user_id=w2_user.id, trade="Tailoring", preferred_language="en")
    db_session.add(no_choice_wp)
    db_session.commit()
    db_session.refresh(no_choice_wp)
    assert (
        client.post(
            "/api/v1/assessments",
            headers=_headers(admin),
            json={"worker_id": no_choice_wp.id, "mode": "OFFLINE"},
        ).status_code
        == 400
    )

    # 2. Worker with choice on inactive version is blocked
    v1.is_active = False
    v1.status = "RETIRED"
    db_session.commit()
    w1_wp = _setup_worker_with_choice(db_session, user=w1_user, version=v1)
    assert (
        client.post(
            "/api/v1/assessments",
            headers=_headers(admin),
            json={"worker_id": w1_wp.id, "mode": "OFFLINE"},
        ).status_code
        == 409
    )

    # Re-activate v1, verify illustrative blocked in production
    v1.is_active = True
    v1.status = "ACTIVE"
    db_session.commit()
    with patch.object(settings, "ENVIRONMENT", "production"):
        assert (
            client.post(
                "/api/v1/assessments",
                headers=_headers(admin),
                json={"worker_id": w1_wp.id, "mode": "OFFLINE"},
            ).status_code
            == 403
        )

    # 3. Create assignment -> status PROFILE_SUBMITTED, 5 NOS tasks (no criterion_id)
    create_res = client.post(
        "/api/v1/assessments",
        headers=_headers(admin),
        json={"worker_id": w1_wp.id, "mode": "OFFLINE"},
    )
    assert create_res.status_code == 201
    a_data = create_res.json()["data"]
    a_id = a_data["id"]
    assert a_data["status"] == "PROFILE_SUBMITTED"
    assert a_data["qualification_version_id"] == v1.id
    assert len(a_data["tasks"]) == 5
    assert a_data["warning"] is not None

    # Duplicate open assignment rejected via service (409) AND direct DB insert (IntegrityError)
    dup_res = client.post(
        "/api/v1/assessments",
        headers=_headers(admin),
        json={"worker_id": w1_wp.id, "mode": "ONLINE"},
    )
    assert dup_res.status_code == 409

    db_dup = AssessmentAssignment(
        worker_id=w1_wp.id,
        qualification_id=qual.id,
        qualification_version_id=v1.id,
        mode="ONLINE",
        duration_minutes=60,
        status="PROFILE_SUBMITTED",
        created_by=admin.id,
    )
    db_session.add(db_dup)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # 4. Onboard assessor via POST /admin/assessors (non-ASSESSOR user rejected)
    assert (
        client.post(
            "/api/v1/admin/assessors",
            headers=_headers(admin),
            json={"user_id": w1_user.id, "trade_specialisations": ["Tailoring"]},
        ).status_code
        == 400
    )

    assessor_res = client.post(
        "/api/v1/admin/assessors",
        headers=_headers(admin),
        json={
            "user_id": assessor_user.id,
            "trade_specialisations": ["Plumbing"],
            "region": "Coimbatore",
        },
    )
    assert assessor_res.status_code == 201
    assessor_id = assessor_res.json()["data"]["id"]

    # Unverified credential -> rejected
    now = datetime.now(UTC)
    cred_res = client.post(
        f"/api/v1/admin/assessors/{assessor_id}/credentials",
        headers=_headers(admin),
        json={
            "name": "Expired Or Pending Cert",
            "credential_type": "CERT",
            "issuer": "Board",
            "valid_from": (now - timedelta(days=30)).isoformat(),
            "valid_until": (now - timedelta(days=1)).isoformat(),  # Already expired!
        },
    )
    assert cred_res.status_code == 201
    cred_id = cred_res.json()["data"]["id"]
    assert (
        client.post(
            f"/api/v1/assessments/{a_id}/assign",
            headers=_headers(admin),
            json={"assessor_id": assessor_id, "version": a_data["version"]},
        ).status_code
        == 400
    )

    # Verify expired credential -> still rejected because dates are checked, not status alone!
    client.post(
        f"/api/v1/admin/assessors/{assessor_id}/credentials/{cred_id}/verify",
        headers=_headers(admin),
        json={"status": "VERIFIED"},
    )
    expired_assign = client.post(
        f"/api/v1/assessments/{a_id}/assign",
        headers=_headers(admin),
        json={"assessor_id": assessor_id, "version": a_data["version"]},
    )
    assert expired_assign.status_code == 400
    assert "credential" in expired_assign.json()["error"]["message"].lower()

    # Add valid VERIFIED credential, still fails trade specialisation ("Plumbing" vs Tailoring)
    cred2 = client.post(
        f"/api/v1/admin/assessors/{assessor_id}/credentials",
        headers=_headers(admin),
        json={
            "name": "Valid Cert",
            "credential_type": "CERT",
            "issuer": "Board",
            "valid_from": (now - timedelta(days=1)).isoformat(),
            "valid_until": (now + timedelta(days=30)).isoformat(),
        },
    )
    cred2_id = cred2.json()["data"]["id"]
    client.post(
        f"/api/v1/admin/assessors/{assessor_id}/credentials/{cred2_id}/verify",
        headers=_headers(admin),
        json={"status": "VERIFIED"},
    )
    trade_fail = client.post(
        f"/api/v1/assessments/{a_id}/assign",
        headers=_headers(admin),
        json={"assessor_id": assessor_id, "version": a_data["version"]},
    )
    assert trade_fail.status_code == 400
    assert "trade" in trade_fail.json()["error"]["message"].lower()

    # Fix specialisation to Tailoring -> assign succeeds & optimistic lock check works
    client.patch(
        f"/api/v1/admin/assessors/{assessor_id}",
        headers=_headers(admin),
        json={"trade_specialisations": ["Tailoring"]},
    )
    # Stale version triggers 409
    stale_assign = client.post(
        f"/api/v1/assessments/{a_id}/assign",
        headers=_headers(admin),
        json={"assessor_id": assessor_id, "version": 999},
    )
    assert stale_assign.status_code == 409

    assigned = client.post(
        f"/api/v1/assessments/{a_id}/assign",
        headers=_headers(admin),
        json={"assessor_id": assessor_id, "version": a_data["version"]},
    )
    assert assigned.status_code == 200
    assigned_data = assigned.json()["data"]
    assert assigned_data["status"] == "ASSESSMENT_ASSIGNED"

    # Cannot deactivate assessor with open assignment
    assert (
        client.patch(
            f"/api/v1/admin/assessors/{assessor_id}",
            headers=_headers(admin),
            json={"active": False},
        ).status_code
        == 409
    )

    # Past schedule date rejected (400); missing availability window rejected (409)
    slot_start = (now + timedelta(days=2)).replace(microsecond=0)
    assert (
        client.put(
            f"/api/v1/assessments/{a_id}/schedule",
            headers=_headers(admin),
            json={
                "scheduled_at": (now - timedelta(hours=1)).isoformat(),
                "duration_minutes": 60,
                "version": assigned_data["version"],
            },
        ).status_code
        == 400
    )
    assert (
        client.put(
            f"/api/v1/assessments/{a_id}/schedule",
            headers=_headers(admin),
            json={
                "scheduled_at": slot_start.isoformat(),
                "duration_minutes": 60,
                "version": assigned_data["version"],
            },
        ).status_code
        == 409
    )

    # Add availability -> schedule succeeds -> reschedule succeeds
    client.post(
        f"/api/v1/admin/assessors/{assessor_id}/availability",
        headers=_headers(admin),
        json={
            "start_at": (slot_start - timedelta(hours=1)).isoformat(),
            "end_at": (slot_start + timedelta(hours=4)).isoformat(),
        },
    )
    scheduled = client.put(
        f"/api/v1/assessments/{a_id}/schedule",
        headers=_headers(admin),
        json={
            "scheduled_at": slot_start.isoformat(),
            "duration_minutes": 60,
            "venue": "Coimbatore Centre",
            "mode": "OFFLINE",
            "version": assigned_data["version"],
        },
    )
    assert scheduled.status_code == 200
    sched_data = scheduled.json()["data"]
    assert sched_data["status"] == "SCHEDULED"

    # Second worker overlapping schedule with same assessor -> 409 conflict
    w2_choice = WorkerQualificationChoice(
        worker_id=no_choice_wp.id, qualification_version_id=v1.id, status="CHOSEN"
    )
    db_session.add(w2_choice)
    db_session.commit()
    a2_res = client.post(
        "/api/v1/assessments",
        headers=_headers(admin),
        json={"worker_id": no_choice_wp.id, "mode": "OFFLINE"},
    )
    a2_id = a2_res.json()["data"]["id"]
    a2_v = a2_res.json()["data"]["version"]
    a2_assigned = client.post(
        f"/api/v1/assessments/{a2_id}/assign",
        headers=_headers(admin),
        json={"assessor_id": assessor_id, "version": a2_v},
    ).json()["data"]
    overlap_res = client.put(
        f"/api/v1/assessments/{a2_id}/schedule",
        headers=_headers(admin),
        json={
            "scheduled_at": (slot_start + timedelta(minutes=30)).isoformat(),
            "duration_minutes": 60,
            "version": a2_assigned["version"],
        },
    )
    assert overlap_res.status_code == 409
    assert "overlapping" in overlap_res.json()["error"]["message"].lower()

    # Worker pinned qualification version stays v1.0 even after v1.1 becomes ACTIVE
    v2 = QualificationVersion(
        qualification_id=qual.id,
        version="1.1",
        status="ACTIVE",
        is_active=True,
        embedding_status="DONE",
    )
    v1.is_active = False
    v1.status = "RETIRED"
    db_session.add(v2)
    db_session.commit()
    detail_after = client.get(f"/api/v1/assessments/{a_id}", headers=_headers(admin))
    assert detail_after.json()["data"]["qualification_version_id"] == v1.id
    assert detail_after.json()["data"]["qualification_version"] == "1.0"

    # RBAC checks: assigned assessor sees assignment & worker profile; unassigned denied (403)
    other_prof = client.post(
        "/api/v1/admin/assessors",
        headers=_headers(admin),
        json={"user_id": other_assessor_user.id, "trade_specialisations": ["Tailoring"]},
    )
    assert other_prof.status_code == 201
    assert (
        len(
            client.get(
                "/api/v1/assessor/assignments", headers=_headers(assessor_user)
            ).json()["data"]
        )
        == 2
    )
    assert (
        client.get(
            "/api/v1/assessor/assignments", headers=_headers(other_assessor_user)
        ).json()["data"]
        == []
    )
    assert (
        client.get(
            f"/api/v1/assessments/{a_id}", headers=_headers(other_assessor_user)
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/workers/{w1_wp.id}", headers=_headers(assessor_user)
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/workers/{w1_wp.id}", headers=_headers(other_assessor_user)
        ).status_code
        == 403
    )

    # Assessor cannot use ensure_worker_access for write ops
    with pytest.raises(ForbiddenError):
        ensure_worker_access(
            db_session,
            actor=CurrentUser(
                id=assessor_user.id,
                role="ASSESSOR",
                status="ACTIVE",
                language="en",
                name=assessor_user.name,
            ),
            worker_user_id=w1_user.id,
            worker_id=w1_wp.id,
            is_write=True,
        )

    # Worker assessments view contains assessor_display_name & no contact PII
    w_assess = client.get("/api/v1/workers/me/assessments", headers=_headers(w1_user))
    assert w_assess.status_code == 200
    assert w_assess.json()["data"][0]["assessor_display_name"] == "Meera Assessor"
    assert "9400000011" not in w_assess.text

    # Worker 2 cannot see Worker 1's assignments
    w2_assess = client.get("/api/v1/workers/me/assessments", headers=_headers(w2_user))
    assert all(row["id"] != a_id for row in w2_assess.json()["data"])

    # Invalid state transition directly raises 409
    with pytest.raises(Exception) as exc_info:
        assert_valid_transition("CANCELLED", "SCHEDULED")
    assert getattr(exc_info.value, "status_code", None) == 409

    # Cancel a2 requires reason, frees unique index slot, revokes access if only cancelled link
    assert (
        client.post(
            f"/api/v1/assessments/{a2_id}/cancel",
            headers=_headers(admin),
            json={"reason": "x", "version": a2_assigned["version"]},
        ).status_code
        == 422
    )
    cancel_ok = client.post(
        f"/api/v1/assessments/{a2_id}/cancel",
        headers=_headers(admin),
        json={"reason": "Worker requested reschedule window", "version": a2_assigned["version"]},
    )
    assert cancel_ok.status_code == 200
    assert cancel_ok.json()["data"]["status"] == "CANCELLED"
    # Cancelled assignment no longer grants assessor access to w2
    assert (
        client.get(
            f"/api/v1/workers/{no_choice_wp.id}", headers=_headers(assessor_user)
        ).status_code
        == 403
    )

    # Admin dashboard KPIs, status history, minimal notifications, audit chain
    kpis = client.get("/api/v1/admin/dashboard", headers=_headers(admin)).json()["data"]
    assert kpis["total_assignments"] == 2
    assert kpis["assignments_by_status"]["SCHEDULED"] == 1
    assert kpis["assignments_by_status"]["CANCELLED"] == 1

    history = db_session.scalars(
        select(AssessmentStatusHistory)
        .where(AssessmentStatusHistory.assignment_id == a_id)
        .order_by(AssessmentStatusHistory.id)
    ).all()
    assert [h.to_status for h in history] == [
        "PROFILE_SUBMITTED",
        "ASSESSMENT_ASSIGNED",
        "SCHEDULED",
    ]
    tasks = db_session.scalars(
        select(AssessmentTask).where(AssessmentTask.assignment_id == a_id)
    ).all()
    assert len(tasks) == 5

    notifs = db_session.scalars(select(Notification)).all()
    assert len(notifs) >= 4
    assert all("940000" not in n.body and "@" not in n.body for n in notifs)
    assert AuditService(db_session).verify_chain().is_valid is True


def test_post_completion_read_window_expires_assessor_access(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9400000050")
    assessor_user = _create_user(db_session, name="Assessor", role="ASSESSOR", mobile="9400000051")
    w_user = _create_user(db_session, name="Worker", role="WORKER", mobile="9400000052")
    qual, ver = _seed_tailoring_qual(db_session)
    wp = WorkerProfile(user_id=w_user.id, trade="Tailoring", preferred_language="en")
    db_session.add(wp)
    db_session.flush()

    a_prof = client.post(
        "/api/v1/admin/assessors",
        headers=_headers(admin),
        json={"user_id": assessor_user.id, "trade_specialisations": ["Tailoring"]},
    ).json()["data"]

    row = AssessmentAssignment(
        worker_id=wp.id,
        assessor_id=a_prof["id"],
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="APPROVED",
        created_by=admin.id,
        updated_at=datetime.now(UTC) - timedelta(days=5),
    )
    db_session.add(row)
    db_session.commit()

    # Within 30-day window -> read access allowed
    assert (
        client.get(f"/api/v1/workers/{wp.id}", headers=_headers(assessor_user)).status_code == 200
    )

    # Beyond 30-day window -> read access denied (403)
    row.updated_at = datetime.now(UTC) - timedelta(days=31)
    db_session.commit()
    assert (
        client.get(f"/api/v1/workers/{wp.id}", headers=_headers(assessor_user)).status_code == 403
    )


def test_concurrent_assessor_scheduling_serialized_by_row_lock(
    db_session: Session, test_engine: Engine
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9400000060")
    assessor_user = _create_user(db_session, name="Assessor", role="ASSESSOR", mobile="9400000061")
    w1_user = _create_user(db_session, name="Worker1", role="WORKER", mobile="9400000062")
    w2_user = _create_user(db_session, name="Worker2", role="WORKER", mobile="9400000063")
    qual, ver = _seed_tailoring_qual(db_session)

    wp1 = WorkerProfile(user_id=w1_user.id, trade="Tailoring", preferred_language="en")
    wp2 = WorkerProfile(user_id=w2_user.id, trade="Tailoring", preferred_language="en")
    db_session.add_all([wp1, wp2])
    db_session.flush()

    now = datetime.now(UTC).replace(microsecond=0)
    assessor = AssessorProfile(
        user_id=assessor_user.id,
        trade_specialisations=["Tailoring"],
        region="Chennai",
        active=True,
    )
    db_session.add(assessor)
    db_session.flush()
    db_session.add(
        AssessorCredential(
            assessor_id=assessor.id,
            name="NSDC Assessor Cert",
            credential_type="CERT",
            issuer="AMHSSC",
            valid_from=now - timedelta(days=30),
            valid_until=now + timedelta(days=30),
            status="VERIFIED",
            verified_by=admin.id,
            verified_at=now,
        )
    )
    slot_start = now + timedelta(days=3)
    db_session.add(
        AssessorAvailability(
            assessor_id=assessor.id,
            start_at=slot_start - timedelta(hours=1),
            end_at=slot_start + timedelta(hours=3),
        )
    )

    a1 = AssessmentAssignment(
        worker_id=wp1.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="ASSESSMENT_ASSIGNED",
        created_by=admin.id,
    )
    a2 = AssessmentAssignment(
        worker_id=wp2.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="ASSESSMENT_ASSIGNED",
        created_by=admin.id,
    )
    db_session.add_all([a1, a2])
    db_session.commit()
    admin_id = admin.id
    admin_name = admin.name
    a1_id = a1.id
    a2_id = a2.id

    barrier = Barrier(2)

    def _schedule(assignment_id: int) -> str:
        with Session(test_engine) as s:
            actor = CurrentUser(
                id=admin_id,
                name=admin_name,
                role="ADMIN",
                status="ACTIVE",
                language="en",
            )
            ctx = RequestContext(user=actor, ip="127.0.0.1", device="pytest-lock")
            barrier.wait(timeout=10)
            try:
                AssessmentService(s).schedule_assignment(
                    ctx,
                    assignment_id,
                    AssessmentScheduleRequest(
                        scheduled_at=slot_start,
                        duration_minutes=60,
                        version=1,
                    ),
                )
                return "SCHEDULED"
            except ConflictError:
                s.rollback()
                return "CONFLICT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_schedule, a1_id)
        f2 = pool.submit(_schedule, a2_id)
        results = sorted([f1.result(), f2.result()])

    assert results == ["CONFLICT", "SCHEDULED"]
