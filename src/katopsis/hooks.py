from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

HOOK_MARKER_START = "# >>> katopsis pre-commit >>>"
HOOK_MARKER_END = "# <<< katopsis pre-commit <<<"
_MINIMAL_BOILERPLATE_LINES: frozenset[str] = frozenset(
    {
        "#!/bin/sh",
        "#!/usr/bin/env sh",
        "#!/bin/bash",
        "#!/usr/bin/env bash",
        "set -e",
    }
)


def resolve_katopsis_executable() -> str:
    """Resolve the best portable command/path for invoking Katopsis from a Git hook."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().as_posix()

    if shutil.which("katopsis"):
        return "katopsis"

    exe_name = "katopsis.exe" if sys.platform == "win32" else "katopsis"
    sibling = Path(sys.executable).resolve().parent / exe_name
    if sibling.is_file():
        return sibling.as_posix()
    return "katopsis"


def find_git_hooks_dir(root: Path) -> Path:
    """Return the resolved Git hooks directory (supports worktrees and core.hooksPath)."""
    resolved = root.resolve()
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks"],
            cwd=str(resolved),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Failed to query Git hooks directory: {exc}") from exc

    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"Not a Git repository: {resolved}")

    raw_path = Path(proc.stdout.strip())
    if raw_path.is_absolute():
        return raw_path.resolve()
    return (resolved / raw_path).resolve()


def _normalize_exe_for_shell(executable: str) -> str:
    cleaned = executable.strip()
    if "\\" in cleaned or (len(cleaned) >= 2 and cleaned[1] == ":"):
        return cleaned.replace("\\", "/")
    return cleaned


def render_hook_block(
    *,
    executable: str,
    budget: int | None = None,
    lang: str = "",
    extra_ignores: list[str] | None = None,
) -> str:
    """Render the deterministic, LF-safe marked Katopsis block for .git/hooks/pre-commit."""
    exe_posix = _normalize_exe_for_shell(executable)
    exe_quoted = shlex.quote(exe_posix)

    cmd_args = ["scan", "."]
    if budget is not None:
        cmd_args.extend(["--budget", str(int(budget))])
    cleaned_lang = lang.strip()
    if cleaned_lang:
        cmd_args.extend(["--lang", cleaned_lang])
    for pat in sorted({p.strip() for p in (extra_ignores or []) if p.strip()}):
        cmd_args.extend(["--ignore", pat])
    args_str = " ".join(shlex.quote(a) for a in cmd_args)

    if "/" in exe_posix:
        guard = (
            'if [ ! -x "$KATOPSIS" ] && [ ! -f "$KATOPSIS" ]; then\n'
            '  echo "katopsis pre-commit: $KATOPSIS not found, skipping map update." >&2\n'
            "  exit 0\n"
            "fi"
        )
    else:
        guard = (
            'if ! command -v "$KATOPSIS" >/dev/null 2>&1; then\n'
            '  echo "katopsis pre-commit: $KATOPSIS not found in PATH, skipping map update." >&2\n'
            "  exit 0\n"
            "fi"
        )

    lines = [
        HOOK_MARKER_START,
        'REPO_ROOT="$(git rev-parse --show-toplevel)"',
        'cd "$REPO_ROOT"',
        f"KATOPSIS={exe_quoted}",
        guard,
        f'"$KATOPSIS" {args_str} >/dev/null',
        "if ! git check-ignore -q AI_CODEBASE_MAP.md; then",
        "  git add AI_CODEBASE_MAP.md",
        "fi",
        HOOK_MARKER_END,
    ]
    return "\n".join(lines)


def _find_marker_span(text: str) -> tuple[int, int] | None:
    start = text.find(HOOK_MARKER_START)
    if start == -1:
        return None
    end = text.find(HOOK_MARKER_END, start)
    if end == -1:
        return None
    end += len(HOOK_MARKER_END)
    return start, end


def _make_executable(path: Path) -> None:
    try:
        mode = os.stat(path).st_mode
        os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def get_hook_status(root: Path) -> tuple[Path, bool]:
    """Return (pre_commit_path, is_installed)."""
    hook_path = find_git_hooks_dir(root) / "pre-commit"
    if not hook_path.is_file():
        return hook_path, False
    text = hook_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    return hook_path, _find_marker_span(text) is not None


def install_pre_commit_hook(
    root: Path,
    *,
    executable: str | None = None,
    budget: int | None = None,
    lang: str = "",
    extra_ignores: list[str] | None = None,
) -> tuple[Path, str]:
    """Install or update the Katopsis pre-commit hook without clobbering existing hooks."""
    hooks_dir = find_git_hooks_dir(root)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"

    exe = executable.strip() if executable and executable.strip() else resolve_katopsis_executable()
    block = render_hook_block(
        executable=exe,
        budget=budget,
        lang=lang,
        extra_ignores=extra_ignores,
    )

    status = "installed"
    if hook_path.is_file():
        existing = hook_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        span = _find_marker_span(existing)
        if span is not None:
            start, end = span
            new_text = existing[:start] + block + existing[end:]
            if not new_text.endswith("\n"):
                new_text += "\n"
            status = "updated"
        elif existing.strip():
            base = existing if existing.endswith("\n") else existing + "\n"
            new_text = f"{base}\n{block}\n"
        else:
            new_text = f"#!/bin/sh\nset -e\n\n{block}\n"
    else:
        new_text = f"#!/bin/sh\nset -e\n\n{block}\n"

    hook_path.write_text(new_text, encoding="utf-8", newline="\n")
    _make_executable(hook_path)
    return hook_path, status


def uninstall_pre_commit_hook(root: Path) -> tuple[Path, bool]:
    """Remove the Katopsis block from pre-commit; delete the file if nothing else remains."""
    hook_path = find_git_hooks_dir(root) / "pre-commit"
    if not hook_path.is_file():
        return hook_path, False

    existing = hook_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    span = _find_marker_span(existing)
    if span is None:
        return hook_path, False

    start, end = span
    before = existing[:start].rstrip("\n")
    after = existing[end:].lstrip("\n")
    parts = [p for p in (before, after) if p]
    remaining = ("\n\n".join(parts) + "\n") if parts else ""

    non_empty = [line.strip() for line in remaining.splitlines() if line.strip()]
    if not non_empty or all(line in _MINIMAL_BOILERPLATE_LINES for line in non_empty):
        hook_path.unlink()
    else:
        hook_path.write_text(remaining, encoding="utf-8", newline="\n")
        _make_executable(hook_path)
    return hook_path, True
