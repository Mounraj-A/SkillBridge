import hashlib
import io
import math
import socket
import subprocess
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.core.storage import get_object_storage
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask, Notification
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.events import publish_evidence_status_event
from app.modules.evidence.models import Evidence, EvidenceAccessLog
from app.modules.evidence.scanner import (
    ClamdScanner,
    ScannerTechnicalError,
    ScannerUnreachableError,
    ScanResult,
    parse_clamd_reply,
)
from app.modules.qualifications.models import Qualification, QualificationVersion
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


class _CleanScanner:
    def scan_file(self, file_path: str) -> ScanResult:
        return ScanResult(status="CLEAN")


class _InfectedScanner:
    def scan_file(self, file_path: str) -> ScanResult:
        return ScanResult(status="INFECTED", signature="Eicar-Test-Signature")


class _UnreachableScanner:
    def scan_file(self, file_path: str) -> ScanResult:
        raise ScannerUnreachableError("Simulated clamd offline")


class _FailingScanner:
    def scan_file(self, file_path: str) -> ScanResult:
        raise ScannerTechnicalError("Simulated clamd INSTREAM limit exceeded")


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
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p14"}


def _seed_tailoring(db: Session) -> tuple[Qualification, QualificationVersion]:
    seed_illustrative_qualification(db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder)
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    return qual, qual.versions[0]


def _setup_assignment_context(
    db: Session,
    *,
    mobile_suffix: str,
) -> tuple[User, User, User, AssessmentAssignment, int]:
    admin = _create_user(db, name="Admin", role="ADMIN", mobile=f"980{mobile_suffix}1")
    a_user = _create_user(
        db, name="Meera Assessor", role="ASSESSOR", mobile=f"980{mobile_suffix}2"
    )
    w_user = _create_user(db, name="Lakshmi Worker", role="WORKER", mobile=f"980{mobile_suffix}3")
    qual, ver = _seed_tailoring(db)

    a_prof = AssessorProfile(user_id=a_user.id, trade_specialisations=["Tailoring"], active=True)
    w_prof = WorkerProfile(user_id=w_user.id, trade="Tailoring", preferred_language="ta")
    db.add_all([a_prof, w_prof])
    db.commit()
    db.add(Consent(user_id=w_user.id, consent_type="MEDIA", version="1.0", granted=True))
    db.commit()

    now = datetime.now(UTC)
    assignment = AssessmentAssignment(
        worker_id=w_prof.id,
        assessor_id=a_prof.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        scheduled_at=now,
        duration_minutes=90,
        status="IN_PROGRESS",
        started_at=now,
        created_by=admin.id,
    )
    db.add(assignment)
    db.flush()

    from sqlalchemy import select as sa_select

    from app.modules.qualifications.models import QualificationNOS

    nos_list = list(
        db.scalars(
            sa_select(QualificationNOS)
            .where(QualificationNOS.version_id == ver.id)
            .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
        ).all()
    )
    crit_id = 0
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
        if crit_id == 0 and nos.criteria:
            crit_id = sorted(nos.criteria, key=lambda cr: (cr.sort_order, cr.id))[0].id
    db.commit()
    db.refresh(assignment)
    return admin, a_user, w_user, assignment, crit_id


def _upload_evidence_bytes(
    client: TestClient,
    *,
    headers: dict[str, str],
    assignment_id: int,
    criterion_id: int,
    evidence_type: str,
    filename: str,
    mime: str,
    content: bytes,
) -> int:
    chunk_size = 256 * 1024
    total_parts = math.ceil(len(content) / chunk_size)
    sha = hashlib.sha256(content).hexdigest()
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
            "device_id": "pytest-p14-cam",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
        },
    )
    assert init_res.status_code == 201, init_res.text
    sid = init_res.json()["data"]["session"]["session_id"]
    for idx in range(total_parts):
        part = content[idx * chunk_size : (idx + 1) * chunk_size]
        p_res = client.put(
            f"/api/v1/evidence/uploads/{sid}/parts/{idx + 1}", headers=headers, content=part
        )
        assert p_res.status_code == 200, p_res.text
    comp_res = client.post(f"/api/v1/evidence/uploads/{sid}/complete", headers=headers)
    assert comp_res.status_code == 200, comp_res.text
    return int(comp_res.json()["data"]["evidence"]["id"])


def _gen_ffmpeg_mp4(
    tmp_path: Path,
    name: str,
    *,
    duration: float = 3.2,
    with_audio: bool = True,
    dark: bool = False,
    size: str = "320x240",
) -> bytes:
    out_file = tmp_path / name
    v_input = (
        f"color=c=black:size={size}:rate=15:duration={duration}"
        if dark
        else f"testsrc2=size={size}:rate=15:duration={duration}"
    )
    cmd = ["ffmpeg", "-y", "-nostdin", "-f", "lavfi", "-i", v_input]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"])
    cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
    if with_audio:
        cmd.extend(["-c:a", "aac", "-shortest"])
    else:
        cmd.append("-an")
    cmd.extend(["-metadata", f"comment={name}", "-movflags", "+faststart", str(out_file)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"ffmpeg fixture failed: {proc.stderr}"
    return out_file.read_bytes()


def test_video_pipeline_derivatives_thumbnails_watermark_and_variant_urls(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )
    monkeypatch.setattr(settings, "EVIDENCE_WATERMARK_ENABLED", True)

    admin, a_user, w_user, assn, crit_id = _setup_assignment_context(
        db_session, mobile_suffix="00010"
    )
    vid_bytes = _gen_ffmpeg_mp4(tmp_path, "valid_audio.mp4", duration=3.5, with_audio=True)

    ev_id = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="practical_clip.mp4",
        mime="video/mp4",
        content=vid_bytes,
    )

    storage = get_object_storage()
    res = media_tasks.run_process_evidence_task(
        ev_id, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert res["status"] == "PENDING_VERIFICATION"

    db_session.expire_all()
    ev = db_session.get(Evidence, ev_id)
    assert ev is not None
    assert ev.status == "PENDING_VERIFICATION"
    assert ev.scan_status == "CLEAN"
    assert ev.playback_key == f"derivatives/{ev_id}/playback.mp4"
    assert ev.thumbnail_keys is not None and len(ev.thumbnail_keys) == 3
    assert ev.probe is not None and ev.probe["has_audio"] is True
    assert ev.processing_log is not None and len(ev.processing_log) >= 4
    assert ev.processed_at is not None

    # Original stored object must remain byte-identical after watermarking + transcoding.
    assert ev.storage_key is not None
    assert storage.download_bytes(ev.storage_key) == vid_bytes
    playback_bytes = storage.download_bytes(ev.playback_key)
    assert playback_bytes != vid_bytes
    assert storage.download_bytes(ev.thumbnail_keys[0]).startswith(b"\xff\xd8\xff")

    # Playback, thumbnail, and original URL variants + access/audit checks + no URL leaked in logs.
    pb_res = client.get(
        f"/api/v1/evidence/{ev_id}/stream-url?variant=playback", headers=_headers(a_user)
    )
    assert pb_res.status_code == 200
    assert pb_res.json()["data"]["mime"] == "video/mp4"
    assert pb_res.json()["data"]["disposition"] == "inline"

    th_res = client.get(
        f"/api/v1/evidence/{ev_id}/stream-url?variant=thumbnail&index=2",
        headers=_headers(a_user),
    )
    assert th_res.status_code == 200
    assert th_res.json()["data"]["mime"] == "image/jpeg"

    orig_res = client.get(
        f"/api/v1/evidence/{ev_id}/stream-url?variant=original", headers=_headers(a_user)
    )
    assert orig_res.status_code == 200
    orig_url = orig_res.json()["data"]["url"]

    # Workers get 403 on all stream variants.
    assert (
        client.get(
            f"/api/v1/evidence/{ev_id}/stream-url?variant=original", headers=_headers(w_user)
        ).status_code
        == 403
    )

    # Access logs + audit logs must record variant/action and NEVER store signed URLs.
    logs = db_session.scalars(
        select(EvidenceAccessLog).where(EvidenceAccessLog.evidence_id == ev_id)
    ).all()
    actions = {entry.action for entry in logs}
    assert {"STREAM_URL_ISSUED", "THUMBNAIL_URL_ISSUED", "ORIGINAL_URL_ISSUED"}.issubset(actions)

    audits = db_session.scalars(select(AuditLog)).all()
    for a_row in audits:
        assert orig_url not in str(a_row.new_value or "")
        assert "X-Amz-Signature" not in str(a_row.new_value or "")


def test_corrupt_truncated_text_spoof_and_over_limit_fail_with_completeness_ignored(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )

    admin, a_user, _, assn, crit_id = _setup_assignment_context(db_session, mobile_suffix="00020")
    storage = get_object_storage()

    # 1. Corrupt/truncated MP4 passes upload /complete magic-number header check, fails ffprobe.
    valid_bytes = _gen_ffmpeg_mp4(tmp_path, "to_truncate.mp4", duration=3.0)
    truncated_bytes = valid_bytes[:200] + b"\x00" * 1024
    ev_trunc = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="truncated.mp4",
        mime="video/mp4",
        content=truncated_bytes,
    )
    res_trunc = media_tasks.run_process_evidence_task(
        ev_trunc, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert res_trunc["status"] == "UPLOAD_FAILED"
    assert res_trunc["reason"] == "UNREADABLE_MEDIA"

    # 2. Text file tampered directly in storage after upload -> fails magic validation in worker.
    txt_ev = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="spoofed.mp4",
        mime="video/mp4",
        content=valid_bytes[:4096],
    )
    ev_row = db_session.get(Evidence, txt_ev)
    assert ev_row is not None and ev_row.storage_key is not None
    # Tamper MinIO bytes to plain text matching size -> worker step A catches MAGIC_MISMATCH!
    tampered = b"plain text masquerading as video!" + (b"x" * (4096 - 33))
    storage._client.put_object(
        Bucket=storage.bucket, Key=ev_row.storage_key, Body=tampered, ContentType="video/mp4"
    )
    res_txt = media_tasks.run_process_evidence_task(
        txt_ev, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert res_txt["status"] == "UPLOAD_FAILED"
    assert res_txt["reason"] == "MAGIC_MISMATCH"

    # 3. Over-limit video (resolution > configured max) fails with OVER_LIMIT -> UPLOAD_FAILED.
    monkeypatch.setattr(settings, "MEDIA_MAX_VIDEO_WIDTH", 120)
    ev_limit = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="big_res.mp4",
        mime="video/mp4",
        content=valid_bytes,
    )
    res_limit = media_tasks.run_process_evidence_task(
        ev_limit, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert res_limit["status"] == "UPLOAD_FAILED"
    assert res_limit["reason"] == "OVER_LIMIT"

    # 4. Simulate one PROCESSING_FAILED item and verify completeness ignores BOTH failure statuses.
    ev_pf = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="tech_fail.mp4",
        mime="video/mp4",
        content=_gen_ffmpeg_mp4(tmp_path, "tech.mp4", duration=3.1),
    )
    media_tasks.run_process_evidence_task(
        ev_pf, db=db_session, storage=storage, scanner=_FailingScanner()
    )
    db_session.expire_all()
    assert db_session.get(Evidence, ev_pf).status == "PROCESSING_FAILED"

    meter = client.get(
        f"/api/v1/assessments/{assn.id}/evidence-completeness", headers=_headers(a_user)
    )
    assert meter.status_code == 200
    assert meter.json()["data"]["criteria_with_evidence"] == 0


def test_malware_quarantine_admin_notification_and_scanner_fail_closed(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )

    admin, a_user, _, assn, crit_id = _setup_assignment_context(db_session, mobile_suffix="00030")
    storage = get_object_storage()

    # Check clamd reply parser rejects errors / size limits strictly (never treated as clean).
    with pytest.raises(ScannerTechnicalError):
        parse_clamd_reply("stream: INSTREAM size limit exceeded. ERROR")
    with pytest.raises(ScannerTechnicalError):
        parse_clamd_reply("")
    assert parse_clamd_reply("stream: OK").status == "CLEAN"
    assert parse_clamd_reply("stream: Eicar-Signature FOUND").status == "INFECTED"

    # Infected upload -> quarantine move, original deleted, admin notified (id only, no filename).
    clip = _gen_ffmpeg_mp4(tmp_path, "secret_malware_name.mp4", duration=3.1)
    ev_inf = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="secret_malware_name.mp4",
        mime="video/mp4",
        content=clip,
    )
    orig_key = db_session.get(Evidence, ev_inf).storage_key
    assert orig_key is not None

    inf_res = media_tasks.run_process_evidence_task(
        ev_inf, db=db_session, storage=storage, scanner=_InfectedScanner()
    )
    assert inf_res["status"] == "UPLOAD_FAILED"
    assert inf_res["reason"] == "MALWARE_DETECTED"

    db_session.expire_all()
    ev_row = db_session.get(Evidence, ev_inf)
    assert ev_row is not None and ev_row.scan_status == "INFECTED"
    assert ev_row.storage_key is None
    assert storage.object_exists(orig_key) is False

    # Quarantine lifecycle rule is also configured alongside staging rule.
    lc = storage._client.get_bucket_lifecycle_configuration(Bucket=storage.bucket)
    prefixes = {r.get("Filter", {}).get("Prefix") for r in lc.get("Rules", [])}
    assert settings.EVIDENCE_QUARANTINE_PREFIX in prefixes

    # Admin notification references ONLY evidence id (no filename).
    notif = db_session.scalar(
        select(Notification).where(
            Notification.user_id == admin.id,
            Notification.notification_type == "EVIDENCE_MALWARE_QUARANTINED",
        )
    )
    assert notif is not None
    assert str(ev_inf) in notif.body
    assert "secret_malware_name" not in notif.body

    # Quarantined item can NEVER be signed for original or playback.
    assert (
        client.get(
            f"/api/v1/evidence/{ev_inf}/stream-url?variant=original", headers=_headers(admin)
        ).status_code
        == 409
    )

    # ClamAV unreachable: fails closed in production even if CLAMAV_DEV_ALLOW_SKIP=True.
    clip2 = _gen_ffmpeg_mp4(tmp_path, "clam_down.mp4", duration=3.1)
    ev_down = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="clam_down.mp4",
        mime="video/mp4",
        content=clip2,
    )
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "CLAMAV_DEV_ALLOW_SKIP", True)
    prod_res = media_tasks.run_process_evidence_task(
        ev_down, db=db_session, storage=storage, scanner=_UnreachableScanner()
    )
    assert prod_res["status"] == "PROCESSING_FAILED"
    assert prod_res["reason"] == "CLAMAV_UNREACHABLE"

    # In development with CLAMAV_DEV_ALLOW_SKIP=True, skips with SKIPPED_DEV (not CLEAN).
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "CLAMAV_DEV_ALLOW_SKIP", True)
    dev_res = media_tasks.run_process_evidence_task(
        ev_down, db=db_session, storage=storage, scanner=_UnreachableScanner()
    )
    assert dev_res["status"] == "PENDING_VERIFICATION"
    db_session.expire_all()
    ev_down_row = db_session.get(Evidence, ev_down)
    assert ev_down_row is not None and ev_down_row.scan_status == "SKIPPED_DEV"
    assert ev_down_row.flags.get("scan_skipped_dev") is True


def test_quality_flags_advisory_photo_exif_strip_bomb_and_doc_attachment(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )
    monkeypatch.setattr(settings, "MEDIA_ENABLE_QUALITY_CHECK", True)

    _, a_user, _, assn, crit_id = _setup_assignment_context(db_session, mobile_suffix="00040")
    storage = get_object_storage()

    # 1. Dark/silent/<3s clip gets advisory quality_flags but STILL reaches PENDING_VERIFICATION.
    dark_silent = _gen_ffmpeg_mp4(
        tmp_path, "dark_silent.mp4", duration=2.0, with_audio=False, dark=True
    )
    ev_dark = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="dark_silent.mp4",
        mime="video/mp4",
        content=dark_silent,
    )
    q_res = media_tasks.run_process_evidence_task(
        ev_dark, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert q_res["status"] == "PENDING_VERIFICATION"
    assert {"VERY_SHORT", "NO_AUDIO", "TOO_DARK"}.issubset(set(q_res["quality_flags"]))
    db_session.expire_all()
    assert db_session.get(Evidence, ev_dark).status == "PENDING_VERIFICATION"

    # 2. JPEG photo with EXIF GPSInfo & Orientation=6 -> rotated, EXIF stripped on derivative.
    buf = io.BytesIO()
    img = Image.new("RGB", (400, 200), color=(20, 120, 200))
    exif = Image.Exif()
    exif[274] = 6  # Orientation 90 CW
    exif[34853] = {1: "N", 2: (11.0, 0.0, 0.0)}  # GPSInfo
    img.save(buf, format="JPEG", exif=exif.tobytes())
    photo_bytes = buf.getvalue()

    ev_photo = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="PHOTO",
        filename="garment.jpg",
        mime="image/jpeg",
        content=photo_bytes,
    )
    p_res = media_tasks.run_process_evidence_task(
        ev_photo, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert p_res["status"] == "PENDING_VERIFICATION"
    db_session.expire_all()
    photo_row = db_session.get(Evidence, ev_photo)
    assert photo_row is not None and photo_row.playback_key is not None
    deriv_img = Image.open(io.BytesIO(storage.download_bytes(photo_row.playback_key)))
    # Orientation 6 rotates 400x200 into 200x400 and all EXIF/GPS tags are stripped.
    assert deriv_img.size == (200, 400)
    assert len(deriv_img.getexif()) == 0
    assert photo_row.probe is not None and photo_row.probe["exif_stripped"] is True

    # 3. Oversized-pixel image rejected by decompression-bomb limit -> UPLOAD_FAILED.
    bomb_buf = io.BytesIO()
    Image.new("RGB", (800, 800), color=(10, 20, 30)).save(bomb_buf, format="PNG")
    monkeypatch.setattr(settings, "MEDIA_MAX_PHOTO_PIXELS", 200_000)
    ev_bomb = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="PHOTO",
        filename="bomb.png",
        mime="image/png",
        content=bomb_buf.getvalue(),
    )
    b_res = media_tasks.run_process_evidence_task(
        ev_bomb, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert b_res["status"] == "UPLOAD_FAILED"
    assert b_res["reason"] == "OVER_LIMIT"

    # 4. DOC original served with forced attachment disposition & fixed MIME type.
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    ev_doc = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="DOC",
        filename="cert.pdf",
        mime="application/pdf",
        content=pdf_bytes,
    )
    d_res = media_tasks.run_process_evidence_task(
        ev_doc, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert d_res["status"] == "PENDING_VERIFICATION"
    doc_url_res = client.get(
        f"/api/v1/evidence/{ev_doc}/stream-url?variant=original", headers=_headers(a_user)
    )
    assert doc_url_res.status_code == 200
    assert doc_url_res.json()["data"]["disposition"] == "attachment"
    assert doc_url_res.json()["data"]["mime"] == "application/pdf"


def test_retries_stale_token_fencing_sweeper_and_admin_reprocess(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )

    admin, a_user, w_user, assn, crit_id = _setup_assignment_context(
        db_session, mobile_suffix="00050"
    )
    storage = get_object_storage()
    clip = _gen_ffmpeg_mp4(tmp_path, "retry.mp4", duration=3.0)

    ev_id = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="retry.mp4",
        mime="video/mp4",
        content=clip,
    )

    # Exhaust attempts up to MEDIA_MAX_PROCESSING_ATTEMPTS -> PROCESSING_FAILED.
    monkeypatch.setattr(settings, "MEDIA_MAX_PROCESSING_ATTEMPTS", 2)
    r1 = media_tasks.run_process_evidence_task(
        ev_id, db=db_session, storage=storage, scanner=_FailingScanner()
    )
    assert r1["status"] == "PROCESSING_FAILED"
    r2 = media_tasks.run_process_evidence_task(
        ev_id, db=db_session, storage=storage, scanner=_FailingScanner()
    )
    assert r2["status"] == "PROCESSING_FAILED"

    # Admin processing-failures list works (ASSESSOR gets 403).
    fail_forb = client.get(
        "/api/v1/admin/evidence/processing-failures", headers=_headers(a_user)
    )
    assert fail_forb.status_code == 403
    fail_list = client.get(
        "/api/v1/admin/evidence/processing-failures", headers=_headers(admin)
    )
    assert fail_list.status_code == 200
    assert any(item["evidence_id"] == ev_id for item in fail_list.json()["data"])

    # Stale token attempt must NOT overwrite newer attempt's state or derivatives.
    reproc = client.post(
        f"/api/v1/admin/evidence/{ev_id}/reprocess", headers=_headers(admin)
    )
    assert reproc.status_code == 200
    db_session.expire_all()
    ev_reproc = db_session.get(Evidence, ev_id)
    assert ev_reproc is not None and ev_reproc.status == "PROCESSING"
    current_token = str(ev_reproc.processing_token)

    stale_res = media_tasks.run_process_evidence_task(
        ev_id,
        expected_token=str(uuid.uuid4()),
        db=db_session,
        storage=storage,
        scanner=_CleanScanner(),
    )
    assert stale_res["status"] == "ALREADY_PROCESSING"

    # Correct token finishes cleanly; running a second time is an idempotent skip.
    ok_res = media_tasks.run_process_evidence_task(
        ev_id,
        expected_token=current_token,
        db=db_session,
        storage=storage,
        scanner=_CleanScanner(),
    )
    assert ok_res["status"] == "PENDING_VERIFICATION"

    dup_res = media_tasks.run_process_evidence_task(
        ev_id, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert dup_res.get("idempotent_skip") is True

    # Reprocess must reject UPLOAD_FAILED items cleanly (409).
    ev_row = db_session.get(Evidence, ev_id)
    assert ev_row is not None
    ev_row.status = "UPLOAD_FAILED"
    db_session.commit()
    reproc_fail = client.post(
        f"/api/v1/admin/evidence/{ev_id}/reprocess", headers=_headers(admin)
    )
    assert reproc_fail.status_code == 409

    # Sweeper: stuck PROCESSING item (> threshold) is recovered and re-queued; stuck UPLOADED too.
    ev_stuck = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="stuck.mp4",
        mime="video/mp4",
        content=_gen_ffmpeg_mp4(tmp_path, "stuck.mp4", duration=3.0),
    )
    ev_stuck_row = db_session.get(Evidence, ev_stuck)
    assert ev_stuck_row is not None
    ev_stuck_row.status = "PROCESSING"
    ev_stuck_row.processing_attempts = 1
    ev_stuck_row.processing_started_at = datetime.now(UTC) - timedelta(seconds=3600)
    db_session.commit()

    swept = media_tasks.run_sweep_stuck_processing_evidence(
        db=db_session, dispatch_enqueue=False
    )
    assert swept["requeued_processing"] == 1
    db_session.expire_all()
    assert db_session.get(Evidence, ev_stuck).status == "UPLOADED"

    # Also test sweeper recovering item stuck in UPLOADED (lost enqueue after commit).
    ev_lost = _upload_evidence_bytes(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        evidence_type="VIDEO",
        filename="lost.mp4",
        mime="video/mp4",
        content=_gen_ffmpeg_mp4(tmp_path, "lost.mp4", duration=3.0),
    )
    ev_lost_row = db_session.get(Evidence, ev_lost)
    assert ev_lost_row is not None
    ev_lost_row.created_at = datetime.now(UTC) - timedelta(seconds=600)
    if ev_lost_row.upload_session is not None:
        ev_lost_row.upload_session.updated_at = datetime.now(UTC) - timedelta(seconds=600)
    db_session.commit()

    swept2 = media_tasks.run_sweep_stuck_processing_evidence(
        db=db_session, dispatch_enqueue=False
    )
    assert swept2["requeued_uploaded"] == 1
    db_session.expire_all()
    assert db_session.get(Evidence, ev_lost).processing_attempts == 1


def test_sse_single_use_ticket_isolation_and_concurrent_cap(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin, a1, w_user, assn1, _ = _setup_assignment_context(db_session, mobile_suffix="00060")
    a2 = _create_user(db_session, name="Assessor Two", role="ASSESSOR", mobile="980000699")
    a2_prof = AssessorProfile(user_id=a2.id, trade_specialisations=["Tailoring"], active=True)
    db_session.add(a2_prof)
    db_session.commit()

    # Worker gets 403 issuing SSE tickets.
    assert (
        client.post("/api/v1/evidence/events/ticket", headers=_headers(w_user)).status_code == 403
    )

    # Missing/bogus ticket gets 401.
    assert client.get("/api/v1/evidence/events?ticket=invalid_ticket_value").status_code == 401

    # Single-use ticket check & assessor filtering.
    t_res = client.post("/api/v1/evidence/events/ticket", headers=_headers(a1))
    assert t_res.status_code == 200
    ticket = t_res.json()["data"]["ticket"]

    monkeypatch.setattr(settings, "SSE_MAX_DURATION_SECONDS", 1.5)
    monkeypatch.setattr(settings, "SSE_HEARTBEAT_SECONDS", 0.4)

    def _emit_two_events() -> None:
        # Event for Assessor 2 must NOT be delivered to Assessor 1's stream.
        publish_evidence_status_event(
            evidence_id=999,
            assignment_id=888,
            assessor_id=a2_prof.id,
            status="PENDING_VERIFICATION",
        )
        # Event for Assessor 1 MUST be delivered without PII.
        publish_evidence_status_event(
            evidence_id=777,
            assignment_id=assn1.id,
            assessor_id=assn1.assessor_id,
            status="PENDING_VERIFICATION",
        )

    timer = threading.Timer(0.25, _emit_two_events)
    timer.start()
    try:
        with client.stream("GET", f"/api/v1/evidence/events?ticket={ticket}") as stream_resp:
            assert stream_resp.status_code == 200
            assert "no-cache" in stream_resp.headers.get("cache-control", "")
            assert stream_resp.headers.get("x-accel-buffering") == "no"
            body = "".join(stream_resp.iter_text())
            assert "event: connected" in body
            assert '"evidence_id": 777' in body
            assert '"evidence_id": 999' not in body
            assert "assessor_id" not in body
            assert "event: reconnect" in body
    finally:
        timer.cancel()

    # Second GET with the SAME ticket must fail with 401 (single-use GETDEL verified!).
    assert client.get(f"/api/v1/evidence/events?ticket={ticket}").status_code == 401

    # Concurrent stream cap check (429 when SSE_MAX_STREAMS_PER_USER=0).
    t2_res = client.post("/api/v1/evidence/events/ticket", headers=_headers(a1))
    t2 = t2_res.json()["data"]["ticket"]
    monkeypatch.setattr(settings, "SSE_MAX_STREAMS_PER_USER", 0)
    assert client.get(f"/api/v1/evidence/events?ticket={t2}").status_code == 429


def _clamd_is_reachable() -> bool:
    try:
        with socket.create_connection((settings.CLAMAV_HOST, settings.CLAMAV_PORT), timeout=1.0):
            return True
    except OSError:
        return False


@pytest.mark.skipif(
    not _clamd_is_reachable(),
    reason="clamd service not ready on CLAMAV_HOST:CLAMAV_PORT in this environment",
)
def test_optional_live_clamd_eicar_integration(tmp_path: Path) -> None:
    eicar = (
        b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR"
        b"-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    )
    eicar_file = tmp_path / "eicar.txt"
    eicar_file.write_bytes(eicar)
    scanner = ClamdScanner(host=settings.CLAMAV_HOST, port=settings.CLAMAV_PORT, timeout_seconds=15)
    result = scanner.scan_file(str(eicar_file))
    assert result.status == "INFECTED"
