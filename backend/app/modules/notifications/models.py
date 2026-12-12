from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALL_CHANNELS = ("IN_APP", "EMAIL", "SMS", "WHATSAPP", "PUSH")
EXTERNAL_CHANNELS = ("EMAIL", "SMS", "WHATSAPP", "PUSH")
ALL_DELIVERY_STATUSES = ("QUEUED", "SENDING", "SENT", "FAILED", "SUPPRESSED")
ALL_SUPPRESSED_REASONS = (
    "NO_OPT_IN",
    "MUTED",
    "QUIET_HOURS_DEFERRED",
    "NO_CONTACT",
    "ADMIN_DISABLED",
)


class ContactVerification(Base):
    """Per-channel contact verification challenge record (stores hashed OTP only)."""

    __tablename__ = "contact_verifications"
    __table_args__ = (
        CheckConstraint(
            "contact_type IN ('EMAIL', 'MOBILE')",
            name="contact_verification_type_enum",
        ),
        CheckConstraint("attempts >= 0", name="contact_verification_attempts_non_neg"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_type: Mapped[str] = mapped_column(String(16), nullable=False)
    contact_value: Mapped[str] = mapped_column(String(255), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class NotificationTemplate(Base):
    """Versioned content-free notification templates per event, channel, and language."""

    __tablename__ = "notification_templates"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('IN_APP', 'EMAIL', 'SMS', 'WHATSAPP', 'PUSH')",
            name="notification_template_channel_enum",
        ),
        CheckConstraint(
            "language IN ('en', 'ta')",
            name="notification_template_lang_enum",
        ),
        CheckConstraint("version >= 1", name="notification_template_version_pos"),
        UniqueConstraint(
            "event_type",
            "channel",
            "language",
            "version",
            name="uq_notification_templates_version",
        ),
        Index(
            "uq_notification_templates_active",
            "event_type",
            "channel",
            "language",
            unique=True,
            postgresql_where=text("active IS TRUE"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    language: Mapped[str] = mapped_column(String(8), nullable=False, default="en")
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    needs_native_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class ChannelPreference(Base):
    """Explicit opt-in state per user and external notification channel."""

    __tablename__ = "channel_preferences"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('EMAIL', 'SMS', 'WHATSAPP', 'PUSH')",
            name="channel_preference_channel_enum",
        ),
        UniqueConstraint("user_id", "channel", name="uq_channel_preferences_user_channel"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    opted_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    opted_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class NotificationSetting(Base):
    """Per-user quiet hours, IANA timezone, and non-mandatory muted event types."""

    __tablename__ = "notification_settings"

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    quiet_start: Mapped[time] = mapped_column(
        Time, nullable=False, default=lambda: time(21, 0)
    )
    quiet_end: Mapped[time] = mapped_column(
        Time, nullable=False, default=lambda: time(7, 0)
    )
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Kolkata"
    )
    muted_event_types: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class NotificationDelivery(Base):
    """Per-channel delivery record & retry state (zero contact PII or message bodies)."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('IN_APP', 'EMAIL', 'SMS', 'WHATSAPP', 'PUSH')",
            name="notification_delivery_channel_enum",
        ),
        CheckConstraint(
            "status IN ('QUEUED', 'SENDING', 'SENT', 'FAILED', 'SUPPRESSED')",
            name="notification_delivery_status_enum",
        ),
        CheckConstraint(
            "suppressed_reason IS NULL OR suppressed_reason IN "
            "('NO_OPT_IN', 'MUTED', 'QUIET_HOURS_DEFERRED', 'NO_CONTACT', 'ADMIN_DISABLED')",
            name="notification_delivery_suppressed_enum",
        ),
        UniqueConstraint(
            "notification_id", "channel", name="uq_notification_delivery_notif_channel"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    notification_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("notifications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_message_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    suppressed_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    requested_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    rendered_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def metadata_dict(self) -> dict[str, Any]:
        """Return safe delivery metadata excluding PII."""
        return {
            "id": self.id,
            "notification_id": self.notification_id,
            "channel": self.channel,
            "status": self.status,
            "attempts": self.attempts,
            "last_error_code": self.last_error_code,
            "suppressed_reason": self.suppressed_reason,
            "requested_language": self.requested_language,
            "rendered_language": self.rendered_language,
            "fallback_used": self.fallback_used,
        }
