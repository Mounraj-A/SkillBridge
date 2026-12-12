"""Training catalogue, competency-training mapping, recommendation plans & review (P19)."""

from app.modules.training.models import (
    CompetencyTrainingMap,
    TrainingModule,
    TrainingPlan,
    TrainingProvider,
    TrainingRecommendation,
)
from app.modules.training.router import (
    admin_training_router,
    assessments_training_router,
    training_router,
    worker_training_router,
)

__all__ = [
    "CompetencyTrainingMap",
    "TrainingModule",
    "TrainingPlan",
    "TrainingProvider",
    "TrainingRecommendation",
    "admin_training_router",
    "assessments_training_router",
    "training_router",
    "worker_training_router",
]
