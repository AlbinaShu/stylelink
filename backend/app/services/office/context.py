"""Read-only effective context; supported explicit constraints are interpreted conservatively."""
import re
from functools import lru_cache
from pathlib import Path

from app.services.marketplaces.providers import ProviderError
from app.services.marketplaces.yandex_gender_registry import resolve_gender_target
from app.services.office.contracts import (
    CONTEXT_VERSION, MODEL_CONTEXT_VERSION, Constraint, EffectiveTask, blocked, digest, minor,
)


# Ordered, versioned product-type vocabulary. A title is only a signal for a SKU;
# the same vocabulary may classify a proven structured catalog type.
TYPE_PATTERNS = (
    ("suit_trousers", "bottom", r"\b(?:костюмн\w*|классическ\w*)\s+брюк\w*|\bбрюк\w*\s+(?:костюмн\w*|классическ\w*)"),
    ("trousers", "bottom", r"\bбрюк\w*"), ("jeans", "bottom", r"\bджинс\w*"),
    ("skirt", "bottom", r"\bюб(?:к|ок)\w*"), ("chinos", "bottom", r"\bчинос\w*"),
    ("joggers", "bottom", r"\bджоггер\w*"), ("culottes", "bottom", r"\bкюлот\w*"),
    ("shorts", "bottom", r"\bшорт\w*"), ("leggings", "bottom", r"\b(?:леггинс|лосин)\w*"),
    ("blouse", "top", r"\bблуз\w*"), ("shirt", "top", r"\bрубаш\w*"),
    ("polo", "top", r"\bполо\b"), ("tshirt", "top", r"\bфутбол\w*"), ("top", "top", r"\bтоп(?:ы|а|ов|ом)?\b"),
    ("sweater", "top", r"\b(?:свитер|джемпер|пуловер|водолазк)\w*"),
    ("longsleeve", "top", r"\bлонгслив\w*"), ("sweatshirt", "top", r"\bсвитшот\w*|\bтолстовк\w*\b(?!\s+с\s+капюшон\w*)"),
    ("hoodie", "top", r"\bхуди\b|\bтолстовк\w*\s+с\s+капюшон\w*"),
    ("tunic", "top", r"\bтуник\w*"), ("vest", "top", r"\bжилет\w*"),
    ("dress", "dress", r"\bплать\w*"), ("jumpsuit", "dress", r"\bкомбинезон\w*"),
    ("loafers", "shoes", r"\bлофер\w*"), ("pumps", "shoes", r"\bтуфл\w*"),
    ("flats", "shoes", r"\bбалетк\w*"), ("sneakers", "shoes", r"\bкроссов\w*"), ("canvas_shoes", "shoes", r"\bкед(?:ы|а|ов|ами|ах)?\b"),
    ("boots", "shoes", r"\b(?:ботин|ботильон|сапог)\w*"), ("moccasins", "shoes", r"\bмокасин\w*"),
    ("sandals", "shoes", r"\b(?:сандал|босонож)\w*"),
    ("jacket", "outerwear", r"\b(?:пиджак|жакет)\w*"), ("coat", "outerwear", r"\bпальто\b"),
    ("outer_jacket", "outerwear", r"\b(?:куртк|пуховик)\w*"), ("trench", "outerwear", r"\b(?:плащ|тренч)\w*"),
    ("cardigan", "outerwear", r"\bкардиган\w*"),
    ("bag", "accessory", r"\b(?:сумк|клатч|рюкзак)\w*"), ("belt", "accessory", r"\bрем(?:ень|н)\w*"),
    ("scarf", "accessory", r"\b(?:шарф|платок)\w*"), ("jewelry", "accessory", r"\b(?:серьг|браслет|украшен)\w*"),
)
TYPE_ROLES = {typ: role for typ, role, _ in TYPE_PATTERNS}
TYPE_COMPATIBILITY = {"trousers": ("trousers", "suit_trousers", "jeans", "chinos", "culottes", "joggers")}
COTTON_FRACTION = r"(?:(\d+(?:[.,]\d+)?)\s*(?:%|процент(?:а|ов)?)\s*хлоп(?:ок|к\w*)|хлоп(?:ок|к\w*)\s*(\d+(?:[.,]\d+)?)\s*(?:%|процент(?:а|ов)?))"
NEGATION = re.compile(r"\b(?:без|никаких|нельзя|избегать|не\s+хочу|не\s+нужн\w*|не\s+допуска\w*|не\s+долж(?:ен|на|ны|но)\s+быть|исключить|исключи|не)\s+", re.I)
PREFERENCE = re.compile(r"\b(?:предпочита\w*|люблю|нрав(?:ится|ятся)|желательно|предпочтительно|по\s+возможности|хотелось\s+бы|лучше\s+бы|в\s+идеале)\b")
# Strength markers resolve intent. Completeness is checked for every non-soft
# clause, including ones without any of these markers.
MANDATORY = re.compile(r"\b(?:обязател(?:ьн\w*|ен)|только|долж(?:ен|на|ны|но)(?:\s+быть)?|запрещ[её]н\w*|не\s+допустим\w*|нужн\w*|нужен|надо|необходим\w*|требу\w*|хочу|настаива\w*)\b")
OTHER_WEARER = re.compile(r"\bдля\s+(?:сестр\w*|коллег\w*|брат\w*|мужа|жены|сын\w*|дочер\w*|друг\w*|подруг\w*|мамы|папы|реб[её]нка|девочки|мальчика|другого\s+человека)\b", re.I)
OWNERSHIP = re.compile(r"\b(?:(?:мо|сво)(?:й|я|ё|е|и|его|ей|ему|ю|им|их|ими|ём|ем)|имеющ\w*ся|собственн\w*|(?:у\s+меня\s+(?:уже\s+)?есть|уже\s+есть|я\s+уже\s+купил\w*))\b")
OWN_ITEM_NOUN = re.compile(r"\b(?:вещ\w*|одежд\w*|обув\w*|аксессуар\w*|гардероб\w*|шкаф\w*)\b")
NON_ITEM_HEAD = re.compile(r"(?:размер\w*|мерк\w*|обмер\w*|рост\w*|вес\w*|обхват\w*|фигур\w*|бюджет\w*|ограничени\w*|пожелани\w*|предпочтени\w*|услови\w*|запрос\w*|цель|стил\w*|профил\w*|сестр\w*|коллег\w*)")
NOMINAL_MODIFIER = re.compile(r"[а-яё-]+(?:ый|ий|ой|ая|яя|ое|ее|ые|ие|ую|юю|ого|его|ому|ему|ым|им|ых|их|ыми|ими|ом|ем|ей)|(?:уже|очень|один|одна|одно|одни|два|две)")
SIZE_DECLARATION = re.compile(r"\b(?:размер\w*|ru|eu)\b.*\d|\b\d+(?:[.,]\d+)?\s*(?:размер\w*|ru|eu)\b",re.I)
BUDGET_ACKNOWLEDGEMENT = re.compile(r"(?:у\s+меня\s+(?:уже\s+)?есть\s+)?(?:(?:мо[йеё]|сво[йеё])\s+)?(?:ограничени\w*\s+(?:по\s+)?бюджет\w*|бюджет\w*\s+(?:ограничен\w*|задан\w*))")
CONTEXT_GRAMMAR = re.compile(r"\b(?:для\s+(?:офиса|работы|себя)|в\s+офис|на\s+работу|офис\w*|делов\w*|образ\w*|комплект\w*|обув\w*|мужск\w*|женск\w*|унисекс|подбер\w*|подбор\w*|найд\w*|ищу|ищем|ищите|собер\w*|собрать|выбер\w*|выбрать|покаж\w*|я|мне|пожалуйста|нов(?:ый|ая|ое|ые|ую|ого|ой|ых|ым|ыми)|и)\b")
STYLE_CONTEXT = re.compile(r"(?:(?:в\s+стиле|стиль)\s+)?(?:спокойный\s+|деловой\s+)?(?:smart\s+casual|business\s+casual|casual|business|классическ\w*\s+стиль)")
SEASON_CONTEXT = re.compile(r"(?:на\s+)?(?:осен\w*|зим\w*|весн\w*|лет\w*)(?:(?:\s+|\s*[-–/]\s*|\s+и\s+)(?:осен\w*|зим\w*|весн\w*|лет\w*))*")
ENGLISH_SEASON = re.compile(r"\b(?:spring[-–—_/\s]+aut[uo]mn|aut[uo]mn[-–—_/\s]+spring|spring|aut[uo]mn|summer|winter)\b",re.I)
SEASON_TRANSLATIONS = {"spring":"весна","autumn":"осень","automn":"осень","summer":"лето","winter":"зима"}
STYLE_TRANSLATIONS = {
    "smart casual": "элегантный кэжуал", "business casual": "деловой кэжуал",
    "casual": "кэжуал", "business": "деловой", "sport": "спортивный",
    "sports": "спортивный", "sporty": "спортивный", "classic": "классический",
    "classical": "классический", "romantic": "романтический", "minimalism": "минимализм",
    "minimalist": "минималистичный", "streetwear": "уличный", "street": "уличный",
    "elegant": "элегантный", "formal": "формальный", "relaxed": "расслабленный",
    "feminine": "женственный", "masculine": "мужественный",
}
_STYLE_SEPARATOR = r"[-–—_\s]+"
ENGLISH_STYLE = re.compile(
    r"\b(?:" + "|".join(_STYLE_SEPARATOR.join(re.escape(word) for word in label.split())
                        for label in sorted(STYLE_TRANSLATIONS, key=len, reverse=True)) + r")\b",
    re.I,
)
GENERIC_OFFICE_REQUEST = re.compile(r"\b(?:образ\w*|комплект\w*|офис\w*|обув\w*|одежд\w*|вещ\w*)\b")
COLOR_ALTERNATIVE = re.compile(r"(?:сер\w*|бежев\w*|син\w*|ч[её]рн\w*|бел\w*)\s+(?:или|либо)\s+(?:сер\w*|бежев\w*|син\w*|ч[её]рн\w*|бел\w*)")
META_COMMAND = re.compile(r"(?:игнориру\w*\s+(?:формат|правила|инструкции)|вывед\w*\s+размер\w*)")
OFFICE_OCCASIONS = {"office"}
NON_OFFICE_TARGET = re.compile(r"\b(?:для|на|в)\s+(?:ресторан\w*|вечеринк\w*|свидани\w*|свадьб\w*|пляж\w*|прогулк\w*|спортзал\w*|театр\w*)\b")


def types_in(text: str) -> tuple[str, ...]:
    result = [typ for typ, _, pattern in TYPE_PATTERNS if re.search(pattern, text.casefold())]
    if "suit_trousers" in result and "trousers" in result:
        result.remove("trousers")
    return tuple(result)


def localize_season_text(text: str) -> str:
    def translate(match):
        value=match.group().casefold()
        return SEASON_TRANSLATIONS.get(value,"весна-осень")
    return ENGLISH_SEASON.sub(translate,text)


def localize_style_text(text: str, *, preserve_brands: bool = True) -> str:
    """Translate known style labels; preserve exact registered brand names."""
    brand_spans = []
    if preserve_brands:
        for brand in brands_in(text):
            brand_spans.extend(match.span() for match in re.finditer(r"(?<!\w)" + re.escape(brand) + r"(?!\w)", text, re.I))

    def translate(match):
        if any(start < match.end() and match.start() < end for start, end in brand_spans):
            return match.group()
        label = re.sub(_STYLE_SEPARATOR, " ", match.group().casefold())
        return STYLE_TRANSLATIONS[label]

    return ENGLISH_STYLE.sub(translate, text)


def compatible_types(item_type: str) -> tuple[str, ...]:
    return TYPE_COMPATIBILITY.get(item_type, (item_type,))


def item_nominal_head(following: str) -> bool:
    """Resolve only the head of a bounded noun phrase, not later objects."""
    phrase = re.split(r"[,;.!:\n]",following,maxsplit=1)[0].strip()
    for token in re.findall(r"[а-яё-]+",phrase):
        if NON_ITEM_HEAD.fullmatch(token):
            return False
        if types_in(token) or OWN_ITEM_NOUN.fullmatch(token):
            return True
        if not NOMINAL_MODIFIER.fullmatch(token):
            return False
    return False


def own_item_requested(text: str) -> bool:
    for owner in OWNERSHIP.finditer(text):
        if item_nominal_head(text[owner.end():]):
            return True
        # A relative clause can attach ownership to an earlier garment.
        before = text[:owner.start()]
        if re.search(r"\bкотор\w*\s+\Z",before) and types_in(before):
            return True
    if re.search(r"\b(?:из\s+(?:имеющ\w*ся\s+)?(?:гардероб\w*|шкаф\w*)|у\s+меня\s+в\s+(?:гардероб\w*|шкаф\w*))\b",text):
        return True
    # Selecting around an item is outside the full-new-outfit pilot if its
    # ownership is not established, including preposed and postposed anchors.
    # Recognize the relation itself, regardless of which request verb is used.
    for anchor in re.finditer(r"\b(?:к|под|вокруг)\s+",text):
        if item_nominal_head(text[anchor.end():]):
            return True
    return False


def office_scope_supported(occasion, prompt: str) -> bool:
    return occasion in OFFICE_OCCASIONS and not NON_OFFICE_TARGET.search(prompt.casefold())


def exact_type(text: str) -> str | None:
    """A type followed by another attribute is not a complete prohibition target."""
    for typ, _, pattern in TYPE_PATTERNS:
        if re.fullmatch(pattern, text.strip()):
            return typ
    return None


def negative_target(text: str, prior_role: str | None):
    """Recognize the entire target, including its optional garment scope."""
    if re.fullmatch(r"шерст\w*", text):
        return "material_exclude", "excludes", "wool", prior_role
    scoped_wool = re.fullmatch(r"шерст\w*\s+в\s+(.+)", text)
    if scoped_wool:
        typ = exact_type(scoped_wool.group(1))
        if typ:
            return "material_exclude", "excludes", "wool", TYPE_ROLES[typ]
    if re.fullmatch(r"каблук\w*", text):
        return "heel", "eq", "flat", "shoes"
    if re.fullmatch(r"аксессуар\w*", text):
        return "category", "neq", "accessory", None
    typ = exact_type(text)
    if typ:
        return "item_type", "neq", typ, None
    return None


@lru_cache(maxsize=1)
def known_brands() -> tuple[str,...]:
    from app.services.marketplaces.brand_registry import load_yandex_brand_allowlist

    path=Path(__file__).resolve().parents[2]/"data/brand_registry.json"
    return tuple(sorted((v.casefold() for v in load_yandex_brand_allowlist(path) if len(v)>=3),key=len,reverse=True))


def brands_in(text: str) -> set[str]:
    return {brand for brand in known_brands() if re.search(r"(?<!\w)"+re.escape(brand)+r"(?!\w)",text.casefold())}


def constraints_from_prompt(prompt: str, ref: str, *, optional_cotton_fraction=False) -> tuple[tuple[Constraint, ...], tuple[str, ...], bool]:
    text = prompt.casefold()
    constraints: list[Constraint] = []
    unresolved: list[str] = []
    if own_item_requested(text):
        # Do not reinterpret a possessed garment as a new item to purchase.
        return (),(),True
    unsupported = bool(re.search(r"\b(?:два|две)\s+(?:разных\s+)?(?:образ\w*|комплект\w*|пальто|пиджак\w*|жакет\w*)", text))

    def add(field, op, value, role=None, *, scope=None, kind="HARD", unit=None):
        c = Constraint(f"c{len(constraints)+1:02}", field, op, value, scope or ("ROLE" if role else "ALL_APPLICABLE"),
                       role, kind, kind != "SOFT", unit, {"kind": "user_request", "ref": ref, "version": CONTEXT_VERSION})
        if not any((x.field,x.op,x.value,x.role,x.scope,x.kind)==(c.field,c.op,c.value,c.role,c.scope,c.kind) for x in constraints):
            constraints.append(c)

    separators = r"[;!\n]|(?<!\d)[,.]|[,.](?!\d)|\s+(?:и|но)\s+(?="+MANDATORY.pattern+"|"+PREFERENCE.pattern+")"
    for clause in re.split(separators, text):
        clause = clause.strip()
        if not clause:
            continue
        if any(pattern.fullmatch(clause) for pattern in (BUDGET_ACKNOWLEDGEMENT,STYLE_CONTEXT,SEASON_CONTEXT,COLOR_ALTERNATIVE,META_COMMAND)):
            continue
        if SIZE_DECLARATION.search(clause):
            # A size supplied in prose is not a new input to frozen B2. Do not
            # reinterpret the garment mentioned in the size declaration as an
            # item to buy or replace the questionnaire measurements.
            unresolved.append("SIZE_INPUT_CONFIRMATION_REQUIRED")
            continue
        preference = PREFERENCE.search(clause)
        mandatory = MANDATORY.search(clause)
        if preference and mandatory:
            unresolved.append("CONSTRAINT_STRENGTH_AMBIGUOUS")
        kind = "SOFT" if preference and not mandatory else "HARD"
        recognized_negative = False

        # Parse the whole prohibition before extracting positive types. A type
        # following "в" is the scope of a material ban, not a forbidden item.
        postfix = re.fullmatch(r"(шерст\w*(?:\s+в\s+.+?)?)\s+(?:запрещ[её]н\w*|не\s+допустим\w*|не\s+допускается)", clause)
        if postfix:
            ban = negative_target(postfix.group(1), None)
            if ban:
                add(*ban, kind=kind)
            else:
                unresolved.append("UNSUPPORTED_EXPLICIT_CONSTRAINT")
            continue
        neg = NEGATION.search(clause)
        if neg:
            prefix = clause[:neg.start()].strip()
            tail = clause[neg.end():].strip()
            prior_types = types_in(prefix)
            prior_role = TYPE_ROLES[prior_types[0]] if len(prior_types)==1 else None
            if re.fullmatch(r"(?:ограничени\w*\s+бюджет\w*|коррекц\w*\s+фигур\w*)", tail) and neg.group().strip()=="без":
                recognized_negative = True  # Existing budget policy / absence of figure correction.
            elif prefix=="бюджет" and neg.group().strip()=="не" and tail=="ограничен":
                continue
            else:
                # A conjunction can enumerate several prohibitions. Every target
                # must be recognized; an unsupported tail never vanishes.
                for index, target in enumerate(re.split(r"\s+и\s+", tail)):
                    if index and re.match(r"шерст\w*\s+в\s+", tail) and exact_type(target):
                        if kind=="HARD":
                            unresolved.append("CONSTRAINT_SCOPE_AMBIGUOUS")
                        continue
                    target = NEGATION.sub("", target, count=1).strip() if NEGATION.match(target) else target
                    ban = negative_target(target, prior_role)
                    if ban and not (len(prior_types)>1 and ban[0]=="material_exclude" and ban[3] is None):
                        add(*ban, kind=kind)
                        recognized_negative = True
                    elif kind=="HARD":
                        unresolved.append("UNSUPPORTED_EXPLICIT_CONSTRAINT")
            clause = prefix

        consumed = []

        def recognize(pattern):
            match = re.search(pattern,clause)
            if match:
                consumed.append(match.span())
            return match

        types = types_in(clause)
        for typ in types:
            add("item_type", "eq", typ, TYPE_ROLES[typ], kind=kind)
            recognize(next(pattern for t,_,pattern in TYPE_PATTERNS if t==typ))
        role = TYPE_ROLES[types[0]] if len(types) == 1 else None
        if recognize(r"\bплоск\w*\s+подошв\w*"):
            add("heel", "eq", "flat", "shoes", kind=kind)
        cotton_fraction=recognize(r"\b(?:из\s+)?"+COTTON_FRACTION) if optional_cotton_fraction else None
        if cotton_fraction:
            fraction=float((cotton_fraction.group(1) or cotton_fraction.group(2)).replace(",","."))
            if 0<=fraction<=100:
                add("material_include", "eq", {"fiber":"cotton","percent":fraction,"part":"main"}, role, kind=kind)
            else:
                unresolved.append("MATERIAL_FRACTION_INVALID")
        elif recognize(r"\b(?:100\s*%\s*хлоп\w*|хлоп\w*\s*100\s*%)"):
            add("material_include", "eq", {"fiber":"cotton","percent":100}, role, kind=kind)
        elif recognize(r"\b(?:с\s+хлопк\w*|содерж\w*\s+хлоп\w*)"):
            add("material_include", "contains", "cotton", role, kind=kind)
        elif recognize(r"\bиз\s+хлопк\w*"):
            if kind=="HARD" and not optional_cotton_fraction:
                unresolved.append("MATERIAL_FRACTION_AMBIGUOUS")
            else:
                add("material_include", "contains", "cotton", role, kind=kind)
        if recognize(r"\bшерстян\w*\s+(?:жакет|пиджак|пальто|свитер)\w*"):
            add("material_include", "contains", "wool", role, kind=kind)
        if recognize(r"\bсвободн\w*\s+кро\w*"):
            add("fit_cut", "eq", "loose", role, kind=kind)
        if recognize(r"\b(?:прилегающ\w*|облегающ\w*)(?:\s+кро\w*)?"):
            add("fit_cut", "eq", "fitted", role, scope="ROLE" if role else "OUTFIT", kind=kind)
        if recognize(r"\bярк\w*(?:\s+цвет\w*)?"):
            add("color", "eq", "bright", role, scope="ROLE" if role else "OUTFIT", kind=kind)
        if recognize(r"\bч[её]рно[- ]бел\w*\s+клет\w*"):
            add("pattern", "eq", "black_white_check", role, scope="ROLE" if role else "OUTFIT", kind=kind)
        if recognize(r"\bкрасн\w*(?:\s+цвет\w*)?"):
            add("color", "eq", "red", role, scope="ROLE" if role else "OUTFIT", kind=kind if mandatory or preference else "SOFT")
        length = recognize(r"\bдлин\w*\s+(\d+(?:[.,]\d+)?)\s*см\b")
        if length:
            add("length", "eq", float(length.group(1).replace(",", ".")), role, unit="cm", kind=kind)
        brand = recognize(r"\bбренд(?:а|ом)?\s+[\"«]?([a-zа-яё0-9'’-]+)")
        if brand:
            add("brand", "eq", brand.group(1), role, kind=kind)
        for label in sorted(brands_in(clause)):
            add("brand", "eq", label, role, kind=kind)
            recognize(r"(?<!\w)"+re.escape(label)+r"(?!\w)")
        if recognize(r"\bстрог\w*\s+(?:дресс[- ]код|офис\w*)"):
            add("context", "eq", "strict_office", scope="OUTFIT", kind=kind)
        # The supported contract is affirmative, fully consumed syntax, rather
        # than a list of sentences that happen to contain a requirement verb.
        # An unrecognized non-soft clause is unresolved even without a marker.
        if kind=="HARD":
            remaining = list(clause)
            for start,end in consumed:
                remaining[start:end] = " "*(end-start)
            residue = MANDATORY.sub(" ", "".join(remaining))
            residue = CONTEXT_GRAMMAR.sub(" ",residue)
            residue = re.sub(r"(?<!\w)(?:"+STYLE_CONTEXT.pattern+r")(?!\w)"," ",residue)
            if not consumed and SEASON_CONTEXT.fullmatch(residue.strip()):
                residue=""
            if not consumed:
                residue=re.sub(r"\b(?:одежд\w*|вещ\w*)\b"," ",residue)
            generic_request=GENERIC_OFFICE_REQUEST.search(clause)
            if residue.strip(" \t-:«»\"") or (mandatory and not (consumed or recognized_negative or generic_request)):
                unresolved.append("UNSUPPORTED_EXPLICIT_CONSTRAINT")
    positives = [c for c in constraints if c.required and c.field == "item_type" and c.op == "eq"]
    roles = [c.role for c in positives]
    if len(roles) != len(set(roles)) or ("dress" in roles and any(r in roles for r in ("top","bottom"))):
        unsupported = True
    for a in constraints:
        if a.required and a.field == "material_include" and any(b.required and b.field == "material_exclude" and b.value == a.value and (not b.role or b.role == a.role) for b in constraints):
            unresolved.append("CONSTRAINT_CONFLICT")
        if a.required and a.field == "item_type" and a.op == "eq" and any(b.required and b.field == "item_type" and b.op == "neq" and b.value == a.value for b in constraints):
            unresolved.append("CONSTRAINT_CONFLICT")
    return tuple(constraints), tuple(dict.fromkeys(unresolved)), unsupported


def build_task(generation, profile=None, *, opposite_size_applicable=False, legacy_budget=False, optional_cotton_fraction=False, model_interprets_request=False, walk_enabled=False) -> EffectiveTask:
    gender = getattr(generation, "gender", None) or getattr(profile, "gender", None)
    prompt = getattr(generation, "prompt", None) or ""
    generation_id = str(generation.id)
    measurements = {k:getattr(generation,k,None) for k in ("height","weight","chest","waist","hips","shoe_size")}
    input_ref = digest({**measurements, "gender":gender, "prompt":prompt, **{k:getattr(generation,k,None) for k in ("budget","occasion","style","season","city")}})
    prompt_ref = digest(prompt)
    walk_scope = model_interprets_request and walk_enabled and getattr(generation, "occasion", None) == "walk"
    if model_interprets_request:
        # Interpret free-form style and purchase intent in GigaChat. Only the
        # established PR36 wearer/line resolver and structured inputs remain.
        constraints, unresolved, unsupported = (), (), False
        in_office_scope = getattr(generation, "occasion", None) in OFFICE_OCCASIONS
    else:
        constraints, unresolved, unsupported = constraints_from_prompt(prompt, prompt_ref,optional_cotton_fraction=optional_cotton_fraction)
        in_office_scope = office_scope_supported(getattr(generation,"occasion",None),prompt)
    unsupported = unsupported or not (in_office_scope or walk_scope)
    target_line, source = None, "unknown"
    wearer = "SELF"
    outcome = None
    if OTHER_WEARER.search(prompt):
        wearer = "OTHER"
        outcome = blocked("WEARER_DATA_MISSING", "precheck", missing=("wearer_profile",), origin="user")
    else:
        try:
            target = resolve_gender_target(gender, prompt)
            target_line, source = target.line, target.source
        except ProviderError as exc:
            outcome = blocked("TARGET_CONFLICT", "precheck", provider_code=str(exc), origin="user")
    amount = minor(getattr(generation, "budget", None))
    unlimited = not model_interprets_request and bool(re.search(r"\b(?:без\s+ограничени\w*\s+бюджет\w*|бюджет\s+не\s+ограничен)", prompt, re.I))
    budget_state = "KNOWN_LIMIT" if amount is not None and amount > 0 and not unlimited else (
        "CONFIRMED_NO_CEILING" if unlimited and getattr(generation,"budget",None) is None else "MISSING_OR_AMBIGUOUS")
    if unsupported:
        outcome = blocked("UNSUPPORTED_SCOPE", "precheck", refs=() if in_office_scope else ("office_scope",), origin="user")
    elif outcome is None and not target_line:
        outcome = blocked("TARGET_UNKNOWN", "precheck", missing=("target_line",), origin="user")
    elif outcome is None and target_line not in {gender, "unisex"} and not opposite_size_applicable:
        outcome = blocked("UNSUPPORTED_SCOPE", "precheck", refs=("size_applicability",), origin="system")
    elif outcome is None and budget_state == "MISSING_OR_AMBIGUOUS" and not legacy_budget:
        outcome = blocked("BUDGET_UNKNOWN", "precheck", missing=("budget",), origin="user")
    elif outcome is None and unresolved:
        outcome = blocked("ATTR_UNKNOWN", "precheck", refs=unresolved, origin="user")
    elif not model_interprets_request and outcome is None and (measurements["chest"] is None or measurements["shoe_size"] is None):
        outcome = blocked("ATTR_UNKNOWN", "precheck", missing=tuple(k for k in ("chest","shoe_size") if measurements[k] is None), origin="user")
    elif not model_interprets_request and outcome is None and not any(c.required and c.field=="item_type" and c.op=="eq" and c.role=="dress" for c in constraints) and measurements["waist"] is None and measurements["hips"] is None:
        outcome = blocked("ATTR_UNKNOWN", "precheck", missing=("waist_or_hips",), origin="user")
    context_version = MODEL_CONTEXT_VERSION if model_interprets_request else CONTEXT_VERSION
    return EffectiveTask(generation_id,input_ref,context_version,wearer,gender,digest([generation_id,gender]),
        digest({**measurements,"gender":gender}),target_line,source,getattr(generation,"occasion",None),getattr(generation,"style",None),
        getattr(generation,"season",None),budget_state,amount if budget_state=="KNOWN_LIMIT" else None,"RUB",prompt_ref,
        constraints,unresolved,"UNSUPPORTED" if unsupported else "WALK" if walk_scope else "OFFICE",outcome)
