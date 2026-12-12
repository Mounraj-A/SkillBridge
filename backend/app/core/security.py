import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jwt import PyJWTError

from app.core.config import settings
from app.core.exceptions import UnauthorizedError

_PASSWORD_HASHER = PasswordHasher()
_REQUIRED_JWT_CLAIMS = frozenset({"sub", "role", "jti", "iat", "exp"})


@dataclass(frozen=True)
class AccessTokenClaims:
    """Validated JWT access token claims."""

    sub: str
    role: str
    jti: str
    iat: int
    exp: int


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    if not password_hash:
        return False
    try:
        return _PASSWORD_HASHER.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    *,
    subject: int | str,
    role: str,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a short-lived JWT containing only sub, role, jti, iat, and exp."""
    now = datetime.now(UTC)
    delta = expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    exp = now + delta

    payload = {
        "sub": str(subject),
        "role": role,
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> AccessTokenClaims:
    """Validate signature, expiry, and exact claim set of an access JWT."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["sub", "role", "jti", "iat", "exp"]},
        )
    except PyJWTError as exc:
        raise UnauthorizedError("Invalid or expired access token") from exc

    if not isinstance(payload, dict) or set(payload.keys()) != _REQUIRED_JWT_CLAIMS:
        raise UnauthorizedError("Invalid access token claims")

    return AccessTokenClaims(
        sub=str(payload["sub"]),
        role=str(payload["role"]),
        jti=str(payload["jti"]),
        iat=int(payload["iat"]),
        exp=int(payload["exp"]),
    )


def generate_refresh_token() -> str:
    """Generate a high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of an opaque token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def constant_time_compare(left: str, right: str) -> bool:
    """Constant-time string comparison for token and OTP hashes."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def generate_otp_code() -> str:
    """Generate a cryptographically random 6-digit numeric OTP."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp(*, target: str, purpose: str, code: str) -> str:
    """Compute an HMAC-SHA256 digest of an OTP bound to target and purpose."""
    message = f"{target.strip().lower()}:{purpose}:{code.strip()}".encode()
    return hmac.new(
        settings.JWT_SECRET.encode("utf-8"),
        message,
        hashlib.sha256,
    ).hexdigest()


def generate_totp_secret() -> str:
    """Generate a base32 TOTP secret for MFA enrollment."""
    return pyotp.random_base32()


def get_totp_uri(*, secret: str, account_name: str, issuer: str = "SkillBridge AI") -> str:
    """Build an otpauth:// provisioning URI for authenticator apps."""
    return pyotp.TOTP(secret).provisioning_uri(name=account_name, issuer_name=issuer)


def verify_totp_code(*, secret: str, code: str) -> bool:
    """Verify a 6-digit TOTP MFA code with +/- 1 step clock tolerance."""
    cleaned = code.strip()
    if not cleaned:
        return False
    return pyotp.TOTP(secret).verify(cleaned, valid_window=1)
