"""Publish completed blinded scenario pairs and an autonomous aggregate HTML."""
import argparse
import base64
import html
import mimetypes
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand
from reports import render_blind, render_technical, screenshots
from tools.blind_criteria import insert_criteria


def terminal(state):
    if state["plans"]["status"] in {"failed", "rejected"}:
        return True
    if state["outfits"]["status"] in {"completed", "failed"}:
        return True
    if state["market"]["status"] == "failed":
        return True
    return state["market"].get("reason") == "access_blocked_or_redirect"


def autonomous(document, directory):
    """Embed only local, already-acquired image bytes; links to products remain."""
    def embed(match):
        relative = html.unescape(match.group(1))
        path = (directory / relative).resolve()
        if not path.is_relative_to(directory.resolve()) or not path.is_file():
            raise ValueError(f"Invalid local photo reference: {relative}")
        mime = mimetypes.guess_type(path.name)[0]
        if not mime or not mime.startswith("image/"):
            raise ValueError("Expected image asset")
        return 'src="data:' + mime + ';base64,' + base64.b64encode(path.read_bytes()).decode("ascii") + '"'
    return re.sub(r'src="(assets/[^\"]+)"', embed, document)


def publish(run, *, capture=True):
    private = run / "private"
    public = run / "blind_report"
    manifest = stand.read(private / "manifest.json")
    scope = manifest.get("scope", {}).get("scenarios") or [manifest.get("scope", {}).get("scenario", "O01")]
    key = stand.read(private / "blind_key.json")
    # Preserve the existing ratings.csv, and the original randomized mapping.
    render_blind(run)
    for path in [public / "index.html", *sorted(public.glob("O[0-9][0-9].html"))]:
        path.write_text(insert_criteria(path.read_text(encoding="utf-8")), encoding="utf-8")
    render_technical(run)
    if capture:
        screenshots(run)

    output = run / "scenario_reports"
    output.mkdir(exist_ok=True)
    ready = []
    for ident in sorted(key):
        states = [stand.read(private / ident / variant / "state.json") for variant in ("A", "B")]
        if ident in scope and all(terminal(state) for state in states):
            document = (public / f"{ident}.html").read_text(encoding="utf-8")
            (output / f"{ident}.html").write_text(autonomous(document, public), encoding="utf-8")
            ready.append(ident)

    stopped = stand.read(private / "market_budget.json").get("stop_reason")
    all_ready = set(ready) == set(scope) and set(scope) == set(key) and not stopped
    # The aggregate always includes all six scenarios, showing pending/failed
    # attempts explicitly. Only a fully terminal six-scenario run is final.
    aggregate = autonomous((public / "index.html").read_text(encoding="utf-8"), public)
    name = "blind_report_final.html" if all_ready else "blind_report_partial.html"
    (run / name).write_text(aggregate, encoding="utf-8")
    shutil.make_archive(str(run / "blind_report"), "zip", root_dir=public)
    result = {"ready_scenarios": ready, "expected_scenarios": sorted(key), "scope": scope, "stop_reason": stopped,
              "aggregate_file": name, "aggregate_status": "final" if all_ready else "partial"}
    stand.write(run / "technical_report/presentation_status.json", result)
    print("Ready scenario reports:", ", ".join(ready) or "none", "; aggregate", name, flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--no-screenshots", action="store_true")
    args = parser.parse_args()
    publish(args.run.resolve(), capture=not args.no_screenshots)
