from app.services.office.context import build_task
from app.services.office.plan import validate_plan
from app.services.gigachat import GigaChatService
from app.core.config import settings
from test_office_v013_regression import generation, split


def test_walk_requires_explicit_diagnostic_scope():
    g = generation(prompt='Удобный комплект для прогулки', occasion='walk')
    assert build_task(g, model_interprets_request=True).precheck.reason_code == 'UNSUPPORTED_SCOPE'
    task = build_task(g, model_interprets_request=True, walk_enabled=True)
    assert task.precheck is None and task.scope == 'WALK'
    plan = validate_plan({'items': split(top='футболка', bottom='джинсы', shoes='кроссовки')}, task,
                         open_query_types=True, iteration3_enabled=True)
    assert plan.allow_http
    assert build_task(g, model_interprets_request=False, walk_enabled=True).precheck.reason_code == 'UNSUPPORTED_SCOPE'
    assert build_task(generation(occasion='date'), model_interprets_request=True, walk_enabled=True).precheck.reason_code == 'UNSUPPORTED_SCOPE'


def test_walk_prompt_preserves_office_and_uses_actual_occasion(monkeypatch):
    monkeypatch.setattr(settings, 'office_experiment_iteration3_enabled', True)
    service = GigaChatService.__new__(GigaChatService)
    monkeypatch.setattr(settings, 'office_experiment_walk_enabled', False)
    frozen = service.office_system_prompt('B', occasion='office')
    monkeypatch.setattr(settings, 'office_experiment_walk_enabled', True)
    assert service.office_system_prompt('B', occasion='office') == frozen
    g = generation(prompt='Удобный комплект для прогулки без высоких каблуков', occasion='walk')
    task = build_task(g, model_interprets_request=True, walk_enabled=True)
    prompt = service.build_office_prompt(g, task, 'B')
    assert 'полного образа для указанного повода' in prompt
    assert 'полного офисного образа' not in prompt and 'полный офисный комплект' not in prompt
    assert 'Повод: прогулка' in prompt and g.prompt in prompt
