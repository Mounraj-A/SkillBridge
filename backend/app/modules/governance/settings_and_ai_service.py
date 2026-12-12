"""
Validated System Settings & AI Monitoring Governance Service (P25, Overrides 6 & 8).

Invariants:
- Security settings enforce hard code-level minimums, require a written reason, write
  before/after AuditLog entries, and explicitly state changes apply to NEW sessions only.
- AI Monitoring endpoints are read/registry-only and NEVER mutate assessment_results,
  evidence, skill_gap_runs, training_plans, assessment_reports, or report_decisions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import asc, desc, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AppError, ForbiddenError, NotFoundError
from app.modules.audit.service import AuditService
from app.modules.governance.ai_logging import seed_ai_model_registry
from app.modules.governance.models import (
    AIEvaluationRecord,
    AIModelRegistry,
    AIRequestDailyRollup,
    AIRequestLog,
    SystemSetting,
)
from app.modules.workers.service import RequestContext


@dataclass(frozen=True)
class SettingDefinition:
    key: str
    value_type: Literal["int", "str"]
    default: int | str
    security_sensitive: bool
    hard_min: int | None
    hard_max: int | None
    description: str


SETTING_DEFINITIONS: dict[str, SettingDefinition] = {
    "password_min_length": SettingDefinition(
        key="password_min_length",
        value_type="int",
        default=8,
        security_sensitive=True,
        hard_min=8,
        hard_max=128,
        description="Minimum password length for new registrations and password resets.",
    ),
    "lockout_max_attempts": SettingDefinition(
        key="lockout_max_attempts",
        value_type="int",
        default=settings.AUTH_MAX_FAILED_ATTEMPTS,
        security_sensitive=True,
        hard_min=3,
        hard_max=20,
        description="Maximum failed login attempts before temporary account lockout.",
    ),
    "lockout_window_minutes": SettingDefinition(
        key="lockout_window_minutes",
        value_type="int",
        default=settings.AUTH_LOCKOUT_MINUTES,
        security_sensitive=True,
        hard_min=5,
        hard_max=1440,
        description="Lockout duration window in minutes after exceeded failed logins.",
    ),
    "access_token_expire_minutes": SettingDefinition(
        key="access_token_expire_minutes",
        value_type="int",
        default=settings.ACCESS_TOKEN_EXPIRE_MINUTES,
        security_sensitive=True,
        hard_min=5,
        hard_max=120,
        description="Access token lifetime in minutes (applies to NEW sessions only).",
    ),
    "refresh_token_expire_days": SettingDefinition(
        key="refresh_token_expire_days",
        value_type="int",
        default=settings.REFRESH_TOKEN_EXPIRE_DAYS,
        security_sensitive=True,
        hard_min=1,
        hard_max=90,
        description="Refresh token lifetime in days (applies to NEW sessions only).",
    ),
    "consent_version_label": SettingDefinition(
        key="consent_version_label",
        value_type="str",
        default="v1.0",
        security_sensitive=False,
        hard_min=None,
        hard_max=None,
        description="Current active consent notice version label.",
    ),
    "evidence_quarantine_retention_days": SettingDefinition(
        key="evidence_quarantine_retention_days",
        value_type="int",
        default=settings.RETENTION_QUARANTINE_MIN_DAYS,
        security_sensitive=True,
        hard_min=7,
        hard_max=3650,
        description="Minimum days quarantined files are kept before v1 purge eligibility.",
    ),
    "evidence_derivative_retention_days": SettingDefinition(
        key="evidence_derivative_retention_days",
        value_type="int",
        default=settings.RETENTION_DERIVATIVE_MIN_DAYS,
        security_sensitive=True,
        hard_min=30,
        hard_max=3650,
        description="Minimum days superseded derivative media copies are retained.",
    ),
    "sync_conflict_retention_days": SettingDefinition(
        key="sync_conflict_retention_days",
        value_type="int",
        default=settings.SYNC_CONFLICT_RETENTION_DAYS,
        security_sensitive=False,
        hard_min=30,
        hard_max=3650,
        description="Minimum days resolved sync conflict snapshots are retained.",
    ),
    "small_cell_threshold": SettingDefinition(
        key="small_cell_threshold",
        value_type="int",
        default=settings.SMALL_CELL_THRESHOLD,
        security_sensitive=False,
        hard_min=3,
        hard_max=50,
        description="Distinct-person threshold below which analytics groups are suppressed.",
    ),
    "analytics_cache_ttl_seconds": SettingDefinition(
        key="analytics_cache_ttl_seconds",
        value_type="int",
        default=settings.ANALYTICS_CACHE_TTL_SECONDS,
        security_sensitive=False,
        hard_min=30,
        hard_max=3600,
        description="TTL in seconds for cached admin aggregate analytics payloads.",
    ),
    "correction_expiry_days": SettingDefinition(
        key="correction_expiry_days",
        value_type="int",
        default=settings.CORRECTION_EXPIRY_DAYS,
        security_sensitive=False,
        hard_min=1,
        hard_max=90,
        description="Days before an undecided correction request expires automatically.",
    ),
    "notification_default_quiet_start": SettingDefinition(
        key="notification_default_quiet_start",
        value_type="str",
        default="21:00",
        security_sensitive=False,
        hard_min=None,
        hard_max=None,
        description="Default non-urgent notification quiet hours start (HH:MM Asia/Kolkata).",
    ),
    "notification_default_quiet_end": SettingDefinition(
        key="notification_default_quiet_end",
        value_type="str",
        default="07:00",
        security_sensitive=False,
        hard_min=None,
        hard_max=None,
        description="Default non-urgent notification quiet hours end (HH:MM Asia/Kolkata).",
    ),
}


class SystemSettingItem(BaseModel):
    key: str
    value: int | str
    value_type: str
    security_sensitive: bool
    hard_min: int | None = None
    hard_max: int | None = None
    description: str
    updated_by: int | None = None
    updated_at: datetime | None = None


class SystemSettingsResponse(BaseModel):
    security_notice: str
    settings: list[SystemSettingItem]


class SettingUpdateRequest(BaseModel):
    value: int | str
    reason: str | None = Field(default=None, max_length=500)


class SettingsService:
    """Validated system settings service with hard bounds and security audit trails."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.audit = AuditService(db)

    def list_settings(self, ctx: RequestContext) -> SystemSettingsResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can read system settings.")

        stored = {
            r.key: r
            for r in self.db.scalars(select(SystemSetting)).all()
        }
        items: list[SystemSettingItem] = []
        for defn in SETTING_DEFINITIONS.values():
            row = stored.get(defn.key)
            val = row.value_json.get("value", defn.default) if row else defn.default
            items.append(
                SystemSettingItem(
                    key=defn.key,
                    value=val,
                    value_type=defn.value_type,
                    security_sensitive=defn.security_sensitive,
                    hard_min=defn.hard_min,
                    hard_max=defn.hard_max,
                    description=defn.description,
                    updated_by=row.updated_by if row else None,
                    updated_at=row.updated_at if row else None,
                )
            )
        return SystemSettingsResponse(
            security_notice=(
                "Security and session lifetime changes apply to NEW sessions only; "
                "existing issued tokens keep their original claims."
            ),
            settings=items,
        )

    def update_setting(
        self, ctx: RequestContext, key: str, payload: SettingUpdateRequest
    ) -> SystemSettingItem:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can modify system settings.")
        defn = SETTING_DEFINITIONS.get(key)
        if defn is None:
            raise NotFoundError(f"Unknown system setting '{key}'.")

        validated_val: int | str
        if defn.value_type == "int":
            if isinstance(payload.value, bool):
                raise AppError(422, "VALIDATION_ERROR", f"{key} must be an integer.")
            try:
                int_val = int(payload.value)
            except (TypeError, ValueError) as exc:
                raise AppError(422, "VALIDATION_ERROR", f"{key} must be an integer.") from exc
            if defn.hard_min is not None and int_val < defn.hard_min:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    f"{key} cannot be set below code-level hard minimum {defn.hard_min}.",
                )
            if defn.hard_max is not None and int_val > defn.hard_max:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    f"{key} cannot exceed hard maximum {defn.hard_max}.",
                )
            validated_val = int_val
        else:
            s_val = str(payload.value).strip()
            if not s_val or len(s_val) > 64:
                raise AppError(422, "VALIDATION_ERROR", f"{key} must be 1..64 characters.")
            if key.startswith("notification_default_quiet"):
                parts = s_val.split(":")
                if (
                    len(parts) != 2
                    or not parts[0].isdigit()
                    or not parts[1].isdigit()
                    or not (0 <= int(parts[0]) <= 23 and 0 <= int(parts[1]) <= 59)
                ):
                    raise AppError(422, "VALIDATION_ERROR", f"{key} must use HH:MM 24h format.")
                s_val = f"{int(parts[0]):02d}:{int(parts[1]):02d}"
            validated_val = s_val

        clean_reason = (payload.reason or "").strip()
        if defn.security_sensitive and len(clean_reason) < 5:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"Changing security setting '{key}' requires a written reason (>= 5 chars).",
            )

        now = datetime.now(UTC)
        row = self.db.scalar(
            select(SystemSetting).where(SystemSetting.key == key).with_for_update()
        )
        old_val = row.value_json.get("value") if row else defn.default

        if row is None:
            row = SystemSetting(
                key=key,
                value_json={"value": validated_val},
                category="security" if defn.security_sensitive else "governance",
                is_security=defn.security_sensitive,
                updated_by=ctx.user.id,
                updated_at=now,
            )
            self.db.add(row)
        else:
            row.value_json = {"value": validated_val}
            row.is_security = defn.security_sensitive
            row.updated_by = ctx.user.id
            row.updated_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="ADMIN_SETTING_UPDATED",
            entity="system_setting",
            entity_id=key,
            old={"value": old_val},
            new={
                "value": validated_val,
                "security_sensitive": defn.security_sensitive,
                "reason_provided": bool(clean_reason),
                "applies_to_new_sessions_only": defn.security_sensitive,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(row)
        return SystemSettingItem(
            key=defn.key,
            value=validated_val,
            value_type=defn.value_type,
            security_sensitive=defn.security_sensitive,
            hard_min=defn.hard_min,
            hard_max=defn.hard_max,
            description=defn.description,
            updated_by=row.updated_by,
            updated_at=row.updated_at,
        )


# ---------------------------------------------------------------------------
# AI Registry & Monitoring Service (read/monitoring only)
# ---------------------------------------------------------------------------


class AIModelRead(BaseModel):
    id: int
    name: str
    kind: str
    version: str
    description: str
    status: str
    config_hash: str
    registered_at: datetime
    retired_at: datetime | None = None


class AIModelListResponse(BaseModel):
    monitoring_only_statement: str
    log_retention_days: int
    models: list[AIModelRead]


class AIComponentMetricItem(BaseModel):
    component: str
    total_requests: int
    ok_count: int
    error_count: int
    timeout_count: int
    consent_blocked_count: int
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    avg_latency_ms: float | None = None


class AIMetricsResponse(BaseModel):
    period_days: int
    log_retention_days: int
    monitoring_only_statement: str
    components: list[AIComponentMetricItem]


class AIEvaluationCreateRequest(BaseModel):
    model_id: int = Field(..., ge=1)
    name: str = Field(..., min_length=2, max_length=160)
    dataset_label: str = Field(..., min_length=2, max_length=128)
    metrics: dict[str, float] = Field(default_factory=dict)
    is_synthetic: bool = False
    notes: str | None = Field(default=None, max_length=500)


class AIEvaluationRead(BaseModel):
    id: int
    model_id: int
    model_name: str | None = None
    name: str
    dataset_label: str
    metrics: dict[str, Any]
    is_synthetic: bool
    notes: str | None = None
    uploaded_by: int
    uploaded_at: datetime


_MONITORING_ONLY_NOTE = (
    "AI governance & monitoring is strictly observational and CANNOT change any "
    "assessment score, evidence verification, skill-gap run, training plan, report, or decision."
)


def _percentile(sorted_vals: list[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 3)
    k = (len(sorted_vals) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 3)
    return round(sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f), 3)


class AIGovernanceService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.audit = AuditService(db)

    def list_models(self, ctx: RequestContext) -> AIModelListResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can access AI governance monitoring.")
        rows = seed_ai_model_registry(self.db)
        self.db.commit()
        return AIModelListResponse(
            monitoring_only_statement=_MONITORING_ONLY_NOTE,
            log_retention_days=settings.AI_REQUEST_LOG_RETENTION_DAYS,
            models=[
                AIModelRead(
                    id=r.id,
                    name=r.name,
                    kind=r.kind,
                    version=r.version,
                    description=r.description,
                    status=r.status,
                    config_hash=r.config_hash,
                    registered_at=r.registered_at,
                    retired_at=r.retired_at,
                )
                for r in rows
            ],
        )

    def retire_model(self, ctx: RequestContext, model_id: int) -> AIModelRead:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can update the AI model registry.")
        row = self.db.scalar(
            select(AIModelRegistry).where(AIModelRegistry.id == model_id).with_for_update()
        )
        if row is None:
            raise NotFoundError("AI model registry entry not found.")
        if row.status == "RETIRED":
            return AIModelRead(
                id=row.id,
                name=row.name,
                kind=row.kind,
                version=row.version,
                description=row.description,
                status=row.status,
                config_hash=row.config_hash,
                registered_at=row.registered_at,
                retired_at=row.retired_at,
            )
        row.status = "RETIRED"
        row.retired_at = datetime.now(UTC)
        self.audit.log(
            actor_id=ctx.user.id,
            action="AI_MODEL_RETIRED",
            entity="ai_model_registry",
            entity_id=row.id,
            old={"status": "ACTIVE"},
            new={"status": "RETIRED", "name": row.name, "version": row.version},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(row)
        return AIModelRead(
            id=row.id,
            name=row.name,
            kind=row.kind,
            version=row.version,
            description=row.description,
            status=row.status,
            config_hash=row.config_hash,
            registered_at=row.registered_at,
            retired_at=row.retired_at,
        )

    def get_metrics(
        self, ctx: RequestContext, *, period_days: int = 7
    ) -> AIMetricsResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can access AI telemetry metrics.")
        days = max(1, min(90, int(period_days)))
        since_dt = datetime.now(UTC) - timedelta(days=days)
        since_date: date = since_dt.date()

        rollup_rows = self.db.execute(
            select(
                AIRequestDailyRollup.component,
                AIRequestDailyRollup.outcome,
                func.sum(AIRequestDailyRollup.request_count),
                func.sum(AIRequestDailyRollup.total_latency_ms),
            )
            .where(AIRequestDailyRollup.bucket_date >= since_date)
            .group_by(AIRequestDailyRollup.component, AIRequestDailyRollup.outcome)
        ).all()

        counts_by_comp: dict[str, dict[str, int]] = {}
        total_lat_by_comp: dict[str, float] = {}
        for comp, outcome, cnt, tot_lat in rollup_rows:
            comp_s = str(comp)
            d = counts_by_comp.setdefault(
                comp_s, {"OK": 0, "ERROR": 0, "TIMEOUT": 0, "CONSENT_BLOCKED": 0}
            )
            d[str(outcome)] = d.get(str(outcome), 0) + int(cnt or 0)
            total_lat_by_comp[comp_s] = total_lat_by_comp.get(comp_s, 0.0) + float(
                tot_lat or 0.0
            )

        raw_logs = self.db.execute(
            select(AIRequestLog.component, AIRequestLog.latency_ms)
            .where(AIRequestLog.created_at >= since_dt)
            .order_by(asc(AIRequestLog.component), asc(AIRequestLog.latency_ms))
        ).all()
        latencies_by_comp: dict[str, list[float]] = {}
        for comp, lat in raw_logs:
            latencies_by_comp.setdefault(str(comp), []).append(float(lat))

        components: list[AIComponentMetricItem] = []
        for comp_name in sorted(counts_by_comp.keys()):
            outcomes = counts_by_comp[comp_name]
            total_req = sum(outcomes.values())
            lats = latencies_by_comp.get(comp_name, [])
            avg_lat = (
                round(total_lat_by_comp[comp_name] / total_req, 3)
                if total_req > 0
                else None
            )
            components.append(
                AIComponentMetricItem(
                    component=comp_name,
                    total_requests=total_req,
                    ok_count=outcomes.get("OK", 0),
                    error_count=outcomes.get("ERROR", 0),
                    timeout_count=outcomes.get("TIMEOUT", 0),
                    consent_blocked_count=outcomes.get("CONSENT_BLOCKED", 0),
                    p50_latency_ms=_percentile(lats, 0.50),
                    p95_latency_ms=_percentile(lats, 0.95),
                    avg_latency_ms=avg_lat,
                )
            )

        return AIMetricsResponse(
            period_days=days,
            log_retention_days=settings.AI_REQUEST_LOG_RETENTION_DAYS,
            monitoring_only_statement=_MONITORING_ONLY_NOTE,
            components=components,
        )

    def list_evaluations(
        self, ctx: RequestContext, *, include_synthetic: bool = True
    ) -> list[AIEvaluationRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can view AI evaluation records.")
        stmt = (
            select(AIEvaluationRecord, AIModelRegistry.name)
            .join(AIModelRegistry, AIModelRegistry.id == AIEvaluationRecord.model_id)
            .order_by(desc(AIEvaluationRecord.id))
        )
        if not include_synthetic:
            stmt = stmt.where(AIEvaluationRecord.is_synthetic.is_(False))
        rows = self.db.execute(stmt.limit(100)).all()
        return [
            AIEvaluationRead(
                id=ev.id,
                model_id=ev.model_id,
                model_name=m_name,
                name=ev.name,
                dataset_label=ev.dataset_label,
                metrics=dict(ev.metrics or {}),
                is_synthetic=ev.is_synthetic,
                notes=ev.notes,
                uploaded_by=ev.uploaded_by,
                uploaded_at=ev.uploaded_at,
            )
            for ev, m_name in rows
        ]

    def create_evaluation(
        self, ctx: RequestContext, payload: AIEvaluationCreateRequest
    ) -> AIEvaluationRead:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins can upload AI evaluation records.")
        model = self.db.scalar(
            select(AIModelRegistry).where(AIModelRegistry.id == payload.model_id)
        )
        if model is None:
            raise NotFoundError("Target AI model registry entry not found.")

        clean_notes = payload.notes.strip() if payload.notes else None
        ev = AIEvaluationRecord(
            model_id=model.id,
            name=payload.name.strip(),
            dataset_label=payload.dataset_label.strip(),
            metrics=payload.metrics,
            is_synthetic=payload.is_synthetic,
            notes=clean_notes,
            uploaded_by=ctx.user.id,
        )
        self.db.add(ev)
        self.db.flush()
        self.audit.log(
            actor_id=ctx.user.id,
            action="AI_EVALUATION_RECORDED",
            entity="ai_evaluation_record",
            entity_id=ev.id,
            old=None,
            new={
                "model_id": model.id,
                "is_synthetic": ev.is_synthetic,
                "metric_keys": sorted(payload.metrics.keys()),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(ev)
        return AIEvaluationRead(
            id=ev.id,
            model_id=ev.model_id,
            model_name=model.name,
            name=ev.name,
            dataset_label=ev.dataset_label,
            metrics=dict(ev.metrics or {}),
            is_synthetic=ev.is_synthetic,
            notes=ev.notes,
            uploaded_by=ev.uploaded_by,
            uploaded_at=ev.uploaded_at,
        )
