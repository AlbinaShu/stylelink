import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.services import generation_pipeline as pipeline
from app.services.gigachat import GigaChatService
from app.services.office.context import build_task
from app.services.office.plan import PlanReview, StrictItems
from app.services.office.contracts import OfficeBlocked
from app.services.marketplaces.providers import NoReviews
from test_office_v013_integration import configure, make_generation, P1_01_PROMPT
from test_office_v013_regression import generation, split


def reply(items, *, verdict=None, findings=()):
    data={'items':items}
    if verdict is not None:
        data.update(requirements=[],verdict=verdict,findings=list(findings))
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(data,ensure_ascii=False)))]),None


@pytest.mark.asyncio
async def test_review_reaches_market_with_only_reviewed_queries(db,monkeypatch):
    configure(monkeypatch,db)
    for name,value in {'office_experiment_plan_review_enabled':True,
                       'office_experiment_model_interprets_request':True,
                       'office_experiment_open_query_types':True,
                       'office_experiment_diagnostic_constraint_transfer':True}.items():
        monkeypatch.setattr(pipeline.settings,name,value)
    row=await make_generation(db,prompt=P1_01_PROMPT,budget=15000)
    original=split(top='блузка',bottom='юбка')
    corrected=split(top='блузка',bottom='брюки')
    service=GigaChatService.__new__(GigaChatService)
    service.client=SimpleNamespace(chat_parse=Mock(side_effect=[
        reply(original),reply(corrected,verdict='corrected',findings=['Юбки запрещены, нужны брюки'])]))
    monkeypatch.setattr(pipeline,'GigaChatService',lambda:service)
    catalog=SimpleNamespace(search_products=AsyncMock(return_value=[]),last_search_coverage={'complete':False,'pages':[],'unknown':0})
    with pytest.raises(OfficeBlocked):
        await pipeline.GenerationPipeline()._run(row.id,SimpleNamespace(catalog=catalog,reviews=NoReviews()))
    assert service.client.chat_parse.call_count==2
    args=service.client.chat_parse.call_args_list
    assert args[0].kwargs['response_format'] is StrictItems and args[1].kwargs['response_format'] is PlanReview
    assert P1_01_PROMPT in args[1].args[0] and 'юбка' in args[1].args[0] and 'Грудь:' in args[1].args[0]
    assert tuple(PlanReview.model_fields)==('requirements','findings','verdict','items')
    assert any('брюки' in c.args[0] for c in catalog.search_products.await_args_list)
    assert all('юбка' not in c.args[0] for c in catalog.search_products.await_args_list)
    assert row.office_contract['plan']['review']['status']=='corrected'


@pytest.mark.parametrize('enabled,fail',[(False,False),(True,False),(True,True)])
def test_valid_plan_confirmation_or_explicit_fallback(monkeypatch,enabled,fail):
    monkeypatch.setattr(pipeline.settings,'office_experiment_plan_review_enabled',enabled)
    g=generation(P1_01_PROMPT,budget=15000)
    t=build_task(g,model_interprets_request=True)
    original=split(top='блузка',bottom='брюки')
    service=GigaChatService.__new__(GigaChatService)
    service.client=SimpleNamespace(chat_parse=Mock(side_effect=[reply(original),
        ValueError('invalid review payload') if fail else reply(original,verdict='confirmed')]))
    result=service.generate_office_plan(g,t,'B')
    assert result.allow_http
    assert [x.search_query for x in result.effective.items]==[x['search_query'] for x in original]
    assert service.client.chat_parse.call_count==(2 if enabled else 1)
    if enabled:
        assert result.review['status']==('failed' if fail else 'confirmed')
    else:
        assert result.review is None


def test_review_accepts_previously_validated_searchitems(monkeypatch):
    from app.schemas.ai import SearchItems
    g=generation(P1_01_PROMPT,budget=15000)
    t=build_task(g,model_interprets_request=True)
    original=split(top='блузка',bottom='брюки')
    service=GigaChatService.__new__(GigaChatService)
    service.client=SimpleNamespace(chat_parse=Mock(return_value=reply(original,verdict='confirmed')))
    result=service.review_office_plan(g,t,'B',SearchItems.model_validate({'items':original}))
    assert result.allow_http and result.review['status']=='confirmed'
    assert service.client.chat_parse.call_count==1
