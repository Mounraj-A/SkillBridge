from app.core.exceptions import ConflictError

# Full Assessment Status Machine per Spec Section 8.3 (plus CANCELLED).
# Statuses beyond SCHEDULED are exposed in P11-P15; only P10 transitions
# (create -> PROFILE_SUBMITTED, assign -> ASSESSMENT_ASSIGNED,
# schedule/reschedule -> SCHEDULED, cancel -> CANCELLED) are exposed in P10.
VALID_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"PROFILE_SUBMITTED", "CANCELLED"},
    "PROFILE_SUBMITTED": {
        "QUALIFICATION_UNDER_REVIEW",
        "ASSESSMENT_ASSIGNED",
        "CANCELLED",
    },
    "QUALIFICATION_UNDER_REVIEW": {"ASSESSMENT_ASSIGNED", "CANCELLED"},
    "ASSESSMENT_ASSIGNED": {
        "SCHEDULED",
        "ASSESSMENT_ASSIGNED",  # Reassign before scheduling
        "CANCELLED",
    },
    "SCHEDULED": {
        "SCHEDULED",  # Reschedule
        "ASSESSMENT_ASSIGNED",  # Reassign assessor
        "IN_PROGRESS",
        "CANCELLED",
    },
    "IN_PROGRESS": {"SUBMITTED_BY_ASSESSOR"},
    "SUBMITTED_BY_ASSESSOR": {"UNDER_REVIEW"},
    "UNDER_REVIEW": {"GAP_ANALYSIS_DONE", "REASSESSMENT_REQUIRED"},
    "GAP_ANALYSIS_DONE": {"AWAITING_FINAL_DECISION"},
    "AWAITING_FINAL_DECISION": {
        "APPROVED",
        "REJECTED",
        "REASSESSMENT_REQUIRED",
        "GAP_ANALYSIS_DONE",  # Legal assessor withdraw before reviewer decision
    },
    "REASSESSMENT_REQUIRED": {"ASSESSMENT_ASSIGNED", "SCHEDULED"},
    "APPROVED": set(),
    "REJECTED": set(),
    "CANCELLED": set(),
}

ALL_ASSESSMENT_STATUSES: set[str] = set(VALID_TRANSITIONS.keys())
TERMINAL_ASSESSMENT_STATUSES: set[str] = {"APPROVED", "REJECTED", "CANCELLED"}
OPEN_ASSESSMENT_STATUSES: set[str] = ALL_ASSESSMENT_STATUSES - TERMINAL_ASSESSMENT_STATUSES


def assert_valid_transition(from_status: str, to_status: str) -> None:
    """Validate an assessment status transition against VALID_TRANSITIONS (409 if invalid)."""
    allowed = VALID_TRANSITIONS.get(from_status)
    if allowed is None or to_status not in allowed:
        raise ConflictError(
            f"Invalid assessment status transition from '{from_status}' to '{to_status}'."
        )
