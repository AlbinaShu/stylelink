import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, Float, String, ForeignKey, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.user import User


class Profile(Base):
    __tablename__ = "profiles"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )

    city: Mapped[str | None] = mapped_column(
        String(150), nullable=True
    )

    wb_pickup_point_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )

    gender: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
    )

    height: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    weight: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    # Размер обуви пользователя (EU).
    # Храним в профиле, чтобы параметр был доступен generation pipeline / ML.
    shoe_size: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    chest: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    waist: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    hips: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    user: Mapped["User"] = relationship(
        back_populates="profile",
    )