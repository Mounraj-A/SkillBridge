import ipaddress
import logging
import uuid
from functools import lru_cache
from typing import Annotated

import redis
from fastapi import Depends, Request
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.exceptions import AppError, RateLimitError
from app.core.rbac import CurrentUser, get_current_user, require_roles

logger = logging.getLogger("skillbridge.rate_limit")

_WINDOW_SECONDS = 60


def _ip_matches_trusted_proxy(peer_ip: str, trusted_entries: list[str]) -> bool:
    try:
        peer_addr = ipaddress.ip_address(peer_ip)
    except ValueError:
        return False
    for entry in trusted_entries:
        try:
            if "/" in entry:
                if peer_addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif peer_addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def extract_client_ip(request: Request) -> str:
    """
    Resolve client IP safely for per-IP rate limiting.
    Only trusts X-Forwarded-For when the direct peer IP matches TRUSTED_PROXY_IPS.
    """
    peer_ip = request.client.host if request.client else "unknown"
    trusted = settings.trusted_proxy_ips_list
    if trusted and peer_ip != "unknown" and _ip_matches_trusted_proxy(peer_ip, trusted):
        xff = request.headers.get("X-Forwarded-For", "")
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            for candidate in parts:
                try:
                    ipaddress.ip_address(candidate)
                    return candidate
                except ValueError:
                    continue
    return peer_ip


@lru_cache(maxsize=1)
def get_redis_client() -> redis.Redis:
    """Return shared Redis client for rate limiting."""
    return redis.Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=1.0,
        socket_timeout=1.0,
    )


def _check_sliding_counter(
    redis_client: redis.Redis,
    *,
    key: str,
    limit: int,
    path: str,
    exceeded_message: str,
) -> None:
    try:
        pipe = redis_client.pipeline()
        pipe.incr(key)
        pipe.ttl(key)
        count_raw, ttl_raw = pipe.execute()
        count = int(count_raw)
        ttl = int(ttl_raw)
        if ttl < 0:
            redis_client.expire(key, _WINDOW_SECONDS)
    except RedisError as exc:
        if settings.ENVIRONMENT.strip().lower() == "production":
            logger.error("Redis unavailable in production; failing closed", exc_info=exc)
            raise AppError(
                status_code=503,
                code="SERVICE_UNAVAILABLE",
                message="Rate limiter unavailable",
            ) from exc

        logger.warning(
            "Redis unavailable for rate limiting in non-production; failing open",
            extra={"path": path},
        )
        return

    if count > limit:
        raise RateLimitError(exceeded_message)


def enforce_auth_rate_limit(
    request: Request,
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit auth endpoints per client IP and path using Redis."""
    client_ip = extract_client_ip(request)
    key = f"ratelimit:auth:{client_ip}:{request.url.path}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.AUTH_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many authentication requests. Please try again later.",
    )


def enforce_match_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit POST /qualifications/match per authenticated worker user."""
    key = f"ratelimit:match:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.MATCH_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many qualification matching requests. Please wait a moment.",
    )


def enforce_assessor_detail_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit GET /assessor/candidates/{assignment_id} per authenticated assessor user."""
    key = f"ratelimit:assessor_detail:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.ASSESSOR_CANDIDATE_DETAIL_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many candidate dossier requests. Please wait a moment.",
    )


def enforce_doc_url_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit presigned document URL requests per authenticated assessor user."""
    key = f"ratelimit:assessor_doc_url:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.ASSESSOR_DOC_URL_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many document access requests. Please wait a moment.",
    )


def enforce_evidence_part_rate_limit(
    request: Request,
    sid: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """
    Rate limit evidence chunk uploads per upload session AND per user,
    isolated from signed-URL rate limits.
    """
    limit = settings.EVIDENCE_PART_RATE_LIMIT_PER_MINUTE
    _check_sliding_counter(
        redis_client,
        key=f"ratelimit:evidence_part:session:{sid}:{current_user.id}",
        limit=limit,
        path=request.url.path,
        exceeded_message="Too many upload part requests for this session. Please slow down.",
    )
    _check_sliding_counter(
        redis_client,
        key=f"ratelimit:evidence_part:user:{current_user.id}",
        limit=limit,
        path=request.url.path,
        exceeded_message="Too many upload part requests. Please wait a moment.",
    )


def enforce_evidence_stream_url_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit presigned evidence stream URL issuance per authenticated user."""
    key = f"ratelimit:evidence_stream_url:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.EVIDENCE_STREAM_URL_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many evidence stream URL requests. Please wait a moment.",
    )


def enforce_evidence_list_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit read-only assignment evidence listings per authenticated user."""
    key = f"ratelimit:evidence_list:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.EVIDENCE_LIST_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many evidence list requests. Please wait a moment.",
    )


def enforce_scoring_analyze_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit POST /assessments/{id}/analyze-scoring per assessor user."""
    key = f"ratelimit:scoring_analyze:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.SCORING_ANALYZE_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many scoring analysis requests. Please wait a moment.",
    )


def enforce_skill_gap_analyze_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit POST /skill-gaps/analyze/{assignment_id} per assessor user."""
    key = f"ratelimit:skill_gap_analyze:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.SKILL_GAP_ANALYZE_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many skill-gap analysis requests. Please wait a moment.",
    )


def enforce_training_plan_generate_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit POST /training/plans/generate/{assignment_id} per assessor user."""
    key = f"ratelimit:training_plan_generate:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.TRAINING_PLAN_GENERATE_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many training plan generation requests. Please wait a moment.",
    )


def enforce_training_progress_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("WORKER"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit PATCH /workers/me/training/enrolments/{id}/progress per worker user."""
    key = f"ratelimit:training_progress:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.TRAINING_PROGRESS_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many training progress update requests. Please wait a moment.",
    )


def enforce_training_proof_url_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit signed proof URL issuance per assessor/admin user."""
    key = f"ratelimit:training_proof_url:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.TRAINING_PROOF_URL_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many training proof URL requests. Please wait a moment.",
    )


def enforce_quality_analyze_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit POST /assessor-quality/analyze per admin user."""
    key = f"ratelimit:quality_analyze:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.QUALITY_ANALYZE_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many consistency analysis requests. Please wait a moment.",
    )


def enforce_quality_evidence_url_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit reviewer playback evidence signed URL issuance."""
    key = f"ratelimit:quality_evidence_url:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.QUALITY_EVIDENCE_URL_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many reviewer evidence URL requests. Please wait a moment.",
    )


def enforce_offline_package_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit GET/HEAD /assessments/{id}/offline-package per assessor."""
    key = f"ratelimit:offline_package:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.OFFLINE_PACKAGE_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many offline package requests. Please wait a moment.",
    )


def enforce_sync_push_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit POST /sync/push per assessor."""
    key = f"ratelimit:sync_push:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.SYNC_PUSH_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many sync push requests. Please wait a moment.",
    )


def enforce_sync_pull_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit GET /sync/pull per assessor."""
    key = f"ratelimit:sync_pull:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.SYNC_PULL_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many sync pull requests. Please wait a moment.",
    )


def enforce_report_generate_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ASSESSOR", "ADMIN"))],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit report generation / PDF retry per authenticated actor."""
    key = f"ratelimit:report_generate:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.REPORTS_GENERATE_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many report generation requests. Please wait a moment.",
    )


def enforce_report_download_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit report signed PDF download URL issuance per user."""
    key = f"ratelimit:report_download:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.REPORTS_DOWNLOAD_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many report download requests. Please wait a moment.",
    )


def enforce_verify_rate_limit(
    request: Request,
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Strictly rate limit unauthenticated GET /verify/{token} per resolved client IP."""
    client_ip = extract_client_ip(request)
    key = f"ratelimit:report_verify:{client_ip}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.REPORT_VERIFY_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many verification requests. Please try again later.",
    )


def enforce_contact_verify_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit per-channel contact verification code requests."""
    key = f"ratelimit:contact_verify:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.CONTACT_VERIFY_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many verification code requests. Please wait a minute.",
    )


def enforce_notify_test_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit self-test notification requests per user."""
    key = f"ratelimit:notify_test:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.NOTIFY_TEST_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many test notifications requested. Please wait a moment.",
    )


def enforce_appeal_create_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit appeal submissions per worker."""
    key = f"ratelimit:appeal_create:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.APPEAL_CREATE_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many appeal requests. Please wait before trying again.",
    )


def check_external_delivery_rate_limits(
    redis_client: redis.Redis,
    *,
    user_id: int,
) -> bool:
    """
    Check per-user hourly and global per-minute external delivery limits.
    Returns True if allowed, False if throttled (caller re-queues/defers).
    Fail open if Redis is unavailable in local dev/test.
    """
    try:
        user_key = f"ratelimit:ext_notify_user:{user_id}"
        user_count = int(redis_client.incr(user_key))  # type: ignore[arg-type]
        if user_count == 1:
            redis_client.expire(user_key, 3600)
        if user_count > settings.NOTIFY_USER_RATE_LIMIT_PER_HOUR:
            return False

        global_key = "ratelimit:ext_notify_global"
        global_count = int(redis_client.incr(global_key))  # type: ignore[arg-type]
        if global_count == 1:
            redis_client.expire(global_key, 60)
        if global_count > settings.NOTIFY_GLOBAL_RATE_LIMIT_PER_MINUTE:
            return False
    except redis.RedisError:
        return True
    return True


def enforce_analytics_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit admin analytics queries and exports per admin user."""
    key = f"ratelimit:analytics:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.ANALYTICS_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many analytics requests. Please wait before retrying.",
    )


def enforce_analytics_refresh_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit forced cache-bypass refreshes on analytics endpoints."""
    key = f"ratelimit:analytics_refresh:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.ANALYTICS_REFRESH_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many forced analytics refreshes. Please wait a minute.",
    )


def enforce_audit_verify_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit hash-chain audit verification runs per admin user."""
    key = f"ratelimit:audit_verify:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.AUDIT_VERIFY_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many audit verification requests. Please wait a moment.",
    )


def enforce_trade_pack_import_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit trade pack imports per admin user."""
    key = f"ratelimit:trade_pack_import:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.TRADE_PACK_IMPORT_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many trade pack import attempts. Please wait a moment.",
    )


def enforce_assessor_suggestions_rate_limit(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    redis_client: Annotated[redis.Redis, Depends(get_redis_client)],
) -> None:
    """Rate limit admin assessor-suggestion lookups per admin user."""
    key = f"ratelimit:assessor_suggestions:{current_user.id}"
    _check_sliding_counter(
        redis_client,
        key=key,
        limit=settings.ASSESSOR_SUGGESTIONS_RATE_LIMIT_PER_MINUTE,
        path=request.url.path,
        exceeded_message="Too many assessor suggestion lookups. Please wait a moment.",
    )
