import json
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.models.generation import Generation
from app.models.user import User
from app.schemas.ai import SearchItem, SearchItems
from app.services import generation_pipeline as pipeline
from app.services.generation_failures import failure_for_exception
from app.services.marketplaces.providers import ProviderError
from app.services.marketplaces.yandex_gender_registry import (
    card_gender_evidence, gender_filter_snapshots, evaluate_gender_evidence,
    load_yandex_gender_registry, resolve_gender_target,
)
from app.services.marketplaces.yandex_market import YandexMarketMarketplace


REGISTRY = Path(__file__).resolve().parents[1] / "app/data/yandex_gender_registry.json"


@pytest.fixture
def registry():
    return load_yandex_gender_registry(REGISTRY)


def search_page(page, ids, selected, *, total=50, has_next=True, snapshot=True, available=None):
    obj = {"visibleSearchResult": {"query": {"total": total, "page": page,
                                            "itemsPerPage": len(ids), "hasNextPage": has_next}}}
    if snapshot:
        obj["filters"] = [{"id": "14805991", "initialType": "enum", "name": "Пол", "Values": [
            {"id": value, "isChecked": value in selected} for value in (available if available is not None else ("14805992", "14805993", "14805994"))
        ]}]
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "".join(
        f'<a href="/card/item/{sku}"></a>' for sku in ids
    )


def card(sku, label=None, *, article=None, second_label=None):
    def group(value):
        attrs = [{"name": "Артикул Маркета", "value": str(article if article is not None else sku)}]
        if value is not None:
            attrs.append({"name": "Пол", "value": value})
        return {"groups": [{"name": "Общие характеристики", "specs": attrs}]}
    return json.dumps({"sku": sku, "widgets": {"@card/AboutFullSpecsListV2": {"/card/specs": {
        "specs": [{"specs": {"compact": group(label), "full": group(second_label if second_label is not None else label)}}]
    }}}}, ensure_ascii=False)


def product(body):
    sku = json.loads(body)["sku"]
    return {"marketplace": "yandex_market", "external_id": sku, "name": "Брюки", "brand": "SVESTA",
            "category": "bottom", "price": 2000, "sizes": ["54"],
            "image_url": "https://example.invalid/image", "product_url": f"https://market.yandex.ru/card/item/{sku}",
            "raw_data": {"brand_source": "json_ld"}}


@pytest.mark.parametrize("gender,expected", [("female", "14805991:14805993,14805994"),
                                            ("male", "14805991:14805992,14805994")])
def test_g01_verified_gender_mapping(registry, gender, expected):
    target = resolve_gender_target(gender, "офисные брюки")
    assert target.line == gender and target.source == "profile"
    for category in ("top", "bottom", "dress", "outerwear", "shoes", "accessory"):
        assert registry.filter_for(category, target.line) == expected


@pytest.mark.parametrize("prompt", ["Мужские брюки", "Для мужа", "Женская и мужская одежда", "Без мужских вещей", "Мужские брюки для себя", "Кроссовки унисекс"])
def test_g02_ambiguous_explicit_other_line_requires_clarification(prompt):
    with pytest.raises(ProviderError, match="yandex_gender_target_conflict"):
        resolve_gender_target("female", prompt)


def test_g02_explicit_line_unknown_profile_and_unisex():
    assert resolve_gender_target(None, "мужской образ").line == "male"
    assert resolve_gender_target("female", "унисекс").line == "unisex"
    assert resolve_gender_target(None, "офисные брюки").line is None
    deliberate = resolve_gender_target("female", "подбери мужской образ для себя")
    assert deliberate.line == "male" and deliberate.source == "explicit_user_request_for_self"


@pytest.mark.parametrize("label,article,second,expected", [
    ("женский", 1, None, "PASS"), ("мужской", 1, None, "REJECTED"),
    ("унисекс", 1, None, "PASS"), (None, 1, None, "UNVERIFIED"),
    ("женский", 9, None, "UNVERIFIED"), ("женский", 1, "мужской", "UNVERIFIED"),
    ("для девочек", 1, None, "REJECTED"),
])
def test_g03_g06_independent_card_attribute(label, article, second, expected):
    evidence = card_gender_evidence(card(1, label, article=article, second_label=second), 1)
    assert evaluate_gender_evidence(evidence, "female") == expected
    assert evaluate_gender_evidence(card_gender_evidence('мужской title /card/male/1', 1), "female") == "UNVERIFIED"


@pytest.mark.asyncio
async def test_g03_explicitly_neutral_category_fixture(registry, monkeypatch):
    # Synthetic neutral category only: the live clothing/accessory registry has no proven NA category.
    fixture = replace(registry, neutral_categories={"neutral": "verified neutral fixture"})
    market = YandexMarketMarketplace(gender_registry=fixture, search_limit=1)
    market._get_html = AsyncMock(side_effect=[search_page(1, [1], [], snapshot=False), card(1)])
    monkeypatch.setattr(market, "_parse_product_card", product)
    rows = await market.search_products("neutral", fallback_category="neutral")
    assert "glfilter" not in market._get_html.await_args_list[0].kwargs["params"]
    assert rows[0]["raw_data"]["gender_evidence"]["status"] == "NA"


@pytest.mark.asyncio
async def test_g04_g06_preserve_filters_and_only_accept_verified_skus(registry, monkeypatch):
    selected = ["14805993", "14805994"]
    market = YandexMarketMarketplace(allowed_brands={"SVESTA": "8456417"},
        size_registry={"clothing": {"54": "73979747:83728006"}, "shoes": {}},
        gender_registry=registry, search_limit=2, max_search_pages=2)
    market._get_html = AsyncMock(side_effect=[
        search_page(1, [1, 2], selected), card(1, "мужской"), card(2),
        search_page(2, [3, 4], selected, has_next=False), card(3, "женский"), card(4, "унисекс"),
    ])
    monkeypatch.setattr(market, "_parse_product_card", product)
    products = await market.search_products("офисные брюки", price_from=1000, price_to=3000,
        fallback_category="bottom", target_size="54", target_gender="female", gender_source="profile")
    assert [p["external_id"] for p in products] == [3, 4]
    assert all(p["raw_data"]["gender_evidence"]["status"] == "PASS" for p in products)
    calls = [c.kwargs["params"] for c in market._get_html.await_args_list if "params" in c.kwargs]
    assert [c["page"] for c in calls] == [1, 2]
    for c in calls:
        assert c["text"] == "офисные брюки"
        assert c["glfilter"] == ["7893318:8456417", "73979747:83728006", "14805991:14805993,14805994"]
        assert c["pricefrom"] == "1000" and c["priceto"] == "3000"


@pytest.mark.asyncio
@pytest.mark.parametrize("selected,snapshot", [(["14805992"], True), ([], False), (["14805993"], True)])
async def test_g05_filter_unconfirmed_blocks_before_cards(registry, selected, snapshot):
    market = YandexMarketMarketplace(gender_registry=registry)
    market._get_html = AsyncMock(return_value=search_page(1, [1], selected, snapshot=snapshot))
    with pytest.raises(ProviderError, match="yandex_gender_filter_unverified") as exc:
        await market.search_products("брюки", fallback_category="bottom", target_gender="female")
    assert market._get_html.await_count == 1
    assert failure_for_exception(exc.value, "searching_products") == "yandex_gender_filter_unverified"


@pytest.mark.asyncio
async def test_g05_unknown_mapping_and_target_never_issue_request(registry):
    market = YandexMarketMarketplace(gender_registry=registry)
    market._get_html = AsyncMock()
    with pytest.raises(ProviderError, match="yandex_gender_target_unknown"):
        await market.search_products("брюки", fallback_category="bottom")
    with pytest.raises(ProviderError, match="yandex_gender_mapping_unavailable"):
        await market.search_products("товар", fallback_category="unmapped", target_gender="female")
    market._get_html.assert_not_awaited()


def test_g05_registry_rejects_unconfirmed_ids(tmp_path):
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    registry["values"]["female"] = "123"
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(ProviderError, match="yandex_gender_mapping_unavailable"):
        load_yandex_gender_registry(path)


@pytest.mark.asyncio
async def test_g05_verified_empty_pool_and_unknown_are_distinct(registry, monkeypatch):
    market = YandexMarketMarketplace(gender_registry=registry, search_limit=1)
    selected = ["14805993", "14805994"]
    market._get_html = AsyncMock(return_value=search_page(1, [], selected, total=0, has_next=False))
    assert await market.search_products("брюки", fallback_category="bottom", target_gender="female") == []
    market._get_html = AsyncMock(side_effect=[search_page(1, [1], selected, has_next=False), card(1)])
    monkeypatch.setattr(market, "_parse_product_card", product)
    with pytest.raises(ProviderError, match="yandex_gender_evidence_unknown"):
        await market.search_products("брюки", fallback_category="bottom", target_gender="female")
    market._get_html = AsyncMock(side_effect=[search_page(1, [1], selected, has_next=True), card(1, "мужской")])
    with pytest.raises(ProviderError, match="yandex_gender_search_incomplete"):
        await market.search_products("брюки", fallback_category="bottom", target_gender="female")


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_g01_g04_pipeline_keeps_profile_line_on_all_price_fallbacks(db, monkeypatch, enabled):
    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(pipeline, "AsyncSessionLocal", session)
    monkeypatch.setattr(pipeline.settings, "catalog_provider", "yandex_market")
    monkeypatch.setattr(pipeline.settings, "yandex_gender_filter_enabled", enabled)
    monkeypatch.setattr(pipeline.settings, "yandex_size_filter_enabled", True)
    user = User(email="gender@example.invalid", password_hash="test")
    db.add(user)
    await db.flush()
    generation = Generation(user_id=user.id, budget=20000, gender="male", chest=108, waist=92,
                            hips=116, shoe_size=39, prompt="офисные брюки", status="created")
    db.add(generation)
    await db.commit()
    items = [SearchItem(item_type="брюки", category="bottom", search_query="офисные брюки")]
    monkeypatch.setattr(pipeline, "GigaChatService", lambda: SimpleNamespace(
        generate_search_items=lambda _: SearchItems(items=items)))
    catalog = SimpleNamespace(search_products=AsyncMock(return_value=[]))
    with pytest.raises(ProviderError, match="no_usable_products"):
        await pipeline.GenerationPipeline()._run(generation.id, SimpleNamespace(catalog=catalog))
    assert catalog.search_products.await_count == 4
    for call in catalog.search_products.await_args_list:
        assert call.args[0] == "офисные брюки"
        assert "target_size" in call.kwargs
        if enabled:
            assert call.kwargs["target_gender"] == "male"
            assert call.kwargs["gender_source"] == "profile"
        else:
            assert "target_gender" not in call.kwargs
    assert "price_from" not in catalog.search_products.await_args_list[-1].kwargs


@pytest.mark.asyncio
async def test_g02_pipeline_precheck_stops_before_planner_and_catalog(db, monkeypatch):
    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(pipeline, "AsyncSessionLocal", session)
    monkeypatch.setattr(pipeline.settings, "catalog_provider", "yandex_market")
    monkeypatch.setattr(pipeline.settings, "yandex_gender_filter_enabled", True)
    user = User(email="gender-conflict@example.invalid", password_hash="test")
    db.add(user)
    await db.flush()
    generation = Generation(user_id=user.id, gender="female", prompt="мужской образ", status="created")
    db.add(generation)
    await db.commit()
    planner = AsyncMock()
    monkeypatch.setattr(pipeline, "GigaChatService", planner)
    catalog = SimpleNamespace(search_products=AsyncMock())
    with pytest.raises(ProviderError, match="yandex_gender_target_conflict"):
        await pipeline.GenerationPipeline()._run(generation.id, SimpleNamespace(catalog=catalog))
    planner.assert_not_called()
    catalog.search_products.assert_not_awaited()
    assert generation.error_code == "yandex_gender_target_conflict"


def test_g07_selected_snapshot_contains_actual_marked_values_not_url(registry):
    doc = search_page(1, [], ["14805993", "14805994"])
    assert gender_filter_snapshots(doc, registry.filter_id) == [
        {"available": ["14805992", "14805993", "14805994"], "checked": ["14805993", "14805994"]}
    ]
    assert gender_filter_snapshots('glfilter=14805991:14805993,14805994', registry.filter_id) == []


def test_g07_recorded_live_facets_and_independent_sku_attributes(registry):
    fixture_path = Path(__file__).parent / "fixtures/yandex_gender_live_20261221.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert fixture["mapping_version"] == registry.version
    assert fixture["http_requests"] == {"search": 6, "card": 6, "total": 12, "http_200": 12}
    for case in fixture["live_cases"]:
        search = case["search"]
        doc = json.dumps({"filters": [search["facet_excerpt"]]}, ensure_ascii=False)
        assert gender_filter_snapshots(doc, registry.filter_id) == search["snapshots"]
        item = case["card"]
        evidence = card_gender_evidence(json.dumps(item["specs_excerpt"], ensure_ascii=False), item["sku"])
        assert evidence == item["evidence"]
        target = "male" if case["case"] == "male_bottom" else "female"
        assert evaluate_gender_evidence(evidence, target) == "PASS"
    combined = fixture["combined"]
    assert combined["search"]["snapshots"] == [{"available": ["14805993", "14805992"], "checked": ["14805993"]}]
    for item in combined["cards"]:
        evidence = card_gender_evidence(json.dumps(item["specs_excerpt"], ensure_ascii=False), item["sku"])
        assert evidence == item["evidence"] and evaluate_gender_evidence(evidence, "female") == "PASS"


@pytest.mark.asyncio
async def test_g05_live_facet_can_omit_optional_unisex_but_must_confirm_target(registry, monkeypatch):
    market = YandexMarketMarketplace(gender_registry=registry, search_limit=1)
    narrow_facet = search_page(1, [1], ["14805993"], available=["14805992", "14805993"])
    market._get_html = AsyncMock(side_effect=[narrow_facet, card(1, "женский")])
    monkeypatch.setattr(market, "_parse_product_card", product)
    rows = await market.search_products("брюки", fallback_category="bottom", target_gender="female")
    assert len(rows) == 1
    assert market._get_html.await_args_list[0].kwargs["params"]["glfilter"] == "14805991:14805993,14805994"
    market._get_html = AsyncMock(return_value=narrow_facet)
    with pytest.raises(ProviderError, match="yandex_gender_filter_unverified"):
        await market.search_products("брюки", fallback_category="bottom", target_gender="unisex")


@pytest.mark.asyncio
async def test_g04_http_retry_keeps_full_filter_parameters(registry, monkeypatch):
    from app.services.marketplaces import yandex_market as module

    market = YandexMarketMarketplace(gender_registry=registry)
    market.MAX_RETRIES = 1
    monkeypatch.setattr(market, "_wait_for_rate_limit", AsyncMock())
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())
    params = {"text": "брюки", "page": 2, "pricefrom": "1000", "priceto": "3000",
              "glfilter": ["7893318:8456417", "73979747:83728006", "14805991:14805993,14805994"]}
    seen = []

    def get(url, **kwargs):
        seen.append(kwargs["params"].copy())
        return SimpleNamespace(status_code=500 if len(seen) == 1 else 200, content=b"ok", url=url)

    monkeypatch.setattr(module.requests, "get", get)
    assert await market._get_html(market.SEARCH_URL, params=params) == "ok"
    assert seen == [params, params]
