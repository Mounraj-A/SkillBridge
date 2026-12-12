"""
Pure, deterministic, rule-based training recommendation engine (P19).

Guarantees:
- Pure function over plain dataclasses: zero DB access, zero network calls, zero AI/ML,
  zero AI consent needed.
- Never invents courses: recommends ONLY active modules from the approved catalogue
  whose provider is active (and never ILLUSTRATIVE when `is_production=True`).
- Reads ONLY results from the latest APPROVED skill-gap run, and produces recommendations
  ONLY for `GAP_IDENTIFIED` and `PARTIALLY_DEMONSTRATED` items (never `DEMONSTRATED` or
  `PENDING_VERIFICATION`).
- Resolves mappings strictly by stable codes `(qualification_code, nos_code, criterion_code)`.
- Evaluates `next_start_date` strictly against caller-supplied `reference_date` (Asia/Kolkata).
- Detects circular prerequisites and emits data-quality warnings without infinite loops.
- `completed_module_codes` is populated from the worker's `COMPLETED` training enrolments
  (by module code) when generating a new plan; existing `APPROVED` plans never change.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

RECOMMENDATION_ENGINE_VERSION = "training-rules-v1.0"
NON_CERTIFYING_DISCLAIMER = "This is not a certificate and not a pass/fail decision."
DEFAULT_MAX_ALTERNATIVES_PER_GAP = 3
ALLOWED_TRAINING_MODES: tuple[str, ...] = ("CLASSROOM", "ONLINE", "BLENDED", "ON_THE_JOB")
_RECOMMENDABLE_STATUSES: frozenset[str] = frozenset(
    {"GAP_IDENTIFIED", "PARTIALLY_DEMONSTRATED"}
)


def normalize_location(value: str | None) -> str:
    """Normalize location text by collapsing internal whitespace and casefolding."""
    return " ".join((value or "").strip().lower().split())


def _norm_lang(value: str | None) -> str:
    return (value or "").strip().lower()


def _dec_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{Decimal(str(value)):.2f}"


@dataclass(frozen=True)
class GapResultForTraining:
    """One criterion outcome taken from an APPROVED skill-gap run."""

    criterion_id: int
    criterion_code: str
    criterion_description: str
    nos_code: str
    status: str
    critical: bool


@dataclass(frozen=True)
class ProviderSnapshot:
    provider_id: int
    name: str
    location: str
    region: str
    active: bool
    is_illustrative: bool = False


@dataclass(frozen=True)
class ModuleSnapshot:
    module_id: int
    revision: int
    code: str
    title: str
    description: str
    duration_hours: Decimal
    mode: str
    languages: tuple[str, ...]
    provider_id: int
    location: str
    prerequisites_text: str | None
    prerequisite_module_codes: tuple[str, ...]
    seats_available: int | None
    next_start_date: date | None
    availability_note: str | None
    resource_url: str | None
    active: bool
    is_illustrative: bool = False


@dataclass(frozen=True)
class MappingSnapshot:
    mapping_id: int
    module_code: str
    qualification_code: str
    nos_code: str
    criterion_code: str | None
    relevance_weight: int
    note: str | None
    active: bool


@dataclass(frozen=True)
class WorkerContextSnapshot:
    preferred_language: str
    location: str | None
    # Populated from COMPLETED training enrolments (by module code) when generating a NEW plan.
    completed_module_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecommendationInput:
    qualification_code: str
    full_programme_hours: Decimal | None
    gap_results: tuple[GapResultForTraining, ...]
    providers: dict[int, ProviderSnapshot]
    modules: tuple[ModuleSnapshot, ...]
    mappings: tuple[MappingSnapshot, ...]
    worker: WorkerContextSnapshot
    reference_date: date
    is_production: bool = False
    max_alternatives_per_gap: int = DEFAULT_MAX_ALTERNATIVES_PER_GAP


@dataclass(frozen=True)
class CoveredGapEntry:
    criterion_id: int
    criterion_code: str
    criterion_description: str
    nos_code: str
    gap_status: str
    critical: bool
    relevance_weight: int


@dataclass(frozen=True)
class RecommendationReason:
    code: str
    label: str
    detail: str


@dataclass(frozen=True)
class UnavailableModuleNotice:
    module_id: int
    module_code: str
    title: str
    reason: str


@dataclass(frozen=True)
class UncoveredGapNotice:
    criterion_id: int
    criterion_code: str
    criterion_description: str
    nos_code: str
    gap_status: str
    critical: bool
    reason: str


@dataclass(frozen=True)
class RecommendedModulePlanItem:
    module_id: int
    module_revision: int
    module_code: str
    rank: int
    covers: tuple[CoveredGapEntry, ...]
    reasons: tuple[RecommendationReason, ...]
    is_alternative: bool
    alternative_of_module_code: str | None
    prerequisite_of_module_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecommendationOutput:
    engine_version: str
    input_fingerprint: str
    reference_date: date
    recommendations: tuple[RecommendedModulePlanItem, ...]
    uncovered_gaps: tuple[UncoveredGapNotice, ...]
    unavailable_modules: tuple[UnavailableModuleNotice, ...]
    data_quality_warnings: tuple[str, ...]
    total_recommended_hours: Decimal
    full_programme_hours: Decimal | None
    training_saved_hours: Decimal | None
    disclaimer: str = NON_CERTIFYING_DISCLAIMER


def detect_prerequisite_cycles(
    modules_by_code: dict[str, ModuleSnapshot],
) -> tuple[set[tuple[str, str]], tuple[str, ...]]:
    """
    Detect cycles in module prerequisite graphs using DFS coloring.

    Returns (ignored_cycle_edges, human-readable data_quality_warnings).
    Never loops even on self-loops or multi-node cycles.
    """
    ignored_edges: set[tuple[str, str]] = set()
    warnings: list[str] = []
    # 0 = unvisited, 1 = visiting (on stack), 2 = done
    state: dict[str, int] = {}

    def _dfs(code: str) -> None:
        state[code] = 1
        mod = modules_by_code.get(code)
        if mod is not None:
            for pre in mod.prerequisite_module_codes:
                if pre not in modules_by_code:
                    continue
                pre_state = state.get(pre, 0)
                if pre_state == 1:
                    ignored_edges.add((code, pre))
                    warnings.append(
                        f"Circular prerequisite detected involving module '{code}' -> '{pre}'; "
                        "cycle edge was ignored."
                    )
                elif pre_state == 0:
                    _dfs(pre)
        state[code] = 2

    for code in sorted(modules_by_code):
        if state.get(code, 0) == 0:
            _dfs(code)

    return ignored_edges, tuple(warnings)


def compute_recommendation_input_fingerprint(payload: RecommendationInput) -> str:
    """Hash recommendation inputs + reference_date (Asia/Kolkata) for draft idempotency."""
    canonical = {
        "engine_version": RECOMMENDATION_ENGINE_VERSION,
        "qualification_code": payload.qualification_code,
        "full_programme_hours": _dec_str(payload.full_programme_hours),
        "reference_date": payload.reference_date.isoformat(),
        "is_production": payload.is_production,
        "max_alternatives_per_gap": payload.max_alternatives_per_gap,
        "worker": {
            "preferred_language": _norm_lang(payload.worker.preferred_language),
            "location": normalize_location(payload.worker.location),
            "completed_module_codes": sorted(payload.worker.completed_module_codes),
        },
        "gaps": [
            {
                "criterion_id": g.criterion_id,
                "criterion_code": g.criterion_code,
                "nos_code": g.nos_code,
                "status": g.status,
                "critical": g.critical,
            }
            for g in sorted(payload.gap_results, key=lambda x: x.criterion_id)
            if g.status in _RECOMMENDABLE_STATUSES
        ],
        "modules": [
            {
                "module_id": m.module_id,
                "revision": m.revision,
                "code": m.code,
                "duration_hours": _dec_str(m.duration_hours),
                "mode": m.mode,
                "languages": list(m.languages),
                "location": m.location,
                "seats_available": m.seats_available,
                "next_start_date": m.next_start_date.isoformat() if m.next_start_date else None,
                "prereqs": list(m.prerequisite_module_codes),
                "prereq_text": m.prerequisites_text,
                "active": m.active,
                "is_illustrative": m.is_illustrative,
                "provider_active": (
                    payload.providers[m.provider_id].active
                    if m.provider_id in payload.providers
                    else False
                ),
                "provider_illustrative": (
                    payload.providers[m.provider_id].is_illustrative
                    if m.provider_id in payload.providers
                    else False
                ),
            }
            for m in sorted(payload.modules, key=lambda x: (x.code, x.revision, x.module_id))
        ],
        "mappings": [
            {
                "mapping_id": mp.mapping_id,
                "module_code": mp.module_code,
                "qualification_code": mp.qualification_code,
                "nos_code": mp.nos_code,
                "criterion_code": mp.criterion_code,
                "weight": mp.relevance_weight,
                "active": mp.active,
            }
            for mp in sorted(payload.mappings, key=lambda x: x.mapping_id)
            if mp.active and mp.qualification_code == payload.qualification_code
        ],
    }
    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _language_matches(worker_lang: str, module_langs: tuple[str, ...]) -> bool:
    wl = _norm_lang(worker_lang)
    if not wl:
        return False
    wl_base = wl.split("-")[0]
    for ml in module_langs:
        ml_norm = _norm_lang(ml)
        if ml_norm == wl or ml_norm.split("-")[0] == wl_base:
            return True
    return False


def _location_mode_rank(
    worker_location: str | None,
    module: ModuleSnapshot,
    provider: ProviderSnapshot,
) -> tuple[int, int]:
    """
    Tie-breaker ranking helper ONLY (never excludes a module).

    Normalizes case and whitespace before comparison.
    """
    w_loc = normalize_location(worker_location)
    m_loc = normalize_location(module.location)
    p_loc = normalize_location(provider.location)

    loc_matches = bool(w_loc) and (w_loc in (m_loc, p_loc))
    if loc_matches:
        loc_tier = 0
    elif module.mode == "ONLINE":
        loc_tier = 1
    else:
        loc_tier = 2

    mode_priority = {"BLENDED": 0, "ON_THE_JOB": 1, "CLASSROOM": 2, "ONLINE": 3}.get(
        module.mode, 4
    )
    return loc_tier, mode_priority


def recommend_training(payload: RecommendationInput) -> RecommendationOutput:
    """
    Deterministically map skill gaps to active, available catalogue modules,
    order prerequisites ahead of dependent modules, rank candidates, and compute
    total & saved hours without using AI or score numbers.
    """
    fingerprint = compute_recommendation_input_fingerprint(payload)
    gaps = sorted(
        (g for g in payload.gap_results if g.status in _RECOMMENDABLE_STATUSES),
        key=lambda x: x.criterion_id,
    )

    modules_by_code = {m.code: m for m in payload.modules}
    ignored_cycle_edges, cycle_warnings = detect_prerequisite_cycles(modules_by_code)

    # Filter active, eligible, available modules (tracking mapped unavailable ones).
    eligible_modules: dict[str, ModuleSnapshot] = {}
    unavailable_by_code: dict[str, UnavailableModuleNotice] = {}
    for m in sorted(payload.modules, key=lambda x: x.code):
        prov = payload.providers.get(m.provider_id)
        if not m.active or prov is None or not prov.active:
            continue
        if payload.is_production and (m.is_illustrative or prov.is_illustrative):
            continue
        if m.seats_available is not None and m.seats_available <= 0:
            unavailable_by_code[m.code] = UnavailableModuleNotice(
                module_id=m.module_id,
                module_code=m.code,
                title=m.title,
                reason="ZERO_SEATS",
            )
            continue
        if m.next_start_date is not None and m.next_start_date < payload.reference_date:
            unavailable_by_code[m.code] = UnavailableModuleNotice(
                module_id=m.module_id,
                module_code=m.code,
                title=m.title,
                reason="PAST_START_DATE",
            )
            continue
        eligible_modules[m.code] = m

    # Resolve active mappings for this qualification by stable codes.
    relevant_mappings = [
        mp
        for mp in payload.mappings
        if mp.active and mp.qualification_code == payload.qualification_code
    ]

    # Map each gap criterion_id -> {module_code: best MappingSnapshot}
    gap_to_modules: dict[int, dict[str, MappingSnapshot]] = defaultdict(dict)
    unavailable_seen: dict[str, UnavailableModuleNotice] = {}

    for g in gaps:
        for mp in relevant_mappings:
            if mp.nos_code != g.nos_code:
                continue
            if mp.criterion_code is not None and mp.criterion_code != g.criterion_code:
                continue
            if mp.module_code in unavailable_by_code:
                unavailable_seen[mp.module_code] = unavailable_by_code[mp.module_code]
                continue
            if mp.module_code not in eligible_modules:
                continue
            existing = gap_to_modules[g.criterion_id].get(mp.module_code)
            if existing is None or mp.relevance_weight > existing.relevance_weight:
                gap_to_modules[g.criterion_id][mp.module_code] = mp

    uncovered_gaps: list[UncoveredGapNotice] = []
    covered_gaps: list[GapResultForTraining] = []
    for g in gaps:
        if gap_to_modules[g.criterion_id]:
            covered_gaps.append(g)
        else:
            uncovered_gaps.append(
                UncoveredGapNotice(
                    criterion_id=g.criterion_id,
                    criterion_code=g.criterion_code,
                    criterion_description=g.criterion_description,
                    nos_code=g.nos_code,
                    gap_status=g.status,
                    critical=g.critical,
                    reason="No approved module available",
                )
            )

    # Aggregate coverage across all gaps per eligible module.
    module_covers: dict[str, list[CoveredGapEntry]] = defaultdict(list)
    for g in covered_gaps:
        for mcode, mp in gap_to_modules[g.criterion_id].items():
            module_covers[mcode].append(
                CoveredGapEntry(
                    criterion_id=g.criterion_id,
                    criterion_code=g.criterion_code,
                    criterion_description=g.criterion_description,
                    nos_code=g.nos_code,
                    gap_status=g.status,
                    critical=g.critical,
                    relevance_weight=mp.relevance_weight,
                )
            )

    def _sort_key(
        mcode: str, entries: list[CoveredGapEntry] | None = None
    ) -> tuple[int, int, int, int, int, int, Decimal, str]:
        mod = eligible_modules[mcode]
        prov = payload.providers[mod.provider_id]
        cov = entries if entries is not None else module_covers.get(mcode, [])
        has_critical = 0 if any(e.critical for e in cov) else 1
        has_gap = 0 if any(e.gap_status == "GAP_IDENTIFIED" for e in cov) else 1
        total_weight = sum(e.relevance_weight for e in cov)
        lang_mismatch = (
            0 if _language_matches(payload.worker.preferred_language, mod.languages) else 1
        )
        loc_tier, mode_prio = _location_mode_rank(payload.worker.location, mod, prov)
        return (
            has_critical,
            has_gap,
            -total_weight,
            lang_mismatch,
            loc_tier,
            mode_prio,
            Decimal(str(mod.duration_hours)),
            mod.code,
        )

    # Choose the best primary module per covered gap, deduplicating by module_code so
    # any module covering multiple gaps appears ONCE.
    primary_codes: set[str] = set()
    best_primary_for_gap: dict[int, str] = {}
    for g in covered_gaps:
        candidates = sorted(
            gap_to_modules[g.criterion_id].keys(),
            key=lambda mc: _sort_key(mc),
        )
        best_code = candidates[0]
        primary_codes.add(best_code)
        best_primary_for_gap[g.criterion_id] = best_code

    # Add uncompleted eligible prerequisites for primary modules (without looping).
    completed_set = set(payload.worker.completed_module_codes)
    prereq_links: dict[str, set[str]] = defaultdict(set)  # prereq_code -> {dependent_codes}

    def _collect_prereqs(dep_code: str, seen: set[str]) -> None:
        mod = eligible_modules.get(dep_code)
        if mod is None:
            return
        for pre_code in mod.prerequisite_module_codes:
            if (dep_code, pre_code) in ignored_cycle_edges:
                continue
            if pre_code in completed_set or pre_code not in eligible_modules:
                continue
            prereq_links[pre_code].add(dep_code)
            primary_codes.add(pre_code)
            if pre_code not in seen:
                _collect_prereqs(pre_code, seen | {pre_code})

    for mc in list(primary_codes):
        _collect_prereqs(mc, {mc})

    # Order primary modules: sort globally by ranking key, then ensure prerequisites come before
    # any module that depends on them while staying deterministic.
    sorted_primaries = sorted(primary_codes, key=lambda mc: _sort_key(mc))
    ordered_primaries: list[str] = []
    placed: set[str] = set()

    def _emit_primary(mc: str, stack: set[str]) -> None:
        if mc in placed:
            return
        mod = eligible_modules[mc]
        for pre_code in sorted(mod.prerequisite_module_codes):
            if (
                pre_code in primary_codes
                and (mc, pre_code) not in ignored_cycle_edges
                and pre_code not in stack
            ):
                _emit_primary(pre_code, stack | {pre_code})
        if mc not in placed:
            placed.add(mc)
            ordered_primaries.append(mc)

    for mc in sorted_primaries:
        _emit_primary(mc, {mc})

    # Choose up to `max_alternatives_per_gap` distinct alternative modules per covered gap.
    alt_cap = max(0, payload.max_alternatives_per_gap)
    alt_primary_target: dict[str, str] = {}
    alt_candidates_order: list[str] = []
    for g in covered_gaps:
        cands = sorted(
            (mc for mc in gap_to_modules[g.criterion_id] if mc not in primary_codes),
            key=lambda mc: _sort_key(mc),
        )
        for mc in cands[:alt_cap]:
            if mc not in alt_primary_target:
                alt_primary_target[mc] = best_primary_for_gap[g.criterion_id]
                alt_candidates_order.append(mc)

    alt_candidates_sorted = sorted(alt_candidates_order, key=lambda mc: _sort_key(mc))

    def _build_reasons(
        mcode: str,
        cov: list[CoveredGapEntry],
        *,
        is_alt: bool,
        alt_of: str | None,
    ) -> tuple[RecommendationReason, ...]:
        mod = eligible_modules[mcode]
        prov = payload.providers[mod.provider_id]
        reasons: list[RecommendationReason] = []
        if any(e.critical for e in cov):
            reasons.append(
                RecommendationReason(
                    code="COVERS_CRITICAL_ITEM",
                    label="Covers required safety or mandatory skill",
                    detail="Addresses a critical competency requirement.",
                )
            )
        if any(e.gap_status == "GAP_IDENTIFIED" for e in cov):
            reasons.append(
                RecommendationReason(
                    code="COVERS_IDENTIFIED_GAP",
                    label="Addresses identified skill gap",
                    detail="Targets a skill not yet demonstrated in the practical session.",
                )
            )
        elif any(e.gap_status == "PARTIALLY_DEMONSTRATED" for e in cov):
            reasons.append(
                RecommendationReason(
                    code="COVERS_PARTIAL_GAP",
                    label="Builds partly shown skill",
                    detail="Helps strengthen a skill that was partly demonstrated.",
                )
            )
        if len(cov) > 1:
            reasons.append(
                RecommendationReason(
                    code="MULTI_GAP_COVERAGE",
                    label="Covers multiple skill gaps",
                    detail="Single module mapped across multiple competencies.",
                )
            )
        if mcode in prereq_links:
            dep_titles = ", ".join(
                eligible_modules[d].title for d in sorted(prereq_links[mcode])
            )
            reasons.append(
                RecommendationReason(
                    code="PREREQUISITE_FIRST",
                    label="Required foundation module",
                    detail=f"Scheduled before dependent training: {dep_titles}.",
                )
            )
        if mod.prerequisites_text:
            reasons.append(
                RecommendationReason(
                    code="PREREQUISITE_NOTE",
                    label="Prerequisite note",
                    detail=mod.prerequisites_text,
                )
            )
        if _language_matches(payload.worker.preferred_language, mod.languages):
            reasons.append(
                RecommendationReason(
                    code="LANGUAGE_MATCH",
                    label="Preferred language available",
                    detail="Offered in the worker's preferred language.",
                )
            )
        w_loc = normalize_location(payload.worker.location)
        if w_loc and (
            w_loc == normalize_location(mod.location)
            or w_loc == normalize_location(prov.location)
        ):
            reasons.append(
                RecommendationReason(
                    code="LOCATION_MATCH",
                    label="Local training centre match",
                    detail=f"Available in {prov.location}.",
                )
            )
        if is_alt and alt_of:
            reasons.append(
                RecommendationReason(
                    code="ALTERNATIVE_OPTION",
                    label="Alternative training option",
                    detail=f"Alternative option to '{eligible_modules[alt_of].title}'.",
                )
            )
        return tuple(reasons)

    items: list[RecommendedModulePlanItem] = []
    rank_counter = 1
    for mcode in ordered_primaries:
        mod = eligible_modules[mcode]
        cov = sorted(module_covers.get(mcode, []), key=lambda e: e.criterion_id)
        items.append(
            RecommendedModulePlanItem(
                module_id=mod.module_id,
                module_revision=mod.revision,
                module_code=mod.code,
                rank=rank_counter,
                covers=tuple(cov),
                reasons=_build_reasons(mcode, cov, is_alt=False, alt_of=None),
                is_alternative=False,
                alternative_of_module_code=None,
                prerequisite_of_module_codes=tuple(sorted(prereq_links.get(mcode, set()))),
            )
        )
        rank_counter += 1

    for mcode in alt_candidates_sorted:
        mod = eligible_modules[mcode]
        cov = sorted(module_covers.get(mcode, []), key=lambda e: e.criterion_id)
        alt_of = alt_primary_target[mcode]
        items.append(
            RecommendedModulePlanItem(
                module_id=mod.module_id,
                module_revision=mod.revision,
                module_code=mod.code,
                rank=rank_counter,
                covers=tuple(cov),
                reasons=_build_reasons(mcode, cov, is_alt=True, alt_of=alt_of),
                is_alternative=True,
                alternative_of_module_code=alt_of,
                prerequisite_of_module_codes=(),
            )
        )
        rank_counter += 1

    # Sum hours across distinct primary modules only.
    total_hours = sum(
        (Decimal(str(eligible_modules[mc].duration_hours)) for mc in ordered_primaries),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))

    saved_hours: Decimal | None = None
    if payload.full_programme_hours is not None:
        saved_hours = (
            Decimal(str(payload.full_programme_hours)) - total_hours
        ).quantize(Decimal("0.01"))

    return RecommendationOutput(
        engine_version=RECOMMENDATION_ENGINE_VERSION,
        input_fingerprint=fingerprint,
        reference_date=payload.reference_date,
        recommendations=tuple(items),
        uncovered_gaps=tuple(uncovered_gaps),
        unavailable_modules=tuple(
            sorted(unavailable_seen.values(), key=lambda x: x.module_code)
        ),
        data_quality_warnings=cycle_warnings,
        total_recommended_hours=total_hours,
        full_programme_hours=(
            Decimal(str(payload.full_programme_hours)).quantize(Decimal("0.01"))
            if payload.full_programme_hours is not None
            else None
        ),
        training_saved_hours=saved_hours,
        disclaimer=NON_CERTIFYING_DISCLAIMER,
    )
