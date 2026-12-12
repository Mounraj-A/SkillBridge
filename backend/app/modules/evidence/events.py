import json
import logging
from typing import Any

import redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.rate_limit import get_redis_client

logger = logging.getLogger("skillbridge.evidence.events")


def publish_evidence_status_event(
    *,
    evidence_id: int,
    assignment_id: int,
    assessor_id: int | None,
    status: str,
    reason_code: str | None = None,
    redis_client: redis.Redis | None = None,
) -> None:
    """
    Publish an evidence status transition event via Redis pub/sub.

    ``assessor_id`` is included only internally so SSE connections filter by
    assignment ownership without holding a DB session, and is stripped before
    writing frames to clients.
    """
    payload: dict[str, Any] = {
        "evidence_id": evidence_id,
        "assignment_id": assignment_id,
        "assessor_id": assessor_id,
        "status": status,
        "reason_code": reason_code,
    }
    client = redis_client or get_redis_client()
    try:
        client.publish(settings.SSE_REDIS_CHANNEL, json.dumps(payload))
    except RedisError as exc:
        logger.warning(
            "Failed to publish evidence status SSE event",
            extra={"evidence_id": evidence_id, "error": str(exc)},
        )
