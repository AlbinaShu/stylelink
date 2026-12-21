"""Read-only effective context; supported explicit constraints are interpreted conservatively."""
import re
from functools import lru_cache
from pathlib import Path

from app.services.marketplaces.providers import ProviderError
from app.services.marketplaces.yandex_gender_registry import resolve_gender_target
from app.services.office.contracts import (
    CONTEXT_VERSION, Constraint, EffectiveTask, blocked, digest, minor,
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
    ("tshirt", "top", r"\bфутбол\w*"), ("top", "top", r"\bтоп(?:ы|а|ов|ом)?\b"),
    ("sweater", "top", r"\b(?:свитер|джемпер|пуловер|водолазк|лонгслив)\w*"),
    ("tunic", "top", r"\bтуник\w*"), ("vest", "top", r"\bжилет\w*"),
    ("dress", "dress", r"\bплать\w*"), ("jumpsuit", "dress", r"\bкомбинезон\w*"),
    ("loafers", "shoes", r"\bлофер\w*"), ("pumps", "shoes", r"\bтуфл\w*"),
    ("flats", "shoes", r"\bбалетк\w*"), ("sneakers", "shoes", r"\bкроссов\w*"),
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
NEGATION = re.compile(r"\b(?:без|никаких|не)\s+|запрещ[её]н", re.I)
OTHER_WEARER = re.compile(r"\bдля\s+(?:сестр\w*|коллег\w*|брат\w*|мужа|жены|сын\w*|дочер\w*|друг\w*|подруг\w*|мамы|папы|реб[её]нка|девочки|мальчика|другого\s+человека)\b", re.I)


def types_in(text: str) -> tuple[str, ...]:
    result = [typ for typ, _, pattern in TYPE_PATTERNS if re.search(pattern, text.casefold())]
    if "suit_trousers" in result and "trousers" in result:
        result.remove("trousers")
    return tuple(result)


def compatible_types(item_type: str) -> tuple[str, ...]:
    return TYPE_COMPATIBILITY.get(item_type, (item_type,))


@lru_cache(maxsize=1)
def known_brands() -> tuple[str,...]:
    from app.services.marketplaces.brand_registry import load_yandex_brand_allowlist

    path=Path(__file__).resolve().parents[2]/"data/brand_registry.json"
    return tuple(sorted((v.casefold() for v in load_yandex_brand_allowlist(path) if len(v)>=3),key=len,reverse=True))


def brands_in(text: str) -> set[str]:
    return {brand for brand in known_brands() if re.search(r"(?<!\w)"+re.escape(brand)+r"(?!\w)",text.casefold())}


def constraints_from_prompt(prompt: str, ref: str) -> tuple[tuple[Constraint, ...], tuple[str, ...], bool]:
    text = prompt.casefold()
    constraints: list[Constraint] = []
    unresolved: list[str] = []
    unsupported = bool(re.search(r"\b(?:мо[яйюейимего]+|сво\w*|имеющ\w*|собственн\w*)\s+(?:вещ\w*|одежд\w*|пиджак\w*|плать\w*|брюк\w*|юб\w*|рубаш\w*)|\bу меня (?:уже )?есть\b|\b(?:два|две)\s+(?:разных\s+)?(?:образ\w*|комплект\w*|пальто|пиджак\w*|жакет\w*)", text))

    def add(field, op, value, role=None, *, scope=None, kind="HARD", unit=None):
        c = Constraint(f"c{len(constraints)+1:02}", field, op, value, scope or ("ROLE" if role else "ALL_APPLICABLE"),
                       role, kind, kind != "SOFT", unit, {"kind": "user_request", "ref": ref, "version": CONTEXT_VERSION})
        if not any((x.field,x.op,x.value,x.role,x.scope,x.kind)==(c.field,c.op,c.value,c.role,c.scope,c.kind) for x in constraints):
            constraints.append(c)

    for clause in re.split(r"[,;.!\n]", text):
        clause = clause.strip()
        if not clause:
            continue
        types = types_in(clause)
        neg = NEGATION.search(clause)
        for typ in types:
            # "платье без каблука" is not a dress exclusion; the negation must precede the type.
            type_match = next(re.search(pattern, clause) for t, _, pattern in TYPE_PATTERNS if t == typ)
            excluded = bool(neg and neg.start() < type_match.start() and type_match.start()-neg.end() <= 15)
            add("item_type", "neq" if excluded else "eq", typ, TYPE_ROLES[typ] if not excluded else None)
        role = TYPE_ROLES[types[0]] if len(types) == 1 else None
        if re.search(r"\bбез\s+аксессуар\w*|\bникаких\s+аксессуар\w*", clause):
            add("category", "neq", "accessory")
        if re.search(r"\bбез\s+каблук\w*|\bплоск\w*\s+подошв\w*", clause):
            add("heel", "eq", "flat", "shoes")
        if re.search(r"\bшерст\w*(?:\s+в\s+\w+)?\s+запрещ|\bбез\s+шерст\w*|\bшерст\w*\s+не\s+допуст", clause):
            add("material_exclude", "excludes", "wool", role)
        if re.search(r"\b(?:100\s*%\s*хлоп\w*|хлоп\w*\s*100\s*%)", clause):
            add("material_include", "eq", {"fiber":"cotton","percent":100}, role)
        elif re.search(r"\b(?:с\s+хлопк\w*|содерж\w*\s+хлоп\w*)", clause):
            add("material_include", "contains", "cotton", role)
        elif re.search(r"\bиз\s+хлопк\w*", clause):
            unresolved.append("MATERIAL_FRACTION_AMBIGUOUS")
        if re.search(r"\bшерстян\w*\s+(?:жакет|пиджак|пальто|свитер)\w*", clause):
            add("material_include", "contains", "wool", role)
        if re.search(r"\bсвободн\w*\s+кро\w*", clause):
            add("fit_cut", "eq", "loose", role)
        if re.search(r"\bприлегающ\w*|\bоблегающ\w*", clause):
            add("fit_cut", "eq", "fitted", role, scope="ROLE" if role else "OUTFIT")
        if re.search(r"\bярк\w*", clause):
            add("color", "eq", "bright", role, scope="ROLE" if role else "OUTFIT")
        if re.search(r"\bч[её]рно[- ]бел\w*\s+клет\w*", clause):
            add("pattern", "eq", "black_white_check", role, scope="ROLE" if role else "OUTFIT")
        if re.search(r"\bкрасн\w*", clause) and re.search(r"\b(?:обязательн\w*|люблю|предпочитаю)", clause):
            add("color", "eq", "red", role, scope="ROLE" if role else "OUTFIT", kind="SOFT" if re.search(r"люблю|предпочитаю", clause) else "HARD")
        length = re.search(r"\bдлин\w*\s+(\d+(?:[.,]\d+)?)\s*см\b", clause)
        if length:
            add("length", "eq", float(length.group(1).replace(",", ".")), role, unit="cm")
        brand = re.search(r"\bбренд(?:а|ом)?\s+[\"«]?([a-zа-яё0-9'’-]+)", clause)
        if brand:
            add("brand", "eq", brand.group(1), role)
        for label in sorted(brands_in(clause)):
            add("brand", "eq", label, role)
        if re.search(r"\bстрог\w*\s+(?:дресс[- ]код|офис\w*)", clause):
            add("context", "eq", "strict_office", scope="OUTFIT")
        # Explicit unhandled prohibitions/requirements never silently disappear.
        if re.search(r"\b(?:без|никаких|запрещ[её]н\w*|обязательн\w*)\b", clause) and not (
            types or re.search(r"аксессуар|каблук|шерст|коррекц|бюджет|красн|клет|хлоп|длин|бренд|кро", clause)
        ):
            unresolved.append("UNSUPPORTED_EXPLICIT_CONSTRAINT")
    positives = [c for c in constraints if c.field == "item_type" and c.op == "eq"]
    roles = [c.role for c in positives]
    if len(roles) != len(set(roles)) or ("dress" in roles and any(r in roles for r in ("top","bottom"))):
        unsupported = True
    for a in constraints:
        if a.field == "material_include" and any(b.field == "material_exclude" and b.value == a.value and (not b.role or b.role == a.role) for b in constraints):
            unresolved.append("CONSTRAINT_CONFLICT")
        if a.field == "item_type" and a.op == "eq" and any(b.field == "item_type" and b.op == "neq" and b.value == a.value for b in constraints):
            unresolved.append("CONSTRAINT_CONFLICT")
    return tuple(constraints), tuple(dict.fromkeys(unresolved)), unsupported


def build_task(generation, profile=None, *, opposite_size_applicable=False) -> EffectiveTask:
    gender = getattr(generation, "gender", None) or getattr(profile, "gender", None)
    prompt = getattr(generation, "prompt", None) or ""
    generation_id = str(generation.id)
    measurements = {k:getattr(generation,k,None) for k in ("height","weight","chest","waist","hips","shoe_size")}
    input_ref = digest({**measurements, "gender":gender, "prompt":prompt, **{k:getattr(generation,k,None) for k in ("budget","occasion","style","season","city")}})
    prompt_ref = digest(prompt)
    constraints, unresolved, unsupported = constraints_from_prompt(prompt, prompt_ref)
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
    unlimited = bool(re.search(r"\b(?:без\s+ограничени\w*\s+бюджет\w*|бюджет\s+не\s+ограничен)", prompt, re.I))
    budget_state = "KNOWN_LIMIT" if amount is not None and amount > 0 and not unlimited else (
        "CONFIRMED_NO_CEILING" if unlimited and getattr(generation,"budget",None) is None else "MISSING_OR_AMBIGUOUS")
    if unsupported:
        outcome = blocked("UNSUPPORTED_SCOPE", "precheck", origin="user")
    elif outcome is None and not target_line:
        outcome = blocked("TARGET_UNKNOWN", "precheck", missing=("target_line",), origin="user")
    elif outcome is None and target_line not in {gender, "unisex"} and not opposite_size_applicable:
        outcome = blocked("UNSUPPORTED_SCOPE", "precheck", refs=("size_applicability",), origin="system")
    elif outcome is None and budget_state == "MISSING_OR_AMBIGUOUS":
        outcome = blocked("BUDGET_UNKNOWN", "precheck", missing=("budget",), origin="user")
    elif outcome is None and unresolved:
        outcome = blocked("ATTR_UNKNOWN", "precheck", refs=unresolved, origin="user")
    elif outcome is None and (measurements["chest"] is None or measurements["shoe_size"] is None):
        outcome = blocked("ATTR_UNKNOWN", "precheck", missing=tuple(k for k in ("chest","shoe_size") if measurements[k] is None), origin="user")
    elif outcome is None and not any(c.field=="item_type" and c.op=="eq" and c.role=="dress" for c in constraints) and measurements["waist"] is None and measurements["hips"] is None:
        outcome = blocked("ATTR_UNKNOWN", "precheck", missing=("waist_or_hips",), origin="user")
    return EffectiveTask(generation_id,input_ref,CONTEXT_VERSION,wearer,gender,digest([generation_id,gender]),
        digest({**measurements,"gender":gender}),target_line,source,getattr(generation,"occasion",None),getattr(generation,"style",None),
        getattr(generation,"season",None),budget_state,amount if budget_state=="KNOWN_LIMIT" else None,"RUB",prompt_ref,
        constraints,unresolved,"UNSUPPORTED" if unsupported else "OFFICE",outcome)
