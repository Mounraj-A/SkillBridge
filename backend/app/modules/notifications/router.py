from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.rate_limit import (
    enforce_contact_verify_rate_limit,
    enforce_notify_test_rate_limit,
)
from app.core.rbac import CurrentUser, get_current_user, require_roles
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.notifications.schemas import (
    AdminDeliveriesListResponse,
    AdminDeliveryRowRead,
    ContactConfirmCodeRequest,
    ContactSendCodeRequest,
    ContactVerificationStatusResponse,
    NotificationItemRead,
    NotificationListResponse,
    NotificationPreferencesRead,
    NotificationTemplateRead,
    TemplatePreviewRequest,
    TemplatePreviewResponse,
    UpdateNotificationPreferencesRequest,
    UpsertTemplateRequest,
)
from app.modules.notifications.service import NotificationService

notifications_router = APIRouter(prefix="/notifications", tags=["Notifications"])
admin_notifications_router = APIRouter(
    prefix="/admin/notifications", tags=["Admin Notifications"]
)


def _ip_device(request: Request) -> tuple[str | None, str | None]:
    return (
        request.client.host if request.client else None,
        request.headers.get("User-Agent"),
    )


@notifications_router.get("", response_model=Envelope[NotificationListResponse])
def list_my_notifications(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    unread_only: Annotated[bool, Query()] = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    res = NotificationService(db).list_my_notifications(
        user_id=current_user.id,
        unread_only=unread_only,
        page=page,
        page_size=page_size,
    )
    return success_response(res.model_dump())


@notifications_router.post(
    "/{notification_id}/read", response_model=Envelope[NotificationItemRead]
)
def mark_notification_read(
    notification_id: int,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    item = NotificationService(db).mark_read(
        user_id=current_user.id, notification_id=notification_id
    )
    return success_response(item.model_dump())


@notifications_router.post("/read-all", response_model=Envelope[dict[str, int]])
def mark_all_notifications_read(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    count = NotificationService(db).mark_all_read(user_id=current_user.id)
    return success_response({"marked_count": count})


@notifications_router.get(
    "/preferences", response_model=Envelope[NotificationPreferencesRead]
)
def get_my_notification_preferences(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    prefs = NotificationService(db).get_preferences(user_id=current_user.id)
    return success_response(prefs.model_dump())


@notifications_router.put(
    "/preferences", response_model=Envelope[NotificationPreferencesRead]
)
def update_my_notification_preferences(
    request: Request,
    payload: UpdateNotificationPreferencesRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    ip, dev = _ip_device(request)
    prefs = NotificationService(db).update_preferences(
        user_id=current_user.id, payload=payload, ip=ip, device=dev
    )
    return success_response(prefs.model_dump())


@notifications_router.post(
    "/contacts/send-code",
    response_model=Envelope[ContactVerificationStatusResponse],
    dependencies=[Depends(enforce_contact_verify_rate_limit)],
)
def send_contact_verification_code(
    request: Request,
    payload: ContactSendCodeRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    ip, dev = _ip_device(request)
    res = NotificationService(db).send_contact_verification_code(
        user_id=current_user.id, payload=payload, ip=ip, device=dev
    )
    return success_response(res.model_dump())


@notifications_router.post(
    "/contacts/confirm",
    response_model=Envelope[ContactVerificationStatusResponse],
    dependencies=[Depends(enforce_contact_verify_rate_limit)],
)
def confirm_contact_verification_code(
    request: Request,
    payload: ContactConfirmCodeRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    ip, dev = _ip_device(request)
    res = NotificationService(db).confirm_contact_verification_code(
        user_id=current_user.id, payload=payload, ip=ip, device=dev
    )
    return success_response(res.model_dump())


@notifications_router.post(
    "/test",
    response_model=Envelope[NotificationItemRead],
    dependencies=[Depends(enforce_notify_test_rate_limit)],
)
def send_test_notification(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    ip, dev = _ip_device(request)
    item = NotificationService(db).send_test_notification(
        user_id=current_user.id, ip=ip, device=dev
    )
    return success_response(item.model_dump())


# ----------------------------------------------------------------------
# Admin Templates & Masked Delivery Observability (No In-App Bodies / No Export)
# ----------------------------------------------------------------------


@admin_notifications_router.get(
    "/deliveries", response_model=Envelope[AdminDeliveriesListResponse]
)
def admin_list_deliveries(
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    status_filter: Annotated[str | None, Query()] = None,
    channel_filter: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 30,
) -> dict[str, Any]:
    res = NotificationService(db).list_deliveries_admin(
        actor_role=current_user.role,
        status_filter=status_filter,
        channel_filter=channel_filter,
        page=page,
        page_size=page_size,
    )
    return success_response(res.model_dump())


@admin_notifications_router.post(
    "/deliveries/{delivery_id}/retry",
    response_model=Envelope[AdminDeliveryRowRead],
)
def admin_retry_delivery(
    request: Request,
    delivery_id: int,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    ip, dev = _ip_device(request)
    row = NotificationService(db).retry_delivery_admin(
        actor_id=current_user.id,
        actor_role=current_user.role,
        delivery_id=delivery_id,
        ip=ip,
        device=dev,
    )
    return success_response(row.model_dump())


@admin_notifications_router.get(
    "/templates", response_model=Envelope[list[NotificationTemplateRead]]
)
def admin_list_templates(
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
    event_type: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    rows = NotificationService(db).list_templates_admin(
        actor_role=current_user.role, event_type=event_type
    )
    return success_response([r.model_dump() for r in rows])


@admin_notifications_router.put(
    "/templates/{event_type}/{channel}/{language}",
    response_model=Envelope[NotificationTemplateRead],
)
def admin_upsert_template(
    request: Request,
    event_type: str,
    channel: str,
    language: str,
    payload: UpsertTemplateRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    ip, dev = _ip_device(request)
    row = NotificationService(db).upsert_template_admin(
        actor_id=current_user.id,
        actor_role=current_user.role,
        event_type=event_type,
        channel=channel,
        language=language,
        payload=payload,
        ip=ip,
        device=dev,
    )
    return success_response(row.model_dump())


@admin_notifications_router.post(
    "/templates/preview", response_model=Envelope[TemplatePreviewResponse]
)
def admin_preview_template(
    payload: TemplatePreviewRequest,
    current_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = NotificationService(db).preview_template_admin(
        actor_role=current_user.role, payload=payload
    )
    return success_response(res.model_dump())
