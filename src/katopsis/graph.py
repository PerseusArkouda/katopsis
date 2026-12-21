from __future__ import annotations

import json
import os
import posixpath
import re
from collections import Counter, defaultdict
from pathlib import Path

from katopsis.discovery import IGNORED_DIRS, is_auxiliary_path
from katopsis.models import FileRecord, GitContext

_STRIP_EXTS: tuple[str, ...] = (
    ".py", ".pyi", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs",
    ".go", ".rs", ".java", ".kt", ".cs", ".php", ".rb", ".dart", ".c", ".cpp", ".h", ".hpp",
)

_NON_SOURCE_TOP_DIRS: frozenset[str] = frozenset(
    {"test", "tests", "__tests__", "spec", "specs", "docs", "doc", "examples", "scripts", "benchmarks"}
)

_TEST_ONLY_IMPORTER_DIRS: frozenset[str] = frozenset(
    {"test", "tests", "__tests__", "spec", "specs", "e2e"}
)

_VERSIONED_FILE_RE = re.compile(r"^(.+?)[-_.]v(\d+)(\.[^./]+)$", re.IGNORECASE)


def _is_non_prod_importer(rec: FileRecord) -> bool:
    if rec.is_test or is_auxiliary_path(rec.rel_path):
        return True
    parts = rec.rel_path.lower().split("/")
    return any(p in _TEST_ONLY_IMPORTER_DIRS for p in parts[:-1])


def _classify_versioned_siblings(files: list[FileRecord]) -> tuple[set[str], set[str]]:
    """Return (latest_version_paths, superseded_version_paths) for versioned sibling families."""
    groups: dict[tuple[str, str, str], list[tuple[int, str]]] = defaultdict(list)
    for f in files:
        parent = posixpath.dirname(f.rel_path)
        name = posixpath.basename(f.rel_path)
        m = _VERSIONED_FILE_RE.match(name)
        if m:
            stem, ver_str, ext = m.group(1).lower(), m.group(2), m.group(3).lower()
            groups[(parent, stem, ext)].append((int(ver_str), f.rel_path))

    latest_paths: set[str] = set()
    superseded_paths: set[str] = set()
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda item: (-item[0], item[1]))
        latest_paths.add(members[0][1])
        for _, path in members[1:]:
            superseded_paths.add(path)
    return latest_paths, superseded_paths


def _strip_jsonc_comments(text: str) -> str:
    """Remove // and /* */ comments outside JSON strings (safe for globs like @/* and **/*.ts)."""
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == '"':
            out.append(ch)
            i += 1
            while i < n:
                c = text[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                i += 1
                if c == '"':
                    break
            continue
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    i += 2
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _load_ts_path_aliases(root: Path | None) -> tuple[str, list[tuple[str, list[str]]]]:
    """Parse baseUrl and paths aliases from tsconfig.json / jsconfig.json (JSONC-safe)."""
    if root is None:
        return "", []
    for cfg_name in ("tsconfig.json", "jsconfig.json"):
        cfg = root / cfg_name
        if not cfg.is_file():
            continue
        try:
            raw = cfg.read_text(encoding="utf-8", errors="replace")
            cleaned = _strip_jsonc_comments(raw)
            cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
            data = json.loads(cleaned)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        opts = data.get("compilerOptions")
        if not isinstance(opts, dict):
            continue
        base_url = re.sub(r"^\./", "", str(opts.get("baseUrl") or "").strip()).rstrip("/")
        if base_url == ".":
            base_url = ""
        raw_paths = opts.get("paths")
        aliases: list[tuple[str, list[str]]] = []
        if isinstance(raw_paths, dict):
            for pattern, targets in sorted(raw_paths.items()):
                if isinstance(pattern, str) and isinstance(targets, list):
                    norm_targets = [
                        re.sub(r"^\./", "", str(t).strip())
                        for t in targets
                        if isinstance(t, str)
                    ]
                    if norm_targets:
                        aliases.append((pattern, norm_targets))
        return base_url, aliases
    return "", []


def _load_php_psr4_aliases(root: Path | None) -> list[tuple[str, list[str]]]:
    """Parse PSR-4 namespace mappings from root and depth-1 workspace composer.json files."""
    if root is None:
        return []
    candidates: list[tuple[str, Path]] = []
    if (root / "composer.json").is_file():
        candidates.append(("", root / "composer.json"))
    try:
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and entry.name not in IGNORED_DIRS and (entry / "composer.json").is_file():
                candidates.append((entry.name, entry / "composer.json"))
    except OSError:
        pass

    aliases: list[tuple[str, list[str]]] = []
    for ws_prefix, cfg in candidates:
        try:
            data = json.loads(cfg.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for section_key in ("autoload", "autoload-dev"):
            section = data.get(section_key)
            if not isinstance(section, dict):
                continue
            psr4 = section.get("psr-4")
            if not isinstance(psr4, dict):
                continue
            for ns, raw_dir in sorted(psr4.items()):
                if not isinstance(ns, str):
                    continue
                dirs = raw_dir if isinstance(raw_dir, list) else [raw_dir]
                ns_clean = ns.replace("\\", "/").strip("/")
                pattern = f"{ns_clean}/*" if ns_clean else "*"
                targets: list[str] = []
                for d in dirs:
                    if not isinstance(d, str):
                        continue
                    d_clean = d.replace("\\", "/").strip("/")
                    joined = posixpath.join(ws_prefix, d_clean) if ws_prefix else d_clean
                    targets.append(f"{joined}/*" if joined else "*")
                if targets:
                    aliases.append((pattern, targets))
    return aliases


def _load_dart_package_aliases(root: Path | None) -> list[tuple[str, list[str]]]:
    """Parse package:<name>/* -> lib/* mappings from root and depth-1 pubspec.yaml."""
    if root is None:
        return []
    candidates: list[tuple[str, Path]] = []
    if (root / "pubspec.yaml").is_file():
        candidates.append(("", root / "pubspec.yaml"))
    try:
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and entry.name not in IGNORED_DIRS and (entry / "pubspec.yaml").is_file():
                candidates.append((entry.name, entry / "pubspec.yaml"))
    except OSError:
        pass

    aliases: list[tuple[str, list[str]]] = []
    for ws_prefix, cfg in candidates:
        try:
            raw = cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"^\s*name\s*:\s*([A-Za-z0-9_]+)", raw, re.MULTILINE)
        if m:
            pkg = m.group(1)
            target = f"{ws_prefix}/lib/*" if ws_prefix else "lib/*"
            aliases.append((f"package:{pkg}/*", [target]))
    return aliases


def _expand_alias(
    imp: str,
    base_url: str,
    aliases: list[tuple[str, list[str]]],
) -> list[str]:
    candidates: list[str] = []
    for pattern, targets in aliases:
        if "*" in pattern:
            prefix, suffix = pattern.split("*", 1)
            if imp.startswith(prefix) and imp.endswith(suffix):
                middle = imp[len(prefix) : len(imp) - len(suffix) if suffix else None]
                for tgt in targets:
                    expanded = tgt.replace("*", middle) if "*" in tgt else tgt
                    if base_url:
                        expanded = posixpath.normpath(posixpath.join(base_url, expanded))
                    else:
                        expanded = posixpath.normpath(expanded)
                    candidates.append(expanded.lstrip("./"))
        elif imp == pattern:
            for tgt in targets:
                expanded = posixpath.normpath(posixpath.join(base_url, tgt)) if base_url else posixpath.normpath(tgt)
                candidates.append(expanded.lstrip("./"))
    return candidates


def _strip_ext(rel_path: str) -> str:
    for ext in _STRIP_EXTS:
        if rel_path.endswith(ext):
            return rel_path[: -len(ext)]
    return rel_path


def _build_lookup_index(
    files: list[FileRecord],
) -> tuple[set[str], dict[str, list[str]], dict[str, list[str]]]:
    """Map normalized module/path keys to repository file paths.

    Returns (exact_set, primary_index, fallback_root_index).
    fallback_root_index strips custom top-level Python source directories (e.g. metis_toolbox/)
    so external folders like tests/ can resolve imports without polluting primary matches.
    """
    exact_set = {f.rel_path for f in files}
    index: dict[str, list[str]] = defaultdict(list)
    fallback_index: dict[str, list[str]] = defaultdict(list)

    for f in files:
        stem = _strip_ext(f.rel_path)
        keys: set[str] = {f.rel_path, stem}

        # Handle package index files (e.g. pkg/__init__.py, dir/index.ts, mod.rs)
        base = os.path.basename(f.rel_path)
        parent = posixpath.dirname(f.rel_path)
        if base in {"__init__.py", "index.ts", "index.tsx", "index.js", "index.jsx", "mod.rs"} and parent:
            keys.add(parent)

        # Support src/, lib/, app/ prefixes and dotted Python/Java/C# module names
        variants = list(keys)
        for k in variants:
            for prefix in ("src/", "lib/", "app/"):
                if k.startswith(prefix):
                    keys.add(k[len(prefix) :])

        keys.update({k.replace("/", ".") for k in keys})

        for k in keys:
            index[k].append(f.rel_path)

        # Secondary fallback: strip custom depth-1 Python source roots (e.g. metis_toolbox/)
        if f.language == "Python" and not f.is_test and "/" in f.rel_path:
            top = f.rel_path.split("/", 1)[0]
            if top not in {"src", "lib", "app"} and top.lower() not in _NON_SOURCE_TOP_DIRS:
                sub_keys: set[str] = set()
                prefix = f"{top}/"
                for k in variants:
                    if k.startswith(prefix):
                        sub = k[len(prefix) :]
                        if sub:
                            sub_keys.add(sub)
                            sub_keys.add(sub.replace("/", "."))
                for sk in sub_keys:
                    fallback_index[sk].append(f.rel_path)

    for paths in index.values():
        paths.sort()
    for paths in fallback_index.values():
        paths.sort()

    return exact_set, index, fallback_index


def _first_other(matches: list[str] | None, source_path: str) -> str | None:
    if not matches:
        return None
    for m in matches:
        if m != source_path:
            return m
    return None


def _ancestor_dirs(source_dir: str) -> list[str]:
    """Return non-empty ancestor directories from nearest to top-level."""
    dirs: list[str] = []
    cur = source_dir
    while cur and cur != ".":
        dirs.append(cur)
        parent = posixpath.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return dirs


def _resolve_import(
    source_path: str,
    raw_import: str,
    exact_set: set[str],
    index: dict[str, list[str]],
    base_url: str = "",
    aliases: list[tuple[str, list[str]]] | None = None,
    fallback_index: dict[str, list[str]] | None = None,
) -> str | None:
    """Resolve an import string to an internal repository file path if possible."""
    imp = raw_import.strip()
    if not imp:
        return None

    source_dir = posixpath.dirname(source_path)

    # 0. TS/JS/PHP/Dart path aliases
    if aliases:
        for expanded in _expand_alias(imp, base_url, aliases):
            if expanded in exact_set and expanded != source_path:
                return expanded
            hit = _first_other(index.get(_strip_ext(expanded)), source_path)
            if hit:
                return hit

    # 1. JS/TS/C/Dart relative path imports: ./foo, ../bar
    if imp.startswith(("./", "../")):
        joined = posixpath.normpath(posixpath.join(source_dir, imp))
        if joined in exact_set and joined != source_path:
            return joined
        rel_exts = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".dart", ".h", ".hpp", ".c", ".cpp")
        for ext in rel_exts:
            cand = f"{joined}{ext}"
            if cand in exact_set and cand != source_path:
                return cand
        for ext in (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs"):
            cand = f"{joined}/index{ext}"
            if cand in exact_set and cand != source_path:
                return cand
        stripped = _strip_ext(joined)
        candidates = index.get(stripped)
        return _first_other(candidates, source_path)

    # 2. Python relative imports: .models, ..utils.helpers, .models.Symbol
    if imp.startswith("."):
        dots = len(imp) - len(imp.lstrip("."))
        rest = imp[dots:].replace(".", "/")
        base_dir = source_dir
        for _ in range(dots - 1):
            base_dir = posixpath.dirname(base_dir)
        target = posixpath.normpath(posixpath.join(base_dir, rest)) if rest else base_dir
        hit = _first_other(index.get(target), source_path)
        if hit:
            return hit
        if "/" in rest:
            parent_target = posixpath.dirname(target)
            hit = _first_other(index.get(parent_target), source_path)
            if hit:
                return hit
        return None

    # 2.5 Ancestor-scoped resolution (handles custom source roots like metis_toolbox/ natively)
    normalized = imp.replace("::", "/").replace("\\", "/")
    slash_mod = normalized.replace(".", "/") if "/" not in normalized else _strip_ext(normalized)
    parent_slash = slash_mod.rsplit("/", 1)[0] if "/" in slash_mod else ""
    if source_dir:
        for anc in _ancestor_dirs(source_dir):
            matches = index.get(f"{anc}/{slash_mod}")
            if matches:
                if source_path in matches:
                    return None
                return matches[0]
            if parent_slash:
                hit = _first_other(index.get(f"{anc}/{parent_slash}"), source_path)
                if hit:
                    return hit

    # 3. Direct or dotted internal module match (Python, Java, C#, PHP, Rust, Go)
    for candidate_key in (imp, normalized, _strip_ext(normalized)):
        matches = index.get(candidate_key)
        if matches:
            if source_path in matches:
                return None
            return matches[0]

    # 4. Prefix match for Python/Rust "from pkg.mod import Symbol" or crate::foo::Bar
    if "." in imp:
        parent_mod = imp.rsplit(".", 1)[0]
        hit = _first_other(index.get(parent_mod), source_path)
        if hit:
            return hit
    if "::" in imp:
        parts = [p for p in imp.split("::") if p not in {"crate", "self", "super"}]
        if parts:
            key = "/".join(parts)
            hit = _first_other(index.get(key) or index.get("/".join(parts[:-1])), source_path)
            if hit:
                return hit

    # 5. Secondary fallback for custom top-level Python roots (e.g. tests/ -> metis_toolbox/)
    if fallback_index:
        for candidate_key in (imp, slash_mod):
            hit = _first_other(fallback_index.get(candidate_key), source_path)
            if hit:
                return hit
        if "." in imp:
            parent_mod = imp.rsplit(".", 1)[0]
            hit = _first_other(fallback_index.get(parent_mod), source_path)
            if hit:
                return hit

    return None


def _layer_key(rel_path: str) -> str:
    """Group files into meaningful architectural module/layer buckets."""
    parts = rel_path.split("/")
    if len(parts) == 1:
        return "(root)"
    if parts[0] in {"src", "lib", "packages", "apps", "services"}:
        if len(parts) >= 4:
            return f"{parts[0]}/{parts[1]}/{parts[2]}"
        if len(parts) >= 3:
            return f"{parts[0]}/{parts[1]}"
        return parts[0]
    if len(parts) >= 4 and parts[1] in {"app", "src", "lib"}:
        return f"{parts[0]}/{parts[1]}/{parts[2]}"
    if len(parts) >= 3:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def build_dependency_graph(
    files: list[FileRecord],
    git: GitContext,
    root: Path | None = None,
) -> tuple[list[tuple[str, str]], list[str], list[tuple[str, str, int]]]:
    """Build internal dependency edges, score centrality, and compute hub files & layer flow."""
    exact_set, index, fallback_index = _build_lookup_index(files)
    base_url, ts_aliases = _load_ts_path_aliases(root)
    php_aliases = _load_php_psr4_aliases(root)
    dart_aliases = _load_dart_package_aliases(root)
    aliases = [*ts_aliases, *php_aliases, *dart_aliases]
    edges_set: set[tuple[str, str]] = set()
    in_counts: Counter[str] = Counter()
    out_counts: Counter[str] = Counter()

    for f in files:
        for imp in f.imports:
            target = _resolve_import(
                f.rel_path,
                imp,
                exact_set,
                index,
                base_url=base_url,
                aliases=aliases,
                fallback_index=fallback_index,
            )
            if target and target != f.rel_path:
                edge = (f.rel_path, target)
                if edge not in edges_set:
                    edges_set.add(edge)
                    out_counts[f.rel_path] += 1
                    if not _is_non_prod_importer(f):
                        in_counts[target] += 1

    churn_map = dict(git.churn_hotspots)
    max_churn = max(churn_map.values(), default=1)
    latest_versioned, superseded_versioned = _classify_versioned_siblings(files)

    for f in files:
        f.in_degree = in_counts[f.rel_path]
        f.out_degree = out_counts[f.rel_path]
        exported_count = sum(1 for s in f.symbols if s.exported)
        churn_bonus = (churn_map.get(f.rel_path, 0) / max_churn) * 2.0 if churn_map else 0.0
        version_adj = (
            1.5 if f.rel_path in latest_versioned else (-2.5 if f.rel_path in superseded_versioned else 0.0)
        )

        score = (
            f.in_degree * 3.0
            + (4.5 if f.is_entrypoint else 0.0)
            + min(exported_count, 15) * 0.35
            + len(f.routes) * 1.5
            + churn_bonus
            + version_adj
            + (0.5 if f.role in {"core", "models", "routes"} else 0.0)
            - (3.5 if f.is_test else 0.0)
            - (2.5 if is_auxiliary_path(f.rel_path) else 0.0)
            - (2.0 if f.is_generated else 0.0)
            - (1.5 if f.is_config or f.language == "Markdown" else 0.0)
        )
        f.centrality = round(score, 2)

    edges = sorted(edges_set)

    # Top hub files (non-test, non-generated, non-auxiliary files with highest in_degree)
    hub_candidates = [
        f
        for f in files
        if not f.is_test
        and not f.is_generated
        and not is_auxiliary_path(f.rel_path)
        and f.in_degree > 0
    ]
    hub_candidates.sort(key=lambda f: (-f.in_degree, -f.centrality, f.rel_path))
    hub_files = [f.rel_path for f in hub_candidates[:12]]

    # Layer-to-layer aggregated flow (production code only, excluding test and auxiliary files)
    excluded_layer_paths = {
        f.rel_path for f in files if f.is_test or is_auxiliary_path(f.rel_path)
    }
    layer_counter: Counter[tuple[str, str]] = Counter()
    for src, dst in edges:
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

    return edges, hub_files, layer_edges
