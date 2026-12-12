#!/usr/bin/env python3
"""Fine-tune a four-class review classifier on frozen AI StyleLink folds."""

import argparse
import csv
import json
import random
from collections import Counter
from pathlib import Path
from time import perf_counter

from review_data import (
    FILES, FOLDS, LABELS, THRESHOLD, attach_folds, evaluate, load_audit, load_development, sha256, text_for_model,
)


MODEL_ID = "DeepPavlov/rubert-base-cased"
MODEL_REVISION = "4036cab694767a299f2b9e6492909664d9414229"
WEIGHTS_SHA256 = "e5691c9cb13c98d396ae2e584f4d01a098fc9416a882425ece4359b807730890"
TRAIN = {"seed": 42, "epochs": 2, "batch_size": 8, "max_length": 256, "learning_rate": 2e-5, "weight_decay": 0.01}
LABEL_TO_ID = {label: index for index, label in enumerate(LABELS)}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_predictions(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def stamp_files(folder):
    return {path.name: sha256(path) for path in sorted(folder.iterdir()) if path.is_file()}


def set_seed(seed):
    import torch

    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
        torch.backends.cudnn.benchmark = False


def select_device(requested):
    import torch

    accelerated = {"cuda": torch.cuda.is_available(), "mps": torch.backends.mps.is_available()}
    if requested == "auto":
        for device, available in accelerated.items():
            if available:
                return device
        raise ValueError("No CUDA or MPS. Use an approved GPU runtime, or explicitly pass --device cpu.")
    if requested != "cpu" and not accelerated[requested]:
        raise ValueError(f"Requested device {requested} is not available")
    return requested


def checkpoint_directory(args):
    if args.checkpoint:
        path = args.checkpoint
    else:
        from huggingface_hub import snapshot_download

        path = Path(snapshot_download(
            MODEL_ID, revision=MODEL_REVISION, local_files_only=not args.allow_download,
            allow_patterns=["config.json", "vocab.txt", "tokenizer_config.json", "special_tokens_map.json", "pytorch_model.bin"],
        ))
    if sha256(path / "pytorch_model.bin") != WEIGHTS_SHA256:
        raise ValueError("Base model does not match the official pinned DeepPavlov weights")
    return path


def batch_inputs(tokenizer, rows, max_length, device):
    return tokenizer(
        [text_for_model(row) for row in rows], padding=True, truncation=True,
        max_length=max_length, return_tensors="pt",
        pad_to_multiple_of=16 if device == "mps" else None,
    ).to(device)


def fit(model_factory, tokenizer, rows, device, params):
    import torch

    set_seed(params["seed"])
    model = model_factory().to(device)
    for parameter in model.parameters():
        parameter.requires_grad_(True)
    if device == "mps":
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    optimizer = torch.optim.AdamW(model.parameters(), lr=params["learning_rate"], weight_decay=params["weight_decay"])
    counts = Counter(row["fit_label"] for row in rows)
    if set(counts) != set(LABELS):
        raise ValueError("Every training split must contain all four classes")
    weights = torch.tensor([len(rows) / (len(LABELS) * counts[label]) for label in LABELS], device=device)
    loss_fn = torch.nn.CrossEntropyLoss(weight=weights)
    model.train()
    shuffled = list(rows)
    rng = random.Random(params["seed"])
    for epoch in range(1, params["epochs"] + 1):
        started = perf_counter()
        rng.shuffle(shuffled)
        for start in range(0, len(shuffled), params["batch_size"]):
            batch = shuffled[start : start + params["batch_size"]]
            inputs = batch_inputs(tokenizer, batch, params["max_length"], device)
            labels = torch.tensor([LABEL_TO_ID[row["fit_label"]] for row in batch], device=device)
            optimizer.zero_grad(set_to_none=True)
            loss = loss_fn(model(**inputs).logits, labels)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            del loss, inputs, labels
            if device == "mps" and start % (10 * params["batch_size"]) == 0:
                torch.mps.empty_cache()
            optimizer.step()
        print(f"Epoch {epoch}/{params['epochs']}: {perf_counter() - started:.1f} s", flush=True)
    return model


def predict(model, tokenizer, rows, device, params):
    import torch

    result = []
    model.eval()
    with torch.inference_mode():
        for start in range(0, len(rows), params["batch_size"]):
            batch = rows[start : start + params["batch_size"]]
            inputs = batch_inputs(tokenizer, batch, params["max_length"], device)
            probabilities = model(**inputs).logits.softmax(dim=1).cpu().tolist()
            for row, probs in zip(batch, probabilities):
                winner = max(range(len(LABELS)), key=probs.__getitem__)
                group = {key: row[key] for key in ("item_group_id", "fold_id", "product_id", "selection_stratum") if key in row}
                result.append({
                    "review_id": row["review_id"], **group,
                    "gold_fit_label": row["fit_label"], "predicted_fit_label": LABELS[winner],
                    "confidence": probs[winner], **{f"prob_{label}": probs[i] for i, label in enumerate(LABELS)},
                })
    return result


def cross_validate(factory, tokenizer, rows, baseline, device, params):
    predictions = []
    fold_metrics = {}
    for fold in FOLDS:
        train = [row for row in rows if row["fold_id"] != fold]
        held_out = [row for row in rows if row["fold_id"] == fold]
        print(f"Fold {fold}/{len(FOLDS)}: {len(train)} train, {len(held_out)} held out", flush=True)
        model = fit(factory, tokenizer, train, device, params)
        fold_predictions = predict(model, tokenizer, held_out, device, params)
        predictions.extend(fold_predictions)
        fold_metrics[fold] = {"RuBERT": evaluate(fold_predictions), "B2": evaluate([row for row in baseline if int(row["fold_id"]) == fold])}
        del model
    summary = {"RuBERT": evaluate(predictions), "B2": evaluate(baseline), "by_fold": fold_metrics}
    return predictions, summary


def development_summary(rows, baseline):
    return {"rows": len(rows), "groups": len({row["item_group_id"] for row in rows}),
            "fold_rows": dict(sorted(Counter(row["fold_id"] for row in rows).items())), "B2": evaluate(baseline)}


def run_training(args):
    import sklearn
    import torch
    import transformers
    from transformers import AutoTokenizer, BertForSequenceClassification

    rows, baseline = load_development(args)
    device = select_device(args.device)
    print(f"Validated {len(rows)} Wildberries reviews, device: {device}. Loading the pinned checkpoint.", flush=True)
    checkpoint = checkpoint_directory(args)
    source_files = stamp_files(checkpoint)
    tokenizer = AutoTokenizer.from_pretrained(checkpoint, local_files_only=True, trust_remote_code=False)

    def factory():
        return BertForSequenceClassification.from_pretrained(
            checkpoint, local_files_only=True, use_safetensors=False, weights_only=True,
            id2label=dict(enumerate(LABELS)), label2id=LABEL_TO_ID, num_labels=len(LABELS),
        )

    started = perf_counter()
    args.output.mkdir(parents=True, exist_ok=False)
    predictions, summary = cross_validate(factory, tokenizer, rows, baseline, device, TRAIN)
    write_predictions(args.output / "rubert_oof_predictions.csv", predictions)
    write_json(args.output / "wb_development_metrics.json", summary)
    # Freeze the candidate independently of Yandex audit, after fitting the predetermined recipe on all WB Gold.
    print(f"Fitting the final model on all {len(rows)} Wildberries reviews", flush=True)
    final_model = fit(factory, tokenizer, rows, device, TRAIN)
    frozen_dir = args.output / "frozen_model"
    final_model.save_pretrained(frozen_dir)
    tokenizer.save_pretrained(frozen_dir)
    write_json(args.output / "freeze_manifest.json", {
        "status": "completed_frozen_official_rubert", "checkpoint": MODEL_ID, "checkpoint_revision": MODEL_REVISION,
        "checkpoint_files_sha256": source_files, "parameters": TRAIN, "threshold": THRESHOLD, "device": device,
        "gradient_checkpointing": device == "mps", "pad_to_multiple_of": 16 if device == "mps" else None,
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__, "sklearn": sklearn.__version__},
        "input_sha256": {name: FILES[name][1] for name in ("gold", "folds", "b2_oof")},
        "frozen_files_sha256": stamp_files(frozen_dir), "training_seconds": perf_counter() - started,
    })
    print(f"Completed five held-out WB folds and froze RuBERT in {args.output}")


def validate_freeze(run_dir):
    manifest = json.loads((run_dir / "freeze_manifest.json").read_text(encoding="utf-8"))
    if (
        manifest["status"] != "completed_frozen_official_rubert"
        or manifest["checkpoint"] != MODEL_ID or manifest["checkpoint_revision"] != MODEL_REVISION
        or manifest["parameters"] != TRAIN or manifest["threshold"] != THRESHOLD
        or manifest["input_sha256"] != {name: FILES[name][1] for name in ("gold", "folds", "b2_oof")}
        or manifest["checkpoint_files_sha256"].get("pytorch_model.bin") != WEIGHTS_SHA256
        or manifest["frozen_files_sha256"] != stamp_files(run_dir / "frozen_model")
    ):
        raise ValueError("Audit requires the complete frozen official RuBERT run with matching hashes")
    return manifest


def run_external_audit(args):
    from transformers import AutoTokenizer, BertForSequenceClassification

    manifest = validate_freeze(args.run_dir)  # Verify the model before reading a single external label.
    audit_dir = args.run_dir / "yandex_audit"
    if audit_dir.exists():
        raise ValueError(f"This frozen run already has an external audit directory: {audit_dir}")
    rows, baseline = load_audit(args)
    device = select_device(args.device)
    frozen = args.run_dir / "frozen_model"
    model = BertForSequenceClassification.from_pretrained(
        frozen, local_files_only=True, use_safetensors=True, disable_mmap=device == "cpu",
    ).to(device)
    tokenizer = AutoTokenizer.from_pretrained(frozen, local_files_only=True, trust_remote_code=False)
    predictions = predict(model, tokenizer, rows, device, manifest["parameters"])
    summary = {"RuBERT": evaluate(predictions), "B2": evaluate(baseline), "by_stratum": {}}
    for stratum in sorted({row["selection_stratum"] for row in rows}):
        summary["by_stratum"][stratum] = {
            name: evaluate([row for row in results if row["selection_stratum"] == stratum])
            for name, results in (("RuBERT", predictions), ("B2", baseline))
        }
    summary["freeze_manifest_sha256"] = sha256(args.run_dir / "freeze_manifest.json")
    summary["input_sha256"] = {name: FILES[name][1] for name in ("audit", "b2_audit")}
    audit_dir.mkdir(exist_ok=False)
    write_predictions(audit_dir / "rubert_predictions.csv", predictions)
    write_json(audit_dir / "metrics.json", summary)
    print(f"External audit saved to {audit_dir}")


def smoke():
    from tempfile import TemporaryDirectory

    import torch
    from transformers import AutoTokenizer, BertConfig, BertForSequenceClassification, BertTokenizer

    torch.set_num_threads(1)
    words = ["сидит", "подошло", "жмет", "просторно"]
    vocab = {token: i for i, token in enumerate(["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", *words])}
    tokenizer = BertTokenizer(vocab=vocab)
    params = {**TRAIN, "epochs": 1, "max_length": 16}

    def tiny_model():
        return BertForSequenceClassification(BertConfig(
            vocab_size=len(vocab), hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
            intermediate_size=24, num_labels=len(LABELS),
        ))

    gold = [{"review_id": f"{fold}-{index}", "item_group_id": str(fold),
             "review_text": words[index], "fit_label": label}
            for fold in FOLDS for index, label in enumerate(LABELS)]
    assignments = [{"review_id": row["review_id"], "item_group_id": row["item_group_id"],
                    "fold_id": row["item_group_id"]} for row in gold]
    rows = attach_folds(gold, assignments)
    fake_baseline = [{"fold_id": row["fold_id"], "gold_fit_label": row["fit_label"],
                      "predicted_fit_label": "no_signal", "confidence": 1.0} for row in rows]
    predictions, summary = cross_validate(tiny_model, tokenizer, rows, fake_baseline, "cpu", params)
    if len({row["review_id"] for row in predictions}) != len(rows) or len(summary["by_fold"]) != len(FOLDS):
        raise AssertionError("Expected one held-out prediction per synthetic review")
    with TemporaryDirectory() as output:
        candidate = fit(tiny_model, tokenizer, rows, "cpu", params)
        candidate.save_pretrained(output)
        tokenizer.save_pretrained(output)
        frozen = BertForSequenceClassification.from_pretrained(output, local_files_only=True, use_safetensors=True)
        frozen_tokenizer = AutoTokenizer.from_pretrained(output, local_files_only=True, trust_remote_code=False)
        if predict(candidate, tokenizer, rows, "cpu", params) != predict(frozen, frozen_tokenizer, rows, "cpu", params):
            raise AssertionError("Expected identical predictions after saving and reopening a frozen checkpoint")
    print("PASS: five group folds, 20 OOF synthetic predictions and safe checkpoint reload")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    check = commands.add_parser("validate", help="Verify only WB Gold, folds and the cached B2 comparison")
    train = commands.add_parser("train", help="Run all five WB folds and freeze the final candidate")
    for command in (check, train):
        for name in ("gold", "folds", "b2-oof"):
            command.add_argument(f"--{name}", type=Path)
    train.add_argument("--output", type=Path, required=True)
    train.add_argument("--checkpoint", type=Path)
    train.add_argument("--allow-download", action="store_true", help="Allow loading the pinned public model, ~714 MB")
    audit = commands.add_parser("audit", help="Evaluate the verified frozen candidate once on Yandex")
    audit.add_argument("--run-dir", type=Path, required=True)
    audit.add_argument("--audit", type=Path)
    audit.add_argument("--b2-audit", type=Path)
    for command in (train, audit):
        command.add_argument("--device", default="auto", choices=("auto", "cuda", "mps", "cpu"))
    commands.add_parser("smoke", help="Run the same fold procedure on a tiny synthetic BERT")
    args = parser.parse_args()
    try:
        if args.mode == "validate":
            print(json.dumps(development_summary(*load_development(args)), indent=2, allow_nan=False))
        elif args.mode == "train":
            run_training(args)
        elif args.mode == "audit":
            run_external_audit(args)
        else:
            smoke()
    except (OSError, KeyError, ValueError) as error:
        parser.exit(2, f"Input error: {error}\n")


if __name__ == "__main__":
    main()
