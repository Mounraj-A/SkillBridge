import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"
_BACKEND_ENV = Path(__file__).resolve().parents[2] / ".env"


def _default_taxonomy_path() -> str:
    app_data = Path(__file__).resolve().parents[2] / "data" / "skills_tailoring.json"
    if app_data.exists():
        return str(app_data)
    repo_data = Path(__file__).resolve().parents[3] / "data" / "skills_tailoring.json"
    if repo_data.exists():
        return str(repo_data)
    return str(app_data)


class Settings(BaseSettings):
    """Application configuration loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=[str(_ROOT_ENV), str(_BACKEND_ENV), ".env"],
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "SkillBridge AI API"
    ENVIRONMENT: str = "development"
    API_V1_PREFIX: str = "/api/v1"
    LOG_LEVEL: str = "INFO"

    DATABASE_URL: str = "postgresql+psycopg://skillbridge:change_me@localhost:5433/skillbridge"
    REDIS_URL: str = "redis://localhost:6379/0"

    MINIO_ENDPOINT: str = "http://localhost:9000"
    MINIO_PUBLIC_ENDPOINT: str = ""
    MINIO_ROOT_USER: str = "change_me_minio_user"
    MINIO_ROOT_PASSWORD: str = "change_me_minio_password"
    MINIO_BUCKET: str = "skillbridge-evidence"
    DOCUMENT_URL_EXPIRY_SECONDS: int = 180
    MAX_DOCUMENT_SIZE_BYTES: int = 20 * 1024 * 1024  # 20 MB per spec Section 10.1
    MAX_AUDIO_SIZE_BYTES: int = 50 * 1024 * 1024  # 50 MB per spec Section 10.1
    MAX_VIDEO_SIZE_BYTES: int = 500 * 1024 * 1024  # 500 MB per spec Section 10.1
    MAX_PHOTO_SIZE_BYTES: int = 15 * 1024 * 1024  # 15 MB per spec Section 10.1

    EVIDENCE_MIN_CHUNK_BYTES: int = 256 * 1024  # 256 KB
    EVIDENCE_MAX_CHUNK_BYTES: int = 8 * 1024 * 1024  # 8 MB
    EVIDENCE_MAX_TOTAL_PARTS: int = 2048  # Allows 500 MB at 256 KB chunk size
    EVIDENCE_MAX_ITEMS_PER_ASSIGNMENT: int = 100
    EVIDENCE_MAX_TOTAL_BYTES_PER_ASSIGNMENT: int = 2 * 1024 * 1024 * 1024  # 2 GB
    EVIDENCE_UPLOAD_SESSION_TTL_SECONDS: int = 24 * 3600
    EVIDENCE_STREAM_URL_EXPIRY_SECONDS: int = 180
    EVIDENCE_PART_RATE_LIMIT_PER_MINUTE: int = 120
    EVIDENCE_STREAM_URL_RATE_LIMIT_PER_MINUTE: int = 240
    EVIDENCE_LIST_RATE_LIMIT_PER_MINUTE: int = 240
    EVIDENCE_VERIFICATION_COMMENT_MAX_LENGTH: int = 1000
    EVIDENCE_SEGMENT_MAX_PER_EVIDENCE: int = 50
    EVIDENCE_SEGMENT_LABEL_MAX_LENGTH: int = 120
    EVIDENCE_COMMENT_MAX_LENGTH: int = 1000
    EVIDENCE_COMMENT_MAX_PER_EVIDENCE: int = 100
    EVIDENCE_RETENTION_MIN_DAYS: int = 30
    EVIDENCE_RETENTION_MAX_DAYS: int = 3650
    EVIDENCE_MAX_FUTURE_SKEW_SECONDS: int = 300
    EVIDENCE_STAGING_PREFIX: str = "staging/"
    EVIDENCE_STAGING_LIFECYCLE_DAYS: int = 2
    EVIDENCE_QUARANTINE_PREFIX: str = "quarantine/"
    EVIDENCE_QUARANTINE_RETENTION_DAYS: int = 30

    # P14 Media processing, ClamAV, FFmpeg/Pillow limits, and SSE settings
    CLAMAV_HOST: str = "clamd"
    CLAMAV_PORT: int = 3310
    CLAMAV_TIMEOUT_SECONDS: int = 120
    CLAMAV_DEV_ALLOW_SKIP: bool = False

    CELERY_MEDIA_CONCURRENCY: int = 1
    MEDIA_TASK_SOFT_TIME_LIMIT_SECONDS: int = 900
    MEDIA_TASK_TIME_LIMIT_SECONDS: int = 1020
    CELERY_BROKER_VISIBILITY_TIMEOUT_SECONDS: int = 1800
    MEDIA_STUCK_THRESHOLD_SECONDS: int = 1200  # Strictly > MEDIA_TASK_TIME_LIMIT_SECONDS
    MEDIA_UPLOADED_LOST_ENQUEUE_SECONDS: int = 180
    MEDIA_MAX_PROCESSING_ATTEMPTS: int = 3

    FFMPEG_THREADS: int = 2
    FFMPEG_PROBESIZE_BYTES: int = 5 * 1024 * 1024
    FFMPEG_ANALYZEDURATION_US: int = 5_000_000
    FFPROBE_TIMEOUT_SECONDS: int = 20
    FFPROBE_PACKET_DURATION_TIMEOUT_SECONDS: int = 30
    FFMPEG_NULL_DECODE_TIMEOUT_SECONDS: int = 45
    FFMPEG_BASE_TIMEOUT_SECONDS: int = 30
    FFMPEG_TIMEOUT_PER_SEC_VIDEO: float = 2.0
    FFMPEG_MAX_TIMEOUT_SECONDS: int = 600
    MEDIA_MAX_DURATION_SEC: int = 900
    MEDIA_DURATION_MISMATCH_ABS_SECONDS: float = 10.0
    MEDIA_MAX_VIDEO_WIDTH: int = 3840
    MEDIA_MAX_VIDEO_HEIGHT: int = 2160
    MEDIA_MAX_VIDEO_FPS: float = 120.0
    MEDIA_MAX_OUTPUT_SIZE_BYTES: int = 500 * 1024 * 1024
    MEDIA_MIN_FREE_DISK_BYTES: int = 256 * 1024 * 1024

    EVIDENCE_WATERMARK_ENABLED: bool = False
    EVIDENCE_WATERMARK_FONT_PATH: str = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

    # P17 AI-assisted scoring support settings
    SCORING_ANALYZE_RATE_LIMIT_PER_MINUTE: int = 30
    SCORING_PATTERN_MIN_CRITERIA: int = 4
    SCORING_PATTERN_MIN_INTERVAL_SEC: int = 5
    SCORING_FLAG_REASON_MAX_LENGTH: int = 500
    SCORING_SUPPORT_ENGINE_VERSION: str = "p17-rules-v1"

    # P18 rule-based skill-gap detection settings
    SKILL_GAP_ANALYZE_RATE_LIMIT_PER_MINUTE: int = 30

    # P19 training catalogue and recommendation settings
    TRAINING_PLAN_GENERATE_RATE_LIMIT_PER_MINUTE: int = 30
    TRAINING_MAX_ALTERNATIVES_PER_GAP: int = 3

    # P19b training enrolment, progress & proof settings
    TRAINING_MAX_PROOFS_PER_ENROLMENT: int = 5
    TRAINING_PROGRESS_RATE_LIMIT_PER_MINUTE: int = 30
    TRAINING_PROOF_URL_RATE_LIMIT_PER_MINUTE: int = 60

    # P20 assessor consistency analysis & research quality settings
    QUALITY_MAX_REVIEWERS_PER_ASSESSMENT: int = 3
    QUALITY_MIN_ASSESSOR_ITEMS: int = 30
    QUALITY_MIN_SAMPLE_ITEMS: int = 10
    QUALITY_MIN_ASSESSMENTS_PER_CONDITION: int = 10
    QUALITY_PREVALENCE_THRESHOLD: float = 0.85
    QUALITY_BOOTSTRAP_RESAMPLES: int = 1000
    QUALITY_BOOTSTRAP_SEED: int = 42
    QUALITY_BOOTSTRAP_TIMEOUT_SECONDS: float = 10.0
    QUALITY_DISPUTE_NUMERIC_TOLERANCE: float = 0.5
    QUALITY_ANALYZE_RATE_LIMIT_PER_MINUTE: int = 15
    QUALITY_EVIDENCE_URL_RATE_LIMIT_PER_MINUTE: int = 120

    # P21 offline package & PWA settings
    OFFLINE_PACKAGE_TTL_DAYS: int = 7
    OFFLINE_PACKAGE_RATE_LIMIT_PER_MINUTE: int = 30

    # P22 offline sync & conflict handling settings
    SYNC_PUSH_RATE_LIMIT_PER_MINUTE: int = 30
    SYNC_PULL_RATE_LIMIT_PER_MINUTE: int = 60
    SYNC_MAX_BATCH_OPS: int = 200
    SYNC_MAX_BATCH_PAYLOAD_BYTES: int = 1024 * 1024
    SYNC_MAX_FUTURE_SKEW_SECONDS: int = 300
    SYNC_CONFLICT_RETENTION_DAYS: int = 180

    # P23 Reports & official approval workflow settings
    REPORTS_GENERATE_RATE_LIMIT_PER_MINUTE: int = 30
    REPORTS_DOWNLOAD_RATE_LIMIT_PER_MINUTE: int = 60
    REPORT_VERIFY_RATE_LIMIT_PER_MINUTE: int = 30
    REPORT_VERIFY_TOKEN_EXPIRE_DAYS: int = 1825
    REPORT_DOWNLOAD_URL_TTL_SECONDS: int = 180
    REPORT_PUBLIC_VERIFY_BASE_URL: str = "http://localhost:5188/verify"
    REPORT_TEMPLATE_VERSION: str = "p23-report-v1"
    REPORT_ENGINE_VERSION: str = "p23-pdf-v1"
    REPORT_MAX_CRITERIA: int = 300
    REPORT_MAX_OBSERVATIONS: int = 200
    REPORT_OBSERVATION_TEXT_MAX_LENGTH: int = 1000
    REPORT_WORKER_COMMENT_MAX_LENGTH: int = 500
    REPORT_INTERNAL_COMMENT_MAX_LENGTH: int = 2000
    REPORT_TASK_SOFT_TIME_LIMIT_SECONDS: int = 60
    REPORT_TASK_TIME_LIMIT_SECONDS: int = 90
    REPORT_COI_EXCLUDED_ROLES: str = (
        "ASSESSOR,EVIDENCE_VERIFIER,CONSISTENCY_REVIEWER,TRAINING_REVIEWER"
    )
    TRUSTED_PROXY_IPS: str = ""

    # P24: Notifications, channel verification, quiet hours, delivery retries, appeals
    NOTIFY_PROVIDER: str = "dev"
    NOTIFY_SMTP_HOST: str = ""
    NOTIFY_SMTP_PORT: int = 587
    NOTIFY_SMTP_USERNAME: str = ""
    NOTIFY_SMTP_PASSWORD: str = ""
    NOTIFY_SMTP_FROM: str = "noreply@skillbridge.local"
    NOTIFY_SMTP_USE_TLS: bool = True
    NOTIFY_SMS_PROVIDER: str = ""
    NOTIFY_SMS_API_KEY: str = ""
    NOTIFY_WHATSAPP_PROVIDER: str = ""
    NOTIFY_WHATSAPP_API_KEY: str = ""
    NOTIFY_PUSH_PROVIDER_URL: str = ""
    NOTIFY_MAX_ATTEMPTS: int = 5
    NOTIFY_BASE_BACKOFF_SECONDS: int = 30
    NOTIFY_USER_RATE_LIMIT_PER_HOUR: int = 30
    NOTIFY_GLOBAL_RATE_LIMIT_PER_MINUTE: int = 300
    NOTIFY_TEST_RATE_LIMIT_PER_MINUTE: int = 5
    NOTIFY_CIRCUIT_BREAKER_THRESHOLD: int = 10
    NOTIFY_CIRCUIT_BREAKER_COOLDOWN_SECONDS: int = 120
    CONTACT_VERIFY_RATE_LIMIT_PER_MINUTE: int = 5
    CONTACT_VERIFY_EXPIRE_MINUTES: int = 10
    CONTACT_VERIFY_MAX_ATTEMPTS: int = 5
    APPEAL_CREATE_RATE_LIMIT_PER_MINUTE: int = 5
    APPEAL_REASON_MAX_LENGTH: int = 1500
    APPEAL_RESPONSE_MAX_LENGTH: int = 2000
    APPEAL_INTERNAL_NOTE_MAX_LENGTH: int = 2000
    PUBLIC_APP_BASE_URL: str = "http://localhost:5188"

    # P25: Admin Analytics, Audit Viewer, Maker-Checker Corrections, Retention & AI Governance
    SMALL_CELL_THRESHOLD: int = 5
    ANALYTICS_CACHE_TTL_SECONDS: int = 300
    ANALYTICS_STATEMENT_TIMEOUT_MS: int = 5000
    ANALYTICS_RATE_LIMIT_PER_MINUTE: int = 30
    ANALYTICS_REFRESH_RATE_LIMIT_PER_MINUTE: int = 6
    AUDIT_VIEW_RATE_LIMIT_PER_MINUTE: int = 60
    AUDIT_VERIFY_RATE_LIMIT_PER_MINUTE: int = 10
    AUDIT_VERIFY_STATEMENT_TIMEOUT_MS: int = 8000
    AUDIT_VERIFY_BATCH_SIZE: int = 500
    CORRECTION_EXPIRY_DAYS: int = 14
    SECOND_ADMIN_CORRECTION_APPROVAL: bool = True
    AI_REQUEST_LOG_RETENTION_DAYS: int = 30
    AI_LOG_VOLUME_CAP_PER_MINUTE: int = 600
    RETENTION_EXECUTE_ENABLED: bool = False
    RETENTION_ALLOWED_ENVIRONMENTS: str = "development,staging"
    RETENTION_MAX_ROWS_PER_RUN: int = 500
    RETENTION_MAX_RUNTIME_SECONDS: int = 60
    RETENTION_DRY_RUN_MAX_AGE_HOURS: int = 24
    RETENTION_QUARANTINE_MIN_DAYS: int = 30
    RETENTION_DERIVATIVE_MIN_DAYS: int = 30
    RETENTION_SYNC_OPERATION_DAYS: int = 180
    RETENTION_NOTIFICATION_DELIVERY_DAYS: int = 90
    RETENTION_CONFIRMATION_PHRASE: str = "CONFIRM PERMANENT RETENTION DELETE"

    @property
    def retention_allowed_environments_set(self) -> set[str]:
        """Parse allowed ENVIRONMENT names for executing retention purges."""
        return {
            part.strip().lower()
            for part in self.RETENTION_ALLOWED_ENVIRONMENTS.split(",")
            if part.strip()
        }

    @property
    def report_coi_excluded_roles_set(self) -> set[str]:
        """Parse configured conflict-of-interest exclusion roles."""
        return {
            part.strip().upper()
            for part in self.REPORT_COI_EXCLUDED_ROLES.split(",")
            if part.strip()
        }

    @property
    def trusted_proxy_ips_list(self) -> list[str]:
        """Trusted reverse proxy IPs/CIDRs permitted to supply X-Forwarded-For."""
        return [p.strip() for p in self.TRUSTED_PROXY_IPS.split(",") if p.strip()]

    MEDIA_MAX_PHOTO_PIXELS: int = 25_000_000
    MEDIA_PHOTO_MAX_DIMENSION: int = 1920
    MEDIA_THUMBNAIL_MAX_DIMENSION: int = 480
    MEDIA_ENABLE_QUALITY_CHECK: bool = False

    SSE_TICKET_TTL_SECONDS: int = 30
    SSE_HEARTBEAT_SECONDS: float = 15.0
    SSE_MAX_DURATION_SECONDS: int = 300
    SSE_MAX_STREAMS_PER_USER: int = 3
    SSE_REDIS_CHANNEL: str = "evidence:status"

    SKILL_TAXONOMY_PATH: str = _default_taxonomy_path()
    SBERT_MODEL_NAME: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    SKILL_EXTRACTION_THRESHOLD: float = 0.62
    AI_MODEL_CACHE_DIR: str = "/app/.model_cache"
    AI_OFFLINE_ONLY: bool = False
    AI_ENABLE_SBERT: bool = True
    WHISPER_MODEL_SIZE: str = "tiny"

    # P9 Qualification Matching calibration parameters.
    # NOTE: Fitted on a small illustrative sample (QP-ILLUSTRATIVE-001) and MUST be
    # re-checked and recalibrated when additional qualifications or real criteria exist.
    MATCH_SIM_FLOOR: float = 0.38
    MATCH_SIM_CEILING: float = 0.85
    MATCH_NOS_MIN_STRENGTH: float = 0.20
    MATCH_BAND_STRONG_MIN: float = 0.60
    MATCH_BAND_PARTIAL_MIN: float = 0.31
    MATCH_RATE_LIMIT_PER_MINUTE: int = 10
    ASSESSOR_POST_COMPLETION_READ_DAYS: int = 30
    ASSESSOR_DOC_URL_RATE_LIMIT_PER_MINUTE: int = 30
    ASSESSOR_CANDIDATE_DETAIL_RATE_LIMIT_PER_MINUTE: int = 60
    ASSESSMENT_START_WINDOW_MINUTES_BEFORE: int = 30
    ASSESSMENT_START_WINDOW_MINUTES_AFTER: int = 120
    SCORE_DECIMAL_PLACES: int = 2
    MAX_OBSERVATIONS_PER_ASSIGNMENT: int = 100

    JWT_SECRET: str = "dev-only-insecure-secret-key-change-in-prod-32bytes"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    OTP_EXPIRE_MINUTES: int = 5
    OTP_MAX_ATTEMPTS: int = 5
    AUTH_MAX_FAILED_ATTEMPTS: int = 5
    AUTH_LOCKOUT_MINUTES: int = 15
    AUTH_RATE_LIMIT_PER_MINUTE: int = 20

    REQUIRE_ADMIN_ASSESSOR_MFA: bool = False
    SKIP_OTP_VERIFICATION: bool = False

    CORS_ORIGINS: str = "http://localhost:5188,http://127.0.0.1:5188,http://localhost:4173,http://127.0.0.1:4173"

    # P26: Trade packs & extended integrity signals & assignment suggestions
    TRADE_PACK_IMPORT_RATE_LIMIT_PER_MINUTE: int = 15
    ASSESSOR_SUGGESTIONS_RATE_LIMIT_PER_MINUTE: int = 60
    INTEGRITY_SHARED_DEVICE_MIN_WORKERS: int = 4
    INTEGRITY_SHARED_DEVICE_WINDOW_DAYS: int = 7
    INTEGRITY_CAPTURE_WINDOW_MARGIN_MINUTES: int = 360
    INTEGRITY_REPEATED_REJECTED_THRESHOLD: int = 3

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse CORS_ORIGINS from either a JSON array or comma-separated string."""
        raw = self.CORS_ORIGINS.strip()
        if not raw:
            return []
        if raw.startswith("["):
            parsed = json.loads(raw)
            return [str(origin).strip() for origin in parsed if str(origin).strip()]
        return [origin.strip() for origin in raw.split(",") if origin.strip()]


_INSECURE_SECRET_MARKERS = (
    "change_me",
    "changeme",
    "dev-only",
    "placeholder",
    "secret",
    "default",
)


def validate_production_security(cfg: Settings) -> None:
    """Fail fast on insecure auth configuration when ENVIRONMENT=production."""
    if cfg.ENVIRONMENT.strip().lower() != "production":
        return

    secret = cfg.JWT_SECRET.strip()
    lowered = secret.lower()
    if len(secret) < 32 or any(marker in lowered for marker in _INSECURE_SECRET_MARKERS):
        raise RuntimeError(
            "Production startup blocked: JWT_SECRET must be >= 32 chars and non-placeholder."
        )
    if not cfg.REQUIRE_ADMIN_ASSESSOR_MFA:
        raise RuntimeError(
            "Production startup blocked: REQUIRE_ADMIN_ASSESSOR_MFA must be true in production."
        )
    if cfg.SKIP_OTP_VERIFICATION:
        raise RuntimeError(
            "Production startup blocked: SKIP_OTP_VERIFICATION must be false in production."
        )
    if cfg.CLAMAV_DEV_ALLOW_SKIP:
        raise RuntimeError(
            "Production startup blocked: CLAMAV_DEV_ALLOW_SKIP must be false in production."
        )
    public_minio = cfg.MINIO_PUBLIC_ENDPOINT.strip()
    if not public_minio:
        raise RuntimeError(
            "Production startup blocked: MINIO_PUBLIC_ENDPOINT must be set in production."
        )
    parsed_minio = urlparse(public_minio)
    if (
        parsed_minio.scheme != "https"
        or not parsed_minio.netloc
        or (parsed_minio.hostname or "").lower() in {"localhost", "127.0.0.1", "minio"}
    ):
        raise RuntimeError(
            "Production startup blocked: MINIO_PUBLIC_ENDPOINT must be a public https:// URL."
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


settings = get_settings()
