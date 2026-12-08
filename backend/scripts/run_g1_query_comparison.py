"""Paired query wording pilot; no GigaChat/reviews/SizeShift calls.
Old catalog is immutable. New capture is explicit and capped.
"""
import argparse
import asyncio
import csv
import json
from pathlib import Path
from types import SimpleNamespace

from scripts.run_g1_six import (
    plans, collect, inventory, index_capture, expand_plans, self_test,
    unique_queries, oracle, evaluate, read_jsonl, CARDS_PER_QUERY,
)
from app.services.marketplaces.providers import wb_card_gender_allowed
from app.services.wb_adaptive_search import prepare, target_size
from app.services.generation_pipeline import _stylelink_context_text, _stylelink_is_inappropriate

# Prespecified reformulations of the six existing plans, preserving item type,
# intended gender and the most important season/style qualifiers.
SHORT = (
    {"dress": "платье женское летнее свободное", "shoes": "сандалии женские закрытые"},
    {"top": "футболка мужская хлопковая свободная", "bottom": "шорты мужские летние прямые", "shoes": "сандалии мужские кожаные"},
    {"top": "свитшот женский бежевый", "bottom": "джоггеры женские осенние", "shoes": "кроссовки женские осенние мембранные"},
    {"top": "футболка мужская плотная", "bottom": "джинсы мужские прямые", "outerwear": "куртка мужская осенняя утепленная", "shoes": "кроссовки мужские осенние мембранные"},
    {"outerwear": "жакет женский утепленный", "bottom": "юбка карандаш женская офисная", "top": "блузка женская офисная", "shoes": "туфли лодочки женские"},
    {"outerwear": "пиджак мужской классический", "bottom": "брюки мужские классические", "top": "рубашка мужская деловая", "shoes": "ботинки мужские зимние кожаные"},
)

def short_plans(old):
    result = []
    for (params, queries), mapping in zip(old, SHORT, strict=True):
        assert len(queries) == len(mapping) and {q["category"] for q in queries} == set(mapping)
        result.append((params, [dict(q, search_query=mapping[q["category"]]) for q in queries]))
    assert len(unique_queries(result)) == 20
    return result

def compare(path, old_path, new_path, old, new, pickup):
    captures = {
        "long": index_capture(old_path, pickup),
        "short": index_capture(new_path, pickup),
    }
    fields = ["plan", "mode", "category", "query", "sampled", "normalized",
              "category_gender", "usable_profile_1", "usable_profile_2",
              "min_price_profile_1", "min_price_profile_2"]
    report = []
    for mode, planned in (("long", old), ("short", new)):
        _, searches, cards, attempted = captures[mode]
        for i, (params, queries) in enumerate(planned, 1):
            for q in queries:
                c = q["category"]
                ids = searches[(c, q["search_query"])]
                if any(sku not in attempted for sku in ids):
                    raise RuntimeError("Incomplete capture")
                products = [cards[sku] for sku in ids if sku in cards]
                correct = [p for p in products if p["category"] == c and
                           wb_card_gender_allowed((p.get("raw_data") or {}).get("card"), params["gender"], p["name"])]
                row = dict(plan=i, mode=mode, category=c, query=q["search_query"],
                           sampled=len(ids), normalized=len(products), category_gender=len(correct))
                for profile, offset in enumerate((0, 8), 1):
                    g = SimpleNamespace(**dict(params, budget=None))
                    for key in ("chest", "waist", "hips"):
                        setattr(g, key, getattr(g, key) + offset)
                    g.weight += offset
                    g.shoe_size += offset // 8
                    context = _stylelink_context_text(g)
                    usable = [candidate for p in correct
                              for candidate, _ in [prepare(p, g, c, target_size(g, c), pickup,
                                  lambda item: _stylelink_is_inappropriate(item, context))]
                              if candidate]
                    row[f"usable_profile_{profile}"] = len(usable)
                    row[f"min_price_profile_{profile}"] = min((p["price"] for p in usable), default="")
                report.append(row)
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        writer.writerows(report)
    for mode in ("long", "short"):
        rows = [r for r in report if r["mode"] == mode]
        print(mode, json.dumps({k: sum(r[k] for r in rows) for k in
              ("sampled", "normalized", "category_gender", "usable_profile_1", "usable_profile_2")}), flush=True)

async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("plan", "collect", "compare", "evaluate"), required=True)
    parser.add_argument("--old-dir", default="/tmp/g1_six")
    parser.add_argument("--dir", default="/tmp/g1_short")
    parser.add_argument("--pickup", type=int, default=50167541)
    parser.add_argument("--max-calls", type=int, default=0)
    args = parser.parse_args()
    self_test()
    old_root, root = Path(args.old_dir), Path(args.dir)
    old = await plans(old_root/"plans.jsonl", args.pickup, False)
    new = short_plans(old)
    root.mkdir(parents=True, exist_ok=True)
    manifest = [dict(scenario=i, params=p, queries=q) for i,(p,q) in enumerate(new,1)]
    plan_path = root/"plans.jsonl"
    if plan_path.exists():
        if read_jsonl(plan_path) != manifest:
            raise RuntimeError("New plan differs from saved plan")
    else:
        with plan_path.open("x", encoding="utf-8") as f:
            for row in manifest:
                f.write(json.dumps(row, ensure_ascii=False)+"\n")
    for (_, qs), (_, ns) in zip(old, new, strict=True):
        for q, n in zip(qs, ns, strict=True):
            print(q["search_query"], "=>", n["search_query"], flush=True)
    cap = len(unique_queries(new))*(1+CARDS_PER_QUERY)
    print("Maximum fresh WB HTTP attempts:", cap, flush=True)
    if args.stage == "plan":
        return
    old_path, new_path = old_root/"catalog_wide.jsonl", root/"catalog_wide.jsonl"
    # Verify original capture before spending any money.
    inventory(old_path, args.pickup, old)
    if args.stage == "collect":
        if not 1 <= args.max_calls <= cap:
            parser.error("Explicit cumulative --max-calls <= 140 required")
        await collect(new_path, args.pickup, new, args.max_calls)
    compare(root/"query_comparison.csv", old_path, new_path, old, new, args.pickup)
    inv = inventory(new_path, args.pickup, new)
    expanded, inventories, manifest = expand_plans(new, inv)
    old_expanded, old_inv, _ = expand_plans(old, inventory(old_path, args.pickup, old))
    for label, ps, cs in (("long", old_expanded, old_inv), ("short", expanded, inventories)):
        print("FEASIBLE", label, sum(oracle(cs[i],p,q)[0] for i,(p,q) in enumerate(ps,1)), "/", len(ps), flush=True)
    (root/"manifest_wide.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.stage == "evaluate":
        if not any(oracle(inventories[i],p,q)[0] for i,(p,q) in enumerate(expanded,1)):
            raise RuntimeError("No feasible scenarios; see query comparison")
        args.output = str(root/"results_short.csv")
        args.start_from, args.limit = 1, len(expanded)
        await evaluate(args, {}, planned=expanded, inventories=inventories)

if __name__ == "__main__":
    asyncio.run(main())
