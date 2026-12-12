from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import settings
from app.db.base import Base
from app.modules.ai.models import AIExtractionResult, AITask  # noqa: F401
from app.modules.analytics.models import AnalyticsCache  # noqa: F401
from app.modules.appeals.models import WorkerAppeal, WorkerAppealEvent  # noqa: F401
from app.modules.assessments.models import (  # noqa: F401
    AssessmentAssignment,
    AssessmentCorrection,
    AssessmentIdentityCheck,
    AssessmentResult,
    AssessmentStatusHistory,
    AssessmentTask,
    AssessorObservation,
    DocumentAccessLog,
    Notification,
    ScoringFlag,
)
from app.modules.assessors.models import (  # noqa: F401
    AssessorAvailability,
    AssessorCredential,
    AssessorProfile,
)
from app.modules.audit.models import AuditLog  # noqa: F401
from app.modules.auth.models import OTPCode, RefreshToken  # noqa: F401
from app.modules.evidence.models import (  # noqa: F401
    Evidence,
    EvidenceAccessLog,
    EvidenceComment,
    EvidenceIntegrityFlag,
    EvidenceRetentionSetting,
    EvidenceSegment,
    EvidenceVerification,
    UploadSession,
)
from app.modules.governance.models import (  # noqa: F401
    AIEvaluationRecord,
    AIModelRegistry,
    AIRequestDailyRollup,
    AIRequestLog,
    CorrectionRequest,
    RetentionRun,
    SystemSetting,
)
from app.modules.notifications.models import (  # noqa: F401
    ChannelPreference,
    ContactVerification,
    NotificationDelivery,
    NotificationSetting,
    NotificationTemplate,
)
from app.modules.qualifications.matching.models import (  # noqa: F401
    QualificationMatch,
    WorkerQualificationChoice,
)
from app.modules.qualifications.models import (  # noqa: F401
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationPack,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.qualifications.pack_models import SkillTaxonomy, TradePack  # noqa: F401
from app.modules.quality.models import (  # noqa: F401
    AssessorReview,
    Dispute,
    ReviewAgreementResult,
    ReviewerAssignment,
)
from app.modules.reports.models import (  # noqa: F401
    AssessmentReport,
    AwardingReviewerAssignment,
    ReportDecision,
    VerificationToken,
)
from app.modules.skillgap.models import SkillGapResult, SkillGapRun  # noqa: F401
from app.modules.sync.models import SyncBatch, SyncConflict, SyncOperation  # noqa: F401
from app.modules.training.models import (  # noqa: F401
    CompetencyTrainingMap,
    TrainingCompletionProof,
    TrainingEnrolment,
    TrainingEnrolmentEvent,
    TrainingModule,
    TrainingPlan,
    TrainingProofAccessLog,
    TrainingProvider,
    TrainingRecommendation,
)
from app.modules.users.models import Role, User  # noqa: F401
from app.modules.workers.models import (  # noqa: F401
    Consent,
    DataDeletionRequest,
    WorkerDocument,
    WorkerProfile,
    WorkerSkill,
    WorkExperience,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
