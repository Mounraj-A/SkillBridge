import logging

from app.core.config import settings
from app.db.session import SessionLocal
from app.workers.celery_app import celery_app

logger = logging.getLogger("skillbridge.report_tasks")


@celery_app.task(
    name="reports.generate_report_pdf",
    queue="reports",
    soft_time_limit=settings.REPORT_TASK_SOFT_TIME_LIMIT_SECONDS,
    time_limit=settings.REPORT_TASK_TIME_LIMIT_SECONDS,
    acks_late=True,
    reject_on_worker_lost=True,
)
def generate_report_pdf_task(report_id: int) -> None:
    """Render reviewer PDF snapshot via ReportLab and upload to MinIO."""
    from app.modules.reports.service import ReportService

    with SessionLocal() as db:
        service = ReportService(db)
        service.process_report_pdf(report_id)
    logger.info("Completed report PDF task", extra={"report_id": report_id})
