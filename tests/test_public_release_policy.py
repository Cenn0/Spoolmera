"""Regression guards for public source and redistributable license documentation."""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from scripts.check_public_content import (is_unapproved_email, suspected_secret_lines,
                                         unapproved_email_lines)
from scripts.collect_python_licenses import parse_pins

ROOT = Path(__file__).resolve().parent.parent


def test_example_and_noreply_addresses_are_accepted():
    for address in ("tester@example.com", "someone@example.org",
                    "198997962+Cenn0@users.noreply.github.com", "noreply@github.com"):
        assert not is_unapproved_email(address)


def test_private_email_detector_does_not_emit_original_address():
    test_address = "person" + "@" + "private-domain.tld"
    assert unapproved_email_lines("safe@example.org\nName <" + test_address + ">\n") == [2]
    assert is_unapproved_email(test_address)



def test_public_guard_finds_synthetic_credential_markers_without_real_keys():
    # Build synthetic markers at runtime so no token-like fixture is committed.
    samples = [
        "gh" + "p_" + "A" * 36,
        "github_" + "pat_" + "B" * 45,
        "AK" + "IA" + "C" * 16,
        "-----BEGIN " + "OPENSSH " + "PRIVATE KEY-----",
    ]
    assert suspected_secret_lines("safe\n" + "\n".join(samples)) == [2, 3, 4, 5]


def test_public_guard_rejects_only_high_confidence_patterns():
    normal = "ghp_short\ngithub_pat_short\nAKIA_EXAMPLE\n-----BEGIN PUBLIC KEY-----"
    assert suspected_secret_lines(normal) == []
    two_on_one_line = "gh" + "s_" + "D" * 36 + " " + "AS" + "IA" + "E" * 16
    assert suspected_secret_lines(two_on_one_line) == [1]



def test_public_guard_never_logs_sensitive_values_or_source_paths(tmp_path, monkeypatch, capsys):
    import scripts.check_public_content as scanner

    marker = "gh" + "p_" + "A" * 36
    contact = "person" + "@" + "private-domain.test"
    (tmp_path / "tracked.txt").write_text(marker + "\n" + contact + "\n", encoding="utf-8")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\ttracked.txt\0")

    assert scanner.main() == 1
    output = capsys.readouterr().out
    assert marker not in output
    assert contact not in output
    assert "tracked.txt" not in output
    assert "credential" in output and "contact" in output


def test_public_guard_never_reads_untracked_symlink_target(tmp_path, monkeypatch, capsys):
    import scripts.check_public_content as scanner

    marker = "gh" + "p_" + "Z" * 36
    outside = tmp_path.parent / (tmp_path.name + "-outside-target")
    outside.write_text(marker, encoding="utf-8")
    try:
        try:
            (tmp_path / "tracked-link").symlink_to(outside)
        except (OSError, NotImplementedError):
            pytest.skip("Filesystem does not allow creating symlinks")
        monkeypatch.setattr(scanner, "ROOT", tmp_path)
        monkeypatch.setattr(scanner.subprocess, "check_output",
                            lambda *args, **kwargs: b"120000 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\ttracked-link\0")

        assert scanner.main() == 0
        output = capsys.readouterr().out
        assert marker not in output
        assert str(outside) not in output
    finally:
        outside.unlink(missing_ok=True)


def test_public_guard_scans_link_text_without_leaking_it(tmp_path, monkeypatch, capsys):
    import scripts.check_public_content as scanner

    marker = "gh" + "s_" + "Q" * 36
    try:
        (tmp_path / "tracked-link").symlink_to(tmp_path / marker)
    except (OSError, NotImplementedError):
        pytest.skip("Filesystem does not allow creating symlinks")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"120000 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\ttracked-link\0")

    assert scanner.main() == 1
    output = capsys.readouterr().out
    assert "credential" in output
    assert marker not in output
    assert str(tmp_path) not in output


def test_runtime_requirements_are_pinned():
    pins = parse_pins((ROOT / "requirements.txt").read_text(encoding="utf-8"))
    assert pins["fastapi"][1]
    assert pins["uvicorn"][1]
    assert pins["qrcode"][1]


def test_lockfile_runtime_components_have_license_metadata():
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text(encoding="utf-8"))
    runtime = [(name, pkg) for name, pkg in lock["packages"].items()
               if name.startswith("node_modules/") and not pkg.get("dev")
               and not pkg.get("devOptional")]
    assert runtime
    for name, pkg in runtime:
        assert pkg.get("license"), name


def test_container_ci_and_tagged_release_ship_notices():
    docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    release = (ROOT / ".github/workflows/release-test.yml").read_text(encoding="utf-8")
    assert "COPY LICENSE THIRD_PARTY_LICENSES.md /usr/share/doc/spoolmera/" in docker
    assert "python-licenses.txt" in docker
    assert "npm-licenses.txt" in docker
    assert "cp LICENSE THIRD_PARTY_LICENSES.md test-release/" in release
    assert "frontend-sbom.cdx.json" in ci
    assert "Verify generated SBOM without uploading" in ci
    assert "actions/upload-artifact" not in ci
    assert "actions/upload-artifact" not in release


def test_public_guard_scans_tracked_file_names(tmp_path, monkeypatch, capsys):
    import scripts.check_public_content as scanner

    marker = "gh" + "p_" + "Z" * 36
    contact = "person" + "@" + "private-domain.test"
    names = [marker + ".txt", contact + ".txt"]
    for name in names:
        (tmp_path / name).write_text("ordinary content", encoding="utf-8")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"\0".join(b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\t" + name.encode() for name in names) + b"\0")

    assert scanner.main() == 1
    output = capsys.readouterr().out
    assert "credential" in output and "contact" in output
    assert marker not in output and contact not in output


def test_public_guard_finds_ascii_credential_in_invalid_utf8(tmp_path, monkeypatch, capsys):
    import scripts.check_public_content as scanner

    marker = "gh" + "p_" + "Z" * 36
    (tmp_path / "mixed.dat").write_bytes(b"\xff\n" + marker.encode("ascii") + b"\n")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\tmixed.dat\0")

    assert scanner.main() == 1
    output = capsys.readouterr().out
    assert "credential" in output
    assert marker not in output and "mixed.dat" not in output


def test_public_guard_allows_binary_without_credential(tmp_path, monkeypatch, capsys):
    import scripts.check_public_content as scanner

    (tmp_path / "asset.dat").write_bytes(b"\xff\x00\x01ordinary asset")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\tasset.dat\0")

    assert scanner.main() == 0
    assert "asset.dat" not in capsys.readouterr().out
