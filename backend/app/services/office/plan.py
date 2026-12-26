"""Strict raw/effective plan validation, safe cleanup and immutable plan binding."""
from dataclasses import asdict, dataclass, replace
import json
import re
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.schemas.ai import SearchItem, SearchItems
from app.services.marketplaces.yandex_gender_registry import mentioned_product_lines
from app.services.office.context import COTTON_FRACTION, TYPE_PATTERNS, TYPE_ROLES, brands_in, compatible_types, localize_season_text, localize_style_text, types_in
from app.services.office.contracts import CLEAN_VERSION, TYPE_VERSION, MODEL_CONTEXT_VERSION, PlanManifest, Slot, blocked, digest


class StrictItem(SearchItem):
    model_config = ConfigDict(extra="forbid", strict=True)


class StrictItems(SearchItems):
    model_config = ConfigDict(extra="forbid", strict=True)
    items: list[StrictItem] = Field(min_length=1, max_length=6)


class AlternativeCompletion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    items: list[StrictItem] = Field(min_length=0, max_length=2)
    reason: str


class ReviewRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    quote: str
    kind: Literal["required", "forbidden", "preference"]
    interpretation: str


class PlanReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    requirements: list[ReviewRequirement]
    findings: list[str]
    verdict: Literal["confirmed", "corrected"]
    items: list[StrictItem] = Field(min_length=1, max_length=6)


_PRIVACY = re.compile(
    r"\b(?:рост|вес|грудь|талия|б[её]дра|обхват|мерк\w*|height|weight|chest|waist|hips)\s*[:=]?\s*\d"
    r"|\b(?:размер|size|RU|EU)\s*[:=]?\s*(?:\d|[XSML]{1,4}\b)|\b(?:XX[SL]|XXXL|XS|XL|S|M|L)\b"
    r"|\b\d{2}\s*(?:[-–]\s*\d{2})?\s*(?:RU|EU)\b|\b\d+(?:[.,]\d+)?\s*(?:кг|kg)\b"
    r"|(?:https?://|www\.)|\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|(?:\+7|8)[ ()-]*(?:\d[ ()-]*){10}\b"
    r"|\b(?:sku|id|артикул|телефон|паспорт)\s*[:=]?\s*\d+|\b\d{7,}\b", re.I
)
_PRICE = re.compile(r"\b(?:бюджет|стоимость|цена|budget|price)\b|\d\s*(?:₽|руб\w*|р\.|rub|usd|eur|\$|€)|\bдо\s+\d{3,}\b", re.I)
_SERVICE = re.compile(r"\b(?:style|season|budget|gender|height|weight|category|item_type|search_query)\b|\b(?:wildberries|ozon|яндекс\s*маркет)\b", re.I)
_CLEANABLE_SERVICE = re.compile(r"\b(?:season|budget|gender|height|weight|category|item_type|search_query)\b|\b(?:wildberries|ozon|яндекс\s*маркет)\b", re.I)
_DIMENSION = re.compile(r"\b\d+(?:[.,]\d+)?\s*см\b", re.I)
_PRODUCT_LENGTH = re.compile(r"\b(?:длин\w*|рукав\w*|высот\w*\s+(?:каблук\w*|подошв\w*))\s*[:=]?\s*\d+(?:[.,]\d+)?\s*см\b",re.I)
_QUERY_NEGATION = re.compile(r"\b(?:не|без|никаки\w*|кроме|исключая|исключить|отсутстви\w*|лиш[её]н\w*|not|no|without)\b")
_ASSERTION_BOUNDARY = re.compile(r"[;!]|(?<!\d)\.|\.(?!\d)|\b(?:а|но|зато|but)\b")
_COORDINATED_TARGET = re.compile(r"\s*(?:,|\b(?:и|and|или|либо)\b)")
_QUERY_ALTERNATIVE = re.compile(r"\b(?:или|либо|or|на\s+выбор|вместо|возможно|может\s+быть|примерно|приблизительно|около|максимум|минимум|не\s+более|не\s+менее|опционально|желательно)\b|(?<!\d)/|/(?!\d)")
_POSTPOSED_OR_UNSCOPED_NEGATION = re.compile(r"\b(?:нет|отсутствует|отсутствуют|запрещ\w*|исключить|исключ[её]н\w*|не\s+(?:нужн\w*|нужен|надо|подход\w*|допустим\w*|допуска\w*|требу\w*|хочу|брать))\b")
_BOUNDED_NEGATIVE_TARGET = re.compile(
    r"(?:без\s+(?:каблук\w*|шерст\w*|хлоп(?:ок|к\w*)|аксессуар\w*|карман\w*|подкладк\w*)"
    r"|не\s+(?:(?:красн\w*|ярк\w*|шерстян\w*|хлопк\w*|свободн\w*|прилегающ\w*|облегающ\w*)(?:\s+кро\w*)?|ч[её]рно[- ]бел\w*\s+клет\w*))\b"
)
_FUSED_NEGATION = re.compile(r"\bне(?=[а-яё])")


def _negated(text: str, start: int) -> bool:
    """Reject a feature under a negative or unresolved preceding clause scope."""
    prefix=text[:start]
    boundary=max((m.end() for m in _ASSERTION_BOUNDARY.finditer(prefix)), default=0)
    for marker in _QUERY_NEGATION.finditer(prefix,boundary):
        # A recognized absence has a finite target. Following independent
        # traits are not part of that target (e.g. без шерсти красные брюки).
        target=_BOUNDED_NEGATIVE_TARGET.match(text,marker.start())
        # A coordinated tail can still belong to the same prohibition.
        # Do not treat a comma or conjunction as proof of an affirmative value.
        if target and target.end()<=start and not _COORDINATED_TARGET.match(text,target.end()):
            continue
        return True
    return False


def _feature_assertions(text: str, pattern: str):
    """Return affirmative matches and conflicting/negated mentions separately."""
    expression=re.compile(r"(?<!\w)(?:"+pattern+")",re.I)
    positive=[];negative=False
    for match in expression.finditer(text):
        if _negated(text,match.start()):
            negative=True
        else:
            positive.append(match)
    # Fused Russian negative adjectives must not become substring matches.
    # Match the same feature grammar after the negating prefix.
    for marker in _FUSED_NEGATION.finditer(text):
        if expression.match(text[marker.end():]):
            negative=True
    return positive,negative


def _asserts(text: str, pattern: str) -> bool:
    positive,negative=_feature_assertions(text,pattern)
    return bool(positive) and not negative


def _type_asserted(text: str, typ: str) -> bool:
    pattern=next(pattern for name,_,pattern in TYPE_PATTERNS if name==typ)
    return _asserts(text.casefold(),pattern)


def clean_office_query(query: str) -> str:
    # Raw service fields and privacy violations are rejected, not repaired.
    return re.sub(r"\s+", " ", query).strip(" ,.;-")


def clean_service_labels(text: str) -> str:
    # Remove only the label and its optional separator; retain the actual search terms.
    return clean_office_query(re.sub(r"(?:"+_CLEANABLE_SERVICE.pattern+r")\s*[:=]?", " ", text, flags=re.I))


def _privacy_issues(text: str, budget_minor=None, *, allow_style=False) -> list[str]:
    issues = []
    if _PRIVACY.search(text) or any(not any(a.start() <= m.start() and a.end() >= m.end() for a in _PRODUCT_LENGTH.finditer(text)) for m in _DIMENSION.finditer(text)):
        issues.append("RAW_PRIVACY")
    if _PRICE.search(text):
        issues.append("RAW_PRICE")
    if (_CLEANABLE_SERVICE if allow_style else _SERVICE).search(text):
        issues.append("RAW_SERVICE_TOKEN")
    numeric = _PRODUCT_LENGTH.sub("", text)
    numeric = re.sub(COTTON_FRACTION, "", numeric, flags=re.I)
    numeric = re.sub(r"\b(?:рукав\w*\s+)?[1-4]/[1-4]\b|\b(?:100|[1-9]?\d)(?:[.,]\d+)?\s*%", "", numeric, flags=re.I)
    # Bare numeric values are ambiguous except explicitly allowed product dimensions/ratios.
    if re.search(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w.,])", numeric):
        issues.append("RAW_NUMERIC_UNVERIFIED")
    return issues


def _constraint_text_present(constraint, item, typ):
    # Only search_query is transmitted to the marketplace. item_type is a
    # structural label and cannot prove transfer of a requested attribute.
    text = item.search_query.casefold()
    query_type = types_in(text)[0]
    patterns = {
        ("heel", "flat"): r"без\s+каблук\w*|плоск\w*\s+подошв|балетк|лофер|мокасин",
        ("fit_cut", "loose"): r"свободн\w*|оверсайз|oversize",
        ("fit_cut", "fitted"): r"прилегающ|облегающ|приталенн",
        ("color", "bright"): r"ярк\w*|красн\w*|фукси\w*|желт\w*|жёлт\w*|розов\w*|оранжев\w*",
        ("color", "red"): r"красн\w*",
        ("pattern", "black_white_check"): r"ч[её]рно[- ]бел\w*\s+клет\w*",
        ("material_include", "cotton"): r"хлоп(?:ок|к\w*)|cotton\b",
        ("material_include", "wool"): r"шерст\w*|wool",
        ("context", "strict_office"): r"делов\w*|business|строг\w*",
    }
    if constraint.field == "item_type":
        if constraint.op == "eq":
            return query_type in compatible_types(constraint.value) and _type_asserted(text,query_type)
        return typ != constraint.value and query_type != constraint.value
    if constraint.field == "category":
        return item.category != constraint.value if constraint.op == "neq" else item.category == constraint.value
    if constraint.field == "material_exclude":
        # Positive searches need not repeat a negative fiber restriction; backend enforces it.
        fiber_pattern=r"шерст\w*|wool\b"
        return not any(_feature_assertions(value,fiber_pattern)[0] for value in (item.item_type.casefold(),text))
    if constraint.field == "heel" and _feature_assertions(text,r"(?:на|с)\s+(?:(?:низк|высок|устойчив)\w*\s+)?каблук\w*|шпильк\w*|танкетк\w*")[0]:
        return False
    if constraint.field == "brand":
        return _asserts(text,re.escape(str(constraint.value))+r"(?!\w)")
    if constraint.field == "length":
        matches,negative=_feature_assertions(text,r"длин\w*\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*см\b")
        return bool(matches) and not negative and all(float(m.group(1).replace(",","."))==constraint.value for m in matches)
    if isinstance(constraint.value, dict):
        if constraint.value.get("fiber")!="cotton":return False
        matches,negative=_feature_assertions(text,COTTON_FRACTION)
        return bool(matches) and not negative and all(float((m.group(1) or m.group(2)).replace(",","."))==constraint.value.get("percent") for m in matches)
    pattern = patterns.get((constraint.field, constraint.value))
    return bool(pattern and _asserts(text,pattern))


def validate_items(items: SearchItems, task, *, allow_style=False, iteration3_enabled=False, alternative_search_enabled=False) -> list[str]:
    issues=[]
    roles=[i.category for i in items.items]
    role_set=set(roles)
    if alternative_search_enabled:
        if any(roles.count(role) > (3 if role in {"top", "bottom", "shoes", "dress"} else 1) for role in role_set):
            issues.append("ALTERNATIVE_ROLE_LIMIT")
        queries = [(i.category, i.search_query.strip().casefold()) for i in items.items]
        if len(queries) != len(set(queries)):
            issues.append("DUPLICATE_QUERY")
        types_by_role = [(i.category, types_in(i.item_type) or (i.item_type.strip().casefold(),)) for i in items.items]
        if len(types_by_role) != len(set(types_by_role)):
            issues.append("DUPLICATE_ALTERNATIVE_TYPE")
    elif len(roles)!=len(role_set): issues.append("DUPLICATE_CATEGORY")
    core={"dress","shoes"} if "dress" in role_set else {"top","bottom","shoes"}
    if not core.issubset(role_set) or not role_set.issubset(core|{"outerwear","accessory"}):
        issues.append("PLAN_STRUCTURE")
    typed=[]
    for item in items.items:
        if not item.item_type.strip() or not item.search_query.strip():
            issues.append("BLANK_FIELD")
            continue
        text=item.item_type+" "+item.search_query
        issues.extend(_privacy_issues(text, task.budget_minor, allow_style=allow_style))
        if _QUERY_ALTERNATIVE.search(text.casefold()):
            issues.append("QUERY_ALTERNATIVE_UNSUPPORTED")
        if _POSTPOSED_OR_UNSCOPED_NEGATION.search(text.casefold()):
            issues.append("QUERY_NEGATION_UNRESOLVED")
        requested_brands={str(c.value).casefold() for c in task.constraints if c.field=="brand" and (not c.role or c.role==item.category)}
        if brands_in(text)-requested_brands or (re.search(r"\bбренд\w*\b",text,re.I) and not requested_brands):
            issues.append("UNREQUESTED_BRAND")
        lines=mentioned_product_lines(text)
        if lines-{task.target_line,"unisex"}:
            issues.append("TARGET_TEXT_CONFLICT")
        if task.target_line=="unisex" and lines-{"unisex"}:
            issues.append("TARGET_TEXT_CONFLICT")
        types=types_in(item.item_type)
        query_types=types_in(item.search_query)
        if len(types)!=1 or len(query_types)!=1 or (types and not (TYPE_ROLES[types[0]]==item.category or (iteration3_enabled and item.category=="outerwear" and types[0]=="shirt"))) or (types and query_types and query_types[0] not in compatible_types(types[0])):
            issues.append("TYPE_CATEGORY_MISMATCH")
            continue
        if not _type_asserted(item.item_type,types[0]) or not _type_asserted(item.search_query,query_types[0]):
            issues.append("QUERY_TYPE_NOT_AFFIRMED")
            continue
        typ=types[0];typed.append((item,typ))
    if len({typ for _,typ in typed})!=len(typed):issues.append("DUPLICATE_TYPE")
    for c in task.constraints:
        if not c.required:continue
        scoped=[(i,t) for i,t in typed if not c.role or i.category==c.role]
        if c.field=="fit_cut" and not c.role:
            scoped=[(i,t) for i,t in scoped if i.category in {"top","bottom","dress","outerwear"}]
        if c.op=="neq" or c.field=="material_exclude":
            ok=all(_constraint_text_present(c,i,t) for i,t in scoped)
        elif c.scope=="OUTFIT":
            ok=any(_constraint_text_present(c,i,t) for i,t in scoped)
        else:
            ok=bool(scoped) and all(_constraint_text_present(c,i,t) for i,t in scoped)
        if not ok:issues.append("CONSTRAINT_TRANSFER:"+c.id)
    return list(dict.fromkeys(issues))


@dataclass
class PlanValidation:
    raw_status: str
    effective_status: str
    issues: list[str]
    parsed_raw: dict | None
    effective: SearchItems | None
    manifest: PlanManifest | None
    allow_http: bool
    reason_code: str | None = None
    raw_source: str = "raw_text"
    diagnostics: tuple[str, ...] = ()
    repair: dict | None = None
    season_corrections: tuple[dict, ...] = ()
    review: dict | None = None
    alternative_completion: dict | None = None

    def record(self):
        record = {"raw_status":self.raw_status,"effective_status":self.effective_status,"issues":self.issues,
                "parsed_raw":self.parsed_raw,"effective":self.effective.model_dump() if self.effective else None,
                "manifest":self.manifest.record() if self.manifest else None,"allow_http":self.allow_http,
                "reason_code":self.reason_code,"raw_source":self.raw_source,"clean_version":CLEAN_VERSION,
                "diagnostics":list(self.diagnostics),"repair":self.repair}
        if self.season_corrections:
            record["season_corrections"] = list(self.season_corrections)
        if self.review is not None:
            record["review"] = self.review
        if self.alternative_completion is not None:
            record["alternative_completion"] = self.alternative_completion
        return record


@dataclass(frozen=True)
class PlanCompletion:
    original: StrictItems
    missing_categories: tuple[str, ...]
    category_corrections: dict[int, str]


def missing_plan_categories(raw, task, validation, *, open_query_types=False, iteration3_enabled=False):
    if task.precheck or any(issue!="PLAN_STRUCTURE" for issue in validation.issues):
        return None
    try:
        original=StrictItems.model_validate_json(raw) if isinstance(raw,str) else StrictItems.model_validate(raw.model_dump() if hasattr(raw,"model_dump") else raw)
    except (TypeError,ValueError,ValidationError):
        return None
    roles=[item.category for item in original.items]
    corrections={}
    if open_query_types:
        for index,item in enumerate(original.items):
            types=types_in(item.item_type); query_types=types_in(item.search_query)
            if len(types)!=1 or len(query_types)!=1 or query_types[0] not in compatible_types(types[0]):continue
            expected=TYPE_ROLES[types[0]]
            if iteration3_enabled and item.category=="outerwear" and types[0]=="shirt":continue
            if expected!=item.category and expected not in roles:
                corrections[index]=expected
                roles[index]=expected
    required_by_user={c.role for c in task.constraints if c.required and c.field=="item_type" and c.op=="eq" and c.role}
    required={"dress","shoes"} if "dress" in roles or "dress" in required_by_user else {"top","bottom","shoes"}
    required|=required_by_user
    if not set(roles).issubset(required|{"outerwear","accessory"}) or ({"dress"}&required and {"top","bottom"}&required):
        return None
    missing=tuple(role for role in ("dress","top","bottom","shoes","outerwear","accessory") if role in required and role not in roles)
    if not missing or len(original.items)+len(missing)>6:
        return None
    return PlanCompletion(original,missing,corrections)


def merge_completed_plan(completion: PlanCompletion, reply):
    """Keep every existing search phrase; accept only requested additions/corrections."""
    additions=[]
    originals=list(completion.original.items)
    expected_corrections=dict(completion.category_corrections)
    original_keys={(item.item_type,item.search_query):index for index,item in enumerate(originals)}
    if len(original_keys)!=len(originals):return None
    confirmed=set()
    for item in reply.items:
        index=original_keys.get((item.item_type,item.search_query))
        if index is not None:
            if index in confirmed:return None
            expected=expected_corrections.get(index,originals[index].category)
            if item.category!=expected:return None
            confirmed.add(index)
            originals[index]=item
        elif item.category in completion.missing_categories:
            additions.append(item)
        else:
            return None
    if not set(expected_corrections).issubset(confirmed):return None
    if len(additions)!=len(completion.missing_categories) or {i.category for i in additions}!=set(completion.missing_categories):
        return None
    return SearchItems(items=originals+additions)


def apply_requested_cotton_fraction(items, task):
    adjusted=[]
    for item in items.items:
        query=item.search_query
        if not query.strip():
            adjusted.append(item)
            continue
        for constraint in task.constraints:
            value=constraint.value
            if not (constraint.required and constraint.field=="material_include" and constraint.op=="eq" and
                    isinstance(value,dict) and value.get("fiber")=="cotton" and value.get("part")=="main"):
                continue
            if constraint.role and constraint.role!=item.category:continue
            if not constraint.role and item.category not in {"top","bottom","dress","outerwear"}:continue
            matches,negative=_feature_assertions(query.casefold(),COTTON_FRACTION)
            percent=value["percent"]
            if matches and not negative and all(float((m.group(1) or m.group(2)).replace(",","."))==percent for m in matches):
                continue
            query=re.sub(r"(?<!\w)(?:не\s+)?(?:из\s+)?"+COTTON_FRACTION," ",query,flags=re.I)
            if percent>0:
                query=re.sub(r"\bбез\s+хлоп(?:ка|к\w*)\b"," ",query,flags=re.I)
            query=clean_office_query(f"{query} {percent:g}% хлопка")
        adjusted.append(SearchItem(item_type=item.item_type,category=item.category,search_query=query))
    return SearchItems(items=adjusted)


def validate_plan(raw, task, *, cleaner: Callable[[str],str]=clean_office_query, raw_source="raw_text", diagnostic_constraint_transfer=False, clean_service_tokens=False, open_query_types=False, optional_cotton_fraction=False, localize_season=False, localize_style=False, season_relevance_enabled=False, iteration3_enabled=False, standalone_shirt_blouse_enabled=False, alternative_search_enabled=False) -> PlanValidation:
    if task.precheck:
        return PlanValidation("NOT_RUN","NOT_RUN",[],None,None,None,False,task.precheck.reason_code,raw_source)
    try:
        if isinstance(raw,str): raw=json.loads(raw)
        if isinstance(raw, SearchItems): raw=raw.model_dump()
        parsed=StrictItems.model_validate(raw,strict=True)
    except (ValueError,TypeError,ValidationError):
        return PlanValidation("FAIL","NOT_RUN",["PARSE_INVALID"],None,None,None,False,"PARSE_INVALID",raw_source)
    diagnostics=[]
    candidate=parsed
    raw_privacy=[]
    if clean_service_tokens:
        candidate=SearchItems(items=[SearchItem(item_type=clean_service_labels(i.item_type),category=i.category,
                                                search_query=clean_service_labels(i.search_query)) for i in parsed.items])
        if any(_CLEANABLE_SERVICE.search(i.item_type+" "+i.search_query) for i in parsed.items):
            diagnostics.append("SERVICE_TOKENS_CLEANED")
        raw_privacy=["RAW_PRIVACY"] if any("RAW_PRIVACY" in _privacy_issues(i.item_type+" "+i.search_query,task.budget_minor,allow_style=True) for i in parsed.items) else []
    if optional_cotton_fraction:
        enriched=apply_requested_cotton_fraction(candidate,task)
        if enriched!=candidate:
            diagnostics.append("USER_COTTON_PERCENT_APPLIED")
            candidate=enriched
    season_corrections = []
    if season_relevance_enabled:
        from app.services.marketplaces.season_relevance import normalize_search_season
        normalized = []
        for item in candidate.items:
            correction = normalize_search_season(item.search_query, task.season, item.category)
            if correction.query != item.search_query or correction.ambiguous_fragments:
                season_corrections.append({"category": item.category, **asdict(correction)})
                diagnostics.append(correction.reason)
            normalized.append(SearchItem(item_type=item.item_type, category=item.category, search_query=correction.query))
        candidate = SearchItems(items=normalized)
    if localize_season:
        localized=SearchItems(items=[SearchItem(item_type=i.item_type,category=i.category,search_query=localize_season_text(i.search_query)) for i in candidate.items])
        if localized!=candidate:
            diagnostics.append("SEASON_LOCALIZED")
            candidate=localized
    if localize_style:
        localized = SearchItems(items=[SearchItem(item_type=i.item_type, category=i.category,
                                                 search_query=localize_style_text(i.search_query)) for i in candidate.items])
        if localized != candidate:
            diagnostics.append("STYLE_LOCALIZED")
            candidate = localized
    def blocking_issues(items):
        issues=validate_items(items,task,allow_style=clean_service_tokens,iteration3_enabled=iteration3_enabled,alternative_search_enabled=alternative_search_enabled)
        if task.context_version == MODEL_CONTEXT_VERSION:
            semantic_diagnostics = {"QUERY_ALTERNATIVE_UNSUPPORTED", "QUERY_NEGATION_UNRESOLVED", "UNREQUESTED_BRAND"}
            diagnostics.extend(issue for issue in issues if issue in semantic_diagnostics)
            issues = [issue for issue in issues if issue not in semantic_diagnostics]
        if diagnostic_constraint_transfer:
            diagnostics.extend(issue for issue in issues if issue.startswith("CONSTRAINT_TRANSFER:"))
            issues=[issue for issue in issues if not issue.startswith("CONSTRAINT_TRANSFER:")]
        if open_query_types:
            type_diagnostics={"TYPE_CATEGORY_MISMATCH","QUERY_TYPE_NOT_AFFIRMED","DUPLICATE_TYPE"}
            diagnostics.extend(issue for issue in issues if issue in type_diagnostics)
            issues=[issue for issue in issues if issue not in type_diagnostics]
        return issues
    issues=list(dict.fromkeys(raw_privacy+blocking_issues(candidate)))
    if issues:
        # A failing raw object may contain personal data; keep only role/count metadata.
        summary={"items":[{"category":i.category} for i in parsed.items],"redacted":True}
        return PlanValidation("FAIL","NOT_RUN",issues,summary,None,None,False,
                              "TARGET_TEXT_CONFLICT" if "TARGET_TEXT_CONFLICT" in issues else "PLAN_INVALID",raw_source,tuple(dict.fromkeys(diagnostics)))
    cleaned=SearchItems(items=[SearchItem(item_type=i.item_type.strip(),category=i.category,search_query=cleaner(i.search_query)) for i in candidate.items])
    equivalent=all(clean_office_query(a.search_query).casefold()==clean_office_query(b.search_query).casefold() for a,b in zip(candidate.items,cleaned.items))
    issues=blocking_issues(cleaned)
    if not equivalent or issues:
        return PlanValidation("PASS","FAIL",[*([] if equivalent else ["CLEAN_SEMANTIC_LOSS"]),*issues],parsed.model_dump(),None,None,False,
                              "CLEAN_SEMANTIC_LOSS" if not equivalent else "PLAN_INVALID",raw_source,tuple(dict.fromkeys(diagnostics)))
    slots=[]
    for i in cleaned.items:
        types=types_in(i.item_type)
        query_types=types_in(i.search_query)
        recognized=(len(types)==1 and len(query_types)==1 and (TYPE_ROLES[types[0]]==i.category or (iteration3_enabled and i.category=="outerwear" and types[0]=="shirt")) and
                    query_types[0] in compatible_types(types[0]) and _type_asserted(i.item_type,types[0]) and
                    _type_asserted(i.search_query,query_types[0]))
        if open_query_types and not recognized:
            proposed_type=i.item_type
            allowed_types=tuple(typ for typ,role in TYPE_ROLES.items() if role==i.category)
        else:
            proposed_type=types[0]
            allowed_types=compatible_types(proposed_type)
        if alternative_search_enabled and len(types)==1 and TYPE_ROLES[types[0]]==i.category:
            proposed_type=types[0]
            allowed_types=compatible_types(proposed_type)
            if open_query_types and len(query_types)==1 and TYPE_ROLES[query_types[0]]==i.category:
                allowed_types=tuple(dict.fromkeys((*allowed_types, *compatible_types(query_types[0]))))
        if standalone_shirt_blouse_enabled and types==("shirt",):
            if i.category=="top":
                proposed_type="shirt"
                allowed_types=("shirt","blouse")
            elif iteration3_enabled and i.category=="outerwear":
                proposed_type="shirt"
                allowed_types=("shirt",)
        slots.append(Slot(i.category,i.category,proposed_type,allowed_types,i.search_query,
                          tuple(c.id for c in task.constraints if not c.role or c.role==i.category)))
    if alternative_search_enabled:
        grouped = {}
        for slot in slots:
            prior = grouped.get(slot.role_id)
            grouped[slot.role_id] = replace(prior, compatible_types=tuple(dict.fromkeys((*prior.compatible_types, *slot.compatible_types)))) if prior else slot
        slots = list(grouped.values())
    slots=tuple(slots)
    plan_parts = [task.task_id, TYPE_VERSION, CLEAN_VERSION, [s.__dict__ for s in slots]]
    if alternative_search_enabled:
        plan_parts.append(cleaned.model_dump())
    plan_id=digest(plan_parts)
    manifest=PlanManifest(plan_id,task.generation_id,task.task_id,task.context_version,CLEAN_VERSION,TYPE_VERSION,
                          "dress" if "dress" in {s.category for s in slots} else "split",slots)
    return PlanValidation("PASS","PASS",[],parsed.model_dump(),cleaned,manifest,True,None,raw_source,tuple(dict.fromkeys(diagnostics)),season_corrections=tuple(season_corrections))


def check_persisted_plan(task, items, record, *, diagnostic_constraint_transfer=False, clean_service_tokens=False, open_query_types=False, optional_cotton_fraction=False, localize_season=False, localize_style=False, season_relevance_enabled=False, iteration3_enabled=False, standalone_shirt_blouse_enabled=False, alternative_search_enabled=False):
    raw={"items":[{"item_type":i.item_type,"category":i.category,"search_query":i.search_query} for i in items]}
    checked=validate_plan(raw,task,raw_source="persisted",diagnostic_constraint_transfer=diagnostic_constraint_transfer,clean_service_tokens=clean_service_tokens,open_query_types=open_query_types,optional_cotton_fraction=optional_cotton_fraction,localize_season=localize_season,localize_style=localize_style,season_relevance_enabled=season_relevance_enabled,iteration3_enabled=iteration3_enabled,standalone_shirt_blouse_enabled=standalone_shirt_blouse_enabled,alternative_search_enabled=alternative_search_enabled)
    stored=(record or {}).get("plan",{}).get("manifest") or {}
    if not checked.allow_http or stored.get("plan_id") != checked.manifest.plan_id or (record or {}).get("task",{}).get("task_id")!=task.task_id:
        return None
    previous=(record or {}).get("plan",{})
    checked.repair=previous.get("repair")
    checked.review=previous.get("review")
    checked.alternative_completion=previous.get("alternative_completion")
    checked.diagnostics=tuple(dict.fromkeys((*previous.get("diagnostics",[]),*checked.diagnostics)))
    if previous.get("season_corrections"):
        checked.season_corrections=tuple(previous["season_corrections"])
        checked.parsed_raw=previous.get("parsed_raw")
    return checked
