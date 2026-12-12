from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditLog

# Fixed advisory lock key to serialize audit_logs hash-chain appends per transaction.
_AUDIT_CHAIN_LOCK_KEY = 73819042


class AuditRepository:
    """Data-access layer for append-only audit_logs."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def acquire_chain_lock(self) -> None:
        """Acquire a transaction-scoped advisory lock to prevent concurrent chain forks."""
        self.db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _AUDIT_CHAIN_LOCK_KEY})

    def get_latest_hash(self) -> str | None:
        """Return the hash of the most recent audit log entry, or None if empty."""
        stmt = select(AuditLog.hash).order_by(AuditLog.id.desc()).limit(1)
        return self.db.scalar(stmt)

    def create(self, entry: AuditLog) -> AuditLog:
        """Persist a new audit log entry and flush to assign its ID."""
        self.db.add(entry)
        self.db.flush()
        return entry

    def list_all_ordered(self) -> list[AuditLog]:
        """Return all audit log entries in append order."""
        stmt = select(AuditLog).order_by(AuditLog.id.asc())
        return list(self.db.scalars(stmt).all())
