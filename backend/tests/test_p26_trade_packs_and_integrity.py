from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import EMBEDDING_DIMENSION, format_criterion_embedding_text
from app.ai.skill_extraction.base import load_taxonomy
from app.ai.skill_extraction.sbert_extractor import HybridSBERTSkillExtractor
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.modules.ai.router import get_extractor_dep
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask
from app.modules.assessors.models import (
    AssessorAvailability,
    AssessorCredential,
    AssessorProfile,
)
from app.modules.auth.repository import AuthRepository
from app.modules.evidence.integrity import (
    evaluate_probe_metadata_integrity_flag,
)
from app.modules.evidence.models import Evidence
from app.modules.evidence.state_machine import transition_evidence_status
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationVersion,
)
from app.modules.qualifications.pack_models import SkillTaxonomy, TradePack
from app.modules.qualifications.pack_service import compute_pack_canonical_sha256
from app.modules.qualifications.router import (
    get_embedding_dispatcher_dep,
    get_skill_embedder_dep,
)
from app.modules.training.models import TrainingProvider
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile, WorkerSkill

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def _deterministic_encode(texts: list[str]) -> list[list[float]]:
    out: list[list[float]] = []
    for txt in texts:
        vec = [0.0] * EMBEDDING_DIMENSION
        for tok in txt.lower().split():
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:2], "big") % EMBEDDING_DIMENSION
            vec[idx] += 1.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        out.append([v / norm for v in vec])
    return out


def _seed_version_embeddings(db: Session, version_id: int) -> None:
    qv = db.get(QualificationVersion, version_id)
    assert qv is not None
    rows = db.execute(
        select(PerformanceCriterion, QualificationNOS.title)
        .join(QualificationNOS, PerformanceCriterion.nos_id == QualificationNOS.id)
        .where(QualificationNOS.version_id == version_id)
    ).all()
    for crit, nos_title in rows:
        crit.embedding = _deterministic_encode(
            [format_criterion_embedding_text(nos_title, crit.description)]
        )[0]
    qv.embedding_status = "DONE"
    db.flush()


def _create_user(
    db: Session,
    *,
    role: str,
    name: str,
    mobile: str,
    language: str = "en",
) -> User:
    role_obj = AuthRepository(db).ensure_role(role)
    user = User(
        name=name,
        mobile=mobile,
        role_id=role_obj.id,
        role_obj=role_obj,
        password_hash=hash_password("StrongPass123!"),
        language=language,
        status="ACTIVE",
        otp_verified=True,
    )
    db.add(user)
    db.flush()
    return user


def _headers(user: User) -> dict[str, str]:
    tok = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {tok}"}


def _grant_consents(db: Session, *, user_id: int, consent_types: tuple[str, ...]) -> None:
    now = datetime.now(UTC)
    for ctype in consent_types:
        db.add(
            Consent(
                user_id=user_id,
                consent_type=ctype,
                granted=True,
                version="1.0",
                created_at=now,
            )
        )
    db.flush()


def _load_electrician_pack_bytes() -> bytes:
    path = _DATA_DIR / "electrician_helper_illustrative.json"
    if not path.exists():
        path = Path("/app/data/electrician_helper_illustrative.json")
    return path.read_bytes()


def _create_assessor_with_cred(
    db: Session,
    *,
    name: str,
    mobile: str,
    trades: list[str],
) -> tuple[User, AssessorProfile]:
    u = _create_user(db, role="ASSESSOR", name=name, mobile=mobile)
    prof = AssessorProfile(
        user_id=u.id,
        trade_specialisations=trades,
        region="Tamil Nadu",
        active=True,
    )
    db.add(prof)
    db.flush()
    now = datetime.now(UTC)
    db.add(
        AssessorCredential(
            assessor_id=prof.id,
            name=f"Credential {u.id}",
            credential_type="CERT",
            issuer="SkillBridge Dev",
            valid_from=now - timedelta(days=30),
            valid_until=now + timedelta(days=365),
            status="VERIFIED",
        )
    )
    db.add(
        AssessorAvailability(
            assessor_id=prof.id,
            start_at=now - timedelta(days=1),
            end_at=now + timedelta(days=7),
        )
    )
    db.flush()
    return u, prof


def _upload_sample_photo(
    client: TestClient,
    *,
    assessor: User,
    assignment_id: int,
    criterion_id: int,
    content: bytes,
    device_id: str = "dev-cam-01",
    captured_at: datetime | None = None,
    filename: str = "sample.jpg",
) -> tuple[int, Any]:
    # Minimal valid JPEG bytes (SOI + APP0 + EOI)
    if not content.startswith(b"\xff\xd8"):
        jpeg_hdr = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        content = jpeg_hdr + content + b"\xff\xd9"
    sha = hashlib.sha256(content).hexdigest()
    cap_ts = (captured_at or datetime.now(UTC)).isoformat()
    init_res = client.post(
        "/api/v1/evidence/uploads",
        headers=_headers(assessor),
        json={
            "assignment_id": assignment_id,
            "criterion_id": criterion_id,
            "type": "PHOTO",
            "filename": filename,
            "mime": "image/jpeg",
            "size_bytes": len(content),
            "sha256": sha,
            "chunk_size": 256 * 1024,
            "total_parts": 1,
            "device_id": device_id,
            "captured_at": cap_ts,
        },
    )
    assert init_res.status_code == 201, init_res.text
    sid = init_res.json()["data"]["session"]["session_id"]
    part_res = client.put(
        f"/api/v1/evidence/uploads/{sid}/parts/1",
        headers={**_headers(assessor), "Content-Type": "application/octet-stream"},
        content=content,
    )
    assert part_res.status_code == 200, part_res.text
    comp_res = client.post(
        f"/api/v1/evidence/uploads/{sid}/complete",
        headers=_headers(assessor),
    )
    ev_id = int(comp_res.json()["data"]["evidence"]["id"]) if comp_res.status_code == 200 else -1
    return ev_id, comp_res


# ==============================================================================
# PART 1 TESTS: TRADE PACKS (X-20) & PER-TRADE TAXONOMY REGISTRY
# ==============================================================================


def test_trade_pack_dry_run_validation_formula_neutralisation_and_atomic_rollback(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Pack Admin", mobile="9600000001")
    worker = _create_user(db_session, role="WORKER", name="Pack Worker", mobile="9600000002")
    assessor, _ = _create_assessor_with_cred(
        db_session, name="Pack Assessor", mobile="9600000003", trades=["Electrical"]
    )
    db_session.commit()

    pack_dict = json.loads(_load_electrician_pack_bytes().decode("utf-8"))

    # Inject formula prefix in a provider location + nos description to verify neutralisation
    formula_pack = json.loads(json.dumps(pack_dict))
    formula_pack["training"]["providers"][0]["location"] = "=HYPERLINK(\"http://evil\",\"bad\")"
    formula_pack["qualification"]["nos"][0]["description"] = "+1+1"

    # RBAC: worker & assessor get 403
    for non_admin in (worker, assessor):
        res_403 = client.post(
            "/api/v1/qualifications/trade-packs/import",
            headers=_headers(non_admin),
            files={"file": ("pack.json", _load_electrician_pack_bytes(), "application/json")},
        )
        assert res_403.status_code == 403

    # Bad pack reports row-level validation errors without writing anything
    bad_pack = json.loads(json.dumps(pack_dict))
    bad_pack["trade"] = ""
    bad_pack["skill_taxonomy"]["skills"] = []
    bad_pack["training"]["mappings"][0]["criterion_code"] = "NONEXISTENT-PC"
    bad_dry = client.post(
        "/api/v1/qualifications/trade-packs/import?dry_run=true",
        headers=_headers(admin),
        files={"file": ("bad.json", json.dumps(bad_pack).encode("utf-8"), "application/json")},
    )
    assert bad_dry.status_code == 200
    bad_data = bad_dry.json()["data"]
    assert bad_data["valid"] is False
    fields = {e["field"] for e in bad_data["errors"]}
    assert "trade" in fields
    assert "skill_taxonomy.skills" in fields
    assert "training.mappings.criterion_code" in fields

    # Bad pack real import returns 422 and commits ZERO rows atomically
    bad_real = client.post(
        "/api/v1/qualifications/trade-packs/import",
        headers=_headers(admin),
        files={"file": ("bad.json", json.dumps(bad_pack).encode("utf-8"), "application/json")},
    )
    assert bad_real.status_code == 422
    assert db_session.scalar(select(TradePack.id).limit(1)) is None
    assert db_session.scalar(select(Qualification.id).limit(1)) is None

    # Good dry-run succeeds cleanly without writing DB rows
    good_dry = client.post(
        "/api/v1/qualifications/trade-packs/import?dry_run=true",
        headers=_headers(admin),
        files={"file": ("elec.json", json.dumps(formula_pack).encode("utf-8"), "application/json")},
    )
    assert good_dry.status_code == 200
    gd = good_dry.json()["data"]
    assert gd["valid"] is True
    assert gd["dry_run"] is True
    assert gd["version_status"] == "DRAFT"
    assert gd["embedding_status"] == "PENDING"
    assert db_session.scalar(select(TradePack.id).limit(1)) is None

    # Canonical SHA-256 is invariant under key sorting and whitespace normalisation
    alt_order = {
        "training": pack_dict["training"],
        "skill_taxonomy": pack_dict["skill_taxonomy"],
        "qualification": pack_dict["qualification"],
        "trade": "  electrician_helper  ",
        "pack_schema_version": "1.0",
    }
    assert compute_pack_canonical_sha256(pack_dict) == compute_pack_canonical_sha256(alt_order)

    # Dispatched embedding mocked as no-op so it remains DRAFT + PENDING
    client.app.dependency_overrides[get_embedding_dispatcher_dep] = lambda: (lambda _vid, _f: None)  # type: ignore[attr-defined]
    try:
        imp_res = client.post(
            "/api/v1/qualifications/trade-packs/import",
            headers=_headers(admin),
            files={
                "file": ("elec.json", json.dumps(formula_pack).encode("utf-8"), "application/json")
            },
        )
        assert imp_res.status_code == 200, imp_res.text
        imp_data = imp_res.json()["data"]
        assert imp_data["valid"] is True
        assert imp_data["idempotent_replay"] is False
        assert imp_data["version_status"] == "DRAFT"
        assert imp_data["embedding_status"] == "PENDING"

        # Formula neutralisation check in persisted qualification & training provider
        prov_row = db_session.scalar(
            select(TrainingProvider).where(
                TrainingProvider.name == "Thoothukudi Electrical Workshop Lab (ILLUSTRATIVE)"
            )
        )
        assert prov_row is not None
        assert prov_row.location.startswith("'=")

        # Activation blocked while embeddings are still PENDING
        act_blocked = client.post(
            f"/api/v1/qualifications/{imp_data['qualification_id']}/versions/"
            f"{imp_data['qualification_version_id']}/activate",
            headers=_headers(admin),
        )
        assert act_blocked.status_code == 409

        # Idempotent replay with different JSON formatting/whitespace -> 200 idempotent_replay=True
        reformatted = json.dumps(formula_pack, indent=4, sort_keys=True).encode("utf-8")
        replay_res = client.post(
            "/api/v1/qualifications/trade-packs/import",
            headers=_headers(admin),
            files={"file": ("elec_reformat.json", reformatted, "application/json")},
        )
        assert replay_res.status_code == 200
        assert replay_res.json()["data"]["idempotent_replay"] is True

        # Same code + version with DIFFERENT contents -> 409 Conflict
        mutated = json.loads(json.dumps(formula_pack))
        mutated["qualification"]["title"] = "Modified Title Conflict"
        conflict_res = client.post(
            "/api/v1/qualifications/trade-packs/import",
            headers=_headers(admin),
            files={"file": ("mutated.json", json.dumps(mutated).encode(), "application/json")},
        )
        assert conflict_res.status_code == 409
    finally:
        client.app.dependency_overrides.pop(get_embedding_dispatcher_dep, None)  # type: ignore[attr-defined]


def test_illustrative_pack_blocked_in_production_and_taxonomy_registry_switch(
    client: TestClient, db_session: Session, monkeypatch: Any
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Registry Admin", mobile="9600000010")
    worker = _create_user(db_session, role="WORKER", name="Electrician Worker", mobile="9600000011")
    _grant_consents(db_session, user_id=worker.id, consent_types=("AI",))
    profile = WorkerProfile(user_id=worker.id, trade="Assistant Electrician")
    db_session.add(profile)
    db_session.flush()
    existing_skill = WorkerSkill(
        worker_id=profile.id,
        skill_name="Hand tool handling",
        source="MANUAL",
        status="CONFIRMED",
    )
    db_session.add(existing_skill)
    db_session.commit()

    client.app.dependency_overrides[get_embedding_dispatcher_dep] = lambda: (lambda _vid, _f: None)  # type: ignore[attr-defined]
    fallback_extractor = HybridSBERTSkillExtractor(
        load_taxonomy(settings.SKILL_TAXONOMY_PATH), enable_sbert=False
    )
    client.app.dependency_overrides[get_extractor_dep] = lambda: fallback_extractor  # type: ignore[attr-defined]
    try:
        imp_res = client.post(
            "/api/v1/qualifications/trade-packs/import",
            headers=_headers(admin),
            files={"file": ("elec.json", _load_electrician_pack_bytes(), "application/json")},
        )
        assert imp_res.status_code == 200
        imp = imp_res.json()["data"]

        # Production activation MUST fail 403 for illustrative pack even if embeddings are DONE
        qv = db_session.get(QualificationVersion, imp["qualification_version_id"])
        assert qv is not None
        qv.embedding_status = "DONE"
        db_session.commit()

        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        prod_block = client.post(
            f"/api/v1/qualifications/{imp['qualification_id']}/versions/{qv.id}/activate",
            headers=_headers(admin),
        )
        assert prod_block.status_code == 403

        # 1. Explicit tailoring trade keeps tailoring behaviour without fallback flag
        tailor_ext = client.post(
            "/api/v1/ai/extract-skills",
            headers=_headers(worker),
            json={
                "text": "I measure fabric with tape and do basic stitching on blouse.",
                "trade": "Tailor",
            },
        )
        assert tailor_ext.status_code == 200
        td = tailor_ext.json()["data"]
        assert td["resolved_trade"] == "tailoring"
        assert td["taxonomy_fallback_used"] is False
        assert any(s["name"] == "Fabric measurement" for s in td["skills"])

        # 2. Normalized electrician synonym loads imported electrician taxonomy without code change
        elec_ext = client.post(
            "/api/v1/ai/extract-skills",
            headers=_headers(worker),
            json={
                "text": (
                    "I do mains isolation, wear insulated gloves, strip cable and check multimeter."
                ),
                "trade": "Domestic Wireman",
            },
        )
        assert elec_ext.status_code == 200
        ed = elec_ext.json()["data"]
        assert ed["resolved_trade"] == "electrician_helper"
        assert ed["taxonomy_fallback_used"] is False
        extracted_names = {s["name"] for s in ed["skills"]}
        assert "Safe electrical isolation" in extracted_names
        assert "Insulated PPE usage" in extracted_names

        # 3. Unknown trade explicitly records fallback to tailoring
        unk_ext = client.post(
            "/api/v1/ai/extract-skills",
            headers=_headers(worker),
            json={
                "text": "I use measuring tape for basic stitching work.",
                "trade": "Carpentry-Unknown-X",
            },
        )
        assert unk_ext.status_code == 200
        ud = unk_ext.json()["data"]
        assert ud["resolved_trade"] == "tailoring"
        assert ud["taxonomy_fallback_used"] is True

        # 4. Switching taxonomy version NEVER mutates existing CONFIRMED worker_skills
        v2_tax = SkillTaxonomy(
            trade="electrician_helper",
            version="2.0-illustrative",
            is_illustrative=True,
            is_active=False,
            metadata_json={"trade": "electrician_helper", "version": "2.0-illustrative"},
            skills_json=[
                {
                    "name": "MCB distribution wiring",
                    "category": "wiring",
                    "synonyms_en": ["mcb wiring"],
                    "synonyms_ta": [],
                }
            ],
            content_sha256="b" * 64,
            imported_by=admin.id,
        )
        db_session.add(v2_tax)
        db_session.commit()

        sw = client.post(
            f"/api/v1/qualifications/taxonomies/{v2_tax.id}/activate",
            headers=_headers(admin),
        )
        assert sw.status_code == 200
        db_session.expire_all()
        preserved = db_session.get(WorkerSkill, existing_skill.id)
        assert preserved is not None
        assert preserved.skill_name == "Hand tool handling"
        assert preserved.status == "CONFIRMED"
    finally:
        client.app.dependency_overrides.pop(get_embedding_dispatcher_dep, None)  # type: ignore[attr-defined]
        client.app.dependency_overrides.pop(get_extractor_dep, None)  # type: ignore[attr-defined]


def test_electrician_pack_end_to_end_extract_match_assign_score_gap_recommend(
    client: TestClient, db_session: Session
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="E2E Admin", mobile="9600000020")
    worker = _create_user(db_session, role="WORKER", name="E2E Electrician", mobile="9600000021")
    assessor, assessor_prof = _create_assessor_with_cred(
        db_session, name="E2E Assessor", mobile="9600000022", trades=["Electrical", "Electrician"]
    )
    _grant_consents(db_session, user_id=worker.id, consent_types=("AI", "MEDIA", "DATA"))
    prof = WorkerProfile(
        user_id=worker.id,
        trade="Assistant Electrician",
        years_experience=2.0,
        location="Thoothukudi, Tamil Nadu",
    )
    db_session.add(prof)
    db_session.commit()

    client.app.dependency_overrides[get_embedding_dispatcher_dep] = lambda: (lambda _vid, _f: None)  # type: ignore[attr-defined]
    client.app.dependency_overrides[get_skill_embedder_dep] = lambda: _deterministic_encode  # type: ignore[attr-defined]
    fallback_extractor = HybridSBERTSkillExtractor(
        load_taxonomy(settings.SKILL_TAXONOMY_PATH), enable_sbert=False
    )
    client.app.dependency_overrides[get_extractor_dep] = lambda: fallback_extractor  # type: ignore[attr-defined]
    try:
        # 1. Import pack
        imp = client.post(
            "/api/v1/qualifications/trade-packs/import",
            headers=_headers(admin),
            files={"file": ("elec.json", _load_electrician_pack_bytes(), "application/json")},
        )
        assert imp.status_code == 200
        imp_data = imp.json()["data"]
        q_id = imp_data["qualification_id"]
        qv_id = imp_data["qualification_version_id"]

        # 2. Compute embeddings + activate
        _seed_version_embeddings(db_session, qv_id)
        db_session.commit()
        act = client.post(
            f"/api/v1/qualifications/{q_id}/versions/{qv_id}/activate",
            headers=_headers(admin),
        )
        assert act.status_code == 200
        assert act.json()["data"]["status"] == "ACTIVE"

        # 3. Extract skills with worker profile trade -> Electrician taxonomy
        ext = client.post(
            "/api/v1/ai/extract-skills",
            headers=_headers(worker),
            json={
                "text": "I know cable stripping and switchboard wiring, and continuity check."
            },
        )
        assert ext.status_code == 200
        assert ext.json()["data"]["resolved_trade"] == "electrician_helper"
        for sk in db_session.scalars(select(WorkerSkill).where(WorkerSkill.worker_id == prof.id)):
            sk.status = "CONFIRMED"
        db_session.commit()

        # 4. Match qualification & select choice
        m_res = client.post("/api/v1/qualifications/match", headers=_headers(worker))
        assert m_res.status_code == 200
        assert any(m["qualification_id"] == q_id for m in m_res.json()["data"]["suggestions"])
        choice_res = client.post(
            "/api/v1/workers/me/qualification-choice",
            headers=_headers(worker),
            json={"qualification_version_id": qv_id},
        )
        assert choice_res.status_code == 200, choice_res.text

        # 5. Assign, schedule, start, score criteria (safety-critical gap on PC-ELEC-01!), submit
        sched_at = datetime.now(UTC) + timedelta(minutes=10)
        assn_res = client.post(
            "/api/v1/assessments",
            headers=_headers(admin),
            json={"worker_id": prof.id, "mode": "OFFLINE"},
        )
        assert assn_res.status_code == 201, assn_res.text
        assn_id = assn_res.json()["data"]["id"]
        ver_num = assn_res.json()["data"]["version"]

        assign_res = client.post(
            f"/api/v1/assessments/{assn_id}/assign",
            headers=_headers(admin),
            json={"assessor_id": assessor_prof.id, "version": ver_num},
        )
        assert assign_res.status_code == 200, assign_res.text

        sched_res = client.put(
            f"/api/v1/assessments/{assn_id}/schedule",
            headers=_headers(admin),
            json={
                "scheduled_at": sched_at.isoformat(),
                "duration_minutes": 90,
                "mode": "OFFLINE",
            },
        )
        assert sched_res.status_code == 200, sched_res.text

        start_res = client.post(
            f"/api/v1/assessments/{assn_id}/start",
            headers=_headers(assessor),
            json={
                "method": "VISUAL",
                "note": "Checked at centre",
            },
        )
        assert start_res.status_code == 200, start_res.text

        chk = client.get(f"/api/v1/assessments/{assn_id}/checklist", headers=_headers(assessor))
        assert chk.status_code == 200
        criteria = [c for t in chk.json()["data"]["tasks"] for c in t["criteria"]]
        by_code = {c["criterion_code"]: c for c in criteria}

        # Score: fail PC-ELEC-01 (score 2 < required 4) and PC-ELEC-02 (FAIL); pass PC-ELEC-03/04
        assert (
            client.put(
                f"/api/v1/assessments/{assn_id}/results/{by_code['PC-ELEC-01']['id']}",
                headers=_headers(assessor),
                json={"score": "2.00"},
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/v1/assessments/{assn_id}/results/{by_code['PC-ELEC-02']['id']}",
                headers=_headers(assessor),
                json={"outcome": "FAIL"},
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/v1/assessments/{assn_id}/results/{by_code['PC-ELEC-03']['id']}",
                headers=_headers(assessor),
                json={"score": "3.00"},
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/v1/assessments/{assn_id}/results/{by_code['PC-ELEC-04']['id']}",
                headers=_headers(assessor),
                json={"outcome": "COMPETENT"},
            ).status_code
            == 200
        )

        # Upload and verify evidence for all 4 criteria
        for code_key in ("PC-ELEC-01", "PC-ELEC-02", "PC-ELEC-03", "PC-ELEC-04"):
            ev_id, comp = _upload_sample_photo(
                client,
                assessor=assessor,
                assignment_id=assn_id,
                criterion_id=by_code[code_key]["id"],
                content=f"clip-{code_key}".encode(),
                captured_at=datetime.now(UTC) - timedelta(seconds=5),
                filename=f"{code_key}.jpg",
            )
            assert comp.status_code == 200
            ev_row = db_session.get(Evidence, ev_id)
            assert ev_row is not None
            transition_evidence_status(ev_row, to_status="PROCESSING", now=datetime.now(UTC))
            transition_evidence_status(
                ev_row, to_status="PENDING_VERIFICATION", now=datetime.now(UTC)
            )
            db_session.commit()
            ver = client.post(
                f"/api/v1/evidence/{ev_id}/verify",
                headers=_headers(assessor),
                json={"decision": "VERIFIED", "comment": "Clear check"},
            )
            assert ver.status_code == 200

        sub = client.post(f"/api/v1/assessments/{assn_id}/submit", headers=_headers(assessor))
        assert sub.status_code == 200, sub.text

        # 6. Skill gap analysis + approve -> training recommendation picks ELEC-SAFE-101-ILLUST
        gap_run = client.post(
            f"/api/v1/skill-gaps/analyze/{assn_id}",
            headers=_headers(assessor),
        )
        assert gap_run.status_code == 200, gap_run.text
        run_id = gap_run.json()["data"]["id"]
        app_gap = client.post(
            f"/api/v1/skill-gaps/runs/{run_id}/approve",
            headers=_headers(assessor),
            json={"acknowledge_pending": True, "comment": "Reviewed safety gaps"},
        )
        assert app_gap.status_code == 200, app_gap.text

        plan_res = client.post(
            f"/api/v1/training/plans/generate/{assn_id}",
            headers=_headers(assessor),
        )
        assert plan_res.status_code == 200, plan_res.text
        recs = plan_res.json()["data"]["recommendations"]
        assert any(r["module_code"] == "ELEC-SAFE-101-ILLUST" for r in recs)
    finally:
        client.app.dependency_overrides.pop(get_embedding_dispatcher_dep, None)  # type: ignore[attr-defined]
        client.app.dependency_overrides.pop(get_skill_embedder_dep, None)  # type: ignore[attr-defined]
        client.app.dependency_overrides.pop(get_extractor_dep, None)  # type: ignore[attr-defined]


# ==============================================================================
# PART 2 TESTS: EXTENDED INTEGRITY SIGNALS (X-16)
# ==============================================================================


def test_integrity_signals_all_five_types_non_blocking_redaction_and_suppression(
    client: TestClient, db_session: Session, monkeypatch: Any
) -> None:
    admin = _create_user(db_session, role="ADMIN", name="Int Admin", mobile="9600000030")
    assessor_user, assessor_prof = _create_assessor_with_cred(
        db_session, name="Int Assessor", mobile="9600000031", trades=["Electrical"]
    )
    reviewer_user, _ = _create_assessor_with_cred(
        db_session, name="Int Reviewer", mobile="9600000032", trades=["Electrical"]
    )
    reviewer_award = _create_user(
        db_session, role="AWARDING_REVIEWER", name="Award Reviewer", mobile="9600000039"
    )
    assert reviewer_award is not None

    # Create qualification (via electrician pack) & activate
    client.app.dependency_overrides[get_embedding_dispatcher_dep] = lambda: (lambda _vid, _f: None)  # type: ignore[attr-defined]
    try:
        imp = client.post(
            "/api/v1/qualifications/trade-packs/import",
            headers=_headers(admin),
            files={"file": ("elec.json", _load_electrician_pack_bytes(), "application/json")},
        )
        assert imp.status_code == 200
        q_id = imp.json()["data"]["qualification_id"]
        qv_id = imp.json()["data"]["qualification_version_id"]
        _seed_version_embeddings(db_session, qv_id)
        db_session.commit()
        assert (
            client.post(
                f"/api/v1/qualifications/{q_id}/versions/{qv_id}/activate",
                headers=_headers(admin),
            ).status_code
            == 200
        )
    finally:
        client.app.dependency_overrides.pop(get_embedding_dispatcher_dep, None)  # type: ignore[attr-defined]

    # Create 4 workers + assignments + tasks for SHARED_DEVICE_ACROSS_WORKERS (N=4 within M=7 days)
    nos_rows = db_session.scalars(
        select(QualificationNOS)
        .where(QualificationNOS.version_id == qv_id)
        .order_by(QualificationNOS.sort_order.asc())
    ).all()
    now = datetime.now(UTC)
    workers: list[tuple[User, WorkerProfile, int]] = []
    for idx in range(4):
        wu = _create_user(
            db_session, role="WORKER", name=f"Camp Worker {idx + 1}", mobile=f"960000010{idx}"
        )
        _grant_consents(db_session, user_id=wu.id, consent_types=("MEDIA", "RESEARCH", "AI"))
        wp = WorkerProfile(user_id=wu.id, trade="Electrician Helper")
        db_session.add(wp)
        db_session.flush()
        assn = AssessmentAssignment(
            worker_id=wp.id,
            assessor_id=assessor_prof.id,
            qualification_id=q_id,
            qualification_version_id=qv_id,
            mode="OFFLINE",
            scheduled_at=now,
            duration_minutes=60,
            status="IN_PROGRESS",
            started_at=now,
            created_by=admin.id,
        )
        db_session.add(assn)
        db_session.flush()
        for nos in nos_rows:
            db_session.add(
                AssessmentTask(
                    assignment_id=assn.id,
                    nos_id=nos.id,
                    nos_code=nos.nos_code,
                    title=nos.title,
                    sort_order=nos.sort_order,
                )
            )
        db_session.flush()
        workers.append((wu, wp, assn.id))
    db_session.commit()

    # Fetch first criterion id
    chk = client.get(
        f"/api/v1/assessments/{workers[0][2]}/checklist",
        headers=_headers(assessor_user),
    )
    crit_ids = [c["id"] for t in chk.json()["data"]["tasks"] for c in t["criteria"]]

    monkeypatch.setattr(settings, "INTEGRITY_SHARED_DEVICE_MIN_WORKERS", 4)
    monkeypatch.setattr(settings, "INTEGRITY_SHARED_DEVICE_WINDOW_DAYS", 7)

    # Workers 1, 2, 3 upload on same device_id "camp-tab-1" -> NO SHARED_DEVICE flag yet!
    ev_ids: list[int] = []
    for idx in range(3):
        ev_id, comp = _upload_sample_photo(
            client,
            assessor=assessor_user,
            assignment_id=workers[idx][2],
            criterion_id=crit_ids[0],
            content=f"unique-worker-{idx}".encode(),
            device_id="camp-tab-1",
            captured_at=now,
            filename=f"w{idx}.jpg",
        )
        assert comp.status_code == 200
        ev_ids.append(ev_id)
        fl = client.get(
            f"/api/v1/evidence/{ev_id}/integrity-flags",
            headers=_headers(assessor_user),
        )
        assert fl.status_code == 200
        assert not any(
            f["flag_type"] == "SHARED_DEVICE_ACROSS_WORKERS" for f in fl.json()["data"]
        )

    # Worker 4 uploads SAME content as Worker 1 (DUPLICATE_HASH),
    # OUTSIDE_ASSESSMENT_WINDOW (48 hours BEFORE window, e.g. clock drift),
    # AND triggers SHARED_DEVICE_ACROSS_WORKERS (4th distinct worker)!
    ev4_id, comp4 = _upload_sample_photo(
        client,
        assessor=assessor_user,
        assignment_id=workers[3][2],
        criterion_id=crit_ids[0],
        content=b"unique-worker-0",
        device_id="camp-tab-1",
        captured_at=now - timedelta(hours=48),
        filename="w4.jpg",
    )
    assert comp4.status_code == 200  # Upload NEVER blocked!

    # Verify ev4 has DUPLICATE_HASH, OUTSIDE_ASSESSMENT_WINDOW, SHARED_DEVICE_ACROSS_WORKERS
    hist4 = client.get(f"/api/v1/evidence/{ev4_id}/history", headers=_headers(assessor_user))
    assert hist4.status_code == 200
    types4 = {f["flag_type"] for f in hist4.json()["data"]["integrity_flags"]}
    assert "DUPLICATE_HASH" in types4
    assert "OUTSIDE_ASSESSMENT_WINDOW" in types4
    assert "SHARED_DEVICE_ACROSS_WORKERS" in types4
    # DUPLICATE_HASH never reveals other worker/file identity, mentions innocent causes
    dup_flag = next(
        f for f in hist4.json()["data"]["integrity_flags"] if f["flag_type"] == "DUPLICATE_HASH"
    )
    assert "Camp Worker 1" not in json.dumps(dup_flag)
    assert "duplicate_of" not in json.dumps(dup_flag)
    assert dup_flag["details_json"] == {"signal": "MATCHING_CHECKSUM_DETECTED"}
    assert "camp" in dup_flag["innocent_causes_note"].lower()
    assert "sync" in dup_flag["innocent_causes_note"].lower()

    # NO retroactive scan: Worker 1's earlier evidence STILL has no SHARED_DEVICE_ACROSS_WORKERS!
    fl1 = client.get(
        f"/api/v1/evidence/{ev_ids[0]}/integrity-flags",
        headers=_headers(assessor_user),
    )
    assert not any(
        f["flag_type"] == "SHARED_DEVICE_ACROSS_WORKERS" for f in fl1.json()["data"]
    )

    # 4. METADATA_ODDITY: positive & negative unit check
    ev4_row = db_session.get(Evidence, ev4_id)
    assert ev4_row is not None
    ev4_row.type = "VIDEO"
    ev4_row.mime = "video/mp4"
    db_session.flush()
    assert (
        evaluate_probe_metadata_integrity_flag(
            db_session,
            evidence=ev4_row,
            probe={
                "duration_sec": 12.0,
                "duration_source": "header",
                "format_name": "mov,mp4,m4a,3gp",
                "video_codec": "h264",
            },
            quality_flags=[],
            now=now,
        )
        is None
    )
    odd_flag = evaluate_probe_metadata_integrity_flag(
        db_session,
        evidence=ev4_row,
        probe={
            "duration_sec": 12.0,
            "duration_source": "packets",
            "format_name": "avi",
            "video_codec": None,
        },
        quality_flags=["DURATION_MISMATCH"],
        now=now,
    )
    assert odd_flag is not None and odd_flag.flag_type == "METADATA_ODDITY"
    db_session.commit()

    # Restore ev4 PHOTO status so verify works cleanly
    ev4_row.type = "PHOTO"
    ev4_row.mime = "image/jpeg"
    transition_evidence_status(ev4_row, to_status="PROCESSING", now=now)
    transition_evidence_status(ev4_row, to_status="PENDING_VERIFICATION", now=now)
    db_session.commit()

    # 5. REPEATED_REJECTED_EVIDENCE: negative for 1st/2nd rejections, positive on 3rd rejection
    rej_ids: list[int] = []
    for r_idx in range(3):
        rev_id, _ = _upload_sample_photo(
            client,
            assessor=assessor_user,
            assignment_id=workers[0][2],
            criterion_id=crit_ids[r_idx],
            content=f"blurry-{r_idx}".encode(),
            device_id=f"uniq-dev-{r_idx}",
            captured_at=now,
            filename=f"blur-{r_idx}.jpg",
        )
        r_row = db_session.get(Evidence, rev_id)
        assert r_row is not None
        transition_evidence_status(r_row, to_status="PROCESSING", now=now)
        transition_evidence_status(r_row, to_status="PENDING_VERIFICATION", now=now)
        db_session.commit()
        v_res = client.post(
            f"/api/v1/evidence/{rev_id}/verify",
            headers=_headers(assessor_user),
            json={"decision": "REJECTED", "comment": f"Blurry clip {r_idx}"},
        )
        assert v_res.status_code == 200
        rej_ids.append(rev_id)

    fl_rej1 = client.get(
        f"/api/v1/evidence/{rej_ids[0]}/integrity-flags", headers=_headers(assessor_user)
    )
    assert not any(f["flag_type"] == "REPEATED_REJECTED_EVIDENCE" for f in fl_rej1.json()["data"])
    fl_rej3 = client.get(
        f"/api/v1/evidence/{rej_ids[2]}/integrity-flags", headers=_headers(assessor_user)
    )
    assert any(f["flag_type"] == "REPEATED_REJECTED_EVIDENCE" for f in fl_rej3.json()["data"])

    # Flags NEVER block verifying ev4 and submitting assessment 4 + visibility checks
    ver4 = client.post(
        f"/api/v1/evidence/{ev4_id}/verify",
        headers=_headers(assessor_user),
        json={"decision": "VERIFIED", "comment": "Acceptable after review"},
    )
    assert ver4.status_code == 200

    # Score criteria & submit assessment 4 cleanly even with multiple integrity flags!
    for cid in crit_ids:
        if cid == crit_ids[0]:
            payload_r: dict[str, Any] = {"score": "4.00"}
        elif cid == crit_ids[2]:
            payload_r = {"score": "3.00"}
        elif cid == crit_ids[1]:
            payload_r = {"outcome": "PASS"}
        else:
            payload_r = {"outcome": "COMPETENT"}
        assert (
            client.put(
                f"/api/v1/assessments/{workers[3][2]}/results/{cid}",
                headers=_headers(assessor_user),
                json=payload_r,
            ).status_code
            == 200
        )
    assert (
        client.post(
            f"/api/v1/assessments/{workers[3][2]}/submit", headers=_headers(assessor_user)
        ).status_code
        == 200
    )

    # Consistency reviewer (SKILLBRIDGE) sees flags ONLY for VERIFIED evidence they can see
    ra_res = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": workers[3][2],
            "reviewer_id": reviewer_user.id,
            "condition": "SKILLBRIDGE",
            "role": "SECOND",
        },
    )
    assert ra_res.status_code == 201, ra_res.text
    ra_id = ra_res.json()["data"]["id"]
    rev_chk = client.get(
        f"/api/v1/assessor-quality/reviews/{ra_id}/checklist", headers=_headers(reviewer_user)
    )
    assert rev_chk.status_code == 200
    rev_ev = rev_chk.json()["data"]["verified_evidence"]
    assert len(rev_ev) == 1
    assert len(rev_ev[0]["integrity_flags"]) >= 3

    # Reviewer (not assigned assessor/verifier) still cannot hit /admin/analytics/integrity-flags
    assert (
        client.get(
            "/api/v1/admin/analytics/integrity-flags", headers=_headers(reviewer_award)
        ).status_code
        == 403
    )

    # BASELINE consistency reviewer sees NO evidence and NO flags
    rev2_user, _ = _create_assessor_with_cred(
        db_session, name="Base Reviewer", mobile="9600000033", trades=["Electrical"]
    )
    db_session.commit()
    ra_base = client.post(
        "/api/v1/quality/reviewer-assignments",
        headers=_headers(admin),
        json={
            "assignment_id": workers[3][2],
            "reviewer_id": rev2_user.id,
            "condition": "BASELINE",
            "role": "SECOND",
        },
    )
    assert ra_base.status_code == 201
    base_chk = client.get(
        f"/api/v1/assessor-quality/reviews/{ra_base.json()['data']['id']}/checklist",
        headers=_headers(rev2_user),
    )
    assert base_chk.status_code == 200
    assert base_chk.json()["data"]["verified_evidence"] == []

    # Worker NEVER sees flags anywhere (403 on restricted routes, empty on worker routes)
    w4 = workers[3][0]
    assert (
        client.get(f"/api/v1/evidence/{ev4_id}/integrity-flags", headers=_headers(w4)).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/assessments/{workers[3][2]}/integrity-flags", headers=_headers(w4)
        ).status_code
        == 403
    )
    assert (
        client.get("/api/v1/admin/analytics/integrity-flags", headers=_headers(w4)).status_code
        == 403
    )
    for w_path in (
        "/api/v1/workers/me",
        "/api/v1/workers/me/assessments",
        "/api/v1/workers/me/reports",
        "/api/v1/workers/me/appeals",
        "/api/v1/workers/me/skill-gaps",
    ):
        w_resp = client.get(w_path, headers=_headers(w4))
        assert w_resp.status_code == 200
        assert "SHARED_DEVICE_ACROSS_WORKERS" not in w_resp.text
        assert "METADATA_ODDITY" not in w_resp.text
        assert "integrity_flags" not in w_resp.text

    # Admin analytics small-cell suppression: < threshold 5 distinct workers -> suppressed!
    agg_res = client.get("/api/v1/admin/analytics/integrity-flags", headers=_headers(admin))
    assert agg_res.status_code == 200
    agg = agg_res.json()["data"]
    assert agg["small_cell_threshold"] >= 5
    non_zero_items = [
        item
        for item in agg["items"]
        if item["flag_type"] in {"DUPLICATE_HASH", "REPEATED_REJECTED_EVIDENCE"}
    ]
    for item in non_zero_items:
        assert item["suppressed"] is True
        assert item["count"] is None
        assert "fewer than" in (item["suppression_display"] or "")

    # Admin analytics exposes unsuppressed count once >= 5 distinct workers share a flag
    for idx in range(5, 9):
        wu2 = _create_user(
            db_session, role="WORKER", name=f"Agg Worker {idx}", mobile=f"960000020{idx}"
        )
        _grant_consents(db_session, user_id=wu2.id, consent_types=("MEDIA", "AI"))
        wp2 = WorkerProfile(user_id=wu2.id, trade="Electrician Helper")
        db_session.add(wp2)
        db_session.flush()
        assn2 = AssessmentAssignment(
            worker_id=wp2.id,
            assessor_id=assessor_prof.id,
            qualification_id=q_id,
            qualification_version_id=qv_id,
            mode="OFFLINE",
            scheduled_at=now,
            duration_minutes=60,
            status="IN_PROGRESS",
            started_at=now,
            created_by=admin.id,
        )
        db_session.add(assn2)
        db_session.flush()
        for nos in nos_rows:
            db_session.add(
                AssessmentTask(
                    assignment_id=assn2.id,
                    nos_id=nos.id,
                    nos_code=nos.nos_code,
                    title=nos.title,
                    sort_order=nos.sort_order,
                )
            )
        db_session.commit()
        _, comp_extra = _upload_sample_photo(
            client,
            assessor=assessor_user,
            assignment_id=assn2.id,
            criterion_id=crit_ids[0],
            content=f"agg-camp-{idx}".encode(),
            device_id="camp-tab-1",
            captured_at=now - timedelta(hours=72),
            filename=f"agg-{idx}.jpg",
        )
        assert comp_extra.status_code == 200

    agg2 = client.get("/api/v1/admin/analytics/integrity-flags", headers=_headers(admin)).json()[
        "data"
    ]
    shared_dev_row = next(
        r for r in agg2["items"] if r["flag_type"] == "SHARED_DEVICE_ACROSS_WORKERS"
    )
    assert shared_dev_row["suppressed"] is False
    assert shared_dev_row["count"] >= 5
