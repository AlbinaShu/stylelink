from uuid import UUID
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.ab_assignment import ABAssignment
from app.models.favorite_outfit import FavoriteOutfit
from app.models.generation import Generation
from app.models.outfit import Outfit
from app.models.outfit_item import OutfitItem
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


async def outfit_response_model(session: AsyncSession, user_id: UUID):
    # Preserve the already assigned size-recommendation experiment. Do not expose
    # fit predictions to its control group through this second endpoint.
    size_assignment = await session.scalar(select(ABAssignment).where(
        ABAssignment.user_id == user_id,
        ABAssignment.experiment_name == ABTestService.EXPERIMENT_NAME,
    ))
    return OutfitResponse if size_assignment and size_assignment.ab_group == "B" else OutfitControlResponse


def favorite_payload(favorite, outfit, generation, response_model):
    return {
        "outfit": response_model.model_validate(outfit).model_dump(mode="json"),
        "generation_id": str(generation.id),
        "shoe_size": generation.shoe_size,
        "saved_at": favorite.created_at.isoformat() if favorite else None,
        "is_saved": favorite is not None,
        "generation": {
            "prompt": generation.prompt, "city": generation.city,
            "season": generation.season, "created_at": generation.created_at.isoformat(),
        },
    }


def favorites_query(user_id: UUID):
    return (select(FavoriteOutfit, Outfit, Generation)
        .join(Outfit, Outfit.id == FavoriteOutfit.outfit_id)
        .join(Generation, Generation.id == Outfit.generation_id)
        .options(selectinload(Outfit.items))
        .where(FavoriteOutfit.user_id == user_id, Generation.user_id == user_id))


@router.get("")
async def list_favorites(current_user: User = Depends(get_current_user),
                         session: AsyncSession = Depends(get_db)):
    response_model = await outfit_response_model(session, current_user.id)
    rows = (await session.execute(favorites_query(current_user.id)
        .order_by(FavoriteOutfit.created_at.desc(), Outfit.id))).all()
    return JSONResponse(content=[favorite_payload(*row, response_model) for row in rows])


@router.get("/page")
async def favorites_page(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=48),
    q: str = Query(default="", max_length=150),
    sort: Literal["newest", "oldest", "price_asc", "price_desc"] = "newest",
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    query = favorites_query(current_user.id)
    total_all = await session.scalar(select(func.count()).select_from(query.subquery()))
    if q.strip():
        # contains(autoescape=True) treats user-entered % and _ as literal text.
        text = q.strip().lower()
        def match(column):
            # C-locale PostgreSQL databases do not lowercase Cyrillic with lower().
            normalized = func.translate(func.lower(column),
                "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ", "абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
            return normalized.contains(text, autoescape=True)
        query = query.where(or_(match(Outfit.title), match(Outfit.occasion), match(Outfit.style),
            select(OutfitItem.id).where(OutfitItem.outfit_id == Outfit.id,
                or_(match(OutfitItem.name), match(OutfitItem.brand))).exists()))
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    order = {"newest": FavoriteOutfit.created_at.desc(), "oldest": FavoriteOutfit.created_at.asc(),
             "price_asc": Outfit.total_price.asc(), "price_desc": Outfit.total_price.desc()}[sort]
    rows = (await session.execute(query.order_by(order, Outfit.id)
        .offset((page - 1) * page_size).limit(page_size))).all()
    response_model = await outfit_response_model(session, current_user.id)
    return JSONResponse(content={
        "items": [favorite_payload(*row, response_model) for row in rows],
        "total": total, "total_all": total_all, "page": page, "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    })


@router.get("/{outfit_id}")
async def favorite_detail(outfit_id: UUID, current_user: User = Depends(get_current_user),
                          session: AsyncSession = Depends(get_db)):
    # Keep an already-open outfit usable after removal, including reload and undo.
    # Only its owner can view it, whether or not it is currently saved.
    row = (await session.execute(select(FavoriteOutfit, Outfit, Generation)
        .select_from(Outfit).join(Generation, Generation.id == Outfit.generation_id)
        .outerjoin(FavoriteOutfit, and_(FavoriteOutfit.outfit_id == Outfit.id,
                                       FavoriteOutfit.user_id == current_user.id))
        .options(selectinload(Outfit.items))
        .where(Outfit.id == outfit_id, Generation.user_id == current_user.id,
               Generation.status == "completed"))).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Outfit not found")
    return JSONResponse(content=favorite_payload(*row, await outfit_response_model(session, current_user.id)))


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
