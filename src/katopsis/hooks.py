from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

SUPPORTED_HOOKS: tuple[str, ...] = ("pre-commit", "post-checkout", "post-merge")
MOVE_HOOKS: tuple[str, ...] = ("post-checkout", "post-merge")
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


def hook_markers(hook_name: str) -> tuple[str, str]:
    """Return (start_marker, end_marker) for a supported Katopsis Git hook."""
    if hook_name not in SUPPORTED_HOOKS:
        raise ValueError(f"Unsupported hook name: {hook_name!r} (expected one of {SUPPORTED_HOOKS})")
    return (
        f"# >>> katopsis {hook_name} >>>",
        f"# <<< katopsis {hook_name} <<<",
    )


def is_map_tracked(root: Path, filename: str = "AI_CODEBASE_MAP.md") -> bool:
    """Return True if filename is tracked in Git at root."""
    resolved = root.resolve()
    try:
        proc = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", filename],
            cwd=str(resolved),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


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
    hook_name: str = "pre-commit",
) -> str:
    """Render the deterministic, LF-safe marked Katopsis block for a Git hook."""
    start_marker, end_marker = hook_markers(hook_name)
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
        missing_cond = '[ ! -x "$KATOPSIS" ] && [ ! -f "$KATOPSIS" ]'
        missing_msg = f"katopsis {hook_name}: $KATOPSIS not found, skipping map update."
    else:
        missing_cond = '! command -v "$KATOPSIS" >/dev/null 2>&1'
        missing_msg = f"katopsis {hook_name}: $KATOPSIS not found in PATH, skipping map update."

    if hook_name == "pre-commit":
        lines = [
            start_marker,
            'if [ "${KATOPSIS_SKIP_HOOK:-0}" != "1" ]; then',
            '  REPO_ROOT="$(git rev-parse --show-toplevel)"',
            f"  KATOPSIS={exe_quoted}",
            f"  if {missing_cond}; then",
            f'    echo "{missing_msg}" >&2',
            "  else",
            "    (",
            '      cd "$REPO_ROOT"',
            f'      KATOPSIS_SKIP_HOOK=1 "$KATOPSIS" {args_str} >/dev/null',
            "      if ! git check-ignore -q AI_CODEBASE_MAP.md; then",
            "        git add AI_CODEBASE_MAP.md",
            "      fi",
            "    )",
            "  fi",
            "fi",
            end_marker,
        ]
        return "\n".join(lines)

    outer_cond = (
        '[ "${KATOPSIS_SKIP_HOOK:-0}" != "1" ] && [ "${3:-0}" = "1" ]'
        if hook_name == "post-checkout"
        else '[ "${KATOPSIS_SKIP_HOOK:-0}" != "1" ]'
    )
    lines = [
        start_marker,
        f"if {outer_cond}; then",
        '  REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || true)"',
        '  if [ -n "$REPO_ROOT" ] && ! git -C "$REPO_ROOT" ls-files --error-unmatch -- AI_CODEBASE_MAP.md >/dev/null 2>&1; then',
        f"    KATOPSIS={exe_quoted}",
        f"    if {missing_cond}; then",
        f'      echo "{missing_msg}" >&2',
        "    else",
        "      (",
        f'        cd "$REPO_ROOT" && KATOPSIS_SKIP_HOOK=1 "$KATOPSIS" {args_str} >/dev/null 2>&1',
        "      ) || true",
        "    fi",
        "  fi",
        "fi",
        end_marker,
    ]
    return "\n".join(lines)


def _find_marker_span(
    text: str,
    start_marker: str = HOOK_MARKER_START,
    end_marker: str = HOOK_MARKER_END,
) -> tuple[int, int] | None:
    start = text.find(start_marker)
    if start == -1:
        return None
    end = text.find(end_marker, start)
    if end == -1:
        return None
    end += len(end_marker)
    return start, end


def _make_executable(path: Path) -> None:
    try:
        mode = os.stat(path).st_mode
        os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def get_hooks_status(root: Path) -> dict[str, Any]:
    """Return status for all supported Katopsis Git hooks and tracked-map state."""
    hooks_dir = find_git_hooks_dir(root)
    hooks: dict[str, dict[str, Any]] = {}
    for name in SUPPORTED_HOOKS:
        hook_path = hooks_dir / name
        installed = False
        if hook_path.is_file():
            text = hook_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            start_marker, end_marker = hook_markers(name)
            installed = _find_marker_span(text, start_marker, end_marker) is not None
        hooks[name] = {"installed": installed, "path": str(hook_path)}
    return {
        "hooks_dir": str(hooks_dir),
        "hooks": hooks,
        "pre_commit": hooks["pre-commit"]["installed"],
        "post_checkout": hooks["post-checkout"]["installed"],
        "post_merge": hooks["post-merge"]["installed"],
        "refresh_on_move": hooks["post-checkout"]["installed"] and hooks["post-merge"]["installed"],
        "map_tracked": is_map_tracked(root),
    }


def get_hook_status(root: Path) -> tuple[Path, bool]:
    """Return (pre_commit_path, is_installed)."""
    hook_path = find_git_hooks_dir(root) / "pre-commit"
    if not hook_path.is_file():
        return hook_path, False
    text = hook_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    return hook_path, _find_marker_span(text) is not None


def install_hook(
    root: Path,
    hook_name: str,
    *,
    executable: str | None = None,
    budget: int | None = None,
    lang: str = "",
    extra_ignores: list[str] | None = None,
) -> tuple[Path, str]:
    """Install or update a supported Katopsis Git hook without clobbering existing hooks."""
    start_marker, end_marker = hook_markers(hook_name)
    hooks_dir = find_git_hooks_dir(root)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / hook_name

    exe = executable.strip() if executable and executable.strip() else resolve_katopsis_executable()
    block = render_hook_block(
        executable=exe,
        budget=budget,
        lang=lang,
        extra_ignores=extra_ignores,
        hook_name=hook_name,
    )

    status = "installed"
    if hook_path.is_file():
        existing = hook_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        span = _find_marker_span(existing, start_marker, end_marker)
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


def install_hooks(
    root: Path,
    *,
    hook_names: tuple[str, ...] | list[str] = ("pre-commit",),
    executable: str | None = None,
    budget: int | None = None,
    lang: str = "",
    extra_ignores: list[str] | None = None,
) -> dict[str, tuple[Path, str]]:
    """Install or update multiple supported Katopsis Git hooks."""
    results: dict[str, tuple[Path, str]] = {}
    for name in hook_names:
        results[name] = install_hook(
            root,
            name,
            executable=executable,
            budget=budget,
            lang=lang,
            extra_ignores=extra_ignores,
        )
    return results


def install_pre_commit_hook(
    root: Path,
    *,
    executable: str | None = None,
    budget: int | None = None,
    lang: str = "",
    extra_ignores: list[str] | None = None,
) -> tuple[Path, str]:
    """Install or update the Katopsis pre-commit hook without clobbering existing hooks."""
    return install_hook(
        root,
        "pre-commit",
        executable=executable,
        budget=budget,
        lang=lang,
        extra_ignores=extra_ignores,
    )


def uninstall_hook(root: Path, hook_name: str) -> tuple[Path, bool]:
    """Remove the Katopsis block from a Git hook; delete the file if nothing else remains."""
    start_marker, end_marker = hook_markers(hook_name)
    hook_path = find_git_hooks_dir(root) / hook_name
    if not hook_path.is_file():
        return hook_path, False

    existing = hook_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    span = _find_marker_span(existing, start_marker, end_marker)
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


def uninstall_hooks(
    root: Path,
    *,
    hook_names: tuple[str, ...] | list[str] = SUPPORTED_HOOKS,
) -> dict[str, tuple[Path, bool]]:
    """Remove Katopsis blocks from multiple supported Git hooks."""
    results: dict[str, tuple[Path, bool]] = {}
    for name in hook_names:
        results[name] = uninstall_hook(root, name)
    return results


def uninstall_pre_commit_hook(root: Path) -> tuple[Path, bool]:
    """Remove the Katopsis block from pre-commit; delete the file if nothing else remains."""
    return uninstall_hook(root, "pre-commit")
