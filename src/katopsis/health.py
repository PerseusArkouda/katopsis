from __future__ import annotations

import os
from collections import deque

from katopsis.discovery import is_auxiliary_path
from katopsis.models import FileRecord, HealthReport

_NON_CODE_LANGUAGES: frozenset[str] = frozenset(
    {"Markdown", "Other", "JSON", "YAML", "TOML", "CSS", "SCSS", "HTML", "XML"}
)
_IGNORED_ORPHAN_BASENAMES: frozenset[str] = frozenset(
    {"__init__.py", "conftest.py", "setup.py", "index.ts", "index.js", "mod.rs"}
)


def _find_sccs(nodes: list[str], adj: dict[str, list[str]]) -> list[list[str]]:
    """Iterative Tarjan's strongly connected components algorithm (deterministic order)."""
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    sccs: list[list[str]] = []

    for root in nodes:
        if root in indices:
            continue
        call_stack: list[tuple[str, int]] = [(root, 0)]
        indices[root] = lowlink[root] = index_counter
        index_counter += 1
        stack.append(root)
        on_stack.add(root)

        while call_stack:
            v, ni = call_stack[-1]
            neighbors = adj.get(v, [])
            if ni < len(neighbors):
                call_stack[-1] = (v, ni + 1)
                w = neighbors[ni]
                if w not in indices:
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, 0))
                elif w in on_stack:
                    lowlink[v] = min(lowlink[v], indices[w])
            else:
                call_stack.pop()
                if call_stack:
                    parent = call_stack[-1][0]
                    lowlink[parent] = min(lowlink[parent], lowlink[v])
                if lowlink[v] == indices[v]:
                    comp: list[str] = []
                    while True:
                        w = stack.pop()
                        on_stack.remove(w)
                        comp.append(w)
                        if w == v:
                            break
                    if len(comp) >= 2:
                        sccs.append(sorted(comp))

    sccs.sort(key=lambda c: c[0])
    return sccs


def _shortest_cycle_in_scc(scc: list[str], adj: dict[str, list[str]]) -> list[str]:
    """Return a deterministic shortest cycle starting and ending at min(scc)."""
    scc_set = set(scc)
    start = scc[0]
    queue: deque[tuple[str, list[str]]] = deque()
    visited: set[str] = set()

    for nxt in adj.get(start, []):
        if nxt not in scc_set or nxt == start:
            continue
        queue.append((nxt, [start, nxt]))
        visited.add(nxt)

    while queue:
        curr, path = queue.popleft()
        for nxt in adj.get(curr, []):
            if nxt == start:
                return [*path, start]
            if nxt in scc_set and nxt not in visited:
                visited.add(nxt)
                queue.append((nxt, [*path, nxt]))

    return [start, scc[1], start]


def analyze_health(files: list[FileRecord], edges: list[tuple[str, str]]) -> HealthReport:
    """Detect deterministic architecture watchouts: import cycles, god-files, orphan modules."""
    prod_files = sorted(
        (f for f in files if not f.is_test and not is_auxiliary_path(f.rel_path)),
        key=lambda f: f.rel_path,
    )
    prod_paths = {f.rel_path for f in prod_files}

    adj_sets: dict[str, set[str]] = {}
    prod_edge_count = 0
    for src, dst in edges:
        if src in prod_paths and dst in prod_paths and src != dst:
            adj_sets.setdefault(src, set()).add(dst)
            prod_edge_count += 1
    adj: dict[str, list[str]] = {k: sorted(v) for k, v in adj_sets.items()}

    # 1. Production import cycles
    sccs = _find_sccs([f.rel_path for f in prod_files], adj)
    cycles = [_shortest_cycle_in_scc(scc, adj) for scc in sccs]
    cycles.sort(key=lambda c: (len(c), c))
    cycles = cycles[:8]

    # 2. Large / high-coupling god-files
    god_candidates = [
        (f.rel_path, f.loc, f.in_degree, f.out_degree)
        for f in prod_files
        if not f.is_config
        and f.language not in _NON_CODE_LANGUAGES
        and (f.loc >= 600 or (f.loc >= 450 and (f.in_degree + f.out_degree) >= 8))
    ]
    god_candidates.sort(key=lambda item: (-item[1], item[0]))
    god_files = god_candidates[:5]

    # 3. Orphan / isolated modules (only when repo has a real internal dependency graph)
    orphan_files: list[str] = []
    if prod_edge_count >= 5:
        for f in prod_files:
            if f.is_config or f.is_entrypoint or f.routes:
                continue
            if f.role in {"docs", "config", "entrypoint", "test"}:
                continue
            if f.language in _NON_CODE_LANGUAGES:
                continue
            if f.rel_path.startswith(("scripts/", "docs/")):
                continue
            if os.path.basename(f.rel_path) in _IGNORED_ORPHAN_BASENAMES:
                continue
            if f.in_degree == 0 and f.out_degree == 0 and f.symbols:
                orphan_files.append(f.rel_path)
        orphan_files.sort()
        orphan_files = orphan_files[:10]

    return HealthReport(
        cycles=cycles,
        god_files=god_files,
        orphan_files=orphan_files,
    )
