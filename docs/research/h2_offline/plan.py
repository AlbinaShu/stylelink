"""Validate the H2 plan and turn its first matching item into a search query."""

import argparse
import json
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError


Category = Literal["top", "bottom", "dress", "shoes", "outerwear", "accessory"]
Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Feature(StrictModel):
    attribute: Literal["audience", "color", "material", "cut", "length", "detail", "use"]
    values: list[Phrase] = Field(min_length=1, max_length=5)


class SearchItem(StrictModel):
    item_type: Phrase
    category: Category
    occasion: Phrase | None
    style: Phrase | None
    season: Phrase | None
    required_features: list[Feature] = Field(max_length=8)
    preferred_features: list[Feature] = Field(max_length=8)
    forbidden: list[Phrase] = Field(max_length=8)
    size: Phrase | None
    max_price_rub: int | None = Field(gt=0)


class SearchPlan(StrictModel):
    items: list[SearchItem] = Field(min_length=1, max_length=6)


def build_query(item: SearchItem) -> str:
    def unambiguous(features: list[Feature]) -> list[str]:
        return [feature.values[0] for feature in features if len(feature.values) == 1]

    phrases = [
        item.item_type,
        *unambiguous(item.required_features),
        *(value for value in (item.occasion, item.style, item.season) if value),
        *unambiguous(item.preferred_features),
    ]
    parts = {}
    for phrase in phrases:
        normalized = " ".join(phrase.split())
        parts.setdefault(normalized.casefold(), normalized)
    return " ".join(list(parts.values())[:8])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    subcommands.add_parser("schema", help="Print the JSON Schema")
    query = subcommands.add_parser("query", help="Validate a plan and print its selected query")
    query.add_argument("plan", type=Path)
    query.add_argument("category", choices=get_args(Category))
    args = parser.parse_args()

    if args.action == "schema":
        print(json.dumps(SearchPlan.model_json_schema(), ensure_ascii=False, indent=2))
        return

    try:
        plan = SearchPlan.model_validate_json(args.plan.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as error:
        parser.error(str(error))

    item = next((item for item in plan.items if item.category == args.category), None)
    result = {"category": args.category, "search_query": build_query(item) if item else None}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
