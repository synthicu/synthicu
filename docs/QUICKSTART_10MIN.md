# Ten-minute quickstart: run the local SynthICU mock

Synthetic data. Clinically unreviewed.

**Use CPython 3.12 on Linux or macOS with its standard `venv` module.**
The lock records CPython 3.12.14 on Linux x86_64.
If only the CPython 3.12 patch, the operating system or the machine differs,
the self-check prints those differences, the block prints its exit code and
goes on to the score; keep that output with your result.
Every locked wheel is published for CPython 3.12 on macOS 12 or later
(Apple silicon or Intel; pyarrow has no macOS 11 wheel), checked by download.
The install blocks have finished on Linux and on one Mac (Apple silicon, macOS
27.2). Intel Macs and older macOS releases are untested. The block stops if a
locked wheel is unavailable.

The aim is to install the public package and run its mock agent on the
shipped 30-stay practice cohort, then read one score. The mock is not a model:
it opens the stay summary and submits a fixed zero. Its score does not compare
models and says nothing about clinical performance. No model account or
credentials are needed.

## What you need

You need Git and Bash. The steps are Bash blocks: they use Bash's `ERR` trap,
so run them in Bash, not in another shell.

These three inputs do not exist until the release is published:

- the source, obtained with Git at the release tag named in the
  [release information](v1/PUBLIC_README_v1.md#release-information) from
  <https://github.com/synthicu/synthicu>. The root of that checkout holds
  `PUBLIC_TREE_MANIFEST.json`, `requirements-lock.txt` and the practice cohort
  `data/dev`. The source archive holds neither the manifest nor `data/dev`, so
  it cannot replace the checkout;
- the wheel `synthicu-0.1.0-py3-none-any.whl`, from the archive download
  location named in the release information, under that file name. The
  manifest names it under `built_artifacts`;
- the SHA-256 of that exact `PUBLIC_TREE_MANIFEST.json`, which the maintainer
  publishes at <https://synthicu.ai/>.

Take the digest from <https://synthicu.ai/>, not from the download site, the
checkout or the manifest itself. This page does not supply one. If any of the
three is missing, or access fails, stop.

In the Bash shell where you will run the steps, set these values. Replace the
first three examples. `RUN` names this attempt's folders:

```bash
PUBLIC_TREE=/path/to/synthicu-checkout
PUBLIC_WHEEL=/path/to/synthicu-0.1.0-py3-none-any.whl
TRUSTED_MANIFEST_SHA256=REPLACE_WITH_THE_INDEPENDENT_RELEASE_DIGEST
RUN=first-run
```

Each step first checks the manifest against your digest, then the lock, the
wheel and every file of `data/dev` against the manifest. Only then does it
download or install anything. Each block runs in a subshell that accepts a
self-check that differs only in the Python patch, the operating system or
the machine, and stops at any other failure. A block
that stops prints a line that starts with "Stopped:"; then stop too, and do
not run the next step. A block that finishes prints a line that starts with
"Done:".

## 1. Check the release files and download the locked wheels

This step needs a connection to the Python package index. It also needs pip
for `python3.12` itself, so that `python3.12 -m pip --version` works; some
Linux systems install pip separately. Run it on a machine of the same platform as step 2
(CPython 3.12 on the same operating system and machine, with an operating
system release, and on Linux a glibc, no newer than step 2's; pip picks wheels
for the release it runs on):

```bash
(
  set -e
  unset PYTHONPATH PYTHONHOME
  trap 'echo "Stopped: step 1 failed. Its own message is above."' ERR
  python3.12 -I - "$PUBLIC_TREE" "$PUBLIC_WHEEL" "$TRUSTED_MANIFEST_SHA256" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

root, wheel, expected = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3].lower()
raw = (root / "PUBLIC_TREE_MANIFEST.json").read_bytes()
if not re.fullmatch(r"[0-9a-f]{64}", expected) or sha256(raw).hexdigest() != expected:
    raise SystemExit("Manifest does not match the authenticated release digest")
manifest = json.loads(raw)
files = manifest["files"]
entry = files["requirements-lock.txt"]
lock = (root / "requirements-lock.txt").read_bytes()
if (len(lock), sha256(lock).hexdigest()) != (entry["bytes"], entry["sha256"]):
    raise SystemExit("Dependency lock does not match the manifest")
record = manifest.get("built_artifacts", {}).get(wheel.name)
data = wheel.read_bytes()
if record is None or (len(data), sha256(data).hexdigest()) != (record["size"], record["sha256"]):
    raise SystemExit("Wheel is not the one the manifest names")
listed = {name for name in files if name.startswith("data/dev/")}
found = {path.relative_to(root).as_posix() for path in (root / "data/dev").rglob("*") if path.is_file()}
if not listed or found != listed:
    raise SystemExit("data/dev holds other files than the manifest lists")
for name in sorted(listed):
    data = (root / name).read_bytes()
    if (len(data), sha256(data).hexdigest()) != (files[name]["bytes"], files[name]["sha256"]):
        raise SystemExit(f"{name} does not match the manifest")
print("Release files match the manifest.")
PY
  mkdir -p "$HOME/synthicu-quickstart"
  mkdir "$HOME/synthicu-quickstart/$RUN" "$HOME/synthicu-quickstart/$RUN/wheels"
  python3.12 -m pip --isolated --disable-pip-version-check download \
    --index-url https://pypi.org/simple --only-binary=:all: --require-hashes \
    --no-deps --dest "$HOME/synthicu-quickstart/$RUN/wheels" -r "$PUBLIC_TREE/requirements-lock.txt"
  echo "Done: step 1. The release files match and the locked wheels are downloaded."
)
```

If a hash-pinned wheel is missing, stop. Do not allow source builds, add
another index, change the lock or substitute a package.

## 2. Check the release files again, install and run the mock

This step needs no connection. Run it on CPython 3.12 on the platform of
step 1. To
install on another machine, copy the checkout and the wheel there, and copy
the wheels folder to `$HOME/synthicu-quickstart/$RUN/wheels` there. Set the
four values for that machine, with the same `RUN`, and run this step there.
It checks the files again, then installs, runs self-check and runs the mock:

```bash
(
  set -e
  unset PYTHONPATH PYTHONHOME
  trap 'echo "Stopped: step 2 failed. Its own message is above."' ERR
  python3.12 -I - "$PUBLIC_TREE" "$PUBLIC_WHEEL" "$TRUSTED_MANIFEST_SHA256" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

root, wheel, expected = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3].lower()
raw = (root / "PUBLIC_TREE_MANIFEST.json").read_bytes()
if not re.fullmatch(r"[0-9a-f]{64}", expected) or sha256(raw).hexdigest() != expected:
    raise SystemExit("Manifest does not match the authenticated release digest")
manifest = json.loads(raw)
files = manifest["files"]
entry = files["requirements-lock.txt"]
lock = (root / "requirements-lock.txt").read_bytes()
if (len(lock), sha256(lock).hexdigest()) != (entry["bytes"], entry["sha256"]):
    raise SystemExit("Dependency lock does not match the manifest")
record = manifest.get("built_artifacts", {}).get(wheel.name)
data = wheel.read_bytes()
if record is None or (len(data), sha256(data).hexdigest()) != (record["size"], record["sha256"]):
    raise SystemExit("Wheel is not the one the manifest names")
listed = {name for name in files if name.startswith("data/dev/")}
found = {path.relative_to(root).as_posix() for path in (root / "data/dev").rglob("*") if path.is_file()}
if not listed or found != listed:
    raise SystemExit("data/dev holds other files than the manifest lists")
for name in sorted(listed):
    data = (root / name).read_bytes()
    if (len(data), sha256(data).hexdigest()) != (files[name]["bytes"], files[name]["sha256"]):
        raise SystemExit(f"{name} does not match the manifest")
print("Release files match the manifest.")
PY
  mkdir "$HOME/synthicu-quickstart/$RUN/venv"
  python3.12 -m venv "$HOME/synthicu-quickstart/$RUN/venv"
  . "$HOME/synthicu-quickstart/$RUN/venv/bin/activate"
  python -m pip install --no-index --find-links "$HOME/synthicu-quickstart/$RUN/wheels" \
    --require-hashes --no-deps -r "$PUBLIC_TREE/requirements-lock.txt"
  python -m pip install --no-index --no-deps "$PUBLIC_WHEEL"
  check_status=0
  check_output=$(synthicu selfcheck --lock "$PUBLIC_TREE/requirements-lock.txt" 2>&1) || check_status=$?
  printf '%s\n' "$check_output" | awk -v status="$check_status" '
    { print }
    $0 == "Environment differs from the lock:" { listing = 1; next }
    listing && /^- / {
      differences++
      if ($0 ~ /^- (python-version: expected 3\.12\.14, installed 3\.12\.[0-9]+|platform-(system|machine): expected [A-Za-z0-9_]+, installed [A-Za-z0-9_]+)$/) patch++
      next
    }
    { listing = 0 }
    END {
      print "Self-check exit code:", status
      if (status == 1 && differences > 0 && differences == patch) exit 0
      exit status
    }'
  cd "$PUBLIC_TREE"
  SYNTHICU_SCORER_TOKEN=mock-local-only synthicu run-agent \
    --cohort data/dev --provider mock --per-family 1 --seed 20261007 \
    --out "data/quickstart/runs/$RUN"
  echo "Done: step 2. The score is the reward % of the all row above."
)
```

The check prints "Release files match the manifest." and self-check prints
"Environment matches the lock (41 packages)." on the exact build. The run
then takes one question from each family in the cohort's `test` split: eight
questions, because that split has no allergy question. It prints a table by
family, then "Scored: 8; unscored: 0; unfinished: 0.". The `all` row's
`reward %` is the one score. The token is an invented local string,
not a provider key.

The run writes its results, with answer-bearing scoring data, to
`data/quickstart/runs/$RUN` inside the checkout; `run-agent` accepts an
output folder only under `data/` of the folder you run it from. Keep that
folder private.

## If a step fails

Read the message above the "Stopped:" line. Keep the trusted digest unchanged;
report any mismatch rather than accepting a new hash. Do not skip or silence
self-check. If you do not have `python3.12`, use a machine that has CPython
3.12 rather than another interpreter. See [Install](INSTALL.md) for the
separate flexible installation route and what it does not establish. Do not
upload a run folder, answer-bearing data or traces to report a problem.

To try again, set `RUN` to a new name, for example `RUN=second-run`, then run
step 1 and step 2 again. Each attempt then has its own new wheels folder,
virtual environment and output folder. With the same `RUN`, step 1 stops at
its `mkdir`, because that attempt's folder exists, and step 2 stops at its
`mkdir` once that attempt's `venv` folder exists.
