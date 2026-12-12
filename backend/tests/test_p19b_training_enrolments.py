from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.storage import get_object_storage
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    Notification,
)
from app.modules.assessors.models import AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.evidence.scanner import (
    ScannerTechnicalError,
    ScannerUnreachableError,
    ScanResult,
)
from app.modules.qualifications.models import PerformanceCriterion
from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.training.enrolment_service import (
    _today_ist,
    get_training_malware_scanner,
)
from app.modules.training.models import (
    TrainingEnrolment,
    TrainingModule,
    TrainingPlan,
    TrainingProofAccessLog,
    TrainingProvider,
)
from app.modules.users.models import User
from app.modules.workers.models import WorkerProfile
from tests.test_p19_training_catalogue import (
    _create_user,
    _headers,
    _setup_approved_gap_context,
)


class _MemoryStorage:
    """In-memory ObjectStorage test double capturing exact stored keys and deletes."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.presigned_calls: list[dict[str, object]] = []

    def upload_bytes(
        self,
        *,
        prefix: str,
        extension: str,
        content: bytes,
        content_type: str,
    ) -> str:
        clean_prefix = prefix.strip("/")
        key = f"{clean_prefix}/{uuid.uuid4().hex}{extension}"
        self.objects[key] = bytes(content)
        return key

    def delete_object(self, key: str) -> None:
        self.objects.pop(key, None)

    def generate_presigned_get_url(
        self,
        *,
        key: str,
        mime_type: str,
        original_filename: str,
        expires_in_seconds: int = 180,
        force_attachment: bool = False,
    ) -> str:
        self.presigned_calls.append(
            {
                "key": key,
                "mime_type": mime_type,
                "original_filename": original_filename,
                "expires_in_seconds": expires_in_seconds,
                "force_attachment": force_attachment,
            }
        )
        disp = "attachment" if force_attachment else "inline"
        return (
            f"https://minio.example.test/bucket/{key}"
            f"?X-Amz-Expires={expires_in_seconds}&disposition={disp}"
        )


class _StubScanner:
    """Configurable MalwareScanner test double."""

    def __init__(self, outcome: str = "CLEAN") -> None:
        self.outcome = outcome

    def scan_file(self, file_path: str) -> ScanResult:
        if self.outcome == "INFECTED":
            return ScanResult(status="INFECTED", signature="Eicar-Test-Signature")
        if self.outcome == "UNREACHABLE":
            raise ScannerUnreachableError("clamd unavailable")
        if self.outcome == "ERROR":
            raise ScannerTechnicalError("clamd failed")
        return ScanResult(status="CLEAN")


_VALID_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def _create_and_approve_plan(
    client: TestClient,
    assessor_user: User,
    assignment_id: int,
    *,
    approve_all: bool = True,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    gen = client.post(
        f"/api/v1/training/plans/generate/{assignment_id}",
        headers=_headers(assessor_user),
    )
    assert gen.status_code == 200
    plan = gen.json()["data"]
    recs = plan["recommendations"]
    for idx, rec in enumerate(recs):
        decision = "APPROVED" if (approve_all or idx == 0) else "REJECTED"
        body = (
            {"decision": decision}
            if decision == "APPROVED"
            else {"decision": "REJECTED", "reason": "Rejected for enrolment eligibility test"}
        )
        d = client.post(
            f"/api/v1/training/recommendations/{rec['id']}/decide",
            json=body,
            headers=_headers(assessor_user),
        )
        assert d.status_code == 200
    app_res = client.post(
        f"/api/v1/training/plans/{plan['id']}/approve",
        json={},
        headers=_headers(assessor_user),
    )
    assert app_res.status_code == 200
    approved = app_res.json()["data"]
    return approved, approved["recommendations"]


def test_p19b_enrolment_eligibility_prereqs_and_unique_active_index(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, _other_a, w_user, worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="301"
    )
    # Generate DRAFT plan first (NOT approved yet).
    draft_res = client.post(
        f"/api/v1/training/plans/generate/{assn.id}",
        headers=_headers(a_user),
    )
    assert draft_res.status_code == 200
    draft_recs = draft_res.json()["data"]["recommendations"]
    target_rec_id = draft_recs[0]["id"]

    # Blocked while plan is DRAFT.
    b_draft = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": target_rec_id},
        headers=_headers(w_user),
    )
    assert b_draft.status_code == 409

    # Approve first recommendation only, reject the rest, approve plan.
    plan, recs = _create_and_approve_plan(client, a_user, assn.id, approve_all=False)
    approved_rec = next(r for r in recs if r["decision"] == "APPROVED")
    rejected_rec = next(r for r in recs if r["decision"] == "REJECTED")

    # Blocked for REJECTED recommendation.
    b_rej = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": rejected_rec["id"]},
        headers=_headers(w_user),
    )
    assert b_rej.status_code == 409

    # Configure module with free-text prerequisite + catalogue prerequisite + blocked states.
    mod = db_session.get(TrainingModule, approved_rec["module_id"])
    assert mod is not None
    prereq_mod = db_session.scalar(
        select(TrainingModule).where(
            TrainingModule.code != mod.code,
            TrainingModule.is_latest.is_(True),
        )
    )
    assert prereq_mod is not None

    # 1) Inactive module blocked.
    mod.active = False
    db_session.commit()
    assert (
        client.post(
            "/api/v1/workers/me/training/enrolments",
            json={"recommendation_id": approved_rec["id"]},
            headers=_headers(w_user),
        ).status_code
        == 409
    )
    mod.active = True

    # 2) Zero seats blocked.
    mod.seats_available = 0
    db_session.commit()
    r_seats = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": approved_rec["id"]},
        headers=_headers(w_user),
    )
    assert r_seats.status_code == 409
    assert "seats" in r_seats.json()["error"]["message"].lower()
    mod.seats_available = 10

    # 3) Past start date blocked.
    mod.next_start_date = _today_ist() - timedelta(days=1)
    db_session.commit()
    r_past = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": approved_rec["id"]},
        headers=_headers(w_user),
    )
    assert r_past.status_code == 409
    assert "start date" in r_past.json()["error"]["message"].lower()
    mod.next_start_date = _today_ist() + timedelta(days=7)

    # 4) Unmet catalogue prerequisite blocks worker with message naming prerequisite.
    mod.prerequisite_module_codes = [prereq_mod.code]
    mod.prerequisites_text = "Basic workshop safety orientation advised"
    db_session.commit()

    r_prereq = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": approved_rec["id"]},
        headers=_headers(w_user),
    )
    assert r_prereq.status_code == 409
    err_msg = r_prereq.json()["error"]["message"]
    assert prereq_mod.title in err_msg or prereq_mod.code in err_msg

    # Worker GET training-plan surfaces enrol_blocked_reason (no raw TM code) and warning.
    wp = client.get("/api/v1/workers/me/training-plan", headers=_headers(w_user))
    assert wp.status_code == 200
    w_mod = wp.json()["data"]["modules"][0]
    assert w_mod["can_enrol"] is False
    assert prereq_mod.title in w_mod["enrol_blocked_reason"]
    assert "Basic workshop safety orientation advised" in w_mod["prerequisite_warnings"]

    # Assigned assessor may override unmet catalogue prerequisite with reason (audited).
    ov_res = client.post(
        "/api/v1/training/enrolments/override",
        json={
            "recommendation_id": approved_rec["id"],
            "override_prerequisite_reason": (
                "Worker demonstrated equivalent workshop experience on site"
            ),
        },
        headers=_headers(a_user),
    )
    assert ov_res.status_code == 201
    enr_data = ov_res.json()["data"]
    assert enr_data["status"] == "ENROLLED"
    assert enr_data["prerequisite_overridden"] is True
    assert enr_data["unmet_prerequisite_codes"] == [prereq_mod.code]

    audit_ov = db_session.scalar(
        select(AuditLog).where(
            AuditLog.entity == "training_enrolment",
            AuditLog.entity_id == str(enr_data["id"]),
            AuditLog.action == "TRAINING_ENROLMENT_CONFIRMED",
        )
    )
    assert audit_ov is not None
    assert audit_ov.new_value is not None
    assert audit_ov.new_value["override_prerequisite"] is True

    # Confirm repeat is idempotent (no duplicate notification).
    ov_confirm_repeat = client.post(
        f"/api/v1/training/enrolments/{enr_data['id']}/confirm",
        json={},
        headers=_headers(a_user),
    )
    assert ov_confirm_repeat.status_code == 200
    notif_count = len(
        db_session.scalars(
            select(Notification).where(
                Notification.user_id == w_user.id,
                Notification.notification_type == "TRAINING_ENROLMENT_CONFIRMED",
            )
        ).all()
    )
    assert notif_count == 1

    # Partial unique index uq_training_enrolments_one_active blocks direct second active row.
    with pytest.raises(IntegrityError):
        db_session.add(
            TrainingEnrolment(
                worker_id=worker.id,
                plan_recommendation_id=approved_rec["id"],
                module_id=mod.id,
                module_code=mod.code,
                module_revision=mod.revision,
                status="REQUESTED",
                version=1,
            )
        )
        db_session.flush()
    db_session.rollback()


def test_p19b_state_machine_all_transitions_optimistic_lock_and_rate_limit(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, a_user, _other_a, w_user, worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="302"
    )
    other_w_user = _create_user(
        db_session, name="Other Worker", role="WORKER", mobile="+919800033302"
    )
    db_session.add(
        WorkerProfile(
            user_id=other_w_user.id,
            trade="Tailoring",
            years_experience=1,
            location="Madurai",
            preferred_language="en",
        )
    )
    db_session.commit()
    _plan, recs = _create_and_approve_plan(client, a_user, assn.id, approve_all=True)
    assert len(recs) >= 2

    rec1, rec2 = recs[0], recs[1]

    # Case A: REQUESTED -> WITHDRAWN by worker, idempotent repeat, terminal check.
    req1 = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": rec1["id"], "note": "Need morning slot"},
        headers=_headers(w_user),
    )
    assert req1.status_code == 201
    e1_id = req1.json()["data"]["id"]

    # Illegal transition REQUESTED -> COMPLETED rejected with 409.
    assert (
        client.post(
            f"/api/v1/training/enrolments/{e1_id}/confirm-completion",
            json={"reason": "Cannot skip"},
            headers=_headers(a_user),
        ).status_code
        == 409
    )

    # Other worker cannot touch or view (403).
    assert (
        client.post(
            f"/api/v1/workers/me/training/enrolments/{e1_id}/withdraw",
            json={"note": "Hack"},
            headers=_headers(other_w_user),
        ).status_code
        == 403
    )

    wd1 = client.post(
        f"/api/v1/workers/me/training/enrolments/{e1_id}/withdraw",
        json={"note": "Schedule conflict"},
        headers=_headers(w_user),
    )
    assert wd1.status_code == 200
    assert wd1.json()["data"]["status"] == "WITHDRAWN"

    # Idempotent withdraw repeat with same note -> 200; terminal -> ENROLLED is 409.
    wd1_rep = client.post(
        f"/api/v1/workers/me/training/enrolments/{e1_id}/withdraw",
        json={"note": "Schedule conflict"},
        headers=_headers(w_user),
    )
    assert wd1_rep.status_code == 200
    assert (
        client.post(
            f"/api/v1/training/enrolments/{e1_id}/confirm",
            json={},
            headers=_headers(a_user),
        ).status_code
        == 409
    )

    # Case B: REQUESTED -> DECLINED (reason required), idempotent repeat, no duplicate notif.
    req2 = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": rec2["id"]},
        headers=_headers(w_user),
    )
    assert req2.status_code == 201
    e2_id = req2.json()["data"]["id"]

    dec2 = client.post(
        f"/api/v1/training/enrolments/{e2_id}/decline",
        json={"reason": "Batch deferred to next quarter"},
        headers=_headers(a_user),
    )
    assert dec2.status_code == 200
    assert dec2.json()["data"]["status"] == "DECLINED"
    dec2_rep = client.post(
        f"/api/v1/training/enrolments/{e2_id}/decline",
        json={"reason": "Batch deferred to next quarter"},
        headers=_headers(a_user),
    )
    assert dec2_rep.status_code == 200
    dec_notifs = db_session.scalars(
        select(Notification).where(
            Notification.user_id == w_user.id,
            Notification.notification_type == "TRAINING_ENROLMENT_DECLINED",
        )
    ).all()
    assert len(dec_notifs) == 1

    # Case C: REQUESTED -> ENROLLED -> IN_PROGRESS -> progress(100) triggers nothing ->
    # COMPLETION_CLAIMED -> IN_PROGRESS (reject claim) -> COMPLETION_CLAIMED -> WITHDRAWN.
    # After WITHDRAWN (terminal), a fresh active enrolment on rec1 succeeds cleanly.
    req3 = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": rec1["id"]},
        headers=_headers(w_user),
    )
    assert req3.status_code == 201
    e3_id = req3.json()["data"]["id"]

    conf3 = client.post(
        f"/api/v1/training/enrolments/{e3_id}/confirm",
        json={},
        headers=_headers(a_user),
    )
    assert conf3.status_code == 200
    assert conf3.json()["data"]["status"] == "ENROLLED"

    # Admin can also trigger ENROLLED -> IN_PROGRESS per spec.
    start3 = client.post(
        f"/api/v1/training/enrolments/{e3_id}/start",
        json={},
        headers=_headers(admin),
    )
    assert start3.status_code == 200
    assert start3.json()["data"]["status"] == "IN_PROGRESS"
    v_curr = start3.json()["data"]["version"]

    # Optimistic lock conflict on stale version -> 409.
    stale_patch = client.patch(
        f"/api/v1/workers/me/training/enrolments/{e3_id}/progress",
        json={"version": v_curr + 99, "reported_progress_percent": 50},
        headers=_headers(w_user),
    )
    assert stale_patch.status_code == 409

    # Reaching 100 triggers NOTHING (status stays IN_PROGRESS).
    prog100 = client.patch(
        f"/api/v1/workers/me/training/enrolments/{e3_id}/progress",
        json={
            "version": v_curr,
            "reported_progress_percent": 100,
            "note": "Finished all practical exercises",
        },
        headers=_headers(w_user),
    )
    assert prog100.status_code == 200
    assert prog100.json()["data"]["reported_progress_percent"] == 100
    assert prog100.json()["data"]["status"] == "IN_PROGRESS"
    assert prog100.json()["data"]["progress_is_self_reported"] is True
    v_after_prog = prog100.json()["data"]["version"]
    assert v_after_prog > v_curr

    # Rate limit progress endpoint cleanly (2 PATCH requests already counted in window).
    monkeypatch.setattr(settings, "TRAINING_PROGRESS_RATE_LIMIT_PER_MINUTE", 3)
    rl1 = client.patch(
        f"/api/v1/workers/me/training/enrolments/{e3_id}/progress",
        json={"version": v_after_prog, "reported_progress_percent": 100},
        headers=_headers(w_user),
    )
    assert rl1.status_code == 200
    rl2 = client.patch(
        f"/api/v1/workers/me/training/enrolments/{e3_id}/progress",
        json={"version": rl1.json()["data"]["version"], "reported_progress_percent": 100},
        headers=_headers(w_user),
    )
    assert rl2.status_code == 429
    monkeypatch.setattr(settings, "TRAINING_PROGRESS_RATE_LIMIT_PER_MINUTE", 30)

    # Claim completion without proof or provider reference -> 409.
    bad_claim = client.post(
        f"/api/v1/workers/me/training/enrolments/{e3_id}/claim-completion",
        json={},
        headers=_headers(w_user),
    )
    assert bad_claim.status_code == 409

    # Claim completion with provider_reference_text -> COMPLETION_CLAIMED + minimal assessor notif.
    ok_claim = client.post(
        f"/api/v1/workers/me/training/enrolments/{e3_id}/claim-completion",
        json={"provider_reference_text": "CERT-REG-2026-889"},
        headers=_headers(w_user),
    )
    assert ok_claim.status_code == 200
    assert ok_claim.json()["data"]["status"] == "COMPLETION_CLAIMED"

    # Reject claim -> IN_PROGRESS + minimal worker notif.
    rej_claim = client.post(
        f"/api/v1/training/enrolments/{e3_id}/reject-claim",
        json={"reason": "Reference number not legible; upload certificate scan"},
        headers=_headers(a_user),
    )
    assert rej_claim.status_code == 200
    assert rej_claim.json()["data"]["status"] == "IN_PROGRESS"

    # Re-claim then test Override 3: COMPLETION_CLAIMED -> WITHDRAWN by worker.
    ok_claim2 = client.post(
        f"/api/v1/workers/me/training/enrolments/{e3_id}/claim-completion",
        json={"provider_reference_text": "CERT-REG-2026-900"},
        headers=_headers(w_user),
    )
    assert ok_claim2.status_code == 200
    wd_claimed = client.post(
        f"/api/v1/workers/me/training/enrolments/{e3_id}/withdraw",
        json={"note": "Switching to another batch"},
        headers=_headers(w_user),
    )
    assert wd_claimed.status_code == 200
    assert wd_claimed.json()["data"]["status"] == "WITHDRAWN"


def test_p19b_proof_upload_scan_fail_closed_cap_urls_and_claim_validity(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admin, a_user, _other_a, w_user, _worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="303"
    )
    _plan, recs = _create_and_approve_plan(client, a_user, assn.id, approve_all=True)

    storage = _MemoryStorage()
    scanner = _StubScanner("CLEAN")
    client.app.dependency_overrides[get_object_storage] = lambda: storage
    client.app.dependency_overrides[get_training_malware_scanner] = lambda: scanner

    req = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": recs[0]["id"]},
        headers=_headers(w_user),
    )
    enr_id = req.json()["data"]["id"]

    # Upload blocked in REQUESTED status.
    assert (
        client.post(
            f"/api/v1/workers/me/training/enrolments/{enr_id}/proofs",
            files={"file": ("cert.pdf", _VALID_PDF, "application/pdf")},
            headers=_headers(w_user),
        ).status_code
        == 409
    )

    client.post(f"/api/v1/training/enrolments/{enr_id}/confirm", json={}, headers=_headers(a_user))
    client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/start", json={}, headers=_headers(w_user)
    )

    # Magic-number mismatch rejected (415), nothing stored.
    bad_type = client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/proofs",
        files={"file": ("fake.pdf", b"NOT_A_PDF", "application/pdf")},
        headers=_headers(w_user),
    )
    assert bad_type.status_code == 415
    assert len(storage.objects) == 0

    # Size limit rejected (413), nothing stored.
    monkeypatch.setattr(settings, "MAX_DOCUMENT_SIZE_BYTES", 10)
    too_big = client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/proofs",
        files={"file": ("big.pdf", _VALID_PDF, "application/pdf")},
        headers=_headers(w_user),
    )
    assert too_big.status_code == 413
    assert len(storage.objects) == 0
    monkeypatch.setattr(settings, "MAX_DOCUMENT_SIZE_BYTES", 20 * 1024 * 1024)

    # Infected scan rejected BEFORE storing anything in MinIO!
    scanner.outcome = "INFECTED"
    inf_res = client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/proofs",
        files={"file": ("virus.pdf", _VALID_PDF, "application/pdf")},
        headers=_headers(w_user),
    )
    assert inf_res.status_code == 422
    assert len(storage.objects) == 0

    # Scanner unavailable fails closed in production mode -> 503, nothing stored.
    scanner.outcome = "UNREACHABLE"
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "CLAMAV_DEV_ALLOW_SKIP", True)
    unavail_prod = client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/proofs",
        files={"file": ("cert.pdf", _VALID_PDF, "application/pdf")},
        headers=_headers(w_user),
    )
    assert unavail_prod.status_code == 503
    assert len(storage.objects) == 0
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "CLAMAV_DEV_ALLOW_SKIP", False)

    # Clean upload succeeds, key never exposed in worker/reviewer responses.
    scanner.outcome = "CLEAN"
    uploaded_ids: list[int] = []
    for idx in range(5):
        up = client.post(
            f"/api/v1/workers/me/training/enrolments/{enr_id}/proofs",
            files={"file": (f"../secret\\cert_{idx}.pdf", _VALID_PDF, "application/pdf")},
            headers=_headers(w_user),
        )
        assert up.status_code == 201
        p_data = up.json()["data"]
        assert "storage_key" not in p_data
        assert p_data["original_filename"] == f"cert_{idx}.pdf"
        assert p_data["scan_status"] == "CLEAN"
        uploaded_ids.append(p_data["id"])

    assert len(storage.objects) == 5

    # Override 4: cap of 5 proofs enforced.
    up6 = client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/proofs",
        files={"file": ("cert_6.pdf", _VALID_PDF, "application/pdf")},
        headers=_headers(w_user),
    )
    assert up6.status_code == 409
    assert up6.json()["error"]["code"] == "MAX_PROOFS_EXCEEDED"

    # Worker claims completion -> COMPLETION_CLAIMED.
    claim = client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/claim-completion",
        json={},
        headers=_headers(w_user),
    )
    assert claim.status_code == 200
    assert claim.json()["data"]["claim_valid"] is True

    # Signed proof URL issuance: expires cleanly, logs access & audit, never exposes URL in audit.
    url_res = client.get(
        f"/api/v1/training/enrolments/{enr_id}/proofs/{uploaded_ids[0]}/url",
        headers=_headers(a_user),
    )
    assert url_res.status_code == 200
    u_data = url_res.json()["data"]
    assert u_data["expires_in_seconds"] == settings.EVIDENCE_STREAM_URL_EXPIRY_SECONDS
    assert "X-Amz-Expires=" in u_data["url"]
    assert (
        db_session.scalar(
            select(TrainingProofAccessLog).where(TrainingProofAccessLog.proof_id == uploaded_ids[0])
        )
        is not None
    )
    url_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.entity == "training_completion_proof",
            AuditLog.entity_id == str(uploaded_ids[0]),
            AuditLog.action == "TRAINING_PROOF_URL_ISSUED",
        )
    )
    assert url_audit is not None
    assert "minio.example.test" not in json.dumps(url_audit.new_value)

    # Rejecting 1 proof while 4 others remain non-rejected keeps claim_valid=True!
    r_rej1 = client.post(
        f"/api/v1/training/enrolments/{enr_id}/proofs/{uploaded_ids[0]}/review",
        json={"decision": "REJECTED", "comment": "First page cropped"},
        headers=_headers(a_user),
    )
    assert r_rej1.status_code == 200
    enr_check = client.get(f"/api/v1/training/enrolments/{enr_id}", headers=_headers(a_user))
    assert enr_check.json()["data"]["status"] == "COMPLETION_CLAIMED"
    assert enr_check.json()["data"]["claim_valid"] is True

    # Confirming without any ACCEPTED proof fails if no reason; succeed with ACCEPTED proof!
    assert (
        client.post(
            f"/api/v1/training/enrolments/{enr_id}/confirm-completion",
            json={},
            headers=_headers(a_user),
        ).status_code
        == 409
    )
    r_acc = client.post(
        f"/api/v1/training/enrolments/{enr_id}/proofs/{uploaded_ids[1]}/review",
        json={"decision": "ACCEPTED", "comment": "Certificate verified"},
        headers=_headers(a_user),
    )
    assert r_acc.status_code == 200
    comp = client.post(
        f"/api/v1/training/enrolments/{enr_id}/confirm-completion",
        json={},
        headers=_headers(a_user),
    )
    assert comp.status_code == 200
    assert comp.json()["data"]["status"] == "COMPLETED"
    assert comp.json()["data"]["confirmed_without_proof"] is False

    # Active assessor of the plan's assignment received the minimal reassessment hint!
    assessor_hints = client.get("/api/v1/training/reassessment-hints", headers=_headers(a_user))
    assert assessor_hints.status_code == 200
    h_list = assessor_hints.json()["data"]
    assert len(h_list) == 1
    assert "consider reassessment" in h_list[0]["title"].lower()
    assert "cert_0.pdf" not in h_list[0]["body"]
    # No new reassessment assignment was automatically created.
    all_assns = db_session.scalars(select(AssessmentAssignment.id)).all()
    assert len(all_assns) == 1


def test_p19b_assessor_lapsed_fallback_without_proof_invariant_and_new_plan(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, other_a, w_user, worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="304"
    )
    plan_data, recs = _create_and_approve_plan(client, a_user, assn.id, approve_all=True)

    # Check other unrelated assessor cannot view or confirm worker's enrolment (403).
    req = client.post(
        "/api/v1/workers/me/training/enrolments",
        json={"recommendation_id": recs[0]["id"]},
        headers=_headers(w_user),
    )
    enr_id = req.json()["data"]["id"]
    assert (
        client.get(f"/api/v1/training/enrolments/{enr_id}", headers=_headers(other_a)).status_code
        == 403
    )

    client.post(f"/api/v1/training/enrolments/{enr_id}/confirm", json={}, headers=_headers(a_user))
    client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/start", json={}, headers=_headers(w_user)
    )
    client.post(
        f"/api/v1/workers/me/training/enrolments/{enr_id}/claim-completion",
        json={"provider_reference_text": "CENTER-VERIFIED-REF-77"},
        headers=_headers(w_user),
    )

    # Snapshot assessment, results, gap run, gap results, and approved plan BEFORE completion.
    pre_assn_status = db_session.get(AssessmentAssignment, assn.id).status  # type: ignore[union-attr]
    pre_results = [
        (r.id, r.score, r.outcome)
        for r in db_session.scalars(
            select(AssessmentResult)
            .where(AssessmentResult.assignment_id == assn.id)
            .order_by(AssessmentResult.id.asc())
        ).all()
    ]
    pre_gap_run = db_session.scalar(select(SkillGapRun).where(SkillGapRun.assignment_id == assn.id))
    assert pre_gap_run is not None
    pre_gap_statuses = [
        (g.id, g.status, g.critical)
        for g in db_session.scalars(
            select(SkillGapResult)
            .where(SkillGapResult.run_id == pre_gap_run.id)
            .order_by(SkillGapResult.id.asc())
        ).all()
    ]
    pre_plan_status = db_session.get(TrainingPlan, plan_data["id"]).status  # type: ignore[union-attr]

    # Lapsed assessor post-completion window -> assessor blocked (403), only ADMIN can act.
    assn.status = "APPROVED"
    assn.updated_at = datetime.now(UTC) - timedelta(
        days=settings.ASSESSOR_POST_COMPLETION_READ_DAYS + 5
    )
    db_session.commit()

    lapsed_res = client.post(
        f"/api/v1/training/enrolments/{enr_id}/confirm-completion",
        json={"reason": "Assessor lapsed"},
        headers=_headers(a_user),
    )
    assert lapsed_res.status_code == 403
    assert (
        client.get(f"/api/v1/training/enrolments/{enr_id}", headers=_headers(a_user)).status_code
        == 403
    )

    # Also deactivate plan assessor to test Override 2: hint fallback to active ADMIN!
    assessor_prof = db_session.scalar(
        select(AssessorProfile).where(AssessorProfile.user_id == a_user.id)
    )
    assert assessor_prof is not None
    assessor_prof.active = False
    db_session.commit()

    # Admin confirms completion with written reason only -> confirmed_without_proof=True!
    adm_comp = client.post(
        f"/api/v1/training/enrolments/{enr_id}/confirm-completion",
        json={"reason": "Confirmed directly with accredited training coordinator"},
        headers=_headers(admin),
    )
    assert adm_comp.status_code == 200
    c_data = adm_comp.json()["data"]
    assert c_data["status"] == "COMPLETED"
    assert c_data["confirmed_without_proof"] is True
    assert any(
        ev["to_status"] == "COMPLETED" and ev["confirmed_without_proof"] is True
        for ev in c_data["events"]
    )

    # Snapshot invariant check AFTER completion: nothing in assessment, gaps, or plan changed!
    db_session.expire_all()
    assert db_session.get(AssessmentAssignment, assn.id).status == "APPROVED"
    post_results = [
        (r.id, r.score, r.outcome)
        for r in db_session.scalars(
            select(AssessmentResult)
            .where(AssessmentResult.assignment_id == assn.id)
            .order_by(AssessmentResult.id.asc())
        ).all()
    ]
    assert post_results == pre_results
    post_gap_run = db_session.scalar(
        select(SkillGapRun).where(SkillGapRun.assignment_id == assn.id)
    )
    assert post_gap_run is not None and post_gap_run.status == pre_gap_run.status
    post_gap_statuses = [
        (g.id, g.status, g.critical)
        for g in db_session.scalars(
            select(SkillGapResult)
            .where(SkillGapResult.run_id == pre_gap_run.id)
            .order_by(SkillGapResult.id.asc())
        ).all()
    ]
    assert post_gap_statuses == pre_gap_statuses
    assert db_session.get(TrainingPlan, plan_data["id"]).status == pre_plan_status
    assert pre_assn_status == "GAP_ANALYSIS_DONE"

    # Reassessment hint fell back to active ADMIN because assessor was inactive!
    admin_hints = db_session.scalars(
        select(Notification).where(
            Notification.user_id == admin.id,
            Notification.notification_type == "TRAINING_COMPLETED_REASSESSMENT_HINT",
        )
    ).all()
    assert len(admin_hints) == 1
    assert "consider reassessment" in admin_hints[0].title.lower()
    assert "CENTER-VERIFIED-REF-77" not in admin_hints[0].body
    assert "accredited training coordinator" not in admin_hints[0].body

    # No hint sent to inactive assessor.
    assessor_hints = db_session.scalars(
        select(Notification).where(
            Notification.user_id == a_user.id,
            Notification.notification_type == "TRAINING_COMPLETED_REASSESSMENT_HINT",
        )
    ).all()
    assert len(assessor_hints) == 0

    # Test prerequisite feed into NEW plan while existing APPROVED plan remains untouched.
    assessor_prof.active = True
    assn2 = AssessmentAssignment(
        worker_id=worker.id,
        assessor_id=assessor_prof.id,
        qualification_id=assn.qualification_id,
        qualification_version_id=assn.qualification_version_id,
        mode=assn.mode,
        status="GAP_ANALYSIS_DONE",
        created_by=admin.id,
    )
    db_session.add(assn2)
    db_session.flush()
    gap2 = SkillGapRun(
        assignment_id=assn2.id,
        worker_id=worker.id,
        qualification_id=assn.qualification_id,
        qualification_version_id=assn.qualification_version_id,
        run_number=1,
        status="APPROVED",
        engine_version=pre_gap_run.engine_version,
        input_fingerprint="f" * 64,
        total_criteria=1,
        demonstrated_count=0,
        partially_demonstrated_count=0,
        gap_identified_count=1,
        pending_verification_count=0,
        data_quality_warning_count=0,
        generated_by=a_user.id,
    )
    db_session.add(gap2)
    db_session.flush()
    target_crit_code = recs[1]["covers"][0]["criterion_code"]  # type: ignore[index]
    crit = db_session.scalar(
        select(PerformanceCriterion).where(PerformanceCriterion.criterion_code == target_crit_code)
    )
    assert crit is not None
    db_session.add(
        SkillGapResult(
            run_id=gap2.id,
            assignment_id=assn2.id,
            criterion_id=crit.id,
            nos_id=crit.nos_id,
            status="GAP_IDENTIFIED",
            is_mandatory=False,
            is_safety_critical=False,
            critical=False,
            required_level=Decimal("3.00"),
            assessed_score=Decimal("1.00"),
            verified_evidence_ids=[],
            worker_reason_code="GAP_IDENTIFIED",
            explanation="Stitch gap",
            sort_order=0,
        )
    )
    # Require the completed module as a prerequisite of another module covering PC-STITCH-01.
    completed_code = c_data["module_code"]
    stitch_mod = db_session.scalar(
        select(TrainingModule).where(
            TrainingModule.code == recs[1]["module_code"],
            TrainingModule.is_latest.is_(True),
        )
    )
    assert stitch_mod is not None
    stitch_mod.prerequisite_module_codes = [completed_code]
    db_session.commit()

    new_plan = client.post(
        f"/api/v1/training/plans/generate/{assn2.id}",
        headers=_headers(a_user),
    )
    assert new_plan.status_code == 200
    np_recs = new_plan.json()["data"]["recommendations"]
    # Because completed_code is COMPLETED, prerequisite is satisfied & not injected as blocker.
    assert any(r["module_code"] == stitch_mod.code for r in np_recs)
    # Existing APPROVED plan still untouched!
    old_plan_after = client.get(
        f"/api/v1/training/plans/{plan_data['id']}", headers=_headers(admin)
    )
    assert old_plan_after.status_code == 200
    assert old_plan_after.json()["data"]["status"] == "APPROVED"
    assert len(old_plan_after.json()["data"]["recommendations"]) == len(recs)


def test_p19b_admin_report_median_excluded_and_csv_formula_neutralization(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, _other_a, w_user, worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="305"
    )
    _plan, recs = _create_and_approve_plan(client, a_user, assn.id, approve_all=True)

    # Create provider & module with CSV formula characters in title/provider name/city.
    formula_prov = TrainingProvider(
        name="=CMD('calc')",
        contact_email="secret-prov@example.com",
        location="@SalemCity",
        region="+TamilNadu",
        active=True,
        is_illustrative=False,
    )
    db_session.add(formula_prov)
    db_session.flush()
    formula_mod = TrainingModule(
        code="TM-CSV-01",
        revision=1,
        is_latest=True,
        title="-DangerousTitle",
        description="Safe description",
        duration_hours=Decimal("6.00"),
        mode="CLASSROOM",
        languages=["en"],
        provider_id=formula_prov.id,
        location="@SalemCity",
        active=True,
        is_illustrative=False,
    )
    db_session.add(formula_mod)
    db_session.flush()
    rec_id = recs[0]["id"]

    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    # 3 COMPLETED rows with confirmed durations: 2h, 4h, 10h -> avg 5.33h, median 4.00h.
    # Plus 1 COMPLETED row missing enrolled_at -> excluded_duration_count = 1.
    # Plus 1 REQUESTED row.
    db_session.add_all(
        [
            TrainingEnrolment(
                worker_id=worker.id,
                plan_recommendation_id=rec_id,
                module_id=formula_mod.id,
                module_code=formula_mod.code,
                module_revision=1,
                status="COMPLETED",
                enrolled_at=t0,
                completed_at=t0 + timedelta(hours=2),
                confirmed_at=t0 + timedelta(hours=2),
                confirmed_without_proof=False,
                note="CONFIDENTIAL_WORKER_NOTE_XYZ",
                decision_reason="CONFIDENTIAL_DECISION_REASON_XYZ",
                version=1,
            ),
            TrainingEnrolment(
                worker_id=worker.id,
                plan_recommendation_id=rec_id,
                module_id=formula_mod.id,
                module_code=formula_mod.code,
                module_revision=1,
                status="COMPLETED",
                enrolled_at=t0,
                completed_at=t0 + timedelta(hours=4),
                confirmed_at=t0 + timedelta(hours=4),
                confirmed_without_proof=True,
                version=1,
            ),
            TrainingEnrolment(
                worker_id=worker.id,
                plan_recommendation_id=rec_id,
                module_id=formula_mod.id,
                module_code=formula_mod.code,
                module_revision=1,
                status="COMPLETED",
                enrolled_at=t0,
                completed_at=t0 + timedelta(hours=10),
                confirmed_at=t0 + timedelta(hours=10),
                confirmed_without_proof=False,
                version=1,
            ),
            TrainingEnrolment(
                worker_id=worker.id,
                plan_recommendation_id=rec_id,
                module_id=formula_mod.id,
                module_code=formula_mod.code,
                module_revision=1,
                status="COMPLETED",
                enrolled_at=None,
                completed_at=t0 + timedelta(hours=12),
                confirmed_at=t0 + timedelta(hours=12),
                confirmed_without_proof=True,
                version=1,
            ),
            TrainingEnrolment(
                worker_id=worker.id,
                plan_recommendation_id=rec_id,
                module_id=formula_mod.id,
                module_code=formula_mod.code,
                module_revision=1,
                status="REQUESTED",
                version=1,
            ),
        ]
    )
    db_session.commit()

    # Non-admin blocked (403).
    assert (
        client.get("/api/v1/admin/training/completion-report", headers=_headers(a_user)).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/training/completion-report.csv", headers=_headers(w_user)
        ).status_code
        == 403
    )

    rep_res = client.get("/api/v1/admin/training/completion-report", headers=_headers(admin))
    assert rep_res.status_code == 200
    rep = rep_res.json()["data"]
    assert rep["overall_completed_count"] == 4
    assert rep["overall_confirmed_without_proof_count"] == 2
    assert rep["overall_duration_sample_count"] == 3
    assert rep["overall_excluded_duration_count"] == 1
    assert Decimal(str(rep["overall_avg_completion_hours"])) == Decimal("5.33")
    assert Decimal(str(rep["overall_median_completion_hours"])) == Decimal("4.00")

    row = rep["items"][0]
    assert row["module_code"] == "TM-CSV-01"
    assert row["requested_count"] == 1
    assert row["completed_count"] == 4

    # CSV verification: neutralized formula chars, worker_id present, zero contact/notes/reasons.
    csv_res = client.get("/api/v1/admin/training/completion-report.csv", headers=_headers(admin))
    assert csv_res.status_code == 200
    text_csv = csv_res.text
    assert "CONFIDENTIAL_WORKER_NOTE_XYZ" not in text_csv
    assert "CONFIDENTIAL_DECISION_REASON_XYZ" not in text_csv
    assert "secret-prov@example.com" not in text_csv
    assert w_user.mobile not in text_csv

    parsed = list(csv.DictReader(io.StringIO(text_csv)))
    assert len(parsed) == 5
    first_csv = parsed[0]
    assert str(first_csv["worker_id"]) == str(worker.id)
    assert first_csv["module_title"] == "'-DangerousTitle"
    assert first_csv["provider_name"] == "'=CMD('calc')"
    assert first_csv["provider_city"] == "'@SalemCity"
