import hashlib
import io
import zipfile
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token
from app.core.storage import get_object_storage
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.users.models import User
from app.modules.workers.models import DataDeletionRequest, WorkerProfile


def _create_user(
    db: Session,
    *,
    name: str,
    role: str = "WORKER",
    language: str = "ta",
    mobile: str | None = None,
) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language=language,
        mobile=mobile,
        otp_verified=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-client"}


def test_unauthenticated_worker_endpoint_returns_401(client: TestClient) -> None:
    response = client.get("/api/v1/workers/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_worker_ownership_and_assessor_assignment_stub(
    client: TestClient, db_session: Session
) -> None:
    worker_a = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9000000001")
    worker_b = _create_user(db_session, name="Meena (ILLUSTRATIVE)", mobile="9000000002")
    assessor = _create_user(db_session, name="Assessor 1", role="ASSESSOR", mobile="9000000003")
    admin = _create_user(db_session, name="Admin 1", role="ADMIN", mobile="9000000004")

    res_a = client.get("/api/v1/workers/me", headers=_headers(worker_a))
    assert res_a.status_code == 200
    worker_a_id = res_a.json()["data"]["id"]

    # Worker B cannot view Worker A's profile
    forbidden_worker = client.get(f"/api/v1/workers/{worker_a_id}", headers=_headers(worker_b))
    assert forbidden_worker.status_code == 403
    assert forbidden_worker.json()["error"]["code"] == "FORBIDDEN"

    # Worker A can view own profile via /workers/{id}
    self_view = client.get(f"/api/v1/workers/{worker_a_id}", headers=_headers(worker_a))
    assert self_view.status_code == 200
    assert self_view.json()["data"]["id"] == worker_a_id

    # Assessor cannot call /workers/me and cannot access unassigned worker
    assessor_me = client.get("/api/v1/workers/me", headers=_headers(assessor))
    assert assessor_me.status_code == 403
    assessor_view = client.get(f"/api/v1/workers/{worker_a_id}", headers=_headers(assessor))
    assert assessor_view.status_code == 403

    # Admin can view worker profile and an audit log is recorded
    admin_view = client.get(f"/api/v1/workers/{worker_a_id}", headers=_headers(admin))
    assert admin_view.status_code == 200
    assert AuditService(db_session).verify_chain().is_valid is True


def test_experience_draft_vs_submitted_and_immutable_original_description(
    client: TestClient, db_session: Session
) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9000000010")
    original_text = "I have stitched blouses and salwars for 10 years (ILLUSTRATIVE)"

    create_res = client.post(
        "/api/v1/workers/me/experience",
        headers=_headers(worker),
        json={
            "trade": "Tailoring",
            "role_title": "Self-employed Tailor",
            "years_experience": 10,
            "original_description": original_text,
            "status": "DRAFT",
        },
    )
    assert create_res.status_code == 201
    exp = create_res.json()["data"]
    assert exp["status"] == "DRAFT"
    assert exp["original_description"] == original_text

    # Attempt to update structured fields and even send a different original_description;
    # original_description must remain untouched.
    update_res = client.put(
        f"/api/v1/workers/me/experience/{exp['id']}",
        headers=_headers(worker),
        json={
            "daily_activities": "Fabric cutting, straight stitching, overlocking",
            "status": "SUBMITTED",
            "original_description": "OVERWRITTEN TEXT SHOULD BE IGNORED",
        },
    )
    assert update_res.status_code == 200
    updated = update_res.json()["data"]
    assert updated["status"] == "SUBMITTED"
    assert updated["daily_activities"] == "Fabric cutting, straight stitching, overlocking"
    assert updated["original_description"] == original_text

    list_res = client.get("/api/v1/workers/me/experience", headers=_headers(worker))
    assert list_res.status_code == 200
    assert len(list_res.json()["data"]) == 1


def test_consent_grant_and_revoke_history(client: TestClient, db_session: Session) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9000000020")

    grant_res = client.post(
        "/api/v1/consents",
        headers=_headers(worker),
        json={"consent_type": "MEDIA", "version": "1.0", "granted": True},
    )
    assert grant_res.status_code == 201
    assert grant_res.json()["data"]["granted"] is True

    revoke_res = client.post(
        "/api/v1/consents",
        headers=_headers(worker),
        json={"consent_type": "MEDIA", "version": "1.0", "granted": False},
    )
    assert revoke_res.status_code == 201
    assert revoke_res.json()["data"]["granted"] is False

    overview = client.get("/api/v1/consents", headers=_headers(worker))
    assert overview.status_code == 200
    data = overview.json()["data"]
    assert data["current"]["MEDIA"]["granted"] is False
    assert len(data["history"]) == 2


def test_document_upload_minio_and_magic_number_validation(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9000000030")

    # 1. Valid PDF upload
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()

    upload_res = client.post(
        "/api/v1/workers/me/documents",
        headers=_headers(worker),
        data={"doc_type": "EMPLOYER_LETTER"},
        files={"file": ("experience_letter.pdf", pdf_bytes, "application/pdf")},
    )
    assert upload_res.status_code == 201
    doc = upload_res.json()["data"]
    assert doc["mime_type"] == "application/pdf"
    assert doc["sha256"] == expected_sha
    assert doc["storage_key"].endswith(".pdf")
    assert "experience_letter" not in doc["storage_key"]  # random storage key

    storage = get_object_storage()
    assert storage.object_exists(doc["storage_key"]) is True

    # 2. Valid DOCX upload
    docx_buf = io.BytesIO()
    with zipfile.ZipFile(docx_buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "<document></document>")
    docx_res = client.post(
        "/api/v1/workers/me/documents",
        headers=_headers(worker),
        data={"doc_type": "CERTIFICATE"},
        files={
            "file": (
                "old_cert.docx",
                docx_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert docx_res.status_code == 201

    # 3. Spoofed PDF (plain text masquerading as .pdf) must be rejected (415)
    spoof_res = client.post(
        "/api/v1/workers/me/documents",
        headers=_headers(worker),
        data={"doc_type": "OTHER"},
        files={"file": ("fake.pdf", b"not really a pdf file", "application/pdf")},
    )
    assert spoof_res.status_code == 415
    assert spoof_res.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"

    # 4. Disallowed executable extension must be rejected (415)
    exe_res = client.post(
        "/api/v1/workers/me/documents",
        headers=_headers(worker),
        data={"doc_type": "OTHER"},
        files={"file": ("malware.exe", b"MZ\x90\x00", "application/octet-stream")},
    )
    assert exe_res.status_code == 415

    # 5. Oversized file must be rejected (413)
    monkeypatch.setattr(settings, "MAX_DOCUMENT_SIZE_BYTES", 10)
    big_res = client.post(
        "/api/v1/workers/me/documents",
        headers=_headers(worker),
        data={"doc_type": "OTHER"},
        files={"file": ("big.pdf", pdf_bytes, "application/pdf")},
    )
    assert big_res.status_code == 413
    assert big_res.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    docs_list = client.get("/api/v1/workers/me/documents", headers=_headers(worker))
    assert docs_list.status_code == 200
    assert len(docs_list.json()["data"]) == 2


def test_profile_completion_percentage_skills_export_and_soft_deletion(
    client: TestClient, db_session: Session
) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9000000040")

    # Initial profile only has preferred_language -> 10%
    init_res = client.get("/api/v1/workers/me", headers=_headers(worker))
    assert init_res.status_code == 200
    assert init_res.json()["data"]["completion_percentage"] == 10

    # Update trade (+15), years_experience (+15), location (+10) -> 50%
    prof_res = client.put(
        "/api/v1/workers/me",
        headers=_headers(worker),
        json={
            "trade": "Tailoring (ILLUSTRATIVE)",
            "years_experience": 10,
            "location": "Coimbatore, TN",
            "preferred_language": "ta",
        },
    )
    assert prof_res.status_code == 200
    assert prof_res.json()["data"]["completion_percentage"] == 50

    # Grant DATA consent (+15) -> 65%
    client.post(
        "/api/v1/consents",
        headers=_headers(worker),
        json={"consent_type": "DATA", "version": "1.0", "granted": True},
    )
    assert client.get("/api/v1/workers/me", headers=_headers(worker)).json()["data"][
        "completion_percentage"
    ] == 65

    # Add DRAFT experience (+10) -> 75%, then submit (+10 more) -> 85%
    exp_res = client.post(
        "/api/v1/workers/me/experience",
        headers=_headers(worker),
        json={"original_description": "Stitching garments (ILLUSTRATIVE)", "status": "DRAFT"},
    )
    exp_id = exp_res.json()["data"]["id"]
    assert client.get("/api/v1/workers/me", headers=_headers(worker)).json()["data"][
        "completion_percentage"
    ] == 75

    client.put(
        f"/api/v1/workers/me/experience/{exp_id}",
        headers=_headers(worker),
        json={"status": "SUBMITTED"},
    )
    assert client.get("/api/v1/workers/me", headers=_headers(worker)).json()["data"][
        "completion_percentage"
    ] == 85

    # Add declared/confirmed skills (+15) -> 100%
    skills_res = client.put(
        "/api/v1/workers/me/skills",
        headers=_headers(worker),
        json={
            "skills": [
                {
                    "skill_name": "Fabric measurement",
                    "source": "AI",
                    "confidence": 0.91,
                    "status": "CONFIRMED",
                },
                {
                    "skill_name": "Basic stitching",
                    "source": "MANUAL",
                    "status": "DECLARED",
                },
            ]
        },
    )
    assert skills_res.status_code == 200
    assert len(skills_res.json()["data"]) == 2

    full_profile = client.get("/api/v1/workers/me", headers=_headers(worker)).json()["data"]
    assert full_profile["completion_percentage"] == 100
    assert full_profile["missing_items"] == []

    # Revoking DATA consent drops completion to 85%
    client.post(
        "/api/v1/consents",
        headers=_headers(worker),
        json={"consent_type": "DATA", "version": "1.0", "granted": False},
    )
    revoked_profile = client.get("/api/v1/workers/me", headers=_headers(worker)).json()["data"]
    assert revoked_profile["completion_percentage"] == 85
    assert "data_consent" in revoked_profile["missing_items"]

    # Export data as JSON
    export_res = client.get("/api/v1/workers/me/export", headers=_headers(worker))
    assert export_res.status_code == 200
    exported: dict[str, Any] = export_res.json()["data"]
    assert exported["profile"]["user_id"] == worker.id
    assert len(exported["experiences"]) == 1
    assert len(exported["skills"]) == 2
    assert len(exported["consents"]) == 2

    # Deletion request creates a PENDING record and does NOT hard-delete profile
    del_res = client.request(
        "DELETE",
        "/api/v1/workers/me",
        headers=_headers(worker),
        json={"reason": "Privacy test request"},
    )
    assert del_res.status_code == 202
    assert del_res.json()["data"]["status"] == "PENDING"

    db_session.expire_all()
    assert db_session.scalar(select(WorkerProfile).where(WorkerProfile.user_id == worker.id))
    assert db_session.scalar(
        select(DataDeletionRequest).where(DataDeletionRequest.user_id == worker.id)
    )

    # Every mutation wrote valid hash-chained audit logs
    chain = AuditService(db_session).verify_chain()
    assert chain.is_valid is True
    assert chain.checked_count >= 9
