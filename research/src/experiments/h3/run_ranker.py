"""Run FashionCLIP 80/20 or a VLM on a fixed set of complete outfit candidates."""

import argparse
import hashlib
import json
import re
import sys
from inspect import signature
from itertools import combinations
from pathlib import Path
from string import ascii_uppercase
from time import perf_counter

import torch
from PIL import Image, ImageOps


FASHIONCLIP_MODEL = "patrickjohncyh/fashion-clip"
FASHIONCLIP_REVISION = "7e3ba62ce16b379a1ab479346b66f192e76f51b7"
OUTFIT_RUBRIC = {
    "request_match": (
        "How well do the selected pieces fit the request? "
        "0 = clearly unsuitable, 1 = partly suitable or uncertain, 2 = clearly suitable."
    ),
    "compatibility": (
        "How well do the selected pieces work together as one outfit? "
        "0 = conflicting, 1 = acceptable but questionable, 2 = clearly coherent."
    ),
}


def model_loading_options(device):
    from transformers import PreTrainedModel

    if sys.platform == "darwin" and device == "cpu" and "disable_mmap" in signature(PreTrainedModel.from_pretrained).parameters:
        return {"disable_mmap": True}
    return {}


def open_photo(root, item):
    image_path = (root / item["image"]).resolve()
    if not image_path.is_relative_to(root):
        raise ValueError(f"Фото вне папки пакета: {item['image']}")
    with Image.open(image_path) as image:
        return ImageOps.exif_transpose(image).convert("RGB")


def similarities(vectors, query, candidates):
    def cosine(left, right):
        return min(1.0, max(0.0, (float(left @ right) + 1.0) / 2.0))

    scores = {}
    for candidate in candidates:
        items = [vectors[item["product_id"]] for item in candidate["items"]]
        relevance = sum(cosine(item, query) for item in items) / len(items)
        item_pairs = list(combinations(items, 2))
        pair_score = sum(cosine(left, right) for left, right in item_pairs) / max(1, len(item_pairs))
        scores[candidate["outfit_id"]] = 0.8 * relevance + 0.2 * pair_score
    return scores


class FashionClip:
    def __init__(self, checkpoint, options, device):
        from transformers import CLIPModel, CLIPProcessor

        self.processor = CLIPProcessor.from_pretrained(checkpoint, **options)
        self.model = CLIPModel.from_pretrained(checkpoint, **options, **model_loading_options(device)).to(device).eval()
        self.device = device

    def choose(self, case, root):
        text = case["scenario"].get("request_en", case["scenario"]["request"])
        if not text.strip() or re.search(r"[А-Яа-яЁё]", text):
            raise ValueError("Для FashionCLIP добавьте зафиксированный английский перевод request_en.")
        outfits = case["outfits"]
        products = {item["product_id"]: item for outfit in outfits for item in outfit["items"]}
        query_inputs = self.processor(text=[text], truncation=True, max_length=77, return_tensors="pt")
        image_inputs = self.processor(images=[open_photo(root, item) for item in products.values()], return_tensors="pt")
        with torch.inference_mode():
            text_features = self.model.get_text_features(**query_inputs.to(self.device))
            image_features = self.model.get_image_features(**image_inputs.to(self.device))
        query = torch.nn.functional.normalize(getattr(text_features, "pooler_output", text_features), dim=-1)[0].cpu()
        images = torch.nn.functional.normalize(getattr(image_features, "pooler_output", image_features), dim=-1).cpu()
        scores = similarities(dict(zip(products, images, strict=True)), query, outfits)
        chosen = max(outfits, key=lambda outfit: (scores[outfit["outfit_id"]], len(outfit["items"])))
        return {"status": "chosen", "outfit_id": chosen["outfit_id"], "scores": scores}


def contact_sheet(root, items):
    tile = 256
    board = Image.new("RGB", (tile * len(items), tile), "white")
    for index, item in enumerate(items):
        image = open_photo(root, item)
        image.thumbnail((tile, tile))
        board.paste(image, (tile * index + (tile - image.width) // 2, (tile - image.height) // 2))
    return board


def read_choice(raw, choices):
    cleaned = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL)
    try:
        payload = json.loads(fenced.group(1) if fenced else cleaned)
    except ValueError:
        return "invalid_format", None
    if not isinstance(payload, dict) or set(payload) != {"outfit_id"}:
        return "invalid_format", None
    choice = payload["outfit_id"]
    if choice is None:
        return "abstain", None
    if not isinstance(choice, str) or choice not in choices:
        return "unknown_id", None
    return "chosen", choice


class VisionRanker:
    def __init__(self, checkpoint, options, device, answer_protocol):
        from transformers import AutoModelForImageTextToText, AutoProcessor

        self.processor = AutoProcessor.from_pretrained(checkpoint, **options)
        dtype = torch.float32 if device == "cpu" else torch.float16
        if device == "cuda" and torch.cuda.is_bf16_supported():
            dtype = torch.bfloat16
        self.model = AutoModelForImageTextToText.from_pretrained(
            checkpoint, **options, dtype=dtype, **model_loading_options(device),
        ).to(device).eval()
        self.device = device
        self.dtype = dtype
        self.answer_protocol = answer_protocol

    def model_inputs(self, content):
        return self.processor.apply_chat_template(
            [{"role": "user", "content": content}], add_generation_prompt=True,
            tokenize=True, return_dict=True, return_tensors="pt", enable_thinking=False,
        ).to(self.device, self.dtype)

    def prepare_inputs(self, case, root):
        outfits = case["outfits"]
        request = case["scenario"]["request"]
        instruction = (
            "Choose one outfit that best fits the request and whose pieces work together. "
            "Each image shows a complete outfit, with its ID immediately before it. "
            'Return only a JSON object {"outfit_id":"ID"}. Use {"outfit_id":null} if none works.\n'
            f"Request: {request}"
        )
        labels = {}
        if self.answer_protocol == "choice_logits":
            instruction = (
                "Choose the complete outfit that fits the request and whose pieces work together. "
                f"Request: {request}"
            )
            labels = {ascii_uppercase[index]: outfit["outfit_id"] for index, outfit in enumerate(outfits)}
            labels["N"] = None
        content = [{"type": "text", "text": instruction}]
        for index, outfit in enumerate(outfits):
            name = f"Option {ascii_uppercase[index]}" if labels else f"Outfit ID: {outfit['outfit_id']}"
            content.append({"type": "text", "text": name})
            content.append({"type": "image", "image": contact_sheet(root, outfit["items"])})
        if labels:
            choices = ", ".join(label for label in labels if label != "N")
            options = choices.rsplit(", ", 1)
            content.append({
                "type": "text",
                "text": f"Which option is best? Answer {', or '.join(options)}. If no outfit works, answer N.",
            })
        return self.model_inputs(content), labels

    def label_probabilities(self, inputs, labels):
        encodings = [self.processor.tokenizer.encode(label, add_special_tokens=False) for label in labels]
        if not all(len(encoding) == 1 for encoding in encodings):
            raise ValueError("Для выбранной модели код каждой метки должен занимать один токен.")
        token_ids = [encoding[0] for encoding in encodings]
        if len(set(token_ids)) != len(labels):
            raise ValueError("Токены допустимых вариантов должны различаться.")
        with torch.inference_mode():
            logits = self.model(**inputs, logits_to_keep=1, use_cache=False).logits[0, -1, token_ids].float().cpu()
        return dict(zip(labels, logits.softmax(dim=0).tolist(), strict=True))

    def score_choices(self, inputs, labels):
        scores = self.label_probabilities(inputs, labels)
        choice = max(scores, key=scores.get)
        return {
            "status": "chosen" if labels[choice] is not None else "abstain",
            "outfit_id": labels[choice], "label": choice,
            "relative_scores": scores,
        }

    def score_each_outfit(self, case, root):
        request = case["scenario"]["request"]
        details = {}
        for outfit in case["outfits"]:
            items = outfit["items"]
            tile_labels = ", ".join(item["category"] for item in items)
            image = contact_sheet(root, items)
            common = [
                {"type": "text", "text": (
                    "Evaluate one outfit using the pictured pieces. Items are left to right: "
                    f"{tile_labels}. Ignore extra items visible in the product photos. Request: {request}"
                )},
                {"type": "image", "image": image},
            ]
            ratings = {}
            for name, criterion in OUTFIT_RUBRIC.items():
                instruction = f"{criterion} Reply with exactly one digit: 0, 1, or 2."
                inputs = self.model_inputs(common + [{"type": "text", "text": instruction}])
                probabilities = self.label_probabilities(inputs, ("0", "1", "2"))
                expected_grade = sum(int(label) * value for label, value in probabilities.items())
                ratings[name] = {"expected_grade": expected_grade, "label_probabilities": probabilities}
            score = min(rating["expected_grade"] for rating in ratings.values())
            details[outfit["outfit_id"]] = {"score": score, **ratings}

        chosen = min(
            case["outfits"],
            key=lambda outfit: (
                -details[outfit["outfit_id"]]["score"],
                tuple(sorted(item["product_id"] for item in outfit["items"])),
            ),
        )["outfit_id"]
        return {"status": "chosen", "outfit_id": chosen, "per_outfit_scores": details}

    def choose(self, case, root):
        if self.answer_protocol == "independent_rubric":
            return self.score_each_outfit(case, root)
        inputs, labels = self.prepare_inputs(case, root)
        if labels:
            return self.score_choices(inputs, labels)
        with torch.inference_mode():
            output = self.model.generate(**inputs, max_new_tokens=60, do_sample=False)
        raw = self.processor.decode(output[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True)
        status, choice = read_choice(raw, {outfit["outfit_id"] for outfit in case["outfits"]})
        return {"status": status, "outfit_id": choice, "raw_output": raw}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pack", type=Path)
    cli.add_argument("--mode", choices=("fashionclip", "vlm"), required=True)
    cli.add_argument("--model")
    cli.add_argument("--revision")
    cli.add_argument("--answer-protocol", choices=("json", "choice_logits", "independent_rubric"), default="json")
    cli.add_argument("--cache", type=Path)
    cli.add_argument("--device", default="cpu", choices=("cpu", "cuda", "mps"))
    cli.add_argument("--download", action="store_true", help="Allow model downloads from Hugging Face")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    checkpoint = args.model or FASHIONCLIP_MODEL
    if args.mode == "vlm" and not args.model:
        cli.error("Передайте --model для VLM.")
    revision = args.revision or (FASHIONCLIP_REVISION if checkpoint == FASHIONCLIP_MODEL else None)
    if args.device == "cpu":
        torch.set_num_threads(2)
    options = {"local_files_only": not args.download, "revision": revision, "cache_dir": args.cache}
    pack_bytes = args.pack.read_bytes()
    pack = json.loads(pack_bytes)
    root = args.pack.resolve().parent
    for name, expected in pack.get("image_sha256", {}).items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Контрольная сумма фото не совпадает: {name}")
    started = perf_counter()
    if args.mode == "fashionclip":
        ranker = FashionClip(checkpoint, options, args.device)
    else:
        ranker = VisionRanker(checkpoint, options, args.device, args.answer_protocol)
    load_seconds = perf_counter() - started
    choices = []
    for case in pack["cases"]:
        started = perf_counter()
        result = ranker.choose(case, root)
        choices.append({"scenario_id": case["scenario"]["id"], **result, "seconds": round(perf_counter() - started, 3)})
    output = {
        "snapshot_id": pack["snapshot_id"], "seed": pack["seed"], "method": args.mode,
        "pack_sha256": hashlib.sha256(pack_bytes).hexdigest(),
        "model": checkpoint, "revision": getattr(ranker.model.config, "_commit_hash", None) or revision,
        "device": args.device, "load_seconds": round(load_seconds, 3), "choices": choices,
    }
    if args.mode == "vlm":
        output["answer_protocol"] = args.answer_protocol
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
