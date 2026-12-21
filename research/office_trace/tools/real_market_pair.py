"""Run an actual isolated Backend Market stage on the previously frozen O01 plans."""
import argparse
import asyncio
import json
import math
import shutil
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand


def initialize(run, source, resume=None):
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
    if resume:
        prior = stand.read(resume / "private/manifest.json")
        prior_budget = stand.read(resume / "private/market_budget.json")
        if not prior_budget.get("stop_reason"):
            raise ValueError("Resume source has no recorded access stop")
        manifest["execution_order"] = prior["execution_order"]
        shutil.copyfile(resume / "private/blind_key.json", private / "blind_key.json")
        manifest["continuation"] = {"source_run": resume.name, "source_path": str(resume),
                                    "prior_http_count": prior_budget["http_count"] + (prior.get("continuation") or {}).get("prior_http_count", 0),
                                    "prior_stop_reason": prior_budget["stop_reason"],
                                    "mode": "replay prior successful responses, resume at interrupted request"}
    stand.write(private / "manifest.json", manifest)


def request_signature(method, url):
    parsed = urlsplit(url)
    return method, parsed.scheme, parsed.netloc, parsed.path, parse_qsl(parsed.query, keep_blank_values=True)


class PrefixReplay:
    """Re-enter the unchanged provider with saved successful HTML, then resume live."""

    def __init__(self, source_trial, destination):
        self.source_trial = source_trial
        self.destination = destination
        self.prefix = []
        self.index = 0
        self.expected_next = None
        log_path = source_trial / "market.jsonl"
        if not log_path.exists():
            return
        events = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
        requests = {event["http_attempt"]: event for event in events if event["event"] == "http_request"}
        blocked_attempts = {event["http_attempt"] for event in events if event["event"] == "http_error" and event.get("stop_reason")}
        for event in events:
            if event["event"] == "http_replay":
                self.prefix.append({**event, "source_file": source_trial / event["raw_file"]})
            elif event["event"] == "http_response" and event["status"] == 200 and event["http_attempt"] not in blocked_attempts:
                request = requests[event["http_attempt"]]
                self.prefix.append({"method": request["method"], "url": request["url"], "source_http_attempt": event["http_attempt"],
                                    "source_run": source_trial.parents[2].name, "sha256": event["sha256"], "source_file": source_trial / event["raw_file"]})
            elif event["event"] == "http_response" and (event["http_attempt"] in blocked_attempts or 300 <= event["status"] < 400 or event["status"] in (403, 429)):
                request = requests[event["http_attempt"]]
                self.expected_next = request_signature(request["method"], request["url"])
        if self.prefix and not self.expected_next:
            raise ValueError("Interrupted request not identified; live replay cannot be verified")

    def install(self, market):
        import requests
        from app.services.office import trace

        original = market._get_html

        async def get_html(url, params=None):
            if self.index < len(self.prefix):
                prepared = requests.Request("GET", url, params=params).prepare()
                row = self.prefix[self.index]
                if request_signature("GET", prepared.url) != request_signature(row["method"], row["url"]):
                    raise RuntimeError("Saved Market request sequence differs; no live fallback")
                source = row["source_file"]
                if stand.sha(source) != row["sha256"]:
                    raise ValueError("Saved Market HTML hash mismatch")
                path = self.destination / "raw_replay" / f"{self.index+1:06}.html"
                path.parent.mkdir(exist_ok=True)
                raw = source.read_bytes()
                path.write_bytes(raw)
                trace.record("market", "http_replay", method="GET", url=prepared.url, source_http_attempt=row["source_http_attempt"],
                             source_run=row["source_run"], sha256=row["sha256"], raw_file=path.relative_to(self.destination).as_posix(), status=200)
                self.index += 1
                return raw.decode("utf-8", errors="replace")
            if self.expected_next is not None:
                prepared = requests.Request("GET", url, params=params).prepare()
                if request_signature("GET", prepared.url) != self.expected_next:
                    raise RuntimeError("Next request differs from previous interruption")
                trace.record("market", "resume_interrupted_request", replayed_count=self.index, path=urlsplit(prepared.url).path)
                self.expected_next = None
            return await original(url, params)

        market._get_html = get_html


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
            catalog = stand.LiveCatalog(trial)
            replay = None
            if manifest.get("continuation"):
                source_trial = Path(manifest["continuation"]["source_path"]) / "private/O01" / entry["variant"]
                old_state = stand.read(source_trial / "state.json")
                if old_state["market"].get("stop_reason"):
                    replay = PrefixReplay(source_trial, trial)
                    for market in catalog.markets.values():
                        replay.install(market)
            with patch.object(requests.sessions.Session, "send", budget.intercept(requests.sessions.Session.send)):
                outcome = asyncio.run(stand.pipeline_stage(trial, entry["variant"], "market", catalog))
            state["market"] = {"status": outcome["status"], "error_type": outcome["error_type"], "finished_at": stand.now()}
            if replay:
                state["market"]["replayed_http_responses"] = replay.index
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
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--approve", action="store_true")
    args = parser.parse_args()
    if args.stage == "init":
        initialize(args.run.resolve(), args.source.resolve(), args.resume.resolve() if args.resume else None)
    elif args.approve:
        run_market(args.run.resolve())
    else:
        parser.error("Real Market stage requires explicit authorization")
