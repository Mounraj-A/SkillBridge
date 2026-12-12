"""
Single-source-of-truth status machine for training enrolments (P19b).

Guarantee:
    Completing a training module NEVER modifies any competency status, skill-gap
    result, assessment score, or assessment approval. Only a separate future
    reassessment assignment can update competency outcomes.
"""

from __future__ import annotations

from app.core.exceptions import ConflictError

ACTIVE_ENROLMENT_STATUSES: frozenset[str] = frozenset(
    {"REQUESTED", "ENROLLED", "IN_PROGRESS", "COMPLETION_CLAIMED"}
)
TERMINAL_ENROLMENT_STATUSES: frozenset[str] = frozenset(
    {"COMPLETED", "DECLINED", "WITHDRAWN"}
)
ALL_ENROLMENT_STATUSES: frozenset[str] = ACTIVE_ENROLMENT_STATUSES | TERMINAL_ENROLMENT_STATUSES

VALID_ENROLMENT_TRANSITIONS: dict[str, set[str]] = {
    "REQUESTED": {"ENROLLED", "DECLINED", "WITHDRAWN"},
    "ENROLLED": {"IN_PROGRESS", "WITHDRAWN"},
    "IN_PROGRESS": {"COMPLETION_CLAIMED", "WITHDRAWN"},
    "COMPLETION_CLAIMED": {"COMPLETED", "IN_PROGRESS", "WITHDRAWN"},
    "COMPLETED": set(),
    "DECLINED": set(),
    "WITHDRAWN": set(),
}


def assert_valid_enrolment_transition(from_status: str, to_status: str) -> None:
    """Validate an enrolment transition against VALID_ENROLMENT_TRANSITIONS (409 if invalid)."""
    allowed = VALID_ENROLMENT_TRANSITIONS.get(from_status)
    if allowed is None or to_status not in allowed:
        raise ConflictError(
            f"Invalid training enrolment status transition from '{from_status}' to '{to_status}'."
        )
