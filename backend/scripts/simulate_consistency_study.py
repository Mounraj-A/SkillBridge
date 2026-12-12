"""
Simulate an assessor consistency study with synthetic data for development and evaluation.

Refuses to run when ENVIRONMENT=production. All generated rows carry `is_synthetic=True`
and `SYNTHETIC-` prefixes so they are clearly separated from real study data and never
contaminate production analytics or default exports.
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.ai.consistency import allocate_condition
from app.core.config import settings
from app.db.session import SessionLocal
from app.modules.assessments.models import (
    AssessmentAssignment,
    AssessmentResult,
    AssessmentTask,
)
from app.modules.assessors.models import AssessorCredential, AssessorProfile
from app.modules.qualifications.models import (
    PerformanceCriterion,
    Qualification,
    QualificationNOS,
    QualificationVersion,
    Rubric,
    RubricLevel,
)
from app.modules.quality.models import (
    AssessorReview,
    Dispute,
    ReviewAgreementResult,
    ReviewerAssignment,
)
from app.modules.quality.service import QualityService
from app.modules.users.models import Role, User
from app.modules.workers.models import Consent, WorkerProfile
from app.modules.workers.service import RequestContext

SYNTHETIC_QUAL_CODE = "SYNTHETIC-QP-001"
SYNTHETIC_DOMAIN = "synthetic.skillbridge.local"


def _get_or_create_role(db: Session, name: str) -> Role:
    role = db.scalar(select(Role).where(Role.name == name))
    if role is None:
        role = Role(name=name, description=f"{name} role")
        db.add(role)
        db.flush()
    return role


def _get_or_create_user(
    db: Session, *, email: str, name: str, role_name: str
) -> User:
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        role = _get_or_create_role(db, role_name)
        user = User(
            name=name,
            email=email,
            role_id=role.id,
            status="ACTIVE",
            language="en",
            otp_verified=True,
        )
        db.add(user)
        db.flush()
    return user


def _ensure_synthetic_qualification(
    db: Session,
) -> tuple[Qualification, QualificationVersion, list[PerformanceCriterion]]:
    qual = db.scalar(select(Qualification).where(Qualification.code == SYNTHETIC_QUAL_CODE))
    if qual is None:
        qual = Qualification(
            code=SYNTHETIC_QUAL_CODE,
            title="SYNTHETIC Tailoring & Garment Finishing",
            nsqf_level=4,
            sector="Apparel",
            full_programme_hours=Decimal("100.00"),
            status="ACTIVE",
            is_illustrative=True,
        )
        db.add(qual)
        db.flush()

    qv = db.scalar(
        select(QualificationVersion).where(
            QualificationVersion.qualification_id == qual.id,
            QualificationVersion.version == "v1-synthetic",
        )
    )
    if qv is None:
        qv = QualificationVersion(
            qualification_id=qual.id,
            version="v1-synthetic",
            status="ACTIVE",
            is_active=True,
            effective_from=datetime.now(UTC) - timedelta(days=30),
            embedding_status="DONE",
        )
        db.add(qv)
        db.flush()

    nos = db.scalar(
        select(QualificationNOS).where(
            QualificationNOS.version_id == qv.id,
            QualificationNOS.nos_code == "SYNTHETIC-NOS-01",
        )
    )
    if nos is None:
        nos = QualificationNOS(
            version_id=qv.id,
            nos_code="SYNTHETIC-NOS-01",
            title="SYNTHETIC Garment Measurement and Stitching",
            sort_order=1,
        )
        db.add(nos)
        db.flush()

    existing_crit = list(
        db.scalars(
            select(PerformanceCriterion)
            .where(PerformanceCriterion.nos_id == nos.id)
            .order_by(PerformanceCriterion.sort_order.asc(), PerformanceCriterion.id.asc())
        ).all()
    )
    if len(existing_crit) == 4:
        return qual, qv, existing_crit

    # 1) NUMERIC with discrete rubric levels
    c_disc = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="SYNTH-CRIT-NUM-DISC",
        description="SYNTHETIC Discrete rubric seam finish quality",
        max_score=Decimal("3.00"),
        required_level=Decimal("2.00"),
        mandatory=True,
        safety_critical=False,
        scoring_type="NUMERIC",
        sort_order=1,
    )
    # 2) NUMERIC continuous (no rubric levels)
    c_cont = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="SYNTH-CRIT-NUM-CONT",
        description="SYNTHETIC Continuous numeric dimensional accuracy (0-100)",
        max_score=Decimal("100.00"),
        required_level=Decimal("70.00"),
        mandatory=True,
        safety_critical=False,
        scoring_type="NUMERIC",
        sort_order=2,
    )
    # 3) CATEGORICAL
    c_cat = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="SYNTH-CRIT-CAT",
        description="SYNTHETIC Pattern alignment classification",
        mandatory=True,
        safety_critical=False,
        scoring_type="CATEGORICAL",
        allowed_outcomes=["NOT_DEMONSTRATED", "PARTIAL", "COMPETENT", "MASTERED"],
        sort_order=3,
    )
    # 4) PASS_FAIL
    c_pf = PerformanceCriterion(
        nos_id=nos.id,
        criterion_code="SYNTH-CRIT-PF",
        description="SYNTHETIC Machine lockout safety check",
        mandatory=True,
        safety_critical=True,
        scoring_type="PASS_FAIL",
        allowed_outcomes=["PASS", "FAIL"],
        sort_order=4,
    )
    db.add_all([c_disc, c_cont, c_cat, c_pf])
    db.flush()

    rubric = Rubric(
        criterion_id=c_disc.id,
        title="SYNTHETIC Discrete 4-Level Finish Rubric",
        notes="Used strictly for synthetic simulation study validation.",
    )
    db.add(rubric)
    db.flush()
    for idx, (label, val) in enumerate(
        [
            ("Below Standard", Decimal("0.00")),
            ("Developing", Decimal("1.00")),
            ("Proficient", Decimal("2.00")),
            ("Exemplary", Decimal("3.00")),
        ]
    ):
        db.add(
            RubricLevel(
                rubric_id=rubric.id,
                label=label,
                description=f"SYNTHETIC level {label}",
                score_value=val,
                sort_order=idx,
            )
        )
    db.flush()
    return qual, qv, [c_disc, c_cont, c_cat, c_pf]


def _clear_previous_synthetic_study(db: Session) -> None:
    db.execute(delete(Dispute).where(Dispute.is_synthetic.is_(True)))
    db.execute(delete(AssessorReview).where(AssessorReview.is_synthetic.is_(True)))
    db.execute(
        delete(ReviewerAssignment).where(ReviewerAssignment.is_synthetic.is_(True))
    )
    db.execute(
        delete(ReviewAgreementResult).where(ReviewAgreementResult.is_synthetic.is_(True))
    )
    db.execute(delete(AssessmentResult).where(AssessmentResult.is_synthetic.is_(True)))
    db.execute(
        delete(AssessmentAssignment).where(AssessmentAssignment.is_synthetic.is_(True))
    )
    db.flush()


def _sample_second_value(
    rng: random.Random,
    criterion: PerformanceCriterion,
    orig_score: Decimal | None,
    orig_outcome: str | None,
    *,
    agree_prob: float,
) -> tuple[Decimal | None, str | None]:
    agrees = rng.random() < agree_prob
    if criterion.scoring_type == "NUMERIC":
        if criterion.criterion_code == "SYNTH-CRIT-NUM-DISC":
            levels = [Decimal("0.00"), Decimal("1.00"), Decimal("2.00"), Decimal("3.00")]
            if agrees:
                return orig_score, None
            other = [lvl for lvl in levels if lvl != orig_score]
            return rng.choice(other), None
        # Continuous numeric
        assert orig_score is not None
        noise = rng.gauss(0.0, 2.0) if agrees else rng.choice([-18.0, 18.0]) + rng.gauss(0.0, 4.0)
        val = max(0.0, min(100.0, float(orig_score) + noise))
        return Decimal(f"{val:.2f}"), None

    if criterion.scoring_type == "CATEGORICAL":
        cats = ["NOT_DEMONSTRATED", "PARTIAL", "COMPETENT", "MASTERED"]
        if agrees:
            return None, orig_outcome
        other_cats = [c for c in cats if c != orig_outcome]
        return None, rng.choice(other_cats)

    # PASS_FAIL
    if agrees:
        return None, orig_outcome
    return None, ("FAIL" if orig_outcome == "PASS" else "PASS")


def simulate_consistency_study(
    *,
    db: Session | None = None,
    n_assessments: int = 30,
    baseline_agreement_rate: float = 0.60,
    skillbridge_agreement_rate: float = 0.92,
    seed: int = 42,
    run_analyze: bool = True,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """
    Generate synthetic assessor consistency study data and optionally persist analytics.

    Raises RuntimeError if ENVIRONMENT == 'production'.
    """
    if settings.ENVIRONMENT.strip().lower() == "production":
        raise RuntimeError(
            "simulate_consistency_study.py must NEVER run when ENVIRONMENT=production."
        )
    if n_assessments < 2:
        raise ValueError("n_assessments must be >= 2.")

    owns_session = db is None
    session = db or SessionLocal()
    try:
        _clear_previous_synthetic_study(session)
        qual, qv, criteria = _ensure_synthetic_qualification(session)

        admin_user = (
            session.get(User, actor_id)
            if actor_id is not None
            else session.scalar(
                select(User)
                .join(Role, User.role_id == Role.id)
                .where(Role.name == "ADMIN", User.status == "ACTIVE")
                .limit(1)
            )
        )
        if admin_user is None:
            admin_user = _get_or_create_user(
                session,
                email=f"synthetic.admin@{SYNTHETIC_DOMAIN}",
                name="SYNTHETIC Study Admin",
                role_name="ADMIN",
            )

        # Create 4 synthetic assessors with verified credentials matching Apparel/Tailoring
        assessors: list[AssessorProfile] = []
        now = datetime.now(UTC)
        for idx in range(4):
            a_user = _get_or_create_user(
                session,
                email=f"synthetic.assessor.{idx + 1}@{SYNTHETIC_DOMAIN}",
                name=f"SYNTHETIC Assessor {idx + 1}",
                role_name="ASSESSOR",
            )
            prof = session.scalar(
                select(AssessorProfile).where(AssessorProfile.user_id == a_user.id)
            )
            if prof is None:
                prof = AssessorProfile(
                    user_id=a_user.id,
                    trade_specialisations=["Apparel", "Tailoring"],
                    region="Coimbatore",
                    active=True,
                )
                session.add(prof)
                session.flush()
            has_cred = session.scalar(
                select(AssessorCredential).where(
                    AssessorCredential.assessor_id == prof.id,
                    AssessorCredential.status == "VERIFIED",
                )
            )
            if has_cred is None:
                session.add(
                    AssessorCredential(
                        assessor_id=prof.id,
                        name="SYNTHETIC Assessor Licence",
                        credential_type="SECTOR_LICENCE",
                        issuer="SYNTHETIC NCVET",
                        valid_from=now - timedelta(days=365),
                        valid_until=now + timedelta(days=365),
                        status="VERIFIED",
                        verified_by=admin_user.id,
                        verified_at=now,
                    )
                )
            assessors.append(prof)
        session.flush()

        rng = random.Random(seed)
        baseline_count = 0
        skillbridge_count = 0

        for idx in range(n_assessments):
            w_user = _get_or_create_user(
                session,
                email=f"synthetic.worker.{idx + 1}@{SYNTHETIC_DOMAIN}",
                name=f"SYNTHETIC Worker {idx + 1}",
                role_name="WORKER",
            )
            w_prof = session.scalar(
                select(WorkerProfile).where(WorkerProfile.user_id == w_user.id)
            )
            if w_prof is None:
                w_prof = WorkerProfile(
                    user_id=w_user.id,
                    trade="Tailoring",
                    years_experience=4.0,
                    location="Coimbatore",
                    preferred_language="en",
                )
                session.add(w_prof)
                session.flush()

            for ctype in ("RESEARCH", "MEDIA"):
                latest_c = session.scalar(
                    select(Consent)
                    .where(Consent.user_id == w_user.id, Consent.consent_type == ctype)
                    .order_by(Consent.id.desc())
                    .limit(1)
                )
                if latest_c is None or not latest_c.granted:
                    session.add(
                        Consent(
                            user_id=w_user.id,
                            consent_type=ctype,
                            version="v1-synthetic",
                            granted=True,
                        )
                    )

            orig_assessor = assessors[idx % len(assessors)]
            sec_assessor = assessors[(idx + 1) % len(assessors)]

            assn = AssessmentAssignment(
                worker_id=w_prof.id,
                assessor_id=orig_assessor.id,
                qualification_id=qual.id,
                qualification_version_id=qv.id,
                mode="ONLINE",
                status="SUBMITTED_BY_ASSESSOR",
                started_at=now - timedelta(days=10),
                submitted_at=now - timedelta(days=5),
                is_synthetic=True,
                created_by=admin_user.id,
            )
            session.add(assn)
            session.flush()

            task = AssessmentTask(
                assignment_id=assn.id,
                nos_id=criteria[0].nos_id,
                nos_code="SYNTHETIC-NOS-01",
                title="SYNTHETIC Garment Measurement and Stitching",
                sort_order=1,
            )
            session.add(task)
            session.flush()

            condition = allocate_condition(seed, assn.id)
            if condition == "BASELINE":
                baseline_count += 1
            else:
                skillbridge_count += 1

            ra = ReviewerAssignment(
                assignment_id=assn.id,
                reviewer_id=sec_assessor.user_id,
                study_code=f"SYNTHETIC-STD-{assn.id:05d}-{rng.randint(1000, 9999)}",
                condition=condition,
                role="SECOND",
                status="SUBMITTED",
                allocation_seed=seed,
                original_assessor_user_id=orig_assessor.user_id,
                assigned_by=admin_user.id,
                created_at=now - timedelta(days=4),
                started_at=now - timedelta(days=3),
                submitted_at=now - timedelta(days=2),
                is_synthetic=True,
            )
            session.add(ra)
            session.flush()

            agree_prob = (
                baseline_agreement_rate
                if condition == "BASELINE"
                else skillbridge_agreement_rate
            )

            for crit in criteria:
                orig_score: Decimal | None = None
                orig_outcome: str | None = None
                if crit.criterion_code == "SYNTH-CRIT-NUM-DISC":
                    orig_score = rng.choice(
                        [
                            Decimal("0.00"),
                            Decimal("1.00"),
                            Decimal("2.00"),
                            Decimal("3.00"),
                        ]
                    )
                elif crit.criterion_code == "SYNTH-CRIT-NUM-CONT":
                    orig_score = Decimal(f"{rng.uniform(45.0, 95.0):.2f}")
                elif crit.criterion_code == "SYNTH-CRIT-CAT":
                    orig_outcome = rng.choice(
                        ["NOT_DEMONSTRATED", "PARTIAL", "COMPETENT", "MASTERED"]
                    )
                else:
                    orig_outcome = rng.choice(["PASS", "FAIL"])

                session.add(
                    AssessmentResult(
                        assignment_id=assn.id,
                        criterion_id=crit.id,
                        task_id=task.id,
                        score=orig_score,
                        outcome=orig_outcome,
                        observation="SYNTHETIC original assessment observation",
                        entered_by=orig_assessor.user_id,
                        is_synthetic=True,
                    )
                )

                sec_score, sec_outcome = _sample_second_value(
                    rng,
                    crit,
                    orig_score,
                    orig_outcome,
                    agree_prob=agree_prob,
                )
                session.add(
                    AssessorReview(
                        reviewer_assignment_id=ra.id,
                        criterion_id=crit.id,
                        score=sec_score,
                        outcome=sec_outcome,
                        note=f"SYNTHETIC {condition} review",
                        submitted=True,
                        is_synthetic=True,
                    )
                )

        session.commit()

        summary: dict[str, Any] = {
            "n_assessments": n_assessments,
            "baseline_assessments": baseline_count,
            "skillbridge_assessments": skillbridge_count,
            "baseline_agreement_rate_config": baseline_agreement_rate,
            "skillbridge_agreement_rate_config": skillbridge_agreement_rate,
            "seed": seed,
            "is_synthetic": True,
        }

        if run_analyze:
            ctx = RequestContext(user=admin_user, ip="127.0.0.1", device="simulate_cli")
            analytics = QualityService(session).analyze_and_persist(
                ctx, include_synthetic=True
            )
            summary["input_fingerprint"] = analytics.input_fingerprint
            summary["total_valid_items"] = analytics.total_valid_items
            summary["condition_comparisons"] = [
                {
                    "scoring_type": cc.scoring_type,
                    "metric_name": cc.metric_name,
                    "available": cc.available,
                    "baseline_value": str(cc.baseline_value)
                    if cc.baseline_value is not None
                    else None,
                    "skillbridge_value": str(cc.skillbridge_value)
                    if cc.skillbridge_value is not None
                    else None,
                    "observed_difference": str(cc.observed_difference)
                    if cc.observed_difference is not None
                    else None,
                    "difference_ci_low": str(cc.difference_ci_low)
                    if cc.difference_ci_low is not None
                    else None,
                    "difference_ci_high": str(cc.difference_ci_high)
                    if cc.difference_ci_high is not None
                    else None,
                }
                for cc in analytics.condition_comparisons
            ]
        return summary
    finally:
        if owns_session:
            session.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simulate synthetic assessor consistency study data (non-production only)."
    )
    parser.add_argument("--assessments", type=int, default=30)
    parser.add_argument("--baseline-rate", type=float, default=0.60)
    parser.add_argument("--skillbridge-rate", type=float, default=0.92)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-analyze", action="store_true")
    args = parser.parse_args()

    result = simulate_consistency_study(
        n_assessments=args.assessments,
        baseline_agreement_rate=args.baseline_rate,
        skillbridge_agreement_rate=args.skillbridge_rate,
        seed=args.seed,
        run_analyze=not args.no_analyze,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
