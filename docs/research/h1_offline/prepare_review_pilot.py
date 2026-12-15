#!/usr/bin/env python3
"""Prepare blinded review screening and an H1 dry run on a stock snapshot."""

import argparse
import csv
import json
import random
from pathlib import Path

from inspect_history import HERE, RESEARCH, inspect, sha256
from run_pilot import run


SNAPSHOT = RESEARCH / "data/raw/wildberries/2026-09-12"
LABELS = {
    "Сигнал о размере": "sizing",
    "Только фасон или длина": "style_or_length",
    "Другой вариант": "wrong_variant",
    "Неясно": "unclear",
}
SEED = 20261214
PROFILES = (
    (84, 73, 101),
    (92, 79, 108),
    (100, 86, 111),
    (108, 94, 119),
)


def jsonl(path):
    with path.open(encoding="utf-8") as file:
        for line in file:
            yield json.loads(line)


def verify_raw(path):
    sums = dict(line.split()[::-1] for line in (SNAPSHOT / "checksums.sha256").read_text().splitlines())
    if sha256(path) != sums[path.name]:
        raise ValueError(f"Unexpected snapshot digest: {path.name}")
    return sums[path.name]


def prepare_screening(history, stock_catalog):
    raw = SNAPSHOT / "reviews.jsonl"
    digest = verify_raw(raw)
    items = {product["product_id"]: product for product in stock_catalog}
    expected = {
        row["review_id"]: (article, row)
        for article, evidence in history["products"].items() for row in evidence["candidates_to_screen"]
    }
    originals = {}
    for row in jsonl(raw):
        review_id = row["review_id"]
        if review_id in expected:
            article, prediction = expected[review_id]
            ordered = str(row.get("ordered_size") or "").strip()
            if review_id in originals or str(row["nm_id"]) != article or ordered != prediction["ordered_size_source"]:
                raise ValueError(f"Review source mismatch: {review_id}")
            originals[review_id] = row
    if originals.keys() != expected.keys():
        raise ValueError("Source does not contain every exact review variant")

    ordered_ids = sorted(expected)
    random.Random(SEED).shuffle(ordered_ids)
    visible, key = [], {}
    for index, review_id in enumerate(ordered_ids, start=1):
        article, prediction = expected[review_id]
        product = items[article]
        original = originals[review_id]
        height_band = product["chart"].get("eligible_height_cm")
        allowed = "Рост " + "–".join(map(str, height_band)) + " см" if height_band else None
        screen_id = f"H1-{index:03d}"
        visible.append([
            screen_id, article, product["seller"], original.get("ordered_size"),
            original.get("color"), allowed, original["review_text"], None, None,
        ])
        key[screen_id] = {"product_id": article, **prediction}
    return visible, {"reviews_sha256": digest, "seed": SEED, "records": key}


def historical_catalog(catalog):
    raw = SNAPSHOT / "products.jsonl"
    digest = verify_raw(raw)
    originals = {str(row["nm_id"]): row for row in jsonl(raw)}
    checked = []
    stock = {}
    for product in catalog:
        article = product["product_id"]
        source = originals.get(article)
        observations = {}
        if source is not None:
            for size in source["sizes"]:
                label = str(size["display_size"] or "").strip()
                quantity = size["stock_quantity"]
                if label and type(quantity) is int:
                    observations[label] = observations.get(label, 0) + quantity
        chart_sizes = [size["size"] for size in product["chart"]["rows"]]
        stock[article] = {
            "source_card_found": source is not None,
            "chart_sizes": {size: observations.get(size) for size in chart_sizes},
        }
        if source is not None:
            checked.append({
                **product,
                "availability_reference": "data/raw/wildberries/2026-09-12/products.jsonl",
                "availability_captured_on": "2026-09-12",
                "availability_state": "historical_stock",
                "available_sizes": [size for size in chart_sizes if (observations.get(size) or 0) > 0],
                "reviews": [],
            })
    return checked, {
        "snapshot_date": "2026-09-12", "region": None, "source_sha256": digest, "products": stock,
    }


def observed_catalog(catalog, path):
    observed = json.loads(path.read_text(encoding="utf-8"))
    if not observed["observed_on"] or not observed["region"]:
        raise ValueError("Record the date and region of the availability observation")
    if observed["products"].keys() != {product["product_id"] for product in catalog}:
        raise ValueError("Availability observation must cover the selected articles")
    products = []
    for product in catalog:
        article = observed["products"][product["product_id"]]
        available = article["delivery_by_size"]
        disabled = set(article["disabled_sizes"])
        sizes = [row["size"] for row in product["chart"]["rows"]]
        if (set(available) & disabled or (set(available) | disabled) != set(sizes)
                or not all(available.values()) or article["url"] != product["availability_reference"]):
            raise ValueError(f"Unverified stock for {product['product_id']}")
        products.append({
            **product,
            "availability_reference": article["url"],
            "availability_captured_on": observed["observed_on"],
            "availability_state": "delivery_on_public_card",
            "available_sizes": [size for size in sizes if size in available],
        })
    return products, {
        **observed, "snapshot_date": observed["observed_on"], "source_sha256": sha256(path),
    }


def apply_labels(products, key, labels_path):
    with labels_path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file)
        header = next((row for row in reader if {"Код", "Решение"} <= set(row)), None)
        if header is None:
            raise ValueError("The completed CSV must include Код and Решение")
        labels = list(csv.DictReader(file, fieldnames=header))
    expected = key["records"]
    by_id = {row["Код"]: row["Решение"].strip() for row in labels}
    if len(labels) != len(by_id) or by_id.keys() != expected.keys() or set(by_id.values()) - LABELS.keys():
        raise ValueError("The completed CSV must have one valid decision per blinded code")
    by_product = {product["product_id"]: product for product in products}
    for screen_id, source in expected.items():
        review = dict(source)
        article = review.pop("product_id")
        review["eligibility"] = LABELS[by_id[screen_id]]
        product = by_product[article]
        product["reviews_reference"] = "outputs/item_level_pilot/2026-10-24/review_level_predictions_for_pilot.csv"
        product["reviews"].append(review)


def write_json(path, contents):
    with path.open("x", encoding="utf-8") as file:
        json.dump(contents, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--labels", type=Path, help="Optional completed CSV with Код and Решение")
    parser.add_argument("--screening-source", choices=("assistant", "human"), help="Who screened the reviews")
    parser.add_argument("--observed-stock", type=Path, help="Availability observed on the seller's page")
    args = parser.parse_args()
    if args.screening_source and not args.labels:
        parser.error("--screening-source requires --labels")
    catalog = json.loads((HERE / "wb_catalog_candidates_2026-12-07.json").read_text())["products"]
    history = inspect()
    review_rows, key = prepare_screening(history, catalog)
    if args.observed_stock:
        products, stock = observed_catalog(catalog, args.observed_stock)
    else:
        products, stock = historical_catalog(catalog)
    if args.labels:
        apply_labels(products, key, args.labels)
    profiles = [
        {
            "participant_id": f"demo-{index}", "preferred_fit": {"top": "regular", "bottom": "regular"},
            "measurements_cm": {"chest": chest, "waist": waist, "hips": hips, "height": 166},
        }
        for index, (chest, waist, hips) in enumerate(PROFILES, start=1)
    ]
    pairs = [
        {"pair_id": f"{profile['participant_id']}-{product['product_id']}",
         "participant_id": profile["participant_id"], "product_id": product["product_id"]}
        for profile in profiles for product in products
    ]
    dataset = {
        "metadata": {
            "dataset_id": f"h1_stock_{stock['snapshot_date']}_synthetic_profiles",
            "dataset_kind": "synthetic",
            "stock_snapshot_date": stock["snapshot_date"],
            "stock_snapshot_region": stock["region"],
            "stock_source_sha256": stock["source_sha256"],
            "profile_source": "synthetic",
            "review_screening": "completed" if args.labels else "pending",
            "review_model_version": "B2_frozen_v1",
            "informativeness_model_version": "I1_tfidf_logistic_regression",
        },
        "products": products, "profiles": profiles, "pairs": pairs,
    }
    if args.labels:
        dataset["metadata"].update({
            "review_screening_source": args.screening_source or "unspecified",
            "review_screening_sha256": sha256(args.labels),
        })
    outcome = run(dataset, SEED)
    outcome["size_disagreements"] = {
        f"{left}_vs_{right}": sum(
            row["recommendations"][left]["size"] != row["recommendations"][right]["size"]
            for row in outcome["planning_private"]
        )
        for left, right in (("A0", "A1"), ("A0", "A2"), ("A1", "A2"))
    }
    args.out.mkdir(parents=True, exist_ok=False)
    write_json(args.out / "review_rows.json", review_rows)
    write_json(args.out / "private_review_key.json", key)
    prefix = "observed" if args.observed_stock else "historical"
    write_json(args.out / f"{prefix}_stock.json", stock)
    write_json(args.out / f"{prefix}_pilot_input.json", dataset)
    write_json(args.out / f"{prefix}_pilot_result.json", outcome)
    print(json.dumps({
        "screening_rows": len(review_rows), "products_in_stock_snapshot": len(products),
        "planned_pairs": outcome["planned_pairs"], "available_pairs": outcome["planned_fittings"],
        "size_disagreements": outcome["size_disagreements"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
