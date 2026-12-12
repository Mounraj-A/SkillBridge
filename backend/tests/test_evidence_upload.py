import hashlib
import math
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.core.storage import get_object_storage
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import Evidence, EvidenceAccessLog, UploadSession
from app.modules.qualifications.models import Qualification, QualificationNOS, QualificationVersion
from app.modules.qualifications.repository import QualificationRepository
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile
from app.workers import media_tasks
from scripts.seed_qualifications import seed_illustrative_qualification


def _resolve_data_file(*parts: str) -> Path:
    app_data = Path(__file__).resolve().parents[1] / "data" / Path(*parts)
    if app_data.exists():
        return app_data
    return Path(__file__).resolve().parents[2] / "data" / Path(*parts)


_TAILORING_SEED = _resolve_data_file("tailoring_illustrative.json")


def _fake_embedder(texts: list[str]) -> list[list[float]]:
    return [[0.01 * (i + 1)] + [0.0] * (EMBEDDING_DIMENSION - 1) for i, _ in enumerate(texts)]


def _make_mp4_bytes(size_bytes: int, tag: bytes = b"demo") -> bytes:
    header = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + tag
    if size_bytes <= len(header):
        return header[:size_bytes]
    pad_len = size_bytes - len(header)
    return header + (b"\x11\x22\x33\x44" * ((pad_len // 4) + 1))[:pad_len]


def _make_jpeg_bytes(size_bytes: int = 1024, tag: bytes = b"jpg") -> bytes:
    header = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + tag
    if size_bytes <= len(header) + 2:
        return header + b"\xff\xd9"
    body = b"\xaa" * (size_bytes - len(header) - 2)
    return header + body + b"\xff\xd9"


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


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p13"}


def _seed_tailoring(db: Session) -> tuple[Qualification, QualificationVersion]:
    seed_illustrative_qualification(db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder)
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    return qual, qual.versions[0]


def _grant_consent(db: Session, user_id: int, consent_type: str, granted: bool = True) -> None:
    db.add(Consent(user_id=user_id, consent_type=consent_type, version="1.0", granted=granted))
    db.commit()


def _setup_assignment(
    db: Session,
    *,
    admin: User,
    assessor_prof: AssessorProfile,
    worker_prof: WorkerProfile,
    qual: Qualification,
    ver: QualificationVersion,
    status: str = "IN_PROGRESS",
) -> tuple[AssessmentAssignment, list[int]]:
    now = datetime.now(UTC)
    assignment = AssessmentAssignment(
        worker_id=worker_prof.id,
        assessor_id=assessor_prof.id,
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
    return assignment, crit_ids


def _upload_multipart_via_api(
    client: TestClient,
    *,
    headers: dict[str, str],
    assignment_id: int,
    criterion_id: int,
    evidence_type: str,
    filename: str,
    mime: str,
    content: bytes,
    chunk_size: int = 256 * 1024,
    declared_sha256: str | None = None,
    geo: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], Any]:
    sha = declared_sha256 or hashlib.sha256(content).hexdigest()
    total_parts = math.ceil(len(content) / chunk_size)
    init_res = client.post(
        "/api/v1/evidence/uploads",
        headers=headers,
        json={
            "assignment_id": assignment_id,
            "criterion_id": criterion_id,
            "type": evidence_type,
            "filename": filename,
            "mime": mime,
            "size_bytes": len(content),
            "sha256": sha,
            "chunk_size": chunk_size,
            "total_parts": total_parts,
            "device_id": "pytest-camera-1",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=10)).isoformat(),
            "geo": geo,
        },
    )
    assert init_res.status_code == 201, init_res.text
    sid = init_res.json()["data"]["session"]["session_id"]

    for idx in range(total_parts):
        part_bytes = content[idx * chunk_size : (idx + 1) * chunk_size]
        part_res = client.put(
            f"/api/v1/evidence/uploads/{sid}/parts/{idx + 1}",
            headers=headers,
            content=part_bytes,
        )
        assert part_res.status_code == 200, part_res.text

    comp_res = client.post(f"/api/v1/evidence/uploads/{sid}/complete", headers=headers)
    return init_res.json()["data"], comp_res


def test_resumable_out_of_order_upload_complete_idempotent_and_minio_lifecycle(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueued: list[int] = []
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: enqueued.append(int(args[0])),
    )

    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9700000001")
    a_user = _create_user(db_session, name="Meera Assessor", role="ASSESSOR", mobile="9700000002")
    w_user = _create_user(db_session, name="Lakshmi Worker", role="WORKER", mobile="9700000003")
    qual, ver = _seed_tailoring(db_session)

    a_prof = AssessorProfile(user_id=a_user.id, trade_specialisations=["Tailoring"], active=True)
    w_prof = WorkerProfile(user_id=w_user.id, trade="Tailoring", preferred_language="ta")
    db_session.add_all([a_prof, w_prof])
    db_session.commit()
    _grant_consent(db_session, w_user.id, "MEDIA", True)

    assignment, crit_ids = _setup_assignment(
        db_session, admin=admin, assessor_prof=a_prof, worker_prof=w_prof, qual=qual, ver=ver
    )

    # 600 KB MP4 across 3 chunks (256 KB, 256 KB, 88 KB) with misleading filename extension.
    chunk_size = 256 * 1024
    video_bytes = _make_mp4_bytes(600 * 1024, tag=b"outoforder")
    video_sha = hashlib.sha256(video_bytes).hexdigest()

    init_res = client.post(
        "/api/v1/evidence/uploads",
        headers=_headers(a_user),
        json={
            "assignment_id": assignment.id,
            "criterion_id": crit_ids[0],
            "type": "VIDEO",
            "filename": "../../unsafe/myclip.exe",
            "mime": "video/mp4",
            "size_bytes": len(video_bytes),
            "sha256": video_sha,
            "chunk_size": chunk_size,
            "total_parts": 3,
            "device_id": "tab-01",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
        },
    )
    assert init_res.status_code == 201, init_res.text
    sid = init_res.json()["data"]["session"]["session_id"]
    evidence_id = init_res.json()["data"]["evidence"]["id"]
    # Filename is sanitised metadata only (no path traversal).
    assert init_res.json()["data"]["evidence"]["original_filename"] == "myclip.exe"

    part1 = video_bytes[:chunk_size]
    part2 = video_bytes[chunk_size : chunk_size * 2]
    part3 = video_bytes[chunk_size * 2 :]

    # Upload part 3 first, then part 1 (out-of-order + retry part 1).
    r3 = client.put(
        f"/api/v1/evidence/uploads/{sid}/parts/3", headers=_headers(a_user), content=part3
    )
    assert r3.status_code == 200
    r1 = client.put(
        f"/api/v1/evidence/uploads/{sid}/parts/1", headers=_headers(a_user), content=part1
    )
    assert r1.status_code == 200
    r1_retry = client.put(
        f"/api/v1/evidence/uploads/{sid}/parts/1", headers=_headers(a_user), content=part1
    )
    assert r1_retry.status_code == 200

    # Completeness must ignore UPLOADING items before /complete.
    comp_before = client.get(
        f"/api/v1/assessments/{assignment.id}/evidence-completeness", headers=_headers(a_user)
    )
    assert comp_before.status_code == 200
    assert comp_before.json()["data"]["criteria_with_evidence"] == 0
    assert comp_before.json()["data"]["criteria"][0]["uploading_count"] == 1

    # Query GET /uploads/{sid} to resume missing part 2.
    sess_res = client.get(f"/api/v1/evidence/uploads/{sid}", headers=_headers(a_user))
    assert sess_res.status_code == 200
    assert sess_res.json()["data"]["received_parts"] == [1, 3]
    assert sess_res.json()["data"]["missing_parts"] == [2]

    # Reject premature complete when part 2 missing.
    incomplete_res = client.post(
        f"/api/v1/evidence/uploads/{sid}/complete", headers=_headers(a_user)
    )
    assert incomplete_res.status_code == 400

    # Upload missing part 2 and complete.
    r2 = client.put(
        f"/api/v1/evidence/uploads/{sid}/parts/2", headers=_headers(a_user), content=part2
    )
    assert r2.status_code == 200

    comp_res = client.post(f"/api/v1/evidence/uploads/{sid}/complete", headers=_headers(a_user))
    assert comp_res.status_code == 200, comp_res.text
    ev_data = comp_res.json()["data"]["evidence"]
    assert ev_data["status"] == "UPLOADED"
    assert ev_data["mime"] == "video/mp4"
    assert enqueued == [evidence_id]

    # Extension must come strictly from verified magic bytes (.mp4), not filename (.exe).
    ev_row = db_session.get(Evidence, evidence_id)
    assert ev_row is not None and ev_row.storage_key is not None
    assert ev_row.storage_key.endswith(".mp4")
    assert "myclip" not in ev_row.storage_key

    storage = get_object_storage()
    assert storage.object_exists(ev_row.storage_key) is True
    assert storage.download_bytes(ev_row.storage_key) == video_bytes
    # Staging objects must have been purged.
    assert storage.object_exists(f"{settings.EVIDENCE_STAGING_PREFIX}{sid}/part-000001") is False

    # Verify MinIO bucket lifecycle rule exists for staging/ prefix.
    lc = storage._client.get_bucket_lifecycle_configuration(Bucket=storage.bucket)
    rule_prefixes = [r.get("Filter", {}).get("Prefix") for r in lc.get("Rules", [])]
    assert settings.EVIDENCE_STAGING_PREFIX in rule_prefixes

    # Completing twice is idempotent without re-enqueueing or duplicating audit rows.
    comp_again = client.post(
        f"/api/v1/evidence/uploads/{sid}/complete", headers=_headers(a_user)
    )
    assert comp_again.status_code == 200
    assert comp_again.json()["data"]["evidence"]["id"] == evidence_id
    assert enqueued == [evidence_id]

    assert AuditService(db_session).verify_chain().is_valid is True


def test_wrong_hash_and_mime_mismatch_mark_upload_failed_and_cleanup(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9701000001")
    a_user = _create_user(db_session, name="Meera Assessor", role="ASSESSOR", mobile="9701000002")
    w_user = _create_user(db_session, name="Lakshmi Worker", role="WORKER", mobile="9701000003")
    qual, ver = _seed_tailoring(db_session)

    a_prof = AssessorProfile(user_id=a_user.id, trade_specialisations=["Tailoring"], active=True)
    w_prof = WorkerProfile(user_id=w_user.id, trade="Tailoring", preferred_language="ta")
    db_session.add_all([a_prof, w_prof])
    db_session.commit()
    _grant_consent(db_session, w_user.id, "MEDIA", True)

    assignment, crit_ids = _setup_assignment(
        db_session, admin=admin, assessor_prof=a_prof, worker_prof=w_prof, qual=qual, ver=ver
    )

    # Case 1: Hash mismatch -> 422, status=UPLOAD_FAILED, MinIO staging deleted.
    video_bytes = _make_mp4_bytes(4096, tag=b"badhash")
    wrong_sha = "0" * 64
    init_data, bad_hash_comp = _upload_multipart_via_api(
        client,
        headers=_headers(a_user),
        assignment_id=assignment.id,
        criterion_id=crit_ids[0],
        evidence_type="VIDEO",
        filename="badhash.mp4",
        mime="video/mp4",
        content=video_bytes,
        declared_sha256=wrong_sha,
    )
    assert bad_hash_comp.status_code == 422
    assert bad_hash_comp.json()["error"]["code"] == "CHECKSUM_MISMATCH"

    ev_bad = db_session.get(Evidence, init_data["evidence"]["id"])
    sess_bad = db_session.get(UploadSession, init_data["session"]["session_id"])
    assert ev_bad is not None and ev_bad.status == "UPLOAD_FAILED"
    assert ev_bad.storage_key is None
    assert sess_bad is not None and sess_bad.status == "FAILED"
    storage = get_object_storage()
    assert (
        storage.object_exists(
            f"{settings.EVIDENCE_STAGING_PREFIX}{sess_bad.id}/part-000001"
        )
        is False
    )

    # Case 2: Declared VIDEO/mp4 but uploaded JPEG bytes -> 415, status=UPLOAD_FAILED, cleaned up.
    jpg_bytes = _make_jpeg_bytes(4096, tag=b"spoofed")
    init_mime_data, bad_mime_comp = _upload_multipart_via_api(
        client,
        headers=_headers(a_user),
        assignment_id=assignment.id,
        criterion_id=crit_ids[0],
        evidence_type="VIDEO",
        filename="fakevideo.mp4",
        mime="video/mp4",
        content=jpg_bytes,
    )
    assert bad_mime_comp.status_code == 415
    assert bad_mime_comp.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"

    ev_mime = db_session.get(Evidence, init_mime_data["evidence"]["id"])
    assert ev_mime is not None and ev_mime.status == "UPLOAD_FAILED"
    assert ev_mime.storage_key is None

    # Completeness must remain 0 because both items are UPLOAD_FAILED.
    comp_res = client.get(
        f"/api/v1/assessments/{assignment.id}/evidence-completeness", headers=_headers(a_user)
    )
    assert comp_res.status_code == 200
    assert comp_res.json()["data"]["criteria_with_evidence"] == 0


def test_init_guards_consent_gps_revocation_and_caps(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9702000001")
    a1 = _create_user(db_session, name="Meera Assessor", role="ASSESSOR", mobile="9702000002")
    a2 = _create_user(db_session, name="Other Assessor", role="ASSESSOR", mobile="9702000003")
    w_user = _create_user(db_session, name="Lakshmi Worker", role="WORKER", mobile="9702000004")
    qual, ver = _seed_tailoring(db_session)

    a1_prof = AssessorProfile(user_id=a1.id, trade_specialisations=["Tailoring"], active=True)
    a2_prof = AssessorProfile(user_id=a2.id, trade_specialisations=["Tailoring"], active=True)
    w_prof = WorkerProfile(user_id=w_user.id, trade="Tailoring", preferred_language="ta")
    db_session.add_all([a1_prof, a2_prof, w_prof])
    db_session.commit()

    # Create a second qualification version criterion to test cross-version rejection.
    other_ver = QualificationVersion(
        qualification_id=qual.id,
        version="99.0",
        status="DRAFT",
    )
    db_session.add(other_ver)
    db_session.flush()
    other_nos = QualificationNOS(
        version_id=other_ver.id,
        nos_code="NOS-OTHER",
        title="Other NOS",
        sort_order=1,
    )
    db_session.add(other_nos)
    db_session.flush()
    from app.modules.qualifications.models import PerformanceCriterion

    other_crit = PerformanceCriterion(
        nos_id=other_nos.id,
        criterion_code="PC-OTHER-1",
        description="Wrong version criterion",
        scoring_type="PASS_FAIL",
        mandatory=True,
        safety_critical=False,
        sort_order=1,
    )
    db_session.add(other_crit)
    db_session.commit()

    assignment, crit_ids = _setup_assignment(
        db_session,
        admin=admin,
        assessor_prof=a1_prof,
        worker_prof=w_prof,
        qual=qual,
        ver=ver,
        status="SCHEDULED",
    )

    jpg = _make_jpeg_bytes(2048)
    jpg_sha = hashlib.sha256(jpg).hexdigest()

    base_payload: dict[str, Any] = {
        "assignment_id": assignment.id,
        "criterion_id": crit_ids[0],
        "type": "PHOTO",
        "filename": "photo.jpg",
        "mime": "image/jpeg",
        "size_bytes": len(jpg),
        "sha256": jpg_sha,
        "chunk_size": 256 * 1024,
        "total_parts": 1,
        "device_id": "cam-1",
        "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
    }

    # 1. Worker & Admin get 403 on upload init.
    assert (
        client.post("/api/v1/evidence/uploads", headers=_headers(w_user), json=base_payload)
        .status_code
        == 403
    )
    assert (
        client.post("/api/v1/evidence/uploads", headers=_headers(admin), json=base_payload)
        .status_code
        == 403
    )

    # 2. Unassigned assessor gets 403.
    assert (
        client.post("/api/v1/evidence/uploads", headers=_headers(a2), json=base_payload)
        .status_code
        == 403
    )

    # 3. Assignment not IN_PROGRESS (SCHEDULED) gets 409.
    not_in_prog = client.post("/api/v1/evidence/uploads", headers=_headers(a1), json=base_payload)
    assert not_in_prog.status_code == 409

    # Move assignment to IN_PROGRESS.
    assignment.status = "IN_PROGRESS"
    db_session.commit()

    # 4. Missing MEDIA consent gets 403 CONSENT_REQUIRED.
    no_media = client.post("/api/v1/evidence/uploads", headers=_headers(a1), json=base_payload)
    assert no_media.status_code == 403
    assert no_media.json()["error"]["code"] == "CONSENT_REQUIRED"

    _grant_consent(db_session, w_user.id, "MEDIA", True)

    # 5. Criterion from another qualification version -> 404.
    wrong_crit_payload = dict(base_payload, criterion_id=other_crit.id)
    assert (
        client.post("/api/v1/evidence/uploads", headers=_headers(a1), json=wrong_crit_payload)
        .status_code
        == 404
    )

    # 6. Over per-type size cap (PHOTO > 15 MB) -> 413.
    oversize_payload = dict(
        base_payload, size_bytes=settings.MAX_PHOTO_SIZE_BYTES + 1, total_parts=61
    )
    assert (
        client.post("/api/v1/evidence/uploads", headers=_headers(a1), json=oversize_payload)
        .status_code
        == 413
    )

    # 7. Far-future captured_at -> 422.
    future_payload = dict(
        base_payload,
        captured_at=(datetime.now(UTC) + timedelta(hours=2)).isoformat(),
    )
    assert (
        client.post("/api/v1/evidence/uploads", headers=_headers(a1), json=future_payload)
        .status_code
        == 422
    )

    # 8. Geo submitted WITHOUT GPS consent -> accepted, geo dropped, warning + audit emitted!
    geo_payload = dict(base_payload, geo={"lat": 11.0168, "lng": 76.9558})
    geo_res = client.post("/api/v1/evidence/uploads", headers=_headers(a1), json=geo_payload)
    assert geo_res.status_code == 201, geo_res.text
    geo_data = geo_res.json()["data"]
    assert geo_data["evidence"]["geo"] is None
    assert geo_data["geo_ignored_no_gps_consent"] is True
    assert "geo_ignored_no_gps_consent" in geo_data["warnings"]
    drop_audit = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "EVIDENCE_GEO_DROPPED_NO_CONSENT")
    )
    assert drop_audit is not None

    # 9. Re-check MEDIA consent at /complete: revoke after upload part -> 403 + UPLOAD_FAILED.
    sid = geo_data["session"]["session_id"]
    ev_id = geo_data["evidence"]["id"]
    assert (
        client.put(
            f"/api/v1/evidence/uploads/{sid}/parts/1", headers=_headers(a1), content=jpg
        ).status_code
        == 200
    )
    _grant_consent(db_session, w_user.id, "MEDIA", False)
    comp_revoked = client.post(f"/api/v1/evidence/uploads/{sid}/complete", headers=_headers(a1))
    assert comp_revoked.status_code == 403
    assert comp_revoked.json()["error"]["code"] == "CONSENT_REQUIRED"
    db_session.expire_all()
    ev_after = db_session.get(Evidence, ev_id)
    assert ev_after is not None and ev_after.status == "UPLOAD_FAILED"
    assert (
        get_object_storage().object_exists(
            f"{settings.EVIDENCE_STAGING_PREFIX}{sid}/part-000001"
        )
        is False
    )

    # Restore MEDIA + grant GPS consent; test caps.
    _grant_consent(db_session, w_user.id, "MEDIA", True)
    _grant_consent(db_session, w_user.id, "GPS", True)

    monkeypatch.setattr(settings, "EVIDENCE_MAX_ITEMS_PER_ASSIGNMENT", 1)
    init_ok = client.post("/api/v1/evidence/uploads", headers=_headers(a1), json=geo_payload)
    assert init_ok.status_code == 201
    assert init_ok.json()["data"]["evidence"]["geo"]["consented"] is True

    jpg2 = _make_jpeg_bytes(2048, tag=b"cap2")
    over_cap_payload = dict(
        base_payload,
        filename="second.jpg",
        sha256=hashlib.sha256(jpg2).hexdigest(),
    )
    cap_res = client.post("/api/v1/evidence/uploads", headers=_headers(a1), json=over_cap_payload)
    assert cap_res.status_code == 422
    assert cap_res.json()["error"]["code"] == "ASSESSMENT_EVIDENCE_CAP_EXCEEDED"


def test_duplicate_detection_replace_versioning_and_expired_cleanup(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )

    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9703000001")
    a1 = _create_user(db_session, name="Meera Assessor", role="ASSESSOR", mobile="9703000002")
    w1_user = _create_user(db_session, name="Worker One", role="WORKER", mobile="9703000003")
    w2_user = _create_user(db_session, name="Worker Two", role="WORKER", mobile="9703000004")
    qual, ver = _seed_tailoring(db_session)

    a1_prof = AssessorProfile(user_id=a1.id, trade_specialisations=["Tailoring"], active=True)
    w1_prof = WorkerProfile(user_id=w1_user.id, trade="Tailoring", preferred_language="ta")
    w2_prof = WorkerProfile(user_id=w2_user.id, trade="Tailoring", preferred_language="ta")
    db_session.add_all([a1_prof, w1_prof, w2_prof])
    db_session.commit()
    _grant_consent(db_session, w1_user.id, "MEDIA", True)
    _grant_consent(db_session, w2_user.id, "MEDIA", True)

    assn1, crit_ids = _setup_assignment(
        db_session, admin=admin, assessor_prof=a1_prof, worker_prof=w1_prof, qual=qual, ver=ver
    )
    assn2, _ = _setup_assignment(
        db_session, admin=admin, assessor_prof=a1_prof, worker_prof=w2_prof, qual=qual, ver=ver
    )

    # Upload v1 for Worker 1 on criterion 0.
    v1_bytes = _make_mp4_bytes(4096, tag=b"sharedclip")
    _, c1 = _upload_multipart_via_api(
        client,
        headers=_headers(a1),
        assignment_id=assn1.id,
        criterion_id=crit_ids[0],
        evidence_type="VIDEO",
        filename="w1_clip.mp4",
        mime="video/mp4",
        content=v1_bytes,
    )
    assert c1.status_code == 200
    ev1_id = c1.json()["data"]["evidence"]["id"]
    ev1_row = db_session.get(Evidence, ev1_id)
    assert ev1_row is not None and ev1_row.storage_key is not None
    v1_key = ev1_row.storage_key

    # Same worker + same assignment duplicate hash rejected with 409.
    same_dup_res = client.post(
        "/api/v1/evidence/uploads",
        headers=_headers(a1),
        json={
            "assignment_id": assn1.id,
            "criterion_id": crit_ids[1],
            "type": "VIDEO",
            "filename": "dup.mp4",
            "mime": "video/mp4",
            "size_bytes": len(v1_bytes),
            "sha256": hashlib.sha256(v1_bytes).hexdigest(),
            "chunk_size": 256 * 1024,
            "total_parts": 1,
            "device_id": "cam",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
        },
    )
    assert same_dup_res.status_code == 409

    # Cross-worker duplicate hash on Worker 2: completes normally, identical response keys,
    # NO Worker 1 identity leaked, DB duplicate_of + FRAUD_SIGNAL set, and audit entry recorded!
    _, c2 = _upload_multipart_via_api(
        client,
        headers=_headers(a1),
        assignment_id=assn2.id,
        criterion_id=crit_ids[0],
        evidence_type="VIDEO",
        filename="w2_clip.mp4",
        mime="video/mp4",
        content=v1_bytes,
    )
    assert c2.status_code == 200
    assert set(c2.json()["data"]["evidence"].keys()) == set(c1.json()["data"]["evidence"].keys())
    assert c2.json()["data"]["evidence"]["worker_id"] == w2_prof.id
    raw_json_str = c2.text
    assert "FRAUD_SIGNAL" not in raw_json_str
    assert "duplicate_of" not in raw_json_str
    assert "Worker One" not in raw_json_str

    ev2_id = c2.json()["data"]["evidence"]["id"]
    ev2_row = db_session.get(Evidence, ev2_id)
    assert ev2_row is not None
    assert ev2_row.duplicate_of == ev1_id
    assert any(s.get("code") == "FRAUD_SIGNAL" for s in ev2_row.flags.get("fraud_signals", []))
    fraud_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.action == "EVIDENCE_CROSS_WORKER_DUPLICATE_FLAGGED",
            AuditLog.entity_id == str(ev2_id),
        )
    )
    assert fraud_audit is not None

    # Simulate P14 worker finishing processing since Celery is mocked in this P13 test.
    ev1_row.status = "PENDING_VERIFICATION"
    db_session.commit()

    # Replace ev1 with failed upload first -> ev1 must stay PENDING_VERIFICATION (not SUPERSEDED).
    v2_bad_res = client.post(
        f"/api/v1/evidence/{ev1_id}/replace",
        headers=_headers(a1),
        json={
            "filename": "v2_bad.mp4",
            "mime": "video/mp4",
            "size_bytes": 4096,
            "sha256": "a" * 64,
            "chunk_size": 256 * 1024,
            "total_parts": 1,
            "device_id": "cam",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
        },
    )
    assert v2_bad_res.status_code == 201
    v2_bad_sid = v2_bad_res.json()["data"]["session"]["session_id"]
    client.put(
        f"/api/v1/evidence/uploads/{v2_bad_sid}/parts/1",
        headers=_headers(a1),
        content=_make_mp4_bytes(4096, tag=b"other"),
    )
    assert client.post(
        f"/api/v1/evidence/uploads/{v2_bad_sid}/complete", headers=_headers(a1)
    ).status_code == 422

    db_session.expire_all()
    assert db_session.get(Evidence, ev1_id).status == "PENDING_VERIFICATION"

    # Now replace ev1 with a valid v2 clip -> ev1 becomes SUPERSEDED on /complete; count stays 1!
    v2_good_bytes = _make_mp4_bytes(4096, tag=b"replacement_v2")
    v2_init = client.post(
        f"/api/v1/evidence/{ev1_id}/replace",
        headers=_headers(a1),
        json={
            "filename": "v2_good.mp4",
            "mime": "video/mp4",
            "size_bytes": len(v2_good_bytes),
            "sha256": hashlib.sha256(v2_good_bytes).hexdigest(),
            "chunk_size": 256 * 1024,
            "total_parts": 1,
            "device_id": "cam",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
        },
    )
    assert v2_init.status_code == 201
    v2_sid = v2_init.json()["data"]["session"]["session_id"]
    assert client.put(
        f"/api/v1/evidence/uploads/{v2_sid}/parts/1",
        headers=_headers(a1),
        content=v2_good_bytes,
    ).status_code == 200
    v2_comp = client.post(f"/api/v1/evidence/uploads/{v2_sid}/complete", headers=_headers(a1))
    assert v2_comp.status_code == 200
    assert v2_comp.json()["data"]["evidence"]["version"] == 2
    assert v2_comp.json()["data"]["evidence"]["supersedes_id"] == ev1_id

    db_session.expire_all()
    assert db_session.get(Evidence, ev1_id).status == "SUPERSEDED"
    assert get_object_storage().object_exists(v1_key) is True  # Immutable: never deleted
    v2_row = db_session.get(Evidence, v2_comp.json()["data"]["evidence"]["id"])
    assert v2_row is not None
    v2_row.status = "PENDING_VERIFICATION"
    db_session.commit()

    # Expired session cleanup test (safe to run repeatedly).
    abandoned_bytes = _make_jpeg_bytes(4096, tag=b"abandoned")
    ab_init = client.post(
        "/api/v1/evidence/uploads",
        headers=_headers(a1),
        json={
            "assignment_id": assn1.id,
            "criterion_id": crit_ids[2],
            "type": "PHOTO",
            "filename": "abandoned.jpg",
            "mime": "image/jpeg",
            "size_bytes": len(abandoned_bytes),
            "sha256": hashlib.sha256(abandoned_bytes).hexdigest(),
            "chunk_size": 256 * 1024,
            "total_parts": 1,
            "device_id": "cam",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
        },
    )
    assert ab_init.status_code == 201
    ab_sid = ab_init.json()["data"]["session"]["session_id"]
    ab_ev_id = ab_init.json()["data"]["evidence"]["id"]
    assert (
        client.put(
            f"/api/v1/evidence/uploads/{ab_sid}/parts/1",
            headers=_headers(a1),
            content=abandoned_bytes,
        ).status_code
        == 200
    )

    sess_row = db_session.get(UploadSession, ab_sid)
    assert sess_row is not None
    sess_row.expires_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.commit()

    storage = get_object_storage()
    res1 = media_tasks.run_cleanup_expired_upload_sessions(db=db_session, storage=storage)
    assert res1["expired_sessions"] == 1
    assert res1["deleted_staged_objects"] >= 1
    assert storage.object_exists(f"{settings.EVIDENCE_STAGING_PREFIX}{ab_sid}/part-000001") is False

    # Running cleanup again is idempotent.
    res2 = media_tasks.run_cleanup_expired_upload_sessions(db=db_session, storage=storage)
    assert res2["expired_sessions"] == 0
    db_session.expire_all()
    assert db_session.get(Evidence, ab_ev_id).status == "UPLOAD_FAILED"

    # Completeness ignores SUPERSEDED (v1) and UPLOAD_FAILED -> only v2 counts.
    meter = client.get(
        f"/api/v1/assessments/{assn1.id}/evidence-completeness", headers=_headers(a1)
    )
    assert meter.status_code == 200
    meter_data = meter.json()["data"]
    assert meter_data["criteria_with_evidence"] == 1
    assert meter_data["criteria"][0]["evidence_count"] == 1


def test_viewing_signed_url_expiry_logs_rate_limits_and_rbac(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )

    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9704000001")
    a1 = _create_user(db_session, name="Meera Assessor", role="ASSESSOR", mobile="9704000002")
    a2 = _create_user(db_session, name="Other Assessor", role="ASSESSOR", mobile="9704000003")
    w_user = _create_user(db_session, name="Lakshmi Worker", role="WORKER", mobile="9704000004")
    qual, ver = _seed_tailoring(db_session)

    a1_prof = AssessorProfile(user_id=a1.id, trade_specialisations=["Tailoring"], active=True)
    a2_prof = AssessorProfile(user_id=a2.id, trade_specialisations=["Tailoring"], active=True)
    w_prof = WorkerProfile(user_id=w_user.id, trade="Tailoring", preferred_language="ta")
    db_session.add_all([a1_prof, a2_prof, w_prof])
    db_session.commit()
    _grant_consent(db_session, w_user.id, "MEDIA", True)

    assn, crit_ids = _setup_assignment(
        db_session, admin=admin, assessor_prof=a1_prof, worker_prof=w_prof, qual=qual, ver=ver
    )
    vid_bytes = _make_mp4_bytes(4096, tag=b"streamview")
    _, comp = _upload_multipart_via_api(
        client,
        headers=_headers(a1),
        assignment_id=assn.id,
        criterion_id=crit_ids[0],
        evidence_type="VIDEO",
        filename="stream.mp4",
        mime="video/mp4",
        content=vid_bytes,
    )
    assert comp.status_code == 200
    ev_id = comp.json()["data"]["evidence"]["id"]

    # Content-Length guard test on part upload (oversized header rejected before body read).
    dummy_init = client.post(
        "/api/v1/evidence/uploads",
        headers=_headers(a1),
        json={
            "assignment_id": assn.id,
            "criterion_id": crit_ids[1],
            "type": "PHOTO",
            "filename": "rate.jpg",
            "mime": "image/jpeg",
            "size_bytes": 2048,
            "sha256": hashlib.sha256(_make_jpeg_bytes(2048, tag=b"rl")).hexdigest(),
            "chunk_size": 256 * 1024,
            "total_parts": 1,
            "device_id": "cam",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
        },
    )
    assert dummy_init.status_code == 201
    rl_sid = dummy_init.json()["data"]["session"]["session_id"]
    bad_len = client.put(
        f"/api/v1/evidence/uploads/{rl_sid}/parts/1",
        headers={**_headers(a1), "Content-Length": str(settings.EVIDENCE_MAX_CHUNK_BYTES + 5)},
        content=b"tiny",
    )
    assert bad_len.status_code == 413

    # Worker receives 403 on EVERY evidence viewing/completeness/session endpoint.
    for path in [
        f"/api/v1/evidence/uploads/{rl_sid}",
        f"/api/v1/evidence/{ev_id}",
        f"/api/v1/evidence/{ev_id}/stream-url",
        f"/api/v1/evidence/{ev_id}/access-log",
        f"/api/v1/assessments/{assn.id}/evidence-completeness",
    ]:
        assert client.get(path, headers=_headers(w_user)).status_code == 403

    # Other assessor gets 403 on metadata and stream-url.
    assert client.get(f"/api/v1/evidence/{ev_id}", headers=_headers(a2)).status_code == 403
    assert (
        client.get(f"/api/v1/evidence/{ev_id}/stream-url", headers=_headers(a2)).status_code == 403
    )

    # Stream URL signed with 3-second expiry works against real MinIO, then expires!
    monkeypatch.setattr(settings, "EVIDENCE_STREAM_URL_EXPIRY_SECONDS", 3)
    url_res = client.get(f"/api/v1/evidence/{ev_id}/stream-url", headers=_headers(a1))
    assert url_res.status_code == 200
    signed_url = url_res.json()["data"]["url"]
    assert url_res.json()["data"]["disposition"] == "inline"

    parsed = urlparse(signed_url)
    minio_parsed = urlparse(settings.MINIO_ENDPOINT)
    fetch_url = (
        f"{minio_parsed.scheme}://{minio_parsed.netloc}{parsed.path}?{parsed.query}"
        if parsed.hostname in {"localhost", "127.0.0.1"}
        else signed_url
    )
    fetch_headers = {"Host": parsed.netloc} if parsed.hostname in {"localhost", "127.0.0.1"} else {}

    stream_get = httpx.get(fetch_url, headers=fetch_headers, timeout=5.0)
    assert stream_get.status_code == 200
    assert stream_get.content == vid_bytes

    time.sleep(3.6)
    expired_get = httpx.get(fetch_url, headers=fetch_headers, timeout=5.0)
    assert expired_get.status_code == 403

    # Access log written + ADMIN-only endpoint + URL never appears in logs.
    assert (
        client.get(f"/api/v1/evidence/{ev_id}/access-log", headers=_headers(a1)).status_code == 403
    )
    logs_res = client.get(f"/api/v1/evidence/{ev_id}/access-log", headers=_headers(admin))
    assert logs_res.status_code == 200
    assert len(logs_res.json()["data"]) == 1
    assert logs_res.json()["data"][0]["actor_id"] == a1.id

    all_access = db_session.scalars(select(EvidenceAccessLog)).all()
    assert len(all_access) == 1
    audits = db_session.scalars(select(AuditLog)).all()
    for entry in audits:
        assert signed_url not in str(entry.new_value or "")
        assert "X-Amz-Signature" not in str(entry.new_value or "")

    # Separate rate limits for stream-url vs part uploads (both return 429).
    monkeypatch.setattr(settings, "EVIDENCE_STREAM_URL_RATE_LIMIT_PER_MINUTE", 2)
    assert (
        client.get(f"/api/v1/evidence/{ev_id}/stream-url", headers=_headers(a2)).status_code == 403
    )
    assert (
        client.get(f"/api/v1/evidence/{ev_id}/stream-url", headers=_headers(a1)).status_code == 200
    )
    assert (
        client.get(f"/api/v1/evidence/{ev_id}/stream-url", headers=_headers(a1)).status_code == 429
    )

    # Part upload rate limit isolated cleanly from stream-url limit.
    # (Prior calls for a1: 1 part in vid_bytes + 1 bad_len = 2 on per-user counter.)
    monkeypatch.setattr(settings, "EVIDENCE_PART_RATE_LIMIT_PER_MINUTE", 3)
    part_payload = _make_jpeg_bytes(2048, tag=b"rl")
    assert (
        client.put(
            f"/api/v1/evidence/uploads/{rl_sid}/parts/1",
            headers=_headers(a1),
            content=part_payload,
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/v1/evidence/uploads/{rl_sid}/parts/1",
            headers=_headers(a1),
            content=part_payload,
        ).status_code
        == 429
    )

    # Admin read-only: can view metadata, stream-url & completeness, cannot replace/upload.
    assert client.get(f"/api/v1/evidence/{ev_id}", headers=_headers(admin)).status_code == 200
    assert (
        client.get(
            f"/api/v1/assessments/{assn.id}/evidence-completeness", headers=_headers(admin)
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/evidence/{ev_id}/replace",
            headers=_headers(admin),
            json={
                "filename": "adm.mp4",
                "mime": "video/mp4",
                "size_bytes": 4096,
                "sha256": hashlib.sha256(vid_bytes).hexdigest(),
                "chunk_size": 256 * 1024,
                "total_parts": 1,
                "device_id": "adm",
                "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
            },
        ).status_code
        == 403
    )

    # Completed assignment allows viewing within post-completion read window, rejects new upload.
    assn.status = "APPROVED"
    db_session.commit()
    assert client.get(f"/api/v1/evidence/{ev_id}", headers=_headers(a1)).status_code == 200
    assert (
        client.get(
            f"/api/v1/assessments/{assn.id}/evidence-completeness", headers=_headers(a1)
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/evidence/uploads",
            headers=_headers(a1),
            json={
                "assignment_id": assn.id,
                "criterion_id": crit_ids[2],
                "type": "PHOTO",
                "filename": "late.jpg",
                "mime": "image/jpeg",
                "size_bytes": 2048,
                "sha256": hashlib.sha256(part_payload).hexdigest(),
                "chunk_size": 256 * 1024,
                "total_parts": 1,
                "device_id": "cam",
                "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
            },
        ).status_code
        == 409
    )
