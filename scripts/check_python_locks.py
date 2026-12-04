#!/usr/bin/env python3
"""Validate Spoolmera's uv-compiled, hash-pinned Python dependency sets.

This is a structural consistency gate, NOT a resolver or a vulnerability audit.
The CI installation with pip --require-hashes checks the actual distributions.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_VERSION = r"[0-9][A-Za-z0-9.!+_-]*"
_PIN = re.compile(rf"^({_NAME})==({_VERSION})$")
_LOCK_PIN = re.compile(rf"^({_NAME})==({_VERSION})(?:\s+--hash=sha256:[0-9a-f]{{64}})+$")


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_pins(path: Path, *, require_hashes: bool) -> dict[str, str]:
    """Read pinned requirements, including multiline uv/pip hash continuations.

    Treat requirement text as untrusted: never include it in CI diagnostics.
    """
    pins: dict[str, str] = {}
    pending: list[str] = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        pending.append(line.removesuffix("\\").strip())
        if line.endswith("\\"):
            continue
        record = " ".join(pending)
        pending.clear()
        # Only the .in files may reference a common input manifest.
        if not require_hashes and re.fullmatch(r"-r\s+requirements\.in", record):
            continue
        match = (_LOCK_PIN if require_hashes else _PIN).fullmatch(record)
        if not match:
            if require_hashes and _PIN.fullmatch(record):
                raise ValueError(f"{path.name}:{number}: missing SHA256 hash for pinned requirement")
            raise ValueError(f"{path.name}:{number}: unsupported or unpinned requirement (content withheld)")
        name, version = match.groups()
        normalized = normalize(name)
        if normalized in pins:
            raise ValueError(f"{path.name}:{number}: duplicate dependency (name withheld)")
        pins[normalized] = version
    if pending:
        raise ValueError(f"{path.name}: unterminated requirement continuation")
    if not pins:
        raise ValueError(f"{path.name}: no pinned dependencies")
    return pins


def check_locks(root: Path) -> list[str]:
    problems: list[str] = []
    locks: dict[str, dict[str, str]] = {}
    for stem in ("requirements", "requirements-dev", "requirements-e2e"):
        source = root / f"{stem}.in"
        compiled = root / f"{stem}.txt"
        try:
            direct = read_pins(source, require_hashes=False)
            pinned = read_pins(compiled, require_hashes=True)
        except (OSError, UnicodeError):
            problems.append(f"{stem}: cannot read requirements files")
            continue
        except ValueError as exc:
            problems.append(str(exc))
            continue
        locks[stem] = pinned
        for name, version in direct.items():
            actual = pinned.get(name)
            if actual != version:
                problems.append(
                    f"{compiled.name}: pinned dependency differs from {source.name} (name/version withheld)"
                )

    # The test sets deliberately include and constrain the production graph.
    runtime = locks.get("requirements", {})
    for stem in ("requirements-dev", "requirements-e2e"):
        test_lock = locks.get(stem)
        if test_lock is None:
            continue
        for name, version in runtime.items():
            if test_lock.get(name) != version:
                problems.append(
                    f"{stem}.txt: runtime dependency pin mismatch (name/version withheld)"
                )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    failures = check_locks(args.root)
    if failures:
        for failure in failures:
            print(f"ERROR: {failure}")
        return 1
    print("Python direct pins, SHA256 hashes and runtime/test lock versions are consistent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
