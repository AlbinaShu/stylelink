from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, LargeBinary, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class CollageImage(Base):
    __tablename__ = "collage_images"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    cache_key: Mapped[str] = mapped_column(String(64), unique=True)
    source_url: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(16))
    run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    provider_id: Mapped[str | None] = mapped_column(String(128))
    image: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class OutfitCollage(Base):
    __tablename__ = "outfit_collages"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    cache_key: Mapped[str] = mapped_column(String(64), unique=True)
    references: Mapped[list[dict[str, str]]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))
    run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    provider_id: Mapped[str | None] = mapped_column(String(128))
    image: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
