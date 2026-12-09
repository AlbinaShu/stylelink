import json
from datetime import datetime, timedelta, timezone
from io import BytesIO

import httpx
import pytest
from fastapi import HTTPException
from PIL import Image, ImageDraw
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.v1.outfit_presentation import collage_image, outfit_collage_images
from app.core.config import settings
from app.models.ab_assignment import ABAssignment
from app.models.collage_image import CollageImage, OutfitCollage
from app.models.outfit_item import OutfitItem
from app.services import collage_images
from app.services.ab.outfit_presentation import EXPERIMENT_NAME
from app.services.polza_collage import MODEL, PolzaCollage, collage_cells
from test_outfit_presentation import setup_outfit


SOURCES = [f"https://basket-01.wbbasket.ru/{index}.webp" for index in range(3)]


async def set_photos(db, outfit):
    first = await db.scalar(select(OutfitItem).where(OutfitItem.outfit_id == outfit.id))
    first.image = SOURCES[0]
    first.position = 1
    items = [first]
    for index, category in enumerate(["bottom", "shoes"], start=1):
        item = OutfitItem(outfit_id=outfit.id, name=category, brand="Test", price=500,
                          position=index + 1, category=category, image=SOURCES[index],
                          marketplace="wildberries", url="https://example.org/item")
        db.add(item)
        items.append(item)
    await db.commit()
    return [item.id for item in items]


@pytest.mark.asyncio
async def test_three_items_use_one_paid_collage_and_reuse_it_for_the_same_outfit(db, monkeypatch):
    monkeypatch.setattr(settings, "outfit_results_layout", "ab")
    monkeypatch.setattr(settings, "polza_api_key", SecretStr("test-key"))
    monkeypatch.setattr(collage_images, "AsyncSessionLocal", async_sessionmaker(db.bind, expire_on_commit=False))
    owner, _, first = await setup_outfit(db, "collage@example.org")
    second_owner, _, second = await setup_outfit(db, "second-collage@example.org")
    control, _, other = await setup_outfit(db, "cards@example.org")
    first_items = await set_photos(db, first)
    second_items = await set_photos(db, second)
    await set_photos(db, other)
    db.add_all([ABAssignment(user_id=user.id, experiment_name=EXPERIMENT_NAME, stratum="all", ab_group=group)
                for user, group in [(owner, "A"), (second_owner, "A"), (control, "B")]])
    await db.commit()

    assert not (await outfit_collage_images(other.id, control, db)).pending
    assert not (await db.scalars(select(OutfitCollage))).all()
    with pytest.raises(HTTPException) as error:
        await outfit_collage_images(first.id, second_owner, db)
    assert error.value.status_code == 404
    await db.commit()

    first_pending = await outfit_collage_images(first.id, owner, db)
    assert first_pending.pending and first_pending.image is None and not first_pending.slots
    assert (await outfit_collage_images(second.id, second_owner, db)).pending
    job, = await collage_images.claim_jobs()
    assert await collage_images.claim_jobs() == []

    requests = []
    photo = Image.new("RGB", (400, 500), "white")
    draw = ImageDraw.Draw(photo)
    draw.rectangle((30, 40, 160, 200), fill="#764832")
    draw.rectangle((230, 45, 360, 190), fill="#325d76")
    draw.rectangle((110, 305, 290, 440), fill="#592976")
    output = BytesIO()
    photo.save(output, format="JPEG")

    def handle(request):
        requests.append(request)
        if request.method == "POST":
            data = json.loads(request.content)
            assert data["model"] == MODEL
            assert data["input"]["image_resolution"] == "1K"
            assert data["input"]["images"] == [{"type": "url", "data": url} for url in SOURCES]
            assert data["provider"]["allow_fallbacks"] is False
            return httpx.Response(200, json={"id": "gen_test01", "status": "pending"})
        if request.url.host == "polza.ai":
            assert request.url.path.endswith("/gen_test01")
            return httpx.Response(200, json={"status": "completed", "data": [{"url": "https://s3.polza.ai/test.jpeg"}]})
        assert "Authorization" not in request.headers
        return httpx.Response(200, content=output.getvalue())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        polza = PolzaCollage(client, "test-key")
        await collage_images.advance_job(polza, job)
        await db.execute(update(OutfitCollage).values(run_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        await db.commit()
        job, = await collage_images.claim_jobs()
        assert job.provider_id == "gen_test01"
        await collage_images.advance_job(polza, job)

    first_result = await outfit_collage_images(first.id, owner, db)
    second_result = await outfit_collage_images(second.id, second_owner, db)
    assert first_result.image == second_result.image == job.id
    assert first_result.slots == dict(zip(first_items, collage_cells(3), strict=True))
    assert second_result.slots == dict(zip(second_items, collage_cells(3), strict=True))
    assert not first_result.pending and not second_result.pending
    assert [request.method for request in requests] == ["POST", "GET", "GET"]
    assert await collage_images.claim_jobs() == []
    response = await collage_image(job.id, db)
    assert response.media_type == "image/webp"
    image = Image.open(BytesIO(response.body))
    assert image.size == (880, 1000)
    assert min(image.getpixel((0, 0))) >= 250
    colors = [image.getpixel((round((x1 + x2) * 4.4), (y1 + y2) * 5))
              for x1, y1, x2, y2 in collage_cells(3)]
    assert colors[0][0] > colors[0][2] and colors[1][2] > colors[1][0] and colors[2][2] > colors[2][1]


@pytest.mark.asyncio
async def test_expired_unconfirmed_job_and_previous_version_queue_never_submit(db, monkeypatch):
    monkeypatch.setattr(settings, "outfit_results_layout", "collage")
    monkeypatch.setattr(settings, "polza_api_key", SecretStr("test-key"))
    monkeypatch.setattr(collage_images, "AsyncSessionLocal", async_sessionmaker(db.bind, expire_on_commit=False))
    owner, _, outfit = await setup_outfit(db, "interrupted@example.org")
    await set_photos(db, outfit)
    assert (await outfit_collage_images(outfit.id, owner, db)).pending
    job, = await collage_images.claim_jobs()
    assert job.status == "submitting"
    expired = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.add(CollageImage(cache_key="legacy", source_url=SOURCES[0], category="top", status="queued", run_at=expired))
    await db.execute(update(OutfitCollage).values(run_at=expired))
    await db.commit()
    assert await collage_images.claim_jobs() == []
    result = await outfit_collage_images(outfit.id, owner, db)
    assert not result.pending and result.image is None and not result.slots
