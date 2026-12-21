"""Run an actual isolated Backend Market stage on the previously frozen O01 plans."""
import argparse
import asyncio
import math
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand


def initialize(run, source):
    old_manifest = stand.read(source / "private/manifest.json")
    stand.initialize(run)
    private = run / "private"
    manifest = stand.read(private / "manifest.json")
    manifest["model"] = old_manifest["model"]
    manifest["protocol"] = "actual Yandex Market O01 pair; reuse identical GigaChat plans; office-v0.1.3 common strict Backend"
    manifest["settings"]["http_budget"] = "no added ceiling; normal Backend search/page/retry limits; stop on access challenge"
    manifest["scope"] = {"scenario": "O01", "arms": ["A", "B"]}
    manifest["source_plans"] = {"run": source.name, "manifest_sha256": stand.sha(source / "private/manifest.json"), "trials": {}}
    for entry in manifest["execution_order"]:
        relative = Path(entry["scenario"]) / entry["variant"]
        trial, old = private / relative, source / "private" / relative
        assert stand.read(trial / "input.json") == stand.read(old / "input.json")
        assert stand.sha(trial / "system_prompt.txt") == stand.sha(old / "system_prompt.txt")
        old_state = stand.read(old / "state.json")
        state = stand.read(trial / "state.json")
        state["plans"] = {**old_state["plans"], "reused_from": source.name}
        if entry["scenario"] != "O01":
            state["market"] = {"status": "not_run", "reason": "scope_O01_pair"}
            state["outfits"] = {"status": "not_run", "reason": "scope_O01_pair"}
        stand.write(trial / "state.json", state)
        hashes = {}
        for name in ("generation.json", "generation.sqlite", "plans.jsonl", "plans_result.json"):
            path = old / name
            if path.exists():
                shutil.copyfile(path, trial / name)
                hashes[name] = stand.sha(path)
        manifest["source_plans"]["trials"][relative.as_posix()] = hashes
    stand.write(private / "manifest.json", manifest)


def run_market(run):
    import requests

    manifest = stand.read(run / "private/manifest.json")
    if manifest["hashes"] != stand.source_hashes():
        raise RuntimeError("Frozen application changed")
    stand.configure(manifest)
    budget = stand.MarketBudget(run, math.inf)
    for entry in manifest["execution_order"]:
        if entry["scenario"] != "O01":
            continue
        trial = run / "private/O01" / entry["variant"]
        state = stand.read(trial / "state.json")
        if state["market"]["status"] != "not_run":
            continue
        if budget.state["stop_reason"] or state["plans"]["status"] != "ready_for_next_stage":
            state["market"] = {"status": "not_run", "reason": budget.state["stop_reason"] or "plan_not_ready"}
            stand.write(trial / "state.json", state)
            continue
        budget.trial = trial
        state["market"] = {"status": "running", "started_at": stand.now(), "http_before": budget.state["http_count"]}
        stand.write(trial / "state.json", state)
        try:
            with patch.object(requests.sessions.Session, "send", budget.intercept(requests.sessions.Session.send)):
                outcome = asyncio.run(stand.pipeline_stage(trial, entry["variant"], "market", stand.LiveCatalog(trial)))
            state["market"] = {"status": outcome["status"], "error_type": outcome["error_type"], "finished_at": stand.now()}
        except Exception as error:
            state["market"] = {"status": "failed", "error_type": type(error).__name__, "finished_at": stand.now()}
        state["market"]["http_count_cumulative"] = budget.state["http_count"]
        state["market"]["stop_reason"] = budget.state["stop_reason"]
        stand.write(trial / "state.json", state)
        print("O01 attempt ended", state["market"]["status"], "cumulative HTTP", budget.state["http_count"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("init", "market"))
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--approve", action="store_true")
    args = parser.parse_args()
    if args.stage == "init":
        initialize(args.run.resolve(), args.source.resolve())
    elif args.approve:
        run_market(args.run.resolve())
    else:
        parser.error("Real Market stage requires explicit authorization")
