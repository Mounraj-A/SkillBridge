from __future__ import annotations

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EMBEDDING_DIMENSION
from app.core.config import settings
from app.core.security import create_access_token, hash_password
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
from app.modules.qualifications.models import (
    PerformanceCriterion,
    QualificationNOS,
    QualificationVersion,
    RubricLevel,
)
from app.modules.qualifications.repository import QualificationRepository
from app.modules.training.models import TrainingPlan
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile
from scripts.seed_qualifications import seed_illustrative_qualification
from scripts.seed_training import seed_illustrative_training


def _resolve_data_file(*parts: str) -> Path:
    app_data = Path(__file__).resolve().parents[1] / "data" / Path(*parts)
    if app_data.exists():
        return app_data
    return Path(__file__).resolve().parents[2] / "data" / Path(*parts)


_TAILORING_SEED = _resolve_data_file("tailoring_illustrative.json")


def _fake_embedder(texts: list[str]) -> list[list[float]]:
    return [[0.01 * (i + 1)] + [0.0] * (EMBEDDING_DIMENSION - 1) for i, _ in enumerate(texts)]


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-p19"}


def _create_user(db: Session, *, name: str, role: str, mobile: str) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        email=None,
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


def _normalize_cat(db: Session, criteria: list[PerformanceCriterion]) -> None:
    for c in criteria:
        if c.scoring_type != "CATEGORICAL":
            continue
        if c.required_level is None:
            c.required_level = Decimal("2.00")
        if c.rubric:
            for lvl in c.rubric.levels:
                if lvl.outcome_value == "EXCEEDS_STANDARD":
                    lvl.score_value = Decimal("3.00")
                elif lvl.outcome_value == "MEETS_STANDARD":
                    lvl.score_value = Decimal("2.00")
                else:
                    lvl.score_value = Decimal("0.00")
            if not any(lvl.outcome_value == "EXCEEDS_STANDARD" for lvl in c.rubric.levels):
                db.add(
                    RubricLevel(
                        rubric_id=c.rubric.id,
                        label="Exceeds",
                        score_value=Decimal("3.00"),
                        outcome_value="EXCEEDS_STANDARD",
                        description="Exceeds standard",
                        sort_order=0,
                    )
                )
    db.commit()


def _setup_approved_gap_context(
    client: TestClient,
    db: Session,
    *,
    suffix: str,
    fail_codes: set[str] | None = None,
    seed_catalogue: bool = True,
) -> tuple[
    User,
    User,
    User,
    User,
    WorkerProfile,
    AssessmentAssignment,
    list[PerformanceCriterion],
]:
    admin = _create_user(db, name=f"Admin {suffix}", role="ADMIN", mobile=f"950000{suffix}1")
    a_user = _create_user(db, name=f"Assessor {suffix}", role="ASSESSOR", mobile=f"950000{suffix}2")
    other_a = _create_user(db, name=f"Other {suffix}", role="ASSESSOR", mobile=f"950000{suffix}4")
    assessor = AssessorProfile(
        user_id=a_user.id,
        region="Coimbatore",
        trade_specialisations=["Tailoring"],
        active=True,
    )
    other_prof = AssessorProfile(
        user_id=other_a.id,
        region="Madurai",
        trade_specialisations=["Tailoring"],
        active=True,
    )
    db.add_all([assessor, other_prof])

    w_user = _create_user(db, name=f"Worker {suffix}", role="WORKER", mobile=f"950000{suffix}3")
    worker = WorkerProfile(
        user_id=w_user.id,
        trade="Tailoring",
        years_experience=4,
        location="Coimbatore",
        preferred_language="en",
    )
    db.add(worker)
    db.commit()
    db.refresh(assessor)
    db.refresh(worker)

    db.add(Consent(user_id=w_user.id, consent_type="MEDIA", version="1.0", granted=True))
    # Explicitly NO AI consent granted — P19 works rule-based with no AI consent.
    db.add(Consent(user_id=w_user.id, consent_type="AI", version="1.0", granted=False))
    db.commit()

    seed_illustrative_qualification(db=db, seed_path=_TAILORING_SEED, embedder=_fake_embedder)
    qual = QualificationRepository(db).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    ver: QualificationVersion = qual.versions[0]

    now = datetime.now(UTC)
    assn = AssessmentAssignment(
        worker_id=worker.id,
        assessor_id=assessor.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode="OFFLINE",
        scheduled_at=now - timedelta(hours=2),
        started_at=now - timedelta(hours=1),
        submitted_at=now,
        status="SUBMITTED_BY_ASSESSOR",
        created_by=admin.id,
    )
    db.add(assn)
    db.flush()

    nos_rows = db.scalars(
        select(QualificationNOS)
        .where(QualificationNOS.version_id == ver.id)
        .order_by(QualificationNOS.sort_order.asc(), QualificationNOS.id.asc())
    ).all()
    criteria: list[PerformanceCriterion] = []
    task_by_nos: dict[int, int] = {}
    for nos in nos_rows:
        t = AssessmentTask(
            assignment_id=assn.id,
            nos_id=nos.id,
            nos_code=nos.nos_code,
            title=nos.title,
            sort_order=nos.sort_order,
        )
        db.add(t)
        db.flush()
        task_by_nos[nos.id] = t.id
        crit_rows = db.scalars(
            select(PerformanceCriterion)
            .where(PerformanceCriterion.nos_id == nos.id)
            .order_by(PerformanceCriterion.sort_order.asc(), PerformanceCriterion.id.asc())
        ).all()
        criteria.extend(crit_rows)
    db.commit()
    _normalize_cat(db, criteria)

    fail_set = fail_codes or {"PC-MEAS-01", "PC-SAFE-01", "PC-OPER-01"}
    for c in criteria:
        is_fail = c.criterion_code in fail_set
        score: Decimal | None = None
        outcome: str | None = None
        if c.scoring_type == "NUMERIC":
            score = Decimal("0.00") if is_fail else (c.required_level or Decimal("2.00"))
        elif c.scoring_type == "PASS_FAIL":
            outcome = "FAIL" if is_fail else "PASS"
        else:
            outcome = "NEEDS_IMPROVEMENT" if is_fail else "MEETS_STANDARD"
        db.add(
            AssessmentResult(
                assignment_id=assn.id,
                criterion_id=c.id,
                task_id=task_by_nos[c.nos_id],
                score=score,
                outcome=outcome,
                observation="Internal observation 42.5",
                needs_more_evidence=False,
                entered_by=a_user.id,
            )
        )
        digest = hashlib.sha256(f"{assn.id}-{c.id}".encode()).hexdigest()
        db.add(
            Evidence(
                assignment_id=assn.id,
                worker_id=worker.id,
                task_id=task_by_nos[c.nos_id],
                criterion_id=c.id,
                captured_by=a_user.id,
                type="VIDEO",
                mime="video/mp4",
                original_filename=f"ev-{c.id}.mp4",
                storage_key=f"evidence/{assn.id}/{c.id}.mp4",
                size_bytes=4096,
                duration_sec=12,
                sha256=digest,
                status="VERIFIED",
                device_id="cam-p19",
                captured_at=now,
                version=1,
            )
        )
    db.commit()

    if seed_catalogue:
        seed_illustrative_training(db=db)

    gap_resp = client.post(f"/api/v1/skill-gaps/analyze/{assn.id}", headers=_headers(a_user))
    assert gap_resp.status_code == 200
    run_id = gap_resp.json()["data"]["id"]
    app_gap = client.post(
        f"/api/v1/skill-gaps/runs/{run_id}/approve",
        json={},
        headers=_headers(a_user),
    )
    assert app_gap.status_code == 200
    db.expire_all()
    return admin, a_user, other_a, w_user, worker, assn, criteria


def test_p19_seed_script_idempotent_and_refused_in_production(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_illustrative_qualification(
        db=db_session, seed_path=_TAILORING_SEED, embedder=_fake_embedder
    )
    first = seed_illustrative_training(db=db_session)
    assert first["created_modules"] == 4
    assert first["created_mappings"] == 4

    second = seed_illustrative_training(db=db_session)
    assert second["created_modules"] == 0
    assert second["created_mappings"] == 0

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="production"):
        seed_illustrative_training(db=db_session)


def test_p19_module_revision_rule_and_admin_audits(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, _other, _w_user, _worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="201"
    )

    mods = client.get("/api/v1/admin/training/modules", headers=_headers(admin)).json()["data"][
        "items"
    ]
    meas = next(m for m in mods if m["code"] == "TM-ILL-MEAS-01")
    safe = next(m for m in mods if m["code"] == "TM-ILL-SAFE-01")
    assert meas["revision"] == 1
    assert meas["referenced_by_plan"] is False

    # 1. Unreferenced module edit updates IN PLACE (keeps id & revision == 1).
    edit_unreferenced = client.put(
        f"/api/v1/admin/training/modules/{safe['id']}",
        json={"title": "Workplace safety practices v1-edited (ILLUSTRATIVE)"},
        headers=_headers(admin),
    )
    assert edit_unreferenced.status_code == 200
    assert edit_unreferenced.json()["data"]["id"] == safe["id"]
    assert edit_unreferenced.json()["data"]["revision"] == 1

    # Generate plan referencing TM-ILL-MEAS-01 revision 1 and TM-ILL-SAFE-01 revision 1.
    plan_res = client.post(f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user))
    assert plan_res.status_code == 200
    plan_data = plan_res.json()["data"]
    rec_meas = next(
        r for r in plan_data["recommendations"] if r["module_code"] == "TM-ILL-MEAS-01"
    )
    orig_title = rec_meas["module_title"]

    # 2. Referenced module edit creates revision 2 (new id), leaves mappings untouched,
    #    and old plan keeps displaying revision 1 title!
    edit_referenced = client.put(
        f"/api/v1/admin/training/modules/{meas['id']}",
        json={"title": "Fabric measurement REV2", "duration_hours": "10.00"},
        headers=_headers(admin),
    )
    assert edit_referenced.status_code == 200
    rev2 = edit_referenced.json()["data"]
    assert rev2["id"] != meas["id"]
    assert rev2["revision"] == 2
    assert rev2["is_latest"] is True

    # Old plan still points to revision 1 text.
    old_plan = client.get(f"/api/v1/training/plans/{plan_data['id']}", headers=_headers(a_user))
    assert old_plan.status_code == 200
    old_rec_meas = next(
        r
        for r in old_plan.json()["data"]["recommendations"]
        if r["module_code"] == "TM-ILL-MEAS-01"
    )
    assert old_rec_meas["module_revision"] == 1
    assert old_rec_meas["module_title"] == orig_title

    # Mappings still resolve to rev2 cleanly when regenerating draft.
    regen = client.post(f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user))
    assert regen.status_code == 200
    assert regen.json()["data"]["id"] != plan_data["id"]
    regen_meas = next(
        r for r in regen.json()["data"]["recommendations"] if r["module_code"] == "TM-ILL-MEAS-01"
    )
    assert regen_meas["module_revision"] == 2
    assert regen_meas["module_title"] == "Fabric measurement REV2"

    # Admin audit entry logged with before/after diff.
    audit_row = db_session.scalar(
        select(AuditLog)
        .where(
            AuditLog.entity == "training_module",
            AuditLog.action == "TRAINING_MODULE_UPDATED",
        )
        .order_by(AuditLog.id.desc())
    )
    assert audit_row is not None
    assert audit_row.old_value is not None and audit_row.new_value is not None
    assert audit_row.old_value["revision"] == 1
    assert audit_row.new_value["revision"] == 2


def test_p19_stable_codes_survive_new_qual_version_and_flag_needs_attention(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, _other, _w_user, _worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="202"
    )

    # Create a mapping pointing to an unknown criterion code -> shows up in needs-attention.
    bad_map = client.post(
        "/api/v1/admin/training/mappings",
        json={
            "module_code": "TM-ILL-SAFE-01",
            "qualification_code": "QP-ILLUSTRATIVE-001",
            "nos_code": "NOS-ILLUSTRATIVE-05",
            "criterion_code": "PC-DOES-NOT-EXIST",
            "relevance_weight": 3,
        },
        headers=_headers(admin),
    )
    assert bad_map.status_code == 201
    assert bad_map.json()["data"]["needs_attention"] is True

    attn = client.get("/api/v1/admin/training/needs-attention", headers=_headers(admin)).json()[
        "data"
    ]
    assert any(item["criterion_code"] == "PC-DOES-NOT-EXIST" for item in attn)

    cov = client.get("/api/v1/admin/training/coverage", headers=_headers(admin)).json()["data"]
    assert cov["uncovered_count"] >= 1
    assert any(r["criterion_code"] == "PC-OPER-01" and r["uncovered"] for r in cov["items"])

    # Import and activate v2.0 of QP-ILLUSTRATIVE-001 (new DB IDs, same stable codes).
    raw_json = json.loads(_TAILORING_SEED.read_text(encoding="utf-8"))
    raw_json["version"] = "2.0"
    imp_res = client.post(
        "/api/v1/qualifications/import?dry_run=false",
        files={"file": ("v2.json", json.dumps(raw_json).encode(), "application/json")},
        headers=_headers(admin),
    )
    assert imp_res.status_code == 200
    v2_id = imp_res.json()["data"]["version_id"]
    qual = QualificationRepository(db_session).get_qualification_by_code("QP-ILLUSTRATIVE-001")
    assert qual is not None
    # Activate v2 cleanly (or confirm stable codes keep working for existing pinned assignment!).
    ver2 = db_session.get(QualificationVersion, v2_id)
    assert ver2 is not None
    for old_v in qual.versions:
        if old_v.id != ver2.id and old_v.is_active:
            old_v.is_active = False
            old_v.status = "RETIRED"
    ver2.status = "ACTIVE"
    ver2.is_active = True
    ver2.embedding_status = "DONE"
    db_session.commit()

    # Good mappings stay healthy under v2; bad_map still flagged.
    maps_res = client.get("/api/v1/admin/training/mappings", headers=_headers(admin))
    all_maps = maps_res.json()["data"]["items"]
    healthy = [m for m in all_maps if not m["needs_attention"]]
    assert len(healthy) == 4
    plan = client.post(f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user))
    assert plan.status_code == 200


def test_p19_plan_preconditions_concurrency_and_unique_approved_index(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    admin, a_user, other_a, w_user, _worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="203"
    )

    # RBAC checks: admin and worker cannot generate; other assessor forbidden.
    assert (
        client.post(
            f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(admin)
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(w_user)
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(other_a)
        ).status_code
        == 403
    )

    # Require GAP_ANALYSIS_DONE: temporarily set UNDER_REVIEW -> 409.
    assn.status = "UNDER_REVIEW"
    db_session.commit()
    assert (
        client.post(
            f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user)
        ).status_code
        == 409
    )
    assn.status = "GAP_ANALYSIS_DONE"
    db_session.commit()

    # Concurrent generate calls create exactly ONE DRAFT plan.
    def _call_gen() -> tuple[int, int]:
        local_maker = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
        from app.db.session import get_db
        from app.main import create_app

        thread_app = create_app()

        def _override_db():
            with local_maker() as s:
                yield s

        thread_app.dependency_overrides[get_db] = _override_db
        with TestClient(thread_app, raise_server_exceptions=False) as c_client:
            r = c_client.post(
                f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user)
            )
            return r.status_code, r.json()["data"]["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        gen_results = list(pool.map(lambda _: _call_gen(), range(2)))
    assert all(code == 200 for code, _ in gen_results)
    assert len({pid for _, pid in gen_results}) == 1
    plan_id = gen_results[0][1]

    # Unchanged inputs return the same DRAFT plan.
    replay = client.post(f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user))
    assert replay.status_code == 200
    assert replay.json()["data"]["id"] == plan_id

    # Admin read-only GET works.
    adm_get = client.get(f"/api/v1/training/plans/{plan_id}", headers=_headers(admin))
    assert adm_get.status_code == 200

    # Decide all recommendations and approve.
    recs = replay.json()["data"]["recommendations"]
    for rec in recs:
        res = client.post(
            f"/api/v1/training/recommendations/{rec['id']}/decide",
            json={"decision": "APPROVED"},
            headers=_headers(a_user),
        )
        assert res.status_code == 200

    app_res = client.post(
        f"/api/v1/training/plans/{plan_id}/approve",
        json={},
        headers=_headers(a_user),
    )
    assert app_res.status_code == 200
    assert app_res.json()["data"]["status"] == "APPROVED"

    # Rule 2: assignment status MUST remain GAP_ANALYSIS_DONE!
    db_session.expire_all()
    refreshed_assn = db_session.get(AssessmentAssignment, assn.id)
    assert refreshed_assn is not None and refreshed_assn.status == "GAP_ANALYSIS_DONE"

    # Cannot overwrite APPROVED plan -> 409 on regenerate, decide, suggest.
    assert (
        client.post(
            f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user)
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/training/recommendations/{recs[0]['id']}/decide",
            json={"decision": "REJECTED", "reason": "Late edit"},
            headers=_headers(a_user),
        ).status_code
        == 409
    )

    # Partial unique index uq_training_plans_one_approved blocks direct second APPROVED insert.
    with pytest.raises(IntegrityError):
        db_session.add(
            TrainingPlan(
                assignment_id=assn.id,
                worker_id=assn.worker_id,
                skill_gap_run_id=app_res.json()["data"]["skill_gap_run_id"],
                plan_number=99,
                status="APPROVED",
                generated_by=a_user.id,
                generated_on_ist=datetime.now(ZoneInfo("Asia/Kolkata")).date(),
                engine_version="test",
                input_fingerprint="f" * 64,
                summary={},
            )
        )
        db_session.commit()
    db_session.rollback()


def test_p19_decisions_suggest_alternative_reject_all_and_worker_privacy(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, a_user, _other, w_user, _worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="204"
    )

    # Add provider with contact_email and two modules (active extra + inactive extra).
    prov = client.post(
        "/api/v1/admin/training/providers",
        json={
            "name": "Salem Skills Hub",
            "contact_email": "secret-admin-only@example.com",
            "location": "Salem",
            "region": "Tamil Nadu",
            "active": True,
            "is_illustrative": False,
        },
        headers=_headers(admin),
    ).json()["data"]

    client.post(
        "/api/v1/admin/training/modules",
        json={
            "code": "TM-INACTIVE",
            "title": "Inactive Workshop",
            "description": "Disabled workshop",
            "duration_hours": "5.00",
            "mode": "CLASSROOM",
            "languages": ["en"],
            "provider_id": prov["id"],
            "location": "Salem",
            "active": False,
            "is_illustrative": False,
        },
        headers=_headers(admin),
    )
    client.post(
        "/api/v1/admin/training/modules",
        json={
            "code": "TM-ALT-REAL",
            "title": "Extra Machine Operation Clinic",
            "description": "Practice overlock machine speed control",
            "duration_hours": "6.00",
            "mode": "ON_THE_JOB",
            "languages": ["en"],
            "provider_id": prov["id"],
            "location": "Salem",
            "active": True,
            "is_illustrative": False,
        },
        headers=_headers(admin),
    )

    # Worker gets null before plan approval.
    w_before = client.get("/api/v1/workers/me/training-plan", headers=_headers(w_user))
    assert w_before.status_code == 200
    assert w_before.json()["data"] is None

    gen_res = client.post(
        f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user)
    )
    plan = gen_res.json()["data"]
    plan_id = plan["id"]
    recs = plan["recommendations"]
    assert any(ug["criterion_code"] == "PC-OPER-01" for ug in plan["summary"]["uncovered_gaps"])

    # Reject without reason -> 422.
    bad_rej = client.post(
        f"/api/v1/training/recommendations/{recs[0]['id']}/decide",
        json={"decision": "REJECTED", "reason": "no"},
        headers=_headers(a_user),
    )
    assert bad_rej.status_code == 422

    # Suggest inactive module -> 409.
    bad_sugg = client.post(
        f"/api/v1/training/plans/{plan_id}/suggest-alternative",
        json={"module_code": "TM-INACTIVE", "reason": "Try inactive"},
        headers=_headers(a_user),
    )
    assert bad_sugg.status_code == 409

    # Suggest illustrative module in production -> 409.
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    prod_sugg = client.post(
        f"/api/v1/training/plans/{plan_id}/suggest-alternative",
        json={"module_code": "TM-ILL-MAINT-01", "reason": "Try illustrative in prod"},
        headers=_headers(a_user),
    )
    assert prod_sugg.status_code == 409
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    # Valid unmapped alternative suggestion -> flagged is_unmapped_suggestion=True.
    ok_sugg = client.post(
        f"/api/v1/training/plans/{plan_id}/suggest-alternative",
        json={
            "module_code": "TM-ALT-REAL",
            "reason": "Private assessor rationale 999: nearest Salem clinic",
            "alternative_of": recs[0]["id"],
            "criterion_codes": ["PC-OPER-01"],
        },
        headers=_headers(a_user),
    )
    assert ok_sugg.status_code == 200
    sugg_data = ok_sugg.json()["data"]
    assert sugg_data["is_assessor_suggested"] is True
    assert sugg_data["is_unmapped_suggestion"] is True

    # Cannot approve while any recommendation is PENDING -> 409.
    pending_app = client.post(
        f"/api/v1/training/plans/{plan_id}/approve",
        json={},
        headers=_headers(a_user),
    )
    assert pending_app.status_code == 409

    # Reject generated recommendations with assessor rationale, approve TM-ALT-REAL.
    for r in recs:
        assert (
            client.post(
                f"/api/v1/training/recommendations/{r['id']}/decide",
                json={"decision": "REJECTED", "reason": "SECRET_ASSESSOR_REJECT_REASON_77"},
                headers=_headers(a_user),
            ).status_code
            == 200
        )
    assert (
        client.post(
            f"/api/v1/training/recommendations/{sugg_data['id']}/decide",
            json={"decision": "APPROVED", "reason": "SECRET_APPROVAL_NOTE_88"},
            headers=_headers(a_user),
        ).status_code
        == 200
    )

    assert (
        client.post(
            f"/api/v1/training/plans/{plan_id}/approve", json={}, headers=_headers(a_user)
        ).status_code
        == 200
    )

    # Worker projection strictly excludes forbidden fields & strings!
    w_after = client.get("/api/v1/workers/me/training-plan", headers=_headers(w_user))
    assert w_after.status_code == 200
    w_body = w_after.json()["data"]
    assert w_body["training_saved_hours"] is not None
    assert w_body["training_saved_is_estimate"] is True
    assert len(w_body["modules"]) == 1
    m = w_body["modules"][0]
    assert m["title"] == "Extra Machine Operation Clinic"
    assert m["provider_name"] == "Salem Skills Hub"
    assert m["provider_city"] == "Salem"
    assert not re.search(r"\d", m["reason"])

    for forbidden in (
        "module_revision",
        "rank",
        "is_alternative",
        "alternative_of",
        "is_assessor_suggested",
        "is_unmapped_suggestion",
        "decision_reason",
        "contact_email",
        "SECRET_ASSESSOR_REJECT_REASON_77",
        "SECRET_APPROVAL_NOTE_88",
        "Private assessor rationale 999",
        "secret-admin-only@example.com",
        "TM-ILL-MEAS-01",
    ):
        assert forbidden not in json.dumps(w_body)

    # Worker notification exists and has NO module titles or result content.
    notif = db_session.scalar(
        select(Notification).where(
            Notification.user_id == w_user.id,
            Notification.notification_type == "TRAINING_PLAN_AVAILABLE",
        )
    )
    assert notif is not None
    assert notif.title == "Your suggested training is available"
    assert "Extra Machine Operation Clinic" not in notif.body
    assert "42.5" not in notif.body


def test_p19_all_rejected_plan_requires_comment_and_circular_prereq_warns(
    client: TestClient, db_session: Session
) -> None:
    admin, a_user, _other, w_user, _worker, assn, _criteria = _setup_approved_gap_context(
        client, db_session, suffix="205", fail_codes={"PC-MEAS-01"}
    )

    # Wire circular prerequisites TM-ILL-MEAS-01 <-> TM-ILL-STITCH-01.
    mods = client.get("/api/v1/admin/training/modules", headers=_headers(admin)).json()["data"][
        "items"
    ]
    meas = next(m for m in mods if m["code"] == "TM-ILL-MEAS-01")
    put_res = client.put(
        f"/api/v1/admin/training/modules/{meas['id']}",
        json={"prerequisite_module_codes": ["TM-ILL-STITCH-01"]},
        headers=_headers(admin),
    )
    assert put_res.status_code == 200
    assert put_res.json()["data"]["prerequisite_module_codes"] == ["TM-ILL-STITCH-01"]

    gen_res = client.post(
        f"/api/v1/training/plans/generate/{assn.id}", headers=_headers(a_user)
    )
    plan = gen_res.json()["data"]
    assert len(plan["summary"]["data_quality_warnings"]) >= 1
    assert "Circular prerequisite" in plan["summary"]["data_quality_warnings"][0]

    # Reject every recommendation in the plan.
    for rec in plan["recommendations"]:
        assert (
            client.post(
                f"/api/v1/training/recommendations/{rec['id']}/decide",
                json={"decision": "REJECTED", "reason": "Worker demonstrated via later workshop"},
                headers=_headers(a_user),
            ).status_code
            == 200
        )

    # Approving an all-rejected plan WITHOUT a comment fails (422).
    no_comment = client.post(
        f"/api/v1/training/plans/{plan['id']}/approve",
        json={},
        headers=_headers(a_user),
    )
    assert no_comment.status_code == 422

    # Approving an all-rejected plan WITH a comment succeeds -> neutral message.
    ok_app = client.post(
        f"/api/v1/training/plans/{plan['id']}/approve",
        json={"comment": "Worker completed informal mentoring instead"},
        headers=_headers(a_user),
    )
    assert ok_app.status_code == 200
    w_plan = client.get("/api/v1/workers/me/training-plan", headers=_headers(w_user)).json()["data"]
    assert w_plan["modules"] == []
    assert w_plan["message"] == "No suggested training yet."
    assert w_plan["training_saved_hours"] is None
