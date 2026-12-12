import unittest
from math import log2
from pathlib import Path

from pydantic import ValidationError

from evaluate import Assessment, Scenario, evaluate, score_scenario
from plan import SearchPlan, build_query


HERE = Path(__file__).parent


class SearchPlanTest(unittest.TestCase):
    def setUp(self):
        self.plan = SearchPlan.model_validate_json((HERE / "example_plan.json").read_text(encoding="utf-8"))

    def test_examples_are_validated_and_search_string_omits_filters_and_prohibitions(self):
        self.assertEqual(build_query(self.plan.items[0]), "кроссовки женские плоская подошва долгая ходьба светлые")
        self.assertEqual(self.plan.items[0].size, "EU 39")
        self.assertEqual(self.plan.items[0].max_price_rub, 6500)
        self.assertEqual(self.plan.items[0].forbidden, ["платформа"])

    def test_or_options_are_not_concatenated_as_joint_query_terms(self):
        self.plan.items[0].preferred_features[0].values = ["серые", "синие"]
        self.assertEqual(build_query(self.plan.items[0]), "кроссовки женские плоская подошва долгая ходьба")

    def test_schema_rejects_an_extra_field_invalid_category_and_coercion(self):
        for field, value in (("search_query", "неожиданное поле"), ("category", "typo"), ("max_price_rub", "6500")):
            data = self.plan.model_dump()
            data["items"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValidationError):
                SearchPlan.model_validate(data)


class RankingTest(unittest.TestCase):
    def setUp(self):
        self.assessment = Assessment.model_validate_json((HERE / "example_rankings.json").read_text(encoding="utf-8"))

    def test_shared_idcg_duplicate_cards_and_empty_positions(self):
        results = evaluate(self.assessment)
        first = results["scenarios"][0]
        ideal = 3 + 3 / log2(3) + 1 / 2
        self.assertAlmostEqual(first["idcg@5"], ideal)
        self.assertAlmostEqual(first["baseline"]["ndcg@5"], (1 + 3 / log2(3)) / ideal)
        self.assertAlmostEqual(first["structured"]["ndcg@5"], (3 + 3 / log2(3)) / ideal)
        self.assertEqual(first["baseline"]["precision@5"], 0.2)
        self.assertEqual(first["structured"]["precision@5"], 0.4)
        self.assertEqual(first["baseline"]["empty_slots"], 2)
        self.assertEqual(first["structured"]["empty_slots"], 2)
        self.assertEqual(results["means"]["structured"]["success@5"], 0.5)
        self.assertEqual(results["scenarios"][1]["structured"]["ndcg@5"], 0.0)
        self.assertEqual(results["zero_ideal_count"], 1)

    def test_missing_and_duplicate_labels_fail(self):
        scenario = self.assessment.scenarios[0]
        missing = scenario.model_copy(update={"labels": scenario.labels[:-1]})
        duplicate = scenario.model_copy(update={"labels": scenario.labels + scenario.labels[:1]})
        for bad in (missing, duplicate):
            with self.assertRaises(ValueError):
                score_scenario(bad)

    def test_variants_can_have_different_relevance_across_arms(self):
        scenario = Scenario.model_validate({
            "scenario_id": "variants",
            "baseline": [{"product_id": "p", "variant_id": "red"}],
            "structured": [{"product_id": "p", "variant_id": "navy"}],
            "labels": [
                {"product_id": "p", "variant_id": "red", "relevance": 1},
                {"product_id": "p", "variant_id": "navy", "relevance": 2},
            ],
        })
        results = score_scenario(scenario)
        self.assertEqual(results["baseline"]["success@5"], 0)
        self.assertAlmostEqual(results["baseline"]["ndcg@5"], 1 / 3)
        self.assertEqual(results["structured"]["ndcg@5"], 1.0)


if __name__ == "__main__":
    unittest.main()
