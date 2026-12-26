import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.services.marketplaces.season_relevance import assess_card_season, normalize_search_season
from app.services.marketplaces.yandex_market import YandexMarketMarketplace
from app.services.office import trace
from app.services.office.contracts import OfficeBlocked
from app.services.office.context import build_task
from app.services.office.plan import validate_plan
from app.services import generation_pipeline as pipeline
from app.services.gigachat import GigaChatService
from app.services.marketplaces.providers import NoReviews
from test_office_v013_integration import configure, make_generation
from test_office_v013_regression import generation, split
from test_yandex_search_pagination import search_page, product


@pytest.mark.parametrize(("target", "query", "expected"), [
    ("spring-autumn", "женский топ свободного кроя офис осень-зима натуральный хлопок", "женский топ свободного кроя офис весна-осень натуральный хлопок"),
    ("spring-autumn", "женские комфортные кроссовки натуральная кожа осень-зима", "женские комфортные кроссовки натуральная кожа весна-осень"),
    ("spring-autumn", "брюки весна-осень с эластичной талией", "брюки весна-осень с эластичной талией"),
    ("spring-autumn", "лоферы spring-automn кожа", "лоферы весна-осень кожа"),
    ("spring-autumn", "рубашка autumn-winter хлопок", "рубашка весна-осень хлопок"),
    ("summer", "лёгкое платье на зиму изо льна", "лёгкое платье лето изо льна"),
    ("summer", "платье весна-лето-осень-зима", "платье лето"),
    ("winter", "летние ботинки кожа на молнии", "зима ботинки кожа на молнии"),
    ("winter", "брюки шерсть весна/осень", "брюки шерсть зима"),
    ("spring_autumn", "демисезонные брюки", "демисезонные брюки"),
    ("autumn_spring", "брюки всесезонные", "брюки всесезонные"),
    ("summer", "платье летящее свободное", "платье летящее свободное лето"),
    ("spring-autumn", "ботинки без зимней подкладки", "ботинки без зимней подкладки весна-осень"),
    ("summer", "кроссовки зимняя подкладка кожа", "кроссовки лето подкладка кожа"),
    ("spring-autumn", 'брюки коллекция «Осень-зима 2026»', 'брюки коллекция «Осень-зима 2026» весна-осень'),
    ("winter", "ботинки не для зимы кожа", "ботинки зима кожа"),
    (None, "платье summer", "платье summer"),
    ("unknown", "зимние ботинки", "зимние ботинки"),
])
def test_query_season_semantics_and_idempotence(target, query, expected):
    result = normalize_search_season(query, target, "top")
    assert result.original == query
    assert result.query == expected
    assert normalize_search_season(result.query, target, "top").query == expected


def test_season_neutral_accessory_preserves_search_query():
    assert normalize_search_season("кожаная сумка", "winter", "accessory").query == "кожаная сумка"


def test_season_conflict_is_corrected_before_strict_plan_validation():
    task=build_task(generation(season="spring-autumn"))
    rows=split();rows[0]['search_query']='рубашка женская не весна-осень хлопок'
    validation=validate_plan({'items':rows},task,season_relevance_enabled=True)
    assert validation.allow_http
    assert validation.parsed_raw['items'][0]['search_query']==rows[0]['search_query']
    assert validation.effective.items[0].search_query=='рубашка женская весна-осень хлопок'
    assert validation.season_corrections[0]['reason']=='SEASON_CONFLICT_CORRECTED'


@pytest.mark.parametrize(("target", "attributes", "status"), [
    ("spring-autumn", [("Сезон", "зима", "full")], "REJECTED"),
    ("summer", [("Сезон", "демисезон", "full")], "REJECTED"),
    ("winter", [("Сезон", "лето", "compact")], "REJECTED"),
    ("spring-autumn", [("Сезон", "осень-зима", "full")], "PASS"),
    ("summer", [("Сезон", "весна-лето", "full")], "PASS"),
    ("winter", [("Сезонность", "всесезонный", "full")], "PASS"),
    ("spring-autumn", [("Сезон", "весенне-осенний", "full")], "PASS"),
    ("summer", [("Сезон", "круглый год", "full")], "PASS"),
    ("winter", [("Сезон", "winter", "full")], "PASS"),
    ("summer", [("Сезон", "зима", "full"), ("Сезон", "лето", "compact")], "UNKNOWN"),
    ("summer", [("Сезон", "зима", "full"), ("Сезон", "зима", "compact")], "REJECTED"),
    ("summer", [("Сезон", "всесезон", "full"), ("Тип утепления", "зимний", "compact")], "UNKNOWN"),
    ("summer", [("Тип утепления", "зимнее", "full")], "REJECTED"),
    ("spring-autumn", [("Коллекция", "Осень-зима 2026", "full"), ("Материал подкладки", "натуральная шерсть", "full"), ("Температурный режим", "До минус 15", "full")], "UNKNOWN"),
    ("summer", [("Состав материала", "Шерсть 10%", "full"), ("Материал подкладки", "без подкладки", "full")], "UNKNOWN"),
    ("winter", [], "UNKNOWN"),
    (None, [("Сезон", "лето", "full")], "UNKNOWN"),
])
def test_structured_season_evidence(target, attributes, status):
    result = assess_card_season(target, attributes)
    assert result.status == status


def card_html(sku, season=None, *, article=None):
    specs = [{"name": "Артикул Маркета", "value": str(article or sku)}]
    if season is not None:
        specs.append({"name": "Сезон", "value": season})
    widget = {"@card/AboutFullSpecsListV2": {"fixture": {"specs": [{"specs": {"full": {"groups": [{"specs": specs}]}}}]}}}
    return json.dumps({"id": sku, **widget}, ensure_ascii=False)


@pytest.mark.asyncio
async def test_season_rejection_does_not_consume_target_and_pagination_keeps_filters(monkeypatch):
    market = YandexMarketMarketplace(search_limit=2, max_search_pages=2, office_contract_enabled=True)
    market._get_html = AsyncMock(side_effect=[search_page(1, [1, 2], True), card_html(1, "зима"),
                                            card_html(2, "всесезон"), search_page(2, [2, 3], False), card_html(3)])
    monkeypatch.setattr(market,"_parse_product_card",lambda body: product(json.loads(body)["id"]))
    recorded=[]
    with trace.observe(recorded.append):
        rows=await market.search_products("брюки весна-осень", price_from=1000, price_to=3000, target_season="spring-autumn")
    assert [p["external_id"] for p in rows]==[2,3]
    pages=[c.kwargs["params"] for c in market._get_html.await_args_list if "params" in c.kwargs]
    assert pages==[{"text":"брюки весна-осень","page":n,"how":"dpop","pricefrom":"1000","priceto":"3000"} for n in (1,2)]
    assert market.last_search_coverage["season_checks"]=={"PASS":1,"UNKNOWN":1,"REJECTED":1}
    assert market.last_search_coverage["rejected"]==1
    assert market.last_search_coverage["unknown"]==0
    assert any(e["event"]=="card_decision" and e.get("reason")=="season_conflict" and e["sku"]=="1" for e in recorded)


@pytest.mark.asyncio
async def test_foreign_sku_season_is_not_evidence(monkeypatch):
    market=YandexMarketMarketplace(search_limit=1,max_search_pages=1)
    market._get_html=AsyncMock(side_effect=[search_page(1,[1],False),card_html(1,"зима",article=999)])
    monkeypatch.setattr(market,"_parse_product_card",lambda body:product(1))
    rows=await market.search_products("брюки лето",target_season="summer")
    assert len(rows)==1 and rows[0]['raw_data']['season_evidence']['status']=="UNKNOWN"


@pytest.mark.asyncio
async def test_explicit_season_rejections_respect_page_budget(monkeypatch):
    market=YandexMarketMarketplace(search_limit=2,max_search_pages=1,office_contract_enabled=True)
    market._get_html=AsyncMock(side_effect=[search_page(1,[1,2,3],True),card_html(1,"зима"),card_html(2,"зима")])
    monkeypatch.setattr(market,"_parse_product_card",lambda body:product(json.loads(body)["id"]))
    rows=await market.search_products("брюки зима",target_season="summer",fallback_category="bottom")
    assert rows==[]
    assert market._get_html.await_args_list[0].kwargs["params"]["text"]=="брюки лето"
    assert market._get_html.await_count==3
    assert market.last_search_coverage["reason"]=="card_budget"
    assert not market.last_search_coverage["complete"]

    # A legacy call without a structured season retains the same declared card.
    market._get_html=AsyncMock(side_effect=[search_page(1,[1],False),card_html(1,"зима")])
    rows=await market.search_products("брюки")
    assert len(rows)==1 and "season_evidence" not in rows[0]["raw_data"]


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
async def test_pipeline_keeps_original_plan_and_transmits_corrected_season(db,monkeypatch,variant):
    configure(monkeypatch,db,variant)
    monkeypatch.setattr(pipeline.settings,"yandex_season_relevance_enabled",True)
    g=await make_generation(db)
    rows=split();rows[0]["search_query"]="рубашка женская осень-зима хлопок";rows[1]["search_query"]="брюки женские весна-осень";rows[2]["search_query"]="лоферы женские winter кожа"
    service=GigaChatService.__new__(GigaChatService)
    service.client=SimpleNamespace(chat_parse=Mock(return_value=(SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"items":rows},ensure_ascii=False)))]),None)))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:service)
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={"complete":False,"pages":[],"unknown":0,"rejected":0})
    recorded=[]
    with trace.observe(recorded.append), pytest.raises(OfficeBlocked):
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert g.season=="spring-autumn"
    assert g.office_contract['plan']['parsed_raw']['items'][0]['search_query']==rows[0]['search_query']
    assert {c.args[0] for c in catalog.search_products.await_args_list}=={"рубашка женская весна-осень хлопок","брюки женские весна-осень","лоферы женские весна-осень кожа"}
    assert all(c.kwargs['target_season']=="spring-autumn" for c in catalog.search_products.await_args_list)
    correction=g.office_contract['plan']['season_corrections'][0]
    assert correction['reason']=='SEASON_CONFLICT_CORRECTED' and correction['original']==rows[0]['search_query']
    assert correction['query']=="рубашка женская весна-осень хлопок"
    assert any(e['event']=='plan_validation' and e['validation']['season_corrections'][0]==correction for e in recorded)


@pytest.mark.asyncio
async def test_previous_valid_saved_plan_is_corrected_at_http_boundary(db,monkeypatch):
    from app.models.generation_search_item import GenerationSearchItem
    configure(monkeypatch,db)
    g=await make_generation(db)
    task=build_task(g)
    rows=split();rows[0]['search_query']='рубашка женская осень-зима хлопок'
    old=validate_plan({'items':rows},task)
    assert old.allow_http
    g.office_contract={'plan':old.record(),'task':task.record(),'prompt_variant':'B'}
    for item in old.effective.items:
        db.add(GenerationSearchItem(generation_id=g.id,category=item.category,item_type=item.item_type,search_query=item.search_query))
    await db.commit()
    monkeypatch.setattr(pipeline.settings,'yandex_season_relevance_enabled',True)
    planner=Mock();monkeypatch.setattr(pipeline,'GigaChatService',planner)
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={'complete':False,'pages':[],'unknown':0,'rejected':0})
    with pytest.raises(OfficeBlocked):
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    planner.assert_not_called()
    assert any(c.args[0]=='рубашка женская весна-осень хлопок' for c in catalog.search_products.await_args_list)
    assert g.office_contract['season_query_corrections'][0]['original']==rows[0]['search_query']


def test_v014_marks_ambiguous_collection_and_keeps_title():
    result = normalize_search_season('брюки коллекция «Осень-зима 2026»', 'spring-autumn','bottom')
    assert result.query == 'брюки коллекция «Осень-зима 2026» весна-осень'
    assert result.reason == 'SEASON_AMBIGUOUS_TARGET_ADDED'
    assert result.ambiguous_fragments == ('Осень-зима',)
