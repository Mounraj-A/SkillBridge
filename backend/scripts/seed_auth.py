import sys

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.modules.audit.service import AuditService
from app.modules.auth.repository import AuthRepository
from app.modules.users.models import User
from app.modules.workers.models import WorkerProfile

# ILLUSTRATIVE development seed accounts only (refused in production).
SEED_ACCOUNTS = [
    {
        "name": "Admin User (ILLUSTRATIVE)",
        "email": "admin@skillbridge.local",
        "mobile": "9000000001",
        "password": "AdminDevPassword!2026",
        "role": "ADMIN",
        "language": "en",
    },
    {
        "name": "Assessor User (ILLUSTRATIVE)",
        "email": "assessor@skillbridge.local",
        "mobile": "9000000002",
        "password": "AssessorDevPassword!2026",
        "role": "ASSESSOR",
        "language": "ta",
    },
    {
        "name": "Lakshmi Worker (ILLUSTRATIVE)",
        "email": "lakshmi@skillbridge.local",
        "mobile": "9000000003",
        "password": "WorkerDevPassword!2026",
        "role": "WORKER",
        "language": "ta",
    },
]


def seed_dev_accounts() -> None:
    """Create one illustrative ADMIN, ASSESSOR, and WORKER if not already present."""
    if settings.ENVIRONMENT.strip().lower() == "production":
        raise RuntimeError("seed_auth.py must NEVER run when ENVIRONMENT=production.")

    with SessionLocal() as db:
        repo = AuthRepository(db)
        audit = AuditService(db)

        for item in SEED_ACCOUNTS:
            role_obj = repo.ensure_role(item["role"])
            existing = repo.get_user_by_mobile_or_email(
                mobile=item["mobile"],
                email=item["email"],
            )
            if existing is not None:
                print(f"Skipping existing {item['role']}: {item['email']}")
                continue

            user = User(
                name=item["name"],
                email=item["email"],
                mobile=item["mobile"],
                password_hash=hash_password(item["password"]),
                role_id=role_obj.id,
                role_obj=role_obj,
                status="ACTIVE",
                language=item["language"],
                otp_verified=True,
            )
            repo.add_user(user)
            if item["role"] == "WORKER":
                db.add(WorkerProfile(user_id=user.id, preferred_language=item["language"]))

            audit.log(
                actor_id=None,
                action="DEV_SEED_USER_CREATED",
                entity="user",
                entity_id=user.id,
                new={"role": item["role"], "email": item["email"]},
            )
            print(f"Seeded {item['role']}: {item['email']} / {item['mobile']}")

        db.commit()


if __name__ == "__main__":
    try:
        seed_dev_accounts()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
