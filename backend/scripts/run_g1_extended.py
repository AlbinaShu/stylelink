"""Run only against a local research database. Frozen category/price search; no paid catalog, review or Size Shift calls."""
import argparse
import asyncio
import csv
import json
import logging
import math
import time
import uuid
from urllib.parse import urlsplit
from unittest.mock import AsyncMock
from pathlib import Path
from types import SimpleNamespace

import app.models
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models import User, Generation, GenerationSearchItem, Outfit
from app.services.generation_pipeline import GenerationPipeline
from app.services.marketplaces.providers import CallBudget, normalize_wb_card, unwrap_bhapi
from copy import deepcopy
import re


class FrozenCatalog:
    """Synthetic category/price search over captured cards, not HTTP replay."""
    def __init__(self, path, pickup):
        self.pickup_point_id = pickup
        self.transport = SimpleNamespace(budget=CallBudget(min(60, settings.marketplace_max_calls)))
        self.cards = {}
        self.seen = set()
        for line in Path(path).read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            if row.get('method') != 'GET' or 'body' not in row:
                continue
            params = row.get('params', {})
            if str(params.get('pickup_point_id')) != str(pickup):
                continue
            match = re.search(r'/catalog/(\d+)/detail\.aspx', str(params.get('url', '')))
            if not match:
                continue
            sku = int(match[1])
            if sku not in self.cards:
                try:
                    self.cards[sku] = normalize_wb_card(unwrap_bhapi(row['body']), sku, None, pickup)
                except Exception:
                    continue
        if not self.cards:
            raise RuntimeError('No matching frozen cards')

    async def search_ids(self, search_query, page=1, price_from=None, price_to=None, fallback_category=None, **kwargs):
        self.transport.budget.reserve()
        ids = [sku for sku, p in self.cards.items() if p and p['category'] == fallback_category
               and (price_from is None or p['price'] >= price_from)
               and (price_to is None or p['price'] <= price_to)]
        limit = settings.marketplace_search_limit
        return ids[(page-1)*limit:page*limit]

    async def get_product(self, external_id, category):
        if external_id not in self.seen:
            self.transport.budget.reserve()
            self.seen.add(external_id)
        return deepcopy(self.cards[external_id])



def scenarios():
    templates = [
        ("summer", "casual", "walk", ("top", "bottom", "shoes"), ("футболка", "шорты", "кеды")),
        ("spring", "business", "work", ("top", "bottom", "shoes"), ("рубашка", "брюки", "лоферы")),
        ("autumn", "casual", "walk", ("top", "bottom", "shoes", "outerwear"), ("свитер", "джинсы", "ботинки", "куртка")),
        ("winter", "casual", "walk", ("top", "bottom", "shoes", "outerwear"), ("свитер", "брюки", "ботинки", "пуховик")),
        ("summer", "evening", "party", ("dress", "shoes"), ("платье", "туфли")),
        ("autumn", "casual", "walk", ("top", "bottom", "shoes", "outerwear", "accessory"), ("свитер", "джинсы", "ботинки", "куртка", "сумка")),
    ]
    for offset in (0, 8, 16):
        for season, style, occasion, categories, terms in templates:
            for gender in ("female", "male"):
                if gender == "male" and "dress" in categories:
                    continue
                female = gender == "female"
                for budget in (5000, 7500, 10000, 15000, 20000, 30000, 50000, 75000, 100000):
                    queries = [dict(category=c, item_type=t, search_query=t)
                               for c, t in zip(categories, terms)]
                    yield dict(gender=gender, budget=budget, city="Москва",
                               occasion=occasion, style=style, season=season,
                               height=168 if female else 180, weight=60 if female else 78,
                               chest=(88 if female else 100)+offset, waist=(70 if female else 84)+offset,
                               hips=(96 if female else 100)+offset, shoe_size=(38 if female else 43)+offset//8,
                               prompt="Собери образ: " + ", ".join(terms)), queries


class Events(logging.Handler):
    def __init__(self):
        super().__init__()
        self.events = []

    def emit(self, record):
        try:
            self.events.append(json.loads(record.getMessage()))
        except (ValueError, TypeError):
            pass


async def run(args):
    if settings.catalog_provider != "bhapi_wb":
        raise RuntimeError("Pilot requires bhapi_wb catalog")
    async with AsyncSessionLocal() as db:
        source = await db.get(Generation, uuid.UUID(args.region_from))
        if not source or not source.wb_pickup_point_id:
            raise RuntimeError("Supply an existing Moscow generation with pickup point")
        pickup = source.wb_pickup_point_id
        city = source.city
        if not city or city.casefold() not in {"москва", "moscow"}:
            raise RuntimeError("Expected Moscow region")
        user = User(email=f"g1-{uuid.uuid4().hex}@example.invalid",
                    password_hash="!disabled-research-account", name="G1 research")
        db.add(user)
        await db.flush()
        user_id = user.id
        await db.commit()
    inventory = FrozenCatalog(args.catalog, pickup)
    coverage = {}
    for p in inventory.cards.values():
        if p:
            coverage.setdefault(p["category"], []).append(float(p["price"]))
    print(json.dumps({c: dict(count=len(v), min=min(v), max=max(v)) for c,v in coverage.items()}, ensure_ascii=False), flush=True)
    if args.coverage_only:
        return
    handler = Events()
    logger = logging.getLogger("app.services.generation_pipeline")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    fields = ["scenario", "mode", "generation_id", "budget", "gender", "season", "style", "categories", "success",
              "status", "error", "price", "score", "calls", "seconds", "counts",
              "caps", "decision", "review_calls"]
    rows = []
    output = Path(args.output)
    with output.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for i, (params, queries) in enumerate(scenarios(), 1):
            if i < args.start_from:
                continue
            if i > args.limit:
                break
            required = {q["category"] for q in queries}
            if not required.issubset(coverage):
                print(f"Skipping scenario {i}: missing catalog categories {required - coverage.keys()}", flush=True)
                continue
            for mode in (("fixed", "adaptive") if i % 2 else ("adaptive", "fixed")):
                async with AsyncSessionLocal() as db:
                    g = Generation(user_id=user_id, wb_pickup_point_id=pickup, **params)
                    db.add(g)
                    await db.flush()
                    gid = g.id
                    for query in queries:
                        db.add(GenerationSearchItem(generation_id=gid, **query))
                    await db.commit()
                handler.events.clear()
                start = time.monotonic()
                error = ""
                catalog = FrozenCatalog(args.catalog, pickup)
                review_mock = AsyncMock(side_effect=RuntimeError("Unexpected review invocation"))
                providers = SimpleNamespace(catalog=catalog, reviews=SimpleNamespace(get_reviews=review_mock))
                try:
                    await GenerationPipeline()._run(gid, providers, budget_strategy=mode, experiment=True)
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                calls = catalog.transport.budget.used
                review_calls = review_mock.await_count
                elapsed = time.monotonic() - start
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
                events = {e.get("event"): e for e in handler.events}
                finish = events.get("wb_adaptive_finished", {})
                row = dict(scenario=i, mode=mode, generation_id=str(gid),
                           budget=params["budget"], gender=params["gender"], season=params["season"], style=params["style"],
                           categories=json.dumps(sorted(required)), success=int(best is not None and status == "completed"),
                           status=status, error=error, price=best.total_price if best else "",
                           score=best.score if best else "", calls=calls,
                           seconds=round(elapsed, 3), counts=json.dumps(finish.get("counts")),
                           caps=json.dumps(finish.get("category_caps")),
                           decision=json.dumps([e for e in handler.events if e.get("event") == "wb_budget_decision"]),
                           review_calls=review_calls)
                writer.writerow(row)
                f.flush()
                rows.append(row)
                print(row, flush=True)
                if review_calls:
                    raise RuntimeError("Unexpected review invocation; pilot stopped")
    pairs = [{r["mode"]: r["success"] for r in rows if r["scenario"] == i}
             for i in range(args.start_from, args.limit + 1)]
    pairs = [p for p in pairs if set(p) == {"fixed", "adaptive"}]
    if not pairs:
        print("No covered pairs")
        return
    wins = sum(p["adaptive"] > p["fixed"] for p in pairs)
    losses = sum(p["adaptive"] < p["fixed"] for p in pairs)
    discord = wins + losses
    pvalue = min(1, 2 * sum(math.comb(discord, k) for k in range(min(wins, losses)+1))
                 / 2**discord)
    print(json.dumps(dict(pairs=len(pairs), hr_a=sum(p["fixed"] for p in pairs)/len(pairs),
                          hr_b=sum(p["adaptive"] for p in pairs)/len(pairs),
                          wins=wins, losses=losses, delta_pp=100*(wins-losses)/len(pairs), mcnemar_exact_p=pvalue), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--region-from", required=True)
    parser.add_argument("--output", default="g1_adaptive_pilot.csv")
    parser.add_argument("--limit", type=int, choices=range(1, 298), default=297)
    parser.add_argument("--start-from", type=int, choices=range(1, 298), default=1)
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--coverage-only", action="store_true")
    args = parser.parse_args()
    if args.start_from > args.limit:
        parser.error("--start-from must not exceed --limit")
    asyncio.run(run(args))
