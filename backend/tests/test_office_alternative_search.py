import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.services.gigachat import GigaChatService
from app.services.office.context import TYPE_ROLES, types_in
from app.services.office.plan import check_persisted_plan, validate_plan
from test_office_v013_regression import candidate, generation, item, split, task


@pytest.mark.parametrize('label,expected,role', [
    ('Взрослые свитшоты', 'sweatshirt', 'top'),
    ('Худи для взрослых', 'hoodie', 'top'),
    ('толстовка с капюшоном', 'hoodie', 'top'),
    ('толстовки', 'sweatshirt', 'top'),
    ('лонгсливы', 'longsleeve', 'top'),
    ('кеды женские', 'canvas_shoes', 'shoes'),
])
def test_market_types(label, expected, role):
    assert types_in(label) == (expected,)
    assert TYPE_ROLES[expected] == role


def alternative_rows():
    return split(top='футболка') + [item('лонгслив', 'top', 'лонгслив свободного кроя'),
                                   item('свитшот', 'top', 'свитшот оверсайз')]


def test_alternative_plan_one_role_and_persisted_query_integrity():
    t = task()
    rows = alternative_rows()
    assert not validate_plan({'items': rows}, t).allow_http
    result = validate_plan({'items': rows}, t, alternative_search_enabled=True)
    assert result.allow_http and len(result.effective.items) == 5
    assert len(result.manifest.slots) == 3
    top = next(s for s in result.manifest.slots if s.category == 'top')
    assert top.compatible_types == ('tshirt', 'longsleeve', 'sweatshirt')
    record = {'task': t.record(), 'plan': result.record()}
    items = [SimpleNamespace(**row) for row in rows]
    assert check_persisted_plan(t, items, record, alternative_search_enabled=True)
    items[-1].search_query = 'свитшот свободный'
    assert check_persisted_plan(t, items, record, alternative_search_enabled=True) is None


def test_too_many_or_duplicate_alternatives_are_invalid():
    t = task()
    rows = alternative_rows()
    assert not validate_plan({'items': rows + [item('худи', 'top')]}, t,
                             alternative_search_enabled=True, open_query_types=True).allow_http
    assert not validate_plan({'items': rows + [item('свитшот', 'top', 'свитшот свободный')]}, t,
                             alternative_search_enabled=True, open_query_types=True).allow_http


def test_prompt_and_review_include_alternatives_and_fit(monkeypatch):
    monkeypatch.setattr(settings,'office_experiment_alternative_search_enabled',True)
    service = GigaChatService.__new__(GigaChatService)
    g = generation('верх свободного кроя')
    t = task('верх свободного кроя')
    primary = service.build_office_prompt(g, t, 'B')
    validated = validate_plan({'items': alternative_rows()}, task(), alternative_search_enabled=True)
    review = service.build_office_review_prompt(g, t, 'B', validated.effective)
    assert 'Не повторяй тип или категорию.' not in primary
    assert 'Недостающие допустимые альтернативы' in review
    for prompt in (primary, review):
        assert 'три разных' in prompt and 'Повтор category означает альтернативы' in prompt
        assert 'ровно три позиции с category=top' in prompt
        assert '«оверсайз»' in prompt and 'не предлагай обтягивающие' in prompt


@pytest.mark.asyncio
async def test_target_eight_eligible_for_one_query(monkeypatch):
    from app.services.marketplaces.yandex_market import YandexMarketMarketplace
    from test_yandex_search_pagination import search_page, product
    market = YandexMarketMarketplace(search_limit=20, max_search_pages=3, office_contract_enabled=True)
    market._get_html = AsyncMock(side_effect=[search_page(1, list(range(1, 12)), True), *map(str, range(1, 11))])
    monkeypatch.setattr(market, '_parse_product_card', lambda body: product(int(body)))
    rows = await market.search_products('брюки', candidate_limit=8, diversity_enabled=True,
                                        diversity_eligibility=lambda row: row['external_id'] != 1)
    assert [r['external_id'] for r in rows] == list(range(1, 10))
    assert market._get_html.await_count == 10
    assert market.last_search_coverage['model_diversity']['nominal_target'] == 8


@pytest.mark.asyncio
async def test_pipeline_three_top_queries_one_top_per_outfit(db, monkeypatch):
    from app.services import generation_pipeline as pipeline
    from app.services.marketplaces.providers import NoReviews
    from app.schemas.fashion_clip import FashionClipResponse, FashionClipOutfit, FashionClipOutfitItem
    from app.schemas.size_shift import SizeShiftResponse
    from test_office_v013_integration import configure, make_generation
    configure(monkeypatch, db)
    monkeypatch.setattr(pipeline.settings, 'office_experiment_alternative_search_enabled', True)
    monkeypatch.setattr(pipeline.settings, 'office_experiment_iteration3_enabled', True)
    g = await make_generation(db, budget=60)
    rows = alternative_rows()
    build = lambda t: validate_plan({'items': rows}, t, iteration3_enabled=True, alternative_search_enabled=True)
    from app.services.office.context import build_task
    plan = build(build_task(g)).manifest
    slots = {s.category:s for s in plan.slots}
    monkeypatch.setattr(pipeline,'GigaChatService',lambda:SimpleNamespace(generate_office_plan=lambda g,t,v:build(t)))
    calls = []
    async def search(query, **kw):
        role = kw['fallback_category']
        calls.append((query, role, kw.get('candidate_limit')))
        assert kw['price_to'] == 24.0
        typ = types_in(query)[0]
        sku = len(calls) + 100
        size = kw['target_size']
        c = candidate(slots[role], sku, typ=typ, price=8, overrides={'variant_sizes':[size]})
        row = {'marketplace':'yandex_market','external_id':sku,'name':query,'category':role,'price':8,'sizes':[size],
               'image_url':'https://example.invalid/photo','product_url':f'https://market.yandex.ru/card/item/{sku}',
               'brand':'test','raw_data':{'office_facts':[f.__dict__ for f in c.facts], 'model_identity':{'family_key':f'model:{sku}'}}}
        assert kw['diversity_eligibility'](row)
        return [row]
    catalog=SimpleNamespace(search_products=AsyncMock(side_effect=search),last_search_coverage={'complete':False,'pages':[],'unknown':0})
    async def ml(request):
        assert len(request.products) == 5
        assert set(request.required_categories) == {'top','bottom','shoes'}
        assert sum(p.category == 'top' for p in request.products) == 3
        selected = [next(p for p in request.products if p.category==role) for role in ('top','bottom','shoes')]
        return FashionClipResponse(generation_id=request.generation_id,outfits=[FashionClipOutfit(rank=1,items=[FashionClipOutfitItem(product_id=p.product_id,category=p.category,position=i) for i,p in enumerate(selected,1)])])
    monkeypatch.setattr(pipeline,'FashionClipClient',lambda:SimpleNamespace(create_outfits=ml))
    async def shift(req):return SizeShiftResponse(generation_id=req.generation_id,predictions=[])
    monkeypatch.setattr(pipeline,'SizeShiftClient',lambda:SimpleNamespace(predict=shift))
    await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert g.status == 'completed'
    assert len(calls) == 5
    assert [limit for _,role,limit in calls if role=='top'] == [8,8,8]
    assert all(limit is None for _,role,limit in calls if role!='top')
    assert g.office_contract['final_checks'][0]['state']=='READY'


@pytest.mark.asyncio
async def test_inconclusive_alternative_does_not_stop_remaining_queries(monkeypatch):
    from app.services.office.runtime import OfficeRuntime
    from app.services.marketplaces.providers import ProviderError
    monkeypatch.setattr(settings, 'office_experiment_alternative_search_enabled', True)
    g = generation()
    runtime = OfficeRuntime(g, None, settings)
    rows = alternative_rows()
    runtime.accept_plan(validate_plan({'items': rows}, runtime.task, alternative_search_enabled=True))
    marketplace = SimpleNamespace(search_products=AsyncMock(side_effect=ProviderError('yandex_gender_search_incomplete')), last_search_coverage={'complete': False, 'unknown': 1})
    result = await runtime.search(marketplace, SimpleNamespace(id='top-1', category='top', search_query='футболка'),
                                  {'diversity_enabled': True, 'candidate_limit': 8})
    assert result == []
    assert runtime.ledger['retrieval'][0]['error']['reason_code'] == 'SEARCH_LIMIT_BLOCKED'
    assert not runtime.coverage()[0].complete


def test_mismatched_shoe_label_keeps_only_proposed_and_searched_types():
    rows = split(shoes='кроссовки')
    rows[-1]['search_query'] = 'кеды на плоской подошве'
    result = validate_plan({'items': rows}, task(), alternative_search_enabled=True, open_query_types=True)
    assert result.allow_http
    shoes = next(s for s in result.manifest.slots if s.category == 'shoes')
    assert shoes.compatible_types == ('sneakers', 'canvas_shoes')


@pytest.mark.parametrize('count', [0, 2])
def test_model_completes_missing_alternatives_without_changing_existing_plan(monkeypatch, count):
    from app.services.office.plan import AlternativeCompletion
    monkeypatch.setattr(settings,'office_experiment_alternative_search_enabled',True)
    monkeypatch.setattr(settings,'office_experiment_iteration3_enabled',True)
    g = generation('верх свободного кроя')
    t = task()
    service = GigaChatService.__new__(GigaChatService)
    reply = AlternativeCompletion.model_validate({'items':alternative_rows()[-count:] if count else [],'reason':'проверка ограничений'})
    service.client = SimpleNamespace(chat_parse=lambda *args, **kwargs: (SimpleNamespace(choices=[]),reply))
    original = validate_plan({'items':split(top='футболка')}, t, alternative_search_enabled=True)
    original.review = {'status':'confirmed'}
    result=service.complete_office_alternatives(g,t,'B',original)
    assert result.allow_http and len(result.effective.items)==3+count
    assert result.effective.items[:3] == original.effective.items[:3]
    assert result.review == original.review
    assert result.alternative_completion['status']==('completed' if count else 'no_additional_types')
