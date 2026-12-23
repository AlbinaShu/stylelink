"""Network-free trace integration smoke; all test products and scores are synthetic."""
import asyncio
import csv
import hashlib
import io
import json
import tempfile
import sys
from pathlib import Path
from types import SimpleNamespace

import stand
from reports import events, render, url_digest


async def exercise(run):
    stand.configure({"model": "synthetic-only"})
    sys.path.insert(0, str(stand.ROOT / "backend/tests"))
    from app.services.gigachat import GigaChatService
    from app.services.office import trace
    from app.services.office.context import build_task
    from app.services.office.plan import validate_plan
    from app.schemas.fashion_clip import FashionClipResponse, FashionClipOutfit, FashionClipOutfitItem
    from app.schemas.size_shift import SizeShiftResponse
    from test_office_v013_regression import candidate

    plan_items = [{"item_type": name, "category": role, "search_query": name}
                  for name, role in (("блузка", "top"), ("брюки", "bottom"), ("туфли", "shoes"))]
    raw = json.dumps({"items": plan_items}, ensure_ascii=False)
    rejected_raw = '{"items":[]}'

    def planner(content):
        service = GigaChatService.__new__(GigaChatService)
        service.client = SimpleNamespace(chat_parse=lambda *args, **kwargs: (SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))]), None))
        return service

    # Valid A: preflight -> actual office guard -> recorded replay -> final guards.
    trial = run / "private/O01/A"
    result = await stand.pipeline_stage(trial, "A", "plans", stand.NoCatalog(), planner=lambda: planner(raw))
    assert result["status"] == "ready_for_next_stage", result
    assert any(e["event"] == "response" and e["raw_content"] == raw for e in events(trial, "plans"))
    stand.write(trial / "state.json", {"plans": {"status": result["status"]}, "market": {"status": "not_run"}, "outfits": {"status": "not_run"}})
    from uuid import UUID
    input_values = stand.read(trial / "input.json")["generation"]
    task = build_task(SimpleNamespace(id=UUID(result["generation_id"]), **input_values))
    validated = validate_plan(raw, task)
    assert validated.allow_http
    slots = {slot.role_id: slot for slot in validated.manifest.slots}

    class Catalog:
        def __init__(self):
            self.calls = []
            self.last_search_coverage = {"complete": False, "pages": [{"total": 2}], "unknown": 0, "rejected": 0}

        async def search_products(self, query, **options):
            role = options["fallback_category"]
            sku = {"top": 101, "bottom": 102, "shoes": 103}[role]
            size = options["target_size"]
            products = []
            for ident in (sku, sku + 100):
                proof = candidate(slots[role], ident, price=1000, overrides={"variant_sizes": [size]}, drop=() if ident == sku else ("unit_contents",))
                p = {"marketplace": "yandex_market", "external_id": ident, "name": query, "category": role,
                     "price": 1000, "sizes": [size], "image_url": "https://example.invalid/photo", "product_url": f"https://market.yandex.ru/card/item/{ident}",
                     "brand": "synthetic", "raw_data": {"office_facts": [f.__dict__ for f in proof.facts]}}
                trace.record("market", "card_parsed", sku=str(ident), url=p["product_url"], product=p, attributes=[], json_ld=[])
                trace.record("market", "card_decision", sku=str(ident), url=p["product_url"], decision="retained")
                products.append(p)
            self.calls.append({"query": query, "options": options, "products": products, "coverage": self.last_search_coverage})
            return products

    catalog = Catalog()
    result = await stand.pipeline_stage(trial, "A", "market", catalog)
    assert result["status"] == "ready_for_next_stage", result
    assert len(result["contract"]["submitted"]) == 3
    assert len(result["contract"]["candidate_checks"]) == 6
    stand.write(trial / "market_calls.json", catalog.calls)

    async def ml(request):
        actual = [FashionClipOutfitItem(product_id=p.product_id, category=p.category, position=i, score=0.8) for i, p in enumerate(request.products, 1)]
        return FashionClipResponse(generation_id=request.generation_id, outfits=[FashionClipOutfit(rank=1, items=actual, score=0.8), FashionClipOutfit(rank=2, items=actual[:2], score=0.9)])

    async def fit(request):
        return SizeShiftResponse(generation_id=request.generation_id, predictions=[])

    replay = stand.ReplayCatalog(catalog.calls)
    result = await stand.pipeline_stage(trial, "A", "outfits", replay, ml=lambda: SimpleNamespace(create_outfits=ml), fit=lambda: SimpleNamespace(predict=fit))
    assert result["status"] == "completed" and len(result["outfits"]) == 1, result
    assert result["outfits"][0]["confirmed_total_minor"] == 300000
    assert result["contract"]["outcome"]["request_state"] == "READY"
    assert len(result["contract"]["final_checks"]) == 2 and replay.index == len(catalog.calls)
    stand.write(trial / "state.json", {"plans": {"status": "ready_for_next_stage"}, "market": {"status": "ready_for_next_stage"}, "outfits": {"status": "completed"}})
    # Rejected B must appear in both reports, with raw answer only in the private report.
    trial = run / "private/O01/B"
    rejected = await stand.pipeline_stage(trial, "B", "plans", stand.NoCatalog(), planner=lambda: planner(rejected_raw))
    assert rejected["status"] == "failed" and rejected["contract"]["plan"]["allow_http"] is False
    stand.write(trial / "state.json", {"plans": {"status": "failed"}, "market": {"status": "not_run"}, "outfits": {"status": "not_run"}})
    from PIL import Image
    binary = io.BytesIO()
    Image.new("RGB", (4, 4), (40, 60, 80)).save(binary, format="PNG")
    content = binary.getvalue()
    name = hashlib.sha256(content).hexdigest()
    folder = run / "private/ml_trace/images" / url_digest("https://example.invalid/photo")
    folder.mkdir(parents=True)
    (folder / f"{name}.image").write_bytes(content)
    render(run)
    summary = stand.read(run / "technical_report/summary.json")
    assert len(summary) == 12
    assert len(stand.read(run / "technical_report/O01_A_products.json")) == 6
    with (run / "blind_report/ratings.csv").open(encoding="utf-8-sig", newline="") as stream:
        assert len(list(csv.reader(stream, delimiter=";"))) == 37
    public = (run / "blind_report/index.html").read_text(encoding="utf-8")
    assert "Нет результата" in public and "synthetic" in public and "PLAN_INVALID" not in public
    assert "O01_A" not in public and "blind_key" not in public and "raw_content" not in public
    assert (run / "blind_report/assets" / f"{name}.png").read_bytes() == content
    assert "https://example.invalid/photo" not in public
    assert stand.read(run / "blind_report/screenshots.json")["O01"]["status"] in {"captured", "unavailable"}
    print("PASS: staged real Backend, positive outfit, rejected plan, six candidate decisions, replay, 12 technical arms and 36 blind rating rows")


def budget_test(run):
    import requests
    from app.services.office import trace
    budget = stand.MarketBudget(run, 1)
    budget.trial = run / "private/O02/A"
    request = requests.Request("GET", "https://market.yandex.ru/search", params=[("glfilter", "1:2"), ("glfilter", "3:4")]).prepare()
    response = requests.Response()
    response.status_code = 200
    response._content = b'{"GLOBAL_DELIVERY_POINT":{"regionId":35}}'
    log = []
    with trace.observe(log.append):
        send = budget.intercept(lambda *args, **kwargs: response)
        assert send(None, request) is response
        try:
            send(None, request)
            raise AssertionError("second HTTP attempt allowed")
        except stand.MarketStop:
            pass
    assert log[0]["query"] == [("glfilter", "1:2"), ("glfilter", "3:4")]
    assert budget.state["http_count"] == 1
    print("PASS: actual repeated structured parameters and bounded mock HTTP")

    redirect_run = run / "redirect_test"
    stand.write(redirect_run / "private/market_budget.json", {"http_count": 0, "stop_reason": None})
    redirect_budget = stand.MarketBudget(redirect_run, 1)
    redirect_budget.trial = redirect_run / "private"
    redirect = requests.Response()
    redirect.status_code = 302
    redirect._content = b""
    redirect.headers["Location"] = "/showcaptcha?challenge=example-test-token"
    redirect_log = []
    with trace.observe(redirect_log.append):
        send = redirect_budget.intercept(lambda *args, **kwargs: redirect)
        try:
            send(None, request)
            raise AssertionError("redirect was not stopped")
        except stand.MarketStop:
            pass
    response = next(event for event in redirect_log if event["event"] == "http_response")
    assert response["redirect_target"] == {"scheme": "https", "host": "market.yandex.ru", "path": "/showcaptcha", "query_parameter_names": ["challenge"]}
    assert "example-test-token" not in str(redirect_log)
    assert redirect_budget.state["http_count"] == 1 and redirect_budget.state["stop_reason"] == "access_blocked_or_redirect"
    print("PASS: 302 destination recorded and redirect not followed")



async def deferred_budget_test(run):
    """The diagnostic capture must allow the application's own retry policy."""
    import requests
    from unittest.mock import AsyncMock, patch
    from app.services.marketplaces import yandex_market as module
    from app.services.office import trace

    stand.write(run / "private/market_budget.json", {"http_count": 0, "stop_reason": None})
    budget = stand.MarketBudget(run, 4, deferred_retry_enabled=True)
    budget.trial = run / "private"
    market = module.YandexMarketMarketplace(deferred_retry_enabled=True)
    url = market.SEARCH_URL
    params = {"text": "блузка", "page": 2, "glfilter": ["14805991:14805993"]}
    prepared = requests.Request("GET", url, params=params).prepare()
    challenge = requests.Response()
    challenge.status_code = 302
    challenge.url = prepared.url
    challenge.headers["Location"] = "/showcaptcha?challenge=fixture"
    challenge._content = b""
    success = requests.Response()
    success.status_code = 200
    success.url = prepared.url
    success._content = b'{"GLOBAL_DELIVERY_POINT":{"regionId":35}}'
    forbidden = requests.Response()
    forbidden.status_code = 403
    forbidden.url = prepared.url
    forbidden._content = b""
    replies = iter([challenge, challenge, success, forbidden])
    calls = []
    def original(_session, request, **kwargs):
        calls.append(request.url)
        assert kwargs["allow_redirects"] is False
        return next(replies)
    send = budget.intercept(original)
    def get(url, params=None, **kwargs):
        return send(None, requests.Request("GET", url, params=params).prepare(), **kwargs)
    log = []
    with trace.observe(log.append), patch.object(stand.time, "sleep"), patch.object(module.requests, "get", side_effect=get), patch.object(market, "_wait_for_rate_limit", AsyncMock()), patch.object(module.asyncio, "sleep", AsyncMock()) as sleep:
        assert await market._get_html(url, params) == success._content.decode()
        assert [call.args[0] for call in sleep.await_args_list] == [30, 45]
        assert budget.state["stop_reason"] is None
        try:
            await market._get_html(url, params)
            raise AssertionError("403 was not stopped")
        except stand.MarketStop:
            pass
    assert calls == [prepared.url] * 4
    assert sum(e["event"] == "deferred_retry_delegated" for e in log) == 2
    assert budget.state["stop_reason"] == "access_blocked_or_redirect"
    print("PASS: diagnostic delegates CAPTCHA response to existing 30/45 second retry; exact request preserved; 403 terminal")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="office-trace-smoke-") as temp:
        run = Path(temp) / "synthetic"
        stand.initialize(run, localize_style=False)
        asyncio.run(exercise(run))
        budget_test(run)
        asyncio.run(deferred_budget_test(run / "deferred_test"))
