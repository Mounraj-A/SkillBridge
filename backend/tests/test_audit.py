from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.audit.service import GENESIS_PREV_HASH, AuditService


def test_audit_hash_chain_links_and_verifies(db_session: Session) -> None:
    audit = AuditService(db_session)

    first = audit.log(
        actor_id=101,
        action="PROFILE_CREATED",
        entity="worker_profile",
        entity_id="wp-1",
        old=None,
        new={"trade": "Tailoring", "note": "ILLUSTRATIVE"},
        ip="127.0.0.1",
        device="pytest-agent",
    )
    second = audit.log(
        actor_id=101,
        action="SKILL_CONFIRMED",
        entity="worker_skill",
        entity_id="ws-1",
        old={"status": "DECLARED"},
        new={"status": "CONFIRMED"},
        ip="127.0.0.1",
        device="pytest-agent",
    )
    third = audit.log(
        actor_id=12,
        action="EVIDENCE_VERIFIED",
        entity="evidence",
        entity_id="EV-2026-0001",
        old={"status": "PENDING_VERIFICATION"},
        new={"status": "VERIFIED"},
        ip="10.0.0.5",
        device="tablet-1",
    )
    db_session.commit()

    assert first.prev_hash == GENESIS_PREV_HASH
    assert second.prev_hash == first.hash
    assert third.prev_hash == second.hash

    verification = audit.verify_chain()
    assert verification.is_valid is True
    assert verification.checked_count == 3
    assert verification.broken_at_id is None


def test_audit_chain_detects_tampered_row(db_session: Session) -> None:
    audit = AuditService(db_session)

    first = audit.log(
        actor_id=1,
        action="ASSESSMENT_CREATED",
        entity="assessment",
        entity_id="55",
        old=None,
        new={"status": "DRAFT"},
        ip="127.0.0.1",
        device="cli",
    )
    second = audit.log(
        actor_id=1,
        action="ASSESSMENT_ASSIGNED",
        entity="assessment",
        entity_id="55",
        old={"status": "DRAFT"},
        new={"status": "ASSESSMENT_ASSIGNED"},
        ip="127.0.0.1",
        device="cli",
    )
    db_session.commit()

    assert audit.verify_chain().is_valid is True

    # Simulate direct database tampering of an earlier audit record
    db_session.execute(
        text("UPDATE audit_logs SET action = 'TAMPERED_ACTION' WHERE id = :id"),
        {"id": first.id},
    )
    db_session.commit()
    db_session.expire_all()

    verification = audit.verify_chain()
    assert verification.is_valid is False
    assert verification.broken_at_id == first.id
    assert verification.reason == "hash mismatch (row tampered)"
    assert second.prev_hash == first.hash
