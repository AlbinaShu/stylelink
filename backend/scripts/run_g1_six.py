"""G1 sensitivity pilot: six saved GigaChat plans, 48 paired variations, real FashionCLIP.
Local research stack only. Paid stages are explicit and capped.
"""
import argparse
import asyncio
import inspect
import json
import re
from pathlib import Path
from types import SimpleNamespace
import httpx
from app.core.config import settings
from app.services.gigachat import GigaChatService
from app.services.marketplaces.providers import (
    CallBudget, ProviderError, unwrap_bhapi, normalize_wb_card, wb_category,
    wb_card_category, wb_card_gender_allowed,
)
from app.services.generation_pipeline import _stylelink_is_inappropriate
from app.services.wb_adaptive_search import adaptive_search
from scripts.run_g1_independent_mini import Recorder, SingleAttemptCatalog
from scripts.run_g1_fashionclip_pilot import evaluate, oracle

SEARCH_LIMIT = 20
CARDS_PER_QUERY = 6
BUDGETS = (5000, 10000, 20000, 100000)

def pick_ids(ids):
    """Sample across the returned rank range, independently of price and budget."""
    ids = list(dict.fromkeys(ids))
    n = len(ids)
    if n <= CARDS_PER_QUERY:
        return ids
    return [ids[i * (n - 1) // (CARDS_PER_QUERY - 1)] for i in range(CARDS_PER_QUERY)]

def expand_plans(planned, inventories):
    expanded, expanded_inventories, manifest = [], {}, []
    for source, (params, queries) in enumerate(planned, 1):
        for offset in (0, 8):
            for budget in BUDGETS:
                p = dict(params, budget=budget)
                for key in ("chest", "waist", "hips"):
                    p[key] += offset
                p["weight"] += offset
                p["shoe_size"] += offset // 8
                expanded.append((p, queries))
                i = len(expanded)
                expanded_inventories[i] = inventories[source]
                manifest.append(dict(scenario=i, source_plan=source, params=p, queries=queries))
    return expanded, expanded_inventories, manifest

def self_test():
    jacket = {"title": "Пиджак деловой прямой под брюки и джинсы",
              "category_name": "Пиджаки", "category_path": "Одежда",
              "product_props": {"Пол": "Мужской"}}
    assert wb_card_category(jacket) == "outerwear"
    assert wb_card_gender_allowed(jacket, "male")
    assert not wb_card_gender_allowed(jacket, "female")
    assert wb_card_category({"title": "Кроссовки Naturehike",
                            "category_name": "Боты для дайвинга",
                            "category_path": "Спортивная обувь"}) is None
    assert wb_card_category({"title": "Джинсы", "category_name": "Джинсы",
                            "product_props": {"Пол": "Мальчики"}}) is None
    assert wb_card_category({"title": "Пиджак и брюки",
                            "category_name": "Костюмы"}) is None
    assert wb_card_category({"title": "Рубашка"}) == "top"
    assert not wb_card_gender_allowed({"title": "Кроссовки",
                                     "product_props": {"Пол": "Мужской"}}, "female")
    assert wb_card_gender_allowed({"title": "Кроссовки",
                                 "product_props": {"Пол": "Унисекс"}}, "female")
    assert pick_ids(list(range(20))) == [0, 3, 7, 11, 15, 19]
    assert pick_ids([1,1,2]) == [1,2]
    base = [(p, []) for p in scenarios(50167541)]
    expanded, _, manifest = expand_plans(base, {i: {} for i in range(1,7)})
    assert len(expanded) == len(manifest) == 48
    assert len({(m["source_plan"], m["params"]["budget"], m["params"]["shoe_size"]) for m in manifest}) == 48
    for title in ("Шлепки резиновые", "Сланцы мужские", "Домашние тапочки",
                  "Кроссовки", "Ботинки", "Мюли", "Сабо", "Дерби", "Оксфорды"):
        assert wb_category(title) == "shoes", title
    assert wb_category("Детские кроссовки") is None
    assert wb_category("Носки") is None
    for name, context, expected in (
        ("Домашние тапочки", "walk casual summer", True),
        ("Шлёпки резиновые", "walk casual winter", True),
        ("Сланцы мужские", "business office summer", True),
        ("Шлёпки резиновые", "walk casual summer", False),
        ("Ботинки", "business winter", False),
    ):
        assert _stylelink_is_inappropriate(SimpleNamespace(name=name, description=""), context) == expected, (name, context)
    card = dict(item_id=123, title="Шлепки резиновые", main_imgs=["https://example.invalid/1.webp"],
                sizes=[dict(name="38", orig_name="38", availability=2, availability_status="in_stock",
                            price_info=dict(pre_sale_price=250)),
                       dict(name="39", availability=0, availability_status="out_of_stock", price_info=dict(pre_sale_price=100))])
    p = normalize_wb_card(card, 123, None, 50167541)
    assert p["category"] == "shoes" and p["price"] == 250 and len(p["sizes"]) == 1
    assert "wb_budget_probe" in inspect.getsource(adaptive_search)
    print("Footwear self-tests and adaptive version check passed", flush=True)

def scenarios(pickup):
    for season, style, occasion, budget, prompt in (
        ("summer", "casual", "walk", 5000, "Повседневный летний образ для прогулки"),
        ("autumn", "casual", "walk", 10000, "Осенний городской образ для прогулки"),
        ("winter", "business", "work", 20000, "Зимний деловой образ для офиса и дороги на работу"),
    ):
        for gender in ("female", "male"):
            f = gender == "female"
            yield dict(gender=gender, budget=budget, city="Москва", wb_pickup_point_id=pickup,
                       season=season, style=style, occasion=occasion, height=168 if f else 180,
                       weight=60 if f else 78, chest=88 if f else 100,
                       waist=70 if f else 84, hips=96 if f else 100,
                       shoe_size=38 if f else 43, prompt=prompt)

def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []

def append_json(path, row):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()

async def plans(path, pickup, allow):
    params_list = list(scenarios(pickup))
    saved = {r["scenario"]: r for r in read_jsonl(path)}
    for i, params in enumerate(params_list, 1):
        if i in saved:
            if saved[i]["params"] != params:
                raise RuntimeError("Saved scenario differs; use new directory")
            continue
        if not allow:
            raise RuntimeError("Missing GigaChat plans; use --stage plan")
        result = await asyncio.to_thread(GigaChatService().generate_search_items, SimpleNamespace(**params))
        queries = []
        seen = set()
        for item in result.items[:settings.marketplace_max_searches]:
            q = dict(category=item.category, item_type=item.item_type, search_query=item.search_query.strip())
            key = (q["category"], q["search_query"].casefold())
            if q["search_query"] and key not in seen:
                seen.add(key)
                queries.append(q)
        row = dict(scenario=i, params=params, queries=queries)
        append_json(path, row)
        saved[i] = row
        print("PLAN", i, json.dumps(queries, ensure_ascii=False), flush=True)
    for i, row in saved.items():
        cats = {q["category"] for q in row["queries"]}
        if "shoes" not in cats or not ("dress" in cats or {"top","bottom"} <= cats):
            raise RuntimeError(f"Incomplete GigaChat plan {i}; saved for inspection, no WB calls")
    return [(saved[i]["params"], saved[i]["queries"]) for i in range(1,7)]

def unique_queries(planned):
    return list(dict.fromkeys((q["category"], q["search_query"]) for _, qs in planned for q in qs))

def search_ids_from_row(row):
    data = unwrap_bhapi(row["body"])
    if not isinstance(data.get("products"), list) and not isinstance(data.get("links"), list):
        raise RuntimeError("Invalid recorded search response")
    ids = [int(p["id"]) for p in (data.get("products") or []) if isinstance(p,dict) and str(p.get("id","")).isdigit()]
    for link in data.get("links") or []:
        m = re.search(r"/catalog/(\d+)/detail\.aspx", str(link))
        if m:
            ids.append(int(m[1]))
    return pick_ids(ids[:SEARCH_LIMIT])

def index_capture(path, pickup):
    searches, cards, attempted = {}, {}, set()
    rows = read_jsonl(path)
    for r in rows:
        if r["method"] == "POST":
            p = r.get("json") or {}
            if "min_price" in p or "max_price" in p or p.get("pickup_point_id") != pickup or p.get("max_links") != SEARCH_LIMIT:
                raise RuntimeError("Unexpected capture filters or region")
            if "body" in r:
                searches[(r["category"], p["query"])] = search_ids_from_row(r)
        elif r["method"] == "GET":
            p = r.get("params") or {}
            m = re.search(r"/catalog/(\d+)/detail\.aspx", str(p.get("url","")))
            if not m or p.get("pickup_point_id") != pickup:
                raise RuntimeError("Unexpected card region or URL")
            sku = int(m[1])
            if "body" in r:
                raw = unwrap_bhapi(r["body"])
                attempted.add(sku)
                card = normalize_wb_card(raw, sku, None, pickup)
                if card:
                    cards[sku] = card
            elif r.get("status") == 404:
                attempted.add(sku)
    return rows, searches, cards, attempted

async def collect(path, pickup, planned, max_calls):
    rows, searches, cards, attempted = index_capture(path, pickup)
    queries = unique_queries(planned)
    pending_ids = {sku for key in queries if key in searches for sku in searches[key] if sku not in attempted}
    remaining = (1 + CARDS_PER_QUERY)*sum(key not in searches for key in queries) + len(pending_ids)
    print("Unique queries",len(queries),"remaining HTTP upper bound",remaining,"previous attempts",len(rows),flush=True)
    if len(rows)+remaining > max_calls:
        raise RuntimeError("Approved cumulative call cap insufficient; no new calls")
    budget = CallBudget(max_calls, used=len(rows))
    with path.open("a", encoding="utf-8") as out:
        async with httpx.AsyncClient(timeout=settings.marketplace_timeout_seconds, follow_redirects=False) as client:
            transport = Recorder(client,budget,out)
            catalog = SingleAttemptCatalog(transport,settings.bhapi_wb_token.get_secret_value(),limit=SEARCH_LIMIT,pickup_point_id=pickup)
            for category, query in queries:
                key = (category,query)
                transport.context = dict(category=category,query=query)
                ids = searches.get(key)
                if ids is None:
                    ids = pick_ids(await catalog.search_ids(query,page=1,fallback_category=category))
                for sku in ids:
                    if sku in attempted:
                        continue
                    try:
                        await catalog.get_product(sku,category)
                    except ProviderError as exc:
                        if exc.status != 404:
                            raise
                    attempted.add(sku)
    print("Cumulative WB attempts", budget.used, flush=True)

def inventory(path,pickup,planned):
    rows, searches, cards, attempted = index_capture(path,pickup)
    result = {}
    for i,(params,queries) in enumerate(planned,1):
        ids = []
        for q in queries:
            key = (q["category"],q["search_query"])
            if key not in searches or any(sku not in attempted for sku in searches[key]):
                raise RuntimeError(f"Incomplete capture for scenario {i}: {key}")
            ids.extend(searches[key])
        result[i] = {sku:cards[sku] for sku in dict.fromkeys(ids) if sku in cards}
        feasible,minima = oracle(result[i],params,queries)
        print("COVERAGE",i,"cards",len(result[i]),"feasible",feasible,"minima",json.dumps(minima),flush=True)
    return result

async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage",choices=["test","plan","collect","coverage","evaluate"],required=True)
    parser.add_argument("--dir",default="/tmp/g1_six")
    parser.add_argument("--pickup",type=int,default=50167541)
    parser.add_argument("--max-calls",type=int,default=0)
    parser.add_argument("--output",default="results_quality_v2.csv")
    parser.add_argument("--start-from",type=int,default=1)
    parser.add_argument("--limit",type=int,default=48)
    args = parser.parse_args()
    self_test()
    if args.stage == "test":
        return
    if settings.catalog_provider != "bhapi_wb":
        raise RuntimeError("Requires bhapi_wb")
    root = Path(args.dir)
    root.mkdir(parents=True,exist_ok=True)
    planned = await plans(root/"plans.jsonl",args.pickup,args.stage=="plan")
    queries = unique_queries(planned)
    print("WB maximum for fresh capture:",(1 + CARDS_PER_QUERY)*len(queries),flush=True)
    if args.stage == "plan":
        return
    if args.stage == "collect":
        if not 1 <= args.max_calls <= 252:
            parser.error("Explicit cumulative --max-calls between 1 and 252 required")
        await collect(root/"catalog_wide.jsonl",args.pickup,planned,args.max_calls)
    inventories = inventory(root/"catalog_wide.jsonl",args.pickup,planned)
    expanded, expanded_inventories, manifest = expand_plans(planned, inventories)
    (root/"manifest_wide.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),encoding="utf-8")
    coverage = [oracle(expanded_inventories[i],p,q)[0] for i,(p,q) in enumerate(expanded,1)]
    print("EXPANDED COVERAGE",sum(coverage),"/",len(coverage),flush=True)
    if args.stage == "evaluate":
        if not 1 <= args.start_from <= args.limit <= len(expanded):
            parser.error("Invalid evaluation scenario range")
        if not any(coverage):
            raise RuntimeError("No feasible scenarios; inspect coverage before FashionCLIP")
        args.output = str(root/args.output)
        await evaluate(args,{},planned=expanded,inventories=expanded_inventories)

if __name__ == "__main__":
    asyncio.run(main())
