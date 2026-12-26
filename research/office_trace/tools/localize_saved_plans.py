"""Apply approved season localization to frozen plans without new GigaChat requests."""
import argparse
import asyncio
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import stand
from tools.replay_plan_diagnostics import archive_current_plan


class LocalizedPlan:
    def __init__(self, previous, source_sha, settings):
        self.previous=previous
        self.source_sha=source_sha
        self.settings=settings

    def generate_office_plan(self,generation,task,variant):
        from app.services.office import trace
        from app.services.office.plan import validate_plan

        raw=self.previous["effective"]
        trace.record("backend","season_plan_replay",source_plan_sha256=self.source_sha,original_effective=raw)
        options={k:self.settings.get(k,False) for k in ("diagnostic_constraint_transfer","clean_service_tokens","open_query_types","optional_cotton_fraction","localize_season","localize_style")}
        result=validate_plan(raw,task,raw_source="localized_persisted_plan",**options)
        result.repair=self.previous.get("repair")
        result.diagnostics=tuple(dict.fromkeys((*self.previous.get("diagnostics",[]),*result.diagnostics)))
        return result


def localize(run):
    path=run/"private/manifest.json"
    manifest=stand.read(path)
    settings=manifest["settings"]
    if not settings.get("localize_season"):
        raise ValueError("Season localization must be enabled")
    stand.configure(manifest)
    import requests
    from app.services.office.context import localize_season_text

    changes=[]
    continuation=manifest.get("continuation") or {}
    pending=[]
    for entry in manifest["execution_order"]:
        relative=Path(entry["scenario"])/entry["variant"]
        trial=run/"private"/relative
        state=stand.read(trial/"state.json")
        if state["plans"]["status"]!="ready_for_next_stage":continue
        previous=(stand.read(trial/"plans_result.json").get("contract") or {}).get("plan") or {}
        items=(previous.get("effective") or {}).get("items",[])
        translated=[{"before":i["search_query"],"after":localize_season_text(i["search_query"])} for i in items if i["search_query"]!=localize_season_text(i["search_query"])]
        if not translated:continue
        if state["market"]["status"]!="not_run":
            raise ValueError("A changed query with completed retrieval requires a fresh trial")
        pending.append((entry,relative,trial,state,previous,translated))
    for entry,relative,trial,state,previous,translated in pending:
        source_sha=stand.sha(trial/"plans_result.json")
        source_run=state["plans"].get("replayed_from") or state["plans"].get("reused_from") or run.name
        archive_current_plan(trial)
        planner=lambda:LocalizedPlan(previous,source_sha,settings)
        with patch.object(requests.sessions.Session,"send",side_effect=AssertionError("Network disabled")):
            result=asyncio.run(stand.pipeline_stage(trial,entry["variant"],"plans",stand.NoCatalog(),planner=planner))
        state["plans"]={"status":result["status"],"error_type":result["error_type"],"replayed_from":source_run,
                        "season_localization_source_sha256":source_sha,"finished_at":stand.now()}
        stand.write(trial/"state.json",state)
        shutil.copyfile(trial/"generation.sqlite",trial/"generation_plan.sqlite")
        old_prefix=(continuation.get("replay_sources") or {}).pop(relative.as_posix(),None)
        if old_prefix:
            continuation.setdefault("invalidated_replay_sources",{})[relative.as_posix()]={"source":old_prefix,"reason":"season_query_changed"}
        changes.append({"trial":relative.as_posix(),"status":result["status"],"queries":translated,"old_prefix_invalidated":bool(old_prefix)})
    manifest["season_revalidation"]={"changes":changes,"new_gigachat_calls":0,"new_market_http":0,"tool_sha256":stand.sha(Path(__file__))}
    stand.write(path,manifest)
    stand.write(run/"technical_report/season_revalidation.json",manifest["season_revalidation"])
    print(changes)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",type=Path,required=True)
    localize(parser.parse_args().run.resolve())
