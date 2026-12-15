from sentence_transformers import SentenceTransformer
import numpy as np
from collections import Counter
from app.utils.geo_utils import distance
from .preference_profile import CLUSTERS, CORE_PREFERENCES, NOISE_TAGS, PREFERENCE_ALIASES


INTERACTION_WEIGHTS = {"category_filtered": 1, "category_opened": 2, "place_added": 5}
EXCLUDED_PLACE_PENALTY = 1.0
OTHER_CLUSTER_NAME = CLUSTERS["other"]["name"].casefold()


class PlacesRecommender:

    def __init__(self, places):
        self.places = self._deduplicate_places(places)
        self.model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")

        for i, p in enumerate(self.places):
            p["_idx"] = i
            self._build_ui_tags(p)

        texts = [
            " ".join(
                [p.get("category") or "", p.get("name") or ""]
                + [tag for tag in (p.get("tags") or []) if tag]
            )
            for p in self.places
        ]

        self.embeddings = self.model.encode(texts, normalize_embeddings=True)

    def _deduplicate_places(self, places):
        seen = set()
        out = []
        for p in places:
            pid = p.get("id")
            if pid and pid not in seen:
                seen.add(pid)
                out.append(p)
        return out

    def _is_noise(self, tag):
        return (tag or "").strip().casefold() in NOISE_TAGS

    def _map_to_ui_tag(self, tag):
        tag = (tag or "").strip().casefold()
        if tag in PREFERENCE_ALIASES:
            return PREFERENCE_ALIASES[tag]
        matches = [
            (len(keyword), group)
            for group, data in CORE_PREFERENCES.items()
            for keyword in data["keywords"]
            if keyword in tag
        ]
        return max(matches, default=(0, "other"))[1]

    def _build_ui_tags(self, place):
        tags = (place.get("tags") or []) + [place.get("category") or ""]
        ui = {
            self._map_to_ui_tag(tag)
            for tag in tags
            if not self._is_noise(tag)
        }
        place["ui_tags"] = [key for key in CLUSTERS if key != "other" and key in ui] or ["other"]

    def normalize_query(self, prefs):
        parts = []
        for pref in prefs or []:
            value = (pref or "").strip().casefold()
            if not value or (self._is_noise(value) and value != OTHER_CLUSTER_NAME):
                continue
            key = PREFERENCE_ALIASES.get(value)
            parts.append(CLUSTERS[key]["name"].casefold() if key else value)
        return " ".join(dict.fromkeys(parts))

    def normalize_preferences(self, prefs):
        normalized = Counter()
        for pref in prefs or []:
            value = (pref or "").strip().casefold()
            if not value or (self._is_noise(value) and value != OTHER_CLUSTER_NAME):
                continue
            key = self._map_to_ui_tag(value)
            normalized[key if key != "other" or value in PREFERENCE_ALIASES else value] += 1
        return normalized

    def _interaction_scores(self, history):
        places_by_id = {place["id"]: place for place in self.places}
        categories = {(place.get("category") or "").strip().casefold() for place in self.places}
        category_weights = Counter()
        cluster_weights = Counter()
        for event_type, category, place_id, count in history:
            if event_type not in INTERACTION_WEIGHTS:
                continue
            weight = INTERACTION_WEIGHTS[event_type] * count
            place = places_by_id.get(place_id)
            name = ((place or {}).get("category") or category).strip().casefold()
            if name in categories:
                category_weights[name] += weight
            else:
                cluster = self._map_to_ui_tag(name)
                if cluster != "other" or name in PREFERENCE_ALIASES:
                    cluster_weights[cluster] += weight

        scores = {}
        for place in self.places:
            name = (place.get("category") or "").strip().casefold()
            weight = category_weights[name] + cluster_weights[self._primary_cluster(place)]
            if weight:
                scores[place["id"]] = 2.0 * weight / (weight + 5)
        return scores

    def recommend(
        self, user_preferences, metro_name=None, user_location=None, top_k=10,
        interaction_history=None,
    ):

        query = self.normalize_query(user_preferences)
        query_vec = self.model.encode([query.lower().strip()], normalize_embeddings=True)[0]
        pref_set = set(self.normalize_preferences(user_preferences))
        name_preferences = {
            (pref or "").strip().casefold()
            for pref in user_preferences or []
            if (pref or "").strip() and not self._is_noise(pref)
        }

        interaction_scores = self._interaction_scores(interaction_history) if interaction_history else {}
        saved_ids = {
            place_id for event_type, _, place_id, _ in interaction_history or ()
            if event_type == "place_added"
        }
        saved_ids.difference_update(
            place_id for event_type, _, place_id, _ in interaction_history or ()
            if event_type == "place_removed"
        )
        excluded_ids = {
            place_id for event_type, _, place_id, _ in interaction_history or ()
            if event_type == "recommendation_excluded"
        }
        scored = []

        for i, p in enumerate(self.places):

            emb_score = float(np.dot(self.embeddings[i], query_vec))

            pref_match_score = 0.0
            for tag in p.get("ui_tags", []):
                if tag in pref_set or tag.lower() in pref_set:
                    pref_match_score += 1.5
            
            if pref_set and pref_match_score == 0:
                pref_match_score = -0.5

            metro_bonus = 0.0
            if metro_name:
                m = (p.get("metro") or "").lower()
                if metro_name.lower() == m:
                    metro_bonus = 0.5
                elif metro_name.lower() in m:
                    metro_bonus = 0.3

            dist_score = 0.0
            if user_location and p.get("lat") is not None and p.get("lon") is not None:
                d = distance(
                    user_location["lat"], user_location["lon"],
                    p["lat"], p["lon"]
                )
                
                dist_score = np.exp(-d / 2.0) * 3.0
                
                

            name_bonus = 0.0
            for pref in name_preferences:
                if pref in (p.get("name") or "").casefold():
                    name_bonus += 0.5

            score = (
                pref_match_score * 2.0 +
                dist_score * 1.5 +
                name_bonus * 1.0 +
                emb_score * 2.0 +
                metro_bonus * 0.3 +
                interaction_scores.get(p["id"], 0.0) -
                EXCLUDED_PLACE_PENALTY * (p["id"] in excluded_ids)
            )

            scored.append({
                **p,
                "_score": score,
                "_embedding": self.embeddings[i],
                "_pref_match": pref_match_score,
                "_dist_score": dist_score
            })

        scored.sort(key=lambda x: x["_score"], reverse=True)
        candidates = [place for place in scored if place["id"] not in saved_ids]
        if not (pref_set or interaction_scores or excluded_ids.intersection(p["id"] for p in candidates)):
            candidates = self._select_by_quotas(candidates, top_k)
        preferred_clusters = pref_set.intersection(CLUSTERS)
        selected = self._diversify(
            candidates, top_k, preferred_clusters if len(preferred_clusters) > 1 else (),
        )
        if len(selected) < top_k and saved_ids:
            saved = [place for place in scored if place["id"] in saved_ids]
            selected.extend(self._diversify(saved, top_k - len(selected)))
        return selected

    def _select_by_quotas(self, items, top_k):

        ratios = {
            "culture": 0.35,
            "nature": 0.25,
            "viewpoints": 0.15,
            "food": 0.15,
            "religion": 0.10
        }

        selected = []
        used_ids = set()

        for cat, ratio in ratios.items():
            quota = max(1, int(top_k * ratio))

            group = [
                p for p in items
                if cat in p.get("ui_tags", [])
                and p.get("id") not in used_ids
            ]

            for g in group[:quota]:
                selected.append(g)
                used_ids.add(g.get("id"))

        for p in items:
            if len(selected) >= top_k:
                break
            if p.get("id") not in used_ids:
                selected.append(p)
                used_ids.add(p.get("id"))

        return selected[:top_k]

    def _diversify(self, results, max_k=10, preferred_clusters=()):

        if not results:
            return []

        results = [r for r in results if "_embedding" in r]
        if not results:
            return []

        clusters = {place["id"]: self._primary_cluster(place) for place in results}
        remaining = list(results)
        selected = []
        cluster_counts = Counter()
        uncovered = set(preferred_clusters)
        if not uncovered:
            first = remaining.pop(0)
            selected.append(first)
            cluster_counts[clusters[first["id"]]] += 1

        while len(selected) < max_k and remaining:

            best_idx = -1
            best_score = (False, float("-inf"))

            for i, cand in enumerate(remaining):

                sim = max(
                    (np.dot(cand["_embedding"], s["_embedding"]) for s in selected),
                    default=0.0,
                )

                cluster = clusters[cand["id"]]
                mmr = (cluster in uncovered, 0.8 * cand["_score"] - 0.2 * sim - cluster_counts[cluster])

                if mmr > best_score:
                    best_score = mmr
                    best_idx = i

            if best_idx == -1:
                break

            chosen = remaining.pop(best_idx)
            selected.append(chosen)
            cluster_counts[clusters[chosen["id"]]] += 1
            uncovered.discard(clusters[chosen["id"]])

        return selected

    def diversify_with_route(self, results, max_k=10):
        return self._diversify(results, max_k)

    def unique_results(self, results):
        seen = set()
        out = []

        for r in results:
            if not isinstance(r, dict):
                continue
            rid = r.get("id")
            if rid and rid not in seen:
                seen.add(rid)
                out.append(r)

        return out

    def _primary_cluster(self, place):
        theme = self._map_to_ui_tag(place.get("category"))
        if theme != "other":
            return theme
        tags = place.get("ui_tags") or []
        return next((key for key in CLUSTERS if key != "other" and key in tags), "other")

    def build_clusters(self):
        grouped = {key: [] for key in CLUSTERS}
        for place in self.places:
            grouped[self._primary_cluster(place)].append(place)

        return [
            {
                "id": cluster["id"],
                "key": key,
                "name": cluster["name"],
                "tags": [cluster["name"]],
                "places": sorted(grouped[key], key=lambda place: str(place["id"])),
            }
            for key, cluster in CLUSTERS.items()
            if grouped[key]
        ]

    def get_cluster_tags(self, places):
        counter = Counter()
        for p in places:
            for t in p.get("ui_tags", []):
                if t != "other":
                    counter[t] += 1
        return [t for t, _ in counter.most_common(2)]
