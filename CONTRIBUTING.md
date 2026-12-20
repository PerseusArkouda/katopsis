# Contributing to Katopsis

Thank you for your interest in contributing to **Katopsis**!

## Core Principles

1. **Zero Required Dependencies:** Everything under `src/katopsis/` must use Python 3.10+ standard library only. Optional enhancements (like `pywebview`) belong under `[project.optional-dependencies]`.
2. **100% Determinism:** Identical inputs must always produce byte-identical `AI_CODEBASE_MAP.md` and JSON outputs (stable sorting, POSIX relative paths, no timestamps).
3. **UI Consumes Engine:** `src/katopsis/ui/` calls `scan_codebase` and `render_*` directly — never duplicate parsing or analysis logic in UI code.

---

## Local Development Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

Run linting and tests before opening a PR:

```bash
ruff check .
pytest -v
```

You can also run the diagnostic audit script against any local repository:

```bash
python scripts/audit_scan.py /path/to/any-repo
```

---

## Architecture Overview

```text
src/katopsis/
├── models.py          # Core dataclasses (SymbolInfo, RouteInfo, FileRecord, CodebaseMap, etc.)
├── discovery.py       # Git-aware file discovery, nested .gitignore, binary/.env/noise filtering
├── git_info.py        # Branch, HEAD, dirty state, recent commits, churn hotspots
├── stack.py           # Manifests, frameworks, workspaces, verified commands, instruction files
├── extractors/        # Pluggable language extractors (BaseExtractor + registry)
│   ├── base.py        # Interface + line-preserving comment/string masker
│   ├── python_ast.py  # Tier 1: Native Python AST extractor
│   ├── lexical.py     # Tier 2: Masked lexical extractors (TS/JS, Go, Rust, Java, C#, PHP, Dart, etc.)
│   └── generic.py     # Fallback (Markdown, SQL, GraphQL, Protobuf, .env.example)
├── graph.py           # Internal import resolution (relative, TS aliases, PHP PSR-4, Dart packages) & centrality
├── schemas.py         # Data model & schema extraction (Pydantic, SQLAlchemy, Prisma, SQL, Drizzle, TypeORM, GraphQL, Protobuf)
├── workspaces.py      # Monorepo hierarchical root index + per-workspace micro-maps (--workspaces)
├── health.py          # Architecture health & watchouts (import cycles, god-files, orphan modules)
├── slicer.py          # Deterministic focus slicing & N-hop blast-radius expansion
├── diff_mode.py       # Diff-aware PR/commit map generation (katopsis diff)
├── cache.py           # Single-pass incremental per-file extraction cache (katopsis_data/cache)
├── budget.py          # Adaptive compression tiers & token budgeting
├── renderer.py        # Deterministic Markdown & JSON rendering
├── storage.py         # Centralized OS state storage (katopsis_data/state.json)
├── i18n.py            # Built-in & drop-in JSON locale loader and AI language resolver
├── updater.py         # Opt-in GitHub Releases update checker
├── hooks.py           # Built-in Git pre-commit hook installer (install/uninstall/status)
├── onboarding.py      # One-step project setup (map + hook + AI agent rule)
├── engine.py          # 5-stage pipeline orchestrator
├── cli.py             # CLI commands: init, scan, diff, check, hook, ui, update, help
└── ui/                # Offline cross-platform local web / pywebview UI
```

## Adding a New Language Extractor

1. Subclass `BaseExtractor` in `src/katopsis/extractors/` and declare `languages = frozenset({"YourLang"})`.
2. Use `mask_comments_and_strings()` before regex matching to avoid false positives in comments and string literals.
3. Register your extractor in `src/katopsis/extractors/__init__.py`.
4. Add unit tests in `tests/test_katopsis.py` verifying determinism, symbol/import/route extraction, and comment masking.
