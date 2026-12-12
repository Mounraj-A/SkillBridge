from datetime import datetime

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.modules.auth.models import OTPCode, RefreshToken
from app.modules.users.models import Role, User


class AuthRepository:
    """Data-access layer for users, roles, refresh_tokens, and otp_codes."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_role_by_name(self, name: str) -> Role | None:
        return self.db.scalar(select(Role).where(Role.name == name))

    def ensure_role(self, name: str, description: str | None = None) -> Role:
        existing = self.get_role_by_name(name)
        if existing is not None:
            return existing
        role = Role(name=name, description=description)
        self.db.add(role)
        self.db.flush()
        return role

    def get_user_by_id(self, user_id: int) -> User | None:
        return self.db.scalar(select(User).where(User.id == user_id))

    def get_user_by_identifier(self, identifier: str) -> User | None:
        cleaned = identifier.strip()
        stmt = select(User).where(
            or_(User.mobile == cleaned, User.email == cleaned.lower())
        )
        return self.db.scalar(stmt)

    def get_user_by_mobile_or_email(
        self, *, mobile: str | None, email: str | None
    ) -> User | None:
        conditions = []
        if mobile:
            conditions.append(User.mobile == mobile.strip())
        if email:
            conditions.append(User.email == email.strip().lower())
        if not conditions:
            return None
        return self.db.scalar(select(User).where(or_(*conditions)))

    def add_user(self, user: User) -> User:
        self.db.add(user)
        self.db.flush()
        return user

    def add_refresh_token(self, token: RefreshToken) -> RefreshToken:
        self.db.add(token)
        self.db.flush()
        return token

    def get_refresh_token_by_hash(self, token_hash: str) -> RefreshToken | None:
        return self.db.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        )

    def revoke_token_family(self, family_id: str, *, revoked_at: datetime) -> None:
        self.db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )

    def revoke_all_user_tokens(self, user_id: int, *, revoked_at: datetime) -> None:
        self.db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )

    def add_otp_code(self, otp: OTPCode) -> OTPCode:
        self.db.add(otp)
        self.db.flush()
        return otp

    def get_latest_active_otp(self, *, target: str, purpose: str) -> OTPCode | None:
        stmt = (
            select(OTPCode)
            .where(
                OTPCode.target == target.strip().lower(),
                OTPCode.purpose == purpose,
                OTPCode.consumed_at.is_(None),
            )
            .order_by(OTPCode.id.desc())
            .limit(1)
        )
        return self.db.scalar(stmt)
