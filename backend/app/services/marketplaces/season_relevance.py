"""Season semantics for the experimental direct Market integration.

The user's structured choice defines the search scope. Card checks use
SKU-bound attributes, never a title, collection name or bare fibre keyword.
"""
from dataclasses import dataclass
import re
from typing import Iterable


ALL = frozenset({"spring", "summer", "autumn", "winter"})
DEMI = frozenset({"spring", "autumn"})
TERMS = (
    (r"всесезон(?:н[а-яё]+)?|круглый\s+год|круглогодичн[а-яё]+|все\s+сезоны|all[-_\s]+seasons?", ALL),
    (r"демисезон(?:н[а-яё]+)?|межсезонь[ея]|demi[-_\s]*season|mid[-_\s]*season", DEMI),
    (r"весна|весну|весны|весной|весенн[а-яё]+|spring", frozenset({"spring"})),
    (r"лето|лета|летом|летн[а-яё]+|summer", frozenset({"summer"})),
    (r"осень|осени|осенью|осенн[а-яё]+|autumn|automn|fall", frozenset({"autumn"})),
    (r"зима|зиму|зимы|зимой|зимн[а-яё]+|winter", frozenset({"winter"})),
)
TOKEN = "(?:" + "|".join(pattern for pattern, _ in TERMS) + ")"
SEPARATOR = r"(?:\s*[-–—_/,+]\s*|\s+(?:и|или|and|or)\s+|\s+)"
PHRASE = re.compile(rf"(?<!\w)(?P<negative>не\s+)?(?P<preposition>(?:на|для)\s+)?(?P<phrase>{TOKEN}(?:{SEPARATOR}{TOKEN})*)(?!\w)", re.I)
TOKEN_PATTERN = re.compile(TOKEN, re.I)
FULL_LABEL = re.compile(rf"{TOKEN}(?:{SEPARATOR}{TOKEN})*", re.I)
SEASON_FIELDS = {"сезон", "сезонность", "сезон использования", "сезон носки"}
INSULATION_FIELDS = {"утепление", "тип утепления", "утеплитель", "материал утеплителя", "подкладка", "материал подкладки"}
THERMAL_FIELDS = INSULATION_FIELDS | {"температурный режим", "температура эксплуатации", "материал стельки", "коллекция", "серия/линейка"}
COLLECTION_PREFIX = re.compile(r"\b(?:коллекция|серия|линейка|бренд|марка)\s*[:«\"]?\s*$", re.I)
FEATURE_SUFFIX = re.compile(r"^\s+(?:подкладк|утеплени|утеплител|мех|шерст)\w*", re.I)
NEGATIVE_FEATURE_PREFIX = re.compile(r"\bбез\s*$", re.I)
RUSSIAN = {"spring": "весна", "summer": "лето", "autumn": "осень", "winter": "зима"}


def season_set(value: str | None) -> frozenset[str]:
    if not isinstance(value, str):
        return frozenset()
    text = value.strip().casefold().replace("ё", "е")
    text = re.sub(r"\s+сезон$", "", text)
    if not FULL_LABEL.fullmatch(text):
        return frozenset()
    return frozenset(season for match in TOKEN_PATTERN.finditer(text)
                     for pattern, seasons in TERMS if re.fullmatch(pattern, match.group(), re.I)
                     for season in seasons)


def season_label(seasons: frozenset[str]) -> str:
    if seasons == ALL:
        return "всесезонный"
    return "-".join(RUSSIAN[s] for s in RUSSIAN if s in seasons)


@dataclass(frozen=True)
class QuerySeason:
    original: str
    query: str
    target: str | None
    reason: str
    ambiguous_fragments: tuple[str, ...] = ()


def normalize_search_season(query: str, target: str | None, category: str | None = None) -> QuerySeason:
    seasons = season_set(target)
    if not seasons:
        return QuerySeason(query, query, target, "TARGET_UNKNOWN")
    canonical = season_label(seasons)
    recognized = False
    corrected = False
    localized = False
    ambiguous = []

    def replace(match):
        nonlocal recognized, corrected, localized
        if COLLECTION_PREFIX.search(query[:match.start()]):
            ambiguous.append(match.group())
            return match.group()
        if FEATURE_SUFFIX.match(query[match.end():]) and NEGATIVE_FEATURE_PREFIX.search(query[:match.start()]):
            return match.group()
        terms = season_set(match['phrase'])
        if match['negative']:
            if seasons & terms:
                corrected = True
                recognized = True
                return canonical
            return match.group()
        recognized = True
        # An explicit all-season product can suit any selected season.
        explicit_all = re.fullmatch(TERMS[0][0], match['phrase'], re.I) is not None
        if not explicit_all and not terms <= seasons:
            corrected = True
            return canonical
        if re.search(r"[a-z]", match['phrase'], re.I):
            localized = True
            return season_label(terms)
        return match.group()

    effective = PHRASE.sub(replace, query)
    if corrected:
        return QuerySeason(query, effective, target, "SEASON_CONFLICT_CORRECTED", tuple(ambiguous))
    if localized:
        return QuerySeason(query, effective, target, "SEASON_LOCALIZED", tuple(ambiguous))
    if not recognized and category != "accessory":
        return QuerySeason(query, f"{query.rstrip()} {canonical}".strip(), target, "SEASON_AMBIGUOUS_TARGET_ADDED" if ambiguous else "SEASON_ADDED", tuple(ambiguous))
    return QuerySeason(query, query, target, "SEASON_AMBIGUOUS_PRESERVED" if ambiguous else "SEASON_COMPATIBLE" if recognized else "SEASON_NOT_APPLICABLE", tuple(ambiguous))


@dataclass(frozen=True)
class CardSeason:
    status: str
    reason: str
    target_seasons: tuple[str, ...]
    declared_seasons: tuple[str, ...]
    evidence: tuple[dict, ...]


def assess_card_season(target: str | None, attributes: Iterable[tuple[str, str, str]]) -> CardSeason:
    requested = season_set(target)
    evidence = []
    declarations = set()
    for name, value, source in attributes:
        field = name.strip().casefold().replace("ё", "е")
        if field not in SEASON_FIELDS | THERMAL_FIELDS:
            continue
        # A direct season designation in the insulation field is also clear
        # evidence. Material composition, insulation presence and a lower
        # temperature rating do not alone specify an exclusive season.
        parsed = season_set(value) if field in SEASON_FIELDS | INSULATION_FIELDS else frozenset()
        if parsed:
            declarations.add(parsed)
        fact = {"attribute": name, "value": value, "source": source, "season_set": sorted(parsed)}
        if fact not in evidence:
            evidence.append(fact)
    common = tuple(sorted(requested))
    facts = tuple(evidence)
    if not requested:
        return CardSeason("UNKNOWN", "TARGET_UNKNOWN", common, (), facts)
    if not declarations:
        return CardSeason("UNKNOWN", "SEASON_EVIDENCE_MISSING_OR_AMBIGUOUS", common, (), facts)
    if len(declarations) != 1:
        return CardSeason("UNKNOWN", "SEASON_EVIDENCE_CONFLICT", common, tuple(sorted(set().union(*declarations))), facts)
    declared = next(iter(declarations))
    if requested.isdisjoint(declared):
        return CardSeason("REJECTED", "SEASON_CONFLICT", common, tuple(sorted(declared)), facts)
    return CardSeason("PASS", "SEASON_COMPATIBLE", common, tuple(sorted(declared)), facts)
