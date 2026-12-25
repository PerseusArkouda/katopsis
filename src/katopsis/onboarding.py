from __future__ import annotations

from pathlib import Path
from typing import Any

from katopsis.budget import estimate_tokens
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.hooks import SUPPORTED_HOOKS, install_hooks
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
    "`AI_CODEBASE_MAP.md` is an optional deterministic routing index. Read it once when orienting on "
    "architecture, entry points, routes, or dependencies; skip it for known-file edits, and do not "
    "reload it on every turn or in subagents. Refresh after structural changes or before committing "
    "(if no git hook) with `katopsis scan .`."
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
    """Return a concise, ready-to-paste Katopsis routing playbook."""
    cmd = command.strip() or "katopsis"
    if " " in cmd and not (cmd.startswith('"') and cmd.endswith('"')):
        cmd = f'"{cmd}"'
    return (
        "## Codebase Map (Katopsis)\n\n"
        "- `AI_CODEBASE_MAP.md` is an optional deterministic routing index. Read it once for broad "
        "architecture, entry-point, route, or dependency orientation before wide searches; skip it "
        "when target files are known or for small edits, and do not reload it each turn or in subagents.\n"
        f"- Targeted module slice (large repos): `{cmd} scan . --focus <term> --hops 2 --stdout` (or `{cmd} scan . --workspaces` for monorepos).\n"
        f"- Changes / drift: `{cmd} diff . --stdout` | `{cmd} check .`.\n"
        f"- Refresh before committing (if no git hook): `{cmd} scan .`.\n"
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
    refresh_on_move: bool = False,
) -> dict[str, Any]:
    """One-step onboarding: generate map, install Git hooks, and add agent rule."""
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
    hooks_installed: list[str] = []
    if install_hook:
        try:
            hook_names = SUPPORTED_HOOKS if refresh_on_move else ("pre-commit",)
            results = install_hooks(
                resolved,
                hook_names=hook_names,
                executable=executable,
                budget=budget_tokens if budget_tokens != 10_000 else None,
                lang=lang,
                extra_ignores=sorted(ignores) if ignores else None,
            )
            hp, hs = results["pre-commit"]
            hook_status = hs
            hook_path = str(hp)
            hooks_installed = list(results.keys())
        except RuntimeError:
            hook_status = "not_git_repo"

    rule_status = "skipped"
    rule_file = ""
    if add_agent_rule:
        # Always write portable `katopsis` into project instruction files that may be committed.
        rp, rs = ensure_agent_instruction(resolved, command="katopsis")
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
        "hooks_installed": hooks_installed,
        "rule_file": rule_file,
        "rule_status": rule_status,
    }
