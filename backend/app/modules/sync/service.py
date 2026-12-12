"""Synchronisation engine and conflict-resolution service (P22)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.rbac import is_assessor_assigned_to_worker
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentTask,
    AssessorObservation,
)
from app.modules.assessments.offline_schemas import (
    OfflinePackageObservationRead,
    OfflinePackageResultRead,
)
from app.modules.assessments.repository import AssessmentRepository
from app.modules.assessments.scoring_service import (
    PracticalScoringService,
    validate_value_for_criterion,
)
from app.modules.assessors.repository import AssessorRepository
from app.modules.audit.service import AuditService
from app.modules.qualifications.models import PerformanceCriterion
from app.modules.sync.models import SyncBatch, SyncConflict, SyncOperation
from app.modules.sync.schemas import (
    SyncBatchAdminRead,
    SyncBatchStatus,
    SyncConflictAdminRead,
    SyncConflictAssessorRead,
    SyncConflictResolveRequest,
    SyncConflictResolveResponse,
    SyncCountsRead,
    SyncOperationIn,
    SyncOperationResultRead,
    SyncOpOutcome,
    SyncOpType,
    SyncPullResponse,
    SyncPushRequest,
    SyncPushResponse,
)
from app.modules.workers.service import RequestContext

_PULL_ALLOWED_STATUSES = frozenset(
    {
        "SCHEDULED",
        "IN_PROGRESS",
        "SUBMITTED_BY_ASSESSOR",
        "UNDER_REVIEW",
        "GAP_ANALYSIS_DONE",
        "APPROVED",
        "REJECTED",
        "CANCELLED",
    }
)
_SUBMITTED_LATER_STATUSES = frozenset(
    {
        "SUBMITTED_BY_ASSESSOR",
        "UNDER_REVIEW",
        "GAP_ANALYSIS_DONE",
        "APPROVED",
        "REJECTED",
    }
)
_OBSERVATION_MAX_LENGTH = 1000
_SYNC_PULL_VERSION = "p22-pull-v1"


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _norm_score_str(val: Decimal | None) -> str | None:
    if val is None:
        return None
    return f"{val.quantize(Decimal('0.01'))}"


def _op_fingerprint(op: SyncOperationIn) -> str:
    canonical = {
        "op_type": op.op_type,
        "criterion_id": op.criterion_id,
        "task_id": op.task_id,
        "base_version": op.base_version,
        "score": _norm_score_str(op.score),
        "outcome": op.outcome.strip() if op.outcome is not None else None,
        "observation": op.observation.strip() if op.observation is not None else None,
        "is_borderline": bool(op.is_borderline),
        "needs_more_evidence": bool(op.needs_more_evidence),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _batch_fingerprint(payload: SyncPushRequest) -> str:
    canonical = {
        "assignment_id": payload.assignment_id,
        "device_id": payload.device_id.strip(),
        "ops": [[str(op.client_id), _op_fingerprint(op)] for op in payload.operations],
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _server_result_snapshot(
    assignment: AssessmentAssignment, result: AssessmentResult | None
) -> dict[str, Any]:
    if result is None:
        return {
            "assignment_status": assignment.status,
            "version": None,
            "score": None,
            "outcome": None,
            "observation": None,
            "is_borderline": False,
            "needs_more_evidence": False,
        }
    return {
        "assignment_status": assignment.status,
        "version": result.version,
        "score": f"{result.score:.2f}" if result.score is not None else None,
        "outcome": result.outcome,
        "observation": result.observation,
        "is_borderline": bool(result.is_borderline),
        "needs_more_evidence": bool(result.needs_more_evidence),
    }


def _client_op_snapshot(op: SyncOperationIn) -> dict[str, Any]:
    return {
        "op_type": op.op_type,
        "criterion_id": op.criterion_id,
        "task_id": op.task_id,
        "base_version": op.base_version,
        "score": _norm_score_str(op.score),
        "outcome": op.outcome.strip() if op.outcome else None,
        "observation": op.observation.strip() if op.observation else None,
        "is_borderline": bool(op.is_borderline),
        "needs_more_evidence": bool(op.needs_more_evidence),
    }


def _entity_key_for_op(op: SyncOperationIn) -> str:
    if op.op_type == "OBSERVATION_APPEND":
        crit_part = str(op.criterion_id) if op.criterion_id is not None else "task"
        return f"obs:{op.task_id}:{crit_part}"
    return f"criterion:{op.criterion_id}"


class SyncService:
    """Authoritative server sync engine preserving P12/P21 validation & optimistic versions."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.assessment_repo = AssessmentRepository(db)
        self.assessor_repo = AssessorRepository(db)
        self.scoring = PracticalScoringService(db)
        self.audit = AuditService(db)

    def _require_sync_assessor(
        self, ctx: RequestContext, assignment: AssessmentAssignment
    ) -> None:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can sync this assessment.")

        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active or assignment.assessor_id != assessor.id:
            raise ForbiddenError("You are not the assigned assessor for this assessment.")

        if assignment.status not in _PULL_ALLOWED_STATUSES:
            raise ForbiddenError(
                f"Sync is not available for assignment status '{assignment.status}'."
            )

        # Cancelled assignments are still readable ONLY to detect cancellation cleanly via
        # pull/conflict resolution without modifying results or leaking worker PII.
        if assignment.status == "CANCELLED":
            return

        if not is_assessor_assigned_to_worker(
            self.db,
            assessor_user_id=ctx.user.id,
            worker_id=assignment.worker_id,
        ):
            raise ForbiddenError("Assessor assignment access denied or read window expired.")

    def _compute_pull_etag(
        self,
        assignment: AssessmentAssignment,
        results: list[AssessmentResult],
        observations: list[AssessorObservation],
    ) -> str:
        payload = {
            "v": _SYNC_PULL_VERSION,
            "aid": assignment.id,
            "status": assignment.status,
            "av": assignment.version,
            "res": [
                [r.criterion_id, r.version, r.updated_at.isoformat() if r.updated_at else ""]
                for r in results
            ],
            "obs": [o.id for o in observations],
        }
        digest = hashlib.sha256(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).hexdigest()[:24]
        return f'"{_SYNC_PULL_VERSION}-{assignment.id}-{digest}"'

    def _load_tree_maps(
        self, assignment: AssessmentAssignment
    ) -> tuple[
        dict[int, AssessmentTask],
        dict[int, AssessmentTask],
        dict[int, PerformanceCriterion],
    ]:
        task_by_nos, criterion_map, _ = self.scoring._load_pinned_tree(assignment)
        task_by_id = {t.id: t for t in assignment.tasks}
        return task_by_id, task_by_nos, criterion_map

    def push_batch(
        self, ctx: RequestContext, payload: SyncPushRequest
    ) -> SyncPushResponse:
        if len(payload.operations) > settings.SYNC_MAX_BATCH_OPS:
            raise AppError(
                422,
                "BATCH_TOO_LARGE",
                f"Sync batch cannot exceed {settings.SYNC_MAX_BATCH_OPS} operations.",
            )

        assignment = self.assessment_repo.get_by_id_for_update(payload.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_sync_assessor(ctx, assignment)

        req_fp = _batch_fingerprint(payload)
        existing_batch = self.db.scalar(
            select(SyncBatch).where(
                SyncBatch.assessor_user_id == ctx.user.id,
                SyncBatch.client_batch_id == payload.client_batch_id,
            )
        )
        if existing_batch is not None:
            if existing_batch.request_fingerprint != req_fp:
                raise ConflictError(
                    "client_batch_id was already used with different operations."
                )
            if existing_batch.status != "RECEIVED":
                prior_ops = list(
                    self.db.scalars(
                        select(SyncOperation)
                        .where(SyncOperation.batch_id == existing_batch.id)
                        .order_by(SyncOperation.id.asc())
                    ).all()
                )
                return SyncPushResponse(
                    batch_id=existing_batch.id,
                    client_batch_id=existing_batch.client_batch_id,
                    assignment_id=existing_batch.assignment_id,
                    status=cast(SyncBatchStatus, existing_batch.status),
                    counts=SyncCountsRead(**existing_batch.counts),
                    results=[
                        SyncOperationResultRead(
                            client_id=op_row.client_id,
                            op_type=cast(SyncOpType, op_row.op_type),
                            outcome=cast(SyncOpOutcome, op_row.outcome),
                            reason_code=op_row.reason_code,
                            message=op_row.message,
                            server_version_after=op_row.server_version_after,
                            conflict_id=op_row.conflict_id,
                        )
                        for op_row in prior_ops
                    ],
                )
            batch = existing_batch
        else:
            batch = SyncBatch(
                assessor_user_id=ctx.user.id,
                assignment_id=assignment.id,
                client_batch_id=payload.client_batch_id,
                device_id=payload.device_id.strip(),
                status="RECEIVED",
                counts={"applied": 0, "conflicts": 0, "rejected": 0, "duplicates": 0},
                request_fingerprint=req_fp,
                received_at=datetime.now(UTC),
                completed_at=None,
            )
            self.db.add(batch)
            self.db.flush()

        task_by_id, task_by_nos, criterion_map = self._load_tree_maps(assignment)
        counts = {"applied": 0, "conflicts": 0, "rejected": 0, "duplicates": 0}
        results_out: list[SyncOperationResultRead] = []
        now = datetime.now(UTC)

        for op in payload.operations:
            op_fp = _op_fingerprint(op)
            existing_op = self.db.scalar(
                select(SyncOperation).where(
                    SyncOperation.assignment_id == assignment.id,
                    SyncOperation.client_id == op.client_id,
                )
            )
            if existing_op is not None:
                if existing_op.op_fingerprint == op_fp:
                    counts["duplicates"] += 1
                    results_out.append(
                        SyncOperationResultRead(
                            client_id=op.client_id,
                            op_type=op.op_type,
                            outcome="DUPLICATE",
                            reason_code=existing_op.reason_code,
                            message=existing_op.message,
                            server_version_after=existing_op.server_version_after,
                            conflict_id=existing_op.conflict_id,
                        )
                    )
                else:
                    counts["rejected"] += 1
                    results_out.append(
                        SyncOperationResultRead(
                            client_id=op.client_id,
                            op_type=op.op_type,
                            outcome="REJECTED",
                            reason_code="CLIENT_ID_REUSED",
                            message="client_id was already used with a different payload.",
                        )
                    )
                continue

            outcome_row = self._process_single_op_savepoint(
                ctx=ctx,
                batch=batch,
                assignment=assignment,
                op=op,
                op_fp=op_fp,
                device_id=payload.device_id,
                task_by_id=task_by_id,
                task_by_nos=task_by_nos,
                criterion_map=criterion_map,
                now=now,
            )
            if outcome_row.outcome == "APPLIED":
                counts["applied"] += 1
            elif outcome_row.outcome == "CONFLICT":
                counts["conflicts"] += 1
            elif outcome_row.outcome == "REJECTED":
                counts["rejected"] += 1
            else:
                counts["duplicates"] += 1
            results_out.append(outcome_row)

        if counts["conflicts"] == 0 and counts["rejected"] == 0:
            batch_status: SyncBatchStatus = "APPLIED"
        elif counts["applied"] == 0 and counts["duplicates"] == 0 and counts["conflicts"] == 0:
            batch_status = "REJECTED"
        else:
            batch_status = "PARTIAL"

        batch.status = batch_status
        batch.counts = counts
        batch.completed_at = datetime.now(UTC)

        # Audit entry records ONLY batch counts and IDs (zero scores or clinical text).
        self.audit.log(
            actor_id=ctx.user.id,
            action="SYNC_BATCH_PROCESSED",
            entity="sync_batch",
            entity_id=batch.id,
            old=None,
            new={
                "assignment_id": assignment.id,
                "client_batch_id": str(payload.client_batch_id),
                "status": batch_status,
                "counts": counts,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return SyncPushResponse(
            batch_id=batch.id,
            client_batch_id=batch.client_batch_id,
            assignment_id=assignment.id,
            status=batch_status,
            counts=SyncCountsRead(**counts),
            results=results_out,
        )

    def _record_op_ledger(
        self,
        *,
        batch_id: int,
        assignment_id: int,
        op: SyncOperationIn,
        op_fp: str,
        outcome: SyncOpOutcome,
        reason_code: str | None = None,
        message: str | None = None,
        server_version_after: int | None = None,
        conflict_id: int | None = None,
    ) -> SyncOperationResultRead:
        row = SyncOperation(
            batch_id=batch_id,
            assignment_id=assignment_id,
            client_id=op.client_id,
            op_type=op.op_type,
            entity_key=_entity_key_for_op(op),
            base_version=op.base_version,
            op_fingerprint=op_fp,
            outcome=outcome,
            reason_code=reason_code,
            message=message,
            server_version_after=server_version_after,
            conflict_id=conflict_id,
            client_timestamp=_to_utc(op.client_timestamp) if op.client_timestamp else None,
            created_at=datetime.now(UTC),
        )
        self.db.add(row)
        self.db.flush()
        return SyncOperationResultRead(
            client_id=op.client_id,
            op_type=op.op_type,
            outcome=outcome,
            reason_code=reason_code,
            message=message,
            server_version_after=server_version_after,
            conflict_id=conflict_id,
        )

    def _record_conflict_and_ledger(
        self,
        *,
        batch_id: int,
        assignment: AssessmentAssignment,
        op: SyncOperationIn,
        op_fp: str,
        reason_code: str,
        message: str,
        server_snapshot: dict[str, Any],
    ) -> SyncOperationResultRead:
        conflict = SyncConflict(
            assignment_id=assignment.id,
            criterion_id=op.criterion_id,
            task_id=op.task_id,
            op_type=op.op_type,
            client_id=op.client_id,
            reason_code=reason_code,
            server_snapshot=server_snapshot,
            client_snapshot=_client_op_snapshot(op),
            status="OPEN",
            created_at=datetime.now(UTC),
        )
        self.db.add(conflict)
        self.db.flush()
        return self._record_op_ledger(
            batch_id=batch_id,
            assignment_id=assignment.id,
            op=op,
            op_fp=op_fp,
            outcome="CONFLICT",
            reason_code=reason_code,
            message=message,
            conflict_id=conflict.id,
        )

    def _process_single_op_savepoint(
        self,
        *,
        ctx: RequestContext,
        batch: SyncBatch,
        assignment: AssessmentAssignment,
        op: SyncOperationIn,
        op_fp: str,
        device_id: str,
        task_by_id: dict[int, AssessmentTask],
        task_by_nos: dict[int, AssessmentTask],
        criterion_map: dict[int, PerformanceCriterion],
        now: datetime,
    ) -> SyncOperationResultRead:
        # Step 1: Execute mutation/validation inside a savepoint so a bad operation rolls back
        # cleanly without touching prior operations in the batch.
        if (
            op.client_timestamp is not None
            and _to_utc(op.client_timestamp)
            > now + timedelta(seconds=settings.SYNC_MAX_FUTURE_SKEW_SECONDS)
        ):
            return self._record_op_ledger(
                batch_id=batch.id,
                assignment_id=assignment.id,
                op=op,
                op_fp=op_fp,
                outcome="REJECTED",
                reason_code="INVALID_VALUE",
                message="Client timestamp is too far in the future.",
            )

        if op.op_type == "OBSERVATION_APPEND":
            return self._handle_observation_op(
                ctx=ctx,
                batch=batch,
                assignment=assignment,
                op=op,
                op_fp=op_fp,
                device_id=device_id,
                task_by_id=task_by_id,
                task_by_nos=task_by_nos,
                criterion_map=criterion_map,
            )

        if op.criterion_id is None:
            return self._record_op_ledger(
                batch_id=batch.id,
                assignment_id=assignment.id,
                op=op,
                op_fp=op_fp,
                outcome="REJECTED",
                reason_code="CRITERION_NOT_IN_VERSION",
                message="criterion_id is required for result or flag operations.",
            )

        criterion = criterion_map.get(op.criterion_id)
        task = task_by_nos.get(criterion.nos_id) if criterion is not None else None
        if criterion is None or task is None:
            return self._record_op_ledger(
                batch_id=batch.id,
                assignment_id=assignment.id,
                op=op,
                op_fp=op_fp,
                outcome="REJECTED",
                reason_code="CRITERION_NOT_IN_VERSION",
                message=(
                    "Criterion does not belong to this assignment's pinned qualification version."
                ),
            )

        if op.op_type == "RESULT_UPSERT":
            try:
                validate_value_for_criterion(
                    criterion,
                    score=op.score,
                    outcome=op.outcome,
                    observation=op.observation,
                )
            except AppError as exc:
                return self._record_op_ledger(
                    batch_id=batch.id,
                    assignment_id=assignment.id,
                    op=op,
                    op_fp=op_fp,
                    outcome="REJECTED",
                    reason_code="INVALID_VALUE",
                    message=exc.message,
                )

        current_res = self.db.scalar(
            select(AssessmentResult).where(
                AssessmentResult.assignment_id == assignment.id,
                AssessmentResult.criterion_id == criterion.id,
            )
        )
        server_snap = _server_result_snapshot(assignment, current_res)

        if assignment.status != "IN_PROGRESS":
            reason_code = (
                "ASSIGNMENT_SUBMITTED"
                if assignment.status in _SUBMITTED_LATER_STATUSES
                else "ASSIGNMENT_NOT_IN_PROGRESS"
            )
            return self._record_conflict_and_ledger(
                batch_id=batch.id,
                assignment=assignment,
                op=op,
                op_fp=op_fp,
                reason_code=reason_code,
                message=f"Assignment is '{assignment.status}', not IN_PROGRESS.",
                server_snapshot=server_snap,
            )

        current_ver = current_res.version if current_res is not None else None
        version_matches = (
            op.base_version in (None, 0)
            if current_ver is None
            else op.base_version == current_ver
        )
        if not version_matches:
            return self._record_conflict_and_ledger(
                batch_id=batch.id,
                assignment=assignment,
                op=op,
                op_fp=op_fp,
                reason_code="VERSION_MISMATCH",
                message=(
                    f"Version mismatch (client base_version={op.base_version}, "
                    f"server version={current_ver})."
                ),
                server_snapshot=server_snap,
            )

        try:
            with self.db.begin_nested():
                if op.op_type == "RESULT_UPSERT":
                    saved = self.scoring.apply_result_in_tx(
                        ctx,
                        assignment,
                        criterion,
                        task,
                        score=op.score,
                        outcome=op.outcome,
                        observation=op.observation,
                        version=op.base_version,
                        client_id=op.client_id,
                        device_id=device_id,
                        flags_override=(op.is_borderline, op.needs_more_evidence),
                    )
                else:
                    saved = self.scoring.apply_flags_in_tx(
                        ctx,
                        assignment,
                        criterion,
                        task,
                        is_borderline=op.is_borderline,
                        needs_more_evidence=op.needs_more_evidence,
                        version=op.base_version,
                        client_id=op.client_id,
                        device_id=device_id,
                    )
                ver_after = saved.version
        except ConflictError as exc:
            return self._record_conflict_and_ledger(
                batch_id=batch.id,
                assignment=assignment,
                op=op,
                op_fp=op_fp,
                reason_code="VERSION_MISMATCH",
                message=exc.message,
                server_snapshot=server_snap,
            )
        except AppError as exc:
            return self._record_op_ledger(
                batch_id=batch.id,
                assignment_id=assignment.id,
                op=op,
                op_fp=op_fp,
                outcome="REJECTED",
                reason_code="INVALID_VALUE",
                message=exc.message,
            )

        return self._record_op_ledger(
            batch_id=batch.id,
            assignment_id=assignment.id,
            op=op,
            op_fp=op_fp,
            outcome="APPLIED",
            server_version_after=ver_after,
        )

    def _handle_observation_op(
        self,
        *,
        ctx: RequestContext,
        batch: SyncBatch,
        assignment: AssessmentAssignment,
        op: SyncOperationIn,
        op_fp: str,
        device_id: str,
        task_by_id: dict[int, AssessmentTask],
        task_by_nos: dict[int, AssessmentTask],
        criterion_map: dict[int, PerformanceCriterion],
    ) -> SyncOperationResultRead:
        raw_text = op.observation or ""
        clean_text = raw_text.strip()
        if not clean_text or len(clean_text) > _OBSERVATION_MAX_LENGTH:
            return self._record_op_ledger(
                batch_id=batch.id,
                assignment_id=assignment.id,
                op=op,
                op_fp=op_fp,
                outcome="REJECTED",
                reason_code="INVALID_VALUE",
                message=(
                    "Observation text must be between 1 and "
                    f"{_OBSERVATION_MAX_LENGTH} characters."
                ),
            )

        task = task_by_id.get(op.task_id) if op.task_id is not None else None
        if task is None or task.nos_id not in task_by_nos:
            return self._record_op_ledger(
                batch_id=batch.id,
                assignment_id=assignment.id,
                op=op,
                op_fp=op_fp,
                outcome="REJECTED",
                reason_code="CRITERION_NOT_IN_VERSION",
                message="Task does not belong to this assessment assignment.",
            )

        criterion: PerformanceCriterion | None = None
        if op.criterion_id is not None:
            criterion = criterion_map.get(op.criterion_id)
            if criterion is None or criterion.nos_id != task.nos_id:
                return self._record_op_ledger(
                    batch_id=batch.id,
                    assignment_id=assignment.id,
                    op=op,
                    op_fp=op_fp,
                    outcome="REJECTED",
                    reason_code="CRITERION_NOT_IN_VERSION",
                    message="Criterion does not belong to this assignment task's NOS.",
                )

        if assignment.status != "IN_PROGRESS":
            reason_code = (
                "ASSIGNMENT_SUBMITTED"
                if assignment.status in _SUBMITTED_LATER_STATUSES
                else "ASSIGNMENT_NOT_IN_PROGRESS"
            )
            return self._record_conflict_and_ledger(
                batch_id=batch.id,
                assignment=assignment,
                op=op,
                op_fp=op_fp,
                reason_code=reason_code,
                message=f"Observations cannot be added while assignment is '{assignment.status}'.",
                server_snapshot={"assignment_status": assignment.status},
            )

        try:
            with self.db.begin_nested():
                self.scoring.apply_observation_in_tx(
                    ctx,
                    assignment,
                    task,
                    criterion,
                    text=clean_text,
                    client_id=op.client_id,
                    device_id=device_id,
                )
        except (AppError, ConflictError) as exc:
            return self._record_op_ledger(
                batch_id=batch.id,
                assignment_id=assignment.id,
                op=op,
                op_fp=op_fp,
                outcome="REJECTED",
                reason_code="INVALID_VALUE",
                message=exc.message,
            )

        return self._record_op_ledger(
            batch_id=batch.id,
            assignment_id=assignment.id,
            op=op,
            op_fp=op_fp,
            outcome="APPLIED",
        )

    def pull_assignment(
        self, ctx: RequestContext, assignment_id: int
    ) -> SyncPullResponse:
        assignment = self.assessment_repo.get_by_id(assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_sync_assessor(ctx, assignment)

        # CANCELLED assignments return ONLY status metadata (zero results or observations).
        if assignment.status == "CANCELLED":
            results_out: list[AssessmentResult] = []
            obs_out: list[AssessorObservation] = []
        else:
            results_out = list(
                self.db.scalars(
                    select(AssessmentResult)
                    .where(AssessmentResult.assignment_id == assignment.id)
                    .order_by(AssessmentResult.criterion_id.asc())
                ).all()
            )
            obs_out = list(
                self.db.scalars(
                    select(AssessorObservation)
                    .where(AssessorObservation.assignment_id == assignment.id)
                    .order_by(AssessorObservation.created_at.asc(), AssessorObservation.id.asc())
                ).all()
            )

        etag = self._compute_pull_etag(assignment, results_out, obs_out)
        return SyncPullResponse(
            assignment_id=assignment.id,
            status=assignment.status,
            assignment_version=assignment.version,
            etag=etag,
            results=[OfflinePackageResultRead.model_validate(r) for r in results_out],
            observations=[OfflinePackageObservationRead.model_validate(o) for o in obs_out],
        )

    def _to_assessor_conflict_read(
        self,
        row: SyncConflict,
        assignment: AssessmentAssignment,
        criterion_map: dict[int, PerformanceCriterion],
    ) -> SyncConflictAssessorRead:
        crit = criterion_map.get(row.criterion_id) if row.criterion_id is not None else None
        corr_allowed = False
        corr_reason: str | None = None
        if row.op_type != "RESULT_UPSERT":
            corr_reason = (
                "Correction requests apply only to criterion scores or outcomes; "
                "use Keep Server or Discard for observations/flags."
            )
        elif assignment.status != "SUBMITTED_BY_ASSESSOR":
            corr_reason = (
                "Correction requests are allowed only while the assignment is in "
                f"SUBMITTED_BY_ASSESSOR status (current status: {assignment.status})."
            )
        else:
            has_existing = (
                row.criterion_id is not None
                and self.db.scalar(
                    select(AssessmentResult.id).where(
                        AssessmentResult.assignment_id == assignment.id,
                        AssessmentResult.criterion_id == row.criterion_id,
                    )
                )
                is not None
            )
            if not has_existing:
                corr_reason = (
                    "No submitted server result exists for this criterion; "
                    "only Keep Server or Discard can resolve this conflict."
                )
            else:
                corr_allowed = True

        return SyncConflictAssessorRead(
            id=row.id,
            assignment_id=row.assignment_id,
            criterion_id=row.criterion_id,
            task_id=row.task_id,
            criterion_code=crit.criterion_code if crit else None,
            criterion_description=crit.description if crit else None,
            assignment_status=assignment.status,
            op_type=row.op_type,
            client_id=row.client_id,
            reason_code=row.reason_code,
            server_snapshot=row.server_snapshot,
            client_snapshot=row.client_snapshot,
            status=row.status,
            resolution=row.resolution,
            resolved_by=row.resolved_by,
            resolved_at=row.resolved_at,
            resolution_note=row.resolution_note,
            correction_allowed=corr_allowed,
            correction_blocked_reason=corr_reason,
            created_at=row.created_at,
        )

    def list_conflicts(
        self,
        ctx: RequestContext,
        *,
        assignment_id: int | None = None,
        status_filter: str | None = None,
    ) -> list[SyncConflictAssessorRead] | list[SyncConflictAdminRead]:
        stmt = select(SyncConflict).order_by(SyncConflict.created_at.desc(), SyncConflict.id.desc())
        if assignment_id is not None:
            stmt = stmt.where(SyncConflict.assignment_id == assignment_id)
        if status_filter:
            stmt = stmt.where(SyncConflict.status == status_filter)

        if ctx.user.role == "ADMIN":
            rows = list(self.db.scalars(stmt).all())
            return [SyncConflictAdminRead.model_validate(r) for r in rows]

        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Workers cannot view sync conflicts.")

        assessor = self.assessor_repo.get_by_user_id(ctx.user.id)
        if assessor is None or not assessor.active:
            raise ForbiddenError("Active assessor profile required.")

        if assignment_id is not None:
            assignment = self.assessment_repo.get_by_id(assignment_id)
            if assignment is None:
                raise NotFoundError("Assessment assignment not found.")
            self._require_sync_assessor(ctx, assignment)
            rows = list(self.db.scalars(stmt).all())
            _, _, crit_map = self._load_tree_maps(assignment)
            return [self._to_assessor_conflict_read(r, assignment, crit_map) for r in rows]

        # All assignments belonging to this assessor (where still accessible)
        assn_rows = list(
            self.db.scalars(
                select(AssessmentAssignment).where(
                    AssessmentAssignment.assessor_id == assessor.id
                )
            ).all()
        )
        accessible_map: dict[int, AssessmentAssignment] = {}
        for assn in assn_rows:
            if assn.status not in _PULL_ALLOWED_STATUSES:
                continue
            if assn.status == "CANCELLED" or is_assessor_assigned_to_worker(
                self.db, assessor_user_id=ctx.user.id, worker_id=assn.worker_id
            ):
                accessible_map[assn.id] = assn

        if not accessible_map:
            return []

        stmt = stmt.where(SyncConflict.assignment_id.in_(list(accessible_map.keys())))
        rows = list(self.db.scalars(stmt).all())
        crit_cache: dict[int, dict[int, PerformanceCriterion]] = {}
        out: list[SyncConflictAssessorRead] = []
        for row in rows:
            assn = accessible_map[row.assignment_id]
            if assn.id not in crit_cache:
                _, _, crit_cache[assn.id] = self._load_tree_maps(assn)
            out.append(self._to_assessor_conflict_read(row, assn, crit_cache[assn.id]))
        return out

    def list_admin_batches(
        self,
        ctx: RequestContext,
        *,
        assignment_id: int | None = None,
        limit: int = 50,
    ) -> list[SyncBatchAdminRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Admin role required to inspect sync batches.")
        stmt = (
            select(SyncBatch)
            .order_by(SyncBatch.received_at.desc(), SyncBatch.id.desc())
            .limit(min(200, max(1, limit)))
        )
        if assignment_id is not None:
            stmt = stmt.where(SyncBatch.assignment_id == assignment_id)
        rows = list(self.db.scalars(stmt).all())
        return [SyncBatchAdminRead.model_validate(r) for r in rows]

    def resolve_conflict(
        self,
        ctx: RequestContext,
        conflict_id: int,
        payload: SyncConflictResolveRequest,
    ) -> SyncConflictResolveResponse:
        if ctx.user.role != "ASSESSOR":
            raise ForbiddenError("Only the assigned assessor can resolve sync conflicts.")

        conflict = self.db.scalar(
            select(SyncConflict).where(SyncConflict.id == conflict_id).with_for_update()
        )
        if conflict is None:
            raise NotFoundError("Sync conflict not found.")

        assignment = self.assessment_repo.get_by_id_for_update(conflict.assignment_id)
        if assignment is None:
            raise NotFoundError("Assessment assignment not found.")
        self._require_sync_assessor(ctx, assignment)

        _, task_by_nos, crit_map = self._load_tree_maps(assignment)
        task_by_id = {t.id: t for t in assignment.tasks}

        # Idempotent replay if already resolved with the same resolution
        if conflict.status == "RESOLVED":
            if conflict.resolution == payload.resolution:
                return SyncConflictResolveResponse(
                    conflict=self._to_assessor_conflict_read(conflict, assignment, crit_map),
                    replayed=True,
                )
            raise ConflictError(
                f"Conflict #{conflict.id} was already resolved with '{conflict.resolution}'."
            )

        clean_note = payload.note.strip() if payload.note else None
        if payload.resolution in ("APPLY_LOCAL_AS_NEW", "CORRECTION_REQUESTED") and (
            not clean_note or len(clean_note) < 3
        ):
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"A written note of at least 3 characters is required for {payload.resolution}.",
            )

        now = datetime.now(UTC)
        server_ver_after: int | None = None
        correction_id: int | None = None
        extra_audit: dict[str, Any] = {
            "conflict_id": conflict.id,
            "original_client_id": str(conflict.client_id),
            "resolution": payload.resolution,
        }

        if payload.resolution == "APPLY_LOCAL_AS_NEW":
            if assignment.status != "IN_PROGRESS":
                raise ConflictError(
                    "APPLY_LOCAL_AS_NEW is only allowed while assessment is IN_PROGRESS "
                    f"(current status: {assignment.status})."
                )
            if conflict.op_type == "OBSERVATION_APPEND":
                raw_task_id = conflict.task_id or conflict.client_snapshot.get("task_id")
                task = task_by_id.get(raw_task_id) if isinstance(raw_task_id, int) else None
                crit = crit_map.get(conflict.criterion_id) if conflict.criterion_id else None
                if task is None or task.nos_id not in task_by_nos:
                    raise NotFoundError("Task is not part of this assignment.")
                obs_text = str(conflict.client_snapshot.get("text") or "").strip()
                new_cid = uuid.uuid4()
                self.scoring.apply_observation_in_tx(
                    ctx,
                    assignment,
                    task,
                    crit,
                    text=obs_text,
                    client_id=new_cid,
                    device_id="conflict-resolve",
                )
                extra_audit["new_client_id"] = str(new_cid)
            else:
                if conflict.criterion_id is None:
                    raise AppError(422, "VALIDATION_ERROR", "Missing criterion_id on conflict.")
                crit = crit_map.get(conflict.criterion_id)
                task = task_by_nos.get(crit.nos_id) if crit is not None else None
                if crit is None or task is None:
                    raise NotFoundError("Criterion no longer exists on this assignment.")

                current_res = self.db.scalar(
                    select(AssessmentResult).where(
                        AssessmentResult.assignment_id == assignment.id,
                        AssessmentResult.criterion_id == crit.id,
                    )
                )
                current_ver = current_res.version if current_res is not None else None
                expected_ver_at_conflict = conflict.server_snapshot.get("version")

                if current_ver != expected_ver_at_conflict:
                    # Server value changed again between conflict detection and resolution:
                    # supersede the old conflict, create a fresh OPEN conflict before 409.
                    fresh = SyncConflict(
                        assignment_id=assignment.id,
                        criterion_id=crit.id,
                        task_id=task.id,
                        op_type=conflict.op_type,
                        client_id=conflict.client_id,
                        reason_code="VERSION_MISMATCH",
                        server_snapshot=_server_result_snapshot(assignment, current_res),
                        client_snapshot=conflict.client_snapshot,
                        status="OPEN",
                        created_at=now,
                    )
                    self.db.add(fresh)
                    conflict.status = "RESOLVED"
                    conflict.resolution = "DISCARDED"
                    conflict.resolved_by = ctx.user.id
                    conflict.resolved_at = now
                    conflict.resolution_note = "Superseded by newer server version."
                    self.db.flush()
                    self.audit.log(
                        actor_id=ctx.user.id,
                        action="SYNC_CONFLICT_SUPERSEDED",
                        entity="sync_conflict",
                        entity_id=conflict.id,
                        old={"expected_version": expected_ver_at_conflict},
                        new={
                            "assignment_id": assignment.id,
                            "fresh_conflict_id": fresh.id,
                            "current_version": current_ver,
                        },
                        ip=ctx.ip,
                        device=ctx.device,
                    )
                    self.db.commit()
                    raise ConflictError(
                        "Server value changed again while resolving. "
                        "A fresh conflict has been recorded.",
                        details={"fresh_conflict_id": fresh.id},
                    )

                new_cid = uuid.uuid4()
                extra_audit["new_client_id"] = str(new_cid)
                raw_score = conflict.client_snapshot.get("score")
                dec_score = Decimal(str(raw_score)) if raw_score is not None else None
                if conflict.op_type == "RESULT_UPSERT":
                    saved = self.scoring.apply_result_in_tx(
                        ctx,
                        assignment,
                        crit,
                        task,
                        score=dec_score,
                        outcome=cast(str | None, conflict.client_snapshot.get("outcome")),
                        observation=cast(
                            str | None, conflict.client_snapshot.get("observation")
                        ),
                        version=current_ver,
                        client_id=new_cid,
                        device_id="conflict-resolve",
                        flags_override=(
                            bool(conflict.client_snapshot.get("is_borderline", False)),
                            bool(conflict.client_snapshot.get("needs_more_evidence", False)),
                        ),
                        audit_extra={
                            "original_client_id": str(conflict.client_id),
                            "new_client_id": str(new_cid),
                            "resolution": "APPLY_LOCAL_AS_NEW",
                        },
                    )
                else:
                    saved = self.scoring.apply_flags_in_tx(
                        ctx,
                        assignment,
                        crit,
                        task,
                        is_borderline=bool(conflict.client_snapshot.get("is_borderline", False)),
                        needs_more_evidence=bool(
                            conflict.client_snapshot.get("needs_more_evidence", False)
                        ),
                        version=current_ver,
                        client_id=new_cid,
                        device_id="conflict-resolve",
                    )
                server_ver_after = saved.version

        elif payload.resolution == "CORRECTION_REQUESTED":
            if conflict.op_type != "RESULT_UPSERT" or conflict.criterion_id is None:
                raise ConflictError(
                    "Correction requests can only be created from score or outcome conflicts."
                )
            crit = crit_map.get(conflict.criterion_id)
            if crit is None:
                raise NotFoundError("Criterion does not exist on this qualification version.")
            raw_score = conflict.client_snapshot.get("score")
            dec_score = Decimal(str(raw_score)) if raw_score is not None else None
            correction = self.scoring.apply_correction_in_tx(
                ctx,
                assignment,
                crit,
                new_score=dec_score,
                new_outcome=cast(str | None, conflict.client_snapshot.get("outcome")),
                reason=clean_note or "",
                audit_extra={
                    "conflict_id": conflict.id,
                    "original_client_id": str(conflict.client_id),
                },
            )
            correction_id = correction.id
            extra_audit["correction_id"] = correction.id

        conflict.status = "RESOLVED"
        conflict.resolution = payload.resolution
        conflict.resolved_by = ctx.user.id
        conflict.resolved_at = now
        conflict.resolution_note = clean_note
        self.db.flush()

        # Audit entry records ONLY IDs, resolution, and metadata (zero raw snapshots or text).
        self.audit.log(
            actor_id=ctx.user.id,
            action="SYNC_CONFLICT_RESOLVED",
            entity="sync_conflict",
            entity_id=conflict.id,
            old={"status": "OPEN"},
            new={
                "assignment_id": assignment.id,
                "status": "RESOLVED",
                "server_version_after": server_ver_after,
                **extra_audit,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(conflict)

        return SyncConflictResolveResponse(
            conflict=self._to_assessor_conflict_read(conflict, assignment, crit_map),
            server_version_after=server_ver_after,
            correction_id=correction_id,
            replayed=False,
        )
