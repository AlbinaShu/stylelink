"""Revalidate saved GigaChat answers affected by the query-transfer rule offline."""
import argparse
import asyncio
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand
from reports import events


class RecordedPlan:
    def __init__(self, response, source_run, source_sha):
        self.response = response
        self.source_run = source_run
        self.source_sha = source_sha

    def generate_office_plan(self, generation, task, variant):
        from app.services.office import trace
        from app.services.office.plan import validate_plan

        raw = self.response["raw_content"]
        trace.record("gigachat", "response_replay", raw_content=raw, source_run=self.source_run,
                     source_log_sha256=self.source_sha, original_generation_id=self.response["generation_id"])
        return validate_plan(raw, task, raw_source="recorded_gigachat", diagnostic_constraint_transfer=True)


def replay(run):
    manifest = stand.read(run / "private/manifest.json")
    if not manifest["settings"].get("diagnostic_constraint_transfer"):
        raise ValueError("The run must enable advisory constraint-transfer checking")
    stand.configure(manifest)
    import requests

    attempts = []
    for entry in manifest["execution_order"]:
        trial = run / "private" / entry["scenario"] / entry["variant"]
        state = stand.read(trial / "state.json")
        if state["plans"]["status"] != "failed" or state["plans"].get("replayed_from"):
            continue
        previous = stand.read(trial / "plans_result.json")
        plan = (previous.get("contract") or {}).get("plan") or {}
        if not any(issue.startswith("CONSTRAINT_TRANSFER:") for issue in plan.get("issues", [])):
            continue
        responses = [e for e in events(trial, "plans") if e.get("stage") == "gigachat" and e["event"] == "response"]
        if len(responses) != 1 or not isinstance(responses[0].get("raw_content"), str):
            raise ValueError("Exactly one saved raw model response is required")
        source_sha = stand.sha(trial / "plans.jsonl")
        source_run = state["plans"]["reused_from"]
        original = trial / "original_plan"
        original.mkdir()
        for name in ("generation.json", "generation.sqlite", "plans.jsonl", "plans_result.json"):
            (trial / name).rename(original / name)
        planner = lambda: RecordedPlan(responses[0], source_run, source_sha)
        with patch.object(requests.sessions.Session, "send", side_effect=AssertionError("Network disabled for plan revalidation")):
            result = asyncio.run(stand.pipeline_stage(trial, entry["variant"], "plans", stand.NoCatalog(), planner=planner))
        state["plans"] = {"status": result["status"], "error_type": result["error_type"], "replayed_from": source_run,
                          "source_log_sha256": source_sha, "finished_at": stand.now()}
        stand.write(trial / "state.json", state)
        shutil.copyfile(trial / "generation.sqlite", trial / "generation_plan.sqlite")
        validation = (result.get("contract") or {}).get("plan") or {}
        attempts.append({**entry, "before": previous["status"], "after": result["status"],
                         "issues": validation.get("issues"), "diagnostics": validation.get("diagnostics")})
    stand.write(run / "technical_report/plan_diagnostic_replay.json", {"new_gigachat_calls": 0, "new_market_http": 0, "attempts": attempts})
    manifest["plan_revalidation"] = {"tool_sha256": stand.sha(Path(__file__)), "attempts": attempts}
    stand.write(run / "private/manifest.json", manifest)
    print(attempts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    replay(parser.parse_args().run.resolve())
