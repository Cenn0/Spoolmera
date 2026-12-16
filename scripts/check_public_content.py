#!/usr/bin/env python3
"""Reject high-confidence credentials and private contact emails in tracked paths/text.

This does NOT inspect Git commit authors or rewrite history. Values are deliberately
never printed, including in CI failure messages. A missing, unreadable or
unsupported tracked worktree entry fails the check rather than being skipped.
"""
from __future__ import annotations

import codecs
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent.parent
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
SAFE_DOMAINS = frozenset({
    "example.com", "example.org", "example.net", "example.invalid",
    "users.noreply.github.com",
})


# Deliberately narrow: never print matching values. This is a pre-publication
# guard, not a substitute for GitHub secret scanning or historical analysis.
SECRET_PATTERNS = (
    re.compile(r"\bgh(?:p|o|u|s|r)_[A-Za-z0-9_]{36,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"),
)



def is_unapproved_email(address: str) -> bool:
    """Return True for potentially private contacts without disclosing them."""
    local, separator, domain = address.lower().rpartition("@")
    if not separator:
        return False
    return domain not in SAFE_DOMAINS and not (local == "noreply" and domain == "github.com")


def unapproved_email_lines(text: str) -> list[int]:
    return sorted({text.count("\n", 0, match.start()) + 1
                   for match in EMAIL_PATTERN.finditer(text)
                   if is_unapproved_email(match.group(0))})


def suspected_secret_lines(text: str) -> list[int]:
    """Return locations of high-confidence markers without returning values."""
    return sorted({text.count("\n", 0, match.start()) + 1
                   for pattern in SECRET_PATTERNS
                   for match in pattern.finditer(text)})


def main() -> int:
    try:
        tracked = subprocess.check_output(
            ["git", "ls-files", "--stage", "-z"], cwd=ROOT, stderr=subprocess.DEVNULL,
        ).split(b"\0")
    except (OSError, subprocess.CalledProcessError):
        print("ERROR: public source content check incomplete; cannot enumerate tracked paths.")
        return 1
    email_found = False
    secret_found = False
    checked = 0
    incomplete = False
    for entry in tracked:
        if not entry:
            continue
        # The index records the intended entry type. A substituted leaf symlink
        # must not hide a tracked regular file (or vice versa).
        metadata, separator, name = entry.partition(b"\t")
        fields = metadata.split()
        if not separator or not name or len(fields) != 3 or fields[2] != b"0":
            incomplete = True
            continue
        mode = fields[0]
        if mode not in (b"100644", b"100755", b"120000"):
            incomplete = True
            continue
        relative = Path(name.decode("utf-8", "surrogateescape"))
        # File names are public Git data too; never echo a matching path.
        if unapproved_email_lines(str(relative)):
            email_found = True
        if suspected_secret_lines(str(relative)):
            secret_found = True
        path = ROOT / relative
        try:
            # A tracked directory cannot be a symlink in the Git tree. Refuse
            # substituted parent directories instead of scanning unrelated files.
            if any((ROOT / parent).is_symlink() for parent in reversed(relative.parents)):
                incomplete = True
                continue
            if path.is_symlink() != (mode == b"120000"):
                incomplete = True
                continue
            if path.is_symlink():
                # Git records a symlink's target path, not the target file's bytes.
                # Inspect that recorded text without following external paths.
                text = str(path.readlink())
            elif path.is_file():
                raw = path.read_bytes()
                # Decode BOM-marked Unicode text before applying the binary fallback.
                # UTF-32 LE shares its first two BOM bytes with UTF-16 LE.
                encoding = "utf-8"
                if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
                    encoding = "utf-32"
                elif raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
                    encoding = "utf-16"
                try:
                    text = raw.decode(encoding)
                except UnicodeDecodeError:
                    # Invalid UTF-8 must not hide an ASCII credential marker.
                    # Avoid email heuristics on arbitrary binary asset contents.
                    if suspected_secret_lines(raw.decode("utf-8", errors="surrogateescape")):
                        secret_found = True
                    continue
            else:
                incomplete = True
                continue
        except OSError:
            incomplete = True
            continue
        checked += 1
        if unapproved_email_lines(text):
            email_found = True
        if suspected_secret_lines(text):
            secret_found = True
    if email_found:
        print("ERROR: tracked source contains an unapproved contact email.")
    if secret_found:
        print("ERROR: tracked source contains a possible credential or private-key marker.")
    if incomplete:
        print("ERROR: public source content check incomplete; tracked paths could not be inspected.")
    if email_found or secret_found or incomplete:
        print("Values, paths and line numbers are withheld from CI logs; inspect locally.")
        return 1
    print(f"Public source content check OK: {checked} text files; Git commit metadata not scanned.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
