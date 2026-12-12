"""
Safe Data Retention Job Engine (P25, Override 5).

Strict v1 categories ONLY:
1. expired_upload_sessions
2. quarantined_files_expired
3. superseded_derivatives (playback/thumbnails ONLY; NEVER evidence originals)
4. resolved_sync_conflicts
5. old_synced_operations (outcome IN ('APPLIED', 'DUPLICATE'))
6. old_notification_deliveries (SENT / SUPPRESSED / FAILED metadata)

Explicitly NEVER touches:
- Worker documents, active/verified evidence originals (`storage_key`), or report PDFs
- Non-terminal assessments (only terminal APPROVED / REJECTED / REASSESSMENT_REQUIRED / CANCELLED)
- Records under OPEN/UNDER_REVIEW appeals or PENDING/APPROVED correction requests
- Reports, decisions, audit_logs, consents
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AppError, ConflictError, ForbiddenError, NotFoundError
from app.core.storage import ObjectStorage
from app.modules.appeals.models import WorkerAppeal
from app.modules.assessments.models import AssessmentAssignment
from app.modules.audit.service import AuditService
from app.modules.evidence.models import Evidence, UploadSession
from app.modules.governance.models import CorrectionRequest, RetentionRun, SystemSetting
from app.modules.notifications.models import NotificationDelivery
from app.modules.sync.models import SyncConflict, SyncOperation
from app.modules.workers.service import RequestContext

RETENTION_CONFIRMATION_PHRASE = "CONFIRM PERMANENT RETENTION DELETE"
TERMINAL_ASSN_STATUSES = ("APPROVED", "REJECTED", "REASSESSMENT_REQUIRED", "CANCELLED")

V1_CATEGORIES = (
    "expired_upload_sessions",
    "quarantined_files_expired",
    "superseded_derivatives",
    "resolved_sync_conflicts",
    "old_synced_operations",
    "old_notification_deliveries",
)


class RetentionRunRequest(BaseModel):
    mode: Literal["DRY_RUN", "EXECUTE"] = "DRY_RUN"
    categories: list[str] | None = None
    dry_run_id: int | None = Field(default=None, ge=1)
    confirmation_token: str | None = Field(default=None, max_length=128)
    confirmation_phrase: str | None = Field(default=None, max_length=128)
    recent_backup_confirmed: bool = False
    reason: str | None = Field(default=None, max_length=500)
    max_rows: int | None = Field(default=None, ge=1, le=5000)


class RetentionApproveRequest(BaseModel):
    reason: str = Field(..., min_length=5, max_length=500)


class RetentionRunRead(BaseModel):
    id: int
    started_by: int
    mode: str
    status: str
    scope: dict[str, Any]
    counts: dict[str, Any]
    confirmation_token: str | None = None
    token_expires_at: datetime | None = None
    approved_by_second_admin: int | None = None
    started_at: datetime
    finished_at: datetime | None = None


class RetentionReportResponse(BaseModel):
    execute_enabled: bool
    environment: str
    allowed_environments: list[str]
    max_rows_per_run: int
    dry_run_max_age_hours: int
    excluded_legal_review_note: str
    supported_categories: list[str]
    runs: list[RetentionRunRead]


def _sign_dry_run_token(*, run_nonce: str, started_by: int, counts: dict[str, int]) -> str:
    msg = f"{run_nonce}:{started_by}:{sorted(counts.items())}".encode()
    return hmac.new(
        settings.JWT_SECRET.encode("utf-8"), msg, hashlib.sha256
    ).hexdigest()


class RetentionService:
    """Dry-run first, dual-control bounded data retention engine."""

    def __init__(self, db: Session, *, storage: ObjectStorage | None = None) -> None:
        self.db = db
        self.storage = storage
        self.audit = AuditService(db)

    def _setting_int(self, key: str, default: int, *, min_val: int) -> int:
        row = self.db.scalar(
            select(SystemSetting.value_json).where(SystemSetting.key == key)
        )
        raw = row.get("value") if isinstance(row, dict) else None
        return max(min_val, int(raw if raw is not None else default))

    def _protected_assignment_ids(self) -> set[int]:
        """Assignments that are non-terminal OR under active appeals/corrections."""
        non_term = {
            int(aid)
            for aid in self.db.scalars(
                select(AssessmentAssignment.id).where(
                    AssessmentAssignment.status.notin_(TERMINAL_ASSN_STATUSES)
                )
            ).all()
        }
        appealed = {
            int(aid)
            for aid in self.db.scalars(
                select(WorkerAppeal.assignment_id).where(
                    WorkerAppeal.status.in_(("OPEN", "UNDER_REVIEW"))
                )
            ).all()
        }
        corrected = {
            int(aid)
            for aid in self.db.scalars(
                select(CorrectionRequest.assignment_id).where(
                    CorrectionRequest.status.in_(("PENDING", "APPROVED"))
                )
            ).all()
        }
        return non_term | appealed | corrected

    def _collect_eligible(
        self, *, categories: list[str], limit: int
    ) -> dict[str, list[Any]]:
        now = datetime.now(UTC)
        protected_assns = self._protected_assignment_ids()

        q_days = self._setting_int(
            "evidence_quarantine_retention_days",
            settings.RETENTION_QUARANTINE_MIN_DAYS,
            min_val=7,
        )
        d_days = self._setting_int(
            "evidence_derivative_retention_days",
            settings.RETENTION_DERIVATIVE_MIN_DAYS,
            min_val=30,
        )
        sc_days = self._setting_int(
            "sync_conflict_retention_days",
            settings.SYNC_CONFLICT_RETENTION_DAYS,
            min_val=30,
        )
        so_days = max(30, int(settings.RETENTION_SYNC_OPERATION_DAYS))
        nd_days = max(30, int(settings.RETENTION_NOTIFICATION_DELIVERY_DAYS))

        eligible: dict[str, list[Any]] = {c: [] for c in categories}

        if "expired_upload_sessions" in eligible:
            cutoff_up = now - timedelta(days=1)
            rows = list(
                self.db.execute(
                    select(UploadSession, Evidence.assignment_id, Evidence.storage_key)
                    .join(Evidence, Evidence.id == UploadSession.evidence_id)
                    .where(
                        UploadSession.status.in_(("EXPIRED", "ABORTED")),
                        UploadSession.expires_at < cutoff_up,
                    )
                    .order_by(UploadSession.id.asc())
                    .limit(limit)
                ).all()
            )
            eligible["expired_upload_sessions"] = [
                (us, ev_key)
                for us, assn_id, ev_key in rows
                if int(assn_id) not in protected_assns
            ]

        if "quarantined_files_expired" in eligible:
            cutoff_q = now - timedelta(days=q_days)
            rows_q = list(
                self.db.scalars(
                    select(Evidence)
                    .where(
                        Evidence.scan_status == "INFECTED",
                        Evidence.created_at < cutoff_q,
                    )
                    .order_by(Evidence.id.asc())
                    .limit(limit)
                ).all()
            )
            eligible["quarantined_files_expired"] = [
                r
                for r in rows_q
                if r.assignment_id not in protected_assns
                and (
                    bool(
                        r.storage_key
                        and r.storage_key.startswith(settings.EVIDENCE_QUARANTINE_PREFIX)
                    )
                    or bool((r.flags or {}).get("quarantine_key"))
                )
            ]

        if "superseded_derivatives" in eligible:
            cutoff_d = now - timedelta(days=d_days)
            rows_d = list(
                self.db.scalars(
                    select(Evidence)
                    .where(
                        Evidence.status == "SUPERSEDED",
                        Evidence.created_at < cutoff_d,
                    )
                    .order_by(Evidence.id.asc())
                    .limit(limit)
                ).all()
            )
            eligible["superseded_derivatives"] = [
                r
                for r in rows_d
                if r.assignment_id not in protected_assns
                and (r.playback_key is not None or bool(r.thumbnail_keys))
            ]

        if "resolved_sync_conflicts" in eligible:
            cutoff_sc = now - timedelta(days=sc_days)
            rows_sc = list(
                self.db.scalars(
                    select(SyncConflict)
                    .where(
                        SyncConflict.status == "RESOLVED",
                        SyncConflict.resolved_at.is_not(None),
                        SyncConflict.resolved_at < cutoff_sc,
                    )
                    .order_by(SyncConflict.id.asc())
                    .limit(limit)
                ).all()
            )
            eligible["resolved_sync_conflicts"] = [
                r for r in rows_sc if r.assignment_id not in protected_assns
            ]

        if "old_synced_operations" in eligible:
            cutoff_so = now - timedelta(days=so_days)
            rows_so = list(
                self.db.scalars(
                    select(SyncOperation)
                    .where(
                        SyncOperation.outcome.in_(("APPLIED", "DUPLICATE")),
                        SyncOperation.created_at < cutoff_so,
                    )
                    .order_by(SyncOperation.id.asc())
                    .limit(limit)
                ).all()
            )
            eligible["old_synced_operations"] = [
                r for r in rows_so if r.assignment_id not in protected_assns
            ]

        if "old_notification_deliveries" in eligible:
            cutoff_nd = now - timedelta(days=nd_days)
            rows_nd = list(
                self.db.scalars(
                    select(NotificationDelivery)
                    .where(
                        NotificationDelivery.status.in_(("SENT", "SUPPRESSED", "FAILED")),
                        NotificationDelivery.queued_at < cutoff_nd,
                    )
                    .order_by(NotificationDelivery.id.asc())
                    .limit(limit)
                ).all()
            )
            eligible["old_notification_deliveries"] = rows_nd

        return eligible

    def _to_read(
        self, row: RetentionRun, *, include_token: bool = False
    ) -> RetentionRunRead:
        scope = dict(row.scope or {})
        max_age_hrs = max(1, int(settings.RETENTION_DRY_RUN_MAX_AGE_HOURS))
        token_expires = (
            row.started_at + timedelta(hours=max_age_hrs)
            if row.mode == "DRY_RUN"
            else None
        )
        return RetentionRunRead(
            id=row.id,
            started_by=row.started_by,
            mode=row.mode,
            status=row.status,
            scope=scope,
            counts=dict(row.counts or {}),
            confirmation_token=row.confirmation_ref if include_token else None,
            token_expires_at=token_expires,
            approved_by_second_admin=scope.get("second_approver_id"),
            started_at=row.started_at,
            finished_at=row.finished_at,
        )

    def approve_dry_run(
        self, ctx: RequestContext, run_id: int, payload: RetentionApproveRequest
    ) -> RetentionRunRead:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can approve retention dry-runs.")
        row = self.db.scalar(
            select(RetentionRun).where(RetentionRun.id == run_id).with_for_update()
        )
        if row is None or row.mode != "DRY_RUN":
            raise NotFoundError("Retention DRY_RUN not found.")
        if row.started_by == ctx.user.id:
            raise ForbiddenError(
                "Maker-checker requires a DIFFERENT active ADMIN to approve execution."
            )
        max_age = timedelta(hours=max(1, int(settings.RETENTION_DRY_RUN_MAX_AGE_HOURS)))
        started_utc = (
            row.started_at.replace(tzinfo=UTC)
            if row.started_at.tzinfo is None
            else row.started_at
        )
        if (datetime.now(UTC) - started_utc) >= max_age:
            raise ConflictError("Dry-run has expired (must be under 24 hours old).")

        scope = dict(row.scope or {})
        if scope.get("used_for_execute"):
            raise ConflictError("This dry-run has already been executed.")
        scope["second_approver_id"] = ctx.user.id
        scope["approval_reason"] = payload.reason.strip()
        scope["approved_at"] = datetime.now(UTC).isoformat()
        row.scope = scope

        self.audit.log(
            actor_id=ctx.user.id,
            action="RETENTION_DRY_RUN_APPROVED",
            entity="retention_run",
            entity_id=row.id,
            old=None,
            new={"second_approver_id": ctx.user.id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(row)
        return self._to_read(row)

    def run_retention(
        self, ctx: RequestContext, payload: RetentionRunRequest
    ) -> RetentionRunRead:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins may run data retention jobs.")

        req_cats = payload.categories or list(V1_CATEGORIES)
        invalid_cats = [c for c in req_cats if c not in V1_CATEGORIES]
        if invalid_cats:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Unsupported or excluded v1 retention categories: {', '.join(invalid_cats)}.",
            )

        hard_cap = max(1, int(settings.RETENTION_MAX_ROWS_PER_RUN))
        effective_cap = min(payload.max_rows or hard_cap, hard_cap)
        now = datetime.now(UTC)

        if payload.mode == "DRY_RUN":
            eligible = self._collect_eligible(categories=req_cats, limit=effective_cap)
            counts_map = {cat: len(items) for cat, items in eligible.items()}
            total_eligible = sum(counts_map.values())
            nonce = secrets.token_hex(12)
            token = _sign_dry_run_token(
                run_nonce=nonce, started_by=ctx.user.id, counts=counts_map
            )
            run = RetentionRun(
                started_by=ctx.user.id,
                mode="DRY_RUN",
                scope={
                    "categories": req_cats,
                    "environment": settings.ENVIRONMENT,
                    "max_rows_cap": effective_cap,
                    "nonce": nonce,
                },
                counts={"eligible_by_category": counts_map, "total_eligible": total_eligible},
                status="COMPLETED",
                started_at=now,
                finished_at=datetime.now(UTC),
                confirmation_ref=token,
            )
            self.db.add(run)
            self.db.flush()
            self.audit.log(
                actor_id=ctx.user.id,
                action="RETENTION_DRY_RUN",
                entity="retention_run",
                entity_id=run.id,
                old=None,
                new={"total_eligible": total_eligible, "categories": req_cats},
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()
            self.db.refresh(run)
            return self._to_read(run, include_token=True)

        # MODE == "EXECUTE" -> strict multi-layered safety checks (Override 5)
        if not settings.RETENTION_EXECUTE_ENABLED:
            raise ForbiddenError(
                "Retention EXECUTE is disabled by configuration (RETENTION_EXECUTE_ENABLED=false) "
                "pending legal review of retention periods."
            )
        allowed_envs = {
            e.strip().lower()
            for e in settings.RETENTION_ALLOWED_ENVIRONMENTS.split(",")
            if e.strip()
        }
        if settings.ENVIRONMENT.strip().lower() not in allowed_envs:
            raise ForbiddenError(
                f"Retention EXECUTE is not permitted in ENVIRONMENT='{settings.ENVIRONMENT}'."
            )
        if payload.dry_run_id is None or not payload.confirmation_token:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "EXECUTE requires dry_run_id and confirmation_token from a recent DRY_RUN.",
            )
        if (payload.confirmation_phrase or "").strip() != RETENTION_CONFIRMATION_PHRASE:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"confirmation_phrase must match exactly: '{RETENTION_CONFIRMATION_PHRASE}'.",
            )
        if not payload.recent_backup_confirmed:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "recent_backup_confirmed must be true before executing retention deletion.",
            )
        clean_reason = (payload.reason or "").strip()
        if len(clean_reason) < 10:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "A written reason (at least 10 characters) is required for EXECUTE.",
            )

        dry_run = self.db.scalar(
            select(RetentionRun)
            .where(RetentionRun.id == payload.dry_run_id)
            .with_for_update()
        )
        if dry_run is None or dry_run.mode != "DRY_RUN":
            raise NotFoundError("Referenced DRY_RUN record not found.")

        dry_scope = dict(dry_run.scope or {})
        if dry_scope.get("used_for_execute"):
            raise ConflictError("This DRY_RUN token has already been consumed.")

        started_utc = (
            dry_run.started_at.replace(tzinfo=UTC)
            if dry_run.started_at.tzinfo is None
            else dry_run.started_at
        )
        max_age = timedelta(hours=max(1, int(settings.RETENTION_DRY_RUN_MAX_AGE_HOURS)))
        if (now - started_utc) >= max_age:
            raise ConflictError("Referenced DRY_RUN is older than 24 hours; run a fresh DRY_RUN.")

        if not dry_run.confirmation_ref or not hmac.compare_digest(
            dry_run.confirmation_ref, payload.confirmation_token.strip()
        ):
            raise ForbiddenError("Invalid dry-run confirmation token.")

        second_approver_id = dry_scope.get("second_approver_id")
        if second_approver_id is None or int(second_approver_id) == int(dry_run.started_by):
            raise ForbiddenError(
                "Dual-control requirement not met: a second ADMIN must approve the DRY_RUN first."
            )

        dry_cats = dry_scope.get("categories") or list(V1_CATEGORIES)
        eligible = self._collect_eligible(categories=dry_cats, limit=effective_cap)

        deleted_by_cat: dict[str, int] = {}
        remaining_budget = effective_cap

        for cat in dry_cats:
            if remaining_budget <= 0:
                deleted_by_cat[cat] = 0
                continue
            batch = eligible.get(cat, [])[:remaining_budget]
            deleted_cnt = 0

            if cat == "expired_upload_sessions":
                for us, ev_key in batch:
                    if self.storage is not None and ev_key and us.provider_upload_id:
                        self.storage.abort_multipart_if_present(
                            key=ev_key, upload_id=us.provider_upload_id
                        )
                    self.db.delete(us)
                    deleted_cnt += 1

            elif cat == "quarantined_files_expired":
                for ev in batch:
                    flags_dict = dict(ev.flags or {})
                    q_key = flags_dict.pop("quarantine_key", None) or ev.storage_key
                    if self.storage is not None and q_key:
                        self.storage.delete_object(str(q_key))
                    ev.flags = flags_dict
                    ev.storage_key = None
                    ev.playback_key = None
                    ev.thumbnail_keys = []
                    deleted_cnt += 1

            elif cat == "superseded_derivatives":
                for ev in batch:
                    if self.storage is not None:
                        if ev.playback_key:
                            self.storage.delete_object(ev.playback_key)
                        for tk in ev.thumbnail_keys or []:
                            self.storage.delete_object(tk)
                    # Originals (`storage_key`) are NEVER touched in v1!
                    ev.playback_key = None
                    ev.thumbnail_keys = []
                    deleted_cnt += 1

            elif cat == "resolved_sync_conflicts":
                for sc in batch:
                    self.db.delete(sc)
                    deleted_cnt += 1

            elif cat == "old_synced_operations":
                for so in batch:
                    self.db.delete(so)
                    deleted_cnt += 1

            elif cat == "old_notification_deliveries":
                for nd in batch:
                    self.db.delete(nd)
                    deleted_cnt += 1

            deleted_by_cat[cat] = deleted_cnt
            remaining_budget -= deleted_cnt

        total_deleted = sum(deleted_by_cat.values())
        dry_scope["used_for_execute"] = True
        dry_run.scope = dry_scope

        exec_run = RetentionRun(
            started_by=ctx.user.id,
            mode="EXECUTE",
            scope={
                "dry_run_id": dry_run.id,
                "second_approver_id": second_approver_id,
                "categories": dry_cats,
                "environment": settings.ENVIRONMENT,
                "max_rows_cap": effective_cap,
                "recent_backup_confirmed": True,
                "reason": clean_reason,
            },
            counts={
                "deleted_by_category": deleted_by_cat,
                "total_deleted": total_deleted,
                "capped": remaining_budget <= 0,
            },
            status="COMPLETED",
            started_at=now,
            finished_at=datetime.now(UTC),
            confirmation_ref=None,
        )
        self.db.add(exec_run)
        self.db.flush()

        self.audit.log(
            actor_id=ctx.user.id,
            action="RETENTION_EXECUTED",
            entity="retention_run",
            entity_id=exec_run.id,
            old=None,
            new={
                "dry_run_id": dry_run.id,
                "second_approver_id": second_approver_id,
                "deleted_by_category": deleted_by_cat,
                "total_deleted": total_deleted,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(exec_run)
        return self._to_read(exec_run)

    def get_report(self, ctx: RequestContext) -> RetentionReportResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins may view the retention report.")
        runs = list(
            self.db.scalars(
                select(RetentionRun).order_by(RetentionRun.id.desc()).limit(25)
            ).all()
        )
        allowed_envs = [
            e.strip()
            for e in settings.RETENTION_ALLOWED_ENVIRONMENTS.split(",")
            if e.strip()
        ]
        return RetentionReportResponse(
            execute_enabled=settings.RETENTION_EXECUTE_ENABLED,
            environment=settings.ENVIRONMENT,
            allowed_environments=allowed_envs,
            max_rows_per_run=settings.RETENTION_MAX_ROWS_PER_RUN,
            dry_run_max_age_hours=settings.RETENTION_DRY_RUN_MAX_AGE_HOURS,
            excluded_legal_review_note=(
                "Worker documents, active/verified evidence originals, and official report PDFs "
                "are permanently excluded from v1 retention pending legal retention review."
            ),
            supported_categories=list(V1_CATEGORIES),
            runs=[self._to_read(r) for r in runs],
        )
