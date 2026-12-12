"""Score paired, manually graded H2 results without accessing the marketplace."""

import argparse
import json
from math import log2
from pathlib import Path
from statistics import mean
from typing import Annotated

from pydantic import Field, StringConstraints, ValidationError

from plan import StrictModel


K = 5
CardId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Card(StrictModel):
    product_id: CardId
    variant_id: CardId | None = None

    @property
    def key(self) -> tuple[str, str | None]:
        return self.product_id, self.variant_id


class AssessedCard(Card):
    relevance: int = Field(ge=0, le=2)


class Scenario(StrictModel):
    scenario_id: CardId
    baseline: list[Card]
    structured: list[Card]
    labels: list[AssessedCard]


class Assessment(StrictModel):
    scenarios: list[Scenario] = Field(min_length=1)


def top_five(cards: list[Card]) -> list[Card]:
    unique = {}
    for card in cards:
        unique.setdefault(card.product_id, card)
        if len(unique) == K:
            break
    return list(unique.values())


def dcg(grades: list[int]) -> float:
    return sum((2**grade - 1) / log2(rank + 1) for rank, grade in enumerate(grades, start=1))


def score_scenario(scenario: Scenario) -> dict:
    baseline = top_five(scenario.baseline)
    structured = top_five(scenario.structured)
    pool = {card.key for card in baseline + structured}
    labels = {card.key: card.relevance for card in scenario.labels}
    if len(labels) != len(scenario.labels):
        raise ValueError(f"{scenario.scenario_id}: повторная оценка карточки или варианта")
    if pool != labels.keys():
        missing = sorted(repr(key) for key in pool.difference(labels))
        extra = sorted(repr(key) for key in labels.keys() - pool)
        raise ValueError(f"{scenario.scenario_id}: метки должны покрывать ровно объединение двух top-5. Нет: {missing}. Лишние: {extra}.")

    best_grade_by_product = {}
    for (product_id, _variant_id), grade in labels.items():
        best_grade_by_product[product_id] = max(best_grade_by_product.get(product_id, 0), grade)
    ideal = dcg(sorted(best_grade_by_product.values(), reverse=True)[:K])

    def score(cards: list[Card]) -> dict:
        grades = [labels[card.key] for card in cards]
        return {
            "ndcg@5": dcg(grades) / ideal if ideal else 0.0,
            "precision@5": grades.count(2) / K,
            "success@5": int(2 in grades),
            "empty_slots": K - len(cards),
        }

    baseline_scores = score(baseline)
    structured_scores = score(structured)
    return {
        "scenario_id": scenario.scenario_id,
        "idcg@5": ideal,
        "baseline": baseline_scores,
        "structured": structured_scores,
        "delta_ndcg@5": structured_scores["ndcg@5"] - baseline_scores["ndcg@5"],
    }


def evaluate(assessment: Assessment) -> dict:
    ids = {scenario.scenario_id for scenario in assessment.scenarios}
    if len(ids) != len(assessment.scenarios):
        raise ValueError("Повторяющийся scenario_id")
    results = [score_scenario(scenario) for scenario in assessment.scenarios]
    return {
        "scenario_count": len(results),
        "zero_ideal_count": sum(result["idcg@5"] == 0 for result in results),
        "means": {
            arm: {metric: mean(result[arm][metric] for result in results) for metric in results[0][arm]}
            for arm in ("baseline", "structured")
        },
        "mean_delta_ndcg@5": mean(result["delta_ndcg@5"] for result in results),
        "scenarios": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assessment", type=Path)
    args = parser.parse_args()
    try:
        assessment = Assessment.model_validate_json(args.assessment.read_text(encoding="utf-8"))
        result = evaluate(assessment)
    except (OSError, ValidationError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
