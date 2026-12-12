#!/usr/bin/env python3
"""Join archived B2/I1 scores to exact WB article IDs for evidence screening."""

import csv
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[2] / "research"
SOURCE = "data/interim/wildberries/2026-09-12/reviews_for_model_annotation_v3.jsonl"
PREDICTIONS = "outputs/item_level_pilot/2026-10-24/review_level_predictions_for_pilot.csv"
SOURCE_HASHES = {
    SOURCE: "cf948c51c34599e1e33688405591986cbd2fe5db7969d6345bd99ffab9738eac",
    PREDICTIONS: "c570aaaebb8971e1cdc9fd609083e1b6cffe44aeb90f06798ac95a21b437032a",
}
DIRECTIONS = ("true_to_size", "runs_small", "runs_large")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect():
    for source, expected in SOURCE_HASHES.items():
        if sha256(RESEARCH / source) != expected:
            raise ValueError(f"Archive checksum mismatch: {source}")
    catalog = json.loads((HERE / "wb_catalog_candidates_2026-12-07.json").read_text(encoding="utf-8"))
    expected_groups = {p["product_id"]: p["item_group_id_in_wb_snapshot"] for p in catalog["products"]}
    result = {product_id: {"scored_rows": 0, "candidates_to_screen": []} for product_id in expected_groups}
    review_index = {}
    with (RESEARCH / SOURCE).open(encoding="utf-8") as stream:
        for line in stream:
            review = json.loads(line)
            product_id = str(review["nm_id"])
            if expected_groups.get(product_id) is not None:
                review_index[review["review_id"]] = review
    with (RESEARCH / PREDICTIONS).open(encoding="utf-8", newline="") as stream:
        for prediction in csv.DictReader(stream):
            review = review_index.get(prediction["review_id"])
            if review is None:
                continue
            product_id = str(review["nm_id"])
            if str(review["item_group_id"]) != prediction["item_group_id"] or prediction["item_group_id"] != expected_groups[product_id]:
                raise ValueError(f"Archive group mismatch for article {product_id}")
            result[product_id]["scored_rows"] += 1
            if prediction["directional_evidence"] != "True":
                continue
            size = str(review["ordered_size"] or "").strip()
            normalized = " ".join(review["review_text"].lower().split())
            review_key = hashlib.sha256(f"{normalized}\0{size}".encode("utf-8")).hexdigest()
            result[product_id]["candidates_to_screen"].append({
                "review_id": prediction["review_id"], "ordered_size_source": size,
                "dedup_key": review_key, "eligibility": "unclear", "label": prediction["predicted_fit_label"],
                "confidence": float(prediction["fit_confidence"]), "informativeness": prediction["informativeness_binary"],
                "direction_probs": {label: float(prediction[f"direction_prob_{label}"]) for label in DIRECTIONS},
            })
    return {"scope": "historical_development_evidence_pending_screening", "source_sha256": SOURCE_HASHES, "products": result}


if __name__ == "__main__":
    print(json.dumps(inspect(), ensure_ascii=False, indent=2, allow_nan=False))
