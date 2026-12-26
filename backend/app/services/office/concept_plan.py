"""Structured concept-planning DTO, color evidence and bounded retrieval plans."""
from dataclasses import dataclass, replace
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from app.schemas.ai import SearchItem, SearchItems
from app.services.office.contracts import digest
from app.services.office.plan import validate_plan


# Canonical hues, including conservative shade families and explicitly broad groups.
COLOR_PATTERNS = {
    'white': r'бел\w*|white', 'cream': r'кремов\w*|молочн\w*|айвори|ivory|cream',
    'beige': r'беж\w*|песочн\w*|beige|sand', 'brown': r'коричнев\w*|шоколад\w*|brown',
    'black': r'ч[её]рн\w*|black', 'grey': r'сер\w*|графит\w*|gray|grey',
    'blue': r'син\w*|blue', 'light_blue': r'голуб\w*|небесн\w*|light blue',
    'navy': r'т[её]мно[- ]син\w*|navy', 'red': r'красн\w*|ал\w*|red',
    'burgundy': r'бордов\w*|винн\w*|burgundy', 'pink': r'розов\w*|pink',
    'orange': r'оранжев\w*|терракот\w*|orange', 'yellow': r'ж[её]лт\w*|горчичн\w*|yellow',
    'green': r'зел[её]н\w*|green', 'olive': r'оливков\w*|хаки|olive|khaki',
    'purple': r'фиолетов\w*|сиренев\w*|лавандов\w*|purple',
}
COLOR_GROUPS = {
    'светлые нейтральные': {'white', 'cream', 'beige', 'grey'},
    'нейтральные': {'white', 'cream', 'beige', 'brown', 'black', 'grey'},
    'синие оттенки': {'blue', 'light_blue', 'navy'},
    'коричневые оттенки': {'beige', 'brown'},
    'красные оттенки': {'red', 'burgundy', 'pink'},
    'зелёные оттенки': {'green', 'olive'},
    'зеленые оттенки': {'green', 'olive'},
}
_RELATED = [set(v) for v in COLOR_GROUPS.values()]


def color_tokens(value: str) -> set[str]:
    text = value.casefold().strip()
    if text in COLOR_GROUPS:
        return set(COLOR_GROUPS[text])
    # More specific shade before broad blue, so dark blue means navy.
    result = set()
    text, count = re.subn(r'\b(?:' + COLOR_PATTERNS['navy'] + r')\b', ' ', text)
    if count:
        result.add('navy')
    for name, pattern in COLOR_PATTERNS.items():
        if name != 'navy' and re.search(r'\b(?:' + pattern + r')\b', text):
            result.add(name)
    return result


def expected_colors(values):
    return set().union(*(color_tokens(v) for v in values)) if values else set()


def color_status(actual, expected):
    wanted = expected_colors(expected)
    if not wanted or not actual:
        return 'UNKNOWN'
    actual_tokens = color_tokens(actual)
    if not actual_tokens:
        return 'UNKNOWN'
    return 'MATCH' if actual_tokens <= wanted else 'MISMATCH'


class ConceptQuery(SearchItem):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_colors: list[str] = Field(min_length=1, max_length=5)
    fit: str = ''


class ConceptPosition(ConceptQuery):
    color_origin: Literal['user_required', 'recommended']
    required: bool = True
    fallbacks: list[ConceptQuery] = Field(default_factory=list, max_length=2)


class OutfitConcept(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    concept_id: str = Field(min_length=1, max_length=32, pattern=r'^[A-Za-z0-9_-]+$')
    idea: str = Field(min_length=1, max_length=500)
    palette: list[str] = Field(min_length=1, max_length=8)
    technique_ids: list[str] = Field(max_length=8)
    composition: str = Field(min_length=1, max_length=700)
    positions: list[ConceptPosition] = Field(min_length=2, max_length=6)


class OutfitConcepts(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    concepts: list[OutfitConcept] = Field(min_length=3, max_length=3)

    @model_validator(mode='after')
    def unique_ids(self):
        if len({c.concept_id for c in self.concepts}) != 3:
            raise ValueError('Concept IDs must be unique')
        return self


@dataclass(frozen=True)
class SearchSpec:
    item: SearchItem
    colors: tuple[str, ...]
    origin: str
    required: bool
    fallback: bool
    reason: str
    correction: dict | None = None


def search_spec(query, position, fallback=False):
    wanted = expected_colors(query.expected_colors)
    actual = color_tokens(query.search_query)
    if not wanted:
        raise ValueError('Unrecognized expected color')
    if actual and not actual <= wanted:
        raise ValueError('Search phrase contradicts expected color')
    text = query.search_query
    if not actual:
        text = f'{text} {query.expected_colors[0]}'
    if fallback:
        primary = expected_colors(position.expected_colors)
        if position.color_origin == 'user_required' and not wanted <= primary:
            raise ValueError('Fallback changes required color')
        if not (wanted <= primary or any(wanted | primary <= group for group in _RELATED)):
            raise ValueError('Fallback unrelated to original color')
    return SearchSpec(SearchItem(item_type=query.item_type, category=query.category, search_query=text),
                      tuple(query.expected_colors), position.color_origin, position.required, fallback,
                      'planned_color_or_type_relaxation' if fallback else 'primary',
                      None if text == query.search_query else {'original': query.search_query, 'effective': text, 'reason': 'add_expected_color'})


def plan_options(runtime, settings):
    return dict(diagnostic_constraint_transfer=runtime.diagnostic_constraint_transfer,
                clean_service_tokens=runtime.clean_service_tokens, open_query_types=runtime.open_query_types,
                optional_cotton_fraction=runtime.optional_cotton_fraction, localize_season=runtime.localize_season,
                localize_style=runtime.localize_style, season_relevance_enabled=settings.yandex_season_relevance_enabled,
                iteration3_enabled=runtime.iteration3_enabled, standalone_shirt_blouse_enabled=runtime.standalone_shirt_blouse_enabled)


def validate_concept(concept, runtime, settings, active_technique_ids):
    positions = concept.positions
    roles = [p.category for p in positions]
    if len(set(roles)) != len(roles):
        raise ValueError('Duplicate functional role')
    mandatory = {'dress','shoes'} if 'dress' in roles else {'top','bottom','shoes'}
    if not mandatory <= {p.category for p in positions if p.required}:
        raise ValueError('Missing mandatory core position')
    if not set(concept.technique_ids) <= set(active_technique_ids):
        raise ValueError('Unknown or inactive technique')
    specs = [search_spec(p,p) for p in positions]
    options = plan_options(runtime,settings)
    result = validate_plan({'items':[s.item.model_dump() for s in specs]},runtime.task,**options)
    if not result.allow_http:
        raise ValueError(f'Invalid primary concept plan: {result.issues}')
    slots = {s.role_id:s for s in result.manifest.slots}
    specs = [replace(s,item=i) for s,i in zip(specs,result.effective.items)]
    primary_items = [s.item for s in specs]
    # Validate each fallback as a replacement of its own position, not as an extra garment.
    for index, position in enumerate(positions):
        for fallback in position.fallbacks:
            if len(specs) >= settings.marketplace_max_searches:
                break
            if fallback.category != position.category:
                raise ValueError('Fallback changes functional role')
            spec = search_spec(fallback,position,True)
            replaced = list(primary_items)
            replaced[index] = spec.item
            other = validate_plan({'items':[i.model_dump() for i in replaced]},runtime.task,**options)
            if not other.allow_http:
                raise ValueError(f'Invalid fallback: {other.issues}')
            slot = slots[position.category]
            alternative = next(s for s in other.manifest.slots if s.role_id == position.category)
            if position.category=='outerwear' and ((slot.compatible_types==('shirt',)) != (alternative.compatible_types==('shirt',))):
                raise ValueError('Fallback changes physical layering role')
            slots[position.category] = replace(slot, compatible_types=tuple(dict.fromkeys((*slot.compatible_types,*alternative.compatible_types))))
            spec = replace(spec,item=other.effective.items[index])
            if not any(s.item==spec.item for s in specs):
                specs.append(spec)
    result.effective = SearchItems(items=[s.item for s in specs])
    result.manifest = replace(result.manifest, slots=tuple(slots.values()),
                              plan_id=digest([result.manifest.plan_id,concept.model_dump(),result.effective.model_dump()]))
    return result,specs
