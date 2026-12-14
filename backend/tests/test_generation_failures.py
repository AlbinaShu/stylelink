from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.v1.generations import get_generations
from app.models.generation import Generation
from app.models.outfit import Outfit
from app.models.user import User
from app.schemas.ai import SearchItem, SearchItems
from app.schemas.generation import GenerationResponse
from app.services import generation_pipeline as pipeline
from app.services.generation_failures import describe_failure, failure_for_exception
from app.services.generation_usage_service import get_generation_usage
from app.services.marketplaces.providers import CallBudget, ProviderError


@pytest.mark.asyncio
async def test_size_rejection_is_persisted_explained_and_refunded(db, monkeypatch):
    @asynccontextmanager
    async def session():
        yield db
    monkeypatch.setattr(pipeline, 'AsyncSessionLocal', session)
    monkeypatch.setattr(pipeline.settings, 'catalog_provider', 'bhapi_wb')
    monkeypatch.setattr(pipeline, 'GigaChatService', lambda: SimpleNamespace(generate_search_items=lambda _: SearchItems(items=[
        SearchItem(item_type='top', category='top', search_query='женская футболка')
    ])))
    user=User(email='size-failure@example.org', password_hash='unused')
    db.add(user)
    await db.flush()
    generation=Generation(user_id=user.id, status='created', gender='female', height=175,
                          chest=180, waist=150, hips=180, shoe_size=50, budget=10000)
    db.add(generation)
    await db.commit()
    generation_id=generation.id
    user_id=user.id
    catalog=SimpleNamespace(transport=SimpleNamespace(budget=CallBudget(60)),pickup_point_id=123,
        search_ids=AsyncMock(return_value=[101]),get_product=AsyncMock(return_value={
            'marketplace':'wildberries','external_id':101,'name':'Футболка женская','category':'top',
            'price':1500,'image_url':'https://img.wbbasket.ru/a.jpg',
            'product_url':'https://www.wildberries.ru/catalog/101/detail.aspx',
            'raw_data':{'pickup_point_id':123},
            'sizes':[{'name':'S','availability_status':'in_stock','availability':5,'price_info':{'pre_sale_price':1500}}],
        }))
    with pytest.raises(ProviderError):
        await pipeline.GenerationPipeline()._run(generation_id,SimpleNamespace(catalog=catalog,reviews=None))
    failed=await db.get(Generation,generation_id)
    assert failed.status=='failed'
    assert failed.error_code=='no_products_with_compatible_sizes'
    payload=GenerationResponse.model_validate(failed).model_dump(mode='json')
    assert payload['failure']['kind']=='no_matches'
    assert payload['failure']['details']['missing']==['top']
    assert 'размер' in payload['failure']['message']
    assert 'error_details' not in payload and 'error_code' not in payload
    assert (await get_generation_usage(db,user_id))['used']==0


def test_legacy_and_budget_reasons_are_safe():
    report=describe_failure('minimum_outfit_over_budget',{
        'minimum_outfit_price':8100.5,'budget':5000,'raw':'secret-upstream-response','missing':['shoes','unknown']})
    assert report['details']=={'minimum_outfit_price':8100.5,'budget':5000,'missing':['shoes']}
    assert describe_failure(None,None)['code']=='unknown'
    assert failure_for_exception(ProviderError('provider_http_401',status=401),'searching_products')=='service_configuration'
    assert failure_for_exception(RuntimeError('raw secret'),'generating_queries')=='planner_unavailable'
    assert 'raw secret' not in str(describe_failure(None,None))


@pytest.mark.asyncio
async def test_history_includes_owned_failures_without_outfits(db):
    user = User(email="failure-history@example.org", password_hash="unused")
    other = User(email="other-history@example.org", password_hash="unused")
    db.add_all([user, other])
    await db.flush()
    failed = Generation(user_id=user.id, status="failed")
    completed = Generation(user_id=user.id, status="completed")
    db.add_all([
        failed,
        completed,
        Generation(user_id=user.id, status="searching_products"),
        Generation(user_id=user.id, status="completed"),
        Generation(user_id=other.id, status="failed"),
    ])
    await db.flush()
    db.add(Outfit(generation_id=completed.id, title="Образ", occasion="walk",
                  style="casual", total_price=1000))
    await db.commit()

    history = await get_generations(page=1, page_size=20, current_user=user, session=db)
    assert history["total"] == 2
    assert {item.id for item in history["items"]} == {failed.id, completed.id}
    page = await get_generations(page=1, page_size=1, current_user=user, session=db)
    assert page["total"] == 2 and page["pages"] == 2
    assert len(page["items"]) == 1
