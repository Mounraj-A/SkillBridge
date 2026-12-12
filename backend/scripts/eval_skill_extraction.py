import json
from pathlib import Path

from app.ai.skill_extraction.base import SkillExtractionProvider, load_taxonomy
from app.ai.skill_extraction.rule_based import RuleBasedSkillExtractor
from app.ai.skill_extraction.sbert_extractor import HybridSBERTSkillExtractor
from app.core.config import settings


def evaluate_provider(
    provider: SkillExtractionProvider,
    samples_path: Path,
) -> dict[str, object]:
    """Compute micro/macro precision, recall, and F1 on labeled fixture samples."""
    payload = json.loads(samples_path.read_text(encoding="utf-8"))
    samples = payload["samples"]

    total_tp = 0
    total_fp = 0
    total_fn = 0
    per_sample: list[dict[str, object]] = []
    model_used = ""

    for sample in samples:
        output = provider.extract(sample["text"], language=sample.get("language"))
        model_used = f"{output.model_name} (fallback={output.used_fallback})"

        predicted = {s.name for s in output.skills}
        expected = set(sample["expected_skills"])

        tp = len(predicted & expected)
        fp = len(predicted - expected)
        fn = len(expected - predicted)

        total_tp += tp
        total_fp += fp
        total_fn += fn

        precision = tp / len(predicted) if predicted else 0.0
        recall = tp / len(expected) if expected else 1.0
        per_sample.append(
            {
                "id": sample["id"],
                "lang": output.detected_language,
                "precision": round(precision, 3),
                "recall": round(recall, 3),
                "predicted": sorted(predicted),
                "expected": sorted(expected),
            }
        )

    micro_p = total_tp / (total_tp + total_fp) if (total_tp + total_fp) else 0.0
    micro_r = total_tp / (total_tp + total_fn) if (total_tp + total_fn) else 0.0
    micro_f1 = (2 * micro_p * micro_r / (micro_p + micro_r)) if (micro_p + micro_r) else 0.0

    return {
        "model": model_used,
        "samples": len(samples),
        "precision": round(micro_p, 4),
        "recall": round(micro_r, 4),
        "f1": round(micro_f1, 4),
        "per_sample": per_sample,
    }


def main() -> None:
    taxonomy = load_taxonomy(settings.SKILL_TAXONOMY_PATH)
    samples_path = (
        Path(__file__).resolve().parents[1]
        / "tests"
        / "fixtures"
        / "skill_extraction_samples.json"
    )

    print("=== Skill Extraction Evaluation (ILLUSTRATIVE fixtures) ===")
    for label, provider in [
        ("Rule-Based", RuleBasedSkillExtractor(taxonomy)),
        ("Hybrid SBERT", HybridSBERTSkillExtractor(taxonomy)),
    ]:
        report = evaluate_provider(provider, samples_path)
        print(f"\n[{label}] model={report['model']}")
        print(
            f"Precision={report['precision']}  Recall={report['recall']}  F1={report['f1']}"
        )
        for row in report["per_sample"]:  # type: ignore[attr-defined]
            print(
                f"  - {row['id']} ({row['lang']}): P={row['precision']} R={row['recall']} "
                f"pred={row['predicted']}"
            )


if __name__ == "__main__":
    main()
