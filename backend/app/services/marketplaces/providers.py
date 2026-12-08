"""Paid providers with bounded, explicitly permitted BHAPI retries."""
import asyncio
import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

import httpx

log = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """Safe to log: never contains API keys or raw upstream response bodies."""

    def __init__(self, message, *, status=None, code=None, request_id=None,
                 retry_action=None, retry_after=None):
        super().__init__(message)
        self.status, self.code, self.request_id = status, code, request_id
        self.retry_action, self.retry_after = retry_action, retry_after


def bhapi_error(response):
    """Keep allowlisted diagnostic fields; never log upstream free-form text."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    codes = {'upstream_invalid_response', 'item_fetch_failed', 'upstream_request_rejected',
             'upstream_http_error', 'parser_overloaded', 'service_unavailable',
             'upstream_unreachable', 'upstream_access_restricted', 'parser_internal_error',
             'upstream_timeout', 'quota_exhausted', 'rate_limit_exceeded', 'item_not_found',
             'authentication_required', 'invalid_api_token', 'access_denied',
             'parser_access_denied', 'subscription_inactive', 'internal_error',
             'finalization_failed', 'invalid_request', 'route_not_found'}
    code = body.get('code')
    code = code if isinstance(code, str) and code in codes else None
    request_id = response.headers.get('X-Request-ID') or body.get('request_id')
    request_id = request_id if isinstance(request_id, str) and re.fullmatch(
        r'[a-fA-F0-9]{32}', request_id) else None
    retry = body.get('retry')
    retry = retry if isinstance(retry, dict) else {}
    action = retry.get('action')
    actions = {'wait', 'wait_for_reset', 'check_outcome', 'contact_support',
               'fix_request', 'provide_token', 'review_access', 'review_plan'}
    action = action if isinstance(action, str) and action in actions else None
    delay = retry.get('after_seconds', response.headers.get('Retry-After'))
    delay = int(str(delay)) if re.fullmatch(r'\d{1,5}', str(delay)) else None
    return ProviderError(f'provider_http_{response.status_code}', status=response.status_code,
                         code=code, request_id=request_id, retry_action=action,
                         retry_after=delay)


@dataclass
class CallBudget:
    limit: int
    used: int = 0

    def reserve(self):
        if self.used >= min(self.limit, getattr(self, "temporary_limit", self.limit)):
            raise ProviderError("provider_call_budget_exhausted")
        self.used += 1


class CatalogProvider(Protocol):
    async def search_products(self, search_query: str, page: int = 1,
                              price_from: float | None = None,
                              price_to: float | None = None,
                              fallback_category: str | None = None) -> list[dict]: ...


class ReviewsProvider(Protocol):
    async def get_reviews(self, product) -> dict: ...


class PaidTransport:
    def __init__(self, client: httpx.AsyncClient, budget: CallBudget):
        self.client, self.budget = client, budget
        self.gate = asyncio.Semaphore(2)

    async def request(self, method: str, url: str, *, expect_list=False, **kwargs):
        is_bhapi = httpx.URL(url).host == 'bhapi.ru'
        if is_bhapi:
            kwargs['headers'] = {**kwargs.get('headers', {}),
                                 'X-BHAPI-Error-Format': 'problem-v1'}
        async with self.gate:
            self.budget.reserve()
            try:
                response = await self.client.request(method, url, **kwargs)
            except httpx.HTTPError:
                raise ProviderError("provider_network_error") from None
            log.info("provider_request host=%s path=%s status=%s calls=%s",
                     response.url.host, response.url.path, response.status_code, self.budget.used)
            if response.status_code >= 400:
                if is_bhapi:
                    error = bhapi_error(response)
                    log.warning('bhapi_error status=%s code=%s request_id=%s action=%s delay=%s',
                                error.status, error.code, error.request_id,
                                error.retry_action, error.retry_after)
                    raise error
                raise ProviderError(f"provider_http_{response.status_code}")
            try:
                body = response.json()
            except ValueError:
                raise ProviderError("provider_invalid_json") from None
            if expect_list and isinstance(body, list):
                return body
            if not isinstance(body, dict):
                raise ProviderError("provider_invalid_envelope")
            return body


def number(value):
    try:
        parsed = float(value)
        return parsed if math.isfinite(parsed) and parsed >= 0 else None
    except (TypeError, ValueError):
        return None


def unwrap_bhapi(body: dict) -> dict:
    if body.get("status") != "ok":
        raise ProviderError("bhapi_unsuccessful_response")
    data = body.get("data")
    if not isinstance(data, dict):
        raise ProviderError("bhapi_invalid_data")
    if "code" in data:
        if data["code"] != 200:
            raise ProviderError("bhapi_upstream_error")
        data = data.get("data")
    if not isinstance(data, dict):
        raise ProviderError("bhapi_invalid_data")
    return data



# STYLELINK_WB_CARD_NORMALIZATION_V2
def wb_category(title, fallback=None):
    title = str(title or "").casefold().replace("ё", "е")

    excluded = (
        r"\b(?:трус\w*|боксер\w*|бюстгальтер\w*|"
        r"лифчик\w*|пижам\w*|термобель\w*|"
        r"купальник\w*|носк\w*|колгот\w*|"
        r"детск\w*|подростков\w*|"
        r"мальчик\w*|девочк\w*|"
        r"новорожден\w*|малыш\w*|"
        r"кукл\w*|барби|пупс\w*|"
        r"игруш\w*|аппликаци\w*|"
        r"провод\w*|запчаст\w*|"
        r"инструмент\w*|наклейк\w*)\b"
    )

    if not title.strip() or re.search(excluded, title):
        return None

    patterns = {
        "shoes": (
            r"\b(?:туфл\w*|кроссов\w*|ботин\w*|"
            r"сапог\w*|лофер\w*|босонож\w*|"
            r"кед\w*|балетк\w*|сандали\w*|"
            r"мокасин\w*|ботильон\w*|челси|"
            r"слипон\w*|шлеп\w*|сланц\w*|тапоч\w*|тапк\w*|"
            r"мюли|сабо|вьетнамк\w*|дерби|оксфорд\w*)\b"
        ),
        "dress": r"\b(?:плать\w*|сарафан\w*)\b",
        "outerwear": (
            r"\b(?:пальто|пуховик\w*|куртк\w*|"
            r"плащ\w*|тренч\w*|ветровк\w*|"
            r"дубленк\w*|шуб\w*|парка|пиджак\w*|жакет\w*)\b"
        ),
        "bottom": (
            r"\b(?:брюк\w*|джинс\w*|юбк\w*|"
            r"шорт\w*|легин\w*|лосин\w*|"
            r"джоггер\w*)\b"
        ),
        "top": (
            r"\b(?:блуз\w*|свитер\w*|рубаш\w*|"
            r"футбол\w*|топ|топы|джемпер\w*|"
            r"водолаз\w*|"
            r"кардиган\w*|майк\w*|толстовк\w*|"
            r"худи|свитшот\w*|лонгслив\w*|"
            r"жилет\w*|поло)\b"
        ),
        "accessory": (
            r"\b(?:сумк\w*|ремень|ремни|"
            r"серьг\w*|браслет\w*|колье|"
            r"клатч\w*|шарф\w*|платок|"
            r"рюкзак\w*)\b"
        ),
    }

    matches = {
        category
        for category, pattern in patterns.items()
        if re.search(pattern, title)
    }

    return next(iter(matches)) if len(matches) == 1 else None



# The marketplace's leaf category identifies the actual item; title words can
# describe styling suggestions (e.g. "пиджак под брюки") rather than its type.
_WB_LEAF_CATEGORIES = {
    "top": {"блузки", "свитеры", "рубашки", "футболки", "топы", "джемперы",
            "водолазки", "кардиганы", "майки", "толстовки", "худи", "свитшоты",
            "лонгсливы", "жилеты", "поло"},
    "bottom": {"брюки", "брюки спортивные", "джинсы", "юбки", "шорты",
               "легинсы", "лосины", "джоггеры", "велосипедки", "кюлоты"},
    "outerwear": {"пальто", "пуховики", "куртки", "плащи", "тренчи",
                  "ветровки", "дубленки", "шубы", "парки", "пиджаки",
                  "жакеты", "бомберы"},
    "dress": {"платья", "сарафаны", "комбинезоны"},
    "shoes": {"туфли", "кроссовки", "ботинки", "сапоги", "лоферы",
              "босоножки", "кеды", "балетки", "сандалии", "мокасины",
              "ботильоны", "челси", "слипоны", "шлепанцы", "сланцы",
              "тапочки", "мюли", "сабо", "вьетнамки", "дерби", "оксфорды",
              "полуботинки"},
    "accessory": {"сумки", "ремни", "серьги", "браслеты", "колье", "клатчи",
                  "шарфы", "платки", "рюкзаки", "галстуки", "броши"},
}

def _wb_text(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())

def _wb_card_sex(card):
    props = card.get("product_props") or {}
    return _wb_text(props.get("Пол")) if isinstance(props, dict) else ""

def wb_card_category(card, title=None):
    """Prefer a recognized leaf, never the requested search category."""
    card = card if isinstance(card, dict) else {}
    title = title or card.get("title")
    leaf = _wb_text(card.get("category_name"))
    path = _wb_text(card.get("category_path"))
    sex = _wb_card_sex(card)
    child = r"\b(?:детск\w*|подростков\w*|мальчик\w*|девочк\w*|малыш\w*|новорожден\w*|кукл\w*)\b"
    if re.search(child, " ".join((leaf, path, sex, _wb_text(title)))):
        return None
    # A complete suit is not an individual top/bottom/outerwear item.
    # Technical footwear and underwear are outside the current outfit taxonomy.
    if re.search(r"\b(?:костюм\w*|пижам\w*|белье|боди|гетр\w*|носк\w*|колгот\w*|купальник\w*|дайвинг\w*|аквашуз\w*)\b", leaf + " " + path):
        return None
    for category, names in _WB_LEAF_CATEGORIES.items():
        if leaf in names:
            return category
    return wb_category(title)

def wb_card_gender_allowed(card, gender, title=None):
    card = card if isinstance(card, dict) else {}
    sex = _wb_card_sex(card)
    if re.search(r"\b(?:детск\w*|подростков\w*|мальчик\w*|девочк\w*|малыш\w*)\b", sex):
        return False
    if "унисекс" in sex:
        return True
    male = bool(re.search(r"\bмужск\w*\b|\bмужчин\w*\b", sex))
    female = bool(re.search(r"\bженск\w*\b|\bженщин\w*\b", sex))
    if male or female:
        g = _wb_text(gender)
        if g in {"female", "woman", "женский"}:
            return female
        if g in {"male", "man", "мужской"}:
            return male
        return True
    return wb_gender_allowed(title or card.get("title"), gender)


def wb_size_variant(variant, category):
    result = dict(variant)

    if category == "shoes":
        name = str(result.get("name") or "").strip()
        original = str(
            result.get("orig_name")
            or result.get("origName")
            or ""
        ).strip()

        if not re.fullmatch(r"(?:RU\s*)?\d{2}", name, re.I):
            if re.fullmatch(r"\d{2}", original):
                if 30 <= int(original) <= 50:
                    result["name"] = original

    return result


def normalize_wb_card(card: dict, external_id: int, category: str | None,
                      pickup_point_id: int | None) -> dict | None:
    """Only explicitly available variants enter available_sizes. Unknown is not zero."""
    if str(card.get("item_id")) != str(external_id):
        raise ProviderError("bhapi_product_id_mismatch")
    category = wb_card_category(card)
    if category is None:
        return None

    variants = [
        wb_size_variant(v, category)
        for v in card.get("sizes", [])
        if isinstance(v, dict)
    ]
    available = [v for v in variants if v.get("availability_status") == "in_stock"
                 and number(v.get("availability")) not in (None, 0)]
    if category != "accessory" and not available:
        return None
    priced = [(v, number((v.get("price_info") or {}).get("pre_sale_price"))) for v in available]
    priced = [(v, p) for v, p in priced if p is not None]
    if category != "accessory" and not priced:
        return None
    price = min((p for _, p in priced), default=None)
    if price is None:
        price = number((card.get("price_info") or {}).get("pre_sale_price"))
    images = card.get("main_imgs") or []
    image = next((v for v in images if isinstance(v, str) and v.startswith("https://")), None)
    if not card.get("title") or price is None or not image or not category:
        return None
    # Persist source variants and observations; the existing Product JSONB needs no migration.
    observed = datetime.now(timezone.utc).isoformat()
    return {
        "marketplace": "wildberries", "external_id": external_id,
        "name": card["title"], "category": category, "description": card.get("desc"),
        "brand": card.get("brand"), "price": price, "image_url": image,
        "product_url": f"https://www.wildberries.ru/catalog/{external_id}/detail.aspx",
        "sizes": [v for v, _ in priced],
        "rating": (card.get("review_info") or {}).get("rating_star"),
        "feedbacks": (card.get("review_info") or {}).get("review_count"),
        "imt_id": card.get("imt_id"),
        "raw_data": {"provider": "bhapi", "observed_at": observed,
                     "pickup_point_id": pickup_point_id, "card": card},
    }


class BhapiWbCatalog:
    def __init__(self, transport: PaidTransport, token: str, *,
                 limit: int = 20, pickup_point_id: int | None = None):
        if not token:
            raise ProviderError("BHAPI_WB_TOKEN is not configured")
        self.transport, self.token = transport, token
        self.limit, self.pickup_point_id = limit, pickup_point_id
        self.cards: dict[int, dict] = {}

    async def _request(self, method, url, **kwargs):
        for attempt in range(1, 4):
            try:
                return await self.transport.request(method, url, **kwargs)
            except ProviderError as exc:
                # Explicit provider advice is required: an ambiguous failed call may be billed.
                if (attempt == 3 or exc.status not in {502, 503, 504}
                        or exc.retry_action != 'wait'):
                    raise
                delay = exc.retry_after if exc.retry_after is not None else 2 ** attempt
                if delay > 30:
                    raise  # Do not shorten a provider-mandated cooldown.
                log.warning('bhapi_retry attempt=%s next_attempt=%s delay=%s request_id=%s',
                            attempt, attempt + 1, delay, exc.request_id)
                await asyncio.sleep(max(1, delay))

    async def get_product(self, external_id: int, category: str | None) -> dict | None:
        if external_id not in self.cards:
            params = {"url": f"https://www.wildberries.ru/catalog/{external_id}/detail.aspx"}
            if self.pickup_point_id is not None:
                params["pickup_point_id"] = self.pickup_point_id
            self.cards[external_id] = unwrap_bhapi(await self._request(
                "GET", "https://bhapi.ru/wb/api/v1/item/by-url",
                headers={"X-API-Token": self.token}, params=params))
        return normalize_wb_card(self.cards[external_id], external_id, category, self.pickup_point_id)

    async def search_ids(self, search_query, page=1, price_from=None,
                         price_to=None, fallback_category=None,
                         preset=None, preset_filters=None):
        payload = {"query": search_query, "page": page, "max_links": self.limit,
                   "sort": "rate"}
        if price_from is not None:
            payload["min_price"] = math.ceil(price_from)
        if price_to is not None:
            payload["max_price"] = math.floor(price_to)
        if self.pickup_point_id is not None:
            payload["pickup_point_id"] = self.pickup_point_id
        if preset and preset_filters:
            payload["preset"] = preset
            payload["preset_filters"] = preset_filters
        log.info("bhapi_search category=%s payload=%s", fallback_category, payload)
        data = unwrap_bhapi(await self._request(
            "POST", "https://bhapi.ru/wb/api/v1/search",
            headers={"X-API-Token": self.token}, json=payload))
        if not isinstance(data.get("products"), list) and not isinstance(data.get("links"), list):
            raise ProviderError("bhapi_invalid_search_schema")
        ids = []
        for item in data.get("products", []):
            if isinstance(item, dict) and str(item.get("id", "")).isdigit():
                ids.append(int(item["id"]))
        for link in data.get("links", []):
            match = re.fullmatch(r"https://www\.wildberries\.ru/catalog/(\d+)/detail\.aspx", str(link))
            if match:
                ids.append(int(match[1]))
        return list(dict.fromkeys(ids))[:self.limit]

    async def search_products(self, search_query, page=1, price_from=None,
                              price_to=None, fallback_category=None):
        payload = {"query": search_query, "page": page, "max_links": self.limit,
                   "sort": "rate"}
        if price_from is not None:
            payload["min_price"] = math.ceil(price_from)
        if price_to is not None:
            payload["max_price"] = math.floor(price_to)
        if self.pickup_point_id is not None:
            payload["pickup_point_id"] = self.pickup_point_id
        log.info("bhapi_search category=%s payload=%s", fallback_category, payload)
        data = unwrap_bhapi(await self._request(
            "POST", "https://bhapi.ru/wb/api/v1/search",
            headers={"X-API-Token": self.token}, json=payload))
        if not isinstance(data.get("products"), list) and not isinstance(data.get("links"), list):
            raise ProviderError("bhapi_invalid_search_schema")
        ids = []
        for item in data.get("products", []):
            if isinstance(item, dict) and str(item.get("id", "")).isdigit():
                ids.append(int(item["id"]))
        for link in data.get("links", []):
            match = re.fullmatch(r"https://www\.wildberries\.ru/catalog/(\d+)/detail\.aspx", str(link))
            if match:
                ids.append(int(match[1]))
        products = []
        last_card_error = None
        consecutive_errors = 0
        for external_id in list(dict.fromkeys(ids))[:self.limit]:
            try:
                card = await self.get_product(external_id, fallback_category)
            except ProviderError as exc:
                # A bad card must not discard valid candidates. Quota/auth errors remain fatal.
                if exc.status == 404 or str(exc) == 'provider_http_404':
                    continue
                if exc.status in {502, 503, 504}:
                    last_card_error = exc
                    consecutive_errors += 1
                    log.warning('bhapi_card_skipped sku=%s status=%s code=%s request_id=%s',
                                external_id, exc.status, exc.code, exc.request_id)
                    if consecutive_errors >= 3:
                        break  # Avoid spending the whole budget during a provider outage.
                    continue
                raise
            consecutive_errors = 0
            if card and (price_from is None or card["price"] >= price_from) and (
                    price_to is None or card["price"] <= price_to):
                products.append(card)
        if not products and last_card_error is not None:
            raise last_card_error
        log.info("bhapi_search_result query=%r products=%s", search_query, len(products))
        return products


class MpdownReviews:
    def __init__(self, transport: PaidTransport, token: str, *, limit=20, max_pages=2):
        if not token:
            raise ProviderError("MPDOWN_API_KEY is not configured")
        self.transport, self.token = transport, token
        self.limit, self.max_pages = limit, max_pages

    async def get_reviews(self, product):
        market = {"wildberries": "wb", "ozon": "ozon"}.get(product.marketplace)
        if market is None or not str(product.external_id).isdigit():
            raise ProviderError("unsupported_review_product")
        reviews, seen = [], set()
        for page in range(1, self.max_pages + 1):
            body = await self.transport.request(
                "GET", f"https://mpdown.ru/api/v1/reviews/{product.external_id}",
                headers={"X-API-Key": self.token},
                params={"market": market, "page": page, "media": 0, "only_sku": 1})
            if body.get("success") is not True or not isinstance(body.get("reviews"), list):
                raise ProviderError("mpdown_invalid_reviews_schema")
            returned_sku = (body.get("product") or {}).get("sku")
            if returned_sku is not None and str(returned_sku) != str(product.external_id):
                raise ProviderError("mpdown_product_id_mismatch")
            for row in body["reviews"]:
                if not isinstance(row, dict):
                    continue
                row_sku = row.get("sku")
                if row_sku is not None and str(row_sku) != str(product.external_id):
                    continue
                text = row.get("text")
                if not isinstance(text, str) or not text.strip():
                    continue
                text = " ".join(text.split())
                size = str(row["size"]).strip() if row.get("size") is not None else None
                key = (text.casefold(), size)
                if key in seen:
                    continue
                seen.add(key)
                reviews.append({"text": text, "size": size})
                if len(reviews) >= self.limit:
                    break
            if len(reviews) >= self.limit or not body["reviews"]:
                break
            total_pages = body.get("total_pages")
            if isinstance(total_pages, int) and page >= total_pages:
                break
        return {"model_id": str(product.external_id), "reviews": reviews}


class YandexReviews:
    def __init__(self, marketplace):
        self.marketplace = marketplace

    async def get_reviews(self, product):
        if product.marketplace != "yandex_market":
            raise ProviderError("unsupported_review_product")
        return await self.marketplace.get_fit_data(product.product_url)


class NoReviews:
    async def get_reviews(self, product):
        return {"model_id": str(product.external_id), "reviews": []}


class ProviderRegistry:
    """One registry per generation: shared bounded call budget and HTTP session."""
    def __init__(self, settings, pickup_point_id: int | None = None):
        self.settings = settings
        self.pickup_point_id = pickup_point_id

    async def __aenter__(self):
        s = self.settings
        self.client = httpx.AsyncClient(timeout=s.marketplace_timeout_seconds,
                                        follow_redirects=False)
        self.budget = CallBudget(
            min(60, s.marketplace_max_calls)
            if s.catalog_provider == "bhapi_wb"
            else s.marketplace_max_calls
        )
        transport = PaidTransport(self.client, self.budget)
        try:
            # Lazy import keeps standalone provider probes independent of DB/GigaChat.
            from app.services.marketplaces.yandex_market import YandexMarketMarketplace
            legacy = YandexMarketMarketplace()
            self.catalog = legacy if s.catalog_provider == "yandex_market" else BhapiWbCatalog(
                transport, s.bhapi_wb_token.get_secret_value(),
                limit=s.marketplace_search_limit, pickup_point_id=(
                    self.pickup_point_id
                    if self.pickup_point_id is not None
                    else s.wb_pickup_point_id
                ))
            if s.reviews_provider == "mpdown":
                self.reviews = MpdownReviews(transport, s.mpdown_api_key.get_secret_value(),
                    limit=s.marketplace_review_limit, max_pages=s.marketplace_review_max_pages)
            elif s.reviews_provider == "apify":
                from app.services.marketplaces.apify_reviews import ApifyReviews
                self.reviews = ApifyReviews(
                    transport, s.apify_api_token.get_secret_value(),
                    limit=s.marketplace_review_limit,
                    run_cap_usd=s.apify_run_cap_usd,
                    generation_cap_usd=s.apify_generation_cap_usd,
                    timeout_seconds=s.apify_reviews_timeout_seconds,
                    allow_group_reviews=s.apify_allow_group_reviews,
                )
            elif s.reviews_provider == "yandex_market":
                if s.catalog_provider != "yandex_market":
                    raise ProviderError("WB catalog requires apify, mpdown or none reviews provider")
                self.reviews = YandexReviews(legacy)
            else:
                self.reviews = NoReviews()
        except Exception:
            await self.client.aclose()
            raise
        return self

    async def __aexit__(self, *exc):
        log.info("provider_generation_calls=%s limit=%s", self.budget.used, self.budget.limit)
        await self.client.aclose()


def wb_gender_allowed(title, gender):
    title = str(title or "").casefold().replace("ё", "е")
    gender = str(gender or "").casefold()

    male = bool(re.search(
        r"\bмужск\w*\b|\bдля мужчин\b", title
    ))
    female = bool(re.search(
        r"\bженск\w*\b|\bдля женщин\b", title
    ))

    if re.search(r"\bунисекс\b", title):
        return True

    if gender in {"female", "woman", "женский"}:
        return not male or female

    if gender in {"male", "man", "мужской"}:
        return not female or male

    return True
