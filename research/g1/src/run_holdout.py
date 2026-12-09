"""G1 holdout runner. Copy to /app/scripts/run_g1_holdout.py in research backend.
All paid stages explicit. No API in preview, compare/evaluate (ML/image access
may still be required by FashionCLIP). Invalid plans count as two failures.
"""
import argparse
import asyncio
import csv
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from collections import Counter

from app.core.config import settings
from app.services.gigachat import GigaChatService
from scripts.run_g1_six import (
    self_test, read_jsonl, append_json, unique_queries, index_capture,
    collect, inventory, evaluate, oracle, CARDS_PER_QUERY,
)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def freeze(root, cases_path, protocol_path):
    base=Path(__file__).resolve().parents[1]
    files=("app/services/budget_allocator.py","app/services/wb_adaptive_search.py",
           "app/services/marketplaces/providers.py","app/services/generation_pipeline.py",
           "app/services/gigachat.py","app/services/size_recommendation_service.py",
           "scripts/run_g1_six.py","scripts/run_g1_fashionclip_pilot.py",
           "scripts/run_g1_independent_mini.py","scripts/run_g1_holdout.py")
    lock={"cases_sha256":sha(cases_path),"protocol_sha256":sha(protocol_path),
          "runtime":{f:sha(base/f) for f in files},
          "catalog_provider":settings.catalog_provider,
          "marketplace_max_calls":settings.marketplace_max_calls,
          "marketplace_max_searches":settings.marketplace_max_searches,
          "gigachat_model":settings.gigachat_model}
    path=root/"runtime_lock.json"
    if path.exists():
        if json.loads(path.read_text(encoding="utf-8"))!=lock:
            raise RuntimeError("Runtime/protocol changed; no new calls")
    else:
        with path.open("x",encoding="utf-8") as f:
            json.dump(lock,f,ensure_ascii=False,indent=2)

def valid_plan(qs):
    cats=[q["category"] for q in qs]
    s=set(cats)
    return bool(len(cats)==len(s) and len(cats)<=6
        and s<={"top","bottom","dress","shoes","outerwear","accessory"}
        and "shoes" in s and (("dress" in s and not ({"top","bottom"}&s))
        or ("dress" not in s and {"top","bottom"}<=s))
        and all(q["search_query"] for q in qs))

async def make_plans(root,cases,allow):
    path=root/"plans.jsonl"
    journal=root/"plan_attempts.jsonl"
    saved={r["case"]:r for r in read_jsonl(path)}
    started={r["case"] for r in read_jsonl(journal)}
    if started-set(saved):
        raise RuntimeError("Unresolved GigaChat attempt. Inspect journal; do not silently repeat.")
    if len(started)>60 or set(saved)!=started:
        raise RuntimeError("Plan journal mismatch")
    for row in cases:
        case,params=row["case"],row["params"]
        if case in saved:
            if saved[case]["params"]!=params:
                raise RuntimeError("Profile mismatch")
            continue
        if not allow:
            raise RuntimeError("Missing plans. Explicit plan stage required.")
        append_json(journal,{"case":case,"state":"started"})
        result=await asyncio.to_thread(GigaChatService().generate_search_items,SimpleNamespace(**params))
        qs=[dict(category=item.category,item_type=item.item_type,search_query=item.search_query.strip())
            for item in result.items[:settings.marketplace_max_searches]]
        record=dict(row,queries=qs,valid=valid_plan(qs))
        append_json(path,record)
        saved[case]=record
        print("PLAN",case,"valid",record["valid"],flush=True)
    records=[saved[r["case"]] for r in cases]
    print("GigaChat plans",len(records),"valid",sum(r["valid"] for r in records),flush=True)
    return records

def capture(root,r):
    return root/f"case_{r['case']:02d}"/"catalog.jsonl"

def bounds(root,valid,pickup):
    used=remaining=0
    limits={}
    for r in valid:
        rows,searches,_,attempted=index_capture(capture(root,r),pickup)
        queries=unique_queries([(r["params"],r["queries"])])
        pending={sku for key in queries if key in searches for sku in searches[key] if sku not in attempted}
        need=(1+CARDS_PER_QUERY)*sum(key not in searches for key in queries)+len(pending)
        used+=len(rows)
        remaining+=need
        limits[r["case"]]=(len(rows)+need,need)
    return used,remaining,limits

def finalize(root,records,valid):
    source=root/"results_valid.csv"
    raw=[]
    if valid:
        with source.open(encoding="utf-8",newline="") as f:
            raw=list(csv.DictReader(f))
        if len(raw)!=2*len(valid) or any(int(r["infra_error"]) for r in raw):
            raise RuntimeError("Incomplete/infra failure; no confirmatory conclusion")
    pairs={}
    for r in raw:
        i=int(r["scenario"])
        if not 1<=i<=len(valid):
            raise RuntimeError("Unknown evaluation scenario")
        case=valid[i-1]["case"]
        key=(case,r["mode"])
        if key in pairs:
            raise RuntimeError("Duplicate arm")
        pairs[key]=dict(r,case=case)
    keys={(r["case"],m) for r in valid for m in ("fixed","adaptive")}
    if set(pairs)!=keys:
        raise RuntimeError("Missing valid pair")
    fields=["case","mode","success","infra_error","invalid_plan"]
    if raw:
        fields+= [k for k in raw[0] if k not in fields]
    with (root/"results_holdout_all.csv").open("x",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=fields)
        writer.writeheader()
        for r in records:
            for mode in ("fixed","adaptive"):
                case=r["case"]
                writer.writerow(dict(pairs[(case,mode)],invalid_plan=0) if r["valid"]
                    else dict(case=case,mode=mode,success=0,infra_error=0,invalid_plan=1))

async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage",choices=("preview","plan","collect","evaluate"),required=True)
    parser.add_argument("--dir",default="/tmp/g1_holdout_v1")
    parser.add_argument("--max-gigachat",type=int,default=0)
    parser.add_argument("--max-calls",type=int,default=0)
    args=parser.parse_args()
    root=Path(args.dir)
    cases_path,protocol_path=root/"holdout_cases_v1.json",root/"holdout_protocol_v1.json"
    cases=json.loads(cases_path.read_text(encoding="utf-8"))
    protocol=json.loads(protocol_path.read_text(encoding="utf-8"))
    if len(cases)!=60 or [r["case"] for r in cases]!=list(range(1,61)) or protocol["target_pairs"]!=60:
        raise RuntimeError("Expected 60 fixed cases")
    pickup=50167541
    if any(r["params"]["wb_pickup_point_id"]!=pickup for r in cases):
        raise RuntimeError("Unexpected region")
    self_test()
    if settings.catalog_provider!="bhapi_wb":
        raise RuntimeError("Requires bhapi_wb")
    freeze(root,cases_path,protocol_path)
    if args.stage=="preview":
        print("Cases",len(cases),"GigaChat upper bound 60; WB absolute upper bound 2520; no API called")
        return
    if args.stage=="plan" and args.max_gigachat!=60:
        parser.error("Explicit --max-gigachat 60 required")
    records=await make_plans(root,cases,args.stage=="plan")
    valid=[r for r in records if r["valid"]]
    used,remaining,limits=bounds(root,valid,pickup)
    print("WB used",used,"remaining upper bound",remaining,"cumulative upper bound",used+remaining,flush=True)
    if args.stage=="plan":
        return
    if args.stage=="collect":
        if not 1<=args.max_calls<=2520 or used+remaining>args.max_calls:
            parser.error("Approved cumulative --max-calls must cover upper bound, <=2520; no WB calls")
        for r in valid:
            cap,need=limits[r["case"]]
            if not need:
                continue
            path=capture(root,r)
            path.parent.mkdir(parents=True,exist_ok=True)
            await collect(path,pickup,[(r["params"],r["queries"])],cap)
        return
    if remaining:
        raise RuntimeError("Incomplete capture. Evaluate never collects WB data.")
    planned,inventories,manifest=[],{},[]
    sku_counts=Counter()
    query_counts=Counter()
    for r in valid:
        pair=(r["params"],r["queries"])
        planned.append(pair)
        i=len(planned)
        inventories[i]=inventory(capture(root,r),pickup,[pair])[1]
        sku_counts.update(inventories[i].keys())
        query_counts.update(set(q["search_query"].casefold() for q in r["queries"]))
        manifest.append(dict(scenario=i,case=r["case"],params=r["params"],queries=r["queries"]))
    (root/"evaluation_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    (root/"overlap.json").write_text(json.dumps({
        "shared_skus":{str(k):v for k,v in sku_counts.items() if v>1},
        "shared_queries":{k:v for k,v in query_counts.items() if v>1}
    },ensure_ascii=False,indent=2),encoding="utf-8")
    if valid:
        args.output=str(root/"results_valid.csv")
        args.start_from,args.limit=1,len(planned)
        await evaluate(args,{},planned=planned,inventories=inventories)
    finalize(root,records,valid)
    print("All 60 pairs recorded. Run offline summarize_holdout.py.",flush=True)

if __name__=="__main__":
    asyncio.run(main())
