import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.api.v1.favorites import (
    FavoriteSaveRequest, favorite_detail, favorites_page, remove_favorite, save_favorite,
)
from app.models.ab_assignment import ABAssignment
from app.models.favorite_outfit import FavoriteOutfit
from app.models.outfit import Outfit
from app.services.ab.ab_test_service import ABTestService
from test_outfit_presentation import setup_outfit


@pytest.mark.asyncio
async def test_page_sort_search_pagination_and_account_isolation(db):
    user, generation, first = await setup_outfit(db, "favorites-page@example.org")
    other, _, foreign = await setup_outfit(db, "foreign-favorites@example.org")
    second = Outfit(generation_id=generation.id, title="Weekend", occasion="walk", style="casual", total_price=5000)
    literal = Outfit(generation_id=generation.id, title="100% cotton_under", occasion="office", style="casual", total_price=700)
    db.add_all([second, literal])
    await db.flush()
    now = datetime.now(timezone.utc)
    db.add_all([FavoriteOutfit(user_id=user.id, outfit_id=first.id, created_at=now),
                FavoriteOutfit(user_id=user.id, outfit_id=second.id, created_at=now + timedelta(seconds=1)),
                FavoriteOutfit(user_id=user.id, outfit_id=literal.id, created_at=now + timedelta(seconds=2)),
                FavoriteOutfit(user_id=other.id, outfit_id=foreign.id)])
    await db.commit()

    async def page(**kwargs):
        args = dict(page=1, page_size=2, q="", sort="newest", current_user=user, session=db)
        args.update(kwargs)
        return json.loads((await favorites_page(**args)).body)

    saved = await page()
    assert saved["total"] == saved["total_all"] == 3 and saved["pages"] == 2
    assert [entry["outfit"]["id"] for entry in saved["items"]] == [str(literal.id), str(second.id)]
    assert (await page(page=2))["items"][0]["outfit"]["id"] == str(first.id)
    assert (await page(sort="price_desc"))["items"][0]["outfit"]["id"] == str(second.id)
    assert (await page(sort="oldest"))["items"][0]["outfit"]["id"] == str(first.id)
    assert (await page(q="weekEND"))["total"] == 1
    assert (await page(q="Test"))["items"][0]["outfit"]["id"] == str(first.id)  # item brand
    assert (await page(q="РУБАШКА"))["items"][0]["outfit"]["id"] == str(first.id)
    assert (await page(q="%"))["total"] == 1  # no accidental wildcard search
    assert (await page(q="_"))["total"] == 1
    assert (await page(q="not-found"))["total"] == 0
    assert (await page(q="not-found"))["total_all"] == 3


@pytest.mark.asyncio
async def test_detail_preserves_original_data_and_allows_undo_without_regeneration(db):
    user, generation, outfit = await setup_outfit(db, "favorite-detail@example.org")
    other, _, foreign = await setup_outfit(db, "favorite-intruder@example.org")
    generation.prompt = "Комплект для офиса"
    generation.city = "Москва"
    await db.commit()
    await save_favorite(outfit.id, FavoriteSaveRequest(session_id="test"), user, db)
    detail = json.loads((await favorite_detail(outfit.id, user, db)).body)
    assert detail["is_saved"] and detail["saved_at"]
    assert detail["generation"]["prompt"] == "Комплект для офиса"
    assert detail["shoe_size"] == 42
    assert detail["outfit"]["items"][0]["recommended_size"] == "48"
    assert "fit" not in detail["outfit"]["items"][0]
    db.add(ABAssignment(user_id=user.id, experiment_name=ABTestService.EXPERIMENT_NAME, stratum="all", ab_group="B"))
    await db.commit()
    original_items = json.loads((await favorite_detail(outfit.id, user, db)).body)["outfit"]["items"]
    assert original_items[0]["fit"]["fit_signal"] == "true_to_size"
    await remove_favorite(outfit.id, user, db)
    removed = json.loads((await favorite_detail(outfit.id, user, db)).body)
    assert not removed["is_saved"] and removed["saved_at"] is None
    assert removed["outfit"]["items"] == original_items
    for owned_by_other, viewer in [(outfit, other), (foreign, user)]:
        with pytest.raises(HTTPException) as error:
            await favorite_detail(owned_by_other.id, viewer, db)
        assert error.value.status_code == 404
    await save_favorite(outfit.id, FavoriteSaveRequest(session_id="undo"), user, db)
    assert json.loads((await favorite_detail(outfit.id, user, db)).body)["is_saved"]
