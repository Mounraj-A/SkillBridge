"""Pure unit tests (>=30 cases) for the P19 rule-based training recommendation engine."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from app.ai.recommendation import (
    DEFAULT_MAX_ALTERNATIVES_PER_GAP,
    NON_CERTIFYING_DISCLAIMER,
    RECOMMENDATION_ENGINE_VERSION,
    GapResultForTraining,
    MappingSnapshot,
    ModuleSnapshot,
    ProviderSnapshot,
    RecommendationInput,
    WorkerContextSnapshot,
    normalize_location,
    recommend_training,
)

TODAY_IST = date(2026, 12, 7)


def _prov(
    pid: int = 1,
    *,
    location: str = "Chennai",
    active: bool = True,
    is_illustrative: bool = False,
) -> ProviderSnapshot:
    return ProviderSnapshot(
        provider_id=pid,
        name=f"Provider {pid}",
        location=location,
        region="Tamil Nadu",
        active=active,
        is_illustrative=is_illustrative,
    )


def _mod(
    mid: int,
    code: str,
    *,
    provider_id: int = 1,
    duration: Decimal = Decimal("8.00"),
    mode: str = "CLASSROOM",
    languages: tuple[str, ...] = ("en",),
    location: str = "Chennai",
    prereq_text: str | None = None,
    prereq_codes: tuple[str, ...] = (),
    seats: int | None = 10,
    start_date: date | None = date(2026, 12, 20),
    active: bool = True,
    is_illustrative: bool = False,
    revision: int = 1,
) -> ModuleSnapshot:
    return ModuleSnapshot(
        module_id=mid,
        revision=revision,
        code=code,
        title=f"Module {code}",
        description=f"Learn {code}",
        duration_hours=duration,
        mode=mode,
        languages=languages,
        provider_id=provider_id,
        location=location,
        prerequisites_text=prereq_text,
        prerequisite_module_codes=prereq_codes,
        seats_available=seats,
        next_start_date=start_date,
        availability_note="Weekday batch",
        resource_url=None,
        active=active,
        is_illustrative=is_illustrative,
    )


def _gap(
    cid: int,
    *,
    status: str = "GAP_IDENTIFIED",
    critical: bool = False,
    nos_code: str = "NOS-01",
) -> GapResultForTraining:
    return GapResultForTraining(
        criterion_id=cid,
        criterion_code=f"PC-{cid}",
        criterion_description=f"Perform skill {cid}",
        nos_code=nos_code,
        status=status,
        critical=critical,
    )


def _map(
    mid_id: int,
    mcode: str,
    *,
    nos_code: str = "NOS-01",
    criterion_code: str | None = None,
    weight: int = 3,
    active: bool = True,
    qcode: str = "QP-01",
) -> MappingSnapshot:
    return MappingSnapshot(
        mapping_id=mid_id,
        module_code=mcode,
        qualification_code=qcode,
        nos_code=nos_code,
        criterion_code=criterion_code,
        relevance_weight=weight,
        note=None,
        active=active,
    )


def _run(
    gaps: list[GapResultForTraining],
    modules: list[ModuleSnapshot],
    mappings: list[MappingSnapshot],
    *,
    providers: dict[int, ProviderSnapshot] | None = None,
    worker: WorkerContextSnapshot | None = None,
    full_hours: Decimal | None = None,
    is_production: bool = False,
    ref_date: date = TODAY_IST,
    max_alts: int = DEFAULT_MAX_ALTERNATIVES_PER_GAP,
):
    return recommend_training(
        RecommendationInput(
            qualification_code="QP-01",
            full_programme_hours=full_hours,
            gap_results=tuple(gaps),
            providers=providers or {1: _prov(1)},
            modules=tuple(modules),
            mappings=tuple(mappings),
            worker=worker or WorkerContextSnapshot(preferred_language="en", location="Chennai"),
            reference_date=ref_date,
            is_production=is_production,
            max_alternatives_per_gap=max_alts,
        )
    )


def test_01_gap_identified_produces_recommendation() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-01")],
        [_map(1, "TM-01", criterion_code="PC-1")],
    )
    assert [r.module_code for r in out.recommendations] == ["TM-01"]
    assert out.recommendations[0].is_alternative is False


def test_02_partially_demonstrated_produces_recommendation() -> None:
    out = _run(
        [_gap(1, status="PARTIALLY_DEMONSTRATED")],
        [_mod(10, "TM-01")],
        [_map(1, "TM-01", criterion_code="PC-1")],
    )
    assert [r.module_code for r in out.recommendations] == ["TM-01"]


def test_03_demonstrated_never_produces_recommendation() -> None:
    out = _run(
        [_gap(1, status="DEMONSTRATED")],
        [_mod(10, "TM-01")],
        [_map(1, "TM-01", criterion_code="PC-1")],
    )
    assert out.recommendations == ()
    assert out.uncovered_gaps == ()


def test_04_pending_verification_never_produces_recommendation() -> None:
    out = _run(
        [_gap(1, status="PENDING_VERIFICATION")],
        [_mod(10, "TM-01")],
        [_map(1, "TM-01", criterion_code="PC-1")],
    )
    assert out.recommendations == ()
    assert out.uncovered_gaps == ()


def test_05_mixed_statuses_only_recommend_gap_and_partial() -> None:
    out = _run(
        [
            _gap(1, status="DEMONSTRATED"),
            _gap(2, status="PENDING_VERIFICATION"),
            _gap(3, status="GAP_IDENTIFIED"),
            _gap(4, status="PARTIALLY_DEMONSTRATED"),
        ],
        [_mod(10, "TM-A"), _mod(11, "TM-B")],
        [
            _map(1, "TM-A", criterion_code="PC-1"),
            _map(2, "TM-A", criterion_code="PC-2"),
            _map(3, "TM-A", criterion_code="PC-3"),
            _map(4, "TM-B", criterion_code="PC-4"),
        ],
    )
    covered_cids = {c.criterion_id for r in out.recommendations for c in r.covers}
    assert covered_cids == {3, 4}


def test_06_inactive_module_excluded() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-OFF", active=False)],
        [_map(1, "TM-OFF", criterion_code="PC-1")],
    )
    assert out.recommendations == ()
    assert len(out.uncovered_gaps) == 1


def test_07_inactive_provider_excluded() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-01", provider_id=1)],
        [_map(1, "TM-01", criterion_code="PC-1")],
        providers={1: _prov(1, active=False)},
    )
    assert out.recommendations == ()
    assert len(out.uncovered_gaps) == 1


def test_08_illustrative_module_allowed_outside_production() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-ILL", is_illustrative=True)],
        [_map(1, "TM-ILL", criterion_code="PC-1")],
        providers={1: _prov(1, is_illustrative=True)},
        is_production=False,
    )
    assert [r.module_code for r in out.recommendations] == ["TM-ILL"]


def test_09_illustrative_module_excluded_in_production() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-ILL", is_illustrative=True)],
        [_map(1, "TM-ILL", criterion_code="PC-1")],
        is_production=True,
    )
    assert out.recommendations == ()
    assert len(out.uncovered_gaps) == 1


def test_10_illustrative_provider_excluded_in_production() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-REAL", is_illustrative=False, provider_id=1)],
        [_map(1, "TM-REAL", criterion_code="PC-1")],
        providers={1: _prov(1, is_illustrative=True)},
        is_production=True,
    )
    assert out.recommendations == ()


def test_11_zero_seats_excluded_and_marked_unavailable() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-FULL", seats=0)],
        [_map(1, "TM-FULL", criterion_code="PC-1")],
    )
    assert out.recommendations == ()
    assert len(out.unavailable_modules) == 1
    assert out.unavailable_modules[0].reason == "ZERO_SEATS"
    assert len(out.uncovered_gaps) == 1


def test_12_null_or_positive_seats_allowed() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-OPEN", seats=None)],
        [_map(1, "TM-OPEN", criterion_code="PC-1")],
    )
    assert [r.module_code for r in out.recommendations] == ["TM-OPEN"]


def test_13_past_start_date_excluded_and_marked_unavailable() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-PAST", start_date=date(2026, 12, 6))],
        [_map(1, "TM-PAST", criterion_code="PC-1")],
        ref_date=date(2026, 12, 7),
    )
    assert out.recommendations == ()
    assert len(out.unavailable_modules) == 1
    assert out.unavailable_modules[0].reason == "PAST_START_DATE"


def test_14_today_start_date_is_eligible() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-TODAY", start_date=date(2026, 12, 7))],
        [_map(1, "TM-TODAY", criterion_code="PC-1")],
        ref_date=date(2026, 12, 7),
    )
    assert [r.module_code for r in out.recommendations] == ["TM-TODAY"]


def test_15_multi_gap_module_appears_once_with_all_covered_gaps() -> None:
    out = _run(
        [_gap(1, status="GAP_IDENTIFIED"), _gap(2, status="PARTIALLY_DEMONSTRATED")],
        [_mod(10, "TM-MULTI", duration=Decimal("6.00"))],
        [
            _map(1, "TM-MULTI", criterion_code="PC-1"),
            _map(2, "TM-MULTI", criterion_code="PC-2"),
        ],
    )
    assert len(out.recommendations) == 1
    assert [c.criterion_code for c in out.recommendations[0].covers] == ["PC-1", "PC-2"]


def test_16_multi_gap_hours_counted_once() -> None:
    out = _run(
        [_gap(1), _gap(2)],
        [_mod(10, "TM-MULTI", duration=Decimal("6.50"))],
        [
            _map(1, "TM-MULTI", criterion_code="PC-1"),
            _map(2, "TM-MULTI", criterion_code="PC-2"),
        ],
    )
    assert out.total_recommended_hours == Decimal("6.50")


def test_17_ranking_critical_before_non_critical() -> None:
    out = _run(
        [_gap(1, critical=False), _gap(2, critical=True)],
        [
            _mod(10, "TM-NONCRIT", duration=Decimal("2")),
            _mod(11, "TM-CRIT", duration=Decimal("20")),
        ],
        [
            _map(1, "TM-NONCRIT", criterion_code="PC-1", weight=5),
            _map(2, "TM-CRIT", criterion_code="PC-2", weight=1),
        ],
    )
    assert [r.module_code for r in out.recommendations] == ["TM-CRIT", "TM-NONCRIT"]


def test_18_ranking_gap_before_partial() -> None:
    out = _run(
        [_gap(1, status="PARTIALLY_DEMONSTRATED"), _gap(2, status="GAP_IDENTIFIED")],
        [_mod(10, "TM-PART"), _mod(11, "TM-GAP")],
        [
            _map(1, "TM-PART", criterion_code="PC-1", weight=5),
            _map(2, "TM-GAP", criterion_code="PC-2", weight=1),
        ],
    )
    assert [r.module_code for r in out.recommendations] == ["TM-GAP", "TM-PART"]


def test_19_ranking_higher_total_relevance_weight_wins() -> None:
    out = _run(
        [_gap(1)],
        [_mod(10, "TM-LOW"), _mod(11, "TM-HIGH")],
        [
            _map(1, "TM-LOW", criterion_code="PC-1", weight=2),
            _map(2, "TM-HIGH", criterion_code="PC-1", weight=5),
        ],
    )
    prim = [r for r in out.recommendations if not r.is_alternative]
    assert [r.module_code for r in prim] == ["TM-HIGH"]


def test_20_ranking_language_match_preferred() -> None:
    out = _run(
        [_gap(1)],
        [
            _mod(10, "TM-EN", languages=("en",), duration=Decimal("4")),
            _mod(11, "TM-TA", languages=("ta",), duration=Decimal("10")),
        ],
        [
            _map(1, "TM-EN", criterion_code="PC-1", weight=4),
            _map(2, "TM-TA", criterion_code="PC-1", weight=4),
        ],
        worker=WorkerContextSnapshot(preferred_language="ta", location="Chennai"),
    )
    prim = [r for r in out.recommendations if not r.is_alternative]
    assert prim[0].module_code == "TM-TA"


def test_21_location_normalization_tiebreaks_never_excludes() -> None:
    assert normalize_location("  Coimbatore   City ") == "coimbatore city"
    out = _run(
        [_gap(1)],
        [
            _mod(10, "TM-AWAY", location="Madurai", provider_id=2),
            _mod(11, "TM-NEAR", location="  Coimbatore ", provider_id=1),
        ],
        [
            _map(1, "TM-AWAY", criterion_code="PC-1", weight=4),
            _map(2, "TM-NEAR", criterion_code="PC-1", weight=4),
        ],
        providers={1: _prov(1, location="COIMBATORE"), 2: _prov(2, location="Madurai")},
        worker=WorkerContextSnapshot(preferred_language="en", location="  coimbatore "),
    )
    prim = [r for r in out.recommendations if not r.is_alternative]
    alts = [r for r in out.recommendations if r.is_alternative]
    assert prim[0].module_code == "TM-NEAR"
    # Non-matching location TM-AWAY is NEVER excluded; appears as alternative.
    assert [a.module_code for a in alts] == ["TM-AWAY"]


def test_22_online_beats_distant_physical_location() -> None:
    out = _run(
        [_gap(1)],
        [
            _mod(10, "TM-FAR-CLASS", mode="CLASSROOM", location="Madurai"),
            _mod(11, "TM-ONLINE", mode="ONLINE", location="Madurai"),
        ],
        [
            _map(1, "TM-FAR-CLASS", criterion_code="PC-1", weight=3),
            _map(2, "TM-ONLINE", criterion_code="PC-1", weight=3),
        ],
        providers={1: _prov(1, location="Madurai")},
        worker=WorkerContextSnapshot(preferred_language="en", location="Salem"),
    )
    prim = [r for r in out.recommendations if not r.is_alternative]
    assert prim[0].module_code == "TM-ONLINE"


def test_23_ranking_shorter_duration_preferred() -> None:
    out = _run(
        [_gap(1)],
        [
            _mod(10, "TM-LONG", duration=Decimal("20.00")),
            _mod(11, "TM-SHORT", duration=Decimal("4.00")),
        ],
        [
            _map(1, "TM-LONG", criterion_code="PC-1", weight=3),
            _map(2, "TM-SHORT", criterion_code="PC-1", weight=3),
        ],
    )
    prim = [r for r in out.recommendations if not r.is_alternative]
    assert prim[0].module_code == "TM-SHORT"


def test_24_ranking_stable_code_tiebreak() -> None:
    out = _run(
        [_gap(1)],
        [_mod(10, "TM-B"), _mod(11, "TM-A")],
        [_map(1, "TM-B", criterion_code="PC-1"), _map(2, "TM-A", criterion_code="PC-1")],
    )
    prim = [r for r in out.recommendations if not r.is_alternative]
    assert prim[0].module_code == "TM-A"


def test_25_alternatives_capped_at_default_3_and_excluded_from_hours() -> None:
    mods = [_mod(i, f"TM-{i}", duration=Decimal("5.00")) for i in range(1, 7)]
    maps = [_map(i, f"TM-{i}", criterion_code="PC-1") for i in range(1, 7)]
    out = _run([_gap(1)], mods, maps)
    prim = [r for r in out.recommendations if not r.is_alternative]
    alts = [r for r in out.recommendations if r.is_alternative]
    assert len(prim) == 1
    assert len(alts) == 3
    assert all(a.alternative_of_module_code == prim[0].module_code for a in alts)
    assert out.total_recommended_hours == Decimal("5.00")


def test_26_custom_alternatives_cap_respected() -> None:
    mods = [_mod(i, f"TM-{i}") for i in range(1, 5)]
    maps = [_map(i, f"TM-{i}", criterion_code="PC-1") for i in range(1, 5)]
    out = _run([_gap(1)], mods, maps, max_alts=1)
    alts = [r for r in out.recommendations if r.is_alternative]
    assert len(alts) == 1


def test_27_prerequisite_recommended_before_dependent_module() -> None:
    out = _run(
        [_gap(1)],
        [
            _mod(10, "TM-BASE", duration=Decimal("4.00")),
            _mod(11, "TM-ADV", duration=Decimal("8.00"), prereq_codes=("TM-BASE",)),
        ],
        [_map(1, "TM-ADV", criterion_code="PC-1")],
    )
    codes = [r.module_code for r in out.recommendations if not r.is_alternative]
    assert codes == ["TM-BASE", "TM-ADV"]
    assert "TM-ADV" in out.recommendations[0].prerequisite_of_module_codes
    assert any(rs.code == "PREREQUISITE_FIRST" for rs in out.recommendations[0].reasons)
    assert out.total_recommended_hours == Decimal("12.00")


def test_28_completed_prerequisite_not_re_recommended() -> None:
    out = _run(
        [_gap(1)],
        [
            _mod(10, "TM-BASE", duration=Decimal("4.00")),
            _mod(11, "TM-ADV", duration=Decimal("8.00"), prereq_codes=("TM-BASE",)),
        ],
        [_map(1, "TM-ADV", criterion_code="PC-1")],
        worker=WorkerContextSnapshot(
            preferred_language="en",
            location="Chennai",
            completed_module_codes=("TM-BASE",),
        ),
    )
    codes = [r.module_code for r in out.recommendations]
    assert codes == ["TM-ADV"]
    assert out.total_recommended_hours == Decimal("8.00")


def test_29_free_text_prerequisites_attached_as_note() -> None:
    out = _run(
        [_gap(1)],
        [_mod(10, "TM-01", prereq_text="Basic safety orientation required")],
        [_map(1, "TM-01", criterion_code="PC-1")],
    )
    assert any(
        rs.code == "PREREQUISITE_NOTE" and "safety orientation" in rs.detail
        for rs in out.recommendations[0].reasons
    )


def test_30_circular_prerequisites_detected_without_looping() -> None:
    out = _run(
        [_gap(1)],
        [
            _mod(10, "TM-A", prereq_codes=("TM-B",)),
            _mod(11, "TM-B", prereq_codes=("TM-A",)),
        ],
        [_map(1, "TM-A", criterion_code="PC-1")],
    )
    assert len(out.data_quality_warnings) >= 1
    assert "Circular prerequisite" in out.data_quality_warnings[0]
    codes = [r.module_code for r in out.recommendations]
    assert set(codes) == {"TM-A", "TM-B"}


def test_31_whole_nos_mapping_merges_with_criterion_mapping_highest_weight() -> None:
    out = _run(
        [_gap(1, nos_code="NOS-01"), _gap(2, nos_code="NOS-01")],
        [_mod(10, "TM-01")],
        [
            _map(1, "TM-01", nos_code="NOS-01", criterion_code=None, weight=2),
            _map(2, "TM-01", nos_code="NOS-01", criterion_code="PC-1", weight=5),
        ],
    )
    assert len(out.recommendations) == 1
    weights = {c.criterion_code: c.relevance_weight for c in out.recommendations[0].covers}
    assert weights == {"PC-1": 5, "PC-2": 2}


def test_32_uncovered_gaps_reported_with_neutral_message() -> None:
    out = _run([_gap(1), _gap(2)], [_mod(10, "TM-01")], [_map(1, "TM-01", criterion_code="PC-1")])
    assert len(out.uncovered_gaps) == 1
    assert out.uncovered_gaps[0].criterion_code == "PC-2"
    assert out.uncovered_gaps[0].reason == "No approved module available"


def test_33_training_saved_hours_computed_only_when_full_programme_hours_set() -> None:
    without_full = _run(
        [_gap(1)],
        [_mod(10, "TM-01", duration=Decimal("10.00"))],
        [_map(1, "TM-01", criterion_code="PC-1")],
        full_hours=None,
    )
    assert without_full.full_programme_hours is None
    assert without_full.training_saved_hours is None

    with_full = _run(
        [_gap(1)],
        [_mod(10, "TM-01", duration=Decimal("10.00"))],
        [_map(1, "TM-01", criterion_code="PC-1")],
        full_hours=Decimal("120.00"),
    )
    assert with_full.full_programme_hours == Decimal("120.00")
    assert with_full.training_saved_hours == Decimal("110.00")


def test_34_determinism_fingerprint_and_digit_free_reasons() -> None:
    out1 = _run(
        [_gap(1)],
        [_mod(10, "TM-01")],
        [_map(1, "TM-01", criterion_code="PC-1")],
        ref_date=date(2026, 12, 7),
    )
    out2 = _run(
        [_gap(1)],
        [_mod(10, "TM-01")],
        [_map(1, "TM-01", criterion_code="PC-1")],
        ref_date=date(2026, 12, 7),
    )
    out_next_day = _run(
        [_gap(1)],
        [_mod(10, "TM-01")],
        [_map(1, "TM-01", criterion_code="PC-1")],
        ref_date=date(2026, 12, 8),
    )
    assert out1 == out2
    assert out1.engine_version == RECOMMENDATION_ENGINE_VERSION
    assert out1.disclaimer == NON_CERTIFYING_DISCLAIMER
    assert out1.input_fingerprint != out_next_day.input_fingerprint
    for rec in out1.recommendations:
        for rs in rec.reasons:
            assert not re.search(r"\d", rs.label)
            assert not re.search(r"\d", rs.detail)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Chennai  ", "chennai"),
        ("COIMBATORE   NORTH", "coimbatore north"),
        (None, ""),
    ],
)
def test_35_location_normalization_cases(raw: str | None, expected: str) -> None:
    assert normalize_location(raw) == expected
