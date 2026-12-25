from __future__ import annotations

import posixpath
from collections import Counter, deque

from katopsis.budget import compute_budget_plan, count_effective_files
from katopsis.discovery import DOC_EXTENSIONS, is_auxiliary_path
from katopsis.graph import _layer_key
from katopsis.health import analyze_health
from katopsis.models import CodebaseMap, FileRecord


def build_adjacency(
    edges: list[tuple[str, str]],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (outgoing, incoming) adjacency maps for directed dependency edges."""
    outgoing: dict[str, set[str]] = {}
    incoming: dict[str, set[str]] = {}
    for src, dst in edges:
        if src == dst:
            continue
        outgoing.setdefault(src, set()).add(dst)
        incoming.setdefault(dst, set()).add(src)
    return outgoing, incoming


def expand_neighborhood(
    seeds: set[str],
    edges: list[tuple[str, str]],
    hops: int = 1,
) -> tuple[set[str], set[str], set[str]]:
    """Expand seed files up to `hops` along incoming (callers) and outgoing (deps).

    Returns (upstream_only, downstream_only, all_included).
    """
    if not seeds:
        return set(), set(), set()

    max_hops = max(0, hops)
    outgoing, incoming = build_adjacency(edges)

    def _bfs(adj: dict[str, set[str]]) -> set[str]:
        visited = set(seeds)
        queue: deque[tuple[str, int]] = deque((s, 0) for s in sorted(seeds))
        reached: set[str] = set()
        while queue:
            curr, depth = queue.popleft()
            if depth >= max_hops:
                continue
            for nxt in sorted(adj.get(curr, ())):
                if nxt not in visited:
                    visited.add(nxt)
                    reached.add(nxt)
                    queue.append((nxt, depth + 1))
        return reached

    upstream = _bfs(incoming)
    downstream = _bfs(outgoing)
    included = seeds | upstream | downstream
    return upstream - seeds, downstream - seeds, included


def find_focus_seeds(files: list[FileRecord], query: str) -> list[str]:
    """Match files using per-term tiered precision (exact stem/symbol first)."""
    terms = [t.strip().lower() for t in query.split(",") if t.strip()]
    if not terms:
        return []

    def _stem(rel: str) -> str:
        return posixpath.splitext(posixpath.basename(rel.lower()))[0]

    prod_files = [
        f
        for f in files
        if not f.is_test
        and not is_auxiliary_path(f.rel_path)
        and posixpath.splitext(f.rel_path.lower())[1] not in DOC_EXTENSIONS
    ]
    matched: set[str] = set()

    for term in terms:
        tier1 = [
            f.rel_path
            for f in prod_files
            if f.rel_path.lower() == term
            or _stem(f.rel_path) == term
            or any(s.name.lower() == term for s in f.symbols)
            or any(r.path.lower() == term for r in f.routes)
        ]
        if tier1:
            matched.update(tier1)
            continue

        tier2_files = [
            f.rel_path
            for f in prod_files
            if term in f.rel_path.lower()
            or any(term in s.name.lower() for s in f.symbols)
        ]
        tier2_routes = [
            f.rel_path
            for f in prod_files
            if any(term in f"{r.method} {r.path} {r.handler}".lower() for r in f.routes)
        ]
        if tier2_files or tier2_routes:
            matched.update(tier2_files)
            matched.update(tier2_routes)
            continue

        tier3 = [
            f.rel_path
            for f in prod_files
            if any(term in f"{s.name} {s.signature}".lower() for s in f.symbols)
        ]
        if tier3:
            matched.update(tier3)
            continue

        tier4 = [
            f.rel_path
            for f in files
            if term in f.rel_path.lower()
            or any(term in f"{s.name} {s.signature}".lower() for s in f.symbols)
            or any(term in f"{r.method} {r.path} {r.handler}".lower() for r in f.routes)
        ]
        matched.update(tier4)

    return sorted(matched)


def slice_codebase_map(
    cmap: CodebaseMap,
    seeds: list[str],
    *,
    label: str,
    hops: int = 1,
    max_files: int | None = None,
    prioritize_query: str = "",
) -> CodebaseMap:
    """Slice a CodebaseMap deterministically to seed files plus their N-hop neighborhood."""
    seed_set = sorted(set(seeds))
    seed_lookup = set(seed_set)
    _, _, included = expand_neighborhood(seed_lookup, cmap.dependency_edges, hops=hops)

    focus_omitted_count = 0
    if max_files is not None and len(included) > max_files:
        by_path = {f.rel_path: f for f in cmap.files}

        def _rank_key(rel: str) -> tuple[int, float, int, str]:
            rec = by_path[rel]
            is_prod = (
                not rec.is_test
                and not rec.is_config
                and not is_auxiliary_path(rel)
                and posixpath.splitext(rel.lower())[1] not in DOC_EXTENSIONS
            )
            is_seed = rel in seed_lookup
            if is_seed and is_prod:
                tier = 0
            elif not is_seed and is_prod:
                tier = 1
            elif is_seed:
                tier = 2
            else:
                tier = 3
            return (tier, -rec.centrality, -rec.in_degree, rel)

        ranked_included = sorted(included, key=_rank_key)
        kept = set(ranked_included[:max_files])
        focus_omitted_count = len(included) - len(kept)
        included = kept

    sliced_files = [f for f in cmap.files if f.rel_path in included]
    sliced_edges = [
        (src, dst)
        for src, dst in cmap.dependency_edges
        if src in included and dst in included
    ]
    sliced_hubs = [p for p in cmap.hub_files if p in included]
    sliced_entrypoints = [p for p in cmap.entrypoints if p in included]
    sliced_routes = [r for r in cmap.routes if r.file in included]
    if prioritize_query.strip():
        terms = [t.strip().lower() for t in prioritize_query.split(",") if t.strip()]
        if terms:
            def _route_rank(r) -> tuple[int, str, int, str, str]:
                path_l = r.path.lower()
                handler_l = r.handler.lower()
                file_l = r.file.lower()
                if any(path_l == t or path_l.lstrip("/") == t for t in terms):
                    tier = 0
                elif any(t in path_l or t in handler_l for t in terms):
                    tier = 1
                elif any(t in file_l for t in terms):
                    tier = 2
                else:
                    tier = 3
                return (tier, r.file, r.line, r.method, r.path)

            sliced_routes.sort(key=_route_rank)
    sliced_models = [m for m in cmap.data_models if m.file in included]

    excluded_layer_paths = {
        f.rel_path for f in sliced_files if f.is_test or is_auxiliary_path(f.rel_path)
    }
    layer_counter: Counter[tuple[str, str]] = Counter()
    for src, dst in sliced_edges:
        if src in excluded_layer_paths or dst in excluded_layer_paths:
            continue
        l_src = _layer_key(src)
        l_dst = _layer_key(dst)
        if l_src != l_dst:
            layer_counter[(l_src, l_dst)] += 1
    layer_edges = sorted(
        [(a, b, c) for (a, b), c in layer_counter.items()],
        key=lambda item: (-item[2], item[0], item[1]),
    )[:15]

    health = analyze_health(sliced_files, sliced_edges)
    total_files = len(sliced_files)
    total_loc = sum(f.loc for f in sliced_files)
    plan = compute_budget_plan(count_effective_files(sliced_files), cmap.budget_tokens)

    return CodebaseMap(
        repo_name=cmap.repo_name,
        root_path=cmap.root_path,
        total_files=total_files,
        total_loc=total_loc,
        budget_tokens=plan.budget_tokens,
        detail_tier=plan.detail_tier,
        git=cmap.git,
        stack=cmap.stack,
        files=sliced_files,
        dependency_edges=sliced_edges,
        hub_files=sliced_hubs,
        layer_edges=layer_edges,
        entrypoints=sliced_entrypoints,
        routes=sliced_routes,
        omitted_files=cmap.omitted_files,
        ai_language=cmap.ai_language,
        health=health,
        focus_query=label,
        focus_matched=seed_set,
        focus_omitted_count=focus_omitted_count,
        data_models=sliced_models,
    )
