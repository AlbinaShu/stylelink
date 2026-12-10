from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.models.collage_image import OutfitCollage
from app.models.generation import Generation
from app.models.outfit import Outfit
from app.models.outfit_item import OutfitItem
from app.models.user import User
from app.schemas.ai import SearchItem, SearchItems
from app.schemas.fashion_clip import FashionClipOutfit, FashionClipOutfitItem, FashionClipResponse
from app.schemas.size_shift import SizeShiftPrediction, SizeShiftResponse
from app.services import generation_pipeline as pipeline
from app.services.ml.size_shift_client import SizeShiftError


@pytest.mark.asyncio
@pytest.mark.parametrize("outfit_count", [1, 3])
@pytest.mark.parametrize("budget", [None, 5000])
@pytest.mark.parametrize("reviews_fail", [False, True])
@pytest.mark.parametrize("fit_fail", [False, True])
async def test_outfits_use_same_catalog_calls_and_fit_failure_preserves_results(
        db, monkeypatch, budget, reviews_fail, fit_fail, outfit_count):
    @asynccontextmanager
    async def session():
        yield db
    monkeypatch.setattr(pipeline, "AsyncSessionLocal", session)
    monkeypatch.setattr(pipeline.settings, "catalog_provider", "bhapi_wb")
    monkeypatch.setattr(pipeline.settings, "outfit_count", outfit_count)
    monkeypatch.setattr(pipeline.settings, "outfit_results_layout", "collage")
    monkeypatch.setattr(pipeline.settings, "polza_api_key", SecretStr("test-key"))
    user = User(email="pipeline@example.org", password_hash="test")
    db.add(user)
    await db.flush()
    generation = Generation(user_id=user.id, status="created", budget=budget)
    db.add(generation)
    await db.commit()
    planner = SimpleNamespace(generate_search_items=lambda _: SearchItems(items=[
        SearchItem(item_type="top", category="top", search_query="test top")]))
    monkeypatch.setattr(pipeline, "GigaChatService", lambda: planner)
    cards = [
        {"marketplace": "wildberries", "external_id": sku, "name": f"Футболка {sku}",
         "category": "top", "price": 1500, "image_url": "https://img.wbbasket.ru/a.jpg",
         "product_url": f"https://www.wildberries.ru/catalog/{sku}/detail.aspx",
         "sizes": [{"name": "M", "availability_status": "in_stock",
                    "availability": 5, "price_info": {"pre_sale_price": 1500}}],
         "raw_data": {"pickup_point_id": 123}} for sku in range(101, 111)
    ]
    from app.services.marketplaces.providers import CallBudget
    catalog = SimpleNamespace(
        transport=SimpleNamespace(budget=CallBudget(60)), pickup_point_id=123,
        search_ids=AsyncMock(return_value=list(range(101, 111))),
        get_product=AsyncMock(side_effect=lambda sku, category: cards[sku - 101]))
    reviews = SimpleNamespace(get_reviews=AsyncMock(return_value={
        "model_id": "101", "reviews": [{"text": "Маломерит", "size": "M"}]}))
    providers = SimpleNamespace(catalog=catalog, reviews=reviews)
    if reviews_fail:
        reviews.get_reviews.side_effect = RuntimeError("test outage")
    async def outfits(request):
        assert request.outfit_count == outfit_count
        assert request.required_categories == ["top"]
        # Return extra outfits; only the requested number may trigger reviews.
        return FashionClipResponse(generation_id=request.generation_id, outfits=[
            FashionClipOutfit(rank=i + 1, items=[FashionClipOutfitItem(
                product_id=p.product_id, position=1, category="top")])
            for i, p in enumerate(request.products[:5])])
    monkeypatch.setattr(pipeline, "FashionClipClient", lambda: SimpleNamespace(create_outfits=outfits))
    async def predict(request):
        assert await db.scalar(select(OutfitCollage.status)) == "queued"
        if fit_fail:
            raise SizeShiftError("test outage")
        return SizeShiftResponse(generation_id=request.generation_id, predictions=[
            SizeShiftPrediction(product_id=p.product_id,
                status="insufficient_evidence" if reviews_fail else "predicted",
                fit_signal=None if reviews_fail else "runs_small",
                confidence=None if reviews_fail else 0.9, num_reviews=len(p.reviews))
            for p in request.products])
    fit = AsyncMock(side_effect=predict)
    monkeypatch.setattr(pipeline, "SizeShiftClient", lambda: SimpleNamespace(predict=fit))
    await pipeline.GenerationPipeline()._run(generation.id, providers)
    assert generation.status == "completed"
    assert len((await db.scalars(select(Outfit))).all()) == outfit_count
    saved_items = (await db.scalars(select(OutfitItem))).all()
    assert len(saved_items) == outfit_count
    saved = saved_items[0]
    assert saved.fit_status == ("insufficient_evidence" if fit_fail or reviews_fail else "predicted")
    assert reviews.get_reviews.await_count == outfit_count
    request = fit.await_args.args[0]
    assert len(request.products) == outfit_count
    if reviews_fail:
        assert request.products[0].reviews == []
    else:
        assert request.products[0].reviews[0].text == "Маломерит"
    assert {item.product_id for item in saved_items} == {p.product_id for p in request.products}
    # Completed generations must never repeat paid calls.
    await pipeline.GenerationPipeline()._run(generation.id, providers)
    assert catalog.search_ids.await_count == 1
    assert catalog.get_product.await_count == 10
    assert reviews.get_reviews.await_count == outfit_count
