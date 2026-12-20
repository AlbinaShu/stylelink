import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from app.services.marketplaces.yandex_market import YandexMarketMarketplace


@pytest.mark.asyncio
async def test_two_marketplace_instances_share_one_rate_limit(monkeypatch):
    starts = []
    active = 0
    max_active = 0
    guard = threading.Lock()

    def get(url, **kwargs):
        nonlocal active, max_active
        with guard:
            starts.append(time.monotonic())
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.02)
        with guard:
            active -= 1
        return SimpleNamespace(status_code=200, content=b"ok", url=url)

    monkeypatch.setattr("app.services.marketplaces.yandex_market.requests.get", get)
    first = YandexMarketMarketplace(min_request_interval_seconds=1.0)
    second = YandexMarketMarketplace(min_request_interval_seconds=1.0)

    await asyncio.gather(first._get_html(first.SEARCH_URL), second._get_html(second.SEARCH_URL))

    assert len(starts) == 2
    assert max_active == 1
    assert starts[1] - starts[0] >= 0.98


def test_default_market_interval_is_five_seconds():
    marketplace = YandexMarketMarketplace()
    assert marketplace._min_request_interval == 5.0
    assert marketplace._max_request_interval == 5.0


@pytest.mark.asyncio
async def test_market_interval_uses_configured_jitter(monkeypatch):
    from app.services.marketplaces import yandex_market as module

    marketplace = YandexMarketMarketplace(min_request_interval_seconds=5.0, max_request_interval_seconds=10.0)
    slot = module._MarketRequestSlot(last_started_at=100.0)
    chosen_bounds = []
    sleeps = []

    def uniform(low, high):
        chosen_bounds.append((low, high))
        return 7.5

    async def sleep(seconds):
        sleeps.append(seconds)

    # Patch the module's clock, rather than the event loop's global monotonic clock.
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: 102.0))
    monkeypatch.setattr(module, "random", SimpleNamespace(uniform=uniform))
    monkeypatch.setattr(module, "asyncio", SimpleNamespace(sleep=sleep))
    await marketplace._wait_for_rate_limit(slot)
    assert chosen_bounds == [(5.0, 10.0)]
    assert sleeps == [5.5]


def test_invalid_market_interval_range_is_rejected():
    with pytest.raises(ValueError, match="interval range"):
        YandexMarketMarketplace(min_request_interval_seconds=10.0, max_request_interval_seconds=5.0)
