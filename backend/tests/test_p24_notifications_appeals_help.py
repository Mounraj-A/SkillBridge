from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rate_limit import check_external_delivery_rate_limits, get_redis_client
from app.core.security import hash_password
from app.modules.appeals.models import WorkerAppeal, WorkerAppealEvent
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentTask,
    Notification,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.models import Evidence
from app.modules.help.rules import (
    AdminHelpStatusInput,
    AssessorHelpStatusInput,
    ReviewerHelpStatusInput,
    WorkerHelpStatusInput,
    compute_admin_next_steps,
    compute_assessor_next_steps,
    compute_reviewer_next_steps,
    compute_worker_next_steps,
)
from app.modules.notifications.events import (
    MANDATORY_EVENT_TYPES,
    NOTIFICATION_EVENT_SPECS,
    URGENT_EVENT_TYPES,
    render_template_text,
    validate_template_content,
)
from app.modules.notifications.models import (
    ChannelPreference,
    ContactVerification,
    NotificationSetting,
    NotificationTemplate,
)
from app.modules.notifications.providers import DeliveryAttemptResult, mask_email
from app.modules.notifications.service import (
    NotificationService,
    invalidate_contact_verification_and_optins,
)
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationPack,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.reports.models import AssessmentReport, ReportDecision
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.training.models import (
    TrainingModule,
    TrainingPlan,
    TrainingProvider,
    TrainingRecommendation,
)
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile


def _create_user(
    db: Session,
    *,
    role: str,
    name: str,
    language: str = "en",
    email: str | None = None,
    mobile: str | None = None,
    email_verified: bool = False,
    mobile_verified: bool = False,
) -> User:
    repo = AuthRepository(db)
    role_obj = repo.ensure_role(role, f"{role} role")
    tag = uuid.uuid4().hex[:8]
    now = datetime.now(UTC)
    u = User(
        name=name,
        email=email or f"{role.lower()}_{tag}@skillbridge.test",
        mobile=mobile or f"9{int(tag, 16) % 900000000 + 100000000}",
        password_hash=hash_password("TestPassword!2026"),
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language=language,
        otp_verified=True,
        email_verified_at=now if email_verified else None,
        mobile_verified_at=now if mobile_verified else None,
    )
    repo.add_user(u)
    db.flush()
    return u


def _auth_header(client: TestClient, user: User) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"identifier": user.email or user.mobile, "password": "TestPassword!2026"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


def _seed_released_assessment_bundle(db: Session) -> dict[str, Any]:
    now = datetime.now(UTC)
    admin = _create_user(db, role="ADMIN", name="Admin P24")
    assessor_u = _create_user(db, role="ASSESSOR", name="R. Assessor P24")
    worker_u = _create_user(
        db,
        role="WORKER",
        name="Secret Worker Selvi",
        email="worker_secret_p24@example.com",
        mobile="9876501234",
        email_verified=False,
        mobile_verified=False,
    )
    other_worker_u = _create_user(db, role="WORKER", name="Other Worker")
    reviewer_decider = _create_user(db, role="AWARDING_REVIEWER", name="Reviewer Decider")
    reviewer_other = _create_user(db, role="AWARDING_REVIEWER", name="Reviewer Independent")

    assessor_p = AssessorProfile(
        user_id=assessor_u.id,
        trade_specialisations=["Tailoring"],
        region="Chennai",
        active=True,
    )
    worker_p = WorkerProfile(
        user_id=worker_u.id,
        trade="Tailoring",
        location="Coimbatore",
        preferred_language="en",
    )
    other_worker_p = WorkerProfile(
        user_id=other_worker_u.id,
        trade="Tailoring",
        location="Madurai",
        preferred_language="en",
    )
    db.add_all([assessor_p, worker_p, other_worker_p])
    db.flush()
    db.add_all(
        [
            Consent(user_id=worker_u.id, consent_type="DATA", version="1.0", granted=True),
            Consent(user_id=worker_u.id, consent_type="MEDIA", version="1.0", granted=True),
        ]
    )

    qual = Qualification(
        code=f"QP-P24-{uuid.uuid4().hex[:6]}",
        title="Assistant Dressmaker",
        sector="Apparel",
        nsqf_level=4,
        status="ACTIVE",
    )
    db.add(qual)
    db.flush()
    qver = QualificationVersion(
        qualification_id=qual.id, version="v1.0", status="ACTIVE", is_active=True
    )
    db.add(qver)
    db.flush()
    db.add(
        QualificationPack(
            version_id=qver.id, qp_code=f"{qual.code}-PK", title="Dressmaker QP"
        )
    )
    nos = QualificationNOS(
        version_id=qver.id, nos_code="NOS-P24-01", title="Stitching & Safety", sort_order=1
    )
    db.add(nos)
    db.flush()

    crit = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="PC-01",
        description="Maintain uniform seam allowance",
        scoring_type="NUMERIC",
        max_score=Decimal("3.00"),
        required_level=Decimal("2.00"),
        mandatory=True,
        safety_critical=False,
        sort_order=1,
    )
    db.add(crit)
    db.flush()
    rubric = Rubric(criterion_id=crit.id, title="Seam Rubric")
    db.add(rubric)
    db.flush()
    lvl = RubricLevel(
        rubric_id=rubric.id,
        label="Competent Band",
        description="Meets tolerance",
        score_value=Decimal("2.00"),
        sort_order=2,
    )
    db.add(lvl)
    db.flush()

    assn = AssessmentAssignment(
        worker_id=worker_p.id,
        assessor_id=assessor_p.id,
        qualification_id=qual.id,
        qualification_version_id=qver.id,
        mode="OFFLINE",
        venue="Centre 1",
        scheduled_at=now - timedelta(days=1),
        started_at=now - timedelta(hours=4),
        submitted_at=now - timedelta(hours=3),
        duration_minutes=60,
        status="APPROVED",
        created_by=admin.id,
    )
    db.add(assn)
    db.flush()

    task = AssessmentTask(
        assignment_id=assn.id,
        nos_id=nos.id,
        nos_code=nos.nos_code,
        title=nos.title,
        sort_order=1,
    )
    db.add(task)
    db.flush()

    res = AssessmentResult(
        assignment_id=assn.id,
        task_id=task.id,
        criterion_id=crit.id,
        score=Decimal("2.00"),
        outcome="PASS",
        is_borderline=False,
        needs_more_evidence=False,
        entered_by=assessor_u.id,
        version=1,
    )
    db.add(res)

    ev = Evidence(
        worker_id=worker_p.id,
        assignment_id=assn.id,
        task_id=task.id,
        criterion_id=crit.id,
        type="PHOTO",
        original_filename="seam.jpg",
        mime="image/jpeg",
        size_bytes=12345,
        sha256="a" * 64,
        captured_at=now - timedelta(hours=2),
        captured_by=assessor_u.id,
        device_id="dev-1",
        storage_key="ev/seam.jpg",
        status="VERIFIED",
    )
    db.add(ev)

    gap_run = SkillGapRun(
        assignment_id=assn.id,
        worker_id=worker_p.id,
        qualification_id=qual.id,
        qualification_version_id=qver.id,
        run_number=1,
        status="APPROVED",
        engine_version="rule-v1",
        input_fingerprint="a" * 64,
        total_criteria=1,
        demonstrated_count=1,
        partially_demonstrated_count=0,
        gap_identified_count=0,
        pending_verification_count=0,
        data_quality_warning_count=0,
        generated_by=assessor_u.id,
        approved_by=assessor_u.id,
        approved_at=now - timedelta(hours=2),
    )
    db.add(gap_run)
    db.flush()

    gap_res = SkillGapResult(
        run_id=gap_run.id,
        assignment_id=assn.id,
        criterion_id=crit.id,
        nos_id=nos.id,
        status="DEMONSTRATED",
        is_mandatory=True,
        is_safety_critical=False,
        critical=False,
        rubric_level_label=lvl.label,
        verified_evidence_ids=[ev.id],
        worker_reason_code="DEMONSTRATED_MEETS_STANDARD",
        explanation="Meets tolerance",
        sort_order=1,
    )
    db.add(gap_res)

    provider = TrainingProvider(
        name="TN Apparel Institute",
        location="Chennai",
        region="South",
    )
    db.add(provider)
    db.flush()
    module = TrainingModule(
        code=f"MOD-{uuid.uuid4().hex[:5]}",
        revision=1,
        is_latest=True,
        title="Overlock Stitching Mastery",
        description="Safe operation module",
        duration_hours=Decimal("20.00"),
        mode="CLASSROOM",
        provider_id=provider.id,
        location="Chennai",
    )
    db.add(module)
    db.flush()
    plan = TrainingPlan(
        assignment_id=assn.id,
        worker_id=worker_p.id,
        skill_gap_run_id=gap_run.id,
        plan_number=1,
        status="APPROVED",
        generated_by=assessor_u.id,
        generated_on_ist=now.date(),
        reviewed_by=assessor_u.id,
        reviewed_at=now - timedelta(hours=2),
        engine_version="rule-v1",
        input_fingerprint="b" * 64,
    )
    db.add(plan)
    db.flush()
    rec = TrainingRecommendation(
        plan_id=plan.id,
        module_id=module.id,
        module_revision=1,
        rank=1,
        decision="APPROVED",
        decided_by=assessor_u.id,
    )
    db.add(rec)

    report = AssessmentReport(
        assignment_id=assn.id,
        version=1,
        reviewer_snapshot={"worker_display_name": "Secret Worker Selvi"},
        worker_snapshot={"worker_display_name": "Secret Worker Selvi"},
        source_ids={"gap_run_id": gap_run.id, "training_plan_id": plan.id},
        content_hash="b" * 64,
        template_version="v1",
        engine_version="rule-v1",
        status="FINAL",
        pdf_status="READY",
        pdf_storage_key="rep/rev.pdf",
        pdf_sha256="c" * 64,
        worker_pdf_storage_key="rep/wrk.pdf",
        worker_pdf_sha256="d" * 64,
        generated_by=assessor_u.id,
        generated_at=now - timedelta(hours=1),
        submitted_at=now - timedelta(minutes=45),
        submission_acknowledged=True,
    )
    db.add(report)
    db.flush()

    decision = ReportDecision(
        report_id=report.id,
        assignment_id=assn.id,
        decision="APPROVED",
        comment="Internal reviewer comment",
        comment_for_worker="Next batch recommended",
        decided_by=reviewer_decider.id,
        decider_role="AWARDING_REVIEWER",
        decided_at=now - timedelta(minutes=30),
    )
    db.add(decision)
    db.commit()

    return {
        "admin": admin,
        "assessor": assessor_u,
        "assessor_p": assessor_p,
        "worker": worker_u,
        "worker_p": worker_p,
        "other_worker": other_worker_u,
        "reviewer_decider": reviewer_decider,
        "reviewer_other": reviewer_other,
        "assignment": assn,
        "criterion": crit,
        "gap_run": gap_run,
        "gap_res": gap_res,
        "plan": plan,
        "rec": rec,
        "report": report,
        "decision": decision,
    }


def test_p24_templates_seed_fallback_and_content_free_scan(
    db_session: Session,
) -> None:
    forbidden_outcome_words = (
        "approved",
        "rejected",
        "pass",
        "fail",
        "competent",
        "not competent",
        "score",
        "%",
    )

    for spec in NOTIFICATION_EVENT_SPECS:
        for title_val, body_val, lang in (
            (spec.en_title, spec.en_body, "en"),
            (spec.ta_title, spec.ta_body, "ta"),
        ):
            assert title_val.strip() and body_val.strip()
            validate_template_content(
                channel="EMAIL",
                language=lang,
                subject=title_val,
                body=body_val,
            )
            rendered = render_template_text(
                f"{title_val} {body_val}",
                link="/worker/reports",
                date_str="2026-12-10",
                time_str="10:30 IST",
            )
            no_datetime = rendered.replace("2026-12-10", "").replace("10:30 IST", "")
            assert not re.search(r"\d", no_datetime), (
                f"Unexpected digit in {spec.event_type}: {rendered}"
            )
            lowered = rendered.lower()
            for bad in forbidden_outcome_words:
                assert bad not in lowered, (
                    f"Forbidden word '{bad}' in {spec.event_type}: {rendered}"
                )

    # Verify Tamil missing/inactive fallback to EN records metadata properly (Override 10)
    worker = _create_user(
        db_session,
        role="WORKER",
        name="Tamil Fallback Worker",
        language="ta",
        email="ta_fallback@example.com",
        email_verified=True,
    )
    db_session.add(
        ChannelPreference(
            user_id=worker.id,
            channel="EMAIL",
            opted_in=True,
            opted_in_at=datetime.now(UTC),
        )
    )
    # Seed templates then disable the Tamil EMAIL template for REPORT_DECISION_RECORDED
    NotificationService(db_session).list_templates_admin(actor_role="ADMIN")
    ta_tpl = db_session.scalar(
        select(NotificationTemplate).where(
            NotificationTemplate.event_type == "REPORT_DECISION_RECORDED",
            NotificationTemplate.channel == "EMAIL",
            NotificationTemplate.language == "ta",
        )
    )
    assert ta_tpl is not None
    ta_tpl.active = False
    db_session.commit()

    # Use URGENT event after disabling TA so quiet hours don't defer dispatch
    ta_urgent_tpl = db_session.scalar(
        select(NotificationTemplate).where(
            NotificationTemplate.event_type == "TEST_NOTIFICATION",
            NotificationTemplate.channel == "EMAIL",
            NotificationTemplate.language == "ta",
        )
    )
    assert ta_urgent_tpl is not None
    ta_urgent_tpl.active = False
    db_session.commit()

    dispatched: list[int] = []
    svc = NotificationService(
        db_session, delivery_dispatcher=lambda did, _eta: dispatched.append(did)
    )
    notif, deliveries = svc.create_notification(
        user_id=worker.id,
        notification_type="TEST_NOTIFICATION",
        entity_type="user",
        entity_id=str(worker.id),
    )
    db_session.commit()

    email_del = next(d for d in deliveries if d.channel == "EMAIL")
    assert email_del.requested_language == "ta"
    assert email_del.rendered_language == "en"
    assert email_del.fallback_used is True

    # Dispatch and assert dispatch keeps fallback flags cleanly
    res = svc.dispatch_delivery(email_del.id)
    assert res["outcome"] == "SENT"
    db_session.refresh(email_del)
    assert email_del.requested_language == "ta"
    assert email_del.rendered_language == "en"
    assert email_del.fallback_used is True
    assert notif.notification_type == "TEST_NOTIFICATION"


def test_p24_contact_verification_optin_and_invalidation_no_pii_in_logs(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    # User starts with otp_verified=True (login), but channel timestamps are None
    worker = _create_user(
        db_session,
        role="WORKER",
        name="Secret Contact Worker",
        email="secretworkerp24@example.com",
        mobile="9876543210",
        email_verified=False,
        mobile_verified=False,
    )
    db_session.commit()
    hdr = _auth_header(client, worker)

    # Override 1: Cannot opt in without channel-specific verification even though otp_verified=True
    r_bad_optin = client.put(
        "/api/v1/notifications/preferences",
        headers=hdr,
        json={"channels": [{"channel": "EMAIL", "opted_in": True}]},
    )
    assert r_bad_optin.status_code == 400

    # Request email verification code for a specific address
    new_email = "verified_channel_p24@example.com"
    r_send = client.post(
        "/api/v1/notifications/contacts/send-code",
        headers=hdr,
        json={"contact_type": "EMAIL", "contact_value": new_email},
    )
    assert r_send.status_code == 200, r_send.text
    assert r_send.json()["data"]["masked_target"] == mask_email(new_email)

    # Verify wrong code increments attempts and rejects, then confirm deterministically
    r_wrong = client.post(
        "/api/v1/notifications/contacts/confirm",
        headers=hdr,
        json={"contact_type": "EMAIL", "code": "000000"},
    )
    assert r_wrong.status_code == 400

    # Set deterministic OTP via security hash to test confirm path without stdout reliance
    from app.core.security import hash_token

    cv = db_session.scalar(
        select(ContactVerification).where(ContactVerification.user_id == worker.id)
    )
    assert cv is not None
    cv.code_hash = hash_token("654321")
    db_session.commit()

    r_ok = client.post(
        "/api/v1/notifications/contacts/confirm",
        headers=hdr,
        json={"contact_type": "EMAIL", "code": "654321"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["data"]["verified_at"] is not None

    # Now EMAIL opt-in succeeds; SMS still blocked until mobile is verified
    r_optin = client.put(
        "/api/v1/notifications/preferences",
        headers=hdr,
        json={"channels": [{"channel": "EMAIL", "opted_in": True}]},
    )
    assert r_optin.status_code == 200
    assert any(
        c["channel"] == "EMAIL" and c["opted_in"] is True
        for c in r_optin.json()["data"]["channels"]
    )

    r_sms_blocked = client.put(
        "/api/v1/notifications/preferences",
        headers=hdr,
        json={"channels": [{"channel": "SMS", "opted_in": True}]},
    )
    assert r_sms_blocked.status_code == 400

    # Changing email invalidates verification and clears EMAIL opt-in immediately
    r_change = client.post(
        "/api/v1/notifications/contacts/send-code",
        headers=hdr,
        json={"contact_type": "EMAIL", "contact_value": "changed_p24@example.com"},
    )
    assert r_change.status_code == 200
    db_session.expire_all()
    refreshed_u = db_session.scalar(select(User).where(User.id == worker.id))
    assert refreshed_u is not None and refreshed_u.email_verified_at is None
    email_pref = db_session.scalar(
        select(ChannelPreference).where(
            ChannelPreference.user_id == worker.id,
            ChannelPreference.channel == "EMAIL",
        )
    )
    assert email_pref is not None and email_pref.opted_in is False

    # Also test helper invalidate_contact_verification_and_optins directly for MOBILE
    refreshed_u.mobile_verified_at = datetime.now(UTC)
    db_session.add(
        ChannelPreference(
            user_id=worker.id,
            channel="SMS",
            opted_in=True,
            opted_in_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    invalidate_contact_verification_and_optins(db_session, refreshed_u, "MOBILE")
    db_session.commit()
    sms_pref = db_session.scalar(
        select(ChannelPreference).where(
            ChannelPreference.user_id == worker.id,
            ChannelPreference.channel == "SMS",
        )
    )
    assert refreshed_u.mobile_verified_at is None
    assert sms_pref is not None and sms_pref.opted_in is False

    # Assert raw contact values NEVER appeared in logs or audit logs!
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    for raw_secret in (
        "secretworkerp24@example.com",
        new_email,
        "changed_p24@example.com",
        "9876543210",
        "654321",
    ):
        assert raw_secret not in log_text
    audits = list(db_session.scalars(select(AuditLog)).all())
    for a in audits:
        blob = f"{a.old_value} {a.new_value}"
        assert new_email not in blob
        assert "changed_p24@example.com" not in blob
        assert "654321" not in blob


def test_p24_mandatory_urgent_quiet_hours_recalc_and_optout_suppression(
    client: TestClient,
    db_session: Session,
) -> None:
    worker = _create_user(
        db_session,
        role="WORKER",
        name="Quiet Hours Worker",
        email="quietworker@example.com",
        email_verified=True,
    )
    # Cover 23h59m quiet hours so current UTC falls inside quiet hours cleanly
    now_ist_hour = datetime.now(UTC)
    setting = NotificationSetting(
        user_id=worker.id,
        quiet_start=time(0, 0),
        quiet_end=time(23, 59),
        timezone="UTC",
        muted_event_types=[],
        updated_at=now_ist_hour,
    )
    db_session.add(setting)
    db_session.commit()
    hdr = _auth_header(client, worker)

    # Mandatory event cannot be muted in preferences (Override 2)
    r_mute_bad = client.put(
        "/api/v1/notifications/preferences",
        headers=hdr,
        json={"muted_event_types": ["REPORT_DECISION_RECORDED"]},
    )
    assert r_mute_bad.status_code == 400
    assert "REPORT_DECISION_RECORDED" in MANDATORY_EVENT_TYPES
    assert "TEST_NOTIFICATION" in URGENT_EVENT_TYPES

    # Invalid IANA timezone rejected (Override 7)
    r_bad_tz = client.put(
        "/api/v1/notifications/preferences",
        headers=hdr,
        json={"timezone": "Mars/Olympus_Mons"},
    )
    assert r_bad_tz.status_code == 400

    # Without opt-in, even mandatory event has EMAIL SUPPRESSED(NO_OPT_IN), IN_APP SENT
    dispatched: list[tuple[int, datetime | None]] = []
    svc = NotificationService(
        db_session, delivery_dispatcher=lambda did, eta: dispatched.append((did, eta))
    )
    _, dels_no_optin = svc.create_notification(
        user_id=worker.id,
        notification_type="REPORT_DECISION_RECORDED",
        entity_type="report",
        entity_id="99",
    )
    db_session.commit()
    inapp_1 = next(d for d in dels_no_optin if d.channel == "IN_APP")
    email_1 = next(d for d in dels_no_optin if d.channel == "EMAIL")
    assert inapp_1.status == "SENT"
    assert email_1.status == "SUPPRESSED"
    assert email_1.suppressed_reason == "NO_OPT_IN"

    # Opt in to EMAIL now
    client.put(
        "/api/v1/notifications/preferences",
        headers=hdr,
        json={"channels": [{"channel": "EMAIL", "opted_in": True}]},
    )

    # Non-urgent event during quiet hours: IN_APP SENT immediately, EMAIL deferred
    _, dels_quiet = svc.create_notification(
        user_id=worker.id,
        notification_type="TRAINING_PLAN_READY",
        entity_type="training_plan",
        entity_id="55",
    )
    db_session.commit()
    inapp_q = next(d for d in dels_quiet if d.channel == "IN_APP")
    email_q = next(d for d in dels_quiet if d.channel == "EMAIL")
    assert inapp_q.status == "SENT"
    # Inside quiet hours (unless exact 23:59 UTC), status is QUEUED + QUIET_HOURS_DEFERRED
    if datetime.now(UTC).hour != 23 or datetime.now(UTC).minute < 59:
        assert email_q.status == "QUEUED"
        assert email_q.suppressed_reason == "QUIET_HOURS_DEFERRED"
        assert email_q.next_attempt_at is not None

    # Urgent event skips quiet hours (next_attempt_at is None / immediate)
    _, dels_urgent = svc.create_notification(
        user_id=worker.id,
        notification_type="TEST_NOTIFICATION",
        entity_type="user",
        entity_id=str(worker.id),
    )
    db_session.commit()
    email_u = next(d for d in dels_urgent if d.channel == "EMAIL")
    assert email_u.status == "QUEUED"
    assert email_u.suppressed_reason is None
    assert email_u.next_attempt_at is None

    # Override 7: Updating quiet hours disables window -> recalculates & re-dispatches deferred
    dispatched.clear()
    svc.update_preferences(
        user_id=worker.id,
        payload=type(
            "P",
            (),
            {
                "timezone": "Asia/Kolkata",
                "quiet_start": time(0, 0),
                "quiet_end": time(0, 0),
                "muted_event_types": None,
                "channels": None,
            },
        )(),
        ip=None,
        device=None,
    )
    db_session.refresh(email_q)
    assert email_q.suppressed_reason is None
    assert any(did == email_q.id and eta is None for did, eta in dispatched)

    # Opt-out suppresses queued deliveries immediately
    r_optout = client.put(
        "/api/v1/notifications/preferences",
        headers=hdr,
        json={"channels": [{"channel": "EMAIL", "opted_in": False}]},
    )
    assert r_optout.status_code == 200
    db_session.refresh(email_q)
    db_session.refresh(email_u)
    assert email_q.status == "SUPPRESSED"
    assert email_q.suppressed_reason == "NO_OPT_IN"
    assert email_u.status == "SUPPRESSED"


def test_p24_delivery_retries_idempotence_permanent_fail_and_prod_fail_closed(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = _create_user(
        db_session,
        role="WORKER",
        name="Delivery Worker",
        email="valid_p24@example.com",
        mobile="9888877777",
        email_verified=True,
        mobile_verified=True,
    )
    db_session.add_all(
        [
            ChannelPreference(
                user_id=worker.id,
                channel="EMAIL",
                opted_in=True,
                opted_in_at=datetime.now(UTC),
            ),
            ChannelPreference(
                user_id=worker.id,
                channel="SMS",
                opted_in=True,
                opted_in_at=datetime.now(UTC),
            ),
            NotificationSetting(
                user_id=worker.id,
                quiet_start=time(0, 0),
                quiet_end=time(0, 0),
                timezone="UTC",
                muted_event_types=[],
                updated_at=datetime.now(UTC),
            ),
        ]
    )
    db_session.commit()

    svc = NotificationService(db_session, delivery_dispatcher=lambda _d, _e: None)
    # 1. dedup_key idempotence
    n1, d1 = svc.create_notification(
        user_id=worker.id,
        notification_type="TEST_NOTIFICATION",
        entity_type="user",
        entity_id="1",
        dedup_key="dedup-p24-test-1",
    )
    n2, d2 = svc.create_notification(
        user_id=worker.id,
        notification_type="TEST_NOTIFICATION",
        entity_type="user",
        entity_id="1",
        dedup_key="dedup-p24-test-1",
    )
    db_session.commit()
    assert n1.id == n2.id
    assert len(d1) == len(d2)

    email_del = next(d for d in d1 if d.channel == "EMAIL")
    sms_del = next(d for d in d1 if d.channel == "SMS")

    # 2. Transient retry -> backoff, then success -> idempotent replay check
    class _TransientThenOkProvider:
        def __init__(self) -> None:
            self.calls = 0

        def send(self, **_kw: Any) -> DeliveryAttemptResult:
            self.calls += 1
            if self.calls == 1:
                return DeliveryAttemptResult(
                    ok=False, error_code="SMTP_TRANSIENT_ERROR", permanent=False
                )
            return DeliveryAttemptResult(
                ok=True, provider_message_ref=f"ref-{self.calls}"
            )

    fake_prov = _TransientThenOkProvider()
    monkeypatch.setattr(
        "app.modules.notifications.service.resolve_channel_provider",
        lambda _ch: fake_prov,
    )
    out1 = svc.dispatch_delivery(email_del.id)
    assert out1["outcome"] == "RETRY"
    out2 = svc.dispatch_delivery(email_del.id)
    assert out2["outcome"] == "SENT"
    # Calling again NEVER double-sends
    out3 = svc.dispatch_delivery(email_del.id)
    assert out3["outcome"] == "ALREADY_SENT"
    assert fake_prov.calls == 2

    # 3. Permanent failure sets FAILED + error code and DOES NOT clear opt-in (Override 8)
    class _PermFailProvider:
        def send(self, **_kw: Any) -> DeliveryAttemptResult:
            return DeliveryAttemptResult(
                ok=False, error_code="INVALID_ADDRESS", permanent=True
            )

    monkeypatch.setattr(
        "app.modules.notifications.service.resolve_channel_provider",
        lambda _ch: _PermFailProvider(),
    )
    fail_out = svc.dispatch_delivery(sms_del.id)
    assert fail_out["outcome"] == "FAILED"
    assert fail_out["error_code"] == "INVALID_ADDRESS"

    sms_pref = db_session.scalar(
        select(ChannelPreference).where(
            ChannelPreference.user_id == worker.id, ChannelPreference.channel == "SMS"
        )
    )
    assert sms_pref is not None and sms_pref.opted_in is True
    hdr = _auth_header(client, worker)
    prefs_resp = client.get("/api/v1/notifications/preferences", headers=hdr)
    assert prefs_resp.status_code == 200
    sms_item = next(
        c for c in prefs_resp.json()["data"]["channels"] if c["channel"] == "SMS"
    )
    assert sms_item["opted_in"] is True
    assert sms_item["last_failed_code"] == "INVALID_ADDRESS"

    # 4. Production missing config fails closed -> SUPPRESSED(ADMIN_DISABLED)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "NOTIFY_PROVIDER", "")
    monkeypatch.setattr(settings, "NOTIFY_SMS_PROVIDER", "")
    from app.modules.notifications.providers import (
        FailClosedUnconfiguredProvider,
        resolve_channel_provider,
    )

    monkeypatch.setattr(
        "app.modules.notifications.service.resolve_channel_provider",
        resolve_channel_provider,
    )
    assert isinstance(resolve_channel_provider("SMS"), FailClosedUnconfiguredProvider)
    _, d_prod = svc.create_notification(
        user_id=worker.id,
        notification_type="TEST_NOTIFICATION",
        entity_type="user",
        entity_id="2",
    )
    db_session.commit()
    sms_prod = next(d for d in d_prod if d.channel == "SMS")
    prod_out = svc.dispatch_delivery(sms_prod.id)
    assert prod_out["outcome"] == "SUPPRESSED"
    assert prod_out["reason"] == "ADMIN_DISABLED"

    # 5. External delivery rate limit helper bounds bursts
    rclient = get_redis_client()
    for k in list(rclient.scan_iter(match="ratelimit:ext_notify_*")):
        rclient.delete(k)
    monkeypatch.setattr(settings, "NOTIFY_USER_RATE_LIMIT_PER_HOUR", 2)
    assert check_external_delivery_rate_limits(rclient, user_id=worker.id) is True
    assert check_external_delivery_rate_limits(rclient, user_id=worker.id) is True
    assert check_external_delivery_rate_limits(rclient, user_id=worker.id) is False


def test_p24_admin_template_validation_audit_and_masked_deliveries_boundary(
    client: TestClient,
    db_session: Session,
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Admin Tpl")
    worker = _create_user(
        db_session,
        role="WORKER",
        name="Worker Tpl",
        email="maskedtarget@example.com",
        mobile="9123456789",
        email_verified=True,
    )
    db_session.add(
        ChannelPreference(
            user_id=worker.id,
            channel="EMAIL",
            opted_in=True,
            opted_in_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    # Worker has notification with private body
    svc = NotificationService(db_session, delivery_dispatcher=lambda _d, _e: None)
    svc.create_notification(
        user_id=worker.id,
        notification_type="ASSESSMENT_ASSIGNED",
        entity_type="assessment",
        entity_id="101",
    )
    db_session.commit()

    admin_hdr = _auth_header(client, admin)
    worker_hdr = _auth_header(client, worker)

    # Worker forbidden on admin notification endpoints
    assert (
        client.get("/api/v1/admin/notifications/templates", headers=worker_hdr).status_code
        == 403
    )
    assert (
        client.get("/api/v1/admin/notifications/deliveries", headers=worker_hdr).status_code
        == 403
    )

    # Template validation failures: unknown placeholder, markup, external URL, SMS GSM cap
    bad_payloads = [
        {"body": "Score updated {score} at {link}", "subject": "Update"},
        {"body": "<b>Html</b> not allowed {link}", "subject": "Update"},
        {"body": "Click https://evil.example.org/phish for {link}", "subject": "Update"},
    ]
    for bp in bad_payloads:
        r = client.put(
            "/api/v1/admin/notifications/templates/ASSESSMENT_ASSIGNED/EMAIL/en",
            headers=admin_hdr,
            json=bp,
        )
        assert r.status_code == 400, f"Expected 400 for {bp}"

    r_sms_long = client.put(
        "/api/v1/admin/notifications/templates/ASSESSMENT_ASSIGNED/SMS/en",
        headers=admin_hdr,
        json={"body": "A" * 165},
    )
    assert r_sms_long.status_code == 400

    # Tamil SMS Unicode warning (>70 chars rendered, <=160) succeeds with warnings
    r_sms_ta = client.put(
        "/api/v1/admin/notifications/templates/ASSESSMENT_ASSIGNED/SMS/ta",
        headers=admin_hdr,
        json={
            "body": "உங்கள் மதிப்பீடு குறித்த புதிய அறிவிப்பு உள்ளது. முழு விவரங்களுக்கு பார்க்க: {link}"
        },
    )
    assert r_sms_ta.status_code == 200, r_sms_ta.text
    assert len(r_sms_ta.json()["data"]["warnings"]) >= 1

    # Preview endpoint works safely
    r_prev = client.post(
        "/api/v1/admin/notifications/templates/preview",
        headers=admin_hdr,
        json={
            "channel": "EMAIL",
            "language": "en",
            "subject": "SkillBridge Notice",
            "body": "Scheduled update on {date} at {time}. Open {link}",
        },
    )
    assert r_prev.status_code == 200
    assert "2026-12-10" in r_prev.json()["data"]["body"]

    # Admin template update is audited with before/after
    r_upd = client.put(
        "/api/v1/admin/notifications/templates/ASSESSMENT_ASSIGNED/EMAIL/en",
        headers=admin_hdr,
        json={"subject": "Updated Assignment Notice", "body": "View update at {link}"},
    )
    assert r_upd.status_code == 200
    tpl_audit = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "NOTIFICATION_TEMPLATE_UPDATED")
    )
    assert tpl_audit is not None
    assert tpl_audit.old_value is not None and tpl_audit.new_value is not None

    # Override 9: Admin deliveries list is masked, has NO bodies/titles or user inbox access
    r_del = client.get("/api/v1/admin/notifications/deliveries", headers=admin_hdr)
    assert r_del.status_code == 200
    body_text = r_del.text
    assert "maskedtarget@example.com" not in body_text
    assert "m***@example.com" in body_text
    for row in r_del.json()["data"]["items"]:
        assert "body" not in row
        assert "title" not in row

    # Admin calling /notifications sees ONLY admin's own notifications (zero worker rows)
    r_admin_inbox = client.get("/api/v1/notifications", headers=admin_hdr)
    assert r_admin_inbox.status_code == 200
    assert r_admin_inbox.json()["data"]["total"] == 0

    # User A cannot mark User B's notification read
    worker_notif = db_session.scalar(
        select(Notification).where(Notification.user_id == worker.id)
    )
    assert worker_notif is not None
    r_other_read = client.post(
        f"/api/v1/notifications/{worker_notif.id}/read", headers=admin_hdr
    )
    assert r_other_read.status_code == 404


def test_p24_appeals_lifecycle_coi_permissions_and_immutability_snapshot(
    client: TestClient,
    db_session: Session,
) -> None:
    fx = _seed_released_assessment_bundle(db_session)
    worker_hdr = _auth_header(client, fx["worker"])
    other_worker_hdr = _auth_header(client, fx["other_worker"])
    assessor_hdr = _auth_header(client, fx["assessor"])
    decider_hdr = _auth_header(client, fx["reviewer_decider"])
    reviewer_hdr = _auth_header(client, fx["reviewer_other"])
    admin_hdr = _auth_header(client, fx["admin"])

    assn: AssessmentAssignment = fx["assignment"]

    # Snapshot immutable targets BEFORE any appeal operations
    snap_before = (
        db_session.scalar(
            select(AssessmentResult.score).where(AssessmentResult.assignment_id == assn.id)
        ),
        db_session.scalar(select(Evidence.status).where(Evidence.assignment_id == assn.id)),
        db_session.scalar(select(SkillGapRun.status).where(SkillGapRun.assignment_id == assn.id)),
        db_session.scalar(select(TrainingPlan.status).where(TrainingPlan.assignment_id == assn.id)),
        db_session.scalar(
            select(AssessmentReport.status).where(AssessmentReport.assignment_id == assn.id)
        ),
        db_session.scalar(
            select(ReportDecision.decision).where(ReportDecision.assignment_id == assn.id)
        ),
    )

    # Other worker cannot raise appeal on someone else's assignment
    assert (
        client.post(
            "/api/v1/workers/me/appeals",
            headers=other_worker_hdr,
            json={
                "assignment_id": assn.id,
                "subject_type": "REPORT_DECISION",
                "reason": "Trying to appeal another worker's assignment.",
            },
        ).status_code
        == 403
    )

    # OTHER requires category (Override 4)
    assert (
        client.post(
            "/api/v1/workers/me/appeals",
            headers=worker_hdr,
            json={
                "assignment_id": assn.id,
                "subject_type": "OTHER",
                "reason": "Missing category should be rejected clearly.",
            },
        ).status_code
        == 422
    )

    # Markup / HTML tags rejected in appeal reason (Override 5)
    assert (
        client.post(
            "/api/v1/workers/me/appeals",
            headers=worker_hdr,
            json={
                "assignment_id": assn.id,
                "subject_type": "REPORT_DECISION",
                "reason": "<script>alert(1)</script> Requesting human check.",
            },
        ).status_code
        == 422
    )

    # 1. Worker raises REPORT_DECISION appeal cleanly
    r_dec_app = client.post(
        "/api/v1/workers/me/appeals",
        headers=worker_hdr,
        json={
            "assignment_id": assn.id,
            "subject_type": "REPORT_DECISION",
            "reason": "I would like a human review of the decision summary wording.",
        },
    )
    assert r_dec_app.status_code == 201, r_dec_app.text
    dec_appeal_id = r_dec_app.json()["data"]["id"]
    assert "does not itself change" in r_dec_app.json()["data"]["disclaimer"]

    # Duplicate open appeal for same subject -> 409
    assert (
        client.post(
            "/api/v1/workers/me/appeals",
            headers=worker_hdr,
            json={
                "assignment_id": assn.id,
                "subject_type": "REPORT_DECISION",
                "reason": "Second concurrent appeal on the same decision.",
            },
        ).status_code
        == 409
    )

    # 2. Worker raises OTHER(scheduling) appeal to test assessor internal note + forbidden respond
    r_sched_app = client.post(
        "/api/v1/workers/me/appeals",
        headers=worker_hdr,
        json={
            "assignment_id": assn.id,
            "subject_type": "OTHER",
            "category": "scheduling",
            "reason": "Arrival time recorded on site was earlier than slot end.",
        },
    )
    assert r_sched_app.status_code == 201, r_sched_app.text
    sched_appeal_id = r_sched_app.json()["data"]["id"]

    # Assessor CANNOT view REPORT_DECISION appeals, CAN view OTHER/GAP/TRAINING on own assignment
    assert client.get(f"/api/v1/appeals/{dec_appeal_id}", headers=assessor_hdr).status_code == 403
    assert client.get(f"/api/v1/appeals/{sched_appeal_id}", headers=assessor_hdr).status_code == 200

    # Assessor CAN start review & add internal_note, but gets 403 on respond and close (Override 3)
    r_assessor_note = client.post(
        f"/api/v1/appeals/{sched_appeal_id}/internal-note",
        headers=assessor_hdr,
        json={"note": "Assessor confirms candidate arrived on time.", "expected_version": 1},
    )
    assert r_assessor_note.status_code == 200
    assert (
        client.post(
            f"/api/v1/appeals/{sched_appeal_id}/respond",
            headers=assessor_hdr,
            json={
                "response_text": "Assessor should never be allowed to issue formal worker reply.",
                "expected_version": 2,
            },
        ).status_code
        == 403
    )

    # Internal note is NEVER exposed to worker
    r_worker_list = client.get("/api/v1/workers/me/appeals", headers=worker_hdr)
    assert r_worker_list.status_code == 200
    worker_list_text = r_worker_list.text
    assert "Assessor confirms candidate" not in worker_list_text
    for item in r_worker_list.json()["data"]:
        assert "internal_note" not in item

    # Worker cannot call handler endpoints
    assert client.get("/api/v1/appeals", headers=worker_hdr).status_code == 403

    # Deciding reviewer has COI on REPORT_DECISION appeal -> 403 when responding
    assert (
        client.post(
            f"/api/v1/appeals/{dec_appeal_id}/respond",
            headers=decider_hdr,
            json={
                "response_text": "Attempting to review my own prior decision.",
                "expected_version": 1,
            },
        ).status_code
        == 403
    )

    # Independent Awarding Reviewer starts review & responds cleanly
    r_start = client.post(
        f"/api/v1/appeals/{dec_appeal_id}/start-review",
        headers=reviewer_hdr,
        json={"expected_version": 1, "note": "Independent review picked up."},
    )
    assert r_start.status_code == 200
    # Stale version -> 409
    assert (
        client.post(
            f"/api/v1/appeals/{dec_appeal_id}/respond",
            headers=reviewer_hdr,
            json={
                "response_text": "Stale version response should fail cleanly.",
                "expected_version": 1,
            },
        ).status_code
        == 409
    )
    # Current version=2 succeeds and appends official disclaimer notice (Override 5)
    r_resp = client.post(
        f"/api/v1/appeals/{dec_appeal_id}/respond",
        headers=reviewer_hdr,
        json={
            "response_text": (
                "We reviewed the official summary notes and verified the published text."
            ),
            "internal_note": "Confidential handler note not for worker",
            "close_immediately": True,
            "expected_version": 2,
        },
    )
    assert r_resp.status_code == 200
    assert r_resp.json()["data"]["status"] == "CLOSED"

    # Worker sees response_text + disclaimer, NEVER internal_note, content-free alerts
    r_wrk_after = client.get("/api/v1/workers/me/appeals", headers=worker_hdr)
    assert "Confidential handler note" not in r_wrk_after.text
    dec_item = next(i for i in r_wrk_after.json()["data"] if i["id"] == dec_appeal_id)
    assert "verified the published text" in (dec_item["response_text"] or "")
    assert "does not itself change" in (dec_item["disclaimer"] or "")

    notifs = client.get("/api/v1/notifications", headers=worker_hdr).json()["data"]["items"]
    assert any(n["notification_type"] == "APPEAL_RESPONDED" for n in notifs)
    for n in notifs:
        assert "APPROVED" not in n["title"] and "APPROVED" not in n["body"]
        assert "Confidential" not in n["body"]

    # Admin closes scheduling appeal, worker raises & withdraws a GAP_RESULT appeal
    r_adm_resp = client.post(
        f"/api/v1/appeals/{sched_appeal_id}/respond",
        headers=admin_hdr,
        json={
            "response_text": (
                "Schedule log confirmed accurately; record updated for attendance note only."
            ),
            "close_immediately": True,
            "expected_version": 2,
        },
    )
    assert r_adm_resp.status_code == 200

    # 6th appeal POST hits rate limit (APPEAL_CREATE_RATE_LIMIT_PER_MINUTE=5); verify 429 then reset
    r_rl = client.post(
        "/api/v1/workers/me/appeals",
        headers=worker_hdr,
        json={
            "assignment_id": assn.id,
            "subject_type": "GAP_RESULT",
            "reason": "Rate-limited check before clearing counter.",
        },
    )
    assert r_rl.status_code == 429
    rc = get_redis_client()
    for rk in list(rc.scan_iter(match="ratelimit:appeal_create:*")):
        rc.delete(rk)

    r_gap_app = client.post(
        "/api/v1/workers/me/appeals",
        headers=worker_hdr,
        json={
            "assignment_id": assn.id,
            "subject_type": "GAP_RESULT",
            "reason": "Question regarding gap label clarity.",
        },
    )
    assert r_gap_app.status_code == 201
    gap_id = r_gap_app.json()["data"]["id"]
    r_wd = client.post(
        f"/api/v1/workers/me/appeals/{gap_id}/withdraw",
        headers=worker_hdr,
        json={"expected_version": 1},
    )
    assert r_wd.status_code == 200
    assert r_wd.json()["data"]["status"] == "WITHDRAWN"

    # Snapshot verification: ZERO changes to assessment, evidence, gap, training, or decision!
    snap_after = (
        db_session.scalar(
            select(AssessmentResult.score).where(AssessmentResult.assignment_id == assn.id)
        ),
        db_session.scalar(select(Evidence.status).where(Evidence.assignment_id == assn.id)),
        db_session.scalar(select(SkillGapRun.status).where(SkillGapRun.assignment_id == assn.id)),
        db_session.scalar(select(TrainingPlan.status).where(TrainingPlan.assignment_id == assn.id)),
        db_session.scalar(
            select(AssessmentReport.status).where(AssessmentReport.assignment_id == assn.id)
        ),
        db_session.scalar(
            select(ReportDecision.decision).where(ReportDecision.assignment_id == assn.id)
        ),
    )
    assert snap_before == snap_after
    events = list(
        db_session.scalars(
            select(WorkerAppealEvent).where(WorkerAppealEvent.appeal_id == dec_appeal_id)
        ).all()
    )
    assert len(events) >= 3
    appeals_count = db_session.scalars(select(WorkerAppeal)).all()
    assert len(appeals_count) == 3


def test_p24_help_rules_pure_and_next_steps_endpoint(
    client: TestClient,
    db_session: Session,
) -> None:
    # 1. Pure unit tests on rules
    w_incomplete = compute_worker_next_steps(
        WorkerHelpStatusInput(
            profile_completion_pct=50,
            has_required_consents=False,
            submitted_experiences=0,
            declared_skills=0,
            confirmed_skills=0,
            has_qualification_choice=False,
            assignment_status=None,
            has_released_report=False,
            approved_training_modules=0,
            training_enrolments=0,
        )
    )
    assert [s.step_key for s in w_incomplete] == [
        "COMPLETE_PROFILE",
        "GRANT_CONSENTS",
        "ADD_EXPERIENCE",
    ]
    w_released = compute_worker_next_steps(
        WorkerHelpStatusInput(
            profile_completion_pct=100,
            has_required_consents=True,
            submitted_experiences=2,
            declared_skills=3,
            confirmed_skills=2,
            has_qualification_choice=True,
            assignment_status="APPROVED",
            has_released_report=True,
            approved_training_modules=2,
            training_enrolments=0,
        )
    )
    assert [s.step_key for s in w_released] == ["VIEW_RELEASED_REPORT", "EXPLORE_TRAINING"]
    # Ensure keys reveal ZERO outcome words (no approved/rejected/pass/fail)
    for item in w_released:
        text_blob = f"{item.step_key} {item.title_key} {item.description_key}".lower()
        assert "approved" not in text_blob
        assert "rejected" not in text_blob
        assert "competent" not in text_blob

    a_steps = compute_assessor_next_steps(
        AssessorHelpStatusInput(
            pending_evidence_verifications=2,
            in_progress_assessments=1,
            open_sync_conflicts=1,
            gap_analysis_pending_assignments=0,
            reports_ready_to_submit=1,
            open_non_decision_appeals=1,
        )
    )
    assert a_steps[0].step_key == "RESOLVE_SYNC_CONFLICTS"
    assert len(a_steps) == 5

    adm_steps = compute_admin_next_steps(
        AdminHelpStatusInput(
            awaiting_reviewer_assignments=3,
            open_appeals=1,
            failed_report_pdfs=1,
            failed_notification_deliveries=2,
            pending_assessor_credentials=0,
        )
    )
    assert len(adm_steps) == 4

    rev_steps = compute_reviewer_next_steps(
        ReviewerHelpStatusInput(reports_awaiting_decision=2, open_decision_appeals=1)
    )
    assert [s.step_key for s in rev_steps] == ["DECIDE_REPORTS", "REVIEW_APPEALS"]

    # 2. Live GET /help/next-steps endpoint smoke test
    fx = _seed_released_assessment_bundle(db_session)
    for role_user in (fx["worker"], fx["assessor"], fx["admin"], fx["reviewer_other"]):
        r = client.get("/api/v1/help/next-steps", headers=_auth_header(client, role_user))
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert isinstance(data, list)
        assert "APPROVED" not in r.text and "REJECTED" not in r.text
