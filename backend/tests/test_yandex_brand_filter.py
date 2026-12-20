import json
from unittest.mock import AsyncMock

import pytest

from app.services.marketplaces.yandex_market import YandexMarketMarketplace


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
