from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Gender = Literal["female", "male"]
Shape = Literal["pear", "hourglass", "inverted_triangle", "rectangle", "oval", "trapezoid"]


class BodyAdviceRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    gender: Gender
    height: float = Field(ge=120, le=230)
    chest: float = Field(ge=50, le=200)
    waist: float = Field(ge=40, le=220)
    hips: float = Field(ge=50, le=220)
    shoe_size: float | None = Field(default=None, ge=25, le=55)
    foot_length: float | None = Field(default=None, ge=15, le=36)
    shape: Shape | None = None
    seen: list[str] = Field(default_factory=list, max_length=60)


class AdviceSection(BaseModel):
    id: str
    title: str
    text: str


class BodyShapeOption(BaseModel):
    id: Shape
    name: str
    image: str


class BodyAdviceResponse(BaseModel):
    shape: BodyShapeOption
    suggested_shape: Shape
    explanation: str
    sections: list[AdviceSection]
    options: list[BodyShapeOption]
    cycle_reset: bool
