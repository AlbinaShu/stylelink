from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.models.collage_image import CollageImage, OutfitCollage
from app.models.generation import Generation
from app.models.outfit import Outfit
from app.models.user import User
from app.services.ab.outfit_presentation import get_layout, record_presentation_event
from app.services.collage_images import queue_collage

router = APIRouter()


class PresentationViewRequest(BaseModel):
    generation_id: UUID
    session_id: str = Field(min_length=1, max_length=255)


class CollageResponse(BaseModel):
    image: UUID | None = None
    slots: dict[UUID, tuple[int, int, int, int]] = Field(default_factory=dict)
    pending: bool = False


@router.get("")
async def outfit_presentation(current_user: User = Depends(get_current_user),
                              session: AsyncSession = Depends(get_db)):
    layout = await get_layout(session, current_user.id)
    await session.commit()
    return {"layout": layout, "experiment": settings.outfit_results_layout == "ab"}


@router.post("/{outfit_id}/images", response_model=CollageResponse)
async def outfit_collage_images(outfit_id: UUID, current_user: User = Depends(get_current_user),
                                session: AsyncSession = Depends(get_db)):
    if not settings.polza_api_key.get_secret_value().strip() or await get_layout(session, current_user.id) != "collage":
        return CollageResponse()

    outfit = await session.scalar(select(Outfit)
        .join(Generation, Generation.id == Outfit.generation_id)
        .options(selectinload(Outfit.items))
        .where(Outfit.id == outfit_id, Generation.user_id == current_user.id, Generation.status == "completed"))
    if outfit is None:
        raise HTTPException(status_code=404, detail="Outfit not found")
    image, slots, pending = await queue_collage(session, outfit.items)
    await session.commit()
    return CollageResponse(image=image, slots=slots, pending=pending)


@router.get("/images/{image_id}")
async def collage_image(image_id: UUID, session: AsyncSession = Depends(get_db)):
    # Opaque IDs serve edited public catalog photos without exposing account or outfit data.
    image = await session.scalar(select(OutfitCollage.image).where(
        OutfitCollage.id == image_id, OutfitCollage.status == "ready"))
    if image is None:
        image = await session.scalar(select(CollageImage.image).where(
            CollageImage.id == image_id, CollageImage.status == "ready"))
    if image is None:
        raise HTTPException(status_code=404, detail="Collage image not found")
    return Response(content=image, media_type="image/webp", headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/view", status_code=204)
async def presentation_view(data: PresentationViewRequest,
                            current_user: User = Depends(get_current_user),
                            session: AsyncSession = Depends(get_db)):
    generation_id = await session.scalar(select(Generation.id).where(
        Generation.id == data.generation_id, Generation.user_id == current_user.id,
        Generation.status == "completed"))
    if generation_id is None:
        raise HTTPException(status_code=404, detail="Generation not found")
    await record_presentation_event(session, current_user.id, "presentation_view", data.session_id, generation_id)
    await session.commit()
    return Response(status_code=204)
