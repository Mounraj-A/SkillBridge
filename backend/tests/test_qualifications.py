import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION, format_criterion_embedding_text
from app.core.config import settings
from app.core.exceptions import ConflictError
from app.core.security import create_access_token
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.qualifications.models import (
    Qualification,
    QualificationVersion,
)
from app.modules.qualifications.repository import QualificationRepository
from app.modules.qualifications.router import get_embedding_dispatcher_dep
from app.modules.qualifications.service import require_ready_embeddings
from app.modules.users.models import User
from app.workers.ai_tasks import run_qualification_embeddings_task
from scripts.seed_qualifications import seed_illustrative_qualification


def _resolve_data_file(*parts: str) -> Path:
    app_data = Path(__file__).resolve().parents[1] / "data" / Path(*parts)
    if app_data.exists():
        return app_data
    return Path(__file__).resolve().parents[2] / "data" / Path(*parts)


_TEMPLATE_CSV = _resolve_data_file("templates", "qualification_import_template.csv")
_TAILORING_SEED = _resolve_data_file("tailoring_illustrative.json")


def _create_user(
    db: Session, *, name: str, role: str, mobile: str
) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language="en",
        mobile=mobile,
        otp_verified=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-qualifications"}


def _fake_embedder(texts: list[str]) -> list[list[float]]:
    return [[0.01 * (idx + 1)] + [0.0] * (EMBEDDING_DIMENSION - 1) for idx, _ in enumerate(texts)]


def test_import_dry_run_and_invalid_rows_atomic_rollback(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9200000001")
    csv_bytes = _TEMPLATE_CSV.read_bytes()

    # 1. UTF-8 with BOM + dry_run=true writes nothing
    bom_csv = b"\xef\xbb\xbf" + csv_bytes
    dry_res = client.post(
        "/api/v1/qualifications/import?dry_run=true",
        headers=_headers(admin),
        files={"file": ("qual.csv", bom_csv, "text/csv")},
    )
    assert dry_res.status_code == 200
    dry_data = dry_res.json()["data"]
    assert dry_data["dry_run"] is True
    assert dry_data["valid"] is True
    assert dry_data["summary"]["criteria"] == 3
    assert db_session.scalars(select(Qualification)).all() == []

    # 2. Invalid rows in dry_run=true report row-level errors and write nothing
    bad_payload = json.loads(_TAILORING_SEED.read_text(encoding="utf-8"))
    bad_payload["nos"][0]["criteria"][0]["scoring_type"] = "NUMERIC"
    bad_payload["nos"][0]["criteria"][0]["max_score"] = None  # invalid for NUMERIC
    bad_payload["nos"][1]["criteria"][1]["scoring_type"] = "CATEGORICAL"
    bad_payload["nos"][1]["criteria"][1]["allowed_outcomes"] = ["ONLY_ONE"]  # needs >= 2
    bad_json = json.dumps(bad_payload).encode("utf-8")

    bad_dry = client.post(
        "/api/v1/qualifications/import?dry_run=true",
        headers=_headers(admin),
        files={"file": ("bad.json", bad_json, "application/json")},
    )
    assert bad_dry.status_code == 200
    assert bad_dry.json()["data"]["valid"] is False
    errs = bad_dry.json()["data"]["errors"]
    assert len(errs) >= 2
    assert any(e["field"] == "max_score" for e in errs)
    assert any(e["field"] == "allowed_outcomes" for e in errs)

    # 3. Invalid rows with dry_run=false return 422 and persist nothing (atomic)
    bad_commit = client.post(
        "/api/v1/qualifications/import?dry_run=false",
        headers=_headers(admin),
        files={"file": ("bad.json", bad_json, "application/json")},
    )
    assert bad_commit.status_code == 422
    assert db_session.scalars(select(Qualification)).all() == []

    # 4. Non-UTF-8 encoding rejected cleanly
    non_utf8 = b"\xff\xfe\x00\x00invalid"
    enc_res = client.post(
        "/api/v1/qualifications/import",
        headers=_headers(admin),
        files={"file": ("bad.csv", non_utf8, "text/csv")},
    )
    assert enc_res.status_code == 400
    assert "UTF-8" in enc_res.json()["error"]["message"]


def test_import_formula_neutralization_duplicate_rejection_and_worker_forbidden(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9200000002")
    worker = _create_user(db_session, name="Worker", role="WORKER", mobile="9200000003")

    payload = json.loads(_TAILORING_SEED.read_text(encoding="utf-8"))
    payload["code"] = "QP-FORMULA-TEST-001"
    payload["title"] = "=CMD('calc')"
    payload["nos"][0]["criteria"][0]["description"] = "+SUM(A1:A2) fabric length"
    raw_bytes = json.dumps(payload).encode("utf-8")

    # Worker cannot import (403)
    worker_res = client.post(
        "/api/v1/qualifications/import",
        headers=_headers(worker),
        files={"file": ("qual.json", raw_bytes, "application/json")},
    )
    assert worker_res.status_code == 403

    dispatched: list[tuple[int, bool]] = []
    client.app.dependency_overrides[get_embedding_dispatcher_dep] = (  # type: ignore[attr-defined]
        lambda: lambda vid, force: dispatched.append((vid, force))
    )
    try:
        res = client.post(
            "/api/v1/qualifications/import",
            headers=_headers(admin),
            files={"file": ("qual.json", raw_bytes, "application/json")},
        )
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["version_status"] == "DRAFT"
        assert data["embedding_status"] == "PENDING"
        assert len(dispatched) == 1

        # Re-importing same (code, version) is rejected with 409 CONFLICT
        dup_res = client.post(
            "/api/v1/qualifications/import",
            headers=_headers(admin),
            files={"file": ("qual.json", raw_bytes, "application/json")},
        )
        assert dup_res.status_code == 409
    finally:
        client.app.dependency_overrides.pop(get_embedding_dispatcher_dep, None)  # type: ignore[attr-defined]

    db_session.expire_all()
    saved = QualificationRepository(db_session).get_qualification_by_code("QP-FORMULA-TEST-001")
    assert saved is not None
    assert saved.title == "'=CMD('calc')"
    assert saved.versions[0].nos_items[0].criteria[0].description.startswith("'+SUM")
    assert saved.nsqf_level is None


def test_db_single_active_version_constraint_direct_insert(db_session: Session) -> None:
    """Bypass service layer and verify PostgreSQL partial unique index blocks 2 active versions."""
    qual = Qualification(
        code="QP-CONSTRAINT-001",
        title="Constraint Test Qualification (ILLUSTRATIVE)",
        nsqf_level=None,
        sector="Tailoring",
        status="ACTIVE",
        is_illustrative=True,
    )
    db_session.add(qual)
    db_session.flush()

    v1 = QualificationVersion(
        qualification_id=qual.id,
        version="1.0",
        status="ACTIVE",
        is_active=True,
        embedding_status="DONE",
    )
    db_session.add(v1)
    db_session.commit()

    v2 = QualificationVersion(
        qualification_id=qual.id,
        version="2.0",
        status="ACTIVE",
        is_active=True,
        embedding_status="DONE",
    )
    db_session.add(v2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_embeddings_lifecycle_activation_edit_retire_and_worker_projection(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, name="Admin", role="ADMIN", mobile="9200000010")
    worker = _create_user(db_session, name="Worker", role="WORKER", mobile="9200000011")
    assessor = _create_user(db_session, name="Assessor", role="ASSESSOR", mobile="9200000012")

    raw_bytes = _TAILORING_SEED.read_bytes()
    client.app.dependency_overrides[get_embedding_dispatcher_dep] = (  # type: ignore[attr-defined]
        lambda: lambda _vid, _force: None
    )
    try:
        imp_res = client.post(
            "/api/v1/qualifications/import",
            headers=_headers(admin),
            files={"file": ("tailoring.json", raw_bytes, "application/json")},
        )
        assert imp_res.status_code == 200
        v1_id = imp_res.json()["data"]["version_id"]

        qual = QualificationRepository(db_session).get_qualification_by_code("QP-ILLUSTRATIVE-001")
        assert qual is not None

        # 1. Activation blocked while embeddings are PENDING
        act_pending = client.post(
            f"/api/v1/qualifications/{qual.id}/versions/{v1_id}/activate",
            headers=_headers(admin),
        )
        assert act_pending.status_code == 409

        # P9 helper also refuses non-DONE versions
        v1_obj = QualificationRepository(db_session).get_version(v1_id)
        assert v1_obj is not None
        with pytest.raises(ConflictError):
            require_ready_embeddings(v1_obj)

        # 2. Failed embedding task records FAILED + error message
        def _boom(_texts: list[str]) -> list[list[float]]:
            raise RuntimeError("SBERT model load failed")

        fail_out = run_qualification_embeddings_task(v1_id, db=db_session, embedder=_boom)
        assert fail_out["embedding_status"] == "FAILED"
        db_session.expire_all()
        v1_failed = QualificationRepository(db_session).get_version(v1_id)
        assert v1_failed is not None
        assert v1_failed.embedding_status == "FAILED"
        assert "SBERT model load failed" in (v1_failed.embedding_error or "")

        # 3. Retry resets to PENDING, task computes 384-d embeddings using NOS title + description
        retry_res = client.post(
            f"/api/v1/qualifications/{qual.id}/versions/{v1_id}/embeddings/retry",
            headers=_headers(admin),
        )
        assert retry_res.status_code == 200
        assert retry_res.json()["data"]["embedding_status"] == "PENDING"

        captured_texts: list[str] = []

        def _capture_embedder(texts: list[str]) -> list[list[float]]:
            captured_texts.extend(texts)
            return _fake_embedder(texts)

        ok_out = run_qualification_embeddings_task(v1_id, db=db_session, embedder=_capture_embedder)
        assert ok_out["embedding_status"] == "DONE"
        assert ok_out["skipped"] is False
        first_nos = v1_failed.nos_items[0]
        first_crit = first_nos.criteria[0]
        assert captured_texts[0] == format_criterion_embedding_text(
            first_nos.title, first_crit.description
        )

        # Idempotent re-run skips re-computation
        idem_out = run_qualification_embeddings_task(
            v1_id, db=db_session, embedder=_capture_embedder
        )
        assert idem_out["skipped"] is True

        # Ready helper now succeeds
        db_session.expire_all()
        v1_done = QualificationRepository(db_session).get_version(v1_id)
        assert v1_done is not None
        assert v1_done.embedding_model == settings.SBERT_MODEL_NAME
        require_ready_embeddings(v1_done)

        # 4. Illustrative qualification activation blocked when ENVIRONMENT=production
        with patch.object(settings, "ENVIRONMENT", "production"):
            prod_act = client.post(
                f"/api/v1/qualifications/{qual.id}/versions/{v1_id}/activate",
                headers=_headers(admin),
            )
            assert prod_act.status_code == 403

        # 5. Activate v1.0 in dev -> DRAFT becomes ACTIVE
        act_ok = client.post(
            f"/api/v1/qualifications/{qual.id}/versions/{v1_id}/activate",
            headers=_headers(admin),
        )
        assert act_ok.status_code == 200
        assert act_ok.json()["data"]["status"] == "ACTIVE"
        assert act_ok.json()["data"]["is_active"] is True

        # 6. Worker sees ONLY active version public fields (no scoring internals or drafts)
        worker_list = client.get("/api/v1/qualifications", headers=_headers(worker))
        assert worker_list.status_code == 200
        w_items = worker_list.json()["data"]
        assert len(w_items) == 1
        w_item = w_items[0]
        assert set(w_item.keys()) == {
            "id",
            "code",
            "title",
            "nsqf_level",
            "sector",
            "is_illustrative",
            "active_version",
        }
        first_worker_crit = w_item["active_version"]["nos_items"][0]["criteria"][0]
        assert set(first_worker_crit.keys()) == {"id", "criterion_code", "description"}
        serialized_worker = json.dumps(w_item)
        for forbidden_key in (
            "max_score",
            "required_level",
            "mandatory",
            "safety_critical",
            "allowed_outcomes",
            "scoring_type",
            "rubric",
        ):
            assert forbidden_key not in serialized_worker

        # Assessor has full read access including rubrics & scoring internals
        assessor_detail = client.get(
            f"/api/v1/qualifications/{qual.id}", headers=_headers(assessor)
        )
        assert assessor_detail.status_code == 200
        assert (
            assessor_detail.json()["data"]["versions"][0]["nos_items"][0]["criteria"][0]["rubric"]
            is not None
        )

        # 7. Editing an ACTIVE version creates a new DRAFT copy (v1.1) and keeps v1.0 intact
        v1_detail = act_ok.json()["data"]
        edit_payload = {
            "packs": [
                {
                    "qp_code": p["qp_code"],
                    "title": p["title"],
                    "description": p["description"],
                }
                for p in v1_detail["packs"]
            ],
            "nos_items": [
                {
                    "nos_code": n["nos_code"],
                    "qp_code": "QP-ILLUSTRATIVE-001",
                    "title": n["title"],
                    "description": n["description"],
                    "sort_order": n["sort_order"],
                    "criteria": [
                        {
                            "criterion_code": c["criterion_code"],
                            "description": (
                                "Updated description: " + c["description"]
                                if idx == 0 and c_idx == 0
                                else c["description"]
                            ),
                            "scoring_type": c["scoring_type"],
                            "max_score": c["max_score"],
                            "required_level": c["required_level"],
                            "mandatory": c["mandatory"],
                            "safety_critical": c["safety_critical"],
                            "allowed_outcomes": c["allowed_outcomes"],
                            "sort_order": c["sort_order"],
                        }
                        for c_idx, c in enumerate(n["criteria"])
                    ],
                }
                for idx, n in enumerate(v1_detail["nos_items"])
            ],
        }
        edit_res = client.put(
            f"/api/v1/qualifications/{qual.id}/versions/{v1_id}",
            headers=_headers(admin),
            json=edit_payload,
        )
        assert edit_res.status_code == 200
        draft_data = edit_res.json()["data"]
        assert draft_data["id"] != v1_id
        assert draft_data["status"] == "DRAFT"
        assert draft_data["is_active"] is False
        assert draft_data["version"] == "1.1"
        assert draft_data["embedding_status"] == "PENDING"

        # Worker still only sees v1.0, never v1.1 DRAFT
        worker_detail = client.get(
            f"/api/v1/qualifications/{qual.id}", headers=_headers(worker)
        )
        assert worker_detail.status_code == 200
        assert worker_detail.json()["data"]["active_version"]["version"] == "1.0"

        # Compute embeddings on v1.1 and activate it -> v1.0 automatically retires in same tx
        run_qualification_embeddings_task(
            draft_data["id"], db=db_session, embedder=_fake_embedder
        )
        act_v2 = client.post(
            f"/api/v1/qualifications/{qual.id}/versions/{draft_data['id']}/activate",
            headers=_headers(admin),
        )
        assert act_v2.status_code == 200
        assert act_v2.json()["data"]["status"] == "ACTIVE"

        db_session.expire_all()
        v1_after = QualificationRepository(db_session).get_version(v1_id)
        assert v1_after is not None
        assert v1_after.status == "RETIRED"
        assert v1_after.is_active is False
        assert v1_after.effective_to is not None

        # 8. Retiring active version never deletes it and hides qualification from workers
        ret_v2 = client.post(
            f"/api/v1/qualifications/{qual.id}/versions/{draft_data['id']}/retire",
            headers=_headers(admin),
        )
        assert ret_v2.status_code == 200
        assert ret_v2.json()["data"]["status"] == "RETIRED"
        assert (
            client.get(f"/api/v1/qualifications/{qual.id}", headers=_headers(worker)).status_code
            == 404
        )

        # Audit logs recorded for import, activation, edit copy, and retirement
        actions = set(db_session.scalars(select(AuditLog.action)).all())
        assert {
            "QUALIFICATION_IMPORTED",
            "QUALIFICATION_VERSION_ACTIVATED",
            "QUALIFICATION_VERSION_COPIED_AS_DRAFT",
            "QUALIFICATION_VERSION_RETIRED",
        }.issubset(actions)
        assert AuditService(db_session).verify_chain().is_valid is True
    finally:
        client.app.dependency_overrides.pop(get_embedding_dispatcher_dep, None)  # type: ignore[attr-defined]


def test_seed_qualifications_script_is_idempotent(db_session: Session) -> None:
    _create_user(db_session, name="Admin", role="ADMIN", mobile="9200000099")

    first = seed_illustrative_qualification(
        db=db_session,
        seed_path=_TAILORING_SEED,
        embedder=_fake_embedder,
    )
    assert first["created"] is True
    assert first["status"] == "ACTIVE"
    assert first["embedding_status"] == "DONE"

    second = seed_illustrative_qualification(
        db=db_session,
        seed_path=_TAILORING_SEED,
        embedder=_fake_embedder,
    )
    assert second["created"] is False
    assert second["qualification_id"] == first["qualification_id"]
    assert second["version_id"] == first["version_id"]

    quals = list(db_session.scalars(select(Qualification)).all())
    vers = list(db_session.scalars(select(QualificationVersion)).all())
    assert len(quals) == 1
    assert quals[0].is_illustrative is True
    assert quals[0].nsqf_level is None
    assert len(vers) == 1
    assert len(vers[0].nos_items) == 5
