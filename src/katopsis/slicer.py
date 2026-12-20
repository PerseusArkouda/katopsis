from __future__ import annotations

from collections import Counter, deque

from katopsis.budget import compute_budget_plan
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
    """Match files whose path, symbols, or routes contain any comma-separated query term."""
    terms = [t.strip().lower() for t in query.split(",") if t.strip()]
    if not terms:
        return []

    matched: list[str] = []
    for f in files:
        path_lower = f.rel_path.lower()
        sym_haystack = " ".join(f"{s.name} {s.signature}" for s in f.symbols).lower()
        route_haystack = " ".join(f"{r.method} {r.path} {r.handler}" for r in f.routes).lower()
        if any(
            term in path_lower or term in sym_haystack or term in route_haystack
            for term in terms
        ):
            matched.append(f.rel_path)

    matched.sort()
    return matched


def slice_codebase_map(
    cmap: CodebaseMap,
    seeds: list[str],
    *,
    label: str,
    hops: int = 1,
) -> CodebaseMap:
    """Slice a CodebaseMap deterministically to seed files plus their N-hop neighborhood."""
    seed_set = sorted(set(seeds))
    _, _, included = expand_neighborhood(set(seed_set), cmap.dependency_edges, hops=hops)

    sliced_files = [f for f in cmap.files if f.rel_path in included]
    sliced_edges = [
        (src, dst)
        for src, dst in cmap.dependency_edges
        if src in included and dst in included
    ]
    sliced_hubs = [p for p in cmap.hub_files if p in included]
    sliced_entrypoints = [p for p in cmap.entrypoints if p in included]
    sliced_routes = [r for r in cmap.routes if r.file in included]
    sliced_models = [m for m in cmap.data_models if m.file in included]

    test_paths = {f.rel_path for f in sliced_files if f.is_test}
    layer_counter: Counter[tuple[str, str]] = Counter()
    for src, dst in sliced_edges:
        if src in test_paths or dst in test_paths:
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
    plan = compute_budget_plan(total_files, cmap.budget_tokens)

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
        data_models=sliced_models,
    )
