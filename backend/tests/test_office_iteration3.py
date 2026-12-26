import json
from dataclasses import replace

import pytest

from app.services.office.plan import validate_plan
from app.services.office.guard import assess_candidate, check_final
from app.services.gigachat import GigaChatService
from app.services.marketplaces.yandex_model_identity import model_identity, model_distribution
from test_office_v013_regression import task, item, split, candidate


@pytest.mark.parametrize('layer', [None, 'рубашка', 'кардиган', 'пиджак'])
def test_composition_and_full_budget(layer):
    t=task(budget=40)
    rows=split(top='топ')
    if layer:
        rows.append(item(layer,'outerwear'))
    result=validate_plan({'items':rows},t,iteration3_enabled=True)
    assert result.allow_http
    slots=result.manifest.slots
    cards=[candidate(slot,index,category='top' if layer=='рубашка' and slot.category=='outerwear' else None)
           for index,slot in enumerate(slots)]
    for slot,card in zip(slots,cards):
        assert assess_candidate(t,result.manifest,slot,card).state=='ELIGIBLE'
    submitted={card.product_uuid:card for card in cards}
    selected=[{'product_id':card.product_uuid,'category':card.role} for card in cards]
    assert check_final(t,result.manifest,submitted,t.generation_id,selected,submitted).state=='READY'
    if layer:
        assert check_final(t,result.manifest,submitted,t.generation_id,selected[:-1],submitted).state!='READY'


def test_shirt_layer_does_not_change_legacy_contract():
    rows=split(top='топ')+[item('рубашка','outerwear')]
    assert not validate_plan({'items':rows},task()).allow_http


def test_specific_search_queries_and_prompt(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings,'office_experiment_iteration3_enabled',True)
    prompt=GigaChatService.__new__(GigaChatService).office_system_prompt('B')
    assert 'рубашка category=outerwear' in prompt
    assert 'трикотажное поло свободного кроя' in prompt
    rows=[item('поло','top','трикотажное поло свободного кроя'),
          item('брюки','bottom','костюмные брюки прямого кроя с эластичным поясом'),
          item('лоферы','shoes','кожаные лоферы на плоской подошве')]
    result=validate_plan({'items':rows},task(),iteration3_enabled=True)
    assert result.allow_http
    assert [row.search_query for row in result.effective.items]==[row['search_query'] for row in rows]


def test_model_identity_verified_only():
    attrs=[('бренд','North Yafei','spec'),('номер модели','FB-929','spec'),('цвет товара','белый','spec')]
    def card(sku,parent,attributes):
        doc=json.dumps({'wishlistButton':{'oskuId':sku,'modelId':parent}})
        return {'raw_data':{'model_identity':model_identity(doc,sku,attributes)}}
    same=[card(str(i),str(i+10),attrs) for i in range(3)]
    assert model_distribution(same)['known_model_count']==1
    assert model_distribution(same)['dominant']
    different=card('4','14',[('бренд','North Yafei','spec'),('номер модели','OTHER','spec')])
    unknown={'raw_data':{'model_identity':model_identity('', '5', [])}}
    assert model_distribution(same+[different,unknown])['known_model_count']==2
    assert model_distribution([different,unknown])['unknown_model_skus']==1
    assert model_identity('{"wishlistButton":{"oskuId":"99","modelId":"14"}}','5',[])['family_key'] is None


@pytest.mark.asyncio
async def test_refill_uses_eligible_model_distribution_and_keeps_existing_bound(monkeypatch):
    from unittest.mock import AsyncMock
    from app.services.marketplaces.yandex_market import YandexMarketMarketplace
    from test_yandex_search_pagination import search_page, product
    market=YandexMarketMarketplace(search_limit=2,max_search_pages=2,office_contract_enabled=True)
    def body(sku,parent):
        return json.dumps({'id':sku,'wishlistButton':{'oskuId':str(sku),'modelId':str(parent)}})
    market._get_html=AsyncMock(side_effect=[search_page(1,[1,2],True),body(1,10),body(2,10),
        search_page(2,[3,4,5],True),body(3,11),body(4,12)])
    monkeypatch.setattr(market,'_parse_product_card',lambda html:product(json.loads(html)['id']))
    result=await market.search_products('брюки',diversity_enabled=True,
        diversity_eligibility=lambda row:row['external_id']!=3)
    assert [r['external_id'] for r in result]==[1,2,3,4]
    coverage=market.last_search_coverage
    assert coverage['model_diversity']['known_model_count']==2
    assert coverage['model_diversity']['dominant']
    assert market._get_html.await_count==6


@pytest.mark.asyncio
async def test_pipeline_shirt_layer_filters_and_ml_payload(db,monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.services import generation_pipeline as pipeline
    from app.services.office.context import build_task
    from app.services.marketplaces.providers import NoReviews
    from app.schemas.fashion_clip import FashionClipResponse, FashionClipOutfit, FashionClipOutfitItem
    from app.schemas.size_shift import SizeShiftResponse
    from test_office_v013_integration import configure,make_generation
    configure(monkeypatch,db)
    monkeypatch.setattr(pipeline.settings,'office_experiment_iteration3_enabled',True)
    monkeypatch.setattr(pipeline.settings,'yandex_season_relevance_enabled',True)
    g=await make_generation(db,budget=40)
    rows=split(top='топ')+[item('рубашка','outerwear','рубашка свободного кроя')]
    manifest=validate_plan({'items':rows},build_task(g),iteration3_enabled=True).manifest
    slots={s.category:s for s in manifest.slots}
    monkeypatch.setattr(pipeline,'GigaChatService',lambda:SimpleNamespace(generate_office_plan=lambda g,t,v:validate_plan({'items':rows},t,iteration3_enabled=True)))
    async def search(query,**kw):
        role='outerwear' if query.startswith('рубашка') else kw['fallback_category']
        size=kw['target_size']
        sku={'top':100,'bottom':200,'shoes':300,'outerwear':400}[role]
        actual='top' if role=='outerwear' else role
        c=candidate(slots[role],sku,price=8,category=actual,overrides={'variant_sizes':[size]})
        row={'marketplace':'yandex_market','external_id':sku,'name':query,'category':actual,'price':8,'sizes':[size],
            'image_url':'https://example.invalid/photo','product_url':f'https://market.yandex.ru/card/item/{sku}',
            'brand':'test','raw_data':{'office_facts':[f.__dict__ for f in c.facts], 'model_identity':{'family_key':f'model:{sku}'}}}
        assert kw['diversity_eligibility'](row)
        if role=='outerwear':
            assert kw['fallback_category']=='top'
        return [row]
    catalog=SimpleNamespace(search_products=AsyncMock(side_effect=search),last_search_coverage={'complete':False,'pages':[],'unknown':0})
    async def ml(request):
        assert request.experimental_diversity
        assert set(request.required_categories)==set(slots)
        assert all(p.model_key for p in request.products)
        assert len(request.products)==4
        return FashionClipResponse(generation_id=request.generation_id,outfits=[FashionClipOutfit(rank=1,items=[
            FashionClipOutfitItem(product_id=p.product_id,category=p.category,position=i) for i,p in enumerate(request.products,1)])])
    monkeypatch.setattr(pipeline,'FashionClipClient',lambda:SimpleNamespace(create_outfits=ml))
    async def shift(req):return SizeShiftResponse(generation_id=req.generation_id,predictions=[])
    monkeypatch.setattr(pipeline,'SizeShiftClient',lambda:SimpleNamespace(predict=shift))
    await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert g.status=='completed'
    assert g.office_contract['final_checks'][0]['state']=='READY'
    from sqlalchemy import select
    from app.models.product import Product
    from app.models.outfit_item import OutfitItem
    shirt=await db.scalar(select(Product).where(Product.external_id==400))
    assert shirt.category=='top'
    layer=await db.scalar(select(OutfitItem).where(OutfitItem.product_id==shirt.id))
    assert layer.category=='outerwear'



@pytest.mark.asyncio
async def test_experimental_http_includes_required_layer_and_model_identity(monkeypatch):
    import httpx
    from uuid import uuid4
    from app.schemas.fashion_clip import FashionClipRequest
    from app.services.ml import fashion_clip_client as module
    monkeypatch.setattr(module.settings,'catalog_provider','yandex_market')
    ident=uuid4()
    def handler(request):
        data=json.loads(request.content)
        assert data['experimental_diversity'] is True
        assert set(data['required_categories'])=={'top','bottom','shoes','outerwear'}
        assert data['products'][0]['model_key']=='manufacturer:verified'
        return httpx.Response(200,json={'generation_id':str(ident),'outfits':[]})
    client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(module.httpx,'AsyncClient',lambda **kw:client)
    await module.FashionClipClient().create_outfits(FashionClipRequest(
        generation_id=ident,context={},required_categories=['top','bottom','shoes','outerwear'],
        experimental_diversity=True,products=[{'product_id':uuid4(),'name':'shirt','category':'outerwear',
        'price':1000,'image_url':'https://example.invalid/photo','model_key':'manufacturer:verified'}]))
