"""
Illustrative evaluation script for NOTE_SCORE_MISMATCH lexicon precision and recall.

Notice:
- Sanity check ONLY on a tiny illustrative sample set (18 notes across English and Tamil).
- Reports English and Tamil metrics separately.
- A domain expert and a fluent Tamil-speaking reviewer MUST validate the lexicon before
  relying on NOTE_SCORE_MISMATCH in production.
"""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from app.ai.scoring_support.lexicon import analyze_note_polarity


def _resolve_samples_path() -> Path:
    backend_root = Path(__file__).resolve().parents[1]
    in_backend = backend_root / "data" / "eval" / "note_mismatch_samples.json"
    if in_backend.exists():
        return in_backend
    return backend_root.parent / "data" / "eval" / "note_mismatch_samples.json"


def _predict_mismatch(text: str, score: float, required_level: float) -> tuple[bool, str | None]:
    pol = analyze_note_polarity(text)
    is_low = Decimal(str(score)) < Decimal(str(required_level))
    is_high = Decimal(str(score)) >= Decimal(str(required_level))
    predicted = (pol.polarity == "POSITIVE" and is_low) or (
        pol.polarity == "NEGATIVE" and is_high
    )
    return predicted, pol.skipped_reason


def evaluate_note_mismatch(samples_path: Path) -> dict[str, object]:
    payload = json.loads(samples_path.read_text(encoding="utf-8"))
    samples = payload["samples"]

    by_lang: dict[str, dict[str, int]] = {
        "en": {"tp": 0, "fp": 0, "tn": 0, "fn": 0, "count": 0},
        "ta": {"tp": 0, "fp": 0, "tn": 0, "fn": 0, "count": 0},
    }
    rows: list[dict[str, object]] = []

    for s in samples:
        lang = str(s["language"])
        pred, skipped = _predict_mismatch(
            str(s["text"]), float(s["score"]), float(s["required_level"])
        )
        expected = bool(s["expected_mismatch"])
        bucket = by_lang[lang]
        bucket["count"] += 1
        if pred and expected:
            bucket["tp"] += 1
        elif pred and not expected:
            bucket["fp"] += 1
        elif not pred and not expected:
            bucket["tn"] += 1
        else:
            bucket["fn"] += 1
        rows.append(
            {
                "id": s["id"],
                "lang": lang,
                "expected": expected,
                "predicted": pred,
                "skipped_reason": skipped,
            }
        )

    metrics: dict[str, dict[str, float | int]] = {}
    for lang, c in by_lang.items():
        tp, fp, fn = c["tp"], c["fp"], c["fn"]
        precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 1.0
        recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
        metrics[lang] = {
            "samples": c["count"],
            "tp": tp,
            "fp": fp,
            "tn": c["tn"],
            "fn": fn,
            "precision": precision,
            "recall": recall,
        }

    return {
        "notice": (
            "Sanity check on a tiny ILLUSTRATIVE dataset (18 notes); "
            "Tamil lexicon requires native speaker validation."
        ),
        "metrics_by_language": metrics,
        "samples": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Sanity check NOTE_SCORE_MISMATCH lexicon.")
    parser.add_argument("--samples", type=Path, default=_resolve_samples_path())
    args = parser.parse_args()
    report = evaluate_note_mismatch(args.samples)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
