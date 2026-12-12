"""
Advisory extended evidence integrity signals (P26 X-16).

Design invariants:
- Purely advisory: NEVER blocks uploads, processing, verification, scoring,
  gap analysis, training plans, reports, or assessment submission.
- No worker reliability scores or person-level labels.
- Shared device across workers (`N=4` distinct workers within `M=7` days by
  default) and upload-time window checks execute ONLY at upload completion
  (never retroactively rewriting earlier items).
- `DUPLICATE_HASH` NEVER references which other file or worker matched.
- Exposed ONLY to the assigned assessor, a consistency reviewer assigned to that
  assessment (for VERIFIED evidence they can already view), and ADMIN read-only
  (with `suppression.py` small-cell distinct-person & complementary suppression).
  NEVER included in worker endpoints, reports, PDFs, or notifications.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.analytics.suppression import (
    SuppressibleCell,
    apply_complementary_suppression,
    effective_small_cell_threshold,
)
from app.modules.assessments.models import AssessmentAssignment
from app.modules.evidence.models import (
    ALL_INTEGRITY_FLAG_TYPES,
    Evidence,
    EvidenceIntegrityFlag,
)

IntegrityFlagType = Literal[
    "DUPLICATE_HASH",
    "OUTSIDE_ASSESSMENT_WINDOW",
    "SHARED_DEVICE_ACROSS_WORKERS",
    "METADATA_ODDITY",
    "REPEATED_REJECTED_EVIDENCE",
]

INNOCENT_CAUSES_SUMMARY = (
    "Worth a second look: these signals can occur cleanly due to shared devices at "
    "assessment camps, device clock drift, or offline sync delays."
)

_EXPECTED_FORMATS_BY_MIME: dict[str, tuple[str, ...]] = {
    "video/mp4": ("mp4", "mov", "m4a", "3gp", "3g2", "mj2"),
    "video/quicktime": ("mov", "mp4", "m4a"),
    "video/webm": ("webm", "matroska"),
    "audio/mpeg": ("mp3",),
    "audio/mp4": ("mp4", "m4a", "mov"),
    "audio/wav": ("wav",),
    "audio/ogg": ("ogg",),
    "audio/webm": ("webm", "matroska"),
}

_FLAG_LABELS: dict[str, str] = {
    "DUPLICATE_HASH": "Matching file checksum elsewhere",
    "OUTSIDE_ASSESSMENT_WINDOW": "Capture time outside scheduled window",
    "SHARED_DEVICE_ACROSS_WORKERS": "Device ID shared across workers",
    "METADATA_ODDITY": "Media container, codec, or duration oddity",
    "REPEATED_REJECTED_EVIDENCE": "Repeated rejected items on assignment",
}


def upsert_integrity_flag(
    db: Session,
    *,
    evidence_id: int,
    assignment_id: int,
    flag_type: IntegrityFlagType,
    explanation: str,
    thresholds_json: dict[str, Any],
    details_json: dict[str, Any],
    now: datetime,
) -> EvidenceIntegrityFlag:
    """Idempotently attach an advisory integrity flag to an evidence item."""
    existing = db.scalar(
        select(EvidenceIntegrityFlag).where(
            EvidenceIntegrityFlag.evidence_id == evidence_id,
            EvidenceIntegrityFlag.flag_type == flag_type,
        )
    )
    if existing is not None:
        return existing

    row = EvidenceIntegrityFlag(
        evidence_id=evidence_id,
        assignment_id=assignment_id,
        flag_type=flag_type,
        severity="ADVISORY",
        explanation=explanation,
        thresholds_json=thresholds_json,
        details_json=details_json,
        created_at=now,
    )
    db.add(row)
    db.flush()
    return row


def evaluate_upload_completion_integrity_flags(
    db: Session,
    *,
    evidence: Evidence,
    assignment: AssessmentAssignment,
    has_cross_worker_duplicate: bool,
    now: datetime,
) -> list[EvidenceIntegrityFlag]:
    """
    Evaluate upload-completion integrity signals for ONE newly uploaded evidence item.
    Does NOT retroactively mutate earlier uploaded items.
    """
    created: list[EvidenceIntegrityFlag] = []

    # 1. Duplicate hash (strictly without identifying which other worker or file matched)
    if has_cross_worker_duplicate:
        created.append(
            upsert_integrity_flag(
                db,
                evidence_id=evidence.id,
                assignment_id=assignment.id,
                flag_type="DUPLICATE_HASH",
                explanation=(
                    "Worth a second look: an identical file checksum was seen before. "
                    "Innocent causes include re-uploading an exported clip, shared "
                    "assessment-camp hardware, or offline sync retries."
                ),
                thresholds_json={},
                details_json={"signal": "MATCHING_CHECKSUM_DETECTED"},
                now=now,
            )
        )

    # 2. Capture timestamp far outside assessment window
    anchor = assignment.scheduled_at or assignment.started_at
    if anchor is not None:
        margin_mins = max(0, int(settings.INTEGRITY_CAPTURE_WINDOW_MARGIN_MINUTES))
        before_mins = (
            max(0, int(settings.ASSESSMENT_START_WINDOW_MINUTES_BEFORE)) + margin_mins
            if assignment.scheduled_at is not None
            else margin_mins
        )
        after_mins = (
            max(1, int(assignment.duration_minutes))
            + max(0, int(settings.ASSESSMENT_START_WINDOW_MINUTES_AFTER))
            + margin_mins
        )
        win_start = anchor - timedelta(minutes=before_mins)
        win_end = anchor + timedelta(minutes=after_mins)
        cap_at = evidence.captured_at
        if cap_at.tzinfo is None:
            cap_at = cap_at.replace(tzinfo=UTC)
        if anchor.tzinfo is None:
            win_start = win_start.replace(tzinfo=UTC)
            win_end = win_end.replace(tzinfo=UTC)

        if cap_at < win_start or cap_at > win_end:
            delta_mins = (
                int((win_start - cap_at).total_seconds() // 60)
                if cap_at < win_start
                else int((cap_at - win_end).total_seconds() // 60)
            )
            direction = "BEFORE" if cap_at < win_start else "AFTER"
            created.append(
                upsert_integrity_flag(
                    db,
                    evidence_id=evidence.id,
                    assignment_id=assignment.id,
                    flag_type="OUTSIDE_ASSESSMENT_WINDOW",
                    explanation=(
                        "Worth a second look: recorded capture timestamp is outside the "
                        "assessment window. Innocent causes include device clock drift or "
                        "offline capture followed by later sync delays."
                    ),
                    thresholds_json={
                        "window_margin_minutes": margin_mins,
                        "before_window_minutes": before_mins,
                        "after_window_minutes": after_mins,
                    },
                    details_json={
                        "direction": direction,
                        "outside_by_minutes": max(1, delta_mins),
                    },
                    now=now,
                )
            )

    # 3. Same device_id across >= N distinct workers within M days (no retroactive scan)
    min_workers = max(2, int(settings.INTEGRITY_SHARED_DEVICE_MIN_WORKERS))
    window_days = max(1, int(settings.INTEGRITY_SHARED_DEVICE_WINDOW_DAYS))
    since_ts = now - timedelta(days=window_days)
    distinct_workers = int(
        db.scalar(
            select(func.count(func.distinct(Evidence.worker_id))).where(
                Evidence.device_id == evidence.device_id,
                Evidence.created_at >= since_ts,
                Evidence.status.notin_(("UPLOAD_FAILED", "SUPERSEDED")),
            )
        )
        or 0
    )
    if distinct_workers >= min_workers:
        created.append(
            upsert_integrity_flag(
                db,
                evidence_id=evidence.id,
                assignment_id=assignment.id,
                flag_type="SHARED_DEVICE_ACROSS_WORKERS",
                explanation=(
                    f"Worth a second look: the same device identifier appeared across "
                    f"{distinct_workers} workers within {window_days} days. Shared devices "
                    "at group assessment camps are a common innocent cause."
                ),
                thresholds_json={
                    "min_distinct_workers": min_workers,
                    "window_days": window_days,
                },
                details_json={
                    "distinct_worker_count": distinct_workers,
                    "window_days": window_days,
                },
                now=now,
            )
        )

    # 4. Prior repeated rejected/additional-evidence items on this assignment
    rej_threshold = max(2, int(settings.INTEGRITY_REPEATED_REJECTED_THRESHOLD))
    prior_rejected_count = int(
        db.scalar(
            select(func.count(Evidence.id)).where(
                Evidence.assignment_id == assignment.id,
                Evidence.status.in_(("REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED")),
            )
        )
        or 0
    )
    if prior_rejected_count >= rej_threshold:
        created.append(
            upsert_integrity_flag(
                db,
                evidence_id=evidence.id,
                assignment_id=assignment.id,
                flag_type="REPEATED_REJECTED_EVIDENCE",
                explanation=(
                    f"Worth a second look: this assessment has {prior_rejected_count} previously "
                    "rejected or additional-evidence items. Innocent causes include poor camp "
                    "lighting, background noise, or offline sync interruptions."
                ),
                thresholds_json={"min_rejected_items": rej_threshold},
                details_json={"rejected_or_additional_count": prior_rejected_count},
                now=now,
            )
        )

    return created


def evaluate_repeated_rejection_on_verify(
    db: Session,
    *,
    evidence: Evidence,
    now: datetime,
) -> EvidenceIntegrityFlag | None:
    """Flag current rejected item once assignment rejections reach configured threshold."""
    if evidence.status not in ("REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED"):
        return None
    rej_threshold = max(2, int(settings.INTEGRITY_REPEATED_REJECTED_THRESHOLD))
    rejected_count = int(
        db.scalar(
            select(func.count(Evidence.id)).where(
                Evidence.assignment_id == evidence.assignment_id,
                Evidence.status.in_(("REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED")),
            )
        )
        or 0
    )
    if rejected_count < rej_threshold:
        return None
    return upsert_integrity_flag(
        db,
        evidence_id=evidence.id,
        assignment_id=evidence.assignment_id,
        flag_type="REPEATED_REJECTED_EVIDENCE",
        explanation=(
            f"Worth a second look: {rejected_count} evidence items on this assessment have "
            "needed rejection or additional capture. Innocent causes include poor lighting "
            "or noisy assessment camp conditions."
        ),
        thresholds_json={"min_rejected_items": rej_threshold},
        details_json={"rejected_or_additional_count": rejected_count},
        now=now,
    )


def detect_metadata_oddities(
    *,
    evidence_type: str,
    mime: str,
    probe: dict[str, Any] | None,
    quality_flags: list[str] | None,
) -> list[str]:
    """Identify duration mismatch and missing/unexpected container or codec metadata."""
    reasons: list[str] = []
    q_flags = set(quality_flags or [])
    if "DURATION_MISMATCH" in q_flags:
        reasons.append("DURATION_MISMATCH")

    if evidence_type not in ("VIDEO", "AUDIO"):
        return reasons

    if not probe:
        reasons.append("MISSING_PROBE_METADATA")
        return reasons

    if probe.get("duration_source") not in (None, "header"):
        reasons.append("MISSING_HEADER_DURATION")

    fmt_name = str(probe.get("format_name") or "").strip().lower()
    if not fmt_name:
        reasons.append("MISSING_CONTAINER_FORMAT")
    else:
        expected = _EXPECTED_FORMATS_BY_MIME.get(mime.lower())
        if expected is not None:
            tokens = {part.strip() for part in fmt_name.split(",") if part.strip()}
            if not any(exp in tokens for exp in expected):
                reasons.append("UNEXPECTED_CONTAINER_FORMAT")

    if evidence_type == "VIDEO" and not probe.get("video_codec"):
        reasons.append("MISSING_VIDEO_CODEC")
    if evidence_type == "AUDIO" and not probe.get("audio_codec"):
        reasons.append("MISSING_AUDIO_CODEC")
    return reasons


def evaluate_probe_metadata_integrity_flag(
    db: Session,
    *,
    evidence: Evidence,
    probe: dict[str, Any] | None,
    quality_flags: list[str] | None,
    now: datetime,
) -> EvidenceIntegrityFlag | None:
    """Attach advisory METADATA_ODDITY flag when probe metadata or duration looks unusual."""
    reasons = detect_metadata_oddities(
        evidence_type=evidence.type,
        mime=evidence.mime,
        probe=probe,
        quality_flags=quality_flags,
    )
    if not reasons:
        return None

    return upsert_integrity_flag(
        db,
        evidence_id=evidence.id,
        assignment_id=evidence.assignment_id,
        flag_type="METADATA_ODDITY",
        explanation=(
            "Worth a second look: media probe metadata showed a duration discrepancy or "
            "unusual container/codec structure. Innocent causes include mobile browser "
            "re-muxing, offline clip trimming, or sync compression."
        ),
        thresholds_json={
            "duration_mismatch_abs_sec": float(settings.MEDIA_DURATION_MISMATCH_ABS_SECONDS)
        },
        details_json={
            "reasons": reasons,
            "format_name": probe.get("format_name") if probe else None,
            "duration_source": probe.get("duration_source") if probe else None,
        },
        now=now,
    )


def get_suppressed_integrity_flag_aggregates(db: Session) -> dict[str, Any]:
    """
    Admin read-only aggregate counts per integrity flag type with P25 small-cell
    distinct-person and complementary suppression (no worker or assignment IDs).
    """
    threshold = effective_small_cell_threshold(settings.SMALL_CELL_THRESHOLD)
    rows = db.execute(
        select(
            EvidenceIntegrityFlag.flag_type,
            func.count(EvidenceIntegrityFlag.id),
            func.count(func.distinct(AssessmentAssignment.worker_id)),
        )
        .join(
            AssessmentAssignment,
            AssessmentAssignment.id == EvidenceIntegrityFlag.assignment_id,
        )
        .where(AssessmentAssignment.is_synthetic.is_(False))
        .group_by(EvidenceIntegrityFlag.flag_type)
    ).all()
    counts_by_type: dict[str, tuple[int, int]] = {
        str(ftype): (int(cnt), int(distinct_w)) for ftype, cnt, distinct_w in rows
    }

    cells: list[SuppressibleCell] = []
    for ftype in ALL_INTEGRITY_FLAG_TYPES:
        cnt, distinct_w = counts_by_type.get(ftype, (0, 0))
        cells.append(
            SuppressibleCell(
                key=ftype,
                label=_FLAG_LABELS.get(ftype, ftype),
                value=cnt,
                distinct_persons=distinct_w,
            )
        )

    processed, safe_total, total_suppressed = apply_complementary_suppression(
        cells,
        threshold=threshold,
        total_is_public=True,
    )

    return {
        "small_cell_threshold": threshold,
        "innocent_causes_note": INNOCENT_CAUSES_SUMMARY,
        "total_flags": safe_total,
        "total_suppressed": total_suppressed,
        "items": [
            {
                "flag_type": cast(IntegrityFlagType, c.key),
                "label": c.label,
                "count": None if c.suppressed else c.value,
                "suppressed": c.suppressed,
                "suppression_reason": c.suppression_reason,
                "suppression_display": (
                    f"fewer than {threshold} workers" if c.suppressed else None
                ),
            }
            for c in processed
        ],
    }
