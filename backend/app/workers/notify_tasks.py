"""Celery task for external notification channel delivery on the `notify` queue."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.db.session import SessionLocal
from app.modules.notifications.service import NotificationService
from app.workers.celery_app import celery_app

logger = logging.getLogger("skillbridge.workers.notify")


@celery_app.task(
    name="notify.deliver_notification",
    queue="notify",
    soft_time_limit=30,
    time_limit=45,
)
def deliver_notification_task(delivery_id: int) -> dict[str, Any]:
    """
    Execute one external delivery with idempotent locking, quiet-hour deferral,
    and exponential backoff scheduling on transient errors.
    """
    with SessionLocal() as db:
        outcome = NotificationService(db).dispatch_delivery(delivery_id)
        if outcome.get("outcome") == "RETRY":
            countdown = int(outcome.get("countdown") or 30)
            deliver_notification_task.apply_async(args=[delivery_id], countdown=countdown)
        elif outcome.get("outcome") == "DEFERRED" and outcome.get("eta"):
            eta_dt = datetime.fromisoformat(str(outcome["eta"]))
            if eta_dt > datetime.now(UTC):
                deliver_notification_task.apply_async(args=[delivery_id], eta=eta_dt)
        return outcome
