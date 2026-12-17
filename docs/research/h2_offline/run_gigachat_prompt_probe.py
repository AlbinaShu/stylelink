"""Run the fixed H2 prompt probe with GigaChat and its native strict schema."""

import argparse
import json
import ssl
import tempfile
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from time import monotonic

import certifi
from dotenv import dotenv_values
from gigachat import GigaChat, LengthFinishReasonError
from pydantic import ValidationError

from capture_gigachat import (
    AUTH_URL, BASE_URL, MODEL, OUTPUT_TOKEN_LIMIT, ROOT_FINGERPRINT, error_details, save_progress,
)
from pilot import HERE, SOURCE, generation_for, sha256
from plan import SearchPlan
from run_local_plan_probe import ProbeCase, inspect_plan, summarize


def run(root, out, resume):
    cases_bytes = (HERE / "local_probe_cases.json").read_bytes()
    cases = [ProbeCase.model_validate(case) for case in json.loads(cases_bytes)]
    if not cases or len({case.scenario_id for case in cases}) != len(cases):
        raise ValueError("Expected distinct H2 probe scenarios")
    root_pem = root.read_text(encoding="ascii")
    if sha256(ssl.PEM_cert_to_DER_cert(root_pem)) != ROOT_FINGERPRINT:
        raise ValueError("Unexpected provider trust-root fingerprint")
    config = dotenv_values(SOURCE / "backend/.env", interpolate=False)
    credentials = config.get("GIGACHAT_CREDENTIALS")
    if not credentials or config.get("GIGACHAT_MODEL") != MODEL:
        raise ValueError("GigaChat-2 credential is unavailable")
    prompts = {arm: (HERE / f"prompt_{arm}.txt").read_bytes() for arm in ("v2", "v3")}
    journal = {
        "status": "running", "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_model": MODEL, "sdk_version": version("gigachat"), "strict": True,
        "max_output_tokens": OUTPUT_TOKEN_LIMIT, "call_limit": len(cases) * 2,
        "cases_sha256": sha256(cases_bytes), "prompt_sha256": {a: sha256(p) for a, p in prompts.items()},
        "search_schema_sha256": sha256(json.dumps(SearchPlan.model_json_schema(), sort_keys=True).encode()),
        "attempts": [], "comparisons": [],
    }
    if resume:
        prior = json.loads(out.read_bytes())
        fixed_keys = ("requested_model", "sdk_version", "strict", "max_output_tokens", "call_limit",
                      "cases_sha256", "prompt_sha256", "search_schema_sha256")
        if (any(prior.get(key) != journal[key] for key in fixed_keys) or prior["status"] != "stopped"
                or prior.get("error", {}).get("error") != "LengthFinishReasonError"):
            raise ValueError("The previous capture cannot be resumed after this stop")
        journal = prior
        failure = journal.pop("error")
        last = journal["attempts"][-1]
        row = journal["comparisons"][-1]
        if (last.get("http_status") != 200 or last["scenario_id"] != row["scenario_id"]
                or last["arm"] in row["plans"] or any(last[key] != failure[key] for key in ("scenario_id", "arm"))):
            raise ValueError("The recorded truncated response does not match the resume point")
        row["plans"][last["arm"]] = {"status": "invalid_schema", "raw": "", **failure}
        journal["status"] = "running"
    elif out.exists():
        raise FileExistsError(out)
    save_progress(out, journal)
    current = {}

    def record_request(request):
        if request.method != "POST" or str(request.url) != f"{BASE_URL}/chat/completions":
            raise RuntimeError("Unexpected SDK request URL")
        payload = json.loads(request.content)
        if payload["model"] != MODEL or payload["max_tokens"] != OUTPUT_TOKEN_LIMIT:
            raise RuntimeError("Unexpected model or generation limit")
        if len(journal["attempts"]) >= journal["call_limit"]:
            raise RuntimeError("Generation limit reached")
        journal["attempts"].append(dict(current))
        save_progress(out, journal)

    def record_response(response):
        journal["attempts"][-1]["http_status"] = response.status_code

    with tempfile.TemporaryDirectory(prefix="stylelink-gigachat-ca-") as temporary:
        bundle = Path(temporary) / "ca.pem"
        bundle.write_bytes(Path(certifi.where()).read_bytes() + b"\n" + root_pem.encode("ascii"))
        context = ssl.create_default_context(cafile=str(bundle))
        with GigaChat(
            credentials=credentials, scope=config.get("GIGACHAT_SCOPE") or "GIGACHAT_API_PERS",
            base_url=BASE_URL, auth_url=AUTH_URL, model=MODEL, verify_ssl_certs=True,
            ssl_context=context, ca_bundle_file=str(bundle), max_retries=0, timeout=30,
        ) as client:
            client._client.event_hooks["request"].append(record_request)
            client._client.event_hooks["response"].append(record_response)
            for index, case in enumerate(cases):
                if index == len(journal["comparisons"]):
                    journal["comparisons"].append({
                        "scenario_id": case.scenario_id, "expected_category": case.category,
                        "expected_prohibitions": len(case.forbidden),
                        "expected_or_groups": len(case.alternatives), "plans": {},
                    })
                row = journal["comparisons"][index]
                if row["scenario_id"] != case.scenario_id:
                    raise ValueError("Unexpected scenario in previous capture")
                rendered = json.dumps(generation_for(case.model_dump()), ensure_ascii=False)
                arms = ("v2", "v3") if index % 2 == 0 else ("v3", "v2")
                for arm in arms:
                    if arm in row["plans"]:
                        continue
                    current = {"scenario_id": case.scenario_id, "arm": arm}
                    prompt = prompts[arm].decode().replace("{{generation_json}}", rendered)
                    payload = {
                        "model": MODEL, "max_tokens": OUTPUT_TOKEN_LIMIT,
                        "messages": [{"role": "user", "content": prompt}],
                    }
                    started = monotonic()
                    try:
                        completion, result = client.chat_parse(payload, response_format=SearchPlan, strict=True)
                    except LengthFinishReasonError as error:
                        completion = error.completion
                        checked = {
                            "status": "invalid_schema", "raw": "", "error": type(error).__name__,
                            "response_model": completion.model,
                            "usage": completion.usage.model_dump() if completion.usage else None,
                        }
                    except json.JSONDecodeError as error:
                        checked = {"status": "invalid_schema", "raw": error.doc, "error": type(error).__name__}
                    except ValidationError as error:
                        checked = {"status": "invalid_schema", "raw": "", **error_details(error, credentials)}
                    except Exception as error:
                        journal["status"] = "stopped"
                        journal["error"] = current | error_details(error, credentials)
                        save_progress(out, journal)
                        print(f"{case.scenario_id} {arm}: {type(error).__name__}", flush=True)
                        return 1
                    else:
                        raw = result.model_dump_json()
                        checked = {
                            **inspect_plan(raw, case), "raw": raw, "response_model": completion.model,
                            "usage": completion.usage.model_dump() if completion.usage else None,
                        }
                    row["plans"][arm] = checked | {"seconds": round(monotonic() - started, 3)}
                    save_progress(out, journal)
                    print(f"{case.scenario_id} {arm}: {checked['status']}", flush=True)
    journal["summary"] = summarize(journal["comparisons"])
    journal["status"] = "completed"
    save_progress(out, journal)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true", help="Continue after a logged truncated response")
    args = parser.parse_args()
    raise SystemExit(run(args.root, args.out, args.resume))
