"""Run the existing FashionCLIP implementation with local archived photo bytes only."""
import argparse
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import stand


def run_ml(run):
    private = run / "private"
    manifest = stand.read(private / "manifest.json")
    if manifest["hashes"] != stand.source_hashes():
        raise RuntimeError("Frozen source changed")
    cache = stand.ROOT.parent / "stylelink-office-ab/research/office_prompt_ab/runs/model_cache"
    os.environ.update({"HF_HOME": str(cache.resolve()), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                       "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1", "FIT_MODEL_BACKEND": "b2",
                       "STYLELINK_OFFICE_ML_TRACE_DIR": str(private / "ml_trace")})
    sys.path.insert(0, str(stand.ROOT / "ml"))
    from PIL import Image
    from app import model_runtime
    from app.outfits import create_outfits
    from app.schemas import OutfitRequest

    photos = stand.read(private / "photo_map.json")
    for value in photos.values():
        file = private / value["file"]
        if not file.resolve().is_relative_to(private.resolve()) or stand.sha(file) != value["sha256"]:
            raise ValueError("Archived image hash mismatch")

    def local_image(url):
        row = photos.get(url)
        if row is None:
            return None
        Image.MAX_IMAGE_PIXELS = 20_000_000
        try:
            with Image.open(private / row["file"]) as image:
                image.thumbnail((1024, 1024))
                return image.convert("RGB")
        except (OSError, ValueError):
            return None

    stand.write(private / "ml_launch.json", {"model": model_runtime.FASHION_MODEL, "revision": model_runtime.FASHION_REVISION,
                "translation_model": model_runtime.TRANSLATION_MODEL, "translation_revision": model_runtime.TRANSLATION_REVISION,
                "photo_source": "verified local archived bytes; original text fallback when absent", "started_at": stand.now(), "network": "disabled"})
    for entry in manifest["execution_order"]:
        trial = private / entry["scenario"] / entry["variant"]
        state = stand.read(trial / "state.json")
        if state["market"]["status"] != "ready_for_next_stage" or state["outfits"]["status"] != "not_run":
            continue
        state["outfits"] = {"status": "running", "started_at": stand.now()}
        stand.write(trial / "state.json", state)
        request = OutfitRequest.model_validate(stand.read(trial / "fashionclip_http_payload.json"))
        started = time.monotonic()
        try:
            # Only the transport of already acquired pictures is replaced. Encoding,
            # fallback, scores, ranking and outfit assembly use the unchanged model.
            with patch.object(model_runtime, "_fetch_image", local_image), patch("socket.socket.connect", side_effect=RuntimeError("offline experiment")):
                response = create_outfits(request)
            stand.write(trial / "fashionclip_response.json", response.model_dump(mode="json"))
            state["outfits"] = {"status": "ml_complete", "finished_at": stand.now()}
        except Exception as error:
            state["outfits"] = {"status": "failed", "error_type": type(error).__name__, "finished_at": stand.now()}
        stand.write(trial / "fashionclip_timing.json", {"elapsed_ms": round((time.monotonic()-started)*1000, 2),
                    "input_count": len(request.products), "local_photo_count": sum(str(p.image_url) in photos for p in request.products),
                    "status": state["outfits"]["status"]})
        stand.write(trial / "state.json", state)
        print(entry["scenario"], entry["variant"], state["outfits"]["status"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    run_ml(parser.parse_args().run.resolve())
