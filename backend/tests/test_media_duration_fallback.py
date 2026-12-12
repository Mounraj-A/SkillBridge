import hashlib
import json
import math
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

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
from app.modules.auth.repository import AuthRepository
from app.modules.evidence import media_processor
from app.modules.evidence.media_processor import MediaTechnicalError, probe_media_file
from app.modules.evidence.models import Evidence
from app.modules.evidence.scanner import ScanResult
from app.modules.qualifications.models import QualificationNOS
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


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p14b"}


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


def _setup_context(db: Session, *, suffix: str) -> tuple[User, User, AssessmentAssignment, int]:
    admin = _create_user(db, name=f"Admin {suffix}", role="ADMIN", mobile=f"920000{suffix}1")
    a_user = _create_user(
        db, name=f"Assessor {suffix}", role="ASSESSOR", mobile=f"920000{suffix}2"
    )
    assessor = AssessorProfile(
        user_id=a_user.id,
        region="Coimbatore",
        trade_specialisations=["Tailoring"],
        active=True,
    )
    db.add(assessor)

    w_user = _create_user(db, name=f"Worker {suffix}", role="WORKER", mobile=f"920000{suffix}3")
    worker = WorkerProfile(user_id=w_user.id, trade="Tailoring", years_experience=5)
    db.add(worker)
    db.flush()
    db.add(Consent(user_id=w_user.id, consent_type="MEDIA", version="1.0", granted=True))
    db.commit()
    db.refresh(assessor)
    db.refresh(worker)

    seed_illustrative_qualification(db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder)
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    ver = qual.versions[0]

    now = datetime.now(UTC)
    assn = AssessmentAssignment(
        worker_id=worker.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        scheduled_at=now,
        duration_minutes=90,
        status="IN_PROGRESS",
        started_at=now,
        created_by=admin.id,
    )
    db.add(assn)
    db.flush()

    nos_list = list(
        db.scalars(
            select(QualificationNOS)
            .where(QualificationNOS.version_id == ver.id)
            .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
        ).all()
    )
    crit_id = 0
    for idx, nos in enumerate(nos_list, start=1):
        db.add(
            AssessmentTask(
                assignment_id=assn.id,
                nos_id=nos.id,
                nos_code=nos.nos_code,
                title=nos.title,
                sort_order=idx,
            )
        )
        if crit_id == 0 and nos.criteria:
            crit_id = sorted(nos.criteria, key=lambda cr: (cr.sort_order, cr.id))[0].id
    db.commit()
    db.refresh(assn)
    return admin, a_user, assn, crit_id


def _upload_video_with_hint(
    client: TestClient,
    *,
    headers: dict[str, str],
    assignment_id: int,
    criterion_id: int,
    filename: str,
    mime: str,
    content: bytes,
    duration_sec_hint: int | None = None,
) -> int:
    chunk_size = max(256 * 1024, len(content))
    total_parts = math.ceil(len(content) / chunk_size)
    sha = hashlib.sha256(content).hexdigest()
    init_res = client.post(
        "/api/v1/evidence/uploads",
        headers=headers,
        json={
            "assignment_id": assignment_id,
            "criterion_id": criterion_id,
            "type": "VIDEO",
            "filename": filename,
            "mime": mime,
            "size_bytes": len(content),
            "sha256": sha,
            "chunk_size": chunk_size,
            "total_parts": total_parts,
            "device_id": "pytest-p14b",
            "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
            **({"duration_sec": duration_sec_hint} if duration_sec_hint is not None else {}),
        },
    )
    assert init_res.status_code == 201, init_res.text
    sid = init_res.json()["data"]["session"]["session_id"]
    for idx in range(total_parts):
        part = content[idx * chunk_size : (idx + 1) * chunk_size]
        p_res = client.put(
            f"/api/v1/evidence/uploads/{sid}/parts/{idx + 1}",
            headers=headers,
            content=part,
        )
        assert p_res.status_code == 200, p_res.text
    comp_res = client.post(f"/api/v1/evidence/uploads/{sid}/complete", headers=headers)
    assert comp_res.status_code == 200, comp_res.text
    return int(comp_res.json()["data"]["evidence"]["id"])


def _gen_piped_headerless_webm(*, duration: float = 3.0) -> bytes:
    """Write a WebM through non-seekable pipe:1 so its container header omits duration."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=320x240:rate=15:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:v",
            "libvpx",
            "-b:v",
            "250k",
            "-c:a",
            "libopus",
            "-f",
            "webm",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    return proc.stdout


def _gen_standard_mp4(tmp_path: Path, *, duration: float = 2.5) -> bytes:
    out_file = tmp_path / "header_mp4.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=320x240:rate=15:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(out_file),
        ],
        capture_output=True,
        check=True,
    )
    return out_file.read_bytes()


def test_headerless_webm_pipeline_computes_duration_transcodes_and_flags_client_mismatch(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )

    webm_bytes = _gen_piped_headerless_webm(duration=3.0)
    webm_sha = hashlib.sha256(webm_bytes).hexdigest()
    tmp_webm = tmp_path / "no_header_dur.webm"
    tmp_webm.write_bytes(webm_bytes)

    # Confirm the fixture truly lacks duration in container/stream headers.
    raw_hdr = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(tmp_webm)],
        capture_output=True,
        text=True,
        check=True,
    )
    hdr_json = json.loads(raw_hdr.stdout)
    assert hdr_json["format"].get("duration") is None
    assert all(s.get("duration") is None for s in hdr_json["streams"])

    _, a_user, assn, crit_id = _setup_context(db_session, suffix="9001")
    storage = get_object_storage()

    # Upload with a bogus client hint duration_sec=90 -> must be flagged & never trusted as truth.
    ev_id = _upload_video_with_hint(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        filename="mobile_rec.webm",
        mime="video/webm",
        content=webm_bytes,
        duration_sec_hint=90,
    )
    res = media_tasks.run_process_evidence_task(
        ev_id, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert res["status"] == "PENDING_VERIFICATION"

    ev = db_session.get(Evidence, ev_id)
    assert ev is not None and ev.probe is not None and ev.storage_key is not None
    assert ev.probe["duration_source"] == "packets"
    assert 2.7 <= float(ev.probe["duration_sec"]) <= 3.3
    assert ev.probe["client_duration_sec"] == 90
    assert ev.duration_sec == 3  # Server-computed duration overwrites bogus client hint
    assert "DURATION_MISMATCH" in (ev.quality_flags or [])
    assert any(
        step.get("step") == "probe_and_derivatives" and step.get("duration_source") == "packets"
        for step in (ev.processing_log or [])
    )

    # Original file stays byte-identical in MinIO.
    orig_downloaded = storage.download_bytes(ev.storage_key)
    assert hashlib.sha256(orig_downloaded).hexdigest() == webm_sha

    # Transcoded playback derivative is a standard faststart MP4 with header duration.
    assert ev.playback_key is not None
    pb_path = tmp_path / "playback.mp4"
    pb_path.write_bytes(storage.download_bytes(ev.playback_key))
    pb_probe = probe_media_file(str(pb_path), evidence_type="VIDEO")
    assert pb_probe.duration_source == "header"
    assert 2.7 <= pb_probe.duration_sec <= 3.3
    assert len(ev.thumbnail_keys or []) == 3


def test_decode_fallback_truncated_overlimit_timeout_and_mp4_fast_path(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.evidence.service.process_evidence.apply_async",
        lambda args, queue=None: None,
    )

    webm_bytes = _gen_piped_headerless_webm(duration=2.5)
    tmp_webm = tmp_path / "decode_fallback.webm"
    tmp_webm.write_bytes(webm_bytes)

    # 1. If packet fallback yields None, ffmpeg -f null - fallback computes duration cleanly.
    with monkeypatch.context() as mp:
        mp.setattr(media_processor, "_probe_duration_from_packets", lambda *a, **kw: None)
        dec_probe = probe_media_file(str(tmp_webm), evidence_type="VIDEO")
        assert dec_probe.duration_source == "decode"
        assert 2.2 <= dec_probe.duration_sec <= 2.8

    # 2. Normal MP4 with header duration uses duration_source="header" with ZERO fallback calls.
    mp4_bytes = _gen_standard_mp4(tmp_path, duration=2.4)
    tmp_mp4 = tmp_path / "normal.mp4"
    tmp_mp4.write_bytes(mp4_bytes)
    with monkeypatch.context() as mp:
        def _must_not_run(*args: Any, **kwargs: Any) -> float | None:
            raise AssertionError("Fallback probe must not run when header duration is present.")

        mp.setattr(media_processor, "_probe_duration_from_packets", _must_not_run)
        mp.setattr(media_processor, "_probe_duration_via_null_decode", _must_not_run)
        hdr_probe = probe_media_file(str(tmp_mp4), evidence_type="VIDEO")
        assert hdr_probe.duration_source == "header"
        assert 2.1 <= hdr_probe.duration_sec <= 2.7

    _, a_user, assn, crit_id = _setup_context(db_session, suffix="9002")
    storage = get_object_storage()

    # 3. Truncated WebM still fails with UPLOAD_FAILED (UNREADABLE_MEDIA).
    ev_trunc = _upload_video_with_hint(
        client,
        headers=_headers(a_user),
        assignment_id=assn.id,
        criterion_id=crit_id,
        filename="trunc.webm",
        mime="video/webm",
        content=webm_bytes[:512],
    )
    res_trunc = media_tasks.run_process_evidence_task(
        ev_trunc, db=db_session, storage=storage, scanner=_CleanScanner()
    )
    assert res_trunc["status"] == "UPLOAD_FAILED"
    assert res_trunc["reason"] == "UNREADABLE_MEDIA"

    # 4. Over-length headerless WebM rejected as OVER_LIMIT even if client hints duration_sec=1.
    long_webm = _gen_piped_headerless_webm(duration=6.0)
    with monkeypatch.context() as mp:
        mp.setattr(settings, "MEDIA_MAX_DURATION_SEC", 3)
        ev_over = _upload_video_with_hint(
            client,
            headers=_headers(a_user),
            assignment_id=assn.id,
            criterion_id=crit_id,
            filename="overlimit.webm",
            mime="video/webm",
            content=long_webm,
            duration_sec_hint=1,
        )
        res_over = media_tasks.run_process_evidence_task(
            ev_over, db=db_session, storage=storage, scanner=_CleanScanner()
        )
        assert res_over["status"] == "UPLOAD_FAILED"
        assert res_over["reason"] == "OVER_LIMIT"

    # 5. Fallback subprocess timeout propagates as MediaTechnicalError -> PROCESSING_FAILED.
    with monkeypatch.context() as mp:
        real_run = media_processor._run_subprocess

        def _timeout_on_packet_probe(cmd: list[str], *, timeout_seconds: int) -> Any:
            if "-count_packets" in cmd:
                raise MediaTechnicalError("SUBPROCESS_TIMEOUT", "Simulated packet probe timeout.")
            return real_run(cmd, timeout_seconds=timeout_seconds)

        mp.setattr(media_processor, "_run_subprocess", _timeout_on_packet_probe)
        with pytest.raises(MediaTechnicalError) as exc_info:
            probe_media_file(str(tmp_webm), evidence_type="VIDEO")
        assert exc_info.value.reason_code == "SUBPROCESS_TIMEOUT"

        ev_timeout = _upload_video_with_hint(
            client,
            headers=_headers(a_user),
            assignment_id=assn.id,
            criterion_id=crit_id,
            filename="timeout.webm",
            mime="video/webm",
            content=webm_bytes,
        )
        res_timeout = media_tasks.run_process_evidence_task(
            ev_timeout, db=db_session, storage=storage, scanner=_CleanScanner()
        )
        assert res_timeout["status"] == "PROCESSING_FAILED"
        assert res_timeout["reason"] == "SUBPROCESS_TIMEOUT"
