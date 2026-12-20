from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from katopsis.budget import compute_budget_plan
from katopsis.discovery import discover_files_detailed
from katopsis.extractors import extract_file
from katopsis.git_info import collect_git_context
from katopsis.graph import build_dependency_graph
from katopsis.i18n import resolve_ai_language
from katopsis.models import CodebaseMap, FileRecord, GitContext, RouteInfo
from katopsis.stack import detect_stack


@dataclass
class ScanConfig:
    root: Path
    budget_tokens: int = 10_000
    max_file_size: int = 512_000
    extra_ignores: set[str] = field(default_factory=set)
    include_git: bool = True
    workers: int | None = None
    lang: str = ""


def scan_codebase(config: ScanConfig) -> CodebaseMap:
    """Execute the full deterministic 5-stage codebase analysis pipeline."""
    root = config.root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Directory not found: {root}")

    # Stage 1: Discovery & Git context
    discovered, omitted_files = discover_files_detailed(
        root,
        max_file_size=config.max_file_size,
        extra_ignores=config.extra_ignores,
    )
    git_ctx = collect_git_context(root) if config.include_git else GitContext(is_git_repo=False)

    # Stage 2: Stack, workspaces, commands & instruction files
    stack = detect_stack(root, discovered)

    # Stage 3: Parallel extraction (sorted deterministically by rel_path afterward)
    file_records: list[FileRecord] = []
    if discovered:
        max_workers = config.workers or min(8, max(1, len(discovered)))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            file_records = list(pool.map(extract_file, discovered))
        file_records.sort(key=lambda r: r.rel_path)

    # Stage 4: Dependency graph & centrality ranking
    edges, hub_files, layer_edges = build_dependency_graph(file_records, git_ctx, root=root)

    # Collect entrypoints & routes deterministically
    entrypoints = sorted(f.rel_path for f in file_records if f.is_entrypoint)
    routes: list[RouteInfo] = []
    for f in file_records:
        routes.extend(f.routes)
    routes.sort(key=lambda r: (r.file, r.line, r.method, r.path))

    total_files = len(file_records)
    total_loc = sum(f.loc for f in file_records)
    plan = compute_budget_plan(total_files, config.budget_tokens)

    return CodebaseMap(
        repo_name=root.name,
        root_path=str(root),
        total_files=total_files,
        total_loc=total_loc,
        budget_tokens=plan.budget_tokens,
        detail_tier=plan.detail_tier,
        git=git_ctx,
        stack=stack,
        files=file_records,
        dependency_edges=edges,
        hub_files=hub_files,
        layer_edges=layer_edges,
        entrypoints=entrypoints,
        routes=routes,
        omitted_files=omitted_files,
        ai_language=resolve_ai_language(config.lang),
    )