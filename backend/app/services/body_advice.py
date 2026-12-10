import json
from pathlib import Path
from secrets import choice

from app.schemas.body_advice import (
    AdviceSection, BodyAdviceRequest, BodyAdviceResponse, BodyShapeOption,
)

CATALOG = json.loads((Path(__file__).parents[1] / "data/body-advice.json").read_text(encoding="utf-8"))
SECTION_TITLES = {"cuts": "Фасоны и посадка", "fabrics": "Ткани и фактуры", "prints": "Принты и детали"}


def determine_shape(data: BodyAdviceRequest) -> str:
    chest, waist, hips = data.chest, data.waist, data.hips
    if waist >= max(chest, hips) * 0.94:
        return "oval"
    if hips >= chest * 1.06:
        return "pear"
    if chest >= hips * 1.06:
        if data.gender == "male" and chest < hips * 1.14:
            return "trapezoid"
        return "inverted_triangle"
    if waist <= min(chest, hips) * 0.76:
        return "hourglass"
    return "rectangle"


def body_advice(data: BodyAdviceRequest) -> BodyAdviceResponse:
    catalog = CATALOG[data.gender]
    suggested = determine_shape(data)
    selected = data.shape or suggested
    if selected not in catalog:
        raise ValueError("Shape is not available for the selected gender")
    options = [BodyShapeOption(id=key, name=value["name"],
        image=value.get("image", f"/images/body-shapes/{data.gender}-{key}.svg")) for key, value in catalog.items()]
    sections = []
    cycle_reset = False
    for section, title in SECTION_TITLES.items():
        choices = [AdviceSection(id=f"{data.gender}-{selected}-{section}-{index}", title=title, text=text)
                   for index, text in enumerate(catalog[selected][section])]
        available = [item for item in choices if item.id not in data.seen]
        if not available:
            # Start a new rotation while avoiding the most recently displayed option.
            last_seen = next((value for value in reversed(data.seen) if value in {item.id for item in choices}), None)
            available = [item for item in choices if item.id != last_seen]
            cycle_reset = True
        sections.append(choice(available))
    return BodyAdviceResponse(
        shape=next(option for option in options if option.id == selected),
        suggested_shape=suggested, explanation=catalog[selected]["description"],
        sections=sections, options=options, cycle_reset=cycle_reset,
    )
