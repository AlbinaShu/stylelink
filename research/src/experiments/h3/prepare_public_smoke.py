"""Prepare the H3 visual smoke pack from six documented public product photographs."""

import argparse
import json
import re
import subprocess
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from prepare_pilot import prepare_cases


def load_photo(url, path):
    address = urlsplit(url)
    if address.scheme != "https" or not re.fullmatch(r"basket-\d+\.wbbasket\.ru", address.hostname or ""):
        raise ValueError(f"Unsupported image host: {address.hostname}")
    if not path.exists():
        data = subprocess.run(
            ["curl", "--proto", "=https", "--fail", "--silent", "--show-error", "--max-time", "15",
             "--max-filesize", "2000000", "--user-agent", "Mozilla/5.0", "--", url],
            check=True, stdout=subprocess.PIPE,
        ).stdout
        if len(data) > 2_000_000:
            raise ValueError(f"Photograph exceeds 2 MB: {path.name}")
        with Image.open(BytesIO(data)) as photo:
            photo.verify()
        with path.open("xb") as output:
            output.write(data)
    with Image.open(path) as photo:
        photo.verify()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    directory = args.output_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(Path(__file__).with_name("public_smoke.json").read_text(encoding="utf-8"))
    products = {}
    for product in manifest["products"]:
        product = product.copy()
        photo = directory / (product["product_id"].split(":")[1] + ".webp")
        load_photo(product["image_url"], photo)
        product["image"] = photo.name
        products[product["product_id"]] = product
    case = {
        "scenario_id": manifest["scenario"]["id"],
        "outfits": [{"items": [products[item_id] for item_id in outfit]} for outfit in manifest["outfits"]],
    }
    snapshot = {"snapshot_id": manifest["snapshot_id"], "cases": [case]}
    pack = prepare_cases([manifest["scenario"]], snapshot, directory, seed=42)
    pack["purpose"] = manifest["purpose"]
    with (directory / "pack.json").open("x", encoding="utf-8") as output:
        output.write(json.dumps(pack, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
