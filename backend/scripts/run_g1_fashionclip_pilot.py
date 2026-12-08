"""G1 pilot: 42 paired scenarios, real FashionCLIP, frozen independent WB cards.
Run on the LOCAL research Docker stack only. Paid shoe collection is explicit
and capped at 24 HTTP attempts; evaluation never calls the marketplace API.
The simulated search uses category and price, not the live WB query ranking.
"""
import argparse
import asyncio
import csv
import inspect
import json
import logging
import math
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import app.models
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models import User, Generation, GenerationSearchItem, Outfit
from app.services.generation_pipeline import (
    GenerationPipeline, _stylelink_is_inappropriate, _stylelink_context_text,
)
from app.services.marketplaces.providers import CallBudget, ProviderError
from app.services.wb_adaptive_search import adaptive_search, prepare, target_size
from scripts.run_g1_independent_mini import (
    Recorder, SingleAttemptCatalog, load_catalog, Replay,
)

SHOE_QUERIES = (
    ("female", "женские кроссовки"),
    ("male", "мужские кроссовки"),
    ("female", "женские ботинки"),
    ("male", "мужские ботинки"),
    ("female", "женские лоферы"),
    ("male", "мужские лоферы"),
)
EXPECTED_FAILURES = {
    "no_usable_products", "no_category_compatible_products",
    "no_products_with_compatible_sizes", "no_style_compatible_products",
    "missing_required_categories", "minimum_outfit_over_budget",
    "fashionclip_no_outfits_after_feasible_preflight", "no_complete_outfit_within_budget",
}

async def collect_shoes(path, pickup):
    budget = CallBudget(min(24, settings.marketplace_max_calls))
    with Path(path).open("x", encoding="utf-8") as out:
        async with httpx.AsyncClient(timeout=settings.marketplace_timeout_seconds,
                                     follow_redirects=False) as client:
            transport = Recorder(client, budget, out)
            catalog = SingleAttemptCatalog(
                transport, settings.bhapi_wb_token.get_secret_value(),
                limit=3, pickup_point_id=pickup)
            for gender, query in SHOE_QUERIES:
                if budget.used >= budget.limit:
                    break
                transport.context = dict(category="shoes", gender=gender, query=query)
                try:
                    ids = await catalog.search_ids(query, page=1, fallback_category="shoes")
                    for sku in ids[:3]:
                        if budget.used >= budget.limit:
                            break
                        try:
                            await catalog.get_product(sku, "shoes")
                        except ProviderError as exc:
                            if exc.status != 404:
                                raise
                except ProviderError as exc:
                    print("Shoe collection stopped:", str(exc), exc.status, flush=True)
                    raise
    print("Shoe collection HTTP attempts:", budget.used, "/", budget.limit, flush=True)

def validate_capture(path, pickup, expected_queries):
    observed = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("method") != "POST":
            continue
        payload = r.get("json")
        if not isinstance(payload, dict) or any(k in payload for k in ("min_price", "max_price")):
            raise RuntimeError("Not an independently collected catalog: " + str(path))
        if str(payload.get("pickup_point_id")) != str(pickup):
            raise RuntimeError("Catalog region mismatch")
        if "body" in r:
            observed.add(payload.get("query"))
    if expected_queries and not expected_queries.issubset(observed):
        raise RuntimeError("Incomplete planned searches: " + repr(expected_queries - observed))

def scenarios(pickup):
    templates = [
        ("spring", "casual", "walk", ("top", "bottom", "shoes"), ("рубашка", "брюки", "кроссовки")),
        ("autumn", "casual", "walk", ("top", "bottom", "shoes", "outerwear"), ("рубашка", "брюки", "ботинки", "куртка")),
        ("autumn", "casual", "walk", ("top", "bottom", "shoes", "outerwear", "accessory"), ("рубашка", "брюки", "ботинки", "куртка", "сумка")),
        ("spring", "evening", "party", ("dress", "shoes"), ("платье", "лоферы")),
    ]
    for offset in (0, 8):
        for budget in (5000, 10000, 20000):
            for gender in ("female", "male"):
                female = gender == "female"
                for season, style, occasion, cats, terms in templates:
                    if not female and "dress" in cats:
                        continue
                    params = dict(gender=gender, budget=budget, city="Москва",
                                  wb_pickup_point_id=pickup, season=season, style=style,
                                  occasion=occasion, height=168 if female else 180,
                                  weight=(60 if female else 78)+offset,
                                  chest=(88 if female else 100)+offset,
                                  waist=(70 if female else 84)+offset,
                                  hips=(96 if female else 100)+offset,
                                  shoe_size=(38 if female else 43)+offset//8,
                                  prompt="Собери образ: " + ", ".join(terms))
                    queries = [dict(category=c, item_type=t, search_query=t)
                               for c, t in zip(cats, terms)]
                    yield params, queries

class Events(logging.Handler):
    def __init__(self):
        super().__init__()
        self.events = []

    def emit(self, record):
        try:
            self.events.append(json.loads(record.getMessage()))
        except (ValueError, TypeError):
            pass

def oracle(cards, params, queries):
    g = SimpleNamespace(**params)
    context = _stylelink_context_text(g)
    minima = {}
    for q in queries:
        c = q["category"]
        values = []
        for p in cards.values():
            candidate, _ = prepare(p, g, c, target_size(g, c),
                                   g.wb_pickup_point_id,
                                   lambda item: _stylelink_is_inappropriate(item, context))
            if candidate:
                values.append(candidate["price"])
        minima[c] = min(values) if values else None
    feasible = all(v is not None for v in minima.values()) and sum(minima.values()) <= g.budget
    return feasible, minima

async def evaluate(args, cards, *, planned=None, inventories=None):
    if settings.catalog_provider != "bhapi_wb":
        raise RuntimeError("Requires bhapi_wb backend")
    async with AsyncSessionLocal() as db:
        user = User(email=f"g1-{uuid.uuid4().hex}@example.invalid",
                    password_hash="!disabled-research-account", name="G1 FashionCLIP pilot")
        db.add(user)
        await db.flush()
        user_id = user.id
        await db.commit()
    handler = Events()
    logger = logging.getLogger("app.services.generation_pipeline")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    fields = ["scenario", "mode", "generation_id", "budget", "gender", "chest",
              "waist", "hips", "shoe_size", "season", "style", "categories",
              "oracle_feasible", "oracle_minima", "success", "status", "error",
              "infra_error", "price", "score", "calls", "seconds", "ml_reached",
              "probes", "transfers", "counts", "caps", "decision", "review_calls"]
    rows = []
    with Path(args.output).open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for i, (params, queries) in enumerate(planned if planned is not None else scenarios(args.pickup), 1):
            if i < args.start_from or i > args.limit:
                continue
            scenario_cards = inventories[i] if inventories is not None else cards
            required = {q["category"] for q in queries}
            feasible, minima = oracle(scenario_cards, params, queries)
            for mode in (("fixed", "adaptive") if i % 2 else ("adaptive", "fixed")):
                async with AsyncSessionLocal() as db:
                    g = Generation(user_id=user_id, **params)
                    db.add(g)
                    await db.flush()
                    gid = g.id
                    for query in queries:
                        db.add(GenerationSearchItem(generation_id=gid, **query))
                    await db.commit()
                handler.events.clear()
                start = time.monotonic()
                error = ""
                infra = 0
                catalog = Replay(scenario_cards, args.pickup)
                review_mock = AsyncMock(side_effect=RuntimeError("Unexpected review invocation"))
                providers = SimpleNamespace(catalog=catalog, reviews=SimpleNamespace(get_reviews=review_mock))
                try:
                    await GenerationPipeline()._run(gid, providers, budget_strategy=mode, experiment=True)
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                    infra = int(not (isinstance(exc, ProviderError) and str(exc) in EXPECTED_FAILURES))
                if review_mock.await_count:
                    infra = 1
                async with AsyncSessionLocal() as db:
                    g = await db.get(Generation, gid)
                    outfits = (await db.scalars(select(Outfit).options(
                        selectinload(Outfit.items)).where(Outfit.generation_id == gid)
                        .order_by(Outfit.rank))).all()
                    valid = [o for o in outfits if o.total_price <= params["budget"]
                             and len(o.items) == len(required)
                             and {it.category for it in o.items} == required
                             and all(it.category == "accessory" or it.recommended_size for it in o.items)]
                    best = valid[0] if valid else None
                    status = g.status
                events = handler.events
                finish = next((e for e in reversed(events) if e.get("event") == "wb_adaptive_finished"), {})
                row = dict(scenario=i, mode=mode, generation_id=str(gid),
                           **{k: params[k] for k in ("budget", "gender", "chest", "waist", "hips", "shoe_size", "season", "style")},
                           categories=json.dumps(sorted(required)),
                           oracle_feasible=int(feasible), oracle_minima=json.dumps(minima),
                           success=int(best is not None and status == "completed" and not infra),
                           status=status, error=error, infra_error=infra,
                           price=best.total_price if best else "", score=best.score if best else "",
                           calls=catalog.transport.budget.used, seconds=round(time.monotonic()-start, 3),
                           ml_reached=int(any(e.get("event") == "fashionclip_result" for e in events)),
                           probes=sum(e.get("event") == "wb_budget_probe" for e in events),
                           transfers=sum(e.get("event") == "wb_budget_redistributed" for e in events),
                           counts=json.dumps(finish.get("counts")), caps=json.dumps(finish.get("category_caps")),
                           decision=json.dumps([e for e in events if e.get("event") == "wb_budget_decision"]),
                           review_calls=review_mock.await_count)
                writer.writerow(row)
                out.flush()
                rows.append(row)
                print("RESULT", i, mode, "success", row["success"], "calls", row["calls"], "error", error, flush=True)
                if review_mock.await_count:
                    raise RuntimeError("Review invoked; stopped")
            if any(r["infra_error"] for r in rows[-2:]):
                print("Infrastructure error: stopped after pair. Inspect output before continuing.", flush=True)
                break
    pairs = []
    excluded = 0
    for i in sorted({r["scenario"] for r in rows}):
        pair = {r["mode"]: r for r in rows if r["scenario"] == i}
        if set(pair) != {"fixed", "adaptive"} or any(r["infra_error"] for r in pair.values()):
            excluded += 1
            continue
        pairs.append(pair)
    if pairs:
        n = len(pairs)
        a = sum(p["fixed"]["success"] for p in pairs)
        b = sum(p["adaptive"]["success"] for p in pairs)
        wins = sum(p["adaptive"]["success"] > p["fixed"]["success"] for p in pairs)
        losses = sum(p["fixed"]["success"] > p["adaptive"]["success"] for p in pairs)
        d = wins + losses
        pvalue = min(1.0, 2 * sum(math.comb(d,k) for k in range(min(wins,losses)+1)) / 2**d)
        print("SUMMARY", json.dumps(dict(pairs=n, excluded_infra=excluded,
            fixed=a, adaptive=b, delta_pp=100*(b-a)/n, wins=wins, losses=losses,
            nominal_mcnemar_p=pvalue, feasible=sum(p["fixed"]["oracle_feasible"] for p in pairs),
            fixed_calls=sum(p["fixed"]["calls"] for p in pairs),
            adaptive_calls=sum(p["adaptive"]["calls"] for p in pairs)), ensure_ascii=False))
    else:
        print("No valid pairs")
    print("Exploratory results on shared frozen inventory; nominal p is not confirmatory.")

async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--shoes", required=True)
    parser.add_argument("--pickup", required=True, type=int)
    parser.add_argument("--output", required=True)
    parser.add_argument("--collect-shoes", action="store_true", help="Allow up to 24 marketplace HTTP attempts")
    parser.add_argument("--start-from", type=int, default=1)
    parser.add_argument("--limit", type=int, default=42)
    parser.add_argument("--coverage-only", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.start_from <= args.limit <= 42:
        parser.error("Expected 1 <= start-from <= limit <= 42")
    if Path(args.output).exists() and not args.coverage_only:
        parser.error("Output exists; choose a fresh path")
    if settings.catalog_provider != "bhapi_wb" or "wb_budget_probe" not in inspect.getsource(adaptive_search):
        raise RuntimeError("Wrong backend version or catalog provider; stopped before collection")
    validate_capture(args.base, args.pickup, None)
    cards = load_catalog(args.base, args.pickup)
    if args.collect_shoes:
        await collect_shoes(args.shoes, args.pickup)
    validate_capture(args.shoes, args.pickup, {q for _, q in SHOE_QUERIES})
    shoes = load_catalog(args.shoes, args.pickup)
    cards.update({sku: p for sku, p in shoes.items() if p["category"] == "shoes"})
    pairs = list(scenarios(args.pickup))
    assert len(pairs) == 42
    coverage = [oracle(cards, params, queries)[0] for params, queries in pairs]
    print("Independent inventory:", len(cards), "cards; feasible scenarios:", sum(coverage), "/42", flush=True)
    print("No old price-filtered catalog used; no live catalog calls during evaluation.", flush=True)
    if args.coverage_only:
        return
    if not any(coverage):
        raise RuntimeError("No feasible scenarios; stopped before ML")
    await evaluate(args, cards)

if __name__ == "__main__":
    asyncio.run(main())
