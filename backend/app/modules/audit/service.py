import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.modules.audit.models import AuditLog
from app.modules.audit.repository import AuditRepository
from app.modules.audit.schemas import AuditChainVerification

GENESIS_PREV_HASH = "0" * 64


def _normalize_json_dict(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    normalized: dict[str, Any] = json.loads(json.dumps(value, default=str, ensure_ascii=False))
    return normalized


def compute_audit_hash(
    *,
    actor_id: str | None,
    action: str,
    entity: str,
    entity_id: str | None,
    old_value: dict[str, Any] | None,
    new_value: dict[str, Any] | None,
    ip: str | None,
    device: str | None,
    prev_hash: str,
    created_at: datetime,
) -> str:
    """Compute a deterministic SHA-256 hash for an audit log payload."""
    ts_utc = created_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")
    canonical_payload = {
        "actor_id": actor_id,
        "action": action,
        "entity": entity,
        "entity_id": entity_id,
        "old_value": old_value,
        "new_value": new_value,
        "ip": ip,
        "device": device,
        "prev_hash": prev_hash,
        "created_at": ts_utc,
    }
    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class AuditService:
    """Service for writing and verifying hash-chained audit logs."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repository = AuditRepository(db)

    def log(
        self,
        actor_id: int | str | None,
        action: str,
        entity: str,
        entity_id: int | str | None = None,
        old: dict[str, Any] | None = None,
        new: dict[str, Any] | None = None,
        ip: str | None = None,
        device: str | None = None,
    ) -> AuditLog:
        """Append a tamper-evident audit entry chained to the previous row's hash."""
        self.repository.acquire_chain_lock()
        prev_hash = self.repository.get_latest_hash() or GENESIS_PREV_HASH
        created_at = datetime.now(UTC)

        actor_str = str(actor_id) if actor_id is not None else None
        entity_id_str = str(entity_id) if entity_id is not None else None
        old_normalized = _normalize_json_dict(old)
        new_normalized = _normalize_json_dict(new)

        entry_hash = compute_audit_hash(
            actor_id=actor_str,
            action=action,
            entity=entity,
            entity_id=entity_id_str,
            old_value=old_normalized,
            new_value=new_normalized,
            ip=ip,
            device=device,
            prev_hash=prev_hash,
            created_at=created_at,
        )

        entry = AuditLog(
            actor_id=actor_str,
            action=action,
            entity=entity,
            entity_id=entity_id_str,
            old_value=old_normalized,
            new_value=new_normalized,
            ip=ip,
            device=device,
            prev_hash=prev_hash,
            hash=entry_hash,
            created_at=created_at,
        )
        return self.repository.create(entry)

    def verify_chain(self) -> AuditChainVerification:
        """Verify prev_hash linkage and SHA-256 content integrity for all audit rows."""
        rows = self.repository.list_all_ordered()
        expected_prev = GENESIS_PREV_HASH

        for idx, row in enumerate(rows, start=1):
            if row.prev_hash != expected_prev:
                return AuditChainVerification(
                    is_valid=False,
                    checked_count=idx,
                    broken_at_id=row.id,
                    reason="prev_hash mismatch",
                )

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
                return AuditChainVerification(
                    is_valid=False,
                    checked_count=idx,
                    broken_at_id=row.id,
                    reason="hash mismatch (row tampered)",
                )
            expected_prev = row.hash

        return AuditChainVerification(
            is_valid=True,
            checked_count=len(rows),
        )
