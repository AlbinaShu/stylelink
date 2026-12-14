from pathlib import Path

import httpx
import pytest

from app.main import app
from app.schemas.body_advice import BodyAdviceRequest
from app.services.body_advice import CATALOG, body_advice


@pytest.mark.parametrize('gender,shape,chest,waist,hips', [
    ('female','pear',90,70,104), ('female','hourglass',96,70,98),
    ('female','inverted_triangle',105,74,92), ('female','rectangle',90,82,90),
    ('female','oval',100,105,102), ('male','pear',94,86,104),
    ('male','trapezoid',108,86,100), ('male','inverted_triangle',118,82,98),
    ('male','rectangle',100,90,100), ('male','oval',100,105,100),
    ('male','hourglass',100,74,102),
])
def test_proportions_select_supported_asset_and_complete_advice(gender, shape, chest, waist, hips):
    result = body_advice(BodyAdviceRequest(gender=gender, height=170, chest=chest, waist=waist, hips=hips))
    assert result.shape.id == result.suggested_shape == shape
    assert len(result.sections) == 3
    assert all(section.text and section.title for section in result.sections)
    assert (Path(__file__).parents[2] / 'frontend/public' / result.shape.image.lstrip('/')).is_file()
    assert len(result.options) == (5 if gender == 'female' else 6)


def test_recommendation_rotation_exhausts_each_pool_and_avoids_immediate_repeat():
    data = dict(gender='female', height=170, chest=90, waist=70, hips=104, shape='pear')
    seen = []
    for _ in range(4):
        result = body_advice(BodyAdviceRequest(**data, seen=seen))
        ids = [section.id for section in result.sections]
        assert not set(ids) & set(seen)
        seen.extend(ids)
        assert not result.cycle_reset
    last = set(ids)
    result = body_advice(BodyAdviceRequest(**data, seen=seen))
    assert result.cycle_reset
    assert not last & {section.id for section in result.sections}
    for shapes in CATALOG.values():
        for shape in shapes.values():
            for key in ('cuts', 'fabrics', 'prints'):
                assert len(set(shape[key])) == 4


@pytest.mark.asyncio
async def test_guest_route_validates_and_allows_correcting_estimate():
    data = dict(gender='female', height=164, chest=112, waist=94, hips=120)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.post('/api/v1/body-advice', json=data)
        assert response.status_code == 200
        assert response.json()['shape']['id'] == 'pear'
        changed = await client.post('/api/v1/body-advice', json={**data, 'shape':'rectangle'})
        assert changed.json()['shape']['id'] == 'rectangle'
        assert changed.json()['suggested_shape'] == 'pear'
        invalid = await client.post('/api/v1/body-advice', json={**data, 'chest':0})
        assert invalid.status_code == 422
        mismatch = await client.post('/api/v1/body-advice', json={**data, 'gender':'female', 'shape':'trapezoid'})
        assert mismatch.status_code == 422
