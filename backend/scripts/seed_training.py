"""
Idempotently seed illustrative tailoring training provider, 4 modules, and stable-code mappings.

Refuses to run when ENVIRONMENT=production because all seeded entries carry is_illustrative=True.
Never runs automatically at startup.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import SessionLocal
from app.modules.qualifications.models import Qualification
from app.modules.training.models import (
    CompetencyTrainingMap,
    TrainingModule,
    TrainingProvider,
)

ILLUSTRATIVE_PROVIDER_NAME = "Illustrative Vocational Training Centre (SAMPLE)"


def seed_illustrative_training(*, db: Session | None = None) -> dict[str, object]:
    """
    Idempotently seed 1 illustrative provider, 4 illustrative training modules,
    and stable-code mappings for `QP-ILLUSTRATIVE-001`.
    """
    if settings.ENVIRONMENT.strip().lower() == "production":
        raise RuntimeError(
            "seed_training.py must NEVER run when ENVIRONMENT=production."
        )

    owns_session = db is None
    session = db or SessionLocal()
    try:
        qual = session.scalar(
            select(Qualification).where(Qualification.code == "QP-ILLUSTRATIVE-001")
        )
        if qual is not None and qual.full_programme_hours is None:
            qual.full_programme_hours = Decimal("120.00")

        provider = session.scalar(
            select(TrainingProvider).where(
                TrainingProvider.name == ILLUSTRATIVE_PROVIDER_NAME
            )
        )
        if provider is None:
            provider = TrainingProvider(
                name=ILLUSTRATIVE_PROVIDER_NAME,
                contact_email=None,
                location="Coimbatore",
                region="Tamil Nadu",
                website=None,
                active=True,
                is_illustrative=True,
            )
            session.add(provider)
            session.flush()

        from datetime import datetime

        future_date = datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=14)

        specs: list[dict[str, object]] = [
            {
                "code": "TM-ILL-MEAS-01",
                "title": "Fabric measurement (ILLUSTRATIVE)",
                "description": (
                    "Illustrative bridge training covering body/garment measurement, "
                    "grainline alignment, and seam-allowance notation."
                ),
                "duration_hours": Decimal("8.00"),
                "mode": "CLASSROOM",
                "languages": ["en", "ta"],
                "location": "Coimbatore",
                "prerequisites_text": None,
                "prerequisite_module_codes": [],
                "seats_available": 15,
                "next_start_date": future_date,
                "availability_note": "Illustrative sample schedule (morning workshop).",
            },
            {
                "code": "TM-ILL-STITCH-01",
                "title": "Advanced stitching (ILLUSTRATIVE)",
                "description": (
                    "Illustrative bridge training for straight seams, corner turns, "
                    "and consistent stitch density across garment assemblies."
                ),
                "duration_hours": Decimal("16.00"),
                "mode": "BLENDED",
                "languages": ["en", "ta"],
                "location": "Coimbatore",
                "prerequisites_text": "Requires basic fabric measurement skills.",
                "prerequisite_module_codes": ["TM-ILL-MEAS-01"],
                "seats_available": 12,
                "next_start_date": future_date + timedelta(days=7),
                "availability_note": "Illustrative sample schedule.",
            },
            {
                "code": "TM-ILL-MAINT-01",
                "title": "Sewing-machine maintenance (ILLUSTRATIVE)",
                "description": (
                    "Illustrative bridge training for bobbin calibration, tension balance, "
                    "cleaning, and routine lubrication."
                ),
                "duration_hours": Decimal("6.00"),
                "mode": "ON_THE_JOB",
                "languages": ["en", "ta"],
                "location": "Coimbatore",
                "prerequisites_text": None,
                "prerequisite_module_codes": [],
                "seats_available": 10,
                "next_start_date": future_date,
                "availability_note": "Illustrative sample bench workshop.",
            },
            {
                "code": "TM-ILL-SAFE-01",
                "title": "Workplace safety practices (ILLUSTRATIVE)",
                "description": (
                    "Illustrative bridge training covering needle-guard use, electrical "
                    "isolation, housekeeping, and PPE compliance."
                ),
                "duration_hours": Decimal("4.00"),
                "mode": "ONLINE",
                "languages": ["en", "ta"],
                "location": "Online / Coimbatore",
                "prerequisites_text": None,
                "prerequisite_module_codes": [],
                "seats_available": None,
                "next_start_date": date(2099, 1, 1),
                "availability_note": "Self-paced illustrative online module.",
            },
        ]

        created_modules = 0
        for sp in specs:
            existing_mod = session.scalar(
                select(TrainingModule).where(
                    TrainingModule.code == str(sp["code"]),
                    TrainingModule.is_latest.is_(True),
                )
            )
            if existing_mod is None:
                session.add(
                    TrainingModule(
                        code=str(sp["code"]),
                        revision=1,
                        is_latest=True,
                        title=str(sp["title"]),
                        description=str(sp["description"]),
                        duration_hours=Decimal(str(sp["duration_hours"])),
                        mode=str(sp["mode"]),
                        languages=list(sp["languages"]),  # type: ignore[arg-type]
                        provider_id=provider.id,
                        location=str(sp["location"]),
                        prerequisites_text=(
                            str(sp["prerequisites_text"])
                            if sp["prerequisites_text"] is not None
                            else None
                        ),
                        prerequisite_module_codes=list(
                            sp["prerequisite_module_codes"]  # type: ignore[arg-type]
                        ),
                        seats_available=(
                            int(sp["seats_available"])  # type: ignore[arg-type]
                            if sp["seats_available"] is not None
                            else None
                        ),
                        next_start_date=sp["next_start_date"],  # type: ignore[arg-type]
                        availability_note=str(sp["availability_note"]),
                        active=True,
                        is_illustrative=True,
                    )
                )
                created_modules += 1

        mapping_specs: list[tuple[str, str, str | None, int]] = [
            ("TM-ILL-MEAS-01", "NOS-ILLUSTRATIVE-01", None, 5),
            ("TM-ILL-STITCH-01", "NOS-ILLUSTRATIVE-02", None, 5),
            ("TM-ILL-MAINT-01", "NOS-ILLUSTRATIVE-04", "PC-MAINT-01", 5),
            ("TM-ILL-SAFE-01", "NOS-ILLUSTRATIVE-05", "PC-SAFE-01", 5),
        ]
        created_mappings = 0
        for mcode, nos_code, crit_code, weight in mapping_specs:
            existing_mp = session.scalar(
                select(CompetencyTrainingMap.id).where(
                    CompetencyTrainingMap.module_code == mcode,
                    CompetencyTrainingMap.qualification_code == "QP-ILLUSTRATIVE-001",
                    CompetencyTrainingMap.nos_code == nos_code,
                    CompetencyTrainingMap.criterion_code == crit_code,
                )
            )
            if existing_mp is None:
                session.add(
                    CompetencyTrainingMap(
                        module_code=mcode,
                        qualification_code="QP-ILLUSTRATIVE-001",
                        nos_code=nos_code,
                        criterion_code=crit_code,
                        relevance_weight=weight,
                        note="Illustrative mapping for sample tailoring qualification.",
                        active=True,
                    )
                )
                created_mappings += 1

        session.commit()
        return {
            "provider_id": provider.id,
            "created_modules": created_modules,
            "created_mappings": created_mappings,
        }
    finally:
        if owns_session:
            session.close()


if __name__ == "__main__":
    print(seed_illustrative_training())
