import os
import json
from math import log2
from statistics import mean
import pytest
from app.ml.model import PlacesRecommender
from app.ml.preference_profile import CLUSTERS
from app.utils.geo_utils import distance


def load_mock_places():
    base_dir = os.path.join(os.path.dirname(__file__), "fixtures")
    path = os.path.join(base_dir, "mock_places.json") 
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
    
def load_cases_from_json():
    base_dir = os.path.join(os.path.dirname(__file__), "fixtures")
    path = os.path.join(base_dir, "test_cases.json") 
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_evaluation_recommender(places=None):
    if places is None:
        places = load_mock_places()
    
    for p in places:
        coords = p.get("coords")
        if isinstance(coords, dict) and "lat" in coords and "lon" in coords:
            p["lat"] = coords["lat"]
            p["lon"] = coords["lon"]
        else:
            p["lat"] = None
            p["lon"] = None
            
    return PlacesRecommender(places)


@pytest.fixture(scope="module")
def recommender():
    return build_evaluation_recommender()


def test_recommendation_compactness(recommender):
    
    user_loc = {"lat": 59.94, "lon": 30.33} 
    res = recommender.recommend(user_preferences=["история", "музей"], user_location=user_loc, top_k=3)
    
    if len(res) < 2:
        return

    total_dist = 0
    count = 0
    for i in range(len(res)):
        for j in range(i + 1, len(res)):
            p1, p2 = res[i], res[j]
            if p1.get("lat") and p2.get("lat"):
                d = distance(p1["lat"], p1["lon"], p2["lat"], p2["lon"])
                total_dist += d
                count += 1
    
    if count > 0:
        avg_dist = total_dist / count
        assert avg_dist < 3.0, f"Результаты слишком разбросаны: среднее расстояние {avg_dist:.2f} км"


def test_global_hit_rate_threshold(recommender):
    cases = load_cases_from_json()
    if not cases:
        pytest.skip("Файл all.places.json пуст или отсутствует")
        
    hits = 0
    for case in cases:
        prefs = case["prefs"]
        loc = case.get("user_location", None)
        expected_ids = [item["id"].replace(".html", "") for item in case["expected"]]
        
        recommendations = recommender.recommend(user_preferences=prefs, user_location=loc, top_k=3)
        result_ids = [r.get("id", "").replace(".html", "") for r in recommendations]
        
        if any(exp in result_ids for exp in expected_ids):
            hits += 1
            
    hit_rate = (hits / len(cases)) * 100
    assert hit_rate >= 80.0, f"ошибка текущий Hit Rate@3: {hit_rate:.1f}%"


def recommendation_metrics(recommender, scenarios=None, cold_start_cases=None, history_types=None):
    top_k = 5
    cluster_by_place = {
        place["id"]: cluster["key"]
        for cluster in recommender.build_clusters()
        for place in cluster["places"]
    }
    if scenarios is None:
        scenarios = load_cases_from_json()
    if cold_start_cases is None:
        cold_start_cases = [{}]
    catalog_ids = {str(place_id).removesuffix(".html") for place_id in cluster_by_place}
    groups = {
        "cold_start_without_interests": [(case, None, None) for case in cold_start_cases],
        "cold_start_with_interests": [(case, None, None) for case in scenarios],
        "personalization_baseline": [
            (case, None, case["evaluation_history"])
            for case in scenarios if case.get("evaluation_history")
        ],
        "personalization_with_history": [
            (case, case["evaluation_history"], case["evaluation_history"])
            for case in scenarios if case.get("evaluation_history")
        ],
    }
    report = {}
    for group, runs in groups.items():
        metrics = {}
        for case, history, evaluation_history in runs:
            if history_types is not None and history is not None:
                history = [event for event in history if event[0] in history_types]
            prefs = case.get("prefs", [])
            results = recommender.recommend(
                prefs, user_location=case.get("user_location"),
                top_k=top_k, interaction_history=history,
            )
            result_ids = [str(place["id"]).removesuffix(".html") for place in results]
            clusters = {cluster_by_place[place["id"]] for place in results}
            values = {
                "distinct_categories_at_5": len(clusters),
                "full_list_rate_at_5": int(len(results) == top_k),
            }
            relevance = {
                item["id"].removesuffix(".html"): item.get("relevance", 1)
                for item in case.get("expected", [])
                if item["id"].removesuffix(".html") in catalog_ids
            }
            if relevance:
                gains = [relevance.get(place_id, 0) for place_id in result_ids]
                ideal = sorted(relevance.values(), reverse=True)[:top_k]
                dcg = sum((2**gain - 1) / log2(rank + 2) for rank, gain in enumerate(gains))
                ideal_dcg = sum((2**gain - 1) / log2(rank + 2) for rank, gain in enumerate(ideal))
                values["hit_rate_at_5"] = int(any(gains))
                if ideal_dcg:
                    values["ndcg_at_5"] = dcg / ideal_dcg
            selected = recommender.normalize_preferences(prefs).keys() & CLUSTERS.keys()
            if selected:
                values["interest_coverage_at_5"] = len(selected & clusters) / len(selected)
            excluded = {
                place_id.removesuffix(".html")
                for event_type, _, place_id, _ in evaluation_history or ()
                if event_type == "recommendation_excluded"
            }
            if excluded:
                values["excluded_place_repeat_rate_at_5"] = len(excluded.intersection(result_ids)) / len(excluded)
            for metric, value in values.items():
                metrics.setdefault(metric, []).append(value)
        report[group] = {
            "scenarios": len(runs),
            "metrics": {
                metric: {"mean": round(mean(values), 4), "scenarios": len(values)}
                for metric, values in metrics.items()
            },
        }
    assert scenarios and groups["personalization_with_history"]
    return report


def test_recommendation_metrics_report(recommender):
    print(json.dumps(recommendation_metrics(recommender), indent=2))


def test_handling_missing_coordinates(recommender):
    try:
        places = load_mock_places()
        res = recommender.recommend(user_preferences=["история"], top_k=len(places))
        assert len(res) > 0
        returned_ids = [item["id"].replace(".html", "") for item in res]
        
        assert "peterburg_gatchina-bashnya-ekaterinverder" in returned_ids
    except Exception as e:
        pytest.fail(f" Ошибка: {e}")


def test_geo_filtering_gatchina_vs_center(recommender):
    user_in_gatchina = {"lat": 59.567, "lon": 30.105}
    res = recommender.recommend(user_preferences=["парк"], user_location=user_in_gatchina, top_k=3)
    assert "gatchina" in res[0]["id"], f"Ошибка. Первый: {res[0]['name']}"


def test_deduplication_logic(recommender):
    places = load_mock_places()
    duplicated_list = places + places
    cleaned_list = recommender.unique_results(duplicated_list)
    assert len(cleaned_list) == len(places)


def test_clustering_with_corrupted_data(recommender):
    try:
        clusters = recommender.build_clusters()
        assert isinstance(clusters, list)
    except Exception as e:
        pytest.fail(f" обработка пустых координат: {e}")


def test_diversification_prefers_distinct_embeddings(recommender):
    import numpy as np

    candidates = [
        {"id": "temple-1", "_score": 1.0, "_embedding": np.array([1.0, 0.0])},
        {"id": "temple-2", "_score": 1.0, "_embedding": np.array([1.0, 0.0])},
        {"id": "cafe-1", "_score": 1.0, "_embedding": np.array([0.0, 1.0])},
    ]
    result = recommender._diversify(candidates, max_k=2)
    assert [place["id"] for place in result] == ["temple-1", "cafe-1"]


def test_geo_distance_scoring_impact(recommender):
    near_isaak = {"lat": 59.934, "lon": 30.307}
    res = recommender.recommend(user_preferences=["религия"], user_location=near_isaak, top_k=2)
    assert res[0]["id"] == "peterburg_isaakievskiy-sobor", \
        f"Гео-позиция, первым стал: {res[0]['name']}"


def test_clustering_structures(recommender):
    clusters = recommender.build_clusters()
    assert isinstance(clusters, list), "Результат - список"
    
    if len(clusters) > 0:
        for cluster in clusters:
            assert "id" in cluster
            assert "name" in cluster
            assert "tags" in cluster
            assert "places" in cluster
            assert len(cluster["places"]) > 0, f"Кластер {cluster['id']}  пустой"


def test_noise_and_empty_preferences(recommender):
    try:
        res = recommender.recommend(user_preferences=["", "интересные места", "новое на сайте"], top_k=2)
        assert len(res) > 0
    except Exception as e:
        pytest.fail(f"Ошибка при  пустых предпочтениях: {e}")



def test_cold_start_unknown_preferences(recommender):
    res = recommender.recommend(user_preferences=["киберпанк", "аниме-кафе", "космолет"], top_k=3)
    assert isinstance(res, list)
    assert len(res) > 0, "вернула пустой список на неизвестные теги"


def test_extreme_coordinates(recommender):
    south_pole = {"lat": -90.0000, "lon": 0.0000}
    try:
        res = recommender.recommend(user_preferences=["природа"], user_location=south_pole, top_k=3)
        assert len(res) > 0
    except Exception as e:
        pytest.fail(f" {e}")


def test_huge_top_k(recommender):
    places_count = len(load_mock_places())
    res = recommender.recommend(user_preferences=["история"], top_k=10000)
    assert len(res) <= places_count, "дубли"


def test_case_insensitivity(recommender):
    res_lower = recommender.recommend(user_preferences=["парк"], top_k=1)
    res_upper = recommender.recommend(user_preferences=["ПАРК"], top_k=1)
    
    if res_lower and res_upper:
        assert res_lower[0]["id"] == res_upper[0]["id"], "Регистр букв"


def test_preference_overload(recommender):
    many_prefs = ["парк", "история", "музей", "еда", "кафе", "церковь", "религия", "мост", "вид", "культура"] * 3
    try:
        res = recommender.recommend(user_preferences=many_prefs, top_k=5)
        assert len(res) == 5
    except Exception as e:
        pytest.fail(f"много тегов: {e}")


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main(["-v", __file__]))
