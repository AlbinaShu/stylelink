from copy import deepcopy
from types import SimpleNamespace
import asyncio
import json
import logging
from uuid import UUID, uuid5

from app.core.config import settings
from app.services.marketplaces.providers import ProviderRegistry, ProviderError

from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal
from app.models.generation import Generation
from app.models.generation_search_item import GenerationSearchItem
from app.models.generation_search_item_product import (
    GenerationSearchItemProduct,
)
from app.models.outfit import Outfit
from app.models.outfit_item import OutfitItem
from app.models.product import Product
from app.models.profile import Profile
from app.schemas.fashion_clip import (
    FashionClipContext,
    FashionClipProduct,
    FashionClipRequest,
    FashionClipResponse,
)
from app.schemas.size_shift import (
    SizeShiftProduct,
    SizeShiftRequest,
    SizeShiftResponse,
)
from app.services.gigachat import GigaChatService
from app.services.generation_failures import failure_for_exception, safe_details
from app.services.ab.outfit_presentation import get_layout
from app.services.collage_images import queue_collage
from app.services.ml.fashion_clip_client import FashionClipClient
from app.services.ml.size_shift_client import SizeShiftClient, SizeShiftError
from app.services.product_service import ProductService
from app.services.size_recommendation_service import SizeRecommendationService

logger = logging.getLogger(__name__)


def diagnostic(event, **fields):
    from app.services.office import trace

    trace.record("backend", event, **fields)
    logger.info(json.dumps(
        {"event": event, **fields},
        ensure_ascii=False,
        default=str,
    ))


# STYLELINK_OUTFIT_INTELLIGENCE_V1
import math
import re


def _stylelink_quality_score(product):
    """Оценка качества по реальным полям карточки."""
    def number(value):
        try:
            result = float(value)
            return result if math.isfinite(result) else 0.0
        except (TypeError, ValueError, OverflowError):
            return 0.0

    rating = number(getattr(product, "rating", None))
    review_rating = number(
        getattr(product, "review_rating", None)
    )
    feedbacks = max(
        0.0, number(getattr(product, "feedbacks", None))
    )

    valid_ratings = [
        r for r in (rating, review_rating)
        if 1.0 <= r <= 5.0
    ]

    if not valid_ratings:
        return 0.0

    r = sum(valid_ratings) / len(valid_ratings)

    # Сглаживание: товар с одним отзывом не должен
    # автоматически побеждать товар с сотнями отзывов.
    confidence = feedbacks / (feedbacks + 30.0)
    adjusted = 3.8 + (r - 3.8) * confidence

    return (
        (adjusted - 3.8) * 10.0
        + min(math.log1p(feedbacks), 9.0) * 0.35
    )


def _stylelink_context_text(generation):
    return " ".join(
        str(getattr(generation, field, "") or "")
        for field in ("occasion", "style", "prompt")
    ).lower()


def _stylelink_is_inappropriate(product, context):
    """Только явные конфликты назначения, без агрессивной цензуры."""
    name = str(getattr(product, "name", "") or "").lower()
    description = str(
        getattr(product, "description", "") or ""
    ).lower()[:400]

    text = name + " " + description

    home_words = (
        "домашние тапочки",
        "тапочки домашние",
        "тапочки комнатные",
        "комнатные тапочки",
        "домашние шлепанцы",
        "тапки домашние",
        "пижама",
        "пижамный комплект",
        "халат банный",
        "халат домашний",
    )

    outdoor = any(word in context for word in (
        "прогул", "улиц", "город", "офис",
        "работ", "делов", "свидан", "вечерин",
        "restaurant", "office", "walk",
        "casual", "street",
    ))

    if outdoor and any(word in text for word in home_words):
        return True

    office = any(word in context for word in (
        "офис", "делов", "business", "office"
    ))

    if office and any(word in text for word in (
        "пляжные шлепанцы",
        "пляжные тапочки",
        "купальник",
        "плавки",
    )):
        return True

    return False


def _stylelink_rank_products(products, generation, limit, *, prefer_model_diversity=False, roles_by_id=None):
    from app.services.office import trace
    from app.services.marketplaces.yandex_model_identity import family_key

    """Балансируем качество, категории и порядок кандидатов."""
    context = _stylelink_context_text(generation)

    accepted = [
        product for product in products
        if not _stylelink_is_inappropriate(product, context)
    ]

    groups = {}
    for product in accepted:
        category = str(
            (roles_by_id or {}).get(str(product.id), getattr(product, "category", "")) or "other"
        )
        groups.setdefault(category, []).append(product)

    for group in groups.values():
        group.sort(
            key=_stylelink_quality_score,
            reverse=True,
        )

    # Round-robin: не отдаём все 100 мест одной категории.
    selected = []
    seen_models = {category:set() for category in groups}
    while len(selected) < limit and any(groups.values()):
        ordered_categories = sorted(
            groups,
            key=lambda c: (
                -_stylelink_quality_score(groups[c][0])
                if groups[c] else float("inf"),
                c,
            ),
        )

        for category in ordered_categories:
            if groups[category] and len(selected) < limit:
                group=groups[category]
                index=0
                if prefer_model_diversity:
                    best=_stylelink_quality_score(group[0])
                    index=next((i for i,p in enumerate(group) if _stylelink_quality_score(p)==best
                                and family_key(p) and family_key(p) not in seen_models[category]),0)
                chosen=group.pop(index)
                selected.append(chosen)
                if prefer_model_diversity and family_key(chosen):
                    seen_models[category].add(family_key(chosen))

    if trace.enabled():
        allowed = {p.id for p in accepted}
        positions = {p.id: index for index, p in enumerate(selected, 1)}
        trace.record("backend", "quality_ranking", candidates=[{
            "sku": str(p.external_id), "product_id": str(p.id),
            "score": _stylelink_quality_score(p) if p.id in allowed else None,
            "rank": positions.get(p.id),
            "decision": "selected" if p.id in positions else "candidate_limit" if p.id in allowed else "inappropriate",
        } for p in products])
    return selected


def _stylelink_deduplicate_outfits(outfits):
    """Удаляем полностью идентичные наборы товаров."""
    result = []
    seen = set()

    for outfit in outfits:
        ids = tuple(sorted(
            str(item.product_id)
            for item in outfit.items
        ))

        if ids in seen:
            continue

        seen.add(ids)
        result.append(outfit)

    return result


class GenerationPipeline:
    PALETTE_CANDIDATE_LIMIT = 8
    MAX_FASHION_CLIP_PRODUCTS = 100

    async def run(self, generation_id: UUID) -> None:
        try:
            async with AsyncSessionLocal() as db:
                generation = await db.get(Generation, generation_id)
                if generation is None:
                    return
                pickup_point_id = generation.wb_pickup_point_id
                occasion, style = generation.occasion, generation.style

            async with ProviderRegistry(
                settings, pickup_point_id=pickup_point_id, occasion=occasion, style=style
            ) as providers:
                await self._run(generation_id, providers)
        except Exception as error:
            # Includes configuration failures before the main pipeline starts.
            async with AsyncSessionLocal() as db:
                generation = await db.get(Generation, generation_id)
                if generation is not None and generation.status != "completed":
                    if settings.office_v013_enabled and generation.error_code is None:
                        from dataclasses import asdict
                        from app.services.office.contracts import CONTRACT_VERSION, OfficeBlocked
                        from app.services.office.runtime import provider_outcome

                        outcome = provider_outcome(error,"precheck")
                        generation.office_contract = {**(generation.office_contract or {}),"version":CONTRACT_VERSION,"outcome":asdict(outcome)}
                        generation.error_code = failure_for_exception(OfficeBlocked(outcome), generation.status)
                    if generation.error_code is None:
                        generation.error_code = failure_for_exception(error, generation.status)
                    generation.status = "failed"
                    await db.commit()
            raise

    async def _palette_search_groups(self, db, generation):
        from app.services.office import trace
        from app.services.palette_planning import PalettePlan, load_palette

        await db.execute(select(Generation).where(Generation.id == generation.id)
                         .with_for_update().execution_options(populate_existing=True))
        contract = generation.office_contract or {}
        saved = contract.get("palette_plan")
        if saved is not None:
            rows = await db.scalars(select(GenerationSearchItem).where(GenerationSearchItem.generation_id == generation.id))
            by_id = {str(row.id): row for row in rows}
            groups = []
            seen_ids = set()
            for entry in saved["groups"]:
                plan = PalettePlan.model_validate(entry["plan"])
                ids = entry["search_item_ids"]
                if (len(ids) != len(plan.positions) or len(set(ids)) != len(ids)
                        or seen_ids.intersection(ids) or any(key not in by_id for key in ids)):
                    raise ProviderError("empty_search_plan")
                items = [by_id[key] for key in ids]
                if any((item.item_type, item.category, item.search_query) != (position.item_type, position.category, position.search_query)
                       for item, position in zip(items, plan.positions)):
                    raise ProviderError("empty_search_plan")
                seen_ids.update(ids)
                groups.append((plan, items))
            if not groups:
                raise ProviderError("empty_search_plan")
            trace.record("backend", "palette_plans_reused", count=len(groups), version=saved["version"])
            await db.commit()
            return groups, tuple(saved["colors"])

        palette = load_palette()
        plans = await asyncio.to_thread(GigaChatService().generate_palette_plans, generation)
        groups = []
        for plan in plans:
            items = [GenerationSearchItem(generation_id=generation.id, item_type=p.item_type,
                                          category=p.category, search_query=p.search_query) for p in plan.positions]
            db.add_all(items)
            groups.append((plan, items))
        await db.flush()
        generation.office_contract = {**contract, "palette_plan": {
            "version": palette.version, "colors": palette.colors,
            "groups": [{"plan": plan.model_dump(mode="json"), "search_item_ids": [str(item.id) for item in items]}
                       for plan, items in groups],
        }}
        trace.record("backend", "palette_plans_saved", count=len(groups), version=palette.version)
        await db.commit()
        return groups, palette.colors

    async def _assemble_palette_groups(self, db, generation, providers, gender_target, groups, colors, failure_context):
        from app.services.office import trace

        selected = []
        products_used = set()
        requests = {}
        product_groups = {}
        titles = {}
        shortage = None
        for index, (plan, items) in enumerate(groups, 1):
            with trace.scope(concept_id=index):
                try:
                    request, response, products = await self._collect_outfits(
                        db, generation, providers, None, gender_target, items, failure_context,
                        palette_plan=plan, palette_colors=colors, excluded_products=products_used,
                        remaining_plans=len(groups) - index + 1,
                    )
                except ProviderError as exc:
                    if str(exc) not in {
                        "no_usable_products", "size_or_stock_unavailable", "no_category_compatible_products",
                        "no_products_with_compatible_sizes", "no_style_compatible_products",
                        "missing_required_categories", "minimum_outfit_over_budget",
                    }:
                        raise
                    shortage = exc
                    trace.record("backend", "palette_outfit_unavailable", reason=str(exc))
                    continue
                if not response.outfits:
                    trace.record("backend", "palette_outfit_unavailable", reason="fashionclip_no_outfits")
                    continue
                outfit = response.outfits[0]
                rank = len(selected) + 1
                products_used.update(item.product_id for item in outfit.items)
                selected.append(outfit.model_copy(update={"rank": rank}))
                requests[rank] = request
                product_groups[rank] = {
                    key: SimpleNamespace(**{column.key: deepcopy(getattr(product, column.key))
                                            for column in Product.__table__.columns})
                    for key, product in products.items()
                }
                titles[rank] = plan.title
        if not selected and shortage is not None:
            raise shortage
        return FashionClipResponse(generation_id=generation.id, outfits=selected), requests, product_groups, titles

    async def _collect_outfits(
        self, db, generation, providers, office, gender_target, search_items, failure_context,
        *, palette_plan=None, palette_colors=(), excluded_products=(), remaining_plans=1,
    ):
        from app.services.office import trace

        generation_id = generation.id
        search_statistics = {}
        role_colors = palette_plan.role_colors if palette_plan is not None else {}

        def check_color(product, role):
            from app.services.palette_planning import color_decision

            expected = role_colors[role]
            status, actual = color_decision(product, expected, palette_colors)
            trace.record("backend", "palette_color_decision", role=role, sku=str(product.external_id),
                         expected=expected, actual=actual, status=status)
            return status

        def record_search(event, **fields):
            diagnostic(event, **fields)
            if event == "wb_adaptive_finished":
                search_statistics.update(fields)

        for search_item in search_items:
            if office is not None:
                logger.info("office_search_plan generation_id=%s category=%s plan=%s",
                            generation.id, search_item.category, office.plan.plan_id)
            else:
                logger.info("generation_search_plan generation_id=%s category=%s query=%r",
                            generation.id, search_item.category, search_item.search_query)

        # -------------------------------------------------
        # 2. Ищем товары через выбранного провайдера
        # -------------------------------------------------

        generation.status = "searching_products"
        await db.commit()

        marketplace = providers.catalog
        product_service = ProductService()

        # Распределяем бюджет по количеству элементов образа.
        #
        # Это не жёсткий лимит итоговой стоимости:
        # диапазоны нужны только для формирования более
        # релевантного по цене пула товаров для FashionCLIP.
        item_count = len(office.plan.slots) if office is not None and office.alternative_search_enabled else len(search_items)

        target_price: float | None = None
        price_to: float | None = None

        if generation.budget is not None and item_count > 0:
            target_price = (
                float(generation.budget) / item_count
            )
            price_to = target_price * 1.20

        regional_products = {}

        if settings.catalog_provider == "bhapi_wb":
            # STYLELINK_WB_ADAPTIVE_V4
            from app.services.wb_adaptive_search import adaptive_search

            context = _stylelink_context_text(generation)

            groups = await adaptive_search(
                marketplace,
                generation,
                search_items,
                record_search,
                lambda product: _stylelink_is_inappropriate(product, context),
                **({"color_check": check_color, "remaining_plans": remaining_plans,
                    "single_search_limit": self.PALETTE_CANDIDATE_LIMIT} if palette_plan is not None else {}),
            )

            saved_categories = set()

            for search_item in search_items:
                await db.execute(
                    delete(GenerationSearchItemProduct).where(
                        GenerationSearchItemProduct.generation_search_item_id
                        == search_item.id
                    )
                )

                if search_item.category in saved_categories:
                    continue

                saved_categories.add(search_item.category)

                saved_products = await product_service.save_search_products(
                    db=db,
                    search_item=search_item,
                    products=groups.get(search_item.category, []),
                )

                for product in saved_products:
                    await db.refresh(product)
                    snapshot = {
                        column.key: deepcopy(getattr(product, column.key))
                        for column in Product.__table__.columns
                    }
                    regional_products[product.id] = SimpleNamespace(**snapshot)
        else:
            for search_item in search_items:
                products = []
                search_options = {"fallback_category": search_item.category}
                if office is not None and office.alternative_search_enabled and settings.catalog_provider == "yandex_market":
                    if sum(item.category == search_item.category for item in search_items) > 1:
                        search_options.update(candidate_limit=8, diversity_enabled=True)
                if office is not None and settings.office_experiment_iteration3_enabled and settings.catalog_provider=="yandex_market":
                    search_options["diversity_enabled"] = True
                    slot=next(s for s in office.plan.slots if s.category==search_item.category)
                    if slot.category=="outerwear" and slot.compatible_types==("shirt",):
                        search_options["fallback_category"]="top"
                search_query = search_item.search_query
                if settings.catalog_provider == "yandex_market" and settings.yandex_season_relevance_enabled:
                    from dataclasses import asdict
                    from app.services.marketplaces.season_relevance import normalize_search_season
                    season_query = normalize_search_season(search_query, generation.season, search_item.category)
                    search_query = season_query.query
                    search_options["target_season"] = generation.season
                    diagnostic("yandex_season_query", generation_id=generation_id,
                               source_query_id=str(search_item.id), category=search_item.category,
                               **asdict(season_query))
                if gender_target is not None:
                    search_options.update(target_gender=gender_target.line, gender_source=gender_target.source)
                    diagnostic(
                        "yandex_search_gender_target",
                        generation_id=generation_id,
                        category=search_item.category,
                        target=gender_target.line,
                        source=gender_target.source,
                    )
                if settings.catalog_provider == "yandex_market" and settings.yandex_size_filter_enabled:
                    target_size = SizeRecommendationService.target_size_for_category(
                        category=search_options["fallback_category"],
                        gender=generation.gender,
                        chest=generation.chest,
                        waist=generation.waist,
                        hips=generation.hips,
                        shoe_size=getattr(generation, "shoe_size", None),
                    )
                    search_options["target_size"] = target_size
                    if office is not None and target_size is None and search_item.category != "accessory":
                        office.stop(blocked("ATTR_UNKNOWN", "precheck", missing=(f"size:{search_item.category}",), origin="user"))
                    if office is not None:
                        diagnostic("yandex_search_size_target",generation_id=generation_id,category=search_item.category,target_known=target_size is not None)
                    else:
                        diagnostic(
                            "yandex_search_size_target",
                            generation_id=generation_id,
                            category=search_item.category,
                            target_size=target_size,
                            allowed_sizes=SizeRecommendationService.search_sizes(target_size, search_item.category),
                        )

                async def search_with_context(**price_options):
                    options = {**search_options, **price_options}
                    if palette_plan is not None:
                        options.update(candidate_limit=self.PALETTE_CANDIDATE_LIMIT, single_page=True, verify_colors=True)
                        trace.record("backend", "palette_search_request", role=search_item.category, query=search_query, options=options)
                        cards = await marketplace.search_products(search_query, **options)
                        return [card for card in cards[:self.PALETTE_CANDIDATE_LIMIT]
                                if card.get("category") == search_item.category
                                and check_color(SimpleNamespace(**card), search_item.category) == "MATCH"]
                    if office is not None:
                        if search_query != search_item.search_query:
                            return await office.search(marketplace, search_item, options, query=search_query)
                        return await office.search(marketplace, search_item, options)
                    return await marketplace.search_products(search_query, **options)

                if palette_plan is not None:
                    products = await search_with_context(price_to=price_to)
                elif target_price is not None:
                    # Ступенчато расширяем только нижнюю границу.
                    #
                    # При target_price = 10 000 ₽:
                    # 1. 5 500–12 000 ₽
                    # 2. 3 500–12 000 ₽
                    # 3. 2 000–12 000 ₽
                    price_from_steps = (
                        (0.0,) if settings.catalog_provider != "yandex_market"
                        else (target_price * 0.55, target_price * 0.35, target_price * 0.20)
                    )

                    for price_from in price_from_steps:
                        products = await search_with_context(price_from=price_from, price_to=price_to)

                        if products:
                            break

                # Последний fallback:
                # если ни один ценовой диапазон не дал товаров,
                # ищем без ограничения по цене.
                if palette_plan is None and not products and (
                    target_price is None or settings.catalog_provider == "yandex_market"
                ):
                    products = await search_with_context()

                # A manual retry must not include stale candidates from an earlier attempt.
                await db.execute(delete(GenerationSearchItemProduct).where(
                    GenerationSearchItemProduct.generation_search_item_id == search_item.id))
                saved_products = await product_service.save_search_products(
                    db=db,
                    search_item=search_item,
                    products=products,
                )
                if office is not None:
                    office.bind_saved(saved_products)

                if settings.catalog_provider == "bhapi_wb":
                    for product in saved_products:
                        await db.refresh(product)
                        snapshot = {
                            column.key: deepcopy(getattr(product, column.key))
                            for column in Product.__table__.columns
                        }
                        regional_products[product.id] = SimpleNamespace(
                            **snapshot
                        )


        # Сохраняем найденные Product и связи.
        await db.commit()

        # -------------------------------------------------
        # 3. Собираем уникальные Product этой генерации
        # -------------------------------------------------

        products_result = await db.execute(
            select(Product)
            .join(
                GenerationSearchItemProduct,
                GenerationSearchItemProduct.product_id
                == Product.id,
            )
            .join(
                GenerationSearchItem,
                GenerationSearchItem.id
                == GenerationSearchItemProduct
                .generation_search_item_id,
            )
            .where(
                GenerationSearchItem.id.in_([item.id for item in search_items])
            )
            .order_by(
                GenerationSearchItemProduct.position.asc()
            )
        )

        found_products = office.products() if office is not None else (
            list(regional_products.values())
            if settings.catalog_provider == "bhapi_wb"
            else list(products_result.scalars().all())
        )

        # Один Product может попасть через несколько
        # поисковых запросов. Оставляем каждый UUID один раз.
        unique_products: list[Product] = []
        seen_product_ids: set[UUID] = set()

        for product in found_products:
            if product.id in excluded_products:
                trace.record("backend", "candidate_excluded", sku=str(product.external_id), reason="already_used_in_outfit")
                continue
            if product.id in seen_product_ids:
                trace.record("backend", "candidate_excluded", sku=str(product.external_id), reason="duplicate_product_uuid")
                continue

            seen_product_ids.add(product.id)

            # В FashionCLIP отправляем только карточки,
            # для которых есть обязательные данные.
            if not product.name:
                trace.record("backend", "candidate_excluded", sku=str(product.external_id), reason="missing_name")
                continue

            if not product.category:
                trace.record("backend", "candidate_excluded", sku=str(product.external_id), reason="missing_category")
                continue

            if product.price is None:
                trace.record("backend", "candidate_excluded", sku=str(product.external_id), reason="missing_price")
                continue

            if not product.image_url:
                trace.record("backend", "candidate_excluded", sku=str(product.external_id), reason="missing_image")
                continue

            unique_products.append(product)

            # STYLELINK_OUTFIT_INTELLIGENCE_V1
            # Не обрываем сбор до оценки качества.

        # -------------------------------------------------
        # 4. Если товаров нет — валидный пустой результат
        # -------------------------------------------------

        diagnostic(
            "products_filtered",
            generation_id=generation_id,
            usable_products=len(unique_products),
        )

        if not unique_products:
            if office is not None:
                office.no_candidates()
            diagnostic(
                "generation_empty",
                generation_id=generation_id,
                reason="no_usable_products",
            )
            failure_context["missing"] = list(dict.fromkeys(item.category for item in search_items))
            rejected = search_statistics.get("rejected", {})
            reasons = {key for counts in rejected.values() for key, count in counts.items() if count}
            if reasons == {"size_or_stock_unavailable"}:
                raise ProviderError("size_or_stock_unavailable")
            raise ProviderError("no_usable_products")

        # -------------------------------------------------
        # 5. Формируем FashionCLIP request
        # -------------------------------------------------

        generation.status = "forming_outfits"
        await db.commit()


        # STYLELINK_WB_CATEGORY_GUARD_V3
        if settings.catalog_provider == "bhapi_wb":
            from app.services.marketplaces.providers import (
                wb_category,
                wb_gender_allowed,
            )

            before_category_guard = len(unique_products)

            unique_products = [
                product
                for product in unique_products
                if wb_category(product.name) == product.category
                and wb_gender_allowed(product.name, generation.gender)
            ]

            diagnostic(
                "wb_category_guard",
                generation_id=generation_id,
                accepted=len(unique_products),
                excluded=before_category_guard - len(unique_products),
            )

            if not unique_products:
                raise ProviderError("no_category_compatible_products")

        # STYLELINK_UNIVERSAL_SIZE_FILTER_V1
        # Размер проверяется ДО FashionCLIP.
        # Если размер известен, допускаем только подтвержденное
        # совпадение с реальными размерами продавца.
        size_checked_products = []
        size_excluded_count = 0

        for product in unique_products:
            category = (product.category or "").lower()

            if category in {
                "accessory", "accessories", "аксессуары"
            }:
                size_checked_products.append(product)
                trace.record("backend", "size_decision", sku=str(product.external_id), decision="retained",
                             reason="size_not_applicable")
                continue

            available = (
                SizeRecommendationService.normalize_available_sizes(
                    product.sizes, category
                )
            )

            is_shoes = category in {
                "shoes", "shoe", "footwear", "обувь"
            }

            target = SizeRecommendationService.target_size_for_category(
                category=category,
                gender=generation.gender,
                chest=generation.chest,
                waist=generation.waist,
                hips=generation.hips,
                shoe_size=getattr(generation, "shoe_size", None),
            )

            if target is None:
                if is_shoes:
                    has_measurements = generation.shoe_size is not None
                elif category == "bottom":
                    has_measurements = generation.waist is not None or generation.hips is not None
                else:
                    has_measurements = generation.chest is not None
                if has_measurements:
                    # A supplied measurement outside the supported size grid
                    # cannot confirm any seller size.
                    size_excluded_count += 1
                    trace.record("backend", "size_decision", sku=str(product.external_id), decision="excluded",
                                 reason="target_size_unavailable", available_sizes=available)
                    continue
                # Без данных анкеты не угадываем размер.
                size_checked_products.append(product)
                trace.record("backend", "size_decision", sku=str(product.external_id), decision="retained",
                             reason="target_size_unknown", available_sizes=available)
                continue

            if settings.catalog_provider == "yandex_market" and settings.yandex_size_filter_enabled:
                selected = SizeRecommendationService.select_search_candidate_size(target, available, category)
            else:
                selected = SizeRecommendationService.select_available_size(target, available, category=category)

            if selected is None:
                # Нет подтвержденного размера пользователя:
                # не передаем товар в FashionCLIP.
                size_excluded_count += 1
                trace.record("backend", "size_decision", sku=str(product.external_id), decision="excluded",
                             reason="no_compatible_size", target=target, available_sizes=available)
                continue

            size_checked_products.append(product)
            trace.record("backend", "size_decision", sku=str(product.external_id), decision="retained",
                         target=target, available_sizes=available, selected_size=selected)

        diagnostic(
            "universal_size_filter",
            generation_id=generation_id,
            accepted=len(size_checked_products),
            excluded=size_excluded_count,
        )

        if not size_checked_products:
            if office is not None:
                office.no_candidates()
            failure_context["missing"] = list(dict.fromkeys(product.category for product in unique_products))
            raise ProviderError(
                "no_products_with_compatible_sizes"
            )

        unique_products = size_checked_products

        # STYLELINK_OUTFIT_INTELLIGENCE_V1
        before_quality = len(unique_products)

        roles_by_id = ({key: candidate.role for key,candidate in office.candidates.items()}
                       if office is not None and settings.office_experiment_iteration3_enabled else {})
        unique_products = _stylelink_rank_products(
            unique_products,
            generation,
            self.MAX_FASHION_CLIP_PRODUCTS,
            prefer_model_diversity=office is not None and settings.office_experiment_iteration3_enabled,
            roles_by_id=roles_by_id,
        )

        diagnostic(
            "outfit_intelligence_candidates",
            generation_id=generation_id,
            before=before_quality,
            after=len(unique_products),
            removed=before_quality - len(unique_products),
        )

        if not unique_products:
            if office is not None:
                office.no_candidates("ASSEMBLER_COVERAGE_LIMIT", assembler=True)
            raise ProviderError(
                "no_style_compatible_products"
            )

        if settings.catalog_provider == "bhapi_wb" or palette_plan is not None:
            from app.services.wb_adaptive_search import preflight

            report = preflight(
                unique_products,
                list(dict.fromkeys(i.category for i in search_items)),
                generation.budget,
            )

            diagnostic(
                "palette_fashionclip_preflight" if palette_plan is not None else "wb_fashionclip_preflight",
                generation_id=generation_id,
                **report,
            )

            if report["reason"]:
                failure_context.update(report)
                raise ProviderError(report["reason"])

        if office is not None:
            office.prepare_submission(unique_products)
            await db.commit()

        fashion_clip_products = [
            FashionClipProduct(
                product_id=product.id,
                name=product.name,
                category=roles_by_id.get(str(product.id), product.category),
                price=float(product.price),
                image_url=product.image_url,
                description=product.description,
                colors=product.colors,
                **({"model_key":identity.get("family_key"),"verified_color":identity.get("color"),
                    "silhouette":identity.get("silhouette"),"cut":identity.get("cut")}
                   if office is not None and settings.office_experiment_iteration3_enabled else {}),
            )
            for product in unique_products
            for identity in [((getattr(product,"raw_data",None) or {}).get("model_identity") or {})]
        ]

        fashion_clip_request = FashionClipRequest(
            generation_id=uuid5(generation.id, str(search_items[0].id)) if palette_plan is not None else generation.id,
            context=FashionClipContext(
                prompt=generation.prompt,
                style=generation.style,
                occasion=generation.occasion,
                budget=generation.budget,
            ),
            products=fashion_clip_products,
            outfit_count=1 if palette_plan is not None else settings.outfit_count,
            experimental_diversity=True if office is not None and settings.office_experiment_iteration3_enabled else None,
            required_categories=(list(dict.fromkeys(item.category for item in search_items))
                                 if palette_plan is not None or office is not None or settings.catalog_provider != 'yandex_market' else None),
        )

        # -------------------------------------------------
        # 6. Первый реальный HTTP-вызов ML
        # -------------------------------------------------

        fashion_clip = FashionClipClient()

        if trace.enabled():
            trace.record("fashionclip", "backend_request", payload=fashion_clip_request.model_dump(mode="json"))
        fashion_clip_response = (
            await fashion_clip.create_outfits(
                fashion_clip_request
            )
        )

        if office is not None:
            rows = await db.execute(select(Product).where(Product.id.in_([p.id for p in unique_products])).execution_options(populate_existing=True))
            fashion_clip_response = office.validate_response(fashion_clip_response, list(rows.scalars().all()))

        if trace.enabled():
            trace.record("backend", "validated_outfits", response=fashion_clip_response.model_dump(mode="json"))

        # Защита от ответа не для нашей Generation.
        if (
            fashion_clip_response.generation_id
            != fashion_clip_request.generation_id
        ):
            raise RuntimeError(
                "FashionCLIP returned wrong generation_id"
            )

        # -------------------------------------------------
        # 7. Загружаем Product в словарь по UUID
        # -------------------------------------------------

        products_by_id = {
            product.id: product
            for product in unique_products
        }

        return fashion_clip_request, fashion_clip_response, products_by_id

    async def _run(self, generation_id: UUID, providers) -> None:
        from app.services.office import trace

        async with AsyncSessionLocal() as db:
            generation = None
            office = None
            failure_context = {}
            try:
                # -------------------------------------------------
                # 0. Получаем Generation
                # -------------------------------------------------

                result = await db.execute(
                    select(Generation).where(
                        Generation.id == generation_id
                    )
                )

                generation = result.scalar_one_or_none()

                if generation is None or generation.status == "completed":
                    return

                generation.error_code = None
                generation.error_details = None

                # Профиль пользователя нужен Backend для рекомендации размера.
                profile_result = await db.execute(
                    select(Profile).where(
                        Profile.user_id == generation.user_id
                    )
                )
                profile = profile_result.scalar_one_or_none()

                gender_target = None
                if settings.office_v013_enabled and not (generation.office_contract or {}).get("palette_plan"):
                    from app.services.office.runtime import OfficeRuntime
                    from app.services.marketplaces.yandex_gender_registry import GenderTarget

                    office = OfficeRuntime(generation, profile, settings)
                    if office.precheck:
                        office.stop(office.precheck)
                    gender_target = GenderTarget(office.task.target_line, office.task.line_source)
                elif settings.catalog_provider == "yandex_market" and settings.yandex_gender_filter_enabled:
                    from app.services.marketplaces.yandex_gender_registry import resolve_gender_target

                    gender_target = resolve_gender_target(
                        generation.gender or getattr(profile, "gender", None), generation.prompt,
                    )

                # -------------------------------------------------
                # 1. GigaChat формирует поисковые запросы
                # -------------------------------------------------

                generation.status = "generating_queries"
                await db.commit()

                existing = await db.execute(select(GenerationSearchItem).where(
                    GenerationSearchItem.generation_id == generation.id))
                search_items = list(existing.scalars().all())
                palette_groups = None
                palette_colors = ()
                if office is None and (not search_items or (generation.office_contract or {}).get("palette_plan")):
                    palette_groups, palette_colors = await self._palette_search_groups(db, generation)
                elif office is not None:
                    from app.services.office.plan import check_persisted_plan
                    from app.services.office.contracts import blocked

                    if search_items:
                        saved_record = generation.office_contract or {}
                        saved_manifest = saved_record.get("plan", {}).get("manifest") or {}
                        recorded_items = (saved_record.get("plan", {}).get("effective") or {}).get("items", [])
                        if office.alternative_search_enabled and recorded_items:
                            order = {(i["category"], i["item_type"], i["search_query"]): index for index, i in enumerate(recorded_items)}
                            search_items.sort(key=lambda row: order.get((row.category, row.item_type, row.search_query), len(order)))
                        else:
                            order = {slot["category"]: index for index, slot in enumerate(saved_manifest.get("slots", []))}
                            search_items.sort(key=lambda row: order.get(row.category, len(order)))
                        validation = check_persisted_plan(office.task, search_items, saved_record, diagnostic_constraint_transfer=office.diagnostic_constraint_transfer, clean_service_tokens=office.clean_service_tokens, open_query_types=office.open_query_types, optional_cotton_fraction=office.optional_cotton_fraction, localize_season=office.localize_season, localize_style=office.localize_style,iteration3_enabled=office.iteration3_enabled,standalone_shirt_blouse_enabled=office.standalone_shirt_blouse_enabled,alternative_search_enabled=office.alternative_search_enabled)
                        if validation is None or saved_record.get("prompt_variant") != office.variant:
                            office.ledger["previous_plan_ref"] = saved_manifest.get("plan_id")
                            office.stop(blocked("PLAN_INVALID", "plan", refs=("stale_persisted_plan",)))
                    else:
                        validation = await asyncio.to_thread(GigaChatService().generate_office_plan, generation, office.task, office.variant)
                    office.accept_plan(validation)
                    if len(validation.effective.items) > settings.marketplace_max_searches:
                        office.stop(blocked("UNSUPPORTED_SCOPE", "plan", refs=("search_item_limit",)))
                    if not search_items:
                        for item in validation.effective.items:
                            search_item = GenerationSearchItem(generation_id=generation.id, item_type=item.item_type,
                                category=item.category, search_query=item.search_query)
                            db.add(search_item)
                            search_items.append(search_item)
                        await db.flush()
                palette_titles = {}
                group_requests = {}
                group_products = {}
                if palette_groups is None:
                    if not search_items:
                        raise ProviderError("empty_search_plan")
                    fashion_clip_request, fashion_clip_response, products_by_id = await self._collect_outfits(
                        db, generation, providers, office, gender_target, search_items, failure_context,
                    )
                else:
                    (
                        fashion_clip_response, group_requests, group_products, palette_titles,
                    ) = await self._assemble_palette_groups(
                        db, generation, providers, gender_target, palette_groups, palette_colors, failure_context,
                    )
                    products_by_id = {
                        product_id: product for group in group_products.values() for product_id, product in group.items()
                    }

                # -------------------------------------------------
                # 8. Удаляем старые outfits этой Generation
                #
                # Это делает повторный вызов pipeline безопаснее:
                # не получим дубли образов.
                # -------------------------------------------------

                await db.execute(
                    delete(Outfit).where(
                        Outfit.generation_id == generation.id
                    )
                )

                await db.flush()

                # -------------------------------------------------
                # 9. Сохраняем Outfit + OutfitItem
                # -------------------------------------------------

                diagnostic(
                    "fashionclip_result",
                    generation_id=generation_id,
                    outfits_generated=len(fashion_clip_response.outfits),
                )

                if not fashion_clip_response.outfits:
                    diagnostic(
                        "generation_empty",
                        generation_id=generation_id,
                        reason="no_valid_outfits",
                    )
                # Keep only the requested number before saving or collecting reviews.
                # STYLELINK_OUTFIT_INTELLIGENCE_V1
                # Не показываем одинаковые комплекты дважды.
                fashion_clip_response.outfits = (
                    _stylelink_deduplicate_outfits(
                        fashion_clip_response.outfits
                    )[:settings.outfit_count]
                )
                if trace.enabled():
                    trace.record("backend", "retained_outfits", response=fashion_clip_response.model_dump(mode="json"))
                if not fashion_clip_response.outfits:
                    if settings.catalog_provider == "bhapi_wb":
                        raise ProviderError(
                            "fashionclip_no_outfits_after_feasible_preflight"
                        )
                    raise ProviderError("no_complete_outfit_within_budget")
                used_outfit_product_ids = set()
                for candidate in fashion_clip_response.outfits:
                    request = group_requests[candidate.rank] if palette_groups is not None else fashion_clip_request
                    available_products = group_products.get(candidate.rank, products_by_id)
                    required_categories = set(request.required_categories or ())
                    submitted_categories = {p.product_id: p.category for p in request.products}
                    if any(item.product_id not in available_products for item in candidate.items):
                        raise RuntimeError("ML returned an unknown product")
                    if len({item.product_id for item in candidate.items}) != len(candidate.items):
                        raise RuntimeError("ML returned duplicate products")
                    candidate_ids = {item.product_id for item in candidate.items}
                    if office is None and used_outfit_product_ids & candidate_ids:
                        raise RuntimeError("ML reused products across outfits")
                    used_outfit_product_ids.update(candidate_ids)
                    if any(item.category != submitted_categories[item.product_id]
                           for item in candidate.items):
                        raise RuntimeError("ML returned a wrong product category")
                    if required_categories and (
                        {submitted_categories[item.product_id] for item in candidate.items} != required_categories
                        or palette_groups is not None and len(candidate.items) != len(required_categories)
                    ):
                        raise RuntimeError("ML returned an incomplete outfit")
                    if (office is None or office.legacy_budget) and generation.budget is not None and sum(
                        float(available_products[item.product_id].price or 0)
                        for item in candidate.items
                    ) > generation.budget:
                        raise RuntimeError("ML returned an outfit over budget")

                collage_items: list[list[OutfitItem]] = []
                for ml_outfit in fashion_clip_response.outfits:
                    valid_items: list[
                        tuple[object, Product]
                    ] = []

                    available_products = group_products.get(ml_outfit.rank, products_by_id)
                    for ml_item in ml_outfit.items:
                        product = available_products.get(
                            ml_item.product_id
                        )

                        # ML не должен возвращать неизвестный
                        # product_id. Если всё же вернул —
                        # такой item пропускаем.
                        if product is None:
                            continue

                        valid_items.append(
                            (ml_item, product)
                        )

                    # Пустой Outfit не сохраняем.
                    if not valid_items:
                        continue

                    total_price = sum(
                        float(product.price or 0)
                        for _, product in valid_items
                    )

                    outfit = Outfit(
                        generation_id=generation.id,
                        rank=ml_outfit.rank,
                        score=ml_outfit.score,
                        title=palette_titles.get(ml_outfit.rank, f"Образ {ml_outfit.rank}"),
                        occasion=generation.occasion or "other",
                        style=generation.style or "other",
                        total_price=total_price,
                        image=None,
                        ai_explanation=None,
                    )

                    db.add(outfit)
                    await db.flush()

                    outfit_items: list[OutfitItem] = []
                    for ml_item, product in valid_items:
                        available_sizes = (
                            SizeRecommendationService.normalize_available_sizes(
                                product.sizes,
                                product.category,
                            )
                        )

                        # STYLELINK_UNIVERSAL_SIZE_FILTER_V1
                        recommended_size = (
                            SizeRecommendationService.recommend_for_offer(
                                available_sizes=available_sizes,
                                category=product.category,
                                gender=generation.gender,
                                chest=generation.chest,
                                waist=generation.waist,
                                hips=generation.hips,
                                shoe_size=getattr(
                                    generation, "shoe_size", None
                                ),
                            )
                        )

                        outfit_item = OutfitItem(
                            outfit_id=outfit.id,
                            product_id=product.id,
                            position=ml_item.position,
                            category=ml_item.category,
                            score=ml_item.score,

                            # Snapshot полей Product.
                            brand=product.brand or "",
                            name=product.name or "",
                            price=float(product.price or 0),
                            size=None,
                            available_sizes=available_sizes,
                            recommended_size=recommended_size,
                            image=product.image_url,
                            marketplace=product.marketplace,
                            url=product.product_url or "",
                        )

                        db.add(outfit_item)
                        outfit_items.append(outfit_item)
                    collage_items.append(outfit_items)

                # Start picture processing alongside fit analysis. A collage error must not fail the outfit.
                if settings.polza_api_key.get_secret_value().strip() and settings.outfit_results_layout != "cards":
                    try:
                        async with db.begin_nested():
                            if await get_layout(db, generation.user_id) == "collage":
                                for items in collage_items:
                                    await queue_collage(db, items)
                    except Exception:
                        logger.exception("Could not queue collages for generation %s", generation.id)

                # -------------------------------------------------
                # 10. Собираем уникальные товары из выбранных outfits
                # -------------------------------------------------

                selected_product_ids: list[UUID] = []
                seen_selected_product_ids: set[UUID] = set()

                for ml_outfit in fashion_clip_response.outfits:
                    for ml_item in ml_outfit.items:
                        product_id = ml_item.product_id

                        if product_id in seen_selected_product_ids:
                            continue

                        if product_id not in products_by_id:
                            continue

                        seen_selected_product_ids.add(product_id)
                        selected_product_ids.append(product_id)

                # -------------------------------------------------
                # 11. Собираем fit data только для выбранных товаров
                # -------------------------------------------------

                generation.status = "collecting_fit_data"
                await db.commit()

                size_shift_products: list[dict] = []

                for product_id in selected_product_ids:
                    product = products_by_id[product_id]

                    if not product.product_url:
                        continue

                    try:
                        fit_data = await providers.reviews.get_reviews(product)
                        product.raw_data = {
                            **(product.raw_data or {}),
                            "reviews_fetch_status": "available" if fit_data.get("reviews") else "empty",
                        }
                    except Exception as exc:
                        logger.warning(
                            "reviews_unavailable product=%s external_id=%s error_type=%s",
                            product.id,
                            product.external_id,
                            type(exc).__name__,
                        )
                        product.raw_data = {**(product.raw_data or {}),
                                            "reviews_fetch_status": "unavailable"}
                        fit_data = {"model_id": str(product.external_id), "reviews": []}

                    reviews = fit_data.get("reviews") or []
                    if not reviews:
                        logger.warning(
                            "No text reviews parsed: product_id=%s external_id=%s",
                            product.id,
                            product.external_id,
                        )

                    size_shift_products.append(
                        {
                            "product_id": str(product.id),
                            "model_id": fit_data.get("model_id"),
                            "reviews": reviews,
                        }
                    )

                # -------------------------------------------------
                # 12. Size Shift ML
                # -------------------------------------------------

                generation.status = "predicting_fit"
                await db.commit()

                size_shift_request = SizeShiftRequest(
                    generation_id=generation.id,
                    products=[
                        SizeShiftProduct.model_validate(product)
                        for product in size_shift_products
                    ],
                )

                size_shift_client = SizeShiftClient()

                if trace.enabled():
                    trace.record("backend", "size_shift_request", payload=size_shift_request.model_dump(mode="json"))
                try:
                    size_shift_response = await size_shift_client.predict(size_shift_request)
                except SizeShiftError as error:
                    trace.record("backend", "size_shift_error", error_type=type(error).__name__)
                    logger.warning("fit_service_unavailable generation=%s", generation.id)
                    # Outfits have already been saved; do not refund/re-run a successful search.
                    size_shift_response = SizeShiftResponse(
                        generation_id=generation.id, predictions=[])
                    result = await db.execute(select(OutfitItem).join(
                        Outfit, Outfit.id == OutfitItem.outfit_id).where(
                        Outfit.generation_id == generation.id))
                    for item in result.scalars().all():
                        item.fit_status = "insufficient_evidence"
                        item.fit_explanation = "Анализ посадки временно недоступен."


                if trace.enabled():
                    trace.record("backend", "size_shift_response", payload=size_shift_response.model_dump(mode="json"))
                if (
                    size_shift_response.generation_id
                    != generation.id
                ):
                    raise RuntimeError(
                        "Size Shift returned wrong generation_id"
                    )

                # ML должен возвращать prediction только для товаров,
                # которые Backend отправил в запросе.
                requested_product_ids = {
                    product.product_id
                    for product in size_shift_request.products
                }

                for prediction in size_shift_response.predictions:
                    if (
                        prediction.product_id
                        not in requested_product_ids
                    ):
                        raise RuntimeError(
                            "Size Shift returned unknown product_id: "
                            f"{prediction.product_id}"
                        )

                logger.info("fit_predictions generation=%s count=%s",
                            generation.id, len(size_shift_response.predictions))

                # -------------------------------------------------
                # 13. Сохраняем Size Shift prediction
                #
                # Один Product может находиться в нескольких
                # Outfit, поэтому обновляем все OutfitItem
                # этого generation с данным product_id.
                # -------------------------------------------------

                for prediction in size_shift_response.predictions:
                    result = await db.execute(
                        select(OutfitItem)
                        .join(
                            Outfit,
                            Outfit.id == OutfitItem.outfit_id,
                        )
                        .where(
                            Outfit.generation_id == generation.id,
                            OutfitItem.product_id
                            == prediction.product_id,
                        )
                    )

                    outfit_items = result.scalars().all()

                    for outfit_item in outfit_items:
                        outfit_item.fit_status = (
                            prediction.status
                        )
                        outfit_item.fit_signal = (
                            prediction.fit_signal
                        )
                        outfit_item.fit_confidence = (
                            prediction.confidence
                        )
                        outfit_item.fit_num_reviews = (
                            prediction.num_reviews
                        )
                        outfit_item.fit_num_fit_reviews = (
                            prediction.num_fit_reviews
                        )
                        outfit_item.fit_explanation = (
                            prediction.explanation
                        )

                generation.status = "completed"
                await db.commit()
                diagnostic(
                    "generation_completed",
                    generation_id=generation_id,
                )

            except Exception as error:
                stage = generation.__dict__.get("status") if generation is not None else None
                error_code = failure_for_exception(error, stage)
                trace.record("backend", "pipeline_error", backend_stage=stage,
                             error_type=type(error).__name__, error_code=error_code)
                if office is not None:
                    from dataclasses import asdict
                    from app.services.office.runtime import provider_outcome
                    from app.services.office.contracts import OfficeBlocked

                    outcome = error.outcome if isinstance(error, OfficeBlocked) else provider_outcome(error, stage or "precheck")
                    office.ledger["outcome"] = asdict(outcome)
                    error_code = failure_for_exception(OfficeBlocked(outcome), stage)
                    logger.info("office_generation_blocked generation_id=%s state=%s reason=%s",generation_id,outcome.request_state,outcome.reason_code)
                else:
                    logger.exception("generation_failed generation_id=%s", generation_id)
                await db.rollback()

                result = await db.execute(
                    select(Generation).where(
                        Generation.id == generation_id
                    )
                )

                generation = result.scalar_one_or_none()

                if generation is not None:
                    generation.status = "failed"
                    generation.error_code = error_code
                    generation.error_details = safe_details(failure_context)
                    if office is not None:
                        generation.office_contract = deepcopy(office.ledger)
                    await db.commit()

                raise
