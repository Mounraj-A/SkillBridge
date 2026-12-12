import logging
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.ai.embeddings import (
    encode_normalized_texts,
    format_criterion_embedding_text,
)
from app.ai.speech.transcriber import SpeechTranscriber
from app.core.config import settings
from app.core.storage import ObjectStorage, get_object_storage
from app.db.session import SessionLocal
from app.modules.ai.repository import AIRepository
from app.modules.audit.service import AuditService
from app.modules.governance.ai_logging import track_ai_call
from app.modules.qualifications.repository import QualificationRepository
from app.workers.celery_app import celery_app

logger = logging.getLogger("skillbridge.workers.ai_tasks")


def run_transcription_task(
    task_id: str,
    *,
    db: Session | None = None,
    storage: ObjectStorage | None = None,
    transcriber: SpeechTranscriber | None = None,
) -> dict[str, Any]:
    """Execute a speech transcription task and persist status/result to ai_tasks."""
    owns_session = db is None
    session = db or SessionLocal()
    active_storage = storage or get_object_storage()
    active_transcriber = transcriber or SpeechTranscriber()

    try:
        repo = AIRepository(session)
        audit = AuditService(session)
        task = repo.get_task_by_id(task_id)
        if task is None:
            raise ValueError(f"AITask {task_id} not found")
        if not task.storage_key:
            raise ValueError(f"AITask {task_id} missing storage_key")

        task.status = "PROCESSING"
        task.updated_at = datetime.now(UTC)
        session.commit()

        audio_bytes = active_storage.download_bytes(task.storage_key)
        suffix = Path(task.storage_key).suffix or ".wav"

        with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
            tmp.write(audio_bytes)
            tmp.flush()
            with track_ai_call("speech_transcription", db=session):
                transcription = active_transcriber.transcribe_file(
                    tmp.name,
                    language=task.language_hint,
                )

        task.status = "COMPLETED"
        task.model_name = transcription.model_name
        task.model_version = transcription.model_version
        task.result = {
            "text": transcription.text,
            "language": transcription.language,
            "segments": [
                {"start": s.start, "end": s.end, "text": s.text}
                for s in transcription.segments
            ],
        }
        task.updated_at = datetime.now(UTC)
        audit.log(
            actor_id=task.user_id,
            action="AI_TRANSCRIPTION_COMPLETED",
            entity="ai_task",
            entity_id=task.task_id,
            old={"status": "PROCESSING"},
            new={"status": "COMPLETED", "language": transcription.language},
        )
        session.commit()
        return {"task_id": task.task_id, "status": task.status}
    except Exception as exc:
        logger.exception("Speech transcription task failed", exc_info=exc)
        session.rollback()
        task = AIRepository(session).get_task_by_id(task_id)
        if task is not None:
            task.status = "FAILED"
            task.error_message = str(exc)
            task.updated_at = datetime.now(UTC)
            AuditService(session).log(
                actor_id=task.user_id,
                action="AI_TRANSCRIPTION_FAILED",
                entity="ai_task",
                entity_id=task.task_id,
                old={"status": "PROCESSING"},
                new={"status": "FAILED", "error": str(exc)},
            )
            session.commit()
        return {"task_id": task_id, "status": "FAILED"}
    finally:
        if owns_session:
            session.close()


@celery_app.task(name="ai.transcribe_audio")
def transcribe_audio(task_id: str) -> dict[str, Any]:
    """Celery entrypoint for asynchronous faster-whisper transcription."""
    return run_transcription_task(task_id)


def run_qualification_embeddings_task(
    version_id: int,
    *,
    force: bool = False,
    db: Session | None = None,
    embedder: Callable[[list[str]], list[list[float]]] | None = None,
) -> dict[str, Any]:
    """
    Idempotently compute 384-d Sentence-BERT embeddings for every criterion in a version.

    Text embedded per criterion is '<nos.title>: <criterion.description>'.
    """
    owns_session = db is None
    session = db or SessionLocal()
    active_embedder = embedder or encode_normalized_texts
    target_model = settings.SBERT_MODEL_NAME

    try:
        repo = QualificationRepository(session)
        audit = AuditService(session)
        version = repo.get_version(version_id)
        if version is None:
            raise ValueError(f"QualificationVersion {version_id} not found")

        pairs = [
            (nos, criterion)
            for nos in version.nos_items
            for criterion in nos.criteria
        ]
        if (
            not force
            and version.embedding_status == "DONE"
            and version.embedding_model == target_model
            and all(criterion.embedding is not None for _, criterion in pairs)
        ):
            return {
                "version_id": version_id,
                "embedding_status": "DONE",
                "embedding_model": version.embedding_model,
                "skipped": True,
            }

        texts = [
            format_criterion_embedding_text(nos.title, criterion.description)
            for nos, criterion in pairs
        ]
        vectors = active_embedder(texts)
        if len(vectors) != len(pairs):
            raise ValueError(
                f"Embedder returned {len(vectors)} vectors for {len(pairs)} criteria"
            )

        for (_, criterion), vector in zip(pairs, vectors, strict=True):
            criterion.embedding = vector

        now = datetime.now(UTC)
        old_status = version.embedding_status
        version.embedding_status = "DONE"
        version.embedding_model = target_model
        version.embedding_error = None
        version.updated_at = now
        audit.log(
            actor_id=None,
            action="QUALIFICATION_EMBEDDINGS_COMPUTED",
            entity="qualification_version",
            entity_id=version.id,
            old={"embedding_status": old_status},
            new={
                "embedding_status": "DONE",
                "embedding_model": target_model,
                "criteria_count": len(pairs),
            },
        )
        session.commit()
        return {
            "version_id": version.id,
            "embedding_status": "DONE",
            "embedding_model": target_model,
            "criteria_count": len(pairs),
            "skipped": False,
        }
    except Exception as exc:
        logger.exception("Qualification embeddings computation failed", exc_info=exc)
        session.rollback()
        version = QualificationRepository(session).get_version(version_id)
        if version is not None:
            version.embedding_status = "FAILED"
            version.embedding_model = target_model
            version.embedding_error = str(exc)
            version.updated_at = datetime.now(UTC)
            AuditService(session).log(
                actor_id=None,
                action="QUALIFICATION_EMBEDDINGS_FAILED",
                entity="qualification_version",
                entity_id=version.id,
                old=None,
                new={
                    "embedding_status": "FAILED",
                    "embedding_model": target_model,
                    "error": str(exc),
                },
            )
            session.commit()
        return {
            "version_id": version_id,
            "embedding_status": "FAILED",
            "error": str(exc),
        }
    finally:
        if owns_session:
            session.close()


@celery_app.task(name="ai.compute_qualification_embeddings")
def compute_qualification_embeddings(
    version_id: int, force: bool = False
) -> dict[str, Any]:
    """Celery entrypoint for computing 384-d criterion embeddings on queue 'ai'."""
    return run_qualification_embeddings_task(version_id, force=force)
