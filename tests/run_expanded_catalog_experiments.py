import argparse
import hashlib
import json
from pathlib import Path

from app.utils.geo_utils import distance
from tests.evaluate_model import build_evaluation_recommender
from tests.run_recommendation_experiments import run_experiments


THEMES = {
    "culture": ("Культура и музеи", "Культура"),
    "history": ("архитектура", "История"),
    "nature": ("Парки и природа", "Природа"),
    "food": ("Кафе и рестораны", "Еда и напитки"),
    "religion": ("Храмы и архитектура", "Религия"),
    "entertainment": ("Развлечения", "Развлечения"),
}
LOCATIONS = {
    "palace": (59.9398, 30.3146),
    "nevsky": (59.9343, 30.3351),
    "summer_garden": (59.9443, 30.3358),
}
SCENARIOS = (
    ("museums", ("culture",), "palace"),
    ("architecture", ("history",), "palace"),
    ("parks", ("nature",), "summer_garden"),
    ("cafes", ("food",), "nevsky"),
    ("churches", ("religion",), "nevsky"),
    ("entertainment", ("entertainment",), "nevsky"),
    ("museums_and_parks", ("culture", "nature"), "summer_garden"),
    ("cafes_and_entertainment", ("food", "entertainment"), "nevsky"),
    ("architecture_and_churches", ("history", "religion"), "palace"),
    ("museums_and_cafes", ("culture", "food"), "palace"),
    ("parks_and_cafes", ("nature", "food"), "summer_garden"),
    ("parks_and_entertainment", ("nature", "entertainment"), "nevsky"),
)
EXCLUSION_SCENARIOS = {"museums", "parks", "cafes", "churches"}


def build_scenarios(places):
    cases = []
    for name, themes, location in SCENARIOS:
        lat, lon = LOCATIONS[location]
        categories = {THEMES[theme][1] for theme in themes}
        expected = []
        targets = []
        for place in places:
            if place["category"] not in categories:
                continue
            coords = place["coords"]
            km = distance(lat, lon, coords["lat"], coords["lon"])
            if km <= 3:
                expected.append({"id": place["id"], "relevance": 2 if km <= 1.5 else 1})
                targets.append((km, place["id"]))
        if not expected:
            raise ValueError(f"No relevant locations for {name}")
        history_category = THEMES[themes[-1]][1]
        history = [
            ["category_opened", history_category, None, 2],
            ["category_filtered", history_category, None, 1],
        ]
        if name in EXCLUSION_SCENARIOS:
            history.append(["recommendation_excluded", None, min(targets)[1], 1])
        cases.append({
            "name": name,
            "prefs": [THEMES[theme][0] for theme in themes],
            "user_location": {"lat": lat, "lon": lon},
            "expected": expected,
            "evaluation_history": history,
        })
    return cases


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("catalog", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = args.catalog.read_bytes()
    places = json.loads(source)
    if len({place["id"] for place in places}) != len(places):
        raise ValueError("Catalog contains duplicate IDs")
    args.output.mkdir(parents=True, exist_ok=True)
    cases = build_scenarios(places)
    cold_start = [{}] + [
        {"user_location": {"lat": lat, "lon": lon}} for lat, lon in LOCATIONS.values()
    ]
    metadata = {
        "catalog_sha256": hashlib.sha256(source).hexdigest(),
        "catalog_size": len(places),
        "scenarios": cases,
        "cold_start_without_interests": cold_start,
    }
    write_json(args.output / "expanded-scenarios.json", metadata)
    model = build_evaluation_recommender(places)
    report = run_experiments(model, cases, cold_start)
    report["catalog_sha256"] = metadata["catalog_sha256"]
    write_json(args.output / "expanded-results.json", report)


if __name__ == "__main__":
    main()
