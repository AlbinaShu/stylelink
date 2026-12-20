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
