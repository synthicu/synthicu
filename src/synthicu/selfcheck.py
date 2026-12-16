"""Check dependency versions without reading a cohort or a release manifest."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
import platform
import re
import sys
from typing import TextIO

from synthicu import LABEL


_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_VERSION = r"[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?"
_PIN = re.compile(rf"({_NAME})==({_VERSION})((?:\s+--hash=sha256:[0-9a-f]{{64}})+)")
_METADATA = ("python-implementation", "python-version", "platform-system", "platform-machine")
_HEADER = "# synthicu-lock-"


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


def check_environment(path: Path, *, stream: TextIO | None = None) -> int:
    """Return 0 for agreement, 1 for differences or 2 for an unreadable/invalid lock.

    Only interpreter/platform identifiers and distribution names/versions are read.
    The source checkout is installed separately and is deliberately not attested here.
    """
    stream = sys.stdout if stream is None else stream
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
