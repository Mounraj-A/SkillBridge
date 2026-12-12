"""FastAPI routes for P25 read-only aggregate analytics and exports (ADMIN only)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.rate_limit import enforce_analytics_rate_limit
from app.core.rbac import CurrentUser, require_roles
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.analytics.schemas import (
    AdminAnalyticsResponse,
    AnalyticsExportSection,
    AnalyticsFilters,
)
from app.modules.analytics.service import AnalyticsService
from app.modules.evidence.integrity import get_suppressed_integrity_flag_aggregates
from app.modules.evidence.schemas import AdminIntegrityFlagsAnalyticsResponse
from app.modules.workers.service import RequestContext

router = APIRouter(prefix="/admin/analytics", tags=["admin-analytics"])


def _ctx(request: Request, current_user: CurrentUser) -> RequestContext:
    return RequestContext(
        user=current_user,
        ip=request.client.host if request.client else None,
        device=request.headers.get("User-Agent"),
    )


@router.get(
    "",
    response_model=Envelope[AdminAnalyticsResponse],
    dependencies=[Depends(enforce_analytics_rate_limit)],
)
def get_admin_analytics(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    trade: Annotated[str | None, Query(max_length=128)] = None,
    qualification_id: Annotated[int | None, Query(ge=1)] = None,
    region: Annotated[str | None, Query(max_length=128)] = None,
    force_refresh: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    filters = AnalyticsFilters(
        date_from=date_from,
        date_to=date_to,
        trade=trade,
        qualification_id=qualification_id,
        region=region,
    )
    res = AnalyticsService(db).get_analytics(
        _ctx(request, current_user), filters, force_refresh=force_refresh
    )
    return success_response(res.model_dump(mode="json"))


@router.get(
    "/export",
    dependencies=[Depends(enforce_analytics_rate_limit)],
)
def export_admin_analytics(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    format: Annotated[str, Query(pattern="^(csv|json)$")] = "csv",
    section: Annotated[AnalyticsExportSection, Query()] = "all",
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    trade: Annotated[str | None, Query(max_length=128)] = None,
    qualification_id: Annotated[int | None, Query(ge=1)] = None,
    region: Annotated[str | None, Query(max_length=128)] = None,
) -> Response:
    filters = AnalyticsFilters(
        date_from=date_from,
        date_to=date_to,
        trade=trade,
        qualification_id=qualification_id,
        region=region,
    )
    body, media_type = AnalyticsService(db).export_analytics(
        _ctx(request, current_user), filters, fmt=format, section=section
    )
    ext = "json" if format == "json" else "csv"
    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="skillbridge-analytics.{ext}"',
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/integrity-flags",
    response_model=Envelope[AdminIntegrityFlagsAnalyticsResponse],
    dependencies=[Depends(enforce_analytics_rate_limit)],
)
def get_admin_integrity_flags_analytics(
    _: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    data = get_suppressed_integrity_flag_aggregates(db)
    return success_response(data)
