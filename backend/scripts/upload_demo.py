import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

from sqlalchemy import select

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.config import settings
from app.db.session import SessionLocal
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessors.models import AssessorProfile
from app.modules.qualifications.models import QualificationNOS, QualificationVersion
from app.modules.qualifications.repository import QualificationRepository
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile
from scripts.seed_auth import seed_dev_accounts
from scripts.seed_qualifications import seed_illustrative_qualification


def _api_call(
    method: str,
    url: str,
    *,
    token: str | None = None,
    json_body: dict[str, Any] | None = None,
    raw_bytes: bytes | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers: dict[str, str] = {"User-Agent": "SkillBridge-Upload-Demo/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)

    data: bytes | None = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw_bytes is not None:
        data = raw_bytes
        headers["Content-Type"] = "application/octet-stream"
        headers["Content-Length"] = str(len(raw_bytes))

    req = urlrequest.Request(url, data=data, headers=headers, method=method)
    try:
        with urlrequest.urlopen(req, timeout=30) as resp:
            return dict(json.loads(resp.read().decode("utf-8")))
    except urlerror.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {url} failed with HTTP {exc.code}: {body}") from exc


def _generate_sample_video(target_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "ffmpeg is not installed on PATH. Supply an MP4/MOV/WebM/3GP clip via --file."
        )
    unique_tag = uuid.uuid4().hex
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=duration=10:size=640x480:rate=24",
        "-c:v",
        "libx264",
        "-b:v",
        "500k",
        "-minrate",
        "450k",
        "-maxrate",
        "600k",
        "-bufsize",
        "250k",
        "-pix_fmt",
        "yuv420p",
        "-metadata",
        f"comment=skillbridge-demo-{unique_tag}",
        "-movflags",
        "+faststart",
        str(target_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr[-400:]}")


def _mime_for_path(path: Path) -> str:
    ext = path.suffix.lower()
    mapping = {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".3gp": "video/3gpp",
    }
    return mapping.get(ext, "video/mp4")


def _compute_file_sha256(path: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while True:
            buf = fh.read(65536)
            if not buf:
                break
            hasher.update(buf)
            total += len(buf)
    return hasher.hexdigest(), total


def _bootstrap_dev_in_progress_assignment(assessor_login: str) -> tuple[int, int]:
    """Ensure a seeded IN_PROGRESS assignment exists in development for turnkey demo runs."""
    if settings.ENVIRONMENT.strip().lower() == "production":
        raise RuntimeError("Auto-bootstrapping demo assignment is blocked in production.")

    seed_dev_accounts()

    with SessionLocal() as db:
        assessor_user = db.scalar(
            select(User).where(
                (User.email == assessor_login) | (User.mobile == assessor_login)
            )
        )
        worker_user = db.scalar(select(User).where(User.mobile == "9000000003"))
        admin_user = db.scalar(select(User).where(User.mobile == "9000000001"))
        if assessor_user is None or worker_user is None or admin_user is None:
            raise RuntimeError("Seeded users not found; run python -m scripts.seed_auth first.")

        assessor_prof = db.scalar(
            select(AssessorProfile).where(AssessorProfile.user_id == assessor_user.id)
        )
        if assessor_prof is None:
            assessor_prof = AssessorProfile(
                user_id=assessor_user.id,
                trade_specialisations=["Tailoring"],
                region="Coimbatore",
                active=True,
            )
            db.add(assessor_prof)
            db.flush()

        worker_prof = db.scalar(
            select(WorkerProfile).where(WorkerProfile.user_id == worker_user.id)
        )
        if worker_prof is None:
            worker_prof = WorkerProfile(user_id=worker_user.id, preferred_language="ta")
            db.add(worker_prof)
            db.flush()

        # Ensure MEDIA consent is granted for demo worker.
        latest_media = db.scalar(
            select(Consent)
            .where(Consent.user_id == worker_user.id, Consent.consent_type == "MEDIA")
            .order_by(Consent.created_at.desc(), Consent.id.desc())
            .limit(1)
        )
        if latest_media is None or not latest_media.granted:
            db.add(
                Consent(
                    user_id=worker_user.id,
                    consent_type="MEDIA",
                    version="1.0",
                    granted=True,
                )
            )
            db.flush()

        # Find existing open or IN_PROGRESS assignment for this assessor + worker.
        existing = db.scalar(
            select(AssessmentAssignment).where(
                AssessmentAssignment.assessor_id == assessor_prof.id,
                AssessmentAssignment.status == "IN_PROGRESS",
            )
        )
        if existing is None:
            qual_repo = QualificationRepository(db)
            qual = qual_repo.get_qualification_by_code("QP-ILLUSTRATIVE-001")
            active_ver = (
                db.scalar(
                    select(QualificationVersion).where(
                        QualificationVersion.qualification_id == qual.id,
                        QualificationVersion.is_active.is_(True),
                    )
                )
                if qual is not None
                else None
            )
            if qual is None or active_ver is None:
                seed_illustrative_qualification(
                    db=db,
                    embedder=lambda texts: [
                        [0.05] + [0.0] * (EMBEDDING_DIMENSION - 1) for _ in texts
                    ],
                )
                qual = qual_repo.get_qualification_by_code("QP-ILLUSTRATIVE-001")
                assert qual is not None
                active_ver = db.scalar(
                    select(QualificationVersion).where(
                        QualificationVersion.qualification_id == qual.id,
                        QualificationVersion.is_active.is_(True),
                    )
                )
            assert qual is not None and active_ver is not None

            open_any = AssessmentRepository(db).get_open_by_worker_and_qualification(
                worker_prof.id, qual.id
            )
            now = datetime.now(UTC)
            if open_any is not None:
                open_any.assessor_id = assessor_prof.id
                open_any.status = "IN_PROGRESS"
                open_any.started_at = open_any.started_at or now
                existing = open_any
            else:
                existing = AssessmentAssignment(
                    worker_id=worker_prof.id,
                    assessor_id=assessor_prof.id,
                    qualification_id=qual.id,
                    qualification_version_id=active_ver.id,
                    mode="OFFLINE",
                    scheduled_at=now,
                    duration_minutes=90,
                    status="IN_PROGRESS",
                    started_at=now,
                    created_by=admin_user.id,
                )
                db.add(existing)
                db.flush()

                nos_list = list(
                    db.scalars(
                        select(QualificationNOS)
                        .where(QualificationNOS.version_id == active_ver.id)
                        .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
                    ).all()
                )
                for idx, nos in enumerate(nos_list, start=1):
                    db.add(
                        AssessmentTask(
                            assignment_id=existing.id,
                            nos_id=nos.id,
                            nos_code=nos.nos_code,
                            title=nos.title,
                            sort_order=idx,
                        )
                    )
            db.commit()

        # Fetch first criterion from pinned version
        nos_row = db.scalar(
            select(QualificationNOS)
            .where(QualificationNOS.version_id == existing.qualification_version_id)
            .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
            .limit(1)
        )
        assert nos_row is not None and nos_row.criteria
        first_crit_id = sorted(nos_row.criteria, key=lambda c: (c.sort_order, c.id))[0].id
        return existing.id, first_crit_id


def run_demo(args: argparse.Namespace) -> None:
    base = args.base_url.rstrip("/")

    assignment_id: int
    criterion_id: int
    if args.assignment_id is not None and args.criterion_id is not None:
        assignment_id = args.assignment_id
        criterion_id = args.criterion_id
    else:
        print("[1/7] Resolving IN_PROGRESS demo assignment & criterion...")
        boot_assignment_id, boot_criterion_id = _bootstrap_dev_in_progress_assignment(args.login)
        assignment_id = args.assignment_id or boot_assignment_id
        criterion_id = args.criterion_id or boot_criterion_id
        print(f"      Using assignment_id={assignment_id}, criterion_id={criterion_id}.")

    print(f"[2/7] Logging in as {args.login} against {base}...")
    login_res = _api_call(
        "POST",
        f"{base}/auth/login",
        json_body={"identifier": args.login, "password": args.password},
    )
    access_token: str = login_res["data"]["access_token"]
    print("      Authenticated successfully.")

    with tempfile.TemporaryDirectory() as tmp_dir:
        if args.file:
            video_path = Path(args.file)
            if not video_path.exists():
                raise RuntimeError(f"Input file not found: {video_path}")
        else:
            video_path = Path(tmp_dir) / "sample_demo.mp4"
            print("[3/7] Generating tiny sample MP4 clip with ffmpeg...")
            _generate_sample_video(video_path)

        sha256_hex, file_size = _compute_file_sha256(video_path)
        chunk_size = args.chunk_size
        total_parts = math.ceil(file_size / chunk_size)
        mime_type = _mime_for_path(video_path)
        print(
            f"      Video ready: {video_path.name} | size={file_size} bytes | "
            f"chunk_size={chunk_size} | total_parts={total_parts} | sha256={sha256_hex[:16]}..."
        )

        print("[4/7] Initializing upload session (POST /evidence/uploads)...")
        init_res = _api_call(
            "POST",
            f"{base}/evidence/uploads",
            token=access_token,
            json_body={
                "assignment_id": assignment_id,
                "criterion_id": criterion_id,
                "type": "VIDEO",
                "filename": video_path.name,
                "mime": mime_type,
                "size_bytes": file_size,
                "sha256": sha256_hex,
                "chunk_size": chunk_size,
                "total_parts": total_parts,
                "device_id": "demo-cli-device",
                "captured_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
            },
        )
        sid = init_res["data"]["session"]["session_id"]
        evidence_id = init_res["data"]["evidence"]["id"]
        print(f"      Session created: sid={sid}, evidence_id={evidence_id}")

        with video_path.open("rb") as fh:
            chunks = [fh.read(chunk_size) for _ in range(total_parts)]

        # Step 5: Upload part 1, then simulate network drop!
        print(f"[5/7] Uploading part 1/{total_parts}, then simulating network interruption...")
        p1_sha = hashlib.sha256(chunks[0]).hexdigest()
        _api_call(
            "PUT",
            f"{base}/evidence/uploads/{sid}/parts/1",
            token=access_token,
            raw_bytes=chunks[0],
            extra_headers={"X-Part-SHA256": p1_sha},
        )
        print("      Part 1 uploaded. [SIMULATED NETWORK DROP]")

        # Step 6: Inspect status & resume remaining parts!
        status_res = _api_call("GET", f"{base}/evidence/uploads/{sid}", token=access_token)
        received = status_res["data"]["received_parts"]
        missing = status_res["data"]["missing_parts"]
        print(f"[6/7] Resuming upload after checking GET /evidence/uploads/{sid}:")
        print(f"      received_parts={received}, missing_parts={missing}")
        for part_num in missing:
            part_bytes = chunks[part_num - 1]
            part_sha = hashlib.sha256(part_bytes).hexdigest()
            _api_call(
                "PUT",
                f"{base}/evidence/uploads/{sid}/parts/{part_num}",
                token=access_token,
                raw_bytes=part_bytes,
                extra_headers={"X-Part-SHA256": part_sha},
            )
            print(
                f"      Resumed & uploaded part {part_num}/{total_parts} ({len(part_bytes)} bytes)"
            )

        # Step 7: Complete & verify stream URL + completeness
        print(f"[7/7] Completing upload (POST /evidence/uploads/{sid}/complete)...")
        comp_res = _api_call(
            "POST",
            f"{base}/evidence/uploads/{sid}/complete",
            token=access_token,
        )
        ev_status = comp_res["data"]["evidence"]["status"]
        ev_mime = comp_res["data"]["evidence"]["mime"]
        print(
            f"      Upload completed! evidence_id={evidence_id}, "
            f"status={ev_status}, mime={ev_mime}"
        )

        stream_res = _api_call(
            "GET",
            f"{base}/evidence/{evidence_id}/stream-url",
            token=access_token,
        )
        exp_s = stream_res["data"]["expires_in_seconds"]
        disp = stream_res["data"]["disposition"]
        print(f"      Issued signed stream URL (expires_in={exp_s}s, disposition={disp})")

        comp_meter = _api_call(
            "GET",
            f"{base}/assessments/{assignment_id}/evidence-completeness",
            token=access_token,
        )
        meter = comp_meter["data"]
        covered = meter["criteria_with_evidence"]
        total_c = meter["total_criteria"]
        ratio = meter["completeness_ratio"]
        print(
            f"      Evidence completeness: {covered}/{total_c} criteria covered (ratio={ratio})"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Demonstrate resumable chunked evidence upload against SkillBridge backend."
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument(
        "--file",
        default=None,
        help="Path to video clip (generated via ffmpeg if omitted).",
    )
    parser.add_argument("--login", default="assessor@skillbridge.local")
    parser.add_argument("--password", default="AssessorDevPassword!2026")
    parser.add_argument("--assignment-id", type=int, default=None)
    parser.add_argument("--criterion-id", type=int, default=None)
    parser.add_argument("--chunk-size", type=int, default=262144)
    args = parser.parse_args()
    try:
        run_demo(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
