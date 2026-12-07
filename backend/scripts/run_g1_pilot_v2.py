"""Run only against a local research database. No review or Size Shift calls."""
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
from app.services.gigachat import GigaChatService
from app.services.generation_pipeline import GenerationPipeline
from app.services.marketplaces.providers import ProviderRegistry


def scenarios():
    matrix = [
        ("female",5000,"casual","summer","walk","футболка, юбка, сандалии",3),
        ("male",5000,"casual","summer","walk","футболка, шорты, кеды",3),
        ("female",5000,"evening","summer","party","платье, туфли",2),
        ("male",5000,"business","spring","work","рубашка, брюки, лоферы, пиджак",4),
        ("female",5000,"casual","autumn","walk","свитер, брюки, ботинки, куртка",4),
        ("male",5000,"casual","autumn","walk","свитер, джинсы, ботинки, куртка",4),
        ("female",7500,"casual","winter","walk","свитер, брюки, сапоги, пуховик",4),
        ("male",7500,"casual","winter","walk","свитер, брюки, ботинки, пуховик",4),
        ("female",10000,"business","spring","work","блузка, брюки, лоферы",3),
        ("male",10000,"business","spring","work","рубашка, брюки, лоферы",3),
        ("female",15000,"casual","autumn","walk","свитер, брюки, ботинки, куртка, сумка",5),
        ("male",20000,"casual","winter","walk","свитер, брюки, ботинки, пуховик, шарф",5),
    ]
    for i,(gender,budget,style,season,occasion,items,n) in enumerate(matrix,1):
        female = gender == "female"
        large = i in (9,10)
        yield dict(gender=gender,budget=budget,city="Москва",style=style,season=season,occasion=occasion,
                   height=168 if female else 180,weight=(85 if female else 105) if large else (60 if female else 78),
                   chest=(108 if female else 116) if large else (88 if female else 100),
                   waist=(94 if female else 104) if large else (70 if female else 84),
                   hips=(116 if female else 120) if large else (96 if female else 100),
                   shoe_size=38 if female else 43,prompt=f"Собери образ: {items}. Ровно {n} предметов.")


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
    handler = Events()
    logger = logging.getLogger("app.services.generation_pipeline")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    fields = ["scenario", "mode", "generation_id", "budget", "gender", "success",
              "status", "error", "price", "score", "calls", "seconds", "counts",
              "caps", "decision", "review_calls"]
    rows = []
    output = Path(args.output)
    with output.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for i, params in enumerate(scenarios(), 1):
            if i < args.start_from:
                continue
            if i > args.limit:
                break
            # One GigaChat plan shared by both arms.
            plan = await asyncio.to_thread(GigaChatService().generate_search_items,
                                           SimpleNamespace(**params))
            queries = []
            seen = set()
            for item in plan.items[:settings.marketplace_max_searches]:
                key = (item.category, item.search_query.strip().casefold())
                if key not in seen:
                    seen.add(key)
                    queries.append(dict(category=item.category, item_type=item.item_type,
                                        search_query=item.search_query))
            required = {"dress","shoes"} if i == 3 else {"top","bottom","shoes"}
            if i in (4,5,6,7,8,11,12):
                required.add("outerwear")
            if i in (11,12):
                required.add("accessory")
            if {q["category"] for q in queries} != required or len(queries) != len(required):
                raise RuntimeError(f"Scenario {i}: unexpected shared plan; inspect before paid search")
            with open(args.plans, "a", encoding="utf-8") as capture:
                capture.write(json.dumps(dict(scenario=i, params=params, queries=queries), ensure_ascii=False)+"\n")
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
                async with ProviderRegistry(settings, pickup_point_id=pickup) as providers:
                    # Fail closed: the experiment must never reach the real reviews provider.
                    review_mock = AsyncMock(side_effect=RuntimeError("Unexpected review invocation"))
                    providers.reviews.get_reviews = review_mock
                    transport = providers.catalog.transport
                    original_request = transport.request
                    async def recorded_request(method, url, **kwargs):
                        entry = dict(scenario=i, mode=mode, generation_id=str(gid),
                                     method=method, path=urlsplit(str(url)).path,
                                     request_json=kwargs.get("json"), timestamp=time.time(),
                                     params={k: v for k, v in (kwargs.get("params") or {}).items()
                                             if k.lower() not in {"token", "api_key", "apikey", "key", "authorization", "access_token"}})
                        try:
                            body = await original_request(method, url, **kwargs)
                            entry["body"] = body
                            return body
                        except Exception as exc:
                            entry["error"] = type(exc).__name__
                            entry["status"] = getattr(exc, "status", None)
                            entry["retry_action"] = getattr(exc, "retry_action", None)
                            entry["retry_after"] = getattr(exc, "retry_after", None)
                            raise
                        finally:
                            with open(args.record, "a", encoding="utf-8") as capture:
                                capture.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
                    transport.request = recorded_request
                    try:
                        await GenerationPipeline()._run(gid, providers,
                            budget_strategy=mode, experiment=True)
                    except Exception as exc:
                        error = f"{type(exc).__name__}: {exc}"
                    calls = providers.catalog.transport.budget.used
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
                             and all(it.recommended_size or it.category == "accessory" for it in o.items)]
                    best = valid[0] if valid else None
                    status = g.status
                events = {e.get("event"): e for e in handler.events}
                finish = events.get("wb_adaptive_finished", {})
                row = dict(scenario=i, mode=mode, generation_id=str(gid),
                           budget=params["budget"], gender=params["gender"],
                           success=int(best is not None and status == "completed"),
                           status=status, error=error, price=best.total_price if best else "",
                           score=best.score if best else "", calls=calls,
                           seconds=round(elapsed, 3), counts=json.dumps(finish.get("counts")),
                           caps=json.dumps(finish.get("category_caps")),
                           decision=json.dumps(events.get("wb_budget_decision")),
                           review_calls=review_calls)
                writer.writerow(row)
                f.flush()
                rows.append(row)
                print(row, flush=True)
                if review_calls:
                    raise RuntimeError("Unexpected review invocation; pilot stopped")
    pairs = [{r["mode"]: r["success"] for r in rows if r["scenario"] == i}
             for i in range(args.start_from, args.limit + 1)]
    wins = sum(p["adaptive"] > p["fixed"] for p in pairs)
    losses = sum(p["adaptive"] < p["fixed"] for p in pairs)
    discord = wins + losses
    pvalue = min(1, 2 * sum(math.comb(discord, k) for k in range(min(wins, losses)+1))
                 / 2**discord)
    print(json.dumps(dict(pairs=len(pairs), hr_a=sum(p["fixed"] for p in pairs)/len(pairs),
                          hr_b=sum(p["adaptive"] for p in pairs)/len(pairs),
                          wins=wins, losses=losses, mcnemar_exact_p=pvalue), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--region-from", required=True)
    parser.add_argument("--output", default="g1_pilot_v2.csv")
    parser.add_argument("--limit", type=int, choices=range(1, 13), default=12)
    parser.add_argument("--start-from", type=int, choices=range(1, 13), default=1)
    parser.add_argument("--record", default="g1_catalog_v2.jsonl")
    parser.add_argument("--plans", default="g1_plans_v2.jsonl")
    parser.add_argument("--allow-paid-catalog", action="store_true")
    args = parser.parse_args()
    if not args.allow_paid_catalog:
        parser.error("Explicit --allow-paid-catalog required")
    if args.start_from > args.limit:
        parser.error("--start-from must not exceed --limit")
    asyncio.run(run(args))
