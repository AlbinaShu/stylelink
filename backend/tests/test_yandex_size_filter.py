from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from app.models.generation import Generation
from app.models.user import User
from app.schemas.ai import SearchItem, SearchItems
from app.services import generation_pipeline as pipeline
from app.services.marketplaces.providers import ProviderError
from app.services.marketplaces.yandex_market import YandexMarketMarketplace
from app.services.marketplaces.yandex_size_registry import load_yandex_size_registry
from app.services.size_recommendation_service import SizeRecommendationService as Sizes


@pytest.fixture
def size_registry():
    path = Path(__file__).resolve().parents[1] / "app/data/yandex_size_registry.json"
    return load_yandex_size_registry(path)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "category,size,expected",
    [
        ("top", "54", "73979747:83728006"),
        ("bottom", "52", "73979747:83727992"),
        ("outerwear", "54", "73979747:83728006"),
        ("dress", "54", "73979747:83728006"),
        ("shoes", "39", "73979751:83865193"),
        ("shoes", "39.5", "73979751:83865135"),
        ("accessory", None, None),
        ("top", None, None),
    ],
)
async def test_size_is_a_separate_glfilter(size_registry, category, size, expected):
    marketplace = YandexMarketMarketplace(
        allowed_brands={"SVESTA": "8456417"}, size_registry=size_registry
    )
    marketplace._get_html = AsyncMock(return_value="")

    await marketplace.search_products("офисный товар", price_from=1000, price_to=3000,
                                      fallback_category=category, target_size=size)

    params = marketplace._get_html.call_args.kwargs["params"]
    actual_url = requests.Request("GET", marketplace.SEARCH_URL, params=params).prepare().url
    query_params = parse_qs(urlsplit(actual_url).query)
    assert query_params["text"] == ["офисный товар"]
    assert query_params["pricefrom"] == ["1000"]
    assert query_params["priceto"] == ["3000"]
    expected_filters = ["7893318:8456417"]
    if expected:
        expected_filters.append(expected)
    assert query_params["glfilter"] == expected_filters


@pytest.mark.asyncio
async def test_size_only_and_unknown_id(size_registry):
    marketplace = YandexMarketMarketplace(size_registry=size_registry)
    marketplace._get_html = AsyncMock(return_value="")
    await marketplace.search_products("туфли", fallback_category="shoes", target_size="39")
    assert marketplace._get_html.call_args.kwargs["params"]["glfilter"] == "73979751:83865193"
    marketplace._get_html.reset_mock()

    assert await marketplace.search_products("туфли", fallback_category="shoes", target_size="52") == []
    marketplace._get_html.assert_not_awaited()


@pytest.mark.asyncio
async def test_disabled_size_filter_retains_legacy_query():
    marketplace = YandexMarketMarketplace(allowed_brands={"SVESTA": "8456417"})
    marketplace._get_html = AsyncMock(return_value="")
    await marketplace.search_products("блузка", fallback_category="top", target_size="54")
    assert marketplace._get_html.call_args.kwargs["params"]["glfilter"] == "7893318:8456417"


def test_half_size_verification_is_exact():
    assert Sizes.select_available_size("39.5", ["39", "40", "EU 39.5"], category="shoes") == "EU 39.5"
    assert Sizes.select_available_size("39.5", ["39", "40"], category="shoes") is None
    assert Sizes.select_available_size("54", ["52", "54-56"]) == "54-56"


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_pipeline_keeps_target_size_on_each_price_fallback(db, monkeypatch, enabled):
    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(pipeline, "AsyncSessionLocal", session)
    monkeypatch.setattr(pipeline.settings, "catalog_provider", "yandex_market")
    monkeypatch.setattr(pipeline.settings, "yandex_size_filter_enabled", enabled)
    monkeypatch.setattr(pipeline.settings, "marketplace_max_searches", 6)
    user = User(email="sizes@example.invalid", password_hash="test")
    db.add(user)
    await db.flush()
    generation = Generation(user_id=user.id, budget=20000, gender="female", chest=108,
                            waist=92, hips=116, shoe_size=39.5, status="created")
    db.add(generation)
    await db.commit()

    expected = {"top": "54", "bottom": "54", "dress": "54", "outerwear": "54",
                "shoes": "39.5", "accessory": None}
    items = [SearchItem(item_type=category, category=category, search_query=category)
             for category in expected]
    monkeypatch.setattr(pipeline, "GigaChatService", lambda: SimpleNamespace(
        generate_search_items=lambda _: SearchItems(items=items)))
    catalog = SimpleNamespace(search_products=AsyncMock(return_value=[]))

    with pytest.raises(ProviderError, match="no_usable_products"):
        await pipeline.GenerationPipeline()._run(generation.id, SimpleNamespace(catalog=catalog))

    assert catalog.search_products.await_count == 4 * len(expected)
    for call in catalog.search_products.await_args_list:
        category = call.kwargs["fallback_category"]
        assert call.args[0] == category
        if enabled:
            assert call.kwargs["target_size"] == expected[category]
        else:
            assert "target_size" not in call.kwargs
    assert sum("price_from" not in call.kwargs for call in catalog.search_products.await_args_list) == len(expected)
