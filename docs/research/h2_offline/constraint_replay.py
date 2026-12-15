"""Replay narrow H2 constraint checks on recorded structured search plans."""

import argparse
import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from pilot import HERE, RecordedPlans
from plan import Category, Feature, Phrase, SearchItem, StrictModel, build_query


NEGATIVE_PREFIX = re.compile(r"^\s*(?:не|без|безо)\s+", re.IGNORECASE)
WORD = re.compile(r"[а-яa-z0-9]+")


class Alternative(Feature):
    values: list[Phrase] = Field(min_length=2, max_length=5)
    tier: Literal["required", "preferred"]


Aliases = Annotated[list[Phrase], Field(min_length=1)]


class ConstraintCase(StrictModel):
    scenario_id: Phrase
    category: Category
    forbidden: list[Aliases]
    alternatives: list[Alternative] = Field(default_factory=list)


def tokens(text: str) -> tuple[str, ...]:
    return tuple(WORD.findall(text.casefold().replace("ё", "е")))


def contains_phrase(text: str, phrase: str) -> bool:
    words = tokens(text)
    target = tokens(phrase)
    return bool(target) and any(
        words[index:index + len(target)] == target for index in range(len(words) - len(target) + 1)
    )


def mentions(text: str, alternatives: list[str]) -> bool:
    return any(contains_phrase(text, phrase) for phrase in alternatives)


def diagnose(item: SearchItem, case: ConstraintCase) -> dict:
    by_tier = {"required": item.required_features, "preferred": item.preferred_features}
    positive_values = [
        item.item_type,
        *(value for value in (item.occasion, item.style, item.season) if value),
        *(value for features in by_tier.values() for feature in features for value in feature.values),
    ]
    forbidden = []
    for aliases in case.forbidden:
        forbidden.append({
            "expected": aliases[0],
            "recorded": any(mentions(value, aliases) for value in item.forbidden),
            "positive_conflicts": [
                value for value in positive_values
                if not NEGATIVE_PREFIX.match(value) and mentions(value, aliases)
            ],
            "misplaced_negations": [
                value for value in positive_values
                if NEGATIVE_PREFIX.match(value) and mentions(value, aliases)
            ],
        })
    alternatives = []
    for expected in case.alternatives:
        group = {tokens(value) for value in expected.values}
        tiers = [
            tier for tier, features in by_tier.items()
            if any(
                feature.attribute == expected.attribute and {tokens(value) for value in feature.values} == group
                for feature in features
            )
        ]
        alternatives.append({
            "attribute": expected.attribute, "expected_values": expected.values, "expected_tier": expected.tier,
            "matching_tiers": tiers, "correct": expected.tier in tiers,
            "observed": {
                tier: [feature.values for feature in features if feature.attribute == expected.attribute]
                for tier, features in by_tier.items()
            },
        })
    return {"forbidden": forbidden, "alternatives": alternatives}


def guard_query(item: SearchItem, case: ConstraintCase) -> dict:
    """Keep independently verified restrictions separate from positive search terms."""
    excluded = [*case.forbidden, *(alternative.values for alternative in case.alternatives)]
    removed = []

    def keep(value: str) -> bool:
        if NEGATIVE_PREFIX.match(value) or any(mentions(value, aliases) for aliases in excluded):
            removed.append(value)
            return False
        return True

    def guard_features(features: list[Feature]) -> list[Feature]:
        result = []
        for feature in features:
            values = [value for value in feature.values if keep(value)]
            if values and (len(feature.values) == 1 or len(values) > 1):
                result.append(feature.model_copy(update={"values": values}))
        return result

    query = None
    if keep(item.item_type):
        context = {}
        for field in ("occasion", "style", "season"):
            value = getattr(item, field)
            context[field] = value if value and keep(value) else None
        guarded = item.model_copy(update={
            "required_features": guard_features(item.required_features),
            "preferred_features": guard_features(item.preferred_features),
            **context,
        })
        query = build_query(guarded)
    return {
        "query": query, "removed_phrases": list(dict.fromkeys(removed)),
        "confirmed_forbidden": [aliases[0] for aliases in case.forbidden],
        "confirmed_alternatives": [alternative.model_dump() for alternative in case.alternatives],
    }


def replay(plans: RecordedPlans, cases: list[ConstraintCase]) -> dict:
    index = {pair.scenario_id: pair.structured for pair in plans.scenarios}
    if len(index) != len(plans.scenarios) or len({case.scenario_id for case in cases}) != len(cases):
        raise ValueError("Expected distinct scenario IDs.")
    results = []
    for case in cases:
        plan = index[case.scenario_id]
        item = next((item for item in plan.items if item.category == case.category), None)
        if item is None:
            results.append({"scenario_id": case.scenario_id, "status": "missing_category"})
            continue
        results.append({
            "scenario_id": case.scenario_id, "status": "checked", "original_query": build_query(item),
            **diagnose(item, case), "guarded": guard_query(item, case),
        })
    return {"model": plans.model, "request_sha256": plans.request_sha256, "scenarios": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plans", type=Path, default=HERE / "gigachat2_capture_b_v2_2026-12-08/plans.json")
    parser.add_argument("--cases", type=Path, default=HERE / "constraint_cases.json")
    args = parser.parse_args()
    plans = RecordedPlans.model_validate_json(args.plans.read_text(encoding="utf-8"))
    cases = [ConstraintCase.model_validate(case) for case in json.loads(args.cases.read_text(encoding="utf-8"))]
    print(json.dumps(replay(plans, cases), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
