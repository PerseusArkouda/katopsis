from __future__ import annotations

from pathlib import Path
from typing import Any

from katopsis.budget import estimate_tokens
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.hooks import install_pre_commit_hook, resolve_katopsis_executable
from katopsis.renderer import render_markdown

AGENT_INSTRUCTION_CANDIDATES: tuple[str, ...] = (
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
    ".windsurfrules",
    ".github/copilot-instructions.md",
)

AGENT_RULE_LINE = (
    "Read `AI_CODEBASE_MAP.md` before exploring the repository to understand architecture, "
    "entry points, routes, and verified commands. After structural changes (or before committing), "
    "run `katopsis scan .` to keep it up to date."
)


def find_agent_instruction_file(root: Path) -> Path:
    """Return the first existing AI agent instruction file, or root / 'AGENTS.md'."""
    resolved = root.resolve()
    for rel in AGENT_INSTRUCTION_CANDIDATES:
        candidate = resolved / rel
        if candidate.is_file():
            return candidate
    return resolved / "AGENTS.md"


def format_agent_rules(command: str = "katopsis") -> str:
    """Return a concise, ready-to-paste Katopsis agent playbook."""
    cmd = command.strip() or "katopsis"
    if " " in cmd and not (cmd.startswith('"') and cmd.endswith('"')):
        cmd = f'"{cmd}"'
    return (
        "## Codebase Map (Katopsis)\n\n"
        "- Read `AI_CODEBASE_MAP.md` first. It is deterministically generated from disk: "
        "answer architecture, entry-point, route, symbol, and dependency questions directly from it, "
        "and open source files only when line-level implementation details are needed.\n"
        "- For deep work on a specific feature, symbol, or module (especially on large repos), "
        f"fetch an on-demand focused slice instead of scanning dozens of files: `{cmd} scan . --focus <term> --hops 2 --stdout`.\n"
        f"- For recent changes or PR reviews, run `{cmd} diff . --stdout` (and `{cmd} check .` to verify map freshness).\n"
        f"- After structural changes or before committing, refresh the map with `{cmd} scan .`.\n"
    )


def ensure_agent_instruction(
    root: Path,
    target_file: Path | None = None,
    *,
    command: str = "katopsis",
) -> tuple[Path, str]:
    """Safely ensure the AI agent instruction file references AI_CODEBASE_MAP.md."""
    resolved = root.resolve()
    path = target_file.resolve() if target_file is not None else find_agent_instruction_file(resolved)
    if path.is_symlink():
        raise PermissionError(f"Refusing to modify symbolic link: {path}")

    section = format_agent_rules(command)
    if path.is_file():
        existing = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        if "ai_codebase_map.md" in existing.lower():
            return path, "already_present"
        trimmed = existing.rstrip("\n")
        content = f"{trimmed}\n\n{section}" if trimmed else section
        path.write_text(content, encoding="utf-8", newline="\n")
        return path, "updated"

    path.parent.mkdir(parents=True, exist_ok=True)
    content = f"# Agent Instructions\n\n{section}"
    path.write_text(content, encoding="utf-8", newline="\n")
    return path, "created"


def init_project(
    root: Path,
    *,
    budget_tokens: int = 10_000,
    lang: str = "",
    include_git: bool = True,
    extra_ignores: set[str] | None = None,
    install_hook: bool = True,
    add_agent_rule: bool = True,
    executable: str | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """One-step onboarding: generate map, install pre-commit hook, and add agent rule."""
    resolved = root.resolve()
    if not resolved.is_dir():
        raise FileNotFoundError(f"Directory not found: {resolved}")

    ignores = set(extra_ignores or set())
    cmap = scan_codebase(
        ScanConfig(
            root=resolved,
            budget_tokens=budget_tokens,
            extra_ignores=ignores,
            include_git=include_git,
            lang=lang,
            use_cache=use_cache,
        )
    )
    md = render_markdown(cmap)
    map_path = resolved / "AI_CODEBASE_MAP.md"
    if map_path.is_symlink():
        raise PermissionError(f"Refusing to overwrite symbolic link: {map_path}")
    map_path.write_text(md, encoding="utf-8", newline="\n")

    hook_status = "skipped"
    hook_path = ""
    if install_hook:
        try:
            hp, hs = install_pre_commit_hook(
                resolved,
                executable=executable,
                budget=budget_tokens if budget_tokens != 10_000 else None,
                lang=lang,
                extra_ignores=sorted(ignores) if ignores else None,
            )
            hook_status = hs
            hook_path = str(hp)
        except RuntimeError:
            hook_status = "not_git_repo"

    rule_status = "skipped"
    rule_file = ""
    if add_agent_rule:
        resolved_cmd = executable or resolve_katopsis_executable()
        rp, rs = ensure_agent_instruction(resolved, command=resolved_cmd)
        rule_status = rs
        try:
            rule_file = rp.relative_to(resolved).as_posix()
        except ValueError:
            rule_file = str(rp)

    return {
        "map_path": str(map_path),
        "total_files": cmap.total_files,
        "total_loc": cmap.total_loc,
        "estimated_tokens": estimate_tokens(md),
        "hook_status": hook_status,
        "hook_path": hook_path,
        "rule_file": rule_file,
        "rule_status": rule_status,
    }
