import argparse
import hashlib
import json
from pathlib import Path

from tests.evaluate_model import build_evaluation_recommender, recommendation_metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("catalog", type=Path)
    parser.add_argument("scenarios", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    catalog = args.catalog.read_bytes()
    scenarios = json.loads(args.scenarios.read_text(encoding="utf-8"))
    checksum = hashlib.sha256(catalog).hexdigest()
    if checksum != scenarios["catalog_sha256"]:
        raise ValueError("Catalog differs from the snapshot used to label the scenarios")

    model = build_evaluation_recommender(json.loads(catalog))
    cases = scenarios["scenarios"]
    variants = {
        "without_history": set(),
        "positive_only": {"category_filtered", "category_opened", "place_added"},
        "exclusions_only": {"recommendation_excluded"},
        "all_events": None,
    }
    results = {}
    for label, event_types in variants.items():
        report = recommendation_metrics(model, cases, history_types=event_types)
        results[label] = report["personalization_with_history"]

    output = {"catalog_sha256": checksum, "catalog_size": len(model.places), "variants": results}
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
