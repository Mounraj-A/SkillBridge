from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.config import Settings, settings, validate_production_security
from app.core.security import create_access_token, hash_password
from app.core.storage import ObjectStorage
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentStatusHistory,
    DocumentAccessLog,
    Notification,
)
from app.modules.assessors.models import AssessorAvailability, AssessorCredential, AssessorProfile
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.qualifications.matching.models import QualificationMatch, WorkerQualificationChoice
from app.modules.qualifications.models import Qualification, QualificationVersion
from app.modules.qualifications.repository import QualificationRepository
from app.modules.users.models import User
from app.modules.workers.models import (
    Consent,
    WorkerDocument,
    WorkerProfile,
    WorkerSkill,
    WorkExperience,
)
from scripts.seed_qualifications import seed_illustrative_qualification


def _resolve_data_file(*parts: str) -> Path:
    app_data = Path(__file__).resolve().parents[1] / "data" / Path(*parts)
    if app_data.exists():
        return app_data
    return Path(__file__).resolve().parents[2] / "data" / Path(*parts)


_TAILORING_SEED = _resolve_data_file("tailoring_illustrative.json")


def _fake_embedder(texts: list[str]) -> list[list[float]]:
    return [[0.01 * (i + 1)] + [0.0] * (EMBEDDING_DIMENSION - 1) for i, _ in enumerate(texts)]


def _create_user(
    db: Session,
    *,
    name: str,
    role: str,
    mobile: str,
    email: str | None = None,
) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        email=email,
        mobile=mobile,
        password_hash=hash_password("StrongDevPass!2026"),
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language="en",
        otp_verified=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p11"}


def _seed_tailoring(db: Session) -> tuple[Qualification, QualificationVersion]:
    seed_illustrative_qualification(
        db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder
    )
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    return qual, qual.versions[0]


def test_assessor_dashboard_candidates_search_filters_and_rbac(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9500000001")
    a1_user = _create_user(db_session, name="Meera Assessor", role="ASSESSOR", mobile="9500000002")
    a2_user = _create_user(db_session, name="Ravi Assessor", role="ASSESSOR", mobile="9500000003")
    w1_user = _create_user(db_session, name="Lakshmi Worker", role="WORKER", mobile="9500000004")
    w2_user = _create_user(
        db_session, name="Percent_Name%Worker", role="WORKER", mobile="9500000005"
    )
    w3_user = _create_user(
        db_session, name="Other Assessor Worker", role="WORKER", mobile="9500000006"
    )
    qual, ver = _seed_tailoring(db_session)

    now = datetime.now(UTC).replace(microsecond=0)
    a1_prof = AssessorProfile(
        user_id=a1_user.id, trade_specialisations=["Tailoring"], region="Coimbatore", active=True
    )
    a2_prof = AssessorProfile(
        user_id=a2_user.id, trade_specialisations=["Tailoring"], region="Madurai", active=True
    )
    db_session.add_all([a1_prof, a2_prof])

    wp1 = WorkerProfile(
        user_id=w1_user.id, trade="Tailoring", location="Coimbatore", preferred_language="en"
    )
    wp2 = WorkerProfile(
        user_id=w2_user.id, trade="Garment Stitching", location="Salem", preferred_language="ta"
    )
    wp3 = WorkerProfile(
        user_id=w3_user.id, trade="Tailoring", location="Madurai", preferred_language="en"
    )
    db_session.add_all([wp1, wp2, wp3])
    db_session.flush()

    rows = [
        AssessmentAssignment(
            worker_id=wp1.id,
            assessor_id=a1_prof.id,
            qualification_id=qual.id,
            qualification_version_id=ver.id,
            mode="OFFLINE",
            duration_minutes=60,
            status="ASSESSMENT_ASSIGNED",
            created_by=admin.id,
        ),
        AssessmentAssignment(
            worker_id=wp2.id,
            assessor_id=a1_prof.id,
            qualification_id=qual.id,
            qualification_version_id=ver.id,
            mode="ONLINE",
            scheduled_at=now + timedelta(days=2),
            duration_minutes=60,
            status="SCHEDULED",
            created_by=admin.id,
        ),
        # Completed within window for a1
        AssessmentAssignment(
            worker_id=wp3.id,
            assessor_id=a1_prof.id,
            qualification_id=qual.id,
            qualification_version_id=ver.id,
            mode="OFFLINE",
            duration_minutes=60,
            status="APPROVED",
            created_by=admin.id,
            updated_at=now - timedelta(days=2),
        ),
        # Belongs to a2 (must never appear for a1)
        AssessmentAssignment(
            worker_id=wp3.id,
            assessor_id=a2_prof.id,
            qualification_id=qual.id,
            qualification_version_id=ver.id,
            mode="OFFLINE",
            duration_minutes=60,
            status="IN_PROGRESS",
            created_by=admin.id,
        ),
    ]
    db_session.add_all(rows)
    db_session.add(
        Notification(
            user_id=a1_user.id,
            notification_type="ASSESSMENT_ASSIGNED",
            title="New candidate",
            body="Assigned",
            entity_type="assessment_assignment",
            entity_id="1",
        )
    )
    db_session.commit()

    # Worker cannot call any assessor endpoint (403)
    for method, url in [
        ("GET", "/api/v1/assessor/dashboard"),
        ("GET", "/api/v1/assessor/candidates"),
        ("GET", f"/api/v1/assessor/candidates/{rows[0].id}"),
        ("GET", f"/api/v1/assessor/candidates/{rows[0].id}/documents/1/url"),
        ("POST", f"/api/v1/assessor/candidates/{rows[0].id}/confirm-qualification"),
        ("POST", f"/api/v1/assessor/candidates/{rows[0].id}/flag-mismatch"),
        ("POST", f"/api/v1/assessor/candidates/{rows[0].id}/request-more-info"),
        ("PUT", f"/api/v1/assessor/candidates/{rows[0].id}/schedule"),
        ("GET", "/api/v1/assessor/availability"),
    ]:
        resp = client.request(method, url, headers=_headers(w1_user))
        assert resp.status_code == 403, f"Expected 403 for {method} {url}, got {resp.status_code}"

    # Dashboard counts scoped strictly to assessor 1
    dash = client.get("/api/v1/assessor/dashboard", headers=_headers(a1_user))
    assert dash.status_code == 200
    d = dash.json()["data"]
    assert d["assigned"] == 3
    assert d["pending"] == 1
    assert d["scheduled"] == 1
    assert d["in_progress"] == 0
    assert d["completed"] == 1
    assert d["reassessment_requested"] == 0
    assert d["unread_notifications"] == 1
    assert d["pending_evidence_verification"] == 0
    assert d["pending_evidence_verification_available"] is False

    # Page size > 50 rejected (422)
    assert (
        client.get(
            "/api/v1/assessor/candidates?page_size=51", headers=_headers(a1_user)
        ).status_code
        == 422
    )

    # Assessor 1 sees only own 3 candidates; wildcard '%' search escapes properly
    cand_all = client.get("/api/v1/assessor/candidates", headers=_headers(a1_user)).json()["data"]
    assert cand_all["total"] == 3
    assert all(item["worker_id"] in {wp1.id, wp2.id, wp3.id} for item in cand_all["items"])
    assert all(item["assignment_id"] != rows[3].id for item in cand_all["items"])

    wildcard_search = client.get(
        "/api/v1/assessor/candidates",
        params={"q": "%Worker"},
        headers=_headers(a1_user),
    ).json()["data"]
    assert wildcard_search["total"] == 1
    assert wildcard_search["items"][0]["worker_id"] == wp2.id

    trade_filter = client.get(
        "/api/v1/assessor/candidates",
        params={"trade": "Garment", "status": "SCHEDULED"},
        headers=_headers(a1_user),
    ).json()["data"]
    assert trade_filter["total"] == 1
    assert trade_filter["items"][0]["assignment_id"] == rows[1].id


def test_candidate_dossier_field_exclusions_documents_audit_and_rate_limit(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9500000010")
    a1_user = _create_user(db_session, name="Meera Assessor", role="ASSESSOR", mobile="9500000011")
    a2_user = _create_user(db_session, name="Other Assessor", role="ASSESSOR", mobile="9500000012")
    w1_user = _create_user(
        db_session,
        name="Lakshmi Candidate",
        role="WORKER",
        mobile="9500000099",
        email="lakshmi.secret@example.com",
    )
    w2_user = _create_user(
        db_session, name="Secret Other Worker", role="WORKER", mobile="9500000088"
    )
    qual, ver = _seed_tailoring(db_session)

    now = datetime.now(UTC)
    a1_prof = AssessorProfile(user_id=a1_user.id, trade_specialisations=["Tailoring"], active=True)
    a2_prof = AssessorProfile(user_id=a2_user.id, trade_specialisations=["Tailoring"], active=True)
    wp1 = WorkerProfile(
        user_id=w1_user.id,
        trade="Tailoring",
        years_experience=7.5,
        location="Coimbatore",
        dob=datetime(1992, 5, 10).date(),
        gender="FEMALE",
        preferred_language="ta",
    )
    wp2 = WorkerProfile(user_id=w2_user.id, trade="Tailoring", preferred_language="en")
    db_session.add_all([a1_prof, a2_prof, wp1, wp2])
    db_session.flush()

    db_session.add_all(
        [
            Consent(user_id=w1_user.id, consent_type="DATA", version="1.0", granted=True),
            Consent(user_id=w1_user.id, consent_type="MEDIA", version="1.0", granted=True),
            WorkExperience(
                worker_id=wp1.id,
                trade="Tailoring",
                role_title="Senior Tailor",
                original_description="Raw untouched tailor voice note",
                status="SUBMITTED",
            ),
            WorkerSkill(
                worker_id=wp1.id,
                skill_name="Overlock Stitching",
                source="AI",
                confidence=0.91,
                status="CONFIRMED",
            ),
            WorkerSkill(
                worker_id=wp1.id,
                skill_name="Hand Hemming",
                source="MANUAL",
                confidence=None,
                status="DECLARED",
            ),
            WorkerSkill(
                worker_id=wp1.id,
                skill_name="Removed Skill Should Hide",
                source="AI",
                confidence=0.8,
                status="REMOVED",
            ),
            WorkerQualificationChoice(
                worker_id=wp1.id,
                qualification_version_id=ver.id,
                status="REVIEW_REQUESTED",
                note="Please review",
            ),
            QualificationMatch(
                run_id="run-1",
                worker_id=wp1.id,
                qualification_version_id=ver.id,
                score=0.72,
                band="STRONG",
                matched_nos=[],
                unmatched_nos=[],
                input_skill_ids=[],
                model_name="paraphrase-multilingual-MiniLM-L12-v2",
                model_version="v1",
                engine_version="p9-v1",
                explanation="Suggested match only",
            ),
        ]
    )

    cert_doc = WorkerDocument(
        worker_id=wp1.id,
        doc_type="CERTIFICATE",
        original_filename="tailor cert (1).pdf",
        storage_key="workers/secret/key-cert.pdf",
        mime_type="application/pdf",
        size_bytes=1234,
        sha256="a" * 64,
    )
    zip_doc = WorkerDocument(
        worker_id=wp1.id,
        doc_type="WORK_SAMPLE",
        original_filename="samples.zip",
        storage_key="workers/secret/key-samples.zip",
        mime_type="application/zip",
        size_bytes=2048,
        sha256="b" * 64,
    )
    id_doc = WorkerDocument(
        worker_id=wp1.id,
        doc_type="ID_DOC",
        original_filename="aadhaar_hidden.pdf",
        storage_key="workers/secret/key-id.pdf",
        mime_type="application/pdf",
        size_bytes=999,
        sha256="c" * 64,
    )
    other_worker_doc = WorkerDocument(
        worker_id=wp2.id,
        doc_type="CERTIFICATE",
        original_filename="other_worker.pdf",
        storage_key="workers/secret/other.pdf",
        mime_type="application/pdf",
        size_bytes=500,
        sha256="d" * 64,
    )
    db_session.add_all([cert_doc, zip_doc, id_doc, other_worker_doc])

    open_a = AssessmentAssignment(
        worker_id=wp1.id,
        assessor_id=a1_prof.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="ASSESSMENT_ASSIGNED",
        created_by=admin.id,
    )
    completed_recent = AssessmentAssignment(
        worker_id=wp2.id,
        assessor_id=a1_prof.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="APPROVED",
        created_by=admin.id,
        updated_at=now - timedelta(days=5),
    )
    expired_a = AssessmentAssignment(
        worker_id=wp2.id,
        assessor_id=a1_prof.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="REJECTED",
        created_by=admin.id,
        updated_at=now - timedelta(days=35),
    )
    cancelled_a = AssessmentAssignment(
        worker_id=wp2.id,
        assessor_id=a1_prof.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="CANCELLED",
        created_by=admin.id,
    )
    db_session.add_all([open_a, completed_recent, expired_a, cancelled_a])
    db_session.commit()

    # Unassigned, cancelled, and post-window assessors get 403
    assert (
        client.get(
            f"/api/v1/assessor/candidates/{open_a.id}", headers=_headers(a2_user)
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/assessor/candidates/{cancelled_a.id}", headers=_headers(a1_user)
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/assessor/candidates/{expired_a.id}", headers=_headers(a1_user)
        ).status_code
        == 403
    )

    # Dossier response check & field exclusion assertions
    detail_res = client.get(f"/api/v1/assessor/candidates/{open_a.id}", headers=_headers(a1_user))
    assert detail_res.status_code == 200
    body_text = detail_res.text
    payload = detail_res.json()["data"]

    assert payload["profile"] == {
        "worker_id": wp1.id,
        "worker_name": "Lakshmi Candidate",
        "trade": "Tailoring",
        "years_experience": 7.5,
        "location": "Coimbatore",
        "preferred_language": "ta",
        "profile_completion_percentage": payload["profile"]["profile_completion_percentage"],
    }
    assert payload["media_consent_granted"] is True
    assert payload["experiences"][0]["original_description"] == "Raw untouched tailor voice note"
    assert len(payload["skills"]) == 2
    assert all(s["claimed"] is True for s in payload["skills"])
    assert [d["id"] for d in payload["documents"]] == [zip_doc.id, cert_doc.id]

    # Excluded fields must never appear anywhere in response JSON
    for forbidden in (
        "1992-05-10",
        "FEMALE",
        "9500000099",
        "lakshmi.secret@example.com",
        "password_hash",
        "mfa_secret",
        "storage_key",
        "workers/secret/",
        "aadhaar_hidden",
        "Removed Skill Should Hide",
        "Secret Other Worker",
        '"dob"',
        '"gender"',
        '"mobile"',
        '"email"',
    ):
        assert forbidden not in body_text, f"Excluded content leaked: {forbidden}"

    # Audit log written once for dossier view
    view_audits = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "ASSESSOR_CANDIDATE_DOSSIER_VIEWED")
    ).all()
    assert len(view_audits) == 1

    # Presigned URL endpoint tests
    monkeypatch.setattr(settings, "MINIO_PUBLIC_ENDPOINT", "http://localhost:9000")
    storage_obj = ObjectStorage(
        endpoint_url="http://minio:9000",
        public_endpoint_url="http://localhost:9000",
        access_key=settings.MINIO_ROOT_USER,
        secret_key=settings.MINIO_ROOT_PASSWORD,
        bucket=settings.MINIO_BUCKET,
    )
    from app.core.storage import get_object_storage

    client.app.dependency_overrides[get_object_storage] = lambda: storage_obj  # type: ignore[attr-defined]
    try:
        # 1. PDF returns inline presigned URL with 180s expiry, no storage_key
        pdf_url_res = client.get(
            f"/api/v1/assessor/candidates/{open_a.id}/documents/{cert_doc.id}/url",
            headers=_headers(a1_user),
        )
        assert pdf_url_res.status_code == 200
        pdf_data = pdf_url_res.json()["data"]
        assert "storage_key" not in pdf_url_res.text
        assert "workers/secret/key-cert.pdf" in pdf_data["url"]
        parsed_pdf = urlparse(pdf_data["url"])
        qs_pdf = parse_qs(parsed_pdf.query)
        assert parsed_pdf.netloc == "localhost:9000"
        assert qs_pdf["X-Amz-Expires"] == ["180"]
        assert qs_pdf["response-content-type"] == ["application/pdf"]
        assert qs_pdf["response-content-disposition"][0].startswith("inline;")

        # 2. Non-PDF/image returns attachment disposition
        zip_url_res = client.get(
            f"/api/v1/assessor/candidates/{open_a.id}/documents/{zip_doc.id}/url",
            headers=_headers(a1_user),
        )
        assert zip_url_res.status_code == 200
        qs_zip = parse_qs(urlparse(zip_url_res.json()["data"]["url"]).query)
        assert qs_zip["response-content-disposition"][0].startswith("attachment;")

        # 3. ID_DOC excluded (403)
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{open_a.id}/documents/{id_doc.id}/url",
                headers=_headers(a1_user),
            ).status_code
            == 403
        )

        # 4. Document belonging to different worker rejected (403)
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{open_a.id}/documents/{other_worker_doc.id}/url",
                headers=_headers(a1_user),
            ).status_code
            == 403
        )

        # 5. Completed (non-open) / cancelled / unassigned assignment rejected for doc URL (403)
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{completed_recent.id}/documents/{other_worker_doc.id}/url",
                headers=_headers(a1_user),
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{cancelled_a.id}/documents/{other_worker_doc.id}/url",
                headers=_headers(a1_user),
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{open_a.id}/documents/{cert_doc.id}/url",
                headers=_headers(a2_user),
            ).status_code
            == 403
        )

        # 6. Access log and audit log written without leaking signed URL or storage key
        access_logs = db_session.scalars(select(DocumentAccessLog)).all()
        assert len(access_logs) == 2
        doc_audits = db_session.scalars(
            select(AuditLog).where(AuditLog.action == "DOCUMENT_URL_ACCESSED")
        ).all()
        assert len(doc_audits) == 2
        for entry in doc_audits:
            assert entry.new_value is not None
            serialized = str(entry.new_value)
            assert "X-Amz-Signature" not in serialized
            assert "storage_key" not in serialized
            assert "http://" not in serialized

        # 7. Rate limiting enforced on both dossier GET and document URL endpoint
        # (a1_user already made 3 detail GETs and 6 doc URL GETs in assertions above)
        monkeypatch.setattr(settings, "ASSESSOR_CANDIDATE_DETAIL_RATE_LIMIT_PER_MINUTE", 4)
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{open_a.id}", headers=_headers(a1_user)
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{open_a.id}", headers=_headers(a1_user)
            ).status_code
            == 429
        )

        monkeypatch.setattr(settings, "ASSESSOR_DOC_URL_RATE_LIMIT_PER_MINUTE", 7)
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{open_a.id}/documents/{cert_doc.id}/url",
                headers=_headers(a1_user),
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/assessor/candidates/{open_a.id}/documents/{cert_doc.id}/url",
                headers=_headers(a1_user),
            ).status_code
            == 429
        )
    finally:
        client.app.dependency_overrides.pop(get_object_storage, None)  # type: ignore[attr-defined]


def test_minio_public_endpoint_required_in_production() -> None:
    with pytest.raises(RuntimeError, match="MINIO_PUBLIC_ENDPOINT"):
        validate_production_security(
            Settings(
                ENVIRONMENT="production",
                JWT_SECRET="9f4a2e8b1c7d6e5f0a3b2c1d4e5f6a7b8c9d0e1f2a3b4c5d",
                REQUIRE_ADMIN_ASSESSOR_MFA=True,
                SKIP_OTP_VERIFICATION=False,
                MINIO_PUBLIC_ENDPOINT="",
            )
        )
    with pytest.raises(RuntimeError, match="MINIO_PUBLIC_ENDPOINT"):
        validate_production_security(
            Settings(
                ENVIRONMENT="production",
                JWT_SECRET="9f4a2e8b1c7d6e5f0a3b2c1d4e5f6a7b8c9d0e1f2a3b4c5d",
                REQUIRE_ADMIN_ASSESSOR_MFA=True,
                SKIP_OTP_VERIFICATION=False,
                MINIO_PUBLIC_ENDPOINT="http://localhost:9000",
            )
        )


def test_qualification_review_actions_worker_reselection_and_assessor_schedule(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9500000020")
    assessor_user = _create_user(
        db_session, name="Meera Assessor", role="ASSESSOR", mobile="9500000021"
    )
    w1_user = _create_user(db_session, name="Lakshmi Worker", role="WORKER", mobile="9500000022")
    w2_user = _create_user(db_session, name="Kavitha Worker", role="WORKER", mobile="9500000023")
    qual, ver = _seed_tailoring(db_session)

    now = datetime.now(UTC).replace(microsecond=0)
    assessor = AssessorProfile(
        user_id=assessor_user.id, trade_specialisations=["Tailoring"], active=True
    )
    db_session.add(assessor)
    db_session.flush()
    db_session.add(
        AssessorCredential(
            assessor_id=assessor.id,
            name="NSDC Assessor Cert",
            credential_type="CERT",
            issuer="AMHSSC",
            valid_from=now - timedelta(days=30),
            valid_until=now + timedelta(days=30),
            status="VERIFIED",
            verified_by=admin.id,
            verified_at=now,
        )
    )
    slot_start = now + timedelta(days=2)
    db_session.add(
        AssessorAvailability(
            assessor_id=assessor.id,
            start_at=slot_start - timedelta(hours=1),
            end_at=slot_start + timedelta(hours=4),
        )
    )

    wp1 = WorkerProfile(user_id=w1_user.id, trade="Tailoring", preferred_language="en")
    wp2 = WorkerProfile(user_id=w2_user.id, trade="Tailoring", preferred_language="en")
    db_session.add_all([wp1, wp2])
    db_session.flush()
    db_session.add_all(
        [
            WorkerQualificationChoice(
                worker_id=wp1.id, qualification_version_id=ver.id, status="REVIEW_REQUESTED"
            ),
            WorkerQualificationChoice(
                worker_id=wp2.id, qualification_version_id=ver.id, status="REVIEW_REQUESTED"
            ),
        ]
    )

    a1 = AssessmentAssignment(
        worker_id=wp1.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="PROFILE_SUBMITTED",
        created_by=admin.id,
    )
    a2 = AssessmentAssignment(
        worker_id=wp2.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        duration_minutes=60,
        status="ASSESSMENT_ASSIGNED",
        created_by=admin.id,
    )
    db_session.add_all([a1, a2])
    db_session.commit()

    initial_v = a1.version
    # 1. request-more-info keeps statuses unchanged & does not put raw message in Notification
    assert (
        client.post(
            f"/api/v1/assessor/candidates/{a1.id}/request-more-info",
            headers=_headers(assessor_user),
            json={"message": "x", "version": initial_v},
        ).status_code
        == 422
    )
    info_res = client.post(
        f"/api/v1/assessor/candidates/{a1.id}/request-more-info",
        headers=_headers(assessor_user),
        json={"message": "Secret private upload hint 123", "version": initial_v},
    )
    assert info_res.status_code == 200
    assert info_res.json()["data"]["choice_status"] == "REVIEW_REQUESTED"
    assert info_res.json()["data"]["assignment_status"] == "PROFILE_SUBMITTED"
    assert info_res.json()["data"]["assessor_review_note"] == "Secret private upload hint 123"
    # Stale version double-click -> 409, no duplicate notification
    assert (
        client.post(
            f"/api/v1/assessor/candidates/{a1.id}/request-more-info",
            headers=_headers(assessor_user),
            json={"message": "Secret private upload hint 123", "version": initial_v},
        ).status_code
        == 409
    )

    # 2. confirm-qualification moves PROFILE_SUBMITTED -> ASSESSMENT_ASSIGNED & locks worker choice
    v_after_info = info_res.json()["data"]["assignment_version"]
    conf_res = client.post(
        f"/api/v1/assessor/candidates/{a1.id}/confirm-qualification",
        headers=_headers(assessor_user),
        json={"note": "Looks aligned", "version": v_after_info},
    )
    assert conf_res.status_code == 200
    assert conf_res.json()["data"]["choice_status"] == "CONFIRMED_BY_ASSESSOR"
    assert conf_res.json()["data"]["assignment_status"] == "ASSESSMENT_ASSIGNED"

    # CONFIRMED_BY_ASSESSOR stays locked when worker calls POST /workers/me/qualification-choice
    assert (
        client.post(
            "/api/v1/workers/me/qualification-choice",
            headers=_headers(w1_user),
            json={"qualification_version_id": ver.id},
        ).status_code
        == 409
    )

    # 3. Assessor reschedules a1 -> saves instructions & fails on conflict/availability
    v_after_conf = conf_res.json()["data"]["assignment_version"]
    outside_avail = client.put(
        f"/api/v1/assessor/candidates/{a1.id}/schedule",
        headers=_headers(assessor_user),
        json={
            "scheduled_at": (slot_start + timedelta(days=5)).isoformat(),
            "duration_minutes": 60,
            "version": v_after_conf,
        },
    )
    assert outside_avail.status_code == 409

    sched_ok = client.put(
        f"/api/v1/assessor/candidates/{a1.id}/schedule",
        headers=_headers(assessor_user),
        json={
            "scheduled_at": slot_start.isoformat(),
            "duration_minutes": 60,
            "venue": "Coimbatore Hub",
            "instructions": "Bring sewing gauge and scissors",
            "version": v_after_conf,
        },
    )
    assert sched_ok.status_code == 200
    assert sched_ok.json()["data"]["instructions"] == "Bring sewing gauge and scissors"

    # Overlapping schedule on a2 rejected (409)
    overlap = client.put(
        f"/api/v1/assessor/candidates/{a2.id}/schedule",
        headers=_headers(assessor_user),
        json={
            "scheduled_at": (slot_start + timedelta(minutes=30)).isoformat(),
            "duration_minutes": 60,
            "version": a2.version,
        },
    )
    assert overlap.status_code == 409

    # Worker sees instructions and minimal notifications
    w1_assess = client.get(
        "/api/v1/workers/me/assessments", headers=_headers(w1_user)
    ).json()["data"]
    assert w1_assess[0]["instructions"] == "Bring sewing gauge and scissors"
    w1_notifs = client.get(
        "/api/v1/workers/me/notifications", headers=_headers(w1_user)
    ).json()["data"]
    assert len(w1_notifs) >= 3
    assert all("Secret private upload hint 123" not in n["body"] for n in w1_notifs)
    assert all("scissors" not in n["body"] for n in w1_notifs)

    # 4. flag-mismatch: requires reason, blocked from IN_PROGRESS onward (409)
    # Move a1 to IN_PROGRESS via DB for transition guard check -> flag-mismatch & confirm return 409
    a1.status = "IN_PROGRESS"
    db_session.commit()
    assert (
        client.post(
            f"/api/v1/assessor/candidates/{a1.id}/flag-mismatch",
            headers=_headers(assessor_user),
            json={"reason": "Cannot flag once started"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/assessor/candidates/{a1.id}/confirm-qualification",
            headers=_headers(assessor_user),
            json={},
        ).status_code
        == 409
    )

    # Flag mismatch without reason -> 422
    assert (
        client.post(
            f"/api/v1/assessor/candidates/{a2.id}/flag-mismatch",
            headers=_headers(assessor_user),
            json={"reason": "no", "version": a2.version},
        ).status_code
        == 422
    )
    mismatch_ok = client.post(
        f"/api/v1/assessor/candidates/{a2.id}/flag-mismatch",
        headers=_headers(assessor_user),
        json={"reason": "Trade experience mismatch for tailoring", "version": a2.version},
    )
    assert mismatch_ok.status_code == 200
    assert mismatch_ok.json()["data"]["choice_status"] == "REJECTED_BY_ASSESSOR"
    assert mismatch_ok.json()["data"]["assignment_status"] == "CANCELLED"

    # Admin notified + reason in assessment_status_history + minimal notifications
    admin_notifs = db_session.scalars(
        select(Notification).where(
            Notification.user_id == admin.id,
            Notification.notification_type == "QUALIFICATION_MISMATCH_FLAGGED",
        )
    ).all()
    assert len(admin_notifs) == 1
    assert "Trade experience mismatch" not in admin_notifs[0].body

    w2_notifs = client.get(
        "/api/v1/workers/me/notifications", headers=_headers(w2_user)
    ).json()["data"]
    assert any(n["notification_type"] == "QUALIFICATION_MISMATCH_FLAGGED" for n in w2_notifs)
    assert all("Trade experience mismatch" not in n["body"] for n in w2_notifs)

    hist = db_session.scalars(
        select(AssessmentStatusHistory).where(AssessmentStatusHistory.assignment_id == a2.id)
    ).all()
    assert hist[-1].to_status == "CANCELLED"
    assert hist[-1].reason == "Trade experience mismatch for tailoring"

    # Worker 2 reads assessor reason from /workers/me/qualification-choice and chooses again!
    w2_choice = client.get(
        "/api/v1/workers/me/qualification-choice", headers=_headers(w2_user)
    ).json()["data"]
    assert w2_choice["status"] == "REJECTED_BY_ASSESSOR"
    assert w2_choice["assessor_review_note"] == "Trade experience mismatch for tailoring"

    rechoose = client.post(
        "/api/v1/workers/me/qualification-choice",
        headers=_headers(w2_user),
        json={"qualification_version_id": ver.id, "note": "Updated application"},
    )
    assert rechoose.status_code == 200
    assert rechoose.json()["data"]["status"] == "CHOSEN"
    assert rechoose.json()["data"]["assessor_review_note"] is None
    assert AuditService(db_session).verify_chain().is_valid is True
