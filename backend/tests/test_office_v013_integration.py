"""Exercise the actual GenerationPipeline opt-in branch without external calls."""
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.generation import Generation
from app.models.user import User
from app.models.outfit import Outfit
from app.schemas.fashion_clip import FashionClipResponse, FashionClipOutfit, FashionClipOutfitItem
from app.schemas.size_shift import SizeShiftResponse
from app.services import generation_pipeline as pipeline
from app.services.gigachat import GigaChatService, SEARCH_ITEMS_SYSTEM_PROMPT
from app.services.office.context import build_task
from app.services.office.plan import validate_plan
from app.services.office.contracts import OfficeBlocked
from app.services.office.runtime import OfficeRuntime
from app.services.marketplaces.providers import NoReviews
from test_office_v013_regression import generation, split, item, candidate, plan


def configure(monkeypatch, db, variant="B"):
    @asynccontextmanager
    async def session():
        yield db
    monkeypatch.setattr(pipeline,"AsyncSessionLocal",session)
    for key,val in dict(office_v013_enabled=True,office_v013_prompt_variant=variant,office_experiment_model_interprets_request=False,office_experiment_localize_style=False,catalog_provider="yandex_market",
                        yandex_brand_filter_enabled=True,yandex_size_filter_enabled=True,yandex_gender_filter_enabled=True).items():
        monkeypatch.setattr(pipeline.settings,key,val)


async def make_generation(db,prompt="офис",**kwargs):
    user=User(email=f"{uuid4()}@example.invalid",password_hash="synthetic")
    db.add(user);await db.flush()
    values=dict(user_id=user.id,gender="female",budget=30,chest=108,waist=92,hips=116,shoe_size=39,
                height=168,weight=86,prompt=prompt,occasion="office",season="spring-autumn",style="casual",status="created")
    row=Generation(**{**values,**kwargs});db.add(row);await db.commit();return row


def test_common_prompt_builder_preserves_same_effective_context_and_original_wearer():
    g=generation("мужской комплект для себя")
    t=build_task(g,opposite_size_applicable=True)
    builder=GigaChatService.__new__(GigaChatService)
    a=builder.build_office_prompt(g,t,"A");b=builder.build_office_prompt(g,t,"B")
    assert a.split("Данные пользователя:")[1]==b.split("Данные пользователя:")[1]
    assert "Пол: male" in a and "исходный пол носителя: female" in b
    assert g.gender=="female" and "G09." in b and SEARCH_ITEMS_SYSTEM_PROMPT in a
    assert "Q02" not in a.split("Данные пользователя:")[1]


P1_01_PROMPT = (
    "Нужен современный спокойный офисный образ smart casual для рабочего дня и встреч. "
    "Брюки, комфортная посадка в области талии и бёдер, верх, удобная обувь. "
    "Юбки не рассматриваю. Предпочитаю сдержанную палитру, конкретный цвет не принципиален"
)


@pytest.mark.parametrize("prompt", [
    P1_01_PROMPT,
    "Офис, брюки. Юбки не рассматриваю",
    "Офис, брюки. Юбки не нужны",
    "Офис, брюки. Юбки исключены",
    "Офис, брюки, комфортная посадка в области талии и бёдер",
    "Офис, брюки, верх, удобная обувь",
    "Офис, брюки, конкретный цвет не принципиален",
])
def test_model_interprets_free_form_request(prompt):
    g = generation(prompt, budget=15000)
    t = build_task(g, legacy_budget=True, model_interprets_request=True)
    assert t.precheck is None
    assert t.constraints == t.unresolved_constraints == ()
    assert t.target_line == "female" and t.budget_minor == 1500000
    service = GigaChatService.__new__(GigaChatService)
    for variant in ("A", "B"):
        assert prompt in service.build_office_prompt(g, t, variant)


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["A", "B"])
@pytest.mark.parametrize("brand_filter", [True, False])
async def test_p1_01_reaches_catalog_with_model_interpretation(db, monkeypatch, variant, brand_filter):
    configure(monkeypatch, db, variant)
    monkeypatch.setattr(pipeline.settings, "office_experiment_model_interprets_request", True)
    monkeypatch.setattr(pipeline.settings, "office_experiment_legacy_budget", True)
    monkeypatch.setattr(pipeline.settings, "yandex_brand_filter_enabled", brand_filter)
    g = await make_generation(db, prompt=P1_01_PROMPT, budget=15000)
    items = split()
    items[1]["search_query"] = "прямые брюки женские с эластичным поясом"

    def generate(row, task, actual_variant):
        assert row.prompt == P1_01_PROMPT and actual_variant == variant
        assert not task.constraints and task.precheck is None
        return validate_plan({"items": items}, task)

    model = Mock(side_effect=generate)
    monkeypatch.setattr(pipeline, "GigaChatService", lambda: SimpleNamespace(generate_office_plan=model))
    catalog = SimpleNamespace(search_products=AsyncMock(return_value=[]), last_search_coverage={"complete": False, "unknown": 1})
    with pytest.raises(OfficeBlocked):
        await pipeline.GenerationPipeline()._run(g.id, SimpleNamespace(catalog=catalog))
    model.assert_called_once()
    calls = catalog.search_products.await_args_list
    assert {call.kwargs["fallback_category"] for call in calls} == {"top", "bottom", "shoes"}
    assert all(call.kwargs["target_gender"] == "female" for call in calls)
    assert {call.kwargs["target_size"] for call in calls} == {"54", "39"}
    assert any(call.args[0] == items[1]["search_query"] for call in calls)
    assert g.office_contract["experiment_policy"]["model_interprets_request"] is True
    assert g.office_contract["experiment_policy"]["brand_filter_enabled"] is brand_filter
    assert g.office_contract["task"]["constraints"] == [] or g.office_contract["task"]["constraints"] == ()


def test_raw_sdk_parse_exception_not_reconstructed_or_logged():
    g=generation();t=build_task(g)
    service=GigaChatService.__new__(GigaChatService)
    service.client=SimpleNamespace(chat_parse=Mock(side_effect=ValueError("private prompt height 168")))
    result=service.generate_office_plan(g,t,"B")
    assert result.reason_code=="PARSE_INVALID" and result.parsed_raw is None and not result.allow_http
    assert "168" not in str(result.record())


@pytest.mark.asyncio
async def test_precheck_blocks_other_wearer_before_planner_and_catalog(db,monkeypatch):
    configure(monkeypatch,db)
    g=await make_generation(db,prompt="образ для сестры")
    planner=Mock();monkeypatch.setattr(pipeline,"GigaChatService",planner)
    catalog=SimpleNamespace(search_products=AsyncMock())
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    assert e.value.outcome.reason_code=="WEARER_DATA_MISSING"
    planner.assert_not_called();catalog.search_products.assert_not_awaited()
    assert g.office_contract["outcome"]["request_state"]=="NEED_INFO"


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
async def test_invalid_raw_plan_stops_before_search_for_both_variants(db,monkeypatch,variant):
    configure(monkeypatch,db,variant)
    g=await make_generation(db)
    def generate(g,t,v):
        rows=split();rows[1]["search_query"]="мужские брюки рост 168 см"
        return validate_plan({"items":rows},t)
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=generate))
    catalog=SimpleNamespace(search_products=AsyncMock())
    with pytest.raises(OfficeBlocked):
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    catalog.search_products.assert_not_awaited()
    assert g.office_contract["plan"]["raw_status"]=="FAIL"
    assert g.office_contract["plan"]["parsed_raw"]["redacted"] is True
    assert "168" not in str(g.office_contract["plan"])


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
async def test_common_price_fallback_keeps_line_size_and_proven_empty(db,monkeypatch,variant):
    configure(monkeypatch,db,variant);g=await make_generation(db)
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=lambda g,t,v:validate_plan({"items":split()},t)))
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={"complete":True,"proof":"verified_zero_total","pages":[{"total":0}],"unknown":0,"rejected":0})
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    assert e.value.outcome.request_state=="NO_MATCH"
    assert catalog.search_products.await_count==12
    assert all(q.kwargs["target_gender"]=="female" and q.kwargs["target_size"] for q in catalog.search_products.await_args_list)
    assert sum("price_from" not in q.kwargs for q in catalog.search_products.await_args_list)==3
    assert len(g.office_contract["retrieval"])==12


@pytest.mark.asyncio
async def test_unmapped_size_stops_role_without_interpreting_empty_as_exhaustion(db,monkeypatch):
    configure(monkeypatch,db);g=await make_generation(db)
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=lambda g,t,v:validate_plan({"items":split()},t)))
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={"reason":"size_mapping_unavailable","complete":False,"unknown":1})
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    assert e.value.outcome.reason_code=="INTEGRATION_BLOCKED"
    assert catalog.search_products.await_count==1


@pytest.mark.asyncio
async def test_stale_persisted_plan_without_current_manifest_blocks_before_catalog(db,monkeypatch):
    from app.models.generation_search_item import GenerationSearchItem
    configure(monkeypatch,db);g=await make_generation(db)
    db.add(GenerationSearchItem(generation_id=g.id,category="top",item_type="рубашка",search_query="рубашка"));await db.commit()
    planner=Mock();monkeypatch.setattr(pipeline,"GigaChatService",planner)
    catalog=SimpleNamespace(search_products=AsyncMock())
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    assert e.value.outcome.reason_code=="PLAN_INVALID"
    planner.assert_not_called();catalog.search_products.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("empty",[False,True])
@pytest.mark.parametrize("variant,allow_unknown,legacy_budget,over_budget", [("B",False,False,False),("A",True,False,False),("B",True,False,False),("A",True,True,False),("B",True,True,False),("A",True,True,True),("B",True,True,True)])
async def test_pipeline_final_guard_and_empty_assembler_not_no_match(db,monkeypatch,empty,variant,allow_unknown,legacy_budget,over_budget):
    configure(monkeypatch,db,variant);g=await make_generation(db)
    monkeypatch.setattr(pipeline.settings,"office_experiment_allow_unknown_unit_contents",allow_unknown)
    monkeypatch.setattr(pipeline.settings,"office_experiment_legacy_budget",legacy_budget)
    t=build_task(g);manifest=plan(t)
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=lambda g,t,v:validate_plan({"items":split()},t)))
    by_role={s.role_id:s for s in manifest.slots}
    async def search(query,**kw):
        category=kw["fallback_category"];slot=by_role[category];sku={"top":101,"bottom":102,"shoes":103}[category]
        size=kw["target_size"]
        drop=tuple(name for name, omitted in (("unit_contents",allow_unknown),("fee",legacy_budget)) if omitted)
        price=11 if over_budget else 8
        c=candidate(slot,sku,price=price,overrides={"variant_sizes":[size]},drop=drop)
        return [{"marketplace":"yandex_market","external_id":sku,"name":query,"category":category,"price":price,"sizes":[size],
                 "image_url":"https://example.invalid/photo","product_url":f"https://market.yandex.ru/card/item/{sku}",
                 "brand":"test","raw_data":{"office_facts":[f.__dict__ for f in c.facts]}}]
    catalog=SimpleNamespace(search_products=AsyncMock(side_effect=search),last_search_coverage={"complete":False,"pages":[{"total":100}],"unknown":0,"rejected":0})
    captured=[]
    async def ml(request):
        captured.append(request)
        if empty:return FashionClipResponse(generation_id=request.generation_id,outfits=[])
        actual=[FashionClipOutfitItem(product_id=p.product_id,category=p.category,position=i) for i,p in enumerate(request.products,1)]
        return FashionClipResponse(generation_id=request.generation_id,outfits=[FashionClipOutfit(rank=1,items=actual),FashionClipOutfit(rank=2,items=actual[:2])])
    monkeypatch.setattr(pipeline,"FashionClipClient",lambda:SimpleNamespace(create_outfits=ml))
    async def shift(req):return SizeShiftResponse(generation_id=req.generation_id,predictions=[])
    monkeypatch.setattr(pipeline,"SizeShiftClient",lambda:SimpleNamespace(predict=shift))
    if empty:
        with pytest.raises(OfficeBlocked) as e:await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
        assert e.value.outcome.reason_code=="ASSEMBLER_COVERAGE_LIMIT"
        assert e.value.outcome.request_state=="NEED_INFO"
    elif over_budget:
        with pytest.raises(RuntimeError,match="ML returned an outfit over budget"):
            await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
        assert not (await db.scalars(select(Outfit).where(Outfit.generation_id==g.id))).all()
    else:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
        assert g.status=="completed"
        assert len((await db.scalars(select(Outfit).where(Outfit.generation_id==g.id))).all())==1
        assert g.office_contract["outcome"]["request_state"]=="READY"
        assert [r["state"] for r in g.office_contract["final_checks"]]==["READY","INVALID"]
    assert len(captured)==1 and set(captured[0].required_categories)=={"top","bottom","shoes"}
    assert len(g.office_contract["submitted"])==3
    assert g.office_contract["experiment_policy"]["allow_unknown_unit_contents"] is allow_unknown
    assert g.office_contract["experiment_policy"]["legacy_budget"] is legacy_budget


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
@pytest.mark.parametrize("prompt,occasion,reason",[
    ("офис, брюки без карманов","office","ATTR_UNKNOWN"),
    ("офис, брюки без полиэстера","office","ATTR_UNKNOWN"),
    ("офис, брюки без шерсти и карманов","office","ATTR_UNKNOWN"),
    ("офис, подбери к моей куртке","office","UNSUPPORTED_SCOPE"),
    ("образ для ресторана","restaurant","UNSUPPORTED_SCOPE"),
    ("образ для ресторана","office","UNSUPPORTED_SCOPE"),
])
async def test_r37_precheck_blocks_both_arms_before_planner_and_catalog(db,monkeypatch,variant,prompt,occasion,reason):
    configure(monkeypatch,db,variant)
    g=await make_generation(db,prompt=prompt,occasion=occasion)
    planner=Mock();monkeypatch.setattr(pipeline,"GigaChatService",planner)
    catalog=SimpleNamespace(search_products=AsyncMock())
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    assert e.value.outcome.reason_code==reason
    planner.assert_not_called();catalog.search_products.assert_not_awaited()
    assert g.office_contract["outcome"]["reason_code"]==reason
    assert g.office_contract["outcome"]["request_state"]=="NEED_INFO"
    assert g.office_contract["retrieval"]==[]


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
@pytest.mark.parametrize("diagnostic",[False,True])
async def test_r37_required_feature_in_label_only_blocks_actual_catalog(db,monkeypatch,variant,diagnostic):
    configure(monkeypatch,db,variant)
    monkeypatch.setattr(pipeline.settings,"office_experiment_diagnostic_constraint_transfer",diagnostic)
    g=await make_generation(db,prompt="офис, брюки длина 70 см")
    rows=[split()[0],item("брюки длина 70 см","bottom","офисные брюки"),split()[2]]
    planner=Mock(side_effect=lambda g,t,v:validate_plan({"items":rows},t,diagnostic_constraint_transfer=diagnostic))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=planner))
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={"complete":False,"pages":[],"unknown":0,"rejected":0})
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    planner.assert_called_once()
    if diagnostic:
        assert catalog.search_products.await_count>0
        assert any(call.args[0]=="офисные брюки" for call in catalog.search_products.await_args_list)
        assert g.office_contract["plan"]["allow_http"] is True
        assert g.office_contract["plan"]["diagnostics"]
    else:
        assert e.value.outcome.reason_code=="PLAN_INVALID"
        catalog.search_products.assert_not_awaited()
        assert g.office_contract["plan"]["allow_http"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
async def test_experiment_uses_open_type_and_cleans_service_labels_before_search(db,monkeypatch,variant):
    configure(monkeypatch,db,variant)
    monkeypatch.setattr(pipeline.settings,"office_experiment_diagnostic_constraint_transfer",True)
    monkeypatch.setattr(pipeline.settings,"office_experiment_clean_service_tokens",True)
    monkeypatch.setattr(pipeline.settings,"office_experiment_open_query_types",True)
    g=await make_generation(db,prompt="офис, платье, обувь без каблука")
    rows=[item("платье","dress","платье season: зима business style"),item("лодочки без каблука","shoes")]
    planner=Mock(side_effect=lambda g,t,v:validate_plan({"items":rows},t,diagnostic_constraint_transfer=True,clean_service_tokens=True,open_query_types=True))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=planner))
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={"complete":False,"pages":[],"unknown":0,"rejected":0})
    with pytest.raises(OfficeBlocked):
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    planner.assert_called_once()
    assert {call.args[0] for call in catalog.search_products.await_args_list}=={"платье зима business style","лодочки без каблука"}
    assert g.office_contract["plan"]["allow_http"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("variant,jacket_category",[("A","outerwear"),("B","top")])
async def test_experiment_requests_only_missing_categories_from_gigachat(db,monkeypatch,variant,jacket_category):
    configure(monkeypatch,db,variant)
    for flag in ("office_experiment_diagnostic_constraint_transfer","office_experiment_open_query_types","office_experiment_repair_missing_categories"):
        monkeypatch.setattr(pipeline.settings,flag,True)
    g=await make_generation(db,prompt="Пиджак, брюки и лоферы; без аксессуаров")
    await db.refresh(g)
    jacket=item("пиджак",jacket_category,"пиджак женский деловой")
    initial=[jacket,item("брюки","bottom"),item("лоферы","shoes")]
    supplement=[item("рубашка","top","женская рубашка под пиджак")]
    # The new query itself must name just one type, so use a plain product phrase.
    supplement[0]["search_query"]="женская офисная рубашка"
    if jacket_category=="top":supplement.append({**jacket,"category":"outerwear"})
    def reply(rows):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"items":rows},ensure_ascii=False)))]),None
    service=GigaChatService.__new__(GigaChatService)
    service.client=SimpleNamespace(chat_parse=Mock(side_effect=[reply(initial),reply(supplement)]))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:service)
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={"complete":False,"pages":[],"unknown":0,"rejected":0})
    with pytest.raises(OfficeBlocked):await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert service.client.chat_parse.call_count==2
    assert g.office_contract["plan"]["repair"]["status"]=="completed"
    prompt=service.client.chat_parse.call_args_list[1].args[0]
    assert "Рубашка, блузка или топ" in prompt and "category = top" in prompt
    assert "слой одежды под ранее выбранный пиджак" in prompt
    assert "без аксессуаров" in prompt and service.office_system_prompt(variant) in prompt
    context,wearer=service.office_user_context(g,build_task(g))
    assert service.build_search_items_user_context(context,wearer_context=wearer) in prompt
    if jacket_category=="top":assert "category = outerwear" in prompt
    assert g.office_contract["plan"]["repair"]["prompt_version"]=="completion-ru-2"
    assert {call.args[0] for call in catalog.search_products.await_args_list}=={"пиджак женский деловой","брюки","лоферы","женская офисная рубашка"}
    assert {s["category"] for s in g.office_contract["plan"]["manifest"]["slots"]}=={"top","bottom","shoes","outerwear"}
    with pytest.raises(OfficeBlocked):await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert service.client.chat_parse.call_count==2
    assert g.office_contract["plan"]["repair"]["status"]=="completed"


def test_experiment_does_not_retry_complete_plan_or_rewrite_existing_query(monkeypatch):
    monkeypatch.setattr(pipeline.settings,"office_experiment_repair_missing_categories",True)
    service=GigaChatService.__new__(GigaChatService);service.client=SimpleNamespace(chat_parse=Mock())
    g=generation();t=build_task(g)
    result=service.complete_office_plan(g,t,"A",{"items":split()})
    assert result.allow_http
    service.client.chat_parse.assert_not_called()
    rows=[item("пиджак","outerwear"),item("брюки","bottom"),item("лоферы","shoes")]
    revised=[item("блузка","top"),item("брюки","bottom","другие брюки")]
    service.client.chat_parse.return_value=(SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"items":revised},ensure_ascii=False)))]),None)
    result=service.complete_office_plan(g,t,"A",{"items":rows})
    assert not result.allow_http and result.repair["status"]=="failed"
    assert result.repair["result_issues"]==["REPAIR_SCOPE_MISMATCH"]
    service.client.chat_parse.assert_called_once()


def test_completion_prompt_keeps_full_user_context_and_color_prohibition():
    from app.schemas.ai import SearchItems

    g=generation("Офис, пиджак и брюки, без красного")
    t=build_task(g)
    service=GigaChatService.__new__(GigaChatService)
    completion=SimpleNamespace(original=SearchItems.model_validate({"items":[item("пиджак","outerwear")]}),
                               missing_categories=("top",),category_corrections={})
    prompt=service.build_office_completion_prompt(g,t,"B",completion)
    context,wearer=service.office_user_context(g,t)
    assert service.build_search_items_user_context(context,wearer_context=wearer) in prompt
    assert "без красного" in prompt and "Рост:" in prompt and "Бёдра:" in prompt
    assert "Все указанные пользователем запреты" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
async def test_experiment_localizes_season_in_model_context_and_market_request(db,monkeypatch,variant):
    configure(monkeypatch,db,variant)
    monkeypatch.setattr(pipeline.settings,"office_experiment_localize_season",True)
    g=await make_generation(db)
    service=GigaChatService.__new__(GigaChatService)
    rows=split();rows[0]["search_query"]="рубашка женская spring-autumn casual"
    service.client=SimpleNamespace(chat_parse=Mock(return_value=(SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"items":rows},ensure_ascii=False)))]),None)))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:service)
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={"complete":False,"pages":[],"unknown":0,"rejected":0})
    with pytest.raises(OfficeBlocked):await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert "Сезон: весна-осень" in service.client.chat_parse.call_args.args[0]
    assert g.season=="spring-autumn"
    assert any(call.args[0]=="рубашка женская весна-осень casual" for call in catalog.search_products.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["A", "B"])
async def test_russian_style_reaches_model_and_catalog(db, monkeypatch, variant):
    configure(monkeypatch, db, variant)
    monkeypatch.setattr(pipeline.settings, "office_experiment_model_interprets_request", True)
    monkeypatch.setattr(pipeline.settings, "office_experiment_localize_style", True)
    monkeypatch.setattr(pipeline.settings, "office_experiment_localize_season", True)
    g = await make_generation(db, prompt="Офисный образ smart casual, брюки", style="smart_casual")
    rows = split()
    rows[0]["search_query"] = "рубашка женская smart-casual spring-autumn хлопок белая"
    rows[1]["search_query"] = "брюки женские business casual"
    rows[2]["search_query"] = "лоферы женские casual"
    service = GigaChatService.__new__(GigaChatService)
    service.client = SimpleNamespace(chat_parse=Mock(return_value=(SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"items": rows}, ensure_ascii=False)))]), None)))
    monkeypatch.setattr(pipeline, "GigaChatService", lambda: service)
    catalog = SimpleNamespace(search_products=AsyncMock(return_value=[]), last_search_coverage={"complete": False, "unknown": 1})
    with pytest.raises(OfficeBlocked):
        await pipeline.GenerationPipeline()._run(g.id, SimpleNamespace(catalog=catalog))
    prompt = service.client.chat_parse.call_args.args[0]
    assert "Стиль: элегантный кэжуал" in prompt
    assert g.prompt in prompt and g.style == "smart_casual"
    assert "Названия стилей передавай по-русски" in prompt
    assert "Допустимы общепринятые термины smart casual, business" not in prompt
    queries = {call.args[0] for call in catalog.search_products.await_args_list}
    assert queries == {"рубашка женская элегантный кэжуал весна-осень хлопок белая", "брюки женские деловой кэжуал", "лоферы женские кэжуал"}
    plan_record = g.office_contract["plan"]
    assert plan_record["parsed_raw"]["items"][0]["search_query"] == rows[0]["search_query"]
    assert "STYLE_LOCALIZED" in plan_record["diagnostics"]
    assert g.office_contract["experiment_policy"]["localize_style"] is True


@pytest.mark.asyncio
async def test_r37_office_flag_disabled_preserves_ordinary_nonoffice_path(db,monkeypatch):
    configure(monkeypatch,db)
    monkeypatch.setattr(pipeline.settings,"office_v013_enabled",False)
    g=await make_generation(db,prompt="образ для ресторана",occasion="restaurant")
    palette_planner=Mock(side_effect=RuntimeError("palette planner probe"))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_palette_plans=palette_planner))
    catalog=SimpleNamespace(search_products=AsyncMock())
    with pytest.raises(RuntimeError,match="palette planner probe"):
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    palette_planner.assert_called_once();catalog.search_products.assert_not_awaited()
    assert g.office_contract is None


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
async def test_r37_prefers_verified_soft_match_without_rejecting_other_valid_outfit(db,monkeypatch,variant):
    configure(monkeypatch,db,variant)
    g=await make_generation(db,prompt="офис, предпочитаю свободный крой")
    manifest=plan(build_task(g))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=lambda g,t,v:validate_plan({"items":split()},t)))
    by_role={s.role_id:s for s in manifest.slots}

    async def search(query,**kw):
        role=kw["fallback_category"];size=kw["target_size"]
        variants=[("fitted",1),("loose",2)] if role!="shoes" else [("neutral",1)]
        base={"top":100,"bottom":200,"shoes":300}[role]
        products=[]
        for cut,offset in variants:
            sku=base+offset;c=candidate(by_role[role],sku,price=8,overrides={"variant_sizes":[size],"fit_cut":cut})
            products.append({"marketplace":"yandex_market","external_id":sku,"name":f"{query} {cut}","category":role,"price":8,"sizes":[size],
                "image_url":"https://example.invalid/photo","product_url":f"https://market.yandex.ru/card/item/{sku}",
                "brand":"test","raw_data":{"office_facts":[f.__dict__ for f in c.facts]}})
        return products

    catalog=SimpleNamespace(search_products=AsyncMock(side_effect=search),last_search_coverage={"complete":False,"pages":[{"total":100}],"unknown":0,"rejected":0})
    async def ml(request):
        alternatives=[]
        for rank,cut in enumerate(("fitted","loose"),1):
            selected=[p for p in request.products if p.category=="shoes" or p.name.endswith(cut)]
            items=[FashionClipOutfitItem(product_id=p.product_id,category=p.category,position=i) for i,p in enumerate(selected,1)]
            alternatives.append(FashionClipOutfit(rank=rank,items=items))
        return FashionClipResponse(generation_id=request.generation_id,outfits=alternatives)

    monkeypatch.setattr(pipeline,"FashionClipClient",lambda:SimpleNamespace(create_outfits=ml))
    async def shift(req):return SizeShiftResponse(generation_id=req.generation_id,predictions=[])
    monkeypatch.setattr(pipeline,"SizeShiftClient",lambda:SimpleNamespace(predict=shift))
    await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert g.status=="completed"
    assert [r["state"] for r in g.office_contract["final_checks"]]==["READY","READY"]
    assert [r["soft_relevance"] for r in g.office_contract["final_checks"]]==[-2,2]
    assert g.office_contract["assembler"]["preference_order"]==[
        {"original_rank":2,"output_rank":1,"soft_relevance":2},{"original_rank":1,"output_rank":2,"soft_relevance":-2}]
    assert len((await db.scalars(select(Outfit).where(Outfit.generation_id==g.id))).all())==2


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
@pytest.mark.parametrize("prompt,reason,scope",[
    ("офис, нужны брюки с карманами","ATTR_UNKNOWN","OFFICE"),
    ("офис, требую брюки с высокой посадкой","ATTR_UNKNOWN","OFFICE"),
    ("офис, подбери к куртке из моего гардероба","UNSUPPORTED_SCOPE","UNSUPPORTED"),
    ("офис, мой размер для брюк 54","ATTR_UNKNOWN","OFFICE"),
])
async def test_r37d_precheck_for_unknown_requirements_ownership_and_size(db,monkeypatch,variant,prompt,reason,scope):
    configure(monkeypatch,db,variant)
    g=await make_generation(db,prompt=prompt)
    planner=Mock();monkeypatch.setattr(pipeline,"GigaChatService",planner)
    catalog=SimpleNamespace(search_products=AsyncMock())
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    assert e.value.outcome.reason_code==reason
    planner.assert_not_called();catalog.search_products.assert_not_awaited()
    assert g.office_contract["task"]["scope"]==scope
    assert g.office_contract["retrieval"]==[]


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
@pytest.mark.parametrize("prompt,query",[
    ("офис, брюки длина 70 см","брюки не длина 70 см"),
    ("офис, обязательны красные брюки","не красные брюки"),
    ("офис, брюки длина 70 см","брюки длина 70 см или длина 90 см"),
])
async def test_r37d_negated_or_ambiguous_feature_no_catalog(db,monkeypatch,variant,prompt,query):
    configure(monkeypatch,db,variant)
    g=await make_generation(db,prompt=prompt)
    rows=[split()[0],item("брюки","bottom",query),split()[2]]
    planner=Mock(side_effect=lambda g,t,v:validate_plan({"items":rows},t))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=planner))
    catalog=SimpleNamespace(search_products=AsyncMock())
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    assert e.value.outcome.reason_code=="PLAN_INVALID"
    planner.assert_called_once();catalog.search_products.assert_not_awaited()
    assert g.office_contract["plan"]["allow_http"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("variant",["A","B"])
@pytest.mark.parametrize("prompt,query",[
    ("офис, у меня есть ограничение по бюджету","брюки"),
    ("офис, нужны брюки длина 70 см","брюки длина 70 см"),
])
async def test_r37d_supported_context_reaches_unchanged_catalog_policy(db,monkeypatch,variant,prompt,query):
    configure(monkeypatch,db,variant)
    g=await make_generation(db,prompt=prompt)
    rows=[split()[0],item("брюки","bottom",query),split()[2]]
    planner=Mock(side_effect=lambda g,t,v:validate_plan({"items":rows},t))
    monkeypatch.setattr(pipeline,"GigaChatService",lambda:SimpleNamespace(generate_office_plan=planner))
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={"complete":True,"proof":"verified_zero_total","pages":[{"total":0}],"unknown":0,"rejected":0})
    with pytest.raises(OfficeBlocked) as e:
        await pipeline.GenerationPipeline()._run(g.id,SimpleNamespace(catalog=catalog))
    assert e.value.outcome.request_state=="NO_MATCH"
    planner.assert_called_once()
    assert catalog.search_products.await_count==12
    assert all(c.kwargs["target_gender"]=="female" and c.kwargs["target_size"] for c in catalog.search_products.await_args_list)
    assert all(c.args[0]==query for c in catalog.search_products.await_args_list if c.kwargs["fallback_category"]=="bottom")
    assert g.office_contract["task"]["budget_state"]=="KNOWN_LIMIT"
