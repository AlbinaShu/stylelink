"""Strict raw/effective plan validation, safe cleanup and immutable plan binding."""
from dataclasses import dataclass
import json
import re
from typing import Callable

from pydantic import ConfigDict, Field, ValidationError

from app.schemas.ai import SearchItem, SearchItems
from app.services.marketplaces.yandex_gender_registry import mentioned_product_lines
from app.services.office.context import TYPE_ROLES, brands_in, compatible_types, types_in
from app.services.office.contracts import CLEAN_VERSION, TYPE_VERSION, PlanManifest, Slot, blocked, digest


class StrictItem(SearchItem):
    model_config = ConfigDict(extra="forbid", strict=True)


class StrictItems(SearchItems):
    model_config = ConfigDict(extra="forbid", strict=True)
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
_DIMENSION = re.compile(r"\b\d+(?:[.,]\d+)?\s*см\b", re.I)
_PRODUCT_LENGTH = re.compile(r"\b(?:длин\w*|рукав\w*|высот\w*\s+(?:каблук\w*|подошв\w*))\s*[:=]?\s*\d+(?:[.,]\d+)?\s*см\b",re.I)


def clean_office_query(query: str) -> str:
    # Raw service fields and privacy violations are rejected, not repaired.
    return re.sub(r"\s+", " ", query).strip(" ,.;-")


def _privacy_issues(text: str, budget_minor=None) -> list[str]:
    issues = []
    if _PRIVACY.search(text) or any(not any(a.start() <= m.start() and a.end() >= m.end() for a in _PRODUCT_LENGTH.finditer(text)) for m in _DIMENSION.finditer(text)):
        issues.append("RAW_PRIVACY")
    if _PRICE.search(text):
        issues.append("RAW_PRICE")
    if _SERVICE.search(text):
        issues.append("RAW_SERVICE_TOKEN")
    numeric = _PRODUCT_LENGTH.sub("", text)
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
        ("heel", "flat"): r"без\s+каблук|плоск\w*\s+подошв|балетк|лофер|мокасин",
        ("fit_cut", "loose"): r"свободн\w*|оверсайз|oversize",
        ("fit_cut", "fitted"): r"прилегающ|облегающ|приталенн",
        ("color", "bright"): r"ярк\w*|красн\w*|фукси\w*|желт\w*|жёлт\w*|розов\w*|оранжев\w*",
        ("color", "red"): r"красн\w*",
        ("pattern", "black_white_check"): r"ч[её]рно[- ]бел\w*\s+клет\w*",
        ("material_include", "cotton"): r"хлоп\w*|cotton",
        ("material_include", "wool"): r"шерст\w*|wool",
        ("context", "strict_office"): r"делов\w*|business|строг\w*",
    }
    if constraint.field == "item_type":
        if constraint.op == "eq":
            return query_type in compatible_types(constraint.value)
        return typ != constraint.value and query_type != constraint.value
    if constraint.field == "category":
        return item.category != constraint.value if constraint.op == "neq" else item.category == constraint.value
    if constraint.field == "material_exclude":
        # Positive searches need not repeat a negative fiber restriction; backend enforces it.
        return not re.search(r"\bшерстян\w*|\b(?:из|с)\s+шерст\w*|\d+\s*%\s*шерст\w*", item.item_type.casefold()+" "+text)
    if constraint.field == "heel" and re.search(r"\b(?:на|с)\s+(?:(?:низк|высок|устойчив)\w*\s+)?каблук\w*|\bшпильк\w*|\bтанкетк\w*",text):
        return False
    if constraint.field == "brand":
        return bool(re.search(r"(?<!\w)"+re.escape(str(constraint.value))+r"(?!\w)",text,re.I))
    if constraint.field == "length":
        return any(float(m.group(1).replace(",",".")) == constraint.value for m in re.finditer(r"\bдлин\w*\s+(\d+(?:[.,]\d+)?)\s*см",text))
    if isinstance(constraint.value, dict):
        return bool(re.search(r"\b(?:100\s*%\s*хлоп\w*|хлоп\w*\s*100\s*%)",text)) if constraint.value.get("fiber")=="cotton" else False
    pattern = patterns.get((constraint.field, constraint.value))
    return bool(pattern and re.search(pattern,text))


def validate_items(items: SearchItems, task) -> list[str]:
    issues=[]
    roles=[i.category for i in items.items]
    role_set=set(roles)
    if len(roles)!=len(role_set): issues.append("DUPLICATE_CATEGORY")
    core={"dress","shoes"} if "dress" in role_set else {"top","bottom","shoes"}
    if not core.issubset(role_set) or not role_set.issubset(core|{"outerwear","accessory"}):
        issues.append("PLAN_STRUCTURE")
    typed=[]
    for item in items.items:
        if not item.item_type.strip() or not item.search_query.strip():
            issues.append("BLANK_FIELD")
            continue
        text=item.item_type+" "+item.search_query
        issues.extend(_privacy_issues(text, task.budget_minor))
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
        if len(types)!=1 or len(query_types)!=1 or (types and TYPE_ROLES[types[0]]!=item.category) or (types and query_types and query_types[0] not in compatible_types(types[0])):
            issues.append("TYPE_CATEGORY_MISMATCH")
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

    def record(self):
        return {"raw_status":self.raw_status,"effective_status":self.effective_status,"issues":self.issues,
                "parsed_raw":self.parsed_raw,"effective":self.effective.model_dump() if self.effective else None,
                "manifest":self.manifest.record() if self.manifest else None,"allow_http":self.allow_http,
                "reason_code":self.reason_code,"raw_source":self.raw_source,"clean_version":CLEAN_VERSION}


def validate_plan(raw, task, *, cleaner: Callable[[str],str]=clean_office_query, raw_source="raw_text") -> PlanValidation:
    if task.precheck:
        return PlanValidation("NOT_RUN","NOT_RUN",[],None,None,None,False,task.precheck.reason_code,raw_source)
    try:
        if isinstance(raw,str): raw=json.loads(raw)
        if isinstance(raw, SearchItems): raw=raw.model_dump()
        parsed=StrictItems.model_validate(raw,strict=True)
    except (ValueError,TypeError,ValidationError):
        return PlanValidation("FAIL","NOT_RUN",["PARSE_INVALID"],None,None,None,False,"PARSE_INVALID",raw_source)
    issues=validate_items(parsed,task)
    if issues:
        # A failing raw object may contain personal data; keep only role/count metadata.
        summary={"items":[{"category":i.category} for i in parsed.items],"redacted":True}
        return PlanValidation("FAIL","NOT_RUN",issues,summary,None,None,False,
                              "TARGET_TEXT_CONFLICT" if "TARGET_TEXT_CONFLICT" in issues else "PLAN_INVALID",raw_source)
    cleaned=SearchItems(items=[SearchItem(item_type=i.item_type.strip(),category=i.category,search_query=cleaner(i.search_query)) for i in parsed.items])
    equivalent=all(clean_office_query(a.search_query).casefold()==clean_office_query(b.search_query).casefold() for a,b in zip(parsed.items,cleaned.items))
    issues=validate_items(cleaned,task)
    if not equivalent or issues:
        return PlanValidation("PASS","FAIL",[*([] if equivalent else ["CLEAN_SEMANTIC_LOSS"]),*issues],parsed.model_dump(),None,None,False,
                              "CLEAN_SEMANTIC_LOSS" if not equivalent else "PLAN_INVALID",raw_source)
    slots=tuple(Slot(i.category,i.category,types_in(i.item_type)[0],compatible_types(types_in(i.item_type)[0]),i.search_query,
                     tuple(c.id for c in task.constraints if not c.role or c.role==i.category)) for i in cleaned.items)
    plan_id=digest([task.task_id,TYPE_VERSION,CLEAN_VERSION,[s.__dict__ for s in slots]])
    manifest=PlanManifest(plan_id,task.generation_id,task.task_id,task.context_version,CLEAN_VERSION,TYPE_VERSION,
                          "dress" if "dress" in {s.category for s in slots} else "split",slots)
    return PlanValidation("PASS","PASS",[],parsed.model_dump(),cleaned,manifest,True,None,raw_source)


def check_persisted_plan(task, items, record):
    raw={"items":[{"item_type":i.item_type,"category":i.category,"search_query":i.search_query} for i in items]}
    checked=validate_plan(raw,task,raw_source="persisted")
    stored=(record or {}).get("plan",{}).get("manifest") or {}
    if not checked.allow_http or stored.get("plan_id") != checked.manifest.plan_id or (record or {}).get("task",{}).get("task_id")!=task.task_id:
        return None
    return checked
