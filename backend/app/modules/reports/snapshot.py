"""
Pure, deterministic report snapshot builder (P23).

Guarantees:
- Pure Python functions over plain inputs: zero DB queries, zero network access.
- Uses ONLY approved/submitted immutable data:
  - APPROVED SkillGapRun + SkillGapResult items
  - Optional APPROVED TrainingPlan (APPROVED recommendations only)
  - Submitted AssessmentResult rows
  - VERIFIED Evidence references (IDs, type, verification status & date ONLY)
  - Assessor submitted observations
- Deliberately excludes DRAFT gap runs, unapproved training, scoring_flags
  (AI suggestions), P20 consistency/dispute records, evidence URLs/keys,
  and worker PII beyond display name and trade.
- Computes a deterministic SHA-256 `content_hash` over immutable report content.
  Re-rendering PDF bytes later does NOT alter `content_hash`.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.ai.gap_detection import get_worker_reason_text, get_worker_status_label

REPORT_DISCLAIMER = (
    "This report supports the official decision. "
    "It is not a certificate and not a pass/fail decision."
)
REPORT_AUTHORITY_NOTICE = (
    "AI and rule engines do not decide outcomes; human assessors and the "
    "awarding reviewer hold final decision authority."
)

NEUTRAL_DECISION_WORKER_LABELS: dict[str, str] = {
    "APPROVED": "Your assessor and the awarding body have recorded: Approved",
    "REJECTED": "Your assessor and the awarding body have recorded: Not approved at this time",
    "REASSESSMENT_REQUIRED": (
        "Your assessor and the awarding body have recorded: Reassessment recommended"
    ),
}

NEUTRAL_DECISION_PUBLIC_LABELS: dict[str, str] = {
    "APPROVED": "Approved",
    "REJECTED": "Not approved at this time",
    "REASSESSMENT_REQUIRED": "Reassessment recommended",
}

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def sanitize_plain_text(value: str | None, *, max_length: int) -> str | None:
    """Normalize plain text safely without allowing embedded HTML tags."""
    if value is None:
        return None
    cleaned = _HTML_TAG_RE.sub("", value).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        return cleaned[: max_length - 1].rstrip() + "…"
    return cleaned


@dataclass(frozen=True)
class ReportEvidenceRefInput:
    evidence_id: int
    evidence_type: str
    verification_status: str
    verified_at: str | None


@dataclass(frozen=True)
class ReportCriterionInput:
    criterion_id: int
    criterion_code: str
    criterion_description: str
    nos_id: int
    nos_code: str
    nos_title: str
    scoring_type: str
    mandatory: bool
    safety_critical: bool
    recorded_score: Decimal | None
    recorded_outcome: str | None
    rubric_level_label: str | None
    result_version: int | None
    competency_status: str
    worker_reason_code: str
    explanation: str
    data_quality_warning: str | None
    sort_order: int
    verified_evidence_refs: tuple[ReportEvidenceRefInput, ...] = ()


@dataclass(frozen=True)
class ReportObservationInput:
    observation_id: int
    task_id: int
    criterion_id: int | None
    text: str
    created_at: str


@dataclass(frozen=True)
class ReportTrainingItemInput:
    recommendation_id: int
    module_code: str
    module_revision: int
    module_title: str
    provider_name: str
    duration_hours: str
    mode: str
    decision_reason: str | None


@dataclass(frozen=True)
class ReportSnapshotInput:
    assignment_id: int
    assignment_mode: str
    assignment_venue: str | None
    scheduled_at: str | None
    started_at: str | None
    submitted_at: str | None
    worker_display_name: str
    worker_trade: str | None
    worker_preferred_language: str
    assessor_display_name: str
    qualification_id: int
    qualification_code: str
    qualification_title: str
    qualification_version_id: int
    qualification_version: str
    nsqf_level: int | None
    is_illustrative: bool
    gap_run_id: int
    gap_run_number: int
    gap_engine_version: str
    gap_approved_at: str | None
    gap_acknowledge_pending: bool
    gap_approval_comment: str | None
    total_criteria: int
    demonstrated_count: int
    partially_demonstrated_count: int
    gap_identified_count: int
    pending_verification_count: int
    data_quality_warning_count: int
    criteria: tuple[ReportCriterionInput, ...]
    observations: tuple[ReportObservationInput, ...] = ()
    training_plan_id: int | None = None
    training_recommendations: tuple[ReportTrainingItemInput, ...] = ()
    approval_history: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    template_version: str = "p23-report-v1"
    max_criteria: int = 300
    max_observations: int = 200
    observation_max_length: int = 1000


@dataclass(frozen=True)
class BuiltReportSnapshots:
    source_ids: dict[str, Any]
    reviewer_snapshot: dict[str, Any]
    worker_snapshot: dict[str, Any]
    content_hash: str


def build_report_snapshots(inp: ReportSnapshotInput) -> BuiltReportSnapshots:
    """Construct immutable reviewer and worker snapshots plus deterministic content_hash."""
    if len(inp.criteria) > inp.max_criteria:
        raise ValueError(
            f"Report criteria count ({len(inp.criteria)}) exceeds maximum allowed "
            f"({inp.max_criteria})."
        )

    sorted_criteria = sorted(inp.criteria, key=lambda c: (c.sort_order, c.criterion_id))
    evidence_ids_set: set[int] = set()
    result_versions: dict[str, int] = {}

    reviewer_criteria_rows: list[dict[str, Any]] = []
    worker_groups_map: dict[int, dict[str, Any]] = {}

    for item in sorted_criteria:
        if item.result_version is not None:
            result_versions[str(item.criterion_id)] = item.result_version
        ev_refs = sorted(item.verified_evidence_refs, key=lambda e: e.evidence_id)
        for ref in ev_refs:
            evidence_ids_set.add(ref.evidence_id)

        is_required = bool(item.mandatory or item.safety_critical)
        reviewer_criteria_rows.append(
            {
                "criterion_id": item.criterion_id,
                "criterion_code": item.criterion_code,
                "criterion_description": item.criterion_description,
                "nos_id": item.nos_id,
                "nos_code": item.nos_code,
                "nos_title": item.nos_title,
                "scoring_type": item.scoring_type,
                "mandatory": item.mandatory,
                "safety_critical": item.safety_critical,
                "required_item": is_required,
                "recorded_score": str(item.recorded_score)
                if item.recorded_score is not None
                else None,
                "recorded_outcome": item.recorded_outcome,
                "rubric_level_label": item.rubric_level_label,
                "competency_status": item.competency_status,
                "reason": item.explanation,
                "data_quality_warning": item.data_quality_warning,
                "verified_evidence_refs": [
                    {
                        "evidence_id": ref.evidence_id,
                        "evidence_type": ref.evidence_type,
                        "verification_status": ref.verification_status,
                        "verified_at": ref.verified_at,
                    }
                    for ref in ev_refs
                ],
            }
        )

        grp = worker_groups_map.get(item.nos_id)
        if grp is None:
            grp = {
                "nos_title": item.nos_title,
                "items": [],
            }
            worker_groups_map[item.nos_id] = grp

        grp["items"].append(
            {
                "criterion_description": item.criterion_description,
                "status": item.competency_status,
                "status_label": get_worker_status_label(item.competency_status),
                "is_required_item": is_required,
                "worker_reason": get_worker_reason_text(item.worker_reason_code),
            }
        )

    sorted_obs = sorted(inp.observations, key=lambda o: o.observation_id)
    obs_truncated = len(sorted_obs) > inp.max_observations
    kept_obs = sorted_obs[: inp.max_observations]

    reviewer_observations: list[dict[str, Any]] = []
    for obs in kept_obs:
        clean_text = sanitize_plain_text(obs.text, max_length=inp.observation_max_length)
        if clean_text:
            reviewer_observations.append(
                {
                    "observation_id": obs.observation_id,
                    "task_id": obs.task_id,
                    "criterion_id": obs.criterion_id,
                    "text": clean_text,
                    "created_at": obs.created_at,
                }
            )

    sorted_training = sorted(
        inp.training_recommendations, key=lambda t: (t.recommendation_id, t.module_code)
    )
    reviewer_training = [
        {
            "recommendation_id": t.recommendation_id,
            "module_code": t.module_code,
            "module_revision": t.module_revision,
            "module_title": t.module_title,
            "provider_name": t.provider_name,
            "duration_hours": t.duration_hours,
            "mode": t.mode,
            "decision_reason": sanitize_plain_text(t.decision_reason, max_length=500),
        }
        for t in sorted_training
    ]
    worker_training_titles = [t.module_title for t in sorted_training]

    evidence_ids = sorted(evidence_ids_set)
    source_ids: dict[str, Any] = {
        "gap_run_id": inp.gap_run_id,
        "gap_run_number": inp.gap_run_number,
        "training_plan_id": inp.training_plan_id,
        "evidence_ids": evidence_ids,
        "evidence_count": len(evidence_ids),
        "result_versions": result_versions,
        "observation_ids": [obs.observation_id for obs in kept_obs],
        "observations_truncated": obs_truncated,
    }

    reviewer_snapshot: dict[str, Any] = {
        "disclaimer": REPORT_DISCLAIMER,
        "authority_notice": REPORT_AUTHORITY_NOTICE,
        "worker_display_name": inp.worker_display_name,
        "worker_trade": inp.worker_trade,
        "qualification": {
            "qualification_id": inp.qualification_id,
            "code": inp.qualification_code,
            "title": inp.qualification_title,
            "version_id": inp.qualification_version_id,
            "version": inp.qualification_version,
            "nsqf_level": inp.nsqf_level,
            "is_illustrative": inp.is_illustrative,
        },
        "assessment": {
            "assignment_id": inp.assignment_id,
            "mode": inp.assignment_mode,
            "venue": inp.assignment_venue,
            "scheduled_at": inp.scheduled_at,
            "started_at": inp.started_at,
            "submitted_at": inp.submitted_at,
            "assessor_display_name": inp.assessor_display_name,
        },
        "gap_summary": {
            "gap_run_id": inp.gap_run_id,
            "run_number": inp.gap_run_number,
            "engine_version": inp.gap_engine_version,
            "approved_at": inp.gap_approved_at,
            "acknowledge_pending": inp.gap_acknowledge_pending,
            "approval_comment": sanitize_plain_text(
                inp.gap_approval_comment, max_length=1000
            ),
            "total_criteria": inp.total_criteria,
            "demonstrated_count": inp.demonstrated_count,
            "partially_demonstrated_count": inp.partially_demonstrated_count,
            "gap_identified_count": inp.gap_identified_count,
            "pending_verification_count": inp.pending_verification_count,
            "data_quality_warning_count": inp.data_quality_warning_count,
        },
        "criteria": reviewer_criteria_rows,
        "observations": reviewer_observations,
        "observations_truncated": obs_truncated,
        "training_recommendations": reviewer_training,
        "approval_history": list(inp.approval_history),
        "decision_summary": None,
    }

    # Worker snapshot deliberately omits scores, observations, criterion/evidence/worker IDs,
    # scoring flags, P20 study/dispute records, and digits from internal reasons.
    worker_snapshot: dict[str, Any] = {
        "disclaimer": REPORT_DISCLAIMER,
        "authority_notice": REPORT_AUTHORITY_NOTICE,
        "preferred_language": inp.worker_preferred_language or "en",
        "worker_display_name": inp.worker_display_name,
        "worker_trade": inp.worker_trade,
        "qualification_code": inp.qualification_code,
        "qualification_title": inp.qualification_title,
        "qualification_version": inp.qualification_version,
        "is_illustrative": inp.is_illustrative,
        "nos_groups": list(worker_groups_map.values()),
        "training_titles": worker_training_titles,
        "approval_status": None,
    }

    canonical_hash_input = {
        "template_version": inp.template_version,
        "source_ids": source_ids,
        "reviewer_snapshot": reviewer_snapshot,
        "worker_snapshot": worker_snapshot,
    }
    serialized = json.dumps(
        canonical_hash_input, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    content_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    return BuiltReportSnapshots(
        source_ids=source_ids,
        reviewer_snapshot=reviewer_snapshot,
        worker_snapshot=worker_snapshot,
        content_hash=content_hash,
    )


def apply_decision_to_snapshots(
    *,
    reviewer_snapshot: dict[str, Any],
    worker_snapshot: dict[str, Any],
    decision: str,
    decided_at: str,
    decider_display_name: str,
    internal_comment: str | None,
    comment_for_worker: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return updated reviewer and worker snapshot dicts once final decision is recorded."""
    next_reviewer = dict(reviewer_snapshot)
    next_reviewer["decision_summary"] = {
        "decision": decision,
        "neutral_label": NEUTRAL_DECISION_PUBLIC_LABELS.get(decision, decision),
        "decided_at": decided_at,
        "decided_by_name": decider_display_name,
        "comment": internal_comment,
        "comment_for_worker": comment_for_worker,
    }
    history = list(next_reviewer.get("approval_history") or [])
    history.append(
        {
            "event": f"FINAL_DECISION_{decision}",
            "at": decided_at,
            "actor_role": "AWARDING_REVIEWER",
        }
    )
    next_reviewer["approval_history"] = history

    next_worker = dict(worker_snapshot)
    # Strictly NEVER copy internal `comment` into worker_snapshot!
    next_worker["approval_status"] = {
        "decision": decision,
        "neutral_decision_label": NEUTRAL_DECISION_WORKER_LABELS.get(decision, decision),
        "public_decision_label": NEUTRAL_DECISION_PUBLIC_LABELS.get(decision, decision),
        "decided_at": decided_at,
        "comment_for_worker": comment_for_worker,
    }
    return next_reviewer, next_worker
