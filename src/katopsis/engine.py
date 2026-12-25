from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from katopsis.budget import (
    DEFAULT_BUDGET_TOKENS,
    DEFAULT_FOCUS_BUDGET_TOKENS,
    compute_budget_plan,
    count_effective_files,
)
from katopsis.cache import (
    cache_entry_to_models,
    cache_entry_to_record,
    is_cache_hit,
    load_repo_cache,
    record_to_cache_entry,
    save_repo_cache,
)
from katopsis.discovery import discover_files_detailed, is_auxiliary_path
from katopsis.extractors import extract_file
from katopsis.git_info import collect_git_context
from katopsis.graph import build_dependency_graph
from katopsis.health import analyze_health
from katopsis.i18n import resolve_ai_language
from katopsis.models import (
    CodebaseMap,
    DataModelInfo,
    DiscoveredFile,
    FileRecord,
    GitContext,
    RouteInfo,
)
from katopsis.schemas import SCHEMA_LANGUAGES, extract_data_models
from katopsis.slicer import find_focus_seeds, slice_codebase_map
from katopsis.stack import detect_stack


@dataclass
class ScanConfig:
    root: Path
    budget_tokens: int | None = None
    max_file_size: int = 512_000
    extra_ignores: set[str] = field(default_factory=set)
    include_git: bool = True
    workers: int | None = None
    lang: str = ""
    use_cache: bool = True
    focus: str = ""
    focus_hops: int = 1
    exclude_rel_paths: set[str] = field(default_factory=set)


def scan_codebase(config: ScanConfig) -> CodebaseMap:
    """Execute the full deterministic 5-stage codebase analysis pipeline."""
    root = config.root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Directory not found: {root}")

    cache_entries = load_repo_cache(root) if config.use_cache else {}

    # Stage 1: Single-pass Discovery (cache-aware) & Git context
    discovered, omitted_files = discover_files_detailed(
        root,
        max_file_size=config.max_file_size,
        extra_ignores=config.extra_ignores,
        cache_entries=cache_entries if config.use_cache else None,
        exclude_rel_paths=config.exclude_rel_paths,
    )
    git_ctx = (
        collect_git_context(root, exclude_rel_paths=config.exclude_rel_paths)
        if config.include_git
        else GitContext(is_git_repo=False)
    )

    # Stage 2: Stack, workspaces, commands & instruction files
    stack = detect_stack(root, discovered)

    # Stage 3: Incremental cache reuse + parallel extraction for misses
    file_records: list[FileRecord] = []
    data_models: list[DataModelInfo] = []
    cache_misses: list[DiscoveredFile] = []
    new_cache_entries: dict[str, dict] = {}
    cache_dirty = False

    for item in discovered:
        cached = cache_entries.get(item.rel_path) if config.use_cache else None
        if config.use_cache and item.content is None and is_cache_hit(cached, item.size_bytes, item.mtime_ns):
            file_records.append(cache_entry_to_record(item, cached))  # type: ignore[arg-type]
            data_models.extend(cache_entry_to_models(cached))  # type: ignore[arg-type]
            new_cache_entries[item.rel_path] = cached  # type: ignore[assignment]
        else:
            cache_misses.append(item)

    if cache_misses:
        cache_dirty = True

        def _extract_bundle(item: DiscoveredFile) -> tuple[FileRecord, list[DataModelInfo]]:
            text = item.content
            if text is None:
                try:
                    text = Path(item.abs_path).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
            rec = extract_file(item, content=text)
            models = (
                extract_data_models(text, item.rel_path, item.language)
                if (
                    item.language in SCHEMA_LANGUAGES
                    and not item.is_test
                    and not is_auxiliary_path(item.rel_path)
                )
                else []
            )
            return rec, models

        needs_io = any(item.content is None for item in cache_misses)
        if (config.workers is not None and config.workers > 1) or (
            config.workers is None and needs_io and len(cache_misses) > 1
        ):
            max_workers = config.workers or min(8, len(cache_misses))
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                extracted = list(pool.map(_extract_bundle, cache_misses))
        else:
            extracted = [_extract_bundle(item) for item in cache_misses]
        for item, (rec, models) in zip(cache_misses, extracted):
            file_records.append(rec)
            data_models.extend(models)
            if config.use_cache:
                new_cache_entries[item.rel_path] = record_to_cache_entry(item, rec, models)

    file_records.sort(key=lambda r: r.rel_path)
    data_models.sort(key=lambda m: (m.file, m.line, m.name))

    if config.use_cache and (cache_dirty or len(new_cache_entries) != len(cache_entries)):
        save_repo_cache(root, new_cache_entries)

    # Stage 4: Dependency graph, centrality ranking & architecture health
    edges, hub_files, layer_edges = build_dependency_graph(file_records, git_ctx, root=root)
    health = analyze_health(file_records, edges)

    # Collect entrypoints & routes deterministically
    entrypoints = sorted(f.rel_path for f in file_records if f.is_entrypoint)
    routes: list[RouteInfo] = []
    for f in file_records:
        routes.extend(f.routes)
    routes.sort(key=lambda r: (r.file, r.line, r.method, r.path))

    focus_query = config.focus.strip()
    effective_budget = (
        config.budget_tokens
        if config.budget_tokens is not None
        else (DEFAULT_FOCUS_BUDGET_TOKENS if focus_query else DEFAULT_BUDGET_TOKENS)
    )
    total_files = len(file_records)
    total_loc = sum(f.loc for f in file_records)
    plan = compute_budget_plan(count_effective_files(file_records), effective_budget)

    cmap = CodebaseMap(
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
        health=health,
        data_models=data_models,
    )
    if focus_query:
        seeds = find_focus_seeds(file_records, focus_query)
        max_focus_files = max(15, effective_budget // 180)
        return slice_codebase_map(
            cmap,
            seeds,
            label=focus_query,
            hops=config.focus_hops,
            max_files=max_focus_files,
            prioritize_query=focus_query,
        )
    return cmap