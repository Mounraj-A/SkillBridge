import hashlib
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import Evidence
from app.modules.qualifications.models import QualificationNOS, QualificationVersion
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


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p15-list"}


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


def _grant_consent(db: Session, user_id: int, consent_type: str, granted: bool = True) -> None:
    db.add(Consent(user_id=user_id, consent_type=consent_type, version="1.0", granted=granted))
    db.commit()


def _make_mp4(tag: bytes) -> bytes:
    header = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + tag
    return header + (b"\x11\x22\x33\x44" * 256)


def _setup_context(
    db: Session, *, suffix: str, status: str = "IN_PROGRESS"
) -> tuple[User, User, AssessorProfile, User, WorkerProfile, AssessmentAssignment, list[int]]:
    admin = _create_user(db, name=f"Admin {suffix}", role="ADMIN", mobile=f"910000{suffix}1")
    a_user = _create_user(
        db, name=f"Assessor {suffix}", role="ASSESSOR", mobile=f"910000{suffix}2"
    )
    assessor = AssessorProfile(
        user_id=a_user.id,
        region="Coimbatore",
        trade_specialisations=["Tailoring"],
        active=True,
    )
    db.add(assessor)

    w_user = _create_user(db, name=f"Worker {suffix}", role="WORKER", mobile=f"910000{suffix}3")
    worker = WorkerProfile(user_id=w_user.id, trade="Tailoring", years_experience=4)
    db.add(worker)
    db.commit()
    db.refresh(assessor)
    db.refresh(worker)

    seed_illustrative_qualification(db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder)
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    ver: QualificationVersion = qual.versions[0]

    now = datetime.now(UTC)
    assignment = AssessmentAssignment(
        worker_id=worker.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        scheduled_at=now,
        duration_minutes=90,
        status=status,
        started_at=now if status == "IN_PROGRESS" else None,
        created_by=admin.id,
    )
    db.add(assignment)
    db.flush()

    nos_list = list(
        db.scalars(
            select(QualificationNOS)
            .where(QualificationNOS.version_id == ver.id)
            .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
        ).all()
    )
    crit_ids: list[int] = []
    for idx, nos in enumerate(nos_list, start=1):
        db.add(
            AssessmentTask(
                assignment_id=assignment.id,
                nos_id=nos.id,
                nos_code=nos.nos_code,
                title=nos.title,
                sort_order=idx,
            )
        )
        for c in sorted(nos.criteria, key=lambda cr: (cr.sort_order, cr.id)):
            crit_ids.append(c.id)
    db.commit()
    db.refresh(assignment)
    return admin, a_user, assessor, w_user, worker, assignment, crit_ids


def _upload_via_api(
    client: TestClient,
    *,
    headers: dict[str, str],
    assignment_id: int,
    criterion_id: int,
    content: bytes,
    filename: str = "clip.mp4",
) -> int:
    sha = hashlib.sha256(content).hexdigest()
    chunk_size = max(256 * 1024, len(content))
    total_parts = math.ceil(len(content) / chunk_size)
    init_res = client.post(
        "/api/v1/evidence/uploads",
        headers=headers,
        json={
            "assignment_id": assignment_id,
            "criterion_id": criterion_id,
            "type": "VIDEO",
            "filename": filename,
            "mime": "video/mp4",
            "size_bytes": len(content),
            "sha256": sha,
            "chunk_size": chunk_size,
            "total_parts": total_parts,
            "device_id": "pytest-device",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
        },
    )
    assert init_res.status_code == 201, init_res.text
    sid = init_res.json()["data"]["session"]["session_id"]
    ev_id = int(init_res.json()["data"]["evidence"]["id"])

    put_res = client.put(
        f"/api/v1/evidence/uploads/{sid}/parts/1",
        headers={
            **headers,
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(content)),
            "X-Part-SHA256": sha,
        },
        content=content,
    )
    assert put_res.status_code == 200, put_res.text
    comp_res = client.post(f"/api/v1/evidence/uploads/{sid}/complete", headers=headers)
    assert comp_res.status_code == 200, comp_res.text
    return ev_id


def test_list_assignment_evidence_scoping_ordering_privacy_and_audit(
    client: TestClient,
    db_session: Session,
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )

    admin, a_user, assessor, w_user, worker, assn, crit_ids = _setup_context(
        db_session, suffix="8001"
    )
    _grant_consent(db_session, w_user.id, "MEDIA", True)
    _grant_consent(db_session, w_user.id, "GPS", False)

    # Another worker/assignment whose evidence matches a duplicate SHA-256 and must stay hidden.
    other_a_user = _create_user(db_session, name="Other A", role="ASSESSOR", mobile="9100008091")
    other_assessor = AssessorProfile(
        user_id=other_a_user.id, region="Madurai", trade_specialisations=["Tailoring"], active=True
    )
    other_w_user = _create_user(db_session, name="Other W", role="WORKER", mobile="9100008092")
    other_worker = WorkerProfile(user_id=other_w_user.id, trade="Tailoring", years_experience=2)
    db_session.add_all([other_assessor, other_worker])
    db_session.commit()
    db_session.refresh(other_assessor)
    db_session.refresh(other_worker)
    _grant_consent(db_session, other_w_user.id, "MEDIA", True)

    qual = QualificationRepository(db_session).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    other_assn = AssessmentAssignment(
        worker_id=other_worker.id,
        assessor_id=other_assessor.id,
        qualification_id=qual.id,
        qualification_version_id=qual.versions[0].id,
        mode="OFFLINE",
        scheduled_at=datetime.now(UTC),
        duration_minutes=90,
        status="IN_PROGRESS",
        started_at=datetime.now(UTC),
        created_by=admin.id,
    )
    db_session.add(other_assn)
    db_session.flush()
    other_nos_list = list(
        db_session.scalars(
            select(QualificationNOS)
            .where(QualificationNOS.version_id == qual.versions[0].id)
            .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
        ).all()
    )
    for idx, nos in enumerate(other_nos_list, start=1):
        db_session.add(
            AssessmentTask(
                assignment_id=other_assn.id,
                nos_id=nos.id,
                nos_code=nos.nos_code,
                title=nos.title,
                sort_order=idx,
            )
        )
    db_session.commit()
    db_session.refresh(other_assn)

    shared_bytes = _make_mp4(b"shared")
    _upload_via_api(
        client,
        headers=_headers(other_a_user),
        assignment_id=other_assn.id,
        criterion_id=crit_ids[0],
        content=shared_bytes,
        filename="other_worker_clip.mp4",
    )

    ev1 = _upload_via_api(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_ids[0],
        content=shared_bytes,
        filename="clip_1.mp4",
    )
    ev2 = _upload_via_api(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_ids[1],
        content=_make_mp4(b"second"),
        filename="clip_2.mp4",
    )
    ev3 = _upload_via_api(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_ids[0],
        content=_make_mp4(b"third"),
        filename="clip_3.mp4",
    )

    # Mark ev2 UPLOAD_FAILED, add a PROCESSING_FAILED item and a SUPERSEDED item.
    row1 = db_session.get(Evidence, ev1)
    row2 = db_session.get(Evidence, ev2)
    row3 = db_session.get(Evidence, ev3)
    assert row1 is not None and row2 is not None and row3 is not None
    # Verify cross-worker duplicate_of was flagged internally in DB, then make sure list omits it.
    assert row1.duplicate_of is not None
    row1.status = "SUPERSEDED"
    row2.status = "UPLOAD_FAILED"
    row2.failure_reason = "UNREADABLE_MEDIA"
    row3.status = "PROCESSING_FAILED"
    row3.processing_error = "FFmpeg exited 1"
    db_session.commit()

    audit_before = db_session.scalar(select(func.count(AuditLog.id))) or 0

    # List all items for assn -> newest first [ev3, ev2, ev1], includes failed & superseded.
    res = client.get(f"/api/v1/assessments/{assn.id}/evidence", headers=_headers(a_user))
    assert res.status_code == 200, res.text
    raw_text = res.text
    for forbidden_key in ("storage_key", "duplicate_of", "signed_url", "presigned", "X-Amz-"):
        assert forbidden_key not in raw_text
    assert '"url"' not in raw_text

    items = res.json()["data"]
    assert [i["id"] for i in items] == [ev3, ev2, ev1]
    assert items[0]["status"] == "PROCESSING_FAILED"
    assert items[0]["is_superseded"] is False
    assert items[1]["status"] == "UPLOAD_FAILED"
    assert items[1]["failure_reason"] == "UNREADABLE_MEDIA"
    assert items[2]["status"] == "SUPERSEDED"
    assert items[2]["is_superseded"] is True
    assert all(i["assignment_id"] == assn.id and i["worker_id"] == worker.id for i in items)

    # Criterion filter works
    res_crit0 = client.get(
        f"/api/v1/assessments/{assn.id}/evidence?criterion_id={crit_ids[0]}",
        headers=_headers(a_user),
    )
    assert res_crit0.status_code == 200
    assert [i["id"] for i in res_crit0.json()["data"]] == [ev3, ev1]

    # Pagination works and page size > 100 rejected
    res_page = client.get(
        f"/api/v1/assessments/{assn.id}/evidence?limit=2&offset=1",
        headers=_headers(a_user),
    )
    assert res_page.status_code == 200
    assert [i["id"] for i in res_page.json()["data"]] == [ev2, ev1]
    assert (
        client.get(
            f"/api/v1/assessments/{assn.id}/evidence?limit=101",
            headers=_headers(a_user),
        ).status_code
        == 422
    )

    # Admin read-only access allowed; Worker gets 403; unassigned assessor gets 403.
    assert (
        client.get(f"/api/v1/assessments/{assn.id}/evidence", headers=_headers(admin)).status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/assessments/{assn.id}/evidence", headers=_headers(w_user)).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/assessments/{assn.id}/evidence", headers=_headers(other_a_user)
        ).status_code
        == 403
    )

    # Zero audit log entries added for read-only listing
    audit_after = db_session.scalar(select(func.count(AuditLog.id))) or 0
    assert audit_after == audit_before


def test_list_evidence_cancelled_and_read_window_checks_and_consent_flags(
    client: TestClient,
    db_session: Session,
) -> None:
    admin, a_user, _, w_user, _, assn, _ = _setup_context(db_session, suffix="8002")

    # Initial completeness: neither MEDIA nor GPS granted yet.
    c0 = client.get(
        f"/api/v1/assessments/{assn.id}/evidence-completeness", headers=_headers(a_user)
    )
    assert c0.status_code == 200
    d0 = c0.json()["data"]
    assert d0["media_consent_granted"] is False
    assert d0["gps_consent_granted"] is False
    # No consent ledger details leaked
    assert "consent_version" not in c0.text
    assert "history" not in c0.text

    # Grant MEDIA + GPS -> reflected as true
    _grant_consent(db_session, w_user.id, "MEDIA", True)
    _grant_consent(db_session, w_user.id, "GPS", True)
    c1 = client.get(
        f"/api/v1/assessments/{assn.id}/evidence-completeness", headers=_headers(a_user)
    )
    assert c1.status_code == 200
    assert c1.json()["data"]["media_consent_granted"] is True
    assert c1.json()["data"]["gps_consent_granted"] is True

    # Revoke GPS -> gps becomes false while media remains true
    _grant_consent(db_session, w_user.id, "GPS", False)
    c2 = client.get(
        f"/api/v1/assessments/{assn.id}/evidence-completeness", headers=_headers(a_user)
    )
    assert c2.status_code == 200
    assert c2.json()["data"]["media_consent_granted"] is True
    assert c2.json()["data"]["gps_consent_granted"] is False

    # Approved within read window -> 200; beyond window -> 403; cancelled -> 403.
    assn.status = "APPROVED"
    assn.updated_at = datetime.now(UTC) - timedelta(days=1)
    db_session.commit()
    assert (
        client.get(f"/api/v1/assessments/{assn.id}/evidence", headers=_headers(a_user)).status_code
        == 200
    )

    assn.updated_at = datetime.now(UTC) - timedelta(
        days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS + 2
    )
    db_session.commit()
    assert (
        client.get(f"/api/v1/assessments/{assn.id}/evidence", headers=_headers(a_user)).status_code
        == 403
    )

    assn.status = "CANCELLED"
    assn.updated_at = datetime.now(UTC)
    db_session.commit()
    assert (
        client.get(f"/api/v1/assessments/{assn.id}/evidence", headers=_headers(a_user)).status_code
        == 403
    )
    # Admin retains read-only access even after cancellation/window.
    assert (
        client.get(f"/api/v1/assessments/{assn.id}/evidence", headers=_headers(admin)).status_code
        == 200
    )
