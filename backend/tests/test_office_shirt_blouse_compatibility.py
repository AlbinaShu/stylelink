from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services.office.guard import assess_candidate
from app.services.office.plan import validate_plan
from app.services.office.runtime import OfficeRuntime
from test_office_v013_regression import candidate, generation, item, split, task


@pytest.mark.parametrize('enabled,planned,actual,expected', [
    (False, 'рубашка', 'blouse', 'FAIL'),
    (True, 'рубашка', 'blouse', 'PASS'),
    (True, 'рубашка', 'shirt', 'PASS'),
    (True, 'рубашка', 'top', 'FAIL'),
    (True, 'блузка', 'shirt', 'FAIL'),
])
def test_standalone_type_compatibility(enabled, planned, actual, expected):
    t = task()
    plan = validate_plan({'items': split(top=planned)}, t,
                         iteration3_enabled=True, standalone_shirt_blouse_enabled=enabled)
    assert plan.allow_http
    slot = next(s for s in plan.manifest.slots if s.category == 'top')
    assessment = assess_candidate(t, plan.manifest, slot, candidate(slot, 1, typ=actual))
    assert {g.key.constraint_id: g.status for g in assessment.gates}['plan_type'] == expected
    assert (assessment.state == 'ELIGIBLE') == (expected == 'PASS')


@pytest.mark.parametrize('base,actual,expected', [
    ('топ', 'shirt', 'PASS'),
    ('топ', 'blouse', 'FAIL'),
    ('блузка', 'blouse', 'FAIL'),
])
def test_shirt_layer_keeps_source_role(monkeypatch, base, actual, expected):
    monkeypatch.setattr(settings, 'office_experiment_iteration3_enabled', True)
    monkeypatch.setattr(settings, 'office_experiment_standalone_shirt_blouse_enabled', True)
    g = generation()
    runtime = OfficeRuntime(g, None, settings)
    rows = split(top=base) + [item('рубашка', 'outerwear', 'рубашка свободного кроя')]
    result = validate_plan({'items': rows}, runtime.task, iteration3_enabled=True,
                           standalone_shirt_blouse_enabled=True)
    assert result.allow_http
    runtime.accept_plan(result)
    layer = next(s for s in runtime.plan.slots if s.category == 'outerwear')
    assert layer.compatible_types == ('shirt',)
    card = candidate(layer, 100, typ=actual, category='top', overrides={'variant_sizes': ['54']})
    row = {'marketplace': 'yandex_market', 'external_id': 100, 'name': actual,
           'category': 'top', 'price': 10, 'sizes': ['54'],
           'raw_data': {'office_facts': [f.__dict__ for f in card.facts]}}
    c, slot, assessment = runtime.inspect_card(SimpleNamespace(category='outerwear', id='query'), row)
    assert slot.role_id == c.role == 'outerwear'
    assert {g.key.constraint_id: g.status for g in assessment.gates}['plan_type'] == expected
    assert (assessment.state == 'ELIGIBLE') == (expected == 'PASS')
