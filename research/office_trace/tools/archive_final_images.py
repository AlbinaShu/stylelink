"""Post-ML visual evidence only, after explicit approval. No catalog searches."""
import argparse
import hashlib
import io
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand
from reports import snapshots, validated_extension


def archive(run, ceiling):
    import requests
    from PIL import Image

    if ceiling <= 0 or ceiling > 27:
        raise ValueError("Final photograph authorization is limited to 27 HTTP requests")
    private = run / "private"
    result_files = sorted(private.glob("O*/*/outfits_result.json"))
    hashes = {p.relative_to(private).as_posix(): stand.sha(p) for p in result_files}
    selected = {}
    for path in result_files:
        for outfit in stand.read(path)["outfits"]:
            for item in outfit["items"]:
                selected.setdefault(item["image_url"], set()).add(item["sku"])
    log_path = private / "final_image_archive.json"
    if log_path.exists():
        log = stand.read(log_path)
        if log["outfit_result_hashes"] != hashes:
            raise RuntimeError("Outfit results changed after authorization")
    else:
        log = {"approval": "only missing final outfit photographs, max 27 requests; after ML",
               "outfit_result_hashes": hashes, "http_count": 0, "stop_reason": None, "requests": []}
    seen = {row["url"] for row in log["requests"]}
    ca = stand.ROOT.parent / "stylelink-office-ab/research/office_prompt_ab/runs/windows_trusted_ca.pem"
    with requests.Session() as session:
        for url, skus in sorted(selected.items()):
            if log["stop_reason"] or log["http_count"] >= ceiling:
                break
            if url in seen or snapshots(run, url):
                continue
            parsed = urlsplit(url)
            if parsed.scheme != "https" or parsed.hostname != "avatars.mds.yandex.net" or parsed.username or parsed.password:
                continue
            row = {"url": url, "skus": sorted(skus), "started_at": stand.now(), "status": "started"}
            log["http_count"] += 1
            log["requests"].append(row)
            stand.write(log_path, log)
            start = time.monotonic()
            try:
                with session.get(url, stream=True, timeout=15, allow_redirects=False, verify=str(ca) if ca.exists() else True) as response:
                    row["http_status"] = response.status_code
                    if response.status_code in (403, 429) or 300 <= response.status_code < 400:
                        log["stop_reason"] = "access_blocked_or_redirect"
                        row["status"] = "unavailable"
                    elif response.status_code == 200 and response.headers.get("Content-Type", "").startswith("image/"):
                        data = bytearray()
                        for chunk in response.iter_content(65536):
                            data.extend(chunk)
                            if len(data) > 5_000_000:
                                break
                        if len(data) > 5_000_000:
                            row["status"] = "size_limit"
                        else:
                            with Image.open(io.BytesIO(data)) as image:
                                image.verify()
                            digest = hashlib.sha256(data).hexdigest()
                            target = private / "image_archive" / hashlib.sha256(url.encode()).hexdigest() / f"{digest}.image"
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(data)
                            row.update(status="archived", sha256=digest, bytes=len(data), file=target.relative_to(private).as_posix())
                    else:
                        row["status"] = "unavailable"
            except (requests.RequestException, OSError, ValueError) as error:
                row.update(status="unavailable", error_type=type(error).__name__)
            row["elapsed_ms"] = round((time.monotonic()-start)*1000, 2)
            stand.write(log_path, log)
            if not log["stop_reason"]:
                time.sleep(0.5)
    log["final_photo_urls"] = len(selected)
    log["available_after_archive"] = sum(len(snapshots(run, url)) == 1 and bool(validated_extension(snapshots(run, url)[0])) for url in selected)
    log["outfit_results_unchanged"] = hashes == {p.relative_to(private).as_posix(): stand.sha(p) for p in result_files}
    if not log["outfit_results_unchanged"]:
        raise RuntimeError("Outfit result was changed")
    stand.write(log_path, log)
    print(json.dumps({"http_count": log["http_count"], "archive_success": sum(r["status"] == "archived" for r in log["requests"]),
                      "final_photo_urls": log["final_photo_urls"], "available_after_archive": log["available_after_archive"], "stop_reason": log["stop_reason"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--max-http", type=int, required=True)
    parser.add_argument("--approve", action="store_true")
    args = parser.parse_args()
    if not args.approve:
        parser.error("Explicit approval for final photos required")
    archive(args.run.resolve(), args.max_http)
