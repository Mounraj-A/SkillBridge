import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy.orm import Session

from app.ai.embeddings import encode_normalized_texts
from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ConsentRequiredError,
    NotFoundError,
)
from app.core.rbac import ensure_worker_access
from app.modules.audit.service import AuditService
from app.modules.governance.ai_logging import track_ai_call
from app.modules.qualifications.matching.models import (
    QualificationMatch,
    WorkerQualificationChoice,
)
from app.modules.qualifications.matching.repository import MatchingRepository
from app.modules.qualifications.matching.schemas import (
    ChoiceStatus,
    MatchBand,
    MatchedNOSItem,
    QualificationMatchItem,
    QualificationMatchRunResponse,
    UnmatchedNOSItem,
    WorkerChoiceCreateRequest,
    WorkerQualificationChoiceRead,
    WorkerReviewRequestBody,
)
from app.modules.qualifications.models import QualificationVersion
from app.modules.qualifications.repository import QualificationRepository
from app.modules.qualifications.service import require_ready_embeddings
from app.modules.workers.repository import WorkerRepository
from app.modules.workers.service import RequestContext

SkillEmbedder = Callable[[list[str]], list[list[float]]]

MATCH_MODEL_VERSION = "1.0.0"
SUGGESTION_DISCLAIMER = (
    "These are suggested matches to help your assessor. "
    "Similarity is advisory only and does not determine assessment outcomes."
)


def current_engine_version() -> str:
    """
    Build deterministic matching engine version identifier embedding all calibration constants.

    NOTE: Calibration thresholds in Settings were fitted on a small illustrative sample
    (QP-ILLUSTRATIVE-001) and must be re-checked as additional qualifications are added.
    """
    return (
        f"p9-v1:f={settings.MATCH_SIM_FLOOR}:c={settings.MATCH_SIM_CEILING}:"
        f"m={settings.MATCH_NOS_MIN_STRENGTH}:s={settings.MATCH_BAND_STRONG_MIN}:"
        f"p={settings.MATCH_BAND_PARTIAL_MIN}"
    )


def calibrate_cosine_similarity(raw_cosine: float) -> float:
    """
    Map raw Sentence-BERT cosine similarity into calibrated match strength [0.0, 1.0].

    Raw MiniLM-L12-v2 cosine values cluster above zero even for unrelated domains, so
    a calibrated floor/ceiling linear rescale prevents misleading raw percentage scores.
    """
    span = settings.MATCH_SIM_CEILING - settings.MATCH_SIM_FLOOR
    if span <= 0:
        return 0.0
    scaled = (raw_cosine - settings.MATCH_SIM_FLOOR) / span
    return round(max(0.0, min(1.0, scaled)), 4)


def classify_match_band(score: float) -> MatchBand:
    """Map aggregate qualification match score [0.0, 1.0] to STRONG / PARTIAL / WEAK."""
    if score >= settings.MATCH_BAND_STRONG_MIN:
        return "STRONG"
    if score >= settings.MATCH_BAND_PARTIAL_MIN:
        return "PARTIAL"
    return "WEAK"


def compute_trade_hint(worker_trade: str | None, *, qual_title: str, qual_sector: str) -> bool:
    """Soft trade alignment check used only for explanation text and tie-breaking."""
    if not worker_trade or not worker_trade.strip():
        return False
    tokens = {tok for tok in re.findall(r"[a-zA-Z]{3,}", worker_trade.lower())}
    if not tokens:
        return False
    target_text = f"{qual_title} {qual_sector}".lower()
    return any(tok in target_text for tok in tokens)


def score_qualification_nos(
    *,
    nos_entries: list[tuple[int, str, str]],
    best_per_nos: dict[int, tuple[int | None, str, str, float]],
    trade_hint_matched: bool,
    qual_title: str,
) -> tuple[float, MatchBand, list[MatchedNOSItem], list[UnmatchedNOSItem], str]:
    """
    Aggregate per-NOS calibrated strengths into a qualification score and explanation.

    Score formula: 0.60 * (matched_nos_count / total_nos) + 0.40 * mean(nos_strength).
    """
    matched_nos: list[MatchedNOSItem] = []
    unmatched_nos: list[UnmatchedNOSItem] = []
    strengths: list[float] = []

    for nos_id, nos_code, nos_title in nos_entries:
        best = best_per_nos.get(nos_id)
        if best is None:
            unmatched_nos.append(
                UnmatchedNOSItem(
                    nos_id=nos_id,
                    nos_code=nos_code,
                    nos_title=nos_title,
                    best_strength=0.0,
                )
            )
            strengths.append(0.0)
            continue

        skill_id, skill_name, criterion_code, strength = best
        strengths.append(strength)
        if strength >= settings.MATCH_NOS_MIN_STRENGTH:
            matched_nos.append(
                MatchedNOSItem(
                    nos_id=nos_id,
                    nos_code=nos_code,
                    nos_title=nos_title,
                    matched_skill_id=skill_id,
                    matched_skill_name=skill_name,
                    matched_criterion_code=criterion_code,
                    strength=strength,
                )
            )
        else:
            unmatched_nos.append(
                UnmatchedNOSItem(
                    nos_id=nos_id,
                    nos_code=nos_code,
                    nos_title=nos_title,
                    best_strength=strength,
                )
            )

    total_nos = len(nos_entries)
    if total_nos == 0:
        score = 0.0
    else:
        coverage = len(matched_nos) / total_nos
        mean_strength = sum(strengths) / total_nos
        score = round(0.60 * coverage + 0.40 * mean_strength, 4)

    band = classify_match_band(score)
    matched_names = ", ".join(m.nos_title for m in matched_nos) if matched_nos else "none"
    unmatched_names = (
        ", ".join(u.nos_title for u in unmatched_nos) if unmatched_nos else "none"
    )
    hint_note = (
        " Worker trade aligns softly with qualification sector."
        if trade_hint_matched
        else ""
    )
    explanation = (
        f"Suggested match ({band}, score={score:.2f}) for '{qual_title}': "
        f"matched {len(matched_nos)} of {total_nos} NOS ({matched_names}); "
        f"unmatched NOS: ({unmatched_names}).{hint_note} "
        "Similarity is advisory only and does not imply assessment outcomes."
    )
    return score, band, matched_nos, unmatched_nos, explanation


def _to_match_item(
    row: QualificationMatch,
    *,
    worker_trade: str | None = None,
) -> QualificationMatchItem:
    ver = row.qualification_version
    qual = ver.qualification
    trade_hint = compute_trade_hint(
        worker_trade, qual_title=qual.title, qual_sector=qual.sector
    )
    return QualificationMatchItem(
        id=row.id,
        run_id=row.run_id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        qualification_code=qual.code,
        qualification_title=qual.title,
        nsqf_level=qual.nsqf_level,
        sector=qual.sector,
        version=ver.version,
        is_illustrative=qual.is_illustrative,
        score=row.score,
        band=cast(MatchBand, row.band),
        trade_hint_matched=trade_hint,
        matched_nos=[MatchedNOSItem(**m) for m in row.matched_nos],
        unmatched_nos=[UnmatchedNOSItem(**u) for u in row.unmatched_nos],
        input_skill_ids=[int(x) for x in row.input_skill_ids],
        model_name=row.model_name,
        model_version=row.model_version,
        engine_version=row.engine_version,
        explanation=row.explanation,
        created_at=row.created_at,
    )


def _to_choice_read(choice: WorkerQualificationChoice) -> WorkerQualificationChoiceRead:
    ver = choice.qualification_version
    qual = ver.qualification
    return WorkerQualificationChoiceRead(
        id=choice.id,
        worker_id=choice.worker_id,
        qualification_version_id=ver.id,
        qualification_id=qual.id,
        qualification_code=qual.code,
        qualification_title=qual.title,
        nsqf_level=qual.nsqf_level,
        is_illustrative=qual.is_illustrative,
        version=ver.version,
        chosen_version_status=ver.status,
        chosen_version_is_active=ver.is_active,
        match_id=choice.match_id,
        status=cast(ChoiceStatus, choice.status),
        note=choice.note,
        assessor_review_note=choice.assessor_review_note,
        reviewed_at=choice.reviewed_at,
        info_requested_at=choice.info_requested_at,
        created_at=choice.created_at,
        updated_at=choice.updated_at,
    )


class MatchingService:
    """Service for AI qualification matching suggestions and worker preferences."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = MatchingRepository(db)
        self.worker_repo = WorkerRepository(db)
        self.qual_repo = QualificationRepository(db)
        self.audit = AuditService(db)

    def _require_ai_consent(self, ctx: RequestContext) -> None:
        if self.worker_repo.has_active_consent(ctx.user.id, "AI"):
            return
        self.audit.log(
            actor_id=ctx.user.id,
            action="AI_CONSENT_BLOCKED",
            entity="consent",
            entity_id=None,
            old=None,
            new={
                "operation": "qualification_matching",
                "required_consents": ["AI"],
                "missing_consents": ["AI"],
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        raise ConsentRequiredError(
            message="Active consent required for qualification_matching: AI",
            details={"missing_consents": ["AI"]},
        )

    def _get_worker_profile_or_fail(self, user_id: int) -> Any:
        profile = self.worker_repo.get_profile_by_user_id(user_id)
        if profile is None:
            raise BadRequestError(
                "Please complete your profile and confirm at least one skill before matching."
            )
        return profile

    def run_match_for_worker(
        self,
        ctx: RequestContext,
        *,
        top_n: int = 5,
        force: bool = False,
        embedder: SkillEmbedder = encode_normalized_texts,
    ) -> QualificationMatchRunResponse:
        with track_ai_call("qualification_matching", db=self.db):
            self._require_ai_consent(ctx)
            profile = self._get_worker_profile_or_fail(ctx.user.id)

        confirmed_skills = [
            s for s in self.worker_repo.list_skills(profile.id) if s.status == "CONFIRMED"
        ]
        if not confirmed_skills:
            raise BadRequestError(
                "No confirmed skills found. Please confirm at least one skill on your "
                "AI Skills Review page before requesting qualification suggestions."
            )

        ready_versions = self.repo.list_active_ready_versions()
        if not ready_versions:
            return QualificationMatchRunResponse(
                run_id=None,
                reused_cached_run=False,
                no_strong_match=True,
                message="No active qualifications with ready embeddings are available right now.",
                disclaimer=SUGGESTION_DISCLAIMER,
                suggestions=[],
            )

        target_model = settings.SBERT_MODEL_NAME
        for ver in ready_versions:
            require_ready_embeddings(ver)
            if ver.embedding_model != target_model:
                raise ConflictError(
                    f"Qualification '{ver.qualification.code}' version '{ver.version}' was "
                    f"embedded with model '{ver.embedding_model}', which differs from the "
                    f"current skill embedding model '{target_model}'. "
                    "Recompute qualification embeddings before matching."
                )

        eng_ver = current_engine_version()
        skill_ids = [s.id for s in confirmed_skills]
        version_ids = {v.id for v in ready_versions}

        latest_run = self.repo.get_latest_run_matches(profile.id)
        if (
            not force
            and latest_run
            and latest_run[0].input_skill_ids == skill_ids
            and all(s.updated_at <= latest_run[0].created_at for s in confirmed_skills)
            and {m.qualification_version_id for m in latest_run} == version_ids
            and latest_run[0].model_name == target_model
            and latest_run[0].engine_version == eng_ver
        ):
            items = [_to_match_item(m, worker_trade=profile.trade) for m in latest_run[:top_n]]
            no_strong = all(item.band == "WEAK" for item in items)
            return QualificationMatchRunResponse(
                run_id=latest_run[0].run_id,
                reused_cached_run=True,
                no_strong_match=no_strong,
                message=(
                    "Showing your latest suggested matches (confirmed skills and active "
                    "qualifications are unchanged). Use Run Again to recompute."
                ),
                disclaimer=SUGGESTION_DISCLAIMER,
                suggestions=items,
            )

        skill_vectors = embedder([s.skill_name for s in confirmed_skills])
        run_id = uuid.uuid4().hex
        now = datetime.now(UTC)

        scored_candidates: list[
            tuple[
                float,
                bool,
                int,
                QualificationVersion,
                list[MatchedNOSItem],
                list[UnmatchedNOSItem],
                str,
                MatchBand,
            ]
        ] = []

        for ver in ready_versions:
            qual = ver.qualification
            best_per_nos: dict[int, tuple[int | None, str, str, float]] = {}

            for skill, svec in zip(confirmed_skills, skill_vectors, strict=True):
                sim_rows = self.repo.query_version_criterion_similarities(
                    version_id=ver.id,
                    skill_vector=svec,
                )
                for nos_id, criterion_code, raw_sim in sim_rows:
                    strength = calibrate_cosine_similarity(raw_sim)
                    prev = best_per_nos.get(nos_id)
                    if prev is None or strength > prev[3]:
                        best_per_nos[nos_id] = (
                            skill.id,
                            skill.skill_name,
                            criterion_code,
                            strength,
                        )

            nos_entries = [(n.id, n.nos_code, n.title) for n in ver.nos_items]
            trade_hint = compute_trade_hint(
                profile.trade, qual_title=qual.title, qual_sector=qual.sector
            )
            score, band, matched_nos, unmatched_nos, explanation = score_qualification_nos(
                nos_entries=nos_entries,
                best_per_nos=best_per_nos,
                trade_hint_matched=trade_hint,
                qual_title=qual.title,
            )
            scored_candidates.append(
                (score, trade_hint, qual.id, ver, matched_nos, unmatched_nos, explanation, band)
            )

        scored_candidates.sort(key=lambda item: (-item[0], not item[1], item[2]))
        selected = scored_candidates[:top_n]

        match_rows: list[QualificationMatch] = []
        for score, _hint, _qid, ver, matched_nos, unmatched_nos, explanation, band in selected:
            row = QualificationMatch(
                run_id=run_id,
                worker_id=profile.id,
                qualification_version_id=ver.id,
                score=score,
                band=band,
                matched_nos=[m.model_dump() for m in matched_nos],
                unmatched_nos=[u.model_dump() for u in unmatched_nos],
                input_skill_ids=skill_ids,
                model_name=target_model,
                model_version=MATCH_MODEL_VERSION,
                engine_version=eng_ver,
                explanation=explanation,
                created_at=now,
            )
            row.qualification_version = ver
            match_rows.append(row)

        self.repo.add_matches(match_rows)
        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_MATCH_RUN",
            entity="qualification_match",
            entity_id=run_id,
            old=None,
            new={
                "worker_id": profile.id,
                "input_skill_ids": skill_ids,
                "results": [
                    {
                        "qualification_version_id": m.qualification_version_id,
                        "score": m.score,
                        "band": m.band,
                    }
                    for m in match_rows
                ],
                "model_name": target_model,
                "engine_version": eng_ver,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()

        items = [_to_match_item(m, worker_trade=profile.trade) for m in match_rows]
        no_strong = not items or all(item.band == "WEAK" for item in items)
        summary_msg = (
            "No strong suggested match found for your confirmed skills yet."
            if no_strong
            else f"Generated {len(items)} suggested qualification match(es) for review."
        )
        return QualificationMatchRunResponse(
            run_id=run_id,
            reused_cached_run=False,
            no_strong_match=no_strong,
            message=summary_msg,
            disclaimer=SUGGESTION_DISCLAIMER,
            suggestions=items,
        )

    def get_latest_matches(
        self,
        ctx: RequestContext,
        *,
        worker_id: int | None = None,
    ) -> QualificationMatchRunResponse:
        if ctx.user.role == "WORKER":
            own_profile = self.worker_repo.get_profile_by_user_id(ctx.user.id)
            if own_profile is None:
                return QualificationMatchRunResponse(
                    run_id=None,
                    reused_cached_run=False,
                    no_strong_match=True,
                    message="No suggested matches recorded yet.",
                    disclaimer=SUGGESTION_DISCLAIMER,
                    suggestions=[],
                )
            if worker_id is not None and worker_id != own_profile.id:
                target_profile = self.worker_repo.get_profile_by_id(worker_id)
                ensure_worker_access(
                    self.db,
                    actor=ctx.user,
                    worker_user_id=target_profile.user_id if target_profile else -1,
                    worker_id=worker_id,
                )
            target = own_profile
        else:
            if worker_id is None:
                raise BadRequestError(
                    "worker_id query parameter is required for ASSESSOR and ADMIN."
                )
            target_profile = self.worker_repo.get_profile_by_id(worker_id)
            if target_profile is None:
                raise NotFoundError("Worker profile not found")
            ensure_worker_access(
                self.db,
                actor=ctx.user,
                worker_user_id=target_profile.user_id,
                worker_id=target_profile.id,
            )
            target = target_profile

        rows = self.repo.get_latest_run_matches(target.id)
        if not rows:
            return QualificationMatchRunResponse(
                run_id=None,
                reused_cached_run=False,
                no_strong_match=True,
                message="No suggested matches recorded yet.",
                disclaimer=SUGGESTION_DISCLAIMER,
                suggestions=[],
            )
        items = [_to_match_item(m, worker_trade=target.trade) for m in rows]
        no_strong = all(item.band == "WEAK" for item in items)
        return QualificationMatchRunResponse(
            run_id=rows[0].run_id,
            reused_cached_run=True,
            no_strong_match=no_strong,
            message=(
                "No strong suggested match found in latest run."
                if no_strong
                else "Latest suggested qualification matches loaded."
            ),
            disclaimer=SUGGESTION_DISCLAIMER,
            suggestions=items,
        )

    def get_my_choice(self, ctx: RequestContext) -> WorkerQualificationChoiceRead | None:
        profile = self.worker_repo.get_profile_by_user_id(ctx.user.id)
        if profile is None:
            return None
        choice = self.repo.get_choice_by_worker_id(profile.id)
        if choice is None:
            return None
        return _to_choice_read(choice)

    def choose_qualification(
        self, ctx: RequestContext, payload: WorkerChoiceCreateRequest
    ) -> WorkerQualificationChoiceRead:
        profile = self._get_worker_profile_or_fail(ctx.user.id)
        version = self.qual_repo.get_version(payload.qualification_version_id)
        if version is None or not version.is_active or version.status != "ACTIVE":
            raise ConflictError(
                "Only an ACTIVE qualification version can be chosen. "
                "Please select an active version."
            )
        require_ready_embeddings(version)

        if payload.match_id is not None:
            match_row = self.repo.get_match_by_id(payload.match_id, profile.id)
            if match_row is None:
                raise NotFoundError("Referenced match suggestion not found for this worker.")

        existing = self.repo.get_choice_by_worker_id(profile.id)
        now = datetime.now(UTC)
        clean_note = payload.note.strip() if payload.note and payload.note.strip() else None

        if existing is not None:
            if existing.status == "CONFIRMED_BY_ASSESSOR":
                raise ConflictError(
                    "Cannot change qualification choice after an assessor has confirmed it."
                )
            old_state = {
                "qualification_version_id": existing.qualification_version_id,
                "match_id": existing.match_id,
                "status": existing.status,
                "note": existing.note,
                "assessor_review_note": existing.assessor_review_note,
            }
            existing.qualification_version_id = version.id
            existing.match_id = payload.match_id
            # Changing or re-choosing resets status to CHOSEN and clears prior review flags.
            existing.status = "CHOSEN"
            existing.note = clean_note
            existing.assessor_review_note = None
            existing.reviewed_by = None
            existing.reviewed_at = None
            existing.info_requested_at = None
            existing.updated_at = now
            self.db.flush()
            self.audit.log(
                actor_id=ctx.user.id,
                action="QUALIFICATION_CHOICE_CHANGED",
                entity="worker_qualification_choice",
                entity_id=existing.id,
                old=old_state,
                new={
                    "qualification_version_id": existing.qualification_version_id,
                    "match_id": existing.match_id,
                    "status": "CHOSEN",
                    "note": existing.note,
                },
                ip=ctx.ip,
                device=ctx.device,
            )
            self.db.commit()
            refreshed = self.repo.get_choice_by_worker_id(profile.id)
            assert refreshed is not None
            return _to_choice_read(refreshed)

        choice = WorkerQualificationChoice(
            worker_id=profile.id,
            qualification_version_id=version.id,
            match_id=payload.match_id,
            status="CHOSEN",
            note=clean_note,
            created_at=now,
            updated_at=now,
        )
        self.repo.add_choice(choice)
        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_CHOICE_SELECTED",
            entity="worker_qualification_choice",
            entity_id=choice.id,
            old=None,
            new={
                "qualification_version_id": choice.qualification_version_id,
                "match_id": choice.match_id,
                "status": "CHOSEN",
                "note": choice.note,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        refreshed = self.repo.get_choice_by_worker_id(profile.id)
        assert refreshed is not None
        return _to_choice_read(refreshed)

    def request_review(
        self, ctx: RequestContext, payload: WorkerReviewRequestBody | None = None
    ) -> WorkerQualificationChoiceRead:
        profile = self._get_worker_profile_or_fail(ctx.user.id)
        existing = self.repo.get_choice_by_worker_id(profile.id)
        if existing is None:
            raise BadRequestError("Choose a suggested qualification before requesting review.")
        if existing.status in {"CONFIRMED_BY_ASSESSOR", "REJECTED_BY_ASSESSOR"}:
            raise ConflictError("Qualification choice has already been reviewed by an assessor.")
        if (
            not existing.qualification_version.is_active
            or existing.qualification_version.status != "ACTIVE"
        ):
            raise ConflictError(
                "Your previously chosen qualification version is no longer active. "
                "Please choose an active qualification version first."
            )

        old_state = {"status": existing.status, "note": existing.note}
        existing.status = "REVIEW_REQUESTED"
        if payload and payload.note is not None:
            existing.note = payload.note.strip() or None
        existing.updated_at = datetime.now(UTC)

        self.audit.log(
            actor_id=ctx.user.id,
            action="QUALIFICATION_REVIEW_REQUESTED",
            entity="worker_qualification_choice",
            entity_id=existing.id,
            old=old_state,
            new={
                "qualification_version_id": existing.qualification_version_id,
                "status": "REVIEW_REQUESTED",
                "note": existing.note,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        refreshed = self.repo.get_choice_by_worker_id(profile.id)
        assert refreshed is not None
        return _to_choice_read(refreshed)
