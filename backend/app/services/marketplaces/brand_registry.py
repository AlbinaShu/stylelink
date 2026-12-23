import json
from dataclasses import dataclass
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


@dataclass(frozen=True)
class ContextBrandPools:
    context: str
    version: str
    by_category: dict[str, dict[str, str]]

    @property
    def all_brands(self) -> dict[str, str]:
        return {label: ident for pool in self.by_category.values() for label, ident in pool.items()}


def load_context_brand_pools(path: Path, *, occasion: str | None, style: str | None) -> ContextBrandPools | None:
    """Use structured questionnaire values and the versioned candidate registry."""
    occasion = (occasion or "").strip().casefold()
    style = (style or "").strip().casefold().replace("-", "_").replace(" ", "_")
    if occasion == "office":
        context = "office"
    elif style in {"sport", "sports", "sporty", "sport_casual", "sporty_casual", "спортивный", "спортивный_кэжуал"} or occasion in {"sport", "fitness", "training"}:
        context = "sporty_casual"
    else:
        return None

    registry = json.loads(path.read_text(encoding="utf-8"))
    if registry["schema_version"] != 1 or not registry.get("context_policy_version"):
        raise ValueError("Contextual brand policy requires a versioned catalog registry")
    # Reuse the validated exact Yandex labels and IDs; unverified candidates
    # never enter a search filter.
    verified = load_yandex_brand_allowlist(path)
    pools = {"apparel": {}, "shoes": {}, "accessory": {}}
    for brand in registry["brands"]:
        market = brand["marketplaces"]["yandex_market"]
        if market is None:
            continue
        if context == "office" and brand.get("office_candidate") is not True:
            continue
        for scope in brand.get("catalog_scopes", []):
            if scope not in pools:
                raise ValueError(f"Unsupported brand catalog scope: {scope}")
            pools[scope][market["label"]] = verified[market["label"]]

    categories = {role: pools["apparel"] for role in ("top", "bottom", "dress", "outerwear")}
    categories.update(shoes=pools["shoes"], accessory=pools["accessory"])
    if any(not pool for pool in categories.values()):
        raise ValueError("Contextual brand policy has an empty category pool")
    return ContextBrandPools(context, registry["context_policy_version"], categories)
