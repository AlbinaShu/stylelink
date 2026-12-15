"""Export blinded top-one outfits and score the completed independent review."""

import argparse
import csv
import hashlib
import json
import random
from pathlib import Path

from prepare_pilot import load_json


FIELDS = ("review_id", "request", "photo", "request_match", "compatibility", "notes")
STATUSES = {"chosen", "abstain", "invalid_format", "unknown_id", "error"}


def export_reviews(pack_path, ranked_paths, output, seed, include_all=False):
    from run_ranker import contact_sheet

    pack_bytes = pack_path.read_bytes()
    pack_sha256 = hashlib.sha256(pack_bytes).hexdigest()
    pack = json.loads(pack_bytes)
    cases = {case["scenario"]["id"]: case for case in pack["cases"]}
    if len(cases) != len(pack["cases"]):
        raise ValueError("Повторяющийся ID сценария.")
    outfits = {
        (scenario_id, outfit["outfit_id"]): outfit
        for scenario_id, case in cases.items() for outfit in case["outfits"]
    }
    methods = {}
    accepted = set()
    for path in ranked_paths:
        result = load_json(path)
        name = f"{result['method']}: {result['model']}"
        if result.get("answer_protocol"):
            name = f"{name} ({result['answer_protocol']})"
        choices = {row["scenario_id"]: row for row in result["choices"]}
        if (
            name in methods or result["snapshot_id"] != pack["snapshot_id"] or result["seed"] != pack["seed"]
            or result.get("pack_sha256", pack_sha256) != pack_sha256
            or len(choices) != len(result["choices"]) or choices.keys() != cases.keys()
        ):
            raise ValueError(f"{path}: несовпадение пакета, сценариев или уникальности метода.")
        methods[name] = {}
        for scenario_id, row in choices.items():
            status, outfit_id = row["status"], row["outfit_id"]
            key = scenario_id, outfit_id
            if status not in STATUSES or (status == "chosen" and key not in outfits) or (
                status != "chosen" and outfit_id is not None
            ):
                raise ValueError(f"{path}: некорректный выбор по сценарию {scenario_id}.")
            methods[name][scenario_id] = {"status": status, "key": key}
            if status == "chosen":
                accepted.add(key)

    shuffled = sorted(outfits if include_all else accepted)
    random.Random(seed).shuffle(shuffled)
    ids = {key: f"R{index:04d}" for index, key in enumerate(shuffled, start=1)}
    root = pack_path.resolve().parent
    annotation = output / "annotation"
    output.mkdir(parents=True, exist_ok=False)
    annotation.mkdir()
    rows = []
    for key in shuffled:
        review_id = ids[key]
        photo = f"{review_id}.png"
        contact_sheet(root, outfits[key]["items"]).save(annotation / photo)
        scenario = cases[key[0]]["scenario"]
        rows.append({"review_id": review_id, "request": scenario.get("request_ru", scenario["request"]), "photo": photo})
    with (annotation / "blind_annotation.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    private = output / "private"
    private.mkdir()
    key = {
        "snapshot_id": pack["snapshot_id"], "pack_sha256": pack_sha256,
        "annotation_seed": seed, "scenario_count": len(cases),
        "methods": {
            name: {
                scenario: {"status": row["status"], "review_id": ids.get(row["key"])}
                for scenario, row in selections.items()
            }
            for name, selections in methods.items()
        },
    }
    if include_all:
        key["review_ids"] = sorted(ids.values())
    (private / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"scenario_count": len(cases), "blind_outfits": len(rows)}


def score_reviews(key_path, annotations):
    key = load_json(key_path)
    chosen_ids = {
        row["review_id"] for selections in key["methods"].values() for row in selections.values()
        if row["status"] == "chosen"
    }
    expected = set(key.get("review_ids", chosen_ids))
    if not chosen_ids <= expected:
        raise ValueError("Ключ неполный: часть выбранных комплектов отсутствует в списке оценок.")
    scored = {}
    with annotations.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            review_id = row["review_id"]
            if review_id not in expected or review_id in scored:
                raise ValueError(f"Неизвестный или повторяющийся ID оценки: {review_id}")
            grades = row["request_match"], row["compatibility"]
            if not all(isinstance(value, str) and value.strip() in {"0", "1", "2"} for value in grades):
                raise ValueError(f"{review_id}: оба балла должны быть целыми числами от 0 до 2.")
            scored[review_id] = all(int(value) == 2 for value in grades)
    if scored.keys() != expected:
        raise ValueError(f"Отсутствуют оценки: {', '.join(sorted(expected - scored.keys()))}")
    n = key["scenario_count"]
    summary = {}
    for method, selections in key["methods"].items():
        counts = {status: sum(row["status"] == status for row in selections.values()) for status in sorted(STATUSES)}
        successful = sum(scored.get(row["review_id"], False) for row in selections.values())
        summary[method] = {"successful": successful, "success_rate": successful / n, "statuses": counts}
    return {"snapshot_id": key["snapshot_id"], "scenario_count": n, "methods": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("pack", type=Path)
    prepare.add_argument("ranked", type=Path, nargs="+")
    prepare.add_argument("--out", type=Path, required=True)
    prepare.add_argument("--include-all", action="store_true", help="Export all candidates in the frozen pack")
    prepare.add_argument("--seed", type=int, default=2026)
    score = commands.add_parser("score")
    score.add_argument("key", type=Path)
    score.add_argument("annotations", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            result = export_reviews(args.pack, args.ranked, args.out, args.seed, args.include_all)
        else:
            result = score_reviews(args.key, args.annotations)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Ошибка разметки H3: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
