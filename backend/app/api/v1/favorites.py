from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.ab_assignment import ABAssignment
from app.models.favorite_outfit import FavoriteOutfit
from app.models.generation import Generation
from app.models.outfit import Outfit
from app.models.user import User
from app.schemas.outfit import OutfitControlResponse, OutfitResponse
from app.services.ab.ab_test_service import ABTestService
from app.services.ab.outfit_presentation import lock_user, record_presentation_event

router = APIRouter()


class FavoriteSaveRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=255)


@router.get("/ids", response_model=list[UUID])
async def favorite_ids(current_user: User = Depends(get_current_user),
                       session: AsyncSession = Depends(get_db)):
    result = await session.scalars(select(FavoriteOutfit.outfit_id).where(
        FavoriteOutfit.user_id == current_user.id))
    return list(result.all())


@router.get("")
async def list_favorites(current_user: User = Depends(get_current_user),
                         session: AsyncSession = Depends(get_db)):
    # Preserve the already assigned size-recommendation experiment. Do not expose
    # fit predictions to its control group through this second endpoint.
    size_assignment = await session.scalar(select(ABAssignment).where(
        ABAssignment.user_id == current_user.id,
        ABAssignment.experiment_name == ABTestService.EXPERIMENT_NAME,
    ))
    response_model = OutfitResponse if size_assignment and size_assignment.ab_group == "B" else OutfitControlResponse
    rows = (await session.execute(select(FavoriteOutfit, Outfit, Generation)
        .join(Outfit, Outfit.id == FavoriteOutfit.outfit_id)
        .join(Generation, Generation.id == Outfit.generation_id)
        .options(selectinload(Outfit.items))
        .where(FavoriteOutfit.user_id == current_user.id, Generation.user_id == current_user.id)
        .order_by(FavoriteOutfit.created_at.desc(), Outfit.id))).all()
    return JSONResponse(content=[{
        "outfit": response_model.model_validate(outfit).model_dump(mode="json"),
        "generation_id": str(generation.id),
        "shoe_size": generation.shoe_size,
        "saved_at": favorite.created_at.isoformat(),
    } for favorite, outfit, generation in rows])


@router.put("/{outfit_id}", status_code=204)
async def save_favorite(outfit_id: UUID, data: FavoriteSaveRequest,
                        current_user: User = Depends(get_current_user),
                        session: AsyncSession = Depends(get_db)):
    await lock_user(session, current_user.id)
    generation_id = await session.scalar(select(Outfit.generation_id)
        .join(Generation, Generation.id == Outfit.generation_id)
        .where(Outfit.id == outfit_id, Generation.user_id == current_user.id,
               Generation.status == "completed"))
    if generation_id is None:
        raise HTTPException(status_code=404, detail="Outfit not found")
    existing = await session.get(FavoriteOutfit, (current_user.id, outfit_id))
    if existing is None:
        session.add(FavoriteOutfit(user_id=current_user.id, outfit_id=outfit_id))
        await record_presentation_event(session, current_user.id, "outfit_saved",
                                        data.session_id, generation_id, outfit_id)
    await session.commit()
    return Response(status_code=204)


@router.delete("/{outfit_id}", status_code=204)
async def remove_favorite(outfit_id: UUID, current_user: User = Depends(get_current_user),
                          session: AsyncSession = Depends(get_db)):
    await lock_user(session, current_user.id)
    await session.execute(delete(FavoriteOutfit).where(
        FavoriteOutfit.user_id == current_user.id, FavoriteOutfit.outfit_id == outfit_id))
    await session.commit()
    return Response(status_code=204)
