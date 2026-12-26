from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import select

from app.models.generation import Generation
from app.models.generation_search_item import GenerationSearchItem
from app.models.outfit import Outfit
from app.models.outfit_item import OutfitItem
from app.models.user import User
from app.schemas.fashion_clip import FashionClipOutfit, FashionClipOutfitItem, FashionClipResponse
from app.schemas.size_shift import SizeShiftResponse
from app.services import generation_pipeline as pipeline
from app.services.gigachat import GigaChatService
from app.services.marketplaces.providers import CallBudget, ProviderError
from app.services.palette_planning import (
    PalettePlan, PalettePosition, color_decision, load_palette, response_schema, valid_plan,
)


def palette_plan(title, colors):
    return PalettePlan(title=title, positions=[
        PalettePosition(category=role, item_type=garment, color=color, search_query=f"{garment} {color}")
        for (role, garment), color in zip((('top', 'рубашка'), ('bottom', 'брюки'), ('shoes', 'лоферы')), colors)
    ])


def test_generation_and_review_use_the_same_closed_palette(monkeypatch):
    library = load_palette()
    assert len(library.palettes) == 25 and len(library.colors) == 33
    monkeypatch.setattr(pipeline.settings, 'outfit_count', 1)
    service = GigaChatService.__new__(GigaChatService)
    plan = palette_plan('Деловой комплект', ('бордовый', 'графитовый', 'чёрный'))
    payload = {'concepts': [plan.model_dump()]}
    schema = response_schema(library.colors, 1)
    draft = schema.model_validate(payload)
    response = SimpleNamespace(model_dump=lambda **_: {'usage': {'total_tokens': 10}})
    service.client = SimpleNamespace(chat_parse=Mock(side_effect=[(response, draft), (response, draft)]))
    generation = Generation(occasion='office', budget=15000, prompt='Строгий деловой дресс-код')
    assert service.generate_palette_plans(generation) == list(draft.concepts)
    initial, review = service.client.chat_parse.call_args_list
    assert 'Библиотека цветовых формул' in initial.args[0]
    assert 'Строгий деловой дресс-код' in initial.args[0] and 'Строгий деловой дресс-код' in review.args[0]
    assert 'Перед ответом проверь каждый образ' in review.args[0]
    assert initial.kwargs['response_format'] is review.kwargs['response_format']
    payload['concepts'][0]['positions'][0]['color'] = 'неизвестный оттенок'
    with pytest.raises(ValueError):
        schema.model_validate(payload)


def test_color_and_role_checks_do_not_substitute_related_shades():
    colors = load_palette().colors
    plan = palette_plan('Деловой комплект', ('бордовый', 'графитовый', 'чёрный'))
    plan.positions[0].search_query = 'бордовая рубашка'
    assert valid_plan(plan, colors, 6)
    plan.positions[1].search_query = 'брюки графитовые синие'
    assert not valid_plan(plan, colors, 6)
    plan.positions[1].search_query = 'костюм графитовый'
    assert not valid_plan(plan, colors, 6)
    product = SimpleNamespace(external_id=4, colors=['оливковый, зелёный'])
    assert color_decision(product, 'оливковый', colors)[0] == 'MATCH'
    assert color_decision(product, 'бежевый', colors)[0] == 'MISMATCH'
    product.colors = ['зелёный']
    assert color_decision(product, 'оливковый', colors)[0] == 'MISMATCH'
    product.colors = []
    assert color_decision(product, 'оливковый', colors)[0] == 'UNKNOWN'


@pytest.mark.asyncio
async def test_wildberries_keeps_color_in_one_search_and_inspects_first_eight():
    from app.services.wb_adaptive_search import adaptive_search

    budget = CallBudget(60)
    generation = Generation(gender='female', budget=12000)
    item = PalettePosition(category='top', item_type='рубашка', color='бордовый', search_query='рубашка бордовая')

    async def load_product(sku, category):
        budget.used += 1
        return {'external_id':sku, 'category':category, 'name':'Рубашка женская', 'price':1200,
                'colors':['бордовый' if sku % 2 else 'жёлтый'], 'image_url':'https://example.invalid/photo',
                'raw_data':{'pickup_point_id':123}, 'sizes':[{'name':'M', 'availability_status':'in_stock',
                    'availability':5, 'price_info':{'pre_sale_price':1200}}]}

    market = SimpleNamespace(transport=SimpleNamespace(budget=budget), pickup_point_id=123,
                             search_ids=AsyncMock(return_value=list(range(1, 12))), get_product=AsyncMock(side_effect=load_product))
    groups = await adaptive_search(
        market, generation, [item], Mock(), lambda _: False,
        color_check=lambda product, _: color_decision(product, item.color, load_palette().colors)[0],
        remaining_plans=3, single_search_limit=8,
    )
    market.search_ids.assert_awaited_once()
    assert 'бордовая' in market.search_ids.await_args.args[0]
    assert market.get_product.await_count == 8
    assert [row['external_id'] for row in groups['top']] == [1, 3, 5, 7]


@pytest.mark.asyncio
@pytest.mark.parametrize('interrupt_first', [False, True])
async def test_default_generation_uses_disjoint_palettes_and_eight_cards_per_phrase(db, monkeypatch, interrupt_first):
    @asynccontextmanager
    async def sessions():
        yield db

    monkeypatch.setattr(pipeline, 'AsyncSessionLocal', sessions)
    for name, value in {'office_v013_enabled': False, 'catalog_provider': 'yandex_market',
                        'yandex_size_filter_enabled': False, 'yandex_gender_filter_enabled': False,
                        'outfit_count': 3, 'outfit_results_layout': 'cards'}.items():
        monkeypatch.setattr(pipeline.settings, name, value)
    user = User(email='palette@example.invalid', password_hash='test')
    db.add(user)
    await db.flush()
    generation = Generation(user_id=user.id, occasion='office', budget=6000)
    db.add(generation)
    await db.commit()
    generation_id = generation.id

    palettes = [palette_plan('Бордо и графит', ('бордовый', 'графитовый', 'чёрный')),
                palette_plan('Беж и олива', ('бежевый', 'оливковый', 'коричневый')),
                palette_plan('Молочный и серый', ('молочный', 'серый', 'белый'))]
    planner = Mock(return_value=palettes)
    monkeypatch.setattr(pipeline, 'GigaChatService', lambda: SimpleNamespace(generate_palette_plans=planner))
    positions = {p.search_query: (i, p) for i, p in enumerate(p for plan in palettes for p in plan.positions)}
    sent = []

    async def search(query, **options):
        assert options['candidate_limit'] == 8 and options['single_page'] and options['verify_colors']
        role = options['fallback_category']
        index, position = positions[query]
        assert role == position.category
        if interrupt_first and not sent:
            sent.append('interrupted')
            raise ProviderError('catalog interrupted')
        sent.append(query)

        def card(offset, color):
            return {'marketplace':'yandex_market', 'external_id':index*10+offset, 'name':position.item_type,
                    'category':role, 'colors':[color] if color else [], 'price':1200,
                    'image_url':'https://example.invalid/photo', 'product_url':'https://example.invalid/card'}

        return [card(1, None), card(2, 'оранжевый'), card(3, position.color),
                *[card(offset, None) for offset in range(4, 9)], card(9, position.color)]

    calls = []

    async def assemble(request):
        calls.append(request)
        assert request.outfit_count == 1
        assert len(request.products) == 3
        assert set(request.required_categories) == {'top', 'bottom', 'shoes'}
        plan = palettes[len(calls)-1]
        assert {p.category:p.colors[0] for p in request.products} == plan.role_colors
        return FashionClipResponse(generation_id=request.generation_id, outfits=[FashionClipOutfit(rank=1, items=[
            FashionClipOutfitItem(product_id=p.product_id, position=i, category=p.category)
            for i, p in enumerate(request.products, 1)
        ])])

    monkeypatch.setattr(pipeline, 'FashionClipClient', lambda: SimpleNamespace(create_outfits=assemble))
    monkeypatch.setattr(pipeline, 'SizeShiftClient', lambda: SimpleNamespace(predict=AsyncMock(
        side_effect=lambda request: SizeShiftResponse(generation_id=request.generation_id, predictions=[]))))
    providers = SimpleNamespace(catalog=SimpleNamespace(search_products=search), reviews=SimpleNamespace(
        get_reviews=AsyncMock(return_value={'reviews': []})))
    service = pipeline.GenerationPipeline()
    if interrupt_first:
        with pytest.raises(ProviderError, match='catalog interrupted'):
            await service._run(generation_id, providers)
    await service._run(generation_id, providers)
    planner.assert_called_once()
    assert [query for query in sent if query != 'interrupted'] == list(positions)
    assert len({request.generation_id for request in calls}) == 3
    assert len({p.product_id for request in calls for p in request.products}) == 9
    outfits = (await db.scalars(select(Outfit).order_by(Outfit.rank))).all()
    assert [(outfit.rank, outfit.title) for outfit in outfits] == [(i, plan.title) for i,plan in enumerate(palettes,1)]
    assert len((await db.scalars(select(OutfitItem))).all()) == 9
    assert len((await db.scalars(select(GenerationSearchItem))).all()) == 9
