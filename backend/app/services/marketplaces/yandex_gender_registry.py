"""Observed Market gender filters and independently verified SKU attributes."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.marketplaces.providers import ProviderError


@dataclass(frozen=True)
class GenderTarget:
    line: str | None
    source: str


@dataclass(frozen=True)
class YandexGenderRegistry:
    version: str
    filter_id: str
    values: dict[str, str]
    categories: frozenset[str]
    neutral_categories: dict[str, str]
    sources: tuple[str, ...]

    def filter_for(self, category: str | None, target: str | None) -> str | None:
        if category in self.neutral_categories:
            return None
        if category not in self.categories:
            raise ProviderError("yandex_gender_mapping_unavailable")
        if target not in self.values:
            raise ProviderError("yandex_gender_target_unknown")
        lines = (target,) if target == "unisex" else (target, "unisex")
        return f"{self.filter_id}:" + ",".join(self.values[line] for line in lines)


def load_yandex_gender_registry(path: Path) -> YandexGenderRegistry:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        values = data["values"]
        categories = frozenset(data["categories"])
        neutral = data["neutral_categories"]
        sources = tuple(data["sources"])
        if (
            data["schema_version"] != 1
            or data["filter_id"] != "14805991"
            or values != {"female": "14805993", "male": "14805992", "unisex": "14805994"}
            or not data["mapping_version"]
            or not isinstance(data["categories"], list)
            or not categories
            or not categories.issubset({"top", "bottom", "dress", "outerwear", "shoes", "accessory"})
            or not isinstance(neutral, dict)
            or categories.intersection(neutral)
            or any(not isinstance(reason, str) or not reason.strip() for reason in neutral.values())
            or not sources
            or not isinstance(data["sources"], list)
            or any(not isinstance(source, str) or not source.strip() for source in sources)
        ):
            raise ValueError("Invalid observed gender mapping")
        return YandexGenderRegistry(data["mapping_version"], data["filter_id"], values, categories, neutral, sources)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ProviderError("yandex_gender_mapping_unavailable") from exc


_LINE_PATTERNS = {
    "female": r"\b(?:женск\w*|для\s+женщин\w*|women(?:'s)?|female)\b",
    "male": r"\b(?:мужск\w*|для\s+мужчин\w*|men(?:'s)?|male)\b",
    "unisex": r"\b(?:унисекс|unisex)\b",
}
_OTHER_WEARER = re.compile(r"\bдля\s+(?:мужа|жены|сына|дочери|девочки|мальчика|реб[её]нка|мамы|папы|подруги|друга)\b", re.I)
_WHOLE_LINE = re.compile(
    r"\b(?:(?:женск\w*|мужск\w*|унисекс|unisex)\s+(?:образ\w*|комплект\w*|гардероб\w*|одежд\w*)"
    r"|(?:образ\w*|комплект\w*|гардероб\w*|одежд\w*)\s+(?:унисекс|unisex))\b", re.I
)


def mentioned_product_lines(text: str) -> set[str]:
    return {line for line, pattern in _LINE_PATTERNS.items() if re.search(pattern, text, re.I)}


def resolve_gender_target(profile_gender: str | None, user_prompt: str | None) -> GenderTarget:
    """Use existing profile/request only. Ambiguous different-wearer requests need clarification."""
    text = (user_prompt or "").casefold()
    profile = profile_gender if profile_gender in {"female", "male"} else None
    explicit = mentioned_product_lines(text)
    if _OTHER_WEARER.search(text) or len(explicit) > 1:
        raise ProviderError("yandex_gender_target_conflict")
    if explicit:
        line = next(iter(explicit))
        # Without a verified scope/other wearer, an opposing product line is unresolved.
        # Negated descriptions also cannot establish the intended line.
        if re.search(r"\b(?:не|без)\s+(?:женск\w*|мужск\w*|унисекс)\b", text):
            raise ProviderError("yandex_gender_target_conflict")
        # Do not project an item-specific exception onto every role of the outfit.
        whole_line = bool(_WHOLE_LINE.search(text)) or text.strip() in {"унисекс", "unisex"}
        if line == "unisex" and not whole_line:
            raise ProviderError("yandex_gender_target_conflict")
        if profile and line not in {profile, "unisex"}:
            if whole_line and re.search(r"\b(?:для\s+себя|себе)\b", text):
                return GenderTarget(line, "explicit_user_request_for_self")
            raise ProviderError("yandex_gender_target_conflict")
        return GenderTarget(line, "explicit_user_request")
    return GenderTarget(profile, "profile" if profile else "unknown")


def gender_filter_snapshots(document: str, filter_id: str) -> list[dict[str, list[str]]]:
    """Read selected values from Market's real filter snapshot, not request URL echoes."""
    snapshots = []
    pattern = re.compile(r'\{\s*"id"\s*:\s*"' + re.escape(filter_id) + r'"')
    decoder = json.JSONDecoder()
    for match in pattern.finditer(document):
        try:
            obj, _ = decoder.raw_decode(document, match.start())
        except ValueError:
            continue
        values = obj.get("Values")
        if obj.get("name") == "Пол" and isinstance(values, list):
            available = [str(v["id"]) for v in values if isinstance(v, dict) and "id" in v]
            selected = [str(v["id"]) for v in values if isinstance(v, dict) and v.get("isChecked") is True and "id" in v]
            snapshot = {"available": available, "checked": selected}
            if snapshot not in snapshots:
                snapshots.append(snapshot)
    return snapshots


_GENDER_LABELS = {
    "женский": "female", "женщины": "female", "для женщин": "female",
    "мужской": "male", "мужчины": "male", "для мужчин": "male",
    "унисекс": "unisex",
    "для девочек": "children", "девочки": "children", "для мальчиков": "children",
    "мальчики": "children", "детский": "children", "для детей": "children",
}


def card_gender_evidence(document: str, sku: int | str | None) -> dict[str, Any]:
    """Read only the observed main card specs widget with matching Market article."""
    evidence: list[dict[str, str]] = []
    decoder = json.JSONDecoder()
    for match in re.finditer(r'"@card/AboutFullSpecsListV2"\s*:\s*\{', document):
        try:
            widgets, _ = decoder.raw_decode(document, document.index("{", match.start()))
        except ValueError:
            continue
        for widget in widgets.values():
            if not isinstance(widget, dict):
                continue
            sections = widget.get("specs")
            if not isinstance(sections, list):
                continue
            for section in sections:
                if not isinstance(section, dict):
                    continue
                specs = section.get("specs", {})
                if not isinstance(specs, dict):
                    continue
                for display in ("compact", "full"):
                    block = specs.get(display)
                    if not isinstance(block, dict) or not isinstance(block.get("groups"), list):
                        continue
                    attributes = [attr for group in block["groups"]
                                  if isinstance(group, dict) and isinstance(group.get("specs"), list)
                                  for attr in group["specs"] if isinstance(attr, dict)]
                    article_ids = {str(attr.get("value")) for attr in attributes if attr.get("name") == "Артикул Маркета"}
                    if sku is None or article_ids != {str(sku)}:
                        continue
                    for attr in attributes:
                        if attr.get("name") == "Пол" and isinstance(attr.get("value"), str):
                            row = {"source": "@card/AboutFullSpecsListV2", "display": display, "sku": str(sku), "value": attr["value"]}
                            if row not in evidence:
                                evidence.append(row)
    lines = {_GENDER_LABELS.get(row["value"].strip().casefold()) for row in evidence}
    line = next(iter(lines)) if len(lines) == 1 else None
    return {"line": line, "evidence": evidence, "reason": "matched_sku_attribute" if line else "missing_or_conflicting_sku_attribute"}


def evaluate_gender_evidence(evidence: dict[str, Any], target: str) -> str:
    if not evidence["line"]:
        return "UNVERIFIED"
    return "PASS" if evidence["line"] in {target, "unisex"} else "REJECTED"
