import json
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.v1.favorites import (FavoriteSaveRequest, favorite_ids, list_favorites,
                                    remove_favorite, save_favorite)
from app.api.v1.outfit_presentation import (PresentationViewRequest, outfit_presentation,
                                             presentation_view)
from app.core.config import settings
from app.models.ab_assignment import ABAssignment
from app.models.experiment_event import ExperimentEvent
from app.models.favorite_outfit import FavoriteOutfit
from app.models.generation import Generation
from app.models.outfit import Outfit
from app.models.outfit_item import OutfitItem
from app.models.user import User
from app.services.ab.outfit_presentation import EXPERIMENT_NAME, choose_group


async def setup_outfit(db, email, status="completed"):
    user = User(email=email, password_hash="test")
    db.add(user)
    await db.flush()
    generation = Generation(user_id=user.id, status=status, shoe_size=42)
    db.add(generation)
    await db.flush()
    outfit = Outfit(generation_id=generation.id, title="Образ 1", total_price=2500,
                    occasion="office", style="casual")
    db.add(outfit)
    await db.flush()
    db.add(OutfitItem(outfit_id=outfit.id, name="Рубашка", brand="Test", price=2500,
                      category="top", marketplace="wildberries", url="https://example.org/item",
                      available_sizes=["48", "50"], recommended_size="48",
                      fit_status="predicted", fit_signal="true_to_size", fit_num_reviews=12))
    await db.commit()
    return user, generation, outfit


@pytest.mark.asyncio
async def test_favorites_isolated_idempotent_and_preserve_existing_experiment(db, monkeypatch):
    monkeypatch.setattr(settings, "outfit_results_layout", "collage")
    a, generation, outfit = await setup_outfit(db, "a@example.org")
    b, _, other = await setup_outfit(db, "b@example.org")
    db.add(ABAssignment(user_id=a.id, experiment_name="size_shift_v1", stratum="all", ab_group="A"))
    await db.commit()
    assert await favorite_ids(a, db) == []
    req = FavoriteSaveRequest(session_id="test-session")
    with pytest.raises(HTTPException) as error:
        await save_favorite(other.id, req, a, db)
    assert error.value.status_code == 404
    await db.rollback()
    await db.refresh(a)
    await db.refresh(b)
    await db.refresh(outfit)
    await db.refresh(generation)
    await save_favorite(outfit.id, req, a, db)
    await save_favorite(outfit.id, req, a, db)
    assert await favorite_ids(a, db) == [outfit.id]
    assert await favorite_ids(b, db) == []
    result = json.loads((await list_favorites(a, db)).body)
    assert result[0]["generation_id"] == str(generation.id)
    assert result[0]["shoe_size"] == 42
    assert "fit" not in result[0]["outfit"]["items"][0]
    assert await db.scalar(select(func.count(FavoriteOutfit.outfit_id))) == 1
    assert await db.scalar(select(func.count(ExperimentEvent.id))) == 0
    await remove_favorite(outfit.id, b, db)
    assert await favorite_ids(a, db) == [outfit.id]
    await remove_favorite(outfit.id, a, db)
    await remove_favorite(outfit.id, a, db)
    assert await favorite_ids(a, db) == []


@pytest.mark.asyncio
async def test_forced_modes_and_stable_ab_events(db, monkeypatch):
    user, generation, outfit = await setup_outfit(db, "ab@example.org")
    monkeypatch.setattr(settings, "outfit_results_layout", "cards")
    assert await outfit_presentation(user, db) == {"layout": "cards", "experiment": False}
    monkeypatch.setattr(settings, "outfit_results_layout", "collage")
    assert await outfit_presentation(user, db) == {"layout": "collage", "experiment": False}
    assert await db.scalar(select(func.count(ABAssignment.id))) == 0
    monkeypatch.setattr(settings, "outfit_results_layout", "ab")
    initial = await outfit_presentation(user, db)
    assert initial == await outfit_presentation(user, db)
    assert initial["experiment"] is True
    group = await db.scalar(select(ABAssignment).where(ABAssignment.experiment_name == EXPERIMENT_NAME))
    assert group.ab_group == choose_group(user.id)
    assert initial["layout"] == ("collage" if group.ab_group == "A" else "cards")
    await presentation_view(PresentationViewRequest(generation_id=generation.id, session_id="test"), user, db)
    await save_favorite(outfit.id, FavoriteSaveRequest(session_id="test"), user, db)
    await save_favorite(outfit.id, FavoriteSaveRequest(session_id="test"), user, db)
    events = (await db.scalars(select(ExperimentEvent))).all()
    assert {event.event_type for event in events} == {"presentation_view", "outfit_saved"}
    assert len(events) == 2
    assert all(event.experiment_name == EXPERIMENT_NAME and event.ab_group == group.ab_group for event in events)
    assert all(event.payload["layout"] == initial["layout"] for event in events)
    assert await db.scalar(select(func.count(ABAssignment.id))) == 1
    monkeypatch.setattr(settings, "outfit_results_layout", "collage")
    await outfit_presentation(user, db)
    monkeypatch.setattr(settings, "outfit_results_layout", "ab")
    assert await outfit_presentation(user, db) == initial


@pytest.mark.asyncio
async def test_only_completed_owned_outfits_can_be_saved(db):
    user, _, outfit = await setup_outfit(db, "unfinished@example.org", status="failed")
    with pytest.raises(HTTPException) as error:
        await save_favorite(outfit.id, FavoriteSaveRequest(session_id="test"), user, db)
    assert error.value.status_code == 404
    assert await favorite_ids(user, db) == []


@pytest.mark.asyncio
async def test_treatment_favorite_keeps_fit_and_other_users_cannot_record_views(db, monkeypatch):
    monkeypatch.setattr(settings, "outfit_results_layout", "ab")
    user, generation, outfit = await setup_outfit(db, "treatment@example.org")
    other, _, _ = await setup_outfit(db, "viewer@example.org")
    db.add(ABAssignment(user_id=user.id, experiment_name="size_shift_v1", stratum="all", ab_group="B"))
    await db.commit()
    await save_favorite(outfit.id, FavoriteSaveRequest(session_id="test"), user, db)
    item = json.loads((await list_favorites(user, db)).body)[0]["outfit"]["items"][0]
    assert item["fit"]["fit_signal"] == "true_to_size"
    with pytest.raises(HTTPException) as error:
        await presentation_view(PresentationViewRequest(generation_id=generation.id, session_id="test"), other, db)
    assert error.value.status_code == 404


def test_hash_assignment_is_balanced_and_repeatable():
    ids = [UUID(int=index) for index in range(1000)]
    groups = [choose_group(user) for user in ids]
    assert groups == [choose_group(user) for user in ids]
    assert 400 < groups.count("A") < 600
    assert choose_group(uuid4()) in {"A", "B"}


@pytest.mark.asyncio
async def test_favorite_migration_upgrade_and_downgrade(db):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect

    path = Path(__file__).parents[1] / "alembic/versions/d6c8a9b0e1f2_add_favorite_outfits.py"
    spec = importlib.util.spec_from_file_location("favorite_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    def check(connection):
        FavoriteOutfit.__table__.drop(connection)
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            assert inspect(connection).get_pk_constraint("favorite_outfits")["constrained_columns"] == ["user_id", "outfit_id"]
            assert {fk["referred_table"] for fk in inspect(connection).get_foreign_keys("favorite_outfits")} == {"users", "outfits"}
            migration.downgrade()
            assert "favorite_outfits" not in inspect(connection).get_table_names()

    await (await db.connection()).run_sync(check)
