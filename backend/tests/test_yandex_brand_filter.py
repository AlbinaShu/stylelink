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
    "allowlist,expected",
    [(None, [1, 2, 3, 4, 5]), (["Artessa", "D'IMMA"], [1, 2])],
)
async def test_search_filters_only_exact_structured_brand(allowlist, expected):
    marketplace = YandexMarketMarketplace(allowed_brands=allowlist)
    cards = {
        1: product_html(1, {"name": " ARTESSA "}),
        2: product_html(2, "d'imma"),
        3: product_html(3, "Artessa Plus"),
        4: product_html(4, None) + "<div><span>Бренд</span><span>Artessa</span></div>",
        5: product_html(5, None),
    }
    search = "".join(f'<a href="/card/product/{sku}"></a>' for sku in cards)

    async def get_html(url, params=None):
        if url == marketplace.SEARCH_URL:
            assert params == {"text": "брюки", "page": 2, "how": "dpop"}
            return search
        return cards[int(url.rsplit("/", 1)[-1])]

    marketplace._get_html = AsyncMock(side_effect=get_html)
    products = await marketplace.search_products("брюки", page=2)
    assert [product["external_id"] for product in products] == expected
    assert marketplace._get_html.await_count == 6


@pytest.mark.parametrize("allowlist", [[], [" "]])
def test_enabled_filter_rejects_empty_allowlist(allowlist):
    with pytest.raises(ValueError, match="nonempty"):
        YandexMarketMarketplace(allowed_brands=allowlist)
