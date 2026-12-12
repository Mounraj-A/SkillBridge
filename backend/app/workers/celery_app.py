import os

from celery import Celery

from app.core.config import settings

_default_include = [
    "app.workers.ai_tasks",
    "app.workers.media_tasks",
    "app.workers.report_tasks",
    "app.workers.notify_tasks",
]
_env_include = os.getenv("CELERY_WORKER_INCLUDE", "").strip()
_include_modules = (
    [m.strip() for m in _env_include.split(",") if m.strip()]
    if _env_include
    else _default_include
)

celery_app = Celery(
    "skillbridge",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=_include_modules,
)

celery_app.conf.update(
    task_default_queue="default",
    task_routes={
        "ai.*": {"queue": "ai"},
        "media.*": {"queue": "media"},
        "reports.*": {"queue": "reports"},
        "notify.*": {"queue": "notify"},
    },
    broker_transport_options={
        "visibility_timeout": settings.CELERY_BROKER_VISIBILITY_TIMEOUT_SECONDS,
    },
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    beat_schedule={
        "cleanup-expired-evidence-uploads": {
            "task": "media.cleanup_expired_upload_sessions",
            "schedule": 900.0,
        },
        "sweep-stuck-processing-evidence": {
            "task": "media.sweep_stuck_processing_evidence",
            "schedule": 120.0,
        },
    },
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
)
