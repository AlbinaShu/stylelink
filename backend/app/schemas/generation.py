from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field
from app.services.generation_failures import describe_failure


class GenerationUsageResponse(BaseModel):
    used: int
    limit: int
    remaining: int
    exhausted: bool


class GenerationRequest(BaseModel):
    city: str | None = Field(default=None, max_length=150)
    occasion: str | None = None
    style: str | None = None
    season: str | None = None
    budget: float | None = None

    gender: str | None = None
    height: float | None = None
    weight: float | None = None
    shoe_size: float | None = None
    chest: float | None = None
    waist: float | None = None
    hips: float | None = None

    prompt: str | None = Field(default=None, max_length=500)


class GenerationResponse(BaseModel):
    city: str | None = None
    id: UUID
    user_id: UUID

    occasion: str | None = None
    style: str | None = None
    season: str | None = None
    budget: float | None = None

    gender: str | None = None
    height: float | None = None
    weight: float | None = None
    shoe_size: float | None = None
    chest: float | None = None
    waist: float | None = None
    hips: float | None = None

    prompt: str | None = None
    status: str
    error_code: str | None = Field(default=None, exclude=True)
    error_details: dict | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def failure(self) -> dict | None:
        return describe_failure(self.error_code, self.error_details) if self.status == "failed" else None

    model_config = ConfigDict(from_attributes=True)

class GenerationsPageResponse(BaseModel):
    items: list[GenerationResponse]
    total: int
    page: int
    page_size: int
    pages: int
