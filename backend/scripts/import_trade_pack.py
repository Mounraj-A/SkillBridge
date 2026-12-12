"""
Admin CLI to validate or import a SkillBridge AI Trade Pack JSON bundle (P26 X-20).

Usage:
    python -m scripts.import_trade_pack /app/data/electrician_helper_illustrative.json --dry-run
    python -m scripts.import_trade_pack /app/data/electrician_helper_illustrative.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import select

from app.core.auth import CurrentUser
from app.db.session import SessionLocal
from app.modules.qualifications.pack_service import TradePackService
from app.modules.users.models import User
from app.modules.workers.service import RequestContext


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate and import a trade pack JSON bundle.")
    parser.add_argument("path", help="Path to trade pack JSON file.")
    parser.add_argument("--dry-run", action="store_true", help="Validate without writing to DB.")
    parser.add_argument(
        "--admin-mobile",
        default="9000000001",
        help="Active ADMIN user mobile to record as importer.",
    )
    args = parser.parse_args(argv)

    pack_path = Path(args.path)
    if not pack_path.exists():
        print(f"ERROR: File not found: {pack_path}", file=sys.stderr)
        return 2

    raw_bytes = pack_path.read_bytes()
    with SessionLocal() as db:
        admin_user = db.scalar(
            select(User)
            .where(User.mobile == args.admin_mobile, User.role == "ADMIN", User.status == "ACTIVE")
            .limit(1)
        )
        if admin_user is None:
            admin_user = db.scalar(
                select(User).where(User.role == "ADMIN", User.status == "ACTIVE").limit(1)
            )
        if admin_user is None:
            print("ERROR: No active ADMIN user found for CLI audit attribution.", file=sys.stderr)
            return 2

        ctx = RequestContext(
            user=CurrentUser(
                id=admin_user.id,
                role="ADMIN",
                name=admin_user.name,
                language=admin_user.language,
            ),
            ip="127.0.0.1",
            device="cli:import_trade_pack",
        )
        result = TradePackService(db).import_pack(
            ctx,
            filename=pack_path.name,
            content=raw_bytes,
            dry_run=args.dry_run,
        )
        print(json.dumps(result.model_dump(), indent=2, default=str))
        return 0 if result.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
