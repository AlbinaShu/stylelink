"""Prepare paired prompts, replay captured plans, and export blind annotation."""

import argparse
import ast
import csv
import hashlib
import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from evaluate import Card, top_five
from plan import Category, Phrase, SearchPlan, StrictModel, build_query


HERE = Path(__file__).resolve().parent
DEFAULT_PROMPT = HERE / "prompt.txt"
SOURCE = HERE.parents[2]
BASELINE = SOURCE / "backend/app/services/gigachat.py"
ARCHIVE = SOURCE / "research/data/raw/wildberries/2026-09-12/products.jsonl"
LIMIT = 20
SUBJECTS = {
    "top": {"Футболки", "Рубашки", "Свитеры", "Кофты", "Свитшоты", "Кардиганы"},
    "bottom": {"Брюки", "Джинсы", "Юбки"},
    "dress": {"Платья"},
    "outerwear": {"Пиджаки", "Куртки", "Плащи", "Пальто"},
    "shoes": {"Кроссовки", "Ботинки"},
    "accessory": {"Рюкзаки"},
}


class BaselineItem(StrictModel):
    item_type: str
    category: Category
    search_query: str


class BaselinePlan(StrictModel):
    items: list[BaselineItem] = Field(min_length=1, max_length=6)


class PlanPair(StrictModel):
    scenario_id: Phrase
    baseline: BaselinePlan
    structured: SearchPlan


class RecordedPlans(StrictModel):
    model: Phrase
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    scenarios: list[PlanPair]


class Product(Card):
    title: str
    subject: str
    description: str = ""
    price_rub: float | None = None
    sizes: list[str] = Field(default_factory=list)
    available: bool | None = None
    image_urls: list[str] = Field(default_factory=list)


class CapturedRanking(StrictModel):
    query: str | None
    products: list[Product] = Field(max_length=LIMIT)


class CapturedPair(StrictModel):
    scenario_id: Phrase
    baseline: CapturedRanking
    structured: CapturedRanking


class CapturedSearch(StrictModel):
    provider: Phrase
    snapshot_id: Phrase
    region: Phrase
    sorting: Phrase
    recorded_at: Phrase
    scenarios: list[CapturedPair]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def generation_for(case: dict) -> dict:
    return {
        "prompt": case["text"], "gender": case["gender"], "occasion": None,
        "style": None, "season": None, "budget": None, "height": None,
        "weight": None, "chest": None, "waist": None, "hips": None,
    }


def render_baseline(source: str, generation: dict) -> str:
    """Read the product prompt's two template pieces without importing the backend."""
    tree = ast.parse(source)
    system_text = next(
        ast.literal_eval(statement.value) for statement in tree.body
        if isinstance(statement, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "SEARCH_ITEMS_SYSTEM_PROMPT" for target in statement.targets)
    )
    service = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "GigaChatService")
    method = next(node for node in service.body if isinstance(node, ast.FunctionDef) and node.name == "build_search_items_prompt")
    if len(method.body) != 1 or not isinstance(method.body[0], ast.Return) or not isinstance(method.body[0].value, ast.JoinedStr):
        raise ValueError("Формат baseline-промпта изменился. Обновите функцию чтения шаблона.")
    substitutions = {"SEARCH_ITEMS_SYSTEM_PROMPT": system_text}
    for field, value in generation.items():
        for fallback in ("не указан", "не указано", "нет"):
            substitutions[f"generation.{field} or {fallback!r}"] = value or fallback
            substitutions[f"generation.{field} if generation.{field} is not None else {fallback!r}"] = value if value is not None else fallback
    return "".join(
        node.value if isinstance(node, ast.Constant) else str(substitutions[ast.unparse(node.value)])
        for node in method.body[0].value.values
    )


def prepare(cases: list[dict], structured_prompt: Path = DEFAULT_PROMPT) -> dict:
    source = BASELINE.read_text(encoding="utf-8")
    template = structured_prompt.read_text(encoding="utf-8")
    if template.count("{{generation_json}}") != 1:
        raise ValueError("Шаблон B должен содержать один блок {{generation_json}}.")
    return {
        "scenario_origin": "synthetic_development",
        "baseline_source_sha256": sha256(source.encode()),
        "structured_template_sha256": sha256(template.encode()),
        "schemas": {"baseline": BaselinePlan.model_json_schema(), "structured": SearchPlan.model_json_schema()},
        "scenarios": [
            {
                "scenario_id": case["scenario_id"],
                "baseline": render_baseline(source, generation_for(case)),
                "structured": template.replace("{{generation_json}}", json.dumps(generation_for(case), ensure_ascii=False)),
            }
            for case in cases
        ],
    }


def mock_plans(cases: list[dict]) -> list[PlanPair]:
    return [PlanPair.model_validate({
        "scenario_id": case["scenario_id"],
        "baseline": {"items": [{
            "item_type": case["item_type"], "category": case["category"], "search_query": case["item_type"],
        }]},
        "structured": {"items": [{
            "item_type": case["item_type"], "category": case["category"], "occasion": case.get("occasion"),
            "style": None, "season": case.get("season"), "required_features": [
                {"attribute": attribute, "values": values} for attribute, *values in case["features"]
            ],
            "preferred_features": [], "forbidden": case["forbidden"],
            "size": case["size"], "max_price_rub": case["max_price_rub"],
        }]},
    }) for case in cases]


def select_queries(pair: PlanPair, category: Category) -> dict[str, str | None]:
    baseline = next((item.search_query.strip() for item in pair.baseline.items if item.category == category), None)
    item = next((item for item in pair.structured.items if item.category == category), None)
    return {"baseline": baseline or None, "structured": build_query(item) if item else None}


def index_by_id(rows: list, expected: set[str]) -> dict:
    indexed = {row.scenario_id: row for row in rows}
    if len(rows) != len(indexed) or indexed.keys() != expected:
        raise ValueError("Нужна одна пара на каждый подготовленный scenario_id.")
    return indexed


def words(text: str) -> set[str]:
    return set(re.findall(r"[а-яa-z0-9]+", text.casefold().replace("ё", "е")))


def archive_search(catalog: list[dict], query: str | None, case: dict) -> list[Product]:
    if query is None:
        return []
    matching = []
    query_tokens = words(query)
    for entry in catalog:
        if entry["subject"] not in SUBJECTS[case["category"]]:
            continue
        title_score = len(query_tokens & words(entry["name"]))
        description_score = len(query_tokens & words(entry["description"]))
        if title_score or description_score:
            matching.append((title_score, description_score, entry))
    matching.sort(key=lambda hit: (-hit[0], -hit[1], hit[2]["nm_id"]))
    return [archive_card(entry, case["size"]) for _, _, entry in matching[:LIMIT]]


def archive_card(entry: dict, size: str | None) -> Product:
    raw_size = size.split(" ", 1)[-1] if size else None
    sizes = [str(option["display_size"]) for option in entry["sizes"] if option["stock_quantity"] > 0]
    matches = [option for option in entry["sizes"] if option["stock_quantity"] > 0 and (raw_size is None or option["display_size"] == raw_size)]
    prices = [option["price_rub"] for option in matches if option["price_rub"] is not None]
    return Product(
        product_id=str(entry["nm_id"]), title=entry["name"], subject=entry["subject"],
        price_rub=min(prices, default=None), sizes=sorted(set(sizes)), available=bool(matches) if entry["sizes"] else None,
        description=entry["description"], image_urls=entry["image_urls"][:2],
    )


def filter_products(products: list[Product], case: dict, archive_mode: bool) -> tuple[list[Product], dict[str, int]]:
    included = []
    rejected = {reason: 0 for reason in ("availability", "size", "price")}
    size = case["size"]
    if size and archive_mode:
        size = size.split(" ", 1)[-1]
    for product in products:
        if product.available is False:
            rejected["availability"] += 1
        elif size and product.sizes and size not in product.sizes:
            rejected["size"] += 1
        elif product.price_rub is not None and product.price_rub > case["max_price_rub"]:
            rejected["price"] += 1
        else:
            included.append(product)
    return included, rejected


def export_annotations(case: dict, ranked: dict[str, list[Product]], seed: int) -> tuple[list[dict], dict]:
    key_map = {product.key: product for products in ranked.values() for product in products}
    pooled = sorted(key_map.values(), key=lambda product: (product.product_id, product.variant_id or ""))
    random.Random(f"{seed}:{case['scenario_id']}").shuffle(pooled)
    rows = []
    mapping = {}
    for n, product in enumerate(pooled, start=1):
        blind_id = f"{case['scenario_id']}-{n:02d}"
        mapping[blind_id] = {"product_id": product.product_id, "variant_id": product.variant_id}
        rows.append({
            "blind_id": blind_id, "scenario_id": case["scenario_id"], "query_text": case["text"],
            "title": product.title, "subject": product.subject, "description": product.description,
            "price_rub": product.price_rub, "available": product.available, "sizes": ", ".join(product.sizes),
            "image_urls": " ".join(product.image_urls), "relevance": "", "reason": "",
        })
    return rows, mapping


def safe_cell(value: object) -> object:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def run_pilot(args: argparse.Namespace, cases: list[dict]) -> None:
    packet = args.requests.read_bytes()
    packet_data = json.loads(packet)
    if packet_data != prepare(cases, getattr(args, "structured_prompt", DEFAULT_PROMPT)):
        raise ValueError("Пакет запросов отличается от текущих промптов или сценариев. Зафиксируйте ту же версию.")
    expected = {case["scenario_id"] for case in cases}
    if args.mock:
        plans = index_by_id(mock_plans(cases), expected)
        plans_source = {"origin": "hand_authored_mock", "model": None}
    else:
        response_data = args.responses.read_bytes()
        recorded = RecordedPlans.model_validate_json(response_data)
        if recorded.request_sha256 != sha256(packet):
            raise ValueError("Сохранённые ответы относятся к другому пакету запросов.")
        plans = index_by_id(recorded.scenarios, expected)
        plans_source = {"origin": "recorded_gigachat", "model": recorded.model, "sha256": sha256(response_data)}

    if args.recorded_search:
        search_data = args.recorded_search.read_bytes()
        capture = CapturedSearch.model_validate_json(search_data)
        captures = index_by_id(capture.scenarios, expected)
        source = capture.model_dump(exclude={"scenarios"}) | {"origin": "recorded_provider", "sha256": sha256(search_data)}
        catalog = None
    else:
        source_bytes = args.catalog.read_bytes()
        catalog = [json.loads(line) for line in source_bytes.splitlines() if line.strip()]
        source = {
            "origin": "local_wb_archive_lexical", "sha256": sha256(source_bytes), "card_count": len(catalog),
            "sorting": "matching_title_words, matching_description_words, product_id",
        }

    journal = []
    blind_rows = []
    blind_key = {}
    for case in cases:
        case_id = case["scenario_id"]
        pair = plans[case_id]
        queries = select_queries(pair, case["category"])
        ranked = {}
        retrieval = {}
        for arm, query in queries.items():
            if catalog is not None:
                products = archive_search(catalog, query, case)
            else:
                recorded_list = getattr(captures[case_id], arm)
                if recorded_list.query != query or (query is None and recorded_list.products):
                    raise ValueError(f"Поисковый снимок не соответствует строке {case_id}/{arm}.")
                products = recorded_list.products
            filtered, rejected = filter_products(products, case, catalog is not None)
            ranked[arm] = top_five(filtered)
            retrieval[arm] = {
                "query": query, "status": "no_target_query" if query is None else "searched",
                "raw": [product.model_dump() for product in products],
                "filtered": [product.key for product in filtered], "rejected": rejected,
                "top_five": [product.key for product in ranked[arm]],
            }
        rows, mapping = export_annotations(case, ranked, args.seed)
        blind_rows.extend(rows)
        blind_key.update(mapping)
        journal.append({"scenario_id": case_id, "category": case["category"], "size": case["size"], "max_price_rub": case["max_price_rub"], "plans": pair.model_dump(), "retrieval": retrieval})

    output = args.out
    output.mkdir(parents=True, exist_ok=False)
    private = output / "private"
    private.mkdir()
    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(), "requests_sha256": sha256(packet),
        "plans_source": plans_source, "search_source": source, "seed": args.seed, "limit": LIMIT,
        "scenario_count": len(journal), "annotation_rows": len(blind_rows),
        "empty_lists": {arm: sum(not row["retrieval"][arm]["top_five"] for row in journal) for arm in ("baseline", "structured")},
        "live_calls": 0,
    }
    write_json(private / "journal.json", {"manifest": manifest, "scenarios": journal})
    write_json(private / "blind_key.json", blind_key)
    columns = ["blind_id", "scenario_id", "query_text", "title", "subject", "description", "price_rub", "available", "sizes", "image_urls", "relevance", "reason"]
    with (output / "blind_annotation.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=columns)
        writer.writeheader()
        writer.writerows({key: safe_cell(value) for key, value in row.items()} for row in blind_rows)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


def assemble_assessment(run: Path, annotated: Path) -> dict:
    key = json.loads((run / "private/blind_key.json").read_text(encoding="utf-8"))
    journal = json.loads((run / "private/journal.json").read_text(encoding="utf-8"))
    labels = {}
    with annotated.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            blind_id = row["blind_id"]
            if blind_id in labels or blind_id not in key or row["relevance"].strip() not in {"0", "1", "2"}:
                raise ValueError(f"Нужна одна согласованная оценка 0/1/2 для {blind_id}.")
            labels[blind_id] = int(row["relevance"].strip())
    if labels.keys() != key.keys():
        raise ValueError("В таблице отсутствуют оценки для части карточек.")
    scenarios = []
    for row in journal["scenarios"]:
        scenario_id = row["scenario_id"]
        cards = {
            arm: [{"product_id": product_id, "variant_id": variant_id} for product_id, variant_id in record["top_five"]]
            for arm, record in row["retrieval"].items()
        }
        scenario_labels = [key[blind_id] | {"relevance": score} for blind_id, score in labels.items() if blind_id.rsplit("-", 1)[0] == scenario_id]
        scenarios.append({"scenario_id": scenario_id, **cards, "labels": scenario_labels})
    return {"scenarios": scenarios}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    prepare_cli = subcommands.add_parser("prepare", help="Save prompts and schemas for all ten cases")
    prepare_cli.add_argument("--out", required=True, type=Path)
    prepare_cli.add_argument("--structured-prompt", type=Path, default=DEFAULT_PROMPT)
    run_cli = subcommands.add_parser("run", help="Replay plans and produce blind annotation")
    run_cli.add_argument("--requests", required=True, type=Path)
    run_cli.add_argument("--out", required=True, type=Path)
    run_cli.add_argument("--structured-prompt", type=Path, default=DEFAULT_PROMPT)
    run_cli.add_argument("--seed", type=int, default=1920)
    plans = run_cli.add_mutually_exclusive_group(required=True)
    plans.add_argument("--mock", action="store_true", help="Use hand-authored replies for the smoke test")
    plans.add_argument("--responses", type=Path, help="Use recorded GigaChat responses")
    search = run_cli.add_mutually_exclusive_group()
    search.add_argument("--catalog", type=Path, default=ARCHIVE, help="Search a local Wildberries product archive")
    search.add_argument("--recorded-search", type=Path, help="Replay captured ordered provider responses")
    assemble_cli = subcommands.add_parser("assemble", help="Convert agreed blind labels into evaluator input")
    assemble_cli.add_argument("--run", required=True, type=Path)
    assemble_cli.add_argument("--labels", required=True, type=Path)
    assemble_cli.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        cases = json.loads((HERE / "pilot_cases.json").read_text(encoding="utf-8"))
        if args.action == "prepare":
            if args.out.exists():
                raise ValueError(f"Файл уже существует: {args.out}")
            write_json(args.out, prepare(cases, args.structured_prompt))
        elif args.action == "assemble":
            if args.out.exists():
                raise ValueError(f"Файл уже существует: {args.out}")
            write_json(args.out, assemble_assessment(args.run, args.labels))
        else:
            if args.mock and args.recorded_search:
                raise ValueError("Записанные ответы каталога требуют записанных планов GigaChat.")
            run_pilot(args, cases)
    except (OSError, ValidationError, ValueError, KeyError, StopIteration) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
