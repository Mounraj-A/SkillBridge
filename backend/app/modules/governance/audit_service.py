"""
Read-only sanitized Audit Log viewer, export, and resumable chain verification (P25).

Design invariants:
- `audit_logs` is append-only; the viewer never mutates rows.
- Every view, export, and chain verification itself writes an audit entry.
- Free-text fields inside old_value/new_value are stripped and any string
  resembling an email or phone number is masked before serialization.
- Chain verification operates in resumable ID-range batches (Override 9).
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import String, asc, cast, desc, select
from sqlalchemy.orm import Session

from app.core.exceptions import ForbiddenError
from app.modules.analytics.suppression import csv_formula_safe
from app.modules.audit.models import AuditLog
from app.modules.audit.service import GENESIS_PREV_HASH, AuditService, compute_audit_hash
from app.modules.users.models import Role, User
from app.modules.workers.service import RequestContext

_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_PHONE_RE = re.compile(r"(?<!\d)(\+?\d[\d\s\-().]{5,}\d)(?!\d)")

_FREE_TEXT_KEYS = {
    "reason",
    "note",
    "notes",
    "comment",
    "comments",
    "comment_for_worker",
    "internal_note",
    "description",
    "observation",
    "observations",
    "body",
    "subject",
    "text",
    "response_text",
    "resolution_note",
    "decision_note",
    "decision_reason",
    "message",
    "detail",
    "failure_reason",
    "void_reason",
}


def mask_contact_strings(text_val: str) -> str:
    """Mask emails and phone-like digit sequences inside a string."""
    masked = _EMAIL_RE.sub(r"\1***@\2", text_val)

    def _mask_phone(match: re.Match[str]) -> str:
        raw = match.group(1)
        digits = [ch for ch in raw if ch.isdigit()]
        if len(digits) < 7:
            return raw
        tail = "".join(digits[-4:])
        return f"******{tail}"

    return _PHONE_RE.sub(_mask_phone, masked)


def sanitize_audit_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """
    Remove free-text fields and mask contact patterns recursively so audit logs
    only surface IDs, status codes, enums, timestamps, and aggregate counts.
    """
    if not payload or not isinstance(payload, dict):
        return {}

    def _clean(obj: Any) -> Any:
        if isinstance(obj, dict):
            cleaned: dict[str, Any] = {}
            for k, v in obj.items():
                key_lower = str(k).lower()
                if key_lower in _FREE_TEXT_KEYS:
                    cleaned[str(k)] = "[REDACTED]"
                elif key_lower in ("email", "mobile", "phone", "contact", "target"):
                    cleaned[str(k)] = mask_contact_strings(str(v)) if v else None
                else:
                    cleaned[str(k)] = _clean(v)
            return cleaned
        if isinstance(obj, list):
            return [_clean(item) for item in obj]
        if isinstance(obj, str):
            return mask_contact_strings(obj)
        return obj

    res = _clean(payload)
    return res if isinstance(res, dict) else {}


class AuditViewerItem(BaseModel):
    id: int
    created_at: datetime
    action: str
    entity: str
    entity_id: str | None
    actor_id: str | None
    actor_role: str | None = None
    old_summary: dict[str, Any]
    new_summary: dict[str, Any]
    hash_prefix: str
    prev_hash_prefix: str


class AuditViewerPageResponse(BaseModel):
    items: list[AuditViewerItem]
    limit: int
    direction: Literal["older", "newer"]
    next_cursor_id: int | None = None
    has_more: bool


class AuditChainVerifyRequest(BaseModel):
    from_id: int | None = Field(default=None, ge=1)
    to_id: int | None = Field(default=None, ge=1)
    batch_size: int = Field(default=500, ge=1, le=2000)


class AuditChainVerifyResponse(BaseModel):
    status: Literal["intact", "broken"]
    checked_count: int
    range_start_id: int | None = None
    range_end_id: int | None = None
    next_cursor_id: int | None = None
    has_more: bool = False
    broken_at_id: int | None = None
    reason: str | None = None
    expected_hash_prefix: str | None = None
    actual_hash_prefix: str | None = None
    last_verified_hash_prefix: str | None = None
    external_anchoring_note: str


_ANCHORING_NOTE = (
    "Hash chaining provides tamper-evidence, not tamper-proof guarantees against a "
    "host with raw database write privileges. Anchor periodic tip hashes externally."
)


class AuditViewerService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.audit = AuditService(db)

    def _filtered_stmt(
        self,
        *,
        action: str | None = None,
        entity: str | None = None,
        actor_role: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        entity_id: str | None = None,
    ) -> Any:
        stmt = select(AuditLog)
        if action and action.strip():
            stmt = stmt.where(AuditLog.action.ilike(f"%{action.strip()}%"))
        if entity and entity.strip():
            stmt = stmt.where(AuditLog.entity == entity.strip())
        if entity_id and entity_id.strip():
            stmt = stmt.where(AuditLog.entity_id == entity_id.strip())
        if date_from:
            d0 = datetime.fromisoformat(date_from).date()
            stmt = stmt.where(
                AuditLog.created_at >= datetime.combine(d0, time.min, tzinfo=UTC)
            )
        if date_to:
            d1 = datetime.fromisoformat(date_to).date()
            stmt = stmt.where(
                AuditLog.created_at
                < datetime.combine(d1 + timedelta(days=1), time.min, tzinfo=UTC)
            )
        if actor_role and actor_role.strip():
            role_upper = actor_role.strip().upper()
            role_user_ids_subq = (
                select(cast(User.id, String(64)))
                .join(Role, User.role_id == Role.id)
                .where(Role.name == role_upper)
            )
            stmt = stmt.where(AuditLog.actor_id.in_(role_user_ids_subq))
        return stmt

    def _role_map_for_rows(self, rows: list[AuditLog]) -> dict[str, str]:
        numeric_ids: list[int] = []
        for r in rows:
            if r.actor_id and r.actor_id.isdigit():
                numeric_ids.append(int(r.actor_id))
        if not numeric_ids:
            return {}
        pairs = self.db.execute(
            select(User.id, Role.name)
            .join(Role, User.role_id == Role.id)
            .where(User.id.in_(set(numeric_ids)))
        ).all()
        return {str(uid): str(rname) for uid, rname in pairs}

    def list_audit_events(
        self,
        ctx: RequestContext,
        *,
        action: str | None = None,
        entity: str | None = None,
        actor_role: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        entity_id: str | None = None,
        cursor_id: int | None = None,
        direction: Literal["older", "newer"] = "older",
        limit: int = 50,
    ) -> AuditViewerPageResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins may view the audit trail.")

        capped_limit = max(1, min(100, limit))
        stmt = self._filtered_stmt(
            action=action,
            entity=entity,
            actor_role=actor_role,
            date_from=date_from,
            date_to=date_to,
            entity_id=entity_id,
        )
        if direction == "newer":
            if cursor_id is not None:
                stmt = stmt.where(AuditLog.id > cursor_id)
            stmt = stmt.order_by(asc(AuditLog.id))
        else:
            if cursor_id is not None:
                stmt = stmt.where(AuditLog.id < cursor_id)
            stmt = stmt.order_by(desc(AuditLog.id))

        rows = list(self.db.scalars(stmt.limit(capped_limit + 1)).all())
        has_more = len(rows) > capped_limit
        page_rows = rows[:capped_limit]
        role_map = self._role_map_for_rows(page_rows)

        items = [
            AuditViewerItem(
                id=r.id,
                created_at=r.created_at,
                action=r.action,
                entity=r.entity,
                entity_id=r.entity_id,
                actor_id=r.actor_id,
                actor_role=role_map.get(r.actor_id) if r.actor_id else None,
                old_summary=sanitize_audit_payload(r.old_value),
                new_summary=sanitize_audit_payload(r.new_value),
                hash_prefix=r.hash[:12],
                prev_hash_prefix=r.prev_hash[:12],
            )
            for r in page_rows
        ]
        next_cursor = page_rows[-1].id if has_more and page_rows else None

        self.audit.log(
            actor_id=ctx.user.id,
            action="ADMIN_AUDIT_VIEWED",
            entity="audit_log",
            entity_id=None,
            old=None,
            new={
                "action_filter": action,
                "entity_filter": entity,
                "actor_role_filter": actor_role,
                "cursor_id": cursor_id,
                "direction": direction,
                "returned_count": len(items),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return AuditViewerPageResponse(
            items=items,
            limit=capped_limit,
            direction=direction,
            next_cursor_id=next_cursor,
            has_more=has_more,
        )

    def export_audit_events(
        self,
        ctx: RequestContext,
        *,
        fmt: str = "csv",
        action: str | None = None,
        entity: str | None = None,
        actor_role: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        entity_id: str | None = None,
    ) -> tuple[str, str]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins may export the audit trail.")

        stmt = self._filtered_stmt(
            action=action,
            entity=entity,
            actor_role=actor_role,
            date_from=date_from,
            date_to=date_to,
            entity_id=entity_id,
        ).order_by(desc(AuditLog.id))
        rows = list(self.db.scalars(stmt.limit(5000)).all())
        role_map = self._role_map_for_rows(rows)

        items = [
            AuditViewerItem(
                id=r.id,
                created_at=r.created_at,
                action=r.action,
                entity=r.entity,
                entity_id=r.entity_id,
                actor_id=r.actor_id,
                actor_role=role_map.get(r.actor_id) if r.actor_id else None,
                old_summary=sanitize_audit_payload(r.old_value),
                new_summary=sanitize_audit_payload(r.new_value),
                hash_prefix=r.hash[:12],
                prev_hash_prefix=r.prev_hash[:12],
            )
            for r in rows
        ]

        self.audit.log(
            actor_id=ctx.user.id,
            action="ADMIN_AUDIT_EXPORTED",
            entity="audit_log",
            entity_id=None,
            old=None,
            new={
                "format": fmt,
                "action_filter": action,
                "entity_filter": entity,
                "actor_role_filter": actor_role,
                "exported_count": len(items),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        if fmt.lower() == "json":
            return (
                json.dumps([item.model_dump(mode="json") for item in items], indent=2),
                "application/json",
            )

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "created_at",
                "action",
                "entity",
                "entity_id",
                "actor_id",
                "actor_role",
                "hash_prefix",
                "prev_hash_prefix",
                "new_summary_json",
            ]
        )
        for item in items:
            writer.writerow(
                [
                    csv_formula_safe(item.id),
                    csv_formula_safe(item.created_at.isoformat()),
                    csv_formula_safe(item.action),
                    csv_formula_safe(item.entity),
                    csv_formula_safe(item.entity_id or ""),
                    csv_formula_safe(item.actor_id or ""),
                    csv_formula_safe(item.actor_role or ""),
                    csv_formula_safe(item.hash_prefix),
                    csv_formula_safe(item.prev_hash_prefix),
                    csv_formula_safe(json.dumps(item.new_summary, sort_keys=True)),
                ]
            )
        return buf.getvalue(), "text/csv; charset=utf-8"

    def verify_chain_range(
        self,
        ctx: RequestContext,
        payload: AuditChainVerifyRequest,
    ) -> AuditChainVerifyResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only admins may verify the audit chain.")

        stmt = select(AuditLog)
        if payload.from_id is not None:
            stmt = stmt.where(AuditLog.id >= payload.from_id)
        if payload.to_id is not None:
            stmt = stmt.where(AuditLog.id <= payload.to_id)
        stmt = stmt.order_by(asc(AuditLog.id)).limit(payload.batch_size + 1)

        rows = list(self.db.scalars(stmt).all())
        has_more = len(rows) > payload.batch_size
        batch = rows[: payload.batch_size]

        if not batch:
            self.audit.log(
                actor_id=ctx.user.id,
                action="ADMIN_AUDIT_CHAIN_VERIFIED",
                entity="audit_log",
                entity_id=None,
                old=None,
                new={"checked_count": 0, "status": "intact"},
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()
            return AuditChainVerifyResponse(
                status="intact",
                checked_count=0,
                external_anchoring_note=_ANCHORING_NOTE,
            )

        first_id = batch[0].id
        predecessor = self.db.scalar(
            select(AuditLog)
            .where(AuditLog.id < first_id)
            .order_by(desc(AuditLog.id))
            .limit(1)
        )
        expected_prev = predecessor.hash if predecessor is not None else GENESIS_PREV_HASH

        checked = 0
        range_end_id = batch[-1].id
        last_verified_prefix: str | None = None
        broken_at_id: int | None = None
        reason: str | None = None
        expected_prefix: str | None = None
        actual_prefix: str | None = None

        for row in batch:
            checked += 1
            if row.prev_hash != expected_prev:
                broken_at_id = row.id
                reason = "prev_hash_mismatch"
                expected_prefix = expected_prev[:12]
                actual_prefix = row.prev_hash[:12]
                range_end_id = row.id
                break

            recomputed = compute_audit_hash(
                actor_id=row.actor_id,
                action=row.action,
                entity=row.entity,
                entity_id=row.entity_id,
                old_value=row.old_value,
                new_value=row.new_value,
                ip=row.ip,
                device=row.device,
                prev_hash=row.prev_hash,
                created_at=row.created_at,
            )
            if row.hash != recomputed:
                broken_at_id = row.id
                reason = "row_hash_mismatch"
                expected_prefix = recomputed[:12]
                actual_prefix = row.hash[:12]
                range_end_id = row.id
                break

            expected_prev = row.hash
            last_verified_prefix = row.hash[:12]

        status_val: Literal["intact", "broken"] = (
            "broken" if broken_at_id is not None else "intact"
        )
        next_cursor = (batch[-1].id + 1) if (has_more and broken_at_id is None) else None

        self.audit.log(
            actor_id=ctx.user.id,
            action="ADMIN_AUDIT_CHAIN_VERIFIED",
            entity="audit_log",
            entity_id=str(broken_at_id) if broken_at_id is not None else None,
            old=None,
            new={
                "status": status_val,
                "checked_count": checked,
                "range_start_id": first_id,
                "range_end_id": range_end_id,
                "broken_at_id": broken_at_id,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        return AuditChainVerifyResponse(
            status=status_val,
            checked_count=checked,
            range_start_id=first_id,
            range_end_id=range_end_id,
            next_cursor_id=next_cursor,
            has_more=bool(has_more and broken_at_id is None),
            broken_at_id=broken_at_id,
            reason=reason,
            expected_hash_prefix=expected_prefix,
            actual_hash_prefix=actual_prefix,
            last_verified_hash_prefix=last_verified_prefix,
            external_anchoring_note=_ANCHORING_NOTE,
        )
