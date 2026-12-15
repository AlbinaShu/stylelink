"""Build a historical H3 comparison pack from the frozen Wildberries catalog."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from prepare_pilot import prepare_cases
from prepare_public_smoke import load_photo


SUBJECT_CATEGORY = {
    "Футболки": "top",
    "Рубашки": "top",
    "Брюки": "bottom",
    "Джинсы": "bottom",
    "Юбки": "bottom",
    "Пиджаки": "outerwear",
}
CATALOG_SHA256 = "81b7bedddf144bbb97a7711647189776594cec62496ac54fc42c117f3e2b024e"


def build_item(card, category, display_size, output):
    article = card["nm_id"]
    if SUBJECT_CATEGORY.get(card["subject"]) != category:
        raise ValueError(f"{article}: expected a {category} article")
    variants = [
        row for row in card["sizes"]
        if row["display_size"] == display_size and row.get("stock_quantity", 0) > 0
    ]
    if len(variants) != 1:
        raise ValueError(f"{article}: expected exactly one archived option in stock for {display_size}")
    option = variants[0]
    price = option["price_rub"]
    if type(price) not in {int, float} or not math.isfinite(price) or price <= 0 or int(price) != price:
        raise ValueError(f"{article}: expected a positive archived price in whole rubles")
    image = f"{article}.webp"
    url = card["image_urls"][0]
    load_photo(url, output / image)
    return {
        "product_id": f"wb:{article}",
        "option_id": option["option_id"],
        "category": category,
        "name": card["name"],
        "subject": card["subject"],
        "size": display_size,
        "stock_quantity_at_snapshot": option["stock_quantity"],
        "in_stock": True,
        "price_rub": int(price),
        "image": image,
        "image_url": url,
        "url": card["url"],
    }


def make_pack(products_path, scenarios_path, output):
    output = output.resolve()
    catalog_bytes = products_path.read_bytes()
    digest = hashlib.sha256(catalog_bytes).hexdigest()
    if digest != CATALOG_SHA256:
        raise ValueError("Catalog checksum differs from the frozen Wildberries archive of 2026-09-12")
    catalog = [json.loads(line) for line in catalog_bytes.splitlines() if line.strip()]
    cards = {card["nm_id"]: card for card in catalog}
    if len(cards) != len(catalog):
        raise ValueError("Duplicate articles in the archived catalog")
    manifest = json.loads(scenarios_path.read_text(encoding="utf-8"))
    output.mkdir(parents=True, exist_ok=True)
    if (output / "pack.json").exists():
        raise FileExistsError(output / "pack.json")
    scenarios, cases = [], []
    for spec in manifest:
        scenarios.append({key: value for key, value in spec.items() if key != "candidate_articles"})
        outfits = []
        for articles in spec["candidate_articles"]:
            items = [
                build_item(cards[article], category, size, output)
                for (category, size), article in zip(spec["sizes"].items(), articles, strict=True)
            ]
            outfits.append({"items": items})
        cases.append({"scenario_id": spec["id"], "outfits": outfits})
    pack = prepare_cases(scenarios, {"snapshot_id": f"wb-20260912-{digest[:12]}", "cases": cases}, output, seed=42)
    image_names = sorted({item["image"] for case in cases for outfit in case["outfits"] for item in outfit["items"]})
    destinations = sorted({parse_qs(urlsplit(row["source_urls"]["card_api"]).query)["dest"][0] for row in catalog})
    pack.update({
        "purpose": "historical_development_pilot",
        "catalog_date": "2026-09-12",
        "catalog_sha256": digest,
        "archived_wb_destination_codes": destinations,
        "catalog_scope": "Exact archived display_size, stock and price. Current stock, regional delivery and personal fit are unverified.",
        "scenario_manifest_sha256": hashlib.sha256(scenarios_path.read_bytes()).hexdigest(),
        "image_sha256": {
            name: hashlib.sha256((output / name).read_bytes()).hexdigest()
            for name in image_names
        },
    })
    with (output / "pack.json").open("x", encoding="utf-8") as file:
        file.write(json.dumps(pack, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("products", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--scenarios", type=Path, default=Path(__file__).with_name("archive_pilot_cases.json"))
    args = parser.parse_args()
    make_pack(args.products, args.scenarios, args.output)


if __name__ == "__main__":
    main()
