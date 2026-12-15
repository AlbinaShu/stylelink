"""Compare H2 prompts with one cached local instruction checkpoint."""

import argparse
import json
import platform
import re
from pathlib import Path
from time import perf_counter

from pydantic import ValidationError

from constraint_replay import ConstraintCase, diagnose
from pilot import HERE, generation_for, sha256, write_json
from plan import SearchPlan


class ProbeCase(ConstraintCase):
    text: str
    gender: str | None


def json_text(raw: str) -> str:
    stripped = raw.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", stripped, re.IGNORECASE | re.DOTALL)
    return fence[1] if fence else stripped


def has_json_object(raw: str) -> bool:
    try:
        return isinstance(json.loads(json_text(raw)), dict)
    except ValueError:
        return False


def inspect_plan(raw: str, case: ProbeCase) -> dict:
    try:
        plan = SearchPlan.model_validate_json(json_text(raw))
    except ValidationError as error:
        return {
            "status": "invalid_schema",
            "errors": [{"type": row["type"], "loc": row["loc"]} for row in error.errors(include_input=False)],
        }
    item = next((item for item in plan.items if item.category == case.category), None)
    if item is None:
        return {"status": "missing_category"}
    return {"status": "checked", **diagnose(item, case)}


def summarize(comparisons: list[dict]) -> dict:
    summary = {}
    for arm in ("v2", "v3"):
        results = [row["plans"][arm] for row in comparisons]
        prohibitions = [item for result in results for item in result.get("forbidden", [])]
        alternatives = [item for result in results for item in result.get("alternatives", [])]
        summary[arm] = {
            "scenarios": len(results),
            "json_objects": sum(has_json_object(result["raw"]) for result in results),
            "valid_schema": sum(result["status"] != "invalid_schema" for result in results),
            "target_category": sum(result["status"] == "checked" for result in results),
            "forbidden_recorded": sum(item["recorded"] for item in prohibitions),
            "forbidden_without_positive_conflict": sum(
                item["recorded"] and not item["positive_conflicts"] and not item["misplaced_negations"]
                for item in prohibitions
            ),
            "expected_prohibitions": sum(row["expected_prohibitions"] for row in comparisons),
            "or_correct": sum(item["correct"] for item in alternatives),
            "expected_or_groups": sum(row["expected_or_groups"] for row in comparisons),
        }
    return summary


def generate(model, tokenizer, prompt: str, max_new_tokens: int, device: str) -> tuple[str, int, float]:
    import torch

    tokens = tokenizer.apply_chat_template(
        [{"role": "user", "content": prompt}], tokenize=True, add_generation_prompt=True,
        return_dict=True, return_tensors="pt", enable_thinking=False,
    ).to(device)
    started = perf_counter()
    with torch.inference_mode():
        ids = model.generate(**tokens, do_sample=False, max_new_tokens=max_new_tokens)
    answer_ids = ids[0, tokens["input_ids"].shape[1]:]
    return tokenizer.decode(answer_ids, skip_special_tokens=True), len(answer_ids), perf_counter() - started


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--model-label", default="Qwen/Qwen3.5-0.8B")
    parser.add_argument("--cases", type=Path, default=HERE / "local_probe_cases.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-new-tokens", type=int, default=320)
    parser.add_argument("--device", choices=("cpu", "mps", "cuda"), default="cpu")
    parser.add_argument("--threads", type=int, default=3)
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"Output already exists: {args.out}")
    if args.max_new_tokens < 1 or args.threads < 1 or not args.checkpoint.is_dir():
        parser.error("Expected a local checkpoint directory and positive token/thread limits.")

    import torch
    import transformers
    from transformers import AutoModelForImageTextToText, AutoTokenizer

    if args.device == "cpu":
        torch.set_num_threads(args.threads)

    raw_cases = args.cases.read_bytes()
    cases = [ProbeCase.model_validate(case) for case in json.loads(raw_cases)]
    if not cases or len({case.scenario_id for case in cases}) != len(cases):
        parser.error("Expected nonempty cases with distinct scenario IDs.")
    prompts = {arm: (HERE / f"prompt_{arm}.txt").read_text(encoding="utf-8") for arm in ("v2", "v3")}
    schema = json.dumps(SearchPlan.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
    suffix = f"\nОбщая JSON Schema ответа:\n{schema}\nВерни один JSON-объект по схеме."
    tokenizer = AutoTokenizer.from_pretrained(args.checkpoint, local_files_only=True)
    options = {"local_files_only": True, "dtype": torch.float32 if args.device == "cpu" else torch.float16}
    if args.device == "cpu" and platform.system() == "Darwin":
        options["disable_mmap"] = True
    model = AutoModelForImageTextToText.from_pretrained(args.checkpoint, **options).to(args.device).eval()

    report = {
        "status": "running", "model": args.model_label, "local_snapshot": args.checkpoint.name,
        "device": args.device, "torch": torch.__version__, "transformers": transformers.__version__,
        "do_sample": False, "max_new_tokens": args.max_new_tokens,
        "cases_sha256": sha256(raw_cases), "schema_suffix_sha256": sha256(suffix.encode("utf-8")),
        "prompt_sha256": {arm: sha256(value.encode("utf-8")) for arm, value in prompts.items()},
        "comparisons": [],
    }
    for index, case in enumerate(cases):
        rendered_case = json.dumps(generation_for(case.model_dump()), ensure_ascii=False)
        row = {
            "scenario_id": case.scenario_id, "expected_category": case.category,
            "expected_prohibitions": len(case.forbidden), "expected_or_groups": len(case.alternatives), "plans": {},
        }
        for arm in (("v2", "v3") if index % 2 == 0 else ("v3", "v2")):
            prompt = prompts[arm].replace("{{generation_json}}", rendered_case) + suffix
            raw, count, elapsed = generate(model, tokenizer, prompt, args.max_new_tokens, args.device)
            checked = inspect_plan(raw, case)
            row["plans"][arm] = {
                **checked, "output_tokens": count, "seconds": round(elapsed, 2), "raw": raw,
            }
            print(f"{case.scenario_id} {arm}: {checked['status']}, {count} tokens, {elapsed:.1f} s", flush=True)
        report["comparisons"].append(row)
        draft = args.out.with_suffix(".tmp")
        write_json(draft, report)
        draft.replace(args.out)
    report["status"] = "completed"
    report["summary"] = summarize(report["comparisons"])
    write_json(draft, report)
    draft.replace(args.out)


if __name__ == "__main__":
    main()
