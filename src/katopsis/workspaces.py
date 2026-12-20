from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from katopsis.budget import estimate_tokens
from katopsis.discovery import IGNORED_DIRS
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.renderer import render_markdown
from katopsis.slicer import slice_codebase_map
from katopsis.stack import _parse_toml_minimal

_WS_MANIFESTS: frozenset[str] = frozenset(
    {
        "package.json",
        "pyproject.toml",
        "Cargo.toml",
        "go.mod",
        "composer.json",
        "pubspec.yaml",
        "pom.xml",
    }
)


def _expand_ws_pattern(root: Path, pattern: str) -> list[Path]:
    cleaned = pattern.strip().strip("./").rstrip("/")
    if not cleaned or cleaned.startswith("!"):
        return []
    matched: list[Path] = []
    for candidate in sorted(root.glob(cleaned)):
        if not candidate.is_dir():
            continue
        try:
            rel = candidate.resolve().relative_to(root)
        except ValueError:
            continue
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        matched.append(candidate.resolve())
    return matched


def _read_workspace_globs(root: Path) -> list[str]:
    globs: list[str] = []

    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            ws = data.get("workspaces")
            if isinstance(ws, list):
                globs.extend(str(x) for x in ws if isinstance(x, str))
            elif isinstance(ws, dict) and isinstance(ws.get("packages"), list):
                globs.extend(str(x) for x in ws["packages"] if isinstance(x, str))

    pnpm_ws = root / "pnpm-workspace.yaml"
    if pnpm_ws.is_file():
        try:
            raw = pnpm_ws.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raw = ""
        in_pkgs = False
        for line in raw.splitlines():
            stripped = line.split("#", 1)[0].strip()
            if not stripped:
                continue
            if re.match(r"^packages\s*:", stripped):
                in_pkgs = True
                continue
            if in_pkgs:
                if stripped.startswith("-"):
                    item = stripped[1:].strip().strip("'\"")
                    if item:
                        globs.append(item)
                elif not line.startswith((" ", "\t")):
                    in_pkgs = False

    cargo = root / "Cargo.toml"
    if cargo.is_file():
        try:
            data = _parse_toml_minimal(cargo.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            data = {}
        ws = data.get("workspace")
        if isinstance(ws, dict) and isinstance(ws.get("members"), list):
            globs.extend(str(x) for x in ws["members"] if isinstance(x, str))

    return globs


def discover_workspace_dirs(root: Path) -> list[Path]:
    """Discover monorepo workspace/package directories deterministically."""
    resolved = root.resolve()
    found: dict[str, Path] = {}

    for pat in _read_workspace_globs(resolved):
        for candidate in _expand_ws_pattern(resolved, pat):
            rel = candidate.relative_to(resolved).as_posix()
            if rel and rel != ".":
                found[rel] = candidate

    try:
        for entry in sorted(resolved.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name in IGNORED_DIRS:
                continue
            has_manifest = any((entry / name).is_file() for name in _WS_MANIFESTS) or any(
                entry.glob("*.csproj")
            )
            if has_manifest:
                rel = entry.resolve().relative_to(resolved).as_posix()
                found[rel] = entry.resolve()
    except OSError:
        pass

    return [found[k] for k in sorted(found)]


def _owning_workspace(rel_path: str, ws_rels: list[str]) -> str:
    # Check longest prefixes first so nested workspaces win cleanly.
    for ws in sorted(ws_rels, key=len, reverse=True):
        if rel_path.startswith(f"{ws}/"):
            return ws
    return ""


def scan_workspaces(
    root: Path,
    *,
    budget_tokens: int = 10_000,
    sub_budget_tokens: int = 5_000,
    include_git: bool = True,
    lang: str = "",
    extra_ignores: set[str] | None = None,
    use_cache: bool = True,
    write_files: bool = True,
) -> dict[str, Any]:
    """Generate a root index map plus per-workspace AI_CODEBASE_MAP.md micro-maps."""
    resolved = root.resolve()
    full_cmap = scan_codebase(
        ScanConfig(
            root=resolved,
            budget_tokens=budget_tokens,
            extra_ignores=set(extra_ignores or set()),
            include_git=include_git,
            lang=lang,
            use_cache=use_cache,
        )
    )
    ws_dirs = discover_workspace_dirs(resolved)
    ws_rels = [d.relative_to(resolved).as_posix() for d in ws_dirs]

    cross_edges: Counter[tuple[str, str]] = Counter()
    for src, dst in full_cmap.dependency_edges:
        w_src = _owning_workspace(src, ws_rels)
        w_dst = _owning_workspace(dst, ws_rels)
        if w_src and w_dst and w_src != w_dst:
            cross_edges[(w_src, w_dst)] += 1

    ws_summaries: list[dict[str, Any]] = []
    for ws_rel, ws_dir in zip(ws_rels, ws_dirs):
        seeds = [f.rel_path for f in full_cmap.files if f.rel_path.startswith(f"{ws_rel}/")]
        sub_map = slice_codebase_map(full_cmap, seeds, label=f"workspace:{ws_rel}", hops=0)
        sub_map.budget_tokens = max(1000, sub_budget_tokens)
        sub_md = render_markdown(sub_map)
        out_file = ws_dir / "AI_CODEBASE_MAP.md"
        if write_files:
            if out_file.is_symlink():
                raise PermissionError(f"Refusing to overwrite symbolic link: {out_file}")
            out_file.write_text(sub_md, encoding="utf-8", newline="\n")
        deps = sorted(dst for (src, dst) in cross_edges if src == ws_rel)
        ws_summaries.append(
            {
                "workspace": ws_rel,
                "map_path": f"{ws_rel}/AI_CODEBASE_MAP.md",
                "files": sub_map.total_files,
                "loc": sub_map.total_loc,
                "tokens": estimate_tokens(sub_md),
                "depends_on": deps,
            }
        )

    root_md = render_markdown(full_cmap)
    if ws_summaries:
        lines = [
            "## Workspace Micro-Maps",
            "| Workspace | Map | Files | LOC | Depends On |",
            "| :--- | :--- | ---: | ---: | :--- |",
        ]
        for s in ws_summaries:
            deps_str = ", ".join(f"`{d}`" for d in s["depends_on"]) if s["depends_on"] else "—"
            lines.append(
                f"| `{s['workspace']}` | `{s['map_path']}` | {s['files']} | {s['loc']:,} | {deps_str} |"
            )
        ws_block = "\n".join(lines)
        marker = "\n\n## 3. "
        idx = root_md.find(marker)
        if idx != -1:
            root_md = root_md[:idx] + "\n\n" + ws_block + root_md[idx:]
        else:
            root_md = root_md.rstrip() + "\n\n" + ws_block + "\n"

    root_map_path = resolved / "AI_CODEBASE_MAP.md"
    if write_files:
        if root_map_path.is_symlink():
            raise PermissionError(f"Refusing to overwrite symbolic link: {root_map_path}")
        root_map_path.write_text(root_md, encoding="utf-8", newline="\n")

    return {
        "root_map": str(root_map_path),
        "root_markdown": root_md,
        "workspaces": ws_summaries,
        "cross_workspace_edges": [
            (a, b, c) for (a, b), c in sorted(cross_edges.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
    }
