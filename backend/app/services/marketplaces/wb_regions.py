import time

import httpx

from app.services.marketplaces.providers import (
    ProviderError,
    unwrap_bhapi,
)

CACHE_TTL = 86400

_city_cache: dict[str, tuple[int, float]] = {}


def normalize_city(city: str) -> str:
    return " ".join(city.strip().split()).casefold().replace("ё", "е")


async def resolve_pickup_point(
    city: str,
    token: str,
) -> int:
    key = normalize_city(city)

    if not key:
        raise ValueError("Укажите город")

    cached = _city_cache.get(key)

    if cached and cached[1] > time.monotonic():
        return cached[0]

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            "https://bhapi.ru/wb/api/v1/pickup-points",
            headers={"X-API-Token": token},
            params={
                "query": city.strip(),
                "limit": 30,
            },
        )

        if response.status_code != 200:
            raise ProviderError("wb_region_lookup_failed")

        data = unwrap_bhapi(response.json())

    points = data.get("items", [])

    for point in points:
        address = point.get("address") or ""
        address_city = address.split(",", 1)[0]

        if normalize_city(address_city) != key:
            continue

        pickup_id = point.get("id")

        if not isinstance(pickup_id, int) or pickup_id <= 0:
            continue

        _city_cache[key] = (
            pickup_id,
            time.monotonic() + CACHE_TTL,
        )

        return pickup_id

    raise ValueError(f"Город не найден: {city}")


async def search_cities(query: str, token: str) -> list[str]:
    query = query.strip()

    if len(query) < 2:
        return []

    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(
            "https://bhapi.ru/wb/api/v1/pickup-points",
            headers={"X-API-Token": token},
            params={"query": query, "limit": 30},
        )

        if response.status_code != 200:
            raise ProviderError("wb_region_lookup_failed")

        data = unwrap_bhapi(response.json())

    cities = {}

    for point in data.get("items", []):
        address = point.get("address") or ""
        city = address.split(",", 1)[0].strip()
        key = normalize_city(city)

        if city and key.startswith(normalize_city(query)):
            cities[key] = city

    return sorted(cities.values())[:15]


# STYLELINK_PERSISTENT_CITY_CACHE
import json
import os
import tempfile
from pathlib import Path

CACHE_PATH = (
    Path(__file__).resolve().parents[2]
    / "data/wb_pickup_cache.json"
)

CACHE_TTL = 7 * 86400

_resolve_live_pickup_point = resolve_pickup_point


def read_pickup_cache():
    try:
        return json.loads(CACHE_PATH.read_text())
    except (OSError, ValueError):
        return {}


def write_pickup_cache(data):
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=CACHE_PATH.parent,
        delete=False,
        encoding="utf-8",
    ) as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        name = file.name

    os.replace(name, CACHE_PATH)


async def resolve_pickup_point(city: str, token: str) -> int:
    key = normalize_city(city)
    cache = read_pickup_cache()
    entry = cache.get(key)

    if entry and time.time() - entry["updated_at"] < CACHE_TTL:
        return entry["pickup_point_id"]

    pickup_id = await _resolve_live_pickup_point(city, token)

    cache = read_pickup_cache()
    cache[key] = {
        "city": city,
        "pickup_point_id": pickup_id,
        "updated_at": time.time(),
    }

    write_pickup_cache(cache)

    return pickup_id
