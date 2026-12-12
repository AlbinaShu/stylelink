"""Capture the fixed H2 pilot, or replay A and capture a newer B only."""

import argparse
import ast
import json
import re
import ssl
import tempfile
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from time import monotonic

import certifi
from dotenv import dotenv_values
from gigachat import GigaChat
from pydantic import ValidationError

from pilot import BASELINE, DEFAULT_PROMPT, HERE, SOURCE, BaselinePlan, RecordedPlans, index_by_id, prepare, sha256, write_json
from plan import SearchPlan


MODEL = "GigaChat-2"
LIMIT = 20
OUTPUT_TOKEN_LIMIT = 1400
ROOT_FINGERPRINT = "d26d2d0231b7c39f92cc738512ba54103519e4405d68b5bd703e9788ca8ecf31"
BASE_URL = "https://api.giga.chat/v1"
AUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"


def load_baseline_cleaner(source: str):
    function = next(
        node for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name == "clean_search_query"
    )
    namespace = {"re": re}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(BASELINE), "exec"), namespace)
    return namespace["clean_search_query"]


def save_progress(out: Path, data: dict) -> None:
    pending = out.with_suffix(".tmp")
    write_json(pending, data)
    pending.replace(out)


def error_details(error, credentials: str) -> dict:
    details = {"error": type(error).__name__}
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        details["status_code"] = status
    if isinstance(error, ValidationError):
        details["validation_errors"] = [
            {"type": item["type"], "loc": item["loc"]}
            for item in error.errors(include_input=False, include_context=False, include_url=False)
        ]
    provider_body = getattr(error, "content", None)
    if status in {400, 422} and isinstance(provider_body, bytes):
        try:
            message = json.loads(provider_body).get("message", "")
        except (ValueError, AttributeError):
            message = ""
        if isinstance(message, str) and message:
            safe_message = message.replace(credentials, "[redacted]")
            safe_message = re.sub(r"(?i)\b(Basic|Bearer)\s+\S+", r"\1 [redacted]", safe_message)
            details["provider_message"] = safe_message[:500]
    return details


def reuse_baseline(cases: list[dict], packet: dict, prior_requests: Path, prior_plans: Path) -> tuple[dict, dict]:
    prior_packet = prior_requests.read_bytes()
    original = json.loads(prior_packet)
    pairs = prior_plans.read_bytes()
    recorded = RecordedPlans.model_validate_json(pairs)
    if original != prepare(cases) or recorded.model != MODEL or recorded.request_sha256 != sha256(prior_packet):
        raise ValueError("Прежний пакет A/B v1 и сохранённые планы не совпадают.")
    if original["schemas"] != packet["schemas"] or original["structured_template_sha256"] == packet["structured_template_sha256"]:
        raise ValueError("Для прогона только B нужен новый шаблон с прежними схемами.")
    old_rows = [(row["scenario_id"], row["baseline"]) for row in original["scenarios"]]
    new_rows = [(row["scenario_id"], row["baseline"]) for row in packet["scenarios"]]
    if old_rows != new_rows:
        raise ValueError("Входы A отличаются от первоначального пакета.")
    records = index_by_id(recorded.scenarios, {case["scenario_id"] for case in cases})
    baselines = {scenario_id: pair.baseline.model_dump() for scenario_id, pair in records.items()}
    return baselines, {"prior_requests_sha256": sha256(prior_packet), "prior_recorded_plans_sha256": sha256(pairs)}


def capture(args: argparse.Namespace) -> int:
    request_bytes = args.requests.read_bytes()
    packet = json.loads(request_bytes)
    cases = json.loads((HERE / "pilot_cases.json").read_bytes())
    if packet != prepare(cases, args.structured_prompt) or len(cases) * 2 != LIMIT:
        raise ValueError("Согласованный пакет из десяти синтетических сценариев изменился.")
    reused_baselines = {}
    provenance = None
    call_limit = LIMIT
    if args.reuse_baseline:
        reused_baselines, provenance = reuse_baseline(cases, packet, *args.reuse_baseline)
        call_limit = len(cases)
    elif args.structured_prompt != DEFAULT_PROMPT:
        raise ValueError("Для отличного от v1 структурированного промпта укажите сохранённые ответы A.")
    cleaner = load_baseline_cleaner(BASELINE.read_text(encoding="utf-8")) if provenance is None else None

    config = dotenv_values(SOURCE / "backend/.env", interpolate=False)
    credentials = config.get("GIGACHAT_CREDENTIALS")
    if not credentials or config.get("GIGACHAT_MODEL") != MODEL:
        raise ValueError("В backend/.env требуются настроенный доступ и модель GigaChat-2.")
    scope = config.get("GIGACHAT_SCOPE") or "GIGACHAT_API_PERS"

    public_root = args.root.read_text(encoding="ascii")
    if sha256(ssl.PEM_cert_to_DER_cert(public_root)) != ROOT_FINGERPRINT:
        raise ValueError("Отпечаток публичного корневого сертификата отличается.")
    args.out.mkdir(exist_ok=False)
    journal_path = args.out / "generation_journal.json"
    journal = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_model": MODEL,
        "package": "GigaChat",
        "sdk_version": version("gigachat"),
        "request_limit": call_limit,
        "output_token_limit_per_generation": OUTPUT_TOKEN_LIMIT,
        "strict_schema": True,
        "request_sha256": sha256(request_bytes),
        "structured_template_sha256": packet["structured_template_sha256"],
        "baseline_reused_from": provenance,
        "wire_attempts": [],
        "results": [],
    }
    save_progress(journal_path, journal)
    records = []
    current = {}

    def limit_requests(request):
        if request.method != "POST" or str(request.url) != f"{BASE_URL}/chat/completions":
            raise RuntimeError("Запрещённый URL SDK.")
        payload = json.loads(request.content)
        if payload["model"] != MODEL or payload["max_tokens"] != OUTPUT_TOKEN_LIMIT:
            raise RuntimeError("Запрошенная модель или лимит изменились.")
        attempts = journal["wire_attempts"]
        if len(attempts) >= call_limit:
            raise RuntimeError("Достигнут общий лимит генераций.")
        attempts.append(current | {"attempt": len(attempts) + 1})
        save_progress(journal_path, journal)

    def save_status(response):
        journal["wire_attempts"][-1]["http_status"] = response.status_code

    with tempfile.TemporaryDirectory(prefix="stylelink-h2-tls-") as temporary:
        ca_path = Path(temporary) / "combined-ca.pem"
        ca_path.write_bytes(Path(certifi.where()).read_bytes() + b"\n" + public_root.encode("ascii"))
        context = ssl.create_default_context(cafile=str(ca_path))
        with GigaChat(
            base_url=BASE_URL, auth_url=AUTH_URL, credentials=credentials, scope=scope,
            model=MODEL, verify_ssl_certs=True, ssl_context=context, ca_bundle_file=str(ca_path),
            max_retries=0, timeout=30,
        ) as client:
            client._client.event_hooks["request"].append(limit_requests)
            client._client.event_hooks["response"].append(save_status)
            for index, pair in enumerate(packet["scenarios"]):
                scenario = {"scenario_id": pair["scenario_id"]}
                arms = ("baseline", "structured") if index % 2 == 0 else ("structured", "baseline")
                if provenance is not None:
                    scenario["baseline"] = reused_baselines[pair["scenario_id"]]
                    arms = ("structured",)
                for arm in arms:
                    current = {"scenario_id": pair["scenario_id"], "arm": arm}
                    schema = BaselinePlan if arm == "baseline" else SearchPlan
                    payload = {
                        "model": MODEL, "max_tokens": OUTPUT_TOKEN_LIMIT,
                        "messages": [{"role": "user", "content": pair[arm]}],
                    }
                    start = monotonic()
                    try:
                        completion, result = client.chat_parse(payload, response_format=schema, strict=True)
                        parsed = result.model_dump()
                        if arm == "baseline":
                            for item in parsed["items"]:
                                item["search_query"] = cleaner(item["search_query"])
                        scenario[arm] = parsed
                    except Exception as error:
                        journal["results"].append(current | error_details(error, credentials))
                        save_progress(journal_path, journal)
                        print(f"Остановлено на {pair['scenario_id']}/{arm}: {type(error).__name__}.", flush=True)
                        return 1
                    usage = completion.usage.model_dump() if completion.usage else None
                    journal["results"].append(current | {
                        "requested_model": MODEL, "response_model": completion.model,
                        "duration_seconds": round(monotonic() - start, 3), "usage": usage,
                        "response": result.model_dump(),
                    })
                    save_progress(journal_path, journal)
                    print(f"{pair['scenario_id']}/{arm}: схема проверена.", flush=True)
                records.append(scenario)

    write_json(args.out / "plans.json", {"model": MODEL, "request_sha256": sha256(request_bytes), "scenarios": records})
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", required=True, type=Path)
    parser.add_argument("--structured-prompt", type=Path, default=DEFAULT_PROMPT)
    parser.add_argument("--reuse-baseline", nargs=2, type=Path, metavar=("PRIOR_REQUESTS", "PRIOR_PLANS"))
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--approved-provider-calls", required=True, action="store_true")
    args = parser.parse_args()
    try:
        return capture(args)
    except Exception as error:
        if type(error) in {ValueError, FileExistsError, FileNotFoundError}:
            parser.error(str(error))
        parser.error(f"Подготовка не удалась: {type(error).__name__}")


if __name__ == "__main__":
    raise SystemExit(main())
