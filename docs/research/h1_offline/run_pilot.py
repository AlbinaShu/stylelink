#!/usr/bin/env python3
"""Join size charts and saved review predictions into an H1 fitting plan."""

import argparse
import hashlib
import json
import math
import random
from pathlib import Path


DIRECTIONS = ("true_to_size", "runs_small", "runs_large")
SIZE_STEP = {"true_to_size": 0, "runs_small": 1, "runs_large": -1}
MEASUREMENTS = {"top": ("chest",), "bottom": ("waist", "hips")}
METHODS = ("A0", "A1", "A2")
REVIEW_THRESHOLD = 0.60
ITEM_THRESHOLD = 0.60


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def index_records(records, id_field):
    by_id = {}
    for record in records:
        record_id = record[id_field]
        if not isinstance(record_id, str) or not record_id.strip() or record_id in by_id:
            raise ValueError(f"Expected a unique, nonempty {id_field}: {record_id!r}")
        by_id[record_id] = record
    return by_id


def chart_rows(product):
    required = MEASUREMENTS[product["category"]]
    chart = product["chart"]
    if chart is None:
        return []
    rows = chart["rows"]
    if chart["kind"] != "body_cm" or not chart["reference"] or not chart["captured_on"] or not rows:
        raise ValueError("A body-measure chart needs its source, date and at least one size row")
    if height_range := chart.get("eligible_height_cm"):
        lower_height, upper_height = height_range
        if not (finite_number(lower_height) and finite_number(upper_height) and 0 < lower_height <= upper_height):
            raise ValueError("Invalid height interval on the seller chart")
    by_size = index_records(rows, "size")
    if set(product["available_sizes"]) - by_size.keys():
        raise ValueError("Stock labels must match exact labels from the chart")
    for name in required:
        previous = (0, 0)
        for row in rows:
            lower, upper = row["limits_cm"][name]
            if not (finite_number(lower) and finite_number(upper) and 0 < lower <= upper):
                raise ValueError(f"Invalid cm bounds for {row['size']}, {name}")
            if lower < previous[0] or upper < previous[1]:
                raise ValueError(f"Chart rows must be ordered from smallest to largest for {name}")
            previous = (lower, upper)
    return rows


def chart_size(rows, measurements, required):
    if not rows:
        return None, "no_body_measurement_chart"
    if any(not finite_number(measurements.get(name)) or measurements[name] <= 0 for name in required):
        return None, "missing_body_measurements"
    if any(measurements[name] < rows[0]["limits_cm"][name][0] for name in required):
        return None, "below_chart_range"
    for index, row in enumerate(rows):
        if all(measurements[name] <= row["limits_cm"][name][1] for name in required):
            return index, "chart_match"
    return None, "above_chart_range"


def accepted_evidence(reviews):
    seen = set()
    evidence = []
    for review in reviews:
        review_key = review["dedup_key"]
        if not isinstance(review_key, str) or not review_key.strip():
            raise ValueError("Every review prediction needs a nonempty dedup_key")
        if review_key in seen:
            continue
        seen.add(review_key)
        if review["eligibility"] not in {"sizing", "style_or_length", "wrong_variant", "unclear"}:
            raise ValueError(f"Unknown review eligibility: {review['eligibility']!r}")
        if review["eligibility"] != "sizing":
            continue
        confidence = review["confidence"]
        if not finite_number(confidence) or not 0 <= confidence <= 1:
            raise ValueError(f"Invalid review confidence for {review_key}")
        if review["label"] not in (*DIRECTIONS, "no_signal"):
            raise ValueError(f"Unknown fit label: {review['label']!r}")
        if confidence < REVIEW_THRESHOLD or review["label"] == "no_signal":
            continue
        probs = review["direction_probs"]
        if set(probs) != set(DIRECTIONS) or any(
            not finite_number(value) or not 0 <= value <= 1 for value in probs.values()
        ) or not math.isclose(sum(probs.values()), 1, abs_tol=1e-6):
            raise ValueError(f"Expected three normalized direction probabilities for {review_key}")
        if review["informativeness"] not in {"high", "not_high"}:
            raise ValueError(f"Expected high or not_high informativeness for {review_key}")
        evidence.append(review)
    return evidence


def aggregate(evidence, high_weight):
    if not evidence:
        return None, None, "insufficient_evidence"
    weighted_scores = dict.fromkeys(DIRECTIONS, 0.0)
    weight_sum = 0
    for row in evidence:
        weight = high_weight if row["informativeness"] == "high" else 1
        weight_sum += weight
        for label in DIRECTIONS:
            weighted_scores[label] += weight * row["direction_probs"][label]
    winner = max(DIRECTIONS, key=weighted_scores.get)
    score = weighted_scores[winner] / weight_sum
    tied = sum(math.isclose(weighted_scores[label] / weight_sum, score) for label in DIRECTIONS) > 1
    if tied:
        return None, score, "conflicting_evidence"
    if score < ITEM_THRESHOLD:
        return None, score, "low_item_confidence"
    return winner, score, "verdict_available"


def as_recommendation(rows, index, available, reason):
    size = rows[index]["size"] if index is not None else None
    return {"size": size, "available": size in available, "reason": reason}


def recommend(product, profile):
    rows = chart_rows(product)
    measurements = profile["measurements_cm"]
    index, reason = chart_size(rows, measurements, MEASUREMENTS[product["category"]])
    if index is not None and (height_range := product["chart"].get("eligible_height_cm")):
        height = measurements.get("height")
        if not finite_number(height):
            index, reason = None, "missing_height_for_chart"
        elif not height_range[0] <= height <= height_range[1]:
            index, reason = None, "height_outside_chart_scope"
    available = set(product["available_sizes"])
    methods = {"A0": as_recommendation(rows, index, available, reason)}
    evidence = accepted_evidence(product["reviews"])
    for method, high_weight in (("A1", 1), ("A2", 2)):
        verdict, score, evidence_status = aggregate(evidence, high_weight)
        chosen = index
        if index is None:
            recommendation_reason = reason
        elif verdict is None:
            recommendation_reason = f"chart_fallback_{evidence_status}"
        elif 0 <= index + SIZE_STEP[verdict] < len(rows):
            chosen += SIZE_STEP[verdict]
            recommendation_reason = f"review_{verdict}"
        else:
            recommendation_reason = "chart_fallback_shift_outside_chart"
        methods[method] = {
            **as_recommendation(rows, chosen, available, recommendation_reason),
            "accepted_reviews": len(evidence),
            "fit_signal": verdict,
            "evidence_status": evidence_status,
            "item_score": round(score, 6) if score is not None else None,
        }
    return methods


def fitting_rows(pair_id, methods, seed):
    by_size = {}
    for method, recommendation in methods.items():
        if recommendation["available"]:
            by_size.setdefault(recommendation["size"], []).append(method)
    sizes = list(by_size)
    random.Random(f"{seed}:{pair_id}").shuffle(sizes)
    return [
        {"fit_id": f"{pair_id}-{order:02d}", "order": order, "seller_size": size, "methods": by_size[size]}
        for order, size in enumerate(sizes, start=1)
    ]


def run(dataset, seed):
    metadata = dataset["metadata"]
    if metadata["dataset_kind"] not in {"synthetic", "prepared_catalog"}:
        raise ValueError("dataset_kind must be synthetic or prepared_catalog")
    if not metadata["dataset_id"]:
        raise ValueError("Record a dataset_id for the input snapshot")
    products = index_records(dataset["products"], "product_id")
    profiles = index_records(dataset["profiles"], "participant_id")
    pairs = index_records(dataset["pairs"], "pair_id")
    plan = []
    response_form = []
    seen_assignments = set()
    for pair_id, pair in pairs.items():
        product = products[pair["product_id"]]
        profile = profiles[pair["participant_id"]]
        if not product["availability_reference"] or not product["availability_captured_on"]:
            raise ValueError(f"Record availability source and date for {product['product_id']}")
        if product["reviews"] and not all((
            product["reviews_reference"], metadata["review_model_version"], metadata["informativeness_model_version"]
        )):
            raise ValueError(f"Record review source and model versions for {product['product_id']}")
        assignment = (profile["participant_id"], product["product_id"])
        if assignment in seen_assignments:
            raise ValueError(f"Repeated participant–product assignment for {pair_id}")
        seen_assignments.add(assignment)
        methods = recommend(product, profile)
        fits = fitting_rows(pair_id, methods, seed)
        for fit in fits:
            response_form.append({
                "fit_id": fit["fit_id"],
                "preferred_fit": profile["preferred_fit"][product["category"]],
                "tried": None,
                "comfortable_in_motion": None,
                "matches_preferred_fit": None,
                "wants_other_size": None,
                "fit_accept": None,
                "other_size_direction": None,
                "notes": None,
                "missing_reason": None,
            })
        plan.append({**pair, "category": product["category"], "recommendations": methods, "fittings": fits})
    return {
        "metadata": metadata,
        "seed": seed,
        "review_threshold": REVIEW_THRESHOLD,
        "item_threshold": ITEM_THRESHOLD,
        "planned_pairs": len(plan),
        "planned_fittings": len(response_form),
        "available_recommendations": {
            method: sum(row["recommendations"][method]["available"] for row in plan) for method in METHODS
        },
        "planning_private": plan,
        "fitting_response_form": response_form,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="Prepared input JSON, such as synthetic.json")
    parser.add_argument("--seed", type=int, default=20261207)
    args = parser.parse_args()
    try:
        data_bytes = args.dataset.read_bytes()
        output = run(json.loads(data_bytes), args.seed)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"Input error: {error}\n")
    output["input_sha256"] = hashlib.sha256(data_bytes).hexdigest()
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
