import hashlib
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.ai.skill_extraction.base import SkillExtractionProvider
from app.ai.skill_extraction.registry import (
    build_extractor_for_taxonomy,
    resolve_taxonomy_for_trade,
)
from app.ai.skill_extraction.sbert_extractor import HybridSBERTSkillExtractor
from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    ConsentRequiredError,
    ForbiddenError,
    NotFoundError,
)
from app.core.file_validation import validate_audio_upload
from app.core.storage import ObjectStorage
from app.modules.ai.models import AIExtractionResult, AITask
from app.modules.ai.repository import AIRepository
from app.modules.ai.schemas import (
    AITaskRead,
    ExtractedSkillItem,
    ExtractSkillsRequest,
    ExtractSkillsResponse,
    TranscribeEnqueueResponse,
)
from app.modules.audit.service import AuditService
from app.modules.governance.ai_logging import track_ai_call
from app.modules.workers.models import WorkerSkill
from app.modules.workers.repository import WorkerRepository
from app.modules.workers.service import RequestContext
from app.workers.celery_app import celery_app

TaskDispatcher = Callable[[str], None]


def default_transcription_dispatcher(task_id: str) -> None:
    """Enqueue audio transcription onto the Celery 'ai' queue."""
    celery_app.send_task("ai.transcribe_audio", args=[task_id], queue="ai")


class AIService:
    """Service orchestrating advisory skill extraction and async speech transcription."""

    def __init__(
        self,
        db: Session,
        *,
        extractor: SkillExtractionProvider | None = None,
        storage: ObjectStorage | None = None,
        dispatcher: TaskDispatcher = default_transcription_dispatcher,
    ) -> None:
        self.db = db
        self.repo = AIRepository(db)
        self.worker_repo = WorkerRepository(db)
        self.audit = AuditService(db)
        self.extractor = extractor
        self.storage = storage
        self.dispatcher = dispatcher

    def _require_consents(
        self,
        ctx: RequestContext,
        *,
        required_types: tuple[str, ...],
        operation: str,
    ) -> None:
        """Verify latest consent state per type and audit-log blocked attempts."""
        missing = [
            consent_type
            for consent_type in required_types
            if not self.worker_repo.has_active_consent(ctx.user.id, consent_type)
        ]
        if not missing:
            return

        missing_label = ", ".join(missing)
        self.audit.log(
            actor_id=ctx.user.id,
            action="AI_CONSENT_BLOCKED",
            entity="consent",
            entity_id=None,
            old=None,
            new={
                "operation": operation,
                "required_consents": list(required_types),
                "missing_consents": missing,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        raise ConsentRequiredError(
            message=f"Active consent required for {operation}: {missing_label}",
            details={"missing_consents": missing},
        )

    def extract_skills(
        self, ctx: RequestContext, payload: ExtractSkillsRequest
    ) -> ExtractSkillsResponse:
        worker_profile = (
            self.worker_repo.get_profile_by_user_id(ctx.user.id)
            if ctx.user.role == "WORKER"
            else None
        )
        requested_trade = payload.trade or (
            worker_profile.trade if worker_profile is not None else None
        )
        taxonomy_res = resolve_taxonomy_for_trade(self.db, trade=requested_trade)

        with track_ai_call("skill_extraction", db=self.db):
            self._require_consents(ctx, required_types=("AI",), operation="skill_extraction")
            if self.extractor is None:
                raise RuntimeError("SkillExtractionProvider is not configured")

            active_extractor = self.extractor
            if (taxonomy_res.from_db or taxonomy_res.resolved_trade != "tailoring") and isinstance(
                self.extractor, HybridSBERTSkillExtractor
            ):
                active_extractor = build_extractor_for_taxonomy(
                    taxonomy_res.skills,
                    enable_sbert=self.extractor.enable_sbert,
                )

            output = active_extractor.extract(payload.text, language=payload.language)
        text_hash = hashlib.sha256(payload.text.encode("utf-8")).hexdigest()[:16]
        input_ref = payload.input_reference or f"text:sha256:{text_hash}"

        worker_id: int | None = None
        if ctx.user.role == "WORKER":
            profile = worker_profile
            if profile is None:
                profile = self.worker_repo.create_profile(
                    user_id=ctx.user.id,
                    preferred_language=ctx.user.language,
                )
            worker_id = profile.id

            # Propose AI-extracted skills with status DECLARED (never CONFIRMED or VERIFIED).
            for skill in output.skills:
                existing = self.worker_repo.get_skill_by_name(profile.id, skill.name)
                if existing is None:
                    self.worker_repo.add_skill(
                        WorkerSkill(
                            worker_id=profile.id,
                            skill_name=skill.name,
                            source="AI",
                            confidence=skill.confidence,
                            status="DECLARED",
                        )
                    )
                elif existing.status == "DECLARED":
                    existing.source = "AI"
                    existing.confidence = skill.confidence

        serialized_skills: list[dict[str, Any]] = [
            {
                "name": s.name,
                "confidence": s.confidence,
                "source_span": s.source_span,
                "matched_via": s.matched_via,
            }
            for s in output.skills
        ]

        record = AIExtractionResult(
            user_id=ctx.user.id,
            worker_id=worker_id,
            input_text=payload.text,
            detected_language=output.detected_language,
            extracted_skills=serialized_skills,
            model_name=output.model_name,
            model_version=output.model_version,
            used_fallback=output.used_fallback,
            input_reference=input_ref,
        )
        self.repo.add_extraction_result(record)
        self.audit.log(
            actor_id=ctx.user.id,
            action="AI_SKILLS_EXTRACTED",
            entity="ai_extraction_result",
            entity_id=record.id,
            old=None,
            new={
                "detected_language": record.detected_language,
                "model_name": record.model_name,
                "model_version": record.model_version,
                "used_fallback": record.used_fallback,
                "skill_count": len(output.skills),
                "resolved_trade": taxonomy_res.resolved_trade,
                "taxonomy_version": taxonomy_res.taxonomy_version,
                "taxonomy_fallback_used": taxonomy_res.fallback_used,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(record)

        return ExtractSkillsResponse(
            extraction_id=record.id,
            detected_language=record.detected_language,
            model_name=record.model_name,
            model_version=record.model_version,
            used_fallback=record.used_fallback,
            input_reference=record.input_reference,
            skills=[
                ExtractedSkillItem(
                    name=s.name,
                    confidence=s.confidence,
                    source_span=s.source_span,
                )
                for s in output.skills
            ],
            created_at=record.created_at,
            resolved_trade=taxonomy_res.resolved_trade,
            taxonomy_version=taxonomy_res.taxonomy_version,
            taxonomy_fallback_used=taxonomy_res.fallback_used,
        )

    def enqueue_transcription(
        self,
        ctx: RequestContext,
        *,
        filename: str | None,
        declared_content_type: str | None,
        content: bytes,
        language: str | None = None,
    ) -> TranscribeEnqueueResponse:
        self._require_consents(
            ctx,
            required_types=("AI", "MEDIA"),
            operation="audio_transcription",
        )
        if language is not None and language not in {"en", "ta", "auto"}:
            raise BadRequestError("Unsupported language hint. Allowed: en, ta, auto.")
        if self.storage is None:
            raise RuntimeError("ObjectStorage is not configured")

        validated = validate_audio_upload(
            filename=filename,
            declared_content_type=declared_content_type,
            content=content,
            max_size_bytes=settings.MAX_AUDIO_SIZE_BYTES,
        )

        storage_key = self.storage.upload_bytes(
            prefix=f"audio/transcribe/{ctx.user.id}",
            extension=validated.extension,
            content=content,
            content_type=validated.mime_type,
        )

        task_id = uuid.uuid4().hex
        task = AITask(
            task_id=task_id,
            user_id=ctx.user.id,
            task_type="SPEECH_TRANSCRIBE",
            status="PENDING",
            language_hint=None if language == "auto" else language,
            storage_key=storage_key,
        )
        self.repo.add_task(task)
        self.audit.log(
            actor_id=ctx.user.id,
            action="AI_TRANSCRIPTION_QUEUED",
            entity="ai_task",
            entity_id=task.task_id,
            old=None,
            new={"task_type": task.task_type, "storage_key": storage_key},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        self.dispatcher(task.task_id)
        return TranscribeEnqueueResponse(task_id=task.task_id, status=task.status)

    def get_task_status(self, ctx: RequestContext, task_id: str) -> AITaskRead:
        task = self.repo.get_task_by_id(task_id)
        if task is None:
            raise NotFoundError("AI task not found")
        if task.user_id != ctx.user.id and ctx.user.role != "ADMIN":
            raise ForbiddenError("You do not have access to this AI task")
        return AITaskRead.model_validate(task)
