# Install the suite

Synthetic data. Clinically unreviewed.

Use the exact route to match the dependency snapshot, or the flexible route to
work within the package bounds. Neither route currently verifies published v1
results. Keep the source commit fixed as well as the environment when comparing
results.

Run the commands from the repository root. Install into your own virtual
environment.

## Exact dependency snapshot

The supplied `requirements-lock.txt` records CPython **3.12.14 on Linux x86_64**.
It pins 41 distributions, including runtime dependencies, the `dev` extra, pip,
setuptools and wheel, with SHA256 archive hashes. Use that interpreter and platform to match the documented
dependency snapshot. Python itself, the operating system and the source
checkout are not installed or authenticated by the lock.

```sh
python3.12 -m venv .venv/exact
. .venv/exact/bin/activate
python -m pip --isolated install --index-url https://pypi.org/simple \
  --require-hashes --only-binary=:all: -r requirements-lock.txt
python -m pip --isolated install --no-index --no-deps --no-build-isolation -e .
python -m pip check
synthicu selfcheck --lock requirements-lock.txt
```

Check that `python3.12 --version` is 3.12.14 before starting. A different patch
version is reported as a mismatch by self-check. A fresh environment is required:
pip does not remove unrelated packages that are already installed.

The lock also pins `tzdata` and `colorama`, which pandas and pytest respectively
require on Windows. Both are installed unconditionally, including on Linux, so
the exact snapshot and self-check use one package list. Adding these pins does
not establish platform compatibility. A fresh install of this lock has been run
on macOS arm64 with CPython 3.12.16 and on Linux x86_64 with CPython 3.12.3; on
Linux, self-check reported only the Python patch. Windows installs have not been
run. Wherever installation
succeeds on a system other than the recorded Linux snapshot, self-check exits 1
because the system differs; architecture and Python patch differences are also reported.

The first install verifies every downloaded dependency archive against the lock.
The second installs the checkout using those locked build tools, without resolving
new dependencies. The editable checkout is deliberately outside the hashed
requirements file. The lock builder is not required to install or run the suite.
See [pip's hash-checking documentation](https://pip.pypa.io/en/stable/topics/secure-installs/).

The snapshot covers the Python package and its declared `dev` extra. It does not
lock the separate patient-chart requirements, Node, browsers or pytest-xdist.
It therefore does not describe the whole hosted CI environment.

## Flexible installation

```sh
python3.12 -m venv .venv/flexible
. .venv/flexible/bin/activate
python -m pip --isolated install --index-url https://pypi.org/simple -e '.[dev]'
python -m pip check
```

This resolves versions within `pyproject.toml` rather than using the lock. Use
`.[dev]` when running tests. The plain `.` install includes
`fhir.resources>=7,<8.4` for FHIR R4B validation; exporting FHIR does not require
the `dev` extra. A flexible install may differ from the lock and self-check will then
return a non-zero exit status. That is an environment difference, not by itself
proof that a cohort differs.

The inherited lower bounds are retained. Upper bounds exclude the next untested
minor release while admitting later patch releases within the allowed minors. Python allows `>=3.11,<3.13`, including
3.12.15 and later 3.12 patches. Exact versions remain in the lock; self-check still
reports a different Python patch as a mismatch. The existing pandas bound remains
`<3.2`.

| Runtime | Snapshot version | New ceiling |
| --- | --- | --- |
| Python | 3.12.14 | `<3.13` |
| NumPy | 2.5.4 | `<2.6` |
| pandas | 3.0.6 | Existing `<3.2` retained |
| PyArrow | 25.0.1 | `<25.1` |
| FastAPI | 0.143.0 | `<0.144` |
| Uvicorn | 0.54.0 | `<0.55` |
| Pydantic | 2.14.1 | `<2.15` |
| HTTPX | 0.28.1 | `<0.29` |

These ceilings express the approved version policy. The recorded checks exercise
one combination of versions and do not establish support for Python 3.11,
other versions, other combinations or other operating systems.

## What self-check means

`synthicu selfcheck` reads `requirements-lock.txt` from the current directory.
Use `--lock` for an explicit path. It prints Python implementation/version, system,
architecture and the installed locked package versions. It names every missing,
changed or extra distribution and reports duplicate installed distributions.
The separately installed `synthicu` checkout is excluded from this comparison.

- Exit 0: interpreter, platform identifiers and all dependency versions agree.
- Exit 1: one or more differences were found.
- Exit 2: the lock is missing, unreadable or outside the supported format.

The command uses the standard library, so it can diagnose missing runtime
dependencies. It does not read environment-variable values, generate data, access
cohorts or inspect a published manifest. It verifies version agreement, not archive
or installed-file integrity; pip verifies archive hashes during the exact install.
A success line is not a claim that the source, data or published results match.

Byte identity and table equality are separate claims. Parquet writer metadata can change
file bytes while decoded tables remain equal. The exact environment is a
prerequisite for a byte-identity claim, not sufficient proof across machines.
The flexible route needs comparison of decoded tables with column names, dtypes
and values in a fixed order. No table comparison, release-manifest validation or
oracle comparison is implemented by this environment-only command.

## Refresh the lock after validation

Start from a dedicated environment containing only the chosen runtime, `dev` and
build packages, `tzdata`, `colorama` and the editable checkout. Keep both platform
support packages installed even on Linux so a refresh does not drop their pins.
Validate the intended environment and record the exact source head, commands and
results before publishing a refreshed lock. Install uv 0.12.23 into a separate
builder environment if it is not already
available; it is a build-time tool only.

With the tested environment activated, snapshot its versions and add hashes with
[uv's requirements compiler](https://docs.astral.sh/uv/pip/compile/):

```sh
python -m pip list --format=freeze --exclude synthicu > .venv/tested-pins.txt
uv --no-config pip compile .venv/tested-pins.txt --generate-hashes \
  --no-header --no-annotate --default-index https://pypi.org/simple \
  --python "$(python -c 'import sys; print(sys.executable)')" --no-python-downloads \
  --output-file .venv/requirements-pins.txt
python - <<'PY'
from pathlib import Path
import platform

header = [
    '# Synthetic data. Clinically unreviewed.',
    '# Exact runtime, dev and build dependencies. See docs/INSTALL.md.',
    '# Generated with uv 0.12.23 from installed version pins, not a new resolution.',
    '# Source checkout, chart extras, Node and browsers are outside this lock.',
    '# synthicu-lock-format: 1',
    f'# synthicu-lock-python-implementation: {platform.python_implementation()}',
    f'# synthicu-lock-python-version: {platform.python_version()}',
    f'# synthicu-lock-platform-system: {platform.system()}',
    f'# synthicu-lock-platform-machine: {platform.machine()}',
    '',
]
Path('requirements-lock.txt').write_text(
    '\n'.join(header) + Path('.venv/requirements-pins.txt').read_text(),
    encoding='utf-8',
)
PY
```

The compiler must use those exact pins. Do not silently resolve newer versions
and describe them as the tested environment. Recreate a fresh environment from the
new lock, run `pip check` and self-check, then run the shipped smoke check,
`tests/test_public_release.py`, at the exact head with a new `--basetemp`
directory; it reads the shipped `data/dev` cohort. Record any restriction that blocks this acceptance
step. The current lock has a clean hash-checked install, a clean `pip check` and a
self-check that finds every locked package at its locked version (it exits 1 only
for the Python patch and, on macOS, the platform), on macOS arm64 and on Linux x86_64. The full suite has not
been run in an environment installed from it.

Installing from this lock in CI, a weekly check against unlocked dependencies and
final release integration are outside this guide.
