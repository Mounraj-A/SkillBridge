import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.security import create_access_token, hash_password
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import (
    Evidence,
    EvidenceRetentionSetting,
    EvidenceVerification,
)
from app.modules.evidence.state_machine import (
    is_usable_evidence_status,
    is_verified_evidence_status,
)
from app.modules.qualifications.models import (
    PerformanceCriterion,
    QualificationNOS,
    QualificationVersion,
)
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
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p16"}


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


def _make_mp4(tag: bytes = b"p16") -> bytes:
    header = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + tag
    return header + (b"\x11\x22\x33\x44" * 256)


def _setup_p16_context(
    db: Session, *, suffix: str
) -> tuple[
    User,
    User,
    AssessorProfile,
    User,
    User,
    WorkerProfile,
    AssessmentAssignment,
    list[int],
]:
    admin = _create_user(db, name=f"Admin {suffix}", role="ADMIN", mobile=f"920000{suffix}1")
    a_user = _create_user(db, name=f"Assessor {suffix}", role="ASSESSOR", mobile=f"920000{suffix}2")
    other_assessor_user = _create_user(
        db, name=f"Other Assessor {suffix}", role="ASSESSOR", mobile=f"920000{suffix}4"
    )
    assessor = AssessorProfile(
        user_id=a_user.id,
        region="Coimbatore",
        trade_specialisations=["Tailoring"],
        active=True,
    )
    other_assessor = AssessorProfile(
        user_id=other_assessor_user.id,
        region="Madurai",
        trade_specialisations=["Tailoring"],
        active=True,
    )
    db.add_all([assessor, other_assessor])

    w_user = _create_user(db, name=f"Worker {suffix}", role="WORKER", mobile=f"920000{suffix}3")
    worker = WorkerProfile(user_id=w_user.id, trade="Tailoring", years_experience=5)
    db.add(worker)
    db.commit()
    db.refresh(assessor)
    db.refresh(worker)

    db.add(Consent(user_id=w_user.id, consent_type="MEDIA", version="1.0", granted=True))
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
        started_at=datetime.now(UTC) - timedelta(minutes=20),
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
    crit_ids: list[int] = []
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
            crit_ids.append(crit.id)
    db.commit()
    return admin, a_user, assessor, other_assessor_user, w_user, worker, assn, crit_ids


def _seed_evidence(
    db: Session,
    *,
    assn: AssessmentAssignment,
    worker: WorkerProfile,
    a_user: User,
    criterion_id: int,
    evidence_type: str = "VIDEO",
    status: str = "PENDING_VERIFICATION",
    duration_sec: int | None = 30,
    duplicate_of: int | None = None,
    tag: str = "clip",
) -> Evidence:
    crit_obj = db.get(PerformanceCriterion, criterion_id)
    assert crit_obj is not None
    task = db.scalar(
        select(AssessmentTask)
        .where(
            AssessmentTask.assignment_id == assn.id,
            AssessmentTask.nos_id == crit_obj.nos_id,
        )
        .limit(1)
    )
    assert task is not None
    raw = _make_mp4(tag.encode())
    mime_map = {
        "VIDEO": "video/mp4",
        "AUDIO": "audio/mpeg",
        "PHOTO": "image/jpeg",
        "DOC": "application/pdf",
    }
    row = Evidence(
        assignment_id=assn.id,
        worker_id=worker.id,
        task_id=task.id,
        criterion_id=criterion_id,
        type=evidence_type,
        storage_key=f"evidence/2026/12/{tag}.bin",
        playback_key=f"derivatives/2026/12/{tag}_play.mp4" if evidence_type == "VIDEO" else None,
        thumbnail_keys=(
            [f"derivatives/2026/12/{tag}_thumb_0.jpg"]
            if evidence_type in ("VIDEO", "PHOTO")
            else None
        ),
        original_filename=f"{tag}.bin",
        sha256=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(raw),
        duration_sec=duration_sec,
        mime=mime_map[evidence_type],
        captured_at=datetime.now(UTC) - timedelta(minutes=5),
        captured_by=a_user.id,
        device_id="device-p16",
        status=status,
        version=1,
        probe=(
            {"duration_sec": float(duration_sec), "playback_fps": 25.0}
            if duration_sec is not None
            else None
        ),
        duplicate_of=duplicate_of,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_verify_decisions_idempotence_conflicts_and_post_submit(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.publish_evidence_status_event",
        lambda **kwargs: None,
    )
    admin, a_user, _, other_a_user, w_user, worker, assn, crit_ids = _setup_p16_context(
        db_session, suffix="601"
    )
    ev1 = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[0],
        tag="v1",
    )
    ev2 = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[1],
        tag="v2",
    )
    ev_uploaded = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[2],
        status="UPLOADED",
        tag="vup",
    )

    # RBAC checks: admin, worker, unassigned assessor cannot verify.
    for actor in (admin, w_user, other_a_user):
        assert (
            client.post(
                f"/api/v1/evidence/{ev1.id}/verify",
                headers=_headers(actor),
                json={"decision": "VERIFIED"},
            ).status_code
            == 403
        )

    # Comment mandatory for REJECTED & ADDITIONAL_EVIDENCE_REQUIRED.
    assert (
        client.post(
            f"/api/v1/evidence/{ev1.id}/verify",
            headers=_headers(a_user),
            json={"decision": "REJECTED", "comment": "   "},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/v1/evidence/{ev1.id}/verify",
            headers=_headers(a_user),
            json={"decision": "ADDITIONAL_EVIDENCE_REQUIRED"},
        ).status_code
        == 422
    )

    # Non-PENDING_VERIFICATION status rejected with 409.
    assert (
        client.post(
            f"/api/v1/evidence/{ev_uploaded.id}/verify",
            headers=_headers(a_user),
            json={"decision": "VERIFIED"},
        ).status_code
        == 409
    )

    # Verify ev1 cleanly (optional comment omitted), then test idempotence & conflicts.
    res1 = client.post(
        f"/api/v1/evidence/{ev1.id}/verify",
        headers=_headers(a_user),
        json={"decision": "VERIFIED"},
    )
    assert res1.status_code == 200
    d1 = res1.json()["data"]
    assert d1["evidence"]["status"] == "VERIFIED"
    assert d1["verification"]["decision"] == "VERIFIED"
    assert d1["verification"]["decided_after_submission"] is False
    assert d1["replayed"] is False

    # Same decision + same normalized comment (None vs whitespace) replays without duplicate row.
    replay = client.post(
        f"/api/v1/evidence/{ev1.id}/verify",
        headers=_headers(a_user),
        json={"decision": "VERIFIED", "comment": "   "},
    )
    assert replay.status_code == 200
    assert replay.json()["data"]["replayed"] is True
    assert replay.json()["data"]["verification"]["id"] == d1["verification"]["id"]
    ver_count = db_session.scalar(
        select(func.count(EvidenceVerification.id)).where(
            EvidenceVerification.evidence_id == ev1.id
        )
    )
    assert ver_count == 1

    # Same decision + different comment -> 409 conflict (never overwrites).
    diff_comment = client.post(
        f"/api/v1/evidence/{ev1.id}/verify",
        headers=_headers(a_user),
        json={"decision": "VERIFIED", "comment": "Looks great"},
    )
    assert diff_comment.status_code == 409
    assert diff_comment.json()["error"]["details"]["stored_decision"] == "VERIFIED"

    # Different decision -> 409 conflict.
    diff_decision = client.post(
        f"/api/v1/evidence/{ev1.id}/verify",
        headers=_headers(a_user),
        json={"decision": "REJECTED", "comment": "Actually blurry"},
    )
    assert diff_decision.status_code == 409

    # SUBMITTED_BY_ASSESSOR allows verification and marks decided_after_submission + audit note.
    assn.status = "SUBMITTED_BY_ASSESSOR"
    assn.submitted_at = datetime.now(UTC)
    db_session.commit()

    post_sub = client.post(
        f"/api/v1/evidence/{ev2.id}/verify",
        headers=_headers(a_user),
        json={"decision": "REJECTED", "comment": "Seam alignment out of frame"},
    )
    assert post_sub.status_code == 200
    assert post_sub.json()["data"]["evidence"]["status"] == "REJECTED"
    assert post_sub.json()["data"]["verification"]["decided_after_submission"] is True

    post_audit = db_session.scalar(
        select(AuditLog)
        .where(
            AuditLog.action == "EVIDENCE_VERIFICATION_DECIDED",
            AuditLog.entity_id == str(ev2.id),
        )
        .limit(1)
    )
    assert post_audit is not None
    assert (post_audit.new_value or {}).get("decided_after_submission") is True
    assert (post_audit.new_value or {}).get("note") == "decided after submission"

    # Terminal assignment (APPROVED) rejects new decisions with 409.
    ev3 = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[2],
        tag="v3",
    )
    assn.status = "APPROVED"
    db_session.commit()
    assert (
        client.post(
            f"/api/v1/evidence/{ev3.id}/verify",
            headers=_headers(a_user),
            json={"decision": "VERIFIED"},
        ).status_code
        == 409
    )


def test_replace_rules_for_verified_rejected_additional_and_pending(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )
    _, a_user, _, _, _, worker, assn, crit_ids = _setup_p16_context(db_session, suffix="602")

    ev_verified = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[0],
        status="VERIFIED",
        tag="rep_ver",
    )
    ev_rejected = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[1],
        status="REJECTED",
        tag="rep_rej",
    )
    ev_add = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[2],
        status="ADDITIONAL_EVIDENCE_REQUIRED",
        tag="rep_add",
    )
    ev_proc = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[3],
        status="PROCESSING_FAILED",
        tag="rep_proc",
    )

    new_bytes = _make_mp4(b"rep_payload")
    payload: dict[str, Any] = {
        "filename": "replacement.mp4",
        "mime": "video/mp4",
        "size_bytes": len(new_bytes),
        "sha256": hashlib.sha256(new_bytes).hexdigest(),
        "chunk_size": 256 * 1024,
        "total_parts": 1,
        "device_id": "cam-1",
        "captured_at": (datetime.now(UTC) - timedelta(seconds=10)).isoformat(),
    }

    # VERIFIED and PROCESSING_FAILED cannot be replaced -> 409.
    assert (
        client.post(
            f"/api/v1/evidence/{ev_verified.id}/replace",
            headers=_headers(a_user),
            json=payload,
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/evidence/{ev_proc.id}/replace",
            headers=_headers(a_user),
            json=payload,
        ).status_code
        == 409
    )

    # REJECTED and ADDITIONAL_EVIDENCE_REQUIRED can both be replaced (distinct files).
    assert (
        client.post(
            f"/api/v1/evidence/{ev_rejected.id}/replace",
            headers=_headers(a_user),
            json=payload,
        ).status_code
        == 201
    )
    new_bytes_2 = _make_mp4(b"rep_payload_2")
    payload_2: dict[str, Any] = {
        **payload,
        "filename": "replacement2.mp4",
        "size_bytes": len(new_bytes_2),
        "sha256": hashlib.sha256(new_bytes_2).hexdigest(),
    }
    assert (
        client.post(
            f"/api/v1/evidence/{ev_add.id}/replace",
            headers=_headers(a_user),
            json=payload_2,
        ).status_code
        == 201
    )


def test_segments_crud_duration_cross_criterion_freeze_and_soft_delete(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.publish_evidence_status_event",
        lambda **kwargs: None,
    )
    admin, a_user, _, other_a_user, w_user, worker, assn, crit_ids = _setup_p16_context(
        db_session, suffix="603"
    )
    vid = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[0],
        evidence_type="VIDEO",
        duration_sec=25,
        tag="seg_vid",
    )
    aud_unknown = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[0],
        evidence_type="AUDIO",
        duration_sec=None,
        tag="seg_aud",
    )
    photo = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[0],
        evidence_type="PHOTO",
        duration_sec=None,
        tag="seg_photo",
    )

    # PHOTO cannot receive segments -> 422.
    assert (
        client.post(
            f"/api/v1/evidence/{photo.id}/segments",
            headers=_headers(a_user),
            json={"criterion_id": crit_ids[0], "start_sec": 0, "end_sec": 5},
        ).status_code
        == 422
    )

    # end_sec <= start_sec -> 422; end_sec > duration -> 422.
    assert (
        client.post(
            f"/api/v1/evidence/{vid.id}/segments",
            headers=_headers(a_user),
            json={"criterion_id": crit_ids[0], "start_sec": 10, "end_sec": 10},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/v1/evidence/{vid.id}/segments",
            headers=_headers(a_user),
            json={"criterion_id": crit_ids[0], "start_sec": 5, "end_sec": 30},
        ).status_code
        == 422
    )

    # Audio without known duration succeeds with range_unverified=True.
    aud_seg = client.post(
        f"/api/v1/evidence/{aud_unknown.id}/segments",
        headers=_headers(a_user),
        json={"criterion_id": crit_ids[0], "start_sec": 2, "end_sec": 8, "label": "Explanation"},
    )
    assert aud_seg.status_code == 201
    assert aud_seg.json()["data"]["range_unverified"] is True

    # Cross-criterion segment on crit_ids[1] is informational only.
    s1 = client.post(
        f"/api/v1/evidence/{vid.id}/segments",
        headers=_headers(a_user),
        json={
            "criterion_id": crit_ids[1],
            "start_sec": 2,
            "end_sec": 12,
            "label": "Secondary criterion note",
        },
    )
    assert s1.status_code == 201
    s1_data = s1.json()["data"]
    assert s1_data["is_primary_criterion"] is False
    assert s1_data["range_unverified"] is False

    # Worker -> 403, Admin -> 200 read, Admin -> 403 write, Unassigned -> 403.
    assert (
        client.get(
            f"/api/v1/evidence/{vid.id}/segments", headers=_headers(w_user)
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/evidence/{vid.id}/segments", headers=_headers(admin)
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/evidence/{vid.id}/segments",
            headers=_headers(admin),
            json={"criterion_id": crit_ids[0], "start_sec": 0, "end_sec": 5},
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/evidence/{vid.id}/segments", headers=_headers(other_a_user)
        ).status_code
        == 403
    )

    # Create a second segment then soft-delete the first while PENDING_VERIFICATION.
    s2 = client.post(
        f"/api/v1/evidence/{vid.id}/segments",
        headers=_headers(a_user),
        json={"criterion_id": crit_ids[0], "start_sec": 12, "end_sec": 20, "label": "Stitch demo"},
    )
    assert s2.status_code == 201
    assert s2.json()["data"]["is_primary_criterion"] is True

    del_res = client.delete(
        f"/api/v1/evidence/{vid.id}/segments/{s1_data['id']}", headers=_headers(a_user)
    )
    assert del_res.status_code == 200

    active_segs = client.get(
        f"/api/v1/evidence/{vid.id}/segments", headers=_headers(a_user)
    ).json()["data"]
    assert [x["id"] for x in active_segs] == [s2.json()["data"]["id"]]

    # Cross-criterion segment (even before deletion) never counted crit_ids[1] in completeness.
    comp = client.get(
        f"/api/v1/assessments/{assn.id}/evidence-completeness", headers=_headers(a_user)
    ).json()["data"]
    crit1_comp = next(c for c in comp["criteria"] if c["criterion_id"] == crit_ids[1])
    assert crit1_comp["has_evidence"] is False

    # Verify evidence -> segments are frozen (both create & delete return 409).
    assert (
        client.post(
            f"/api/v1/evidence/{vid.id}/verify",
            headers=_headers(a_user),
            json={"decision": "VERIFIED", "comment": "Clear stitch"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/evidence/{vid.id}/segments",
            headers=_headers(a_user),
            json={"criterion_id": crit_ids[0], "start_sec": 0, "end_sec": 4},
        ).status_code
        == 409
    )
    assert (
        client.delete(
            f"/api/v1/evidence/{vid.id}/segments/{s2.json()['data']['id']}",
            headers=_headers(a_user),
        ).status_code
        == 409
    )


def test_comments_and_history_privacy(
    client: TestClient,
    db_session: Session,
) -> None:
    admin, a_user, _, _, w_user, worker, assn, crit_ids = _setup_p16_context(
        db_session, suffix="604"
    )
    other_ev = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[1],
        tag="orig_other",
    )
    ev = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[0],
        duration_sec=20,
        duplicate_of=other_ev.id,
        tag="dup_clip",
    )

    c_res = client.post(
        f"/api/v1/evidence/{ev.id}/comments",
        headers=_headers(a_user),
        json={"at_sec": 7, "body": "<b>Good seam tension</b> & clear angle"},
    )
    assert c_res.status_code == 201
    assert c_res.json()["data"]["body"] == "<b>Good seam tension</b> & clear angle"
    assert c_res.json()["data"]["at_sec"] == 7

    assert (
        client.post(
            f"/api/v1/evidence/{ev.id}/comments",
            headers=_headers(a_user),
            json={"at_sec": 99, "body": "Past end"},
        ).status_code
        == 422
    )

    # Admin read-only access to history; possible_duplicate bool exposed cleanly.
    hist = client.get(f"/api/v1/evidence/{ev.id}/history", headers=_headers(admin))
    assert hist.status_code == 200
    assert hist.json()["data"]["possible_duplicate"] is True
    assert "duplicate_of" not in hist.text
    assert "FRAUD_SIGNAL" not in hist.text
    assert len(hist.json()["data"]["comments"]) == 1

    # Worker denied on comments and history.
    assert (
        client.get(f"/api/v1/evidence/{ev.id}/comments", headers=_headers(w_user)).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/evidence/{ev.id}/history", headers=_headers(w_user)).status_code
        == 403
    )


def test_completeness_checklist_counts_and_submit_unverified_warning(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.publish_evidence_status_event",
        lambda **kwargs: None,
    )
    assert is_usable_evidence_status("PENDING_VERIFICATION") is True
    assert is_usable_evidence_status("VERIFIED") is True
    for non_usable in (
        "REJECTED",
        "ADDITIONAL_EVIDENCE_REQUIRED",
        "UPLOAD_FAILED",
        "PROCESSING_FAILED",
        "SUPERSEDED",
        "UPLOADING",
        "UPLOADED",
        "PROCESSING",
    ):
        assert is_usable_evidence_status(non_usable) is False
    assert is_verified_evidence_status("VERIFIED") is True
    assert is_verified_evidence_status("PENDING_VERIFICATION") is False

    _, a_user, _, _, _, worker, assn, crit_ids = _setup_p16_context(db_session, suffix="605")

    # crit[0]: VERIFIED; crit[1]: PENDING_VERIFICATION; crit[2]: REJECTED + ADD_EVIDENCE_REQ;
    # crit[3]: UPLOADED + PROCESSING_FAILED.
    ev0 = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[0],
        status="VERIFIED",
        tag="chk0",
    )
    ev1 = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[1],
        status="PENDING_VERIFICATION",
        tag="chk1",
    )
    # Cross-criterion segment onto crit_ids[2] must NOT make crit_ids[2] usable or verified.
    client.post(
        f"/api/v1/evidence/{ev1.id}/segments",
        headers=_headers(a_user),
        json={"criterion_id": crit_ids[2], "start_sec": 0, "end_sec": 5},
    )
    _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[2],
        status="REJECTED",
        tag="chk2a",
    )
    _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[2],
        status="ADDITIONAL_EVIDENCE_REQUIRED",
        tag="chk2b",
    )
    _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[3],
        status="UPLOADED",
        tag="chk3a",
    )
    _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[3],
        status="PROCESSING_FAILED",
        tag="chk3b",
    )
    assert ev0.id > 0

    comp = client.get(
        f"/api/v1/assessments/{assn.id}/evidence-completeness", headers=_headers(a_user)
    )
    assert comp.status_code == 200
    comp_d = comp.json()["data"]
    assert comp_d["criteria_with_evidence"] == 2
    assert comp_d["criteria_with_verified_evidence"] == 1
    by_crit_comp = {c["criterion_id"]: c for c in comp_d["criteria"]}
    assert by_crit_comp[crit_ids[0]]["has_verified_evidence"] is True
    assert by_crit_comp[crit_ids[1]]["has_evidence"] is True
    assert by_crit_comp[crit_ids[1]]["has_verified_evidence"] is False
    assert by_crit_comp[crit_ids[2]]["has_evidence"] is False
    assert by_crit_comp[crit_ids[3]]["has_evidence"] is False

    # Score all criteria on checklist so submit succeeds, then check unverified_scored_criteria.
    checklist_init = client.get(
        f"/api/v1/assessments/{assn.id}/checklist", headers=_headers(a_user)
    ).json()["data"]
    for task in checklist_init["tasks"]:
        for c in task["criteria"]:
            levels = (c.get("rubric") or {}).get("levels") or []
            if c["scoring_type"] in ("RUBRIC_LEVEL", "NUMERIC"):
                if levels and levels[0].get("score_value") is not None:
                    body: dict[str, Any] = {"score": float(levels[0]["score_value"])}
                else:
                    max_s = float(c.get("max_score") or 5)
                    body = {"score": min(1.0, max_s)}
            else:
                outcomes = c.get("allowed_outcomes") or ["PASS"]
                body = {"outcome": outcomes[0]}
            r = client.put(
                f"/api/v1/assessments/{assn.id}/results/{c['id']}",
                headers=_headers(a_user),
                json=body,
            )
            assert r.status_code == 200, r.text

    chk_after = client.get(
        f"/api/v1/assessments/{assn.id}/checklist", headers=_headers(a_user)
    ).json()["data"]
    unverified_ids = {
        u["criterion_id"] for u in chk_after["progress"]["unverified_scored_criteria"]
    }
    assert crit_ids[0] not in unverified_ids
    assert crit_ids[1] in unverified_ids

    # Submit stays allowed and carries unverified_scored_criteria warning list!
    sub = client.post(
        f"/api/v1/assessments/{assn.id}/submit", headers=_headers(a_user), json={}
    )
    assert sub.status_code == 200
    sub_data = sub.json()["data"]
    assert sub_data["status"] == "SUBMITTED_BY_ASSESSOR"
    sub_unverified = {
        u["criterion_id"] for u in sub_data["progress"]["unverified_scored_criteria"]
    }
    assert crit_ids[1] in sub_unverified

    # Verifying ev1 after submission removes crit_ids[1] from unverified_scored_criteria.
    assert (
        client.post(
            f"/api/v1/evidence/{ev1.id}/verify",
            headers=_headers(a_user),
            json={"decision": "VERIFIED"},
        ).status_code
        == 200
    )
    chk_final = client.get(
        f"/api/v1/assessments/{assn.id}/checklist", headers=_headers(a_user)
    ).json()["data"]
    assert crit_ids[1] not in {
        u["criterion_id"] for u in chk_final["progress"]["unverified_scored_criteria"]
    }


def test_admin_evidence_filters_rejected_missing_pagination_and_retention(
    client: TestClient,
    db_session: Session,
) -> None:
    admin, a_user, _, _, w_user, worker, assn, crit_ids = _setup_p16_context(
        db_session, suffix="606"
    )
    ev1 = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[0],
        status="REJECTED",
        tag="adm1",
    )
    db_session.add(
        EvidenceVerification(
            evidence_id=ev1.id,
            verifier_id=a_user.id,
            decision="REJECTED",
            comment="Dark lighting",
        )
    )
    ev2 = _seed_evidence(
        db_session,
        assn=assn,
        worker=worker,
        a_user=a_user,
        criterion_id=crit_ids[1],
        evidence_type="PHOTO",
        status="VERIFIED",
        duration_sec=None,
        duplicate_of=ev1.id,
        tag="adm2",
    )
    db_session.commit()
    assert ev2.id > 0

    # Non-admin denied on admin evidence views.
    for actor in (a_user, w_user):
        assert client.get("/api/v1/admin/evidence", headers=_headers(actor)).status_code == 403
        assert (
            client.get(
                "/api/v1/admin/evidence/rejected-missing", headers=_headers(actor)
            ).status_code
            == 403
        )
        assert (
            client.get("/api/v1/admin/evidence/retention", headers=_headers(actor)).status_code
            == 403
        )

    # Filters & pagination on GET /admin/evidence.
    dup_res = client.get(
        "/api/v1/admin/evidence",
        headers=_headers(admin),
        params={"possible_duplicate": "true", "type": "PHOTO"},
    )
    assert dup_res.status_code == 200
    assert dup_res.json()["data"]["total"] == 1
    assert dup_res.json()["data"]["items"][0]["evidence"]["id"] == ev2.id
    assert "duplicate_of" not in dup_res.text

    # Paginated & assignment_status-filtered rejected-missing endpoint.
    gap_res = client.get(
        "/api/v1/admin/evidence/rejected-missing",
        headers=_headers(admin),
        params={"assignment_status": "IN_PROGRESS", "limit": 2, "offset": 0},
    )
    assert gap_res.status_code == 200
    gap_d = gap_res.json()["data"]
    assert gap_d["limit"] == 2
    assert len(gap_d["items"]) <= 2
    assert gap_d["total"] >= 1
    c0 = next((x for x in gap_d["items"] if x["criterion_id"] == crit_ids[0]), None)
    if c0 is not None:
        assert c0["rejected_count"] == 1
        assert c0["latest_rejection_comment"] == "Dark lighting"

    # Seeded retention defaults exist for VIDEO, PHOTO, AUDIO, DOC.
    ret_get = client.get("/api/v1/admin/evidence/retention", headers=_headers(admin))
    assert ret_get.status_code == 200
    ret_items = {r["evidence_type"]: r for r in ret_get.json()["data"]}
    assert set(ret_items.keys()) == {"VIDEO", "PHOTO", "AUDIO", "DOC"}

    # Bounds and required reason checks on PUT /admin/evidence/retention.
    assert (
        client.put(
            "/api/v1/admin/evidence/retention",
            headers=_headers(admin),
            json={
                "items": [{"evidence_type": "VIDEO", "retention_days": 5}],
                "reason": "Too short",
            },
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/v1/admin/evidence/retention",
            headers=_headers(admin),
            json={
                "items": [{"evidence_type": "VIDEO", "retention_days": 730}],
                "reason": "  ",
            },
        ).status_code
        == 422
    )

    ret_put = client.put(
        "/api/v1/admin/evidence/retention",
        headers=_headers(admin),
        json={
            "items": [
                {
                    "evidence_type": "VIDEO",
                    "retention_days": 1095,
                    "notes": "Aligned with state board circular 2026-Q4",
                }
            ],
            "reason": "Annual compliance review update",
        },
    )
    assert ret_put.status_code == 200
    updated_video = db_session.scalar(
        select(EvidenceRetentionSetting).where(EvidenceRetentionSetting.evidence_type == "VIDEO")
    )
    assert updated_video is not None and updated_video.retention_days == 1095

    ret_audit = db_session.scalar(
        select(AuditLog)
        .where(AuditLog.action == "EVIDENCE_RETENTION_POLICY_UPDATED")
        .order_by(AuditLog.id.desc())
        .limit(1)
    )
    assert ret_audit is not None
    assert (ret_audit.new_value or {}).get("reason") == "Annual compliance review update"
