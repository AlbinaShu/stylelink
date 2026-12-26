"""One approved GigaChat completion call per saved plan needing missing categories."""
import argparse
import asyncio
import os
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import stand
from reports import events
from tools.replay_plan_diagnostics import archive_current_plan


class SavedPlanCompletion:
    def __init__(self,response,source_run,source_sha):
        self.response=response
        self.source_run=source_run
        self.source_sha=source_sha

    def generate_office_plan(self,generation,task,variant):
        from app.services.gigachat import GigaChatService
        from app.services.office import trace

        raw=self.response["raw_content"]
        trace.record("gigachat","response_replay",raw_content=raw,source_run=self.source_run,
                     source_log_sha256=self.source_sha,original_generation_id=self.response["generation_id"])
        return GigaChatService().complete_office_plan(generation,task,variant,raw,raw_source="recorded_gigachat")


def complete(run):
    manifest=stand.read(run/"private/manifest.json")
    if not manifest["settings"].get("repair_missing_categories"):
        raise ValueError("The run must explicitly enable category completion")
    if manifest["model"]!=os.getenv("OFFICE_AB_GIGACHAT_MODEL") or not os.getenv("OFFICE_AB_GIGACHAT_CREDENTIALS"):
        raise ValueError("The approved GigaChat model and credential are required")
    stand.configure(manifest)
    from app.services.office.context import build_task
    from app.services.office.plan import missing_plan_categories,validate_plan

    results=[]
    checked=[]
    settings=manifest["settings"]
    for entry in manifest["execution_order"]:
        relative=Path(entry["scenario"])/entry["variant"]
        trial=run/"private"/relative
        state=stand.read(trial/"state.json")
        if state["market"]["status"]!="not_run" or state["plans"].get("completed_by_gigachat"):
            continue
        observed=None
        for source in (trial/"original_plan",trial):
            responses=[e for e in events(source,"plans") if e.get("stage")=="gigachat" and e["event"]=="response"]
            if len(responses)==1 and isinstance(responses[0].get("raw_content"),str):
                observed=(source,responses[0]);break
        if observed is None:continue
        source,response=observed
        case=stand.read(trial/"input.json")
        generation=SimpleNamespace(id=stand.read(trial/"generation.json")["generation_id"],**case["generation"])
        task=build_task(generation,SimpleNamespace(**case["profile"]),legacy_budget=settings.get("legacy_budget",False),
                        optional_cotton_fraction=settings.get("optional_cotton_fraction",False))
        options={k:settings.get(k,False) for k in ("diagnostic_constraint_transfer","clean_service_tokens","open_query_types","optional_cotton_fraction","localize_season","localize_style")}
        initial=validate_plan(response["raw_content"],task,**options)
        target=missing_plan_categories(response["raw_content"],task,initial,open_query_types=options["open_query_types"])
        checked.append(relative.as_posix())
        if target is None:continue
        source_sha=stand.sha(source/"plans.jsonl")
        source_run=state["plans"].get("replayed_from") or state["plans"].get("reused_from") or manifest.get("policy_change_source",{}).get("run",run.name)
        archive_current_plan(trial)
        planner=lambda:SavedPlanCompletion(response,source_run,source_sha)
        result=asyncio.run(stand.pipeline_stage(trial,entry["variant"],"plans",stand.NoCatalog(),planner=planner))
        state["plans"]={"status":result["status"],"error_type":result["error_type"],"replayed_from":source_run,
                        "completed_by_gigachat":True,"source_log_sha256":source_sha,"finished_at":stand.now()}
        stand.write(trial/"state.json",state)
        shutil.copyfile(trial/"generation.sqlite",trial/"generation_plan.sqlite")
        log=events(trial,"plans")
        repair_responses=[e for e in log if e["event"]=="repair_response"]
        calls=sum(e["event"]=="repair_request" for e in log)
        validation=(result.get("contract") or {}).get("plan") or {}
        results.append({"trial":relative.as_posix(),"before":initial.allow_http,"after":result["status"],
                        "repair":validation.get("repair"),"calls":calls,
                        "usage":[e.get("sdk_response",{}).get("usage") for e in repair_responses if e.get("sdk_response")],
                        "log_sha256":stand.sha(trial/"plans.jsonl")})
        print(entry["scenario"],"completion",result["status"],"additional calls",calls,flush=True)
    summary={"checked_trials":checked,"attempts":results,"calls":sum(r["calls"] for r in results),"new_market_http":0}
    stand.write(run/"technical_report/plan_completion.json",summary)
    manifest["new_gigachat_repairs"]={"trials":[r["trial"] for r in results],**summary,"tool_sha256":stand.sha(Path(__file__))}
    stand.write(run/"private/manifest.json",manifest)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",type=Path,required=True)
    parser.add_argument("--approve",action="store_true")
    args=parser.parse_args()
    if not args.approve:parser.error("Live GigaChat completion requires approval")
    complete(args.run.resolve())
