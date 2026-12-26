import logging
import asyncio
import html
import json
import math
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from itertools import count
from typing import Any
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

import requests

from app.services.marketplaces.base import MarketplaceService
from app.services.marketplaces.brand_registry import ContextBrandPools
from app.services.marketplaces.yandex_size_registry import build_yandex_size_filter
from app.services.marketplaces.providers import ProviderError
from app.services.marketplaces.yandex_gender_registry import (
    YandexGenderRegistry,
    card_gender_evidence,
    gender_filter_snapshots,
    evaluate_gender_evidence,
)


logger = logging.getLogger(__name__)

def normalize_brand(value: str) -> str:
    return " ".join(value.split()).casefold()


class YandexMarketAccessBlocked(RuntimeError):
    pass


@dataclass
class _MarketRequestSlot:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_started_at: float | None = None
    retry_not_before: float | None = None


# A backend event loop serves many generations; all share one Market request slot.
_market_slots: WeakKeyDictionary = WeakKeyDictionary()


def _market_request_slot() -> _MarketRequestSlot:
    loop = asyncio.get_running_loop()
    if loop not in _market_slots:
        _market_slots[loop] = _MarketRequestSlot()
    return _market_slots[loop]


class YandexMarketMarketplace(MarketplaceService):
    MARKETPLACE = "yandex_market"

    BASE_URL = "https://market.yandex.ru"
    SEARCH_URL = "https://market.yandex.ru/search"
    BRAND_FILTER_ID = "7893318"

    USER_AGENT = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/140.0.0.0 Safari/537.36"
    )

    # Минимальный интервал между стартами HTTP-запросов.
    MIN_REQUEST_INTERVAL = 5.0

    # Первый запрос + максимум 3 повторные попытки.
    MAX_RETRIES = 3

    # Начальная задержка для exponential backoff.
    RETRY_BASE_DELAY = 1.0

    DEFERRED_RETRY_INITIAL_SECONDS = 30.0
    DEFERRED_RETRY_STEP_SECONDS = 15.0

    def __init__(
        self,
        allowed_brands: dict[str, str] | None = None,
        size_registry: dict[str, dict[str, str]] | None = None,
        min_request_interval_seconds: float = MIN_REQUEST_INTERVAL,
        max_request_interval_seconds: float | None = None,
        search_limit: int = 20,
        max_search_pages: int = 1,
        gender_registry: YandexGenderRegistry | None = None,
        office_contract_enabled: bool = False,
        allow_unknown_gender_after_filter: bool = False,
        context_brand_pools: ContextBrandPools | None = None,
        deferred_retry_enabled: bool = False,
        deferred_retry_initial_seconds: float = DEFERRED_RETRY_INITIAL_SECONDS,
        deferred_retry_step_seconds: float = DEFERRED_RETRY_STEP_SECONDS,
    ) -> None:
        if max_request_interval_seconds is None:
            max_request_interval_seconds = min_request_interval_seconds
        if not 1.0 <= min_request_interval_seconds <= max_request_interval_seconds <= 60.0:
            raise ValueError("Yandex Market request interval range must satisfy 1 <= min <= max <= 60 seconds")
        self._min_request_interval = min_request_interval_seconds
        self._max_request_interval = max_request_interval_seconds
        if not all(math.isfinite(value) and value > 0 for value in (
            deferred_retry_initial_seconds, deferred_retry_step_seconds
        )):
            raise ValueError("Deferred retry delays must be finite and positive")
        self._deferred_retry_enabled = deferred_retry_enabled
        self._deferred_retry_initial_seconds = deferred_retry_initial_seconds
        self._deferred_retry_step_seconds = deferred_retry_step_seconds
        if not 1 <= search_limit <= 30 or not 1 <= max_search_pages <= 5:
            raise ValueError("Invalid Yandex Market search limit or page bound")
        self._search_limit = search_limit
        self._max_search_pages = max_search_pages
        self._size_registry = size_registry
        self._gender_registry = gender_registry
        self._office_contract_enabled = office_contract_enabled
        self._allow_unknown_gender_after_filter = allow_unknown_gender_after_filter
        self.last_search_coverage = None
        self._context_brand_pools = context_brand_pools
        if context_brand_pools is not None:
            allowed_brands = context_brand_pools.all_brands
        self._allowed_brands, self._brand_filter_value = self._prepare_brand_filter(allowed_brands)
        self._category_brand_filters = {
            category: self._prepare_brand_filter(pool)
            for category, pool in context_brand_pools.by_category.items()
        } if context_brand_pools is not None else {}
        self._access_blocked = False
        self._strict_access = allowed_brands is not None or size_registry is not None or gender_registry is not None

    @classmethod
    def _prepare_brand_filter(cls, allowed_brands):
        normalized = (
            None if allowed_brands is None
            else frozenset(normalize_brand(brand) for brand in allowed_brands)
        )
        if normalized is not None and (not normalized or "" in normalized):
            raise ValueError("Enabled Yandex brand filter requires nonempty brand labels")
        if allowed_brands is None:
            return None, None
        brand_ids = list(dict.fromkeys(allowed_brands.values()))
        if any(not re.fullmatch(r"[1-9][0-9]*", brand_id) for brand_id in brand_ids):
            raise ValueError("Yandex brand filter requires positive numeric value IDs")
        return normalized, f"{cls.BRAND_FILTER_ID}:{','.join(brand_ids)}"
    async def _wait_for_rate_limit(self, slot: _MarketRequestSlot) -> None:
        """Enforce the shared minimum interval and any outstanding cooldown."""
        wait_time = 0.0
        if slot.last_started_at is not None:
            interval = self._min_request_interval
            if self._max_request_interval > interval:
                interval = random.uniform(interval, self._max_request_interval)
            wait_time = interval - (time.monotonic() - slot.last_started_at)
        if slot.retry_not_before is not None:
            wait_time = max(wait_time, slot.retry_not_before - time.monotonic())
        if wait_time > 0:
            await asyncio.sleep(wait_time)
        slot.retry_not_before = None
        slot.last_started_at = time.monotonic()

    def _retry_delay(self, attempt: int, reason: str, retry_after: str | None = None) -> float:
        if self._deferred_retry_enabled:
            delay = self._deferred_retry_initial_seconds + attempt * self._deferred_retry_step_seconds
        else:
            jitter = random.uniform(0.5, 1.5) if reason == "captcha" else random.uniform(0, 0.5)
            delay = self.RETRY_BASE_DELAY * (2 ** attempt) + jitter
        if retry_after:
            try:
                server_delay = float(retry_after)
            except ValueError:
                try:
                    date = parsedate_to_datetime(retry_after)
                    server_delay = (date - datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    server_delay = 0.0
            if math.isfinite(server_delay) and server_delay >= 0:
                if self._deferred_retry_enabled:
                    delay = max(delay, server_delay)
                elif reason == "rate_limit":
                    delay = server_delay
        return delay

    async def _wait_before_retry(
        self, slot: _MarketRequestSlot, attempt: int, reason: str, retry_after: str | None = None,
    ) -> None:
        delay = self._retry_delay(attempt, reason, retry_after)
        logger.warning("marketplace_retry_scheduled reason=%s attempt=%s delay_seconds=%s",
                       reason, attempt + 1, delay)
        slot.retry_not_before = time.monotonic() + delay
        await asyncio.sleep(delay)
        slot.retry_not_before = None

    async def _get_html(
        self,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> str:
        """Fetch HTML with serialized requests and the configured retry policy."""
        slot = _market_request_slot()
        async with slot.lock:
            for attempt in count():
                if self._access_blocked:
                    raise YandexMarketAccessBlocked("Yandex Market access was blocked")
                await self._wait_for_rate_limit(slot)
                exhausted = not self._deferred_retry_enabled and attempt >= self.MAX_RETRIES

                try:
                    response = await asyncio.to_thread(
                        requests.get,
                        url,
                        params=params,
                        headers={
                            "User-Agent": self.USER_AGENT,
                            "Accept-Language": "ru-RU,ru;q=0.9",
                        },
                        timeout=15,
                        **({"allow_redirects": False} if self._deferred_retry_enabled else {}),
                    )
                except requests.RequestException as exc:
                    logger.warning("marketplace_request_failed attempt=%s error=%s",
                                   attempt + 1, type(exc).__name__)
                    if exhausted:
                        raise
                    await self._wait_before_retry(slot, attempt, "network_error")
                    continue

                status = response.status_code
                headers = getattr(response, "headers", {})
                retry_after = headers.get("Retry-After")
                if status < 400:
                    body = response.content.decode("utf-8", errors="replace")
                    captcha_paths = {"/showcaptcha", "/captcha"}
                    is_redirect = 300 <= status < 400
                    is_captcha = (
                        urlsplit(response.url).path.rstrip("/") in captcha_paths
                        or (is_redirect and urlsplit(headers.get("Location", "")).path.rstrip("/") in captcha_paths)
                        or "Вы не робот?" in body[:5000]
                        or "Are you not a robot?" in body[:5000]
                        or "Please confirm that you are not a robot" in body[:5000]
                    )
                    if is_captcha:
                        if self._strict_access and not self._deferred_retry_enabled:
                            self._access_blocked = True
                            raise YandexMarketAccessBlocked("Yandex Market requested a CAPTCHA")
                        if exhausted:
                            raise YandexMarketAccessBlocked("Yandex Market requested a CAPTCHA")
                        await self._wait_before_retry(slot, attempt, "captcha", retry_after)
                        continue
                    if self._deferred_retry_enabled and is_redirect:
                        raise YandexMarketAccessBlocked("Yandex Market returned an unexpected redirect")
                    return body

                stop_on_forbidden = status == 403 and (self._strict_access or self._deferred_retry_enabled)
                stop_on_rate_limit = status == 429 and self._strict_access and not self._deferred_retry_enabled
                if stop_on_forbidden or stop_on_rate_limit:
                    self._access_blocked = True
                    raise YandexMarketAccessBlocked(f"Yandex Market denied access: HTTP {status}")

                if status == 429 or 500 <= status < 600:
                    if exhausted:
                        response.raise_for_status()
                    reason = "rate_limit" if status == 429 else "server_error"
                    await self._wait_before_retry(slot, attempt, reason, retry_after)
                    continue

                # Other HTTP errors are terminal, including explicit forbidden responses.
                response.raise_for_status()

    @staticmethod
    def _normalize_category(
        name: str | None,
    ) -> str | None:
        """
        Приводит название товара к одной из категорий,
        используемых FashionCLIP.

        Возможные значения:
        - top
        - bottom
        - dress
        - shoes
        - outerwear
        - accessory
        """

        if not name:
            return None

        value = name.lower()

        # Более специфичные категории должны проверяться раньше.

        categories: dict[str, tuple[str, ...]] = {
            "dress": (
                "платье",
                "сарафан",
            ),
            "outerwear": (
                "куртка",
                "пальто",
                "пуховик",
                "тренч",
                "ветровка",
                "бомбер",
                "шуба",
                "дубленка",
                "дублёнка",
                "плащ",
            ),
            "shoes": (
                "кроссовки",
                "кеды",
                "ботинки",
                "полуботинки",
                "туфли",
                "сапоги",
                "ботильоны",
                "лоферы",
                "мокасины",
                "босоножки",
                "сандалии",
                "тапочки",
                "обувь",
            ),
            "bottom": (
                "джинсы",
                "брюки",
                "штаны",
                "юбка",
                "шорты",
                "легинсы",
                "лосины",
            ),
            "top": (
                "футболка",
                "рубашка",
                "блузка",
                "блуза",
                "свитер",
                "свитшот",
                "худи",
                "лонгслив",
                "топ",
                "водолазка",
                "джемпер",
                "кардиган",
                "поло",
                "майка",
                "толстовка",
            ),
            "accessory": (
                "сумка",
                "рюкзак",
                "ремень",
                "шарф",
                "палантин",
                "шапка",
                "кепка",
                "панама",
                "очки",
                "перчатки",
                "варежки",
                "аксессуар",
            ),
        }

        for category, keywords in categories.items():
            if any(keyword in value for keyword in keywords):
                return category

        return None

    @staticmethod
    def _extract_image_url(
        product: dict[str, Any],
    ) -> str | None:
        """
        JSON-LD image может быть:
        - строкой;
        - списком;
        - объектом с полем url.

        FashionCLIP нужен один URL изображения.
        """

        image = product.get("image")

        if isinstance(image, str):
            return image

        if isinstance(image, list):
            for item in image:
                if isinstance(item, str) and item:
                    return item

                if isinstance(item, dict):
                    url = item.get("url")

                    if isinstance(url, str) and url:
                        return url

            return None

        if isinstance(image, dict):
            url = image.get("url")

            if isinstance(url, str):
                return url

        return None

    @staticmethod
    def _extract_colors(
        product: dict[str, Any],
    ) -> list[str] | None:
        """
        Пытается получить цвет из JSON-LD Product.

        Поле optional: если цвет отсутствует,
        возвращаем None.
        """

        color = product.get("color")

        if isinstance(color, str):
            color = color.strip()

            if color:
                return [color]

        if isinstance(color, list):
            colors = [
                str(item).strip()
                for item in color
                if str(item).strip()
            ]

            if colors:
                return list(dict.fromkeys(colors))

        return None

    def _parse_product_card(
        self,
        html_text: str,
    ) -> dict[str, Any]:
        """
        Парсит HTML карточки товара.

        Возвращает данные товара, необходимые Backend:

        - external_id;
        - name;
        - category;
        - description;
        - price;
        - sizes;
        - image_url;
        - product_url;
        - colors.

        Связь size -> OSKU сохраняется в raw_data.
        """

        text = html.unescape(html_text)

        # -------------------------------------------------
        # 1. Основные данные товара из JSON-LD
        # -------------------------------------------------

        scripts = re.findall(
            r'<script[^>]+type="application/ld\+json"[^>]*>'
            r'(.*?)'
            r'</script>',
            text,
            re.S,
        )

        product: dict[str, Any] | None = None

        for raw in scripts:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            objects = (
                data
                if isinstance(data, list)
                else [data]
            )

            for obj in objects:
                if (
                    isinstance(obj, dict)
                    and obj.get("@type") == "Product"
                ):
                    product = obj
                    break

            if product is not None:
                break

        if product is None:
            raise ValueError(
                "Yandex Market Product JSON-LD not found"
            )

        offer = product.get("offers") or {}

        # Иногда offers может быть массивом.
        if isinstance(offer, list):
            offer = (
                offer[0]
                if offer and isinstance(offer[0], dict)
                else {}
            )

        if not isinstance(offer, dict):
            offer = {}

        # -------------------------------------------------
        # 2. Доступные размеры
        # -------------------------------------------------

        variants: list[dict[str, Any]] = []

        # Способ 1:
        # некоторые карточки отдают размеры через bundleValue.
        for match in re.finditer(
            r'data-zone-name="bundleValue"',
            text,
        ):
            chunk = text[
                match.start():
                match.start() + 3000
            ]

            osku = re.search(
                r'"oskuId"\s*:\s*(\d+)',
                chunk,
            )

            size = re.search(
                r'Размер:\s*([^<]+)',
                chunk,
            )

            if not osku or not size:
                continue

            variant = {
                "size": size.group(1).strip(),
                "osku_id": int(osku.group(1)),
            }

            if variant not in variants:
                variants.append(variant)

        # Способ 2:
        # часть карточек отдаёт варианты размера через
        # filterValue с filterId=74155816.
        #
        # Выполняем fallback только если bundleValue
        # не дал размеров.
        if not variants:
            product_url_for_id = (
                (product.get("offers") or {}).get("url")
                if isinstance(product.get("offers"), dict)
                else offer.get("url")
            )

            current_osku_match = re.search(
                r'/(\d+)(?:\?|$)',
                product_url_for_id or "",
            )

            current_osku = (
                int(current_osku_match.group(1))
                if current_osku_match
                else None
            )

            size_filter_pattern = re.compile(
                r'valueId="([^"]+)"'
                r'[^>]*filterId="74155816"'
                r'[^>]*value="([^"]+)"'
                r'[^>]*pageHref="([^"]*)"'
            )

            for _, size, href in size_filter_pattern.findall(text):
                osku_id = None

                # "#" означает текущий выбранный вариант.
                if href == "#":
                    osku_id = current_osku

                else:
                    osku_match = re.search(
                        r'/(\d+)(?:\?|$)',
                        href,
                    )

                    if osku_match:
                        osku_id = int(
                            osku_match.group(1)
                        )

                if osku_id is None:
                    continue

                variant = {
                    "size": size.strip(),
                    "osku_id": osku_id,
                }

                if variant not in variants:
                    variants.append(variant)

        # -------------------------------------------------
        # 3. URL и OSKU текущей карточки
        # -------------------------------------------------

        product_url = offer.get("url")

        osku_match = re.search(
            r'/(\d+)(?:\?|$)',
            product_url or "",
        )

        external_id = (
            int(osku_match.group(1))
            if osku_match
            else None
        )

        # -------------------------------------------------
        # 4. Данные для FashionCLIP
        # -------------------------------------------------

        name = product.get("name")

        # Бренд из Product JSON-LD.
        # В карточках он может приходить как строкой:
        #   "brand": "ZARINA"
        # или объектом:
        #   "brand": {"@type": "Brand", "name": "ZARINA"}
        brand_data = product.get("brand")
        brand = None

        if isinstance(brand_data, str):
            brand = brand_data.strip() or None
        elif isinstance(brand_data, dict):
            brand_name = brand_data.get("name")
            if isinstance(brand_name, str):
                brand = brand_name.strip() or None

        brand_source = "json_ld" if brand else None
        # Если бренд отсутствует в JSON-LD,
        # пробуем извлечь его из характеристик страницы.
        if not brand:
            brand = self._extract_brand_from_html(text)
            if brand:
                brand_source = "html_heuristic"

        description = product.get("description")

        if not isinstance(description, str):
            description = None

        if description:
            description = description.strip() or None

        image_url = self._extract_image_url(product)
        colors = self._extract_colors(product)

        category = self._normalize_category(
            name if isinstance(name, str) else None
        )

        # -------------------------------------------------
        # 5. Нормализованный товар
        # -------------------------------------------------

        return {
            "marketplace": self.MARKETPLACE,
            "external_id": external_id,
            "name": name,
            "category": category,
            "description": description,
            "brand": brand,
            "price": offer.get("price"),
            "sizes": [
                variant["size"]
                for variant in variants
            ],
            "image_url": image_url,
            "product_url": product_url,
            "colors": colors,
            "raw_data": {
                "variants": variants,
                "brand_source": brand_source,
            },
        }



    @staticmethod
    def _extract_brand_from_html(text: str) -> str | None:
        """Извлекает бренд из характеристик товара."""
        import re
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(text, "html.parser")

        for element in soup.find_all(string=True):
            if element.strip().lower() != "бренд":
                continue

            label = element.parent

            for parent in list(label.parents)[:4]:
                children = parent.find_all(
                    ["span", "div", "dd", "td"],
                    recursive=True,
                )

                for child in children:
                    value = child.get_text(" ", strip=True)

                    if not value or value.lower() == "бренд":
                        continue

                    if (
                        len(value) <= 100
                        and "бренд" not in value.lower()
                        and value.lower() not in {
                            "цвет товара", "пол",
                            "материал верха", "артикул маркета",
                        }
                    ):
                        return value

        return None

    @staticmethod
    def _extract_json_string(
        text: str,
        key: str,
    ) -> str | None:
        match = re.search(
            rf'"{re.escape(key)}"\s*:\s*"((?:\\.|[^"\\])*)"',
            text,
        )

        if not match:
            return None

        try:
            return json.loads(f'"{match.group(1)}"')
        except json.JSONDecodeError:
            return match.group(1)

    @classmethod
    def _parse_fit_data(
        cls,
        html_text: str,
    ) -> dict[str, Any]:
        model_match = re.search(
            r'"modelId"\s*:\s*"?(\d+)"?',
            html_text,
        )

        model_id = (
            model_match.group(1)
            if model_match
            else None
        )

        review_ids = list(
            dict.fromkeys(
                re.findall(
                    r'"reviewId"\s*:\s*"?(\d+)"?',
                    html_text,
                )
            )
        )

        reviews: list[dict[str, Any]] = []

        for review_id in review_ids:
            positions = []

            for pattern in (
                f'"reviewId":"{review_id}"',
                f'"reviewId":{review_id}',
            ):
                position = html_text.find(pattern)

                if position != -1:
                    positions.append(position)

            if not positions:
                continue

            position = min(positions)

            chunk = html_text[
                max(0, position - 5000):
                min(len(html_text), position + 12000)
            ]

            parts = []

            for key in ("pro", "contra", "comment"):
                value = cls._extract_json_string(
                    chunk,
                    key,
                )

                if value and value.strip():
                    parts.append(value.strip())

            review_text = " ".join(
                dict.fromkeys(parts)
            ).strip()

            # Пустой отзыв нам действительно нечего
            # отправлять в текстовую ML-модель.
            if not review_text:
                continue

            size = None

            titles = re.findall(
                r'"title"\s*:\s*"((?:\\.|[^"\\])*)"',
                chunk,
            )

            for raw_title in titles:
                try:
                    title = json.loads(
                        f'"{raw_title}"'
                    )
                except json.JSONDecodeError:
                    title = raw_title

                size_match = re.search(
                    r'(?:размер|Размер)\s+'
                    r'([A-Za-zА-Яа-я0-9./-]+)',
                    title,
                )

                if size_match:
                    size = size_match.group(1)
                    break

            reviews.append(
                {
                    "text": review_text,
                    "size": size,
                }
            )

        return {
            "model_id": model_id,
            "reviews": reviews,
        }

    async def get_fit_data(
        self,
        product_url: str,
    ) -> dict[str, Any]:
        clean_url = (
            product_url
            .split("?", 1)[0]
            .rstrip("/")
        )

        if clean_url.endswith("/reviews"):
            reviews_url = clean_url
        else:
            reviews_url = f"{clean_url}/reviews"

        reviews_html = await self._get_html(
            reviews_url
        )

        return self._parse_fit_data(
            reviews_html
        )

    async def search_products(
        self,
        search_query: str,
        page: int = 1,
        price_from: float | None = None,
        price_to: float | None = None,
        fallback_category: str | None = None,
        target_size: str | None = None,
        target_gender: str | None = None,
        gender_source: str | None = None,
        target_season: str | None = None,
        diversity_enabled: bool = False,
        diversity_eligibility=None,
        candidate_limit: int | None = None,
        verify_colors: bool = False,
        single_page: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Ищет товары на Яндекс Маркете и загружает
        подробные данные карточек.
        """
        from app.services.office import trace
        from app.services.marketplaces.season_relevance import assess_card_season, normalize_search_season, season_set
        from app.services.marketplaces.yandex_model_identity import model_distribution, model_identity
        from dataclasses import asdict

        if season_set(target_season):
            correction = normalize_search_season(search_query, target_season, fallback_category)
            if correction.query != search_query:
                trace.record("market", "season_query_normalized", **asdict(correction))
                search_query = correction.query

        # -------------------------------------------------
        # 1. Получаем HTML страницы поиска
        # -------------------------------------------------

        params: dict[str, Any] = {
            "text": search_query,
            "page": page,
            "how": "dpop",
        }

        # Яндекс Маркет поддерживает pricefrom / priceto
        # для ограничения ценового диапазона HTML-поиска.
        if price_from is not None:
            params["pricefrom"] = str(max(0, round(price_from)))

        if price_to is not None:
            params["priceto"] = str(max(0, round(price_to)))

        filters = []
        coverage = {"pages": [], "rejected": 0, "unknown": 0, "retained": 0, "complete": False, "reason": None}
        season_enabled = bool(season_set(target_season))
        season_checks = {"PASS": 0, "UNKNOWN": 0, "REJECTED": 0}
        if season_enabled:
            coverage["season_checks"] = season_checks
        self.last_search_coverage = coverage if self._office_contract_enabled else None
        allowed_brands, brand_filter = self._category_brand_filters.get(
            fallback_category, (self._allowed_brands, self._brand_filter_value)
        )
        if brand_filter is not None:
            filters.append(brand_filter)
        if self._context_brand_pools is not None:
            brand_policy = {"context": self._context_brand_pools.context,
                            "version": self._context_brand_pools.version,
                            "category": fallback_category,
                            "brand_count": len(allowed_brands), "glfilter": brand_filter}
            coverage["brand_policy"] = brand_policy
            trace.record("market", "brand_pool_selected", **brand_policy)

        gender_filter = None
        gender_checks = {"PASS": 0, "REJECTED": 0, "UNVERIFIED": 0}
        if self._gender_registry is not None:
            logger.info("yandex_gender_target category=%s target=%s source=%s mapping=%s mapping_sources=%s",
                        fallback_category, target_gender, gender_source or "explicit_parameter",
                        self._gender_registry.version, self._gender_registry.sources)
            gender_filter = self._gender_registry.filter_for(fallback_category, target_gender)
            if gender_filter is None:
                logger.info("yandex_gender_scope status=NA category=%s reason=%s", fallback_category,
                            self._gender_registry.neutral_categories[fallback_category])

        if self._size_registry is not None and target_size is not None:
            if fallback_category in {"top", "bottom", "dress", "outerwear", "shoes"}:
                size_filter = build_yandex_size_filter(self._size_registry, fallback_category, target_size)
                if size_filter is None:
                    logger.warning("yandex_size_filter_unmapped category=%s size=%s", fallback_category, target_size)
                    coverage["reason"] = "size_mapping_unavailable"
                    coverage["unknown"] += 1
                    trace.record("market", "search_blocked", reason="size_mapping_unavailable",
                                 category=fallback_category, target_size=target_size)
                    return []
                filters.append(size_filter)

        if gender_filter is not None:
            filters.append(gender_filter)

        if filters:
            # Requests encodes a list as repeated glfilter parameters, as verified in Market UI.
            params["glfilter"] = filters if len(filters) > 1 else filters[0]

        async def load_product(
            url: str,
        ) -> dict[str, Any] | None:
            try:
                card_html = await self._get_html(url)

                product = self._parse_product_card(
                    card_html
                )
                structured_attributes = None
                if season_enabled or diversity_enabled or verify_colors or trace.enabled():
                    from app.services.office.market_evidence import _specs
                    try:
                        structured_attributes = list(_specs(card_html, str(product.get("external_id"))))
                    except (AttributeError, TypeError, ValueError) as error:
                        trace.record("market", "card_attributes_unavailable", url=url,
                                     sku=str(product.get("external_id")), error_type=type(error).__name__)
                if verify_colors:
                    card_colors = [value for name, value, _ in structured_attributes or () if name in {"Цвет товара", "Цвет"}]
                    if card_colors:
                        product["colors"] = card_colors
                if diversity_enabled:
                    raw=product.setdefault("raw_data",{})
                    identity=model_identity(card_html,product.get("external_id"),structured_attributes or (),raw.get("variants",()))
                    raw["model_identity"]=identity
                    trace.record("market","model_identity",sku=str(product.get("external_id")),**identity)
                if trace.enabled():
                    from app.services.office.market_evidence import _json_ld

                    sku = str(product.get("external_id"))
                    try:
                        attributes = [{"name": name, "value": value, "source": display}
                                      for name, value, display in (structured_attributes or ())]
                        json_ld = [obj for obj in _json_ld(card_html)
                                   if obj.get("@type") == "Product" and str(obj.get("sku")) == sku]
                    except (AttributeError, TypeError, ValueError) as error:
                        attributes, json_ld = None, None
                        trace.record("market", "card_trace_unavailable", sku=sku, url=url, error_type=type(error).__name__)
                    trace.record("market", "card_parsed", url=url, sku=sku, product=product,
                                 attributes=attributes, json_ld=json_ld)

                if gender_filter is not None:
                    evidence = card_gender_evidence(card_html, product.get("external_id"))
                    status = evaluate_gender_evidence(evidence, target_gender)
                    gender_checks[status] += 1
                    admitted_unknown = (self._allow_unknown_gender_after_filter
                                        and status == "UNVERIFIED" and not evidence.get("evidence"))
                    product.setdefault("raw_data", {})["gender_evidence"] = {
                        **evidence, "status": status, "target": target_gender,
                        "mapping_version": self._gender_registry.version,
                        "target_source": gender_source or "explicit_parameter",
                        "requested_filter": gender_filter, "search_category": fallback_category,
                        "filter_verified": True, "admitted_via_filter": admitted_unknown,
                    }
                    logger.info("yandex_gender_card sku=%s status=%s target=%s evidence=%s mapping=%s",
                                product.get("external_id"), status, target_gender, evidence,
                                self._gender_registry.version)
                    if admitted_unknown:
                        coverage["gender_unknown_retained"] = coverage.get("gender_unknown_retained", 0) + 1
                        trace.record("market", "gender_unknown_retained", sku=str(product.get("external_id")),
                                     url=url, evidence=evidence, requested_filter=gender_filter)
                    elif status != "PASS":
                        coverage["unknown" if status == "UNVERIFIED" else "rejected"] += 1
                        trace.record("market", "card_decision", url=url, sku=str(product.get("external_id")),
                                     decision="excluded", reason="gender_" + status.lower(), evidence=evidence)
                        return None
                elif self._gender_registry is not None:
                    product.setdefault("raw_data", {})["gender_evidence"] = {
                        "status": "NA", "reason": self._gender_registry.neutral_categories[fallback_category],
                        "mapping_version": self._gender_registry.version,
                    }

                if allowed_brands is not None:
                    brand = product.get("brand")
                    if (
                        product["raw_data"]["brand_source"] != "json_ld"
                        or not isinstance(brand, str)
                        or normalize_brand(brand) not in allowed_brands
                    ):
                        coverage["rejected" if brand and product["raw_data"]["brand_source"] == "json_ld" else "unknown"] += 1
                        trace.record("market", "card_decision", url=url, sku=str(product.get("external_id")),
                                     decision="excluded", reason="brand_not_allowed_or_unverified",
                                     brand=brand, brand_source=product["raw_data"]["brand_source"])
                        return None

                if season_enabled:
                    season = assess_card_season(target_season, structured_attributes or ())
                    season_checks[season.status] += 1
                    product.setdefault("raw_data", {})["season_evidence"] = asdict(season)
                    trace.record("market", "season_card_decision", sku=str(product.get("external_id")),
                                 url=url, **asdict(season))
                    if season.status == "REJECTED":
                        coverage["rejected"] += 1
                        trace.record("market", "card_decision", url=url, sku=str(product.get("external_id")),
                                     decision="excluded", reason="season_conflict", season_evidence=asdict(season))
                        return None

                if self._office_contract_enabled:
                    from app.services.office.market_evidence import capture_card_facts

                    product.setdefault("raw_data", {})["office_facts"] = capture_card_facts(card_html, product)

                # Если категория не распознана по названию карточки,
                # используем категорию поискового элемента,
                # которую заранее определил GigaChat.
                if (
                    product.get("category") is None
                    and fallback_category is not None
                ):
                    product["category"] = fallback_category

                # Минимальный набор данных для дальнейшего
                # формирования FashionCLIP request.
                required_fields = (
                    "external_id",
                    "name",
                    "category",
                    "price",
                    "image_url",
                    "product_url",
                )

                if any(
                    product.get(field) is None
                    for field in required_fields
                ):
                    coverage["unknown"] += 1
                    trace.record("market", "card_decision", url=url, sku=str(product.get("external_id")),
                                 decision="excluded", reason="missing_required_card_fields",
                                 missing=[field for field in required_fields if product.get(field) is None])
                    return None

                # Размеры пока сохраняем обязательными:
                # они понадобятся на следующих этапах pipeline.
                sizes = product.get("sizes") or []

                if not sizes:
                    coverage["unknown"] += 1
                    trace.record("market", "card_decision", url=url, sku=str(product.get("external_id")),
                                 decision="excluded", reason="missing_sizes")
                    return None

                # Один размер может встречаться у нескольких OSKU
                # (например, разные цвета). Для общего списка
                # размеров оставляем каждое значение один раз.
                product["sizes"] = list(
                    dict.fromkeys(sizes)
                )

                return product

            except (
                requests.RequestException,
                ValueError,
                YandexMarketAccessBlocked,
            ) as error:
                # Одна проблемная карточка
                # не должна ронять весь поиск.
                if gender_filter is not None:
                    gender_checks["UNVERIFIED"] += 1
                    logger.info("yandex_gender_card status=UNVERIFIED reason=card_unavailable url=%s", url)
                coverage["unknown"] += 1
                trace.record("market", "card_decision", url=url, decision="unavailable",
                             reason="card_error", error_type=type(error).__name__)
                return None

        pattern = re.compile(r'href="([^"]*/card/[^"]*/\d+(?:\?[^"]*)?)"')
        seen_urls: set[str] = set()
        seen_skus: set[int] = set()
        products: list[dict[str, Any]] = []
        attempted = 0
        search_limit = candidate_limit if candidate_limit is not None else self._search_limit
        if not 1 <= search_limit <= self._search_limit:
            raise ValueError("Invalid candidate limit")
        page_limit = 1 if single_page else self._max_search_pages
        card_budget = search_limit * page_limit
        # Keep the existing pagination/card budget and the storage ceiling (50).
        retained_limit = min(card_budget, 50) if diversity_enabled else search_limit

        eligible_products=[]

        def target_reached():
            if len(products) >= retained_limit:
                return True
            if candidate_limit is not None and diversity_enabled:
                return len(eligible_products) >= search_limit
            return len(products) >= search_limit and (not diversity_enabled or (len(eligible_products)>=search_limit and not model_distribution(eligible_products)["dominant"]))

        reason = "page_limit"

        for current_page in range(page, page + page_limit):
            page_params = {**params, "page": current_page}
            if self._gender_registry is not None:
                logger.info("yandex_gender_search category=%s mapping=%s params=%s",
                            fallback_category, self._gender_registry.version, page_params)
            search_html = await self._get_html(self.SEARCH_URL, params=page_params)
            page_info = self._search_page_info(search_html)
            coverage["pages"].append({"page": current_page, **page_info})
            if trace.enabled():
                trace.record("market", "page_inventory", page=current_page, params=page_params,
                             page_info=page_info, preview_products=trace.serp_previews(search_html), card_links=list(dict.fromkeys(
                                 href.split("?", 1)[0] if href.startswith("http") else
                                 f"{self.BASE_URL}{href.split('?', 1)[0]}"
                                 for href in pattern.findall(html.unescape(search_html)))))
            if gender_filter is not None:
                expected = set(gender_filter.split(":", 1)[1].split(","))
                required = self._gender_registry.values[target_gender]
                snapshots = gender_filter_snapshots(search_html, self._gender_registry.filter_id)
                # A narrowed facet can omit the optional unisex value entirely. The required
                # line must still be checked, and available requested values must be selected.
                verified = bool(snapshots) and all(
                    required in snapshot["checked"]
                    and set(snapshot["checked"]) == expected.intersection(snapshot["available"])
                    for snapshot in snapshots
                )
                omitted = sorted(expected - set.intersection(*(set(s["available"]) for s in snapshots))) if snapshots else sorted(expected)
                logger.info("yandex_gender_filter_response page=%s expected=%s snapshots=%s omitted=%s verified=%s",
                            current_page, sorted(expected), snapshots, omitted, verified)
                trace.record("market", "gender_filter_response", page=current_page,
                             expected=sorted(expected), snapshots=snapshots, omitted=omitted, verified=verified)
                if not verified:
                    coverage["reason"] = "filter_unverified"
                    raise ProviderError("yandex_gender_filter_unverified")
            new_urls = []
            for href in pattern.findall(html.unescape(search_html)):
                href = href.split("?", 1)[0]
                url = href if href.startswith("http") else f"{self.BASE_URL}{href}"
                if url not in seen_urls:
                    seen_urls.add(url)
                    new_urls.append(url)

            for url in new_urls:
                if target_reached() or attempted >= card_budget:
                    break
                attempted += 1
                product = await load_product(url)
                if self._access_blocked:
                    raise YandexMarketAccessBlocked("Yandex Market access was blocked")
                if product is not None and product["external_id"] not in seen_skus:
                    seen_skus.add(product["external_id"])
                    products.append(product)
                    if diversity_enabled and (diversity_eligibility is None or diversity_eligibility(product)):
                        eligible_products.append(product)
                    trace.record("market", "card_decision", url=url, sku=str(product["external_id"]),
                                 decision="retained", product=product)
                elif product is not None:
                    trace.record("market", "card_decision", url=url, sku=str(product["external_id"]),
                                 decision="excluded", reason="duplicate_sku")

            logger.info(
                "yandex_search_page page=%s total=%s new_links=%s attempted=%s accepted=%s has_next=%s",
                current_page, page_info.get("total"), len(new_urls), attempted, len(products),
                page_info.get("hasNextPage"),
            )
            if target_reached():
                reason = "target_reached"
                break
            if attempted >= card_budget:
                reason = "card_budget"
                break
            if not new_urls:
                reason = "no_new_links"
                break
            if page_info.get("hasNextPage") is False:
                reason = "market_no_next_page"
                break

        if gender_filter is not None:
            logger.info("yandex_gender_completed target=%s category=%s checks=%s reason=%s",
                        target_gender, fallback_category, gender_checks, reason)
            if not products and gender_checks["UNVERIFIED"]:
                coverage["reason"] = "gender_evidence_unknown"
                raise ProviderError("yandex_gender_evidence_unknown")
            if not products and not season_checks["REJECTED"] and page_info.get("hasNextPage") is not False and page_info.get("total") != 0:
                coverage["reason"] = "bounded_search"
                raise ProviderError("yandex_gender_search_incomplete")
        coverage["retained"] = len(products)
        coverage["reason"] = reason
        if diversity_enabled:
            coverage["model_diversity"]={**model_distribution(eligible_products),"nominal_target":search_limit,
                                         "extra_retained":max(0,len(products)-search_limit),
                                         "page_limit":page_limit,"card_budget":card_budget}
            trace.record("market","model_diversity_completed",**coverage["model_diversity"],stop_reason=reason)
        if season_enabled:
            trace.record("market", "season_search_completed", target=target_season,
                         checks=season_checks, retained=len(products), desired_count=search_limit,
                         attempted_cards=attempted, pages=len(coverage["pages"]),
                         stop_reason=reason, max_pages=page_limit, card_budget=card_budget)
        # Only an explicitly verified empty scope can be considered exhaustive here. A nonzero
        # SERP may contain unseen or duplicate premium offers even if hasNextPage is false.
        coverage["complete"] = bool(gender_filter and page_info.get("total") == 0 and not seen_urls and not coverage["unknown"])
        if coverage["complete"]:
            coverage["proof"] = "verified_zero_total"
        logger.info("yandex_search_completed accepted=%s target=%s attempted=%s reason=%s",
                    len(products), search_limit, attempted, reason)
        return products

    @staticmethod
    def _search_page_info(document: str) -> dict[str, Any]:
        """Read the pagination metadata observed in the Market search HTML."""
        for match in re.finditer(r'"visibleSearchResult"\s*:\s*\{', document):
            try:
                result, _ = json.JSONDecoder().raw_decode(document, document.index("{", match.start()))
            except ValueError:
                continue
            for value in result.values():
                if isinstance(value, dict) and "total" in value:
                    return {key: value.get(key) for key in ("total", "page", "pageCount", "itemsPerPage", "hasNextPage")}
        return {}
