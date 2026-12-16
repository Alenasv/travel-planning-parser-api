import json
import sqlite3
from contextlib import contextmanager
from unittest.mock import patch

from app.db import database
from tests.evaluate_model import (
    build_evaluation_recommender,
    load_cases_from_json,
    recommendation_metrics,
)


class HistoryConnection:
    def __init__(self, events):
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("ATTACH DATABASE ':memory:' AS public")
        self.connection.execute(
            "CREATE TABLE public.interaction_events "
            "(installation_id TEXT, type TEXT, category TEXT, place_id TEXT, occurred_at INTEGER)"
        )
        self.connection.executemany("INSERT INTO public.interaction_events VALUES (?, ?, ?, ?, ?)", events)

    @contextmanager
    def cursor(self):
        yield self

    def execute(self, query, parameters):
        self.results = self.connection.execute(query.replace("%s", "?"), parameters)

    def fetchall(self):
        return self.results.fetchall()

    def close(self):
        self.connection.close()


def negative_feedback(model, scenarios):
    day_ms = 24 * 60 * 60 * 1000
    base_ms = 1_800_000_000_000
    report = []
    for case in scenarios:
        for event_type, _, target, _ in case.get("evaluation_history", []):
            if event_type != "recommendation_excluded":
                continue
            category = next(place["category"] for place in model.places if place["id"] == target)
            exclusion = ("experiment", event_type, category, target, base_ms)
            addition = ("experiment", "place_added", category, target, base_ms + 1)
            for label, days, events in (
                ("before", 0, []),
                ("immediately_after", 0, [exclusion]),
                ("day_13", 13, [exclusion]),
                ("day_14", 14, [exclusion]),
                ("after_later_addition", 1, [exclusion, addition]),
            ):
                with patch.object(database, "get_conn", lambda: HistoryConnection(events)), patch.object(
                    database, "time_ns", return_value=(base_ms + days * day_ms) * 1_000_000
                ):
                    history = database.get_interaction_history("experiment")
                arguments = dict(
                    user_preferences=case["prefs"], user_location=case.get("user_location"),
                    interaction_history=history,
                )
                top = model.recommend(top_k=5, **arguments)
                full = model.recommend(top_k=len(model.places), **arguments)
                position, item = next(
                    (rank, item) for rank, item in enumerate(full, 1) if item["id"] == target
                )
                top_position = next(
                    (rank for rank, item in enumerate(top, 1) if item["id"] == target), None
                )
                report.append(dict(
                    target=target, condition=label, full_list_position=position,
                    position_at_5=top_position, score=round(item["_score"], 6),
                    penalty_active=any(row[0] == event_type for row in history),
                ))
    rates = {}
    for label in dict.fromkeys(row["condition"] for row in report):
        rows = [row for row in report if row["condition"] == label]
        rates[label] = sum(row["position_at_5"] is not None for row in rows) / len(rows)
    return {"rows": report, "repeat_rates_at_5": rates}


def examples(model, scenarios):
    report = []
    for case in scenarios:
        history = case.get("evaluation_history")
        if history:
            row = {"scenario": case.get("name"), "preferences": case["prefs"]}
            for label, events in (("without_history", None), ("with_history", history)):
                row[label] = [
                    place["name"] for place in model.recommend(
                        case["prefs"], user_location=case.get("user_location"),
                        top_k=5, interaction_history=events,
                    )
                ]
            report.append(row)
    return report


def run_experiments(model, scenarios, cold_start_cases=None):
    standard = recommendation_metrics(model, scenarios, cold_start_cases)
    with patch.object(model, "_diversify", side_effect=lambda results, k, *_: results[:k]):
        without_diversification = recommendation_metrics(model, scenarios, cold_start_cases)
    return {
        "catalog_size": len(model.places),
        "standard": standard,
        "without_final_diversification": without_diversification,
        "examples": examples(model, scenarios),
        "negative_feedback": negative_feedback(model, scenarios),
    }


def main():
    print(json.dumps(run_experiments(build_evaluation_recommender(), load_cases_from_json()),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
