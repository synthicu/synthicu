"""Check dependency versions without reading a cohort or a release manifest."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from importlib import metadata
from pathlib import Path
import platform
import re
import subprocess
import sys
from typing import TextIO

from synthicu import LABEL


_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_VERSION = r"[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?"
_PIN = re.compile(rf"({_NAME})==({_VERSION})((?:\s+--hash=sha256:[0-9a-f]{{64}})+)")
_METADATA = ("python-implementation", "python-version", "platform-system", "platform-machine")
_HEADER = "# synthicu-lock-"
# What the commands need: each package that synthicu asks pip for, then the modules behind the commands themselves.
_LOAD = """
import fastapi, fhir.resources, httpx, numpy, pandas, pyarrow.parquet, pydantic, uvicorn
import synthicu.export.fhir, synthicu.runner.core, synthicu.tasks.baselines, synthicu.tools.server, synthicu.viewer.build
"""
# The last line of the report, by exit code.
_SNAPSHOT = {
    0: "It is also the recorded snapshot. Exit code 0 says so.",
    1: ("It is not the recorded snapshot: the differences are listed above. That matters if you want to repeat the "
        "release byte for byte or if something goes wrong. Exit code 1 says this and nothing about the install."),
    2: "The snapshot could not be compared: the reason stands above. Exit code 2 says this and nothing about the install.",
}


class LockError(ValueError):
    """A missing or unsupported lock; messages never include its contents or path."""


@dataclass(frozen=True)
class EnvironmentLock:
    environment: dict[str, str]
    packages: dict[str, str]


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_lock(path: Path) -> EnvironmentLock:
    """Read the deliberately narrow, platform-specific hashed lock format.

    Every requirement must be an unconditional exact pin with SHA256 hashes.
    Includes, indexes, URLs, editable projects and environment markers are rejected.
    This reads distribution hashes as syntax only; pip verifies archives on install.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        raise LockError("cannot read the dependency lock; use --lock with a readable UTF-8 lock file") from None

    environment: dict[str, str] = {}
    packages: dict[str, str] = {}
    pending = ""
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if line.startswith(_HEADER):
            key, sep, value = line[len(_HEADER):].partition(": ")
            if (not sep or key not in (*_METADATA, "format") or key in environment
                    or not re.fullmatch(r"[A-Za-z0-9._-]+", value)):
                raise LockError(f"invalid lock metadata at line {number}")
            environment[key] = value
        if not line or line.startswith("#"):
            continue
        line = line.partition(" #")[0].rstrip()
        continued = line.endswith("\\")
        pending += " " + (line[:-1].rstrip() if continued else line)
        if continued:
            continue
        match = _PIN.fullmatch(pending.strip())
        if not match:
            raise LockError(f"expected an exact version and SHA256 hashes at line {number}")
        name, version, _ = match.groups()
        name = _normalise(name)
        if name == "synthicu" or name in packages:
            raise LockError(f"duplicate or local-project requirement at line {number}")
        packages[name] = version
        pending = ""

    if pending:
        raise LockError("unfinished requirement in the dependency lock")
    if (environment.pop("format", None) != "1" or set(environment) != set(_METADATA)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", environment.get("python-version", ""))):
        raise LockError("dependency lock needs format 1 and complete Python/platform metadata")
    if not packages:
        raise LockError("dependency lock has no packages")
    return EnvironmentLock(environment, packages)


def _shown_version(version: str) -> str:
    # Broken distribution metadata must not turn diagnostics into arbitrary text output.
    return version if re.fullmatch(_VERSION, version) else "<invalid version>"


@cache
def load_fault() -> str | None:
    """None when the main parts of the package and what they need load, or what is wrong, without a path or a text of theirs.

    They load in a Python process of their own: a broken package can stop Python, and this process stays as it is.
    """
    flags = [flag for flag, on in (("-S", sys.flags.no_site), ("-B", sys.dont_write_bytecode)) if on]
    child = subprocess.run([sys.executable, "-P", *flags, "-c", _LOAD], capture_output=True, text=True, check=False)
    if child.returncode == 0:
        return None
    missing = re.search(rf"^ModuleNotFoundError: No module named '({_NAME})'", child.stderr, re.M)
    return f"{missing[1]} is missing" if missing else "one of its packages does not load"


def check_environment(path: Path, *, stream: TextIO | None = None) -> int:
    """Print the comparison with the lock, then in two lines whether the install works and whether it is the snapshot.

    Return 0 for agreement, 1 for differences or 2 for an unreadable/invalid lock. A fault of the install itself is
    said in words and does not change the code, because scripts read the code as the answer about the lock.
    """
    stream = sys.stdout if stream is None else stream
    status = _compare(path, stream)
    fault = load_fault()
    print("The install works: the main parts of synthicu and the packages that they need load in this Python." if fault is None else
          f"The install does not work: {fault}. Run the install command again.", file=stream)
    print(_SNAPSHOT[status], file=stream)
    return status


def _compare(path: Path, stream: TextIO) -> int:
    """Only interpreter/platform identifiers and distribution names/versions are read.
    The source checkout is installed separately and is deliberately not attested here.
    """
    print(LABEL, file=stream)
    try:
        lock = read_lock(path)
    except LockError as exc:
        print(f"Self-check failed: {exc}.", file=stream)
        return 2

    current = {
        "python-implementation": platform.python_implementation(),
        "python-version": platform.python_version(),
        "platform-system": platform.system(),
        "platform-machine": platform.machine(),
    }
    differences: list[str] = []
    for key, actual in current.items():
        expected = lock.environment[key]
        safe_actual = actual if re.fullmatch(r"[A-Za-z0-9._-]+", actual) else "<unknown>"
        print(f"{key}: {safe_actual}", file=stream)
        if actual != expected:
            differences.append(f"{key}: expected {expected}, installed {safe_actual}")

    installed: dict[str, str] = {}
    for distribution in metadata.distributions():
        raw_name = distribution.metadata.get("Name", "")
        if not re.fullmatch(_NAME, raw_name):
            differences.append("installed package has invalid name metadata")
            continue
        name = _normalise(raw_name)
        if name == "synthicu":
            continue
        if name in installed:
            differences.append(f"{name}: multiple installed distributions")
        installed[name] = distribution.version

    for name, expected in sorted(lock.packages.items()):
        actual = installed.get(name)
        if actual is None:
            differences.append(f"{name}: expected {expected}, not installed")
        else:
            print(f"{name}: {_shown_version(actual)}", file=stream)
            if actual != expected:
                differences.append(f"{name}: expected {expected}, installed {_shown_version(actual)}")
    for name in sorted(installed.keys() - lock.packages.keys()):
        differences.append(f"{name}: not in lock, installed {_shown_version(installed[name])}")

    if differences:
        print("Environment differs from the lock:", file=stream)
        for difference in differences:
            print(f"- {difference}", file=stream)
    else:
        print(f"Environment matches the lock ({len(lock.packages)} packages).", file=stream)
    print("Dependency check only. Source, cohorts and published results are not verified.", file=stream)
    return 1 if differences else 0
