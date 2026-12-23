from types import SimpleNamespace
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from app.services.office.market_evidence import candidate_from_product
from app.services.office.context import build_task
from app.services.office.plan import validate_plan
from app.services.office.guard import assess_candidate
from test_office_v013_regression import generation, split, candidate


def make_card(slot, sku=100, source_size='37', alternatives=()):
    c=candidate(slot,sku,price=8,overrides={'variant_sizes':[source_size]},drop=('size_eligibility',))
    variants=[{'osku_id':sku,'size':source_size},*alternatives]
    return {'marketplace':'yandex_market','external_id':sku,'name':slot.proposed_type,
            'category':slot.category,'price':8,'sizes':[v['size'] for v in variants],
            'image_url':'https://example.invalid/photo','product_url':f'https://market.yandex.ru/card/item/{sku}',
            'brand':'test','raw_data':{'office_facts':[f.__dict__ for f in c.facts],'variants':variants}}


def test_card_variant_matches_when_current_sku_size_does_not():
    g=generation();t=build_task(g)
    manifest=validate_plan({'items':split()},t).manifest
    slot=next(s for s in manifest.slots if s.category=='shoes')
    row=make_card(slot,alternatives=[{'osku_id':101,'size':'39'},{'osku_id':102,'size':'40'}])
    original=candidate_from_product(row,t,g,'shoes')
    expanded=candidate_from_product(row,t,g,'shoes',allow_card_sizes=True)
    original=replace(original,role='shoes')
    expanded=replace(expanded,role='shoes')
    assert assess_candidate(t,manifest,slot,original).state=='REJECTED'
    assert assess_candidate(t,manifest,slot,expanded).state=='ELIGIBLE'
    assert expanded.variant=='100'
    assert expanded.value('variant_sizes')==['37']
    match=expanded.value('size_match')
    assert match['scope']=='card_variant' and match['matching_skus']==['101'] and match['selected_size']=='39'
    assert match['alternate_price_stock_confirmed'] is False


@pytest.mark.parametrize('alternatives',[
    [{'osku_id':101,'size':'36'}],
    [{'osku_id':101,'size':'XL'}],
    [{'osku_id':101,'size':'39'},{'osku_id':101,'size':'44'}],
])
def test_no_proven_compatible_card_size_is_still_rejected(alternatives):
    g=generation();t=build_task(g)
    manifest=validate_plan({'items':split()},t).manifest
    slot=next(s for s in manifest.slots if s.category=='shoes')
    row=make_card(slot,alternatives=alternatives)
    c=candidate_from_product(row,t,g,'shoes',allow_card_sizes=True)
    assert c.value('size_eligibility') is False


def test_other_selector_cannot_replace_exact_sku_evidence():
    g=generation();t=build_task(g)
    manifest=validate_plan({'items':split()},t).manifest
    slot=next(s for s in manifest.slots if s.category=='shoes')
    row=make_card(slot)
    row['raw_data']['variants']=[{'osku_id':101,'size':'39'}]
    c=candidate_from_product(row,t,g,'shoes',allow_card_sizes=True)
    assert c.value('card_size_variants') is None
    assert c.value('size_eligibility') is False


@pytest.mark.asyncio
async def test_pipeline_preserves_source_sku_and_recommends_card_size(db,monkeypatch):
    from sqlalchemy import select
    from app.services import generation_pipeline as pipeline
    from app.services.marketplaces.providers import NoReviews
    from app.schemas.fashion_clip import FashionClipResponse, FashionClipOutfit, FashionClipOutfitItem
    from app.schemas.size_shift import SizeShiftResponse
    from app.models.product import Product
    from app.models.outfit_item import OutfitItem
    from test_office_v013_integration import configure,make_generation

    configure(monkeypatch,db)
    monkeypatch.setattr(pipeline.settings,'office_experiment_card_sizes_enabled',True)
    g=await make_generation(db,budget=40)
    manifest=validate_plan({'items':split()},build_task(g)).manifest
    slots={s.category:s for s in manifest.slots}
    monkeypatch.setattr(pipeline,'GigaChatService',lambda:SimpleNamespace(generate_office_plan=lambda g,t,v:validate_plan({'items':split()},t)))
    async def search(query,**kw):
        role=kw['fallback_category'];size=kw['target_size'];sku={'top':101,'bottom':201,'shoes':301}[role]
        return [make_card(slots[role],sku,source_size='37' if role=='shoes' else size,
                          alternatives=[{'osku_id':302,'size':'39'}] if role=='shoes' else [])]
    catalog=SimpleNamespace(search_products=AsyncMock(side_effect=search),last_search_coverage={'complete':False,'pages':[],'unknown':0})
    async def ml(request):
        assert len(request.products)==3
        return FashionClipResponse(generation_id=request.generation_id,outfits=[FashionClipOutfit(rank=1,items=[
            FashionClipOutfitItem(product_id=p.product_id,category=p.category,position=i) for i,p in enumerate(request.products,1)])])
    monkeypatch.setattr(pipeline,'FashionClipClient',lambda:SimpleNamespace(create_outfits=ml))
    async def shift(req):return SizeShiftResponse(generation_id=req.generation_id,predictions=[])
    monkeypatch.setattr(pipeline,'SizeShiftClient',lambda:SimpleNamespace(predict=shift))
    await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert g.status=='completed'
    assert g.office_contract['final_checks'][0]['state']=='READY'
    shoe=await db.scalar(select(Product).where(Product.external_id==301))
    assert shoe.sizes==['37','39'] and shoe.product_url.endswith('/301')
    item=await db.scalar(select(OutfitItem).where(OutfitItem.product_id==shoe.id))
    assert item.recommended_size=='39'
    assert shoe.raw_data['size_match']['matching_skus']==['302']
