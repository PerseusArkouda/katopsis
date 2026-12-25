from __future__ import annotations

import json
import posixpath
import re
from collections import Counter, defaultdict
from typing import Any

from katopsis import __version__
from katopsis.budget import (
    BudgetPlan,
    compute_budget_plan,
    count_effective_files,
    estimate_tokens,
)
from katopsis.discovery import is_auxiliary_path
from katopsis.models import CodebaseMap, FileRecord

_VERSIONED_SIBLING_RE = re.compile(r"^(.+?)[-_.]v(\d+)(\.[^./]+)$", re.IGNORECASE)
_GIT_HEADER_DIRTY_RE = re.compile(
    r"^-\s+\*\*Git:\*\*\s+branch\s+`[^`]*`\s+(?:-|—|\|)\s+dirty\b[^\n]*?\bbase\s+`([0-9a-f]+)`",
    re.MULTILINE,
)
_GIT_HEADER_CLEAN_OR_LEGACY_RE = re.compile(
    r"^-\s+\*\*Git:\*\*\s+branch\s+`[^`]*`\s+@\s+`([0-9a-f]+)`(?:\s+\(([^)]*)\))?",
    re.MULTILINE,
)


def parse_git_header(markdown: str) -> tuple[str, bool] | None:
    """Parse (sha, is_dirty) from Section 1 Git line, supporting new and legacy formats."""
    m_dirty = _GIT_HEADER_DIRTY_RE.search(markdown)
    if m_dirty:
        return m_dirty.group(1), True
    m_clean = _GIT_HEADER_CLEAN_OR_LEGACY_RE.search(markdown)
    if m_clean:
        state = (m_clean.group(2) or "").strip().lower()
        return m_clean.group(1), state.startswith("dirty")
    return None


def _collapse_versioned_symbol_files(
    ranked_files: list[FileRecord],
) -> tuple[list[FileRecord], dict[str, list[tuple[int, str]]]]:
    """Collapse older versioned sibling files (e.g. pane-v7..v19) under the latest version."""
    groups: dict[tuple[str, str, str], list[tuple[int, FileRecord]]] = defaultdict(list)
    for f in ranked_files:
        parent = posixpath.dirname(f.rel_path)
        name = posixpath.basename(f.rel_path)
        m = _VERSIONED_SIBLING_RE.match(name)
        if m:
            groups[(parent, m.group(1).lower(), m.group(3).lower())].append((int(m.group(2)), f))

    superseded: set[str] = set()
    collapsed_under: dict[str, list[tuple[int, str]]] = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda item: (-item[0], item[1].rel_path))
        latest_file = members[0][1]
        older = [(ver, rec.rel_path) for ver, rec in members[1:]]
        older.sort(key=lambda item: (item[0], item[1]))
        collapsed_under[latest_file.rel_path] = older
        for _, path in older:
            superseded.add(path)

    deduped = [f for f in ranked_files if f.rel_path not in superseded]
    return deduped, collapsed_under


def _build_tree_dict(files: list[FileRecord]) -> dict[str, Any]:
    root: dict[str, Any] = {}
    for f in files:
        parts = f.rel_path.split("/")
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = f
    return root


def _subtree_stats(node: dict[str, Any]) -> tuple[int, str, bool, bool]:
    """Return (file_count, dominant_language, all_tests, all_aux)."""
    count = 0
    langs: Counter[str] = Counter()
    all_tests = True
    all_aux = True

    def _walk(curr: dict[str, Any]) -> None:
        nonlocal count, all_tests, all_aux
        for val in curr.values():
            if isinstance(val, FileRecord):
                count += 1
                if val.language != "Other":
                    langs[val.language] += 1
                if not val.is_test:
                    all_tests = False
                if not (is_auxiliary_path(val.rel_path) or val.language == "Markdown"):
                    all_aux = False
            else:
                _walk(val)

    _walk(node)
    dom = min(langs.items(), key=lambda kv: (-kv[1], kv[0]))[0] if langs else ""
    return count, dom, all_tests, (all_aux and not all_tests)


def _format_leaf(display_name: str, rec: FileRecord) -> str:
    tags: list[str] = []
    if rec.role:
        tags.append(rec.role)
    if rec.in_degree >= 2:
        tags.append(f"hub:{rec.in_degree}")
    tag_str = f" [{', '.join(tags)}]" if tags else ""
    return f"{display_name}{tag_str}"


def _render_tree(
    files: list[FileRecord],
    max_depth: int,
    collapse_tests: bool,
    max_entries: int = 25,
) -> str:
    tree = _build_tree_dict(files)
    lines: list[str] = []

    def _emit(node: dict[str, Any], prefix: str, depth: int) -> None:
        # Sort directories first, then files, alphabetically
        dirs = sorted(k for k, v in node.items() if isinstance(v, dict))
        leaves = sorted(k for k, v in node.items() if isinstance(v, FileRecord))
        entries: list[tuple[str, Any]] = [
            *[(d, node[d]) for d in dirs],
            *[(f, node[f]) for f in leaves],
        ]
        omitted_count = 0
        if len(entries) > max_entries:
            # Keep directories and highest-centrality files, then restore alpha order
            def _entry_priority(item: tuple[str, Any]) -> tuple[int, float, str]:
                k, v = item
                if isinstance(v, dict):
                    cnt, _, all_t, all_a = _subtree_stats(v)
                    return (1 if (all_t or all_a) else 0, -float(cnt), k)
                return (2, -v.centrality, k)

            kept = sorted(entries, key=_entry_priority)[:max_entries]
            kept_dirs = sorted(
                [(k, v) for k, v in kept if isinstance(v, dict)], key=lambda x: x[0]
            )
            kept_files = sorted(
                [(k, v) for k, v in kept if isinstance(v, FileRecord)], key=lambda x: x[0]
            )
            omitted_count = len(entries) - len(kept)
            entries = [*kept_dirs, *kept_files]

        for idx, (name, val) in enumerate(entries):
            is_last = (idx == len(entries) - 1) and omitted_count == 0
            connector = "└── " if is_last else "├── "
            child_prefix = prefix + ("    " if is_last else "│   ")

            if isinstance(val, dict):
                # Path-compress single-child chains (e.g. app/api/foo/route.ts)
                parts = [name]
                curr: Any = val
                while isinstance(curr, dict) and len(curr) == 1:
                    only_key, only_val = next(iter(curr.items()))
                    parts.append(only_key)
                    curr = only_val

                display = "/".join(parts)
                if isinstance(curr, FileRecord):
                    lines.append(f"{prefix}{connector}{_format_leaf(display, curr)}")
                    continue

                count, dom, all_tests, all_aux = _subtree_stats(curr)
                if (
                    (collapse_tests and all_tests and count > 2)
                    or (collapse_tests and all_aux and count > 3)
                    or (all_aux and count > 8)
                    or (depth >= max_depth and count > 1)
                ):
                    unit = "file" if count == 1 else "files"
                    if all_tests:
                        meta = f"tests: {count}"
                    elif all_aux:
                        meta = f"docs/examples: {count} {unit}"
                        if dom:
                            meta += f", {dom}"
                    else:
                        meta = f"{count} {unit}"
                        if dom:
                            meta += f", {dom}"
                    lines.append(f"{prefix}{connector}{display}/ [{meta}]")
                else:
                    lines.append(f"{prefix}{connector}{display}/")
                    _emit(curr, child_prefix, depth + 1)
            else:
                lines.append(f"{prefix}{connector}{_format_leaf(name, val)}")

        if omitted_count > 0:
            lines.append(f"{prefix}└── ... (+{omitted_count} more)")

    _emit(tree, "", 1)
    return "\n".join(lines)


def _build_dep_lookup(
    cmap: CodebaseMap,
    by_path: dict[str, FileRecord],
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Build sorted (outgoing, incoming) direct file-dependency lists."""
    raw_out: dict[str, set[str]] = {}
    raw_in: dict[str, set[str]] = {}
    for src, dst in cmap.dependency_edges:
        if src == dst:
            continue
        raw_out.setdefault(src, set()).add(dst)
        raw_in.setdefault(dst, set()).add(src)

    def _is_prod(rel: str) -> bool:
        rec = by_path.get(rel)
        return rec is not None and not rec.is_test and not is_auxiliary_path(rel)

    def _sort_key(rel: str) -> tuple[float, int, str]:
        rec = by_path.get(rel)
        if rec is None:
            return (0.0, 0, rel)
        return (-rec.centrality, -rec.in_degree, rel)

    def _finalize(raw: dict[str, set[str]]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for node, neighbors in raw.items():
            prod_neighbors = [n for n in neighbors if _is_prod(n)]
            chosen = prod_neighbors if prod_neighbors else list(neighbors)
            out[node] = sorted(chosen, key=_sort_key)
        return out

    return _finalize(raw_out), _finalize(raw_in)


def _format_dep_inline(
    path: str,
    outgoing: dict[str, list[str]],
    incoming: dict[str, list[str]],
    limit: int = 5,
) -> str:
    """Format direct imports and callers inline with deterministic truncation."""
    parts: list[str] = []
    out_list = outgoing.get(path) or []
    in_list = incoming.get(path) or []
    if out_list:
        shown = ", ".join(f"`{p}`" for p in out_list[:limit])
        extra = f" (+{len(out_list) - limit})" if len(out_list) > limit else ""
        parts.append(f"imports: {shown}{extra}")
    if in_list:
        shown = ", ".join(f"`{p}`" for p in in_list[:limit])
        extra = f" (+{len(in_list) - limit})" if len(in_list) > limit else ""
        parts.append(f"used by: {shown}{extra}")
    return " | ".join(parts)


def _render_with_plan(cmap: CodebaseMap, plan: BudgetPlan) -> str:
    sections: list[str] = []

    # Header
    title_suffix = f" (Focus: `{cmap.focus_query}`)" if cmap.focus_query else ""
    sections.append(
        f"<!-- AUTO-GENERATED by katopsis v{__version__} | DO NOT EDIT MANUALLY -->\n"
        f"# Codebase Map: `{cmap.repo_name}`{title_suffix}"
    )

    # 1. Snapshot & Ground Rules
    snap_lines = ["## 1. Snapshot & Ground Rules"]
    if cmap.git.is_git_repo:
        branch = cmap.git.branch or "(unborn)"
        if cmap.git.is_dirty:
            change_count = max(cmap.git.uncommitted_count, len(cmap.git.uncommitted_changes))
            if change_count > 0:
                unit = "uncommitted change" if change_count == 1 else "uncommitted changes"
                dirty_detail = f"{change_count} {unit}; base `{cmap.git.head_sha}`"
            else:
                dirty_detail = f"uncommitted changes; base `{cmap.git.head_sha}`"
            snap_lines.append(f"- **Git:** branch `{branch}` - dirty ({dirty_detail})")
        else:
            snap_lines.append(f"- **Git:** branch `{branch}` @ `{cmap.git.head_sha}` (clean)")
    else:
        snap_lines.append("- **Git:** not a git repository")
    snap_lines.append(
        f"- **Scale:** {cmap.total_files} files, {cmap.total_loc:,} LOC | "
        f"**Detail Tier:** `{plan.detail_tier}` (budget: {plan.budget_tokens:,} tokens)"
    )
    if cmap.focus_query:
        if cmap.focus_omitted_count > 0:
            snap_lines.append(
                f"- **Focus Slice:** `{cmap.focus_query}` "
                f"({len(cmap.focus_matched)} matched seed files + neighborhood -> {cmap.total_files} shown, "
                f"+{cmap.focus_omitted_count} more matches omitted; narrow --focus or pass --budget)"
            )
        else:
            snap_lines.append(
                f"- **Focus Slice:** `{cmap.focus_query}` "
                f"({len(cmap.focus_matched)} matched seed files + neighborhood -> {cmap.total_files} files)"
            )
    snap_lines.append(
        "- **Agent Usage:** Optional deterministic routing index from disk; read once when orienting on structure or "
        "dependencies, and skip for known-file edits. Slice on demand: `katopsis scan . --focus <term> --hops 2 --stdout` | `katopsis diff . --stdout`"
    )
    if cmap.stack.instruction_files:
        inst = ", ".join(f"`{p}`" for p in cmap.stack.instruction_files)
        snap_lines.append(f"- **Human Instructions (Authoritative — Read First):** {inst}")
    if cmap.stack.nested_instruction_files:
        shown_nested = cmap.stack.nested_instruction_files[:8]
        nested_str = ", ".join(f"`{p}`" for p in shown_nested)
        extra_nested = (
            f" *(+{len(cmap.stack.nested_instruction_files) - len(shown_nested)} more)*"
            if len(cmap.stack.nested_instruction_files) > len(shown_nested)
            else ""
        )
        snap_lines.append(f"- **Nested Agent Rules:** {nested_str}{extra_nested}")
    if cmap.stack.codex_doc_chain_warnings:
        warn_parts = [
            f"`{p}` ({b / 1024:.1f} KiB)"
            for p, b in cmap.stack.codex_doc_chain_warnings[:3]
        ]
        snap_lines.append(
            f"- **Codex Rules Size Warning (>32 KiB):** {', '.join(warn_parts)} exceeds Codex default 32 KiB chain limit"
        )
    if cmap.ai_language:
        m_lang = re.match(r'^(.+?)\s*\(([^)]+)\)$', cmap.ai_language)
        if m_lang:
            lang_name, lang_code = m_lang.group(1).strip(), m_lang.group(2).strip()
            lang_label = f'{lang_name} (`{lang_code}`)'
        else:
            lang_name = cmap.ai_language
            lang_label = cmap.ai_language
        snap_lines.append(
            f'- **AI Response Language:** {lang_label} — respond to the user in '
            f'{lang_name} while keeping code identifiers, file paths, and commands verbatim.'
        )
    if cmap.omitted_files:
        shown_omitted = cmap.omitted_files[:12]
        omitted_str = ", ".join(f"`{p}`" for p in shown_omitted)
        extra_omitted = (
            f" *(+{len(cmap.omitted_files) - len(shown_omitted)} more)*"
            if len(cmap.omitted_files) > len(shown_omitted)
            else ""
        )
        snap_lines.append(f"- **Filtered / Omitted Files:** {omitted_str}{extra_omitted}")
    sections.append("\n".join(snap_lines))

    # 2. Tech Stack, Workspaces & Commands
    stack_lines = ["## 2. Tech Stack, Workspaces & Commands"]
    if cmap.stack.languages:
        lang_str = ", ".join(f"{lang} ({pct:.1f}%)" for lang, _, pct in cmap.stack.languages[:8])
        stack_lines.append(f"- **Languages:** {lang_str}")
    if cmap.stack.frameworks:
        stack_lines.append(f"- **Frameworks & Tools:** {', '.join(cmap.stack.frameworks)}")
    if cmap.stack.workspaces:
        ws_str = ", ".join(f"`{w}`" for w in cmap.stack.workspaces[:12])
        stack_lines.append(f"- **Workspaces / Packages:** {ws_str}")
    if cmap.stack.manifests:
        man_str = ", ".join(f"`{m}`" for m in cmap.stack.manifests[:10])
        stack_lines.append(f"- **Manifests:** {man_str}")
    if cmap.stack.commands:
        stack_lines.append("- **Verified Commands:**")
        for cmd, desc in list(cmap.stack.commands.items())[:12]:
            stack_lines.append(f"  - `{cmd}` — {desc}")
    sections.append("\n".join(stack_lines))

    # 3. Directory Topology
    tree_text = _render_tree(
        cmap.files,
        plan.tree_max_depth,
        plan.collapse_tests,
        max_entries=plan.tree_max_entries,
    )
    sections.append(f"## 3. Directory Topology\n```text\n{tree_text}\n```")

    # 4. Entry Points, Routes & Public Surface
    api_lines = ["## 4. Entry Points, Routes & Public Surface"]
    if cmap.entrypoints:
        eps = ", ".join(f"`{ep}`" for ep in cmap.entrypoints[:12])
        api_lines.append(f"- **Entry Points:** {eps}")

    if cmap.routes:
        total_routes = len(cmap.routes)
        shown_routes = cmap.routes[: plan.max_routes]
        omitted_routes = cmap.routes[plan.max_routes :]
        if omitted_routes:
            api_lines.append(
                f"- **Detected Routes / Endpoints (showing {len(shown_routes)} of {total_routes}):**"
            )
        else:
            api_lines.append("- **Detected Routes / Endpoints:**")
        for r in shown_routes:
            handler = f" ({r.handler})" if r.handler and r.handler != r.method else ""
            api_lines.append(f"  - `{r.method} {r.path}` -> `{r.file}:{r.line}`{handler}")
        if omitted_routes:
            by_file = Counter(r.file for r in omitted_routes)
            ranked_omitted = sorted(by_file.items(), key=lambda kv: (-kv[1], kv[0]))
            top_files = ranked_omitted[:5]
            summary = ", ".join(f"`{path}` ({cnt})" for path, cnt in top_files)
            extra_files = len(ranked_omitted) - len(top_files)
            if extra_files > 0:
                summary += f", +{extra_files} more"
            api_lines.append(
                f"  - *(+{len(omitted_routes)} more routes omitted: {summary}; use `--focus <term>` or `--budget`)*"
            )

    if cmap.data_models:
        max_models = max(8, plan.max_routes // 2)
        api_lines.append("- **Data Models / Schemas:**")
        for m in cmap.data_models[:max_models]:
            fields_str = f": {', '.join(m.fields)}" if m.fields else ""
            api_lines.append(f"  - `[{m.kind}]` `{m.name}` (`{m.file}:{m.line}`){fields_str}")
        if len(cmap.data_models) > max_models:
            api_lines.append(
                f"  - *(+{len(cmap.data_models) - max_models} more models omitted)*"
            )

    # Core Modules & Symbols ranked by architectural centrality (production files first)
    ranked_files = [
        f
        for f in cmap.files
        if f.symbols
        and not f.is_test
        and f.language != "Markdown"
        and not is_auxiliary_path(f.rel_path)
    ]
    if not ranked_files:
        ranked_files = [
            f for f in cmap.files if f.symbols and not f.is_test and f.language != "Markdown"
        ]
    ranked_files.sort(key=lambda f: (-f.centrality, -f.in_degree, f.rel_path))

    ranked_files, collapsed_versions = _collapse_versioned_symbol_files(ranked_files)

    if ranked_files:
        api_lines.append("- **Core Modules & Exported Symbols:**")
        shown_files = ranked_files[: plan.max_symbol_files]
        for f in shown_files:
            exported = [s for s in f.symbols if s.exported] or f.symbols
            prioritized = sorted(exported, key=lambda s: (s.kind == "const", s.line, s.name))
            shown_syms = prioritized[: plan.max_symbols_per_file]
            sig_list = "; ".join(f"`{s.signature}`" for s in shown_syms)
            extra = f" *(+{len(exported) - len(shown_syms)} more)*" if len(exported) > len(shown_syms) else ""
            older = collapsed_versions.get(f.rel_path)
            older_note = ""
            if older:
                if len(older) == 1:
                    older_note = f" *(older version collapsed: `{posixpath.basename(older[0][1])}`)*"
                else:
                    first_name = posixpath.basename(older[0][1])
                    last_name = posixpath.basename(older[-1][1])
                    older_note = (
                        f" *(older versions collapsed: `{first_name}`..`{last_name}`, {len(older)} files)*"
                    )
            api_lines.append(f"  - **`{f.rel_path}`** ({f.loc} LOC): {sig_list}{extra}{older_note}")
        if len(ranked_files) > len(shown_files):
            hint = "; narrow --focus or pass --budget" if cmap.focus_query else ""
            api_lines.append(
                f"  - *(+{len(ranked_files) - len(shown_files)} lower-centrality modules omitted by budget{hint})*"
            )
    sections.append("\n".join(api_lines))

    # 5. Dependency Hubs & Architecture Flow
    arch_lines = ["## 5. Dependency Hubs & Architecture Flow"]
    by_path = {f.rel_path: f for f in cmap.files}
    outgoing_deps, incoming_deps = _build_dep_lookup(cmap, by_path)
    shown_hubs = set(cmap.hub_files[: plan.max_hubs])
    if cmap.hub_files:
        arch_lines.append("- **Core Dependency Hubs (most imported internally):**")
        for path in cmap.hub_files[: plan.max_hubs]:
            rec = by_path[path]
            dep_str = _format_dep_inline(path, outgoing_deps, incoming_deps, limit=5)
            suffix = f" | {dep_str}" if dep_str else ""
            arch_lines.append(
                f"  - `{path}` (imported by {rec.in_degree}, imports {rec.out_degree}, score {rec.centrality}){suffix}"
            )
    else:
        arch_lines.append("- **Core Dependency Hubs:** none detected (standalone or external-only imports)")

    if cmap.focus_query:
        focus_limit = max(8, plan.max_hubs)
        focus_nodes: list[str] = []
        seen_focus: set[str] = set()
        for p in cmap.focus_matched:
            if p not in seen_focus and (p in outgoing_deps or p in incoming_deps):
                seen_focus.add(p)
                focus_nodes.append(p)
        for f in ranked_files:
            if len(focus_nodes) >= focus_limit:
                break
            p = f.rel_path
            if p not in seen_focus and (p in outgoing_deps or p in incoming_deps):
                seen_focus.add(p)
                focus_nodes.append(p)
        if focus_nodes:
            arch_lines.append("- **Focus Dependency Graph (exact imports):**")
            for p in focus_nodes:
                dep_str = _format_dep_inline(p, outgoing_deps, incoming_deps, limit=6)
                if dep_str:
                    arch_lines.append(f"  - `{p}` | {dep_str}")
    else:
        key_limit = min(8, plan.max_hubs)
        key_dep_nodes: list[str] = []
        seen_key: set[str] = set()
        for p in [*cmap.entrypoints, *(r.file for r in cmap.routes)]:
            if len(key_dep_nodes) >= key_limit:
                break
            if p in seen_key or p in shown_hubs:
                continue
            rec = by_path.get(p)
            if rec is None or rec.is_test or is_auxiliary_path(p):
                continue
            if p in outgoing_deps or p in incoming_deps:
                seen_key.add(p)
                key_dep_nodes.append(p)
        if key_dep_nodes:
            arch_lines.append("- **Key File Dependencies (Entry Points & Routes):**")
            for p in key_dep_nodes:
                dep_str = _format_dep_inline(p, outgoing_deps, incoming_deps, limit=5)
                if dep_str:
                    arch_lines.append(f"  - `{p}` | {dep_str}")

    if cmap.layer_edges:
        arch_lines.append("- **Module / Layer Flow:**")
        for src, dst, count in cmap.layer_edges:
            arch_lines.append(f"  - `{src}` -> `{dst}` ({count})")

    health = cmap.health
    if health.cycles or health.god_files or health.orphan_files:
        arch_lines.append("- **Architecture Watchouts:**")
        for cyc in health.cycles[:4]:
            arch_lines.append(f"  - Import cycle: `{' -> '.join(cyc)}`")
        for path, loc, in_deg, out_deg in health.god_files[:4]:
            arch_lines.append(f"  - Large/coupled file: `{path}` ({loc:,} LOC, {in_deg} in / {out_deg} out)")
        if health.orphan_files:
            shown_orphans = health.orphan_files[:6]
            orphan_str = ", ".join(f"`{p}`" for p in shown_orphans)
            extra = (
                f" *(+{len(health.orphan_files) - len(shown_orphans)} more)*"
                if len(health.orphan_files) > len(shown_orphans)
                else ""
            )
            arch_lines.append(f"  - Isolated modules: {orphan_str}{extra}")
    sections.append("\n".join(arch_lines))

    # 6. Recent Git Context
    if cmap.git.is_git_repo:
        git_lines = ["## 6. Recent Git Context"]
        if cmap.git.uncommitted_changes:
            changed = ", ".join(f"`{c}`" for c in cmap.git.uncommitted_changes[:15])
            extra = (
                f" *(+{len(cmap.git.uncommitted_changes) - 15} more)*"
                if len(cmap.git.uncommitted_changes) > 15
                else ""
            )
            git_lines.append(f"- **Working Tree Changes:** {changed}{extra}")
        if cmap.git.recent_commits:
            git_lines.append("- **Recent Commits:**")
            for c in cmap.git.recent_commits[: plan.max_commits]:
                git_lines.append(f"  - `{c.sha}` ({c.date}) {c.subject}")
        if cmap.git.churn_hotspots:
            hot = ", ".join(f"`{p}` ({cnt})" for p, cnt in cmap.git.churn_hotspots[:8])
            git_lines.append(f"- **Churn Hotspots:** {hot}")
        sections.append("\n".join(git_lines))

    return "\n\n".join(sections).rstrip() + "\n"


def render_markdown(cmap: CodebaseMap) -> str:
    """Render deterministic AI_CODEBASE_MAP.md enforcing the configured token budget."""
    plan_files = count_effective_files(cmap.files) if cmap.files else cmap.total_files
    plan = compute_budget_plan(plan_files, cmap.budget_tokens)
    output = _render_with_plan(cmap, plan)

    # Progressive deterministic tightening if over budget
    attempts = 0
    while len(output) > plan.max_chars and attempts < 4:
        attempts += 1
        plan = BudgetPlan(
            budget_tokens=plan.budget_tokens,
            max_chars=plan.max_chars,
            detail_tier=plan.detail_tier,
            tree_max_depth=max(2, plan.tree_max_depth - 1),
            collapse_tests=True,
            max_symbol_files=max(5, plan.max_symbol_files // 2),
            max_symbols_per_file=max(3, plan.max_symbols_per_file - 2),
            max_routes=max(8, plan.max_routes // 2),
            max_hubs=max(5, plan.max_hubs - 2),
            max_commits=max(3, plan.max_commits - 2),
            tree_max_entries=max(6, plan.tree_max_entries // 2),
        )
        output = _render_with_plan(cmap, plan)

    if len(output) > plan.max_chars:
        cutoff = max(200, plan.max_chars - 100)
        truncated = output[:cutoff].rstrip()
        closing_fence = "\n```" if truncated.count("```") % 2 == 1 else ""
        output = (
            truncated
            + closing_fence
            + f"\n\n<!-- Truncated to enforce {plan.budget_tokens:,}-token budget (~{estimate_tokens(truncated):,} tokens) -->\n"
        )

    return output


def render_json(cmap: CodebaseMap) -> str:
    """Render deterministic JSON representation of the CodebaseMap."""
    return json.dumps(cmap.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"