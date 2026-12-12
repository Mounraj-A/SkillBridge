import os
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.rate_limit import get_redis_client
from app.db.session import get_db
from app.main import create_app


def _get_test_database_url() -> str:
    override = os.getenv("TEST_DATABASE_URL")
    if override:
        return override
    url = make_url(settings.DATABASE_URL)
    return url.set(database=f"{url.database}_test").render_as_string(hide_password=False)


def _ensure_test_database_exists(test_db_url: str) -> None:
    url = make_url(test_db_url)
    admin_url = url.set(database="postgres").render_as_string(hide_password=False)
    db_name = url.database
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": db_name},
            ).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        admin_engine.dispose()


@pytest.fixture(scope="session")
def test_engine() -> Generator[Engine, None, None]:
    """Create/migrate the isolated PostgreSQL test database once per test session."""
    test_db_url = _get_test_database_url()
    _ensure_test_database_exists(test_db_url)

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", test_db_url)
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(test_db_url, pool_pre_ping=True, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db_session(test_engine: Engine) -> Generator[Session, None, None]:
    """Provide a clean PostgreSQL session for each test (truncating audit_logs)."""
    testing_session_local = sessionmaker(
        bind=test_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        class_=Session,
    )
    with testing_session_local() as session:
        session.execute(
            text(
                "TRUNCATE TABLE "
                "analytics_cache, system_settings, retention_runs, correction_requests, "
                "ai_evaluation_records, ai_request_daily_rollup, "
                "ai_request_log, ai_model_registry, "
                "contact_verifications, notification_deliveries, notification_settings, "
                "channel_preferences, notification_templates, "
                "worker_appeal_events, worker_appeals, "
                "otp_codes, refresh_tokens, "
                "verification_tokens, report_decisions, assessment_reports, "
                "awarding_reviewer_assignments, "
                "sync_conflicts, sync_operations, sync_batches, "
                "evidence_access_logs, evidence_verifications, evidence_segments, "
                "evidence_integrity_flags, "
                "upload_sessions, evidence, "
                "scoring_flags, assessment_identity_checks, assessment_corrections, "
                "disputes, review_agreement_results, assessor_reviews, reviewer_assignments, "
                "training_proof_access_logs, training_enrolment_events, "
                "training_completion_proofs, training_enrolments, "
                "training_recommendations, training_plans, competency_training_map, "
                "training_modules, training_providers, "
                "skill_gap_results, skill_gap_runs, "
                "assessor_observations, "
                "assessment_results, "
                "document_access_logs, notifications, assessment_status_history, "
                "assessment_tasks, assessment_assignments, "
                "assessor_availability, assessor_credentials, assessor_profiles, "
                "worker_qualification_choices, qualification_matches, "
                "rubric_levels, rubrics, performance_criteria, qualification_nos, "
                "trade_packs, skill_taxonomies, "
                "qualification_packs, qualification_versions, qualifications, "
                "ai_tasks, ai_extraction_results, "
                "data_deletion_requests, worker_skills, worker_documents, "
                "work_experiences, worker_profiles, consents, users, audit_logs "
                "RESTART IDENTITY CASCADE"
            )
        )
        session.commit()
        try:
            redis_client = get_redis_client()
            keys = list(redis_client.scan_iter(match="ratelimit:*"))
            if keys:
                redis_client.delete(*keys)
        except Exception:
            pass
        yield session
        session.rollback()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """FastAPI TestClient wired to the test database session."""
    application = create_app()

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    application.dependency_overrides[get_db] = _override_get_db
    with TestClient(application, raise_server_exceptions=False) as test_client:
        yield test_client
    application.dependency_overrides.clear()
