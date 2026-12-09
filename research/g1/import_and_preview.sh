#!/usr/bin/env bash
# Import the exact validated research archive, without switching the local
# checkout or modifying tracked runtime code. No paid API stages.
set -euo pipefail

branch=experiment/g1-catalog-quality
archive=${1:-"$HOME/Downloads/stylelink_g1_research_complete.zip"}
backend=${G1_BACKEND_CONTAINER:-backend-backend-1}
repo=$(git rev-parse --show-toplevel)
archive=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).expanduser().resolve(strict=True))' "$archive")

git -C "$repo" fetch origin "$branch"
base=$(git -C "$repo" rev-parse FETCH_HEAD)
tmp=$(mktemp -d)
cleanup() {
  git -C "$repo" worktree remove --force "$tmp/worktree" 2>/dev/null || true
  rm -rf "$tmp"
}
trap cleanup EXIT
git -C "$repo" worktree add --detach "$tmp/worktree" "$base"

python3 - "$archive" "$tmp/worktree" <<'PY'
import hashlib, json, pathlib, sys, zipfile
archive, worktree = map(pathlib.Path, sys.argv[1:])
assert hashlib.sha256(archive.read_bytes()).hexdigest() == "b0c836b4794aff8bfda9a8336b0f77b8b221c11fba1ae49c705718b2f3e33805", "Archive differs from validated version"
prefix = "research/g1/"
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    manifest = json.loads(z.read(prefix + "manifest.json"))
    entries = manifest["files"]
    expected = {prefix + f["path"] for f in entries} | {prefix + "manifest.json"}
    assert len(entries) == 21 and len(z.namelist()) == len(expected) and set(z.namelist()) == expected
    for f in entries:
        data = z.read(prefix + f["path"])
        assert len(data) == f["size"] and hashlib.sha256(data).hexdigest() == f["sha256"]
    for name in sorted(expected):
        relative = pathlib.PurePosixPath(name)
        assert not relative.is_absolute() and ".." not in relative.parts
        path = worktree / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        assert path.resolve().is_relative_to(worktree.resolve())
        path.write_bytes(z.read(name))
print("Verified and imported all 22 archive files")
PY

root="$tmp/worktree/research/g1"
python3 "$root/src/summarize_pilots.py" > "$tmp/pilots.json"
python3 - "$tmp/pilots.json" "$root/outputs/pilots/summary.json" <<'PY'
import json, sys
with open(sys.argv[1]) as a, open(sys.argv[2]) as b:
    assert json.load(a) == json.load(b), "Pilot recalculation differs from archived report"
print("All three pilot summaries match")
PY

git -C "$tmp/worktree" add -- research/g1
if ! git -C "$tmp/worktree" diff --cached --quiet; then
  git -C "$tmp/worktree" commit -m "Archive G1 development and prespecified holdout protocol"
fi
git -C "$tmp/worktree" push origin HEAD:refs/heads/"$branch"
echo "GITHUB ARCHIVE COMMIT: $(git -C "$tmp/worktree" rev-parse HEAD)"

# Do not silently overwrite an unverified runtime in the local container.
# Compare the files used by the experiment to the branch just archived.
python3 - "$tmp/worktree/backend" "$backend" <<'PY'
import hashlib, pathlib, subprocess, sys
root, container = pathlib.Path(sys.argv[1]), sys.argv[2]
files = [
    "app/services/budget_allocator.py",
    "app/services/wb_adaptive_search.py",
    "app/services/marketplaces/providers.py",
    "app/services/generation_pipeline.py",
    "app/services/gigachat.py",
    "app/services/size_recommendation_service.py",
    "scripts/run_g1_six.py",
    "scripts/run_g1_fashionclip_pilot.py",
    "scripts/run_g1_independent_mini.py",
]
mismatch = []
for name in files:
    expected = hashlib.sha256((root / name).read_bytes()).hexdigest()
    got = subprocess.check_output(["docker", "exec", container, "python", "-c",
        "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())",
        "/app/" + name], text=True).strip()
    if expected != got:
        mismatch.append(name)
if mismatch:
    raise SystemExit("Runtime differs from GitHub (no files overwritten; no API called): " + ", ".join(mismatch))
print("All nine backend runtime files match GitHub")
PY
docker exec "$backend" mkdir -p /tmp/g1_holdout_v1
docker cp "$root/src/run_holdout.py" "$backend:/app/scripts/run_g1_holdout.py"
docker cp "$root/config/holdout_cases_v1.json" "$backend:/tmp/g1_holdout_v1/holdout_cases_v1.json"
docker cp "$root/config/holdout_protocol_v1.json" "$backend:/tmp/g1_holdout_v1/holdout_protocol_v1.json"
docker exec "$backend" python -m scripts.run_g1_holdout --stage preview
echo "Backend preview passed. ML image/model digest and health must still be verified before paid stages."
