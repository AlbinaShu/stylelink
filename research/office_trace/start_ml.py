"""Start the isolated, frozen ML service for an approved run."""
import argparse
import importlib.metadata
import os
import socket
import sys
from pathlib import Path

from stand import ROOT, read, write, now, source_hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args()
    run = args.run.resolve()
    manifest = read(run / "private/manifest.json")
    if manifest["hashes"] != source_hashes():
        raise RuntimeError("Frozen source files changed")
    previous_runs = ROOT.parent / "stylelink-office-ab/research/office_prompt_ab/runs"
    cache = Path(os.getenv("OFFICE_AB_MODEL_CACHE", str(previous_runs / "model_cache"))).resolve()
    if not cache.is_dir():
        raise RuntimeError("Existing frozen model cache not found")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 18782))
    os.environ.update({"STYLELINK_OFFICE_ML_TRACE_DIR": str(run / "private/ml_trace"),
                       "FIT_MODEL_BACKEND": "b2", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                       "HF_HOME": str(cache), "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1", "ML_PRELOAD": "1",
                       "ML_IMAGE_HOSTS": "yandex.net,yandex.ru", "NO_PROXY": "127.0.0.1,localhost"})
    if (previous_runs / "windows_trusted_ca.pem").exists():
        os.environ.update({"REQUESTS_CA_BUNDLE": str(previous_runs / "windows_trusted_ca.pem"),
                           "SSL_CERT_FILE": str(previous_runs / "windows_trusted_ca.pem")})
    sys.path.insert(0, str(ROOT / "ml"))
    os.chdir(ROOT / "ml")
    import uvicorn
    from app.model_runtime import FASHION_MODEL, FASHION_REVISION, TRANSLATION_MODEL, TRANSLATION_REVISION, B2_MODEL_SHA256

    write(run / "private/ml_launch.json", {"started_at": now(), "pid": os.getpid(), "port": 18782,
          "model": FASHION_MODEL, "revision": FASHION_REVISION, "translation_model": TRANSLATION_MODEL,
          "translation_revision": TRANSLATION_REVISION, "b2_sha256": B2_MODEL_SHA256, "cache": str(cache),
          "dependencies": {p.metadata["Name"]: p.version for p in importlib.metadata.distributions() if p.metadata["Name"]}})
    uvicorn.run("app.main:app", host="127.0.0.1", port=18782)


if __name__ == "__main__":
    main()
