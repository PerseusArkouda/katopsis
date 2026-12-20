from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from katopsis.engine import ScanConfig, scan_codebase
from katopsis.models import CodebaseMap
from katopsis.renderer import render_markdown
from katopsis.slicer import expand_neighborhood, slice_codebase_map


def _run_git_lines(root: Path, args: list[str], timeout: int = 10) -> list[str] | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return [line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        return None


def collect_changed_files(root: Path, base: str = "") -> tuple[list[str], str]:
    """Return (sorted changed POSIX paths relative to root, human-readable diff label)."""
    resolved = root.resolve()
    check = _run_git_lines(resolved, ["rev-parse", "--is-inside-work-tree"])
    if not check or check[0] != "true":
        raise RuntimeError(f"Not a Git repository: {resolved}")

    prefix_lines = _run_git_lines(resolved, ["rev-parse", "--show-prefix"])
    prefix = prefix_lines[0] if prefix_lines else ""

    raw: set[str] = set()
    cleaned_base = base.strip()

    def _collect_wt() -> list[str]:
        wt: list[str] = []
        for cmd in (
            ["diff", "--name-only"],
            ["diff", "--cached", "--name-only"],
            ["ls-files", "--others", "--exclude-standard"],
        ):
            lines = _run_git_lines(resolved, cmd)
            if lines:
                wt.extend(lines)
        return wt

    if cleaned_base:
        diff_lines = _run_git_lines(resolved, ["diff", "--name-only", f"{cleaned_base}...HEAD"])
        if diff_lines is None:
            diff_lines = _run_git_lines(resolved, ["diff", "--name-only", cleaned_base]) or []
        raw.update(diff_lines)
        raw.update(_collect_wt())
        label = f"diff vs {cleaned_base}"
    else:
        wt_lines = _collect_wt()
        if wt_lines:
            raw.update(wt_lines)
            label = "working tree diff"
        else:
            last_commit = _run_git_lines(
                resolved,
                ["diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"],
            )
            if last_commit:
                raw.update(last_commit)
            label = "last commit (HEAD)"

    normalized: list[str] = []
    for rel in sorted(raw):
        if prefix:
            if not rel.startswith(prefix):
                continue
            rel = rel[len(prefix) :]
        if rel and rel != "AI_CODEBASE_MAP.md":
            normalized.append(rel)
    return sorted(set(normalized)), label


def build_diff_map(
    root: Path,
    *,
    base: str = "",
    hops: int = 1,
    budget_tokens: int = 6_000,
    lang: str = "",
    extra_ignores: set[str] | None = None,
    use_cache: bool = True,
) -> tuple[CodebaseMap, dict[str, Any]]:
    """Build a diff-aware focused CodebaseMap and blast-radius metadata for a PR/commit."""
    resolved = root.resolve()
    full_cmap = scan_codebase(
        ScanConfig(
            root=resolved,
            budget_tokens=budget_tokens,
            extra_ignores=set(extra_ignores or set()),
            include_git=True,
            lang=lang,
            use_cache=use_cache,
        )
    )
    changed_raw, label = collect_changed_files(resolved, base=base)
    file_set = {f.rel_path for f in full_cmap.files}
    seeds = sorted(p for p in changed_raw if p in file_set)
    unmapped = sorted(p for p in changed_raw if p not in file_set)

    upstream, downstream, _ = expand_neighborhood(set(seeds), full_cmap.dependency_edges, hops=hops)
    diff_cmap = slice_codebase_map(full_cmap, seeds, label=label, hops=hops)

    meta: dict[str, Any] = {
        "label": label,
        "changed_files": seeds,
        "deleted_or_unmapped": unmapped,
        "upstream_blast_radius": sorted(upstream),
        "downstream_deps": sorted(downstream),
        "hops": max(0, hops),
    }
    return diff_cmap, meta


def _fmt_path_list(items: list[str], limit: int = 15) -> str:
    if not items:
        return "*(none)*"
    shown = ", ".join(f"`{p}`" for p in items[:limit])
    if len(items) > limit:
        shown += f" *(+{len(items) - limit} more)*"
    return shown


def render_diff_markdown(diff_cmap: CodebaseMap, meta: dict[str, Any]) -> str:
    """Render a compact PR/diff-aware Markdown map highlighting the exact blast radius."""
    base_md = render_markdown(diff_cmap)
    blast_lines = [
        "## Blast Radius Summary",
        f"- **Diff Scope:** `{meta['label']}` (`hops={meta['hops']}`)",
        f"- **Changed Files ({len(meta['changed_files'])}):** {_fmt_path_list(meta['changed_files'])}",
        f"- **Impacted Callers / Blast Radius ({len(meta['upstream_blast_radius'])}):** {_fmt_path_list(meta['upstream_blast_radius'])}",
        f"- **Downstream Dependencies ({len(meta['downstream_deps'])}):** {_fmt_path_list(meta['downstream_deps'])}",
    ]
    if meta.get("deleted_or_unmapped"):
        blast_lines.append(
            f"- **Deleted / Unmapped ({len(meta['deleted_or_unmapped'])}):** {_fmt_path_list(meta['deleted_or_unmapped'])}"
        )
    blast_block = "\n".join(blast_lines)

    marker = "\n\n## 2. "
    idx = base_md.find(marker)
    if idx != -1:
        return base_md[:idx] + "\n\n" + blast_block + base_md[idx:]
    return base_md.rstrip() + "\n\n" + blast_block + "\n"
