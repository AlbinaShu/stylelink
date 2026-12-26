import json
from unittest.mock import AsyncMock

import pytest

from app.services.marketplaces.yandex_market import YandexMarketMarketplace


def search_page(page, ids, has_next):
    metadata = {"visibleSearchResult": {"query": {"total": 50, "page": page,
                                                "itemsPerPage": len(ids), "hasNextPage": has_next}}}
    return json.dumps(metadata) + "".join(f'<a href="/card/item/{sku}"></a>' for sku in ids)


def product(sku):
    return {"marketplace": "yandex_market", "external_id": sku, "name": "Брюки",
            "brand": "SVESTA", "category": "bottom", "price": 2000,
            "image_url": "https://example.invalid/image", "product_url": f"https://market.yandex.ru/card/item/{sku}",
            "sizes": ["54"], "raw_data": {"brand_source": "json_ld"}}


@pytest.mark.asyncio
async def test_search_fills_twenty_from_three_pages_and_preserves_filters(monkeypatch):
    marketplace = YandexMarketMarketplace(
        allowed_brands={"SVESTA": "8456417"},
        size_registry={"clothing": {"54": "73979747:83728006"}, "shoes": {}},
        search_limit=20, max_search_pages=3,
    )
    pages = {1: range(1, 9), 2: range(9, 17), 3: range(17, 25)}
    seen_pages = []
    requested_cards = []

    async def get_html(url, params=None):
        if url == marketplace.SEARCH_URL:
            seen_pages.append(params.copy())
            return search_page(params["page"], pages[params["page"]], True)
        sku = int(url.rsplit("/", 1)[-1])
        requested_cards.append(sku)
        return str(sku)

    monkeypatch.setattr(marketplace, "_get_html", get_html)
    monkeypatch.setattr(marketplace, "_parse_product_card", lambda body: product(int(body)))
    rows = await marketplace.search_products("брюки", price_from=1000, price_to=3000,
                                             fallback_category="bottom", target_size="54")

    assert [p["page"] for p in seen_pages] == [1, 2, 3]
    assert all(p["glfilter"] == ["7893318:8456417", "73979747:83728006"] and p["pricefrom"] == "1000" and p["priceto"] == "3000" for p in seen_pages)
    assert [p["external_id"] for p in rows] == list(range(1, 21))
    assert requested_cards == list(range(1, 21))


@pytest.mark.asyncio
async def test_market_no_next_page_returns_smaller_result(monkeypatch):
    marketplace = YandexMarketMarketplace(search_limit=20, max_search_pages=3)
    marketplace._get_html = AsyncMock(side_effect=[search_page(1, [1, 2, 3], False), "1", "2", "3"])
    monkeypatch.setattr(marketplace, "_parse_product_card", lambda body: product(int(body)))
    rows = await marketplace.search_products("брюки")
    assert len(rows) == 3
    assert marketplace._get_html.await_count == 4


@pytest.mark.asyncio
async def test_single_page_inspects_at_most_eight_cards_even_if_some_are_empty(monkeypatch):
    marketplace = YandexMarketMarketplace(search_limit=20, max_search_pages=3)
    marketplace._get_html = AsyncMock(side_effect=[search_page(1, range(1, 13), True), *map(str, range(1, 9))])

    def parse(body):
        row = product(int(body))
        if int(body) == 2:
            row["sizes"] = []
        return row

    monkeypatch.setattr(marketplace, "_parse_product_card", parse)
    rows = await marketplace.search_products("брюки графитовые", candidate_limit=8, single_page=True)
    assert [row["external_id"] for row in rows] == [1, 3, 4, 5, 6, 7, 8]
    assert marketplace._get_html.await_count == 9


@pytest.mark.asyncio
async def test_duplicate_and_invalid_cards_do_not_consume_target(monkeypatch):
    marketplace = YandexMarketMarketplace(search_limit=4, max_search_pages=3)
    marketplace._get_html = AsyncMock(side_effect=[search_page(1, [1, 2, 3], True), "1", "2", "3",
                                                  search_page(2, [2, 4, 5], False), "4", "5"])

    def parse(body):
        row = product(int(body))
        if int(body) == 2:
            row["sizes"] = []
        return row

    monkeypatch.setattr(marketplace, "_parse_product_card", parse)
    rows = await marketplace.search_products("брюки")
    assert [p["external_id"] for p in rows] == [1, 3, 4, 5]
    assert marketplace._get_html.await_count == 7
