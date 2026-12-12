"""Rule-based skill-gap detection persistence, review workflow, and worker reporting (P18)."""

from app.modules.skillgap.models import SkillGapResult, SkillGapRun
from app.modules.skillgap.router import (
    assessments_skill_gaps_router,
    skill_gaps_router,
    worker_skill_gaps_router,
)

__all__ = [
    "SkillGapResult",
    "SkillGapRun",
    "assessments_skill_gaps_router",
    "skill_gaps_router",
    "worker_skill_gaps_router",
]
