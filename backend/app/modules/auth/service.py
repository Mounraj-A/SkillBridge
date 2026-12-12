import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
)
from app.core.rbac import CurrentUser
from app.core.security import (
    constant_time_compare,
    create_access_token,
    generate_otp_code,
    generate_refresh_token,
    generate_totp_secret,
    get_totp_uri,
    hash_otp,
    hash_password,
    hash_token,
    verify_password,
    verify_totp_code,
)
from app.modules.audit.service import AuditService
from app.modules.auth.models import OTPCode, RefreshToken
from app.modules.auth.notifier import DevLogNotificationProvider, NotificationProvider
from app.modules.auth.repository import AuthRepository
from app.modules.auth.schemas import (
    AdminCreateUserRequest,
    LoginRequest,
    MFASetupResponse,
    OTPPurpose,
    OTPSendRequest,
    OTPVerifyRequest,
    PasswordForgotRequest,
    PasswordResetRequest,
    RegisterRequest,
    RegisterResponse,
    TokenPairResponse,
    UserRead,
)
from app.modules.users.models import User
from app.modules.workers.models import Consent, WorkerProfile


@dataclass(frozen=True)
class AuthClientMeta:
    """Client network metadata for audit and token records."""

    ip: str | None = None
    device: str | None = None


class AuthService:
    """Authentication, OTP, MFA, token rotation, lockout, and RBAC account lifecycle."""

    def __init__(
        self,
        db: Session,
        *,
        notifier: NotificationProvider | None = None,
    ) -> None:
        self.db = db
        self.repo = AuthRepository(db)
        self.audit = AuditService(db)
        self.notifier = notifier or DevLogNotificationProvider()

    def register_worker(
        self, payload: RegisterRequest, meta: AuthClientMeta
    ) -> RegisterResponse:
        norm_mobile = payload.mobile.strip() if payload.mobile else None
        norm_email = str(payload.email).strip().lower() if payload.email else None

        existing = self.repo.get_user_by_mobile_or_email(
            mobile=norm_mobile,
            email=norm_email,
        )
        if existing is not None:
            self.audit.log(
                actor_id=None,
                action="USER_REGISTER_FAILED",
                entity="user",
                entity_id=None,
                new={"reason": "duplicate_contact"},
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise ConflictError("An account with those contact details already exists")

        worker_role = self.repo.ensure_role("WORKER", "Informal worker / RPL candidate")
        user = User(
            name=payload.name.strip(),
            mobile=norm_mobile,
            email=norm_email,
            password_hash=hash_password(payload.password),
            role_id=worker_role.id,
            role_obj=worker_role,
            status="ACTIVE",
            language=payload.language,
            otp_verified=False,
        )
        self.repo.add_user(user)
        self.db.add(WorkerProfile(user_id=user.id, preferred_language=payload.language))

        if payload.consent_data:
            self.db.add(
                Consent(
                    user_id=user.id,
                    consent_type="DATA",
                    version=payload.consent_version,
                    granted=True,
                    ip=meta.ip,
                    device=meta.device,
                )
            )

        otp_target = norm_mobile or norm_email or ""
        otp_code = self._issue_otp(
            user_id=user.id,
            target=otp_target.lower(),
            purpose="REGISTER_VERIFY",
        )

        self.audit.log(
            actor_id=user.id,
            action="USER_REGISTERED",
            entity="user",
            entity_id=user.id,
            new={"role": "WORKER", "language": user.language},
            ip=meta.ip,
            device=meta.device,
        )
        self.db.commit()
        self.db.refresh(user)

        self.notifier.send_otp(target=otp_target, code=otp_code, purpose="REGISTER_VERIFY")
        return RegisterResponse(
            user=UserRead.model_validate(user),
            otp_sent_to=otp_target,
            message="Registration successful. Please verify your OTP before logging in.",
        )

    def admin_create_user(
        self,
        *,
        admin_user: CurrentUser,
        payload: AdminCreateUserRequest,
        meta: AuthClientMeta,
    ) -> UserRead:
        norm_mobile = payload.mobile.strip() if payload.mobile else None
        norm_email = str(payload.email).strip().lower() if payload.email else None

        existing = self.repo.get_user_by_mobile_or_email(
            mobile=norm_mobile,
            email=norm_email,
        )
        if existing is not None:
            raise ConflictError("An account with those contact details already exists")

        target_role = self.repo.ensure_role(payload.role, f"Platform {payload.role.lower()} role")
        user = User(
            name=payload.name.strip(),
            mobile=norm_mobile,
            email=norm_email,
            password_hash=hash_password(payload.password),
            role_id=target_role.id,
            role_obj=target_role,
            status="ACTIVE",
            language=payload.language,
            otp_verified=True,
        )
        self.repo.add_user(user)
        self.audit.log(
            actor_id=admin_user.id,
            action="ADMIN_USER_CREATED",
            entity="user",
            entity_id=user.id,
            new={"role": target_role.name, "status": user.status},
            ip=meta.ip,
            device=meta.device,
        )
        self.db.commit()
        self.db.refresh(user)
        return UserRead.model_validate(user)

    def login(self, payload: LoginRequest, meta: AuthClientMeta) -> TokenPairResponse:
        user = self.repo.get_user_by_identifier(payload.identifier)
        now = datetime.now(UTC)

        if user is None:
            self.audit.log(
                actor_id=None,
                action="LOGIN_FAILED",
                entity="user",
                entity_id=None,
                new={"reason": "invalid_credentials"},
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise UnauthorizedError("Invalid credentials")

        if user.status != "ACTIVE":
            self.audit.log(
                actor_id=user.id,
                action="LOGIN_FAILED",
                entity="user",
                entity_id=user.id,
                new={"reason": "inactive_account"},
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise UnauthorizedError("Invalid credentials")

        if user.locked_until is not None and user.locked_until > now:
            self.audit.log(
                actor_id=user.id,
                action="LOGIN_BLOCKED_LOCKED",
                entity="user",
                entity_id=user.id,
                new={"locked_until": user.locked_until.isoformat()},
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise ForbiddenError("Account temporarily locked due to failed login attempts")

        if not verify_password(payload.password, user.password_hash):
            user.failed_login_attempts += 1
            locked_now = False
            if user.failed_login_attempts >= settings.AUTH_MAX_FAILED_ATTEMPTS:
                user.locked_until = now + timedelta(minutes=settings.AUTH_LOCKOUT_MINUTES)
                locked_now = True

            self.audit.log(
                actor_id=user.id,
                action="ACCOUNT_LOCKED" if locked_now else "LOGIN_FAILED",
                entity="user",
                entity_id=user.id,
                new={
                    "reason": "invalid_credentials",
                    "failed_attempts": user.failed_login_attempts,
                },
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise UnauthorizedError("Invalid credentials")

        skip_otp = (
            settings.SKIP_OTP_VERIFICATION
            and settings.ENVIRONMENT.strip().lower() in {"development", "test"}
        )
        if not user.otp_verified and not skip_otp:
            self.audit.log(
                actor_id=user.id,
                action="LOGIN_BLOCKED_UNVERIFIED",
                entity="user",
                entity_id=user.id,
                new={"otp_verified": False},
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise ForbiddenError("Account OTP verification is required before login")

        if user.role in {"ADMIN", "ASSESSOR", "AWARDING_REVIEWER"} and (
            user.mfa_enabled or settings.REQUIRE_ADMIN_ASSESSOR_MFA
        ):
            if not user.mfa_secret:
                raise ForbiddenError("MFA enrollment is required for this account")
            if not payload.totp_code or not verify_totp_code(
                secret=user.mfa_secret,
                code=payload.totp_code,
            ):
                self.audit.log(
                    actor_id=user.id,
                    action="LOGIN_FAILED_MFA",
                    entity="user",
                    entity_id=user.id,
                    new={"reason": "invalid_or_missing_totp"},
                    ip=meta.ip,
                    device=meta.device,
                )
                self.db.commit()
                raise UnauthorizedError("Valid MFA code is required")

        user.failed_login_attempts = 0
        user.locked_until = None
        token_pair = self._issue_token_pair(
            user=user,
            family_id=uuid.uuid4().hex,
            meta=meta,
            action="LOGIN_SUCCEEDED",
        )
        return token_pair

    def refresh(self, raw_refresh_token: str, meta: AuthClientMeta) -> TokenPairResponse:
        token_hash = hash_token(raw_refresh_token)
        existing = self.repo.get_refresh_token_by_hash(token_hash)
        now = datetime.now(UTC)

        if existing is None or not constant_time_compare(existing.token_hash, token_hash):
            self.audit.log(
                actor_id=None,
                action="REFRESH_TOKEN_INVALID",
                entity="refresh_token",
                entity_id=None,
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise UnauthorizedError("Invalid or expired refresh token")

        if existing.revoked_at is not None:
            # Refresh token reuse detected -> revoke entire token family immediately.
            self.repo.revoke_token_family(existing.family_id, revoked_at=now)
            self.audit.log(
                actor_id=existing.user_id,
                action="REFRESH_TOKEN_REUSE_DETECTED",
                entity="refresh_token",
                entity_id=existing.id,
                new={"family_id": existing.family_id},
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise UnauthorizedError("Refresh token reuse detected; session family revoked")

        if existing.expires_at <= now:
            existing.revoked_at = now
            self.audit.log(
                actor_id=existing.user_id,
                action="REFRESH_TOKEN_EXPIRED",
                entity="refresh_token",
                entity_id=existing.id,
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise UnauthorizedError("Invalid or expired refresh token")

        user = self.repo.get_user_by_id(existing.user_id)
        if user is None or user.status != "ACTIVE":
            self.repo.revoke_token_family(existing.family_id, revoked_at=now)
            self.db.commit()
            raise UnauthorizedError("User not found or inactive")

        raw_new_refresh = generate_refresh_token()
        new_hash = hash_token(raw_new_refresh)
        existing.revoked_at = now
        existing.replaced_by_hash = new_hash

        return self._issue_token_pair(
            user=user,
            family_id=existing.family_id,
            meta=meta,
            action="REFRESH_TOKEN_ROTATED",
            prebuilt_refresh=(raw_new_refresh, new_hash),
        )

    def logout(self, raw_refresh_token: str, meta: AuthClientMeta) -> None:
        token_hash = hash_token(raw_refresh_token)
        existing = self.repo.get_refresh_token_by_hash(token_hash)
        now = datetime.now(UTC)
        if existing is not None and existing.revoked_at is None:
            existing.revoked_at = now
            self.audit.log(
                actor_id=existing.user_id,
                action="USER_LOGGED_OUT",
                entity="refresh_token",
                entity_id=existing.id,
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()

    def send_otp(self, payload: OTPSendRequest, meta: AuthClientMeta) -> None:
        target = payload.target.strip()
        user = self.repo.get_user_by_identifier(target)
        code = self._issue_otp(
            user_id=user.id if user else None,
            target=target.lower(),
            purpose=payload.purpose,
        )
        self.audit.log(
            actor_id=user.id if user else None,
            action="OTP_SENT",
            entity="otp_code",
            entity_id=user.id if user else None,
            new={"purpose": payload.purpose},
            ip=meta.ip,
            device=meta.device,
        )
        self.db.commit()
        self.notifier.send_otp(target=target, code=code, purpose=payload.purpose)

    def verify_otp(self, payload: OTPVerifyRequest, meta: AuthClientMeta) -> None:
        self._verify_otp_internal(
            target=payload.target.strip().lower(),
            purpose=payload.purpose,
            code=payload.code,
            meta=meta,
            mark_user_verified=True,
        )

    def forgot_password(self, payload: PasswordForgotRequest, meta: AuthClientMeta) -> None:
        user = self.repo.get_user_by_identifier(payload.identifier)
        target = payload.identifier.strip()
        if user is not None and user.status == "ACTIVE":
            code = self._issue_otp(
                user_id=user.id,
                target=target.lower(),
                purpose="PASSWORD_RESET",
            )
            self.audit.log(
                actor_id=user.id,
                action="PASSWORD_RESET_REQUESTED",
                entity="user",
                entity_id=user.id,
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            self.notifier.send_otp(target=target, code=code, purpose="PASSWORD_RESET")
        else:
            self.audit.log(
                actor_id=None,
                action="PASSWORD_RESET_REQUESTED_UNKNOWN",
                entity="user",
                entity_id=None,
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()

    def reset_password(self, payload: PasswordResetRequest, meta: AuthClientMeta) -> None:
        target = payload.identifier.strip().lower()
        otp = self._verify_otp_internal(
            target=target,
            purpose="PASSWORD_RESET",
            code=payload.code,
            meta=meta,
            mark_user_verified=False,
        )
        user = self.repo.get_user_by_identifier(payload.identifier)
        if user is None:
            raise BadRequestError("Invalid password reset request")

        now = datetime.now(UTC)
        user.password_hash = hash_password(payload.new_password)
        user.failed_login_attempts = 0
        user.locked_until = None
        self.repo.revoke_all_user_tokens(user.id, revoked_at=now)
        self.audit.log(
            actor_id=user.id,
            action="PASSWORD_RESET_COMPLETED",
            entity="user",
            entity_id=user.id,
            new={"otp_id": otp.id},
            ip=meta.ip,
            device=meta.device,
        )
        self.db.commit()

    def setup_mfa(self, current_user: CurrentUser, meta: AuthClientMeta) -> MFASetupResponse:
        if current_user.role not in {"ADMIN", "ASSESSOR", "AWARDING_REVIEWER"}:
            raise ForbiddenError(
                "MFA enrollment is restricted to ADMIN, ASSESSOR, and AWARDING_REVIEWER accounts"
            )

        user = self.repo.get_user_by_id(current_user.id)
        if user is None:
            raise NotFoundError("User not found")

        secret = generate_totp_secret()
        user.mfa_secret = secret
        user.mfa_enabled = False
        self.audit.log(
            actor_id=user.id,
            action="MFA_SETUP_INITIATED",
            entity="user",
            entity_id=user.id,
            ip=meta.ip,
            device=meta.device,
        )
        self.db.commit()
        account_label = user.email or user.mobile or f"user-{user.id}"
        return MFASetupResponse(
            secret=secret,
            provisioning_uri=get_totp_uri(secret=secret, account_name=account_label),
        )

    def confirm_mfa(
        self, current_user: CurrentUser, code: str, meta: AuthClientMeta
    ) -> None:
        user = self.repo.get_user_by_id(current_user.id)
        if user is None or not user.mfa_secret:
            raise BadRequestError("MFA setup has not been initiated")
        if not verify_totp_code(secret=user.mfa_secret, code=code):
            raise UnauthorizedError("Invalid MFA code")

        user.mfa_enabled = True
        self.audit.log(
            actor_id=user.id,
            action="MFA_ENABLED",
            entity="user",
            entity_id=user.id,
            ip=meta.ip,
            device=meta.device,
        )
        self.db.commit()

    def _issue_otp(self, *, user_id: int | None, target: str, purpose: OTPPurpose) -> str:
        raw_code = generate_otp_code()
        otp = OTPCode(
            user_id=user_id,
            target=target,
            purpose=purpose,
            code_hash=hash_otp(target=target, purpose=purpose, code=raw_code),
            expires_at=datetime.now(UTC) + timedelta(minutes=settings.OTP_EXPIRE_MINUTES),
            attempts=0,
            max_attempts=settings.OTP_MAX_ATTEMPTS,
        )
        self.repo.add_otp_code(otp)
        return raw_code

    def _verify_otp_internal(
        self,
        *,
        target: str,
        purpose: OTPPurpose,
        code: str,
        meta: AuthClientMeta,
        mark_user_verified: bool,
    ) -> OTPCode:
        otp = self.repo.get_latest_active_otp(target=target, purpose=purpose)
        now = datetime.now(UTC)

        if otp is None:
            raise BadRequestError("Invalid or expired OTP")

        if otp.expires_at <= now:
            self.audit.log(
                actor_id=otp.user_id,
                action="OTP_VERIFY_EXPIRED",
                entity="otp_code",
                entity_id=otp.id,
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise BadRequestError("Invalid or expired OTP")

        if otp.attempts >= otp.max_attempts:
            raise BadRequestError("Maximum OTP attempts exceeded")

        expected_hash = hash_otp(target=target, purpose=purpose, code=code)
        if not constant_time_compare(otp.code_hash, expected_hash):
            otp.attempts += 1
            self.audit.log(
                actor_id=otp.user_id,
                action="OTP_VERIFY_FAILED",
                entity="otp_code",
                entity_id=otp.id,
                new={"attempts": otp.attempts},
                ip=meta.ip,
                device=meta.device,
            )
            self.db.commit()
            raise BadRequestError("Invalid or expired OTP")

        otp.consumed_at = now
        if mark_user_verified and otp.user_id is not None:
            user = self.repo.get_user_by_id(otp.user_id)
            if user is not None:
                user.otp_verified = True

        self.audit.log(
            actor_id=otp.user_id,
            action="OTP_VERIFIED",
            entity="otp_code",
            entity_id=otp.id,
            new={"purpose": purpose},
            ip=meta.ip,
            device=meta.device,
        )
        self.db.commit()
        return otp

    def _issue_token_pair(
        self,
        *,
        user: User,
        family_id: str,
        meta: AuthClientMeta,
        action: str,
        prebuilt_refresh: tuple[str, str] | None = None,
    ) -> TokenPairResponse:
        now = datetime.now(UTC)
        raw_refresh, refresh_hash = (
            prebuilt_refresh
            if prebuilt_refresh is not None
            else (lambda t: (t, hash_token(t)))(generate_refresh_token())
        )
        refresh_record = RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash,
            family_id=family_id,
            expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
            ip=meta.ip,
            device=meta.device,
        )
        self.repo.add_refresh_token(refresh_record)

        access_token = create_access_token(subject=user.id, role=user.role)
        self.audit.log(
            actor_id=user.id,
            action=action,
            entity="user",
            entity_id=user.id,
            new={"role": user.role, "family_id": family_id},
            ip=meta.ip,
            device=meta.device,
        )
        self.db.commit()

        return TokenPairResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            token_type="bearer",
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            user=UserRead.model_validate(user),
        )
