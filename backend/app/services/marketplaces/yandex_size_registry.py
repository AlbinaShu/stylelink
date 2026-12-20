import json
import re
from pathlib import Path

from app.services.size_recommendation_service import SizeRecommendationService


def load_yandex_size_registry(path: Path) -> dict[str, dict[str, str]]:
    """Load observed size IDs, preserving the explicit RU and EU sizing systems."""
    registry = json.loads(path.read_text(encoding="utf-8"))
    if registry.get("schema_version") != 1:
        raise ValueError("Unsupported Yandex size registry schema")

    result = {}
    for group, filter_id, unit in (
        ("clothing", "73979747", "RU"),
        ("shoes", "73979751", "EU"),
    ):
        definition = registry["filters"][group]
        if definition["filter_id"] != filter_id or definition["unit"] != unit:
            raise ValueError(f"Invalid Yandex size filter for {group}")
        values = definition["values"]
        if not values or len(set(values.values())) != len(values):
            raise ValueError(f"Empty or conflicting Yandex size IDs for {group}")
        result[group] = {}
        for size, value_id in values.items():
            if not re.fullmatch(r"\d{2}(?:\.\d+)?", size) or not re.fullmatch(r"[1-9][0-9]*", value_id):
                raise ValueError(f"Invalid Yandex size mapping for {group}")
            result[group][size] = f"{filter_id}:{value_id}"
    return result


def build_yandex_size_filter(
    registry: dict[str, dict[str, str]],
    category: str | None,
    target_size: str | None,
) -> str | None:
    if category == "shoes":
        group = "shoes"
    elif category in {"top", "bottom", "dress", "outerwear"}:
        group = "clothing"
    else:
        return None
    values = registry[group]
    selected = [values[size] for size in SizeRecommendationService.search_sizes(target_size, category) if size in values]
    if not selected:
        return None
    filter_id = selected[0].split(":", 1)[0]
    return f"{filter_id}:" + ",".join(value.split(":", 1)[1] for value in selected)
