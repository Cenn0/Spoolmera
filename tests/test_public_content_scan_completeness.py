"""A partial public-source scan must never report success or leak diagnostics."""
import codecs
from pathlib import Path
import subprocess

import pytest

from scripts import check_public_content as scanner


@pytest.mark.parametrize("kind", ["missing", "directory", "unreadable"])
def test_unscannable_tracked_path_fails_closed(tmp_path, monkeypatch, capsys, kind):
    path = tmp_path / "synthetic-private-path"
    if kind == "directory":
        path.mkdir()
    elif kind == "unreadable":
        path.write_text("ordinary content", encoding="utf-8")

        def fail_read(self):
            raise OSError("synthetic-private-read-diagnostic")

        monkeypatch.setattr(Path, "read_bytes", fail_read)
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\tsynthetic-private-path\0")

    assert scanner.main() == 1
    captured = capsys.readouterr()
    assert "incomplete" in captured.out.lower()
    assert "synthetic-private" not in captured.out + captured.err
    assert "check OK" not in captured.out


@pytest.mark.parametrize("error", [OSError("synthetic-private-git-diagnostic"),
                                   subprocess.CalledProcessError(1, ["git"])])
def test_git_enumeration_error_is_sanitized(monkeypatch, capsys, error):
    def fail_git(*args, **kwargs):
        assert kwargs["stderr"] == subprocess.DEVNULL
        raise error

    monkeypatch.setattr(scanner.subprocess, "check_output", fail_git)
    assert scanner.main() == 1
    captured = capsys.readouterr()
    assert "incomplete" in captured.out.lower()
    assert "synthetic-private" not in captured.out + captured.err
    assert "check OK" not in captured.out


def test_readable_text_and_binary_still_pass(tmp_path, monkeypatch, capsys):
    (tmp_path / "text.txt").write_text("ordinary content", encoding="utf-8")
    (tmp_path / "binary.dat").write_bytes(b"\xff\x00ordinary content")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\ttext.txt\0" + b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\tbinary.dat\0")

    assert scanner.main() == 0
    assert "check OK" in capsys.readouterr().out


@pytest.mark.parametrize("outside", [False, True])
def test_symlinked_parent_is_rejected_without_reading_target(tmp_path, monkeypatch, capsys, outside):
    root = tmp_path / "repo"
    root.mkdir()
    target = (tmp_path if outside else root) / "other-directory"
    target.mkdir()
    (target / "tracked.txt").write_text("ordinary content", encoding="utf-8")
    (root / "nested").symlink_to(target, target_is_directory=True)
    monkeypatch.setattr(scanner, "ROOT", root)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\tnested/tracked.txt\0")
    reads = []
    original_read = Path.read_bytes

    def record_read(self):
        reads.append(self)
        return original_read(self)

    monkeypatch.setattr(Path, "read_bytes", record_read)
    assert scanner.main() == 1
    assert not reads
    captured = capsys.readouterr()
    assert "incomplete" in captured.out.lower()
    assert "other-directory" not in captured.out + captured.err
    assert "check OK" not in captured.out


def test_tracked_leaf_symlink_still_scans_only_link_text(tmp_path, monkeypatch, capsys):
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "link").symlink_to("missing-target")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"120000 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\tnested/link\0")
    assert scanner.main() == 0
    assert "check OK" in capsys.readouterr().out


@pytest.mark.parametrize("tracked_mode,actual_link", [("100644", True), ("120000", False)])
def test_substituted_leaf_entry_type_fails_closed(tmp_path, monkeypatch, capsys, tracked_mode, actual_link):
    path = tmp_path / "tracked-entry"
    if actual_link:
        path.symlink_to("missing-target")
    else:
        path.write_text("ordinary content", encoding="utf-8")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    entry = (tracked_mode + " " + "a" * 40 + " 0\ttracked-entry\0").encode()
    monkeypatch.setattr(scanner.subprocess, "check_output", lambda *args, **kwargs: entry)
    assert scanner.main() == 1
    assert "incomplete" in capsys.readouterr().out.lower()


def test_unmerged_index_entry_fails_closed(tmp_path, monkeypatch, capsys):
    (tmp_path / "tracked.txt").write_text("ordinary content", encoding="utf-8")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    entry = ("100644 " + "a" * 40 + " 2\ttracked.txt\0").encode()
    monkeypatch.setattr(scanner.subprocess, "check_output", lambda *args, **kwargs: entry)
    assert scanner.main() == 1
    assert "incomplete" in capsys.readouterr().out.lower()


@pytest.mark.parametrize("original_link", [False, True])
def test_real_git_index_detects_leaf_substitution(tmp_path, monkeypatch, capsys, original_link):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / "tracked-entry"
    if original_link:
        path.symlink_to("missing-target")
    else:
        path.write_text("ordinary content", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "-c", "core.symlinks=true", "add", "--", path.name], check=True)
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    assert scanner.main() == 0
    capsys.readouterr()
    path.unlink()
    if original_link:
        path.write_text("ordinary content", encoding="utf-8")
    else:
        path.symlink_to("missing-target")
    assert scanner.main() == 1
    assert "incomplete" in capsys.readouterr().out.lower()


@pytest.mark.parametrize("bom, encoding", [
    (b"", "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
])
def test_encrypted_pem_and_bom_text_are_scanned(tmp_path, monkeypatch, capsys, bom, encoding):
    path = tmp_path / "tracked.txt"
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner.subprocess, "check_output",
                        lambda *args, **kwargs: b"100644 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0\ttracked.txt\0")
    # Assemble a synthetic marker at runtime, never commit actual key material.
    marker = "-----BEGIN " + "ENCRYPTED " + "PRIVATE KEY-----"
    path.write_bytes(bom + marker.encode(encoding))
    assert scanner.main() == 1
    captured = capsys.readouterr()
    assert "credential" in captured.out
    assert marker not in captured.out + captured.err
    path.write_bytes(bom + "ordinary public documentation".encode(encoding))
    assert scanner.main() == 0
    assert "check OK" in capsys.readouterr().out
