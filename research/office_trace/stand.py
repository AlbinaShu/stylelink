"""Office v0.1.3 staged experiment using the real pipeline and frozen H0 inputs."""
import argparse
import asyncio
import ast
import hashlib
import importlib.metadata
import json
import os
import random
import secrets
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qsl, urljoin, urlsplit


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ML_URL = "http://127.0.0.1:18782"
STAGES = ("plans", "market", "outfits")
POOL = {"top": "apparel", "bottom": "apparel", "dress": "apparel", "outerwear": "apparel", "shoes": "shoes", "accessory": "bags"}
POOL_SHA = "4b6285ecd50295215d4de00cf4de4986409f691ac3faa6ae748e285367b9c092"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    temporary.replace(path)


def append(path, value):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, default=str) + "\n")
        stream.flush()


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hashes():
    files = [*HERE.glob("*.py"), HERE / "inputs.json", HERE / "brand_pools.json",
             *sorted((ROOT / "backend/app").rglob("*.py")), *sorted((ROOT / "backend/app/data").rglob("*.json")),
             *sorted((ROOT / "backend/app/data/office").glob("*.txt")), *sorted((ROOT / "ml/app").rglob("*.py")),
             ROOT / "backend/requirements.txt", ROOT / "ml/requirements.txt", ROOT / "ml/models/B2_tfidf_logistic_regression.joblib"]
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in files}


def initialize(run, *, localize_style=True, season_relevance_enabled=False, iteration3_enabled=False, plan_review_enabled=False, card_sizes_enabled=False, standalone_shirt_blouse_enabled=False, alternative_search_enabled=False):
    if sha(HERE / "brand_pools.json") != POOL_SHA:
        raise ValueError("H0 brand pool changed")
    run.mkdir(parents=True, exist_ok=False)
    rng = random.Random(secrets.randbits(128))
    key, order = {}, []
    module = ast.parse((ROOT / "backend/app/services/gigachat.py").read_text(encoding="utf-8"))
    prompt_a = next(ast.literal_eval(node.value) for node in module.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == "SEARCH_ITEMS_SYSTEM_PROMPT" for target in node.targets))
    prompts = {"A": prompt_a, "B": (ROOT / "backend/app/data/office/prompt_v013.txt").read_text(encoding="utf-8").rstrip("\n")}
    if localize_style:
        sys.path.insert(0, str(ROOT / "backend"))
        from app.services.office.prompt_language import with_russian_search_language

        prompts = {variant: with_russian_search_language(prompt, ROOT / "backend/app/data/office")
                   for variant, prompt in prompts.items()}
    if iteration3_enabled:
        prompts["B"] += "\n\n" + (ROOT / "backend/app/data/office/iteration3_prompt.txt").read_text(encoding="utf-8").strip()
    if standalone_shirt_blouse_enabled:
        clarification=(ROOT / "backend/app/data/office/shirt_layer_clarification.txt").read_text(encoding="utf-8").strip()
        prompts={variant:prompt+"\n\n"+clarification for variant,prompt in prompts.items()}
    if alternative_search_enabled:
        clarification=(ROOT / "backend/app/data/office/alternative_search_clarification.txt").read_text(encoding="utf-8").strip()
        prompts={variant:prompt.replace("Не повторяй тип или категорию.", "Не повторяй один и тот же тип внутри роли; повтор категории используется для альтернатив.")+"\n\n"+clarification for variant,prompt in prompts.items()}
    first = rng.choice(["A", "B"])
    for index, row in enumerate(read(HERE / "inputs.json")["scenarios"]):
        case = row["input"]
        ident = case["id"]
        arms = [first, "B" if first == "A" else "A"]
        if index % 2:
            arms.reverse()
        order.extend({"scenario": ident, "variant": v} for v in arms)
        display = ["A", "B"]
        rng.shuffle(display)
        key[ident] = dict(zip(("1", "2"), display))
        for variant in ("A", "B"):
            trial = run / "private" / ident / variant
            write(trial / "input.json", case)
            (trial / "system_prompt.txt").write_text(prompts[variant], encoding="utf-8", newline="\n")
            write(trial / "state.json", {stage: {"status": "not_run"} for stage in STAGES})
    write(run / "private/manifest.json", {
        "schema_version": 1, "created_at": now(), "commit": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
        "hashes": source_hashes(), "execution_order": order, "model": os.getenv("OFFICE_AB_GIGACHAT_MODEL"),
        "system_prompt_sha256": {variant: hashlib.sha256(prompt.encode()).hexdigest() for variant, prompt in prompts.items()},
        "settings": {"catalog": "yandex_market", "region": 35, "brand_pool_sha": POOL_SHA, "brand_size_gender_filters": True,
                     "interval_min": 5, "interval_max": 5, "search_limit": 20, "page_limit": 3, "outfit_count": 3,
                     "brand_filter": True, "context_brand_filter": False,
                     "model_interprets_request": False,
                     "allow_unknown_unit_contents": False,
                     "allow_unknown_gender_after_filter": False,
                     "legacy_budget": False, "diagnostic_constraint_transfer": False,
                     "clean_service_tokens": False, "open_query_types": False,
                     "optional_cotton_fraction": False,
                     "repair_missing_categories": False,
                     "localize_season": False,
                     "season_relevance_enabled": season_relevance_enabled,
                     "iteration3_enabled": iteration3_enabled,
                     "plan_review_enabled": plan_review_enabled,
                     "card_sizes_enabled": card_sizes_enabled,
                     "standalone_shirt_blouse_enabled": standalone_shirt_blouse_enabled,
                     "alternative_search_enabled": alternative_search_enabled,
                     "localize_style": localize_style,
                     "stop_on_guard_exclusion": False,
                     "reviews": "none", "collage": "cards", "ml_url": ML_URL, "fit_backend": "b2"},
        "dependencies": {p.metadata["Name"]: p.version for p in importlib.metadata.distributions() if p.metadata["Name"]},
        "protocol": "office-v0.1.3; H0 frozen O01–O06; H4 still requires authorization",
    })
    write(run / "private/blind_key.json", key)
    write(run / "private/market_budget.json", {"http_count": 0, "stop_reason": None})


def configure(manifest):
    settings = manifest.get("settings", {})
    interval_min = settings.get("interval_min", 5)
    interval_max = settings.get("interval_max", interval_min)
    os.environ.update({"DATABASE_URL": "sqlite+aiosqlite:///:memory:", "APP_ENV": "development", "DEBUG": "false",
                       "JWT_SECRET": "local-office-trace", "SMTP_USER": "", "SMTP_PASSWORD": "", "SMTP_FROM": "local@example.invalid",
                       "GIGACHAT_CREDENTIALS": os.getenv("OFFICE_AB_GIGACHAT_CREDENTIALS", "unused-local"),
                       "GIGACHAT_MODEL": manifest["model"] or "unused-local", "CATALOG_PROVIDER": "yandex_market",
                       "OFFICE_V013_ENABLED": "true", "YANDEX_BRAND_FILTER_ENABLED": str(settings.get("brand_filter", True)).lower(), "YANDEX_SIZE_FILTER_ENABLED": "true",
                       "YANDEX_CONTEXT_BRAND_FILTER_ENABLED": str(settings.get("context_brand_filter", False)).lower(),
                       "OFFICE_EXPERIMENT_MODEL_INTERPRETS_REQUEST": str(settings.get("model_interprets_request", False)).lower(),
                       "OFFICE_EXPERIMENT_ALLOW_UNKNOWN_UNIT_CONTENTS": str(settings.get("allow_unknown_unit_contents", False)).lower(),
                       "OFFICE_EXPERIMENT_ALLOW_UNKNOWN_GENDER_AFTER_FILTER": str(settings.get("allow_unknown_gender_after_filter", False)).lower(),
                       "OFFICE_EXPERIMENT_LEGACY_BUDGET": str(settings.get("legacy_budget", False)).lower(),
                       "OFFICE_EXPERIMENT_DIAGNOSTIC_CONSTRAINT_TRANSFER": str(settings.get("diagnostic_constraint_transfer", False)).lower(),
                       "OFFICE_EXPERIMENT_CLEAN_SERVICE_TOKENS": str(settings.get("clean_service_tokens", False)).lower(),
                       "OFFICE_EXPERIMENT_OPEN_QUERY_TYPES": str(settings.get("open_query_types", False)).lower(),
                       "OFFICE_EXPERIMENT_OPTIONAL_COTTON_FRACTION": str(settings.get("optional_cotton_fraction", False)).lower(),
                       "OFFICE_EXPERIMENT_REPAIR_MISSING_CATEGORIES": str(settings.get("repair_missing_categories", False)).lower(),
                       "OFFICE_EXPERIMENT_LOCALIZE_SEASON": str(settings.get("localize_season", False)).lower(),
                       "YANDEX_SEASON_RELEVANCE_ENABLED": str(settings.get("season_relevance_enabled", False)).lower(),
                       "YANDEX_DEFERRED_RETRY_ENABLED": str(settings.get("deferred_retry_enabled", False)).lower(),
                       "YANDEX_DEFERRED_RETRY_INITIAL_SECONDS": str(settings.get("deferred_retry_initial_seconds", 30)),
                       "YANDEX_DEFERRED_RETRY_STEP_SECONDS": str(settings.get("deferred_retry_step_seconds", 15)),
                       "OFFICE_EXPERIMENT_ITERATION3_ENABLED": str(settings.get("iteration3_enabled", False)).lower(),
                       "OFFICE_EXPERIMENT_PLAN_REVIEW_ENABLED": str(settings.get("plan_review_enabled", False)).lower(),
                       "OFFICE_EXPERIMENT_CARD_SIZES_ENABLED": str(settings.get("card_sizes_enabled", False)).lower(),
                       "OFFICE_EXPERIMENT_STANDALONE_SHIRT_BLOUSE_ENABLED": str(settings.get("standalone_shirt_blouse_enabled", False)).lower(),
                       "OFFICE_EXPERIMENT_WALK_ENABLED": str(settings.get("walk_enabled", False)).lower(),
                       "OFFICE_EXPERIMENT_ALTERNATIVE_SEARCH_ENABLED": str(settings.get("alternative_search_enabled", False)).lower(),
                       "OFFICE_EXPERIMENT_LOCALIZE_STYLE": str(settings.get("localize_style", False)).lower(),
                       "YANDEX_GENDER_FILTER_ENABLED": "true", "REVIEWS_PROVIDER": "none", "POLZA_API_KEY": "",
                       "BHAPI_WB_TOKEN": "", "MPDOWN_API_KEY": "", "APIFY_API_TOKEN": "", "OUTFIT_RESULTS_LAYOUT": "cards",
                       "FASHION_CLIP_URL": ML_URL, "SIZE_SHIFT_URL": ML_URL, "OUTFIT_COUNT": "3", "MARKETPLACE_MAX_SEARCHES": "6",
                       "MARKETPLACE_SEARCH_LIMIT": "20", "YANDEX_SEARCH_MAX_PAGES": "3", "YANDEX_REQUEST_INTERVAL_SECONDS": str(interval_min),
                       "YANDEX_REQUEST_INTERVAL_MAX_SECONDS": str(interval_max), "FASHION_CLIP_TIMEOUT_SECONDS": "60", "SIZE_SHIFT_TIMEOUT_SECONDS": "60"})
    sys.path.insert(0, str(ROOT / "backend"))


class Boundary(BaseException):
    """Intentionally stop after a persisted stage, outside pipeline error handling."""


class GuardPause(BaseException):
    """Pause the experiment as soon as the Backend excludes a retrieved card."""


class NoCatalog:
    async def search_products(self, *_args, **_kwargs):
        raise Boundary()


class NoML:
    async def create_outfits(self, _request):
        raise Boundary()


class NoLLM:
    def generate_office_plan(self, *_args):
        raise RuntimeError("The persisted plan is missing; no live fallback")


class MarketStop(RuntimeError):
    pass


class MarketBudget:
    def __init__(self, run, limit, interval_seconds=5, *, deferred_retry_enabled=False):
        self.deferred_retry_enabled = deferred_retry_enabled
        self.path = run / "private/market_budget.json"
        self.state = read(self.path)
        self.limit = limit
        self.interval_seconds = interval_seconds
        self.last_request = 0
        self.trial = None

    def stop(self, reason):
        self.state["stop_reason"] = reason
        write(self.path, self.state)
        raise MarketStop(reason)

    def intercept(self, original):
        from app.services.office import trace
        from scripts.office_market_p0_p2 import region_context, CAPTCHA_MARKERS

        def send(session, request, **kwargs):
            if self.state["stop_reason"]:
                raise MarketStop(self.state["stop_reason"])
            if self.state["http_count"] >= self.limit:
                self.stop("approved_http_limit")
            url = urlsplit(request.url)
            if url.scheme != "https" or url.hostname != "market.yandex.ru" or url.path.rstrip("/") in {"/captcha", "/showcaptcha"}:
                self.stop("unexpected_host_or_captcha")
            time.sleep(max(0, self.interval_seconds - (time.monotonic() - self.last_request)))
            self.state["http_count"] += 1
            attempt = self.state["http_count"]
            write(self.path, self.state)
            self.last_request = time.monotonic()
            trace.record("market", "http_request", http_attempt=attempt, method=request.method,
                         url=request.url, path=url.path, query=parse_qsl(url.query, keep_blank_values=True))
            try:
                response = original(session, request, **{**kwargs, "allow_redirects": False})
                raw = response.content
                body = raw.decode("utf-8", errors="replace")
                path = self.trial / "raw_market" / f"{attempt:06}.html"
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(raw)
                redirect_target = None
                location = response.headers.get("Location")
                if 300 <= response.status_code < 400 and location:
                    try:
                        target = urlsplit(urljoin(request.url, location))
                        redirect_target = {"scheme": target.scheme, "host": target.hostname, "path": target.path,
                                           "query_parameter_names": [key for key, _ in parse_qsl(target.query, keep_blank_values=True)]}
                    except ValueError:
                        redirect_target = {"status": "unparseable_location"}
                trace.record("market", "http_response", http_attempt=attempt, status=response.status_code,
                             raw_file=str(path.relative_to(self.trial)), sha256=sha(path), region=region_context(body),
                             redirect_target=redirect_target,
                             elapsed_ms=round((time.monotonic() - self.last_request)*1000, 2))
                is_captcha_redirect = (
                    redirect_target is not None and redirect_target.get("scheme") == "https"
                    and redirect_target.get("host") == "market.yandex.ru"
                    and redirect_target.get("path", "").rstrip("/") in {"/captcha", "/showcaptcha"}
                )
                adapter_captcha_body = any(marker in body[:5000] for marker in (
                    "Вы не робот?", "Are you not a robot?", "Please confirm that you are not a robot"))
                if self.deferred_retry_enabled and (is_captcha_redirect or (response.status_code == 200 and adapter_captcha_body) or response.status_code == 429):
                    # Return the original challenge/limited response without following any redirect.
                    # The application's existing backoff controls the next ordinary request.
                    trace.record("market", "deferred_retry_delegated", http_attempt=attempt,
                                 status=response.status_code, reason="rate_limit" if response.status_code == 429 else "captcha")
                    return response
                if response.status_code in (403, 429) or 300 <= response.status_code < 400 or any(m in body[:5000] for m in CAPTCHA_MARKERS):
                    self.stop("access_blocked_or_redirect")
                if response.status_code == 200 and region_context(body)["region_id"] != 35:
                    self.stop("region_unverified")
                return response
            except Exception as exc:
                trace.record("market", "http_error", http_attempt=attempt, error_type=type(exc).__name__, stop_reason=self.state["stop_reason"])
                raise
        return send


class LiveCatalog:
    def __init__(self, trial, interval_min=5, interval_max=5, allow_unknown_gender_after_filter=False, brand_filter=True):
        from app.services.marketplaces.yandex_market import YandexMarketMarketplace
        from app.services.marketplaces.brand_registry import load_yandex_brand_allowlist
        from app.services.marketplaces.yandex_size_registry import load_yandex_size_registry
        from app.services.marketplaces.yandex_gender_registry import load_yandex_gender_registry

        data = ROOT / "backend/app/data"
        registry = load_yandex_brand_allowlist(data / "brand_registry.json")
        self.trial = trial
        self.calls = []
        self.last_search_coverage = None
        self.markets = {}
        for name, rows in read(HERE / "brand_pools.json")["brand_pools"].items():
            brands = {row["label"]: row["id"] for row in rows}
            if any(registry.get(label) != ident for label, ident in brands.items()):
                raise ValueError("Frozen H0 pool differs from current registry")
            self.markets[name] = YandexMarketMarketplace(allowed_brands=brands if brand_filter else None,
                size_registry=load_yandex_size_registry(data / "yandex_size_registry.json"),
                gender_registry=load_yandex_gender_registry(data / "yandex_gender_registry.json"),
                office_contract_enabled=True, allow_unknown_gender_after_filter=allow_unknown_gender_after_filter, min_request_interval_seconds=interval_min, max_request_interval_seconds=interval_max,
                search_limit=20, max_search_pages=3)

    async def search_products(self, query, **options):
        market = self.markets[POOL[options["fallback_category"]]]
        entry = {"query": query, "options": {k:v for k,v in options.items() if k!="diversity_eligibility"}}
        try:
            result = await market.search_products(query, **options)
            entry["products"] = result
            return result
        except Exception as error:
            entry["error_type"] = type(error).__name__
            raise
        finally:
            self.last_search_coverage = market.last_search_coverage
            entry["coverage"] = self.last_search_coverage
            self.calls.append(entry)
            write(self.trial / "market_calls.json", self.calls)


class ReplayCatalog:
    def __init__(self, calls):
        self.calls = calls
        self.index = 0
        self.last_search_coverage = None

    async def search_products(self, query, **options):
        if self.index == len(self.calls):
            raise RuntimeError("Replay missing a Market call")
        entry = self.calls[self.index]
        self.index += 1
        if entry["query"] != query or entry["options"] != {k:v for k,v in options.items() if k!="diversity_eligibility"} or "error_type" in entry:
            raise RuntimeError("Replay differs from actual Market request")
        self.last_search_coverage = entry["coverage"]
        return entry["products"]


def confirmed_total(contract, rank, items):
    assembler = (contract or {}).get("assembler", {})
    original = next((row["original_rank"] for row in assembler.get("preference_order", []) if row["output_rank"] == rank), rank)
    ids = {item["product_id"] for item in items}
    matched = [check.get("total_minor") for outfit, check in zip(
        assembler.get("response", {}).get("outfits", []), (contract or {}).get("final_checks", []))
        if outfit["rank"] == original and {item["product_id"] for item in outfit["items"]} == ids and check["state"] == "READY"]
    return matched[0] if len(matched) == 1 else None


async def pipeline_stage(trial, variant, stage, catalog, *, planner=None, ml=None, fit=None, stop_on_guard_exclusion=False):
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.types import JSON
    from app.models import Base, User, Profile, Generation, GenerationSearchItem, Product, Outfit, OutfitItem
    from app.services import generation_pipeline as pipeline
    from app.services.marketplaces.providers import NoReviews
    from app.services.office import trace

    @compiles(JSONB, "sqlite")
    def jsonb_sqlite(_element, compiler, **kwargs):
        return compiler.visit_JSON(JSON(), **kwargs)

    db_path = trial / "generation.sqlite"
    if (stage == "plans") == db_path.exists():
        raise RuntimeError("Unexpected trial database state")
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    pipeline.settings.office_v013_prompt_variant = variant
    started = time.monotonic()
    output = {"status": "failed", "outfits": [], "error_type": None}
    try:
        if stage == "plans":
            case = read(trial / "input.json")
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with sessions() as db:
                user = User(email="office-trace@example.invalid", password_hash="synthetic")
                db.add(user)
                await db.flush()
                db.add(Profile(user_id=user.id, **case["profile"]))
                generation = Generation(user_id=user.id, **case["generation"])
                db.add(generation)
                await db.commit()
                generation_id = generation.id
                write(trial / "generation.json", {"generation_id": str(generation_id)})
        else:
            from uuid import UUID
            generation_id = UUID(read(trial / "generation.json")["generation_id"])
        def observe(event):
            append(trial / f"{stage}.jsonl", event)
            if not stop_on_guard_exclusion or event["event"]!="guard_decisions":return
            excluded=[check["sku"] for check in event["checks"]
                      if (check.get("assessment") or check).get("state")!="ELIGIBLE"]
            if excluded:
                pause={"at":now(),"stage":"backend","event":"guard_pause","role":event.get("role"),
                       "search_attempt":event.get("search_attempt"),"source_query_id":event.get("source_query_id"),"excluded_skus":excluded}
                append(trial / f"{stage}.jsonl",pause)
                write(trial / "guard_pause.json",pause)
                raise GuardPause()
        with trace.observe(observe), trace.scope(generation_id=str(generation_id)), \
                patch.object(pipeline, "AsyncSessionLocal", sessions), \
                patch.object(pipeline, "GigaChatService", planner or (pipeline.GigaChatService if stage == "plans" else NoLLM)), \
                patch.object(pipeline, "FashionClipClient", ml or (pipeline.FashionClipClient if stage == "outfits" else NoML)), \
                patch.object(pipeline, "SizeShiftClient", fit or pipeline.SizeShiftClient):
            try:
                await pipeline.GenerationPipeline()._run(generation_id, SimpleNamespace(catalog=catalog, reviews=NoReviews()))
                output["status"] = "completed"
            except Boundary:
                output["status"] = "ready_for_next_stage"
            except GuardPause:
                output["status"] = "paused"
            except Exception as error:
                output["error_type"] = type(error).__name__
        async with sessions() as db:
            generation = await db.get(Generation, generation_id)
            output.update(generation_id=str(generation_id), backend_status=generation.status,
                          error_code=generation.error_code, error_details=generation.error_details, contract=generation.office_contract)
            output["search_items"] = [{"id": str(row.id), "item_type": row.item_type, "category": row.category, "search_query": row.search_query}
                                      for row in (await db.scalars(select(GenerationSearchItem).where(GenerationSearchItem.generation_id == generation_id))).all()]
            for outfit in (await db.scalars(select(Outfit).where(Outfit.generation_id == generation_id).order_by(Outfit.rank))).all():
                items = []
                for item in (await db.scalars(select(OutfitItem).where(OutfitItem.outfit_id == outfit.id).order_by(OutfitItem.position))).all():
                    product = await db.get(Product, item.product_id)
                    items.append({"sku": str(product.external_id), "product_id": str(product.id), "name": item.name, "brand": item.brand,
                                  "category": item.category, "price": item.price, "image_url": item.image, "product_url": item.url,
                                  "available_sizes": item.available_sizes, "recommended_size": item.recommended_size,
                                  "fit_status": item.fit_status, "score": item.score})
                output["outfits"].append({"rank": outfit.rank, "price": outfit.total_price, "score": outfit.score, "items": items,
                                          "confirmed_total_minor": confirmed_total(generation.office_contract, outfit.rank, items)})
        if stage == "outfits" and isinstance(catalog, ReplayCatalog) and catalog.index != len(catalog.calls):
            output.update(status="failed", error_type="ReplayIncomplete")
    finally:
        await engine.dispose()
    output["elapsed_ms"] = round((time.monotonic() - started)*1000, 2)
    write(trial / f"{stage}_result.json", output)
    return output


def run_stage(run, stage, max_http):
    import requests
    manifest = read(run / "private/manifest.json")
    if manifest["hashes"] != source_hashes():
        raise RuntimeError("Frozen source files changed")
    for row in read(HERE / "inputs.json")["scenarios"]:
        case = row["input"]
        for variant in ("A", "B"):
            trial = run / "private" / case["id"] / variant
            if read(trial / "input.json") != case or sha(trial / "system_prompt.txt") != manifest["system_prompt_sha256"][variant]:
                raise RuntimeError("Frozen paired inputs changed")
    if stage == "plans" and (not manifest["model"] or manifest["model"] != os.getenv("OFFICE_AB_GIGACHAT_MODEL") or not os.getenv("OFFICE_AB_GIGACHAT_CREDENTIALS")):
        raise RuntimeError("Configure the approved GigaChat model and local credential before plans")
    if stage == "outfits" and not (run / "private/ml_launch.json").exists():
        raise RuntimeError("Start the isolated ML service for this run first")
    if stage == "outfits":
        with requests.Session() as session:
            session.trust_env = False
            health = session.get(ML_URL + "/health", timeout=3)
        if health.status_code != 200 or health.json() != {"status": "ok", "mode": "pretrained", "fit_backend": "b2"}:
            raise RuntimeError("Local frozen FashionCLIP/B2 service is not ready")
    configure(manifest)
    interval_min = manifest.get("settings", {}).get("interval_min", 5)
    interval_max = manifest.get("settings", {}).get("interval_max", interval_min)
    budget = MarketBudget(run, max_http, interval_min) if stage == "market" else None
    for entry in manifest["execution_order"]:
        trial = run / "private" / entry["scenario"] / entry["variant"]
        state = read(trial / "state.json")
        if state[stage]["status"] != "not_run":
            continue
        previous = STAGES.index(stage) - 1
        if previous >= 0 and state[STAGES[previous]]["status"] != "ready_for_next_stage":
            state[stage] = {"status": "not_run", "reason": "previous_stage_not_ready"}
            write(trial / "state.json", state)
            continue
        if budget and budget.state["stop_reason"]:
            state[stage] = {"status": "not_run", "reason": budget.state["stop_reason"]}
            write(trial / "state.json", state)
            continue
        state[stage] = {"status": "running", "started_at": now()}
        write(trial / "state.json", state)
        try:
            if stage == "plans":
                result = asyncio.run(pipeline_stage(trial, entry["variant"], stage, NoCatalog()))
            elif stage == "market":
                budget.trial = trial
                with patch.object(requests.sessions.Session, "send", budget.intercept(requests.sessions.Session.send)):
                    result = asyncio.run(pipeline_stage(trial, entry["variant"], stage, LiveCatalog(trial, interval_min, interval_max, manifest["settings"].get("allow_unknown_gender_after_filter", False), manifest["settings"].get("brand_filter", True))))
            else:
                result = asyncio.run(pipeline_stage(trial, entry["variant"], stage, ReplayCatalog(read(trial / "market_calls.json"))))
            state[stage] = {"status": result["status"], "error_type": result["error_type"], "finished_at": now()}
        except Exception as error:
            state[stage] = {"status": "failed", "error_type": type(error).__name__, "finished_at": now()}
        write(trial / "state.json", state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("init", *STAGES, "report", "images"))
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--approve", action="store_true", help="Explicit approval for a live stage")
    parser.add_argument("--max-http", type=int)
    parser.add_argument("--iteration3", action="store_true")
    parser.add_argument("--plan-review", action="store_true")
    parser.add_argument("--card-sizes", action="store_true")
    parser.add_argument("--shirt-blouse", action="store_true")
    parser.add_argument("--alternative-search", action="store_true")
    parser.add_argument("--season-relevance", action="store_true", help="Freeze season relevance in a newly initialized manifest")
    args = parser.parse_args()
    run = args.run.resolve()
    if args.stage == "init":
        initialize(run, season_relevance_enabled=args.season_relevance, iteration3_enabled=args.iteration3, plan_review_enabled=args.plan_review, card_sizes_enabled=args.card_sizes, standalone_shirt_blouse_enabled=args.shirt_blouse,alternative_search_enabled=args.alternative_search)
    elif args.stage == "report":
        from reports import render
        render(run)
    elif not args.approve:
        parser.error("Live stage requires explicit approval")
    elif args.stage in ("market", "images") and (args.max_http is None or args.max_http <= 0):
        parser.error("An approved positive cumulative HTTP ceiling is required")
    elif args.stage == "images":
        from reports import archive_images
        archive_images(run, args.max_http)
    else:
        run_stage(run, args.stage, args.max_http)


if __name__ == "__main__":
    main()
