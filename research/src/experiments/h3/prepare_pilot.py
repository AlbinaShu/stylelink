"""Validate preassembled outfits and prepare identical inputs for H3 rankers."""

import argparse
import json
import random
from pathlib import Path


INSTRUCTIONS = (
    "Выбери один комплект из переданного списка. Смотри на фотографии всех вещей. "
    "Оцени, насколько образ отвечает условиям запроса и сочетается целиком. "
    'Верни только JSON вида {"outfit_id": "ID из списка"}. '
    "Если подходящего комплекта нет, верни null в поле outfit_id."
)
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_image(path, asset_root):
    relative = Path(path)
    if relative.is_absolute() or relative.suffix.lower() not in IMAGE_EXTENSIONS:
        return False
    resolved = (asset_root / relative).resolve()
    return resolved.is_relative_to(asset_root) and resolved.is_file()


def prepare_cases(scenarios, snapshot, asset_root, seed):
    scenario_by_id = {scenario["id"]: scenario for scenario in scenarios}
    if len(scenario_by_id) != len(scenarios):
        raise ValueError("Повторяющийся ID сценария.")
    if not snapshot["snapshot_id"] or not snapshot["cases"]:
        raise ValueError("Нужны версия снимка и хотя бы один заполненный сценарий.")

    rng = random.Random(seed)
    seen_cases = set()
    prepared = []
    for case in snapshot["cases"]:
        scenario_id = case["scenario_id"]
        scenario = scenario_by_id[scenario_id]
        if scenario_id in seen_cases:
            raise ValueError(f"{scenario_id}: сценарий повторяется.")
        seen_cases.add(scenario_id)
        outfits = case["outfits"]
        if not 3 <= len(outfits) <= 5:
            raise ValueError(f"{scenario_id}: требуется от 3 до 5 комплектов.")
        fingerprints = set()
        candidates = []
        for outfit in outfits:
            items = outfit["items"]
            categories = [item["category"] for item in items]
            if sorted(categories) != sorted(scenario["sizes"]):
                raise ValueError(f"{scenario_id}: состав комплекта не совпадает с заданием.")
            fingerprint = tuple(sorted(item["product_id"] for item in items))
            if len(set(fingerprint)) != len(items) or fingerprint in fingerprints:
                raise ValueError(f"{scenario_id}: повтор товара или комплекта.")
            fingerprints.add(fingerprint)
            for item in items:
                if item["size"] != scenario["sizes"][item["category"]] or item["in_stock"] is not True:
                    raise ValueError(f"{scenario_id}: недоступен заданный размер {item['product_id']}.")
                price = item["price_rub"]
                if type(price) is not int or price <= 0:
                    raise ValueError(f"{scenario_id}: ожидается положительная цена в целых рублях.")
                if not check_image(item["image"], asset_root):
                    raise ValueError(f"{scenario_id}: отсутствует локальное фото {item['image']}.")
            total = sum(item["price_rub"] for item in items)
            if total > scenario["budget_rub"]:
                raise ValueError(f"{scenario_id}: комплект превышает бюджет.")
            candidates.append({"total_rub": total, "items": items})

        rng.shuffle(candidates)
        for index, candidate in enumerate(candidates, 1):
            candidate["outfit_id"] = f"{scenario_id}-{index}"
        prepared.append({"scenario": scenario, "outfits": candidates})

    return {
        "snapshot_id": snapshot["snapshot_id"],
        "seed": seed,
        "instructions": INSTRUCTIONS,
        "cases": prepared,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("catalog_cases", type=Path, help="Снимок карточек, собранных в кандидаты")
    cli.add_argument("--scenarios", type=Path, default=Path(__file__).with_name("pilot_scenarios.json"))
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--seed", type=int, default=42)
    args = cli.parse_args()
    try:
        pack = prepare_cases(
            load_json(args.scenarios), load_json(args.catalog_cases),
            args.catalog_cases.resolve().parent, args.seed,
        )
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(pack, output, ensure_ascii=False, indent=2)
            output.write("\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        cli.exit(1, f"Ошибка подготовки H3: {error}\n")


if __name__ == "__main__":
    main()
