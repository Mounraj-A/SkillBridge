from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

OTPPurpose = Literal["REGISTER_VERIFY", "LOGIN_OTP", "PASSWORD_RESET"]


class RegisterRequest(BaseModel):
    """Worker self-registration payload (role cannot be specified; always WORKER)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    mobile: str | None = Field(default=None, min_length=6, max_length=32)
    email: EmailStr | None = None
    password: str = Field(min_length=8, max_length=128)
    language: str = Field(default="en", min_length=2, max_length=16)
    consent_data: bool = False
    consent_version: str = Field(default="1.0", min_length=1, max_length=32)

    @model_validator(mode="after")
    def require_contact_channel(self) -> "RegisterRequest":
        if not self.mobile and not self.email:
            raise ValueError("Either mobile or email must be provided")
        return self


class LoginRequest(BaseModel):
    """Login via mobile or email + password (+ TOTP code when MFA is enabled)."""

    model_config = ConfigDict(extra="forbid")

    identifier: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)
    totp_code: str | None = Field(default=None, min_length=6, max_length=10)


class RefreshRequest(BaseModel):
    """Rotate refresh token."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutRequest(BaseModel):
    """Revoke refresh token on logout."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=16, max_length=512)


class OTPSendRequest(BaseModel):
    """Send an OTP code to a mobile number or email address."""

    model_config = ConfigDict(extra="forbid")

    target: str = Field(min_length=3, max_length=255)
    purpose: OTPPurpose = "REGISTER_VERIFY"


class OTPVerifyRequest(BaseModel):
    """Verify an OTP code."""

    model_config = ConfigDict(extra="forbid")

    target: str = Field(min_length=3, max_length=255)
    purpose: OTPPurpose = "REGISTER_VERIFY"
    code: str = Field(min_length=4, max_length=12)


class PasswordForgotRequest(BaseModel):
    """Initiate password reset without revealing account existence."""

    model_config = ConfigDict(extra="forbid")

    identifier: str = Field(min_length=3, max_length=255)


class PasswordResetRequest(BaseModel):
    """Complete password reset using an OTP code."""

    model_config = ConfigDict(extra="forbid")

    identifier: str = Field(min_length=3, max_length=255)
    code: str = Field(min_length=4, max_length=12)
    new_password: str = Field(min_length=8, max_length=128)


class MFAConfirmRequest(BaseModel):
    """Confirm TOTP MFA enrollment with an authenticator code."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=10)


class AdminCreateUserRequest(BaseModel):
    """Admin-only payload to create an ASSESSOR, ADMIN, or AWARDING_REVIEWER account."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    mobile: str | None = Field(default=None, min_length=6, max_length=32)
    email: EmailStr | None = None
    password: str = Field(min_length=8, max_length=128)
    role: Literal["ASSESSOR", "ADMIN", "AWARDING_REVIEWER"]
    language: str = Field(default="en", min_length=2, max_length=16)

    @model_validator(mode="after")
    def require_contact_channel(self) -> "AdminCreateUserRequest":
        if not self.mobile and not self.email:
            raise ValueError("Either mobile or email must be provided")
        return self


class UserRead(BaseModel):
    """Public user summary (never exposes password_hash or mfa_secret)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    mobile: str | None
    email: str | None
    role: str
    status: str
    language: str
    otp_verified: bool
    mfa_enabled: bool
    created_at: datetime


class TokenPairResponse(BaseModel):
    """Access JWT and opaque refresh token returned on login/refresh."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserRead


class RegisterResponse(BaseModel):
    """Response returned on worker self-registration."""

    user: UserRead
    otp_sent_to: str
    message: str


class MessageResponse(BaseModel):
    """Generic confirmation payload."""

    message: str


class MFASetupResponse(BaseModel):
    """TOTP secret and otpauth URI for MFA enrollment."""

    secret: str
    provisioning_uri: str
