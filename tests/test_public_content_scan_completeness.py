"""A partial public-source scan must never report success or leak diagnostics."""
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
                        lambda *args, **kwargs: b"synthetic-private-path\0")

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
                        lambda *args, **kwargs: b"text.txt\0binary.dat\0")

    assert scanner.main() == 0
    assert "check OK" in capsys.readouterr().out
