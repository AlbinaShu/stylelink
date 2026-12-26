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
    def __init__(self, response, source_run, source_sha, settings):
        self.response = response
        self.source_run = source_run
        self.source_sha = source_sha
        self.settings = settings

    def generate_office_plan(self, generation, task, variant):
        from app.services.office import trace
        from app.services.office.plan import validate_plan

        raw = self.response["raw_content"]
        trace.record("gigachat", "response_replay", raw_content=raw, source_run=self.source_run,
                     source_log_sha256=self.source_sha, original_generation_id=self.response["generation_id"])
        return validate_plan(raw, task, raw_source="recorded_gigachat",
                             diagnostic_constraint_transfer=self.settings.get("diagnostic_constraint_transfer", False),
                             clean_service_tokens=self.settings.get("clean_service_tokens", False),
                             open_query_types=self.settings.get("open_query_types", False),
                             optional_cotton_fraction=self.settings.get("optional_cotton_fraction", False),
                             localize_season=self.settings.get("localize_season", False), localize_style=self.settings.get("localize_style", False))


def archive_current_plan(trial):
    original=trial/"original_plan"
    archive=original
    if original.exists():
        history=trial/"plan_history"
        history.mkdir(exist_ok=True)
        archive=history/str(len(list(history.iterdir()))+1)
    archive.mkdir()
    for name in ("generation.json","generation.sqlite","generation_plan.sqlite","plans.jsonl","plans_result.json"):
        if (trial/name).exists():
            (trial/name).rename(archive/name)
    return archive


def replay(run):
    manifest = stand.read(run / "private/manifest.json")
    settings=manifest["settings"]
    if not any(settings.get(flag) for flag in ("diagnostic_constraint_transfer","clean_service_tokens","open_query_types")):
        raise ValueError("The run must enable experimental plan checking")
    stand.configure(manifest)
    import requests

    attempts = []
    for entry in manifest["execution_order"]:
        trial = run / "private" / entry["scenario"] / entry["variant"]
        state = stand.read(trial / "state.json")
        if state["plans"]["status"] != "failed":
            continue
        previous = stand.read(trial / "plans_result.json")
        plan = (previous.get("contract") or {}).get("plan") or {}
        issues=plan.get("issues", [])
        if not ((settings.get("diagnostic_constraint_transfer") and any(issue.startswith("CONSTRAINT_TRANSFER:") for issue in issues)) or
                (settings.get("clean_service_tokens") and "RAW_SERVICE_TOKEN" in issues) or
                (settings.get("open_query_types") and any(i in {"TYPE_CATEGORY_MISMATCH","QUERY_TYPE_NOT_AFFIRMED","DUPLICATE_TYPE"} for i in issues))):
            continue
        original = trial / "original_plan"
        source = original if original.exists() else trial
        responses = [e for e in events(source, "plans") if e.get("stage") == "gigachat" and e["event"] == "response"]
        if len(responses) != 1 or not isinstance(responses[0].get("raw_content"), str):
            raise ValueError("Exactly one saved raw model response is required")
        source_sha = stand.sha(source / "plans.jsonl")
        source_run = state["plans"].get("replayed_from") or state["plans"]["reused_from"]
        archive_current_plan(trial)
        planner = lambda: RecordedPlan(responses[0], source_run, source_sha, settings)
        with patch.object(requests.sessions.Session, "send", side_effect=AssertionError("Network disabled for plan revalidation")):
            result = asyncio.run(stand.pipeline_stage(trial, entry["variant"], "plans", stand.NoCatalog(), planner=planner))
        state["plans"] = {"status": result["status"], "error_type": result["error_type"], "replayed_from": source_run,
                          "source_log_sha256": source_sha, "finished_at": stand.now()}
        stand.write(trial / "state.json", state)
        shutil.copyfile(trial / "generation.sqlite", trial / "generation_plan.sqlite")
        validation = (result.get("contract") or {}).get("plan") or {}
        attempts.append({**entry, "before": previous["status"], "after": result["status"],
                         "issues": validation.get("issues"), "diagnostics": validation.get("diagnostics")})
    old_revalidation=manifest.get("plan_revalidation", {})
    all_attempts=old_revalidation.get("attempts", [])+attempts
    stand.write(run / "technical_report/plan_diagnostic_replay.json", {"new_gigachat_calls": 0, "new_market_http": 0, "attempts": all_attempts})
    manifest["plan_revalidation"] = {"tool_sha256": stand.sha(Path(__file__)), "attempts": all_attempts}
    stand.write(run / "private/manifest.json", manifest)
    print(attempts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    replay(parser.parse_args().run.resolve())
