import asyncio
from types import SimpleNamespace

import pytest

from app.services import wb_adaptive_search as wb


class FakeMarketplace:
    pickup_point_id = 123

    def __init__(self, noisy=False):
        self.transport = SimpleNamespace(
            budget=SimpleNamespace(limit=60, used=0, temporary_limit=60)
        )
        self.searches = []
        self.cards = []
        self.noisy = noisy
        self.catalog = {
            "top": [(1, 1000), (2, 2000), (3, 3000), (4, 4000)],
            "bottom": [(5, 4000), (6, 4500), (7, 5000)],
            "shoes": [(8, 6500), (9, 8000)],
        }

    def charge(self):
        b = self.transport.budget
        assert b.used < b.temporary_limit
        b.used += 1

    async def search_ids(self, query, *, fallback_category, price_to, **kwargs):
        self.charge()
        self.searches.append((fallback_category, price_to))
        return [sku for sku, price in self.catalog[fallback_category]
                if self.noisy or price_to is None or price <= price_to]

    async def get_product(self, sku, category):
        self.charge()
        self.cards.append(sku)
        price = dict(self.catalog[category])[sku]
        return {"sku": sku, "category": category, "price": price}


def run_search(monkeypatch, mode, noisy=False):
    # Isolate existing size/category/card validation from budget orchestration.
    monkeypatch.setattr(wb, "target_size", lambda g, c: None)
    monkeypatch.setattr(wb, "query_variants", lambda q, c, g: [q])
    monkeypatch.setattr(wb, "prepare", lambda product, *args: (product, None))
    market = FakeMarketplace(noisy)
    g = SimpleNamespace(id="test", budget=15000, gender="female")
    items = [SimpleNamespace(category=c, search_query=c)
             for c in market.catalog]
    events = []
    result = asyncio.run(wb.adaptive_search(
        market, g, items, lambda event, **data: events.append((event, data)),
        lambda p: False, budget_strategy=mode,
    ))
    assert market.transport.budget.used <= 54
    assert market.transport.budget.temporary_limit == 60
    assert len(market.cards) == len(set(market.cards))
    return market, result, dict(events)


def test_fixed_search_never_expands(monkeypatch):
    market, result, events = run_search(monkeypatch, "fixed")
    assert all(cap == 5000 for _, cap in market.searches)
    assert result["shoes"] == []
    assert len(result["top"]) == 4
    assert events["wb_adaptive_finished"]["category_caps"] == {
        "top": 5000, "bottom": 5000, "shoes": 5000}


def test_adaptive_requeries_and_prunes(monkeypatch):
    market, result, events = run_search(monkeypatch, "adaptive")
    assert ("shoes", 10000) in market.searches
    assert ("top", 1000) in market.searches
    assert [p["price"] for p in result["top"]] == [1000]
    assert [p["price"] for p in result["shoes"]] == [6500, 8000]
    assert events["wb_budget_redistributed"]["transfers"] == [
        ("top", "shoes", 4000), ("bottom", "shoes", 1000)]
    caps = events["wb_adaptive_finished"]["category_caps"]
    assert sum(caps.values()) == 15000
    assert all(p["price"] <= caps[c] for c, products in result.items()
               for p in products)


@pytest.mark.parametrize("mode", ["fixed", "adaptive"])
def test_card_prices_enforced_even_if_search_ignores_cap(monkeypatch, mode):
    market, result, events = run_search(monkeypatch, mode, noisy=True)
    caps = events["wb_adaptive_finished"]["category_caps"]
    assert all(p["price"] <= caps[c] for c, products in result.items()
               for p in products)
    assert [p["price"] for p in result["shoes"]] == (
        [6500, 8000] if mode == "adaptive" else [])
    assert market.cards.count(8) == 1
    assert market.cards.count(9) == 1


def test_catalog_ceiling(monkeypatch):
    monkeypatch.setattr(wb, "target_size", lambda g, c: None)
    monkeypatch.setattr(wb, "query_variants", lambda q, c, g: [q])
    monkeypatch.setattr(wb, "prepare", lambda product, *args: (None, "wrong_size"))
    market = FakeMarketplace()
    market.catalog = {c: [(100 * i + j, 1000) for j in range(1, 81)]
                      for i, c in enumerate(market.catalog)}
    g = SimpleNamespace(id="limit", budget=15000, gender="female")
    items = [SimpleNamespace(category=c, search_query=c) for c in market.catalog]
    result = asyncio.run(wb.adaptive_search(
        market, g, items, lambda *args, **kwargs: None, lambda p: False,
        budget_strategy="adaptive",
    ))
    assert market.transport.budget.used == 54
    assert not any(result.values())
    assert market.transport.budget.temporary_limit == 60


def test_adaptive_waits_for_completed_round_after_preset_failure(monkeypatch):
    monkeypatch.setattr(wb, "target_size", lambda g, c: "44")
    monkeypatch.setattr(wb, "query_variants", lambda q, c, g: [q])
    monkeypatch.setattr(wb, "prepare", lambda product, *args: (product, None))
    market = FakeMarketplace()
    original_search = market.search_ids
    failed = set()

    class PresetFailure(wb.ProviderError):
        def __init__(self):
            Exception.__init__(self, "preset failure")
            self.status = 400

    async def search(query, *, fallback_category, price_to, **kwargs):
        if fallback_category in {"top", "bottom"} and fallback_category not in failed:
            failed.add(fallback_category)
            market.charge()
            raise PresetFailure()
        return await original_search(query, fallback_category=fallback_category,
                                     price_to=price_to, **kwargs)

    market.search_ids = search
    g = SimpleNamespace(id="fallback", budget=15000, gender="female")
    items = [SimpleNamespace(category=c, search_query=c) for c in market.catalog]
    events = []
    result = asyncio.run(wb.adaptive_search(
        market, g, items, lambda event, **data: events.append((event, data)),
        lambda p: False, budget_strategy="adaptive",
    ))
    decisions = [data for event, data in events if event == "wb_budget_decision"]
    assert len(decisions) >= 1
    assert decisions[0]["counts"] == {"top": 4, "bottom": 3, "shoes": 0}
    assert decisions[0]["reason"] == "transferred"
    assert [p["price"] for p in result["shoes"]] == [6500, 8000]
    assert market.transport.budget.used <= 54
    assert market.transport.budget.temporary_limit == 60
