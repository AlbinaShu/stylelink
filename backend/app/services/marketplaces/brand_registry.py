import json
from pathlib import Path


def load_yandex_brand_allowlist(path: Path) -> dict[str, str]:
    """Read every verified Yandex mapping in the local registry."""
    registry = json.loads(path.read_text(encoding="utf-8"))
    if registry["schema_version"] != 1:
        raise ValueError("Unsupported brand registry schema")

    allowed_brands: dict[str, str] = {}
    for brand in registry["brands"]:
        market = brand["marketplaces"]["yandex_market"]
        if market is None:
            continue
        label = market["label"]
        brand_id = market["id"]
        if label in allowed_brands and allowed_brands[label] != brand_id:
            raise ValueError(f"Conflicting Yandex IDs for brand {label}")
        allowed_brands[label] = brand_id
    return allowed_brands
