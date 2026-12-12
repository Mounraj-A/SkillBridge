from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.ai.models import AIExtractionResult, AITask


class AIRepository:
    """Data-access layer for AI extraction records and async AI tasks."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def add_extraction_result(self, record: AIExtractionResult) -> AIExtractionResult:
        self.db.add(record)
        self.db.flush()
        return record

    def add_task(self, task: AITask) -> AITask:
        self.db.add(task)
        self.db.flush()
        return task

    def get_task_by_id(self, task_id: str) -> AITask | None:
        stmt = select(AITask).where(AITask.task_id == task_id)
        return self.db.scalar(stmt)
