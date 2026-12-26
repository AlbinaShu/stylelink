"""Run an actual isolated Backend Market stage on the previously frozen O01 plans."""
import argparse
import asyncio
import json
import math
import shutil
import sys
import time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand


def pairwise_tool_hashes():
    return {name: stand.sha(Path(__file__).resolve().parent / name) for name in ("real_market_pair.py", "publish_pairs.py", "blind_criteria.py")}


def interrupted_trial(source_run, relative, allow_unknown_unit_contents):
    """Find the latest interrupted response sequence for this individual arm."""
    visited = set()
    while source_run is not None:
        source_run = source_run.resolve()
        if source_run in visited:
            raise ValueError("Cyclic Market continuation provenance")
        visited.add(source_run)
        manifest = stand.read(source_run / "private/manifest.json")
        if manifest["settings"].get("allow_unknown_unit_contents", False) != allow_unknown_unit_contents:
            return None
        trial = source_run / "private" / relative
        state = stand.read(trial / "state.json")["market"]
        if state.get("stop_reason") and (trial / "market.jsonl").is_file():
            return trial
        continuation = manifest.get("continuation") or {}
        parent = continuation.get("source_path")
        source_run = Path(parent) if parent else None
    return None


def initialize(run, source, resume=None, scenarios=None, interval_seconds=None, scenario_pause_seconds=0, allow_unknown_unit_contents=False, legacy_budget=False, diagnostic_constraint_transfer=False, clean_service_tokens=False, open_query_types=False, optional_cotton_fraction=False, repair_missing_categories=False, localize_season=False, stop_on_guard_exclusion=False, allow_unknown_gender_after_filter=False, season_relevance_enabled=False, iteration3_enabled=False):
    old_manifest = stand.read(source / "private/manifest.json")
    stand.initialize(run, localize_style=old_manifest["settings"].get("localize_style", False), season_relevance_enabled=season_relevance_enabled, iteration3_enabled=iteration3_enabled)
    private = run / "private"
    manifest = stand.read(private / "manifest.json")
    manifest["model"] = old_manifest["model"]
    manifest["settings"]["brand_filter"] = old_manifest["settings"].get("brand_filter", True)
    manifest["pairwise_tool_sha256"] = pairwise_tool_hashes()
    manifest["protocol"] = "actual Yandex Market O01 pair; reuse identical GigaChat plans; office-v0.1.3 common strict Backend"
    manifest["settings"]["http_budget"] = "no added ceiling; normal Backend search/page/retry limits; stop on access challenge"
    scenarios = scenarios or ["O01"]
    manifest["scope"] = {"scenarios": scenarios, "arms": ["A", "B"]}
    if interval_seconds is not None:
        if not 1 <= interval_seconds <= 60:
            raise ValueError("Interval must be in the supported 1–60-second range")
        manifest["settings"]["interval_min"] = interval_seconds
        manifest["settings"]["interval_max"] = interval_seconds
    if scenario_pause_seconds < 0:
        raise ValueError("Scenario pause must be nonnegative")
    manifest["settings"]["scenario_pause_seconds"] = scenario_pause_seconds
    manifest["settings"]["allow_unknown_unit_contents"] = allow_unknown_unit_contents
    manifest["settings"]["allow_unknown_gender_after_filter"] = allow_unknown_gender_after_filter
    manifest["settings"]["legacy_budget"] = legacy_budget
    manifest["settings"]["diagnostic_constraint_transfer"] = diagnostic_constraint_transfer
    manifest["settings"]["clean_service_tokens"] = clean_service_tokens
    manifest["settings"]["open_query_types"] = open_query_types
    manifest["settings"]["optional_cotton_fraction"] = optional_cotton_fraction
    manifest["settings"]["repair_missing_categories"] = repair_missing_categories
    manifest["settings"]["localize_season"] = localize_season
    manifest["settings"]["stop_on_guard_exclusion"] = stop_on_guard_exclusion
    if allow_unknown_unit_contents:
        manifest["protocol"] = "actual Yandex Market pair; office-v0.1.3 experimental common guard permitting absent unit contents"
    if allow_unknown_gender_after_filter:
        manifest["protocol"] += "; unknown card gender admitted only after verified structured filter"
    if legacy_budget:
        manifest["protocol"] += "; original StyleLink budget validation"
    if diagnostic_constraint_transfer:
        manifest["protocol"] += "; query constraint-transfer findings are diagnostic"
    if clean_service_tokens:
        manifest["protocol"] += "; service labels cleaned and style retained"
    if open_query_types:
        manifest["protocol"] += "; query type vocabulary is diagnostic"
    if optional_cotton_fraction:
        manifest["protocol"] += "; cotton fraction optional, explicit percentage retained"
    if repair_missing_categories:
        manifest["protocol"] += "; one GigaChat completion call for missing categories"
    if localize_season:
        manifest["protocol"] += "; seasons localized to Russian before search"
    if stop_on_guard_exclusion:
        manifest["protocol"] += "; pause immediately after any Backend candidate exclusion"
    manifest["source_plans"] = {"run": source.name, "manifest_sha256": stand.sha(source / "private/manifest.json"), "trials": {}}
    for entry in manifest["execution_order"]:
        relative = Path(entry["scenario"]) / entry["variant"]
        trial, old = private / relative, source / "private" / relative
        assert stand.read(trial / "input.json") == stand.read(old / "input.json")
        assert stand.sha(trial / "system_prompt.txt") == stand.sha(old / "system_prompt.txt")
        old_state = stand.read(old / "state.json")
        state = stand.read(trial / "state.json")
        state["plans"] = {**old_state["plans"], "reused_from": source.name}
        if entry["scenario"] not in scenarios:
            state["market"] = {"status": "not_run", "reason": "outside_run_scope"}
            state["outfits"] = {"status": "not_run", "reason": "outside_run_scope"}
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
        if prior["settings"].get("allow_unknown_unit_contents", False) != allow_unknown_unit_contents:
            raise ValueError("A changed unit-contents policy requires a new paired run")
        if prior["settings"].get("localize_style", False) != manifest["settings"]["localize_style"]:
            raise ValueError("A changed search-language policy requires a new plan run")
        if prior["settings"].get("brand_filter", True) != manifest["settings"]["brand_filter"]:
            raise ValueError("A changed brand-filter policy requires a new retrieval run")
        prior_budget = stand.read(resume / "private/market_budget.json")
        changed_budget = prior["settings"].get("legacy_budget", False) != legacy_budget or prior["settings"].get("budget_product_prices_only", False)
        if not prior_budget.get("stop_reason"):
            raise ValueError("Resume source has no recorded access stop")
        manifest["execution_order"] = prior["execution_order"]
        shutil.copyfile(resume / "private/blind_key.json", private / "blind_key.json")
        manifest["continuation"] = {"source_run": resume.name, "source_path": str(resume),
                                    "prior_http_count": prior_budget["http_count"] + (prior.get("continuation") or {}).get("prior_http_count", 0),
                                    "prior_stop_reason": prior_budget["stop_reason"],
                                    "prior_interval": [prior["settings"].get("interval_min", 5), prior["settings"].get("interval_max", 10)],
                                    "mode": "replay prior successful responses, resume at interrupted request"}
        prior_ratings = resume / "blind_report/ratings.csv"
        if prior_ratings.exists():
            (run / "blind_report").mkdir(exist_ok=True)
            shutil.copyfile(prior_ratings, run / "blind_report/ratings.csv")
        completed_trials = []
        replay_sources = {}
        cache_sources = {}
        changed_gender = prior["settings"].get("allow_unknown_gender_after_filter", False) != allow_unknown_gender_after_filter
        for entry in manifest["execution_order"]:
            relative = Path(entry["scenario"]) / entry["variant"]
            old = resume / "private" / relative
            old_state = stand.read(old / "state.json")
            market = old_state["market"]
            if entry["scenario"] in scenarios and (old_state["plans"].get("replayed_from") or old_state["plans"].get("replanned_after_precheck")):
                trial=private / relative
                for name in ("generation.json", "generation_plan.sqlite", "plans.jsonl", "plans_result.json"):
                    shutil.copyfile(old / name, trial / name)
                shutil.copyfile(trial / "generation_plan.sqlite", trial / "generation.sqlite")
                shutil.copytree(old / "original_plan", trial / "original_plan", dirs_exist_ok=True)
                if (old / "plan_history").exists():
                    shutil.copytree(old / "plan_history", trial / "plan_history", dirs_exist_ok=True)
                state=stand.read(trial / "state.json")
                state["plans"]=old_state["plans"]
                stand.write(trial / "state.json", state)
            if entry["scenario"] in scenarios and changed_gender and (old / "market.jsonl").is_file():
                cache_sources[relative.as_posix()] = str(old)
            elif entry["scenario"] in scenarios and market["status"] in {"completed", "ready_for_next_stage", "failed"} and not market.get("stop_reason"):
                shutil.copytree(old, private / relative, dirs_exist_ok=True)
                completed_trials.append(relative.as_posix())
                if changed_budget and market["status"] == "ready_for_next_stage":
                    prepare_budget_revalidation(old, private / relative)
            elif entry["scenario"] in scenarios:
                interrupted = interrupted_trial(resume, relative, allow_unknown_unit_contents)
                if interrupted is not None:
                    replay_sources[relative.as_posix()] = str(interrupted)
        manifest["continuation"]["preserved_completed_trials"] = completed_trials
        manifest["continuation"]["replay_sources"] = replay_sources
        if cache_sources:
            manifest["continuation"]["cache_sources"] = cache_sources
            manifest["continuation"]["mode"] = "reprocess both arms with exact per-arm saved responses; live only for cache misses"
            manifest["execution_order"] = sorted(manifest["execution_order"], key=lambda entry: entry["scenario"] + entry["variant"])
        for directory in ("ml_trace", "image_archive"):
            previous = resume / "private" / directory
            if previous.exists():
                shutil.copytree(previous, private / directory, dirs_exist_ok=True)
        prior_pause = resume / "private/scenario_pause.json"
        if prior_pause.exists():
            shutil.copyfile(prior_pause, private / "scenario_pause.json")
    stand.write(private / "manifest.json", manifest)


def prepare_budget_revalidation(source, trial):
    result = trial / "outfits_result.json"
    log = trial / "outfits.jsonl"
    state = stand.read(trial / "state.json")
    if result.exists() and log.exists():
        contract = stand.read(result).get("contract") or {}
        response = (contract.get("assembler") or {}).get("response")
        requests = [e for e in (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
                    if e["event"] == "backend_request" and e.get("stage") == "fashionclip"]
        if response is not None and len(requests) == 1:
            stand.write(trial / "recorded_ml.json", {"source_run": source.parents[2].name,
                "source_result_sha256": stand.sha(result), "source_log_sha256": stand.sha(log),
                "request": requests[0]["payload"], "response": response})
        result.rename(trial / "outfits_original_result.json")
        log.rename(trial / "outfits_original.jsonl")
    state["outfits"] = {"status": "not_run", "reason": "budget_policy_revalidation"}
    stand.write(trial / "state.json", state)


class RecordedML:
    def __init__(self, record):
        self.record = record

    async def create_outfits(self, request):
        from app.schemas.fashion_clip import FashionClipResponse
        from app.services.office import trace
        if request.model_dump(mode="json") != self.record["request"]:
            raise ValueError("Replayed FashionCLIP request differs from the original")
        trace.record("fashionclip", "response_replay", source_run=self.record["source_run"],
                     source_result_sha256=self.record["source_result_sha256"])
        return FashionClipResponse.model_validate(self.record["response"])


def request_signature(method, url):
    parsed = urlsplit(url)
    return method, parsed.scheme, parsed.netloc, parsed.path, parse_qsl(parsed.query, keep_blank_values=True)


class PrefixReplay:
    """Re-enter the unchanged provider with saved successful HTML, then resume live."""

    def __init__(self, source_trial, destination, *, allow_completed=False):
        self.source_trial = source_trial
        self.destination = destination
        self.prefix = []
        self.index = 0
        self.expected_next = None
        self.paused_after_guard = False
        self.resume_retry_offset = 0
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
            elif event["event"] == "offline_cache_miss":
                # The offline probe records the first request for which no exact,
                # previously successful response exists. It never sends it.
                self.expected_next = ("GET", "https", "market.yandex.ru", event["path"],
                                      [tuple(pair) for pair in event["query"]])
            elif event["event"] in {"guard_pause", "policy_change_pause"}:
                self.paused_after_guard = True
        if self.prefix and not self.expected_next and not self.paused_after_guard and not allow_completed:
            raise ValueError("Interrupted request not identified; live replay cannot be verified")

    def copy_response(self, row, url):
        from app.services.office import trace

        source = row["source_file"]
        if stand.sha(source) != row["sha256"]:
            raise ValueError("Saved Market HTML hash mismatch")
        path = self.destination / "raw_replay" / f"{self.index+1:06}.html"
        path.parent.mkdir(exist_ok=True)
        raw = source.read_bytes()
        path.write_bytes(raw)
        trace.record("market", "http_replay", method="GET", url=url, source_http_attempt=row["source_http_attempt"],
                     source_run=row["source_run"], sha256=row["sha256"], raw_file=path.relative_to(self.destination).as_posix(), status=200)
        self.index += 1
        return raw.decode("utf-8", errors="replace")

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
                return self.copy_response(row, prepared.url)
            if self.expected_next is not None:
                prepared = requests.Request("GET", url, params=params).prepare()
                if request_signature("GET", prepared.url) != self.expected_next:
                    raise RuntimeError("Next request differs from previous interruption")
                trace.record("market", "resume_interrupted_request", replayed_count=self.index, path=urlsplit(prepared.url).path)
                self.expected_next = None
                if self.resume_retry_offset:
                    retry_delay = market._retry_delay
                    market._retry_delay = lambda attempt, reason, retry_after=None: retry_delay(
                        attempt + self.resume_retry_offset, reason, retry_after)
                    try:
                        return await original(url, params)
                    finally:
                        market._retry_delay = retry_delay
            return await original(url, params)

        market._get_html = get_html


class ExactCacheReplay(PrefixReplay):
    """Reprocess each arm using exact saved requests after a common policy change."""

    def __init__(self, source_trial, destination):
        from collections import defaultdict, deque

        super().__init__(source_trial, destination, allow_completed=True)
        self.responses = defaultdict(deque)
        for row in self.prefix:
            self.responses[self.key(row["method"], row["url"])].append(row)

    @staticmethod
    def key(method, url):
        method, scheme, host, path, query = request_signature(method, url)
        return method, scheme, host, path, tuple(query)

    def install(self, market):
        import requests

        original = market._get_html

        async def get_html(url, params=None):
            prepared = requests.Request("GET", url, params=params).prepare()
            rows = self.responses.get(self.key("GET", prepared.url))
            if rows:
                return self.copy_response(rows.popleft(), prepared.url)
            return await original(url, params)

        market._get_html = get_html


def scoped_scenarios(manifest):
    return manifest["scope"].get("scenarios") or [manifest["scope"].get("scenario", "O01")]


class ScenarioPause:
    """Persist the extra pause across process restarts, without pausing between arms."""

    def __init__(self, run, seconds, *, clock=time.time, sleep=time.sleep):
        self.path = run / "private/scenario_pause.json"
        self.seconds = seconds
        self.clock = clock
        self.sleep = sleep

    def before(self, scenario):
        if not self.seconds or not self.path.exists():
            return
        record = stand.read(self.path)
        if record["after_scenario"] == scenario:
            return
        remaining = record["completed_at_epoch"] + self.seconds - self.clock()
        if remaining > 0:
            print(f"Scenario pause before {scenario}: {math.ceil(remaining)} seconds", flush=True)
        while remaining > 0:
            self.sleep(min(30, remaining))
            remaining = record["completed_at_epoch"] + self.seconds - self.clock()

    def after(self, scenario, http_before, http_after):
        if self.seconds and http_after > http_before:
            stand.write(self.path, {"after_scenario": scenario, "completed_at_epoch": self.clock(),
                                    "completed_at": stand.now(), "pause_seconds": self.seconds,
                                    "http_attempts_in_pair": http_after-http_before})


def market_attempt(run, manifest, budget, entry):
    import requests

    trial = run / "private" / entry["scenario"] / entry["variant"]
    state = stand.read(trial / "state.json")
    if state["market"]["status"] != "not_run":
        return
    if budget.state["stop_reason"] or state["plans"]["status"] != "ready_for_next_stage":
        state["market"] = {"status": "not_run", "reason": budget.state["stop_reason"] or "plan_not_ready"}
        stand.write(trial / "state.json", state)
        return
    budget.trial = trial
    state["market"] = {"status": "running", "started_at": stand.now(), "http_before": budget.state["http_count"]}
    stand.write(trial / "state.json", state)
    try:
        settings = manifest["settings"]
        catalog = stand.LiveCatalog(trial, settings.get("interval_min", 5), settings.get("interval_max", settings.get("interval_min", 5)),
                                    settings.get("allow_unknown_gender_after_filter", False), settings.get("brand_filter", True))
        replay = None
        if manifest.get("continuation"):
            relative = Path(entry["scenario"]) / entry["variant"]
            continuation = manifest["continuation"]
            if "replay_sources" in continuation:
                source = continuation["replay_sources"].get(relative.as_posix())
                source_trial = Path(source) if source else None
            else:
                source_trial = interrupted_trial(Path(continuation["source_path"]), relative,
                                                 settings.get("allow_unknown_unit_contents", False))
            cache_source = continuation.get("cache_sources", {}).get(relative.as_posix())
            if cache_source:
                replay = ExactCacheReplay(Path(cache_source), trial)
            elif source_trial is not None:
                replay = PrefixReplay(source_trial, trial)
            if replay is not None:
                for market in catalog.markets.values():
                    replay.install(market)
        with patch.object(requests.sessions.Session, "send", budget.intercept(requests.sessions.Session.send)):
            outcome = asyncio.run(stand.pipeline_stage(trial, entry["variant"], "market", catalog,
                                                       stop_on_guard_exclusion=settings.get("stop_on_guard_exclusion",False)))
        state["market"] = {"status": outcome["status"], "error_type": outcome["error_type"], "finished_at": stand.now()}
        if outcome["status"]=="paused":
            budget.state["stop_reason"]="backend_guard_exclusion"
            stand.write(budget.path,budget.state)
        if replay:
            state["market"]["replayed_http_responses"] = replay.index
    except Exception as error:
        state["market"] = {"status": "failed", "error_type": type(error).__name__, "finished_at": stand.now()}
    state["market"]["http_count_cumulative"] = budget.state["http_count"]
    state["market"]["stop_reason"] = budget.state["stop_reason"]
    stand.write(trial / "state.json", state)
    print(entry["scenario"], "attempt ended", state["market"]["status"], "cumulative HTTP", budget.state["http_count"], flush=True)


def outfit_attempt(run, entry):
    import requests

    trial = run / "private" / entry["scenario"] / entry["variant"]
    state = stand.read(trial / "state.json")
    if state["market"]["status"] != "ready_for_next_stage" or state["outfits"]["status"] != "not_run":
        return
    try:
        with requests.Session() as session:
            session.trust_env = False
            health = session.get(stand.ML_URL + "/health", timeout=3)
        ready = health.status_code == 200 and health.json() == {"status": "ok", "mode": "pretrained", "fit_backend": "b2"}
    except (requests.RequestException, ValueError):
        ready = False
    if not ready or not (run / "private/ml_launch.json").exists():
        state["outfits"] = {"status": "not_run", "reason": "local_ml_not_ready"}
        stand.write(trial / "state.json", state)
        return
    state["outfits"] = {"status": "running", "started_at": stand.now()}
    stand.write(trial / "state.json", state)
    try:
        recording = trial / "recorded_ml.json"
        replay = (lambda: RecordedML(stand.read(recording))) if recording.exists() else None
        outcome = asyncio.run(stand.pipeline_stage(trial, entry["variant"], "outfits", stand.ReplayCatalog(stand.read(trial / "market_calls.json")), ml=replay))
        state["outfits"] = {"status": outcome["status"], "error_type": outcome["error_type"], "finished_at": stand.now()}
    except Exception as error:
        state["outfits"] = {"status": "failed", "error_type": type(error).__name__, "finished_at": stand.now()}
    stand.write(trial / "state.json", state)


def run_market(run, pairwise=False):
    manifest = stand.read(run / "private/manifest.json")
    if manifest["hashes"] != stand.source_hashes():
        raise RuntimeError("Frozen application changed")
    if manifest.get("pairwise_tool_sha256") and manifest["pairwise_tool_sha256"] != pairwise_tool_hashes():
        raise RuntimeError("Frozen pairwise experiment scripts changed")
    stand.configure(manifest)
    budget = stand.MarketBudget(run, math.inf, manifest["settings"].get("interval_min", 5))
    scope = scoped_scenarios(manifest)
    pause = ScenarioPause(run, manifest["settings"].get("scenario_pause_seconds", 0))
    if pairwise:
        from tools.publish_pairs import publish

    order = list(dict.fromkeys(entry["scenario"] for entry in manifest["execution_order"] if entry["scenario"] in scope))
    for scenario in order:
        entries = [entry for entry in manifest["execution_order"] if entry["scenario"] == scenario]
        states = [stand.read(run / "private" / scenario / entry["variant"] / "state.json") for entry in entries]
        if any(s["plans"]["status"] == "ready_for_next_stage" and s["market"]["status"] == "not_run" for s in states) and not budget.state["stop_reason"]:
            pause.before(scenario)
        before = budget.state["http_count"]
        for entry in entries:
            market_attempt(run, manifest, budget, entry)
            if pairwise and not budget.state["stop_reason"]:
                outfit_attempt(run, entry)
        if not budget.state["stop_reason"]:
            pause.after(scenario, before, budget.state["http_count"])
        if pairwise:
            publish(run)
        if budget.state["stop_reason"]:
            break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("init", "market", "pairs"))
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--scenario", action="append", choices=[f"O{i:02}" for i in range(1, 7)])
    parser.add_argument("--all-scenarios", action="store_true")
    parser.add_argument("--interval-seconds", type=float)
    parser.add_argument("--scenario-pause-seconds", type=float, default=0)
    parser.add_argument("--allow-unknown-unit-contents", action="store_true")
    parser.add_argument("--allow-unknown-gender-after-filter", action="store_true")
    parser.add_argument("--legacy-budget", action="store_true")
    parser.add_argument("--diagnostic-constraint-transfer", action="store_true")
    parser.add_argument("--clean-service-tokens", action="store_true")
    parser.add_argument("--open-query-types", action="store_true")
    parser.add_argument("--optional-cotton-fraction", action="store_true")
    parser.add_argument("--repair-missing-categories", action="store_true")
    parser.add_argument("--localize-season", action="store_true")
    parser.add_argument("--iteration3", action="store_true")
    parser.add_argument("--season-relevance", action="store_true")
    parser.add_argument("--stop-on-guard-exclusion", action="store_true")
    parser.add_argument("--approve", action="store_true")
    args = parser.parse_args()
    if args.stage == "init":
        scenarios = [f"O{i:02}" for i in range(1, 7)] if args.all_scenarios else args.scenario
        initialize(args.run.resolve(), args.source.resolve(), args.resume.resolve() if args.resume else None,
                   scenarios, args.interval_seconds, args.scenario_pause_seconds, args.allow_unknown_unit_contents, args.legacy_budget, args.diagnostic_constraint_transfer, args.clean_service_tokens, args.open_query_types, args.optional_cotton_fraction, args.repair_missing_categories,args.localize_season,args.stop_on_guard_exclusion,args.allow_unknown_gender_after_filter,args.season_relevance,args.iteration3)
    elif args.approve:
        run_market(args.run.resolve(), pairwise=args.stage == "pairs")
    else:
        parser.error("Real Market stage requires explicit authorization")
