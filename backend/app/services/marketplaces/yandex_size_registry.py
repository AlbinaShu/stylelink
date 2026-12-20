import json
import re
from pathlib import Path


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
