import json
from pathlib import Path
from typing import Any

import numpy as np

from app.ai.embeddings import encode_normalized_texts, format_criterion_embedding_text
from app.modules.qualifications.matching.service import (
    calibrate_cosine_similarity,
    compute_trade_hint,
    current_engine_version,
    score_qualification_nos,
)


def _resolve_file(*parts: str) -> Path:
    app_candidate = Path(__file__).resolve().parents[1] / Path(*parts)
    if app_candidate.exists():
        return app_candidate
    return Path(__file__).resolve().parents[2] / Path(*parts)


def evaluate_matching(
    *,
    tailoring_path: Path | None = None,
    samples_path: Path | None = None,
) -> dict[str, Any]:
    """
    Evaluate P9 qualification matching on illustrative skill sets (including an
    in-fixture distractor qualification).
    """
    resolved_tailoring = tailoring_path or _resolve_file("data", "tailoring_illustrative.json")
    resolved_samples = samples_path or _resolve_file(
        "tests", "fixtures", "qualification_matching_samples.json"
    )

    tailoring_qual = json.loads(resolved_tailoring.read_text(encoding="utf-8"))
    fixture = json.loads(resolved_samples.read_text(encoding="utf-8"))

    qualifications = [tailoring_qual, *fixture["distractor_qualifications"]]

    # Pre-encode all criteria once using '<nos.title>: <criterion.description>'
    encoded_quals: list[dict[str, Any]] = []
    for q_idx, qual in enumerate(qualifications):
        nos_entries: list[tuple[int, str, str]] = []
        crit_texts: list[str] = []
        crit_meta: list[tuple[int, str]] = []
        for n_idx, nos in enumerate(qual["nos"], start=1):
            nos_entries.append((n_idx, nos["nos_code"], nos["title"]))
            for crit in nos["criteria"]:
                crit_texts.append(
                    format_criterion_embedding_text(nos["title"], crit["description"])
                )
                crit_meta.append((n_idx, crit["criterion_code"]))
        crit_vecs = np.asarray(encode_normalized_texts(crit_texts), dtype=np.float32)
        encoded_quals.append(
            {
                "idx": q_idx,
                "code": qual["code"],
                "title": qual["title"],
                "sector": qual["sector"],
                "nos_entries": nos_entries,
                "crit_meta": crit_meta,
                "crit_vecs": crit_vecs,
            }
        )

    samples = fixture["samples"]
    top1_hits = 0
    top3_hits = 0
    per_sample: list[dict[str, Any]] = []

    for sample in samples:
        skill_names: list[str] = sample["skills"]
        skill_vecs = np.asarray(encode_normalized_texts(skill_names), dtype=np.float32)

        ranked: list[dict[str, Any]] = []
        for q in encoded_quals:
            sim_matrix = skill_vecs @ q["crit_vecs"].T
            best_per_nos: dict[int, tuple[int | None, str, str, float]] = {}
            for s_idx, skill_name in enumerate(skill_names):
                for c_idx, (nos_id, crit_code) in enumerate(q["crit_meta"]):
                    strength = calibrate_cosine_similarity(float(sim_matrix[s_idx, c_idx]))
                    prev = best_per_nos.get(nos_id)
                    if prev is None or strength > prev[3]:
                        best_per_nos[nos_id] = (s_idx, skill_name, crit_code, strength)

            hint = compute_trade_hint(
                sample.get("trade"), qual_title=q["title"], qual_sector=q["sector"]
            )
            score, band, matched_nos, _unmatched, _expl = score_qualification_nos(
                nos_entries=q["nos_entries"],
                best_per_nos=best_per_nos,
                trade_hint_matched=hint,
                qual_title=q["title"],
            )
            ranked.append(
                {
                    "code": q["code"],
                    "score": score,
                    "band": band,
                    "trade_hint": hint,
                    "matched_count": len(matched_nos),
                }
            )

        ranked.sort(key=lambda r: (-r["score"], not r["trade_hint"], r["code"]))
        strong_or_partial = [r for r in ranked if r["band"] in {"STRONG", "PARTIAL"}]

        expected_code = sample["expected_code"]
        top1_pred = strong_or_partial[0]["code"] if strong_or_partial else None
        top3_codes = [r["code"] for r in strong_or_partial[:3]]

        if expected_code is None:
            is_top1 = len(strong_or_partial) == 0
            is_top3 = len(strong_or_partial) == 0
        else:
            is_top1 = (
                top1_pred == expected_code
                and strong_or_partial[0]["band"] in sample["allowed_bands"]
            )
            is_top3 = expected_code in top3_codes

        top1_hits += int(is_top1)
        top3_hits += int(is_top3)
        per_sample.append(
            {
                "id": sample["id"],
                "expected": expected_code,
                "top1": top1_pred,
                "top1_score": ranked[0]["score"],
                "top1_band": ranked[0]["band"],
                "top1_ok": is_top1,
                "top3_ok": is_top3,
            }
        )

    total = len(samples)
    return {
        "engine_version": current_engine_version(),
        "total": total,
        "top1_accuracy": round(top1_hits / total, 4) if total else 0.0,
        "top3_accuracy": round(top3_hits / total, 4) if total else 0.0,
        "per_sample": per_sample,
    }


def main() -> None:
    report = evaluate_matching()
    print("=== Qualification Matching Evaluation (ILLUSTRATIVE fixtures) ===")
    print(f"Engine: {report['engine_version']}")
    print(
        "Note: These results are a sanity check on a small illustrative set, not research results."
    )
    print(
        f"Samples={report['total']}  "
        f"Top-1 Accuracy={report['top1_accuracy']}  "
        f"Top-3 Accuracy={report['top3_accuracy']}"
    )
    for row in report["per_sample"]:
        print(
            f"  - {row['id']}: expected={row['expected']} pred={row['top1']} "
            f"score={row['top1_score']} ({row['top1_band']}) ok={row['top1_ok']}"
        )


if __name__ == "__main__":
    main()
