"""
Pure rule-based "What should I do next?" engine (zero DB queries, zero AI, zero outcomes exposed).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NextStepItem:
    """Deterministic actionable guidance card for a user's current state."""

    step_key: str
    priority: int
    title_key: str
    description_key: str
    action_label_key: str
    link: str
    count: int | None = None


@dataclass(frozen=True)
class WorkerHelpStatusInput:
    profile_completion_pct: int
    has_required_consents: bool
    submitted_experiences: int
    declared_skills: int
    confirmed_skills: int
    has_qualification_choice: bool
    assignment_status: str | None
    has_released_report: bool
    approved_training_modules: int
    training_enrolments: int


@dataclass(frozen=True)
class AssessorHelpStatusInput:
    pending_evidence_verifications: int
    in_progress_assessments: int
    open_sync_conflicts: int
    gap_analysis_pending_assignments: int
    reports_ready_to_submit: int
    open_non_decision_appeals: int


@dataclass(frozen=True)
class AdminHelpStatusInput:
    awaiting_reviewer_assignments: int
    open_appeals: int
    failed_report_pdfs: int
    failed_notification_deliveries: int
    pending_assessor_credentials: int


@dataclass(frozen=True)
class ReviewerHelpStatusInput:
    reports_awaiting_decision: int
    open_decision_appeals: int


def compute_worker_next_steps(state: WorkerHelpStatusInput) -> list[NextStepItem]:
    """
    Compute worker next steps strictly from status flags.
    NEVER reveals outcome words (approved/rejected/competent/pass/fail) or scores.
    """
    steps: list[NextStepItem] = []
    if state.profile_completion_pct < 100:
        steps.append(
            NextStepItem(
                step_key="COMPLETE_PROFILE",
                priority=1,
                title_key="help.next.worker.completeProfileTitle",
                description_key="help.next.worker.completeProfileDesc",
                action_label_key="help.next.worker.completeProfileBtn",
                link="/worker/profile",
            )
        )
    if not state.has_required_consents:
        steps.append(
            NextStepItem(
                step_key="GRANT_CONSENTS",
                priority=2,
                title_key="help.next.worker.grantConsentsTitle",
                description_key="help.next.worker.grantConsentsDesc",
                action_label_key="help.next.worker.grantConsentsBtn",
                link="/worker/profile",
            )
        )
    if state.submitted_experiences == 0:
        steps.append(
            NextStepItem(
                step_key="ADD_EXPERIENCE",
                priority=3,
                title_key="help.next.worker.addExperienceTitle",
                description_key="help.next.worker.addExperienceDesc",
                action_label_key="help.next.worker.addExperienceBtn",
                link="/worker/experience",
            )
        )
    if state.declared_skills > 0 and state.confirmed_skills == 0:
        steps.append(
            NextStepItem(
                step_key="CONFIRM_SKILLS",
                priority=4,
                title_key="help.next.worker.confirmSkillsTitle",
                description_key="help.next.worker.confirmSkillsDesc",
                action_label_key="help.next.worker.confirmSkillsBtn",
                link="/worker/skills",
            )
        )
    elif state.confirmed_skills == 0 and state.submitted_experiences > 0:
        steps.append(
            NextStepItem(
                step_key="EXTRACT_SKILLS",
                priority=4,
                title_key="help.next.worker.extractSkillsTitle",
                description_key="help.next.worker.extractSkillsDesc",
                action_label_key="help.next.worker.extractSkillsBtn",
                link="/worker/skills",
            )
        )
    if state.confirmed_skills > 0 and not state.has_qualification_choice:
        steps.append(
            NextStepItem(
                step_key="CHOOSE_QUALIFICATION",
                priority=5,
                title_key="help.next.worker.chooseQualificationTitle",
                description_key="help.next.worker.chooseQualificationDesc",
                action_label_key="help.next.worker.chooseQualificationBtn",
                link="/worker/qualifications",
            )
        )
    if state.assignment_status == "SCHEDULED":
        steps.append(
            NextStepItem(
                step_key="PREPARE_ASSESSMENT",
                priority=6,
                title_key="help.next.worker.prepareAssessmentTitle",
                description_key="help.next.worker.prepareAssessmentDesc",
                action_label_key="help.next.worker.prepareAssessmentBtn",
                link="/worker/assessment",
            )
        )
    elif state.assignment_status == "AWAITING_FINAL_DECISION":
        steps.append(
            NextStepItem(
                step_key="AWAITING_DECISION",
                priority=6,
                title_key="help.next.worker.awaitingDecisionTitle",
                description_key="help.next.worker.awaitingDecisionDesc",
                action_label_key="help.next.worker.awaitingDecisionBtn",
                link="/worker/reports",
            )
        )
    if state.has_released_report:
        steps.append(
            NextStepItem(
                step_key="VIEW_RELEASED_REPORT",
                priority=7,
                title_key="help.next.worker.viewReportTitle",
                description_key="help.next.worker.viewReportDesc",
                action_label_key="help.next.worker.viewReportBtn",
                link="/worker/reports",
            )
        )
    if state.approved_training_modules > 0 and state.training_enrolments == 0:
        steps.append(
            NextStepItem(
                step_key="EXPLORE_TRAINING",
                priority=8,
                title_key="help.next.worker.exploreTrainingTitle",
                description_key="help.next.worker.exploreTrainingDesc",
                action_label_key="help.next.worker.exploreTrainingBtn",
                link="/worker/training",
            )
        )
    return sorted(steps, key=lambda s: s.priority)


def compute_assessor_next_steps(state: AssessorHelpStatusInput) -> list[NextStepItem]:
    """Compute assessor action queue strictly from counts and links."""
    steps: list[NextStepItem] = []
    if state.open_sync_conflicts > 0:
        steps.append(
            NextStepItem(
                step_key="RESOLVE_SYNC_CONFLICTS",
                priority=1,
                title_key="help.next.assessor.syncConflictsTitle",
                description_key="help.next.assessor.syncConflictsDesc",
                action_label_key="help.next.assessor.syncConflictsBtn",
                link="/assessor/sync",
                count=state.open_sync_conflicts,
            )
        )
    if state.pending_evidence_verifications > 0:
        steps.append(
            NextStepItem(
                step_key="VERIFY_EVIDENCE",
                priority=2,
                title_key="help.next.assessor.verifyEvidenceTitle",
                description_key="help.next.assessor.verifyEvidenceDesc",
                action_label_key="help.next.assessor.verifyEvidenceBtn",
                link="/assessor/verify",
                count=state.pending_evidence_verifications,
            )
        )
    if state.in_progress_assessments > 0:
        steps.append(
            NextStepItem(
                step_key="COMPLETE_CHECKLISTS",
                priority=3,
                title_key="help.next.assessor.inProgressTitle",
                description_key="help.next.assessor.inProgressDesc",
                action_label_key="help.next.assessor.inProgressBtn",
                link="/assessor/candidates",
                count=state.in_progress_assessments,
            )
        )
    if state.gap_analysis_pending_assignments > 0:
        steps.append(
            NextStepItem(
                step_key="REVIEW_SKILL_GAPS",
                priority=4,
                title_key="help.next.assessor.gapReviewTitle",
                description_key="help.next.assessor.gapReviewDesc",
                action_label_key="help.next.assessor.gapReviewBtn",
                link="/assessor/gaps",
                count=state.gap_analysis_pending_assignments,
            )
        )
    if state.reports_ready_to_submit > 0:
        steps.append(
            NextStepItem(
                step_key="SUBMIT_REPORTS",
                priority=5,
                title_key="help.next.assessor.submitReportsTitle",
                description_key="help.next.assessor.submitReportsDesc",
                action_label_key="help.next.assessor.submitReportsBtn",
                link="/assessor/reports",
                count=state.reports_ready_to_submit,
            )
        )
    if state.open_non_decision_appeals > 0:
        steps.append(
            NextStepItem(
                step_key="TRIAGE_APPEALS",
                priority=6,
                title_key="help.next.assessor.appealsTitle",
                description_key="help.next.assessor.appealsDesc",
                action_label_key="help.next.assessor.appealsBtn",
                link="/appeals",
                count=state.open_non_decision_appeals,
            )
        )
    return sorted(steps, key=lambda s: s.priority)


def compute_admin_next_steps(state: AdminHelpStatusInput) -> list[NextStepItem]:
    """Compute admin governance next steps using counts and links only."""
    steps: list[NextStepItem] = []
    if state.awaiting_reviewer_assignments > 0:
        steps.append(
            NextStepItem(
                step_key="ASSIGN_REVIEWERS",
                priority=1,
                title_key="help.next.admin.assignReviewersTitle",
                description_key="help.next.admin.assignReviewersDesc",
                action_label_key="help.next.admin.assignReviewersBtn",
                link="/admin/reports",
                count=state.awaiting_reviewer_assignments,
            )
        )
    if state.open_appeals > 0:
        steps.append(
            NextStepItem(
                step_key="REVIEW_APPEALS",
                priority=2,
                title_key="help.next.admin.appealsTitle",
                description_key="help.next.admin.appealsDesc",
                action_label_key="help.next.admin.appealsBtn",
                link="/appeals",
                count=state.open_appeals,
            )
        )
    if state.failed_report_pdfs > 0:
        steps.append(
            NextStepItem(
                step_key="RETRY_REPORT_PDFS",
                priority=3,
                title_key="help.next.admin.failedPdfsTitle",
                description_key="help.next.admin.failedPdfsDesc",
                action_label_key="help.next.admin.failedPdfsBtn",
                link="/admin/reports",
                count=state.failed_report_pdfs,
            )
        )
    if state.failed_notification_deliveries > 0:
        steps.append(
            NextStepItem(
                step_key="RETRY_DELIVERIES",
                priority=4,
                title_key="help.next.admin.failedDeliveriesTitle",
                description_key="help.next.admin.failedDeliveriesDesc",
                action_label_key="help.next.admin.failedDeliveriesBtn",
                link="/admin/notifications",
                count=state.failed_notification_deliveries,
            )
        )
    if state.pending_assessor_credentials > 0:
        steps.append(
            NextStepItem(
                step_key="VERIFY_CREDENTIALS",
                priority=5,
                title_key="help.next.admin.credentialsTitle",
                description_key="help.next.admin.credentialsDesc",
                action_label_key="help.next.admin.credentialsBtn",
                link="/admin/assessors",
                count=state.pending_assessor_credentials,
            )
        )
    return sorted(steps, key=lambda s: s.priority)


def compute_reviewer_next_steps(state: ReviewerHelpStatusInput) -> list[NextStepItem]:
    """Compute awarding reviewer queue next steps using counts and links only."""
    steps: list[NextStepItem] = []
    if state.reports_awaiting_decision > 0:
        steps.append(
            NextStepItem(
                step_key="DECIDE_REPORTS",
                priority=1,
                title_key="help.next.reviewer.queueTitle",
                description_key="help.next.reviewer.queueDesc",
                action_label_key="help.next.reviewer.queueBtn",
                link="/reviewer",
                count=state.reports_awaiting_decision,
            )
        )
    if state.open_decision_appeals > 0:
        steps.append(
            NextStepItem(
                step_key="REVIEW_APPEALS",
                priority=2,
                title_key="help.next.reviewer.appealsTitle",
                description_key="help.next.reviewer.appealsDesc",
                action_label_key="help.next.reviewer.appealsBtn",
                link="/appeals",
                count=state.open_decision_appeals,
            )
        )
    return sorted(steps, key=lambda s: s.priority)
