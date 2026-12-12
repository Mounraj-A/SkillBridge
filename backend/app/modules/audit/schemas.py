from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AuditLogRead(BaseModel):
    """Serialized audit log record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_id: str | None
    action: str
    entity: str
    entity_id: str | None
    old_value: dict[str, Any] | None
    new_value: dict[str, Any] | None
    ip: str | None
    device: str | None
    prev_hash: str
    hash: str
    created_at: datetime


class AuditChainVerification(BaseModel):
    """Result of verifying hash-chain integrity across audit_logs."""

    is_valid: bool
    checked_count: int
    broken_at_id: int | None = None
    reason: str | None = None
