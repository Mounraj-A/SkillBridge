import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.skill_extraction.base import load_taxonomy
from app.ai.skill_extraction.sbert_extractor import HybridSBERTSkillExtractor
from app.ai.speech.transcriber import (
    SpeechTranscriber,
    TranscriptionResult,
    TranscriptionSegment,
)
from app.core.config import settings
from app.core.security import create_access_token
from app.core.storage import get_object_storage
from app.modules.ai.models import AIExtractionResult, AITask
from app.modules.ai.router import get_extractor_dep
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile, WorkerSkill
from app.workers.ai_tasks import run_transcription_task

_FIXTURES_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "skill_extraction_samples.json"
)


def _create_user(
    db: Session, *, name: str, role: str = "WORKER", language: str = "ta", mobile: str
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
    return {"Authorization": f"Bearer {token}", "User-Agent": "pytest-ai"}


def _grant_consents(db: Session, *, user_id: int, consent_types: tuple[str, ...]) -> None:
    for consent_type in consent_types:
        db.add(
            Consent(
                user_id=user_id,
                consent_type=consent_type,
                version="1.0",
                granted=True,
            )
        )
    db.commit()


def test_skill_extraction_on_english_and_tamil_fixtures() -> None:
    taxonomy = load_taxonomy(settings.SKILL_TAXONOMY_PATH)
    extractor = HybridSBERTSkillExtractor(taxonomy, enable_sbert=False)
    samples = json.loads(_FIXTURES_PATH.read_text(encoding="utf-8"))["samples"]

    assert len(samples) == 6
    for sample in samples:
        output = extractor.extract(sample["text"])
        assert output.detected_language == sample["language"]
        predicted_names = {item.name for item in output.skills}
        for expected in sample["expected_skills"]:
            assert expected in predicted_names, f"Missing '{expected}' for {sample['id']}"
        for item in output.skills:
            assert item.source_span
            assert 0.0 < item.confidence <= 1.0


def test_confidence_threshold_filters_lower_scoring_matches() -> None:
    taxonomy = load_taxonomy(settings.SKILL_TAXONOMY_PATH)
    extractor = HybridSBERTSkillExtractor(taxonomy, enable_sbert=False)

    # Single-word keyword match scores 0.84; setting threshold=0.90 filters it out.
    text = "I do hemming and overlock work."
    default_out = extractor.extract(text, threshold=0.45)
    strict_out = extractor.extract(text, threshold=0.90)

    assert len(default_out.skills) >= 2
    assert len(strict_out.skills) < len(default_out.skills)
    assert all(s.confidence >= 0.90 for s in strict_out.skills)


def test_rule_based_fallback_when_sbert_fails_to_load() -> None:
    taxonomy = load_taxonomy(settings.SKILL_TAXONOMY_PATH)
    extractor = HybridSBERTSkillExtractor(
        taxonomy,
        model_name="nonexistent-org/missing-offline-model",
        enable_sbert=True,
        offline_only=True,
    )

    with patch("sentence_transformers.SentenceTransformer", side_effect=OSError("Offline")):
        output = extractor.extract("I measure fabric and stitch blouses cleanly.")

    assert output.used_fallback is True
    assert output.model_name == "rule-based-keyword-matcher"
    names = {s.name for s in output.skills}
    assert "Fabric measurement" in names
    assert "Basic stitching" in names


def test_extract_skills_endpoint_persists_result_and_proposes_declared_skills(
    client: TestClient, db_session: Session
) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9100000001")
    _grant_consents(db_session, user_id=worker.id, consent_types=("AI",))

    # Pre-seed a human-confirmed skill that must NOT be overwritten back to DECLARED
    profile = WorkerProfile(user_id=worker.id, preferred_language="ta")
    db_session.add(profile)
    db_session.flush()
    db_session.add(
        WorkerSkill(
            worker_id=profile.id,
            skill_name="Fabric measurement",
            source="MANUAL",
            confidence=None,
            status="CONFIRMED",
        )
    )
    db_session.commit()

    taxonomy = load_taxonomy(settings.SKILL_TAXONOMY_PATH)
    fallback_extractor = HybridSBERTSkillExtractor(taxonomy, enable_sbert=False)
    client.app.dependency_overrides[get_extractor_dep] = lambda: fallback_extractor  # type: ignore[attr-defined]
    try:
        res = client.post(
            "/api/v1/ai/extract-skills",
            headers=_headers(worker),
            json={
                "text": (
                    "I measure fabric with tape and operate sewing machine "
                    "for blouse stitching."
                ),
                "input_reference": "experience:draft-1",
            },
        )
    finally:
        client.app.dependency_overrides.pop(get_extractor_dep, None)  # type: ignore[attr-defined]

    assert res.status_code == 200
    data = res.json()["data"]
    assert data["detected_language"] == "en"
    assert data["input_reference"] == "experience:draft-1"
    assert len(data["skills"]) >= 3

    db_session.expire_all()
    saved_extraction = db_session.scalar(
        select(AIExtractionResult).where(AIExtractionResult.id == data["extraction_id"])
    )
    assert saved_extraction is not None
    assert saved_extraction.model_name == data["model_name"]
    assert saved_extraction.model_version == data["model_version"]

    skills = list(
        db_session.scalars(select(WorkerSkill).where(WorkerSkill.worker_id == profile.id)).all()
    )
    by_name = {s.skill_name: s for s in skills}
    # Existing CONFIRMED skill stayed CONFIRMED
    assert by_name["Fabric measurement"].status == "CONFIRMED"
    assert by_name["Fabric measurement"].source == "MANUAL"
    # Newly proposed skills are DECLARED only (never VERIFIED)
    assert by_name["Sewing machine operation"].status == "DECLARED"
    assert by_name["Sewing machine operation"].source == "AI"
    assert all(s.status in {"DECLARED", "CONFIRMED", "REMOVED"} for s in skills)
    assert AuditService(db_session).verify_chain().is_valid is True


def test_transcribe_endpoint_and_task_status_flow_with_mocked_whisper(
    client: TestClient, db_session: Session
) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9100000010")
    other_worker = _create_user(db_session, name="Other Worker", mobile="9100000011")
    _grant_consents(db_session, user_id=worker.id, consent_types=("AI", "MEDIA"))

    # Minimal valid RIFF/WAVE header bytes
    wav_bytes = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"

    # Reject non-audio upload with 415
    bad_res = client.post(
        "/api/v1/ai/transcribe",
        headers=_headers(worker),
        files={"file": ("notes.wav", b"not-a-wav-file", "audio/wav")},
    )
    assert bad_res.status_code == 415

    with patch("app.modules.ai.service.celery_app.send_task") as mock_send:
        queue_res = client.post(
            "/api/v1/ai/transcribe",
            headers=_headers(worker),
            data={"language": "ta"},
            files={"file": ("voice.wav", wav_bytes, "audio/wav")},
        )
        assert queue_res.status_code == 202
        queued = queue_res.json()["data"]
        assert queued["status"] == "PENDING"
        mock_send.assert_called_once_with(
            "ai.transcribe_audio",
            args=[queued["task_id"]],
            queue="ai",
        )

    # Another worker cannot read this task (403)
    forbidden_res = client.get(
        f"/api/v1/ai/tasks/{queued['task_id']}",
        headers=_headers(other_worker),
    )
    assert forbidden_res.status_code == 403

    # Owner checks PENDING status
    pending_res = client.get(
        f"/api/v1/ai/tasks/{queued['task_id']}",
        headers=_headers(worker),
    )
    assert pending_res.status_code == 200
    assert pending_res.json()["data"]["status"] == "PENDING"

    # Execute worker task logic with a mocked SpeechTranscriber
    class _MockTranscriber(SpeechTranscriber):
        def transcribe_file(
            self, audio_path: str | Path, *, language: str | None = None
        ) -> TranscriptionResult:
            _ = (audio_path, language)
            return TranscriptionResult(
                text="நான் பிளவுஸ் தைப்பேன்",
                language="ta",
                segments=[TranscriptionSegment(start=0.0, end=2.5, text="நான் பிளவுஸ் தைப்பேன்")],
                model_name="faster-whisper-tiny",
                model_version="faster-whisper",
            )

    task_out = run_transcription_task(
        queued["task_id"],
        db=db_session,
        storage=get_object_storage(),
        transcriber=_MockTranscriber(),
    )
    assert task_out["status"] == "COMPLETED"

    done_res = client.get(
        f"/api/v1/ai/tasks/{queued['task_id']}",
        headers=_headers(worker),
    )
    assert done_res.status_code == 200
    done_data = done_res.json()["data"]
    assert done_data["status"] == "COMPLETED"
    assert done_data["result"]["text"] == "நான் பிளவுஸ் தைப்பேன்"
    assert done_data["result"]["language"] == "ta"
    assert done_data["model_name"] == "faster-whisper-tiny"

    db_session.expire_all()
    saved_task = db_session.scalar(select(AITask).where(AITask.task_id == queued["task_id"]))
    assert saved_task is not None
    assert saved_task.status == "COMPLETED"
    assert AuditService(db_session).verify_chain().is_valid is True


def test_missing_ai_task_returns_404(client: TestClient, db_session: Session) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9100000020")
    res = client.get("/api/v1/ai/tasks/does-not-exist", headers=_headers(worker))
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "NOT_FOUND"


def test_extract_skills_requires_ai_consent_and_blocks_after_revoke(
    client: TestClient, db_session: Session
) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9100000030")
    taxonomy = load_taxonomy(settings.SKILL_TAXONOMY_PATH)
    fallback_extractor = HybridSBERTSkillExtractor(taxonomy, enable_sbert=False)
    client.app.dependency_overrides[get_extractor_dep] = lambda: fallback_extractor  # type: ignore[attr-defined]
    try:
        # 1. Blocked without AI consent (403 + CONSENT_REQUIRED + audit log)
        blocked_res = client.post(
            "/api/v1/ai/extract-skills",
            headers=_headers(worker),
            json={"text": "I stitch blouses and measure fabric."},
        )
        assert blocked_res.status_code == 403
        blocked_err = blocked_res.json()["error"]
        assert blocked_err["code"] == "CONSENT_REQUIRED"
        assert "AI" in blocked_err["message"]

        # 2. Grant AI consent -> allowed
        grant_res = client.post(
            "/api/v1/consents",
            headers=_headers(worker),
            json={"consent_type": "AI", "version": "1.0", "granted": True},
        )
        assert grant_res.status_code == 201

        allowed_res = client.post(
            "/api/v1/ai/extract-skills",
            headers=_headers(worker),
            json={"text": "I stitch blouses and measure fabric."},
        )
        assert allowed_res.status_code == 200

        # 3. Revoke AI consent -> blocked again
        revoke_res = client.post(
            "/api/v1/consents",
            headers=_headers(worker),
            json={"consent_type": "AI", "version": "1.0", "granted": False},
        )
        assert revoke_res.status_code == 201

        revoked_res = client.post(
            "/api/v1/ai/extract-skills",
            headers=_headers(worker),
            json={"text": "I stitch blouses and measure fabric."},
        )
        assert revoked_res.status_code == 403
        revoked_err = revoked_res.json()["error"]
        assert revoked_err["code"] == "CONSENT_REQUIRED"
        assert "AI" in revoked_err["message"]
    finally:
        client.app.dependency_overrides.pop(get_extractor_dep, None)  # type: ignore[attr-defined]

    db_session.expire_all()
    blocked_logs = list(
        db_session.scalars(
            select(AuditLog).where(
                AuditLog.actor_id == str(worker.id),
                AuditLog.action == "AI_CONSENT_BLOCKED",
            )
        ).all()
    )
    assert len(blocked_logs) == 2
    assert AuditService(db_session).verify_chain().is_valid is True


def test_transcribe_requires_ai_and_media_consents_and_blocks_after_revoke(
    client: TestClient, db_session: Session
) -> None:
    worker = _create_user(db_session, name="Lakshmi (ILLUSTRATIVE)", mobile="9100000031")
    wav_bytes = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"

    # 1. Missing both AI and MEDIA consents -> 403
    no_consent_res = client.post(
        "/api/v1/ai/transcribe",
        headers=_headers(worker),
        files={"file": ("voice.wav", wav_bytes, "audio/wav")},
    )
    assert no_consent_res.status_code == 403
    err1 = no_consent_res.json()["error"]
    assert err1["code"] == "CONSENT_REQUIRED"
    assert "AI" in err1["message"]
    assert "MEDIA" in err1["message"]

    # 2. Only AI granted (missing MEDIA) -> still 403 mentioning MEDIA
    assert (
        client.post(
            "/api/v1/consents",
            headers=_headers(worker),
            json={"consent_type": "AI", "version": "1.0", "granted": True},
        ).status_code
        == 201
    )
    only_ai_res = client.post(
        "/api/v1/ai/transcribe",
        headers=_headers(worker),
        files={"file": ("voice.wav", wav_bytes, "audio/wav")},
    )
    assert only_ai_res.status_code == 403
    err2 = only_ai_res.json()["error"]
    assert err2["code"] == "CONSENT_REQUIRED"
    assert "MEDIA" in err2["message"]

    # 3. Grant MEDIA too -> allowed (202)
    assert (
        client.post(
            "/api/v1/consents",
            headers=_headers(worker),
            json={"consent_type": "MEDIA", "version": "1.0", "granted": True},
        ).status_code
        == 201
    )
    with patch("app.modules.ai.service.celery_app.send_task"):
        allowed_res = client.post(
            "/api/v1/ai/transcribe",
            headers=_headers(worker),
            data={"language": "ta"},
            files={"file": ("voice.wav", wav_bytes, "audio/wav")},
        )
    assert allowed_res.status_code == 202

    # 4. Revoke MEDIA -> blocked again (403)
    assert (
        client.post(
            "/api/v1/consents",
            headers=_headers(worker),
            json={"consent_type": "MEDIA", "version": "1.0", "granted": False},
        ).status_code
        == 201
    )
    revoked_res = client.post(
        "/api/v1/ai/transcribe",
        headers=_headers(worker),
        files={"file": ("voice.wav", wav_bytes, "audio/wav")},
    )
    assert revoked_res.status_code == 403
    err3 = revoked_res.json()["error"]
    assert err3["code"] == "CONSENT_REQUIRED"
    assert "MEDIA" in err3["message"]

    db_session.expire_all()
    blocked_logs = list(
        db_session.scalars(
            select(AuditLog).where(
                AuditLog.actor_id == str(worker.id),
                AuditLog.action == "AI_CONSENT_BLOCKED",
            )
        ).all()
    )
    assert len(blocked_logs) == 3
    assert AuditService(db_session).verify_chain().is_valid is True

