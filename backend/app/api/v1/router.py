from fastapi import APIRouter

from app.api.v1.health import router as health_router
from app.modules.admin.router import admin_router
from app.modules.ai.router import ai_router
from app.modules.analytics.router import router as analytics_router
from app.modules.appeals.router import (
    appeals_handler_router,
    worker_appeals_router,
)
from app.modules.assessments.router import (
    assessments_router,
    assessor_assignments_router,
    scoring_flags_router,
)
from app.modules.assessors.portal_router import assessor_portal_router
from app.modules.assessors.router import admin_assessors_router
from app.modules.auth.router import admin_users_router, auth_router
from app.modules.evidence.router import (
    admin_evidence_router,
    assessments_evidence_router,
    evidence_router,
)
from app.modules.governance.audit_router import router as admin_audit_router
from app.modules.governance.router import (
    ai_gov_router,
    corrections_router,
    retention_router,
    settings_router,
)
from app.modules.help.router import help_router
from app.modules.notifications.router import (
    admin_notifications_router,
    notifications_router,
)
from app.modules.qualifications.router import qualifications_router
from app.modules.quality.router import assessor_quality_router, quality_router
from app.modules.reports.router import (
    reports_router,
    verify_router,
    worker_reports_router,
)
from app.modules.skillgap.router import (
    assessments_skill_gaps_router,
    skill_gaps_router,
    worker_skill_gaps_router,
)
from app.modules.sync.router import sync_router
from app.modules.training.router import (
    admin_training_router,
    assessments_training_router,
    training_router,
    worker_training_router,
)
from app.modules.workers.router import consents_router, workers_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(admin_users_router)
api_v1_router.include_router(admin_evidence_router)
api_v1_router.include_router(admin_router)
api_v1_router.include_router(admin_assessors_router)
api_v1_router.include_router(assessments_router)
api_v1_router.include_router(scoring_flags_router)
api_v1_router.include_router(assessments_evidence_router)
api_v1_router.include_router(evidence_router)
api_v1_router.include_router(assessor_assignments_router)
api_v1_router.include_router(assessor_portal_router)
api_v1_router.include_router(workers_router)
api_v1_router.include_router(consents_router)
api_v1_router.include_router(ai_router)
api_v1_router.include_router(qualifications_router)
api_v1_router.include_router(skill_gaps_router)
api_v1_router.include_router(assessments_skill_gaps_router)
api_v1_router.include_router(worker_skill_gaps_router)
api_v1_router.include_router(admin_training_router)
api_v1_router.include_router(training_router)
api_v1_router.include_router(assessments_training_router)
api_v1_router.include_router(worker_training_router)
api_v1_router.include_router(quality_router)
api_v1_router.include_router(assessor_quality_router)
api_v1_router.include_router(sync_router)
api_v1_router.include_router(reports_router)
api_v1_router.include_router(worker_reports_router)
api_v1_router.include_router(verify_router)
api_v1_router.include_router(notifications_router)
api_v1_router.include_router(admin_notifications_router)
api_v1_router.include_router(worker_appeals_router)
api_v1_router.include_router(appeals_handler_router)
api_v1_router.include_router(help_router)
api_v1_router.include_router(analytics_router)
api_v1_router.include_router(admin_audit_router)
api_v1_router.include_router(corrections_router)
api_v1_router.include_router(retention_router)
api_v1_router.include_router(settings_router)
api_v1_router.include_router(ai_gov_router)
