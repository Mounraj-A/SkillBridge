"""Pluggable external notification delivery providers (Email, SMS, WhatsApp, Push) & masking."""

from __future__ import annotations

import logging
import smtplib
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger("skillbridge.notifications.delivery")


def mask_email(email: str | None) -> str | None:
    """Mask email address for UI/admin/logging (e.g. a***@example.com)."""
    if not email or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    if not local:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


def mask_mobile(mobile: str | None) -> str | None:
    """Mask mobile number preserving at most the trailing 4 digits."""
    if not mobile:
        return None
    digits = "".join(ch for ch in mobile if ch.isdigit())
    if len(digits) <= 4:
        return "******"
    return f"{'*' * max(6, len(digits) - 4)}{digits[-4:]}"


def mask_contact(channel: str, contact: str | None) -> str | None:
    """Return masked target suitable for the channel."""
    if not contact:
        return None
    if channel == "EMAIL":
        return mask_email(contact)
    if channel in {"SMS", "WHATSAPP"}:
        return mask_mobile(contact)
    return "push-device"


@dataclass(frozen=True)
class DeliveryAttemptResult:
    """Outcome of a single external provider dispatch attempt."""

    ok: bool
    provider_message_ref: str | None = None
    error_code: str | None = None
    permanent: bool = False


class ExternalChannelProvider(Protocol):
    """Protocol implemented by all external delivery providers."""

    def send(
        self,
        *,
        delivery_id: int,
        channel: str,
        event_type: str,
        target: str | None,
        subject: str | None,
        body: str,
    ) -> DeliveryAttemptResult:
        """Dispatch a single content-free external notification."""
        ...


class DevConsoleChannelProvider:
    """
    Development & test external provider.
    Logs strictly delivery metadata + masked target (NEVER raw contact details or message PII).
    """

    def send(
        self,
        *,
        delivery_id: int,
        channel: str,
        event_type: str,
        target: str | None,
        subject: str | None,
        body: str,
    ) -> DeliveryAttemptResult:
        _ = (subject, body)
        masked = mask_contact(channel, target)
        if channel in {"EMAIL", "SMS", "WHATSAPP"} and not target:
            return DeliveryAttemptResult(
                ok=False, error_code="NO_CONTACT", permanent=True
            )
        if channel == "EMAIL" and target and "@" not in target:
            return DeliveryAttemptResult(
                ok=False, error_code="INVALID_ADDRESS", permanent=True
            )
        ref = f"dev-{channel.lower()}-{uuid.uuid4().hex[:12]}"
        logger.info(
            "DEV channel notification sent",
            extra={
                "deliveryId": delivery_id,
                "channel": channel,
                "eventType": event_type,
                "maskedTarget": masked,
                "providerRef": ref,
            },
        )
        return DeliveryAttemptResult(ok=True, provider_message_ref=ref)


class SmtpPlainTextEmailProvider:
    """Plain-text-only SMTP email delivery adapter."""

    def send(
        self,
        *,
        delivery_id: int,
        channel: str,
        event_type: str,
        target: str | None,
        subject: str | None,
        body: str,
    ) -> DeliveryAttemptResult:
        _ = (channel, event_type)
        if not target or "@" not in target:
            return DeliveryAttemptResult(
                ok=False, error_code="INVALID_ADDRESS", permanent=True
            )
        if not settings.NOTIFY_SMTP_HOST.strip():
            logger.error(
                "SMTP email provider unconfigured in non-dev mode",
                extra={"deliveryId": delivery_id, "errorCode": "PROVIDER_UNCONFIGURED"},
            )
            return DeliveryAttemptResult(
                ok=False, error_code="PROVIDER_UNCONFIGURED", permanent=True
            )

        msg = EmailMessage()
        msg["From"] = settings.NOTIFY_SMTP_FROM
        msg["To"] = target
        msg["Subject"] = (subject or "SkillBridge notification").replace("\r", "").replace("\n", "")
        msg.set_content(body, subtype="plain", charset="utf-8")

        try:
            with smtplib.SMTP(
                settings.NOTIFY_SMTP_HOST, settings.NOTIFY_SMTP_PORT, timeout=15
            ) as s:
                if settings.NOTIFY_SMTP_USE_TLS:
                    s.starttls()
                if settings.NOTIFY_SMTP_USERNAME:
                    s.login(settings.NOTIFY_SMTP_USERNAME, settings.NOTIFY_SMTP_PASSWORD)
                s.send_message(msg)
            return DeliveryAttemptResult(
                ok=True, provider_message_ref=f"smtp-{uuid.uuid4().hex[:12]}"
            )
        except smtplib.SMTPRecipientsRefused:
            return DeliveryAttemptResult(
                ok=False, error_code="INVALID_ADDRESS", permanent=True
            )
        except Exception:
            logger.warning(
                "Transient SMTP delivery failure",
                extra={"deliveryId": delivery_id, "errorCode": "SMTP_TRANSIENT_ERROR"},
            )
            return DeliveryAttemptResult(
                ok=False, error_code="SMTP_TRANSIENT_ERROR", permanent=False
            )


class FailClosedUnconfiguredProvider:
    """
    Production fail-closed adapter for SMS/WhatsApp/Push when vendor keys are not configured.
    Adapters for Twilio/MSG91/FCM read env vars in production deployment; no keys stored in repo.
    """

    def send(
        self,
        *,
        delivery_id: int,
        channel: str,
        event_type: str,
        target: str | None,
        subject: str | None,
        body: str,
    ) -> DeliveryAttemptResult:
        _ = (target, subject, body)
        logger.error(
            "Production external notification channel blocked: provider not configured",
            extra={
                "deliveryId": delivery_id,
                "channel": channel,
                "eventType": event_type,
                "errorCode": "ADMIN_DISABLED",
            },
        )
        return DeliveryAttemptResult(
            ok=False, error_code="PROVIDER_NOT_CONFIGURED", permanent=True
        )


def resolve_channel_provider(channel: str) -> ExternalChannelProvider:
    """
    Select channel delivery provider strictly by environment & configuration.
    Dev/test always use DevConsoleChannelProvider unless NOTIFY_PROVIDER explicitly specifies SMTP.
    Production fails closed to FailClosedUnconfiguredProvider if keys/host are absent.
    """
    env = settings.ENVIRONMENT.strip().lower()
    mode = settings.NOTIFY_PROVIDER.strip().lower()

    if channel == "EMAIL" and mode == "smtp":
        return SmtpPlainTextEmailProvider()

    if env != "production" and mode in {"dev", ""}:
        return DevConsoleChannelProvider()

    if channel == "EMAIL":
        if settings.NOTIFY_SMTP_HOST.strip():
            return SmtpPlainTextEmailProvider()
        return FailClosedUnconfiguredProvider()

    if channel == "SMS":
        if settings.NOTIFY_SMS_PROVIDER.strip() and settings.NOTIFY_SMS_API_KEY.strip():
            # Future Twilio/MSG91 HTTP adapter hooks in here via env credentials only.
            return FailClosedUnconfiguredProvider()
        return FailClosedUnconfiguredProvider()

    if channel == "WHATSAPP":
        if (
            settings.NOTIFY_WHATSAPP_PROVIDER.strip()
            and settings.NOTIFY_WHATSAPP_API_KEY.strip()
        ):
            return FailClosedUnconfiguredProvider()
        return FailClosedUnconfiguredProvider()

    if channel == "PUSH":
        if settings.NOTIFY_PUSH_PROVIDER_URL.strip():
            return FailClosedUnconfiguredProvider()
        return FailClosedUnconfiguredProvider()

    return FailClosedUnconfiguredProvider()
