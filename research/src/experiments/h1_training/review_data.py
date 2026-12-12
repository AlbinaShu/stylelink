"""Pinned AI StyleLink review inputs and comparable evaluation."""

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from sklearn.metrics import accuracy_score, confusion_matrix, f1_score


RESEARCH = Path(__file__).resolve().parents[3]
LABELS = ("no_signal", "true_to_size", "runs_small", "runs_large")
FOLDS = (1, 2, 3, 4, 5)
THRESHOLD = 0.60
FILES = {
    "gold": (
        "data/processed/review_level/2026-10-24/review_level_dataset_v1_1.csv",
        "6940d9609953d767fd50c545881588da2e7036d7e799a48aafd2d848733652ab",
    ),
    "folds": (
        "data/processed/splits/2026-10-24/review_group_folds_v1_1.csv",
        "6129e8bff7780217c251ad8d3ad925cb77d3f008f842db0472a597946ff4aac0",
    ),
    "b2_oof": (
        "outputs/benchmarks/review_level/2026-10-24/B2_tfidf_logistic_regression_oof_predictions.csv",
        "862c0c80392094145054b7b0e85adf0d53a843e26afb5ded39ecb6bd30bf7fec",
    ),
    "audit": (
        "data/processed/external_audit/2026-10-21/completed/2026-10-23/yandex_market_audit_300_labeled_v4.jsonl",
        "074026cc77f0cb5437a81f96fa35cc636781db07ad74584cd5f5584a251faa9e",
    ),
    "b2_audit": (
        "outputs/external_audit/2026-10-24/yandex_frozen_B2_predictions.csv",
        "7e2c61fc86fcb296aaee1b9d58181f0470ffa5c1ab7ccf33be72800c9f415a67",
    ),
}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_path(name, override=None):
    relative, expected = FILES[name]
    path = Path(override) if override is not None else RESEARCH / relative
    if sha256(path) != expected:
        raise ValueError(f"Checksum mismatch: {name} ({path})")
    return path


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def review_index(rows):
    indexed = {row["review_id"]: row for row in rows}
    if len(indexed) != len(rows) or "" in indexed:
        raise ValueError("Missing or duplicate review_id")
    return indexed


def attach_folds(gold, assignments):
    gold_by_id = review_index(gold)
    folds_by_id = review_index(assignments)
    if gold_by_id.keys() != folds_by_id.keys():
        raise ValueError("Gold and folds have different reviews")
    seen_groups = {}
    rows = []
    for row in gold:
        assignment = folds_by_id[row["review_id"]]
        group = row["item_group_id"]
        fold = int(assignment["fold_id"])
        if not group or group != assignment["item_group_id"] or seen_groups.setdefault(group, fold) != fold:
            raise ValueError(f"Group mismatch or fold leakage for {row['review_id']}")
        if not row["review_text"].strip() or row["fit_label"] not in LABELS:
            raise ValueError(f"Missing text or invalid Gold label for {row['review_id']}")
        rows.append({**row, "fold_id": fold})
    if {row["fold_id"] for row in rows} != set(FOLDS):
        raise ValueError("Expected all five frozen folds")
    return rows


def aligned_baseline(rows, predictions, group_fields):
    by_id = review_index(predictions)
    if review_index(rows).keys() != by_id.keys():
        raise ValueError("Baseline and target have different reviews")
    aligned = []
    for row in rows:
        result = by_id[row["review_id"]]
        if result["gold_fit_label"] != row["fit_label"] or any(
            str(result[field]) != str(row[field]) for field in group_fields
        ):
            raise ValueError(f"Bad baseline provenance for {row['review_id']}")
        aligned.append(result)
    return aligned


def load_development(args):
    rows = attach_folds(
        read_csv(verified_path("gold", args.gold)), read_csv(verified_path("folds", args.folds))
    )
    baseline = aligned_baseline(
        rows, read_csv(verified_path("b2_oof", args.b2_oof)), ("item_group_id", "fold_id")
    )
    return rows, baseline


def load_audit(args):
    with verified_path("audit", args.audit).open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    if len(rows) != 300 or any(row["fit_label"] not in LABELS or not row["review_text"].strip() for row in rows):
        raise ValueError("Expected 300 nonblank Yandex reviews with valid Gold labels")
    baseline = aligned_baseline(
        rows, read_csv(verified_path("b2_audit", args.b2_audit)), ("product_id", "selection_stratum")
    )
    return rows, baseline


def text_for_model(row):
    text = " ".join(str(row.get("review_text") or "").split())
    size = str(row.get("ordered_size") or "").strip()
    return f"{text} [ORDERED_SIZE={size}]" if size else text


def score(predictions):
    gold = [row["gold_fit_label"] for row in predictions]
    predicted = [row["predicted_fit_label"] for row in predictions]
    direction = [(actual, guess) for actual, guess in zip(gold, predicted) if actual != "no_signal"]
    actual_direction, predicted_direction = zip(*direction) if direction else ([], [])
    direction_macro_f1 = f1_score(
        list(actual_direction), list(predicted_direction), labels=LABELS[1:], average="macro", zero_division=0
    ) if direction else 0.0
    return {
        "rows": len(gold),
        "direction_rows": len(direction),
        "signal_f1": f1_score([v != "no_signal" for v in gold], [v != "no_signal" for v in predicted], zero_division=0),
        "direction_macro_f1": direction_macro_f1,
        "four_class_macro_f1": f1_score(gold, predicted, labels=LABELS, average="macro", zero_division=0),
        "accuracy": accuracy_score(gold, predicted),
        "gold_distribution": dict(Counter(gold)),
        "confusion_labels": LABELS,
        "confusion_matrix": confusion_matrix(gold, predicted, labels=LABELS).tolist(),
    }


def evaluate(predictions):
    accepted = [row for row in predictions if float(row["confidence"]) >= THRESHOLD]
    return {
        "all": score(predictions),
        "threshold": THRESHOLD,
        "coverage": len(accepted) / len(predictions),
        "accepted": score(accepted) if accepted else None,
    }
