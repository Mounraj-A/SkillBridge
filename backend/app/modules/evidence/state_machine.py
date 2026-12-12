from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.core.exceptions import ConflictError

if TYPE_CHECKING:
    from app.modules.evidence.models import Evidence

ALL_EVIDENCE_STATUSES: tuple[str, ...] = (
    "UPLOADING",
    "UPLOADED",
    "UPLOAD_FAILED",
    "PROCESSING",
    "PROCESSING_FAILED",
    "PENDING_VERIFICATION",
    "VERIFIED",
    "REJECTED",
    "ADDITIONAL_EVIDENCE_REQUIRED",
    "SUPERSEDED",
)

# Single source of truth for evidence usability & replaceability (P16).
USABLE_EVIDENCE_STATUSES: frozenset[str] = frozenset(
    {"PENDING_VERIFICATION", "VERIFIED"}
)
VERIFIED_EVIDENCE_STATUSES: frozenset[str] = frozenset({"VERIFIED"})
REPLACEABLE_EVIDENCE_STATUSES: frozenset[str] = frozenset(
    {"PENDING_VERIFICATION", "REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED"}
)

IGNORED_COMPLETENESS_STATUSES: tuple[str, ...] = (
    "UPLOADING",
    "UPLOADED",
    "UPLOAD_FAILED",
    "PROCESSING",
    "PROCESSING_FAILED",
    "REJECTED",
    "ADDITIONAL_EVIDENCE_REQUIRED",
    "SUPERSEDED",
)


def is_usable_evidence_status(status: str) -> bool:
    """
    Return True if ``status`` counts as usable evidence toward completeness/checklist.

    PENDING_VERIFICATION and VERIFIED count; REJECTED, ADDITIONAL_EVIDENCE_REQUIRED,
    UPLOAD_FAILED, PROCESSING_FAILED, SUPERSEDED, UPLOADING (and transient pre-processing
    states UPLOADED/PROCESSING) do not.
    """
    return status in USABLE_EVIDENCE_STATUSES


def is_verified_evidence_status(status: str) -> bool:
    """Return True strictly when evidence has been explicitly VERIFIED by an assessor."""
    return status in VERIFIED_EVIDENCE_STATUSES


# Permanent file/content defects where the assessor must upload a replacement file.
# Technical worker failures (PROCESSING_FAILED) may transition back to PROCESSING.
EVIDENCE_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "UPLOADING": frozenset({"UPLOADED", "UPLOAD_FAILED"}),
    "UPLOADED": frozenset({"PROCESSING", "UPLOAD_FAILED", "PROCESSING_FAILED", "SUPERSEDED"}),
    "UPLOAD_FAILED": frozenset(),
    "PROCESSING": frozenset(
        {"PENDING_VERIFICATION", "UPLOAD_FAILED", "PROCESSING_FAILED", "UPLOADED"}
    ),
    "PROCESSING_FAILED": frozenset({"PROCESSING", "SUPERSEDED"}),
    "PENDING_VERIFICATION": frozenset(
        {"VERIFIED", "REJECTED", "ADDITIONAL_EVIDENCE_REQUIRED", "SUPERSEDED"}
    ),
    # Verified items cannot be directly superseded via replace (requires correction flow).
    "VERIFIED": frozenset(),
    "REJECTED": frozenset({"SUPERSEDED"}),
    "ADDITIONAL_EVIDENCE_REQUIRED": frozenset({"SUPERSEDED"}),
    "SUPERSEDED": frozenset(),
}


def assert_valid_evidence_transition(current_status: str, target_status: str) -> None:
    """Ensure ``current_status -> target_status`` is permitted by the evidence lifecycle."""
    allowed = EVIDENCE_ALLOWED_TRANSITIONS.get(current_status, frozenset())
    if target_status not in allowed:
        raise ConflictError(
            f"Illegal evidence status transition from '{current_status}' to '{target_status}'."
        )


def transition_evidence_status(
    evidence: "Evidence",
    *,
    to_status: str,
    reason: str | None = None,
    error: str | None = None,
    now: datetime | None = None,
) -> str:
    """
    Validate and mutate ``evidence.status`` in one place (caller MUST hold row lock
    via ``SELECT ... FOR UPDATE``). Returns the previous status.
    """
    old_status = evidence.status
    assert_valid_evidence_transition(old_status, to_status)
    ts = now or datetime.now(UTC)
    evidence.status = to_status

    if to_status == "UPLOAD_FAILED":
        evidence.failure_reason = reason or error or evidence.failure_reason
        evidence.processing_error = None
        evidence.processing_token = None
    elif to_status == "PROCESSING_FAILED":
        evidence.processing_error = error or reason or "Media processing failed"
        evidence.processing_token = None
    elif to_status == "PENDING_VERIFICATION":
        evidence.failure_reason = None
        evidence.processing_error = None
        evidence.processed_at = ts
        evidence.processing_token = None
    elif to_status in ("UPLOADED", "SUPERSEDED"):
        evidence.processing_token = None

    return old_status
