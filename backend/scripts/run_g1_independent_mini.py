"""Small independent WB catalog pilot. Live collection is opt-in and capped at 44 HTTP attempts.
The paired replay is category/price-only and does not invoke FashionCLIP or the DB.
"""
import argparse
import asyncio
import csv
import json
import math
import re
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from statistics import median
from types import SimpleNamespace

import httpx
from app.core.config import settings
from app.services.marketplaces.providers import (
    BhapiWbCatalog, CallBudget, PaidTransport, ProviderError,
    normalize_wb_card, unwrap_bhapi,
)
from app.services.wb_adaptive_search import adaptive_search, prepare, target_size
from app.services.generation_pipeline import _stylelink_is_inappropriate, _stylelink_context_text

QUERIES = [
    ("top", "female", "женская рубашка"),
    ("top", "male", "мужская рубашка"),
    ("bottom", "female", "женские брюки"),
    ("bottom", "male", "мужские брюки"),
    ("shoes", "female", "женская обувь"),
    ("shoes", "male", "мужская обувь"),
    ("outerwear", "female", "женская куртка"),
    ("outerwear", "male", "мужская куртка"),
    ("dress", "female", "женское платье"),
    ("accessory", "female", "женская сумка"),
    ("accessory", "male", "мужская сумка"),
]

class Recorder(PaidTransport):
    def __init__(self, client, budget, out):
        super().__init__(client, budget)
        self.out = out
        self.context = {}

    async def request(self, method, url, **kwargs):
        payload = kwargs.get("json")
        if method == "POST" and (not isinstance(payload, dict) or
                "min_price" in payload or "max_price" in payload):
            raise RuntimeError("Independent collection must not use price filters")
        row = dict(method=method, url=url, params=kwargs.get("params"),
                   json=payload, **self.context)
        try:
            body = await super().request(method, url, **kwargs)
            row["body"] = body
            return body
        except ProviderError as exc:
            row["error"] = str(exc)
            row["status"] = exc.status
            raise
        finally:
            self.out.write(json.dumps(row, ensure_ascii=False) + "\n")
            self.out.flush()

class SingleAttemptCatalog(BhapiWbCatalog):
    async def _request(self, method, url, **kwargs):
        return await self.transport.request(method, url, **kwargs)

async def collect(path, pickup):
    budget = CallBudget(min(44, settings.marketplace_max_calls))
    with Path(path).open("x", encoding="utf-8") as out:
        async with httpx.AsyncClient(timeout=settings.marketplace_timeout_seconds,
                                     follow_redirects=False) as client:
            transport = Recorder(client, budget, out)
            catalog = SingleAttemptCatalog(
                transport, settings.bhapi_wb_token.get_secret_value(),
                limit=3, pickup_point_id=pickup,
            )
            for category, gender, query in QUERIES:
                if budget.used >= budget.limit:
                    break
                transport.context = dict(category=category, gender=gender, query=query)
                try:
                    ids = await catalog.search_ids(query, page=1, fallback_category=category)
                    for sku in ids[:3]:
                        if budget.used >= budget.limit:
                            break
                        try:
                            await catalog.get_product(sku, category)
                        except ProviderError as exc:
                            if exc.status != 404:
                                raise
                except ProviderError as exc:
                    print("Collection stopped:", str(exc), "status", exc.status, flush=True)
                    break
    print("Live HTTP attempts:", budget.used, "/", budget.limit, flush=True)

def load_catalog(path, pickup):
    cards = {}
    searches = 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["method"] == "POST":
            searches += 1
            payload = row.get("json") or {}
            if "min_price" in payload or "max_price" in payload:
                raise RuntimeError("Price-filtered search found in independent catalog")
        if row["method"] != "GET" or "body" not in row:
            continue
        params = row.get("params") or {}
        if str(params.get("pickup_point_id")) != str(pickup):
            continue
        match = re.search(r"/catalog/(\d+)/detail\.aspx", str(params.get("url", "")))
        if not match:
            continue
        sku = int(match[1])
        try:
            p = normalize_wb_card(unwrap_bhapi(row["body"]), sku, None, pickup)
        except (ProviderError, TypeError, ValueError):
            continue
        if p:
            cards[sku] = p
    if not cards:
        raise RuntimeError("No normalized cards; inspect recorded responses")
    print("Recorded searches:", searches, "unique valid cards:", len(cards))
    for c in sorted({p["category"] for p in cards.values()}):
        values = [p["price"] for p in cards.values() if p["category"] == c]
        print(c, dict(n=len(values), min=min(values), median=median(values), max=max(values)))
    return cards

class Replay:
    def __init__(self, cards, pickup):
        self.cards = cards
        self.pickup_point_id = pickup
        self.transport = SimpleNamespace(budget=CallBudget(min(60, settings.marketplace_max_calls)))
        self.seen = set()

    async def search_ids(self, search_query, page=1, price_from=None, price_to=None,
                         fallback_category=None, **kwargs):
        self.transport.budget.reserve()
        ids = [sku for sku, p in self.cards.items()
               if p["category"] == fallback_category
               and (price_from is None or p["price"] >= math.ceil(price_from))
               and (price_to is None or p["price"] <= math.floor(price_to))]
        limit = settings.marketplace_search_limit
        return ids[(page - 1) * limit:page * limit]

    async def get_product(self, external_id, category):
        if external_id not in self.seen:
            self.transport.budget.reserve()
            self.seen.add(external_id)
        return deepcopy(self.cards[external_id])

async def evaluate(cards, pickup, output):
    terms = dict(top="рубашка", bottom="брюки", shoes="обувь",
                 outerwear="куртка", dress="платье", accessory="сумка")
    templates = [
        ("top", "bottom", "shoes"),
        ("top", "bottom", "shoes", "outerwear"),
        ("top", "bottom", "shoes", "outerwear", "accessory"),
        ("dress", "shoes"),
    ]
    rows = []
    scenario = 0
    for budget in (5000, 10000):
        for gender in ("female", "male"):
            for cats in templates:
                if gender == "male" and "dress" in cats:
                    continue
                scenario += 1
                female = gender == "female"
                g = SimpleNamespace(id=f"mini-{scenario}", budget=budget, gender=gender,
                    chest=88 if female else 100, waist=70 if female else 84,
                    hips=96 if female else 100, shoe_size=38 if female else 43,
                    occasion="walk", style="casual", prompt=" ".join(terms[c] for c in cats))
                items = [SimpleNamespace(category=c, search_query=terms[c]) for c in cats]
                inappropriate = lambda p: _stylelink_is_inappropriate(p, _stylelink_context_text(g))
                minima = {}
                for c in cats:
                    prices = []
                    for p in cards.values():
                        candidate, _ = prepare(p, g, c, target_size(g, c), pickup, inappropriate)
                        if candidate:
                            prices.append(candidate["price"])
                    minima[c] = min(prices) if prices else None
                feasible = all(v is not None for v in minima.values()) and sum(minima.values()) <= budget
                for mode in ("fixed", "adaptive"):
                    replay = Replay(cards, pickup)
                    events = []
                    result = await adaptive_search(replay, g, items,
                        lambda event, **kw: events.append((event, kw)), inappropriate,
                        budget_strategy=mode)
                    full = all(result[c] for c in cats)
                    price = sum(min(p["price"] for p in result[c]) for c in cats) if full else None
                    rows.append(dict(scenario=scenario, gender=gender, budget=budget,
                        categories=",".join(cats), mode=mode, oracle_feasible=int(feasible),
                        oracle_minima=json.dumps(minima), success=int(full and price <= budget),
                        min_price=price, calls=replay.transport.budget.used,
                        probes=sum(e == "wb_budget_probe" for e, _ in events),
                        transfers=sum(e == "wb_budget_redistributed" for e, _ in events)))
    with Path(output).open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for mode in ("fixed", "adaptive"):
        arm = [r for r in rows if r["mode"] == mode]
        print(mode, dict(success=sum(r["success"] for r in arm), total=len(arm),
            feasible=sum(r["oracle_feasible"] for r in arm),
            probes=sum(r["probes"] for r in arm), transfers=sum(r["transfers"] for r in arm),
            mean_calls=sum(r["calls"] for r in arm)/len(arm)))
    print("Search-stage pilot only; no FashionCLIP, no inference about population HR.")

async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect", action="store_true", help="Allow up to 44 billable HTTP attempts")
    parser.add_argument("--pickup", required=True, type=int)
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if Path(args.output).exists():
        parser.error("Output exists; choose a fresh path")
    if args.collect:
        await collect(args.catalog, args.pickup)
    cards = load_catalog(args.catalog, args.pickup)
    await evaluate(cards, args.pickup, args.output)

if __name__ == "__main__":
    asyncio.run(main())
