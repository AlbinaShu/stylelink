import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.services.marketplaces.brand_registry import load_context_brand_pools, load_yandex_brand_allowlist
from app.services.marketplaces.yandex_market import (
    YandexMarketAccessBlocked, YandexMarketMarketplace,
)


def product_html(sku, brand):
    product = {
        "@type": "Product",
        "name": "Брюки",
        "brand": brand,
        "image": "https://example.com/product.jpg",
        "offers": {
            "url": f"https://market.yandex.ru/card/product/{sku}",
            "price": 1000,
        },
    }
    return (
        f'<script type="application/ld+json">{json.dumps(product)}</script>'
        f'<div data-zone-name="bundleValue">Размер: 54<'
        f'script>{{"oskuId": {sku}}}</script></div>'
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "allowlist,expected,expected_filter",
    [
        (None, [1, 2, 3, 4, 5, 6], None),
        ({"O'STIN": "8510419", "Zarina": "11002810"}, [1, 2], "7893318:8510419,11002810"),
        (
            {"ТВОЕ": "8523720", "ZARINA ICONIC": "63351907", "O'STIN": "8510419"},
            [1, 3, 6],
            "7893318:8523720,63351907,8510419",
        ),
    ],
)
async def test_search_sends_filter_and_checks_exact_structured_brand(allowlist, expected, expected_filter):
    marketplace = YandexMarketMarketplace(allowed_brands=allowlist)
    cards = {
        1: product_html(1, {"name": " O'STIN "}),
        2: product_html(2, "zarina"),
        3: product_html(3, "ZARINA ICONIC"),
        4: product_html(4, None) + "<div><span>Бренд</span><span>Zarina</span></div>",
        5: product_html(5, None),
        6: product_html(6, "ТВОЕ"),
    }
    search = "".join(f'<a href="/card/product/{sku}"></a>' for sku in cards)

    async def get_html(url, params=None):
        if url == marketplace.SEARCH_URL:
            expected_params = {
                "text": "брюки", "page": 2, "how": "dpop",
                "pricefrom": "100", "priceto": "2000",
            }
            if expected_filter is not None:
                expected_params["glfilter"] = expected_filter
            assert params == expected_params
            return search
        return cards[int(url.rsplit("/", 1)[-1])]

    marketplace._get_html = AsyncMock(side_effect=get_html)
    products = await marketplace.search_products("брюки", page=2, price_from=100, price_to=2000)
    assert [product["external_id"] for product in products] == expected
    assert marketplace._get_html.await_count == 7


@pytest.mark.parametrize("allowlist", [{}, {" ": "8510419"}])
def test_enabled_filter_rejects_empty_allowlist(allowlist):
    with pytest.raises(ValueError, match="nonempty"):
        YandexMarketMarketplace(allowed_brands=allowlist)


@pytest.mark.parametrize("invalid_id", ["", "0", "-1", "8510419,11002810", "name"])
def test_enabled_filter_rejects_invalid_value_id(invalid_id):
    with pytest.raises(ValueError, match="numeric value IDs"):
        YandexMarketMarketplace(allowed_brands={"O'STIN": invalid_id})


def test_registry_returns_all_verified_brands(tmp_path):
    registry = {
        "schema_version": 1,
        "brands": [
            {"marketplaces": {"yandex_market": {"label": "O'STIN", "id": "8510419"}, "wildberries": None}},
            {"marketplaces": {"yandex_market": None, "wildberries": {"id": "123"}}},
            {"marketplaces": {"yandex_market": {"label": "ТВОЕ", "id": "8523720"}, "wildberries": None}},
        ],
    }
    path = tmp_path / "brands.json"
    path.write_text(json.dumps(registry), encoding="utf-8")
    assert load_yandex_brand_allowlist(path) == {"O'STIN": "8510419", "ТВОЕ": "8523720"}


def test_bundled_registry_contains_verified_brand_ids():
    path = Path(__file__).resolve().parents[1] / "app" / "data" / "brand_registry.json"
    registry = json.loads(path.read_text(encoding="utf-8"))
    keys = [brand["brand_key"] for brand in registry["brands"]]
    assert len(keys) == len(set(keys))
    mapped = load_yandex_brand_allowlist(path)
    assert mapped["O'STIN"] == "8510419"
    assert mapped["Zarina"] == "11002810"
    assert mapped["ТВОЕ"] == "8523720"


@pytest.mark.parametrize("occasion,style,context,expected_counts", [
    ("office", "casual", "office", (38, 15, 13)),
    ("office", "sport", "office", (38, 15, 13)),
    ("walk", "sport", "sporty_casual", (55, 29, 13)),
    ("walk", "sport-casual", "sporty_casual", (55, 29, 13)),
])
def test_contextual_registry_selects_brands_by_occasion_style_and_category(occasion, style, context, expected_counts):
    path = Path(__file__).resolve().parents[1] / "app/data/brand_registry.json"
    selection = load_context_brand_pools(path, occasion=occasion, style=style)
    assert selection is not None and selection.context == context
    assert tuple(len(selection.by_category[role]) for role in ("top", "shoes", "accessory")) == expected_counts
    assert selection.by_category["bottom"] == selection.by_category["top"]
    assert ("Under Armour" in selection.all_brands) == (context == "sporty_casual")
    assert ("Under Armour" in selection.by_category["top"]) == (context == "sporty_casual")
    assert "SVESTA" in selection.by_category["top"]
    assert "SVESTA" not in selection.by_category["shoes"]
    assert ("skechers" in {label.casefold() for label in selection.by_category["shoes"]}) == (context == "sporty_casual")
    assert set(selection.all_brands.items()) <= set(load_yandex_brand_allowlist(path).items())


def test_other_context_keeps_legacy_brand_policy():
    path = Path(__file__).resolve().parents[1] / "app/data/brand_registry.json"
    assert load_context_brand_pools(path, occasion="date", style="romantic") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("occasion,style,enabled,expected", [
    ("office", "casual", True, [2]), ("walk", "sport", True, [1, 2]),
    ("office", "casual", False, [1, 2]),
])
async def test_contextual_provider_sends_and_enforces_same_pool(occasion, style, enabled, expected):
    from app.core.config import settings
    from app.services.marketplaces.providers import ProviderRegistry

    config = settings.model_copy(update={"catalog_provider": "yandex_market", "reviews_provider": "none",
        "yandex_brand_filter_enabled": True, "yandex_context_brand_filter_enabled": enabled,
        "yandex_gender_filter_enabled": False, "yandex_size_filter_enabled": False,
        "office_v013_enabled": False})
    async with ProviderRegistry(config, occasion=occasion, style=style) as providers:
        market = providers.catalog
        search = '<a href="/card/product/1"></a><a href="/card/product/2"></a>'
        cards = {1: product_html(1, "Under Armour"), 2: product_html(2, "SVESTA")}

        async def get_html(url, params=None):
            if url == market.SEARCH_URL:
                return search
            return cards[int(url.rsplit("/", 1)[-1])]

        market._get_html = AsyncMock(side_effect=get_html)
        results = await market.search_products("топ", fallback_category="top", page=2, price_from=1000, price_to=5000)
        assert [product["external_id"] for product in results] == expected
        params = market._get_html.await_args_list[0].kwargs["params"]
        ids = params["glfilter"].split(":", 1)[1].split(",")
        assert ("8339319" in ids) == (1 in expected)
        assert "8456417" in ids
        assert params["page"] == 2 and params["pricefrom"] == "1000"


@pytest.mark.asyncio
async def test_disabled_brand_filter_retains_unlisted_products_and_other_filters():
    from app.core.config import settings
    from app.services.marketplaces.providers import ProviderRegistry
    from test_yandex_gender_filter import search_page, card

    config = settings.model_copy(update={"catalog_provider": "yandex_market", "reviews_provider": "none",
        "yandex_brand_filter_enabled": False, "yandex_context_brand_filter_enabled": True,
        "yandex_gender_filter_enabled": True, "yandex_size_filter_enabled": True,
        "office_v013_enabled": True})
    async with ProviderRegistry(config, occasion="office", style="casual") as providers:
        market = providers.catalog
        market._get_html = AsyncMock(side_effect=[
            search_page(1, [1, 2], ["14805993", "14805994"], total=2, has_next=False),
            product_html(1, "Unlisted test brand") + card(1, "женский"),
            product_html(2, None) + card(2, "женский"),
        ])
        results = await market.search_products("брюки", fallback_category="bottom", target_gender="female",
                                               target_size="54", price_from=1000, price_to=5000)
        assert [product["external_id"] for product in results] == [1, 2]
        params = market._get_html.await_args_list[0].kwargs["params"]
        assert params["glfilter"] == ["73979747:83727992,83728006,83728010", "14805991:14805993,14805994"]
        assert params["pricefrom"] == "1000" and params["priceto"] == "5000"


@pytest.mark.asyncio
async def test_search_sends_entire_verified_registry_in_one_request():
    path = Path(__file__).resolve().parents[1] / "app" / "data" / "brand_registry.json"
    allowlist = load_yandex_brand_allowlist(path)
    marketplace = YandexMarketMarketplace(allowed_brands=allowlist)
    marketplace._get_html = AsyncMock(return_value="")

    await marketplace.search_products("брюки", page=1)

    marketplace._get_html.assert_awaited_once_with(
        marketplace.SEARCH_URL,
        params={
            "text": "брюки",
            "page": 1,
            "how": "dpop",
            "glfilter": "7893318:" + ",".join(dict.fromkeys(allowlist.values())),
        },
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,body,path",
    [
        (200, "Вы не робот?", "/search"),
        (200, "Are you not a robot?", "/search"),
        (200, "", "/showcaptcha"),
        (403, "", "/search"),
        (429, "", "/search"),
    ],
)
async def test_experiment_stops_on_access_restriction(monkeypatch, status, body, path):
    marketplace = YandexMarketMarketplace(allowed_brands={"O'STIN": "8510419"})
    response = SimpleNamespace(
        status_code=status, content=body.encode("utf-8"),
        url=f"https://market.yandex.ru{path}",
    )
    request = Mock(return_value=response)
    monkeypatch.setattr("app.services.marketplaces.yandex_market.requests.get", request)
    with pytest.raises(YandexMarketAccessBlocked):
        await marketplace._get_html(marketplace.SEARCH_URL)
    with pytest.raises(YandexMarketAccessBlocked):
        await marketplace._get_html(marketplace.SEARCH_URL)
    assert request.call_count == 1
