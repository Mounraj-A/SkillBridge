from __future__ import annotations

import logging
import random
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any

from pydantic import BaseModel, EmailStr, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    RateLimitError,
)
from app.core.rate_limit import check_external_delivery_rate_limits, get_redis_client
from app.core.security import constant_time_compare, hash_token
from app.modules.assessments.models import Notification
from app.modules.audit.service import AuditService
from app.modules.auth.notifier import DevLogNotificationProvider, NotificationProvider
from app.modules.notifications.events import (
    ALLOWED_PLACEHOLDERS,
    EVENT_SPEC_BY_TYPE,
    MANDATORY_EVENT_TYPES,
    NOTIFICATION_EVENT_SPECS,
    URGENT_EVENT_TYPES,
    is_mandatory_event,
    is_urgent_event,
    render_template_text,
    validate_template_content,
)
from app.modules.notifications.models import (
    ALL_CHANNELS,
    EXTERNAL_CHANNELS,
    ChannelPreference,
    ContactVerification,
    NotificationDelivery,
    NotificationSetting,
    NotificationTemplate,
)
from app.modules.notifications.providers import (
    mask_contact,
    mask_email,
    mask_mobile,
    resolve_channel_provider,
)
from app.modules.notifications.quiet_hours import next_quiet_end_utc, validate_iana_timezone
from app.modules.notifications.schemas import (
    AdminDeliveriesListResponse,
    AdminDeliveryRowRead,
    ChannelPreferenceItemRead,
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
from app.modules.users.models import User

logger = logging.getLogger("skillbridge.notifications.service")


class _EmailCheckModel(BaseModel):
    email: EmailStr


def _default_notify_dispatcher(
    delivery_id: int, eta: datetime | None = None
) -> None:
    """Enqueue external notification delivery on the dedicated Celery `notify` queue."""
    try:
        from app.workers.notify_tasks import deliver_notification_task

        if eta is not None:
            deliver_notification_task.apply_async(args=[delivery_id], eta=eta)
        else:
            deliver_notification_task.delay(delivery_id)
    except Exception:
        # Broker unavailability in offline/isolated unit tests must never crash API requests.
        logger.warning(
            "Unable to enqueue notification delivery task",
            extra={"deliveryId": delivery_id},
        )


def invalidate_contact_verification_and_optins(
    db: Session,
    user: User,
    contact_type: str,
) -> None:
    """
    Clear verified timestamp and external opt-ins whenever a user's email or mobile changes.
    """
    now = datetime.now(UTC)
    if contact_type == "EMAIL":
        user.email_verified_at = None
        pref = db.scalar(
            select(ChannelPreference).where(
                ChannelPreference.user_id == user.id,
                ChannelPreference.channel == "EMAIL",
            )
        )
        if pref is not None and pref.opted_in:
            pref.opted_in = False
            pref.version += 1
            pref.updated_at = now
    elif contact_type == "MOBILE":
        user.mobile_verified_at = None
        prefs = list(
            db.scalars(
                select(ChannelPreference).where(
                    ChannelPreference.user_id == user.id,
                    ChannelPreference.channel.in_(("SMS", "WHATSAPP")),
                )
            ).all()
        )
        for pref in prefs:
            if pref.opted_in:
                pref.opted_in = False
                pref.version += 1
                pref.updated_at = now


def ensure_default_templates(db: Session) -> None:
    """Idempotently seed version=1 default EN/TA templates if absent (respects inactive edits)."""
    existing_pairs = set(
        db.execute(
            select(
                NotificationTemplate.event_type,
                NotificationTemplate.channel,
                NotificationTemplate.language,
            )
        ).all()
    )
    now = datetime.now(UTC)
    added = False
    for spec in NOTIFICATION_EVENT_SPECS:
        for ch in ALL_CHANNELS:
            for lang, subj, body, review_flag in (
                ("en", spec.en_title, spec.en_body, False),
                ("ta", spec.ta_title, spec.ta_body, True),
            ):
                if (spec.event_type, ch, lang) in existing_pairs:
                    continue
                if ch == "SMS" and len(body.replace("{link}", "/worker/reports")) > 160:
                    body = f"{subj}: {{link}}"
                db.add(
                    NotificationTemplate(
                        event_type=spec.event_type,
                        channel=ch,
                        language=lang,
                        subject=subj if ch in {"IN_APP", "EMAIL", "PUSH"} else None,
                        body=body,
                        active=True,
                        needs_native_review=review_flag,
                        version=1,
                        updated_at=now,
                    )
                )
                added = True
    if added:
        db.flush()


class NotificationService:
    """Core P24 notification service, contact verification, templates, and delivery orchestrator."""

    def __init__(
        self,
        db: Session,
        *,
        otp_provider: NotificationProvider | None = None,
        delivery_dispatcher: Callable[[int, datetime | None], None] | None = None,
    ) -> None:
        self.db = db
        self.audit = AuditService(db)
        self.otp_provider = otp_provider or DevLogNotificationProvider()
        self.delivery_dispatcher = delivery_dispatcher or _default_notify_dispatcher

    # ------------------------------------------------------------------
    # Unified Creation (In-App + Content-Free External Delivery Planning)
    # ------------------------------------------------------------------

    def _get_or_init_setting(self, user_id: int) -> NotificationSetting:
        row = self.db.scalar(
            select(NotificationSetting).where(NotificationSetting.user_id == user_id)
        )
        if row is not None:
            return row
        return NotificationSetting(
            user_id=user_id,
            quiet_start=time(21, 0),
            quiet_end=time(7, 0),
            timezone="Asia/Kolkata",
            muted_event_types=[],
            updated_at=datetime.now(UTC),
        )

    def _resolve_template(
        self,
        *,
        event_type: str,
        channel: str,
        requested_language: str,
    ) -> tuple[str | None, str, str, bool]:
        """
        Resolve active template for (event_type, channel, requested_language).
        Falls back cleanly to 'en' when no active template exists and records fallback_used.
        """
        req_lang = "ta" if requested_language == "ta" else "en"
        tpl = self.db.scalar(
            select(NotificationTemplate).where(
                NotificationTemplate.event_type == event_type,
                NotificationTemplate.channel == channel,
                NotificationTemplate.language == req_lang,
                NotificationTemplate.active.is_(True),
            )
        )
        if tpl is not None:
            return tpl.subject, tpl.body, req_lang, False

        if req_lang != "en":
            en_tpl = self.db.scalar(
                select(NotificationTemplate).where(
                    NotificationTemplate.event_type == event_type,
                    NotificationTemplate.channel == channel,
                    NotificationTemplate.language == "en",
                    NotificationTemplate.active.is_(True),
                )
            )
            if en_tpl is not None:
                return en_tpl.subject, en_tpl.body, "en", True

        # Fallback to static in-memory registry spec if DB templates have not been seeded yet.
        spec = EVENT_SPEC_BY_TYPE.get(event_type)
        if spec is None:
            return (
                "SkillBridge update",
                "A SkillBridge platform update is available at {link}",
                "en",
                req_lang != "en",
            )
        has_any_db = (
            self.db.scalar(
                select(NotificationTemplate.id).where(
                    NotificationTemplate.event_type == event_type,
                    NotificationTemplate.channel == channel,
                )
            )
            is not None
        )
        if req_lang == "ta" and not has_any_db:
            return (
                spec.ta_title if channel in {"IN_APP", "EMAIL", "PUSH"} else None,
                spec.ta_body,
                "ta",
                False,
            )
        return (
            spec.en_title if channel in {"IN_APP", "EMAIL", "PUSH"} else None,
            spec.en_body,
            "en",
            req_lang != "en",
        )

    @staticmethod
    def _is_contact_verified(user: User, channel: str) -> bool:
        if channel == "EMAIL":
            return bool(user.email and user.email_verified_at is not None)
        if channel in {"SMS", "WHATSAPP"}:
            return bool(user.mobile and user.mobile_verified_at is not None)
        return channel == "PUSH"

    def create_notification(
        self,
        *,
        user_id: int,
        notification_type: str,
        entity_type: str,
        entity_id: str,
        title: str | None = None,
        body: str | None = None,
        deep_link: str | None = None,
        scheduled_at: datetime | None = None,
        dedup_key: str | None = None,
        created_at: datetime | None = None,
        dispatch_external: bool = True,
    ) -> tuple[Notification, list[NotificationDelivery]]:
        """
        Create one idempotent notification (in-app record + external channel delivery rows).
        Existing migrated callers pass exact `title` and `body` for byte-identical wording.
        Never commits the outer transaction (callers commit cleanly alongside domain writes).
        """
        deliveries: list[NotificationDelivery] = []
        if dedup_key:
            existing = self.db.scalar(
                select(Notification).where(Notification.dedup_key == dedup_key)
            )
            if existing is not None:
                deliveries = list(
                    self.db.scalars(
                        select(NotificationDelivery).where(
                            NotificationDelivery.notification_id == existing.id
                        )
                    ).all()
                )
                return existing, deliveries

        user = self.db.scalar(select(User).where(User.id == user_id))
        req_lang = user.language if user and user.language in {"en", "ta"} else "en"
        spec = EVENT_SPEC_BY_TYPE.get(notification_type)
        resolved_link = deep_link or (spec.default_deep_link if spec else "/notifications")
        now = created_at or datetime.now(UTC)

        date_str = scheduled_at.strftime("%Y-%m-%d") if scheduled_at else ""
        time_str = scheduled_at.strftime("%H:%M UTC") if scheduled_at else ""

        if title is not None and body is not None:
            in_app_title = title
            in_app_body = body
            in_app_rendered_lang = req_lang
            in_app_fallback = False
        else:
            tpl_subj, tpl_body, in_app_rendered_lang, in_app_fallback = self._resolve_template(
                event_type=notification_type,
                channel="IN_APP",
                requested_language=req_lang,
            )
            in_app_title = tpl_subj or "SkillBridge notification"
            in_app_body = render_template_text(
                tpl_body, link=resolved_link, date_str=date_str, time_str=time_str
            )

        notif = Notification(
            user_id=user_id,
            notification_type=notification_type,
            title=in_app_title,
            body=in_app_body,
            entity_type=entity_type,
            entity_id=entity_id,
            deep_link=resolved_link,
            dedup_key=dedup_key,
            created_at=now,
        )
        try:
            with self.db.begin_nested():
                self.db.add(notif)
                self.db.flush()
        except IntegrityError:
            if dedup_key:
                existing = self.db.scalar(
                    select(Notification).where(Notification.dedup_key == dedup_key)
                )
                if existing is not None:
                    deliveries = list(
                        self.db.scalars(
                            select(NotificationDelivery).where(
                                NotificationDelivery.notification_id == existing.id
                            )
                        ).all()
                    )
                    return existing, deliveries
            raise

        setting = self._get_or_init_setting(user_id)
        muted = set(setting.muted_event_types or [])
        mandatory = is_mandatory_event(notification_type)
        urgent = is_urgent_event(notification_type)

        # IN_APP record status
        in_app_suppressed = (not mandatory) and (notification_type in muted)
        in_app_del = NotificationDelivery(
            notification_id=notif.id,
            channel="IN_APP",
            status="SUPPRESSED" if in_app_suppressed else "SENT",
            attempts=0 if in_app_suppressed else 1,
            suppressed_reason="MUTED" if in_app_suppressed else None,
            requested_language=req_lang,
            rendered_language=in_app_rendered_lang,
            fallback_used=in_app_fallback,
            queued_at=now,
            sent_at=None if in_app_suppressed else now,
        )
        self.db.add(in_app_del)
        deliveries.append(in_app_del)

        prefs_rows = list(
            self.db.scalars(
                select(ChannelPreference).where(ChannelPreference.user_id == user_id)
            ).all()
        )
        prefs_by_channel = {p.channel: p for p in prefs_rows}

        to_dispatch: list[tuple[int, datetime | None]] = []
        if dispatch_external and user is not None:
            for ch in EXTERNAL_CHANNELS:
                _, _, ch_lang, ch_fallback = self._resolve_template(
                    event_type=notification_type,
                    channel=ch,
                    requested_language=req_lang,
                )
                pref = prefs_by_channel.get(ch)
                if pref is None or not pref.opted_in:
                    d = NotificationDelivery(
                        notification_id=notif.id,
                        channel=ch,
                        status="SUPPRESSED",
                        suppressed_reason="NO_OPT_IN",
                        requested_language=req_lang,
                        rendered_language=ch_lang,
                        fallback_used=ch_fallback,
                        queued_at=now,
                    )
                    self.db.add(d)
                    deliveries.append(d)
                    continue

                if not self._is_contact_verified(user, ch):
                    d = NotificationDelivery(
                        notification_id=notif.id,
                        channel=ch,
                        status="SUPPRESSED",
                        suppressed_reason="NO_CONTACT",
                        requested_language=req_lang,
                        rendered_language=ch_lang,
                        fallback_used=ch_fallback,
                        queued_at=now,
                    )
                    self.db.add(d)
                    deliveries.append(d)
                    continue

                if notification_type in muted:
                    d = NotificationDelivery(
                        notification_id=notif.id,
                        channel=ch,
                        status="SUPPRESSED",
                        suppressed_reason="MUTED",
                        requested_language=req_lang,
                        rendered_language=ch_lang,
                        fallback_used=ch_fallback,
                        queued_at=now,
                    )
                    self.db.add(d)
                    deliveries.append(d)
                    continue

                quiet_eta: datetime | None = None
                if not urgent:
                    quiet_eta = next_quiet_end_utc(
                        now_utc=now,
                        quiet_start=setting.quiet_start,
                        quiet_end=setting.quiet_end,
                        tz_name=setting.timezone,
                    )

                d = NotificationDelivery(
                    notification_id=notif.id,
                    channel=ch,
                    status="QUEUED",
                    attempts=0,
                    next_attempt_at=quiet_eta,
                    suppressed_reason="QUIET_HOURS_DEFERRED" if quiet_eta else None,
                    requested_language=req_lang,
                    rendered_language=ch_lang,
                    fallback_used=ch_fallback,
                    queued_at=now,
                )
                self.db.add(d)
                deliveries.append(d)

        self.db.flush()
        for d in deliveries:
            if d.channel != "IN_APP" and d.status == "QUEUED":
                to_dispatch.append((d.id, d.next_attempt_at))

        for del_id, eta in to_dispatch:
            self.delivery_dispatcher(del_id, eta)

        return notif, deliveries

    # ------------------------------------------------------------------
    # User Notification Feed & Read Actions
    # ------------------------------------------------------------------

    def list_my_notifications(
        self,
        *,
        user_id: int,
        unread_only: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> NotificationListResponse:
        page = max(1, page)
        page_size = min(max(1, page_size), 100)

        base_filter = [Notification.user_id == user_id]
        if unread_only:
            base_filter.append(Notification.read_at.is_(None))

        total = int(
            self.db.scalar(select(func.count(Notification.id)).where(*base_filter)) or 0
        )
        unread_count = int(
            self.db.scalar(
                select(func.count(Notification.id)).where(
                    Notification.user_id == user_id, Notification.read_at.is_(None)
                )
            )
            or 0
        )
        rows = list(
            self.db.scalars(
                select(Notification)
                .where(*base_filter)
                .order_by(Notification.created_at.desc(), Notification.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
        )

        items = [
            NotificationItemRead(
                id=r.id,
                notification_type=r.notification_type,
                title=r.title,
                body=r.body,
                entity_type=r.entity_type,
                entity_id=r.entity_id,
                deep_link=r.deep_link
                or (
                    EVENT_SPEC_BY_TYPE[r.notification_type].default_deep_link
                    if r.notification_type in EVENT_SPEC_BY_TYPE
                    else None
                ),
                mandatory=is_mandatory_event(r.notification_type),
                read_at=r.read_at,
                created_at=r.created_at,
            )
            for r in rows
        ]
        return NotificationListResponse(
            items=items,
            total=total,
            unread_count=unread_count,
            page=page,
            page_size=page_size,
        )

    def mark_read(self, *, user_id: int, notification_id: int) -> NotificationItemRead:
        notif = self.db.scalar(
            select(Notification).where(Notification.id == notification_id)
        )
        if notif is None or notif.user_id != user_id:
            raise NotFoundError("Notification not found")
        if notif.read_at is None:
            notif.read_at = datetime.now(UTC)
            self.db.commit()
            self.db.refresh(notif)
        return NotificationItemRead(
            id=notif.id,
            notification_type=notif.notification_type,
            title=notif.title,
            body=notif.body,
            entity_type=notif.entity_type,
            entity_id=notif.entity_id,
            deep_link=notif.deep_link,
            mandatory=is_mandatory_event(notif.notification_type),
            read_at=notif.read_at,
            created_at=notif.created_at,
        )

    def mark_all_read(self, *, user_id: int) -> int:
        rows = list(
            self.db.scalars(
                select(Notification).where(
                    Notification.user_id == user_id, Notification.read_at.is_(None)
                )
            ).all()
        )
        now = datetime.now(UTC)
        for r in rows:
            r.read_at = now
        self.db.commit()
        return len(rows)

    # ------------------------------------------------------------------
    # Per-Channel Contact Verification (Overrides 1)
    # ------------------------------------------------------------------

    def send_contact_verification_code(
        self,
        *,
        user_id: int,
        payload: ContactSendCodeRequest,
        ip: str | None,
        device: str | None,
    ) -> ContactVerificationStatusResponse:
        user = self.db.scalar(select(User).where(User.id == user_id))
        if user is None:
            raise NotFoundError("User not found")

        if payload.contact_type == "EMAIL":
            try:
                checked = _EmailCheckModel(email=payload.contact_value.lower())
            except ValidationError as exc:
                raise BadRequestError("Please enter a valid email address.") from exc
            normalized = str(checked.email).lower()
            clash = self.db.scalar(
                select(User.id).where(User.email == normalized, User.id != user.id)
            )
            if clash is not None:
                raise ConflictError("This email address is already linked to another account.")
            if user.email != normalized:
                user.email = normalized
                invalidate_contact_verification_and_optins(self.db, user, "EMAIL")
            masked = mask_email(normalized) or "***"
        else:
            digits = "".join(ch for ch in payload.contact_value if ch.isdigit())
            if len(digits) < 8 or len(digits) > 15:
                raise BadRequestError("Please enter a valid mobile number (8 to 15 digits).")
            normalized = payload.contact_value.strip()
            clash = self.db.scalar(
                select(User.id).where(User.mobile == normalized, User.id != user.id)
            )
            if clash is not None:
                raise ConflictError("This mobile number is already linked to another account.")
            if user.mobile != normalized:
                user.mobile = normalized
                invalidate_contact_verification_and_optins(self.db, user, "MOBILE")
            masked = mask_mobile(normalized) or "******"

        code = f"{secrets.randbelow(900000) + 100000:06d}"
        now = datetime.now(UTC)
        expires = now + timedelta(minutes=settings.CONTACT_VERIFY_EXPIRE_MINUTES)
        row = ContactVerification(
            user_id=user.id,
            contact_type=payload.contact_type,
            contact_value=normalized,
            code_hash=hash_token(code),
            expires_at=expires,
            attempts=0,
            created_at=now,
        )
        self.db.add(row)
        self.audit.log(
            actor_id=user.id,
            action="CONTACT_VERIFICATION_SENT",
            entity="contact_verification",
            entity_id=None,
            new={"contact_type": payload.contact_type, "masked_target": masked},
            ip=ip,
            device=device,
        )
        self.db.commit()

        # Dispatch ONLY through the existing OTP provider using masked target in logs
        self.otp_provider.send_otp(
            target=normalized,
            code=code,
            purpose=f"CHANNEL_VERIFY_{payload.contact_type}",
        )
        return ContactVerificationStatusResponse(
            contact_type=payload.contact_type,
            masked_target=masked,
            expires_in_minutes=settings.CONTACT_VERIFY_EXPIRE_MINUTES,
            verified_at=None,
        )

    def confirm_contact_verification_code(
        self,
        *,
        user_id: int,
        payload: ContactConfirmCodeRequest,
        ip: str | None,
        device: str | None,
    ) -> ContactVerificationStatusResponse:
        user = self.db.scalar(select(User).where(User.id == user_id))
        if user is None:
            raise NotFoundError("User not found")

        row = self.db.scalar(
            select(ContactVerification)
            .where(
                ContactVerification.user_id == user.id,
                ContactVerification.contact_type == payload.contact_type,
                ContactVerification.verified_at.is_(None),
            )
            .order_by(ContactVerification.id.desc())
            .limit(1)
        )
        if row is None:
            raise BadRequestError("No pending verification challenge found. Request a new code.")

        now = datetime.now(UTC)
        if row.expires_at < now:
            raise BadRequestError("Verification code expired. Please request a new code.")

        if row.attempts >= settings.CONTACT_VERIFY_MAX_ATTEMPTS:
            raise RateLimitError(
                "Maximum verification attempts reached. Request a new verification code."
            )

        row.attempts += 1
        if not constant_time_compare(hash_token(payload.code.strip()), row.code_hash):
            self.db.commit()
            raise BadRequestError("Invalid verification code.")

        expected_val = user.email if payload.contact_type == "EMAIL" else user.mobile
        if expected_val != row.contact_value:
            self.db.commit()
            raise ConflictError("Contact changed after code was issued. Please request a new code.")

        row.verified_at = now
        if payload.contact_type == "EMAIL":
            user.email_verified_at = now
            masked = mask_email(row.contact_value) or "***"
        else:
            user.mobile_verified_at = now
            masked = mask_mobile(row.contact_value) or "******"

        self.audit.log(
            actor_id=user.id,
            action="CONTACT_VERIFIED",
            entity="user",
            entity_id=user.id,
            new={"contact_type": payload.contact_type, "masked_target": masked},
            ip=ip,
            device=device,
        )
        self.db.commit()
        return ContactVerificationStatusResponse(
            contact_type=payload.contact_type,
            masked_target=masked,
            expires_in_minutes=0,
            verified_at=now,
        )

    # ------------------------------------------------------------------
    # Channel Preferences, Quiet Hours Recalculation & Self-Test (Overrides 2, 7, 8)
    # ------------------------------------------------------------------

    def get_preferences(self, *, user_id: int) -> NotificationPreferencesRead:
        user = self.db.scalar(select(User).where(User.id == user_id))
        if user is None:
            raise NotFoundError("User not found")

        setting = self._get_or_init_setting(user_id)
        prefs_rows = list(
            self.db.scalars(
                select(ChannelPreference).where(ChannelPreference.user_id == user_id)
            ).all()
        )
        prefs_map = {p.channel: p for p in prefs_rows}

        # Fetch most recent FAILED delivery per channel for permanent error code visibility.
        failed_rows = list(
            self.db.scalars(
                select(NotificationDelivery)
                .join(Notification, NotificationDelivery.notification_id == Notification.id)
                .where(
                    Notification.user_id == user_id,
                    NotificationDelivery.status == "FAILED",
                )
                .order_by(NotificationDelivery.id.desc())
            ).all()
        )
        latest_fail_by_ch: dict[str, NotificationDelivery] = {}
        for fr in failed_rows:
            if fr.channel not in latest_fail_by_ch:
                latest_fail_by_ch[fr.channel] = fr

        channels_out: list[ChannelPreferenceItemRead] = []
        for ch in EXTERNAL_CHANNELS:
            p = prefs_map.get(ch)
            verified = self._is_contact_verified(user, ch)
            masked = (
                mask_email(user.email)
                if ch == "EMAIL"
                else mask_mobile(user.mobile)
                if ch in {"SMS", "WHATSAPP"}
                else None
            )
            lf = latest_fail_by_ch.get(ch)
            channels_out.append(
                ChannelPreferenceItemRead(
                    channel=ch,
                    opted_in=p.opted_in if p else False,
                    opted_in_at=p.opted_in_at if p else None,
                    version=p.version if p else 1,
                    contact_verified=verified,
                    masked_contact=masked,
                    last_failed_code=lf.last_error_code if lf else None,
                    last_failed_at=lf.queued_at if lf else None,
                )
            )

        return NotificationPreferencesRead(
            email_masked=mask_email(user.email),
            mobile_masked=mask_mobile(user.mobile),
            email_verified_at=user.email_verified_at,
            mobile_verified_at=user.mobile_verified_at,
            channels=channels_out,
            quiet_start=setting.quiet_start.strftime("%H:%M"),
            quiet_end=setting.quiet_end.strftime("%H:%M"),
            timezone=setting.timezone,
            muted_event_types=list(setting.muted_event_types or []),
            mandatory_event_types=sorted(MANDATORY_EVENT_TYPES),
            urgent_event_types=sorted(URGENT_EVENT_TYPES),
            available_event_types=[s.event_type for s in NOTIFICATION_EVENT_SPECS],
        )

    def update_preferences(
        self,
        *,
        user_id: int,
        payload: UpdateNotificationPreferencesRequest,
        ip: str | None,
        device: str | None,
    ) -> NotificationPreferencesRead:
        user = self.db.scalar(select(User).where(User.id == user_id))
        if user is None:
            raise NotFoundError("User not found")

        now = datetime.now(UTC)
        setting = self.db.scalar(
            select(NotificationSetting).where(NotificationSetting.user_id == user_id)
        )
        if setting is None:
            setting = self._get_or_init_setting(user_id)
            self.db.add(setting)
            self.db.flush()

        quiet_changed = False
        if payload.timezone is not None:
            try:
                tz = validate_iana_timezone(payload.timezone)
            except ValueError as exc:
                raise BadRequestError(str(exc)) from exc
            if setting.timezone != tz:
                setting.timezone = tz
                quiet_changed = True
        if payload.quiet_start is not None and setting.quiet_start != payload.quiet_start:
            setting.quiet_start = payload.quiet_start
            quiet_changed = True
        if payload.quiet_end is not None and setting.quiet_end != payload.quiet_end:
            setting.quiet_end = payload.quiet_end
            quiet_changed = True

        if payload.muted_event_types is not None:
            cleaned_mutes: list[str] = []
            for ev_t in payload.muted_event_types:
                if ev_t in MANDATORY_EVENT_TYPES:
                    raise BadRequestError(
                        f"Mandatory event '{ev_t}' cannot be muted."
                    )
                if ev_t not in EVENT_SPEC_BY_TYPE:
                    raise BadRequestError(f"Unknown notification event type: {ev_t}")
                if ev_t not in cleaned_mutes:
                    cleaned_mutes.append(ev_t)
            setting.muted_event_types = cleaned_mutes

        setting.updated_at = now

        if payload.channels is not None:
            for item in payload.channels:
                pref = self.db.scalar(
                    select(ChannelPreference).where(
                        ChannelPreference.user_id == user_id,
                        ChannelPreference.channel == item.channel,
                    )
                )
                if item.opted_in and not self._is_contact_verified(user, item.channel):
                    raise BadRequestError(
                        f"Verify your {item.channel.lower()} contact with a one-time code first."
                    )
                if pref is None:
                    pref = ChannelPreference(
                        user_id=user_id,
                        channel=item.channel,
                        opted_in=item.opted_in,
                        opted_in_at=now if item.opted_in else None,
                        version=1,
                        updated_at=now,
                    )
                    self.db.add(pref)
                else:
                    if pref.opted_in != item.opted_in:
                        pref.opted_in = item.opted_in
                        if item.opted_in:
                            pref.opted_in_at = now
                        pref.version += 1
                    pref.updated_at = now

                # Immediate opt-out enforcement on any QUEUED deliveries
                if not item.opted_in:
                    queued_rows = list(
                        self.db.scalars(
                            select(NotificationDelivery)
                            .join(
                                Notification,
                                NotificationDelivery.notification_id == Notification.id,
                            )
                            .where(
                                Notification.user_id == user_id,
                                NotificationDelivery.channel == item.channel,
                                NotificationDelivery.status == "QUEUED",
                            )
                        ).all()
                    )
                    for qd in queued_rows:
                        qd.status = "SUPPRESSED"
                        qd.suppressed_reason = "NO_OPT_IN"
                        qd.next_attempt_at = None

        re_dispatched: list[tuple[int, datetime | None]] = []
        if quiet_changed:
            deferred_rows = list(
                self.db.scalars(
                    select(NotificationDelivery)
                    .join(Notification, NotificationDelivery.notification_id == Notification.id)
                    .where(
                        Notification.user_id == user_id,
                        NotificationDelivery.channel != "IN_APP",
                        NotificationDelivery.status == "QUEUED",
                    )
                ).all()
            )
            for dr in deferred_rows:
                notif_row = self.db.scalar(
                    select(Notification).where(Notification.id == dr.notification_id)
                )
                if notif_row and is_urgent_event(notif_row.notification_type):
                    continue
                new_eta = next_quiet_end_utc(
                    now_utc=now,
                    quiet_start=setting.quiet_start,
                    quiet_end=setting.quiet_end,
                    tz_name=setting.timezone,
                )
                if new_eta is None:
                    dr.next_attempt_at = now
                    if dr.suppressed_reason == "QUIET_HOURS_DEFERRED":
                        dr.suppressed_reason = None
                    re_dispatched.append((dr.id, None))
                else:
                    dr.next_attempt_at = new_eta
                    dr.suppressed_reason = "QUIET_HOURS_DEFERRED"
                    re_dispatched.append((dr.id, new_eta))

        self.audit.log(
            actor_id=user_id,
            action="NOTIFICATION_PREFERENCES_UPDATED",
            entity="notification_settings",
            entity_id=user_id,
            new={
                "timezone": setting.timezone,
                "quiet_changed": quiet_changed,
                "muted_count": len(setting.muted_event_types or []),
            },
            ip=ip,
            device=device,
        )
        self.db.commit()

        for del_id, eta in re_dispatched:
            self.delivery_dispatcher(del_id, eta)

        return self.get_preferences(user_id=user_id)

    def send_test_notification(
        self,
        *,
        user_id: int,
        ip: str | None,
        device: str | None,
    ) -> NotificationItemRead:
        notif, _ = self.create_notification(
            user_id=user_id,
            notification_type="TEST_NOTIFICATION",
            entity_type="user",
            entity_id=str(user_id),
            deep_link="/notifications/preferences",
        )
        self.audit.log(
            actor_id=user_id,
            action="NOTIFICATION_TEST_SENT",
            entity="notification",
            entity_id=notif.id,
            new={"notification_type": "TEST_NOTIFICATION"},
            ip=ip,
            device=device,
        )
        self.db.commit()
        return NotificationItemRead(
            id=notif.id,
            notification_type=notif.notification_type,
            title=notif.title,
            body=notif.body,
            entity_type=notif.entity_type,
            entity_id=notif.entity_id,
            deep_link=notif.deep_link,
            mandatory=False,
            read_at=notif.read_at,
            created_at=notif.created_at,
        )

    # ------------------------------------------------------------------
    # Delivery Worker Execution (Idempotent, Quiet-Hours Aware, Rate-Limited)
    # ------------------------------------------------------------------

    def dispatch_delivery(
        self, delivery_id: int
    ) -> dict[str, Any]:
        """
        Execute one external delivery attempt inside transaction + row lock.
        Returns dict with status outcome (`SENT`, `SUPPRESSED`, `DEFERRED`, `RETRY`, `FAILED`).
        """
        delivery = self.db.scalar(
            select(NotificationDelivery)
            .where(NotificationDelivery.id == delivery_id)
            .with_for_update()
        )
        if delivery is None:
            return {"outcome": "NOT_FOUND"}

        if delivery.channel == "IN_APP":
            return {"outcome": "SKIPPED_IN_APP"}

        # Idempotent replay protection: never double-send once SENT or ref recorded
        if delivery.status == "SENT" or delivery.provider_message_ref is not None:
            return {"outcome": "ALREADY_SENT"}
        if delivery.status not in {"QUEUED", "FAILED", "SENDING"}:
            return {"outcome": delivery.status}

        notif = self.db.scalar(
            select(Notification).where(Notification.id == delivery.notification_id)
        )
        if notif is None:
            delivery.status = "SUPPRESSED"
            delivery.suppressed_reason = "ADMIN_DISABLED"
            self.db.commit()
            return {"outcome": "SUPPRESSED"}

        user = self.db.scalar(select(User).where(User.id == notif.user_id))
        if user is None or user.status != "ACTIVE":
            delivery.status = "SUPPRESSED"
            delivery.suppressed_reason = "NO_CONTACT"
            self.db.commit()
            return {"outcome": "SUPPRESSED"}

        # Live opt-in check (immediate opt-out takes precedence even for queued tasks)
        pref = self.db.scalar(
            select(ChannelPreference).where(
                ChannelPreference.user_id == user.id,
                ChannelPreference.channel == delivery.channel,
            )
        )
        if pref is None or not pref.opted_in:
            delivery.status = "SUPPRESSED"
            delivery.suppressed_reason = "NO_OPT_IN"
            delivery.next_attempt_at = None
            self.db.commit()
            return {"outcome": "SUPPRESSED", "reason": "NO_OPT_IN"}

        if not self._is_contact_verified(user, delivery.channel):
            delivery.status = "SUPPRESSED"
            delivery.suppressed_reason = "NO_CONTACT"
            delivery.next_attempt_at = None
            self.db.commit()
            return {"outcome": "SUPPRESSED", "reason": "NO_CONTACT"}

        setting = self._get_or_init_setting(user.id)
        if notif.notification_type in set(setting.muted_event_types or []):
            delivery.status = "SUPPRESSED"
            delivery.suppressed_reason = "MUTED"
            delivery.next_attempt_at = None
            self.db.commit()
            return {"outcome": "SUPPRESSED", "reason": "MUTED"}

        now = datetime.now(UTC)
        if not is_urgent_event(notif.notification_type):
            quiet_eta = next_quiet_end_utc(
                now_utc=now,
                quiet_start=setting.quiet_start,
                quiet_end=setting.quiet_end,
                tz_name=setting.timezone,
            )
            if quiet_eta is not None:
                delivery.status = "QUEUED"
                delivery.next_attempt_at = quiet_eta
                delivery.suppressed_reason = "QUIET_HOURS_DEFERRED"
                self.db.commit()
                return {"outcome": "DEFERRED", "eta": quiet_eta.isoformat()}

        # Circuit breaker & external send rate limits
        try:
            rclient = get_redis_client()
            cb_key = f"notify:cb_open:{delivery.channel}"
            if rclient.get(cb_key):
                backoff = min(600, settings.NOTIFY_CIRCUIT_BREAKER_COOLDOWN_SECONDS)
                delivery.status = "QUEUED"
                delivery.next_attempt_at = now + timedelta(seconds=backoff)
                delivery.last_error_code = "CIRCUIT_OPEN"
                self.db.commit()
                return {"outcome": "RETRY", "countdown": backoff}
            if not check_external_delivery_rate_limits(rclient, user_id=user.id):
                backoff = 60
                delivery.status = "QUEUED"
                delivery.next_attempt_at = now + timedelta(seconds=backoff)
                delivery.last_error_code = "RATE_LIMITED"
                self.db.commit()
                return {"outcome": "RETRY", "countdown": backoff}
        except Exception:
            rclient = None

        # Render template cleanly at dispatch time
        req_lang = user.language if user.language in {"en", "ta"} else "en"
        tpl_subj, tpl_body, rendered_lang, fallback_used = self._resolve_template(
            event_type=notif.notification_type,
            channel=delivery.channel,
            requested_language=req_lang,
        )
        delivery.requested_language = req_lang
        delivery.rendered_language = rendered_lang
        delivery.fallback_used = fallback_used
        delivery.suppressed_reason = None
        delivery.status = "SENDING"

        deep_link = notif.deep_link or "/notifications"
        link_url = f"{settings.PUBLIC_APP_BASE_URL.rstrip('/')}{deep_link}"
        rendered_body = render_template_text(
            tpl_body,
            link=link_url,
            date_str=now.strftime("%Y-%m-%d"),
            time_str=now.strftime("%H:%M UTC"),
        )
        rendered_subj = (
            render_template_text(
                tpl_subj,
                link=link_url,
                date_str=now.strftime("%Y-%m-%d"),
                time_str=now.strftime("%H:%M UTC"),
            )
            if tpl_subj
            else None
        )

        target = (
            user.email
            if delivery.channel == "EMAIL"
            else user.mobile
            if delivery.channel in {"SMS", "WHATSAPP"}
            else f"push:{user.id}"
        )

        provider = resolve_channel_provider(delivery.channel)
        res = provider.send(
            delivery_id=delivery.id,
            channel=delivery.channel,
            event_type=notif.notification_type,
            target=target,
            subject=rendered_subj,
            body=rendered_body,
        )
        delivery.attempts += 1

        if res.ok:
            delivery.status = "SENT"
            delivery.provider_message_ref = res.provider_message_ref
            delivery.sent_at = now
            delivery.next_attempt_at = None
            delivery.last_error_code = None
            self.db.commit()
            return {"outcome": "SENT"}

        err_code = (res.error_code or "DELIVERY_FAILED")[:64]
        delivery.last_error_code = err_code

        # Track transient failure count for circuit breaker
        try:
            if rclient is not None and not res.permanent:
                fail_key = f"notify:cb_failures:{delivery.channel}"
                cnt = int(rclient.incr(fail_key))  # type: ignore[arg-type]
                if cnt == 1:
                    rclient.expire(fail_key, 120)
                if cnt >= settings.NOTIFY_CIRCUIT_BREAKER_THRESHOLD:
                    rclient.setex(
                        f"notify:cb_open:{delivery.channel}",
                        settings.NOTIFY_CIRCUIT_BREAKER_COOLDOWN_SECONDS,
                        "1",
                    )
        except Exception:
            pass

        # In production fail-closed unconfigured case -> SUPPRESSED(ADMIN_DISABLED)
        if err_code == "PROVIDER_NOT_CONFIGURED":
            delivery.status = "SUPPRESSED"
            delivery.suppressed_reason = "ADMIN_DISABLED"
            delivery.next_attempt_at = None
            self.db.commit()
            return {"outcome": "SUPPRESSED", "reason": "ADMIN_DISABLED"}

        # Permanent failure (e.g. invalid address) -> FAILED (NEVER clears user opt-in!)
        if res.permanent or delivery.attempts >= settings.NOTIFY_MAX_ATTEMPTS:
            delivery.status = "FAILED"
            delivery.next_attempt_at = None
            self.db.commit()
            return {"outcome": "FAILED", "error_code": err_code}

        # Exponential backoff + jitter
        base = settings.NOTIFY_BASE_BACKOFF_SECONDS * (2 ** (delivery.attempts - 1))
        jitter = random.randint(0, max(1, base // 4))  # noqa: S311
        countdown = min(3600, base + jitter)
        delivery.status = "QUEUED"
        delivery.next_attempt_at = now + timedelta(seconds=countdown)
        self.db.commit()
        return {"outcome": "RETRY", "countdown": countdown}

    # ------------------------------------------------------------------
    # Admin Templates & Masked Delivery Observability (Overrides 6, 9, 10)
    # ------------------------------------------------------------------

    def list_templates_admin(
        self, *, actor_role: str, event_type: str | None = None
    ) -> list[NotificationTemplateRead]:
        if actor_role != "ADMIN":
            raise ForbiddenError("Admin role required")
        ensure_default_templates(self.db)
        self.db.commit()

        q = select(NotificationTemplate).where(NotificationTemplate.active.is_(True))
        if event_type:
            q = q.where(NotificationTemplate.event_type == event_type)
        rows = list(
            self.db.scalars(
                q.order_by(
                    NotificationTemplate.event_type.asc(),
                    NotificationTemplate.channel.asc(),
                    NotificationTemplate.language.asc(),
                )
            ).all()
        )
        out: list[NotificationTemplateRead] = []
        for r in rows:
            try:
                warnings = validate_template_content(
                    channel=r.channel,
                    language=r.language,
                    subject=r.subject,
                    body=r.body,
                )
            except ValueError:
                warnings = []
            out.append(
                NotificationTemplateRead(
                    id=r.id,
                    event_type=r.event_type,
                    channel=r.channel,
                    language=r.language,
                    subject=r.subject,
                    body=r.body,
                    active=r.active,
                    needs_native_review=r.needs_native_review,
                    version=r.version,
                    updated_by=r.updated_by,
                    updated_at=r.updated_at,
                    warnings=warnings,
                )
            )
        return out

    def upsert_template_admin(
        self,
        *,
        actor_id: int,
        actor_role: str,
        event_type: str,
        channel: str,
        language: str,
        payload: UpsertTemplateRequest,
        ip: str | None,
        device: str | None,
    ) -> NotificationTemplateRead:
        if actor_role != "ADMIN":
            raise ForbiddenError("Admin role required")
        if event_type not in EVENT_SPEC_BY_TYPE:
            raise BadRequestError(f"Unknown notification event type: {event_type}")
        if channel not in ALL_CHANNELS or language not in {"en", "ta"}:
            raise BadRequestError("Invalid channel or language")

        try:
            warnings = validate_template_content(
                channel=channel,
                language=language,
                subject=payload.subject,
                body=payload.body,
            )
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc

        ensure_default_templates(self.db)

        existing_active = self.db.scalar(
            select(NotificationTemplate).where(
                NotificationTemplate.event_type == event_type,
                NotificationTemplate.channel == channel,
                NotificationTemplate.language == language,
                NotificationTemplate.active.is_(True),
            )
        )
        max_ver = int(
            self.db.scalar(
                select(func.max(NotificationTemplate.version)).where(
                    NotificationTemplate.event_type == event_type,
                    NotificationTemplate.channel == channel,
                    NotificationTemplate.language == language,
                )
            )
            or 0
        )
        now = datetime.now(UTC)
        old_meta: dict[str, Any] | None = None
        if existing_active is not None:
            old_meta = {
                "template_id": existing_active.id,
                "version": existing_active.version,
                "body_len": len(existing_active.body),
            }
            existing_active.active = False
            self.db.flush()

        new_tpl = NotificationTemplate(
            event_type=event_type,
            channel=channel,
            language=language,
            subject=payload.subject.strip() if payload.subject else None,
            body=payload.body.strip(),
            active=True,
            needs_native_review=payload.needs_native_review,
            version=max_ver + 1,
            updated_by=actor_id,
            updated_at=now,
        )
        self.db.add(new_tpl)
        self.db.flush()
        self.audit.log(
            actor_id=actor_id,
            action="NOTIFICATION_TEMPLATE_UPDATED",
            entity="notification_template",
            entity_id=new_tpl.id,
            old=old_meta,
            new={
                "event_type": event_type,
                "channel": channel,
                "language": language,
                "version": new_tpl.version,
                "body_len": len(new_tpl.body),
            },
            ip=ip,
            device=device,
        )
        self.db.commit()
        self.db.refresh(new_tpl)
        return NotificationTemplateRead(
            id=new_tpl.id,
            event_type=new_tpl.event_type,
            channel=new_tpl.channel,
            language=new_tpl.language,
            subject=new_tpl.subject,
            body=new_tpl.body,
            active=new_tpl.active,
            needs_native_review=new_tpl.needs_native_review,
            version=new_tpl.version,
            updated_by=new_tpl.updated_by,
            updated_at=new_tpl.updated_at,
            warnings=warnings,
        )

    def preview_template_admin(
        self, *, actor_role: str, payload: TemplatePreviewRequest
    ) -> TemplatePreviewResponse:
        if actor_role != "ADMIN":
            raise ForbiddenError("Admin role required")
        try:
            warnings = validate_template_content(
                channel=payload.channel,
                language=payload.language,
                subject=payload.subject,
                body=payload.body,
            )
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc

        body = render_template_text(
            payload.body,
            link=payload.sample_link,
            date_str=payload.sample_date,
            time_str=payload.sample_time,
        )
        subj = (
            render_template_text(
                payload.subject,
                link=payload.sample_link,
                date_str=payload.sample_date,
                time_str=payload.sample_time,
            )
            if payload.subject
            else None
        )
        return TemplatePreviewResponse(subject=subj, body=body, warnings=warnings)

    def list_deliveries_admin(
        self,
        *,
        actor_role: str,
        status_filter: str | None = None,
        channel_filter: str | None = None,
        page: int = 1,
        page_size: int = 30,
    ) -> AdminDeliveriesListResponse:
        """
        Return delivery metadata & counts ONLY with masked contacts.
        Strictly omits template bodies, user in-app titles/bodies, and raw emails/mobiles.
        """
        if actor_role != "ADMIN":
            raise ForbiddenError("Admin role required")

        page = max(1, page)
        page_size = min(max(1, page_size), 100)

        filters: list[Any] = []
        if status_filter:
            filters.append(NotificationDelivery.status == status_filter)
        if channel_filter:
            filters.append(NotificationDelivery.channel == channel_filter)

        total = int(
            self.db.scalar(select(func.count(NotificationDelivery.id)).where(*filters)) or 0
        )

        # Counts aggregates
        status_rows = self.db.execute(
            select(NotificationDelivery.status, func.count(NotificationDelivery.id)).group_by(
                NotificationDelivery.status
            )
        ).all()
        counts_by_status = {str(s): int(c) for s, c in status_rows}
        ch_rows = self.db.execute(
            select(NotificationDelivery.channel, func.count(NotificationDelivery.id)).group_by(
                NotificationDelivery.channel
            )
        ).all()
        counts_by_channel = {str(ch): int(c) for ch, c in ch_rows}

        rows = self.db.execute(
            select(NotificationDelivery, Notification.user_id, User.email, User.mobile)
            .join(Notification, NotificationDelivery.notification_id == Notification.id)
            .join(User, Notification.user_id == User.id)
            .where(*filters)
            .order_by(NotificationDelivery.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()

        items: list[AdminDeliveryRowRead] = []
        for deliv, _uid, email, mobile in rows:
            masked = (
                mask_email(email)
                if deliv.channel == "EMAIL"
                else mask_mobile(mobile)
                if deliv.channel in {"SMS", "WHATSAPP"}
                else mask_contact(deliv.channel, "push")
            )
            items.append(
                AdminDeliveryRowRead(
                    id=deliv.id,
                    notification_id=deliv.notification_id,
                    channel=deliv.channel,
                    status=deliv.status,
                    attempts=deliv.attempts,
                    last_error_code=deliv.last_error_code,
                    suppressed_reason=deliv.suppressed_reason,
                    requested_language=deliv.requested_language,
                    rendered_language=deliv.rendered_language,
                    fallback_used=deliv.fallback_used,
                    masked_target=masked,
                    queued_at=deliv.queued_at,
                    sent_at=deliv.sent_at,
                    next_attempt_at=deliv.next_attempt_at,
                )
            )
        return AdminDeliveriesListResponse(
            items=items,
            total=total,
            counts_by_status=counts_by_status,
            counts_by_channel=counts_by_channel,
        )

    def retry_delivery_admin(
        self,
        *,
        actor_id: int,
        actor_role: str,
        delivery_id: int,
        ip: str | None,
        device: str | None,
    ) -> AdminDeliveryRowRead:
        if actor_role != "ADMIN":
            raise ForbiddenError("Admin role required")
        deliv = self.db.scalar(
            select(NotificationDelivery)
            .where(NotificationDelivery.id == delivery_id)
            .with_for_update()
        )
        if deliv is None:
            raise NotFoundError("Delivery record not found")
        if deliv.status != "FAILED":
            raise ConflictError("Only FAILED deliveries can be retried")

        deliv.status = "QUEUED"
        deliv.attempts = 0
        deliv.last_error_code = None
        deliv.next_attempt_at = datetime.now(UTC)

        self.audit.log(
            actor_id=actor_id,
            action="NOTIFICATION_DELIVERY_RETRIED",
            entity="notification_delivery",
            entity_id=deliv.id,
            new={"channel": deliv.channel, "status": "QUEUED"},
            ip=ip,
            device=device,
        )
        self.db.commit()
        self.db.refresh(deliv)
        self.delivery_dispatcher(deliv.id, None)
        return AdminDeliveryRowRead(
            id=deliv.id,
            notification_id=deliv.notification_id,
            channel=deliv.channel,
            status=deliv.status,
            attempts=deliv.attempts,
            last_error_code=deliv.last_error_code,
            suppressed_reason=deliv.suppressed_reason,
            requested_language=deliv.requested_language,
            rendered_language=deliv.rendered_language,
            fallback_used=deliv.fallback_used,
            masked_target=None,
            queued_at=deliv.queued_at,
            sent_at=deliv.sent_at,
            next_attempt_at=deliv.next_attempt_at,
        )


__all__ = [
    "ALLOWED_PLACEHOLDERS",
    "NotificationService",
    "ensure_default_templates",
    "invalidate_contact_verification_and_optins",
]
