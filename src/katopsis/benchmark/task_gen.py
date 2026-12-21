"""Deterministic ground-truth task generator from a scanned CodebaseMap."""

from __future__ import annotations

from pathlib import Path

from katopsis.benchmark.scoring import TaskSpec
from katopsis.discovery import is_auxiliary_path
from katopsis.models import CodebaseMap, FileRecord


def _dedupe(items: list[str], limit: int) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        val = raw.strip()
        if not val or val in seen:
            continue
        seen.add(val)
        out.append(val)
        if len(out) >= limit:
            break
    return tuple(out)


def _top_symbols(rec: FileRecord | None, limit: int = 3) -> list[str]:
    if rec is None:
        return []
    syms = [s for s in rec.symbols if s.exported and len(s.name) >= 3]
    if not syms:
        syms = [s for s in rec.symbols if len(s.name) >= 3]
    syms.sort(key=lambda s: (s.kind == "const", s.line, s.name))
    return [s.name for s in syms[:limit]]


def generate_auto_tasks(cmap: CodebaseMap) -> list[TaskSpec]:
    """Synthesize up to 4 grounded benchmark tasks deterministically from disk metadata."""
    prod = [
        f
        for f in cmap.files
        if not f.is_test
        and not f.is_config
        and f.language != "Markdown"
        and not is_auxiliary_path(f.rel_path)
    ]
    pool = prod if prod else list(cmap.files)
    if not pool:
        return []

    by_path = {f.rel_path: f for f in cmap.files}
    pool_paths = {f.rel_path for f in pool}
    pool_ranked = sorted(pool, key=lambda f: (-f.centrality, -f.in_degree, f.rel_path))

    incoming: dict[str, list[str]] = {}
    outgoing: dict[str, list[str]] = {}
    for src, dst in cmap.dependency_edges:
        if src in pool_paths and dst in pool_paths and src != dst:
            incoming.setdefault(dst, []).append(src)
            outgoing.setdefault(src, []).append(dst)
    for adj in (incoming, outgoing):
        for key in adj:
            adj[key] = sorted(set(adj[key]))

    tasks: list[TaskSpec] = []
    used_primary: set[str] = set()

    # 1. Onboarding task (entrypoints / top modules + manifest + verified commands)
    entry_files = [p for p in cmap.entrypoints if p in pool_paths][:3]
    if not entry_files:
        entry_files = [f.rel_path for f in pool_ranked[:3]]
    onboard_files = list(entry_files)
    if cmap.stack.manifests:
        onboard_files.append(cmap.stack.manifests[0])
    onboard_keywords = list(cmap.stack.commands.keys())[:2]
    if not onboard_keywords and cmap.stack.frameworks:
        onboard_keywords = cmap.stack.frameworks[:2]
    tasks.append(
        TaskSpec(
            id="auto_onboarding",
            category="onboarding",
            prompt=(
                f"Identify the primary entry-point files, key manifests, and verified project commands "
                f"for `{cmap.repo_name}`, citing exact repository-relative file paths."
            ),
            focus="",
            hops=1,
            expected_files=_dedupe(onboard_files, 4),
            expected_symbols=(),
            expected_keywords=_dedupe(onboard_keywords, 2),
            min_score=0.75,
        )
    )

    # 2. Blast-radius task centered on the top architectural hub
    hub_candidates = [p for p in cmap.hub_files if p in pool_paths]
    if hub_candidates:
        hub_path = hub_candidates[0]
        hub_rec = by_path.get(hub_path)
        callers = sorted(
            incoming.get(hub_path, []),
            key=lambda p: (-by_path[p].centrality, p) if p in by_path else (0.0, p),
        )[:2]
        hub_syms = _top_symbols(hub_rec, limit=2)
        if callers or hub_syms:
            used_primary.add(hub_path)
            if hub_syms:
                blast_prompt = (
                    f"Which file defines `{hub_syms[0]}`? List its main exported classes/functions "
                    f"and the top production modules that directly import `{hub_path}`."
                )
            else:
                blast_prompt = (
                    f"Which top production modules directly import `{hub_path}`, "
                    f"citing exact repository-relative file paths?"
                )
            tasks.append(
                TaskSpec(
                    id="auto_blast_radius",
                    category="blast_radius",
                    prompt=blast_prompt,
                    focus=Path(hub_path).stem,
                    hops=1,
                    expected_files=_dedupe([hub_path, *callers], 3),
                    expected_symbols=_dedupe(hub_syms, 2),
                    expected_keywords=(),
                    min_score=0.75,
                )
            )

    # 3. End-to-end trace task (route -> handler -> downstream deps, or entrypoint -> deps)
    prod_routes = [r for r in cmap.routes if r.file in pool_paths]
    if prod_routes:
        route = prod_routes[0]
        used_primary.add(route.file)
        deps = outgoing.get(route.file, [])[:2]
        route_syms = [route.handler] if route.handler and route.handler != route.method else _top_symbols(by_path.get(route.file), 2)
        tasks.append(
            TaskSpec(
                id="auto_trace_flow",
                category="end_to_end_trace",
                prompt=(
                    f"Trace how the `{route.method} {route.path}` route is handled, citing the defining file, "
                    f"handler symbol, and its direct downstream module dependencies."
                ),
                focus=Path(route.file).stem,
                hops=2,
                expected_files=_dedupe([route.file, *deps], 4),
                expected_symbols=_dedupe(route_syms, 2),
                expected_keywords=_dedupe([route.path], 1),
                min_score=0.75,
            )
        )
    else:
        trace_candidates = [
            f for f in pool_ranked if outgoing.get(f.rel_path) and f.rel_path not in used_primary
        ]
        if trace_candidates:
            src_rec = trace_candidates[0]
            used_primary.add(src_rec.rel_path)
            deps = outgoing.get(src_rec.rel_path, [])[:2]
            src_syms = _top_symbols(src_rec, limit=2)
            tasks.append(
                TaskSpec(
                    id="auto_trace_flow",
                    category="end_to_end_trace",
                    prompt=(
                        f"Trace the internal module dependencies starting from `{src_rec.rel_path}`, "
                        f"identifying its key exported symbols and the modules it directly imports."
                    ),
                    focus=Path(src_rec.rel_path).stem,
                    hops=2,
                    expected_files=_dedupe([src_rec.rel_path, *deps], 4),
                    expected_symbols=_dedupe(src_syms, 2),
                    expected_keywords=(),
                    min_score=0.75,
                )
            )

    # 4. Localization task for a distinct module with exported symbols or a data model
    loc_models = [m for m in cmap.data_models if m.file in pool_paths and m.file not in used_primary]
    if loc_models:
        model = loc_models[0]
        tasks.append(
            TaskSpec(
                id="auto_symbol_localization",
                category="bug_localization",
                prompt=(
                    f"Where is the `{model.name}` {model.kind} model/schema defined in the repository, "
                    f"and which file would you inspect first to modify its fields?"
                ),
                focus=model.name,
                hops=1,
                expected_files=_dedupe([model.file], 2),
                expected_symbols=_dedupe([model.name], 2),
                expected_keywords=(),
                min_score=0.8,
            )
        )
    else:
        loc_candidates = [
            f for f in pool_ranked if f.rel_path not in used_primary and _top_symbols(f)
        ]
        if loc_candidates:
            loc_rec = loc_candidates[0]
            loc_syms = _top_symbols(loc_rec, limit=1)
            tasks.append(
                TaskSpec(
                    id="auto_symbol_localization",
                    category="bug_localization",
                    prompt=(
                        f"Locate where `{loc_syms[0]}` is implemented in the codebase and cite its "
                        f"exact repository-relative file path."
                    ),
                    focus=loc_syms[0],
                    hops=1,
                    expected_files=_dedupe([loc_rec.rel_path], 1),
                    expected_symbols=_dedupe(loc_syms, 1),
                    expected_keywords=(),
                    min_score=0.8,
                )
            )

    return tasks
