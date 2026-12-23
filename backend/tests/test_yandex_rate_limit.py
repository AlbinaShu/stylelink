import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import requests

from app.services.marketplaces.yandex_market import YandexMarketAccessBlocked, YandexMarketMarketplace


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


@pytest.mark.asyncio
async def test_deferred_retry_preserves_query_and_resets_after_recovery(monkeypatch):
    from app.services.marketplaces import yandex_market as module

    market = YandexMarketMarketplace(allowed_brands={"Test": "1"}, deferred_retry_enabled=True)
    url = market.SEARCH_URL
    params = {"text": "office trousers", "page": 2,
              "glfilter": ["7893318:1", "14805991:14805993", "73979747:83728006"],
              "pricefrom": 1000, "priceto": 5000}
    challenge = SimpleNamespace(status_code=302, content=b"", url=url,
                                headers={"Location": "/showcaptcha?challenge=test"})
    success = SimpleNamespace(status_code=200, content=b"product data", url=url, headers={})
    request = Mock(side_effect=[challenge, challenge, challenge, challenge, success, challenge, success])
    sleep = AsyncMock()
    monkeypatch.setattr(module.requests, "get", request)
    monkeypatch.setattr(market, "_wait_for_rate_limit", AsyncMock())
    monkeypatch.setattr(module.asyncio, "sleep", sleep)

    assert await market._get_html(url, params=params) == "product data"
    assert await market._get_html(url, params=params) == "product data"
    assert [call.args[0] for call in sleep.await_args_list] == [60, 90, 120, 150, 60]
    assert request.call_count == 7
    assert all(call.args == (url,) and call.kwargs["params"] == params
               and call.kwargs["allow_redirects"] is False for call in request.call_args_list)
    assert all(call.kwargs["headers"] == request.call_args_list[0].kwargs["headers"]
               for call in request.call_args_list)


@pytest.mark.asyncio
async def test_deferred_retry_respects_retry_after_and_stops_on_forbidden(monkeypatch):
    from app.services.marketplaces import yandex_market as module

    market = YandexMarketMarketplace(deferred_retry_enabled=True)
    url = market.SEARCH_URL
    rate_limited = SimpleNamespace(status_code=429, url=url, headers={"Retry-After": "180"})
    server_error = SimpleNamespace(status_code=503, url=url, headers={})
    forbidden = SimpleNamespace(status_code=403, url=url, headers={})
    request = Mock(side_effect=[requests.Timeout(), rate_limited, server_error, forbidden])
    sleep = AsyncMock()
    monkeypatch.setattr(module.requests, "get", request)
    monkeypatch.setattr(market, "_wait_for_rate_limit", AsyncMock())
    monkeypatch.setattr(module.asyncio, "sleep", sleep)

    with pytest.raises(YandexMarketAccessBlocked, match="403"):
        await market._get_html(url)
    with pytest.raises(YandexMarketAccessBlocked):
        await market._get_html(url)
    assert [call.args[0] for call in sleep.await_args_list] == [60, 180, 120]
    assert request.call_count == 4


@pytest.mark.asyncio
async def test_cancelled_retry_leaves_shared_cooldown(monkeypatch):
    from app.services.marketplaces import yandex_market as module

    market = YandexMarketMarketplace(deferred_retry_enabled=True)
    slot = module._MarketRequestSlot()
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: 100.0))
    sleep = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await market._wait_before_retry(slot, 0, "captcha")
    assert slot.retry_not_before == 160.0

    sleep.side_effect = None
    await YandexMarketMarketplace()._wait_for_rate_limit(slot)
    assert [call.args[0] for call in sleep.await_args_list] == [60, 60]
    assert slot.retry_not_before is None


@pytest.mark.asyncio
async def test_provider_registry_enables_configured_deferred_retry():
    from app.core.config import settings
    from app.services.marketplaces.providers import ProviderRegistry

    configured = settings.model_copy(update={
        "catalog_provider": "yandex_market",
        "reviews_provider": "none",
        "yandex_deferred_retry_enabled": True,
        "yandex_deferred_retry_initial_seconds": 60,
        "yandex_deferred_retry_step_seconds": 30,
    })
    async with ProviderRegistry(configured) as providers:
        assert providers.catalog._deferred_retry_enabled
        assert providers.catalog._retry_delay(0, "captcha") == 60
        assert providers.catalog._retry_delay(1, "captcha") == 90
