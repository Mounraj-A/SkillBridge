import logging
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger("skillbridge.notifications.dev")


class NotificationProvider(Protocol):
    """Pluggable interface for delivering OTP and account notifications."""

    def send_otp(self, *, target: str, code: str, purpose: str) -> None:
        """Deliver an OTP code to a user's mobile or email."""
        ...

    def send_account_notice(self, *, target: str, subject: str, body: str) -> None:
        """Deliver an informational security/account notice."""
        ...


def _mask_target(target: str) -> str:
    if "@" in target:
        local, dom = target.split("@", 1)
        return f"{local[0]}***@{dom}" if local else f"***@{dom}"
    digits = "".join(ch for ch in target if ch.isdigit())
    if len(digits) <= 4:
        return "******"
    return f"{'*' * max(6, len(digits) - 4)}{digits[-4:]}"


class DevLogNotificationProvider:
    """Development provider; logs OTPs only in development mode (masked target)."""

    def send_otp(self, *, target: str, code: str, purpose: str) -> None:
        masked = _mask_target(target)
        if settings.ENVIRONMENT.strip().lower() == "development":
            logger.info(
                "DEV OTP dispatched",
                extra={"maskedTarget": masked, "purpose": purpose, "otpCode": code},
            )
        else:
            logger.info(
                "OTP dispatched",
                extra={"maskedTarget": masked, "purpose": purpose},
            )

    def send_account_notice(self, *, target: str, subject: str, body: str) -> None:
        _ = body
        logger.info(
            "Account notification dispatched",
            extra={"maskedTarget": _mask_target(target), "subject": subject},
        )
