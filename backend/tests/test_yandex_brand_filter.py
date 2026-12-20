import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.services.marketplaces.brand_registry import load_yandex_brand_allowlist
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
