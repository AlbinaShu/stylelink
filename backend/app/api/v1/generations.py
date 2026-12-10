import httpx
from fastapi import Request, APIRouter, BackgroundTasks, Depends, Query, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import func, or_, select
from uuid import UUID


from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.generation import Generation
from app.models.user import User
from app.models.profile import Profile
from app.schemas.generation import (
    GenerationUsageResponse,
    GenerationRequest,
    GenerationResponse,
    GenerationsPageResponse,
)

from app.models.outfit import Outfit
from app.schemas.outfit import OutfitResponse, OutfitControlResponse
from app.services.generation_pipeline import GenerationPipeline
from app.services.ab.ab_test_service import ABTestService


from app.services.generation_usage_service import get_generation_usage


from app.core.config import settings
from app.services.marketplaces.wb_regions import (
    resolve_pickup_point,
    search_cities,
)
from app.services.marketplaces.providers import ProviderError

router = APIRouter()


@router.get("/detect-city")
async def detect_city(
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    profile = await session.scalar(
        select(Profile).where(
            Profile.user_id == current_user.id
        )
    )

    saved_city = getattr(profile, "city", None)

    if saved_city:
        return {"city": saved_city, "source": "profile"}

    import ipaddress

    try:
        ip = ipaddress.ip_address(request.client.host)

        if not ip.is_global:
            if settings.app_env != "development":
                return {"city": None}
            url = "https://ipwho.is/"
        else:
            url = f"https://ipwho.is/{ip}"

        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(url)
            response.raise_for_status()
            geo = response.json()

        if not geo.get("success"):
            return {"city": None}

        city = geo.get("city")

        if not city:
            return {"city": None}

        token = settings.bhapi_wb_token.get_secret_value()
        await resolve_pickup_point(city, token)

        return {"city": city, "source": "ip"}

    except Exception:
        return {"city": None}


@router.get("/cities", response_model=list[str])
async def get_cities(
    q: str = Query(min_length=2, max_length=150),
    current_user: User = Depends(get_current_user),
):
    try:
        return await search_cities(
            q,
            settings.bhapi_wb_token.get_secret_value(),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Не удалось загрузить города",
        ) from exc


@router.get("/usage", response_model=GenerationUsageResponse)
async def generation_usage(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    return await get_generation_usage(session, current_user.id)


# Генерация образов
@router.post("", response_model=GenerationResponse)
async def create_generation(
    data: GenerationRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    # Serialize account requests until the reservation commits (PostgreSQL).
    await session.execute(
        select(User.id).where(User.id == current_user.id).with_for_update()
    )
    usage = await get_generation_usage(session, current_user.id)
    if usage["exhausted"]:
        raise HTTPException(
            status_code=403,
            detail={"code": "generation_limit_exhausted",
                    "message": "Бесплатные подборы закончились.", **usage},
        )

    profile = await session.scalar(
        select(Profile).where(
            Profile.user_id == current_user.id
        )
    )

    city = (
        data.city.strip()
        if data.city is not None
        else getattr(profile, "city", None)
    )

    pickup_point_id = None

    if city and settings.catalog_provider == "bhapi_wb":
        try:
            pickup_point_id = await resolve_pickup_point(
                city,
                settings.bhapi_wb_token.get_secret_value(),
            )
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail="Город не найден в Wildberries",
            )
        except ProviderError:
            raise HTTPException(
                status_code=503,
                detail="Не удалось определить регион Wildberries",
            )

        if profile is not None:
            profile.city = city
            profile.wb_pickup_point_id = pickup_point_id

    generation = Generation(
        city=city,
        wb_pickup_point_id=pickup_point_id,
        user_id=current_user.id,
        occasion=data.occasion,
        style=data.style,
        season=data.season,
        budget=data.budget,
        gender=data.gender,
        height=data.height,
        weight=data.weight,
        shoe_size=data.shoe_size,
        chest=data.chest,
        waist=data.waist,
        hips=data.hips,
        prompt=data.prompt,
        status="created",
    )

    session.add(generation)
    await session.commit()
    await session.refresh(generation)

    background_tasks.add_task(
        GenerationPipeline().run,
        generation.id,
    )

    return generation


# Получение генераций
@router.get("", response_model=GenerationsPageResponse)
async def get_generations(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    # Keep unsuccessful attempts available so users can reopen the failure reason.
    has_outfits = (
        select(Outfit.id)
        .where(Outfit.generation_id == Generation.id)
        .exists()
    )
    visible_in_history = or_(has_outfits, Generation.status == "failed")

    total_result = await session.execute(
        select(func.count(Generation.id))
        .where(
            Generation.user_id == current_user.id,
            visible_in_history,
        )
    )
    total = total_result.scalar_one()

    offset = (page - 1) * page_size

    result = await session.execute(
        select(Generation)
        .where(
            Generation.user_id == current_user.id,
            visible_in_history,
        )
        .order_by(Generation.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )

    items = result.scalars().all()
    pages = (total + page_size - 1) // page_size

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
    }

# Получение аутфитов генерации
@router.get(
    "/{generation_id}/outfits",
)
async def get_generation_outfits(
    generation_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    # Проверяем, что generation принадлежит текущему пользователю.
    generation_result = await session.execute(
        select(Generation).where(
            Generation.id == generation_id,
            Generation.user_id == current_user.id,
        )
    )

    generation = generation_result.scalar_one_or_none()

    if generation is None:
        raise HTTPException(
            status_code=404,
            detail="Generation not found",
        )

    # Получаем профиль текущего пользователя.
    profile_result = await session.execute(
        select(Profile).where(
            Profile.user_id == current_user.id,
        )
    )

    profile = profile_result.scalar_one_or_none()

    if profile is None:
        raise HTTPException(
            status_code=409,
            detail="Profile is required for A/B assignment",
        )

    # Получаем уже существующую группу или назначаем её один раз.
    assignment = await ABTestService.get_or_assign(
        session=session,
        profile=profile,
    )

    # Если assignment был создан только что, сохраняем его.
    await session.commit()

    result = await session.execute(
        select(Outfit)
        .options(selectinload(Outfit.items))
        .where(Outfit.generation_id == generation_id)
        .order_by(Outfit.created_at.asc())
    )

    outfits = result.scalars().all()

    # Control A:
    # Size Shift существует в БД, но наружу не отдаётся.
    if assignment.ab_group == "A":
        payload = [
            OutfitControlResponse.model_validate(outfit).model_dump(
                mode="json",
            )
            for outfit in outfits
        ]

        return JSONResponse(content=payload)

    # Treatment B:
    # Отдаём recommended_size + fit.
    payload = [
        OutfitResponse.model_validate(outfit).model_dump(
            mode="json",
        )
        for outfit in outfits
    ]

    return JSONResponse(content=payload)

# Получение одной генерации
@router.get(
    "/{generation_id}",
    response_model=GenerationResponse,
)
async def get_generation(
    generation_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        select(Generation).where(
            Generation.id == generation_id,
            Generation.user_id == current_user.id,
        )
    )

    generation = result.scalar_one_or_none()

    if generation is None:
        raise HTTPException(
            status_code=404,
            detail="Generation not found",
        )

    return generation
