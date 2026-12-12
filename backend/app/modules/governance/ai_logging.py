"""Non-blocking AI/rule invocation telemetry & monitoring registry helper (P25)."""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any, Literal, cast

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.ai.gap_detection.engine import GAP_ENGINE_VERSION
from app.ai.recommendation.engine import RECOMMENDATION_ENGINE_VERSION
from app.ai.scoring_support.rules import SCORING_SUPPORT_ENGINE_VERSION
from app.core.config import settings
from app.core.engine_versions import CONSISTENCY_ENGINE_VERSION
from app.core.exceptions import ForbiddenError
from app.core.rate_limit import get_redis_client
from app.db.session import engine as default_engine
from app.modules.governance.models import (
    AIModelRegistry,
    AIRequestDailyRollup,
    AIRequestLog,
)

logger = logging.getLogger("skillbridge.governance.ai_telemetry")

AIOutcome = Literal["OK", "ERROR", "TIMEOUT", "CONSENT_BLOCKED"]

# Keep component -> registry metadata mapping deterministic and free of PII.
COMPONENT_SPECS: dict[str, dict[str, str]] = {
    "skill_extraction": {
        "name": "skill-extraction",
        "kind": "OTHER",
        "version": "1.0.0",
        "description": "Multilingual keyword & heuristic skill extraction provider",
    },
    "qualification_matching": {
        "name": "qualification-matching",
        "kind": "EMBEDDING",
        "version": "1.0.0",
        "description": (
            f"NOS embedding & keyword qualification matching engine ({settings.SBERT_MODEL_NAME})"
        ),
    },
    "speech_transcription": {
        "name": "speech-transcription",
        "kind": "SPEECH",
        "version": settings.WHISPER_MODEL_SIZE,
        "description": "Offline Whisper speech-to-text transcription worker",
    },
    "media_quality": {
        "name": "media-quality",
        "kind": "VIDEO_QA",
        "version": "1.0.0",
        "description": "FFprobe media inspection & derivative QA pipeline",
    },
    "scoring_support": {
        "name": "scoring-support",
        "kind": "RULE_ENGINE",
        "version": SCORING_SUPPORT_ENGINE_VERSION,
        "description": "Rule-based advisory scoring support checks",
    },
    "skill_gap": {
        "name": "skill-gap",
        "kind": "RULE_ENGINE",
        "version": GAP_ENGINE_VERSION,
        "description": "Deterministic rule-based skill-gap detector",
    },
    "training_recommender": {
        "name": "training-recommender",
        "kind": "RULE_ENGINE",
        "version": RECOMMENDATION_ENGINE_VERSION,
        "description": "Deterministic training recommendation engine",
    },
    "assessor_consistency": {
        "name": "assessor-consistency",
        "kind": "RULE_ENGINE",
        "version": CONSISTENCY_ENGINE_VERSION,
        "description": "Inter-rater consistency & agreement statistics engine",
    },
}

_LOCAL_CAP_LOCK = threading.Lock()
_LOCAL_CAP_COUNTERS: dict[int, int] = {}


def _config_hash(name: str, kind: str, version: str) -> str:
    return hashlib.sha256(f"{name}|{kind}|{version}".encode()).hexdigest()


def seed_ai_model_registry(db: Session) -> list[AIModelRegistry]:
    """Idempotently ensure all current AI/rule components exist in ai_model_registry."""
    existing = {
        (row.name, row.kind, row.version): row
        for row in db.scalars(select(AIModelRegistry)).all()
    }
    created: list[AIModelRegistry] = []
    for spec in COMPONENT_SPECS.values():
        key = (spec["name"], spec["kind"], spec["version"])
        if key in existing:
            continue
        row = AIModelRegistry(
            name=spec["name"],
            kind=spec["kind"],
            version=spec["version"],
            description=spec["description"],
            status="ACTIVE",
            config_hash=_config_hash(*key),
        )
        db.add(row)
        created.append(row)
    if created:
        db.flush()
    return list(db.scalars(select(AIModelRegistry).order_by(AIModelRegistry.id.asc())).all())


def _within_raw_log_volume_cap() -> bool:
    """Protect ai_request_log against flood spikes using per-minute cap."""
    cap = max(1, int(settings.AI_LOG_VOLUME_CAP_PER_MINUTE))
    minute_bucket = int(time.time() // 60)
    try:
        redis = get_redis_client()
        redis_key = f"ai_log_vol:{minute_bucket}"
        count = int(cast(Any, redis.incr(redis_key)))
        if count == 1:
            redis.expire(redis_key, 90)
        return count <= cap
    except Exception:
        with _LOCAL_CAP_LOCK:
            # Prune expired buckets cleanly.
            for k in list(_LOCAL_CAP_COUNTERS.keys()):
                if k < minute_bucket - 1:
                    del _LOCAL_CAP_COUNTERS[k]
            cur = _LOCAL_CAP_COUNTERS.get(minute_bucket, 0) + 1
            _LOCAL_CAP_COUNTERS[minute_bucket] = cur
            return cur <= cap


def record_ai_invocation(
    *,
    component: str,
    outcome: AIOutcome,
    latency_ms: float,
    bind: Engine | None = None,
    model_name: str | None = None,
    created_at: datetime | None = None,
) -> None:
    """
    Write one privacy-free AI telemetry record on a separate connection.
    Never stores inputs, outputs, prompts, or user IDs.
    Swallows any logging error so monitoring never breaks product flows.
    """
    target_engine = bind or default_engine
    now = created_at or datetime.now(UTC)
    bucket_date: date = now.date()
    safe_latency = max(0.0, round(float(latency_ms), 3))
    spec = COMPONENT_SPECS.get(component)
    resolved_name = model_name or (spec["name"] if spec else component)

    try:
        write_raw = _within_raw_log_volume_cap()
        with Session(bind=target_engine, future=True) as telemetry_db:
            model_id = telemetry_db.scalar(
                select(AIModelRegistry.id)
                .where(AIModelRegistry.name == resolved_name)
                .order_by(AIModelRegistry.id.desc())
                .limit(1)
            )
            if write_raw:
                telemetry_db.add(
                    AIRequestLog(
                        component=component[:64],
                        model_id=model_id,
                        outcome=outcome,
                        latency_ms=safe_latency,
                        created_at=now,
                    )
                )

            model_key = str(model_id) if model_id is not None else "none"
            rollup_stmt = select(AIRequestDailyRollup).where(
                AIRequestDailyRollup.bucket_date == bucket_date,
                AIRequestDailyRollup.component == component[:64],
                AIRequestDailyRollup.model_key == model_key,
                AIRequestDailyRollup.outcome == outcome,
            )

            rollup = telemetry_db.scalar(rollup_stmt.with_for_update())
            if rollup is None:
                telemetry_db.add(
                    AIRequestDailyRollup(
                        bucket_date=bucket_date,
                        component=component[:64],
                        model_id=model_id,
                        model_key=model_key,
                        outcome=outcome,
                        request_count=1,
                        total_latency_ms=safe_latency,
                        max_latency_ms=safe_latency,
                        updated_at=now,
                    )
                )
            else:
                rollup.request_count += 1
                rollup.total_latency_ms = round(rollup.total_latency_ms + safe_latency, 3)
                if safe_latency > rollup.max_latency_ms:
                    rollup.max_latency_ms = safe_latency
                rollup.updated_at = now

            telemetry_db.commit()
    except Exception:
        logger.debug("Non-blocking AI telemetry write skipped for component=%s", component)


def _bind_from_db(db: Any) -> Engine | None:
    if db is None:
        return None
    try:
        bind = db.get_bind()
        return bind if isinstance(bind, Engine) else getattr(bind, "engine", None)
    except Exception:
        return None


@contextmanager
def track_ai_call(
    component: str,
    *,
    db: Session | None = None,
    bind: Engine | None = None,
    model_name: str | None = None,
) -> Generator[None, None, None]:
    """Time an AI/rule invocation and write non-blocking outcome telemetry."""
    start = time.perf_counter()
    outcome: AIOutcome = "OK"
    try:
        yield
    except TimeoutError:
        outcome = "TIMEOUT"
        raise
    except Exception as exc:
        cls_name = type(exc).__name__.lower()
        msg = (getattr(exc, "message", "") or str(exc)).lower()
        code = (getattr(exc, "code", "") or "").lower()
        if "timeout" in cls_name:
            outcome = "TIMEOUT"
        elif (
            isinstance(exc, ForbiddenError)
            or "consent" in cls_name
            or "consent" in code
            or ("consent" in msg and "require" in msg)
        ):
            outcome = "CONSENT_BLOCKED"
        else:
            outcome = "ERROR"
        raise
    finally:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        target_bind = bind or _bind_from_db(db)
        record_ai_invocation(
            component=component,
            outcome=outcome,
            latency_ms=elapsed_ms,
            bind=target_bind,
            model_name=model_name,
        )
