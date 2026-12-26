"""Palette data, structured plans and catalogue colour verification."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from app.schemas.ai import SearchItem
from app.services.office.context import TYPE_ROLES, types_in


DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "office"
ENDINGS = r"(?:ый|ая|ое|ые|ого|ому|ым|ом|ой|ую|ых|ыми|ий|яя|ее|ие|его|ему|им|их|ими|юю|ей|ем)"
MARKET_ALIASES = {
    "бордо": "бордовый", "white": "белый", "black": "чёрный", "gray": "серый",
    "grey": "серый", "red": "красный", "blue": "синий", "green": "зелёный",
    "brown": "коричневый", "beige": "бежевый", "pink": "розовый", "navy": "тёмно-синий",
    "yellow": "жёлтый", "orange": "оранжевый", "purple": "фиолетовый",
}
PARENT_SHADE = {
    "оливковый": "зелёный", "графитовый": "серый", "светло-серый": "серый",
    "светлый бежевый": "бежевый", "шоколадный": "коричневый", "кремовый": "белый",
    "молочный": "белый", "кобальтовый": "синий", "небесно-голубой": "голубой",
    "пудрово-розовый": "розовый", "сливочно-жёлтый": "жёлтый", "винный": "красный",
    "бордовый": "красный", "тёмно-синий": "синий",
}


def normalize(value: str) -> str:
    return " ".join(value.casefold().replace("ё", "е").translate(str.maketrans("‐‑–—", "----")).split())


class PaletteColor(BaseModel):
    name: str = Field(min_length=1)
    example_role: str = Field(min_length=1)


class PaletteFormula(BaseModel):
    id: str = Field(min_length=1)
    colors: list[PaletteColor] = Field(min_length=2)


class PaletteLibrary(BaseModel):
    version: str = Field(min_length=1)
    palettes: list[PaletteFormula] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_names(self):
        if len({formula.id for formula in self.palettes}) != len(self.palettes):
            raise ValueError("Palette formula IDs must be unique")
        if len({normalize(color) for color in self.colors}) != len(self.colors):
            raise ValueError("Use one spelling for each colour")
        if any(not normalize(color) for color in self.colors):
            raise ValueError("Palette colours must have a name")
        return self

    @property
    def colors(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(color.name for formula in self.palettes for color in formula.colors))


@lru_cache(maxsize=1)
def load_palette() -> PaletteLibrary:
    return PaletteLibrary.model_validate_json((DATA_DIR / "color_palettes_v1.json").read_bytes())


class PalettePosition(SearchItem):
    model_config = ConfigDict(extra="forbid")
    color: str


class PalettePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=80)
    positions: list[PalettePosition] = Field(min_length=2, max_length=6)

    @property
    def role_colors(self) -> dict[str, str]:
        return {position.category: position.color for position in self.positions}


class PalettePlans(BaseModel):
    model_config = ConfigDict(extra="forbid")
    concepts: list[PalettePlan] = Field(min_length=1, max_length=5)


@lru_cache(maxsize=16)
def response_schema(colors: tuple[str, ...], count: int) -> type[PalettePlans]:
    restricted_position = create_model("OutfitPalettePosition", __base__=PalettePosition,
                                       color=(Literal[colors], Field(description="Один оттенок из библиотеки")))
    restricted_plan = create_model("OutfitPalettePlan", __base__=PalettePlan,
                                   positions=(list[restricted_position], Field(min_length=2, max_length=6)))
    return create_model("OutfitPalettePlans", __base__=PalettePlans,
                        concepts=(list[restricted_plan], Field(min_length=count, max_length=count)))


@lru_cache(maxsize=128)
def color_pattern(name: str) -> re.Pattern:
    name = normalize(name)
    if name == "светлый бежевый":
        text = rf"(?:светл{ENDINGS}\s+|светло[-\s])бежев{ENDINGS}"
    elif name == "тауп":
        text = rf"(?:таупов{ENDINGS}|тауп)"
    elif name.endswith(("ый", "ий", "ой")):
        text = re.escape(name[:-2]) + ENDINGS
    else:
        text = re.escape(name)
    return re.compile(r"(?<![\w-])" + text + r"(?!\w)")


def names_in(text: str, colors: tuple[str, ...], *, catalogue: bool = False) -> set[str]:
    search = normalize(text)
    aliases = MARKET_ALIASES if catalogue else {}
    found = set()
    for color in sorted({*colors, *aliases, "тёмно-синий"}, key=lambda name: (-len(name), name)):
        search, count = color_pattern(color).subn(" ", search)
        if count:
            found.add(normalize(aliases.get(color, color)))
    return found


def valid_plan(plan: PalettePlan, colors: tuple[str, ...], maximum_positions: int) -> bool:
    roles = set(plan.role_colors)
    core = roles - {"outerwear", "accessory"}
    if len(plan.positions) != len(roles) or len(roles) > maximum_positions:
        return False
    if core not in ({"dress", "shoes"}, {"top", "bottom", "shoes"}):
        return False
    for position in plan.positions:
        if (position.color not in colors or not position.item_type.strip() or len(position.item_type) > 100
                or names_in(position.search_query, colors) != {normalize(position.color)}):
            return False
        for field in (position.item_type, position.search_query):
            if position.category in {"bottom", "outerwear"} and re.search(
                    r"\bкостюм(?:а|у|ом|е|ы|ов|ам|ами|ах)?\b", field.casefold()):
                return False
            garment_types = set(types_in(field))
            if position.category == "outerwear" and garment_types == {"shirt"}:
                continue
            if any(TYPE_ROLES[typ] != position.category for typ in garment_types):
                return False
    return True


def _color_values(value) -> list[str]:
    if isinstance(value, str) and value.strip():
        return [value]
    if isinstance(value, list):
        return [color for entry in value for color in _color_values(entry)]
    if isinstance(value, dict):
        return _color_values(value.get("name") or value.get("value"))
    return []


def catalogue_color_values(product) -> list[str]:
    raw = getattr(product, "raw_data", None) or {}
    facts = [fact.get("value") for fact in raw.get("office_facts", [])
             if fact.get("field") == "color" and fact.get("state") == "VERIFIED"
             and str(fact.get("sku")) == str(product.external_id)]
    if facts:
        return _color_values(facts)
    values = _color_values(getattr(product, "colors", None))
    if values:
        return values
    card = raw.get("card") or {}
    values = _color_values(card.get("colors") or card.get("color") or card.get("color_name"))
    if values:
        return values
    for key in ("characteristics", "attributes", "options"):
        attributes = card.get(key)
        if isinstance(attributes, dict):
            values.extend(_color_values(attributes.get("Цвет") or attributes.get("Цвет товара")))
        elif isinstance(attributes, list):
            values.extend(_color_values([a.get("value") for a in attributes if isinstance(a, dict)
                                         and str(a.get("name", "")).casefold() in {"цвет", "цвет товара", "color"}]))
    return values


def color_decision(product, expected: str, colors: tuple[str, ...]) -> tuple[str, list[str]]:
    values = catalogue_color_values(product)
    actual = set().union(*(names_in(value, colors, catalogue=True) for value in values))
    if not actual:
        return "UNKNOWN", values
    wanted = normalize(expected)
    parent = PARENT_SHADE.get(expected)
    compatible = {wanted, normalize(parent)} if parent else {wanted}
    return ("MATCH" if wanted in actual and actual <= compatible else "MISMATCH"), values
