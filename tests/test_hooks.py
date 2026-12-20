from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from katopsis.cli import main
from katopsis.hooks import HOOK_MARKER_END, HOOK_MARKER_START


def _init_temp_repo(path: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(path), check=True, capture_output=True)


def test_install_update_and_uninstall_pre_commit_hook(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _init_temp_repo(tmp_path)
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"

    # Install with explicit Windows-style binary path
    rc = main(["hook", "install", str(tmp_path), "--binary", r"C:\Tools\katopsis.exe"])
    assert rc == 0
    assert hook_path.is_file()

    raw = hook_path.read_bytes()
    assert b"\r\n" not in raw  # Must always use LF for /bin/sh
    text = raw.decode("utf-8")
    assert HOOK_MARKER_START in text
    assert HOOK_MARKER_END in text
    assert "KATOPSIS=C:/Tools/katopsis.exe" in text
    assert "git check-ignore -q AI_CODEBASE_MAP.md" in text
    assert "scan ." in text

    # Status reports installed
    rc = main(["hook", "status", str(tmp_path)])
    assert rc == 0
    assert "installed" in capsys.readouterr().out

    # Re-install updates idempotently (single marker block) with extra flags
    rc = main(
        [
            "hook",
            "install",
            str(tmp_path),
            "--binary",
            r"C:\Tools\katopsis.exe",
            "--budget",
            "6000",
            "--lang",
            "el",
            "--ignore",
            "*.gen.ts",
        ]
    )
    assert rc == 0
    updated = hook_path.read_text(encoding="utf-8")
    assert updated.count(HOOK_MARKER_START) == 1
    assert updated.count(HOOK_MARKER_END) == 1
    assert "--budget 6000" in updated
    assert "--lang el" in updated
    assert "--ignore '*.gen.ts'" in updated

    # Uninstall deletes the hook file when nothing else remains
    rc = main(["hook", "uninstall", str(tmp_path)])
    assert rc == 0
    assert not hook_path.exists()


def test_hook_preserves_existing_user_pre_commit(tmp_path: Path) -> None:
    _init_temp_repo(tmp_path)
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    hook_path.write_text("#!/bin/sh\necho custom-check\n", encoding="utf-8", newline="\n")

    assert main(["hook", "install", str(tmp_path), "--binary", "katopsis"]) == 0
    installed = hook_path.read_text(encoding="utf-8")
    assert "echo custom-check" in installed
    assert HOOK_MARKER_START in installed
    assert "command -v \"$KATOPSIS\"" in installed

    assert main(["hook", "uninstall", str(tmp_path)]) == 0
    assert hook_path.is_file()
    after = hook_path.read_text(encoding="utf-8")
    assert "echo custom-check" in after
    assert HOOK_MARKER_START not in after
    assert HOOK_MARKER_END not in after


def test_hook_outside_git_repo_returns_nonzero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Stop git from walking up into the parent katopsis repository.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    rc = main(["hook", "install", str(tmp_path)])
    assert rc == 1
    assert "Not a Git repository" in capsys.readouterr().err


def test_pre_commit_hooks_yaml_valid() -> None:
    cfg = Path(__file__).resolve().parent.parent / ".pre-commit-hooks.yaml"
    assert cfg.is_file()
    text = cfg.read_text(encoding="utf-8")
    assert "id: katopsis-scan" in text
    assert "id: katopsis-check" in text
    assert "entry: katopsis scan ." in text
    assert "entry: katopsis check ." in text
