"""Independent experiment for how an outfit is presented, not its contents."""
from datetime import datetime, timezone
from hashlib import sha256
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ab_assignment import ABAssignment
from app.models.experiment_event import ExperimentEvent
from app.models.user import User

Layout = Literal["collage", "cards"]
EXPERIMENT_NAME = "outfit_presentation_v1"


def choose_group(user_id: UUID) -> str:
    # Deterministic 50/50 allocation, independent of size_shift_v1.
    value = sha256(f"{EXPERIMENT_NAME}:{user_id}".encode()).digest()[0]
    return "A" if value < 128 else "B"


async def lock_user(session: AsyncSession, user_id: UUID) -> None:
    # Serialize same-account favorites and assignment creation across requests.
    await session.execute(select(User.id).where(User.id == user_id).with_for_update())


async def get_assignment(session: AsyncSession, user_id: UUID) -> ABAssignment:
    await lock_user(session, user_id)
    assignment = await session.scalar(select(ABAssignment).where(
        ABAssignment.user_id == user_id,
        ABAssignment.experiment_name == EXPERIMENT_NAME,
    ))
    if assignment is None:
        assignment = ABAssignment(user_id=user_id, experiment_name=EXPERIMENT_NAME,
                                  stratum="all", ab_group=choose_group(user_id))
        session.add(assignment)
        await session.flush()
    return assignment


async def get_layout(session: AsyncSession, user_id: UUID) -> Layout:
    if settings.outfit_results_layout != "ab":
        return settings.outfit_results_layout
    assignment = await get_assignment(session, user_id)
    return "collage" if assignment.ab_group == "A" else "cards"


async def record_presentation_event(
    session: AsyncSession, user_id: UUID, event_type: str,
    session_id: str, generation_id: UUID, outfit_id: UUID | None = None,
) -> None:
    if settings.outfit_results_layout != "ab":
        return
    assignment = await get_assignment(session, user_id)
    payload = {"generation_id": str(generation_id),
               "layout": "collage" if assignment.ab_group == "A" else "cards"}
    if outfit_id is not None:
        payload["outfit_id"] = str(outfit_id)
    session.add(ExperimentEvent(
        user_id=user_id, experiment_name=EXPERIMENT_NAME, stratum=assignment.stratum,
        ab_group=assignment.ab_group, event_type=event_type, session_id=session_id,
        event_timestamp=datetime.now(timezone.utc), payload=payload,
    ))
