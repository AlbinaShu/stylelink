import argparse
import csv
import json
import tempfile
import unittest
from pathlib import Path

from evaluate import Assessment, evaluate
from pilot import ARCHIVE, HERE, assemble_assessment, mock_plans, prepare, run_pilot, select_queries, sha256, write_json


class PilotTest(unittest.TestCase):
    def test_all_ten_cases_from_prompts_to_a_blind_metrics_run(self):
        cases = json.loads((HERE / "pilot_cases.json").read_text(encoding="utf-8"))
        packet = prepare(cases)
        self.assertEqual(len(packet["scenarios"]), 10)
        for case, pair in zip(cases, packet["scenarios"], strict=True):
            self.assertIn(case["text"], pair["baseline"])
            self.assertIn(case["text"], pair["structured"])

        with tempfile.TemporaryDirectory() as working_dir:
            working_dir = Path(working_dir)
            requests = working_dir / "requests.json"
            run = working_dir / "run"
            write_json(requests, packet)
            run_pilot(argparse.Namespace(requests=requests, out=run, mock=True, recorded_search=None, catalog=ARCHIVE, seed=1920), cases)
            journal = json.loads((run / "private/journal.json").read_text(encoding="utf-8"))
            self.assertEqual(journal["manifest"]["plans_source"]["origin"], "hand_authored_mock")
            self.assertEqual(journal["manifest"]["live_calls"], 0)
            with (run / "blind_annotation.csv").open(encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                columns = reader.fieldnames
                rows = list(reader)
            self.assertEqual(len(rows), journal["manifest"]["annotation_rows"])
            self.assertGreater(len(rows), 0)
            self.assertFalse({"query", "rank", "arm", "product_id"}.intersection(columns))
            with self.assertRaises(ValueError):
                assemble_assessment(run, run / "blind_annotation.csv")

            labels = working_dir / "smoke_only_labels.csv"
            with labels.open("w", encoding="utf-8-sig", newline="") as target:
                writer = csv.DictWriter(target, fieldnames=columns)
                writer.writeheader()
                # Arbitrary non-judgment scores exercise the conversion and metric calculations.
                writer.writerows(row | {"relevance": index % 3} for index, row in enumerate(rows))
            metrics = evaluate(Assessment.model_validate(assemble_assessment(run, labels)))
            self.assertEqual(metrics["scenario_count"], 10)
            for arm in ("baseline", "structured"):
                self.assertGreaterEqual(metrics["means"][arm]["ndcg@5"], 0)
                self.assertLessEqual(metrics["means"][arm]["ndcg@5"], 1)

    def test_recorded_search_checks_exact_queries_and_preserves_provider_order(self):
        cases = json.loads((HERE / "pilot_cases.json").read_text(encoding="utf-8"))[:1]
        case = cases[0]
        pair = mock_plans(cases)[0]
        queries = select_queries(pair, case["category"])
        with tempfile.TemporaryDirectory() as working_dir:
            path = Path(working_dir)
            requests, responses, captures, run = [path / name for name in ("requests.json", "responses.json", "captures.json", "run")]
            write_json(requests, prepare(cases))
            write_json(responses, {"model": "offline-test", "request_sha256": sha256(requests.read_bytes()), "scenarios": [pair.model_dump()]})
            card = {"product_id": "fixture", "available": True, "sizes": [case["size"]], "title": "Жакет", "subject": "Пиджаки"}
            capture = {
                "provider": "offline-fixture", "snapshot_id": "test-1", "region": "test-region", "sorting": "catalog-order",
                "recorded_at": "2026-12-07T10:00:00Z", "scenarios": [{
                    "scenario_id": case["scenario_id"],
                    "baseline": {"query": queries["baseline"], "products": [card | {"product_id": "p2"}, card | {"product_id": "p1"}]},
                    "structured": {"query": "wrong string", "products": [card]},
                }],
            }
            write_json(captures, capture)
            args = argparse.Namespace(requests=requests, out=run, mock=False, responses=responses, recorded_search=captures, seed=1920)
            with self.assertRaises(ValueError):
                run_pilot(args, cases)
            self.assertFalse(run.exists())
            capture["scenarios"][0]["structured"]["query"] = queries["structured"]
            write_json(captures, capture)
            run_pilot(args, cases)
            journal = json.loads((run / "private/journal.json").read_text(encoding="utf-8"))
            self.assertEqual(journal["scenarios"][0]["retrieval"]["baseline"]["top_five"], [["p2", None], ["p1", None]])


if __name__ == "__main__":
    unittest.main()
