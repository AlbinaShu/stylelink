import asyncio
import json
import time
from pathlib import Path

import httpx

from app.core.config import settings
from app.services.marketplaces.wb_regions import normalize_city

PATH = Path(__file__).resolve().parents[2] / "data/wb_cities.json"
URL = "https://bhapi.ru/wb/api/v1/pickup-points"
TTL = 7 * 86400


async def sync():
    if PATH.exists():
        age = time.time() - PATH.stat().st_mtime
        if age < TTL:
            print("Справочник актуален")
            return

    cities = {}
    offset = 0
    limit = 200
    seen_ids = set()

    async with httpx.AsyncClient(
        timeout=60,
        headers={
            "X-API-Token": settings.bhapi_wb_token.get_secret_value()
        },
    ) as client:

        while True:
            if offset > 250000:
                raise RuntimeError("Превышен предел пагинации BHAPI")

            response = await client.get(
                URL,
                params={"limit": limit, "offset": offset},
            )

            if response.status_code == 429:
                print("Rate limit. Пауза 60 секунд")
                await asyncio.sleep(60)
                response = await client.get(
                    URL,
                    params={"limit": limit, "offset": offset},
                )

            response.raise_for_status()
            payload = response.json()

            if payload.get("status") != "ok":
                raise RuntimeError("Ошибка справочника BHAPI")

            data = payload["data"]
            items = data["items"]
            total = data["total"]

            if not items:
                raise RuntimeError("Неожиданно пустая страница")

            for point in items:
                address = point.get("address") or ""
                pickup_id = point.get("id")

                if not isinstance(pickup_id, int) or pickup_id <= 0:
                    continue

                seen_ids.add(pickup_id)

                if "," not in address:
                    continue

                city = address.split(",", 1)[0].strip()
                key = normalize_city(city)

                if not key or not point.get("dest"):
                    continue

                if key not in cities:
                    cities[key] = {
                        "city": city,
                        "pickup_point_id": pickup_id,
                        "country": point.get("country"),
                        "coordinates": point.get("coordinates"),
                    }

            offset += len(items)

            print(
                f"ПВЗ: {offset}/{total} | "
                f"Населённых пунктов: {len(cities)}",
                flush=True,
            )

            if offset >= total:
                break

            await asyncio.sleep(1.2)

    if not cities or len(seen_ids) < total:
        raise RuntimeError(
            "Выгрузка неполная. Старый справочник сохранён."
        )

    result = sorted(
        cities.values(),
        key=lambda item: item["city"].casefold(),
    )

    PATH.parent.mkdir(parents=True, exist_ok=True)

    temporary = PATH.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    temporary.replace(PATH)

    print(f"Готово: {len(result)} населённых пунктов")
    print(f"Справочник: {PATH}")


if __name__ == "__main__":
    asyncio.run(sync())
