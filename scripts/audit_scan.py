from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

from katopsis.budget import estimate_tokens
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.renderer import render_markdown


def _find_suspicious_unresolved(
    files: list,
    edges: list[tuple[str, str]],
) -> list[tuple[str, int]]:
    """Find imports that look internal (relative, alias, or matching top dirs) but didn't resolve."""
    top_dirs = {f.rel_path.split("/")[0] for f in files if "/" in f.rel_path}
    sources_with_targets: dict[str, set[str]] = {}
    for src, dst in edges:
        sources_with_targets.setdefault(src, set()).add(dst)

    unresolved: Counter[str] = Counter()
    for f in files:
        resolved_targets = sources_with_targets.get(f.rel_path, set())
        for imp in f.imports:
            looks_internal = imp.startswith(("./", "../", "@/", "~/", "src/", "lib/", "app/"))
            if not looks_internal:
                first_seg = imp.split("/")[0].split(".")[0]
                looks_internal = first_seg in top_dirs
            if not looks_internal:
                continue

            # Heuristic check: does any resolved target contain the import's tail stem?
            tail = imp.rstrip("/").split("/")[-1].split(".")[-1]
            matched = any(tail and tail in tgt for tgt in resolved_targets)
            if not matched:
                unresolved[imp] += 1

    return sorted(unresolved.items(), key=lambda kv: (-kv[1], kv[0]))[:15]


def audit(target: Path, budget: int = 10_000) -> int:
    t0 = time.perf_counter()
    cmap1 = scan_codebase(ScanConfig(root=target, budget_tokens=budget))
    md1 = render_markdown(cmap1)
    elapsed_ms = (time.perf_counter() - t0) * 1000

    cmap2 = scan_codebase(ScanConfig(root=target, budget_tokens=budget))
    md2 = render_markdown(cmap2)
    deterministic = md1 == md2

    tokens = estimate_tokens(md1)
    by_path = {f.rel_path: f for f in cmap1.files}

    print(f"=== KATOPSIS AUDIT: {cmap1.repo_name} ===")
    print(
        f"Time: {elapsed_ms:.0f} ms | Deterministic: {deterministic} | "
        f"Files: {cmap1.total_files} | LOC: {cmap1.total_loc:,}"
    )
    print(
        f"Tier: {cmap1.detail_tier} | Budget: {budget:,} tok | "
        f"Rendered: ~{tokens:,} tok ({len(md1):,} chars)"
    )
    print(f"Languages: {cmap1.stack.languages[:6]}")
    print(f"Frameworks: {cmap1.stack.frameworks}")
    print(f"Workspaces: {cmap1.stack.workspaces}")
    print(f"Instructions: {cmap1.stack.instruction_files}")
    print(f"Commands: {list(cmap1.stack.commands.keys())}")
    print(f"Entrypoints ({len(cmap1.entrypoints)}): {cmap1.entrypoints[:10]}")
    print(f"Routes: {len(cmap1.routes)} | Dependency Edges: {len(cmap1.dependency_edges)}")

    print("\n--- TOP HUBS (in / out / score) ---")
    for path in cmap1.hub_files[:10]:
        rec = by_path[path]
        print(f"  {rec.in_degree:>3} in | {rec.out_degree:>3} out | {rec.centrality:>5} | {path}")

    print("\n--- LAYER FLOW ---")
    for src, dst, count in cmap1.layer_edges[:10]:
        print(f"  {src} -> {dst} ({count})")

    print("\n--- SUSPICIOUS UNRESOLVED IMPORTS ---")
    unresolved = _find_suspicious_unresolved(cmap1.files, cmap1.dependency_edges)
    if unresolved:
        for imp, count in unresolved:
            print(f"  x{count:<3} {imp}")
    else:
        print("  (none)")

    print("\n--- TOP 5 RANKED SYMBOL FILES ---")
    ranked = sorted(
        [f for f in cmap1.files if f.symbols and not f.is_test and f.language != "Markdown"],
        key=lambda f: (-f.centrality, -f.in_degree, f.rel_path),
    )
    for f in ranked[:5]:
        exported = [s for s in f.symbols if s.exported] or f.symbols
        prioritized = sorted(exported, key=lambda s: (s.kind == "const", s.line, s.name))
        preview = ", ".join(s.name for s in prioritized[:8])
        print(f"  [{f.centrality:>5}] {f.rel_path}: {preview}")

    return 0 if deterministic else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/audit_scan.py <path-to-repo> [budget]")
        raise SystemExit(2)
    repo_path = Path(sys.argv[1]).resolve()
    tok_budget = int(sys.argv[2]) if len(sys.argv) > 2 else 10_000
    raise SystemExit(audit(repo_path, tok_budget))