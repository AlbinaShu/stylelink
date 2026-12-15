import json
import unittest

from constraint_replay import ConstraintCase, guard_query, replay
from pilot import HERE, RecordedPlans, prepare
from run_local_plan_probe import ProbeCase, inspect_plan, summarize


class ConstraintReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plans = RecordedPlans.model_validate_json(
            (HERE / "gigachat2_capture_b_v2_2026-12-08/plans.json").read_text(encoding="utf-8")
        )
        cls.cases = [
            ConstraintCase.model_validate(case)
            for case in json.loads((HERE / "constraint_cases.json").read_text(encoding="utf-8"))
        ]
        cls.rows = {row["scenario_id"]: row for row in replay(cls.plans, cls.cases)["scenarios"]}

    def test_polarity_reversal_and_misplaced_negation(self):
        dress = self.rows["DEMO-02"]
        self.assertIn(" белое ", dress["original_query"])
        self.assertEqual(dress["forbidden"][0]["positive_conflicts"], ["белое"])
        self.assertFalse(dress["forbidden"][0]["recorded"])
        self.assertEqual(dress["guarded"]["query"], "платье ниже колена летняя свадьба лето")
        self.assertEqual(dress["guarded"]["confirmed_forbidden"], ["белый цвет", "открытая спина"])

        sneakers = self.rows["DEMO-04"]
        self.assertEqual(sneakers["forbidden"][0]["misplaced_negations"], ["не на платформе"])
        self.assertNotIn("платформе", sneakers["guarded"]["query"])

    def test_soft_and_required_or_are_not_sent_as_joint_terms(self):
        cardigan = self.rows["DEMO-10"]
        self.assertIn("серый тёмно-зелёный", cardigan["original_query"])
        self.assertEqual(cardigan["guarded"]["query"], "кардиган мужской с пуговицами")
        self.assertEqual(cardigan["guarded"]["confirmed_alternatives"], [{
            "attribute": "color", "tier": "preferred", "values": ["серый", "тёмно-зелёный"],
        }])
        boots = self.rows["DEMO-09"]
        self.assertEqual(boots["alternatives"][0]["matching_tiers"], ["preferred"])
        self.assertFalse(boots["alternatives"][0]["correct"])
        self.assertEqual(boots["guarded"]["confirmed_alternatives"][0]["tier"], "required")

    def test_guard_does_not_send_conflicting_product_type(self):
        item = self.plans.scenarios[1].structured.items[0].model_copy(update={"item_type": "белое платье"})
        result = guard_query(item, self.cases[1])
        self.assertIsNone(result["query"])
        self.assertEqual(result["removed_phrases"], ["белое платье"])

    def test_replay_preserves_archived_observations(self):
        forbidden = [entry for row in self.rows.values() for entry in row["forbidden"]]
        alternatives = [entry for row in self.rows.values() for entry in row["alternatives"]]
        self.assertEqual((len(forbidden), sum(entry["recorded"] for entry in forbidden)), (9, 3))
        self.assertEqual((len(alternatives), sum(entry["correct"] for entry in alternatives)), (4, 0))
        self.assertEqual(self.plans.scenarios[1].structured.items[0].required_features[1].values, ["белое"])

    def test_prompt_v3_changes_only_structured_prompt(self):
        scenarios = json.loads((HERE / "pilot_cases.json").read_text(encoding="utf-8"))
        v2 = prepare(scenarios, HERE / "prompt_v2.txt")
        v3 = prepare(scenarios, HERE / "prompt_v3.txt")
        self.assertEqual(v2["schemas"], v3["schemas"])
        self.assertEqual(v2["baseline_source_sha256"], v3["baseline_source_sha256"])
        self.assertNotEqual(v2["structured_template_sha256"], v3["structured_template_sha256"])
        for old, new in zip(v2["scenarios"], v3["scenarios"], strict=True):
            self.assertEqual(old["scenario_id"], new["scenario_id"])
            self.assertEqual(old["baseline"], new["baseline"])
            self.assertIn("Запрещённые и отрицательные признаки", new["structured"])

    def test_local_probe_counts_schema_failures_in_semantic_denominators(self):
        source = json.loads((HERE / "local_probe_cases.json").read_text(encoding="utf-8"))
        case = ProbeCase.model_validate(source[0])
        broken = '{"items": [{"category": "bottom"}]}'
        raw = json.dumps({
            "items": [{
                "item_type": "миди-юбка", "category": "bottom",
                "occasion": None, "style": None, "season": None, "preferred_features": [],
                "required_features": [{"attribute": "color", "values": ["чёрный", "бордовый"]}],
                "forbidden": ["разрез спереди"], "size": "48", "max_price_rub": 5000,
            }],
        }, ensure_ascii=False)
        result = summarize([{
            "expected_prohibitions": 1, "expected_or_groups": 1,
            "plans": {
                "v2": inspect_plan(broken, case) | {"raw": broken},
                "v3": inspect_plan(f"```json\n{raw}\n```", case) | {"raw": f"```json\n{raw}\n```"},
            },
        }])
        self.assertEqual(result["v2"]["json_objects"], 1)
        self.assertEqual(result["v2"]["valid_schema"], 0)
        self.assertEqual(result["v2"]["expected_prohibitions"], 1)
        self.assertEqual(result["v2"]["expected_or_groups"], 1)
        self.assertEqual(result["v2"]["forbidden_without_positive_conflict"], 0)
        self.assertEqual(result["v3"]["valid_schema"], 1)
        self.assertEqual(result["v3"]["forbidden_without_positive_conflict"], 1)
        self.assertEqual(result["v3"]["or_correct"], 1)


if __name__ == "__main__":
    unittest.main()
