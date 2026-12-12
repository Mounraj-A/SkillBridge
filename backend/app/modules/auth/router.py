from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.rate_limit import enforce_auth_rate_limit
from app.core.rbac import CurrentUser, get_current_user, require_roles
from app.core.responses import Envelope, success_response
from app.db.session import get_db
from app.modules.auth.schemas import (
    AdminCreateUserRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    MFAConfirmRequest,
    MFASetupResponse,
    OTPSendRequest,
    OTPVerifyRequest,
    PasswordForgotRequest,
    PasswordResetRequest,
    RefreshRequest,
    RegisterRequest,
    RegisterResponse,
    TokenPairResponse,
    UserRead,
)
from app.modules.auth.service import AuthClientMeta, AuthService

auth_router = APIRouter(prefix="/auth", tags=["Auth"])
admin_users_router = APIRouter(prefix="/admin/users", tags=["Admin Users"])


def _meta(request: Request) -> AuthClientMeta:
    ip = request.client.host if request.client else None
    device = request.headers.get("User-Agent")
    return AuthClientMeta(ip=ip, device=device)


@auth_router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[RegisterResponse],
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def register(
    request: Request,
    payload: RegisterRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AuthService(db).register_worker(payload, _meta(request))
    return success_response(res.model_dump())


@auth_router.post(
    "/login",
    response_model=Envelope[TokenPairResponse],
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def login(
    request: Request,
    payload: LoginRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AuthService(db).login(payload, _meta(request))
    return success_response(res.model_dump())


@auth_router.post(
    "/refresh",
    response_model=Envelope[TokenPairResponse],
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def refresh(
    request: Request,
    payload: RefreshRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AuthService(db).refresh(payload.refresh_token, _meta(request))
    return success_response(res.model_dump())


@auth_router.post("/logout", response_model=Envelope[MessageResponse])
def logout(
    request: Request,
    payload: LogoutRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    AuthService(db).logout(payload.refresh_token, _meta(request))
    return success_response(MessageResponse(message="Logged out successfully").model_dump())


@auth_router.post(
    "/otp/send",
    response_model=Envelope[MessageResponse],
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def send_otp(
    request: Request,
    payload: OTPSendRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    AuthService(db).send_otp(payload, _meta(request))
    return success_response(MessageResponse(message="OTP dispatched").model_dump())


@auth_router.post(
    "/otp/verify",
    response_model=Envelope[MessageResponse],
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def verify_otp(
    request: Request,
    payload: OTPVerifyRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    AuthService(db).verify_otp(payload, _meta(request))
    return success_response(MessageResponse(message="OTP verified successfully").model_dump())


@auth_router.post(
    "/password/forgot",
    response_model=Envelope[MessageResponse],
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def forgot_password(
    request: Request,
    payload: PasswordForgotRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    AuthService(db).forgot_password(payload, _meta(request))
    return success_response(
        MessageResponse(
            message="If an account matches those details, a password reset code has been sent."
        ).model_dump()
    )


@auth_router.post(
    "/password/reset",
    response_model=Envelope[MessageResponse],
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def reset_password(
    request: Request,
    payload: PasswordResetRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    AuthService(db).reset_password(payload, _meta(request))
    return success_response(MessageResponse(message="Password reset successfully").model_dump())


@auth_router.post("/mfa/setup", response_model=Envelope[MFASetupResponse])
def setup_mfa(
    request: Request,
    current_user: Annotated[
        CurrentUser, Depends(require_roles("ADMIN", "ASSESSOR", "AWARDING_REVIEWER"))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    res = AuthService(db).setup_mfa(current_user, _meta(request))
    return success_response(res.model_dump())


@auth_router.post("/mfa/confirm", response_model=Envelope[MessageResponse])
def confirm_mfa(
    request: Request,
    payload: MFAConfirmRequest,
    current_user: Annotated[
        CurrentUser, Depends(require_roles("ADMIN", "ASSESSOR", "AWARDING_REVIEWER"))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    AuthService(db).confirm_mfa(current_user, payload.code, _meta(request))
    return success_response(MessageResponse(message="MFA enabled successfully").model_dump())


@auth_router.get("/me", response_model=Envelope[CurrentUser])
def get_me(current_user: Annotated[CurrentUser, Depends(get_current_user)]) -> dict[str, Any]:
    return success_response(current_user.__dict__)


@admin_users_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=Envelope[UserRead],
)
def admin_create_user(
    request: Request,
    payload: AdminCreateUserRequest,
    admin_user: Annotated[CurrentUser, Depends(require_roles("ADMIN"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    created = AuthService(db).admin_create_user(
        admin_user=admin_user,
        payload=payload,
        meta=_meta(request),
    )
    return success_response(created.model_dump())
