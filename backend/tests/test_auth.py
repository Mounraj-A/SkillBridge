from datetime import UTC, datetime, timedelta

import jwt
import pyotp
import pytest
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, settings, validate_production_security
from app.core.rate_limit import get_redis_client
from app.core.security import create_access_token, generate_otp_code, hash_otp, hash_password
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.auth.models import OTPCode, RefreshToken
from app.modules.auth.repository import AuthRepository
from app.modules.users.models import User
from scripts.seed_auth import seed_dev_accounts


def _seed_otp_for_target(
    db: Session,
    *,
    user_id: int | None,
    target: str,
    purpose: str,
    expires_delta: timedelta | None = None,
) -> str:
    code = generate_otp_code()
    otp = OTPCode(
        user_id=user_id,
        target=target.lower(),
        purpose=purpose,
        code_hash=hash_otp(target=target.lower(), purpose=purpose, code=code),
        expires_at=datetime.now(UTC) + (expires_delta or timedelta(minutes=5)),
        attempts=0,
        max_attempts=5,
    )
    db.add(otp)
    db.commit()
    return code


def test_register_rejects_role_field_and_enforces_otp_before_login(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Passing role in self-registration must be rejected (extra="forbid" -> 422)
    bad_reg = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Lakshmi (ILLUSTRATIVE)",
            "mobile": "9876543210",
            "password": "StrongPassword!123",
            "role": "ADMIN",
        },
    )
    assert bad_reg.status_code == 422

    # 2. Valid worker self-registration
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Lakshmi (ILLUSTRATIVE)",
            "mobile": "9876543210",
            "password": "StrongPassword!123",
            "language": "ta",
            "consent_data": True,
        },
    )
    assert reg.status_code == 201
    user_data = reg.json()["data"]["user"]
    assert user_data["role"] == "WORKER"
    assert user_data["otp_verified"] is False

    # Password is stored as Argon2id hash
    saved_user = db_session.scalar(select(User).where(User.id == user_data["id"]))
    assert saved_user is not None
    assert saved_user.password_hash is not None
    assert saved_user.password_hash.startswith("$argon2id$")

    # 3. Login blocked until otp_verified is true
    blocked = client.post(
        "/api/v1/auth/login",
        json={"identifier": "9876543210", "password": "StrongPassword!123"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "FORBIDDEN"

    # 4. Dev-only SKIP_OTP_VERIFICATION allows login in development/test when enabled
    monkeypatch.setattr(settings, "SKIP_OTP_VERIFICATION", True)
    skipped = client.post(
        "/api/v1/auth/login",
        json={"identifier": "9876543210", "password": "StrongPassword!123"},
    )
    assert skipped.status_code == 200
    monkeypatch.setattr(settings, "SKIP_OTP_VERIFICATION", False)

    # 5. Normal OTP verification flow unlocks login and emits strict JWT claims
    code = _seed_otp_for_target(
        db_session,
        user_id=saved_user.id,
        target="9876543210",
        purpose="REGISTER_VERIFY",
    )
    verify = client.post(
        "/api/v1/auth/otp/verify",
        json={"target": "9876543210", "purpose": "REGISTER_VERIFY", "code": code},
    )
    assert verify.status_code == 200

    login = client.post(
        "/api/v1/auth/login",
        json={"identifier": "9876543210", "password": "StrongPassword!123"},
    )
    assert login.status_code == 200
    tokens = login.json()["data"]
    decoded = jwt.decode(
        tokens["access_token"],
        settings.JWT_SECRET,
        algorithms=[settings.JWT_ALGORITHM],
    )
    assert set(decoded.keys()) == {"sub", "role", "jti", "iat", "exp"}
    assert decoded["sub"] == str(saved_user.id)
    assert decoded["role"] == "WORKER"
    assert AuditService(db_session).verify_chain().is_valid is True


def test_login_no_user_enumeration_wrong_password_and_lockout(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    role_obj = AuthRepository(db_session).ensure_role("WORKER")
    user = User(
        name="Lakshmi (ILLUSTRATIVE)",
        email="lakshmi@example.com",
        password_hash=hash_password("CorrectPass!99"),
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language="ta",
        otp_verified=True,
    )
    db_session.add(user)
    db_session.commit()

    unknown_res = client.post(
        "/api/v1/auth/login",
        json={"identifier": "nobody@example.com", "password": "SomePassword!1"},
    )
    wrong_res = client.post(
        "/api/v1/auth/login",
        json={"identifier": "lakshmi@example.com", "password": "WrongPassword!1"},
    )
    assert unknown_res.status_code == 401
    assert wrong_res.status_code == 401
    assert unknown_res.json()["error"] == wrong_res.json()["error"]

    monkeypatch.setattr(settings, "AUTH_MAX_FAILED_ATTEMPTS", 3)
    # 2 more wrong attempts -> reaches 3 total failures and locks account
    client.post(
        "/api/v1/auth/login",
        json={"identifier": "lakshmi@example.com", "password": "WrongPassword!2"},
    )
    client.post(
        "/api/v1/auth/login",
        json={"identifier": "lakshmi@example.com", "password": "WrongPassword!3"},
    )

    locked_res = client.post(
        "/api/v1/auth/login",
        json={"identifier": "lakshmi@example.com", "password": "CorrectPass!99"},
    )
    assert locked_res.status_code == 403
    assert "locked" in locked_res.json()["error"]["message"].lower()

    actions = [
        row.action
        for row in db_session.scalars(select(AuditLog).order_by(AuditLog.id.asc())).all()
    ]
    assert "LOGIN_FAILED" in actions
    assert "ACCOUNT_LOCKED" in actions
    assert "LOGIN_BLOCKED_LOCKED" in actions
    assert AuditService(db_session).verify_chain().is_valid is True


def test_refresh_token_rotation_reuse_revokes_family_and_logout(
    client: TestClient, db_session: Session
) -> None:
    role_obj = AuthRepository(db_session).ensure_role("WORKER")
    user = User(
        name="Lakshmi (ILLUSTRATIVE)",
        mobile="9800000001",
        password_hash=hash_password("ValidPass!2026"),
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language="ta",
        otp_verified=True,
    )
    db_session.add(user)
    db_session.commit()

    login_res = client.post(
        "/api/v1/auth/login",
        json={"identifier": "9800000001", "password": "ValidPass!2026"},
    )
    assert login_res.status_code == 200
    r1 = login_res.json()["data"]["refresh_token"]

    # Rotate r1 -> r2
    rot_res = client.post("/api/v1/auth/refresh", json={"refresh_token": r1})
    assert rot_res.status_code == 200
    r2 = rot_res.json()["data"]["refresh_token"]
    assert r2 != r1

    # Replay r1 (reuse attack) -> must revoke ENTIRE family including r2 and write audit log
    reuse_res = client.post("/api/v1/auth/refresh", json={"refresh_token": r1})
    assert reuse_res.status_code == 401

    reuse_audits_after_r1 = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.action == "REFRESH_TOKEN_REUSE_DETECTED")
        ).all()
    )
    assert len(reuse_audits_after_r1) == 1

    # Subsequent use of r2 (revoked via family revocation) is also rejected
    r2_after_reuse = client.post("/api/v1/auth/refresh", json={"refresh_token": r2})
    assert r2_after_reuse.status_code == 401

    db_session.expire_all()
    tokens = list(
        db_session.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)).all()
    )
    assert len(tokens) == 2
    assert all(t.revoked_at is not None for t in tokens)

    reuse_audits = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.action == "REFRESH_TOKEN_REUSE_DETECTED")
        ).all()
    )
    assert len(reuse_audits) == 2

    # New login + logout revokes that token
    login2 = client.post(
        "/api/v1/auth/login",
        json={"identifier": "9800000001", "password": "ValidPass!2026"},
    )
    r3 = login2.json()["data"]["refresh_token"]
    logout_res = client.post("/api/v1/auth/logout", json={"refresh_token": r3})
    assert logout_res.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": r3}).status_code == 401


def test_otp_expiry_and_max_attempts(
    client: TestClient, db_session: Session
) -> None:
    target = "9800000002"
    expired_code = _seed_otp_for_target(
        db_session,
        user_id=None,
        target=target,
        purpose="LOGIN_OTP",
        expires_delta=timedelta(minutes=-1),
    )
    exp_res = client.post(
        "/api/v1/auth/otp/verify",
        json={"target": target, "purpose": "LOGIN_OTP", "code": expired_code},
    )
    assert exp_res.status_code == 400

    valid_code = _seed_otp_for_target(
        db_session,
        user_id=None,
        target=target,
        purpose="LOGIN_OTP",
        expires_delta=timedelta(minutes=5),
    )
    for _ in range(5):
        wrong = client.post(
            "/api/v1/auth/otp/verify",
            json={"target": target, "purpose": "LOGIN_OTP", "code": "000000"},
        )
        assert wrong.status_code == 400

    # Even with the right code, max_attempts=5 is exhausted
    exhausted = client.post(
        "/api/v1/auth/otp/verify",
        json={"target": target, "purpose": "LOGIN_OTP", "code": valid_code},
    )
    assert exhausted.status_code == 400
    assert "attempts" in exhausted.json()["error"]["message"].lower()


def test_password_forgot_no_enumeration_and_reset(
    client: TestClient, db_session: Session
) -> None:
    role_obj = AuthRepository(db_session).ensure_role("WORKER")
    user = User(
        name="Lakshmi (ILLUSTRATIVE)",
        email="reset@example.com",
        password_hash=hash_password("OldPassword!1"),
        role_id=role_obj.id,
        role_obj=role_obj,
        status="ACTIVE",
        language="en",
        otp_verified=True,
    )
    db_session.add(user)
    db_session.commit()

    # Identical response for unknown and known identifiers
    f1 = client.post("/api/v1/auth/password/forgot", json={"identifier": "nope@example.com"})
    f2 = client.post("/api/v1/auth/password/forgot", json={"identifier": "reset@example.com"})
    assert f1.status_code == 200
    assert f2.status_code == 200
    assert f1.json()["data"]["message"] == f2.json()["data"]["message"]

    login_res = client.post(
        "/api/v1/auth/login",
        json={"identifier": "reset@example.com", "password": "OldPassword!1"},
    )
    refresh_before = login_res.json()["data"]["refresh_token"]

    reset_code = _seed_otp_for_target(
        db_session,
        user_id=user.id,
        target="reset@example.com",
        purpose="PASSWORD_RESET",
    )
    reset_res = client.post(
        "/api/v1/auth/password/reset",
        json={
            "identifier": "reset@example.com",
            "code": reset_code,
            "new_password": "NewPassword!2",
        },
    )
    assert reset_res.status_code == 200

    # Prior refresh tokens revoked after password reset
    assert (
        client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_before}).status_code
        == 401
    )
    # New password works
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"identifier": "reset@example.com", "password": "NewPassword!2"},
        ).status_code
        == 200
    )


def test_expired_access_token_and_rbac_enforcement(
    client: TestClient, db_session: Session
) -> None:
    repo = AuthRepository(db_session)
    worker_role = repo.ensure_role("WORKER")
    assessor_role = repo.ensure_role("ASSESSOR")
    admin_role = repo.ensure_role("ADMIN")

    worker = User(
        name="Worker 1",
        mobile="9811111111",
        password_hash=hash_password("Pass!12345"),
        role_id=worker_role.id,
        role_obj=worker_role,
        status="ACTIVE",
        otp_verified=True,
    )
    assessor = User(
        name="Assessor 1",
        mobile="9822222222",
        password_hash=hash_password("Pass!12345"),
        role_id=assessor_role.id,
        role_obj=assessor_role,
        status="ACTIVE",
        otp_verified=True,
    )
    admin = User(
        name="Admin 1",
        mobile="9833333333",
        password_hash=hash_password("Pass!12345"),
        role_id=admin_role.id,
        role_obj=admin_role,
        status="ACTIVE",
        otp_verified=True,
    )
    db_session.add_all([worker, assessor, admin])
    db_session.commit()

    # Expired token -> 401
    expired_jwt = create_access_token(
        subject=worker.id,
        role="WORKER",
        expires_delta=timedelta(seconds=-10),
    )
    exp_res = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired_jwt}"},
    )
    assert exp_res.status_code == 401

    # Non-admin cannot create assessor/admin accounts -> 403
    worker_jwt = create_access_token(subject=worker.id, role="WORKER")
    assessor_jwt = create_access_token(subject=assessor.id, role="ASSESSOR")
    admin_jwt = create_access_token(subject=admin.id, role="ADMIN")

    for tok in (worker_jwt, assessor_jwt):
        forbidden = client.post(
            "/api/v1/admin/users",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "name": "New Assessor",
                "email": "a2@example.com",
                "password": "StrongPassword!1",
                "role": "ASSESSOR",
            },
        )
        assert forbidden.status_code == 403

    # Admin can create assessor account -> 201
    created = client.post(
        "/api/v1/admin/users",
        headers={"Authorization": f"Bearer {admin_jwt}"},
        json={
            "name": "New Assessor (ILLUSTRATIVE)",
            "email": "a2@example.com",
            "password": "StrongPassword!1",
            "role": "ASSESSOR",
        },
    )
    assert created.status_code == 201
    assert created.json()["data"]["role"] == "ASSESSOR"


def test_mfa_totp_for_admin_and_assessor(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    assessor_role = AuthRepository(db_session).ensure_role("ASSESSOR")
    assessor = User(
        name="MFA Assessor",
        email="mfa.assessor@example.com",
        password_hash=hash_password("AssessorPass!1"),
        role_id=assessor_role.id,
        role_obj=assessor_role,
        status="ACTIVE",
        otp_verified=True,
    )
    db_session.add(assessor)
    db_session.commit()

    assessor_jwt = create_access_token(subject=assessor.id, role="ASSESSOR")
    setup = client.post(
        "/api/v1/auth/mfa/setup",
        headers={"Authorization": f"Bearer {assessor_jwt}"},
    )
    assert setup.status_code == 200
    secret = setup.json()["data"]["secret"]

    totp = pyotp.TOTP(secret)
    confirm = client.post(
        "/api/v1/auth/mfa/confirm",
        headers={"Authorization": f"Bearer {assessor_jwt}"},
        json={"code": totp.now()},
    )
    assert confirm.status_code == 200

    monkeypatch.setattr(settings, "REQUIRE_ADMIN_ASSESSOR_MFA", True)
    # Missing TOTP fails
    missing_code = client.post(
        "/api/v1/auth/login",
        json={"identifier": "mfa.assessor@example.com", "password": "AssessorPass!1"},
    )
    assert missing_code.status_code == 401

    # Valid TOTP succeeds
    ok_login = client.post(
        "/api/v1/auth/login",
        json={
            "identifier": "mfa.assessor@example.com",
            "password": "AssessorPass!1",
            "totp_code": totp.now(),
        },
    )
    assert ok_login.status_code == 200


def test_rate_limiter_real_redis_and_outage_modes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "AUTH_RATE_LIMIT_PER_MINUTE", 2)

    r1 = client.post("/api/v1/auth/password/forgot", json={"identifier": "a@example.com"})
    r2 = client.post("/api/v1/auth/password/forgot", json={"identifier": "a@example.com"})
    r3 = client.post("/api/v1/auth/password/forgot", json={"identifier": "a@example.com"})
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert r3.json()["error"]["code"] == "RATE_LIMITED"

    class _DownRedis:
        def pipeline(self) -> object:
            raise RedisError("Connection refused")

    client.app.dependency_overrides[get_redis_client] = lambda: _DownRedis()  # type: ignore[attr-defined]
    try:
        # In development: fail open
        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        dev_res = client.post(
            "/api/v1/auth/password/forgot",
            json={"identifier": "a@example.com"},
        )
        assert dev_res.status_code == 200

        # In production: fail closed (503)
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        prod_res = client.post(
            "/api/v1/auth/password/forgot",
            json={"identifier": "a@example.com"},
        )
        assert prod_res.status_code == 503
    finally:
        client.app.dependency_overrides.pop(get_redis_client, None)  # type: ignore[attr-defined]


def test_production_security_guard_and_seed_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Weak placeholder JWT secret in production fails startup
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        validate_production_security(
            Settings(
                ENVIRONMENT="production",
                JWT_SECRET="change_me_to_a_long_random_string_at_least_32_chars",
                REQUIRE_ADMIN_ASSESSOR_MFA=True,
                SKIP_OTP_VERIFICATION=False,
            )
        )

    # Disabled MFA in production fails startup
    with pytest.raises(RuntimeError, match="REQUIRE_ADMIN_ASSESSOR_MFA"):
        validate_production_security(
            Settings(
                ENVIRONMENT="production",
                JWT_SECRET="9f4a2e8b1c7d6e5f0a3b2c1d4e5f6a7b8c9d0e1f2a3b4c5d",
                REQUIRE_ADMIN_ASSESSOR_MFA=False,
                SKIP_OTP_VERIFICATION=False,
            )
        )

    # seed_auth refuses in production
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="ENVIRONMENT=production"):
        seed_dev_accounts()
