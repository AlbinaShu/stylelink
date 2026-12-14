import asyncio
import json
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID

import httpx
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.collage_image import OutfitCollage
from app.models.outfit_item import OutfitItem
from app.services.polza_collage import (
    CATEGORIES, MAX_REFERENCES, MODEL, RENDER_VERSION, SOURCE_DOMAINS, PolzaCollage,
    collage_cells, image_url, render_collage,
)

logger = logging.getLogger(__name__)
CHECK_INTERVAL = timedelta(seconds=5)
CLAIM_DURATION = timedelta(minutes=2)


async def queue_collage(
    session: AsyncSession, items: Sequence[OutfitItem],
) -> tuple[UUID | None, dict[UUID, tuple[int, int, int, int]], bool]:
    now = datetime.now(timezone.utc)
    references = []
    item_ids = []
    ordered = sorted(items, key=lambda item: (item.position is None, item.position or 0,
                                               item.category or "", item.image or "", str(item.id)))
    for item in ordered:
        url = image_url(item.image, SOURCE_DOMAINS)
        if url is None:
            continue
        category = item.category if item.category in CATEGORIES else ""
        references.append({"url": url, "category": category})
        item_ids.append(item.id)
        if len(references) == MAX_REFERENCES:
            break

    if not references:
        return None, {}, False

    key = sha256(json.dumps([MODEL, RENDER_VERSION, references]).encode()).hexdigest()
    lookup = select(OutfitCollage.id, OutfitCollage.status, OutfitCollage.run_at).where(OutfitCollage.cache_key == key)
    row = (await session.execute(lookup)).one_or_none()
    if row is None:
        previous_keys = [sha256(json.dumps([MODEL, version, references]).encode()).hexdigest()
                         for version in ("1k-outfit-vertical-v3", "1k-outfit-v2")]
        previous = await session.scalar(select(OutfitCollage).where(
            OutfitCollage.cache_key.in_(previous_keys)).order_by(
                (OutfitCollage.cache_key == previous_keys[0]).desc()).limit(1).with_for_update())
        if previous is not None:
            if previous.status == "ready":
                data = await session.scalar(select(OutfitCollage.image).where(OutfitCollage.id == previous.id))
                image = await asyncio.to_thread(render_collage, data,
                    [ref["category"] for ref in references],
                    previous.cache_key == previous_keys[1], previous.cache_key == previous_keys[0])
                # Keep the previous URL immutable for clients which already cached it.
                await session.execute(insert(OutfitCollage).values(cache_key=key, references=references,
                    status="ready", image=image).on_conflict_do_nothing(index_elements=["cache_key"]))
            else:
                previous.cache_key = key
            await session.flush()
            row = (await session.execute(lookup)).one()
    if row is None:
        await session.execute(insert(OutfitCollage).values(
            cache_key=key, references=references, status="queued", run_at=now,
        ).on_conflict_do_nothing(index_elements=["cache_key"]))
        row = (await session.execute(lookup)).one()

    if row.status == "ready":
        return row.id, dict(zip(item_ids, collage_cells([ref["category"] for ref in references]), strict=True)), False
    pending = row.status in {"submitting", "processing"} or (
        row.status == "queued" and row.run_at <= now + timedelta(minutes=1)
    )
    return None, {}, pending


async def claim_jobs() -> list[OutfitCollage]:
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal.begin() as session:
        jobs = (await session.scalars(select(OutfitCollage)
            .where(OutfitCollage.run_at <= now)
            .order_by(OutfitCollage.run_at, OutfitCollage.id)
            .limit(3)
            .with_for_update(skip_locked=True))).all()
        claimed = []
        for job in jobs:
            if job.status == "submitting":
                # The worker may have died after Polza accepted the paid POST.
                job.status, job.run_at = "failed", None
                continue
            if job.status == "queued":
                job.status = "submitting"
            job.run_at = now + CLAIM_DURATION
            claimed.append(job)
    return claimed


async def advance_job(polza: PolzaCollage, job: OutfitCollage) -> None:
    result = {"status": "failed", "run_at": None}
    try:
        async with asyncio.timeout(55):
            if job.status == "submitting":
                media_id = await polza.submit(job.references)
                result.update(status="processing", provider_id=media_id,
                              run_at=datetime.now(timezone.utc) + CHECK_INTERVAL)
            else:
                if job.provider_id is None:
                    raise ValueError("Missing Polza media ID for submitted job")
                report = await polza.status(job.provider_id)
                if report["status"] == "completed":
                    result.update(status="ready", image=await polza.download(report,
                        [ref["category"] for ref in job.references]))
                elif report["status"] in {"pending", "processing"}:
                    result.update(status="processing", run_at=datetime.now(timezone.utc) + CHECK_INTERVAL)
                else:
                    logger.info("Polza collage job ended with status %s", report.get("status"))
    except httpx.HTTPStatusError as error:
        code = error.response.status_code
        logger.info("Polza collage %s returned HTTP %s", job.status, code)
        if job.status == "submitting" and code in {401, 402, 403, 429}:
            # These responses reject the request before a billable generation exists.
            delay = timedelta(seconds=30) if code == 429 else timedelta(minutes=15)
            result.update(status="queued", run_at=datetime.now(timezone.utc) + delay)
        elif job.status == "processing" and (code in {408, 429} or 500 <= code < 600):
            result.update(status="processing", run_at=datetime.now(timezone.utc) + timedelta(seconds=30))
    except (TimeoutError, httpx.TransportError) as error:
        logger.info("Polza collage %s did not respond: %s", job.status, type(error).__name__)
        if job.status == "processing":
            result.update(status="processing", run_at=datetime.now(timezone.utc) + timedelta(seconds=30))
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        logger.info("Invalid Polza collage result: %s", type(error).__name__)

    async with AsyncSessionLocal.begin() as session:
        await session.execute(update(OutfitCollage)
            .where(OutfitCollage.id == job.id, OutfitCollage.run_at == job.run_at)
            .values(**result))


async def collage_worker() -> None:
    key = settings.polza_api_key.get_secret_value().strip()
    async with httpx.AsyncClient(timeout=20, trust_env=True) as http:
        polza = PolzaCollage(http, key)
        while True:
            try:
                jobs = await claim_jobs()
                if jobs:
                    await asyncio.gather(*(advance_job(polza, job) for job in jobs))
            except Exception:
                logger.exception("Collage image worker could not advance its queue")
            await asyncio.sleep(2)
